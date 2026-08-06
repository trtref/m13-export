"""Catalog-backed scenario builder.

Creates explicit catalog reference/customized Scenario records from a
rocket catalog id. This is backend-owned provenance: callers can choose
the mode, but cannot stamp sourceRocketId, locked, drafts, launch sites,
targets, or GNC gains through this endpoint.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #1 Rule #13 Rule #16 Rule #62
"""
from __future__ import annotations

import uuid
import math
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import Field

from ._aliasing import CamelAliasModel as _AliasModel
from ._audience import audience
from ._guidance_program import perphase_to_program
from ._mass_semantics import resolve_full_cg_x
from .enums.gnc_generated import SENSOR_KINDS, SENSOR_PHASES
from . import catalog_field_coverage, elevation, rockets, scenarios
from .gnc_config import (
    default_control,
    default_gnc_discrete_commands,
    default_navigation_ekf15,
)


CatalogScenarioMode = Literal["reference", "customize"]

# Structural default (mm) seeded into a catalog-reference frame when the
# manifest omits ``geometry.wall_thickness_m``. Mirrors the Fork path's
# ``vehicles.py::_FORK_SEED_DEFAULT_WALL_THICKNESS_MM`` so both library
# entry points (reference + fork) populate Page 1.2 identically. Clamped
# below the body radius at the call site so the FrameSpec wall_under_radius
# invariant can never trip. Editable on Page 1.2.
_CATALOG_FRAME_DEFAULT_WALL_THICKNESS_MM = 2.0

# Canonical aiding schedule + nominal noise. Mirror of the web
# ``DEFAULT_SENSOR_PER_PHASE`` / ``DEFAULT_SENSOR_NOISE_MULTIPLIERS``
# (web/src/types/gnc.ts) and ``gnc_config.default_sensors`` — Rule #14
# parity, Rule #23 single source. Used to DENSIFY a partially-authored
# ``reference_scenario.sensors`` block so the projected scenario is always a
# COMPLETE ``SensorsConfig``: the run-time validator demands every canonical
# kind in ``noise_multipliers`` and every phase×kind in ``per_phase`` (see
# ``gnc_config.SensorsConfig._multipliers_positive`` / ``_per_phase_dense``).
_DEFAULT_SENSOR_PER_PHASE: Dict[str, Dict[str, bool]] = {
    "boost": {"imu": True, "gps": False, "baro": True, "mag": False},
    "coast": {"imu": True, "gps": True, "baro": True, "mag": True},
    "terminal": {"imu": True, "gps": True, "baro": False, "mag": False},
}
_NOMINAL_NOISE_MULTIPLIER = 1.0

# SimulationScenarioDraft.StationaryTargetSpec is an MSL contract, not a local-tangent-
# plane coordinate. Keep the producer inside the same typed boundary instead
# of letting an invalid catalog projection fail later as an opaque PATCH 422.
_STATIONARY_TARGET_MIN_ALT_MSL_M = -500.0
_STATIONARY_TARGET_MAX_ALT_MSL_M = 20_000.0

# LaunchSetupSpec is the persisted ground-setup companion even when
# launchMode selects air/ship. Its typed envelope is [1, 90] degrees. A level
# air release remains valid on the mode-specific carrier_pitch_deg field, but
# must not be copied as 0 into launchSetup and make the whole catalog scenario
# fail validation (AGM-88 catalog-reference closure).
_LAUNCH_SETUP_MIN_ELEVATION_DEG = 1.0
_LAUNCH_SETUP_MAX_ELEVATION_DEG = 90.0
_CANONICAL_PN_GAIN = 4.0
_PN_GUIDANCE_LAWS = frozenset({"pn", "apn", "optimal-pn", "pn-biased"})


class CatalogScenarioCreate(_AliasModel):
    """Body for POST /api/scenarios/from-catalog/{rocket_id}.

    Deliberately narrow: the backend owns the actual drafts and provenance.
    """

    mode: CatalogScenarioMode = Field(..., **audience("operator"))
    name: Optional[str] = Field(None, max_length=128, **audience("operator"))


router = APIRouter(prefix="/api/scenarios", tags=["scenarios"])


def _as_dict(value: object) -> Dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _as_str(value: object) -> Optional[str]:
    if isinstance(value, str):
        text = value.strip()
        if text:
            return text
    return None


def _as_number(value: object) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if math.isfinite(number):
            return number
    return None


def _project_float_list(value: object) -> List[float]:
    """Coerce a YAML list into a list of finite floats, dropping non-numerics.

    J-CAT-NAV-TUNING (2026-06-12). Permissive parser used by ``_gnc_draft``
    to project ``recommended_gnc.navigation_tuning`` Q/R diagonals onto the
    wizard's ``GncDraft.navigation.ekfQDiag`` / ``ekfRDiag``. A non-list or
    all-garbage input yields ``[]`` so the catalog GET surface never 500s
    on a hand-edited block (Rule #13).
    """
    if not isinstance(value, list):
        return []
    out: List[float] = []
    for item in value:
        number = _as_number(item)
        if number is not None:
            out.append(number)
    return out


def _default_persist_navigation(backend: str) -> Dict[str, Any]:
    """Seed the persist/validate NavigationConfig shape for a catalog stack.

    ``ekfQDiag`` / ``ekfRDiag`` below are run-wire spectral-density tuning.
    The Review/sign path strips those fields before posting to
    ``GncConfig``; the draft therefore also needs the design-time ``q`` / ``r``
    diagonals the persist schema validates. Keep both representations visible
    and honest instead of letting the Review page report a missing backend.
    """
    seed = default_navigation_ekf15()
    out = seed.model_dump(by_alias=True, exclude_none=True)
    out["backend"] = backend
    if backend == "ekf22":
        # ekf22 extends ekf15 with wind/baro/mag states and four additional
        # measurement channels. These design-time values do not drive the run
        # wire (Rule #83), but they must be dimensionally valid for sign-off.
        q = list(seed.q)
        r = list(seed.r)
        out["q"] = q + [q[-1]] * (22 - len(q))
        out["r"] = r + [r[-1]] * (10 - len(r))
    return out


def _default_persist_control(backend: str) -> Dict[str, Any]:
    """Seed ControlConfig with the required scalar fallback gains."""
    out = default_control().model_dump(by_alias=True, exclude_none=True)
    out["backend"] = backend
    return out


def _catalog_gain_schedule_mode(
    gain_table: Dict[str, Any],
    control_tuning: Dict[str, Any],
) -> Optional[bool]:
    """Project the catalog's authored gain authority onto the run tri-state.

    A gain table may select its declared runtime policy.  When there is no
    table but the catalog authors scalar ``control_tuning``, that is an
    explicit Static source — not an ambiguous legacy Auto source.  Only a
    catalog with neither authored source leaves the mode unresolved.
    """
    runtime_default = _as_str(gain_table.get("runtime_default"))
    if runtime_default == "static":
        return False
    if runtime_default == "schedule":
        return True
    if not gain_table and control_tuning:
        return False
    return None


def _as_positive_number(value: object) -> Optional[float]:
    number = _as_number(value)
    if number is None or number <= 0.0:
        return None
    return number


def _catalog_raw_or_404(rocket_id: str) -> tuple[Any, Dict[str, Any]]:
    entry = rockets._catalog().get(rocket_id)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail={"reason": "rocket_not_found", "id": rocket_id},
        )
    raw = rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
    return entry, raw


def _site_is_complete(site: object) -> bool:
    data = _as_dict(site)
    if not data:
        return False
    lat = _as_number(data.get("lat_deg"))
    lon = _as_number(data.get("lon_deg"))
    alt = _as_number(data.get("alt_m"))
    if lat is None or lon is None or alt is None:
        return False
    # Null Island is a UI placeholder in this project, not catalog evidence.
    return not (lat == 0.0 and lon == 0.0 and alt == 0.0)


def _authoritative_ground_elevation(
    lat: float,
    lon: float,
    *,
    subject: Literal["launch_site", "target"],
) -> tuple[float, Dict[str, Any]]:
    """Resolve one catalog ground coordinate from the installed DEM authority."""

    reason_prefix = f"catalog_{subject}_terrain"
    try:
        terrain = elevation.lookup_elevation(
            lat,
            lon,
            datum=elevation.VerticalDatum.EGM96_MSL,
        )
        conversion = elevation.convert_vertical_datum(
            lat,
            lon,
            terrain.height_m,
            input_datum=elevation.VerticalDatum.EGM96_MSL,
            output_datum=elevation.VerticalDatum.WGS84_HAE,
        )
    except elevation.ElevationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "reason": f"{reason_prefix}_unavailable",
                f"rocket_{subject}": {"lat_deg": lat, "lon_deg": lon},
                "message": str(exc),
            },
        ) from exc
    if not terrain.authoritative or not conversion.authoritative:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "reason": f"{reason_prefix}_not_authoritative",
                f"rocket_{subject}": {"lat_deg": lat, "lon_deg": lon},
            },
        )

    provenance = {
        "source": terrain.source,
        "sourceTile": terrain.source_tile,
        "sourceSha256": terrain.source_sha256,
        "datum": "msl",
        "resolutionArcsec": float(terrain.resolution_arcsec),
        "resolutionM": float(terrain.resolution_m),
        "authoritative": True,
        "sampledLatDeg": float(terrain.lat_deg),
        "sampledLonDeg": float(terrain.lon_deg),
        "sampledHeightM": float(terrain.height_m),
        "geoidUndulationM": float(conversion.geoid_undulation_m),
        "geoidSource": conversion.geoid_source,
    }
    return float(terrain.height_m), provenance


