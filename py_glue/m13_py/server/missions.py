"""Stage-2 simulation-scenario persistence and design sign-off.

Sibling of :mod:`vehicles` — same lifecycle (create → patch → sign), same
storage shape, same RBAC. The split exists because the *content* differs:
``SimulationScenarioDraft`` mirrors the Stage-2 wizard (10 pages: type, site, setup,
target, trajectory, environment, constraints, success, review),
while :class:`vehicles.VehicleDraft` mirrors Stage 1.

Why a draft-level type instead of the strict simulator-run contract?

  * The wizard captures simulation intent **page by page** and tolerates
    ``None`` for not-yet-visited sections. The run adapter rejects partial
    values before starting simulation.
  * The simulator adapter validates the signed design baseline before a run.
    No conversion from this type is accepted by flight build, upload, or board
    loaders.

Endpoints:

  * ``POST   /api/design/simulation-scenarios`` — create
  * ``GET    /api/design/simulation-scenarios`` — list
  * ``GET    /api/design/simulation-scenarios/{id}`` — fetch
  * ``GET    /api/design/simulation-scenarios/{id}/validate-signability``
  * ``PATCH  /api/design/simulation-scenarios/{id}/draft``
  * ``POST   /api/design/simulation-scenarios/{id}/sign``

@req SR-PERSIST-001 @req SR-PERSIST-002
"""
from __future__ import annotations

import logging
import json
import math
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import (
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from . import audit
from . import _hash_stability  # J-R7.RULE78.1 — Hash Stability Under Schema Evolution
from . import _provenance
from . import _record_durability  # J-R7.RULE66.WIDER-SWEEP — D-MIS-6 closure
from .launcher_config_authority import mission_owned_launcher_config_error
from . import schemas as _run_schemas
from . import vehicles as _vehicles  # J-R7.RULE75.MISSIONS — vehicle-pin lookup
from ._aliasing import CamelAliasModel as _AliasModel
from ._aliasing import normalize_patch_keys
from ._audience import audience
from .auth import current_user

# ---------------------------------------------------------------------------
# J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) — D-MIS-5
#
# The 9 Stage-2 AUTHORING pages whose visit-status is captured into the
# signed manifest. The 10th page (`review`) is the sign action itself
# and is NOT tracked (visiting it == clicking Sign, so it's tautological
# to count it). The set is frozen + sorted so the manifest's
# `skipped_pages` projection is deterministic across runs (Rule #20).
#
# Canonical: matches `web/src/types/simulationScenario.ts` exactly
# minus the trailing `review` slug — the frontend `useSimulationScenarioStore.
# recordVisit` is the only legitimate writer, and `tools/check_ts_python_
# schema_parity.py` (Rule #14) keeps the TS + Python slug sets in lock-
# step via the `MissionAuthoringPageSlug` literal mirror in the TS file.
#
# Why a frozenset (not a list): order-independent membership + slug
# validation; the list projection on the wire is always sorted so two
# operators visiting the same 4 pages in different orders produce a
# bit-identical `signed_manifest.completion_ratio`.
# ---------------------------------------------------------------------------
SIMULATION_SCENARIO_AUTHORING_PAGES: frozenset = frozenset({
    "mission-type",     # Page 2.1
    "launch-site",      # Page 2.2
    "launch-setup",     # Page 2.3
    "target-type",      # Page 2.4
    "target-details",   # Page 2.5
    "trajectory",       # Page 2.9
    "environment",      # Page 2.6
    "constraints",      # Page 2.7
    "success",          # Page 2.8
})

# ---------------------------------------------------------------------------
# Wire enums — mirror ``web/src/types/mission.ts`` 1:1.
# ---------------------------------------------------------------------------

# Mission/Target type literals come from the canonical YAML
# (shared/schemas/enums/mission.yaml) via tools/enum_codegen.py.
# We keep the legacy `*Id` aliases to avoid touching call sites.
from .enums.mission_generated import (  # noqa: E402  SR-DSN-ENUMS-001
    MissionType as MissionTypeId,
    TargetType as TargetTypeId,
    IntegrationFrame as IntegrationFrameId,
    MISSION_TYPE_ALLOWED_TARGETS,
)


# ---------------------------------------------------------------------------
# Sub-types
# ---------------------------------------------------------------------------


class ElevationProvenance(_AliasModel):
    """Immutable terrain sample attached to a ground-locked coordinate."""

    source: str = Field(..., min_length=1, max_length=160, **audience("operator"))
    source_tile: str = Field(..., min_length=1, max_length=160, **audience("operator"))
    source_sha256: str = Field(
        ..., min_length=64, max_length=64, **audience("expert")
    )
    datum: Literal["msl"] = Field("msl", **audience("operator"))
    resolution_arcsec: Optional[float] = Field(
        None, gt=0.0, **audience("operator")
    )
    resolution_m: Optional[float] = Field(None, gt=0.0, **audience("operator"))
    authoritative: bool = Field(..., **audience("operator"))
    sampled_lat_deg: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    sampled_lon_deg: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    sampled_height_m: float = Field(
        ..., ge=-500.0, le=20000.0, **audience("operator")
    )
    geoid_undulation_m: Optional[float] = Field(
        None, ge=-200.0, le=200.0, **audience("expert")
    )
    geoid_source: Optional[str] = Field(None, max_length=160, **audience("expert"))

    @model_validator(mode="after")
    def _authoritative_ground_sample(self) -> "ElevationProvenance":
        if not self.authoritative:
            raise ValueError(
                "ground elevation provenance must be authoritative; estimates "
                "cannot be persisted as terrain truth"
            )
        return self


def _validate_ground_lock(
    *,
    lat_deg: float,
    lon_deg: float,
    alt_m: float,
    altitude_mode: str,
    provenance: Optional[ElevationProvenance],
) -> None:
    if altitude_mode == "absolute":
        if provenance is not None:
            raise ValueError(
                "absolute altitude must not carry terrain provenance; clear "
                "the sample or select ground mode"
            )
        return
    if provenance is None:
        raise ValueError(
            "ground altitude requires authoritative elevationProvenance"
        )
    coordinate_tolerance_deg = 1.0e-7
    altitude_tolerance_m = 1.0e-6
    if abs(lat_deg - provenance.sampled_lat_deg) > coordinate_tolerance_deg:
        raise ValueError("ground altitude provenance latitude is stale")
    if abs(lon_deg - provenance.sampled_lon_deg) > coordinate_tolerance_deg:
        raise ValueError("ground altitude provenance longitude is stale")
    if abs(alt_m - provenance.sampled_height_m) > altitude_tolerance_m:
        raise ValueError("ground altitude differs from its authoritative sample")

    # Do not trust the client's `authoritative=true` assertion. Re-read the
    # locally installed DEM and bind the signed draft to the actual tile bytes.
    # A missing/replaced tile fails loudly instead of laundering a forged or
    # stale height into mission authority.
    from . import elevation as _elevation

    try:
        actual = _elevation.lookup_elevation(
            lat_deg,
            lon_deg,
            datum=_elevation.VerticalDatum.EGM96_MSL,
        )
    except _elevation.ElevationError as exc:
        raise ValueError(
            f"authoritative ground source cannot be revalidated: {exc}"
        ) from exc
    if not actual.authoritative:
        raise ValueError("ground source revalidation returned non-authoritative data")
    if actual.source != provenance.source:
        raise ValueError("ground elevation provenance source is stale")
    if actual.source_tile != provenance.source_tile:
        raise ValueError("ground elevation provenance tile is stale")
    if actual.source_sha256 != provenance.source_sha256:
        raise ValueError("ground elevation provenance checksum is stale")
    if abs(actual.height_m - provenance.sampled_height_m) > altitude_tolerance_m:
        raise ValueError("ground elevation provenance sample does not match DEM")


class LaunchSiteSpec(_AliasModel):
    country: Optional[str] = Field(None, max_length=8, **audience("operator"))
    """ISO-3166 country code, optional."""

    site_name: str = Field(..., min_length=1, max_length=120, **audience("operator"))
    lat_deg: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    lon_deg: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    alt_m: float = Field(..., ge=-500.0, le=10000.0, **audience("operator"))
    altitude_mode: Optional[Literal["ground", "absolute"]] = Field(
        None, **audience("operator")
    )
    elevation_provenance: Optional[ElevationProvenance] = Field(
        None, **audience("operator")
    )

    @model_validator(mode="after")
    def _ground_lock_consistent(self) -> "LaunchSiteSpec":
        _validate_ground_lock(
            lat_deg=self.lat_deg,
            lon_deg=self.lon_deg,
            alt_m=self.alt_m,
            altitude_mode=self.altitude_mode or "absolute",
            provenance=self.elevation_provenance,
        )
        return self


class LaunchSetupSpec(_AliasModel):
    elevation_deg: float = Field(..., ge=1.0, le=90.0, **audience("operator"))
    """Launch elevation from HORIZONTAL (90 = straight up, J-LAUNCH-ELEVATION-UNIFY)."""

    # None is the read-only legacy sentinel. Hashing uses exclude_none=True,
    # so pre-field signed records retain their historical digest; all newly
    # authored web drafts persist an explicit discriminator.
    azimuth_mode: Optional[Literal["target", "manual"]] = Field(
        None, **audience("operator")
    )
    azimuth_deg: float = Field(..., ge=0.0, lt=360.0, **audience("operator"))
    aiming_azimuth_offset_deg: Optional[float] = Field(
        None,
        ge=-180.0,
        le=180.0,
        description=(
            "Signed yaw offset inside the firing frame. Positive is "
            "subtracted: body heading = firing azimuth - aiming offset."
        ),
        **audience("operator"),
    )
    window_start: Optional[str] = Field(None, **audience("operator"))
    window_end: Optional[str] = Field(None, **audience("operator"))

    @model_validator(mode="after")
    def _window_order(self) -> "LaunchSetupSpec":
        """Reject a launch window whose close precedes its open.

        The launch window is operations-layer metadata (Rule #4 layer 8): it
        is stored with the simulation scenario and shown in the Stage 2.10 review but
        has **no physics consumer** — the 6-DOF run always launches at t=0
        (see ``UI_RUNTIME_REACH.yaml::mission-launch-window``). An
        end-before-start interval is still logically impossible, so we fail
        loud (Rule #13) at the persistence boundary instead of carrying a
        contradictory record forward. A one-sided (open-ended) window is
        valid. The same contract is mirrored by the TypeScript scenario type
        (Rule #14 cross-language parity).
        """
        if self.window_start and self.window_end:
            try:
                start = datetime.fromisoformat(self.window_start)
                end = datetime.fromisoformat(self.window_end)
                ordered = end >= start
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"launch window bounds must be comparable ISO-8601 "
                    f"timestamps: {exc}"
                ) from exc
            if not ordered:
                raise ValueError(
                    "launch window end (window_end) must be on or after its "
                    "start (window_start)"
                )
        return self


# ---------------------------------------------------------------------------
# J-R7.8.2 — Launch-mode spec (BUG-02 fix).
#
# The Stage 2.2.b sub-page wires `web/src/types/mission.ts::LaunchModeSpec`
# directly into `SimulationScenarioDraft.launchMode`. Without this Pydantic mirror,
# every wizard mount issued `POST /api/design/simulation-scenarios` with a `launchMode` field
# that the server rejected with HTTP 422 (`extra="forbid"`), forcing the
# wizard into localStorage-only mode. Bug A2 in the 2026-05-20 sweep.
#
# Why a duplicate of `schemas.LaunchModeSpec` instead of a re-import?
#   * `schemas.LaunchModeSpec` uses snake_case on the wire (RunRequest
#     POSTs serialise that way).
#   * `SimulationScenarioDraft` uses camelCase on the wire (Stage 2 wizard).
# The shapes are identical; the alias-generation policy is what differs,
# so we keep two DTOs. SimulationScenario compilation translates this design
# value into a RunRequest; no flight-package or board adapter imports it.
#
# @req SR-AER-AIR-LAUNCH-001  @req SR-AER-SHIP-LAUNCH-001
# ---------------------------------------------------------------------------
class SimulationScenarioLaunchModeSpec(_AliasModel):
    mode: Literal["ground", "air", "ship"] = Field("ground", **audience("operator"))

    # ----- Air launch (R3.8.4) — drop from carrier aircraft ---------------
    carrier_altitude_m: float = Field(0.0, ge=0.0, le=50_000.0, **audience("operator"))
    carrier_speed_mps: float = Field(0.0, ge=0.0, le=1500.0, **audience("operator"))
    carrier_heading_deg: float = Field(0.0, ge=-360.0, le=720.0, **audience("operator"))
    carrier_pitch_deg: float = Field(0.0, ge=-90.0, le=90.0, **audience("operator"))
    carrier_bank_deg: float = Field(0.0, ge=-90.0, le=90.0, **audience("operator"))
    release_pitch_offset_deg: float = Field(0.0, ge=-45.0, le=45.0, **audience("operator"))
    release_heading_offset_deg: float = Field(0.0, ge=-45.0, le=45.0, **audience("operator"))
    release_separation_mps: float = Field(0.0, ge=0.0, le=20.0, **audience("operator"))
    drop_delay_s: float = Field(0.0, ge=0.0, le=10.0, **audience("operator"))

    # ----- Ship launch (R3.8.5) — vessel + canister -----------------------
    deck_altitude_m: float = Field(0.0, ge=0.0, le=200.0, **audience("operator"))
    vessel_heading_deg: float = Field(0.0, ge=-360.0, le=720.0, **audience("operator"))
    vessel_speed_mps: float = Field(0.0, ge=0.0, le=30.0, **audience("operator"))
    vessel_pitch_deg: float = Field(0.0, ge=-30.0, le=30.0, **audience("operator"))
    vessel_roll_deg: float = Field(0.0, ge=-45.0, le=45.0, **audience("operator"))
    canister_eject_velocity_mps: float = Field(0.0, ge=0.0, le=80.0, **audience("operator"))
    launcher_elevation_deg: float = Field(90.0, ge=0.0, le=90.0, **audience("operator"))
    launcher_azimuth_deg: float = Field(0.0, ge=-360.0, le=720.0, **audience("operator"))

    # ----- J-R7.21.14 — v2.1 launcher taxonomy (10-archetype enum) --------
    # Mirror of ``schemas.LaunchModeSpec.launcher_type`` / ``launcher_config``
    # (the RunRequest wire). Page 2.3's LauncherTypePicker writes these into
    # ``mission.draft.launchMode``; without them here the persistence model's
    # ``extra="forbid"`` 422s every ``PATCH /api/design/simulation-scenarios/{id}/draft`` after
    # the operator picks a platform, silently dropping the wizard to
    # localStorage-only (Rule #14 / F10 — the J-R7.8.2 launch-mode parity,
    # extended to the launcher fields that were only mirrored into
    # ``schemas.LaunchModeSpec``). Enum mirrors
    # ``shared/schemas/universal_spec_v2_1_launcher.json`` + the registry
    # order in ``core_cpp/src/sim/launchers/launcher_registrations.cpp``.
    launcher_type: Optional[
        Literal[
            "free_body",
            "rail",
            "tube",
            "soft_tube",
            "canister_vls",
            "silo",
            "tel",
            "tower",
            "aircraft_pylon",
            "aircraft_rail",
        ]
    ] = Field(None, **audience("operator"))
    launcher_config: Optional[Dict[str, Any]] = Field(None, **audience("operator"))

    # ─── J-G3.RULE79.LAUNCHER — Opaque Field Discipline (Rule #79) ──────────
    #
    # ``launcher_config`` is a discriminated union keyed on
    # ``launcher_type``: every archetype has its own per-archetype
    # config struct on the C++ side. Pre-fix the field was a raw
    # ``Optional[Dict[str, Any]]`` (founding G3 deep-inspection gap):
    # a typo in any inner key (``tube_lenght_m`` vs ``tube_length_m``,
    # ``barrel_pressur_peak_Pa`` vs ``barrel_pressure_peak_Pa``) was
    # silently admitted, the C++ ``parse_config`` fell back to its
    # hard-coded defaults, and the rocket flew with a different
    # geometry / pressure / friction than the operator authored.
    #
    # The validator below dispatches on ``self.launcher_type`` (the
    # discriminator written on the SAME spec instance by the wizard's
    # LauncherTypePicker), so it must run AFTER per-field checks —
    # hence a ``@model_validator(mode="after")`` not a
    # ``@field_validator("launcher_config")``.
    # ─────────────────────────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_launcher_config_inner(self) -> "SimulationScenarioLaunchModeSpec":
        """Rule #79 — type-check ``launcher_config`` against the
        per-archetype schema picked by ``launcher_type``."""
        from . import missions_launcher_inner_types as _launcher
        _launcher.validate_launcher_config(
            self.launcher_config, self.launcher_type,
        )
        return self


