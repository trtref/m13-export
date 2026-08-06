"""Build RunRequest payloads from persisted scenarios.

J-CAT-SCEN.5 moves ``POST /api/scenarios/{id}/run`` from an honest stub to
the real run pipeline. This module is deliberately pure: it reads the saved
scenario drafts, maps only fields with an explicit backend consumer, and lets
``RunRequest`` perform final validation.

Catalog-reference scenarios are stricter than editable scenarios. A locked
reference is a catalog truth pointer, so it dispatches from the catalog preset
only; it does not invent draft overrides from partial catalog rows.

@req SR-GUI-REF-CONTRACT-003
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, Optional, Sequence

from fastapi import HTTPException
from pydantic import ValidationError

from ._run_vehicle_binding import project_vehicle_stages_to_overrides
from . import geodesy
from .earth_model_policy import DEFAULT_INTEGRATION_FRAME
from .gnc_config import GuidanceConfig
from .launch_azimuth import physical_launch_heading_deg
from .schemas import GuidanceParams, RunRequest
from .vehicles import StageSpec

if TYPE_CHECKING:
    from .reference_trajectory import CatalogReferenceRunAuthority


_MISSING = object()
_SENSOR_KINDS = ("imu", "baro", "gps", "mag")
_SENSOR_PHASES = ("boost", "coast", "terminal")
_SENSOR_NOISE_DEFAULTS = {
    "imu": 1.0,
    "baro": 1.0,
    "gps": 1.0,
    "mag": 1.0,
}
_SURFACE_OVERRIDE_FORBIDDEN_ATMOSPHERE_PROFILES = frozenset(
    {"m397_hl2t16_legacy", "raj_v4_bl5t1_legacy"}
)


@dataclass(frozen=True)
class _CatalogNativeCompilation:
    payload: Dict[str, Any]
    authority: Optional["CatalogReferenceRunAuthority"] = None
    target_bound: bool = False


def build_run_request(scenario: Any) -> RunRequest:
    """Return the canonical ``RunRequest`` for a stored scenario.

    Raises ``HTTPException`` with a structured reason when a scenario cannot be
    run honestly (for example, an incomplete catalog reference or a geodetic
    target that has no backend-side projection in this module yet).
    """

    if scenario.kind == "catalog-reference" and scenario.locked:
        return _build_locked_catalog_reference(scenario)
    if _is_unmodified_catalog_fork(scenario):
        # Rule #117 — a freshly-created fork is a copy-on-write view of the
        # catalog, not a request to materialize every displayed field as an
        # override. Compile it through the catalog-native path until the first
        # actual draft difference. This keeps catalog-sized values outside
        # narrower authoring envelopes (and avoids floating-point drift from
        # rebuilding equivalent mass/geometry overrides).
        return _build_locked_catalog_reference(scenario)
    return _build_editable_scenario(scenario)


def _is_unmodified_catalog_fork(scenario: Any) -> bool:
    """Return true only when every executable draft still equals live catalog.

    The comparison is deliberately whole-draft and fail-closed: a newly-added
    field cannot be silently omitted from the dirty check. Any operator edit
    transfers authority to the editable compiler; catalog updates also make an
    already-saved fork diverge, preserving its snapshot semantics.
    """

    if (
        scenario.kind != "catalog-customized"
        or scenario.locked
        or not scenario.source_rocket_id
    ):
        return False
    from . import catalog_scenarios

    baseline = catalog_scenarios.build_catalog_scenario(
        scenario.source_rocket_id,
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )
    return all(
        current == expected
        for current, expected in (
            (scenario.vehicle_draft, baseline.vehicle_draft),
            (scenario.mission_draft, baseline.mission_draft),
            (scenario.gnc_draft, baseline.gnc_draft),
            (scenario.sim_draft, baseline.sim_draft),
        )
    )


def _build_locked_catalog_reference(scenario: Any) -> RunRequest:
    compiled = _compile_catalog_native(scenario)
    return _run_request_from_payload(
        compiled.payload,
        scenario.id,
        authority=compiled.authority,
        target_bound=compiled.target_bound,
    )


def _catalog_native_payload(
    scenario: Any, *, enforce_completeness: bool = True
) -> Dict[str, Any]:
    """Return catalog-native effective fields for audits and diagnostics."""

    return _compile_catalog_native(
        scenario,
        enforce_completeness=enforce_completeness,
    ).payload


def _compile_catalog_native(
    scenario: Any, *, enforce_completeness: bool = True
) -> _CatalogNativeCompilation:
    completeness = scenario.catalog_completeness
    if enforce_completeness and completeness is not None and not completeness.ok:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "catalog_reference_incomplete",
                "id": scenario.id,
                "gaps": list(completeness.gaps),
            },
        )
    preset = _scenario_preset(scenario)
    if not preset:
        raise HTTPException(
            status_code=422,
            detail={"reason": "scenario_missing_preset", "id": scenario.id},
        )
    payload: Dict[str, Any] = {"preset": preset}
    if scenario.source_vehicle_id:
        payload["vehicle_id"] = scenario.source_vehicle_id
    _apply_sim_draft(payload, _as_mapping(scenario.sim_draft))
    _apply_catalog_vehicle_policy(payload, _as_mapping(scenario.vehicle_draft))
    # J-CAT-RUNTIME-WIRE — the preset supplies the airframe/aero/propulsion,
    # but the LAUNCH geometry (elevation/azimuth/site), the TARGET, and the GNC
    # config (guidance program + sensors) are catalog run-time parameters that
    # are NOT baked into the C++ preset. Without wiring them the locked run fell
    # back to the RunRequest defaults (launch_pitch_deg=90 → vertical lob, no
    # target) instead of the catalog's validated engagement (e.g. 20° → 3 km).
    # The relative target is projected by `_target_pose_from_mission` (no
    # geodetic 422). Vehicle draft is intentionally NOT applied — for a locked
    # reference the preset is the airframe truth.
    _apply_mission_draft(payload, _as_mapping(scenario.mission_draft))
    _apply_gnc_draft(payload, _as_mapping(scenario.gnc_draft))
    authority = _bind_catalog_reference_authority(payload, preset, scenario.id)
    return _CatalogNativeCompilation(
        payload=payload,
        authority=authority,
        target_bound=authority is not None,
    )


def _bind_catalog_reference_authority(
    payload: Dict[str, Any],
    preset: str,
    scenario_id: str,
) -> Optional["CatalogReferenceRunAuthority"]:
    """Replace display geodesy with a sealed raw-HAE execution authority."""

    from . import reference_trajectory

    target_geodetic = payload.get("target_geodetic")
    if not isinstance(target_geodetic, Mapping):
        return None
    launch_latitude_deg = _number_or_none(payload.get("launch_latitude_deg"))
    launch_longitude_deg = _number_or_none(payload.get("launch_longitude_deg"))
    launch_altitude_m = _number_or_none(payload.get("launch_altitude_m"))
    target_latitude_deg = _number_or_none(target_geodetic.get("lat_deg"))
    target_longitude_deg = _number_or_none(target_geodetic.get("lon_deg"))
    target_altitude_m = _number_or_none(target_geodetic.get("altitude_m"))
    if None in (
        launch_latitude_deg,
        launch_longitude_deg,
        launch_altitude_m,
        target_latitude_deg,
        target_longitude_deg,
        target_altitude_m,
    ):
        return None
    assert launch_latitude_deg is not None
    assert launch_longitude_deg is not None
    assert launch_altitude_m is not None
    assert target_latitude_deg is not None
    assert target_longitude_deg is not None
    assert target_altitude_m is not None

    try:
        authority = reference_trajectory.load_catalog_reference_run_authority(
            preset,
            atmosphere_profile_id=_string_or_none(
                payload.get("atmosphere_profile_id")
            ),
            launch_latitude_deg=launch_latitude_deg,
            launch_longitude_deg=launch_longitude_deg,
            launch_altitude_m=launch_altitude_m,
            target_latitude_deg=target_latitude_deg,
            target_longitude_deg=target_longitude_deg,
            target_altitude_m=target_altitude_m,
        )
    except reference_trajectory.ReferenceTrajectoryError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "catalog_reference_authority_invalid",
                "id": scenario_id,
                "message": str(exc),
            },
        ) from exc
    if authority is None:
        return None

    def require_close(key: str, expected: float) -> None:
        actual = _number_or_none(payload.get(key))
        if actual is None or abs(actual - expected) > 1.0e-9:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "catalog_reference_authority_mismatch",
                    "id": scenario_id,
                    "field": key,
                    "expected": expected,
                    "actual": payload.get(key),
                    "caseId": authority.case_id,
                    "artifactSha256": authority.artifact_sha256,
                },
            )

    require_close("launch_latitude_deg", authority.launch_latitude_deg)
    require_close("launch_longitude_deg", authority.launch_longitude_deg)
    require_close("launch_altitude_m", authority.launch_altitude_m)

    def require_target_close(key: str, expected: float) -> None:
        actual = _number_or_none(target_geodetic.get(key))
        if actual is None or abs(actual - expected) > 1.0e-9:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "catalog_reference_authority_mismatch",
                    "id": scenario_id,
                    "field": f"target_geodetic.{key}",
                    "expected": expected,
                    "actual": target_geodetic.get(key),
                    "caseId": authority.case_id,
                    "artifactSha256": authority.artifact_sha256,
                },
            )

    require_target_close("lat_deg", authority.target_latitude_deg)
    require_target_close("lon_deg", authority.target_longitude_deg)
    require_target_close("altitude_m", authority.target_altitude_m)
    if target_geodetic.get("is_ground_surface") is not False:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "catalog_reference_authority_mismatch",
                "id": scenario_id,
                "field": "target_geodetic.is_ground_surface",
                "message": "sealed legacy target is an absolute raw-HAE point",
                "caseId": authority.case_id,
                "artifactSha256": authority.artifact_sha256,
            },
        )

    payload.pop("target_geodetic", None)
    payload["target_pose"] = {
        "position_ned": list(authority.target_position_ned_m),
        "velocity_ned": list(target_geodetic.get("velocity_ned", (0.0, 0.0, 0.0))),
        "acceleration_ned": list(
            target_geodetic.get("acceleration_ned", (0.0, 0.0, 0.0))
        ),
        "moving": bool(target_geodetic.get("moving", False)),
        "maneuver_kind": target_geodetic.get("maneuver_kind", "constant"),
        "maneuver_freq_rad_s": target_geodetic.get(
            "maneuver_freq_rad_s", 0.0
        ),
    }
    payload["launch_altitude_hae_m"] = authority.launch_altitude_hae_m
    return authority


def _apply_catalog_vehicle_policy(
    payload: Dict[str, Any], vehicle: Mapping[str, Any]
) -> None:
    """Forward catalog policies that are not baked into the native preset."""

    aerodynamics = _as_mapping(_pick(vehicle, "aerodynamics"))
    high_mach = _pick(
        aerodynamics,
        "enableHighMachCorrections",
        "enable_high_mach_corrections",
    )
    if isinstance(high_mach, bool):
        payload["enable_high_mach_corrections"] = high_mach
    _set_number(
        payload,
        "high_mach_cone_half_angle_deg",
        _pick(
            aerodynamics,
            "highMachConeHalfAngleDeg",
            "high_mach_cone_half_angle_deg",
        ),
    )


def _build_editable_scenario(scenario: Any) -> RunRequest:
    if scenario.kind == "catalog-customized" and scenario.source_rocket_id:
        return _build_catalog_fork_request(scenario)
    payload = _editable_payload(scenario)
    return _run_request_from_payload(payload, scenario.id)


def _editable_payload(scenario: Any) -> Dict[str, Any]:
    preset = _scenario_preset(scenario)
    if not preset:
        raise HTTPException(
            status_code=422,
            detail={"reason": "scenario_missing_preset", "id": scenario.id},
        )

    payload: Dict[str, Any] = {"preset": preset}
    if scenario.source_vehicle_id:
        payload["vehicle_id"] = scenario.source_vehicle_id
    vehicle = _as_mapping(scenario.vehicle_draft)
    mission = _as_mapping(scenario.mission_draft)
    gnc = _as_mapping(scenario.gnc_draft)
    sim = _as_mapping(scenario.sim_draft)

    _apply_sim_draft(payload, sim)
    _apply_vehicle_draft(payload, vehicle)
    _apply_mission_draft(payload, mission)
    _apply_gnc_draft(payload, gnc)

    return payload


def _build_catalog_fork_request(scenario: Any) -> RunRequest:
    """Overlay only operator-authored differences onto catalog-native physics.

    The complete editable projection is used solely as a field-difference
    detector. Unchanged materialized geometry/mass/stage fields never enter the
    final payload, so a single high-Mach edit cannot perturb mass arithmetic or
    trigger validation on unrelated catalog-sized values.
    """

    from . import catalog_scenarios

    baseline = catalog_scenarios.build_catalog_scenario(
        scenario.source_rocket_id,
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )
    # An editable fork may repair catalog completeness gaps. The final
    # RunRequest validator remains authoritative; only a locked reference is
    # rejected solely because its catalog completeness record is false.
    compiled = _compile_catalog_native(baseline, enforce_completeness=False)
    payload = compiled.payload
    baseline_materialized = _editable_payload(baseline)
    current_materialized = _editable_payload(scenario)
    changed_keys: set[str] = set()
    for key in set(baseline_materialized) | set(current_materialized):
        baseline_value = baseline_materialized.get(key, _MISSING)
        current_value = current_materialized.get(key, _MISSING)
        if current_value == baseline_value:
            continue
        changed_keys.add(key)
        if current_value is _MISSING:
            payload.pop(key, None)
        else:
            payload[key] = current_value

    authority = compiled.authority
    target_bound = compiled.target_bound
    origin_changed = bool(
        changed_keys.intersection(
            {
                "preset",
                "launch_latitude_deg",
                "launch_longitude_deg",
                "launch_altitude_m",
            }
        )
    )
    target_changed = bool(
        changed_keys.intersection({"target_geodetic", "target_pose"})
    )
    if authority is not None and origin_changed:
        # A launch-origin edit invalidates both the raw-HAE exception and the
        # inherited launch-frame target. Transfer those inputs back to the
        # ordinary public compiler together; retaining either would create a
        # mixed frame whose numeric values no longer describe one mission.
        authority = None
        target_bound = False
        payload.pop("launch_altitude_hae_m", None)
        _replace_target_from_materialized(payload, current_materialized)
    elif authority is not None and target_changed:
        # Target edits do not change the recovered launch datum. Preserve the
        # sealed raw HAE, but transfer target authority to the operator-authored
        # geodetic/NED input.
        target_bound = False
        _replace_target_from_materialized(payload, current_materialized)

    return _run_request_from_payload(
        payload,
        scenario.id,
        authority=authority,
        target_bound=target_bound,
    )


def _replace_target_from_materialized(
    payload: Dict[str, Any],
    materialized: Mapping[str, Any],
) -> None:
    payload.pop("target_geodetic", None)
    payload.pop("target_pose", None)
    if "target_geodetic" in materialized:
        payload["target_geodetic"] = materialized["target_geodetic"]
    elif "target_pose" in materialized:
        payload["target_pose"] = materialized["target_pose"]


def _run_request_from_payload(
    payload: Dict[str, Any],
    scenario_id: str,
    *,
    authority: Optional["CatalogReferenceRunAuthority"] = None,
    target_bound: bool = False,
) -> RunRequest:
    try:
        if authority is None:
            return RunRequest(**payload)
        from .reference_trajectory import CatalogReferenceRunRequest

        return CatalogReferenceRunRequest(
            **payload,
            catalog_reference_authority=authority,
            catalog_reference_target_bound=target_bound,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "scenario_run_request_invalid",
                "id": scenario_id,
                "errors": exc.errors(),
            },
        ) from exc


def _scenario_preset(scenario: Any) -> Optional[str]:
    vehicle = _as_mapping(scenario.vehicle_draft)
    sim = _as_mapping(scenario.sim_draft)
    config = _as_mapping(_pick(sim, "config"))
    return _string_or_none(
        _pick(config, "preset"),
        _pick(sim, "preset"),
        scenario.source_rocket_id,
        _pick(vehicle, "cloneSource", "clone_source"),
    )


def _apply_sim_draft(payload: Dict[str, Any], sim: Mapping[str, Any]) -> None:
    config = _as_mapping(_pick(sim, "config"))
    run_overrides = _as_mapping(_pick(sim, "runOverrides", "run_overrides"))
    _set_number(payload, "dt", _pick(config, "dt_s", "dt"))
    _set_number(payload, "duration", _pick(config, "end_time_s", "duration"))
    integrator = _pick(config, "integrator")
    if isinstance(integrator, str) and integrator:
        payload["integrator"] = integrator
    _set_number(payload, "history_min_dt", _pick(config, "history_min_dt", "historyMinDt"))
    _set_number(payload, "g_load_max", _pick(run_overrides, "gLoadMax", "g_load_max"))
    _set_number(
        payload,
        "success_radius_m",
        _pick(run_overrides, "successRadiusM", "success_radius_m"),
    )
    _set_number(
        payload,
        "success_tof_s",
        _pick(run_overrides, "successTofS", "success_tof_s"),
    )
    strict = _pick(run_overrides, "strictPhysicsCheck", "strict_physics_check")
    if isinstance(strict, bool):
        payload["strict_physics_check"] = strict


def _apply_vehicle_draft(payload: Dict[str, Any], vehicle: Mapping[str, Any]) -> None:
    family = _string_or_none(_pick(vehicle, "family"))
    if family:
        payload["vehicle_family"] = family
    mission_class = _string_or_none(_pick(vehicle, "missionClass", "mission_class"))
    if mission_class:
        payload["vehicle_mission_class"] = mission_class
    frame = _as_mapping(_pick(vehicle, "frame"))
    if frame:
        geometry = _geometry_override(frame)
        if geometry is not None:
            payload["geometry_override"] = geometry

    stages_override = _pick(vehicle, "stagesOverride", "stages_override")
    if isinstance(stages_override, Sequence) and not isinstance(stages_override, (str, bytes)):
        payload["stages_override"] = [
            dict(stage) for stage in stages_override if isinstance(stage, Mapping)
        ]
    else:
        stages = _pick(vehicle, "stages")
        if (
            isinstance(stages, Sequence)
            and not isinstance(stages, (str, bytes))
        ):
            typed_stages = []
            for index, stage in enumerate(stages):
                if not isinstance(stage, Mapping):
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "reason": "vehicle_stage_projection_invalid",
                            "stage_index": index,
                            "message": "vehicle stages must be JSON objects",
                        },
                    )
                try:
                    typed_stages.append(StageSpec.model_validate(stage))
                except ValidationError as exc:
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "reason": "vehicle_stage_projection_invalid",
                            "stage_index": index,
                            "errors": exc.errors(),
                        },
                    ) from exc

            # One SSOT for every VehicleDraft.stages → stages_override path.
            # In particular, a fully-authored coast stage projects to
            # burn_time_s=0.0 instead of reaching RunRequest with the required
            # field missing. Partial authoring returns None for the entire
            # stack, preserving the canonical all-or-catalog policy.
            converted = project_vehicle_stages_to_overrides(typed_stages)
            if converted is not None:
                payload["stages_override"] = [
                    stage.model_dump(mode="json", exclude_none=True)
                    for stage in converted
                ]

    mass_props = _as_mapping(_pick(vehicle, "massProperties", "mass_properties"))
    stages_payload = payload.get("stages_override")
    if mass_props and not stages_payload:
        payload["mass_override"] = _mass_override(mass_props)

    # Rule #117 — a catalog fork is copy-on-write. These values are part of
    # the catalog-projected VehicleDraft, so the locked scenario compiler and
    # editable fork compiler must materialize the same effective RunRequest.
    aerodynamics = _as_mapping(_pick(vehicle, "aerodynamics"))
    high_mach = _pick(
        aerodynamics,
        "enableHighMachCorrections",
        "enable_high_mach_corrections",
    )
    if isinstance(high_mach, bool):
        payload["enable_high_mach_corrections"] = high_mach
    _set_number(
        payload,
        "high_mach_cone_half_angle_deg",
        _pick(
            aerodynamics,
            "highMachConeHalfAngleDeg",
            "high_mach_cone_half_angle_deg",
        ),
    )


def _apply_mission_draft(payload: Dict[str, Any], mission: Mapping[str, Any]) -> None:
    mission_type = _string_or_none(_pick(mission, "missionType", "mission_type"))
    if mission_type:
        payload["mission_type"] = mission_type

    _apply_environment_draft(payload, _as_mapping(_pick(mission, "environment")))

    # GEODETIC_TARGET_ECEF_MASTER_PLAN §6 (Phase 3) — operator Earth-model
    # selector. Reverses the Phase-2 draft-level-only hold: integration_frame now
    # flows onto the run payload so 'ecef' reaches the propagator (the run then
    # selects J2 gravity + Coriolis + centrifugal in presets.build_simulator).
    # Missing draft state resolves to the system-owned ECEF default; flat_ned
    # reaches the payload only when explicitly authored.
    integration_frame = _string_or_none(
        _pick(mission, "integrationFrame", "integration_frame")
    ) or DEFAULT_INTEGRATION_FRAME
    payload["integration_frame"] = integration_frame

    launch_site = _as_mapping(_pick(mission, "launchSite", "launch_site"))
    _set_number(payload, "launch_altitude_m", _pick(launch_site, "alt_m", "altM"))
    _set_number(payload, "launch_latitude_deg", _pick(launch_site, "lat_deg", "latDeg"))
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §6 / §498 (Phase 3, item 10) — forward the
    # launch-site longitude (previously read transiently for the geodetic target
    # pose, then dropped here). DISPLAY-ONLY downstream: it anchors the per-sample
    # geodetic history (SnapshotOut.geodetic_lla) and never reaches the EOM.
    _set_number(payload, "launch_longitude_deg", _pick(launch_site, "lon_deg", "lonDeg"))

    launch_setup = _as_mapping(_pick(mission, "launchSetup", "launch_setup"))
    # J-LAUNCH-ELEVATION-UNIFY (2026-06-12) — launch elevation is ° from
    # HORIZONTAL and launch_pitch_deg is also ° from horizontal, so the
    # value flows through unchanged (no 90 − x conversion).
    elevation = _number_or_none(_pick(launch_setup, "elevation_deg", "elevationDeg"))
    if elevation is not None:
        payload["launch_pitch_deg"] = elevation
    azimuth_mode = _pick(launch_setup, "azimuth_mode", "azimuthMode")
    if azimuth_mode != "target":
        firing_azimuth = _number_or_none(
            _pick(launch_setup, "azimuth_deg", "azimuthDeg")
        )
        aiming_offset = _number_or_none(
            _pick(
                launch_setup,
                "aiming_azimuth_offset_deg",
                "aimingAzimuthOffsetDeg",
            )
        )
        if firing_azimuth is not None:
            payload["launch_heading_deg"] = physical_launch_heading_deg(
                firing_azimuth,
                aiming_offset or 0.0,
            )
    _set_number(
        payload, "initial_speed_m_s", _pick(launch_setup, "initial_speed_m_s", "initialSpeedMps")
    )

    launch_mode = _as_mapping(_pick(mission, "launchMode", "launch_mode"))
    if launch_mode and _should_forward_launch_mode(launch_mode):
        payload["launch_mode"] = dict(launch_mode)

    # Prefer the authoritative geodetic target when the signed Mission draft
    # owns one.  RunRequest resolves it through the backend WGS84/geoid SSOT and
    # preserves ground-surface + evasive-maneuver semantics.  Falling back to a
    # caller-generated NED pose used to discard ``is_ground_surface``,
    # ``maneuver_kind`` and ``maneuver_freq_rad_s`` at exactly the authority
    # compiler boundary (Rules #14/#36/#99).
    target_geodetic = _target_geodetic_from_mission(mission)
    if target_geodetic is not None:
        payload["target_geodetic"] = target_geodetic
    else:
        target_pose = _target_pose_from_mission(mission)
        if target_pose is not None:
            payload["target_pose"] = target_pose

    # Automatic firing azimuth normally stays as RunRequest's null sentinel so
    # the backend derives it from launch↔target geodesy. A non-zero aiming
    # offset must be compiled against that same firing bearing before the wire;
    # otherwise the accepted field would be dead data on catalog scenarios.
    aiming_offset = _number_or_none(
        _pick(
            launch_setup,
            "aiming_azimuth_offset_deg",
            "aimingAzimuthOffsetDeg",
        )
    )
    if azimuth_mode == "target" and aiming_offset not in (None, 0.0):
        launch_lat = _number_or_none(_pick(launch_site, "lat_deg", "latDeg"))
        launch_lon = _number_or_none(_pick(launch_site, "lon_deg", "lonDeg"))
        target_geodetic_map = _as_mapping(target_geodetic)
        target_lat = _number_or_none(
            _pick(target_geodetic_map, "lat_deg", "latDeg")
        )
        target_lon = _number_or_none(
            _pick(target_geodetic_map, "lon_deg", "lonDeg")
        )
        if None in (launch_lat, launch_lon, target_lat, target_lon):
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "launch_aiming_offset_bearing_unavailable",
                    "message": (
                        "a target-derived firing azimuth with a non-zero aiming "
                        "offset requires complete launch and target geodetic coordinates"
                    ),
                },
            )
        _range_m, firing_azimuth = geodesy.inverse_geodesic(
            launch_lat,
            launch_lon,
            target_lat,
            target_lon,
        )
        payload["launch_heading_deg"] = physical_launch_heading_deg(
            firing_azimuth,
            aiming_offset,
        )

    target = _as_mapping(_pick(mission, "target"))
    # A geodetic `target` that coexists with a relative capability target is the
    # DERIVED display seed (catalog_scenarios._mission_draft, plan §1.3/§7.2):
    # its grading fields (cep_m / tot_s / radius_m) are display-only and must
    # NEVER enter the run payload (plan A1 / step 5 — "the seed must not alter
    # the run payload"). The capability target + acceptance/success stay the
    # sole authority. An operator-authored geodetic target (no coexisting
    # relative capability) or a relative-only `target` keeps its grading fields.
    seed_is_display_only = _has_any(
        target, "lat_deg", "latDeg", "lon_deg", "lonDeg"
    ) and _has_any(mission, "targetRelative", "target_relative")
    grading = {} if seed_is_display_only else target
    success_config = _as_mapping(_pick(mission, "success"))
    success = _as_mapping(_pick(success_config, "success"))
    _set_number(
        payload,
        "success_radius_m",
        _pick(
            mission,
            "successRadiusM",
            "success_radius_m",
            default=_pick(success, "miss_distance_m", "missDistanceM"),
        ),
    )
    if "success_radius_m" not in payload:
        _set_number(payload, "success_radius_m", _pick(grading, "cep_m", "cepM"))
    _set_number(
        payload,
        "success_tof_s",
        _pick(
            mission,
            "successTofS",
            "success_tof_s",
            default=_pick(success, "time_of_flight_s", "timeOfFlightS"),
        ),
    )
    if "success_tof_s" not in payload:
        _set_number(payload, "success_tof_s", _pick(grading, "tot_s", "totS"))
    _set_number(payload, "target_radius_m", _pick(grading, "radius_m", "radiusM"))
    _set_number(
        payload,
        "min_terminal_velocity_mps",
        _pick(success, "min_terminal_velocity_mps", "minTerminalVelocityMps"),
    )


def _apply_environment_draft(
    payload: Dict[str, Any], environment: Mapping[str, Any]
) -> None:
    """Project the persisted mission atmosphere onto the runtime request.

    Catalog construction already hydrates ``reference_scenario.environment``
    into SimulationScenarioDraft.  This compiler boundary must therefore consume the
    complete runtime-bearing subset instead of silently falling back to the
    RunRequest atmosphere defaults.  The wind conversion mirrors
    ``web/src/lib/windProfile.ts::windLayersToProfile`` exactly.
    """

    if not environment:
        return

    raw_profile_id = _pick(
        environment, "atmosphereProfileId", "atmosphere_profile_id"
    )
    if raw_profile_id is not None:
        profile_id = _string_or_none(raw_profile_id)
        if profile_id is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "mission_environment_projection_invalid",
                    "field": "atmosphereProfileId",
                    "message": "atmosphere profile id must be a non-empty string",
                },
            )
        payload["atmosphere_profile_id"] = profile_id
    else:
        profile_id = None

    raw_layers = _pick(environment, "windLayers", "wind_layers")
    if raw_layers is not None:
        if not isinstance(raw_layers, Sequence) or isinstance(
            raw_layers, (str, bytes)
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "mission_environment_projection_invalid",
                    "field": "windLayers",
                    "message": "wind layers must be an ordered list",
                },
            )
        wind_profile: list[Dict[str, float]] = []
        for index, raw_layer in enumerate(raw_layers):
            layer = _as_mapping(raw_layer)
            altitude_m = _number_or_none(_pick(layer, "altitude_m", "altitudeM"))
            speed_mps = _number_or_none(_pick(layer, "speed_mps", "speedMps"))
            heading_deg = _number_or_none(
                _pick(layer, "heading_deg", "headingDeg")
            )
            if (
                not layer
                or altitude_m is None
                or speed_mps is None
                or heading_deg is None
            ):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "reason": "mission_environment_projection_invalid",
                        "field": f"windLayers[{index}]",
                        "message": (
                            "each wind layer requires finite altitude_m, "
                            "speed_mps, and heading_deg"
                        ),
                    },
                )
            heading_rad = math.radians(heading_deg)
            wind_profile.append(
                {
                    "altitude_m": max(0.0, altitude_m),
                    "north_m_s": -speed_mps * math.cos(heading_rad),
                    "east_m_s": -speed_mps * math.sin(heading_rad),
                    "down_m_s": 0.0,
                }
            )
        # An authored empty list is an explicit calm atmosphere, not absence.
        payload["wind_profile"] = wind_profile

    atmosphere_mode = _string_or_none(_pick(environment, "atmosphere"))
    surface_override_allowed = (
        profile_id not in _SURFACE_OVERRIDE_FORBIDDEN_ATMOSPHERE_PROFILES
    )
    if atmosphere_mode == "custom" and surface_override_allowed:
        _set_number(
            payload,
            "surface_temperature_c",
            _pick(environment, "surface_temp_c", "surfaceTemperatureC"),
        )
        _set_number(
            payload,
            "surface_pressure_hpa",
            _pick(environment, "surface_pressure_hpa", "surfacePressureHpa"),
        )
        _set_number(
            payload,
            "humidity_pct",
            _pick(environment, "humidityPct", "humidity_pct"),
        )


def _guidance_params_from_draft(
    guidance: Mapping[str, Any],
) -> Dict[str, Any]:
    """Project every persisted guidance knob onto the canonical run wire.

    ``GuidanceConfig`` and ``GuidanceParams`` intentionally use different
    casing, while the UI's tabulated pitch schedule is a typed row list rather
    than the runtime's two fixed-capacity arrays. Deriving the bridge from both
    Pydantic contracts prevents the former hand-maintained whitelist from
    silently dropping newly added law parameters.
    """

    projected: Dict[str, Any] = {}
    for wire_name in GuidanceParams.model_fields:
        persisted_field = GuidanceConfig.model_fields.get(wire_name)
        aliases = [wire_name]
        if persisted_field is not None and persisted_field.alias:
            aliases.insert(0, persisted_field.alias)
        value = _pick(guidance, *aliases)
        if value is not None:
            projected[wire_name] = value

    schedule = _pick(guidance, "pitchSchedule", "pitch_schedule")
    if schedule is not None:
        if (
            "pitch_program_schedule_s" in projected
            or "pitch_program_schedule_deg" in projected
            or "pitch_program_bearing_schedule_deg" in projected
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "ambiguous_pitch_schedule_representation",
                    "message": (
                        "Guidance carries both pitchSchedule rows and parallel "
                        "pitch-program arrays; provide exactly one representation."
                    ),
                },
            )
        if not isinstance(schedule, Sequence) or isinstance(
            schedule, (str, bytes)
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "invalid_pitch_schedule",
                    "message": "guidance.pitchSchedule must be an ordered row list",
                },
            )
        times_s: list[Any] = []
        pitches_deg: list[Any] = []
        bearings_deg: list[Any] = []
        has_any_bearing = False
        for index, row_value in enumerate(schedule):
            row = _as_mapping(row_value)
            if not row:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "reason": "invalid_pitch_schedule_row",
                        "message": (
                            f"guidance.pitchSchedule[{index}] must contain "
                            "timeS and pitchDeg"
                        ),
                    },
                )
            times_s.append(_pick(row, "timeS", "time_s"))
            pitches_deg.append(_pick(row, "pitchDeg", "pitch_deg"))
            bearing = _pick(row, "bearingDeg", "bearing_deg")
            bearings_deg.append(bearing)
            has_any_bearing = has_any_bearing or bearing is not None
        if times_s:
            projected["pitch_program_schedule_s"] = times_s
            projected["pitch_program_schedule_deg"] = pitches_deg
            if has_any_bearing:
                if not all(bearing is not None for bearing in bearings_deg):
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "reason": "invalid_pitch_schedule_bearing",
                            "message": (
                                "guidance.pitchSchedule bearingDeg must be "
                                "provided on every row or omitted on every row"
                            ),
                        },
                    )
                projected["pitch_program_bearing_schedule_deg"] = bearings_deg
    return projected


def _apply_gnc_draft(payload: Dict[str, Any], gnc: Mapping[str, Any]) -> None:
    discrete_commands = _pick(
        gnc,
        "discreteCommands",
        "discrete_commands",
    )
    if discrete_commands is not None:
        _set_mapping(
            payload,
            "gnc_discrete_commands",
            discrete_commands,
        )

    gnc_mode = _string_or_none(_pick(gnc, "gncMode", "gnc_mode"))
    if gnc_mode is not None:
        payload["gnc_mode"] = (
            "fused_reserve" if gnc_mode == "fused-reserve" else gnc_mode
        )
    fused_reserve = payload.get("gnc_mode") == "fused_reserve"

    navigation = _as_mapping(_pick(gnc, "navigation"))
    # Persisted drafts can retain the separated pages after switching modes.
    # They are not inputs to a fused replay: do not even project or validate
    # them. The FRG package below is the sole G/C/A authority.
    guidance = (
        {} if fused_reserve else _as_mapping(_pick(gnc, "guidance"))
    )
    control = {} if fused_reserve else _as_mapping(_pick(gnc, "control"))
    allocation = (
        {} if fused_reserve else _as_mapping(_pick(gnc, "allocation"))
    )
    sensor_draft = _as_mapping(_pick(gnc, "sensors"))

    frg_params = _pick(gnc, "frgParams", "frg_params")
    if frg_params is not None:
        _set_mapping(payload, "frg_params", frg_params)
    reference_package = _pick(
        gnc,
        "guidanceReferencePackage",
        "guidance_reference_package",
    )
    if reference_package is not None:
        _set_mapping(
            payload,
            "guidance_reference_package",
            reference_package,
        )

    _set_string(payload, "navigation_backend", _pick(navigation, "backend"))
    _set_string(payload, "guidance_backend", _pick(guidance, "backend"))
    # J-GNC-FP (plan §13.1) — a STORED scenario may still carry the removed
    # legacy per-phase schedule. It must NEVER be silently dropped (the
    # operator's authored guidance would silently vanish) and NEVER silently
    # converted (that hides the migration). Reject loud with the canonical
    # message; the operator re-authors the guidance as an explicit program
    # or migrates the scenario with the explicit migration tool (plan §12).
    per_phase = _pick(guidance, "perPhase", "per_phase")
    if isinstance(per_phase, Mapping) and per_phase:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "guidance_per_phase_removed",
                "message": (
                    "This scenario carries the removed legacy per-phase "
                    "guidance schedule (boost/coast/terminal). "
                    "guidance_per_phase was removed. Use guidance_program "
                    "with explicit segments and guards — re-author the "
                    "scenario's guidance as a guidance program, or migrate "
                    "it with the explicit migration tool."
                ),
                "per_phase": dict(per_phase),
            },
        )
    # J-GNC-FP — forward the authored guidance program (the ONLY sequencing
    # path) from the stored draft to the run wire. camelCase draft keys →
    # snake_case wire keys (Rule #14).
    program = _pick(guidance, "program")
    if (
        isinstance(program, Sequence)
        and not isinstance(program, (str, bytes))
        and program
    ):
        def _guidance_segment_wire(seg: Mapping[str, Any]) -> dict[str, Any]:
            out = {
                "law_id": _pick(seg, "lawId", "law_id"),
                "guard": _pick(seg, "guard", default="immediate") or "immediate",
                "guard_value": _pick(seg, "guardValue", "guard_value"),
            }
            optional = {
                "reference_epoch": _pick(seg, "referenceEpoch", "reference_epoch"),
                "preactivation_policy": _pick(
                    seg, "preactivationPolicy", "preactivation_policy"
                ),
                "reset_policy": _pick(seg, "resetPolicy", "reset_policy"),
                "guard_dwell_s": _pick(seg, "guardDwellS", "guard_dwell_s"),
                "handoff_type": _pick(seg, "handoffType", "handoff_type"),
                "handoff_duration_s": _pick(
                    seg, "handoffDurationS", "handoff_duration_s"
                ),
                "handoff_slew_rate_mps3": _pick(
                    seg, "handoffSlewRateMps3", "handoff_slew_rate_mps3"
                ),
                "force_phase_override": _pick(
                    seg, "forcePhaseOverride", "force_phase_override"
                ),
            }
            out.update({key: value for key, value in optional.items()
                        if value is not None})
            return out

        guidance_program: list[dict[str, Any]] = []
        for index, segment in enumerate(program):
            if not isinstance(segment, Mapping):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "reason": "invalid_guidance_program_segment",
                        "message": (
                            f"guidance.program[{index}] must be an object; "
                            "non-object rows cannot be discarded."
                        ),
                        "segment_index": index,
                    },
                )
            guidance_program.append(_guidance_segment_wire(segment))
        payload["guidance_program"] = guidance_program
    _set_string(payload, "control_backend", _pick(control, "backend"))
    _set_string(payload, "allocation_backend", _pick(allocation, "backend"))

    _set_mapping(
        payload,
        "guidance_params",
        _pick(gnc, "guidanceParams", "guidance_params", default=_pick(guidance, "params")),
    )
    # Every GuidanceConfig field shared with GuidanceParams is projected from
    # the live contracts, including typed pitchSchedule rows. This replaces the
    # former manual subset that silently dropped most law-specific parameters.
    # An explicit guidanceParams block remains authoritative for migrated
    # server-authored records.
    if "guidance_params" not in payload:
        guidance_params = _guidance_params_from_draft(guidance)
        if guidance_params:
            payload["guidance_params"] = guidance_params
    _set_mapping(
        payload,
        "control_params",
        _pick(gnc, "controlParams", "control_params", default=_pick(control, "params")),
    )
    # J-CAT-CONTROL-TUNING — catalog_scenarios projects
    # recommended_gnc.control_tuning onto ControlSpec.threeLoop (camelCase
    # kA/kQ/kD/kRoll/momentMax). The run wire consumes three-loop autopilot
    # gains through control_params, so forward them here when no explicit
    # controlParams block already exists. Without this bridge the locked
    # catalog UI would display sim-verified autopilot gains while the core
    # silently flew the ThreeLoopAutopilotParams defaults (Rule #36 + Rule
    # #99), the exact drift class already closed for guidance/nav tuning above.
    if "control_params" not in payload:
        three_loop = _pick(control, "threeLoop", "three_loop")
        if isinstance(three_loop, Mapping):
            control_params: Dict[str, Any] = {}
            for draft_key, wire_key in (
                ("kA", "three_loop_k_a"),
                ("kQ", "three_loop_k_q"),
                ("kD", "three_loop_k_d"),
                ("kRoll", "three_loop_k_roll"),
            ):
                number = _number_or_none(_pick(three_loop, draft_key, wire_key))
                if number is not None:
                    control_params[wire_key] = number
            moment_max = _pick(three_loop, "momentMax", "moment_max")
            if (
                isinstance(moment_max, Sequence)
                and not isinstance(moment_max, (str, bytes))
                and len(moment_max) == 3
            ):
                control_params["three_loop_moment_max"] = [
                    float(x) for x in moment_max
                ]
            if control_params:
                payload["control_params"] = control_params
    _set_mapping(
        payload,
        "navigation_params",
        _pick(gnc, "navigationParams", "navigation_params", default=_pick(navigation, "params")),
    )
    # J-CAT-NAV-TUNING — the catalog projection locks the sim-verified EKF
    # tuning onto the wizard's navigation slice (`ekfQDiag`/`ekfRDiag`, see
    # catalog_scenarios). Forward it to the run wire (NavigationParams
    # ekf_q_diag/ekf_r_diag) so a locked reference replays the verified miss
    # even if the C++ canonical defaults shift (Rule #20 + Rule #99 — without
    # this the locked tuning was projected for display but silently dropped
    # from the RunRequest, the exact J-CAT-RUNTIME-WIRE defect class).
    if "navigation_params" not in payload:
        nav_params: Dict[str, Any] = {}
        for draft_key, wire_key in (
            ("ekfQDiag", "ekf_q_diag"),
            ("ekfRDiag", "ekf_r_diag"),
        ):
            diag = _pick(navigation, draft_key, wire_key)
            if (
                isinstance(diag, Sequence)
                and not isinstance(diag, (str, bytes))
                and diag
            ):
                nav_params[wire_key] = [float(x) for x in diag]
        for draft_key, wire_key in (
            ("ekf15CovFloorAttRad", "ekf15_cov_floor_att_rad"),
            ("ekf15CovFloorGyroBiasRadS", "ekf15_cov_floor_gyro_bias_rad_s"),
            ("ekf15CovFloorAccelBiasMS2", "ekf15_cov_floor_accel_bias_m_s2"),
            ("ekf15VelocityAttitudeAoaTolRad", "ekf15_velocity_attitude_aoa_tol_rad"),
            ("ekf15VelocityAttitudeMinSpeedMS", "ekf15_velocity_attitude_min_speed_m_s"),
            ("ekf15GravityLevelingAccelTolMS2", "ekf15_gravity_leveling_accel_tol_m_s2"),
            ("ekf15GravityLevelingSigmaMS2", "ekf15_gravity_leveling_sigma_m_s2"),
            ("ekf15ReacquireAttSigmaRad", "ekf15_reacquire_att_sigma_rad"),
            ("ekf15ReacquireGyroBiasSigmaRadS", "ekf15_reacquire_gyro_bias_sigma_rad_s"),
            ("ekf15ReacquireRejectionAccumThreshold", "ekf15_reacquire_rejection_accum_threshold"),
            ("ekf15ReacquireRejectionDecay", "ekf15_reacquire_rejection_decay"),
        ):
            value = _number_or_none(_pick(navigation, draft_key, wire_key))
            if value is not None:
                nav_params[wire_key] = value
        if nav_params:
            payload["navigation_params"] = nav_params

    # The sensor card authors class-level multipliers while the estimator
    # consumes channel-level multipliers. Scenario replay must perform the
    # same expansion as the browser's canonical navigation projection; merely
    # forwarding the visible value under ``sensors.noiseMultipliers`` changes
    # the card on reopen but does not reach the noisy sensor backend.
    # Explicit channel-level navigation params win, so advanced/imported
    # scenarios remain lossless while ordinary UI-authored scenarios gain the
    # required IMU/GPS fan-out.
    sensor_noise = _navigation_noise_multipliers_from_sensors(sensor_draft)
    if sensor_noise:
        nav_params = dict(_as_mapping(payload.get("navigation_params")))
        nav_params.setdefault("sensor_noise_multipliers", sensor_noise)
        payload["navigation_params"] = nav_params
    gain_schedule_enabled = _pick(
        control, "gainScheduleEnabled", "gain_schedule_enabled"
    )
    if isinstance(gain_schedule_enabled, bool):
        payload["gain_schedule_enabled"] = gain_schedule_enabled
    _set_mapping(
        payload,
        "allocation_params",
        _pick(gnc, "allocationParams", "allocation_params", default=_pick(allocation, "params")),
    )
    # J-CAT-RUNTIME-WIRE — forward the authored SENSORS config so the run's
    # estimator (ekf15/ukf15/...) consumes the catalog's real noise model
    # instead of falling back to the near-ideal default (sensors=None). A
    # differential test proved sensors enter the sim loop: forwarding the
    # library config flips the Qabthah1 reference from hit→miss, exposing that
    # the engagement was previously validated under truth-grade nav only. The
    # SensorsConfig accepts the camelCase draft keys via Pydantic field aliases.
    sensors = _normalize_sensors_for_run(sensor_draft)
    if sensors is not None:
        payload["sensors"] = sensors

    actuator_override = _actuator_override(_as_mapping(_pick(gnc, "actuators")))
    if actuator_override is not None:
        payload["actuator_override"] = actuator_override


def _geometry_override(frame: Mapping[str, Any]) -> Optional[Dict[str, float]]:
    length = _number_or_none(_pick(frame, "length_m", "lengthM"))
    diameter = _number_or_none(_pick(frame, "diameter_m", "diameterM"))
    if length is None or diameter is None:
        return None
    out = {"length_m": length, "diameter_m": diameter}
    wall = _number_or_none(_pick(frame, "wallThicknessMm", "wall_thickness_mm"))
    if wall is not None:
        out["wall_thickness_mm"] = wall
    return out


def _mass_override(mass_props: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "wet": _mass_anchor(_as_mapping(_pick(mass_props, "wet"))),
        "dry": _mass_anchor(_as_mapping(_pick(mass_props, "dry"))),
    }


def _actuator_override(actuators: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """GncDraft.actuators.finServoModel → RunRequest.actuator_override."""

    fin = _as_mapping(_pick(actuators, "finServoModel", "fin_servo_model"))
    tau = _number_or_none(_pick(fin, "tauServoS", "tau_servo_s"))
    dmax = _number_or_none(_pick(fin, "deltaMaxDeg", "delta_max_deg"))
    dmin = _number_or_none(_pick(fin, "deltaMinDeg", "delta_min_deg"))
    rate = _number_or_none(_pick(fin, "rateMaxDps", "rate_max_dps"))
    if tau is None or dmax is None or dmin is None or rate is None:
        return None
    if tau <= 0.0 or dmax <= 0.0 or dmin >= 0.0 or rate <= 0.0:
        return None
    source = _pick(fin, "source")
    return {
        "kind": "ideal" if source == "ideal" else "first_order",
        "tau_servo_s": tau,
        "delta_max_deg": dmax,
        "delta_min_deg": dmin,
        "rate_max_dps": rate,
    }


def _mass_anchor(anchor: Mapping[str, Any]) -> Dict[str, Any]:
    inertia = _pick(anchor, "inertia_kgm2", "inertiaKgm2")
    return {
        "mass_kg": _pick(anchor, "mass_kg", "massKg"),
        "cg_x_m": _pick(anchor, "cg_x_m", "cgXM"),
        "inertia_kgm2": list(inertia)
        if isinstance(inertia, Sequence) and not isinstance(inertia, (str, bytes))
        else inertia,
    }


def _target_pose_from_mission(mission: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §4.2 / §7 — resolution order:
    #   1. explicit ``targetPose`` (already NED) → pass through.
    #   2. relative capability target (``targetRelative``) → byte-exact legacy
    #      NED path (plan A1). The derived geodetic seed authored for Stage 2.5
    #      display (catalog_scenarios._mission_draft) is NEVER read here, so the
    #      engine input is bit-identical to the pre-plan relative path.
    #   3. geodetic ``target`` (operator-authored / explicit catalog §8.3) → the
    #      real geodetic→NED conversion anchored at the launch origin (replaces
    #      the old blanket ``scenario_target_geo_unimplemented`` 422).
    explicit = _as_mapping(_pick(mission, "targetPose", "target_pose"))
    if explicit:
        return _normalize_target_pose(explicit)

    relative = _as_mapping(_pick(mission, "targetRelative", "target_relative"))
    if relative:
        pose = _relative_target_pose(relative)
        if pose is not None:
            return pose

    target = _as_mapping(_pick(mission, "target", "stationaryTarget", "stationary_target"))
    if _has_any(target, "lat_deg", "latDeg", "lon_deg", "lonDeg"):
        return _geodetic_target_pose(target, mission)

    # Legacy/back-compat: a non-geodetic ``target``/``stationaryTarget`` dict
    # carrying relative range/cross/altitude (the pre-split single-_pick path).
    if target:
        return _relative_target_pose(target)
    return None


def _target_geodetic_from_mission(
    mission: Mapping[str, Any],
) -> Optional[Dict[str, Any]]:
    """Compile a typed Mission target to the canonical RunRequest shape.

    A catalog scenario may carry both ``targetRelative`` (runtime authority)
    and a geodetic display seed.  In that case the relative target remains the
    authority exactly as before.  Signed operator missions, by contrast, carry
    the typed Stage-2 target and are compiled here without relying on a browser
    projection.
    """
    if _has_any(
        mission,
        "targetRelative",
        "target_relative",
        "targetPose",
        "target_pose",
    ):
        return None
    target = _as_mapping(_pick(mission, "target"))
    if not target:
        return None
    kind = _string_or_none(_pick(target, "type", "kind"))
    zero3 = [0.0, 0.0, 0.0]

    if kind == "stationary":
        lat = _number_or_none(_pick(target, "lat_deg", "latDeg"))
        lon = _number_or_none(_pick(target, "lon_deg", "lonDeg"))
        altitude = _number_or_none(_pick(target, "alt_m", "altM"))
        if lat is None or lon is None or altitude is None:
            return None
        return {
            "lat_deg": lat,
            "lon_deg": lon,
            "altitude_m": altitude,
            "altitude_reference": "msl",
            "velocity_ned": zero3,
            "acceleration_ned": zero3,
            "moving": False,
            "is_ground_surface": _pick(
                target, "altitudeMode", "altitude_mode"
            ) == "ground",
            "maneuver_kind": "constant",
            "maneuver_freq_rad_s": 0.0,
        }

    if kind == "moving":
        lat = _number_or_none(
            _pick(target, "initial_lat_deg", "initialLatDeg")
        )
        lon = _number_or_none(
            _pick(target, "initial_lon_deg", "initialLonDeg")
        )
        altitude = _number_or_none(
            _pick(target, "initial_alt_m", "initialAltM")
        )
        speed_mps = _number_or_none(_pick(target, "speed_mps", "speedMps"))
        heading_deg = _number_or_none(
            _pick(target, "heading_deg", "headingDeg")
        )
        if None in (lat, lon, altitude, speed_mps, heading_deg):
            return None
        assert speed_mps is not None and heading_deg is not None
        heading_rad = math.radians(heading_deg)
        velocity = [
            speed_mps * math.cos(heading_rad),
            speed_mps * math.sin(heading_rad),
            0.0,
        ]
        maneuver_g = _number_or_none(_pick(target, "maneuver_g", "maneuverG"))
        maneuver_g = maneuver_g if maneuver_g is not None else 0.0
        direction = _string_or_none(
            _pick(target, "maneuver_dir", "maneuverDir")
        ) or "right"
        turn_sign = -1.0 if direction == "left" else 1.0
        accel_mps2 = maneuver_g * 9.80665
        acceleration = [
            turn_sign * accel_mps2 * -math.sin(heading_rad),
            turn_sign * accel_mps2 * math.cos(heading_rad),
            0.0,
        ]
        authored_maneuver = _string_or_none(
            _pick(target, "maneuver_kind", "maneuverKind")
        ) or "constant"
        maneuvering = maneuver_g > 0.0 and authored_maneuver != "constant"
        frequency = _number_or_none(
            _pick(target, "maneuver_freq_rad_s", "maneuverFreqRadS")
        )
        return {
            "lat_deg": lat,
            "lon_deg": lon,
            "altitude_m": altitude,
            "altitude_reference": "msl",
            "velocity_ned": velocity,
            "acceleration_ned": acceleration,
            "moving": True,
            "is_ground_surface": _pick(
                target, "altitudeMode", "altitude_mode"
            ) == "ground",
            "maneuver_kind": authored_maneuver if maneuvering else "constant",
            "maneuver_freq_rad_s": (
                float(frequency or 0.0) if maneuvering else 0.0
            ),
        }

    if kind == "area":
        geometry = _pick(target, "geometry")
        if not isinstance(geometry, Sequence) or isinstance(
            geometry, (str, bytes)
        ):
            return None
        shape = _string_or_none(_pick(target, "shape"))
        numbers = [float(value) for value in geometry]
        if shape == "circle":
            if len(numbers) < 2:
                return None
            lat, lon = numbers[0], numbers[1]
        else:
            pair_count = len(numbers) // 2
            if pair_count < 1:
                return None
            lat = sum(numbers[0 : pair_count * 2 : 2]) / pair_count
            lon = sum(numbers[1 : pair_count * 2 : 2]) / pair_count
        altitude = _number_or_none(
            _pick(target, "centerAltM", "center_alt_m")
        ) or 0.0
        return {
            "lat_deg": lat,
            "lon_deg": lon,
            "altitude_m": altitude,
            "altitude_reference": "msl",
            "velocity_ned": zero3,
            "acceleration_ned": zero3,
            "moving": False,
            "is_ground_surface": _pick(
                target, "altitudeMode", "altitude_mode"
            ) == "ground",
            "maneuver_kind": "constant",
            "maneuver_freq_rad_s": 0.0,
        }

    # Legacy geodetic target (pre-discriminator) remains supported, but unlike
    # the former target-pose conversion it preserves all semantic fields.
    lat = _number_or_none(_pick(target, "lat_deg", "latDeg"))
    lon = _number_or_none(_pick(target, "lon_deg", "lonDeg"))
    altitude = _number_or_none(
        _pick(target, "altitude_m", "altitudeM", "alt_m", "altM")
    )
    if lat is None or lon is None or altitude is None:
        return None
    return {
        "lat_deg": lat,
        "lon_deg": lon,
        "altitude_m": altitude,
        "altitude_reference": _pick(
            target, "altitude_reference", "altitudeReference", default="msl"
        ),
        "velocity_ned": _vector3(
            _pick(target, "velocity_ned", "velocityNed"), default=zero3
        ),
        "acceleration_ned": _vector3(
            _pick(target, "acceleration_ned", "accelerationNed"), default=zero3
        ),
        "moving": bool(_pick(target, "moving", default=False)),
        "is_ground_surface": bool(
            _pick(target, "is_ground_surface", "isGroundSurface", default=False)
        ),
        "maneuver_kind": _pick(
            target, "maneuver_kind", "maneuverKind", default="constant"
        ),
        "maneuver_freq_rad_s": _number_or_none(
            _pick(target, "maneuver_freq_rad_s", "maneuverFreqRadS")
        )
        or 0.0,
    }


def _relative_target_pose(target: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Relative capability target (range/cross/altitude) → NED ``TargetPose``.

    Byte-exact with the pre-plan path (plan A1): ``position_ned`` is the raw
    ``[downrange, cross, -altitude]`` triple, never round-tripped through
    geodetic.
    """
    downrange = _number_or_none(_pick(target, "range_m", "rangeM", "downrange_m", "downrangeM"))
    cross = _number_or_none(_pick(target, "cross_range_m", "crossRangeM", "cross_m", "crossM"))
    altitude = _number_or_none(_pick(target, "altitude_m", "altitudeM", "alt_m", "altM"))
    if downrange is None and cross is None and altitude is None:
        return None

    velocity = _vector3(_pick(target, "velocity_ned", "velocityNed"), default=[0.0, 0.0, 0.0])
    acceleration = _vector3(
        _pick(target, "acceleration_ned", "accelerationNed"),
        default=[0.0, 0.0, 0.0],
    )
    moving = bool(_pick(target, "moving", default=False)) or any(
        abs(v) > 0.0 for v in velocity + acceleration
    )
    maneuver_kind = _pick(
        target, "maneuver_kind", "maneuverKind", default="constant"
    )
    maneuver_frequency = _number_or_none(
        _pick(target, "maneuver_freq_rad_s", "maneuverFreqRadS")
    ) or 0.0
    return {
        "position_ned": [downrange or 0.0, cross or 0.0, -(altitude or 0.0)],
        "velocity_ned": velocity,
        "acceleration_ned": acceleration,
        "moving": moving,
        "maneuver_kind": maneuver_kind,
        "maneuver_freq_rad_s": maneuver_frequency,
    }