def _catalog_launch_site_draft(
    site: object,
    *,
    launch_mode: Optional[str],
) -> Dict[str, Any]:
    """Project a catalog launch site with an explicit vertical authority.

    A ground launcher and a ground *height datum* are related but not
    interchangeable.  Existing catalog recommendations predate
    ``LaunchSiteSpec.altitudeMode`` and therefore arrived in the mission draft
    as ``altitudeMode=null``: the UI treated their approximate/stale ``alt_m``
    as an absolute MSL value while the ECEF run used route DEM for collision.
    That buried most of the ground-launch fleet by 5--74 metres.

    ``site.altitude_mode`` is an optional catalog override for a real elevated
    pad (``absolute``) or a terrain-locked site (``ground``).  When omitted,
    ground launch recommendations are terrain-locked and air/ship sites remain
    absolute.  The backend resolves and seals the actual installed SRTM sample
    so forks, locked references, and persisted MissionRecords all carry the
    same authoritative value and provenance.
    """

    data = dict(_as_dict(site))
    authored_mode = _as_str(data.pop("altitude_mode", None))
    if authored_mode is not None and authored_mode not in {"ground", "absolute"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": "catalog_launch_site_altitude_mode_invalid",
                "message": (
                    "recommended_mission.launch.site.altitude_mode must be "
                    "'ground' or 'absolute'"
                ),
            },
        )
    effective_mode = authored_mode or (
        "ground" if launch_mode == "ground" else "absolute"
    )
    if effective_mode == "absolute":
        data["altitudeMode"] = "absolute"
        data["elevationProvenance"] = None
        return data

    lat = _as_number(data.get("lat_deg"))
    lon = _as_number(data.get("lon_deg"))
    if lat is None or lon is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": "catalog_ground_launch_site_incomplete",
                "message": (
                    "terrain-locked catalog launch site requires finite "
                    "lat_deg and lon_deg"
                ),
            },
        )
    ground_alt_m, provenance = _authoritative_ground_elevation(
        lat,
        lon,
        subject="launch_site",
    )
    data["alt_m"] = ground_alt_m
    data["altitudeMode"] = "ground"
    data["elevationProvenance"] = provenance
    return data


def _catalog_target_position_ned(
    target: Dict[str, Any],
    launch: Dict[str, Any],
) -> Optional[list[float]]:
    """Resolve the catalog target into the launch-origin NED frame.

    ``position_ned_m`` is the execution authority when authored.  The older
    range/cross/altitude triple is a firing-frame summary: downrange and
    cross-range must be rotated by the authored launch azimuth before becoming
    north/east.  Treating ``range_m`` as north was the Raj UI bug (a 67.29°
    east-of-north shot appeared due north).
    """

    exact = target.get("position_ned_m")
    if exact is not None:
        if (
            not isinstance(exact, (list, tuple))
            or len(exact) != 3
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                for value in exact
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "reason": "catalog_target_position_ned_invalid",
                    "message": (
                        "recommended_mission.target.position_ned_m must be "
                        "three finite [north, east, down] metres"
                    ),
                },
            )
        return [float(value) for value in exact]

    downrange = _as_number(target.get("range_m"))
    cross = _as_number(target.get("cross_m"))
    altitude = _as_number(target.get("altitude_m"))
    if downrange is None or cross is None or altitude is None:
        return None
    azimuth_deg = _as_number(launch.get("azimuth_deg")) or 0.0
    azimuth_rad = math.radians(azimuth_deg)
    north = downrange * math.cos(azimuth_rad) - cross * math.sin(azimuth_rad)
    east = downrange * math.sin(azimuth_rad) + cross * math.cos(azimuth_rad)
    return [north, east, -altitude]