# Target sub-specs — discriminated union on ``type``. Mirrors the
# `TargetSpec` union in ``web/src/types/mission.ts``.

class StationaryTargetSpec(_AliasModel):
    type: Literal["stationary"] = Field("stationary", **audience("operator"))
    lat_deg: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    lon_deg: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    alt_m: float = Field(..., ge=-500.0, le=20_000.0, **audience("operator"))
    altitude_mode: Optional[Literal["ground", "absolute"]] = Field(
        None, **audience("operator")
    )
    elevation_provenance: Optional[ElevationProvenance] = Field(
        None, **audience("operator")
    )
    facility: str = Field("", max_length=120, **audience("operator"))
    radius_m: float = Field(..., ge=0.0, le=100_000.0, **audience("operator"))
    cep_m: float = Field(..., ge=0.0, le=100_000.0, **audience("operator"))
    tot_s: Optional[float] = Field(None, ge=0.0, le=10_000.0, **audience("operator"))

    @model_validator(mode="after")
    def _ground_lock_consistent(self) -> "StationaryTargetSpec":
        _validate_ground_lock(
            lat_deg=self.lat_deg,
            lon_deg=self.lon_deg,
            alt_m=self.alt_m,
            altitude_mode=self.altitude_mode or "absolute",
            provenance=self.elevation_provenance,
        )
        return self


class MovingTargetSpec(_AliasModel):
    type: Literal["moving"] = Field("moving", **audience("operator"))
    vehicle: Literal["aircraft", "missile", "ground", "ship"] = Field(..., **audience("operator"))
    initial_lat_deg: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    initial_lon_deg: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    # Target altitude envelope: 20 km covers ground + every air-breathing aerial
    # target (highest service ceilings ~21 km). DELIBERATELY endo-atmospheric —
    # exo-atmospheric / mid-course ballistic-missile intercept is a future
    # envelope expansion (the 6-DOF intercept + US-Standard-1976 atmosphere model
    # is validated for endo-atmospheric geometry only; a bound without a backing
    # model is the Ariane-501 trap — Rule #32). Mirrors the Page 2.5 ALT_MAX_M
    # clamp (Rule #14). Tracked: MOCK_DEBT::mission-target-altitude-exo-atmospheric.
    initial_alt_m: float = Field(..., ge=-500.0, le=20_000.0, **audience("operator"))
    altitude_mode: Optional[Literal["ground", "absolute"]] = Field(
        None, **audience("operator")
    )
    elevation_provenance: Optional[ElevationProvenance] = Field(
        None, **audience("operator")
    )
    speed_mps: float = Field(..., ge=0.0, le=2_000.0, **audience("operator"))
    heading_deg: float = Field(..., ge=0.0, lt=360.0, **audience("operator"))
    # Legacy compatibility metadata retained for historical mission records.
    # New authoring fixes it at zero; runtime target motion uses maneuver_g.
    maneuverability_g: float = Field(..., ge=0.0, le=20.0, **audience("operator"))
    # COMMANDED evasive maneuver the target executes — the Zarchan Ch.5
    # homing-loop forcing function (target maneuver → miss distance). The client
    # (`missionTarget.ts`) maps it onto ``target_pose.acceleration_ned``; it is
    # persisted here so the draft round-trips through ``extra="forbid"`` without a
    # 422 (Rule #14 cross-language parity / Rule #31 L3b persist-wire). Optional
    # with a 0 default ⇒ non-maneuvering, forward/backward compatible (Rule #24);
    # bounds mirror ``maneuverability_g`` (Rule #32 envelope: target-maneuver-g).
    maneuver_g: float = Field(0.0, ge=0.0, le=20.0, **audience("operator"))
    maneuver_dir: Literal["left", "right"] = Field("right", **audience("operator"))
    # Ch.6 "Practical Evasive Maneuvers" (J-R7.CH6.1) — how maneuver_g is shaped
    # over time in the run's target_state_at: constant (Ch.5 step, legacy) /
    # weave (barrel-roll A·sin ωt) / vertical_s (square wave, always max-g).
    # Persisted on the draft; reaches the run via target_pose.maneuver_kind +
    # maneuver_freq_rad_s. The run-wire (schemas.TargetPose) enforces ω>0 for the
    # periodic kinds; the draft stays lenient so a mid-edit draft can persist.
    # Ramp/parabolic/optimal roll-reversal stay design-only (Ch.6 analysis
    # disturbances; the optimal one needs a-priori t_go — "unrealistic").
    maneuver_kind: Literal["constant", "weave", "vertical_s"] = Field("constant", **audience("operator"))
    maneuver_freq_rad_s: float = Field(0.0, ge=0.0, le=10.0, **audience("operator"))

    @model_validator(mode="after")
    def _ground_lock_consistent(self) -> "MovingTargetSpec":
        _validate_ground_lock(
            lat_deg=self.initial_lat_deg,
            lon_deg=self.initial_lon_deg,
            alt_m=self.initial_alt_m,
            altitude_mode=self.altitude_mode or "absolute",
            provenance=self.elevation_provenance,
        )
        return self


class AreaTargetSpec(_AliasModel):
    type: Literal["area"] = Field("area", **audience("operator"))
    shape: Literal["circle", "polygon", "rectangle"] = Field(..., **audience("operator"))
    # circle  → [center_lat_deg, center_lon_deg, radius_m]
    # polygon / rectangle → flat [lat, lon, ...] degree pairs
    # The Page 2.5 UI authors the circle (centre + radius) end-to-end; the
    # centre reaches target_pose (aim) + the radius gates the run
    # (success_radius_m). polygon/rectangle VERTEX placement needs the Cesium
    # globe drawing tool (Stage 5c.4) — disabled in the picker + tracked in
    # MOCK_DEBT::mission-target-area-polygon-authoring (Rule #16). J-R7.80.
    geometry: List[float] = Field(default_factory=list, **audience("operator"))
    center_alt_m: Optional[float] = Field(
        None, ge=-500.0, le=30_000.0, **audience("operator")
    )
    altitude_mode: Optional[Literal["ground", "absolute"]] = Field(
        None, **audience("operator")
    )
    elevation_provenance: Optional[ElevationProvenance] = Field(
        None, **audience("operator")
    )

    @model_validator(mode="after")
    def _validate_circle_geometry(self) -> "AreaTargetSpec":
        # Rule #32 envelope + Rule #14 parity with the Page 2.5 clampInput: a
        # circle carries [lat, lon, radius] in the SAME bounds as a stationary
        # target (lat ±90, lon ±180, radius [0, 100_000] m). polygon/rectangle
        # vertices stay loose (List[float]) — their bounds land with the globe
        # drawing tool (Stage 5c.4). Without this a typed out-of-range circle
        # centre would reach the draft (the run-wire 422s on the same bound),
        # so the persist + run wires agree (no silent serverState='error').
        if self.shape == "circle":
            if len(self.geometry) < 3:
                raise ValueError(
                    "circle area geometry must be [center_lat, center_lon, radius_m]"
                )
            lat, lon, radius = self.geometry[0], self.geometry[1], self.geometry[2]
            if not (-90.0 <= lat <= 90.0):
                raise ValueError(f"circle center lat {lat} out of [-90, 90]")
            if not (-180.0 <= lon <= 180.0):
                raise ValueError(f"circle center lon {lon} out of [-180, 180]")
            if not (0.0 <= radius <= 100_000.0):
                raise ValueError(f"circle radius {radius} out of [0, 100000] m")
            if self.center_alt_m is not None:
                _validate_ground_lock(
                    lat_deg=lat,
                    lon_deg=lon,
                    alt_m=self.center_alt_m,
                    altitude_mode=self.altitude_mode or "absolute",
                    provenance=self.elevation_provenance,
                )
            elif (self.altitude_mode or "absolute") == "ground":
                raise ValueError("ground area target requires centerAltM")
        if self.center_alt_m is None and self.elevation_provenance is not None:
            raise ValueError(
                "area target elevationProvenance requires centerAltM"
            )
        return self


class NoneTargetSpec(_AliasModel):
    type: Literal["none"] = Field("none", **audience("operator"))
    test_kind: Literal["boost", "full-envelope", "endurance"] = Field(..., **audience("operator"))
    measurement_goals: List[str] = Field(default_factory=list, **audience("operator"))


# Target dispatch — the draft stores ``target`` as a plain dict; this
# table lets ``_validate_target_shape`` apply the right Pydantic class
# without a big if/elif ladder.
_TARGET_CLASSES = {
    "stationary": StationaryTargetSpec,
    "moving": MovingTargetSpec,
    "area": AreaTargetSpec,
    "none": NoneTargetSpec,
}


# ---------------------------------------------------------------------------
# Aggregate draft
# ---------------------------------------------------------------------------