def _geodetic_target_pose(
    target: Mapping[str, Any], mission: Mapping[str, Any]
) -> Dict[str, Any]:
    """Geodetic target (lat/lon/alt HAE) → NED ``TargetPose`` at the launch origin.

    The ``geodetic→ECEF→ENU→NED`` rotation depends on BOTH ``lat0`` and ``lon0``
    of the launch site (plan §1.2 / §7.1), so the conversion is *mathematically
    impossible* without a complete launch origin. When that origin is absent we
    raise a TARGETED 422 (``scenario_target_geo_requires_launch_site``) — never
    an HTTP 500 from ``None``-valued math and never a fabricated ``(0,0,0)``
    anchor (which would violate acceptance A3/A3b). The launch altitude defaults
    to sea level when unspecified, mirroring ``RunRequest.launch_altitude_m``.
    """
    lat = _number_or_none(_pick(target, "lat_deg", "latDeg"))
    lon = _number_or_none(_pick(target, "lon_deg", "lonDeg"))
    if lat is None or lon is None:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "scenario_target_geo_invalid",
                "message": "A geodetic target requires both lat_deg and lon_deg.",
            },
        )
    alt = _number_or_none(_pick(target, "alt_m", "altM", "altitude_m", "altitudeM")) or 0.0

    launch_site = _as_mapping(_pick(mission, "launchSite", "launch_site"))
    lat0 = _number_or_none(_pick(launch_site, "lat_deg", "latDeg"))
    lon0 = _number_or_none(_pick(launch_site, "lon_deg", "lonDeg"))
    if lat0 is None or lon0 is None:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "scenario_target_geo_requires_launch_site",
                "message": (
                    "A geodetic target needs a complete launch origin "
                    "(launchSite.lat_deg + lon_deg) to anchor the geodetic→NED "
                    "conversion; none was supplied."
                ),
            },
        )
    alt0 = _number_or_none(_pick(launch_site, "alt_m", "altM")) or 0.0

    from . import geodesy

    north, east, down = geodesy.geodetic_to_ned(lat, lon, alt, lat0, lon0, alt0)
    velocity = _vector3(_pick(target, "velocity_ned", "velocityNed"), default=[0.0, 0.0, 0.0])
    acceleration = _vector3(
        _pick(target, "acceleration_ned", "accelerationNed"),
        default=[0.0, 0.0, 0.0],
    )
    moving = bool(_pick(target, "moving", default=False)) or any(
        abs(v) > 0.0 for v in velocity + acceleration
    )
    return {
        "position_ned": [north, east, down],
        "velocity_ned": velocity,
        "acceleration_ned": acceleration,
        "moving": moving,
        "maneuver_kind": _pick(
            target, "maneuver_kind", "maneuverKind", default="constant"
        ),
        "maneuver_freq_rad_s": _number_or_none(
            _pick(target, "maneuver_freq_rad_s", "maneuverFreqRadS")
        )
        or 0.0,
    }