def _catalog_geodetic_target(
    target: Dict[str, Any],
    acceptance: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Project an explicitly-authored absolute or terrain-locked target.

    A complete ``lat_deg/lon_deg/alt_m`` triple is an execution authority, not
    the display-only seed produced for legacy relative targets.  Partial
    authoring is rejected loudly so the compiler cannot silently fall back to
    a launch-relative target and move the physical destination when the launch
    altitude changes.
    """

    authored = {
        key: _as_number(target.get(key))
        for key in ("lat_deg", "lon_deg", "alt_m")
    }
    present = {key for key in authored if target.get(key) is not None}
    if not present:
        return None
    if present != set(authored) or any(value is None for value in authored.values()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": "catalog_geodetic_target_incomplete",
                "message": (
                    "recommended_mission.target absolute authority requires "
                    "finite lat_deg, lon_deg, and alt_m"
                ),
            },
        )

    lat = float(authored["lat_deg"])
    lon = float(authored["lon_deg"])
    altitude = float(authored["alt_m"])
    altitude_mode = _as_str(target.get("altitude_mode")) or "absolute"
    if altitude_mode not in {"ground", "absolute"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": "catalog_target_altitude_mode_invalid",
                "message": (
                    "recommended_mission.target.altitude_mode must be "
                    "'ground' or 'absolute'"
                ),
            },
        )
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"reason": "catalog_geodetic_target_coordinate_out_of_envelope"},
        )
    elevation_provenance = None
    if altitude_mode == "ground":
        ground_altitude, elevation_provenance = _authoritative_ground_elevation(
            lat,
            lon,
            subject="target",
        )
        if not math.isclose(altitude, ground_altitude, rel_tol=0.0, abs_tol=1.0e-6):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "reason": "catalog_ground_target_altitude_mismatch",
                    "authored_alt_msl_m": altitude,
                    "authoritative_alt_msl_m": ground_altitude,
                    "message": (
                        "terrain-locked catalog target altitude must equal the "
                        "installed authoritative DEM sample"
                    ),
                },
            )
        altitude = ground_altitude

    if not (
        _STATIONARY_TARGET_MIN_ALT_MSL_M
        <= altitude
        <= _STATIONARY_TARGET_MAX_ALT_MSL_M
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": "catalog_target_altitude_out_of_envelope",
                "target_alt_msl_m": altitude,
                "allowed_alt_msl_m": [
                    _STATIONARY_TARGET_MIN_ALT_MSL_M,
                    _STATIONARY_TARGET_MAX_ALT_MSL_M,
                ],
            },
        )

    acc = _as_dict(acceptance)
    cep_required_m = _as_number(acc.get("success_radius_m"))
    return {
        "type": "stationary",
        "lat_deg": lat,
        "lon_deg": lon,
        "alt_m": altitude,
        "altitudeMode": altitude_mode,
        "elevationProvenance": elevation_provenance,
        "facility": _as_str(target.get("facility")) or "",
        "radius_m": _as_number(target.get("radius_m")) or 0.0,
        "cep_m": (
            _as_number(target.get("cep_m"))
            if target.get("cep_m") is not None
            else (cep_required_m if cep_required_m is not None else 0.0)
        ),
        "tot_s": _as_number(target.get("tot_s")),
    }


def _derived_geodetic_target(
    target_relative: Dict[str, Any],
    site: object,
    acceptance: Dict[str, Any],
    *,
    position_ned: Optional[list[float]] = None,
) -> Optional[Dict[str, Any]]:
    """Derive a DISPLAY-ONLY geodetic target from a relative capability target.

    GEODETIC_TARGET_ECEF_MASTER_PLAN §7.2 — ``ned_to_geodetic`` of the FULL
    relative NED triple ``[range_m, cross_m, -altitude_m]`` anchored at the
    launch origin supplies the map latitude/longitude.  Its returned altitude
    is deliberately NOT a StationaryTargetSpec altitude: at long range a local
    tangent-plane point sits kilometres above the ellipsoid because of Earth
    curvature (Raj/BL5T1 yielded about 28.7 km).  ``altitude_m`` in the catalog
    is target height ABOVE the launch site, while StationaryTargetSpec.alt_m is
    absolute MSL, therefore the typed altitude is ``launch_msl + relative_up``.
    This datum conversion fixes the producer rather than clamping or relaxing
    the persistence schema. Returns ``None`` if the launch origin is incomplete
    (caller already gates on ``_site_is_complete``; this is defence-in-depth —
    no fabricated ``(0,0,0)`` anchor, plan A3). The catalog acceptance radius
    is projected only as the required CEP. It is never promoted to ``radius_m``
    because that field is the target's physical footprint and can terminate an
    airborne engagement at first sphere entry. The catalog's measured
    ``miss_m`` remains acceptance evidence, not target geometry.
    """
    site_d = _as_dict(site)
    lat0 = _as_number(site_d.get("lat_deg"))
    lon0 = _as_number(site_d.get("lon_deg"))
    alt0 = _as_number(site_d.get("alt_m"))
    if lat0 is None or lon0 is None or alt0 is None:
        return None

    downrange = _as_number(target_relative.get("range_m")) or 0.0
    cross = _as_number(target_relative.get("cross_m")) or 0.0
    altitude = _as_number(target_relative.get("altitude_m")) or 0.0

    from . import geodesy

    effective_position_ned = position_ned or [downrange, cross, -altitude]
    lat, lon, converted_alt_m = geodesy.ned_to_geodetic(
        tuple(effective_position_ned), lat0, lon0, alt0
    )
    target_alt_msl_m = (
        converted_alt_m if position_ned is not None else alt0 + altitude
    )
    if not (
        math.isfinite(target_alt_msl_m)
        and _STATIONARY_TARGET_MIN_ALT_MSL_M
        <= target_alt_msl_m
        <= _STATIONARY_TARGET_MAX_ALT_MSL_M
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": "catalog_target_altitude_out_of_envelope",
                "launch_alt_msl_m": alt0,
                "target_relative_altitude_m": altitude,
                "target_alt_msl_m": target_alt_msl_m,
                "allowed_alt_msl_m": [
                    _STATIONARY_TARGET_MIN_ALT_MSL_M,
                    _STATIONARY_TARGET_MAX_ALT_MSL_M,
                ],
            },
        )

    acc = _as_dict(acceptance)
    cep_required_m = _as_number(acc.get("success_radius_m"))
    # A clean StationaryTargetSpec (no extra provenance keys) so it round-trips
    # through the wizard's `extra="forbid"` SimulationScenarioDraft / StationaryTargetSpec
    # validation without a 422. Its "derived" nature is inferred structurally by
    # the run-builder (a geodetic target coexisting with `targetRelative`), not
    # carried as a field — so the seed never alters the run (plan A1 / step 5).
    return {
        "type": "stationary",
        "lat_deg": lat,
        "lon_deg": lon,
        "alt_m": target_alt_msl_m,
        "facility": "",
        "radius_m": 0.0,
        "cep_m": cep_required_m if cep_required_m is not None else 0.0,
        "tot_s": None,
    }


def _catalog_completeness(raw: Dict[str, Any]) -> scenarios.CatalogCompleteness:
    gaps = catalog_field_coverage.catalog_reference_direct_run_gaps(raw)
    return scenarios.CatalogCompleteness(ok=not gaps, gaps=gaps)


def _display_name(entry: Any, rocket_id: str) -> str:
    return rockets._load_display_name(entry.rocket_dir, rocket_id)


def _mission_class_from_stage_count(count: int) -> str:
    if count <= 1:
        return "single-stage"
    if count == 2:
        return "two-stage"
    return "multi-stage"


def _catalog_frame(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    geometry = _as_dict(raw.get("geometry"))
    length_m = _as_positive_number(geometry.get("length_m"))
    diameter_m = _as_positive_number(geometry.get("diameter_m"))
    if length_m is None or diameter_m is None:
        return None

    # Wall thickness is the ONLY frame scalar most catalog YAMLs (esp. the
    # ``_lite`` models) omit — ``geometry.wall_thickness_m`` is absent on
    # aim120_amraam_lite and friends. Pre-fix this site dropped the ENTIRE
    # frame when it was missing, so a locked catalog reference landed on
    # Page 1.2 with "No frame dimensions yet" even though length+diameter
    # were catalog-real. Mirror the Fork path's graceful default
    # (vehicles.py::_fork_seed_frame) — clamp a 2 mm structural default
    # below the body radius so the FrameSpec wall_under_radius invariant
    # can never reject the seed. The value stays editable on Page 1.2.
    wall_thickness_m = _as_positive_number(geometry.get("wall_thickness_m"))
    if wall_thickness_m is not None:
        wall_thickness_mm = wall_thickness_m * 1000.0
    else:
        radius_mm = diameter_m * 500.0
        wall_thickness_mm = min(_CATALOG_FRAME_DEFAULT_WALL_THICKNESS_MM, radius_mm * 0.8)

    frame: Dict[str, Any] = {
        "length_m": length_m,
        "diameter_m": diameter_m,
        "finenessRatio": length_m / diameter_m,
        "wallThicknessMm": wall_thickness_mm,
    }
    wing_set = _as_dict(geometry.get("wing_set"))
    if wing_set:
        frame["wingSet"] = dict(wing_set)
    return frame


def _derive_aero_preset(family: Optional[str], fin_location: Optional[str]) -> str:
    """Mirror web/src/composers/deriveAeroPreset.ts for catalog projections."""
    if family == "hypersonic_glide_vehicle":
        return "glide"
    if fin_location in {"canard", "both"}:
        return "tactical-canard"
    return "tactical-tail"


def _catalog_aerodynamics(raw: Dict[str, Any]) -> Dict[str, Any]:
    meta = _as_dict(raw.get("meta"))
    geometry = _as_dict(raw.get("geometry"))
    aero = _as_dict(raw.get("aero"))
    family = _as_str(meta.get("family"))
    fin_location = _as_str(geometry.get("fin_location_kind"))
    diameter_m = _as_positive_number(geometry.get("diameter_m"))
    if "enable_high_mach_corrections" not in aero:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "catalog_high_mach_policy_missing",
                "message": (
                    "aero.enable_high_mach_corrections must be explicitly "
                    "authored in the rocket catalog"
                ),
            },
        )
    high_mach = aero["enable_high_mach_corrections"]
    if not isinstance(high_mach, bool):
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "catalog_high_mach_policy_invalid",
                "message": (
                    "aero.enable_high_mach_corrections must be an explicit "
                    "boolean in the rocket catalog"
                ),
            },
        )
    return {
        "preset": _derive_aero_preset(family, fin_location),
        "csvFilename": None,
        "csvGrid": None,
        "aeroTableOverrides": None,
        "caMultiplier": 1.0,
        "enableHighMachCorrections": high_mach,
        "highMachConeHalfAngleDeg": 12.0,
        "stabilizationMode": "fin",
        "initialSpinRateRadS": 0.0,
        "spinBodyDiameterM": diameter_m if diameter_m is not None else 0.127,
        "spinMagnusCoefficient": 0.30,
        "spinRollingDampingCoefficient": -0.001,
    }


def _catalog_thermal() -> Dict[str, Any]:
    return {
        "enableAblation": False,
        "ablationMaterial": "carbon-carbon",
        "tpsThicknessMm": 5.0,
        "noseRadiusM": 0.05,
    }


def _catalog_stage_count(raw: Dict[str, Any]) -> int:
    stages = raw.get("stages")
    if isinstance(stages, list) and stages:
        return len(stages)
    return 1


def _stage_name(idx: int, stage: Dict[str, Any]) -> str:
    name = _as_str(stage.get("name")) or _as_str(stage.get("stage_id"))
    if name is not None:
        return name
    if idx == 1:
        return "Booster"
    if idx == 2:
        return "Sustainer"
    return f"Stage {idx}"


def _catalog_stages(raw: Dict[str, Any]) -> list[Dict[str, Any]]:
    yaml_stages = raw.get("stages")
    if not isinstance(yaml_stages, list) or not yaml_stages:
        yaml_stages = [{}]
    geometry = _as_dict(raw.get("geometry"))
    fin_config = _as_str(geometry.get("fin_config_type"))
    if fin_config not in {"X", "+"}:
        fin_config = "X"
    fin_location = _as_str(geometry.get("fin_location_kind"))
    if fin_location not in {"tail", "canard", "both"}:
        fin_location = "tail"
    fin_count = int(_as_positive_number(geometry.get("fin_count")) or 4)
    out: list[Dict[str, Any]] = []
    for zero_idx, raw_stage in enumerate(yaml_stages):
        idx = zero_idx + 1
        stage = _as_dict(raw_stage)
        stage_geometry = _as_dict(stage.get("geometry"))
        separation_device = _as_dict(stage.get("separation_device"))
        stage_fin_config = _as_str(stage_geometry.get("fin_config_type"))
        if stage_fin_config not in {"X", "+"}:
            stage_fin_config = fin_config
        stage_fin_location = _as_str(stage_geometry.get("fin_location_kind"))
        if stage_fin_location not in {"tail", "canard", "both"}:
            stage_fin_location = fin_location
        stage_fin_count = int(
            _as_positive_number(stage_geometry.get("fin_count")) or fin_count
        )
        item: Dict[str, Any] = {
            "index": idx,
            "name": _stage_name(idx, stage),
            "finConfig": stage_fin_config,
            "finCount": stage_fin_count,
            "finLocation": stage_fin_location,
            "finSetId": _as_str(stage_geometry.get("fin_set_id")),
            "separationDevice": (
                separation_device
                if zero_idx < len(yaml_stages) - 1 and separation_device
                else None
            ),
            "canardGeom": None,
            "propulsion": None,
            "role": _as_str(stage.get("role")),
            "separationMode": _as_str(stage.get("separation_mode")),
            "massProperties": _catalog_mass_properties(stage),
            "aerodynamics": None,
            "thermal": None,
            # UniversalSpec v2 stores represented-configuration geometry
            # under stages[].geometry. Reading stages[].length_m silently
            # returned None and made the UI replace Raj's 4.219/1.567 m
            # snapshots with an equal 2.1095/2.1095 m split.
            "length_m": _as_positive_number(stage_geometry.get("length_m")),
        }
        out.append(item)
    return out


def _inertia_triplet(value: object) -> Optional[tuple[float, float, float]]:
    if isinstance(value, dict):
        parts = (
            _as_positive_number(value.get("Ixx")),
            _as_positive_number(value.get("Iyy")),
            _as_positive_number(value.get("Izz")),
        )
    elif isinstance(value, (list, tuple)) and len(value) == 3:
        parts = tuple(_as_positive_number(v) for v in value)
    else:
        return None
    if any(v is None for v in parts):
        return None
    return (float(parts[0]), float(parts[1]), float(parts[2]))


def _first_vector_number(value: object) -> Optional[float]:
    if isinstance(value, (list, tuple)) and value:
        return _as_number(value[0])
    return _as_number(value)


def _catalog_mass_properties(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    mass = _as_dict(raw.get("mass"))
    dry_mass = _as_positive_number(mass.get("mass_dry_kg"))
    prop_mass = _as_number(mass.get("mass_propellant_kg"))
    dry_cg = _first_vector_number(mass.get("cg_dry_body_m"))
    dry_inertia = _inertia_triplet(mass.get("inertia_dry"))
    full_inertia = _inertia_triplet(mass.get("inertia_full"))
    if (
        dry_mass is None
        or prop_mass is None
        or prop_mass < 0.0
        or dry_cg is None
        or dry_cg < 0.0
        or dry_inertia is None
        or full_inertia is None
    ):
        return None

    wet_mass = dry_mass + prop_mass
    if wet_mass <= 0.0:
        return None
    wet_cg = resolve_full_cg_x(mass, fallback_dry_cg_x_m=dry_cg)

    return {
        "wet": {
            "mass_kg": wet_mass,
            "cg_x_m": wet_cg,
            "inertia_kgm2": list(full_inertia),
        },
        "dry": {
            "mass_kg": dry_mass,
            "cg_x_m": dry_cg,
            "inertia_kgm2": list(dry_inertia),
        },
    }


def _vehicle_draft(entry: Any, raw: Dict[str, Any], rocket_id: str) -> Dict[str, Any]:
    meta = _as_dict(raw.get("meta"))
    stage_count = _catalog_stage_count(raw)
    draft: Dict[str, Any] = {
        "name": _display_name(entry, rocket_id),
        "source": "clone",
        "cloneSource": rocket_id,
        # J-CAT-REF-AERO-LINEAGE (2026-06-29) — locked catalog references
        # are catalog-backed physics just like editable forks. Without this
        # explicit lineage the frontend's fresh scratch default survived the
        # scenario rehydrate and Page 1.5 hid the catalog CSV status panel.
        "physicsLineage": {
            "kind": "library-clone",
            "representativeId": rocket_id,
            "recordedAt": "",
        },
        "catalogScenarioMode": "reference",
        "missionClass": _mission_class_from_stage_count(stage_count),
        "stages": _catalog_stages(raw),
        "aerodynamics": _catalog_aerodynamics(raw),
        "thermal": _catalog_thermal(),
    }
    family = _as_str(meta.get("family"))
    if family is not None:
        draft["family"] = family
    frame = _catalog_frame(raw)
    if frame is not None:
        draft["frame"] = frame
    mass_properties = _catalog_mass_properties(raw)
    if mass_properties is not None:
        draft["massProperties"] = mass_properties
    return draft


def _mission_draft(
    raw: Dict[str, Any],
    rocket_id: str,
    mode: CatalogScenarioMode,
    completeness: scenarios.CatalogCompleteness,
) -> Dict[str, Any]:
    mission: Dict[str, Any] = {
        "sourceRocketId": rocket_id,
        "catalogScenarioMode": mode,
        "catalogCompleteness": completeness.model_dump(by_alias=True),
    }
    recommended = _as_dict(raw.get("recommended_mission"))
    if not recommended:
        return mission

    for source_key, draft_key in (
        ("status", "recommendedMissionStatus"),
        ("archetype", "missionArchetype"),
        ("regime", "missionType"),
    ):
        value = _as_str(recommended.get(source_key))
        if value is not None:
            mission[draft_key] = value

    launch = _as_dict(recommended.get("launch"))
    launch_mode = _as_str(launch.get("mode"))
    launcher_type = _as_str(launch.get("launcher_type"))
    launcher_config = _as_dict(launch.get("launcher_config"))
    # `launchMode` is a LaunchModeSpec OBJECT (SimulationScenarioDraft.launchMode), never a
    # bare string — emitting the string 422s POST /api/missions
    # ("Input should be a valid dictionary"). The launcher archetype belongs on
    # the launch MODE (SimulationScenarioLaunchModeSpec.launcher_type), NOT on launchSetup
    # (LaunchSetupSpec forbids it — extra_forbidden). The backend fills the
    # carrier/ship scalar defaults. Current air-launch recommendations carry
    # the complete verified release state; project every explicit scalar so a
    # locked catalog scenario opens Page 2.2 with no blank inputs.
    if launch_mode is not None or launcher_type is not None:
        launch_mode_obj: Dict[str, Any] = {"mode": launch_mode or "ground"}
        if launcher_type is not None:
            launch_mode_obj["launcher_type"] = launcher_type
        if launcher_config:
            launch_mode_obj["launcher_config"] = launcher_config
        if launch_mode == "air":
            for key in (
                "carrier_altitude_m",
                "carrier_speed_mps",
                "carrier_heading_deg",
                "carrier_pitch_deg",
                "carrier_bank_deg",
                "release_pitch_offset_deg",
                "release_heading_offset_deg",
                "release_separation_mps",
                "drop_delay_s",
            ):
                value = _as_number(launch.get(key))
                if value is not None:
                    launch_mode_obj[key] = value
        mission["launchMode"] = launch_mode_obj

    # launchSetup carries elevation (° from HORIZONTAL) + azimuth only
    # (LaunchSetupSpec). Both are REQUIRED by the persistence model, so emit
    # the block only when BOTH are present — a partial block would 422 with
    # "field required" (J-LAUNCH-ELEVATION-UNIFY).
    elevation = _as_number(launch.get("elevation_deg"))
    azimuth = _as_number(launch.get("azimuth_deg"))
    if elevation is not None and azimuth is not None:
        mission["launchSetup"] = {
            "elevation_deg": min(
                _LAUNCH_SETUP_MAX_ELEVATION_DEG,
                max(_LAUNCH_SETUP_MIN_ELEVATION_DEG, elevation),
            ),
            "azimuth_deg": azimuth,
        }
        aiming_offset = _as_number(launch.get("aiming_azimuth_offset_deg"))
        if aiming_offset is not None:
            mission["launchSetup"]["aiming_azimuth_offset_deg"] = aiming_offset

    site = launch.get("site")
    if _site_is_complete(site):
        mission["launchSite"] = _catalog_launch_site_draft(
            site,
            launch_mode=launch_mode,
        )

    target = _as_dict(recommended.get("target"))
    acceptance = _as_dict(recommended.get("acceptance"))
    geodetic_target = _catalog_geodetic_target(target, acceptance)
    target_position_ned = (
        None if geodetic_target is not None
        else _catalog_target_position_ned(target, launch)
    )
    target_relative: Dict[str, Any] = {}
    if geodetic_target is None:
        for key in ("range_m", "cross_m", "altitude_m"):
            value = target.get(key)
            if value is not None:
                target_relative[key] = value
    if target_relative:
        mission["targetRelative"] = target_relative
        # Rule #117 — persist the catalog's execution authority in the typed
        # SimulationScenarioDraft as well as the scenario-only relative marker. The
        # geodetic target below is a map/display seed and is not bit-identical
        # after a NED→geodetic→NED round trip.
    if target_position_ned is not None:
        mission["targetPose"] = {
            "position_ned": target_position_ned,
            "velocity_ned": [0.0, 0.0, 0.0],
            "acceleration_ned": [0.0, 0.0, 0.0],
            "moving": False,
        }
    if geodetic_target is not None:
        mission["target"] = geodetic_target
        mission["targetType"] = "stationary"
    elif target_relative or target_position_ned is not None:
        # J-CAT-LOCKED-SELECT (2026-06-11) — the catalog target is a FIXED
        # range/cross/altitude point ⇒ a `stationary` target. Project the
        # `targetType` (a valid SimulationScenarioDraft field) so Page 2.4 highlights the
        # recommended card on a locked reference; without it the page relied on
        # `reconcileTargetType`'s `mission.update`, which is a no-op while the
        # wizard is locked, so NO card showed selected.
        mission["targetType"] = "stationary"

    if acceptance:
        mission["recommendedMissionAcceptance"] = acceptance

    # GEODETIC_TARGET_ECEF_MASTER_PLAN §1.3 / §7.2 / §8.4 — seed a DERIVED
    # geodetic target so Stage 2.5 can render real coordinates (the §1.4
    # "missing catalog input" symptom). Latitude/longitude come from
    # `ned_to_geodetic` of the FULL relative triple [range, cross, -altitude]
    # anchored at the launch origin. The typed altitude is separately converted
    # from launch-relative up to absolute MSL; the tangent-plane geodetic
    # altitude is not an operator altitude and can be invalid at long range.
    # It is DISPLAY-ONLY and marked `derived`: the run path keeps consuming
    # `targetRelative` (plan A1) and the run-builder ignores a derived seed's
    # grading fields. No fabrication when the launch site is incomplete (A3) —
    # the seed is simply omitted (no synthetic zero coordinate).
    effective_site = mission.get("launchSite", site)
    if (
        target_relative or target_position_ned is not None
    ) and _site_is_complete(effective_site):
        seed = _derived_geodetic_target(
            target_relative,
            effective_site,
            acceptance,
            position_ned=target_position_ned if target.get("position_ned_m") is not None else None,
        )
        if seed is not None:
            mission["target"] = seed

    # J-CAT-LIVE — Stage 2.6/2.8/2.9 catalog enrichment so the locked wizard
    # shows catalog environment/constraints/success instead of UI seeds.
    ref = _reference_scenario(raw)
    environment = _project_environment(ref, recommended_launch=launch)
    if environment is not None:
        mission["environment"] = environment
    constraints = _project_constraints(ref)
    if constraints is not None:
        mission["constraints"] = constraints
    success_config = _project_success(
        ref,
        recommended_acceptance=acceptance,
    )
    if success_config is not None:
        mission["success"] = success_config
    return mission


def _project_guidance_program(
    guidance: Dict[str, Any],
) -> Optional[list[Dict[str, Any]]]:
    """Project the catalog guidance block → camelCase GuidanceSpec.program.

    J-GNC session 6. Prefers the catalog's ordered ``program`` (the canonical
    sequencing path the run wire + frontend consume); falls back to converting
    a legacy boost/coast/terminal map via the shared converter (Rule #23 — the
    SAME perPhaseToProgram logic the campaign + frontend use). Segments are
    emitted camelCase (``{lawId, guard, guardValue}``) to match the wizard's
    ``GuidanceSpec.program`` (``GuidancePhase``). Returns ``None`` when neither
    a program nor a per-phase map is present (an unguided ballistic ascent has
    no guidance to seed — honest absence, Rule #36).
    """
    program_raw = guidance.get("program")
    if isinstance(program_raw, list):
        segs: list[Dict[str, Any]] = []
        for item in program_raw:
            seg = _as_dict(item)
            law_id = _as_str(seg.get("law_id"))
            if law_id is None:
                continue
            projected = {
                "lawId": law_id,
                "guard": _as_str(seg.get("guard")) or "manual",
                "guardValue": _as_number(seg.get("guard_value")),
            }
            optional_fields = {
                "referenceEpoch": _as_str(seg.get("reference_epoch")),
                "preactivationPolicy": _as_str(seg.get("preactivation_policy")),
                "resetPolicy": _as_str(seg.get("reset_policy")),
                "guardDwellS": _as_number(seg.get("guard_dwell_s")),
                "handoffType": _as_str(seg.get("handoff_type")),
                "handoffDurationS": _as_number(seg.get("handoff_duration_s")),
                "handoffSlewRateMps3": _as_number(
                    seg.get("handoff_slew_rate_mps3")
                ),
            }
            projected.update(
                {key: value for key, value in optional_fields.items()
                 if value is not None}
            )
            segs.append(projected)
        return segs or None
    # Legacy catalog — convert the per-phase map (snake_case program) then map
    # to the camelCase draft shape.
    per_phase = {
        phase: guidance[phase]
        for phase in ("boost", "coast", "terminal")
        if _as_str(guidance.get(phase)) is not None
    }
    if not per_phase:
        return None
    snake_segs = perphase_to_program(per_phase)
    camel = [
        {"lawId": s["law_id"], "guard": s["guard"], "guardValue": s["guard_value"]}
        for s in snake_segs
    ]
    return camel or None


def _project_seeker(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Project the verified reference seeker choice into ``GncDraft``.

    The top-level ``seekers`` list is installed *vehicle hardware*, not proof
    that a particular GNC campaign enabled that hardware.  The old projector
    inferred ``enabled=true`` from mere physical presence and necessarily set
    ``config=null`` because the two schemas differ.  That manufactured an
    invalid draft and blocked Review for every such catalog.

    Runtime authority now belongs to ``reference_scenario.seeker``.  It must
    explicitly state whether the verified run enabled the seeker; an enabled
    entry must carry its complete run-wire config.  Absence leaves the optional
    GNC section absent/disabled while the physical seeker remains visible in
    the vehicle catalog.
    """
    reference = _as_dict(raw.get("reference_scenario"))
    authored = reference.get("seeker")
    if not isinstance(authored, dict):
        return None
    enabled = authored.get("enabled")
    if not isinstance(enabled, bool):
        return None
    if not enabled:
        return {"enabled": False, "config": None}
    config = authored.get("config")
    if not isinstance(config, dict) or not config:
        # Fail closed at the readiness boundary: an explicitly enabled but
        # incomplete reference remains visibly incomplete.
        return {"enabled": True, "config": None}
    out: Dict[str, Any] = {"enabled": True, "config": dict(config)}
    los_noise = authored.get("los_noise")
    if isinstance(los_noise, dict) and los_noise:
        out["losNoise"] = dict(los_noise)
    else:
        out["losNoise"] = None
    return out


def _project_actuator_model(recommended: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Project ``recommended_gnc.actuator_model`` → GncDraft.actuators.

    J-CAT-ACTUATOR-MODEL (2026-07-01). These values are the simulation
    actuator plant that paired with the verified allocator; when present they
    must land on the draft so read-only catalog inspection and direct scenario
    runs consume the same model. Absence stays honest absence: legacy catalogs
    keep the simulator's generic defaults rather than fabricating a per-rocket
    actuator model.
    """
    model = _as_dict(recommended.get("actuator_model"))
    if not model:
        return None

    fin = _as_dict(model.get("fin_servo_model"))
    tau = _as_number(fin.get("tau_servo_s"))
    dmax = _as_number(fin.get("delta_max_deg"))
    dmin = _as_number(fin.get("delta_min_deg"))
    rate = _as_number(fin.get("rate_max_dps"))
    has_full_fin_model = (
        tau is not None
        and tau > 0.0
        and dmax is not None
        and dmax > 0.0
        and dmin is not None
        and dmin < 0.0
        and rate is not None
        and rate > 0.0
    )
    rcs_config_raw = model.get("rcs_config")
    return {
        "hasTVC": model.get("has_tvc") is True,
        "hasRCS": model.get("has_rcs") is True,
        "rcsConfig": dict(rcs_config_raw) if isinstance(rcs_config_raw, dict) else None,
        "finServoModel": {
            "source": "catalog",
            "catalogRef": "recommended_gnc.actuator_model",
            "tauServoS": tau,
            "deltaMaxDeg": dmax,
            "deltaMinDeg": dmin,
            "rateMaxDps": rate,
        } if has_full_fin_model else None,
    }


def _gnc_draft(raw: Dict[str, Any], _rocket_id: str) -> Dict[str, Any]:
    recommended = _as_dict(raw.get("recommended_gnc"))
    draft: Dict[str, Any] = {
        "discreteCommands": default_gnc_discrete_commands(
            _catalog_stage_count(raw)
        ).model_dump(mode="json", by_alias=True)
    }
    # Seeker presence is independent of the recommended-stack verdict (a
    # tactical missile carries its seeker whether or not the GNC campaign
    # passed) — project it first, even when there is no recommended_gnc block.
    seeker = _project_seeker(raw)
    if seeker is not None:
        draft["seeker"] = seeker
    if not recommended:
        return draft

    gnc_mode = _as_str(recommended.get("gnc_mode"))
    if gnc_mode == "fused_reserve":
        # The TypeScript draft uses kebab-case while RunRequest uses
        # snake_case. Inline FRG params remain null: the catalog-native loader
        # consumes frg_gain_schedule/frg_guidance directly from the preset.
        draft["gncMode"] = "fused-reserve"
        draft["frgParams"] = None

    # J-GNC session 6 — the campaign writes a recommended_gnc block for every
    # RUNNABLE verdict {pass, partial, fail} (the stack was fired + graded).
    # Project the verified stack for ALL of them: a partial/fail still flew a
    # real, physics-compatible stack worth seeding. The honest verdict rides on
    # Scenario.catalogCompleteness/source metadata, not inside the strict
    # GncDraft payload (GncConfig uses extra="forbid").
    # Previously this bailed on partial/fail, silently dropping a verified
    # nav/control/allocation/guidance the operator could clone.
    nav = _as_str(recommended.get("navigation"))
    control = _as_str(recommended.get("control"))
    allocation = _as_str(recommended.get("allocation"))
    guidance = _as_dict(recommended.get("guidance"))
    if nav is not None:
        nav_draft = _default_persist_navigation(nav)
        # J-CAT-NAV-TUNING — project every verified navigation input, not just
        # Q/R.  Omitting the aiding/FDIR scalars made a catalog replay inherit
        # mutable server defaults while still presenting itself as locked.
        # onto the GncDraft.navigation slice so a locked catalog reference
        # replays at the EXACT tuning that produced its acceptance verdict
        # (bit-exact, Rule #18 + Rule #20). Keys land as `ekfQDiag` /
        # `ekfRDiag` (camelCase) to match the TS draft + the run-wire
        # surface (`NavigationParamsRequest.ekf_q_diag/.ekf_r_diag`).
        nav_tuning = _as_dict(recommended.get("navigation_tuning"))
        ekf_q = _project_float_list(nav_tuning.get("ekf_q_diag"))
        ekf_r = _project_float_list(nav_tuning.get("ekf_r_diag"))
        if ekf_q:
            nav_draft["ekfQDiag"] = ekf_q
        if ekf_r:
            nav_draft["ekfRDiag"] = ekf_r
        scalar_projection = {
            "ekf15_cov_floor_att_rad": "ekf15CovFloorAttRad",
            "ekf15_cov_floor_gyro_bias_rad_s": "ekf15CovFloorGyroBiasRadS",
            "ekf15_cov_floor_accel_bias_m_s2": "ekf15CovFloorAccelBiasMS2",
            "ekf15_velocity_attitude_aoa_tol_rad": "ekf15VelocityAttitudeAoaTolRad",
            "ekf15_velocity_attitude_min_speed_m_s": "ekf15VelocityAttitudeMinSpeedMS",
            "ekf15_gravity_leveling_accel_tol_m_s2": "ekf15GravityLevelingAccelTolMS2",
            "ekf15_gravity_leveling_sigma_m_s2": "ekf15GravityLevelingSigmaMS2",
            "ekf15_reacquire_att_sigma_rad": "ekf15ReacquireAttSigmaRad",
            "ekf15_reacquire_gyro_bias_sigma_rad_s": "ekf15ReacquireGyroBiasSigmaRadS",
            "ekf15_reacquire_rejection_accum_threshold": "ekf15ReacquireRejectionAccumThreshold",
            "ekf15_reacquire_rejection_decay": "ekf15ReacquireRejectionDecay",
        }
        for catalog_key, draft_key in scalar_projection.items():
            value = _as_number(nav_tuning.get(catalog_key))
            if value is not None:
                nav_draft[draft_key] = value
        draft["navigation"] = nav_draft
    if control is not None:
        control_draft = _default_persist_control(control)
        gain_table = _as_dict(recommended.get("control_gain_table"))
        control_tuning = _as_dict(recommended.get("control_tuning"))
        gain_schedule_enabled = _catalog_gain_schedule_mode(
            gain_table,
            control_tuning,
        )
        if gain_schedule_enabled is not None:
            control_draft["gainScheduleEnabled"] = gain_schedule_enabled
        # J-CAT-PID-MIGRATION (Rule #104) — project the sim-verified control
        # tuning as a controller-agnostic run-wire ``control_params``
        # passthrough. The campaign records ``recommended_gnc.control_tuning``
        # as verbatim ``ControlParams`` keys (for the PID catalog airframes the
        # roll-off recipe ``kp_roll/ki_roll/kd_roll/k_att_roll``; for other
        # controllers whatever tuning it flew). Landing it on
        # ``ControlSpec.params`` lets ``scenario_run_builder`` forward it to
        # ``RunRequest.control_params`` verbatim, so a locked catalog reference
        # replays the exact tuning that produced its acceptance verdict
        # (Rule #18 + Rule #20 + Rule #99). Without this the locked catalog UI
        # would show ``control: pid-cascade`` while the core silently flew the
        # PID defaults (roll loop winds up on a zero-roll-authority airframe →
        # departure — the exact J-CAT-RUNTIME-WIRE drift class).
        if control_tuning:
            control_draft["params"] = dict(control_tuning)
        draft["control"] = control_draft
    if allocation is not None:
        draft["allocation"] = {"backend": allocation}
    actuators = _project_actuator_model(recommended)
    if actuators is not None:
        draft["actuators"] = actuators
    program = _project_guidance_program(guidance)
    guidance_draft: Dict[str, Any] = {}
    if program is not None:
        guidance_draft["program"] = program
    # J-CAT-GUIDANCE-TUNING (2026-07-01) — scalar guidance tuning is catalog
    # data when it affects the verified trajectory. Project the snake_case
    # catalog block onto the camelCase GuidanceSpec so locked references show
    # real catalog values and the run builder can forward them to
    # guidance_params instead of falling through to mutable defaults.
    guidance_tuning = _as_dict(recommended.get("guidance_tuning"))
    for source_key, draft_key in (
        ("pn_gain", "pnGain"),
        ("accel_cmd_max", "accelCmdMax"),
        ("los_rate_filter_cutoff_hz", "losRateFilterCutoffHz"),
        ("optimal_pn_n_prime", "optimalPnNPrime"),
        ("cruise_altitude_m", "cruiseAltitudeM"),
        # J-AGM88-GLIDE-CATALOG-REPLAY — the campaign-derived equilibrium
        # glide slope is part of the verified trajectory. Omitting it here
        # made a locked catalog/UI replay fall back to GlideConfig's mutable
        # default even though recommended_gnc authored the exact L/D.
        ("lift_drag_ratio", "liftDragRatio"),
        ("boost_alt_hold_altitude_m", "boostAltHoldAltitudeM"),
        # J-M130-YAW-FIX (2026-07-04) — pn-biased impact-angle constraint +
        # bias-decay time constant reach the wire via GuidanceSpec camelCase.
        ("impact_angle_deg", "impactAngleDeg"),
        ("tau_bias_s", "tauBiasS"),
        # J-QABTHAH1-RADIAL-P90 — pn-biased attitude-realization authority.
        # These fields already exist on GuidanceSpec/GuidanceParams; project
        # the catalog values instead of silently reverting to C++ defaults.
        ("pn_biased_k_att_rad_per_mps2", "pnBiasedKAttRadPerMps2"),
        ("pn_biased_att_bias_limit_rad", "pnBiasedAttBiasLimitRad"),
        # J-QABTHAH1-BOOSTPID-WIRE (2026-07-09) — the boost-alt-hold PID gains +
        # output-saturation limit that the Qabthah1 acceptance record credits
        # for the HIT (kp=0.20, cmd_limit=5°). Previously NOT projected, so the
        # locked reference + Live-Lab run fell through to the C++ defaults and
        # the catalog's own verified numbers were unreachable (Rule #99 + #55 +
        # #36). Mirrors schemas.GuidanceParams.boost_alt_hold_{kp,ki,kd,
        # cmd_limit_rad}.
        ("boost_alt_hold_kp", "boostAltHoldKp"),
        ("boost_alt_hold_ki", "boostAltHoldKi"),
        ("boost_alt_hold_kd", "boostAltHoldKd"),
        ("boost_alt_hold_cmd_limit_rad", "boostAltHoldCmdLimitRad"),
        # J-QABTHAH1-BOOST-RATE-LOOP (2026-07-10) — inner pitch-rate damping
        # gain that quiets the Qabthah1 boost desaturation ring. Mirrors
        # schemas.GuidanceParams.boost_alt_hold_k_rate_damp (0 ⇒ inert).
        ("boost_alt_hold_k_rate_damp", "boostAltHoldKRateDamp"),
    ):
        number = _as_number(guidance_tuning.get(source_key))
        if number is not None:
            guidance_draft[draft_key] = number
    if (
        program is not None
        and any(seg.get("lawId") in _PN_GUIDANCE_LAWS for seg in program)
        and "pnGain" not in guidance_draft
    ):
        # Materialise the same C++/frontend canonical default used by a fresh
        # GuidanceSpec. A locked catalog projection must be runnable without a
        # second convenience fetch; otherwise a valid PN program reaches the
        # synchronous Live-Lab preflight with pnGain missing.
        guidance_draft["pnGain"] = _CANONICAL_PN_GAIN
    # J-QABTHAH1-BOOSTPID-WIRE — direct-fin routing is a bool (the M130
    # _altitude_autopilot literal path). `_as_number` would silently drop it,
    # so project it explicitly. Only forward an explicit True/False (absent ⇒
    # leave unset so the run wire keeps the safe cascade default, Rule #20).
    direct_fin = guidance_tuning.get("boost_alt_hold_direct_fin_output")
    if isinstance(direct_fin, bool):
        guidance_draft["boostAltHoldDirectFinOutput"] = direct_fin
    if guidance_draft:
        draft["guidance"] = guidance_draft
    # J-CAT-LIVE — Stage 3 catalog enrichment (numeric tuning + sensor suite)
    # so the locked wizard shows catalog values instead of card defaults.
    ref = _reference_scenario(raw)
    tuning = _project_tuning(ref)
    if tuning is not None:
        draft["tuning"] = tuning
    sensors = _project_sensors(ref)
    if sensors is not None:
        draft["sensors"] = sensors
    return draft


def _reference_scenario(raw: Dict[str, Any]) -> Dict[str, Any]:
    """J-CAT-LIVE — the hand-authored, sim-verified `reference_scenario`
    catalog block (Stage 2.6/2.8/2.9 + Stage 3 tuning/sensors + Stage 4 sim
    policy). Absent ⇒ empty dict (the rocket carries no reference scenario
    yet; the draft projectors below simply emit nothing for it)."""
    return _as_dict(raw.get("reference_scenario"))


def authored_end_time_s(rocket_id: Optional[str]) -> Optional[float]:
    """J-CAT-SIM-HORIZON — return the catalog-authored simulation horizon
    for a rocket id, or ``None`` when the id is unknown / carries no authored
    horizon.

    Authority precedence matches ``_sim_draft`` exactly:
      1. ``reference_scenario.sim_policy.end_time_s``;
      2. ``recommended_mission.simulation.duration_s``.

    This is the AUTHORITATIVE minimum run duration for a catalog reference:
    the flight is only sim-verified (HIT graded, acceptance measured) when the
    6-DOF runs to this horizon. A run truncated below it reports a physically
    meaningless mid-flight state (Qabthah1 needs 55 s — a run clipped at 20-30 s
    reports a false MISS at apogee-return before the round reaches the target).

    Fail-safe by design (Rule #13 fail-loud is inverted here on PURPOSE): a
    lookup miss returns ``None`` so a non-catalog / custom / from-scratch preset
    keeps the caller's generic floor instead of raising — the horizon floor is a
    catalog-only safety net, never a hard requirement on arbitrary presets."""
    if not rocket_id:
        return None
    try:
        _entry, raw = _catalog_raw_or_404(rocket_id)
    except HTTPException:
        return None
    sim_policy = _as_dict(_reference_scenario(raw).get("sim_policy"))
    end_time_s = _as_number(sim_policy.get("end_time_s"))
    if end_time_s is not None:
        return end_time_s
    recommended = _as_dict(raw.get("recommended_mission"))
    recommended_sim = _as_dict(recommended.get("simulation"))
    return _as_number(recommended_sim.get("duration_s"))


def _sim_draft(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Project `reference_scenario.sim_policy` → Stage-4 sim draft.

    This is the ONE reference block that changes the locked preset-only run
    (`scenario_run_builder._apply_sim_draft` reads
    `config.{dt_s,end_time_s,history_min_dt}` +
    `runOverrides.successRadiusM`). The numerical integrator is deliberately
    excluded: it is system/operator run policy, never rocket-catalog physics.
    Absent ⇒ None (server simulation defaults win)."""
    ref = _reference_scenario(raw)
    sim_policy = _as_dict(ref.get("sim_policy"))
    recommended = _as_dict(raw.get("recommended_mission"))
    recommended_sim = _as_dict(recommended.get("simulation"))
    recommended_acceptance = _as_dict(recommended.get("acceptance"))
    if not sim_policy and not recommended_sim and not recommended_acceptance:
        return None
    config: Dict[str, Any] = {}
    for src, dst in (
        ("dt_s", "dt_s"),
        ("end_time_s", "end_time_s"),
        ("history_min_dt", "history_min_dt"),
    ):
        value = _as_number(sim_policy.get(src))
        if value is not None:
            config[dst] = value
    # Campaign-authored simulation inputs are the fallback for catalogs that
    # have a recommended_mission but no older reference_scenario block.  An
    # explicit reference_scenario remains authoritative when both exist.
    if "dt_s" not in config:
        value = _as_number(recommended_sim.get("dt_s"))
        if value is not None:
            config["dt_s"] = value
    if "end_time_s" not in config:
        value = _as_number(recommended_sim.get("duration_s"))
        if value is not None:
            config["end_time_s"] = value
    if "history_min_dt" not in config:
        value = _as_number(recommended_sim.get("history_min_dt_s"))
        if value is not None:
            config["history_min_dt"] = value
    if not config:
        return None
    draft: Dict[str, Any] = {"config": config}
    # The success radius rides in runOverrides so the locked run scores the
    # same CEP the reference acceptance was graded against.
    success = _as_dict(_as_dict(ref.get("success")).get("success"))
    success_radius = _as_number(success.get("miss_distance_m"))
    if success_radius is None:
        success_radius = _as_number(
            recommended_acceptance.get("success_radius_m")
        )
    if success_radius is not None:
        draft["runOverrides"] = {"successRadiusM": success_radius}
    return draft


def _project_environment(
    ref: Dict[str, Any],
    *,
    recommended_launch: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    env = _as_dict(ref.get("environment"))
    recommended_launch = _as_dict(recommended_launch)
    recommended_profile_id = _as_str(
        recommended_launch.get("atmosphere_profile_id")
    )
    if not env and recommended_profile_id is None:
        return None
    out: Dict[str, Any] = {}
    atmosphere = _as_str(env.get("atmosphere"))
    if atmosphere is not None:
        out["atmosphere"] = atmosphere
    # J-CAT-ATMOSPHERE-MATCH (Rule #101 / Rule #16) — the catalog GNC tuning +
    # acceptance numbers are sim-verified through the analytical US-Standard-1976
    # column: the design path (`scenario_run_builder.build_run_request`) sends
    # ``atmosphere_profile_id=None``, which the server maps bit-identically to
    # ``isa_standard`` (zero wind). The operator-facing run resolves its
    # climatology in ``buildSharedRunContext``: an explicit
    # ``env.atmosphereProfileId`` wins, else it AUTO-DERIVES an MSIS band (with
    # embedded climatological wind) from the launch latitude. Pre-fix the catalog
    # never emitted the profile, so the operator silently flew a windy MSIS band
    # the catalog was NEVER graded against → the advertised "hit" did not
    # reproduce (the design used windless ISA; the operator flew tropical/midlat
    # wind). Emit the catalog's verified climatology so design == operator: an
    # authored ``atmosphere_profile_id`` wins; else the legacy ``atmosphere:
    # isa`` + calm ``wind_layers: []`` reference maps to ``isa_standard``.
    profile_id = _as_str(env.get("atmosphere_profile_id"))
    if profile_id is None:
        profile_id = recommended_profile_id
    if profile_id is None and atmosphere == "isa":
        profile_id = "isa_standard"
    if profile_id is not None:
        out["atmosphereProfileId"] = profile_id
    for src, dst in (
        ("surface_temp_c", "surface_temp_c"),
        ("surface_pressure_hpa", "surface_pressure_hpa"),
        ("humidity_pct", "humidityPct"),
    ):
        value = _as_number(env.get(src))
        if value is not None:
            out[dst] = value
    layers = env.get("wind_layers")
    # An explicit empty list is meaningful (calm reference), so emit it.
    if isinstance(layers, list):
        out["windLayers"] = [dict(layer) for layer in layers if isinstance(layer, dict)]
    return out or None


def _project_constraints(ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    con = _as_dict(ref.get("constraints"))
    if not con:
        return None
    out: Dict[str, Any] = {}
    geo = _as_dict(con.get("geofence"))
    if geo:
        out["geofence"] = {
            k: _as_number(geo.get(k))
            for k in ("max_range_km", "max_altitude_m", "lateral_bound_km")
            if _as_number(geo.get(k)) is not None
        }
    max_g = _as_number(con.get("max_g"))
    if max_g is not None:
        out["maxG"] = max_g
    max_q = _as_number(con.get("max_q_pa"))
    if max_q is not None:
        out["max_q_pa"] = max_q
    return out or None


def _project_success(
    ref: Dict[str, Any],
    *,
    recommended_acceptance: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    sa = _as_dict(ref.get("success"))
    recommended_acceptance = _as_dict(recommended_acceptance)
    recommended_radius_m = _as_number(
        recommended_acceptance.get("success_radius_m")
    )
    if not sa and recommended_radius_m is None:
        return None
    out: Dict[str, Any] = {}
    success = _as_dict(sa.get("success"))
    if success:
        out["success"] = {
            k: _as_number(success.get(k))
            for k in ("miss_distance_m", "time_of_flight_s", "min_terminal_velocity_mps")
            if _as_number(success.get(k)) is not None
        }
    if recommended_radius_m is not None:
        out.setdefault("success", {}).setdefault(
            "miss_distance_m",
            recommended_radius_m,
        )
    # Recovery zone — operations-planning record (Page 2.8 recoveryHint: saved
    # to the mission file, NOT a simulation input). Project the catalog's
    # explicit zone so a locked reference shows real coordinates instead of the
    # wizard's fabricated 0/0/100 fallback.
    recovery = _as_dict(sa.get("recovery_zone"))
    if recovery:
        zone: Dict[str, Any] = {}
        for key in ("lat_deg", "lon_deg", "radius_m"):
            value = _as_number(recovery.get(key))
            if value is not None:
                zone[key] = value
        if zone:
            out["recoveryZone"] = zone
    return out or None


def _project_tuning(ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tuning = _as_dict(ref.get("tuning"))
    if not tuning:
        return None
    out = {k: _as_number(v) for k, v in tuning.items() if _as_number(v) is not None}
    return out or None


def _project_sensors(ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    sensors = _as_dict(ref.get("sensors"))
    if not sensors:
        return None
    out: Dict[str, Any] = {}
    mode = _as_str(sensors.get("mode"))
    if mode is not None:
        out["mode"] = mode
    # Per-sensor datasheet part references (Stage 3.1 `library` mode). The
    # catalog names a real chip per sensor (e.g. imu: bmi088); project the
    # `chip_ref` so the chip pickers pre-select the rocket's actual parts
    # instead of empty '— none —' dropdowns (Rule #36 — real, not fabricated).
    for kind in ("imu", "baro", "mag", "gps"):
        cfg = _as_dict(sensors.get(kind))
        if not cfg:
            continue
        chip_ref = _as_str(cfg.get("chip_ref"))
        if chip_ref is not None:
            out[kind] = {"chipRef": chip_ref}
    noise = _as_dict(sensors.get("noise_multipliers"))
    per_phase = _as_dict(sensors.get("per_phase"))
    # Nothing beyond chip refs / mode authored → project just those (a valid
    # partial: the frontend seeds a complete default suite on first edit). Only
    # densify once the catalog actually authors an aiding schedule or noise map.
    if not noise and not per_phase:
        return out or None
    # DENSIFY (J-GNC-SENSOR-DENSIFY 2026-07-01). A projected sensor suite MUST
    # carry EVERY canonical kind in ``noiseMultipliers`` and EVERY phase×kind in
    # ``perPhase``, or the run-time ``SensorsConfig`` validator 422s ("must list
    # every sensor"). Qabthah1 authored only ``noise_multipliers: {imu: 1.0}``;
    # the pre-fix projection copied that verbatim, so every GNC Live-Lab compare
    # 422'd on the partial spec. Fill each missing noise → nominal 1.0 (identity,
    # not fabrication — Rule #36) and each missing phase/kind → the canonical
    # aiding schedule (Rule #14 / #23), matching how the frontend densifier and
    # ``gnc_config.default_sensors`` behave.
    out["noiseMultipliers"] = {}
    for kind in SENSOR_KINDS:
        authored = _as_number(noise.get(kind))
        out["noiseMultipliers"][kind] = (
            authored if authored is not None else _NOMINAL_NOISE_MULTIPLIER
        )
    out["perPhase"] = {}
    for phase in SENSOR_PHASES:
        row = _as_dict(per_phase.get(phase))
        out["perPhase"][phase] = {
            kind: (bool(row[kind]) if kind in row else _DEFAULT_SENSOR_PER_PHASE[phase][kind])
            for kind in SENSOR_KINDS
        }
    return out


def build_catalog_scenario(
    rocket_id: str,
    body: CatalogScenarioCreate,
) -> scenarios.Scenario:
    entry, raw = _catalog_raw_or_404(rocket_id)
    completeness = _catalog_completeness(raw)
    now = scenarios._now()
    kind: scenarios.ScenarioKind = (
        "catalog-reference" if body.mode == "reference" else "catalog-customized"
    )
    display_name = _display_name(entry, rocket_id)
    default_name = (
        f"{display_name} catalog reference"
        if body.mode == "reference"
        else f"{display_name} custom scenario"
    )
    vehicle = _vehicle_draft(entry, raw, rocket_id)
    vehicle["catalogScenarioMode"] = body.mode
    return scenarios.Scenario(
        id=str(uuid.uuid4()),
        name=(body.name or default_name).strip() or default_name,
        notes="",
        kind=kind,
        source_rocket_id=rocket_id,
        source_vehicle_id=None,
        parent_scenario_id=None,
        locked=body.mode == "reference",
        catalog_completeness=completeness,
        vehicle_draft=vehicle,
        mission_draft=_mission_draft(raw, rocket_id, body.mode, completeness),
        gnc_draft=_gnc_draft(raw, rocket_id),
        sim_draft=_sim_draft(raw),
        created_at=now,
        updated_at=now,
        last_run_id=None,
    )


def hydrate_catalog_reference(
    record: "scenarios.Scenario",
) -> "scenarios.Scenario":
    """J-CAT-LIVE (ROCKET_CATALOG_LIVE_SCENARIO_PLAN §2.2/§3.1) — rebuild a
    catalog-reference scenario's drafts LIVE from the rocket data folder.

    A ``catalog-reference`` record persists IDENTITY ONLY (id / name /
    source_rocket_id / kind / locked / timestamps); the drafts are a live
    projection of ``web/public/data/rocket_models/<id>/`` rebuilt on every
    read so a catalog update (retune, new campaign block) is visible at the
    very next open — no stored copy ever goes stale. Records persisted
    BEFORE this change still carry copied drafts: they are deliberately
    ignored here (read-over, plan §3.2) — the rocket folder wins.

    Fail-loud (Rule #13): a deleted/renamed catalog rocket raises HTTP 409
    ``source_rocket_missing`` instead of returning empty drafts silently.
    """
    rocket_id = record.source_rocket_id
    if record.kind != "catalog-reference" or not rocket_id:
        return record
    try:
        entry, raw = _catalog_raw_or_404(rocket_id)
    except HTTPException as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "source_rocket_missing",
                "id": record.id,
                "rocket_id": rocket_id,
                "message": (
                    f"catalog rocket '{rocket_id}' is missing from the "
                    "catalog; this catalog-reference scenario is a live "
                    "projection of that rocket's data folder and cannot "
                    "be hydrated."
                ),
            },
        ) from exc
    completeness = _catalog_completeness(raw)
    vehicle = _vehicle_draft(entry, raw, rocket_id)
    vehicle["catalogScenarioMode"] = "reference"
    return record.model_copy(
        update={
            "vehicle_draft": vehicle,
            "mission_draft": _mission_draft(
                raw, rocket_id, "reference", completeness),
            "gnc_draft": _gnc_draft(raw, rocket_id),
            "sim_draft": _sim_draft(raw),
            "catalog_completeness": completeness,
        }
    )


@router.post(
    "/from-catalog/{rocket_id}",
    response_model=scenarios.Scenario,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
)
def create_from_catalog(
    rocket_id: str,
    body: CatalogScenarioCreate,
) -> scenarios.Scenario:
    """Create a durable catalog scenario.

    J-CAT-LIVE (plan §3.1) — for the locked ``reference`` mode the persisted
    row is IDENTITY ONLY (empty drafts): the drafts in the 201 response (and
    in every later GET) are a live projection of the rocket data folder, so
    the stored record can never go stale against the catalog. The editable
    ``customize`` mode keeps storing its drafts — it is an explicit fork
    whose divergence from the catalog is intended.
    """
    record = build_catalog_scenario(rocket_id, body)
    if record.kind == "catalog-reference":
        thin = record.model_copy(
            update={
                "vehicle_draft": {},
                "mission_draft": {},
                "gnc_draft": {},
                "sim_draft": None,
            }
        )
        scenarios._store_server_scenario(thin)
        return record
    return scenarios._store_server_scenario(record)