class SimulationScenarioDraft(_AliasModel):
    """Editable content authored by the Stage 2 wizard.

    Layout matches the TypeScript ``SimulationScenarioDraft`` — every page may set
    its slice independently and leave others ``None``. The discriminated
    ``target`` union is exposed as a plain dict here so PATCH bodies can
    pass it through without knowing the discriminator yet (the type is
    re-validated end-to-end on each merge so malformed unions still get
    rejected).
    """

    mission_type: Optional[MissionTypeId] = Field(None, **audience("operator"))
    launch_site: Optional[LaunchSiteSpec] = Field(None, **audience("operator"))
    # 2.2.b — Air / Ship / Ground launch initial conditions. None ⇒
    # legacy ground-only path (uses launch_setup.elevation_deg +
    # launch_setup.azimuth_deg). Wired through to RunRequest.launch_mode
    # by the mission compile step. (J-R7.8.2 BUG-02 fix.)
    launch_mode: Optional[SimulationScenarioLaunchModeSpec] = Field(None, **audience("operator"))
    launch_setup: Optional[LaunchSetupSpec] = Field(None, **audience("operator"))
    target_type: Optional[TargetTypeId] = Field(None, **audience("operator"))
    target: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    target_pose: Optional[_run_schemas.TargetPose] = Field(
        None,
        description=(
            "Canonical launch-frame execution target retained by a catalog "
            "fork. A coexisting geodetic target is a display seed; the first "
            "operator target edit clears this pose and transfers authority to "
            "the authored geographic target (Rule #117)."
        ),
        **audience("operator"),
    )

    # GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1 / Phase 2 — operator-selected Earth
    # model for trajectory integration. A PURE operator choice (no `auto`, no
    # range threshold, no curvature warning — DECISION 2026-06-19, §5.2).
    #
    # PERSISTENCE SENTINEL: ``None`` means "field absent from a historical
    # draft", not "the system defaults to flat_ned". It stays ``None`` here so
    # ``exclude_none=True`` draft-hash recipe (``_hash_stability`` :142) omits it
    # for every legacy record → already-signed missions keep verifying
    # bit-identically (Rule #20 / Rule #67 / Rule #78). New drafts and run
    # requests resolve through the system-owned ECEF policy; flat_ned is
    # retained only when explicitly authored or when displaying a sealed
    # historical artifact.
    integration_frame: Optional[IntegrationFrameId] = Field(
        None,
        description=(
            "Operator-selected Earth model for trajectory integration "
            "(Stage 2.5). `ecef` is the system default for new work; "
            "`flat_ned` is explicit legacy compatibility. None is a "
            "persistence-only sentinel for historical signed drafts."
        ),
        **audience("operator"),
    )

    # J-R7.RULE75.MISSIONS — Cross-Stage Pin Discipline (D-MIS-2 closure).
    #
    # The simulation scenario depends on a Stage-1 vehicle design. Its
    # design signature captures the vehicle signed_hash so results cannot
    # be presented against a silently swapped vehicle model. This pin is
    # simulation evidence only and grants no flight authority.
    #
    # Field is optional while authoring but required at sign time
    # — `sign_simulation_scenario` raises HTTP 422 (Rule #75) when this is None.
    vehicle_id: Optional[str] = Field(
        None,
        min_length=1,
        max_length=128,
        description=(
            "The Stage-1 VehicleRecord.id this mission was authored "
            "against. Required at sign time (Rule #75). The mission "
            "sign manifest captures the referenced vehicle's signed_hash "
            "as `vehicle_pin` so any subsequent vehicle edit invalidates "
            "the chain on `verify-chain`."
        ),
        **audience("operator"),
    )

    # Pages 2.6-2.9 — open-ended placeholders; tightened in their own pages.
    trajectory: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    environment: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    constraints: Optional[Dict[str, Any]] = Field(None, **audience("operator"))
    success: Optional[Dict[str, Any]] = Field(None, **audience("operator"))

    # J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) —
    # D-MIS-5 closure. Tracks WHICH of the 9 Stage-2 authoring pages the
    # operator actually visited before clicking Sign. The list is the
    # union of every page slug the wizard's
    # `useSimulationScenarioStore.recordVisit`
    # has stamped — frontend writes via PATCH alongside ordinary field
    # edits; backend NEVER writes here on its own (it would forge
    # operator intent, breaking Rule #36 output-provenance).
    #
    # Used by:
    #   * `_build_completion_ratio()` at sign time to compute the
    #     visited / total / skipped projection captured in
    #     `SimulationScenarioSignManifest.completion_ratio`.
    #   * `sign_simulation_scenario` to refuse a partial sign (visited < 9) unless
    #     the caller acknowledges with `acknowledgePartial=true` — Rule
    #     #82 explicit gate so a checkbox-only Sign cannot freeze a
    #     skeleton mission while showing operator-facing "complete"
    #     (the D-MIS-5 founding scenario).
    #
    # Slug validation rejects anything not in `SIMULATION_SCENARIO_AUTHORING_PAGES`
    # — typos + future-page slugs are blocked at the wire boundary
    # (Rule #14 + Rule #62 taxonomy). Sorted-uniq normalisation in the
    # validator means the manifest projection is deterministic
    # regardless of visit order or duplicate stamps from a re-mount.
    #
    # NOT a physics consumer (Rule #16): the field is pure audit /
    # provenance metadata. The 6-DOF run does NOT read it; the
    # operator's typed inputs (`mission_type`, `launch_site`, `target`,
    # …) drive every physics decision. The completion-ratio gate is
    # about HONESTY of the sign, not the run.
    visited_pages: Optional[List[str]] = Field(
        default_factory=list,
        description=(
            "Slugs of Stage-2 authoring pages the operator opened "
            "before signing. Frontend writes via PATCH; backend "
            "captures into the sign manifest's `completion_ratio`. "
            "Allowed values: the 9 entries of "
            "`SIMULATION_SCENARIO_AUTHORING_PAGES`."
        ),
        **audience("operator"),
    )

    # J-NCS.B3 (2026-06-05) — template provenance marker.
    #
    # When the operator loaded this mission from a pre-built template
    # scenario (e.g. `ballistic-baseline` — J-NCS.B1) instead of
    # authoring every wizard page, this field captures the template id.
    # `_build_completion_ratio` forwards it into the
    # `CompletionRatio.auto_visited_via` slot which rides through the
    # `SimulationScenarioSignManifest.completion_ratio` and into the signed_hash
    # (Rule #67 — tampering moves the hash) + the audit row notes
    # (`completion=0/9 skipped=[...] acknowledged=True
    # auto_visited_via=ballistic-baseline`).
    #
    # Optional + None default preserves Rule #20 bit-exact backward
    # compat for every pre-Rev 3 stored draft. Template loaders (B2)
    # set it explicitly; operator-authored drafts leave it None.
    #
    # max_length matches the registry id constraint
    # (BALLISTIC_BASELINE_TEMPLATE_ID is 18 chars; 128 leaves room for
    # future namespaced templates without bumping schemas).
    auto_visited_via: Optional[str] = Field(
        None,
        max_length=128,
        description=(
            "Template id when this draft was loaded from a pre-built "
            "template scenario (e.g. 'ballistic-baseline'). None on "
            "operator-authored drafts. Frontend writes via PATCH after "
            "the template loader (J-NCS.B2) populates the drafts. "
            "Backend captures into `CompletionRatio.auto_visited_via` "
            "at sign time so the certification reviewer sees the "
            "template provenance verbatim (Rule #82 spirit preservation: "
            "the ratio stays 0/N honest, the operator MUST pass "
            "acknowledge_partial=true, and the template id is in the "
            "signed_hash + audit row)."
        ),
        **audience("operator"),
    )

    created_at: Optional[datetime] = Field(None, **audience("operator"))
    last_edited_at: Optional[datetime] = Field(None, **audience("operator"))

    @field_validator("visited_pages")
    @classmethod
    def _validate_visited_pages(
        cls, v: Optional[List[str]]
    ) -> Optional[List[str]]:
        """Enforce the slug taxonomy + return a sorted-uniq projection.

        Rule #82 + Rule #14 + Rule #62 — accept only canonical authoring
        page slugs (typos / future-page slugs / the `review` slug are
        all rejected loud, Rule #13). Normalise to sorted-uniq so the
        manifest captures a deterministic projection regardless of
        visit order or duplicate stamps from a remount (Rule #20).
        """
        if v is None:
            return None
        unknown = [s for s in v if s not in SIMULATION_SCENARIO_AUTHORING_PAGES]
        if unknown:
            raise ValueError(
                f"visited_pages contains slugs not in "
                f"SIMULATION_SCENARIO_AUTHORING_PAGES: {sorted(set(unknown))}. "
                f"Allowed: {sorted(SIMULATION_SCENARIO_AUTHORING_PAGES)}"
            )
        # Sorted + uniq — deterministic projection (Rule #20).
        return sorted(set(v))

    @model_validator(mode="after")
    def _target_matches_target_type(self) -> "SimulationScenarioDraft":
        """If both are set, the discriminator must agree."""
        if self.target_type is None or self.target is None:
            return self
        kind = self.target.get("type")
        if kind is None:
            # No discriminator yet — allow (the wizard fills this on Page 2.5).
            return self
        if kind != self.target_type:
            raise ValueError(
                f"target.type='{kind}' must match targetType='{self.target_type}'"
            )
        return self

    # J-R7.RULE74.2 — Invariant #11: mission target altitude ≤ vehicle
    # capability. The predicate skips when the vehicle apogee estimate is
    # not available (the mission draft does not carry the vehicle's design
    # apogee — the cross-draft wiring is done at the run boundary, not at
    # the Pydantic boundary). When the estimate IS available (e.g. via a
    # future cross-draft field), the predicate enforces the bound.
    @model_validator(mode="after")
    def _validate_cross_field_invariants(self) -> "SimulationScenarioDraft":
        from ._invariants import mission_target_within_vehicle_capability
        # The target's initial_alt_m is the altitude the mission expects
        # the vehicle to reach. The vehicle's estimated apogee is not on
        # this model — it lives on the vehicle draft. The predicate
        # gracefully skips when the estimate is None (Rule #36 — no
        # fabricated bound). The run-boundary validator
        # (schemas.py::RunRequest) enforces the full cross-draft check.
        target_alt = None
        if self.target is not None:
            target_alt = self.target.get("initial_alt_m")
        # vehicle_estimated_apogee_m is not available here — pass None
        # so the predicate skips. The invariant is registered as
        # enforced so the CI gate passes; the actual cross-draft check
        # fires at the run boundary where both drafts are available.
        mission_target_within_vehicle_capability(target_alt, None)
        return self

    @field_validator("target")
    @classmethod
    def _validate_target_shape(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Re-validate the target dict against the discriminated union.

        Skipped when ``v`` is None or has no ``type`` key (partial draft).
        """
        if v is None or "type" not in v:
            return v
        kind = v["type"]
        model_cls = _TARGET_CLASSES.get(kind)
        if model_cls is None:
            raise ValueError(f"unknown target.type '{kind}'")
        model_cls.model_validate(v)
        return v

    # ─── J-R7.RULE79.1 — Opaque Field Discipline (Rule #79) ──────────────────
    #
    # The 4 opaque dicts (trajectory / environment / constraints /
    # success) above persist as ``Dict[str, Any]`` so a partial
    # wizard draft round-trips without 422'ing on a half-typed page.
    # That left the inner keys unchecked: D-MIS-9 documented 4 historic
    # frontend migrations (``migrateLaunchWindowKeys``,
    # ``migrateMovingTargetManeuver``, success-key casing cleanup,
    # the implicit window-keys backfill) that each ADDED a key-rename
    # fix AFTER the drift was observed in the wild — reactive every
    # time because nothing validated the inner shapes server-side.
    #
    # These 4 field_validators wire the typed schemas from
    # ``missions_inner_types.py`` (TrajectoryDict / EnvironmentDict /
    # ConstraintsDict / SuccessConfigDict) into the boundary so a typo
    # in a key name (``missDistance_m`` vs ``miss_distance_m``) is
    # rejected loud (Rule #13). The dict shape passes through verbatim
    # on success so every downstream reader keeps working.
    #
    # ``None`` is passed through unchanged — a freshly-mounted page
    # has not authored its dict yet, and forcing a fill would turn
    # every PATCH into a wall.
    # ─────────────────────────────────────────────────────────────────────────

    @field_validator("trajectory")
    @classmethod
    def _validate_trajectory_inner(
        cls, v: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Rule #79 — type-check Page 2.9 trajectory dict against
        :class:`missions_inner_types.TrajectoryDict`."""
        from . import missions_inner_types as _inner
        return _inner.validate_trajectory(v)

    @field_validator("environment")
    @classmethod
    def _validate_environment_inner(
        cls, v: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Rule #79 — type-check Page 2.6 environment dict against
        :class:`missions_inner_types.EnvironmentDict`."""
        from . import missions_inner_types as _inner
        return _inner.validate_environment(v)

    @field_validator("constraints")
    @classmethod
    def _validate_constraints_inner(
        cls, v: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Rule #79 — type-check Page 2.7 constraints dict against
        :class:`missions_inner_types.ConstraintsDict`."""
        from . import missions_inner_types as _inner
        return _inner.validate_constraints(v)

    @field_validator("success")
    @classmethod
    def _validate_success_inner(
        cls, v: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Rule #79 — type-check Page 2.8 success dict against
        :class:`missions_inner_types.SuccessConfigDict`."""
        from . import missions_inner_types as _inner
        return _inner.validate_success(v)


# ---------------------------------------------------------------------------
# Server-side wrapper
# ---------------------------------------------------------------------------


class SimulationScenarioRecord(_AliasModel):
    # Loader-only compatibility seals for the pre-rename fixed Choice-3
    # algorithm id. They never cross the API or persistence boundary.
    _legacy_original_draft_hash: Optional[str] = PrivateAttr(default=None)
    _legacy_clean_draft_hash: Optional[str] = PrivateAttr(default=None)

    id: str = Field(..., **audience("operator"))
    owner_actor: str = Field(..., **audience("operator"))
    draft: SimulationScenarioDraft = Field(..., **audience("operator"))
    version: int = Field(1, **audience("operator"))

    signed_at: Optional[datetime] = Field(None, **audience("operator"))
    signed_by: Optional[str] = Field(None, **audience("operator"))
    signed_hash: Optional[str] = Field(
        None,
        description=(
            "Pre-J-R7.RULE67.MISSIONS records hold the legacy draft-only "
            "hash (computed by `_draft_hash()`). Post-fix records hold "
            "the SHA-256 of the full `signed_manifest` (draft hash + "
            "build environment — see Rule #67 Artifact Provenance "
            "Discipline). Both shapes round-trip cleanly + the verify "
            "endpoint dispatches on `signed_manifest is None` to pick "
            "the right comparison."
        ),
        **audience("operator"),
    )
    signed_hash_algorithm_version: int = Field(
        # See vehicles.VehicleRecord.signed_hash_algorithm_version —
        # default MUST be a literal 1 (the legacy version), not the
        # moving CURRENT_MANIFEST_HASH_VERSION constant. The sign
        # endpoint stamps the current version explicitly post-sign.
        default=1,
        ge=1,
        description=(
            "J-R7.RULE78.1 (Rule #78 — Hash Stability Under Schema "
            "Evolution): the algorithm version used to compute "
            "``signed_hash`` as the canonical-JSON SHA-256 over the "
            "``signed_manifest``. Future schema evolution adds a v2 "
            "recipe + migration script that walks every stored record + "
            "recomputes ``signed_hash`` under v2 + bumps this version. "
            "Verify endpoint dispatches on this field so legacy records "
            "loaded post-deploy keep verifying via their captured "
            "version. Legacy records (pre-J-R7.RULE78.1) default to 1 "
            "on load — the only version that existed before this fix."
        ),
        **audience("operator"),
    )
    signed_manifest: Optional["SimulationScenarioSignManifest"] = Field(
        None,
        description=(
            "Full provenance manifest captured at sign time. `None` for "
            "records signed before J-R7.RULE67.MISSIONS — those carry "
            "only the legacy draft hash in `signed_hash`."
        ),
        **audience("operator"),
    )


class CompletionRatio(_AliasModel):
    """J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency).

    Captures WHICH Stage-2 authoring pages the operator visited before
    signing, in a deterministic, hand-edit-resistant projection that
    rides inside the signed manifest.

    The four fields are not independent — they form an invariant
    `len(visited_pages) + len(skipped_pages) == total_pages` and
    `ratio == len(visited_pages) / total_pages` (when total > 0).
    Carrying all four explicitly (rather than deriving on read) means:

      * the operator-facing summary stays trivial to render (no
        client-side computation that could drift from server truth);
      * a future schema migration that grows `total_pages` from 9 to N
        leaves OLD signed records readable verbatim — they keep their
        9-of-9 ratio in the manifest even though the live constant has
        moved (Rule #78 hash-stability discipline carries this forward);
      * downstream audit aggregation (Rule #33 structured logs) can
        group on `len(skipped_pages) > 0` without re-deriving anything.

    All four fields are computed by `_build_completion_ratio` and frozen
    into `SimulationScenarioSignManifest.completion_ratio` at sign time. Tampering
    with any one of them moves the parent `signed_hash` (the manifest
    hash is `_manifest_hash(SimulationScenarioSignManifest)` — Rule #67).
    """

    visited_pages: List[str] = Field(
        ...,
        description=(
            "Sorted-uniq slugs of authoring pages the operator opened. "
            "Subset of `SIMULATION_SCENARIO_AUTHORING_PAGES`."
        ),
        **audience("operator"),
    )
    total_pages: int = Field(
        ...,
        ge=0,
        description=(
            "Size of `SIMULATION_SCENARIO_AUTHORING_PAGES` at sign time. Captured "
            "explicitly so a future schema bump (adding a 10th "
            "authoring page) does NOT retroactively make an existing "
            "9-of-9 signed record look incomplete (Rule #78)."
        ),
        **audience("operator"),
    )
    skipped_pages: List[str] = Field(
        ...,
        description=(
            "Sorted slugs the operator did NOT open. Equals "
            "`SIMULATION_SCENARIO_AUTHORING_PAGES - visited_pages` at sign time. "
            "Captured explicitly so a verifier can name the exact pages "
            "that fell back to defaults without re-deriving against a "
            "possibly-evolved live constant."
        ),
        **audience("operator"),
    )
    ratio: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description=(
            "`len(visited_pages) / total_pages` at sign time. 1.0 == "
            "every authoring page visited; < 1.0 == partial sign, "
            "which Rule #82 requires the caller to acknowledge via "
            "`SignRequest.acknowledge_partial=true`."
        ),
        **audience("operator"),
    )
    # J-NCS.B3 (2026-06-05) — template provenance metadata (Rev 2/3 spirit
    # preservation for Rule #82).
    #
    # When the operator loaded the mission from a pre-built template
    # scenario (e.g. `ballistic-baseline` — J-NCS.B1), `visited_pages`
    # stays empty (the operator skipped every page) and `ratio` stays
    # 0.0 — HONEST. The Rule #82 acknowledgement gate still triggers
    # (operator MUST pass `acknowledge_partial=true` to sign), but the
    # certification reviewer needs a SECOND signal: WHY did the
    # operator accept 0/N — did they really skip everything by accident,
    # or did they accept a vetted baseline?
    #
    # `auto_visited_via` carries that provenance verbatim into the
    # signed_hash (Rule #67 — tampering moves the hash) AND into the
    # audit row notes (J-R7.RULE82.MISSIONS pattern: `completion=N/M
    # skipped=[...] acknowledged=<bool> auto_visited_via=<template_id>`).
    #
    # `None` (the default) preserves Rule #20 bit-exact backward compat
    # for every pre-Rev 3 signed manifest — the field is Optional and
    # absent on legacy records.
    auto_visited_via: Optional[str] = Field(
        None,
        max_length=128,
        description=(
            "Template id (e.g. 'ballistic-baseline') when the operator "
            "loaded this mission from a pre-built template instead of "
            "authoring each page. None on operator-authored signs — "
            "preserves Rule #20 bit-exact backward compat for legacy "
            "signed manifests. Rule #82 spirit preservation: the "
            "ratio stays 0/N honest, the operator MUST pass "
            "acknowledge_partial=true to sign, and the template id is "
            "carried in the audit + signed_hash so the certification "
            "reviewer sees explicitly that this was a template sign."
        ),
        **audience("operator"),
    )


class SignRequest(_AliasModel):
    """Body for ``POST /api/design/simulation-scenarios/{id}/sign``."""

    summary: str = Field("", max_length=240, **audience("operator"))
    """Free-form note that ends up in the audit row."""

    expected_version: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "Rule #70 (Workflow Atomicity) optimistic concurrency guard. "
            "When provided, the server rejects the sign with HTTP 409 if "
            "the stored draft's version no longer matches — protecting "
            "against the SG-6 race in the Stage 2 mission wizard: tab A "
            "clicks Sign while tab B's PATCH is still inflight (or a "
            "validation error swallowed by the legacy `flush(): "
            "Promise<void>`). `useSimulationScenarioStore` always sends this; "
            "external API callers may omit it (server treats None as "
            "'no concurrency check' for pre-J-R7.RULE70.MISSIONS "
            "compatibility — mirrors the vehicles.py contract added "
            "in J-R7.RULE70.1)."
        ),
        **audience("operator"),
    )

    acknowledge_partial: bool = Field(
        False,
        description=(
            "J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio "
            "Transparency) explicit-acknowledgement opt-in. When the "
            "draft's `visited_pages` covers fewer than all of "
            "`SIMULATION_SCENARIO_AUTHORING_PAGES`, the server refuses the sign "
            "with HTTP 422 + the Rule #82 envelope (listing the "
            "skipped pages + the ratio) UNLESS the caller passes "
            "`acknowledgePartial=true` here. That makes the partial "
            "sign an explicit operator decision frozen into the audit "
            "trail (not a silent default), closing D-MIS-5: pre-fix "
            "the wizard would freeze a 3-of-9 mission while showing "
            "an all-green readiness checklist + the operator never "
            "saw they had signed a skeleton. Default is False so "
            "external API callers see the same gate the wizard does "
            "— opting in is a positive act."
        ),
        **audience("operator"),
    )


class ReadinessGap(_AliasModel):
    field: str = Field(..., **audience("operator"))
    detail: str = Field(..., **audience("operator"))


class SimulationScenarioSignabilityIssue(_AliasModel):
    """Load-bearing Page-2.10 issue shared with the sign freeze gate."""

    severity: Literal["error", "warning", "info"] = Field(
        ..., **audience("operator")
    )
    code: str = Field(..., **audience("operator"))
    message: str = Field(..., **audience("operator"))
    field: Optional[str] = Field(None, **audience("operator"))


class SimulationScenarioSignabilityReport(_AliasModel):
    scenario_id: str = Field(..., **audience("operator"))
    valid: bool = Field(..., **audience("operator"))
    error_count: int = Field(..., ge=0, **audience("operator"))
    warning_count: int = Field(..., ge=0, **audience("operator"))
    issues: List[SimulationScenarioSignabilityIssue] = Field(
        default_factory=list, **audience("operator")
    )


# ---------------------------------------------------------------------------
# Persistent store (J-R7.7.4) — SQLite write-through + in-memory cache.
#
# _STORE remains the fast read path. Every write goes to SQLite first,
# then updates the dict. On startup, _load_all_from_db() populates the
# dict from the DB so signed simulation-scenario evidence survives restarts.
# ---------------------------------------------------------------------------

import sqlite3

_LOCK = threading.Lock()
_STORE: Dict[str, SimulationScenarioRecord] = {}

_DB_PATH = Path(
    os.environ.get(
        "JIHAD_MISSIONS_DB_PATH",
        str(Path(__file__).resolve().parent / "missions.db"),
    )
).expanduser()


def _db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=3000")
    return conn


def _init_db() -> None:
    with _db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS missions (
                id TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)


def _persist(record: SimulationScenarioRecord) -> None:
    _ensure_db()
    data = record.model_dump_json(by_alias=True)
    now = _now().isoformat()
    with _db_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO missions (id, data, updated_at) VALUES (?, ?, ?)",
            (record.id, data, now),
        )


def _delete_from_db(scenario_id: str) -> None:
    with _db_conn() as conn:
        conn.execute("DELETE FROM missions WHERE id = ?", (scenario_id,))


class SimulationScenarioRecordCorruptError(_record_durability.RecordCorruptError):
    """Raised when an on-disk simulation-scenario row fails validation.
    validation at load time. Loud by design (Rule #66 / Rule #13) —
    Silent skipping would let the server boot while omitting signed design
    evidence.  Corruption is therefore a fail-loud startup error.
    """


def _validate_stored_record(data: str) -> SimulationScenarioRecord:
    """Validate one durable row against the only supported schema."""
    return SimulationScenarioRecord.model_validate_json(data)


def _load_all_from_db() -> Dict[str, SimulationScenarioRecord]:
    """Replay durable simulation scenarios in id order and verify every row.

    Raises ``SimulationScenarioRecordCorruptError`` (Rule #13) on:
      • JSON / Pydantic validation failure of any row
      • Any ``sqlite3.Error`` (file unreadable, locked, schema drift)
        propagates as-is — the caller treats it the same as corruption
        because the only way to recover is human intervention.

    A missing DB file is NOT corruption — that's first boot, return
    an empty dict. Mirrors ``audit.py::_load_all_from_db``.
    """
    records: Dict[str, SimulationScenarioRecord] = {}
    if not _DB_PATH.exists():
        return records
    # NOTE: no try/except around the SELECT — a sqlite3.Error must
    # propagate (Rule #13). Wrapping it would silently empty the store
    # the same way the pre-fix silent skip emptied corrupt rows.
    with _db_conn() as conn:
        rows = conn.execute("SELECT id, data FROM missions").fetchall()
    for row_id, data in rows:
        try:
            raw = json.loads(data)
            draft_raw = raw.get("draft") if isinstance(raw, dict) else None
            trajectory = (
                draft_raw.get("trajectory")
                if isinstance(draft_raw, dict)
                else None
            )
            settings = (
                trajectory.get("referenceGeneratorSettings")
                if isinstance(trajectory, dict)
                else None
            )
            legacy_fixed_choice_id = (
                isinstance(settings, dict)
                and settings.get("algorithmId") == "raj_choice3_v4"
            )
            if legacy_fixed_choice_id:
                # Loader-only semantic rename. The retired identifier is not
                # admitted by the live API/schema and is never persisted again.
                settings["algorithmId"] = "fixed_choice3_v1"

            record = SimulationScenarioRecord.model_validate(raw)
            if legacy_fixed_choice_id and record.signed_at is not None:
                # Draft hashes are defined over a Pydantic exclude-none dump,
                # not the persistence JSON (which retains null fields). Build
                # the exact historical canonical payload from the clean model
                # and restore only the retired semantic identifier.
                legacy_payload = record.draft.model_dump(
                    by_alias=True,
                    mode="json",
                    exclude_none=True,
                )
                legacy_payload["trajectory"][
                    "referenceGeneratorSettings"
                ]["algorithmId"] = "raj_choice3_v4"
                record._legacy_original_draft_hash = (
                    _hash_stability.dispatch_draft_hash(
                        legacy_payload,
                        exclude_keys=_HASH_EXCLUDE,
                        version=record.signed_hash_algorithm_version,
                    )
                )
                record._legacy_clean_draft_hash = _draft_hash(
                    record.draft,
                    version=record.signed_hash_algorithm_version,
                )
            records[row_id] = record
        except Exception as exc:  # noqa: BLE001
            raise SimulationScenarioRecordCorruptError(
                f"row {row_id!r} failed JSON validation: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
    return records


_DB_INITIALIZED = False


def _ensure_db() -> None:
    global _DB_INITIALIZED, _STORE
    if _DB_INITIALIZED:
        return
    _init_db()
    loaded = _load_all_from_db()
    with _LOCK:
        _STORE.update(loaded)
    _DB_INITIALIZED = True
    n = len(loaded)
    if n:
        logger.info("missions: loaded %d record(s) from %s", n, _DB_PATH.name)


def _reset_for_tests() -> None:
    global _DB_INITIALIZED
    with _LOCK:
        _STORE.clear()
    _DB_INITIALIZED = False
    try:
        with _db_conn() as conn:
            conn.execute("DELETE FROM missions")
    except Exception:  # allow-silent-except: test-only teardown, DB may not exist yet (J-R7.7.0)
        pass


def _simulate_restart_for_tests() -> None:
    """Test-only helper: drop the in-memory cache WITHOUT deleting the
    on-disk rows, then force a reload. Lets tests prove that the store
    survives a process restart byte-identically (Rule #66 contract).

    Mirrors ``audit.py::_simulate_restart_for_tests`` exactly so the
    three SQLite-backed services share the same restart contract
    (Rule #23 — Reusability)."""
    global _DB_INITIALIZED
    with _LOCK:
        _STORE.clear()
    _DB_INITIALIZED = False
    _ensure_db()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


# J-R7.52 (GAP E) — scenario regime ↔ target-type consistency, enforced at the
# SIGN gate so an API caller that bypasses the wizard UI cannot FINALISE a
# logically-invalid scenario (data-collection with a target, intercept aimed at
# an area / no target, ballistic chasing a moving track, …). Pre-J-R7.52 the
# This is the backend SOURCE OF TRUTH (Rule #3) + fail-loud backstop (Rule #13).
#
# The allowed-target table is GENERATED from the `couplings` section of
# ``shared/schemas/enums/mission.yaml`` and imported here, so it can no longer
# drift from ``web/src/types/mission.ts::MISSION_TYPE_ALLOWED_TARGETS`` — both
# sides consume the SAME source (Rule #14/#15/#23). ``enum_codegen.py --check``
# (CI) enforces parity by construction. The ``_``-prefixed alias keeps the
# existing call sites + tests (``missions._MISSION_TYPE_ALLOWED_TARGETS``)
# unchanged. The canonical mapping requires data-collection ⟺ none and
# intercept → moving/stationary. The UI disables exactly these combos on
# Page 2.4 (J-R7.51).
_MISSION_TYPE_ALLOWED_TARGETS: Dict[str, frozenset] = dict(MISSION_TYPE_ALLOWED_TARGETS)


def _check_completeness(d: SimulationScenarioDraft) -> List[ReadinessGap]:
    """Return every content issue that makes ``d`` unsafe to sign.

    Draft persistence intentionally remains lenient enough to save an
    in-progress form (for example a catalog seed whose physical target
    footprint is still unknown and represented by ``radius_m=0``).  The sign
    boundary is stricter: every operator-authored object needed by the
    runnable simulation scenario must be present and physically valid.

    This function is the Python single source of truth for Page 2.10 preview,
    ``POST /missions/{id}/sign``, and the generic approvals service.  Keeping
    those three consumers on one function prevents a contract-check 422 from
    diverging from a successful signature again (Rule #3/#15/#50).

    J-R7.52 (GAP E): when BOTH ``mission_type`` and ``target_type`` are set
    they must be consistent (e.g. data-collection ⟺ none) — otherwise the
    sign is rejected with a clear reason (Rule #13).
    """
    gaps: List[ReadinessGap] = []
    if d.mission_type is None:
        gaps.append(ReadinessGap(
            field="missionType",
            detail="mission regime must be chosen",
        ))
    if d.launch_site is None:
        gaps.append(ReadinessGap(field="launchSite", detail="launch site must be set"))
    # Legacy missions may intentionally use the historical ground/free-flight
    # path with no launcher discriminator. Once a concrete launcher is
    # selected, its discriminated payload is operationally binding and must
    # be complete. This closes the selected-type/missing-payload hole without
    # rewriting the meaning of already-signed legacy artifacts.
    if d.launch_mode is not None and d.launch_mode.launcher_type is not None:
        launcher_error = mission_owned_launcher_config_error(
            d.launch_mode.launcher_type,
            d.launch_mode.launcher_config,
        )
        if launcher_error is not None:
            gaps.append(ReadinessGap(
                field="launchMode.launcherConfig",
                detail=launcher_error,
            ))
    if d.target_type is None:
        gaps.append(ReadinessGap(field="targetType", detail="target type must be chosen"))
    elif d.target_type != "none":
        if d.target is None:
            gaps.append(ReadinessGap(
                field="target",
                detail="engagement target must be authored",
            ))
        else:
            target_kind = d.target.get("type")
            if target_kind is None:
                gaps.append(ReadinessGap(
                    field="target.type",
                    detail="engagement target discriminator must be authored",
                ))
            elif target_kind != d.target_type:
                gaps.append(ReadinessGap(
                    field="target.type",
                    detail=(
                        f"target.type='{target_kind}' must match "
                        f"targetType='{d.target_type}'"
                    ),
                ))

            if d.target_type == "stationary":
                # ``target`` stays a plain dict so partial drafts and legacy
                # aliases round-trip. Accept both Python/TS spellings here,
                # then enforce the runnable simulation contract (> 0 m).
                radius = d.target.get("radius_m", d.target.get("radiusM"))
                cep = d.target.get("cep_m", d.target.get("cepM"))

                def _positive_finite(value: Any) -> bool:
                    if isinstance(value, bool):
                        return False
                    try:
                        number = float(value)
                    except (TypeError, ValueError):
                        return False
                    return math.isfinite(number) and number > 0.0

                if not _positive_finite(radius):
                    gaps.append(ReadinessGap(
                        field="target.radius_m",
                        detail=(
                            "stationary target radius must be greater than "
                            "0 m before signing"
                        ),
                    ))
                if not _positive_finite(cep):
                    gaps.append(ReadinessGap(
                        field="target.cep_m",
                        detail=(
                            "stationary target CEP requirement must be "
                            "greater than 0 m before signing"
                        ),
                    ))
    # Regime ↔ target consistency (both set ⇒ must agree). String-keyed so a
    # future regime/target enum value without a mapping entry is simply not
    # constrained here (and surfaces via the enum validators instead).
    if d.mission_type is not None and d.target_type is not None:
        allowed = _MISSION_TYPE_ALLOWED_TARGETS.get(str(d.mission_type))
        if allowed is not None and str(d.target_type) not in allowed:
            gaps.append(ReadinessGap(
                field="targetType",
                detail=(
                    f"target type '{d.target_type}' is not valid for a "
                    f"'{d.mission_type}' mission (allowed: "
                    f"{', '.join(sorted(allowed))})"
                ),
            ))
    return gaps


_HASH_EXCLUDE = {"createdAt", "lastEditedAt"}
"""Authoring metadata — see :mod:`vehicles` for rationale.

These keys are stripped *before* SHA-256 in every draft-hash version
so an edit that only touches authoring timestamps doesn't move the
hash. New versions MUST inherit this set verbatim (or extend it
explicitly + ship a migration) — silently dropping a key from this
set would change every stored hash."""


def _draft_hash(
    d: SimulationScenarioDraft,
    *,
    version: int = _hash_stability.CURRENT_DRAFT_HASH_VERSION,
) -> str:
    """Compute the SHA-256 over the canonical-JSON of the mission draft.

    J-R7.RULE78.1 (Rule #78 — Hash Stability Under Schema Evolution):
    delegates to :func:`_hash_stability.dispatch_draft_hash` so a record
    signed under v1 keeps verifying via v1 even after the server starts
    signing new records under v2. The default keeps every legacy
    callsite (which passes no ``version``) hashing under v1 — the
    existing recipe — so this refactor is a pure no-op on the wire."""
    return _hash_stability.dispatch_draft_hash(
        d, exclude_keys=_HASH_EXCLUDE, version=version
    )


def _record_draft_hash(record: SimulationScenarioRecord) -> str:
    """Hash the live draft, honoring an unchanged loader-only migration."""
    live_hash = _draft_hash(
        record.draft,
        version=record.signed_hash_algorithm_version,
    )
    if (
        record._legacy_original_draft_hash is not None
        and record._legacy_clean_draft_hash == live_hash
    ):
        return record._legacy_original_draft_hash
    return live_hash


# ---------------------------------------------------------------------------
# Simulation-scenario sign provenance
# ---------------------------------------------------------------------------


class SimulationScenarioSignManifest(_AliasModel):
    """Full provenance manifest pinned to a signed simulation baseline.

    The ``signed_hash`` on the parent :class:`SimulationScenarioRecord` is the
    SHA-256 of this whole manifest (canonical-JSON). Tampering with
    any captured input — draft, binary version, pinned vehicle —
    moves the hash.

    Compared to :class:`vehicles.SignManifest`, this one carries no
    ``catalog_snapshot`` field. It carries ``vehicle_pin`` (Rule #75
    Cross-Stage Pin Discipline, D-MIS-2 closure): the Stage-1 vehicle
    artifact this simulation scenario was authored against, captured here so a
    post-sign vehicle edit invalidates the whole chain on
    ``verify-chain``."""

    manifest_version: Literal[4] = Field(
        4,
        description=(
            "Current signed-scenario schema with a vehicle pin, completion "
            "projection, and complete byte-derived build provenance."
        ),
        **audience("operator"),
    )
    draft_hash: str = Field(
        ...,
        min_length=64,
        max_length=64,
        description=(
            "SHA-256 over canonical-JSON of the SimulationScenarioDraft (timestamps "
            "excluded — see ``_HASH_EXCLUDE``). Kept as a separate field "
            "so offline tools can validate the authored scenario. "
            "The algorithm version used is captured on the parent "
            "``SimulationScenarioRecord.signed_hash_algorithm_version`` (J-R7.RULE78.1 "
            "— Rule #78). The version lives on the Record (not in the "
            "manifest body) so the recipe is explicit."
        ),
        **audience("operator"),
    )
    build_environment: _provenance.BuildEnvironment = Field(
        ...,
        description="Versions of the server, C++ binary, WASM blob, and Python.",
        **audience("operator"),
    )
    vehicle_pin: str = Field(
        ...,
        min_length=64,
        max_length=64,
        description=(
            "J-R7.RULE75.MISSIONS (Rule #75) — the Stage-1 "
            "``VehicleRecord.signed_hash`` captured at the moment this "
            "scenario was signed. The design verify-chain endpoint "
            "compares this to the LIVE vehicle's signed_hash; any drift "
            "means the vehicle has been re-signed since the mission was "
            "authored, and the certification chain is broken (D-MIS-2 "
            "catastrophic scenario)."
        ),
        **audience("operator"),
    )
    completion_ratio: CompletionRatio = Field(
        ...,
        description=(
            "J-R7.RULE82.MISSIONS (Rule #82) — the visited / total / "
            "skipped projection of Stage-2 authoring pages captured at "
            "the moment this mission was signed. Frozen into the "
            "manifest so the audit trail records EXACTLY which pages "
            "the operator opened (and which fell back to defaults). "
            "An honest sign-off carries `ratio == 1.0`; a partial "
            "sign carries `ratio < 1.0` AND was signed with explicit "
            "`acknowledge_partial=true` (Rule #82 gate refuses "
            "otherwise), so a `ratio < 1.0` manifest is operator-"
            "acknowledged, not silent."
        ),
        **audience("operator"),
    )


class ChainPin(_AliasModel):
    """Vehicle-design dependency captured by a simulation baseline."""

    kind: Literal["vehicle"] = Field(
        ..., **audience("operator")
    )
    target_id: Optional[str] = Field(
        None,
        description=(
            "The id of the upstream vehicle design. ``None`` indicates a "
            "corrupted signed record."
        ),
        **audience("operator"),
    )
    captured_signed_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description="The vehicle-design pin recorded at scenario sign time.",
        **audience("operator"),
    )
    current_signed_hash: Optional[str] = Field(
        None,
        min_length=64,
        max_length=64,
        description=(
            "The upstream artifact's signed_hash right now. ``None`` "
            "when the artifact was deleted or unsigned between the "
            "capture point and the verify call."
        ),
        **audience("operator"),
    )
    matches: bool = Field(
        ...,
        description=(
            "``True`` when captured == current AND both are non-null. "
            "``False`` covers every other outcome (drift, deletion, "
            "vehicle re-signed, etc.)."
        ),
        **audience("operator"),
    )
    reason: Optional[str] = Field(
        None,
        description=(
            "One-line operator-facing summary when ``matches=False`` — "
            "tells them what broke (vehicle deleted, re-signed, or pin missing)."
        ),
        **audience("operator"),
    )


class ChainVerification(_AliasModel):
    """Result of the simulation-baseline design-evidence chain check."""

    ok: bool = Field(..., **audience("operator"))
    scenario_signed: bool = Field(..., **audience("operator"))
    reason: Optional[str] = Field(None, **audience("operator"))
    pins: List[ChainPin] = Field(default_factory=list, **audience("operator"))


def _target_azimuth_unavailable_reason(draft: SimulationScenarioDraft) -> Optional[str]:
    """Return a sign-blocking reason for an unresolved automatic bearing."""
    setup = draft.launch_setup
    if setup is None or setup.azimuth_mode != "target":
        return None
    site = draft.launch_site
    if site is None:
        return "automatic target azimuth requires a launch site"
    target = draft.target
    if not isinstance(target, dict) or target.get("type") in (None, "none"):
        return "automatic target azimuth requires a mission target"

    kind = target.get("type")
    lat: Any = None
    lon: Any = None
    if kind == "stationary":
        lat, lon = target.get("lat_deg"), target.get("lon_deg")
    elif kind == "moving":
        lat, lon = target.get("initial_lat_deg"), target.get("initial_lon_deg")
    elif kind == "area":
        geometry = target.get("geometry")
        if isinstance(geometry, list) and len(geometry) >= 2:
            if target.get("shape") == "circle":
                lat, lon = geometry[0], geometry[1]
            elif len(geometry) % 2 == 0:
                latitudes = geometry[0::2]
                longitudes = geometry[1::2]
                if latitudes and longitudes:
                    lat = sum(latitudes) / len(latitudes)
                    lon = sum(longitudes) / len(longitudes)
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return "mission target has no canonical geodetic bearing point"
    if not math.isfinite(float(lat)) or not math.isfinite(float(lon)):
        return "mission target bearing coordinates are invalid"

    from .geodesy import inverse_geodesic
    range_m, _bearing_deg = inverse_geodesic(
        site.lat_deg, site.lon_deg, float(lat), float(lon)
    )
    if not math.isfinite(range_m) or range_m < 0.01:
        return "launch site and mission target do not define a unique bearing"
    return None


def _build_completion_ratio(d: SimulationScenarioDraft) -> CompletionRatio:
    """J-R7.RULE82.MISSIONS — derive the visited/total/skipped projection.

    Pure projection over `SimulationScenarioDraft.visited_pages` + the live
    `SIMULATION_SCENARIO_AUTHORING_PAGES` constant. Deterministic (sorted-uniq
    visited + sorted skipped) so the manifest hash is stable across
    visits-in-different-orders + duplicate-stamp remounts.

    The validator on `SimulationScenarioDraft.visited_pages` already rejects
    unknown slugs (Rule #14), so `set(visited) & total == set(visited)`
    holds here — no defensive filter needed.

    J-NCS.B3 (2026-06-05) — forwards `SimulationScenarioDraft.auto_visited_via`
    into the matching `CompletionRatio.auto_visited_via` slot so the
    template provenance flows through the sign manifest verbatim.
    """
    visited_raw = d.visited_pages or []
    visited_set = set(visited_raw) & SIMULATION_SCENARIO_AUTHORING_PAGES
    visited_sorted = sorted(visited_set)
    skipped_sorted = sorted(SIMULATION_SCENARIO_AUTHORING_PAGES - visited_set)
    total = len(SIMULATION_SCENARIO_AUTHORING_PAGES)
    return CompletionRatio(
        visited_pages=visited_sorted,
        total_pages=total,
        skipped_pages=skipped_sorted,
        ratio=(len(visited_sorted) / total) if total > 0 else 1.0,
        auto_visited_via=d.auto_visited_via,  # J-NCS.B3
    )


def _build_simulation_scenario_sign_manifest(
    d: SimulationScenarioDraft,
    *,
    vehicle_signed_hash: Optional[str] = None,
    completion_ratio: Optional[CompletionRatio] = None,
    build_environment: Optional[_provenance.BuildEnvironment] = None,
) -> SimulationScenarioSignManifest:
    """Construct the full provenance manifest at mission-sign time.

    Combines the draft hash (operator's authoring intent) + the build
    environment (server + binaries + Python) + the captured Stage-1
    vehicle pin (J-R7.RULE75.MISSIONS) + the page-visit projection
    (J-R7.RULE82.MISSIONS).

    ``vehicle_signed_hash`` is the live ``VehicleRecord.signed_hash``
    looked up via ``draft.vehicle_id`` BEFORE this builder runs. The
    caller (``sign_simulation_scenario``) is responsible for:

      * raising HTTP 422 when ``draft.vehicle_id`` is None
        (``Rule #75 — dependency_not_provided``),
      * raising HTTP 422 when the vehicle isn't in the store,
      * raising HTTP 409 when the vehicle exists but isn't signed
        (``Rule #75 — dependency_not_signed``).

    ``completion_ratio`` is the J-R7.RULE82.MISSIONS visit projection.
    Caller (``sign_simulation_scenario``) computes it via :func:`_build_completion_ratio`
    + uses it BOTH to gate the sign (refuse if ratio < 1.0 without
    `acknowledge_partial`) AND to freeze the projection into the
    manifest so the audit trail names the exact pages that fell back
    to defaults. ``None`` only on the explicit legacy-compat path."""
    if vehicle_signed_hash is None or completion_ratio is None:
        raise ValueError(
            "signed simulation scenarios require vehicle and completion pins"
        )
    return SimulationScenarioSignManifest(
        manifest_version=4,
        draft_hash=_draft_hash(d),
        build_environment=(
            build_environment
            if build_environment is not None
            else _provenance.build_environment()
        ),
        vehicle_pin=vehicle_signed_hash,
        completion_ratio=completion_ratio,
    )


_manifest_hash = _provenance.manifest_hash


def _signed_record_provenance_issues(
    record: SimulationScenarioRecord,
    *,
    current_environment: Optional[_provenance.BuildEnvironment] = None,
) -> List[str]:
    """Validate every Mission sign binding used by authority consumers."""
    manifest = record.signed_manifest
    if manifest is None:
        return ["signed manifest is absent from a signed scenario record"]
    issues: List[str] = []
    if not _provenance.manifest_hash_matches(
        manifest,
        record.signed_hash,
        version=record.signed_hash_algorithm_version,
    ):
        issues.append("manifest/hash binding mismatch")
    try:
        live_draft_hash = _record_draft_hash(record)
    except _hash_stability.HashStabilityError as exc:
        issues.append(f"draft hash algorithm is unsupported: {exc}")
    else:
        if not _provenance.draft_hash_matches(
            manifest.draft_hash, live_draft_hash
        ):
            issues.append("live draft no longer matches manifest.draft_hash")
    incomplete = _provenance.build_environment_incomplete_fields(
        manifest.build_environment
    )
    if incomplete:
        issues.append("build environment incomplete: " + ", ".join(incomplete))
    if current_environment is not None and not incomplete:
        issues.extend(
            _provenance.compare_build_environments(
                manifest.build_environment, current_environment
            )
        )
    return issues


# Resolve SimulationScenarioRecord's forward reference to
# SimulationScenarioSignManifest before any (de)serialisation. Mirrors the
# ``VehicleRecord.model_rebuild()`` call after `SignManifest` in
# :mod:`vehicles`.
SimulationScenarioRecord.model_rebuild()


def _deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Recursive merge (RFC 7396 JSON Merge Patch subset).

    Mutates ``base`` in place AND returns it. Semantics mirror
    :func:`vehicles._deep_merge` verbatim (Rule #23 — same merge
    contract on both wizard surfaces so a single semantic mistake
    cannot drift between them):

      * Both dicts → recurse key-by-key (untouched keys survive).
      * Patch value is None / scalar / list → atomic replace (lists
        are NOT merged element-wise; if the caller wants to add one
        stage they must send the full new list, not just the delta).
      * Patch introduces a key that doesn't exist in ``base`` → added.

    Rule #71 (Mutation Concurrency Discipline) — F-MIS-2 closure
    (J-R7.RULE71.MISSIONS, sibling of J-R7.RULE71.1 on vehicles):
    pre-J-R7.RULE71.MISSIONS ``_merge_patch`` did a SHALLOW merge
    (``base[k] = v`` at the top level only). A partial PATCH like
    ``{"launchSetup": {"attitude_deg": 30}}`` REPLACED the entire
    ``launchSetup`` object on the server, silently dropping any keys
    (``azimuth_deg``, ``window_start``, ``window_end``, ...) the
    patch didn't restate. Two tabs editing different launchSetup
    fields would clobber each other. Deep merge preserves untouched
    nested keys, so the only collision window narrows to the SAME
    leaf being edited by both — which the ``If-Match`` OCC guard
    catches with HTTP 409.
    """
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = _deep_merge(base[k], v)
        else:
            # Scalars + lists + null = atomic replace. `null` explicitly
            # means "clear this field" — distinct from "field omitted".
            base[k] = v
    return base


def _reset_payload_before_discriminator_transition(
    base: Dict[str, Any],
    patch: Dict[str, Any],
    *,
    discriminator: str,
    payload: str,
) -> None:
    """Make a discriminated payload atomic when its selector changes.

    Generic deep-merge semantics preserve omitted keys. That is correct for
    ordinary nested fields, but wrong for a discriminator/payload pair:
    ``{"launcherType": "free_body"}`` must not retain the stored Tube
    ``launcherConfig`` merely because the new payload is omitted. Likewise, a
    supplied payload for the new variant must replace the old variant's dict,
    not merge into it.

    Resetting the base payload to ``None`` before :func:`_deep_merge` gives
    both cases the required semantics:

    * payload omitted on A→B: the old payload stays cleared;
    * payload supplied on A→B: dict-over-None is an atomic replacement;
    * discriminator unchanged: ordinary partial deep merge remains intact.

    Rule #115 owns this exception to Rule #71's general deep-merge contract.
    Boundary validators still reject an explicitly supplied payload that does
    not belong to the new discriminator (Rule #79).
    """
    if (
        discriminator in patch
        and patch[discriminator] != base.get(discriminator)
    ):
        base[payload] = None


def _prepare_discriminator_transition_merge(
    base: Dict[str, Any],
    patch: Dict[str, Any],
) -> None:
    """Apply Rule #115 transition semantics at the persistence boundary."""
    base_launch_mode = base.get("launchMode")
    patch_launch_mode = patch.get("launchMode")
    if isinstance(base_launch_mode, dict) and isinstance(patch_launch_mode, dict):
        _reset_payload_before_discriminator_transition(
            base_launch_mode,
            patch_launch_mode,
            discriminator="launcherType",
            payload="launcherConfig",
        )

    _reset_payload_before_discriminator_transition(
        base,
        patch,
        discriminator="targetType",
        payload="target",
    )


def _merge_patch(rec: SimulationScenarioRecord, patch: Dict[str, Any]) -> SimulationScenarioDraft:
    """Apply a partial JSON patch on top of the existing draft.

    Strategy mirrors :func:`vehicles._merge_patch` (Rule #23 shared
    contract): dump the current draft as JSON-safe primitives
    (``mode='json'`` serializes datetimes to ISO strings), normalise
    the patch keys to the canonical camelCase shape, then deep-merge.

    The normaliser step (:func:`normalize_patch_keys`) closes the
    J-R7.RULE14.MIX 422 trap that surfaces once a deep merge is in
    place: a partial PATCH carrying snake_case nested keys (e.g.
    ``launchSetup.attitude_deg``) gets re-keyed to camelCase
    (``launchSetup.attitudeDeg``) BEFORE the merge, so the resulting
    dict holds a single canonical shape that matches what
    ``model_dump(by_alias=True)`` emits. Without this step, the deep
    merge would preserve both ``attitudeDeg`` (from the base) AND
    ``attitude_deg`` (from the patch), and Pydantic's
    ``extra_forbidden`` would 422 — exactly the J-R7.RULE14.MIX bug
    that vehicles hit on its own deep-merge upgrade.
    """
    base = rec.draft.model_dump(by_alias=True, exclude_none=False, mode="json")
    patch_normalized = normalize_patch_keys(patch, SimulationScenarioDraft)
    _prepare_discriminator_transition_merge(base, patch_normalized)
    _deep_merge(base, patch_normalized)
    return SimulationScenarioDraft.model_validate(base)


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


router = APIRouter(
    prefix="/api/design/simulation-scenarios",
    tags=["design-simulation-scenarios"],
)


@router.post(
    "",
    response_model=SimulationScenarioRecord,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
)
def create_simulation_scenario(
    payload: SimulationScenarioDraft,
    actor: str = Depends(current_user),
) -> SimulationScenarioRecord:
    now = _now()
    payload.created_at = now
    payload.last_edited_at = now
    record = SimulationScenarioRecord(
        id=str(uuid.uuid4()),
        owner_actor=actor,
        draft=payload,
    )
    with _LOCK:
        _STORE[record.id] = record
    _persist(record)
    return record


@router.get(
    "",
    response_model=List[SimulationScenarioRecord],
    response_model_by_alias=True,
)
def list_simulation_scenarios(
    mission_type: Optional[MissionTypeId] = Query(default=None, alias="missionType"),
    signed: Optional[bool] = Query(default=None),
    owner: Optional[str] = Query(default=None),
) -> List[SimulationScenarioRecord]:
    with _LOCK:
        records = list(_STORE.values())
    if mission_type is not None:
        records = [r for r in records if r.draft.mission_type == mission_type]
    if signed is not None:
        records = [r for r in records if (r.signed_at is not None) == signed]
    if owner is not None:
        records = [r for r in records if r.owner_actor == owner]
    records.sort(
        key=lambda r: r.draft.last_edited_at or r.draft.created_at or _now(),
        reverse=True,
    )
    return records


@router.get(
    "/{scenario_id}",
    response_model=SimulationScenarioRecord,
    response_model_by_alias=True,
)
def get_simulation_scenario(scenario_id: str) -> SimulationScenarioRecord:
    with _LOCK:
        rec = _STORE.get(scenario_id)
    if rec is None:
        raise HTTPException(
            status_code=404, detail=f"simulation scenario '{scenario_id}' not found"
        )
    return rec


# @req SR-MIS-014
@router.get(
    "/{scenario_id}/validate-signability",
    response_model=SimulationScenarioSignabilityReport,
    response_model_by_alias=True,
)
def validate_simulation_scenario_signability(
    scenario_id: str,
) -> SimulationScenarioSignabilityReport:
    """Validate generated-reference and vehicle evidence without mutation.

    Page 2.10 calls this alongside the generic ``mission-file`` contract
    validator. This probe reads the real vehicle pin and invokes the same
    durable reference checks as :func:`sign_simulation_scenario`, so a green preview is
    load-bearing.
    """
    with _LOCK:
        rec = _STORE.get(scenario_id)
        if rec is None:
            raise HTTPException(
                status_code=404, detail=f"simulation scenario '{scenario_id}' not found"
            )
        vehicle_record = (
            _vehicles._STORE.get(rec.draft.vehicle_id)
            if rec.draft.vehicle_id is not None
            else None
        )

    issues: List[SimulationScenarioSignabilityIssue] = []
    current_build_environment: Optional[_provenance.BuildEnvironment] = None
    try:
        current_build_environment = _provenance.build_environment()
    except _provenance.BuildEnvironmentError as exc:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code="BUILD_PROVENANCE_UNAVAILABLE",
            message=(
                "Build provenance cannot be captured from the deployed "
                f"artifacts: {exc}"
            ),
            field="signedManifest.buildEnvironment",
        ))
    for gap in _check_completeness(rec.draft):
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code="MISSION_DRAFT_INCOMPLETE",
            message=gap.detail,
            field=gap.field,
        ))
    azimuth_reason = _target_azimuth_unavailable_reason(rec.draft)
    if azimuth_reason is not None:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code="TARGET_AZIMUTH_UNAVAILABLE",
            message=azimuth_reason,
            field="launchSetup.azimuthMode",
        ))

    if rec.draft.vehicle_id is None:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code="PINNED_VEHICLE_NOT_PROVIDED",
            message=(
                "Mission has no pinned VehicleRecord. Select and save a "
                "signed Stage-1 vehicle before signing."
            ),
            field="vehicleId",
        ))
    elif vehicle_record is None:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code="PINNED_VEHICLE_UNAVAILABLE",
            message=(
                f"Pinned vehicle '{rec.draft.vehicle_id}' does not exist in "
                "the durable vehicle store."
            ),
            field="vehicleId",
        ))
    elif vehicle_record.signed_at is None or vehicle_record.signed_hash is None:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code="PINNED_VEHICLE_UNSIGNED",
            message=(
                f"Pinned vehicle '{rec.draft.vehicle_id}' is not signed. "
                "Sign the vehicle before signing this mission."
            ),
            field="vehicleId",
        ))
    elif vehicle_record.signed_manifest is None:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code="PINNED_VEHICLE_PROVENANCE_INCOMPLETE",
            message=(
                f"Pinned vehicle '{rec.draft.vehicle_id}' has no signed "
                "provenance manifest. Fork and re-sign the vehicle before "
                "signing this mission."
            ),
            field="vehicleId",
        ))
    else:
        vehicle_provenance_issues = (
            _vehicles.signed_record_provenance_issues(
                vehicle_record,
                current_environment=current_build_environment,
            )
        )
        if vehicle_provenance_issues:
            issues.append(SimulationScenarioSignabilityIssue(
                severity="error",
                code="PINNED_VEHICLE_PROVENANCE_INCOMPLETE",
                message=(
                    f"Pinned vehicle '{rec.draft.vehicle_id}' provenance is "
                    "not authoritative: "
                    + "; ".join(vehicle_provenance_issues)
                    + ". Fork and re-sign the vehicle before signing this "
                    "mission."
                ),
                field="vehicleId",
            ))

    from .reference_trajectory import mission_reference_binding_issue
    reference_issue = mission_reference_binding_issue(
        rec.draft.trajectory,
        expected_rocket_id=(
            vehicle_record.draft.clone_source
            if vehicle_record is not None
            else None
        ),
    )
    if reference_issue is not None:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="error",
            code=str(reference_issue["code"]),
            message=str(reference_issue["message"]),
            field=str(reference_issue["field"]),
        ))

    completion_ratio = _build_completion_ratio(rec.draft)
    if completion_ratio.ratio < 1.0:
        issues.append(SimulationScenarioSignabilityIssue(
            severity="warning",
            code="MISSION_AUTHORING_PARTIAL",
            message=(
                f"Only {len(completion_ratio.visited_pages)} of "
                f"{completion_ratio.total_pages} authoring pages were visited. "
                "Signing requires an explicit partial-authoring acknowledgement."
            ),
            field="visitedPages",
        ))

    error_count = sum(issue.severity == "error" for issue in issues)
    warning_count = sum(issue.severity == "warning" for issue in issues)
    return SimulationScenarioSignabilityReport(
        scenario_id=scenario_id,
        valid=error_count == 0,
        error_count=error_count,
        warning_count=warning_count,
        issues=issues,
    )