def _normalize_target_pose(raw: Mapping[str, Any]) -> Dict[str, Any]:
    position = _vector3(_pick(raw, "position_ned", "positionNed"))
    velocity = _vector3(_pick(raw, "velocity_ned", "velocityNed"), default=[0.0, 0.0, 0.0])
    acceleration = _vector3(
        _pick(raw, "acceleration_ned", "accelerationNed"),
        default=[0.0, 0.0, 0.0],
    )
    moving = bool(_pick(raw, "moving", default=False)) or any(
        abs(v) > 0.0 for v in velocity + acceleration
    )
    return {
        "position_ned": position,
        "velocity_ned": velocity,
        "acceleration_ned": acceleration,
        "moving": moving,
        "maneuver_kind": _pick(
            raw, "maneuver_kind", "maneuverKind", default="constant"
        ),
        "maneuver_freq_rad_s": _number_or_none(
            _pick(raw, "maneuver_freq_rad_s", "maneuverFreqRadS")
        )
        or 0.0,
    }


def _should_forward_launch_mode(launch_mode: Mapping[str, Any]) -> bool:
    mode = _pick(launch_mode, "mode")
    launcher_type = _pick(launch_mode, "launcher_type", "launcherType")
    return mode in {"air", "ship"} or (
        mode == "ground" and launcher_type not in (None, "", "free_body")
    )