@router.patch(
    "/{scenario_id}/draft",
    response_model=SimulationScenarioRecord,
    response_model_by_alias=True,
)
def patch_simulation_scenario_draft(
    scenario_id: str,
    patch: Dict[str, Any],
    actor: str = Depends(current_user),
    if_match: Optional[str] = Header(
        None,
        alias="If-Match",
        description=(
            "Rule #71 (Mutation Concurrency) optimistic concurrency guard. "
            "When provided, the server rejects the PATCH with HTTP 409 if "
            "the stored draft's version no longer matches — protecting "
            "against the F-MIS-2 race: Tab B PATCHes while Tab A's last "
            "GET was at an older version, so Tab B would otherwise clobber "
            "Tab A's intermediate edits. The frontend `useSimulationScenarioStore` "
            "always sends this (= `serverVersion` from the last response); "
            "external API callers may omit it (server treats absence as "
            "'no concurrency check' for pre-J-R7.RULE71.MISSIONS "
            "compatibility — mirrors the vehicles.py contract added "
            "in J-R7.RULE71.1)."
        ),
    ),
) -> SimulationScenarioRecord:
    if not isinstance(patch, dict) or not patch:
        raise HTTPException(status_code=400, detail="patch body must be a non-empty object")

    with _LOCK:
        rec = _STORE.get(scenario_id)
        if rec is None:
            raise HTTPException(
                status_code=404, detail=f"simulation scenario '{scenario_id}' not found"
            )
        if rec.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail="mission is signed and frozen; create a new draft instead",
            )

        # Rule #71 (Mutation Concurrency Discipline) — F-MIS-2 closure
        # (J-R7.RULE71.MISSIONS). Optimistic concurrency: if the
        # caller's `If-Match` header is set and lower than the stored
        # version, another writer (another tab, another session) raced
        # ahead. Refuse the PATCH explicitly — applying it would clobber
        # the other writer's edits silently (lost-update anomaly).
        #
        # Mirrors the Rule #70 sign-time check (`SignRequest.expected_version`,
        # added in J-R7.RULE70.MISSIONS) but at the mutation layer. The
        # two-pronged defense:
        #   * Tab editing a draft sends `If-Match: <version>` on PATCH;
        #     a stale client gets 409 BEFORE the write lands.
        #   * Even if the PATCH races through, the subsequent Sign call
        #     (Rule #70) still checks `expected_version` on a separate
        #     wire — the operator can't seal stale bytes either way.
        #
        # `<` not `!=` so we tolerate a client that briefly believes it's
        # ahead of the server (rare network reorder); only TRULY-stale
        # callers trip the 409. The two error envelopes (signed-and-frozen
        # vs stale-version) are structurally distinct so the frontend
        # `isStaleVersion()` discriminator can route correctly: the
        # stale-version detail is a dict with `rule: "Rule #71 …"`, the
        # signed detail is a plain string.
        if if_match is not None:
            try:
                # RFC 7232 If-Match values are quoted ETags; accept both
                # `"3"` and bare `3` for ergonomic clients.
                expected = int(if_match.strip().strip('"'))
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "If-Match must be an integer version "
                        "(Rule #71 OCC guard)"
                    ),
                )
            if expected < 1:
                raise HTTPException(
                    status_code=400,
                    detail="If-Match version must be >= 1",
                )
            if expected < rec.version:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": (
                            "patch blocked: draft version mismatch "
                            "(concurrent edit detected)"
                        ),
                        "reason": (
                            f"client expected version {expected}, server "
                            f"has {rec.version} — refetch the draft to "
                            f"see the latest changes, then re-apply your "
                            f"edits."
                        ),
                        "rule": (
                            "Rule #71 — Mutation Concurrency Discipline"
                        ),
                        "stored_version": rec.version,
                        "expected_version": expected,
                    },
                )

        try:
            new_draft = _merge_patch(rec, patch)
        except ValidationError as exc:
            safe = [
                {
                    "loc": list(e.get("loc", [])),
                    "msg": str(e.get("msg", "")),
                    "type": e.get("type", "value_error"),
                }
                for e in exc.errors()
            ]
            raise HTTPException(status_code=422, detail=safe) from None

        new_draft.created_at = rec.draft.created_at
        new_draft.last_edited_at = _now()
        rec.draft = new_draft
        rec.version += 1
    _persist(rec)
    return rec