def _normalize_sensors_for_run(
    sensors: Mapping[str, Any],
) -> Optional[Dict[str, Any]]:
    if not sensors:
        return None
    out: Dict[str, Any] = dict(sensors)
    mode = _string_or_none(_pick(sensors, "mode")) or "ideal"
    per_phase = _normalize_sensor_per_phase(
        _as_mapping(_pick(sensors, "perPhase", "per_phase"))
    )
    out["perPhase"] = _coerce_sensor_per_phase_with_slots(mode, per_phase, sensors)
    out["noiseMultipliers"] = _normalize_sensor_noise_multipliers(
        _as_mapping(_pick(sensors, "noiseMultipliers", "noise_multipliers"))
    )
    return out


def _normalize_sensor_per_phase(
    per_phase: Mapping[str, Any],
) -> Dict[str, Dict[str, bool]]:
    return {
        phase: {kind: bool(_as_mapping(row).get(kind, False)) for kind in _SENSOR_KINDS}
        for phase in _SENSOR_PHASES
        for row in (per_phase.get(phase, {}),)
    }


def _coerce_sensor_per_phase_with_slots(
    mode: str,
    per_phase: Mapping[str, Dict[str, bool]],
    sensors: Mapping[str, Any],
) -> Dict[str, Dict[str, bool]]:
    coerced = {phase: dict(row) for phase, row in per_phase.items()}
    for kind in _SENSOR_KINDS:
        if mode == "library":
            has_reference = _has_chip_ref(_as_mapping(_pick(sensors, kind)))
        else:
            slot = _as_mapping(_pick(sensors, kind))
            has_reference = _has_chip_ref(slot) or bool(_pick(slot, "overrides"))
        if not has_reference:
            for row in coerced.values():
                row[kind] = False
    return coerced