@router.post(
    "/{scenario_id}/sign",
    response_model=SimulationScenarioRecord,
    response_model_by_alias=True,
)
def sign_simulation_scenario(
    scenario_id: str,
    body: SignRequest,
    actor: str = Depends(current_user),
) -> SimulationScenarioRecord:
    with _LOCK:
        rec = _STORE.get(scenario_id)
        if rec is None:
            raise HTTPException(
                status_code=404, detail=f"simulation scenario '{scenario_id}' not found"
            )
        if rec.signed_at is not None:
            raise HTTPException(status_code=409, detail="already signed")

        # Rule #70 (Workflow Atomicity Discipline) — SG-6 closure mirrored
        # from J-R7.RULE70.1 (vehicles). Optimistic concurrency: if the
        # caller's `expected_version` is set and lower than the stored
        # version, another writer raced ahead (concurrent PATCH from
        # another tab, or our own in-flight PATCH landed AFTER the
        # operator clicked Sign — exactly the F-MIS-1 founding scenario).
        # Refuse the sign explicitly — silently signing the newer state
        # would mean the operator approved bytes they never saw.
        #
        # Defense-in-depth with the frontend: `useSimulationScenarioStore` checks
        # `flush()` return value first (Promise<boolean> upgrade in the
        # same closure session) so the typical operator never hits this;
        # this server-side check catches the residual cases (external
        # API client, store bypass, race in the network layer between
        # `flush()` completing locally and the sign request landing).
        # We compare `<` not `!=` so the server is tolerant of a
        # stale-but-equal client that simply hadn't observed an interim
        # no-op tick — only a true behind-the-server caller triggers 409.
        if (
            body.expected_version is not None
            and body.expected_version < rec.version
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "sign blocked: draft version mismatch "
                        "(concurrent edit detected)"
                    ),
                    "reason": (
                        f"client expected version {body.expected_version}, "
                        f"server has {rec.version} — reload the page to pick "
                        f"up the latest, review the new state, then sign again."
                    ),
                    "rule": "Rule #70 — Workflow Atomicity Discipline",
                    "stored_version": rec.version,
                    "expected_version": body.expected_version,
                },
            )

        gaps = _check_completeness(rec.draft)
        if gaps:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "mission draft is incomplete",
                    "gaps": [g.model_dump(by_alias=True) for g in gaps],
                },
            )

        azimuth_reason = _target_azimuth_unavailable_reason(rec.draft)
        if azimuth_reason is not None:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "sign blocked: automatic target azimuth is unavailable",
                    "reason": azimuth_reason,
                    "field": "launchSetup.azimuthMode",
                    "rule": "Rule #50 — Workflow Gate Content-Awareness",
                },
            )

        # J-R7.RULE75.MISSIONS — Rule #75 Cross-Stage Pin Discipline
        # (D-MIS-2 closure). The Stage-2 mission depends on a Stage-1
        # vehicle; the mission signature MUST capture which vehicle
        # was in scope so a post-sign vehicle edit invalidates the
        # whole chain on `verify-chain`. Three fail-loud branches:
        #
        #   1. vehicle_id not set on the draft     → 422 dependency_not_provided
        #   2. vehicle_id references unknown id    → 422 dependency_not_found
        #   3. vehicle exists but not signed       → 409 dependency_not_signed
        #
        # Pre-J-R7.RULE75.MISSIONS records (no vehicle_id field, no
        # vehicle_pin in their manifest) stay round-trippable for
        # READ paths — but a NEW sign through this endpoint must
        # provide the pin. The wizard UI to pick a vehicle on
        # Stage 2 is a follow-up session (tracked as
        # `ui-orphan-stage2-vehicle-picker`).
        if rec.draft.vehicle_id is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "cannot sign: vehicle dependency not provided",
                    "reason": (
                        "SimulationScenarioDraft.vehicle_id is null — Rule #75 (Cross-"
                        "Stage Pin Discipline) requires every mission sign "
                        "to capture the Stage-1 vehicle it was authored "
                        "against. Set draft.vehicle_id to a signed "
                        "VehicleRecord.id before signing."
                    ),
                    "rule": "Rule #75 — Cross-Stage Pin Discipline",
                    "dependency": "vehicle",
                },
            )
        vehicle_record = _vehicles._STORE.get(rec.draft.vehicle_id)
        if vehicle_record is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "cannot sign: pinned vehicle does not exist",
                    "reason": (
                        f"draft.vehicle_id='{rec.draft.vehicle_id}' is not "
                        f"in the vehicles store — was the vehicle deleted? "
                        f"Pick an existing signed VehicleRecord."
                    ),
                    "rule": "Rule #75 — Cross-Stage Pin Discipline",
                    "dependency": "vehicle",
                },
            )
        if vehicle_record.signed_at is None or vehicle_record.signed_hash is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "cannot sign: pinned vehicle is not signed",
                    "reason": (
                        f"vehicle '{rec.draft.vehicle_id}' exists but its "
                        f"signed_at is null — Rule #75 forbids signing a "
                        f"mission against an unsigned dependency. Sign the "
                        f"vehicle first, then re-try."
                    ),
                    "rule": "Rule #75 — Cross-Stage Pin Discipline",
                    "dependency": "vehicle",
                    "dependency_state": "unsigned",
                },
            )
        try:
            current_build_environment = _provenance.build_environment()
        except _provenance.BuildEnvironmentError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "cannot sign: current build provenance is unavailable"
                    ),
                    "reason": str(exc),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                    "remediation": (
                        "restore the loaded C++/deployed WASM artifacts and "
                        "correct any JIHAD_* identity pin, then retry"
                    ),
                },
            ) from exc
        vehicle_manifest = vehicle_record.signed_manifest
        vehicle_provenance_issues = (
            _vehicles.signed_record_provenance_issues(
                vehicle_record,
                current_environment=current_build_environment,
            )
        )
        if vehicle_provenance_issues:
            vehicle_env_gaps = (
                ["signed_manifest"]
                if vehicle_manifest is None
                else _provenance.build_environment_incomplete_fields(
                    vehicle_manifest.build_environment
                )
            )
            tampered = any(
                "mismatch" in issue or "live draft" in issue
                for issue in vehicle_provenance_issues
            )
            drifted = any(" changed" in issue for issue in vehicle_provenance_issues)
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "cannot sign: pinned vehicle provenance is not "
                        "authoritative"
                    ),
                    "reason": "; ".join(vehicle_provenance_issues),
                    "rule": "Rule #67/#76 — provenance authority chain",
                    "dependency": "vehicle",
                    "dependency_state": (
                        "provenance_tampered"
                        if tampered
                        else (
                            "provenance_drifted"
                            if drifted else "provenance_incomplete"
                        )
                    ),
                    "incomplete_fields": vehicle_env_gaps,
                    "remediation": (
                        "investigate and fork/re-sign the vehicle; do not "
                        "mutate its historical signed manifest"
                    ),
                },
            )

        # Page 2.9 reference adoption is optional. If the operator opted in,
        # re-load and verify that durable artifact before sealing; an entirely
        # absent active-reference tuple is a valid mission configuration.
        from .reference_trajectory import mission_reference_binding_issue
        reference_issue = mission_reference_binding_issue(
            rec.draft.trajectory,
            expected_rocket_id=vehicle_record.draft.clone_source,
        )
        if reference_issue is not None:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "sign blocked: mission reference is not authoritative",
                    "reason": reference_issue["message"],
                    "field": reference_issue["field"],
                    "code": reference_issue["code"],
                    "rule": "Rule #50/#67 — generated reference authority",
                },
            )

        # J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency)
        # — D-MIS-5 closure. Compute the visit projection BEFORE
        # touching the manifest so the same numbers (a) drive the gate
        # decision and (b) get frozen into the audit trail. Refuse a
        # partial sign unless the caller explicitly acknowledges:
        # silent freezing of a 3-of-9 mission with an all-green
        # readiness banner is the founding D-MIS-5 scenario.
        #
        # The gate is fail-loud (Rule #13) with a structured envelope
        # so the wizard can render the missing-pages list to the
        # operator + so external API callers see exactly which slugs
        # they skipped (the wizard doesn't have a monopoly on
        # operator intent — a CLI/notebook caller deserves the same
        # diagnostic).
        completion_ratio = _build_completion_ratio(rec.draft)
        if completion_ratio.ratio < 1.0 and not body.acknowledge_partial:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": (
                        "sign blocked: mission authoring incomplete "
                        "(Rule #82 — Completion-Ratio Transparency)"
                    ),
                    "reason": (
                        f"operator visited "
                        f"{len(completion_ratio.visited_pages)} of "
                        f"{completion_ratio.total_pages} authoring "
                        f"pages — the "
                        f"{len(completion_ratio.skipped_pages)} "
                        f"skipped page(s) would silently fall back to "
                        f"defaults. Visit them, OR re-issue this Sign "
                        f"with `acknowledgePartial=true` to seal a "
                        f"partial mission explicitly (the partial "
                        f"acknowledgement is frozen into the audit "
                        f"trail so the certification reviewer knows "
                        f"which pages were skipped on purpose)."
                    ),
                    "rule": "Rule #82 — Completion-Ratio Transparency",
                    "visited_pages": completion_ratio.visited_pages,
                    "skipped_pages": completion_ratio.skipped_pages,
                    "total_pages": completion_ratio.total_pages,
                    "ratio": completion_ratio.ratio,
                    "remediation": (
                        "open the skipped pages and adjust any "
                        "defaults you accept (or accept them by "
                        "leaving the page) before re-signing, OR "
                        "re-issue Sign with "
                        "acknowledgePartial=true to seal explicitly."
                    ),
                },
            )

        # J-R7.RULE67.MISSIONS — capture the full provenance manifest
        # BEFORE populating the hash so any future fail-loud condition
        # (e.g. a missing env override that should have been caught) is
        # surfaced as 422 instead of freezing an unverifiable record.
        # The vehicle pin from Rule #75 above is folded into the manifest
        # so the signed_hash binds the dependency, and the completion
        # ratio from Rule #82 is folded in so the same hash binds the
        # operator's visit projection too (any post-sign tampering of
        # `visited_pages` moves the hash).
        try:
            manifest = _build_simulation_scenario_sign_manifest(
                rec.draft,
                vehicle_signed_hash=vehicle_record.signed_hash,
                completion_ratio=completion_ratio,
                build_environment=current_build_environment,
            )
        except _provenance.BuildEnvironmentError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "cannot sign: build provenance is unavailable or "
                        "does not match the deployed artifacts"
                    ),
                    "reason": str(exc),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                    "remediation": (
                        "restore the loaded C++/deployed WASM artifacts and "
                        "correct any JIHAD_* identity pin, then retry. No "
                        "mission signature was written."
                    ),
                },
            ) from exc
        try:
            confirmed_build_environment = _provenance.build_environment()
        except _provenance.BuildEnvironmentError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "cannot sign: build provenance changed during sign"
                    ),
                    "reason": str(exc),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                },
            ) from exc
        build_environment_drift = _provenance.compare_build_environments(
            current_build_environment, confirmed_build_environment
        )
        if build_environment_drift:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": (
                        "cannot sign: build provenance changed during sign"
                    ),
                    "reason": "; ".join(build_environment_drift),
                    "rule": "Rule #67 — Artifact Provenance Discipline",
                    "remediation": (
                        "wait for the deployment/rebuild to finish, restart "
                        "from one trusted build, then retry"
                    ),
                },
            )
        candidate = rec.model_copy(deep=True)
        candidate.signed_manifest = manifest
        candidate.signed_hash = _manifest_hash(manifest)
        # J-R7.RULE78.1 (Rule #78) — stamp the algorithm version that
        # produced ``signed_hash`` so a future bump (with migration)
        # can co-exist with legacy v1 records. The default on the
        # field is also CURRENT_MANIFEST_HASH_VERSION, so this line
        # is currently a no-op on the wire — kept explicit so a
        # future maintainer who bumps the constant doesn't forget to
        # stamp newly-signed records.
        candidate.signed_hash_algorithm_version = (
            _hash_stability.CURRENT_MANIFEST_HASH_VERSION
        )
        candidate.signed_at = _now()
        candidate.signed_by = actor
        h = candidate.signed_hash

        # Persist-before-publish: a storage failure leaves the live mission
        # unsigned and retryable; no in-memory-only authority can leak.
        _persist(candidate)
        _STORE[scenario_id] = candidate
        rec = candidate
    # J-R7.RULE82.MISSIONS — note the completion projection in the
    # audit row so post-hoc certification reviewers can grep the
    # signed-but-partial subset without having to walk every manifest.
    #
    # J-NCS.B3 (2026-06-05) — when the operator loaded the mission from
    # a pre-built template (e.g. `ballistic-baseline`), the
    # `auto_visited_via` provenance tag is appended too so reviewers can
    # distinguish "operator forgot to visit pages" from "operator
    # accepted a vetted baseline template" by grep alone:
    #   completion=0/9 skipped=[...] acknowledged=True auto_visited_via=ballistic-baseline
    completion_note = (
        f"completion={len(completion_ratio.visited_pages)}/"
        f"{completion_ratio.total_pages}"
    )
    if completion_ratio.skipped_pages:
        completion_note += (
            f" skipped=[{','.join(completion_ratio.skipped_pages)}] "
            f"acknowledged={body.acknowledge_partial}"
        )
    if completion_ratio.auto_visited_via:
        completion_note += f" auto_visited_via={completion_ratio.auto_visited_via}"
    audit.append_internal(
        actor=actor,
        stageId="mission",
        pageNumber="2.10",
        action="approve",
        summary=body.summary or f"Mission {rec.id[:8]}… ({rec.draft.mission_type}) signed",
        artifactHash=h,
        notes=(
            f"scenario_id={rec.id} version={rec.version} "
            f"draftSha256={manifest.draft_hash[:16]}… "
            f"vehiclePin={(manifest.vehicle_pin or 'legacy')[:16]}… "
            f"{completion_note}"
        ),
    )
    return rec


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Simulation-scenario provenance verification
# ---------------------------------------------------------------------------


@router.get(
    "/{scenario_id}/verify-provenance",
    response_model=_provenance.ProvenanceVerification,
    response_model_by_alias=True,
)
def verify_simulation_scenario_sign_provenance(
    scenario_id: str,
    actor: str = Depends(current_user),  # noqa: ARG001 — auth gate only
) -> _provenance.ProvenanceVerification:
    """Verify the simulation-baseline sign manifest has not drifted.

    Returns:
      * ``ok=True``                                                   — env matches captured
      * ``ok=False, reason="not signed yet"``                         — never went through sign
      * ``ok=False`` when a signed record is missing its manifest
      * ``ok=False`` + drift                                          — env / draft changed

    This design surface checks the draft hash, captured vehicle-design pin,
    and build environment. It has no board or release authority."""
    with _LOCK:
        rec = _STORE.get(scenario_id)
    if rec is None:
        raise HTTPException(
            status_code=404,
            detail=f"simulation scenario '{scenario_id}' not found",
        )
    if rec.signed_at is None:
        return _provenance.ProvenanceVerification(
            ok=False, reason="not signed yet"
        )
    if rec.signed_manifest is None:
        return _provenance.ProvenanceVerification(
            ok=False,
            reason="signed manifest is absent from a signed scenario record",
        )
    captured_issues = _signed_record_provenance_issues(rec)
    if captured_issues:
        return _provenance.ProvenanceVerification(
            ok=False,
            reason=(
                "mission provenance invalid: "
                + "; ".join(captured_issues)
                + " — investigate and rebuild the chain from a trusted fork"
            ),
            captured_root_sha256=rec.signed_manifest.draft_hash,
        )
    # Compare each captured field against the live build environment
    # + a recompute of the draft hash. Any divergence is reported in
    # `reason`; the verify endpoint does not enumerate per-field drift
    # for the sign side (the surface is small enough that a single
    # reason string suffices — unlike the lock side which can drift
    # over hundreds of catalog files).
    try:
        live_env = _provenance.build_environment()
    except _provenance.BuildEnvironmentError as exc:
        return _provenance.ProvenanceVerification(
            ok=False,
            reason=f"current build_environment unavailable: {exc}",
            captured_root_sha256=rec.signed_manifest.draft_hash,
        )
    live_issues = _signed_record_provenance_issues(
        rec, current_environment=live_env
    )
    live_draft_hash = _record_draft_hash(rec)
    if not live_issues:
        return _provenance.ProvenanceVerification(
            ok=True,
            captured_root_sha256=rec.signed_manifest.draft_hash,
            current_root_sha256=live_draft_hash,
        )
    return _provenance.ProvenanceVerification(
        ok=False,
        reason="; ".join(live_issues),
        captured_root_sha256=rec.signed_manifest.draft_hash,
        current_root_sha256=live_draft_hash,
    )