def _has_chip_ref(slot: Mapping[str, Any]) -> bool:
    return bool(_string_or_none(_pick(slot, "chipRef", "chip_ref")))


def _normalize_sensor_noise_multipliers(
    noise: Mapping[str, Any],
) -> Dict[str, float]:
    output: Dict[str, float] = {}
    for kind in _SENSOR_KINDS:
        raw = noise.get(kind, _SENSOR_NOISE_DEFAULTS[kind])
        value = _number_or_none(raw)
        output[kind] = _SENSOR_NOISE_DEFAULTS[kind] if value is None else value
    return output


def _navigation_noise_multipliers_from_sensors(
    sensors: Mapping[str, Any],
) -> Dict[str, float]:
    """Expand UI sensor-class noise multipliers onto runtime channels.

    Mirrors ``web/src/composers/navigationParams.ts``. Keeping this helper
    explicit makes scenario replay's cross-language projection testable and
    prevents GPS from affecting only the displayed draft while leaving both
    position and velocity measurements at their defaults.
    """
    noise = _as_mapping(_pick(sensors, "noiseMultipliers", "noise_multipliers"))
    output: Dict[str, float] = {}
    channel_map = {
        "imu": ("imu_accel", "imu_gyro"),
        "gps": ("gps_pos", "gps_vel"),
        "baro": ("baro",),
        "mag": ("mag",),
    }
    for sensor_kind, channels in channel_map.items():
        value = _number_or_none(noise.get(sensor_kind))
        if value is None:
            continue
        for channel in channels:
            output[channel] = value
    return output


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _pick(mapping: Mapping[str, Any], *keys: str, default: Any = _MISSING) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    if default is not _MISSING:
        return default
    return None


def _has_any(mapping: Mapping[str, Any], *keys: str) -> bool:
    return any(key in mapping and mapping[key] is not None for key in keys)


def _number_or_none(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return None


def _string_or_none(*values: Any) -> Optional[str]:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _set_number(payload: Dict[str, Any], key: str, value: Any) -> None:
    number = _number_or_none(value)
    if number is not None:
        payload[key] = number


def _set_string(payload: Dict[str, Any], key: str, value: Any) -> None:
    text = _string_or_none(value)
    if text is not None:
        payload[key] = text


def _set_mapping(payload: Dict[str, Any], key: str, value: Any) -> None:
    if isinstance(value, Mapping):
        payload[key] = dict(value)


def _vector3(value: Any, *, default: Optional[list[float]] = None) -> list[float]:
    if value is None and default is not None:
        return list(default)
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 3:
        raise HTTPException(
            status_code=422,
            detail={"reason": "scenario_target_vector_invalid"},
        )
    out = []
    for item in value:
        number = _number_or_none(item)
        if number is None:
            raise HTTPException(
                status_code=422,
                detail={"reason": "scenario_target_vector_invalid"},
            )
        out.append(number)
    return out