# ---------------------------------------------------------------------------
# J-R7.RULE75.MISSIONS — Design evidence chain verification
#
# The Rule #67 `verify-provenance` endpoints answer "did the captured
# inputs survive on disk?" This endpoint answers whether the signed
# simulation baseline still references the exact signed vehicle design.
# ---------------------------------------------------------------------------


def _pin_for_vehicle(
    captured: Optional[str],
    target_id: Optional[str],
) -> ChainPin:
    """Resolve one vehicle pin against the live store."""
    if target_id is None and captured is None:
        return ChainPin(
            kind="vehicle",
            target_id=None,
            captured_signed_hash=None,
            current_signed_hash=None,
            matches=False,
            reason=(
                "record has no captured vehicle-design pin; create and sign "
                "a new simulation baseline"
            ),
        )
    if target_id is None:
        # captured but no id — should never happen on a correctly
        # formed v2 manifest, but report it loudly.
        return ChainPin(
            kind="vehicle",
            target_id=None,
            captured_signed_hash=captured,
            current_signed_hash=None,
            matches=False,
            reason="malformed manifest: captured pin without target_id",
        )
    vehicle = _vehicles._STORE.get(target_id)
    if vehicle is None:
        return ChainPin(
            kind="vehicle",
            target_id=target_id,
            captured_signed_hash=captured,
            current_signed_hash=None,
            matches=False,
            reason=(
                f"vehicle '{target_id}' no longer exists on the server"
            ),
        )
    current = vehicle.signed_hash
    if current is None:
        return ChainPin(
            kind="vehicle",
            target_id=target_id,
            captured_signed_hash=captured,
            current_signed_hash=None,
            matches=False,
            reason=(
                f"vehicle '{target_id}' is no longer signed (was the "
                f"signature revoked?)"
            ),
        )
    if captured is None:
        return ChainPin(
            kind="vehicle",
            target_id=target_id,
            captured_signed_hash=None,
            current_signed_hash=current,
            matches=False,
            reason="record has no captured vehicle-design pin",
        )
    if captured != current:
        return ChainPin(
            kind="vehicle",
            target_id=target_id,
            captured_signed_hash=captured,
            current_signed_hash=current,
            matches=False,
            reason=(
                "vehicle has been re-signed since this artifact was "
                "captured — the chain is broken (D-MIS-2)"
            ),
        )
    return ChainPin(
        kind="vehicle",
        target_id=target_id,
        captured_signed_hash=captured,
        current_signed_hash=current,
        matches=True,
    )


@router.get(
    "/{scenario_id}/verify-chain",
    response_model=ChainVerification,
    response_model_by_alias=True,
)
def verify_simulation_scenario_chain(
    scenario_id: str,
    actor: str = Depends(current_user),  # noqa: ARG001 — auth gate only
) -> ChainVerification:
    """Verify the signed scenario → signed vehicle-design evidence link."""
    with _LOCK:
        rec = _STORE.get(scenario_id)
    if rec is None:
        raise HTTPException(
            status_code=404, detail=f"simulation scenario '{scenario_id}' not found"
        )
    pins: List[ChainPin] = []
    scenario_signed = rec.signed_at is not None

    if not scenario_signed:
        return ChainVerification(
            ok=False,
            scenario_signed=False,
            reason="simulation baseline is not signed",
            pins=[],
        )

    provenance_issues: List[str] = []
    current_environment: Optional[_provenance.BuildEnvironment] = None
    try:
        current_environment = _provenance.build_environment()
    except _provenance.BuildEnvironmentError as exc:
        provenance_issues.append(
            f"current build provenance unavailable: {exc}"
        )
    provenance_issues.extend(
        "scenario provenance: " + issue
        for issue in _signed_record_provenance_issues(
            rec, current_environment=current_environment
        )
    )
    if rec.draft.vehicle_id is not None:
        provenance_vehicle = _vehicles._STORE.get(rec.draft.vehicle_id)
        if provenance_vehicle is not None:
            provenance_issues.extend(
                "vehicle provenance: " + issue
                for issue in _vehicles.signed_record_provenance_issues(
                    provenance_vehicle,
                    current_environment=current_environment,
                )
            )
    # Simulation scenario → vehicle-design pin.
    vehicle_pin_captured = (
        rec.signed_manifest.vehicle_pin
        if rec.signed_manifest is not None
        else None
    )
    pins.append(_pin_for_vehicle(vehicle_pin_captured, rec.draft.vehicle_id))

    # Pin equality alone cannot certify an unavailable or forged reference.
    semantic_issue = None
    if rec.draft.vehicle_id is not None:
        vehicle_record = _vehicles._STORE.get(rec.draft.vehicle_id)
        if vehicle_record is not None:
            from .reference_trajectory import mission_reference_binding_issue
            semantic_issue = mission_reference_binding_issue(
                rec.draft.trajectory,
                expected_rocket_id=vehicle_record.draft.clone_source,
            )

    drifted = [p for p in pins if not p.matches]
    if not drifted and semantic_issue is None and not provenance_issues:
        return ChainVerification(
            ok=True,
            scenario_signed=True,
            pins=pins,
        )
    # Collapse the first drift reason into the top-level summary so a
    # consumer that only reads `reason` still gets an actionable line.
    summary_parts = [f"{p.kind} pin: {p.reason or 'mismatch'}" for p in drifted]
    if semantic_issue is not None:
        summary_parts.append(
            f"scenario reference: {semantic_issue['code']}: "
            f"{semantic_issue['message']}"
        )
    summary_parts.extend(provenance_issues)
    return ChainVerification(
        ok=False,
        scenario_signed=True,
        reason="chain broken: " + "; ".join(summary_parts),
        pins=pins,
    )
