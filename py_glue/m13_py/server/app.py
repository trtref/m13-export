"""FastAPI application for the JIHAD Mission-Control UI.

Endpoints:

* ``GET  /api/health``          — service health + module version
* ``GET  /api/presets``         — list available rocket presets
* ``POST /api/runs``            — run one simulation, return full trajectory
* ``WS   /ws/telemetry``        — streaming telemetry during a live sim
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import threading
import time
from pathlib import Path
from typing import Annotated, Any, Callable, Dict, Optional

import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

import m13_py

from . import (
    actuator_library,
    algorithm_registry,
    algorithms_meta,
    approvals,
    audit,
    auth,
    batch_runs,
    burn,
    calibration_flash,
    command_verifier,
    datasheet_pdf,
    flight_report_pdf,
    flight_packages,
    operational_missions,
    rocket_compare_pdf,
    elevation as _elevation_mod,
    gcs,
    gnc,
    golden,
    hardware_catalog_v2,
    hardware_configurations,
    launchers,
    logs,
    mcap_archive,
    mcap_parity,
    mdb,
    mission_awareness,
    missions,
    nav,
    public_pois,
    reference_trajectory,
    recommendation_dismiss,
    rocket_product,
    rockets,
    selection_validator,
    template_validator,
    templates_registry,
    universal_spec,
    validate,
    vehicle_envelope,
    vehicles,
    verify,
)
from .presets import (
    _TERMINAL_HOMING_RANGE_M,
    _AeroCsvTextOverride,
    AtmosphereProfileError,  # J-ENV-MSIS — sealed climatology loader failure
    atmosphere_profile_provenance,  # J-ENV-MSIS — RunResponse provenance echo
    build_simulator_with_aero_report,
    catalog_propulsion_kind,
    list_preset_names,
    list_presets,
    resolve_launch_site_gravity_ned,  # Rule #108 — plant launch-site gravity → nav filters
)
from .fused_reserve_loader import resolve_fused_reserve_actuator_model
# J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73/#89) — execution-derived
# reserve identity + the single closed-loop dispatch predicate for REST + WS.
from .frg_execution import build_frg_execution, requires_closed_loop
from .actuator_resolver import (  # J-FAULT.2.1 — Phase 2 actuator faults
    apply_fin_loss_to_simulator,  # J-FAULT.2.3 (B.5) — permanent fin-loss physics
    build_actuator_fault_config,
)
from .fcs_resolver import (  # J-FAULT.9 — FCS computer fault injection (Phase 9 H.1-H.4)
    build_fcs_fault_config,
)
from .comms_resolver import (  # J-FAULT.7 — Communications fault injection (Phase 7 F.1-F.5)
    build_comms_fault_config,
)
from .power_resolver import (  # J-FAULT.8 — Power fault injection (Phase 8 G.1-G.3)
    build_power_fault_config,
)
from .environment_resolver import (  # J-FAULT.10 — Environment fault injection (Phase 10 I.1-I.4)
    build_environment_fault_config,
)
from .engine_resolver import (  # J-FAULT.3.0 + J-FAULT.3.1 — engine fault injection (Phase 3 founding)
    build_engine_fault_config,
)

# J-FAULT.3.4 (Phase 3 sub-session C.6) — Pogo oscillation lives in its own
# resolver because it's PERMANENT structural-propulsion physics, NOT a
# transient injector on ActuatorFaultConfig. The destination type is
# m13_py.pogo.PogoFault (a sibling pybind submodule), so the resolver
# imports the dedicated module to keep the actuator_resolver pure.
from .pogo_resolver import apply_pogo_to_simulator
from .recontact_resolver import (
    apply_recontact_to_simulator,
)  # J-FAULT.4.1 (D.1) — permanent recontact tracking physics
from .plume_resolver import (
    apply_plume_to_simulator,
)  # J-FAULT.4.2 (D.2) — permanent plume impingement physics
from .tumble_resolver import (
    apply_tumble_to_simulator,
)  # J-FAULT.4.3 (D.3) — permanent tumble dynamics physics
from .separation_resolver import (
    apply_separation_to_simulator,
)  # J-FAULT.5 (D.4-D.7) — separation fault injection
from . import rcs_factory as _rcs_factory
from . import seeker_factory as _seeker_factory
from . import geodesy as _geodesy  # GEODETIC_TARGET_ECEF §6 — dual-frame history

# J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 Runtime Catalog
# Integrity. `CatalogTamperedError` + `CatalogManifestMissingError`
# raised by `presets.build_simulator_with_aero_report` get translated
# to HTTP 503 with a Rule #92 envelope below (see the try/except in
# `run_sim` around the `_build_full_simulator_from_request` call).
from . import catalog_integrity
from .acceptance import (
    compute_vehicle_trajectory_acceptance,
    launcher_release_metrics,
)
from ._ballistic_impact import compute_ballistic_impact_miss
from .telemetry_validator import get_validator as _get_telemetry_validator
from .schemas import (
    AblationReport,
    ActuatorRealizationIdentity,
    AeroReport,
    AtmosphereProvenanceReport,  # J-ENV-MSIS — sealed profile provenance echo
    EnvelopeReport,
    GLoadReport,
    HealthResponse,
    ImpactEvent,
    MCDispersions,
    MissReport,
    MonteCarloRequest,
    MonteCarloResponse,
    SensitivityRequest,
    SensitivityEntry,
    SensitivityReport,
    PresetInfo,
    PropulsionReport,
    RcsReport,
    GncTraceSampleOut,
    GncExecutionIdentity,
    GeodeticLaunchOrigin,
    RunRequest,
    SeekerReport,
    SpinReport,
    RunResponse,
    RunSnapshot,
    SnapshotOut,
    SubsystemHealthReport,
    SuccessReport,
    WindReport,
)
from .actuator_realization import assess_allocation_realization
from .subsystem_health import derive_subsystem_health
from .run_cancellation import (
    InvalidRunOperationId,
    RunCancellationRegistry,
    RunOperationConflict,
)
from ._run_request_resolution import (
    ResolvedRunRequest,
    build_run_snapshot,
    derive_resolved_run_request,
    materialized_catalog_root,
    resolve_run_request,
)

logger = logging.getLogger(__name__)

D2R = math.pi / 180.0


def _hydrate_audit_ledger_at_startup() -> None:
    """Prove the durable audit chain before runtime health can turn green."""
    if auth._auth_mode() != "test":
        audit._ensure_db()


class _RunCancelled(RuntimeError):
    """Internal control-flow signal for a cooperatively cancelled design run."""


# ---------------------------------------------------------------------------
# J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate helper
# ---------------------------------------------------------------------------
def _is_telemetry_suppressed(
    *,
    sim: Optional["m13_py.sim.Simulator"],
    req: RunRequest,
    t_s: float,
    channel_filter: str,
) -> bool:
    """Check if the outbound telemetry frame at time ``t_s`` should be
    suppressed on the given channel (``"ws"`` or ``"rest"``).

    Uses the simulator's ``CommsFaultManager`` when available (open-loop
    WS + GCS run_engine paths). Falls back to the request's
    ``comms_fault.telemetry_loss`` Pydantic field when the simulator has
    been torn down (closed-loop WS path that replays ``run_sim`` history).

    ``channel_filter`` is ``"ws"`` for the WebSocket telemetry stream and
    ``"rest"`` for the GCS REST broadcast path. The C++ ``TelemetryChannel``
    enum (Rest/Ws/Both) determines which channels are gated.
    """
    if sim is not None and sim.has_comms_fault_manager:
        mgr = sim.comms_fault_manager
        if mgr.is_telemetry_down(t_now_s=t_s):
            ch = mgr.telemetry_channel()
            _TC = m13_py.jihad_py.comms_faults.TelemetryChannel
            if ch == _TC.Both:
                return True
            if channel_filter == "ws" and ch == _TC.Ws:
                return True
            if channel_filter == "rest" and ch == _TC.Rest:
                return True
        return False

    # Fallback: check the request's Pydantic fault config directly
    # (closed-loop WS path — simulator already torn down).
    cf = req.comms_fault
    if cf is None or cf.telemetry_loss is None:
        return False
    tl = cf.telemetry_loss
    if not math.isfinite(t_s):
        return False
    if t_s < tl.t_start_s:
        return False
    if tl.t_end_s > 0.0 and t_s > tl.t_end_s:
        return False
    # Telemetry is down — check channel
    if tl.channel == "both":
        return True
    return tl.channel == channel_filter


# ---------------------------------------------------------------------------
# R3.8.8 — Ablation telemetry helper
# ---------------------------------------------------------------------------
def _ablation_report(
    *,
    abl: "m13_py.ablation.AblationModel",
    stage_index: int,
    material: str,
    nose_radius_m: float,
    tps_limit_m: float,
) -> AblationReport:
    """Snapshot the final ``AblationModel`` state into a serialisable DTO.

    The model exposes ``fraction_remaining(limit_m)`` which returns 1.0
    for pristine TPS and 0.0 for fully burned through. We surface that
    plus the cumulative integrators (mass loss, recession, CG shift)
    so the wizard can render a "TPS health" panel without a second
    request.

    @req SR-AER-ABL-003
    """
    state = abl.state
    fraction = abl.fraction_remaining(tps_limit_m)
    return AblationReport(
        stage_index=stage_index,
        material=material,
        nose_radius_m=nose_radius_m,
        tps_thickness_mm=tps_limit_m * 1e3,
        final_mass_loss_kg=state.mass_loss_kg,
        final_recession_m=state.recession_m,
        final_cg_shift_x_m=state.cg_shift_x_m,
        fraction_remaining=fraction,
        burn_through=fraction <= 0.0,
    )


def _active_ablation_report(
    *,
    sim: "m13_py.sim.Simulator",
    req: RunRequest,
) -> Optional[AblationReport]:
    """Report the exact active stage TPS configuration and state.

    The simulator is the authority for whether ablation is active and, for a
    per-stage run, for the stage-indexed radius/material/thickness that drove
    the final state. This deliberately does not gate on the rocket-level
    request toggle: a stage-authored TPS model may be active while that legacy
    compatibility field is false.

    @req SR-AER-ABL-003 SR-DSN-MULTISTAGE-THERMAL-001 Rule #36 Rule #53
    """
    abl = sim.ablation_model
    if abl is None:
        return None

    stage_index = int(sim.active_ablation_stage_idx)
    if bool(sim.has_per_stage_ablation_config):
        kind = sim.active_ablation_material_kind
        if kind == m13_py.sim.AblationMaterialKind.CarbonCarbon:
            material = "carbon-carbon"
        elif kind == m13_py.sim.AblationMaterialKind.Pica:
            material = "pica"
        elif kind == m13_py.sim.AblationMaterialKind.SilicaPhenolic:
            material = "silica-phenolic"
        elif kind == m13_py.sim.AblationMaterialKind.Cork:
            material = "cork"
        else:
            raise RuntimeError(
                "Active per-stage ablation model has no material provenance."
            )
        nose_radius_m = float(sim.active_ablation_nose_radius_m)
        tps_limit_m = float(sim.active_ablation_tps_thickness_m)
        if not math.isfinite(tps_limit_m) or not (0.001 <= tps_limit_m <= 0.05):
            raise RuntimeError(
                "Active per-stage ablation model has invalid TPS thickness "
                f"metadata: {tps_limit_m!r} m."
            )
    else:
        # Single-stage / legacy request: the constructor consumes the root
        # radius and model while these same root fields define the readout.
        material = req.ablation_material
        nose_radius_m = req.nose_radius_m
        tps_limit_m = req.tps_thickness_mm * 1e-3

    return _ablation_report(
        abl=abl,
        stage_index=stage_index,
        material=material,
        nose_radius_m=nose_radius_m,
        tps_limit_m=tps_limit_m,
    )


# ---------------------------------------------------------------------------
# R3.x — Wind-profile + G-load envelope telemetry helpers
# ---------------------------------------------------------------------------
def _wind_report(
    *,
    sim: "m13_py.sim.Simulator",
    nodes_supplied: int,
    steady_wind_ned: Optional[list[float]],
) -> "WindReport | None":
    """Emit a wind summary from the simulator's run-level accumulators.

    None only when no wind source was supplied. Steady ``wind_ned`` is a
    physical input that changes the trajectory even with no profile nodes, so
    it must be echoed as provenance instead of hiding behind ``wind=None``.
    The simulator tracks the most-recent total wind vector for profile paths;
    pure steady wind uses the request vector as the exact consumed source.

    @req SR-AER-WIND-001
    """
    steady = (
        [float(v) for v in steady_wind_ned]
        if steady_wind_ned is not None and len(steady_wind_ned) >= 3
        else None
    )
    steady_active = steady is not None and any(abs(v) > 0.0 for v in steady[:3])
    profile_active = nodes_supplied > 0
    if not steady_active and not profile_active:
        return None
    if profile_active:
        last_wind = np.asarray(sim.last_wind_ned_total, dtype=float)
    else:
        last_wind = np.asarray(steady[:3], dtype=float)
    peak_speed = float(np.linalg.norm(last_wind))
    final_alt = float(sim.snapshot.altitude)
    source = (
        "steady_plus_profile"
        if steady_active and profile_active
        else ("profile" if profile_active else "steady")
    )
    return WindReport(
        source=source,
        steady_wind_ned=steady[:3] if steady is not None else None,
        profile_active=bool(sim.wind_profile_seen),
        nodes_supplied=nodes_supplied,
        max_wind_speed_m_s=peak_speed,
        max_wind_altitude_m=final_alt,
    )


def _atmosphere_provenance_report(
    req: RunRequest,
) -> "AtmosphereProvenanceReport | None":
    """J-ENV-MSIS — echo the sealed provenance of the atmosphere profile used.

    None on legacy runs (``atmosphere_profile_id`` unset ⇒ 7-point ISA table).
    When a profile was selected, the loader (which already verified the SHA-256
    seal at build time) exposes the sealed provenance subset; this maps it onto
    the wire report so the operator sees WHICH climatology produced the KPIs
    (Rule #36/#88). Shared by the REST + WS run paths (Rule #23/#61).

    @req SR-ENV-ATM-MSIS-001
    """
    profile_id = req.atmosphere_profile_id
    if not profile_id:
        return None
    prov = atmosphere_profile_provenance(
        profile_id,
        launch_altitude_m=req.launch_altitude_m,
    )
    return AtmosphereProvenanceReport(
        profile_id=str(prov.get("profile_id", profile_id)),
        model=prov.get("model"),
        msis_version=(
            None if prov.get("msis_version") is None
            else str(prov.get("msis_version"))
        ),
        wind_model=prov.get("wind_model"),
        wind_is_estimate=prov.get("wind_is_estimate"),
        date_utc=(
            None if prov.get("date_utc") is None else str(prov.get("date_utc"))
        ),
        lat_deg=prov.get("lat_deg"),
        lon_deg=prov.get("lon_deg"),
        ground_altitude_m=prov.get("ground_altitude_m"),
        f107=prov.get("f107"),
        f107a=prov.get("f107a"),
        ap=prov.get("ap"),
        alt_min_m=prov.get("alt_min_m"),
        alt_max_m=prov.get("alt_max_m"),
        row_count=prov.get("row_count"),
        physical_validation_level=prov.get("physical_validation_level"),
        evaluator=prov.get("evaluator"),
        bundle_sha256=prov.get("bundle_sha256"),
        surface_anchor_mode=prov.get("surface_anchor_mode"),
        surface_anchor_altitude_m=prov.get("surface_anchor_altitude_m"),
        surface_anchor_temperature_K=prov.get("surface_anchor_temperature_K"),
        sha256=prov.get("sha256"),
    )


def _gload_report(
    *,
    sim: "m13_py.sim.Simulator",
    g_load_max: float,
) -> GLoadReport:
    """Emit a g-load summary from the simulator's run-level accumulators.

    Populated on every run; ``violated`` records a strict breach.

    @req SR-CONS-GLOAD-001
    """
    return GLoadReport(
        g_load_max_configured=float(g_load_max),
        peak_g_load=float(sim.peak_g_load),
        peak_time_s=float(sim.peak_g_load_time),
        violated=bool(sim.g_load_envelope_violated),
    )


_ENVELOPE_VIOLATION_REASONS = (
    "",
    "max_q",
    "geofence_range",
    "geofence_altitude",
    "geofence_lateral",
)


def _envelope_report(*, sim: "m13_py.sim.Simulator", req) -> EnvelopeReport:
    """Emit the Stage 2.7 structural-envelope + geofence summary.

    Populated on every run (peaks are informative even when a limit is
    disabled). ``violated`` + ``violation_reason`` record the first configured
    limit that was strictly breached (Rule #13 / #36).

    @req SR-CONS-ENVELOPE-001
    """
    reason_idx = int(sim.envelope_violation_reason)
    reason = (
        _ENVELOPE_VIOLATION_REASONS[reason_idx]
        if 0 <= reason_idx < len(_ENVELOPE_VIOLATION_REASONS)
        else ""
    )
    return EnvelopeReport(
        max_q_pa_configured=float(req.max_q_pa),
        peak_q_pa=float(sim.peak_q_pa),
        geofence_max_range_m_configured=float(req.geofence_max_range_m),
        peak_range_m=float(sim.peak_geofence_range_m),
        geofence_max_altitude_m_configured=float(req.geofence_max_altitude_m),
        peak_altitude_m=float(sim.peak_geofence_altitude_m),
        geofence_lateral_bound_m_configured=float(req.geofence_lateral_bound_m),
        peak_lateral_m=float(sim.peak_geofence_lateral_m),
        violated=bool(sim.envelope_violated),
        violation_reason=reason,
    )


# J-DIVERGE (root-cause fix) — output-plausibility / numerical-divergence
# reason codes mirror Simulator::divergence_reason (0 none, 1 non_finite,
# 2 max_q, 3 lateral_g).
_DIVERGENCE_REASONS = ("", "non_finite", "max_q", "lateral_g")


def _reliability_from_sim(*, sim: "m13_py.sim.Simulator", runner=None):
    """Decide whether a run's KPI snapshot is trustworthy.

    The C++ output-plausibility guard detects a run that produces a
    physically-impossible OUTPUT (NaN/Inf state, dynamic pressure > 10 MPa, or
    lateral load > 100 g — the fingerprint of the high-Mach edge-clamp blowup).
    When it fires the apogee / max-Q the run "reached" are fabricated numerics,
    so the result is flagged unreliable and the wizard renders the KPIs as "—"
    plus an "unreliable result" badge instead of a fabricated number
    (Rule #13 / #36). Configured envelope and g-load violations remain real
    measurements and do not alter the trajectory.

    Returns ``(reliable: bool, unreliable_reason: Optional[str])``.
    """
    if runner is not None and bool(runner.navigation_failed):
        return False, f"navigation_failed:{int(runner.navigation_failure_reason)}"
    if runner is not None and runner.trace:
        final_nav_health = int(runner.trace[-1].nav_health)
        # Degraded is still state-valid, so the closed-loop runner may finish
        # the physics. It is not, however, trustworthy acceptance evidence:
        # sustained innovation rejection/high covariance can leave a finite
        # trajectory driven by a badly wrong estimate (e.g. seed 42012).
        if final_nav_health == 2:
            return False, "navigation_degraded"
    if not bool(sim.divergence_detected):
        return True, None
    idx = int(sim.divergence_reason)
    reason = _DIVERGENCE_REASONS[idx] if 0 <= idx < len(_DIVERGENCE_REASONS) else ""
    return False, (reason or "divergence")


# ---------------------------------------------------------------------------
# End-of-run termination classifier (Rule #36 output-provenance / Rule #51.3)
# ---------------------------------------------------------------------------
_FLIGHT_PHASE_IMPACT = 13
# Ground-return band (pad-relative metres). A last snapshot at/below this,
# after the vehicle actually flew, under stop_on_ground_impact, is a ground
# impact even when the FlightPhaseManager never advanced to Impact(13).
_GROUND_RETURN_EPS_M = 1.0
_LIFTOFF_EPS_M = 1.0


def _classify_impact_kind(
    *,
    final_phase: int,
    last_altitude_m: float,
    peak_altitude_m: float,
    stop_on_ground_impact: bool,
    simulation_failure_reason: Optional[str] = None,
    target_intercept: bool = False,
    navigation_failure_reason: Optional[str] = None,
):
    """Honest end-of-run discriminator -> ``(kind, reason)``.

    Provenance ladder (Rule #36 / Rule #51.3 / Rule #15):
      * explicit runner target entry -> ``('target_intercept', None)``
      * ``FlightPhase::Impact(13)``   -> ``('ground_impact', None)``
      * explicit simulation/runtime failure -> ``('failed', reason)``.
      * flew, then RETURNED TO THE GROUND (last altitude <= ground band) under
        ``stop_on_ground_impact`` while the phase machine never reached Impact
        -> ``('ground_impact', None)``. A LOW-APOGEE LOB (e.g. an
        uncontrolled/passthrough reference flight) climbs a few metres, noses
        over and comes back down while still in ``CoastAscent(6)`` -- the
        Impact(13) transition is gated behind the ImpactPrep(<=100 m)/
        Terminal(<=5000 m) descent ladder it never entered. The run terminates
        on the ground crossing, so keying the verdict ONLY on ``phase==13``
        falsely reported 'horizon' + the misleading "raise the simulation
        horizon and re-run" advisory (raising it changes nothing -- the flight
        ends at the same ground crossing). Detect from ground truth instead.
      * otherwise (still aloft when the run hit its duration horizon)
        -> ``('horizon', None)``.

    @req SR-DSN-IMPACT-EVENT-001
    """
    if target_intercept:
        return "target_intercept", None
    # The closed-loop runner can terminate before the simulator's flight-phase
    # machine reaches a natural end. Navigation failure is an explicit runtime
    # failure and must never be presented as duration
    # exhaustion ("raise the simulation horizon").
    if navigation_failure_reason:
        return "failed", navigation_failure_reason
    if final_phase == _FLIGHT_PHASE_IMPACT:
        return "ground_impact", None
    if simulation_failure_reason:
        return "failed", simulation_failure_reason
    flew = peak_altitude_m > _LIFTOFF_EPS_M
    returned_to_ground = last_altitude_m <= _GROUND_RETURN_EPS_M
    if stop_on_ground_impact and flew and returned_to_ground:
        return "ground_impact", None
    return "horizon", None


def _ground_clearance_or_relative_altitude(snapshot: SnapshotOut | None) -> float:
    """Return the vertical quantity that actually owns ground contact.

    Round-Earth snapshots carry clearance above the configured collision
    surface: route DEM when its provider is enabled, otherwise the explicitly
    disclosed constant-HAE compatibility shell. Flat-NED snapshots retain the
    historical pad-relative altitude. Keeping the choice here prevents the REST
    and WS termination classifiers from drifting.
    """
    if snapshot is None:
        return 0.0
    if snapshot.has_geodetic_altitude and snapshot.ground_clearance_m is not None:
        return float(snapshot.ground_clearance_m)
    return float(snapshot.altitude)


def _fallback_ground_shell_hae(req: RunRequest) -> float:
    """Choose the disclosed constant-HAE *compatibility* surface for ECEF.

    The route-DEM provider supersedes this scalar whenever an ECEF ground-stop
    run has a complete explicit geodetic origin. The scalar remains necessary
    for legacy/direct builders without such an origin and as a deterministic
    fallback configured in SimConfig. A no-target compatibility run returns to
    launch-site HAE (never arbitrary ellipsoid zero), while a lower authored
    target remains reachable. Target-radius entry, not this lower-endpoint
    floor, remains the authority for successful arrival.
    """
    launch_hae_m = req.launch_altitude_hae_m
    if launch_hae_m is None:
        # Only flat-NED compatibility callers can reach this branch; ECEF
        # validation resolves a complete origin before the builder runs.
        return 0.0
    endpoint_heights_m = [float(launch_hae_m)]
    if (
        req.target_geodetic is not None
        and req.target_geodetic.resolved_altitude_hae_m is not None
    ):
        endpoint_heights_m.append(
            float(req.target_geodetic.resolved_altitude_hae_m)
        )
    if (
        req.run_purpose == "gnc_design"
        and req.design_case is not None
        and req.design_case.terminal_altitude_shell_hae_m is not None
    ):
        # Reference-authoring requests deliberately keep the direct NED target
        # as their sole target authority, so they have no target_geodetic from
        # which this fallback can recover the endpoint HAE.  The design case
        # already carries the same explicit physical shell consumed by the
        # simulator's descending-altitude termination.  Include it here so the
        # phase manager cannot declare Impact/MissionComplete at a higher
        # launch-site compatibility surface before that shell is reachable.
        endpoint_heights_m.append(
            float(req.design_case.terminal_altitude_shell_hae_m)
        )
    return min(endpoint_heights_m)


def _terrain_ground_altitude_hae(lat_deg: float, lon_deg: float) -> float:
    """Return installed authoritative terrain as WGS84 ellipsoidal HAE.

    This is the deterministic callback consumed by the native ECEF ground
    crossing solver. ``lookup_elevation`` is intentionally lookup-only: unlike
    the explicit ``GET /api/elevation`` map-click endpoint, this hot path never
    calls ``cache_srtm_tile`` and therefore never performs network I/O. Missing,
    corrupt, or void SRTM data and missing/corrupt EGM96 data propagate as
    ``ElevationError`` (Rule #13), rather than silently substituting a shell.
    """
    terrain = _elevation_mod.lookup_elevation(lat_deg, lon_deg)
    if terrain.datum != _elevation_mod.VerticalDatum.EGM96_MSL:
        raise _elevation_mod.TerrainSourceCorruptError(
            "route terrain lookup returned an unexpected vertical datum: "
            f"{terrain.datum!r}"
        )
    conversion = _elevation_mod.convert_vertical_datum(
        lat_deg,
        lon_deg,
        terrain.height_m,
        input_datum=_elevation_mod.VerticalDatum.EGM96_MSL,
        output_datum=_elevation_mod.VerticalDatum.WGS84_HAE,
    )
    ground_hae_m = float(conversion.output_height_m)
    if not math.isfinite(ground_hae_m):
        raise _elevation_mod.TerrainSourceCorruptError(
            "route terrain datum conversion produced non-finite WGS84 HAE at "
            f"lat={lat_deg} lon={lon_deg}"
        )
    return ground_hae_m


def _ground_altitude_provider_for_request(
    req: RunRequest,
) -> Optional[Callable[[float, float], float]]:
    """Select route DEM only for a fully georeferenced ECEF ground-stop run.

    Latitude-only legacy/direct ECEF callers retain the constant-shell path;
    this branch is deliberate compatibility, not a claim of local terrain.
    Current API validation requires a complete origin for ECEF, while the
    explicit check here keeps the lower-level helper honest and testable.
    """
    if (
        req.integration_frame == "ecef"
        and req.stop_on_ground_impact
        and req.launch_latitude_deg is not None
        and req.launch_longitude_deg is not None
    ):
        return _terrain_ground_altitude_hae
    return None


def _ground_surface_kind_for_request(
    req: RunRequest,
    provider: Optional[Callable[[float, float], float]],
) -> str:
    """Name the collision surface that the simulator will actually use."""
    if req.integration_frame == "ecef":
        if provider is not None:
            return "route_dem_wgs84_hae"
        return "constant_hae_compatibility"
    return "flat_ned_pad_plane"


def _snapshot_with_ground_surface_kind(
    snapshot: SnapshotOut,
    ground_surface_kind: str,
) -> SnapshotOut:
    return snapshot.model_copy(
        update={"ground_surface_kind": ground_surface_kind}
    )


def _runner_intercept_radius_m(req: RunRequest) -> Optional[float]:
    """Return the 3-D airborne intercept sphere, if physically applicable.

    A ground-surface target's radius is a horizontal footprint, not a sphere
    floating above the terrain. Stopping when the vehicle first enters that
    sphere terminates one radius before ground contact and creates the exact
    Cinema symptom of a missile ending in the air. Ground targets therefore
    run to the DEM collision surface; their footprint remains an acceptance
    metric in the miss report.
    """
    if req.target_geodetic is not None and req.target_geodetic.is_ground_surface:
        return None
    if req.target_radius_m is None or req.target_radius_m <= 0.0:
        return None
    return float(req.target_radius_m)


# ---------------------------------------------------------------------------
# Initial-condition helpers
# ---------------------------------------------------------------------------
def _quat_from_launch_angles(pitch_deg: float, heading_deg: float) -> np.ndarray:
    """Body→NED quaternion from launch pitch (elevation) and heading.

    ZYX (yaw-pitch-roll) Hamilton convention shared with quaternion_utils.py.
    pitch_deg=+90° aligns body +X with NED -Z (straight up).
    """
    return m13_py.math.euler_to_quaternion(0.0, pitch_deg * D2R, heading_deg * D2R)


def _initial_velocity(speed_m_s: float, quat: np.ndarray) -> np.ndarray:
    """Velocity in NED for speed along body +X given the attitude quaternion."""
    if speed_m_s == 0.0:
        return np.zeros(3)
    R_body_to_ned = m13_py.math.quaternion_to_rotation_matrix(quat)
    return R_body_to_ned @ np.array([speed_m_s, 0.0, 0.0])


# ---------------------------------------------------------------------------
# GEODETIC_TARGET_ECEF_MASTER_PLAN §6 / §233-234 (Phase 3, item 10) — dual-frame
# history. Populate the launch-tangent geodetic companion (SnapshotOut.
# geodetic_lla = [lat_deg, lon_deg, alt_m_HAE]) for every history sample, in
# place, when the run carries a COMPLETE launch origin. The conversion routes
# through the WGS84 SSOT (geodesy.ned_to_geodetic — the documented "engine→map
# display inverse"); pos_ned is launch-tangent NED in EVERY integration frame
# (flat_ned / None / ecef), so this is a valid display readout for all of them.
#
# Honesty + Rule #20: when lat0/lon0 is absent we leave geodetic_lla=None (its
# default) — no fabricated (0,0,0) origin (Rule #36). Longitude is read ONLY
# here, never by the EOM/presets (gravity is longitude-invariant), so attaching
# the companion cannot perturb any flat_ned/ecef trajectory baseline, and two
# identical runs are byte-identical because ned_to_geodetic is pure.
# ---------------------------------------------------------------------------
def _attach_geodetic_history(hist, lat0, lon0, alt0_hae) -> None:
    """Set ``geodetic_lla`` on each ``SnapshotOut`` in ``hist`` (mutated in
    place) iff a complete launch origin is present; otherwise leave it None."""
    if lat0 is None or lon0 is None or alt0_hae is None:
        return
    _lat0 = float(lat0)
    _lon0 = float(lon0)
    _alt0_hae = float(alt0_hae)
    for s in hist:
        # Rule #36 honest-unavailable: a divergent / fault-injected sample with a
        # non-finite pos_ned would poison all three geodetic components (they
        # share one ECEF vector), serializing as a misleading [null, null, null]
        # triple that reads as "computed". Leave geodetic_lla at its None default
        # instead — None == "no valid geodetic", a present 3-list == "computed".
        # Mirrors the NaN→None finite-guards already used for the engagement/miss
        # KPIs in this file.
        if not all(math.isfinite(x) for x in s.pos_ned):
            continue
        # ECEF runs already carry the engine-derived world state. Invert that
        # state directly; flat-NED legacy samples have no ECEF view and retain
        # the canonical launch-NED→WGS84 display transform.
        if s.pos_ecef is not None and all(math.isfinite(x) for x in s.pos_ecef):
            s.geodetic_lla = list(_geodesy.ecef_to_geodetic(*s.pos_ecef))
        else:
            s.geodetic_lla = list(
                _geodesy.ned_to_geodetic(
                    tuple(s.pos_ned), _lat0, _lon0, _alt0_hae
                )
            )


def _json_nan_safe(obj):
    """Recursively replace non-finite floats (NaN / ±Inf) with None so a payload
    serialises to VALID JSON over Starlette's ``ws.send_json`` — which calls
    ``json.dumps(allow_nan=True)`` and would otherwise emit bare ``NaN`` /
    ``Infinity`` tokens that a browser ``JSON.parse`` rejects. This mirrors the
    REST path's FastAPI ``jsonable_encoder`` (NaN→null), restoring the Rule #53
    REST↔WS cross-protocol parity invariant on divergent / fault-injected runs
    where the trajectory state goes non-finite (pos_ned, peaks, final_time, …).
    Finite payloads are returned structurally identical (content-equal)."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_nan_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_nan_safe(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# R3.8.4 + R3.8.5 — Launch initial-condition dispatcher
#
# Builds (pos_ned, vel_ned, quat, omega_body) for ``Simulator.initialize``
# from a ``RunRequest``. When ``req.launch_mode`` is None or ``mode ==
# "ground"`` we honour the legacy flat fields so every pre-R3.8.4 run is
# bit-exact. When ``mode in {"air", "ship"}`` we delegate to the pybind-
# exposed C++ ``compute_*_launch_initial_state`` so native + WASM share
# one source of truth (R4.1 parity).
#
# @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
# ---------------------------------------------------------------------------
def _initial_state_from_request(
    req: RunRequest,
):  # -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]
    """Return (pos_ned, vel_ned, quat, omega_body) for ``Simulator.initialize``."""
    spec = req.launch_mode
    if spec is None or spec.mode == "ground":
        quat = _quat_from_launch_angles(req.launch_pitch_deg, req.launch_heading_deg)
        vel = _initial_velocity(req.initial_speed_m_s, quat)
        # `RocketDynamics` stores body rate relative to the launch-fixed NED
        # frame, not inertial body rate.  A body fixed to the ground therefore
        # starts at zero in every integration frame.  Earth rotation belongs
        # only in the translational apparent-force terms; seeding it here makes
        # the attitude rotate spuriously by omega_earth*t.
        omega = np.zeros(3)
        return np.zeros(3), vel, quat, omega

    if spec.mode == "air":
        params = m13_py.sim.AirLaunchParams()
        params.carrier_altitude_m = spec.carrier_altitude_m
        params.carrier_speed_mps = spec.carrier_speed_mps
        params.carrier_heading_deg = spec.carrier_heading_deg
        params.carrier_pitch_deg = spec.carrier_pitch_deg
        params.carrier_bank_deg = spec.carrier_bank_deg
        params.release_pitch_offset_deg = spec.release_pitch_offset_deg
        params.release_heading_offset_deg = spec.release_heading_offset_deg
        params.release_separation_mps = spec.release_separation_mps
        params.drop_delay_s = spec.drop_delay_s
        ic = m13_py.sim.compute_air_launch_initial_state(params)
    elif spec.mode == "ship":
        params = m13_py.sim.ShipLaunchParams()
        params.deck_altitude_m = spec.deck_altitude_m
        params.vessel_heading_deg = spec.vessel_heading_deg
        params.vessel_speed_mps = spec.vessel_speed_mps
        params.vessel_pitch_deg = spec.vessel_pitch_deg
        params.vessel_roll_deg = spec.vessel_roll_deg
        params.canister_eject_velocity_mps = spec.canister_eject_velocity_mps
        params.launcher_elevation_deg = spec.launcher_elevation_deg
        params.launcher_azimuth_deg = spec.launcher_azimuth_deg
        ic = m13_py.sim.compute_ship_launch_initial_state(params)
    else:  # pragma: no cover — pydantic Literal already constrains the value
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported launch_mode.mode={spec.mode!r}",
        )

    return (
        np.asarray(ic.pos_ned, dtype=float).copy(),
        np.asarray(ic.vel_ned, dtype=float).copy(),
        np.asarray(ic.quat, dtype=float).copy(),
        np.asarray(ic.omega_body, dtype=float).copy(),
    )


def _launcher_config_from_request(req: RunRequest) -> Optional[dict]:
    """Merge launch-mode kinematics into an attached aircraft launcher.

    AirLaunchParams seeds ``Simulator.initialize``. An attached pylon/rail then
    owns the early ticks and historically replaced that state with its own
    canonical 250 m/s carrier defaults. Keep one launch-state authority by
    projecting the authored carrier/release fields into the launcher config as
    well. Explicit launcher-only fields are preserved; shared kinematic fields
    are owned by ``launch_mode`` (Rule #41/#84).
    """
    spec = req.launch_mode
    if spec is None:
        return None
    config = dict(spec.launcher_config or {})
    if spec.mode != "air" or spec.launcher_type not in {
        "aircraft_pylon", "aircraft_rail"
    }:
        return config or None

    config.update({
        "carrier_velocity_m_s": float(spec.carrier_speed_mps),
        "carrier_heading_deg": float(spec.carrier_heading_deg),
        "carrier_pitch_deg": float(spec.carrier_pitch_deg),
        "carrier_bank_deg": float(spec.carrier_bank_deg),
        "release_pitch_offset_deg": float(spec.release_pitch_offset_deg),
        "release_heading_offset_deg": float(spec.release_heading_offset_deg),
    })
    if spec.launcher_type == "aircraft_pylon":
        # The pylon's ejector is the same physical impulse authored as the
        # launch-mode release separation; never apply a hidden default impulse.
        config["ejector_velocity_m_s"] = float(spec.release_separation_mps)
    return config


# ---------------------------------------------------------------------------
# Monte-Carlo physical dispersions (J-R7.MC-RUN — Rule #16 / #20 / #36)
# ---------------------------------------------------------------------------
# J-R7.RULE-MC — D3-A / D3-B closure (founding D3 sweep, 2026-06-04).
#
# Per-dimension salt mix for independent sub-RNGs. Pre-fix a SINGLE
# `random.Random(trial_seed)` drew sequentially for all six axes —
# wind first (3 draws), then pitch, then heading, then mass, then cg,
# then aero_drag. The draws were therefore CORRELATED: trial #5
# carrying wind=+3σ could not also carry mass=−2σ independently
# because the RNG state advanced through both. The MC ensemble
# biased toward correlated tails instead of sampling the joint
# distribution.
#
# The fix: derive an INDEPENDENT per-dimension RNG by mixing
# `trial_seed` with a stable per-dimension salt via Knuth's
# multiplicative hash (constant `2654435761` is the golden-ratio
# integer often used as a high-quality LCG multiplier). The mix
# is deterministic per (trial_seed, dim) and decorrelates the six
# axes — sampling one is independent of the others (Rule #20
# determinism + Rule #15 root-cause fix for the founding D3-A
# defect).
_MC_DIM_SALT: dict[str, int] = {
    "wind": 0x9E3779B1,
    "launch_pitch": 0x85EBCA77,
    "launch_heading": 0xC2B2AE3D,
    "mass": 0x27D4EB2F,
    "cg": 0x165667B1,
    "aero_drag": 0xD3A2646C,
    # J-MC.15-PHASE15 — 7 new dispersion dimensions (Rule #20 deterministic
    # per-dim seeding). Each salt is a distinct 32-bit constant so the per-
    # dim RNGs don't accidentally correlate.
    "inertia": 0xBF58476D,
    "propellant_mass": 0x94D049BB,
    "launch_altitude": 0x9FB21C65,
    "initial_velocity": 0x4DDB1D8F,
    "thrust_magnitude": 0xE7037ED1,
    "surface_temperature": 0x71B1A6D9,
    "surface_pressure": 0xDDCEF7E5,
    # J-MC.15-PHASE17-LN — 4 new CG asymmetry + thrust misalignment dims
    "cg_offset_lateral": 0x42C2E5B1,
    "cg_offset_vertical": 0x7E9D8C4F,
    "thrust_misalignment_pitch": 0xB5297A4D,
    "thrust_misalignment_yaw": 0xC8A91E3B,
    # J-MC.15-PHASE16-K — 2 aero multiplier dispersion dims (Tier-1)
    "cn_alpha": 0x3A2C8E91,
    "cm_q": 0x16FCD3A7,
    # J-MC.AERO.TIER2 — 10 aero multiplier dispersion dims (Tier-2)
    "cy_beta": 0x5A7B9C2E,
    "cl_p": 0x8F1D4E63,
    "cn_r": 0x2B6C0817,
    "cn_delta": 0xE439A1C5,
    "cm_delta": 0x7C5A29F8,
    "cp_shift": 0x4E89D267,
    "magnus": 0xA3B47C19,
    "base_drag": 0xD7E62B4A,
    "compressibility": 0x1F8A3D9C,
    "fin_effectiveness": 0x6B95E472,
    # J-MC.PROPULSION.1 — Phase 17 N full (ISP + burn duration)
    "isp": 0x9F2A7D4B,
    "burn_duration": 0xC34E0185,
    # J-MC.15-PHASE18 — 7 atmospheric Tier-1 dispersion dims (Rule #20
    # D3-A independent sub-RNG seeding). Each salt is a distinct 32-bit
    # constant chosen to be Hamming-distant from the existing 21 to
    # avoid accidental correlation through the SplitMix64-style mixer.
    "wind_direction": 0x8B49E6C3,
    "wind_vertical": 0xF7A352D9,
    "headwind_bias": 0x2D6B98FE,
    "wind_profile_magnitude": 0x59E40B27,
    "wind_profile_direction": 0xA1CC7385,
    "wind_shear": 0xB73F19A6,
    "launch_latitude": 0x6E821D4B,
}


def _mc_sub_rng(trial_seed: int, dim: str) -> random.Random:
    """Build an INDEPENDENT per-dimension `random.Random` for the trial.

    Mix `trial_seed` with the per-dimension salt via Knuth's
    multiplicative hash so each dimension draws from its own stream.
    Deterministic per (trial_seed, dim) so the same MC request always
    samples the same joint draw across all six axes (Rule #20).

    @req SR-SIM-MONTECARLO-001 Rule #15 Rule #20
    """
    salt = _MC_DIM_SALT.get(dim, 0)
    # 64-bit mix; the Python `random.Random` accepts any int seed.
    mixed = ((int(trial_seed) * 2654435761) ^ salt) & 0xFFFFFFFFFFFFFFFF
    return random.Random(mixed)


def _apply_mc_dispersions(
    run: RunRequest,
    disp: MCDispersions,
    trial_seed: int,
) -> tuple[set[str], set[str]]:
    """Perturb a per-trial RunRequest copy with deterministic, INDEPENDENT
    per-dimension physical dispersions (J-R7.MC-RUN + J-R7.RULE-MC).

    Mutates ``run`` in place. Returns ``(applied, skipped)`` — the names of
    dispersions actually applied (the perturbed field reaches the run pipeline,
    Rule #16) and the names requested but skipped because the run carries no
    backing override (Rule #36 — disclosed, never fabricated). ``trial_seed``
    fully determines the draw (Rule #20: same seed ⇒ identical perturbation).

    J-R7.RULE-MC D3-A: each axis gets its OWN `random.Random` via
    `_mc_sub_rng(trial_seed, axis_name)`. The pre-fix sequential
    sampling on a shared RNG created correlated draws across the six
    axes; independent sub-RNGs sample the joint distribution honestly.

    J-R7.RULE-MC D3-B: `mass`/`cg` dispersion now also perturbs
    multi-stage `stages_override[].mass_properties` when no rocket-level
    `mass_override` is set. Pre-fix the silent skip happened on EVERY
    multi-stage scenario — an operator who set `mass_sigma=5%` on a
    two-stage rocket got 0% actual dispersion with the skip disclosed
    only via `MonteCarloResponse.note` (which Page 4.1 doesn't render).
    """
    applied: set[str] = set()
    skipped: set[str] = set()

    if disp.wind_sigma_mps > 0.0:
        rng = _mc_sub_rng(trial_seed, "wind")
        base = list(run.wind_ned) if run.wind_ned and len(run.wind_ned) >= 3 else [0.0, 0.0, 0.0]
        run.wind_ned = [base[k] + rng.gauss(0.0, disp.wind_sigma_mps) for k in range(3)]
        applied.add("wind")

    if disp.launch_pitch_sigma_deg > 0.0:
        rng = _mc_sub_rng(trial_seed, "launch_pitch")
        delta_deg = rng.gauss(0.0, disp.launch_pitch_sigma_deg)
        if run.launch_mode is not None and run.launch_mode.mode == "air":
            # Launch-angle dispersion describes weapon-to-launcher separation,
            # not uncertainty in the carrier aircraft's flight path. Rotating
            # carrier_pitch_deg also rotates the inherited 280 m/s velocity and
            # turns a 0.5° release tolerance into a different aircraft mission.
            # Apply it to the consumed rocket-relative release offset instead.
            pitch = run.launch_mode.release_pitch_offset_deg + delta_deg
            run.launch_mode.release_pitch_offset_deg = max(
                -45.0, min(45.0, pitch)
            )
        else:
            pitch = run.launch_pitch_deg + delta_deg
            # Ground launch consumes the legacy field and requires [1, 90].
            run.launch_pitch_deg = max(1.0, min(90.0, pitch))
        applied.add("launch_pitch")

    if disp.launch_heading_sigma_deg > 0.0:
        rng = _mc_sub_rng(trial_seed, "launch_heading")
        delta_deg = rng.gauss(0.0, disp.launch_heading_sigma_deg)
        if run.launch_mode is not None and run.launch_mode.mode == "air":
            heading = run.launch_mode.release_heading_offset_deg + delta_deg
            run.launch_mode.release_heading_offset_deg = max(
                -45.0, min(45.0, heading)
            )
        else:
            heading = run.launch_heading_deg + delta_deg
            run.launch_heading_deg = heading % 360.0
        applied.add("launch_heading")

    if disp.mass_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "mass")
        # clamp the factor so a tail draw cannot drive mass non-physical.
        # The SAME factor is applied across every backing anchor — wet/dry
        # of every stage — so a multi-stage trial perturbs by a coherent
        # mass-fraction (a rocket built 1% heavier overall, NOT first-stage
        # +1% and second-stage independently).
        factor = 1.0 + rng.gauss(0.0, disp.mass_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        if run.mass_override is not None:
            # Single-stage backing — pre-J-R7.RULE-MC path (bit-exact for
            # any single-stage MC request).
            for anchor in (run.mass_override.wet, run.mass_override.dry):
                anchor.mass_kg = max(0.1, min(1_000_000.0, anchor.mass_kg * factor))
            applied.add("mass")
        elif run.stages_override:
            # D3-B closure: multi-stage backing. Each stage carries its own
            # `mass_properties` (Optional). Stages that left it None inherit
            # from the catalog/heuristic and are silently skipped here —
            # nothing to perturb. We require ≥ 1 stage to carry mass_properties
            # for the dispersion to count as "applied"; otherwise we disclose
            # as skipped so the operator knows the multi-stage request had
            # no authored mass to perturb (Rule #36).
            perturbed_any = False
            for stage in run.stages_override:
                mp = stage.mass_properties
                if mp is None:
                    continue
                for anchor in (mp.wet, mp.dry):
                    anchor.mass_kg = max(0.1, min(1_000_000.0, anchor.mass_kg * factor))
                perturbed_any = True
            if perturbed_any:
                applied.add("mass")
            else:
                skipped.add("mass")
        else:
            skipped.add("mass")

    if disp.cg_sigma_m > 0.0:
        rng = _mc_sub_rng(trial_seed, "cg")
        offset = rng.gauss(0.0, disp.cg_sigma_m)
        if run.mass_override is not None:
            for anchor in (run.mass_override.wet, run.mass_override.dry):
                anchor.cg_x_m = max(0.0, min(50.0, anchor.cg_x_m + offset))
            applied.add("cg")
        elif run.stages_override:
            # D3-B closure: same multi-stage path as mass above.
            perturbed_any = False
            for stage in run.stages_override:
                mp = stage.mass_properties
                if mp is None:
                    continue
                for anchor in (mp.wet, mp.dry):
                    anchor.cg_x_m = max(0.0, min(50.0, anchor.cg_x_m + offset))
                perturbed_any = True
            if perturbed_any:
                applied.add("cg")
            else:
                skipped.add("cg")
        else:
            skipped.add("cg")

    if disp.aero_drag_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "aero_drag")
        # ca_multiplier is the universally-consumed drag knob (default 1.0,
        # compounds onto whichever aero path wins) — no override needed, so
        # aero-drag dispersion applies to every run. Clamp the factor + the
        # result to the schema envelope [0.1, 10.0] (Rule #32).
        factor = 1.0 + rng.gauss(0.0, disp.aero_drag_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.ca_multiplier = max(0.1, min(10.0, run.ca_multiplier * factor))
        applied.add("aero_drag")

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE15 dispersion expansion (7 new dims).
    # Each block follows the existing pattern:
    #   1. Per-dim _mc_sub_rng (independent draws — Rule #20)
    #   2. Apply factor/offset within physical envelope (Rule #32)
    #   3. Track in applied/skipped sets for the response (Rule #36)
    # ────────────────────────────────────────────────────────────────────

    # ── L — Inertia (consistent rocket build factor across Ixx/Iyy/Izz) ──
    if disp.inertia_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "inertia")
        factor = 1.0 + rng.gauss(0.0, disp.inertia_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))  # ±50% hard clamp (envelope)
        if run.mass_override is not None:
            for anchor in (run.mass_override.wet, run.mass_override.dry):
                new_inertia = tuple(
                    max(1e-6, min(1e6, axis * factor)) for axis in anchor.inertia_kgm2
                )
                anchor.inertia_kgm2 = new_inertia  # type: ignore[assignment]
            applied.add("inertia")
        elif run.stages_override:
            perturbed_any = False
            for stage in run.stages_override:
                mp = stage.mass_properties
                if mp is None:
                    continue
                for anchor in (mp.wet, mp.dry):
                    new_inertia = tuple(
                        max(1e-6, min(1e6, axis * factor)) for axis in anchor.inertia_kgm2
                    )
                    anchor.inertia_kgm2 = new_inertia  # type: ignore[assignment]
                perturbed_any = True
            if perturbed_any:
                applied.add("inertia")
            else:
                skipped.add("inertia")
        else:
            skipped.add("inertia")

    # ── L — Propellant mass (PropulsionOverride only) ──────────────────
    if disp.propellant_mass_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "propellant_mass")
        factor = 1.0 + rng.gauss(0.0, disp.propellant_mass_sigma_pct / 100.0)
        factor = max(0.8, min(1.2, factor))  # ±20% hard clamp
        if run.propulsion_override is not None:
            base = run.propulsion_override.propellant_mass_kg
            run.propulsion_override.propellant_mass_kg = max(1e-3, min(5.0e5, base * factor))
            applied.add("propellant_mass")
        else:
            skipped.add("propellant_mass")

    # ── M — Launch altitude ────────────────────────────────────────────
    if disp.launch_altitude_sigma_m > 0.0:
        rng = _mc_sub_rng(trial_seed, "launch_altitude")
        offset = rng.gauss(0.0, disp.launch_altitude_sigma_m)
        run.launch_altitude_m = max(-500.0, min(200000.0, run.launch_altitude_m + offset))
        applied.add("launch_altitude")

    # ── M — Initial velocity (air-launch + rail) ───────────────────────
    if disp.initial_velocity_sigma_mps > 0.0:
        rng = _mc_sub_rng(trial_seed, "initial_velocity")
        offset = rng.gauss(0.0, disp.initial_velocity_sigma_mps)
        # initial_speed_m_s envelope is [0, 5000] m/s in RunRequest
        run.initial_speed_m_s = max(0.0, min(5000.0, run.initial_speed_m_s + offset))
        applied.add("initial_velocity")

    # ── N — Thrust magnitude (via propellant_mass scaling — Tier 1) ────
    # NOTE: This scales total impulse via propellant_mass_kg, which is the
    # closest proxy in Tier 1 without C++ thrust-curve multiplier wire.
    # Full per-tick thrust multiplier deferred to J-MC.15.WIDER-SWEEP.
    if disp.thrust_magnitude_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "thrust_magnitude")
        factor = 1.0 + rng.gauss(0.0, disp.thrust_magnitude_sigma_pct / 100.0)
        factor = max(0.9, min(1.1, factor))  # ±10% hard clamp
        if run.propulsion_override is not None:
            base = run.propulsion_override.propellant_mass_kg
            run.propulsion_override.propellant_mass_kg = max(1e-3, min(5.0e5, base * factor))
            applied.add("thrust_magnitude")
        else:
            skipped.add("thrust_magnitude")

    # ── N full (J-MC.PROPULSION.1) — ISP multiplier dispersion ─────────
    # The C++ PropulsionConfig.isp_multiplier scales thrust proportionally
    # without changing mass_flow ⇒ effective Isp = F / (m_dot · g0) shifts.
    # Per-trial factor sampled in [0.7, 1.3] (±30% hard clamp on the
    # multiplier; the σ envelope itself is [0, 20]%).
    # Skipped when no propulsion_override (Rule #36 — the catalog path
    # would need MOCK_DEBT::mc-dispersion-propulsion-catalog-wire-pending
    # to reach the C++ AeroConfig field through `_make_propulsion`).
    if disp.isp_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "isp")
        factor = 1.0 + rng.gauss(0.0, disp.isp_sigma_pct / 100.0)
        factor = max(0.7, min(1.3, factor))
        if run.propulsion_override is not None:
            base = float(getattr(run.propulsion_override, "isp_multiplier", 1.0) or 1.0)
            run.propulsion_override.isp_multiplier = max(0.5, min(2.0, base * factor))
            applied.add("isp")
        else:
            skipped.add("isp")

    # ── N full (J-MC.PROPULSION.1) — Burn duration multiplier ──────────
    # The C++ PropulsionConfig.burn_duration_multiplier shifts the
    # thrust-curve `burn_time_s` per trial ⇒ thrust returns 0 past the
    # scaled gate. Per-trial factor in [0.85, 1.15] (±15% hard clamp).
    # Skipped when no propulsion_override (same Rule #36 path).
    if disp.burn_duration_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "burn_duration")
        factor = 1.0 + rng.gauss(0.0, disp.burn_duration_sigma_pct / 100.0)
        factor = max(0.85, min(1.15, factor))
        if run.propulsion_override is not None:
            base = float(getattr(run.propulsion_override, "burn_duration_multiplier", 1.0) or 1.0)
            run.propulsion_override.burn_duration_multiplier = max(0.5, min(2.0, base * factor))
            applied.add("burn_duration")
        else:
            skipped.add("burn_duration")

    # ── O — Surface temperature (atmosphere) ───────────────────────────
    # surface_temperature_c is Optional[float] — None means "use ISA default"
    # (15 °C). The MC pre-fills the ISA default on the FIRST trial that asks
    # for surface-temperature dispersion so the operator's σ becomes a
    # meaningful perturbation rather than silently flipping the field on/off.
    # Envelope is [-80, 60] °C.
    if disp.surface_temperature_sigma_c > 0.0:
        rng = _mc_sub_rng(trial_seed, "surface_temperature")
        offset = rng.gauss(0.0, disp.surface_temperature_sigma_c)
        base = run.surface_temperature_c if run.surface_temperature_c is not None else 15.0
        run.surface_temperature_c = max(-80.0, min(60.0, base + offset))
        applied.add("surface_temperature")

    # ── O — Surface pressure (atmosphere) ──────────────────────────────
    # Same Optional[float] handling as temperature; ISA default is 1013.25 hPa.
    if disp.surface_pressure_sigma_hpa > 0.0:
        rng = _mc_sub_rng(trial_seed, "surface_pressure")
        offset = rng.gauss(0.0, disp.surface_pressure_sigma_hpa)
        base = run.surface_pressure_hpa if run.surface_pressure_hpa is not None else 1013.25
        run.surface_pressure_hpa = max(800.0, min(1100.0, base + offset))
        applied.add("surface_pressure")

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE17-LN (2026-06-07) — Phase 17 L+N dispersions.
    # CG asymmetry (L): perturbs MassOverride.{wet,dry}.cg_{y,z}_m.
    # Thrust misalignment (N): perturbs PropulsionOverride.thrust_
    #   misalignment_{pitch,yaw}_deg.
    # ────────────────────────────────────────────────────────────────────

    # ── L — CG lateral offset (body Y) ─────────────────────────────────
    if disp.cg_offset_lateral_sigma_m > 0.0:
        rng = _mc_sub_rng(trial_seed, "cg_offset_lateral")
        offset = rng.gauss(0.0, disp.cg_offset_lateral_sigma_m)
        # Clamp the sample to the field's ±0.5 m envelope (Rule #32).
        offset = max(-0.5, min(0.5, offset))
        if run.mass_override is not None:
            for anchor in (run.mass_override.wet, run.mass_override.dry):
                # Additive: starts from the operator-authored nominal cg_y_m
                # (default 0.0) and adds the per-trial perturbation.
                anchor.cg_y_m = max(-0.5, min(0.5, anchor.cg_y_m + offset))
            applied.add("cg_offset_lateral")
        elif run.stages_override:
            perturbed_any = False
            for stage in run.stages_override:
                mp = stage.mass_properties
                if mp is None:
                    continue
                # stages_override mass anchors may not yet carry cg_y_m
                # in older drafts — coerce via getattr fallback.
                for anchor in (mp.wet, mp.dry):
                    base_y = float(getattr(anchor, "cg_y_m", 0.0) or 0.0)
                    if hasattr(anchor, "cg_y_m"):
                        anchor.cg_y_m = max(-0.5, min(0.5, base_y + offset))
                perturbed_any = True
            if perturbed_any:
                applied.add("cg_offset_lateral")
            else:
                skipped.add("cg_offset_lateral")
        else:
            skipped.add("cg_offset_lateral")

    # ── L — CG vertical offset (body Z) ────────────────────────────────
    if disp.cg_offset_vertical_sigma_m > 0.0:
        rng = _mc_sub_rng(trial_seed, "cg_offset_vertical")
        offset = rng.gauss(0.0, disp.cg_offset_vertical_sigma_m)
        offset = max(-0.5, min(0.5, offset))
        if run.mass_override is not None:
            for anchor in (run.mass_override.wet, run.mass_override.dry):
                anchor.cg_z_m = max(-0.5, min(0.5, anchor.cg_z_m + offset))
            applied.add("cg_offset_vertical")
        elif run.stages_override:
            perturbed_any = False
            for stage in run.stages_override:
                mp = stage.mass_properties
                if mp is None:
                    continue
                for anchor in (mp.wet, mp.dry):
                    base_z = float(getattr(anchor, "cg_z_m", 0.0) or 0.0)
                    if hasattr(anchor, "cg_z_m"):
                        anchor.cg_z_m = max(-0.5, min(0.5, base_z + offset))
                perturbed_any = True
            if perturbed_any:
                applied.add("cg_offset_vertical")
            else:
                skipped.add("cg_offset_vertical")
        else:
            skipped.add("cg_offset_vertical")

    # ── N — Thrust misalignment pitch (body Y axis rotation) ───────────
    # Unlike CG: this ALWAYS applies (no override-surface required).
    # When propulsion_override is None, the Simulator's
    # set_thrust_misalignment is still called via presets.py with the
    # perturbed angle. The trick: we synthesise a minimal propulsion
    # override-style payload on the run if none exists, OR — simpler —
    # we just mutate the existing optional field if present. Since the
    # angle reaches Simulator via presets.py reading from
    # propulsion_override, we add a top-level RunRequest hook by
    # ensuring the perturbed value reaches the override when present.
    # When propulsion_override is None, we DISCLOSE skip (Rule #36).
    if disp.thrust_misalignment_pitch_sigma_deg > 0.0:
        rng = _mc_sub_rng(trial_seed, "thrust_misalignment_pitch")
        offset = rng.gauss(0.0, disp.thrust_misalignment_pitch_sigma_deg)
        # Clamp to the propulsion_override envelope (±2°) — beyond this,
        # the C++ side also clamps to ±5° (the wider C++ envelope
        # absorbs tail draws on σ stacked atop a 2° nominal).
        offset = max(-2.0, min(2.0, offset))
        if run.propulsion_override is not None:
            base = run.propulsion_override.thrust_misalignment_pitch_deg
            run.propulsion_override.thrust_misalignment_pitch_deg = max(
                -2.0, min(2.0, base + offset)
            )
            applied.add("thrust_misalignment_pitch")
        else:
            skipped.add("thrust_misalignment_pitch")

    # ── N — Thrust misalignment yaw (body Z axis rotation) ─────────────
    if disp.thrust_misalignment_yaw_sigma_deg > 0.0:
        rng = _mc_sub_rng(trial_seed, "thrust_misalignment_yaw")
        offset = rng.gauss(0.0, disp.thrust_misalignment_yaw_sigma_deg)
        offset = max(-2.0, min(2.0, offset))
        if run.propulsion_override is not None:
            base = run.propulsion_override.thrust_misalignment_yaw_deg
            run.propulsion_override.thrust_misalignment_yaw_deg = max(-2.0, min(2.0, base + offset))
            applied.add("thrust_misalignment_yaw")
        else:
            skipped.add("thrust_misalignment_yaw")

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE16-K (2026-06-07) — aero CN + CM multiplier
    # dispersions. Always-apply: the cn/cm multiplier fields default
    # to 1.0 ⇒ no override surface required.
    # ────────────────────────────────────────────────────────────────────

    # ── K — CN_alpha multiplier dispersion ─────────────────────────────
    if disp.cn_alpha_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "cn_alpha")
        factor = 1.0 + rng.gauss(0.0, disp.cn_alpha_sigma_pct / 100.0)
        # Clamp the per-trial factor to ±50% then the result to the
        # schema envelope [0.1, 10.0] (matches Rule #32 + the C++
        # AeroConfig::CN_multiplier path).
        factor = max(0.5, min(1.5, factor))
        run.cn_multiplier = max(0.1, min(10.0, run.cn_multiplier * factor))
        applied.add("cn_alpha")

    # ── K — CM_q multiplier dispersion ─────────────────────────────────
    if disp.cm_q_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "cm_q")
        factor = 1.0 + rng.gauss(0.0, disp.cm_q_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.cm_multiplier = max(0.1, min(10.0, run.cm_multiplier * factor))
        applied.add("cm_q")

    # ──────────────────────────────────────────────────────────────────
    # J-MC.AERO.TIER2 (2026-06-07) — Phase 16 K Tier-2: 10 NEW aero
    # multiplier dispersion blocks. Each perturbs the matching
    # RunRequest field via a per-trial Gaussian factor (or offset, for
    # cp_shift_m) and tracks the canonical name in the applied set
    # so the MonteCarloResponse / SensitivityReport can disclose
    # honestly (Rule #36).
    #
    # FULL C++ WIRING STATUS:
    # - The C++ AeroConfig fields exist (J-FAULT.16.K-TIER2 subagent
    #   added them + the pybind kwargs are exposed)
    # - The `_make_aero` builder kwargs path needs extension to read
    #   these 10 RunRequest fields and pass through — deferred to
    #   MOCK_DEBT::mc-dispersion-aero-tier2-make-aero-wire-pending
    # - In the meantime: the apply blocks perturb the RunRequest
    #   fields cleanly; the perturbation REACHES the request but
    #   does NOT YET reach AerodynamicsConfig in the simulator
    # - Phase 19 Sensitivity Analyzer WILL see the dispersions in
    #   its ranking, but their contribution will read as 0% until
    #   the builder wire lands (honest 0% reflects "we haven't built
    #   the C++ path yet", NOT "this dim has no impact")
    # ──────────────────────────────────────────────────────────────────

    # ── K Tier-2 — CY (side force) ────────────────────────────────────
    if disp.cy_beta_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "cy_beta")
        factor = 1.0 + rng.gauss(0.0, disp.cy_beta_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.cy_multiplier = max(0.1, min(10.0, run.cy_multiplier * factor))
        applied.add("cy_beta")

    # ── K Tier-2 — Clp (roll damping) ─────────────────────────────────
    if disp.cl_p_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "cl_p")
        factor = 1.0 + rng.gauss(0.0, disp.cl_p_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.clp_multiplier = max(0.1, min(10.0, run.clp_multiplier * factor))
        applied.add("cl_p")

    # ── K Tier-2 — Cnr (yaw damping) ──────────────────────────────────
    if disp.cn_r_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "cn_r")
        factor = 1.0 + rng.gauss(0.0, disp.cn_r_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.cnr_multiplier = max(0.1, min(10.0, run.cnr_multiplier * factor))
        applied.add("cn_r")

    # ── K Tier-2 — CN_delta (fin normal control authority) ────────────
    if disp.cn_delta_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "cn_delta")
        factor = 1.0 + rng.gauss(0.0, disp.cn_delta_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.cn_delta_multiplier = max(0.1, min(10.0, run.cn_delta_multiplier * factor))
        applied.add("cn_delta")

    # ── K Tier-2 — CM_delta (fin pitch control authority) ─────────────
    if disp.cm_delta_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "cm_delta")
        factor = 1.0 + rng.gauss(0.0, disp.cm_delta_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.cm_delta_multiplier = max(0.1, min(10.0, run.cm_delta_multiplier * factor))
        applied.add("cm_delta")

    # ── K Tier-2 — CP shift (longitudinal CP offset, m) ───────────────
    # Additive offset on moment_reference_point (the C++ field is added
    # not multiplied). Per-trial Gaussian sample with [-0.5, 0.5] m
    # envelope (matches the C++ AeroConfig.CP_shift_m field).
    if disp.cp_shift_sigma_m > 0.0:
        rng = _mc_sub_rng(trial_seed, "cp_shift")
        offset = rng.gauss(0.0, disp.cp_shift_sigma_m)
        offset = max(-0.5, min(0.5, offset))
        run.cp_shift_m = max(-0.5, min(0.5, run.cp_shift_m + offset))
        applied.add("cp_shift")

    # ── K Tier-2 — Magnus moment ──────────────────────────────────────
    # Captured-but-inert: the C++ AeroConfig.Magnus_multiplier field
    # exists but Magnus is in jihad::dynamics::SpinStabilizationModel,
    # NOT in AerodynamicsModel. The perturbation reaches the RunRequest
    # but not the SpinStabilizationModel — see
    # MOCK_DEBT::mc-dispersion-magnus-spin-stabilization-wire-pending.
    if disp.magnus_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "magnus")
        factor = 1.0 + rng.gauss(0.0, disp.magnus_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.magnus_multiplier = max(0.1, min(10.0, run.magnus_multiplier * factor))
        applied.add("magnus")

    # ── K Tier-2 — Base drag (motor-off only) ─────────────────────────
    if disp.base_drag_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "base_drag")
        factor = 1.0 + rng.gauss(0.0, disp.base_drag_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.base_drag_multiplier = max(0.1, min(10.0, run.base_drag_multiplier * factor))
        applied.add("base_drag")

    # ── K Tier-2 — Compressibility correction (Mach > 0.8 only) ──────
    if disp.compressibility_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "compressibility")
        factor = 1.0 + rng.gauss(0.0, disp.compressibility_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.compressibility_multiplier = max(
            0.1, min(10.0, run.compressibility_multiplier * factor)
        )
        applied.add("compressibility")

    # ── K Tier-2 — Fin effectiveness (all 4 fins uniformly) ──────────
    if disp.fin_effectiveness_sigma_pct > 0.0:
        rng = _mc_sub_rng(trial_seed, "fin_effectiveness")
        factor = 1.0 + rng.gauss(0.0, disp.fin_effectiveness_sigma_pct / 100.0)
        factor = max(0.5, min(1.5, factor))
        run.fin_effectiveness_multiplier = max(
            0.1, min(10.0, run.fin_effectiveness_multiplier * factor)
        )
        applied.add("fin_effectiveness")

    # ────────────────────────────────────────────────────────────────────
    # J-MC.15-PHASE18 (2026-06-07) — Phase 18 atmospheric Tier-1
    # dispersions. 7 new sigmas covering wind direction + vertical +
    # headwind bias + wind_profile magnitude/direction/shear + launch
    # latitude. All apply via deterministic per-trial Gaussian samples
    # on top of existing RunRequest / WindProfileNode surfaces — no new
    # C++ AtmosphereModel knobs required. Tier-2 (global density offset
    # + per-altitude-band atmosphere dispersions + WMM declination σ)
    # is deferred to MOCK_DEBT::mc-dispersion-atmosphere-phase18-wider-
    # sweep because those need new C++ AtmosphereModel fields.
    # ────────────────────────────────────────────────────────────────────

    # Helper: 2-D rotation of (N, E) by angle theta (radians).
    def _rotate_ne(n: float, e: float, theta_rad: float) -> tuple[float, float]:
        ct = math.cos(theta_rad)
        st = math.sin(theta_rad)
        return (ct * n - st * e, st * n + ct * e)

    # ── O — Wind direction (horizontal rotation of wind_ned) ───────────
    # Always-applies — wind_ned defaults to [0,0,0] when not authored,
    # in which case a rotation of zero stays zero (bit-exact baseline).
    if disp.wind_direction_sigma_deg > 0.0:
        rng = _mc_sub_rng(trial_seed, "wind_direction")
        theta_deg = rng.gauss(0.0, disp.wind_direction_sigma_deg)
        theta_rad = math.radians(theta_deg)
        base = list(run.wind_ned) if run.wind_ned and len(run.wind_ned) >= 3 else [0.0, 0.0, 0.0]
        n_new, e_new = _rotate_ne(base[0], base[1], theta_rad)
        run.wind_ned = [n_new, e_new, base[2]]  # preserve D (vertical) component
        applied.add("wind_direction")

    # ── O — Vertical wind (separate D-component sigma on wind_ned[2]) ──
    # Always-applies (additive — combines independently with wind_sigma_mps
    # which is isotropic 3-axis Gaussian noise).
    if disp.wind_vertical_sigma_mps > 0.0:
        rng = _mc_sub_rng(trial_seed, "wind_vertical")
        d_offset = rng.gauss(0.0, disp.wind_vertical_sigma_mps)
        base = list(run.wind_ned) if run.wind_ned and len(run.wind_ned) >= 3 else [0.0, 0.0, 0.0]
        # Clamp the D component to ±100 m/s (matches wind_sigma_mps envelope).
        run.wind_ned = [base[0], base[1], max(-100.0, min(100.0, base[2] + d_offset))]
        applied.add("wind_vertical")

    # ── O — Headwind bias (constant offset on north component) ─────────
    # Always-applies (additive on wind_ned[0]).
    if disp.headwind_bias_sigma_mps > 0.0:
        rng = _mc_sub_rng(trial_seed, "headwind_bias")
        n_offset = rng.gauss(0.0, disp.headwind_bias_sigma_mps)
        base = list(run.wind_ned) if run.wind_ned and len(run.wind_ned) >= 3 else [0.0, 0.0, 0.0]
        run.wind_ned = [max(-100.0, min(100.0, base[0] + n_offset)), base[1], base[2]]
        applied.add("headwind_bias")

    # ── O — Wind profile magnitude (scale every node N+E by same factor) ─
    # Skipped when no wind_profile is authored (Rule #36 honest skip).
    if disp.wind_profile_magnitude_sigma_pct > 0.0:
        if run.wind_profile and len(run.wind_profile) >= 1:
            rng = _mc_sub_rng(trial_seed, "wind_profile_magnitude")
            factor = 1.0 + rng.gauss(0.0, disp.wind_profile_magnitude_sigma_pct / 100.0)
            # Clamp factor to ±50% then result components to wind_profile envelope [-150, 150].
            factor = max(0.5, min(1.5, factor))
            for node in run.wind_profile:
                node.north_m_s = max(-150.0, min(150.0, node.north_m_s * factor))
                node.east_m_s = max(-150.0, min(150.0, node.east_m_s * factor))
            applied.add("wind_profile_magnitude")
        else:
            skipped.add("wind_profile_magnitude")

    # ── O — Wind profile direction (single random angle applied to every node) ─
    # Skipped when no wind_profile is authored. ONE rotation per trial
    # applied consistently — per-node random would average out.
    if disp.wind_profile_direction_sigma_deg > 0.0:
        if run.wind_profile and len(run.wind_profile) >= 1:
            rng = _mc_sub_rng(trial_seed, "wind_profile_direction")
            theta_deg = rng.gauss(0.0, disp.wind_profile_direction_sigma_deg)
            theta_rad = math.radians(theta_deg)
            for node in run.wind_profile:
                n_new, e_new = _rotate_ne(node.north_m_s, node.east_m_s, theta_rad)
                node.north_m_s = max(-150.0, min(150.0, n_new))
                node.east_m_s = max(-150.0, min(150.0, e_new))
            applied.add("wind_profile_direction")
        else:
            skipped.add("wind_profile_direction")

    # ── O — Wind shear (modulate delta between consecutive nodes) ──────
    # Skipped when < 2 nodes (no delta to perturb). Per-pair INDEPENDENT
    # sample — shear is the local rate-of-change, not a single profile-
    # wide property, so per-pair random matches the physics.
    if disp.wind_shear_sigma_pct > 0.0:
        if run.wind_profile and len(run.wind_profile) >= 2:
            rng = _mc_sub_rng(trial_seed, "wind_shear")
            # Walk pairs (i, i+1); perturb the delta then rebuild node[i+1]
            # from node[i] + perturbed delta. This preserves node[0] as
            # the anchor (operator-authored ground wind stays fixed).
            for i in range(len(run.wind_profile) - 1):
                lo = run.wind_profile[i]
                hi = run.wind_profile[i + 1]
                delta_n = hi.north_m_s - lo.north_m_s
                delta_e = hi.east_m_s - lo.east_m_s
                factor = 1.0 + rng.gauss(0.0, disp.wind_shear_sigma_pct / 100.0)
                factor = max(0.0, min(2.0, factor))  # don't flip the shear direction
                new_n = lo.north_m_s + delta_n * factor
                new_e = lo.east_m_s + delta_e * factor
                hi.north_m_s = max(-150.0, min(150.0, new_n))
                hi.east_m_s = max(-150.0, min(150.0, new_e))
            applied.add("wind_shear")
        else:
            skipped.add("wind_shear")

    # ── O — Launch latitude (gravity model anchor) ─────────────────────
    # Always-applies — when run.launch_latitude_deg is None (legacy bit-
    # exact path), pre-fill the AtmosphereModel's default reference
    # (24.5°) so the σ becomes a meaningful perturbation.
    if disp.launch_latitude_sigma_deg > 0.0:
        rng = _mc_sub_rng(trial_seed, "launch_latitude")
        offset = rng.gauss(0.0, disp.launch_latitude_sigma_deg)
        base = run.launch_latitude_deg if run.launch_latitude_deg is not None else 24.5
        run.launch_latitude_deg = max(-90.0, min(90.0, base + offset))
        applied.add("launch_latitude")

    return applied, skipped


def _mission_envelope_for(preset: Optional[str]) -> Optional[dict]:
    """Read a catalog rocket's derived ``mission_envelope`` block, or ``None``.

    J-MIS.3.1 — mirrors ``rockets.rocket_stability_classification`` (the Rule
    #18 ``stability`` reader): the empirical envelope block (written by
    ``tools/compute_rocket_mission_envelope.py``) is cached in the same
    ``rocket_properties.yaml`` and read via the SAME catalog loader, so the
    run-path mission-reach warning and the wizard reach hint agree
    (Rule #14/#18). Returns ``None`` for a synthetic preset or a rocket whose
    YAML predates the derivation — ``collect_mission_compatibility_warnings``
    treats ``None`` as "skip the check" (permissive, sandbox-safe; Rule #15).
    """
    if not isinstance(preset, str) or not preset:
        return None
    entry = rockets._catalog().get(preset)
    if entry is None:
        return None
    raw = rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
    env = raw.get("mission_envelope") if isinstance(raw, dict) else None
    return env if isinstance(env, dict) else None


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------
def create_app() -> (
    FastAPI
):  # allow-long-function: app factory registers 40+ routers + 3 inline endpoints; splitting to APIRouter is J-R7.32.3
    app = FastAPI(
        title="JIHAD Mission Control",
        description="C++17 6-DOF rocket simulator with Python + Web front-end.",
        version="0.1.0",
    )

    # Compress multi-megabyte trajectory responses on every HTTP consumer.
    # This changes transport bytes only; response models and physical values
    # remain identical (Rule #20/#36).
    # Level 1 is deliberate for interactive multi-megabyte telemetry: level 9
    # saved comparatively little on localhost but consumed the same CPU the
    # simulator needs.  The JSON bytes remain lossless and deterministic.
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    run_cancellations = RunCancellationRegistry(
        lambda: m13_py.sim.RunCancellationToken()
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(RequestValidationError)
    async def _request_validation_error_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        """Return a valid 422 body even when the rejected input is NaN/Inf.

        Pydantic includes the original rejected value in ``exc.errors()``.
        Starlette's strict JSON renderer cannot encode non-finite floats, so
        the default FastAPI handler otherwise turns a correct validation
        failure into an opaque 500.  Keep the standard ``detail`` envelope,
        encode exception contexts, and replace only non-finite numbers.
        """
        errors = _json_nan_safe(jsonable_encoder(exc.errors()))
        return JSONResponse(status_code=422, content={"detail": errors})

    # Mount domain routers.
    app.include_router(auth.router)
    app.include_router(hardware_catalog_v2.router)
    app.include_router(hardware_configurations.router)
    app.include_router(flight_packages.router)
    app.include_router(operational_missions.router)
    app.include_router(audit.router)
    app.include_router(approvals.router)

    app.include_router(gcs.router)
    app.include_router(actuator_library.router)
    from . import sensor_library  # noqa: E402 (J-R7.9.1)

    app.include_router(sensor_library.router)
    app.include_router(template_validator.router)
    app.include_router(nav.router)
    app.include_router(golden.router)
    app.include_router(rocket_compare_pdf.router)
    app.include_router(rockets.router)
    app.include_router(reference_trajectory.router)
    # J-GS.2.3 — Per-rocket gain-table HTTP surface (GAIN_SCHEDULING_PLAN.md Phase 2).
    # Shares the /api/rockets/{id}/... prefix so the catalog surface stays grouped
    # (Rule #23). Lazy import keeps the design dependency (numpy + m13_py bindings)
    # off the startup path — controls_design is imported inside the regenerate
    # handler, not at module load.
    from . import gain_table_endpoints  # noqa: PLC0415

    app.include_router(gain_table_endpoints.router)
    # J-WIZARD-SCOPE.T1 (2026-06-07) — Phase -1 operator transparency UI
    # data source. Reads BOARD_PAYLOAD_INVENTORY.yaml via the Rule #96
    # Phase 1 J-BPI.1.1 registry; Phase -1 Vue components mount this
    # endpoint to label operator-tunable inputs by delivery scope.
    from . import board_payload_inventory  # noqa: PLC0415

    app.include_router(board_payload_inventory.router)
    app.include_router(rocket_product.router)
    app.include_router(datasheet_pdf.router)
    # J-REPORT-DISP Work C — archival flight-report PDF (POST /api/runs/report.pdf).
    app.include_router(flight_report_pdf.router)
    app.include_router(vehicle_envelope.router)
    app.include_router(logs.router)
    app.include_router(batch_runs.router)
    app.include_router(gnc.router)
    app.include_router(algorithms_meta.router)
    # J-R7.21.16 — Launcher registry + auto-derive HTTP surface (G4 closure).
    # Closes MOCK_DEBT::launcher-config-form-deferred: the wizard's
    # LauncherConfigForm fetches the per-archetype `param_schema` from this
    # endpoint (Rule #16 runtime reach) and the auto-derived dimensional
    # defaults from the derive endpoint (Rule #23 — single source of truth,
    # delegates to presets._derive_launcher_config_for_rocket).
    app.include_router(launchers.router)
    app.include_router(algorithm_registry.router)
    app.include_router(selection_validator.router)

    # R3.3.9 + R3.4.8 — Controller / Guidance preview surface for the
    # wizard tuning panes and guidance dashboard widgets.
    from . import controls_preview  # local import (lazy build path)

    app.include_router(controls_preview.router)

    # R3.7.5 — Propulsion composer preview surface for the multi-stage
    # propulsion picker pane (Stage 1.3).
    from . import propulsion_preview  # local import (lazy build path)

    app.include_router(propulsion_preview.router)
    app.include_router(vehicles.router)
    app.include_router(missions.router)
    # Public civilian landmark catalogue.  This router is intentionally
    # independent from mission target mutation; it supplies a provenance-rich
    # reference map and durable data-steward workflow only.
    app.include_router(public_pois.router)
    # J-CAT-SCEN.3 — catalog scenario creation must mount before the
    # generic /api/scenarios/{sid} route so "from-catalog" is not parsed
    # as a scenario id by Starlette's first-match router.
    from . import catalog_scenarios as _catalog_scenarios  # local import (lazy build path)

    app.include_router(_catalog_scenarios.router)
    # J-R7.34.7 — Sandbox Mode scenario library (SANDBOX_MODE_PLAN.md §9 Wave B).
    # @req SR-DSN-SCENARIO-PERSIST-006 — named (vehicle, mission, gnc) triplets.
    from . import scenarios as _scenarios  # local import (lazy build path)

    app.include_router(_scenarios.router)
    app.include_router(verify.router)
    app.include_router(validate.router)
    app.include_router(burn.router)
    app.include_router(calibration_flash.router)

    # R3.1 — UniversalSpec v2 schema + validate endpoints (J-R3.1.4).
    app.include_router(universal_spec.schema_router)
    app.include_router(universal_spec.rockets_validate_router)

    # R3.1 — UniversalSpec v2 templates registry (J-R3.1.5).
    app.include_router(templates_registry.templates_router)

    # R5.12 — Command verifier 5-stage state machine (DAL-A).
    app.include_router(command_verifier.router)

    # R5.13 — MCAP archive recorder + parity comparator + Foxglove bridge.
    app.include_router(mcap_archive.router)
    app.include_router(mcap_parity.router)
    app.include_router(mcap_archive.foxglove_router)

    # R5.13.15 — Foxglove WebSocket Protocol endpoint backed by MDB schemas.
    from . import foxglove_mdb  # local import keeps module load lazy

    app.include_router(foxglove_mdb.router)

    # R5.14 — Mission awareness cockpit (recommendations + impact predictor).
    app.include_router(mission_awareness.router)
    app.include_router(recommendation_dismiss.router)

    # R9.3.3 — Retry endpoint for the design re-tune loop.
    from . import retry_endpoint  # local import (lazy build path)

    app.include_router(retry_endpoint.router)

    # R3.12 — Certification pack generator (DO-178C / MIL-STD-882E / AIAA G-077).
    from . import cert_pack  # local import — module is optional surface

    app.include_router(cert_pack.router)

    # R3.10.6 — Compliance Dashboard surface. Exposes harvested standards-
    # evidence YAMLs under docs/system/standards/ as JSON for the UI.
    from . import compliance  # local import — module is read-only YAML serve

    app.include_router(compliance.router)

    # J-R2.8.5 + J-R2.8.6 — Manufacturing traveler (per-unit audit chain).
    # Consumed by web/src/views/manufacturing/TravelerView.vue (J-R2.8.7)
    # and tools/atp_runner.py (J-R2.8.8). @req SR-MFG-001..006 + SR-MAN-001..004.
    from . import manufacturing_traveler  # local import — module is audit-driven

    app.include_router(manufacturing_traveler.router)

    # R3.15 — Mission Database (MDB) parameter + command catalog (Yamcs-inspired).
    app.include_router(mdb.router)

    # R3.14 — Live Parameter Infrastructure (J-R3.14.2/4/5).
    from . import parameters as _parameters_router

    app.include_router(_parameters_router.router)

    # R4.0 — Playground control-mode endpoint (J-R4.0.6).
    from . import playground  # local import — module is small + audit-driven

    app.include_router(playground.router)

    # J-R4.8.5 — Bridge daemon status + lifecycle. Surfaces
    # `BridgeDaemon::stats()` + `WsRelay::stats()` over HTTP so the
    # GcsCockpitView health indicator (Wi-Fi-router LED model) can
    # poll daemon health without spawning a separate process.
    # @req SR-BRIDGE-STATUS-001 SR-BRIDGE-STATUS-002 SR-BRIDGE-STATUS-003
    from . import bridge as _bridge_router  # local import (module is audit-driven)

    app.include_router(_bridge_router.router)

    # J-R7.5.1 — Stevens.G2/G3/G4 design tool endpoints (orphan → wired).
    # @req SR-DSN-STEV-G234-001
    from . import design_tools

    app.include_router(design_tools.router)

    # J-MIS.LAUNCH-SITE-SCAN — intelligent launch-emplacement selection over an
    # operator-scanned area (authoritative offline SRTM/EGM96 terrain scoring).
    from . import launch_site_scan

    app.include_router(launch_site_scan.router)

    # R5 bench surface (J-R5.0.5/10): list, runs, twin state.
    from .bench.router import router as bench_router  # local import to avoid cycle
    from .bench.router import preflight_router  # R5.11 pre-flight gate

    app.include_router(bench_router)
    app.include_router(preflight_router)

    # J-RAG Phase 3 (2026-06-27) — risk assessment endpoint.
    from .risk_endpoints import router as risk_router
    app.include_router(risk_router)

    # J-HIL Phase 3 (2026-06-27) — rehearsal control endpoints.
    from .rehearsal_endpoints import router as rehearsal_router
    app.include_router(rehearsal_router)

    # -- Health -----------------------------------------------------------
    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            jihad_py_version=m13_py.__version__,
            native_fingerprint=getattr(m13_py, "native_fingerprint", None),
            native_fingerprint_ok=getattr(m13_py, "native_fingerprint_ok", None),
            presets=list_preset_names(),
        )

    # -- Elevation (offline DEM lookup) ----------------------------------
    # J-MIS.ELEVATION-LOCAL — map click + manual lat/lon entry both
    # Resolve a real SRTM/EGM96 ground sample. A missing public tile may be
    # fetched only because this endpoint is an explicit operator map request;
    # lookup never substitutes the former synthetic terrain surface.
    @app.get("/api/elevation")
    def get_elevation(lat: float, lon: float) -> dict:
        try:
            try:
                terrain = _elevation_mod.lookup_elevation(lat, lon)
            except _elevation_mod.ElevationUnavailableError:
                # A map click is an explicit operator request for this tile.
                # Fetch the real NASA SRTM tile once, validate its exact HGT
                # shape/checksum, cache atomically, then remain offline and
                # deterministic on subsequent calls. Synthetic terrain is
                # never substituted when the fetch is unavailable.
                _elevation_mod.cache_srtm_tile(lat, lon, timeout_s=8.0)
                terrain = _elevation_mod.lookup_elevation(lat, lon)
            conversion = _elevation_mod.convert_vertical_datum(
                lat,
                lon,
                terrain.height_m,
                input_datum=_elevation_mod.VerticalDatum.EGM96_MSL,
                output_datum=_elevation_mod.VerticalDatum.WGS84_HAE,
            )
        except _elevation_mod.InvalidCoordinateError as exc:
            raise HTTPException(
                status_code=422,
                detail={"reason": "invalid_elevation_coordinate", "message": str(exc)},
            ) from exc
        except _elevation_mod.ElevationError as exc:
            detail = {
                "reason": "authoritative_elevation_unavailable",
                "message": str(exc),
                "lat": lat,
                "lon": lon,
            }
            if isinstance(exc, _elevation_mod.ElevationUnavailableError):
                detail["tile"] = exc.tile_name
                detail["searched_paths"] = list(exc.searched_paths)
            raise HTTPException(status_code=503, detail=detail) from exc

        return {
            "lat": terrain.lat_deg,
            "lon": terrain.lon_deg,
            # Backward-compatible scalar name; the explicit datum field below
            # prevents consumers from confusing it with WGS84 HAE.
            "alt_m": terrain.height_m,
            "alt_hae_m": conversion.output_height_m,
            "datum": terrain.datum.value,
            "source": terrain.source,
            "source_tile": terrain.source_tile,
            "source_uri": terrain.source_uri,
            "source_sha256": terrain.source_sha256,
            "resolution_arcsec": terrain.resolution_arcsec,
            "resolution_m": terrain.resolution_m,
            "authoritative": terrain.authoritative,
            "geoid_undulation_m": conversion.geoid_undulation_m,
            "geoid_source": conversion.geoid_source,
            "geoid_resolution_arcmin": conversion.geoid_resolution_arcmin,
            "geoid_source_sha256": conversion.geoid_source_sha256,
        }

    # -- Presets ----------------------------------------------------------
    @app.get("/api/presets")
    def presets() -> list[PresetInfo]:
        out: list[PresetInfo] = []
        for p in list_presets():
            out.append(
                PresetInfo(
                    name=p["name"],
                    description=p["description"],
                    mass_dry=p["mass_dry"],
                    mass_propellant=p["mass_propellant"],
                    burn_time_s=p["burn_time_s"],
                )
            )
        return out

    # -- Run a simulation -------------------------------------------------
    def _build_full_simulator_from_request(
        req: RunRequest,
        *,
        rk4_continuous_substeps: int = 1,
        reference_gravity_model: Optional[str] = None,
        reference_stage_separation_compatibility: Optional[
            Dict[str, Any]
        ] = None,
        reference_compatibility_authorized: bool = False,
        catalog_root_override: Optional[Path] = None,
    ):  # noqa: C901
        """Construct a fully-configured C++ Simulator from a RunRequest.

        Rule #31 closure + Rule #15 root-cause fix (2026-05-23) — F12
        WS-path gap. Pre-fix, `/api/runs` and `/ws/telemetry` each
        constructed the simulator their own way: REST went through
        ``build_simulator_with_aero_report`` (full path — aero override,
        stabilization, high-mach, ca_multiplier, spin params, stages
        override, geometry/mass/payload overrides), while WS called the
        legacy ``build_simulator`` (basic — only preset/dt/duration/wind).
        Every wizard field the operator authored on Page 1.7 / 1.8 / Stage 3
        was silently dropped on the live-telemetry path even though the
        Pydantic ``RunRequest`` happily parsed them — the C++ Simulator
        ran with server defaults.

        This helper is now the SSOT for ``RunRequest`` → Simulator. Both
        REST + WS callers MUST go through it. Adding a new ``RunRequest``
        field automatically reaches both transports.

        Returns ``(sim, aero_source, propulsion_source, ground_surface_kind)``. Raises
        ``HTTPException`` directly so callers can re-raise (REST) or
        repackage into a WS ``error`` frame (WS).

        @req SR-AER-OVR-001 SR-AER-HMA-003 SR-AER-SPIN-005 SR-AER-WIND-001
        @req SR-CONS-GLOAD-001 SR-PROP-WIRE-001 SR-DSN-MULTISTAGE-WIRE-002
        @req SR-DSN-GEOMETRY-WIRE-001 SR-DSN-MASS-WIRE-001
        @req SR-DSN-PAYLOAD-WIRE-001 Rule #16 Rule #18 Rule #31
        """
        # Public runs select the ECEF J2 convention directly on RunRequest.
        # Sealed reference generation may still provide an internal override
        # for historical artifacts; both paths converge here before the plant
        # and navigation consumers are built (Rules #23/#108).
        _effective_round_earth_gravity_model = (
            reference_gravity_model
            if reference_gravity_model is not None
            else req.round_earth_gravity_model
        )
        # J-UI-REACH-PH1.1 + J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) +
        # J-SIM-INTEGRATOR-RK45 (2026-06-28).
        # Today rk4 + fixed-euler + rk45 are LIVE
        # in the C++ Simulator (`SimConfig::integrator_kind`); dop853
        # remains STAGED until its dedicated wire session lands
        # (MOCK_DEBT::simulator-integrator-dop853-pending). Any
        # unsupported selection returns HTTP 422 so the operator sees
        # the limitation instead of getting a silent RK4 run
        # masquerading as their pick. Both /api/runs + /ws/telemetry
        # pass through this helper so the gate covers both transports
        # (Rule #15 root cause — single chokepoint).
        _SUPPORTED_INTEGRATORS = (
            "rk4",
            "fixed-euler",
            "rk45",
        )
        if req.integrator not in _SUPPORTED_INTEGRATORS:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "integrator_not_supported",
                    "requested": req.integrator,
                    "supported": list(_SUPPORTED_INTEGRATORS),
                    "message": (
                        f"Integrator {req.integrator!r} is not yet wired "
                        "into the 6-DOF Simulator. 'rk4' "
                        "(system default), 'fixed-euler' "
                        "(debug-only), and 'rk45' (adaptive design preview) "
                        "are honoured today. "
                        "See MOCK_DEBT.yaml::simulator-integrator-"
                        f"{req.integrator}-pending for the implementation "
                        "session that will close this gap."
                    ),
                },
            )

        # F-ENV-1 / J-R-ENV-3 / GEODETIC_TARGET_ECEF §6 (Phase 3) — Earth-rotation
        # apparent accelerations + the operator Earth-model selector.
        #
        # integration_frame='ecef' is the higher-level Stage-2.5 knob that
        # RESOLVES the full round-earth physics: it switches the EOM to the J2
        # gravity model AND enables BOTH Coriolis and centrifugal (the existing,
        # baseline-anchored apparent-force path in equations_of_motion.cpp).
        # Because J2 is a *non-effective* gravity model, centrifugal is safe to
        # add (no double-count) — 'ecef' is precisely the "J2/J2J3J4 gravity
        # selector" the standalone enable_centrifugal_force field was staged
        # behind. RunRequest normalizes None to ECEF; only an explicit
        # 'flat_ned' leaves the legacy flat-NED path untouched
        # (bit-exact, Rule #20).
        _is_ecef = req.integration_frame == "ecef"
        _eff_coriolis = req.enable_coriolis_force or _is_ecef
        _eff_centrifugal = req.enable_centrifugal_force or _is_ecef

        # Coriolis — and the whole 'ecef' path — need an explicit launch latitude
        # so the launch-fixed NED frame is anchored at the pad, never the equator.
        if _eff_coriolis and req.launch_latitude_deg is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "earth_rotation_requires_launch_latitude",
                    "requested": {
                        "integration_frame": req.integration_frame,
                        "enable_coriolis_force": req.enable_coriolis_force,
                        "launch_latitude_deg": req.launch_latitude_deg,
                    },
                    "message": (
                        "Earth-rotation physics (Coriolis, or "
                        "integration_frame='ecef') requires launch_latitude_deg. "
                        "Set the launch site latitude before enabling it so the "
                        "simulator does not assume an equator NED frame."
                    ),
                },
            )
        # Standalone centrifugal WITHOUT the 'ecef' J2 selector stays rejected:
        # Constant/Somigliana are effective-gravity models that already include
        # the centrifugal surface term, so adding it would double-count. The
        # supported round-earth path is integration_frame='ecef' (J2 gravity).
        if req.enable_centrifugal_force and not _is_ecef:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "centrifugal_requires_j2_gravity",
                    "requested": {
                        "enable_centrifugal_force": req.enable_centrifugal_force,
                        "integration_frame": req.integration_frame,
                    },
                    "supported": {
                        "enable_coriolis_force": ("LIVE when launch_latitude_deg is supplied"),
                        "integration_frame='ecef'": (
                            "LIVE — selects J2 gravity + Coriolis + centrifugal "
                            "(requires launch_latitude_deg)"
                        ),
                        "enable_centrifugal_force": (
                            "still rejected standalone on Constant/Somigliana "
                            "gravity, which would double-count it"
                        ),
                    },
                    "message": (
                        "Standalone centrifugal force is not selectable on the "
                        "effective Constant/Somigliana gravity models (it would "
                        "double-count). Select integration_frame='ecef' for the "
                        "round-earth J2/J2J3J4 path that includes centrifugal, "
                        "or use "
                        "Coriolis-only for the live first-order correction."
                    ),
                },
            )

        # Route-aware ground contact is enabled only when the run is both
        # round-earth and explicitly georeferenced. Preflight the launch sample
        # before constructing the native simulator so missing/corrupt installed
        # terrain becomes a structured 503, not an opaque callback failure on
        # ``sim.initialize``. This is lookup-only; no tile download is permitted
        # from the simulation path (Rule #20 deterministic hot path).
        _ground_altitude_hae_provider = _ground_altitude_provider_for_request(req)
        _ground_surface_kind = _ground_surface_kind_for_request(
            req,
            _ground_altitude_hae_provider,
        )
        if _ground_altitude_hae_provider is not None:
            _terrain_launch_lat_deg = float(req.launch_latitude_deg)
            _terrain_launch_lon_deg = float(req.launch_longitude_deg)
            try:
                _ground_altitude_hae_provider(
                    _terrain_launch_lat_deg,
                    _terrain_launch_lon_deg,
                )
            except _elevation_mod.ElevationError as exc:
                detail = {
                    "reason": "route_terrain_unavailable",
                    "message": str(exc),
                    "lat": _terrain_launch_lat_deg,
                    "lon": _terrain_launch_lon_deg,
                    "rule": "Rule #13 — Fail-Loud Discipline",
                }
                if isinstance(exc, _elevation_mod.ElevationUnavailableError):
                    detail["tile"] = exc.tile_name
                    detail["searched_paths"] = list(exc.searched_paths)
                raise HTTPException(status_code=503, detail=detail) from exc

        # J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03) — deadband_mach is now
        # LIVE in the C++ AutothrottleConfig + wired through the factory.
        # The PH3.4 honest-disclosure 422 gate (which fired here for any
        # non-zero deadband) is REMOVED — the field now flows end-to-end
        # to the controller's compute() each tick (hard-deadband short-
        # circuit on |err| <= deadband_mach when deadband_mach > 0).

        # J-AER-OVR — repackage the aero override (Pydantic) into the
        # plain-tuple shape ``build_simulator_with_aero_report`` expects.
        # When ``req.aero_override`` is None (the common case) we leave
        # the override slot null so the simulator falls through to the
        # catalog-CSV / synthetic priority cascade.
        aero_override_tuple = None
        aero_override_filename = None
        if req.aero_override is not None:
            spec = req.aero_override
            aero_override_tuple = (
                list(spec.mach_axis),
                list(spec.alpha_axis_deg),
                [list(row) for row in spec.ca],
                [list(row) for row in spec.cn],
                [list(row) for row in spec.cm],
            )
            aero_override_filename = spec.source_filename
        aero_table_override_map = None
        if req.aero_table_overrides:
            aero_table_override_map = {
                spec.kind: _AeroCsvTextOverride(
                    text=spec.to_csv_text(),
                    filename=spec.source_filename or f"{spec.kind}.csv",
                )
                for spec in req.aero_table_overrides
            }

        # Rule #18 closure — physics-compatibility check policy.
        #
        # J-R7.34.5 (Sandbox Mode) — Pre-J-R7.34, this helper raised an
        # HTTP 422 here whenever (vehicle_family, stabilization_mode)
        # was physically nonsensical. As of J-R7.34.5 the REST caller
        # `/api/runs` collects warnings via
        # `_warnings.collect_physics_warnings` BEFORE invoking this
        # helper and attaches them to `RunResponse.warnings[]` — the
        # run proceeds (`strict_physics_check=False` default) or is
        # rejected as 422 (`strict_physics_check=True` for cert).
        #
        # The WS caller (`/ws/telemetry`) does its own legacy raise
        # before calling this helper (the WebSocket protocol has no
        # warnings channel). So this helper no longer needs an
        # inline guard — both callers handle Rule #18 above.
        #
        # @req SR-AER-SPIN-005 SR-DSN-SANDBOX-WARN-004 Rule #18

        try:
            # The FRG actuator is part of the same atomic causal profile as
            # its gains/filters.  It wins only in fused_reserve mode; the
            # separated path continues to consume the ordinary Stage-3
            # actuator override exactly as before.
            _effective_actuator_override = (
                req.actuator_override.model_dump()
                if req.actuator_override
                else None
            )
            if req.gnc_mode == "fused_reserve":
                _frg_actuator = resolve_fused_reserve_actuator_model(
                    req.preset, req.frg_params)
                if _frg_actuator is not None:
                    _effective_actuator_override = _frg_actuator
            _built = build_simulator_with_aero_report(
                preset_name=req.preset,
                dt=req.dt,
                duration=req.duration,
                history_min_dt=req.history_min_dt,
                stop_on_ground_impact=req.stop_on_ground_impact,
                # Raj v4 reference-authoring semantics.  Ordinary mission
                # runs never set these design-case fields and remain bit-exact.
                stop_on_descending_altitude_shell=bool(
                    req.run_purpose == "gnc_design"
                    and req.design_case is not None
                    and req.design_case.terminal_altitude_shell_hae_m is not None
                ),
                descending_altitude_shell_hae_m=float(
                    req.design_case.terminal_altitude_shell_hae_m
                    if (
                        req.design_case is not None
                        and req.design_case.terminal_altitude_shell_hae_m is not None
                    )
                    else 0.0
                ),
                descending_altitude_shell_min_time_s=float(
                    req.design_case.terminal_altitude_shell_min_time_s
                    if (
                        req.design_case is not None
                        and req.design_case.terminal_altitude_shell_min_time_s is not None
                    )
                    else 100.0
                ),
                # J-AIR.2.1 (G3) — pass the air-drop free-flight intent to the
                # builder. The builder resolves it against real peak thrust and
                # wet mass, so powered high-T/W glide weapons still execute
                # boost while unpowered / low-T/W drops avoid stalling at Armed.
                start_in_free_flight=(
                    req.launch_mode is not None
                    and req.launch_mode.mode == "air"
                    and (
                        (req.mission_type in ("glide", "cruise"))
                        or (req.guidance_backend in ("glide", "cruise"))
                        or any(
                            str(getattr(s, "law_id", "") or "").lower() in ("glide", "cruise")
                            for s in (req.guidance_program or [])
                        )
                    )
                ),
                # J-AIR.GNC.REALIZE.2 — enable the RANGE-aware terminal homing
                # handoff ONLY for a CRUISE air-launch (the descent reaches the
                # target still high, so PN must engage by range, not altitude). A
                # GLIDE keeps the altitude handoff (it dives at the target from
                # altitude — the range handoff would engage PN too early and HURT
                # it, verified on dart/spice/switchblade). 0 ⇒ altitude path.
                terminal_homing_range_m=(
                    _TERMINAL_HOMING_RANGE_M
                    if (
                        req.launch_mode is not None
                        and req.launch_mode.mode == "air"
                        and (
                            req.mission_type == "cruise"
                            or req.guidance_backend == "cruise"
                            or any(
                                str(getattr(s, "law_id", "") or "").lower() == "cruise"
                                for s in (req.guidance_program or [])
                            )
                        )
                    )
                    else 0.0
                ),
                # J-R7.59 — launch-site MSL altitude → atmosphere offset so a
                # ground launch from altitude sees the correct air density.
                launch_altitude_m=req.launch_altitude_m,
                # Datum-separated WGS84 origin for the ECEF transform. The
                # RunRequest validator derives this from MSL + the geoid grid;
                # atmosphere still consumes the MSL field above.
                launch_altitude_hae_m=req.launch_altitude_hae_m,
                # J-R7.59.6 — launch-site latitude → atmosphere ISA surface
                # gravity so the absolute launch latitude reaches the trajectory
                # (Page 2.2 latitude physics-reach finding). None ⇒ legacy 24.5° reference.
                launch_latitude_deg=req.launch_latitude_deg,
                launch_longitude_deg=req.launch_longitude_deg,
                # Scalar constant-HAE compatibility surface. For a complete
                # georeferenced ECEF ground-stop run, the callable below
                # supersedes it with installed SRTM+EGM96 local terrain at
                # every propagation/terminal-root sample. The scalar remains
                # configured for legacy/direct callers and deterministic
                # fallback metadata; it is never labelled local terrain.
                ground_altitude_hae_m=_fallback_ground_shell_hae(req),
                ground_altitude_hae_provider=_ground_altitude_hae_provider,
                # F-ENV-1 / J-R-ENV-3 / GEODETIC_TARGET_ECEF §6 — Earth-rotation
                # apparent accelerations. The EFFECTIVE flags fold in the
                # integration_frame='ecef' resolution computed above (ecef ⇒
                # Coriolis + centrifugal on, J2 gravity selected in the builder
                # via integration_frame). flat_ned / None ⇒ the operator's bare
                # flags only (legacy path, bit-exact).
                enable_coriolis_force=_eff_coriolis,
                enable_centrifugal_force=_eff_centrifugal,
                integration_frame=req.integration_frame,
                round_earth_gravity_model=(
                    _effective_round_earth_gravity_model
                ),
                reference_stage_separation_compatibility=(
                    reference_stage_separation_compatibility
                ),
                _reference_compatibility_authorized=(
                    reference_compatibility_authorized
                ),
                catalog_root_override=catalog_root_override,
                # R7.PAGE27 — Stage 2.6 Environment surface conditions →
                # atmosphere table (hot/cold day ΔT + surface-pressure ratio)
                # so the operator's authored surface air finally reaches the
                # 6-DOF density / speed-of-sound. None ⇒ ISA identity (bit-
                # exact). Page 2.6 deep-inspection F12 closure (Rule #16/#31/#36).
                surface_temperature_c=req.surface_temperature_c,
                surface_pressure_hpa=req.surface_pressure_hpa,
                # R7.PAGE27 follow-up — Stage 2.6 relative humidity → run
                # atmosphere density (humid air lighter). None ⇒ dry ISA.
                humidity_pct=req.humidity_pct,
                # J-ENV-MSIS — Stage 2.6 empirical-atmosphere profile selector.
                # None ⇒ legacy 7-point ISA (bit-exact, Rule #20). A profile id
                # reads the frozen sealed climatology CSV and feeds the SAME
                # AtmosphereModel (D3). The surface conditions above still scale
                # it. The chosen profile's provenance is echoed on the response
                # below (Rule #36/#88).
                atmosphere_profile_id=req.atmosphere_profile_id,
                atmosphere_density_offset_frac=req.atmosphere_density_offset_frac,
                wind_ned=np.asarray(req.wind_ned) if req.wind_ned else None,
                # R3.8.7 — hypersonic / real-gas correction toggle. The
                # field is consumed by ``_synthetic_aero`` which propagates
                # it to ``AerodynamicsConfig.apply_high_mach_correction``.
                # @req SR-AER-HMA-003
                apply_high_mach_correction=req.enable_high_mach_corrections,
                high_mach_cone_half_angle_deg=(req.high_mach_cone_half_angle_deg),
                # R3.8.8 — TPS ablation toggle. Builds an AblationModel
                # from the material preset when on; otherwise the
                # simulator gets a nullptr ablation handle (legacy
                # bit-exact path).
                # @req SR-AER-ABL-003
                enable_ablation=req.enable_ablation,
                ablation_material=req.ablation_material,
                tps_thickness_mm=req.tps_thickness_mm,
                nose_radius_m=req.nose_radius_m,
                # R3.8.9 — Stabilization mode + spin params. Only
                # ``spin`` attaches the SpinStabilizationModel; the
                # other three modes are wizard-side allocator hints.
                # @req SR-AER-SPIN-005
                stabilization_mode=req.stabilization_mode,
                initial_spin_rate_rad_s=req.initial_spin_rate_rad_s,
                spin_body_diameter_m=req.spin_body_diameter_m,
                spin_magnus_coefficient=req.spin_magnus_coefficient,
                spin_rolling_damping_coefficient=req.spin_rolling_damping_coefficient,
                # R3.x — Variable wind profile + g-load envelope. Both
                # default to legacy (None / 0.0) so unaware callers
                # continue to get bit-exact pre-R3.x trajectories.
                # @req SR-AER-WIND-001 SR-CONS-GLOAD-001
                wind_profile=(
                    [n.model_dump() for n in req.wind_profile] if req.wind_profile else None
                ),
                g_load_max=req.g_load_max,
                # Stage 2.7 structural-envelope (max-Q) + geofence evaluation
                # limits. Each 0.0 disables that limit. The cross-track reference heading for
                # the lateral bound is the run's launch heading.
                # @req SR-CONS-ENVELOPE-001
                max_q_pa=req.max_q_pa,
                geofence_max_range_m=req.geofence_max_range_m,
                geofence_max_altitude_m=req.geofence_max_altitude_m,
                geofence_lateral_bound_m=req.geofence_lateral_bound_m,
                geofence_reference_heading_rad=math.radians(req.launch_heading_deg),
                # Output-divergence simulation-failure
                # policy tied to the run's sandbox/strict mode. In sandbox
                # (strict_physics_check=False, the default) a FINITE output
                # divergence (max_q / lateral_g — the symptom of an autopilot
                # limit-cycle blowing up body rates) NO LONGER halts the run:
                # the loop flies to `duration` so the operator watches the
                # full departure unfold in the GNC Live-Lab charts and can
                # tune the controller against a visible failure (R7.34). A
                # non-finite state (NaN/Inf) still fails regardless (cannot
                # integrate past NaN). In strict/cert mode ANY divergence
                # aborts (legacy bit-exact). The red output-divergence warning
                # (`collect_output_divergence_warnings`) fires in BOTH modes,
                # so the failure is never hidden (Rule #13 fail-loud). REST +
                # WS share this helper ⇒ no dispatch drift (Rule #100/#101).
                fail_on_output_divergence=req.strict_physics_check,
                # Page 4.1 integrator selector. RK4 is the system default;
                # RK45/fixed-euler remain operator choices and
                # dop853 is rejected by the gate above.
                integrator=req.integrator,
                rk4_continuous_substeps=rk4_continuous_substeps,
                # J-AER-OVR — wizard CSV upload + CA multiplier. Closes
                # the Page 1.7 vaporware. Both default to None / 1.0 so
                # legacy callers stay bit-exact.
                # @req SR-AER-OVR-001 SR-AER-CAM-001
                aero_override=aero_override_tuple,
                aero_override_filename=aero_override_filename,
                aero_table_overrides=aero_table_override_map,
                user_damping_units=req.aero_damping_units,
                user_reference_diameter_m=req.reference_diameter_m,
                user_reference_area_m2=req.reference_area_m2,
                user_ca_multiplier=req.ca_multiplier,
                user_sideslip_angle_policy=req.sideslip_angle_policy,
                user_ca_angle_policy=req.ca_angle_policy,
                # J-MC.15-PHASE16-K — CN + CM multipliers reach the aero
                # path. Operator authors via Page 1.7 (wizard not yet
                # surfaced — direct API/MC only for Tier 1); MC perturbs
                # via {cn_alpha,cm_q}_sigma_pct. Default 1.0 ⇒ bit-exact
                # pre-J-MC.15-PHASE16-K baseline (Rule #20).
                user_cn_multiplier=req.cn_multiplier,
                user_cm_multiplier=req.cm_multiplier,
                # J-MC.AERO.TIER2.WIRE (2026-06-07) — Phase 16 K Tier-2.
                # The 10 RunRequest multipliers reach _make_aero so the
                # MC dispersion samples (mc.{cy,clp,cnr,cn_delta,cm_delta,
                # cp_shift,magnus,base_drag,compressibility,fin_eff}_sigma)
                # that the trial-builder copies into RunRequest.{...}_
                # multiplier now actually scale the simulator's aero. The
                # founding gap (mc dispersions reach RunRequest but stop
                # there) is closed by this 10-line wire. Magnus_multiplier
                # is bit-exact 1.0 captured-but-inert in the aero compute
                # path — SpinStabilizationModel reads it via
                # J-MC.AERO.TIER2.MAGNUS-WIRE (separate session).
                # Defaults (1.0/0.0) keep every legacy run bit-exact.
                user_cy_multiplier=req.cy_multiplier,
                user_clp_multiplier=req.clp_multiplier,
                user_cnr_multiplier=req.cnr_multiplier,
                user_cn_delta_multiplier=req.cn_delta_multiplier,
                user_cm_delta_multiplier=req.cm_delta_multiplier,
                user_cp_shift_m=req.cp_shift_m,
                user_magnus_multiplier=req.magnus_multiplier,
                user_base_drag_multiplier=req.base_drag_multiplier,
                user_compressibility_multiplier=req.compressibility_multiplier,
                user_fin_effectiveness_multiplier=req.fin_effectiveness_multiplier,
                # J-R3.7.4 — Liquid/hybrid propulsion override. None ⇒
                # legacy solid CSV thrust curve (bit-exact). When set,
                # the server pre-bakes the real LiquidEngine /
                # HybridEngine step loop into a curve.
                # @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
                propulsion_override=req.propulsion_override,
                # J-R7.7.5.22 — Wizard-authored multi-stage override.
                # Closes Rule #16 / F12 for wizard-built rockets: when
                # the operator hits "Add stage" on a blank draft, the
                # store now serialises `vehicle.draft.stages[]` into
                # this list and the server rebuilds `preset.stages`
                # accordingly via `presets._apply_stage_overrides`.
                # None ⇒ catalog stages used verbatim (bit-exact).
                # @req SR-DSN-MULTISTAGE-WIRE-002
                stages_override=(
                    [s.model_dump() for s in req.stages_override] if req.stages_override else None
                ),
                gnc_discrete_commands=(
                    req.gnc_discrete_commands.model_dump(mode="json")
                    if req.gnc_discrete_commands is not None
                    else None
                ),
                stage_mass_semantics=req.stage_mass_semantics,
                # Rule #16 — Wizard frame geometry override (Page 1.2).
                # When set, replaces the catalog preset's L_ref / D_body /
                # S_ref / wall_thickness_m. None ⇒ catalog geometry used
                # (bit-exact legacy). @req SR-DSN-GEOMETRY-WIRE-001
                geometry_override=(
                    req.geometry_override.model_dump() if req.geometry_override else None
                ),
                # WING_LIFTING_SURFACE_MODELING_PLAN.md — Page 1.2 wing → preset
                # → aero grid (Rule #16). None ⇒ catalog wing / wingless.
                wing_override=(req.wing_override.model_dump() if req.wing_override else None),
                # Rule #16 — Wizard mass override (Page 1.6, single-stage).
                # Replaces catalog preset's mass/CG/inertia. None ⇒ catalog
                # mass (bit-exact legacy). @req SR-DSN-MASS-WIRE-001
                mass_override=(req.mass_override.model_dump() if req.mass_override else None),
                # J-ACT-MODEL — Simulation fin-servo model (Stage 3.5 GNC).
                # Replaces the generic hard-coded ActuatorModel dynamics
                # (tau/deflection/rate) with the operator-authored plant.
                # None ⇒ generic default (bit-exact legacy). Distinct from
                # the Stage 6.0 hardware servo pick.
                # @req SR-DSN-ACTUATOR-MODEL-WIRE-001 Rule #16
                actuator_override=(
                    _effective_actuator_override
                ),
                # J-R7.21.21 — Launch-platform archetype (Page 2.3
                # LauncherTypePicker). When the operator picked a non-free
                # launcher, forward its id + config so the simulator
                # constrains the early flight phase (rail/tube/tower/...)
                # instead of going straight to free 6-DOF. Closes the F12
                # runtime-reach gap (MOCK_DEBT launcher-model-missing-port).
                # None / 'free_body' ⇒ no launcher (bit-exact). The launch IC
                # quat (from launch_pitch/heading for ground, or the air/ship
                # IC) seeds the launcher's rail/tube axis via sim.initialize().
                # @req SR-LAUNCH-IFACE-001 Rule #16
                launcher_type=(
                    req.launch_mode.launcher_type if req.launch_mode is not None else None
                ),
                launcher_config=(
                    _launcher_config_from_request(req)
                ),
            )
            # FRG-COMP-002 generalized coupling: selecting firing_frame_j2
            # automatically selects its recovered atmosphere-altitude bridge
            # inside Simulator. This call supplies the matching firing-plane
            # basis only; it does not enable the conversion. Frozen references
            # retain their authored firing azimuth, while ordinary runs use the
            # already-resolved launch heading. WGS-84 never receives the
            # override and keeps the canonical geodetic bridge.
            if _effective_round_earth_gravity_model == "firing_frame_j2":
                _firing_heading_deg = req.launch_heading_deg
                if (
                    isinstance(
                        req, reference_trajectory.ReferenceDesignRunRequest
                    )
                    and req.reference_firing_azimuth_deg is not None
                ):
                    _firing_heading_deg = req.reference_firing_azimuth_deg
                if (
                    _firing_heading_deg is None
                    or not math.isfinite(_firing_heading_deg)
                ):
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "reason": "firing_frame_heading_unavailable",
                            "message": (
                                "firing_frame_j2 requires a finite resolved "
                                "launch/firing heading for its atmosphere "
                                "altitude conversion"
                            ),
                        },
                    )
                _built[0].set_recovered_firing_frame_atmosphere_heading(
                    math.radians(_firing_heading_deg)
                )
            _diagnostic_inertial_heading_rad = (
                reference_trajectory
                ._active_firing_inertial_translation_diagnostic_heading_rad()
            )
            if _diagnostic_inertial_heading_rad is not None:
                if not isinstance(
                    req, reference_trajectory.ReferenceDesignRunRequest
                ):
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "reason": (
                                "firing_inertial_translation_diagnostic_"
                                "requires_reference_design"
                            ),
                            "message": (
                                "The internal firing-inertial translation A/B "
                                "is restricted to the reference-design runner."
                            ),
                        },
                    )
                _built[0]._enable_firing_inertial_translation_diagnostic(
                    _diagnostic_inertial_heading_rad
                )
            # J-FAULT.2.1 (Phase 2, taxonomy B) — attach actuator fault
            # injection (servo_stuck B.1 today) to the freshly-built sim.
            # The Simulator owns the ActuatorModel internally, so the
            # ActuatorFaultManager is wired C++-side from the config via
            # ``set_actuator_fault_config``. ``None`` ⇒ skip the attach so
            # the no-fault path is byte-exact (Rule #20). This is the SSOT
            # for RunRequest → Simulator, so both REST + WS callers inherit
            # the actuator-fault wire automatically (Rule #23).
            _actuator_fault_cfg = build_actuator_fault_config(req.actuator_faults)
            if _actuator_fault_cfg is not None:
                _built[0].set_actuator_fault_config(_actuator_fault_cfg)
            # J-FAULT.2.3 (Phase 2, taxonomy B.5) — apply permanent
            # fin-loss event via the SEPARATE wire (Simulator owns the
            # FinLossModel via set_fin_loss_event; NOT routed through
            # ActuatorFaultConfig because fin_loss is permanent
            # structural physics in flight_essential dynamics). No-op
            # when faults.fin_loss is None (Rule #20 byte-exact).
            apply_fin_loss_to_simulator(_built[0], req.actuator_faults)
            # J-FAULT.3.4 (Phase 3, taxonomy C.6) — apply permanent
            # Pogo oscillation event via the SEPARATE wire (Simulator
            # owns the PogoModel via set_pogo_event; NOT routed
            # through ActuatorFaultConfig OR EngineFaultConfig
            # because Pogo is permanent structural-propulsion
            # feedback physics in flight_essential dynamics, sibling
            # of fin_loss). The Pogo event lives on RunRequest
            # DIRECTLY (not under an ActuatorFaultInjection or
            # EngineFaultInjection holder) because there's no holder
            # framework for engine faults yet — when J-FAULT.3.0
            # lands the EngineFaultInjection holder, this field can
            # migrate behind it. No-op when req.pogo_fault is None
            # (Rule #20 byte-exact).
            apply_pogo_to_simulator(_built[0], req.pogo_fault)
            # J-FAULT.4.1 (Phase 4, taxonomy D.1, 2026-06-07) — apply
            # permanent recontact tracking event via the SEPARATE wire
            # (Simulator owns the SeparatedBodyDynamics via
            # set_recontact_tracking_event; NOT routed through
            # ActuatorFaultConfig OR EngineFaultConfig because
            # recontact tracking is permanent post-separation physics
            # in flight_essential dynamics, sibling of fin_loss + Pogo).
            # The recontact event lives on RunRequest DIRECTLY (not
            # under an ActuatorFaultInjection / EngineFaultInjection /
            # SeparationFaultInjection holder) for the same reason Pogo
            # does — no separation-faults holder framework exists yet;
            # when J-FAULT.5.x lands a SeparationFaultInjection holder,
            # this field can migrate behind it. Rule #41 quantity
            # handoff: the Simulator's set_recontact_tracking_event
            # auto-captures the current upper-stage world state at the
            # schedule time as the separation-time reference. No-op
            # when req.recontact_fault is None (Rule #20 byte-exact).
            apply_recontact_to_simulator(_built[0], req.recontact_fault)
            # J-FAULT.4.2 (Phase 4, taxonomy D.2, 2026-06-07) — apply
            # permanent plume impingement event via the SEPARATE wire
            # (Simulator owns the PlumeImpingementModel via
            # set_plume_impingement_event; NOT routed through
            # ActuatorFaultConfig OR EngineFaultConfig because plume
            # impingement is permanent post-separation physics in
            # flight_essential dynamics, sibling of fin_loss + Pogo +
            # recontact). The plume event lives on RunRequest DIRECTLY
            # (not under a SeparationFaultInjection holder) for the
            # same reason recontact does — no separation-faults holder
            # framework exists yet; when J-FAULT.5.x lands a
            # SeparationFaultInjection holder, this field can migrate
            # behind it. ORDER: this MUST come AFTER
            # apply_recontact_to_simulator so the Simulator's step
            # body has both models wired before the first tick (D.1's
            # separated_body_position_m() is read by D.2's update() on
            # the same tick). Rule #41 quantity handoff: the upper
            # stage's ignition event (t_ignition_s) is the establisher;
            # per-tick flux + pressure are the commanded quantities.
            # No-op when req.plume_impingement_fault is None
            # (Rule #20 byte-exact).
            apply_plume_to_simulator(_built[0], req.plume_impingement_fault)
            # J-FAULT.4.3 (Phase 4 sub-session D.3) — attach the
            # tumble dynamics permanent physics model (PERMANENT
            # post-separation flight_essential, NOT a transient
            # injector). Sibling helper of apply_recontact_to_simulator
            # + apply_plume_to_simulator. Independent of the upper-
            # stage state (the operator authors the initial angular
            # rate directly). No-op when req.tumble_fault is None
            # (Rule #20 byte-exact — TumbleModel never instantiated).
            # Rule #41 quantity handoff: separation event → tumble
            # onset + initial angular rate.
            apply_tumble_to_simulator(_built[0], req.tumble_fault)
            # J-FAULT.5 (Phase 5 — taxonomy D.4-D.7) — separation fault
            # injection. Bundles 4 pathology injectors (asymmetric +
            # bolt_failure + fairing_failure + drop_tank_failure). The
            # Simulator attaches a SeparationFaultManager that hooks
            # `mass_model_->execute_separation` at two points each tick
            # (suppression before + post-event kick after). No-op when
            # req.separation_fault is None OR every sub-field is None
            # (Rule #20 byte-exact baseline preserved).
            apply_separation_to_simulator(_built[0], req.separation_fault)
            # J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding, taxonomy C) —
            # attach engine fault injection (flameout C.1 today; future
            # thrust_anomaly + nozzle_burn_through + combustion_
            # instability) to the freshly-built sim. The Simulator owns
            # the IPropulsionSource + EngineFaultManager internally, so
            # the manager is wired C++-side from the config via
            # ``set_engine_fault_config``. ``None`` ⇒ skip the attach
            # so the no-fault path is byte-exact (Rule #20). SSOT for
            # RunRequest → Simulator, so both REST + WS callers inherit
            # the engine-fault wire automatically (Rule #23).
            _engine_fault_cfg = build_engine_fault_config(req.engine_faults)
            if _engine_fault_cfg is not None:
                _built[0].set_engine_fault_config(_engine_fault_cfg)
            # J-FAULT.9 (Phase 9, 2026-06-07) — attach FCS computer
            # fault injection (H.1 watchdog_timeout + H.2 math_nan +
            # H.3 stack_overflow + H.4 wcet_violation; memory ECC error
            # removed 2026-06-19). Mirror of the engine + actuator
            # + separation attach pattern. ``None`` ⇒ skip the attach
            # so the no-fault path is byte-exact (Rule #20). SSOT for
            # RunRequest → Simulator, so both REST + WS callers inherit
            # the FCS-fault wire automatically (Rule #23).
            _fcs_fault_cfg = build_fcs_fault_config(req.fcs_fault)
            if _fcs_fault_cfg is not None:
                _built[0].set_fcs_fault_config(_fcs_fault_cfg)
            # J-FAULT.7 (Phase 7, 2026-06-07) — attach communications
            # fault injection (F.1 can_bus_drop + F.2 uart_corruption +
            # F.3 telemetry_loss + F.4 gps_spoofing + F.5 gps_jamming).
            # Callsite wiring is wider sweep (MOCK_DEBT::comms-*). The
            # manager step()s every tick but its OBSERVABLE effects
            # remain confined to its query accessors until the wider
            # sweep lands. Bit-exact baseline (Rule #20) when ``None``.
            _comms_fault_cfg = build_comms_fault_config(req.comms_fault)
            if _comms_fault_cfg is not None:
                _built[0].set_comms_fault_config(_comms_fault_cfg)
            # J-FAULT.8 (Phase 8, 2026-06-07) — attach power fault
            # injection (G.1 battery_sag + G.2 bus_undervoltage + G.3
            # power_surge). The PowerFaultManager perturbs an internal
            # bus voltage state observable via ``bus_voltage_V()`` +
            # ``is_brownout()``; the wider-sweep SimInaSource HAL hook
            # feeds this into the FCS brownout monitor (MOCK_DEBT::
            # power-fault-fcs-brownout-wire-pending). Bit-exact
            # baseline (Rule #20) when ``None``.
            _power_fault_cfg = build_power_fault_config(req.power_fault)
            if _power_fault_cfg is not None:
                _built[0].set_power_fault_config(_power_fault_cfg)
            # J-FAULT.10 (Phase 10, 2026-06-07) — attach environment
            # fault injection (I.1 wind_gust + I.2 thermal_layer + I.3
            # emi_interference + I.4 solar_flare). Wind gust is consumed by
            # Simulator::compute_derivative in the aerodynamic relative-wind
            # input and exports a consumer application counter. The remaining
            # environment effects retain their own explicit wiring status.
            # Bit-exact baseline (Rule #20) when ``None``.
            _env_fault_cfg = build_environment_fault_config(req.environment_fault)
            if _env_fault_cfg is not None:
                _built[0].set_environment_fault_config(_env_fault_cfg)
            return (*_built, _ground_surface_kind)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            # Propulsion factory raises ValueError for invalid override
            # geometry (e.g. initial_port_radius >= grain_outer_radius)
            # that survived the Pydantic check. Surface as 422.
            raise HTTPException(status_code=422, detail=str(exc))

    def _execute_run_sim_core(
        req: RunRequest,
        *,
        ideal_guidance_tracking: bool = False,
        include_control_acceptance: bool = True,
        cancellation_token=None,
        include_gnc_trace: bool = True,
        rk4_continuous_substeps: int = 1,
        reference_gravity_model: Optional[str] = None,
        reference_stage_separation_compatibility: Optional[
            Dict[str, Any]
        ] = None,
        reference_compatibility_authorized: bool = False,
        resolved_request: Optional[ResolvedRunRequest] = None,
    ) -> (
        RunResponse
    ):  # allow-long-function: single-endpoint implementation, inherently monolithic (J-R7.32.2)
        _perf_started_at = time.perf_counter()

        def _raise_if_cancelled(phase: str) -> None:
            if (
                cancellation_token is not None
                and cancellation_token.cancellation_requested
            ):
                raise _RunCancelled(f"simulation cancelled before {phase}")

        _raise_if_cancelled("request preparation")
        _resolved_request = resolved_request or resolve_run_request(req)
        req = _resolved_request.request
        _effective_round_earth_gravity_model = (
            reference_gravity_model
            if reference_gravity_model is not None
            else req.round_earth_gravity_model
        )
        # Fault options without a real run consumer must fail at the run
        # boundary.  Keeping them accepted produced a plausible report while
        # the trajectory stayed baseline-identical (Rule #13/#99).  These
        # channels remain schema-readable for persisted-draft compatibility,
        # but cannot be executed until their named hardware/estimator target
        # exists.
        _unavailable_faults: list[tuple[str, str]] = []
        _sensor_faults = getattr(getattr(req, "sensors", None), "faults", None)
        if _sensor_faults is not None and _sensor_faults.pitot_blocked is not None:
            _unavailable_faults.append((
                "sensors.faults.pitot_blocked",
                "no PitotModel/airspeed measurement is connected to the live navigation backend",
            ))
        if req.actuator_faults is not None and req.actuator_faults.tvc_stuck is not None:
            _unavailable_faults.append((
                "actuator_faults.tvc_stuck",
                "the simulator has no attached TVC actuator model for this run",
            ))
        if req.comms_fault is not None and req.comms_fault.uart_corruption is not None:
            _unavailable_faults.append((
                "comms_fault.uart_corruption",
                "uart_id is not bound to a concrete frame producer/consumer route",
            ))
        if req.comms_fault is not None and req.comms_fault.gps_spoofing is not None:
            _unavailable_faults.append((
                "comms_fault.gps_spoofing",
                "the communications spoof state is not bound to the GPS measurement consumed by navigation",
            ))
        if req.comms_fault is not None and req.comms_fault.gps_jamming is not None:
            _unavailable_faults.append((
                "comms_fault.gps_jamming",
                "the communications jam state is not bound to the GPS publication gate consumed by navigation",
            ))
        if req.plume_impingement_fault is not None and req.recontact_fault is None:
            _unavailable_faults.append((
                "plume_impingement_fault",
                "plume geometry requires recontact_fault to provide the separated-body state",
            ))
        if _unavailable_faults:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "fault configuration has no executable runtime consumer",
                    "faults": [
                        {"path": path, "reason": reason}
                        for path, reason in _unavailable_faults
                    ],
                    "rule": "Rule #13 / Rule #99 — reject accepted-but-dead fault data",
                },
            )
        # The signed vehicle, its manifest, catalog snapshot, immutable physical
        # projection, duration policy, and effective request hash have already
        # been resolved atomically above. No later code may rewrite ``req``.
        _run_ground_surface_kind = _ground_surface_kind_for_request(
            req,
            _ground_altitude_provider_for_request(req),
        )
        # J-R7.34.5 — Sandbox Mode: collect Rule #18 + Rule #32 advisories
        # BEFORE simulator construction. The collectors are non-blocking
        # by default (`strict_physics_check=False` → warnings ship in
        # `response.warnings[]`, run proceeds). When the cert pipeline
        # opts into `strict_physics_check=True`, `maybe_raise_on_strict`
        # escalates `severity='error'` advisories to HTTP 422 here —
        # warn/info still flow through to the response.
        #
        # The pre-J-R7.34 inline `validate_stabilization_for_family` +
        # `raise HTTPException(422)` block lived inside
        # `_build_full_simulator_from_request`; it has been lifted out
        # so REST + WS callers own their own policy. The WS handler
        # below preserves the legacy raise (the WebSocket protocol
        # carries no warnings channel).
        #
        # @req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #18 Rule #32
        from ._warnings import (
            collect_acceleration_margin_warnings,
            collect_atmosphere_profile_mismatch_warnings,
            collect_autothrottle_applicability_warnings,
            collect_capabilities_compatibility_warnings,
            collect_controller_compatibility_warnings,
            collect_cruise_altitude_applicability_warnings,
            collect_envelope_warnings,
            collect_guidance_actuator_compatibility_warnings,
            collect_allocator_realization_warnings,
            collect_guidance_no_authority_warnings,
            collect_guidance_parameter_scope_runtime_warnings,
            collect_guidance_parameter_scope_warnings,
            collect_guidance_target_warnings,
            collect_guidance_time_constant_warnings,
            collect_guidance_limiting_warnings,
            collect_control_saturation_warnings,
            collect_ekf_tuning_warnings,
            collect_multiplier_inert_warnings,
            collect_integration_step_warnings,
            collect_air_launch_attitude_override_warnings,
            collect_launcher_compatibility_warnings,
            collect_launcher_guidance_warnings,
            collect_launch_site_terrain_warnings,
            collect_mass_override_multistage_warnings,
            collect_misapplied_guidance_warnings,
            collect_mission_class_warnings,
            collect_mission_compatibility_warnings,
            collect_mission_regime_warnings,
            collect_navigation_compatibility_warnings,
            collect_physics_warnings,
            collect_gain_schedule_runtime_warnings,
            # J-CATALOG-WIRE.5 (Phase 5) — catalog YAML divergence collectors
            collect_recommended_gnc_divergence_warnings,
            collect_recommended_mission_divergence_warnings,
            collect_seeker_acquisition_reach_warnings,
            collect_unpowered_glide_launch_warnings,
            collect_seeker_los_filter_warnings,
            collect_seeker_los_sample_rate_warnings,
            collect_seeker_los_warnings,
            collect_target_maneuver_estimator_warnings,
            collect_target_maneuver_truth_warnings,
            collect_separation_mode_runtime_warnings,
            collect_stabilization_physics_gap_warnings,
            collect_stage_fin_count_warnings,
            collect_stage_role_warnings,
            collect_target_maneuver_fidelity_warnings,
            maybe_raise_on_strict,
            raise_if_launch_below_terrain,
        )
        warnings = list(
            collect_physics_warnings(
                family=req.vehicle_family,
                stabilization_mode=req.stabilization_mode,
            )
        )
        # J-R7.63 — Rule #18 launcher ↔ family compatibility. `error`
        # severity → ships in sandbox, 422 under strict. Derived from the
        # family taxonomy SSOT. Page 2.3 now uses the previous launch mode for
        # hard card enablement and shows this catalog rule as a recommendation.
        # Rule #18 (J-R7.RULE18-STAB-B3) — controller ↔ airframe stability class.
        # The run-path enforcement that completes the wizard grey-out (B2): a
        # controller too weak for the rocket's DERIVED stability class warns in
        # sandbox + 422s under strict. The class comes from the SAME catalog
        # source the wizard reads, so both agree (Rule #14/#18).
        from .rockets import rocket_stability_classification as _rocket_stab_class

        warnings.extend(
            collect_controller_compatibility_warnings(
                control_backend=req.control_backend,
                classification=_rocket_stab_class(req.preset),
            )
        )
        # Rule #18 (guidance ↔ actuator) — Bang-Bang RCS guidance commands
        # discrete thruster pulses an rcs/blended allocator must provide; warn
        # (422 under strict) when the selected allocator can't realize them.
        warnings.extend(
            collect_guidance_actuator_compatibility_warnings(
                allocation_backend=req.allocation_backend,
                guidance_backend=req.guidance_backend,
                guidance_program=req.guidance_program,
            )
        )
        _guidance_ids_for_realization = (
            [segment.law_id for segment in req.guidance_program]
            if req.guidance_program
            else ([req.guidance_backend] if req.guidance_backend else [])
        )
        _direct_fin_bypass = bool(
            (
                req.control_params is not None
                and req.control_params.alt_hold_direct_fin_output is True
            )
            or (
                req.guidance_params is not None
                and req.guidance_params.boost_alt_hold_direct_fin_output is True
            )
        )
        _active_steering_command = not _direct_fin_bypass and (
            req.control_backend not in {None, "passthrough"}
            or (
                req.target_pose is not None
                and any(
                    law not in {"passthrough", "lambert"}
                    for law in _guidance_ids_for_realization
                )
            )
        )
        warnings.extend(
            collect_allocator_realization_warnings(
                allocation_backend=req.allocation_backend,
                rcs_model_attached=req.rcs_override is not None,
                active_steering_command=_active_steering_command,
            )
        )
        effective_propulsion_kind = (
            req.propulsion_override.kind
            if req.propulsion_override is not None
            else catalog_propulsion_kind(req.preset)
        )
        # J-ATH — Rule #18 (autothrottle ↔ propulsion). Speed-hold only works on
        # an air-breathing engine; enabling it on a rocket warns (sandbox) /
        # 422s (strict) — the C++ runner already gates it off, this surfaces it.
        warnings.extend(
            collect_autothrottle_applicability_warnings(
                autothrottle_enabled=bool(
                    req.autothrottle is not None and req.autothrottle.enabled
                ),
                propulsion_override_kind=(
                    effective_propulsion_kind
                ),
            )
        )
        # J-STAGE3-CONSISTENCY.G9 — Rule #18 (cruise altitude-hold ↔ propulsion).
        # The mirror of the autothrottle gate above: altitude-hold needs SUSTAINED
        # thrust to balance drag at level cruise, which only an air-breathing
        # engine provides. The C++ `CruiseGuidance` law degrades to the captured-
        # handoff altitude on rocket propulsion (silent no-op pre-G9); this
        # surfaces it. Reads BOTH knobs (cruise_altitude_m + sea_skim_altitude_m
        # — sea_skim is a low cruise altitude, same physics) and emits 1 warning
        # if either is set on a non-air-breathing engine.
        warnings.extend(
            collect_cruise_altitude_applicability_warnings(
                cruise_altitude_m=(
                    req.guidance_params.cruise_altitude_m
                    if req.guidance_params is not None
                    else None
                ),
                sea_skim_altitude_m=(
                    req.guidance_params.sea_skim_altitude_m
                    if req.guidance_params is not None
                    else None
                ),
                propulsion_override_kind=(
                    effective_propulsion_kind
                ),
            )
        )
        warnings.extend(
            collect_launcher_compatibility_warnings(
                family=req.vehicle_family,
                launcher_type=(
                    req.launch_mode.launcher_type if req.launch_mode is not None else None
                ),
            )
        )
        # J-AIR-LAUNCH-ATTITUDE-PROVENANCE (Rule #74 + Rule #36) — air launch
        # supersedes the ground launch elevation. `_initial_state_from_request`
        # builds the release quaternion from the carrier geometry when
        # `mode=="air"`, silently dropping `launch_pitch_deg`. Surface that
        # supersession as a non-blocking `info` advisory when the operator
        # authored a non-default elevation, so the Page 2.3 elevation they set
        # does not vanish without a trace. (Heading is resolved None⇒azimuth at
        # parse time by `_aim_launch_heading_at_target`, so an authored heading
        # is indistinguishable here — deliberately out of scope, Rule #38.)
        warnings.extend(
            collect_air_launch_attitude_override_warnings(
                launch_mode=(
                    req.launch_mode.mode if req.launch_mode is not None else None
                ),
                launch_pitch_deg=req.launch_pitch_deg,
            )
        )
        # J-LGB (Launcher→GNC Bridge, Rule #18 + Rule #41) — launcher archetype
        # ↔ boost guidance. A free vertical-launch pitch program (pitch-program /
        # gravity-turn) fights a non-vertical-release archetype (aircraft pylon/
        # rail, soft-eject tube) — the launcher already sets the initial attitude
        # (Rule #41 quantity handoff). Warns in sandbox, 422 under strict. Mirror
        # of the wizard's `useAlgorithmRegistry.launcherIncompatibilityReason`.
        warnings.extend(
            collect_launcher_guidance_warnings(
                launcher_type=(
                    req.launch_mode.launcher_type if req.launch_mode is not None else None
                ),
                guidance_backend=req.guidance_backend,
                guidance_program=req.guidance_program,
            )
        )
        # J-APE (Per-Phase Law Applicability Enforcement, Rule #18 + Rule #13) —
        # a guidance program segment whose law is misapplied to its KNOWN entry
        # phase (e.g. optimal-pn in boost) warns in sandbox + 422s under strict,
        # unless the operator ticked force_phase_override on that segment. Only
        # segments with a deterministically-known entry phase (first segment, or
        # preceded by a flight_phase_reached guard) are asserted (Rule #36 — no
        # fabricated certainty for runtime-dependent guard transitions).
        #
        # SSOT for THIS advisory = ``gnc_factories.LAW_APPLICABLE_PHASES`` (the
        # design-phase {boost,midcourse,terminal} regime each law was built for,
        # per Zarchan/Bryson — see collect_misapplied_guidance_warnings docstring).
        # This is DISTINCT from ``gnc_config.GUIDANCE_PHASE_COMPAT`` (the persist
        # validator's wizard-bucket {boost,coast,terminal} placement rule) — two
        # intentional layers, NOT a fork (F-BE-3, J-GNC-STRUCT.1 2026-06-29):
        #   * GUIDANCE_PHASE_COMPAT — hard Pydantic reject: where MAY a typed
        #     GuidanceBackend be placed in a per_phase/program bucket.
        #   * LAW_APPLICABLE_PHASES — soft run-wire advisory: where was the law
        #     DESIGNED to run (warns, never blocks unless strict).
        #   * bridge: _warnings._FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE maps the
        #     detailed FlightPhase category → the law-phase vocabulary.
        # Both registries are pinned to the canonical GuidanceBackend Literal by
        # test_guidance_phase_registries_parity (Rule #23 — drift trips CI).
        warnings.extend(
            collect_misapplied_guidance_warnings(
                guidance_program=req.guidance_program,
            )
        )
        warnings.extend(
            collect_guidance_no_authority_warnings(
                guidance_program=req.guidance_program,
                guidance_backend=req.guidance_backend,
                guidance_params=req.guidance_params,
            )
        )
        warnings.extend(
            collect_guidance_parameter_scope_warnings(
                guidance_program=req.guidance_program,
                guidance_backend=req.guidance_backend,
                guidance_params=req.guidance_params,
            )
        )
        from . import _warnings as _warnings_runtime
        # J-MIS.3.1 — Rule #18 (extended) mission target ↔ vehicle reach. A
        # target beyond the rocket's DERIVED reachable envelope, or a ground
        # launch of an air-launch-only airframe, warns in sandbox + 422s under
        # strict_physics_check (mirrors the controller / actuator collectors).
        # The envelope is the empirical `mission_envelope` block read from the
        # SAME catalog the stability classification uses, so the wizard reach
        # hint and this warning agree (Rule #14/#18). Defensive: a synthetic
        # preset or a no-target run skips the check (Rule #15, legacy-safe).
        warnings.extend(
            _warnings_runtime.collect_mission_compatibility_warnings(
                mission_envelope=_mission_envelope_for(req.preset),
                target_position_ned=(
                    list(req.target_pose.position_ned) if req.target_pose is not None else None
                ),
                launch_mode=(req.launch_mode.mode if req.launch_mode is not None else None),
                rocket_id=req.preset if isinstance(req.preset, str) else None,
            )
        )
        # J-CATALOG-WIRE.5.RECOMMENDED-GNC (Phase 5) — `recommended_gnc`
        # divergence warn. When the operator's chosen control / navigation /
        # allocation triple diverges from the catalog's derived
        # `recommended_gnc` block, emit ONE `warn` per axis enumerating
        # what the recommendation was + what the operator chose + the
        # catalog provenance (`derived_at` + `derived_by`). Severity
        # `warn` ONLY — never 422 even under strict_physics_check
        # (R7.34 sandbox: divergence is the wizard's whole point). The
        # `_load_recommended_gnc_for_rocket` loader degrades silently
        # to no-warning when the rocket is unknown OR the catalog has
        # no `recommended_gnc` block (Rule #13 / Rule #38).
        warnings.extend(
            collect_recommended_gnc_divergence_warnings(
                rocket_id=req.preset if isinstance(req.preset, str) else None,
                operator_control=req.control_backend,
                operator_navigation=req.navigation_backend,
                operator_allocation=req.allocation_backend,
            )
        )
        # Rule #46 + Rule #36 — disclose whether the catalog gain schedule
        # sidecar is active in this runtime request. The C++ installer can
        # change controller performance; stdout/stderr is not an operator
        # surface, so the provenance must ride the normal warnings[] channel.
        warnings.extend(
            collect_gain_schedule_runtime_warnings(
                rocket_id=req.preset if isinstance(req.preset, str) else None,
                control_backend=req.control_backend,
                gain_schedule_enabled=req.gain_schedule_enabled,
            )
        )
        # J-ATM-UNIFY.4.5 — the scheduled controller's gains were designed
        # against ONE atmosphere (stamped in gain_table.json by 4.4); warn
        # (sandbox) / 422 (strict) when the run flies a different profile so the
        # mistuned-authority gap is visible + gated (Rule #108). Reads
        # req.atmosphere_profile_id (the physics atmosphere the airframe flies).
        #
        # J-ATM-INFLUENCE (2026-08-01, Rule #99) — `control_backend` +
        # `gain_schedule_enabled` are forwarded so the collector can tell
        # whether the schedule REACHES the controller on this run. Without them
        # the gate fired on mere file presence and 422'd runs whose table the
        # sibling collector above had just reported as `not-applied` (info).
        warnings.extend(
            collect_atmosphere_profile_mismatch_warnings(
                rocket_id=req.preset if isinstance(req.preset, str) else None,
                flight_profile_id=req.atmosphere_profile_id,
                control_backend=req.control_backend,
                gain_schedule_enabled=req.gain_schedule_enabled,
            )
        )
        # J-CATALOG-WIRE.5.RECOMMENDED-MISSION (Phase 5) — mission
        # archetype + regime divergence warn. Same pattern as the
        # recommended_gnc collector above; the catalog's
        # `recommended_mission` block (derived by
        # `tools/mission_design_campaign.py`) carries the verified
        # archetype + regime — sandbox divergence is legitimate but
        # surfaces in the certification trace.
        #
        # NOTE: `RunRequest.mission_type` is the regime axis (ballistic
        # / glide / cruise / intercept / data-collection). The archetype
        # axis (M-A / M-B / etc.) is NOT exposed on RunRequest today
        # (it's an internal classification used by the mission design
        # campaign tool). We pass `archetype=None` so the collector
        # silently skips the archetype comparison (correct behaviour
        # per Rule #38 — no fabricated divergence on an axis the
        # operator can't even set).
        warnings.extend(
            collect_recommended_mission_divergence_warnings(
                rocket_id=req.preset if isinstance(req.preset, str) else None,
                operator_archetype=None,
                operator_regime=(
                    # `mission_type` reaches the handler as its enum *value* (a
                    # plain str — the model stores enum values, mirrored by the
                    # `req.mission_type == "cruise"` comparison above), so calling
                    # `.value` raised AttributeError → HTTP 500 on every run that
                    # set a mission_type. Use getattr so both a coerced enum and a
                    # raw str resolve to the regime string. (Rule #13 fail-loud.)
                    getattr(req.mission_type, "value", req.mission_type)
                    if req.mission_type is not None
                    else None
                ),
            )
        )
        # J-CATALOG-WIRE.5.CAPABILITIES (Phase 5) — `capabilities` allow-list
        # advisory. The catalog's `capabilities` block (24/38 rockets) declares
        # the per-axis algorithm allow-set the rocket was DESIGNED for. When
        # the operator picks an algorithm outside this allow-list, emit ONE
        # `warn` per diverging axis. Distinct from Rule #18 (which is the
        # physics-derived HARD safety rail on `stability.classification`) +
        # `recommended_gnc` divergence (which surfaces the SINGLE curated
        # triple). This collector surfaces the BROADER per-axis envelope.
        # Sandbox-warn only — never escalates to 422 even under strict
        # (R7.34 — flying outside design envelope is the wizard's whole
        # point; the warning surfaces it for certification review).
        # Defensive: a rocket without `capabilities` ships `[]` silently
        # (the loader returns None → collector returns []).
        warnings.extend(
            collect_capabilities_compatibility_warnings(
                rocket_id=req.preset if isinstance(req.preset, str) else None,
                operator_guidance=req.guidance_backend,
                operator_control=req.control_backend,
                operator_navigation=req.navigation_backend,
                operator_allocation=req.allocation_backend,
            )
        )
        # J-AIR.1.1 (G2) — an unpowered glide weapon (preset.is_unpowered_glide,
        # derived in presets._build_preset_from_entry) cannot ground-launch.
        # Keys on the preset's intrinsic flag (not the envelope), so it fires
        # with or without a target. Safe preset lookup: a synthetic / unknown
        # preset id skips the check (Rule #15 — permissive, legacy-safe).
        from .presets import get_preset as _get_preset

        _is_unpowered_glide = False
        if isinstance(req.preset, str) and req.preset:
            try:
                _is_unpowered_glide = bool(_get_preset(req.preset).is_unpowered_glide)
            except KeyError:
                _is_unpowered_glide = False
        warnings.extend(
            collect_unpowered_glide_launch_warnings(
                is_unpowered_glide=_is_unpowered_glide,
                launch_mode=(req.launch_mode.mode if req.launch_mode is not None else None),
                rocket_id=req.preset if isinstance(req.preset, str) else None,
            )
        )
        warnings.extend(collect_envelope_warnings(payload=req.model_dump()))
        # J-R7.70 + J-R7.72 — Zarchan Ch.5 §Numerical Considerations: the
        # integration step must resolve the FASTEST loop time constant
        # (dt ≤ τ/2 for RK4), not just the static [1e-6, 0.1] envelope. Fastest
        # mode = min(τ_servo, τ_LOS-filter): the fin-servo lag AND the
        # guidance/seeker LOS-rate fading-memory filter (τ = 1/(2π·f_c)) — both
        # exact-known from config. The binding mode is whichever is faster (a
        # high LOS-filter cutoff tightens the bound below τ_servo). `error`
        # severity → ships in sandbox, 422 under strict_physics_check.
        # @req SR-DSN-SANDBOX-WARN-004 Rule #20 Zarchan Ch.5
        # Zarchan Ch.6 — the PN/APN run pipeline applies a realistic LOS-rate
        # filter lag by default (gnc_factories.resolve_los_rate_filter_cutoff_hz),
        # so the integration-step bound must consider the EFFECTIVE cutoff flown,
        # not the raw (often-None) request field (Rule #13 — no silent divergence
        # between what is flown and what is reported). The default 5 Hz is slower
        # than the fin servo, so at the canonical dt it never becomes the binding
        # mode; an explicit high cutoff still tightens the bound here.
        from .gnc_factories import resolve_los_rate_filter_cutoff_hz as _resolve_pn_cutoff

        _effective_pn_cutoff = (
            _resolve_pn_cutoff(req.guidance_params)
            if (req.guidance_backend or "").lower() in ("pn", "apn")
            else None
        )
        _los_cutoffs = [
            c
            for c in (
                _effective_pn_cutoff,
                (
                    req.seeker_los_noise.filter_cutoff_hz
                    if req.seeker_los_noise is not None
                    else None
                ),
            )
            if c is not None and c > 0.0
        ]
        warnings.extend(
            collect_integration_step_warnings(
                dt_s=req.dt,
                tau_servo_s=(
                    req.actuator_override.tau_servo_s
                    if (
                        req.actuator_override is not None
                        and req.actuator_override.kind != "ideal"
                    )
                    else None
                ),
                # Fastest LOS filter = largest cutoff Hz = smallest τ.
                los_rate_filter_cutoff_hz=(max(_los_cutoffs) if _los_cutoffs else None),
            )
        )
        # J-R7.31.23 — Rule #16 secondary closure: silent single-stage
        # downgrade detection. Fires when the wizard declared
        # `mission_class in {two-stage, multi-stage}` but
        # `stages_override` is null/undermatched (operator skipped
        # Page 1.3 propulsion authoring on the additional stages).
        # The Stage 4 banner surfaces this so the operator can self-
        # diagnose instead of misattributing single-stage trajectory
        # numbers to "multi-stage adds nothing".
        # @req SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
        warnings.extend(
            collect_mission_class_warnings(
                mission_class=req.vehicle_mission_class,
                stages_override=req.stages_override,
            )
        )
        # F-STAGE-1 / J-R-MASS-1 (2026-06-02) — Rule #16 + Rule #41 closure:
        # rocket-level `mass_override` ↔ multi-stage `stages_override` precedence
        # policy. Pre-J-R-MASS-1 the run silently applied `mass_override` to
        # `stages[0]` while leaving `stages[1..N]` untouched (partial application
        # destroyed the operator's authored stage 0 mass). Now per-stage wins
        # (single source of truth for multi-stage); rocket-level mass_override
        # is IGNORED with this warning. The wizard already gates the wire on
        # `stages.length < 2` (`useSimStore.ts:1801-1815`), so this fires only
        # for direct API callers / regression tests / legacy scripts.
        # @req SR-DSN-MASS-WIRE-001 SR-DSN-MULTISTAGE-WIRE-002 Rule #13 + Rule #16 + Rule #41
        warnings.extend(
            collect_mass_override_multistage_warnings(
                mass_override=req.mass_override,
                preset_id=req.preset if isinstance(req.preset, str) else None,
                stages_override=req.stages_override,
            )
        )
        # J-R7.31.25 — Rule #16 G2 closure: per-stage role coherence +
        # payload_bus physics-not-implemented warnings. Surfaces the
        # cases where the operator's declared role contradicts the
        # underlying physics (role=coast with propellant > 0) or
        # declares a role whose physics regime is not yet implemented
        # (role=payload_bus needs the RCS-only regime tracked as
        # MOCK_DEBT::pbv-post-boost-vehicle).
        # @req SR-DSN-SANDBOX-WARN-004 SR-DSN-MULTISTAGE-ROLE-001 Rule #16 G2
        stages_override_dump = (
            [s.model_dump() if hasattr(s, "model_dump") else dict(s) for s in req.stages_override]
            if req.stages_override is not None
            else None
        )
        warnings.extend(
            collect_stage_role_warnings(
                stages_override=stages_override_dump,
            )
        )
        # J-R7.31.27 — Rule #16 G4 closure: per-stage fin_count honesty.
        # The wizard's Page 1.3 dropdown offers 3/4/6/8 fins but the
        # Simulator is hard-coded on a 4-fin command vector + the
        # ActuatorModel throws on cmd.size() mismatch + n_fins in the
        # aero is a SCALING parameter (fin_scale = n_fins/4). The
        # warning surfaces the gap: fin_count != 4 honours the aero
        # scaling but the mixing matrix + actuator stay at 4-fin
        # behaviour. Per-stage actuator swap would crash (3-element
        # actuator + 4-element cmd → exception every tick) so the
        # honest closure is a warning, not a wiring extension.
        # @req SR-DSN-SANDBOX-WARN-004 SR-DSN-MULTISTAGE-AERO-001 Rule #16 G4
        warnings.extend(
            collect_stage_fin_count_warnings(
                stages_override=stages_override_dump,
            )
        )
        # J-R-STAGE-2 (2026-06-02) — F-STAGE-2 silent-fallback closure for
        # SeparationMode {Hot, MIRV}. The wizard's Page 1.3 Advanced staging
        # `separation_mode` dropdown accepts five values (cold/hot/fairing/
        # mirv/parallel) but the C++ mass-properties path silently aliases
        # Hot + MIRV to Cold semantics — the Python sum-of-curves merge
        # (J-R7.11.7) and the PayloadTrajectory spawn (J-R7.11.9-S1) cover
        # the runtime physics PARTIALLY but not the native overlap branch
        # or the per-payload guidance. Surfaces the partial-runtime status
        # so an operator who picks Hot or MIRV sees the gap in Stage 4
        # instead of silently misreading a Cold-aliased trajectory as a
        # true hot-staging / MIRV deployment. Parallel is NOT in the warning
        # set — J-R7.11.10b (2026-06-02) closed the native C++ branch +
        # the strap-on-mass-cursor-followup MOCK_DEBT entry; emitting a
        # warning for Parallel would fabricate a non-existent gap (Rule #36).
        # @req SR-DSN-SANDBOX-WARN-004 SR-DSN-MULTISTAGE-SEPARATION-001
        #      Rule #13 Rule #16 Rule #34 Rule #38
        warnings.extend(
            collect_separation_mode_runtime_warnings(
                stages_override=stages_override_dump,
            )
        )
        # J-R7.31.35 — Rule #16 + Rule #34 Gap F closure: TVC / RCS
        # stabilization modes are wizard-side hints with no extra physics
        # attached today. The info-severity warning surfaces the gap to
        # the operator in Stage 4 so they know the trajectory ran with
        # fin-aerodynamic control authority only.
        # @req SR-AER-SPIN-005 SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
        warnings.extend(
            collect_stabilization_physics_gap_warnings(
                stabilization_mode=req.stabilization_mode,
            )
        )
        # J-R7.37.3 — Rule #13 fail-loud + Rule #16: a target-seeking
        # guidance backend (PN / APN / optimal-PN / ...) with no target_pose
        # idles in MissionMode::Standby and the vehicle flies ballistically.
        # Surface that as a `warn` so the operator sees "guidance idle" in
        # Stage 4 instead of silently misreading a ballistic trajectory as a
        # guided intercept. The closed-loop runner is wired to the target
        # below (build_target_state) — this warning closes the converse gap.
        # @req SR-DSN-SANDBOX-WARN-004 SR-GUI-WIRE-001 Rule #13 Rule #16
        warnings.extend(
            collect_guidance_target_warnings(
                guidance_backend=req.guidance_backend,
                target_present=req.target_pose is not None,
            )
        )
        # J-R7.46 — Zarchan Ch.4 honest disclosure (Rule #16 + Rule #34):
        # the default homing loop feeds proportional navigation an ideal
        # noise-free LOS rate. Surface that the miss/command KPIs are
        # optimistic (info), and surface the converse reachability trap
        # where seeker_los_noise is configured but the selected ZEM law
        # silently ignores it (warn). Never flips the default (Rule #20).
        # @req SR-SIM-SEEKER-LOS-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
        warnings.extend(
            collect_seeker_los_warnings(
                guidance_backend=req.guidance_backend,
                target_present=req.target_pose is not None,
                seeker_los_noise_present=req.seeker_los_noise is not None,
            )
        )
        # J-R7.CH7.10 — Zarchan Ch.7 naming/concept disclosure: on a no-seeker-
        # noise PN/APN run the `los_rate_filter_cutoff_hz` field (named like a
        # Ch.7 noise filter) is actually applied as the GUIDANCE response time
        # constant on the clean truth LOS rate (guidance.cpp branch C). Make the
        # dual role + the applied τ explicit (info) so the deliberate realistic
        # lag is not a hidden surprise. Resolved cutoff = the single source of
        # truth the factory applies; never flips behavior (Rule #20).
        # @req SR-GUI-LOS-FILTER-001 SR-DSN-SANDBOX-WARN-004 Rule #16 Rule #34
        from .gnc_factories import (
            resolve_los_rate_filter_cutoff_hz as _resolve_los_cutoff,
        )

        warnings.extend(
            collect_guidance_time_constant_warnings(
                guidance_backend=req.guidance_backend,
                target_present=req.target_pose is not None,
                seeker_los_noise_present=req.seeker_los_noise is not None,
                los_rate_filter_cutoff_hz=_resolve_los_cutoff(req.guidance_params),
                cutoff_was_default=(
                    req.guidance_params is None
                    or getattr(req.guidance_params, "los_rate_filter_cutoff_hz", None) is None
                ),
            )
        )
        # J-R7.59.6 — Zarchan Ch.4/§8: seeker angle white noise WITHOUT the §8
        # J-R7.CH7.2 — Zarchan Ch.7: the fading-memory filter is MANDATORY under
        # noise. An OMITTED β (None) is smart-defaulted to 0.8 (smoothed) by the
        # resolver, so the only way to reach the unsmoothed finite-difference
        # corner with white noise is to set β=0 EXPLICITLY (a deliberate raw
        # experiment). That choice is surfaced as an error-severity advisory:
        # it ships in warnings[] in sandbox (red banner, run proceeds) and is
        # rejected 422 under strict_physics_check (cert pipeline). The raw
        # Optional filter_beta is passed through so the collector distinguishes
        # "omitted ⇒ smart default ⇒ silent" from "explicit 0 ⇒ error".
        # @req SR-SIM-SEEKER-LOS-001 Rule #13 Rule #34
        warnings.extend(
            collect_seeker_los_filter_warnings(
                guidance_backend=req.guidance_backend,
                target_present=req.target_pose is not None,
                angle_noise_sigma_mrad=(
                    req.seeker_los_noise.angle_noise_sigma_mrad
                    if req.seeker_los_noise is not None
                    else 0.0
                ),
                filter_beta=(
                    req.seeker_los_noise.filter_beta if req.seeker_los_noise is not None else None
                ),
                filter_cutoff_hz=(
                    req.seeker_los_noise.filter_cutoff_hz
                    if req.seeker_los_noise is not None
                    else 0.0
                ),
            )
        )
        # J-R7.CH7.4 — Zarchan Ch.7: the seeker sample interval Ts is decoupled
        # from the integration step H and snapped to an integer multiple of dt.
        # Disclose the two visible cases (Ts/H = 1 degenerate; requested rate
        # snapped) — non-blocking (Rule #13 / #36 visibility, R7.34 sandbox).
        # @req SR-SIM-SEEKER-LOS-004 Rule #13 Rule #36
        warnings.extend(
            collect_seeker_los_sample_rate_warnings(
                guidance_backend=req.guidance_backend,
                target_present=req.target_pose is not None,
                seeker_los_noise_present=req.seeker_los_noise is not None,
                sample_rate_hz=(
                    req.seeker_los_noise.sample_rate_hz
                    if req.seeker_los_noise is not None
                    else None
                ),
                dt_s=req.dt,
            )
        )
        # J-R7.CH7.5 — Zarchan Ch.7: disclose when the opt-in target-maneuver
        # estimator is enabled but the selected law won't consume its estimate
        # (only Augmented PN does) — non-blocking (Rule #16). @req SR-GUI-TGT-MANEUVER-002
        warnings.extend(
            collect_target_maneuver_estimator_warnings(
                guidance_backend=req.guidance_backend,
                target_present=req.target_pose is not None,
                seeker_los_noise_present=req.seeker_los_noise is not None,
                estimate_target_maneuver=(
                    req.seeker_los_noise.estimate_target_maneuver
                    if req.seeker_los_noise is not None
                    else False
                ),
            )
        )
        # J-R7.62 — Rule #16/#13: NavigationParams.ekf_q_diag / ekf_r_diag are
        # now CONSUMED by the EKF/UKF/CKF/EKF22 backends (process-noise
        # densities → dt-safe Q=diag(density²)·dt; per-sensor variances → R).
        # On a non-Kalman backend (truth/noisy) they have no Q/R to tune, so
        # the warning surfaces the no-op instead of silently ignoring tuning.
        # @req SR-NAV-WIRE-PARAMS-001 Rule #13 Rule #16 Rule #34
        warnings.extend(
            collect_ekf_tuning_warnings(
                navigation_backend=req.navigation_backend,
                ekf_q_diag_present=(
                    req.navigation_params is not None
                    and req.navigation_params.ekf_q_diag is not None
                ),
                ekf_r_diag_present=(
                    req.navigation_params is not None
                    and req.navigation_params.ekf_r_diag is not None
                ),
            )
        )
        # J-R7.D1-NOISE-MULT — Rule #41 RULE41-EXT (ux_state_handoff):
        # Page 3.1 "Quick stress sweep" sliders silently inert under the
        # Page 3.2 backend choice. Each backend consumes a different subset
        # of the noise multipliers (noisy: imu/gps/mag; ekf-family: baro;
        # truth: nothing). Pre-fix an operator who set mag=5 with the
        # default ekf15 backend got NO indication the slider was a no-op —
        # the run still completed with multiplier=1 effectively. The collector
        # surfaces one warn-severity entry per backend-class so the operator
        # sees in Stage 4 warnings[] that the slider was ignored. Severity
        # warn (sandbox); strict_physics_check does NOT escalate (a tuning
        # no-op is not a flight blocker — `maybe_raise_on_strict` only
        # looks at severity='error'). Mirrors collect_ekf_tuning_warnings on
        # the converse direction (q/r on truth/noisy).
        # @req SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #16 Rule #34 Rule #41
        warnings.extend(
            collect_multiplier_inert_warnings(
                navigation_backend=req.navigation_backend,
                multipliers=(
                    req.navigation_params.sensor_noise_multipliers
                    if req.navigation_params is not None
                    else None
                ),
            )
        )
        # Rule #18 (estimator ↔ flight regime): an EKF-15 (linearized) filter on
        # a strongly-nonlinear exoatmospheric/reentry family grows linearization
        # error — a sigma-point filter (UKF-15/CKF-15) is preferred. Classified
        # in _nav_compat.py (family → regime → estimator suitability). error
        # severity → red advisory in sandbox, 422 under strict_physics_check.
        # @req SR-NAV-COMPAT-001 Rule #18 Rule #34
        warnings.extend(
            collect_navigation_compatibility_warnings(
                family=req.vehicle_family,
                navigation_backend=req.navigation_backend,
            )
        )
        # J-R7.56 — Rule #34 honest disclosure surfaced to the operator: a
        # glide / cruise regime that derives the DEFAULT homing chain reuses the
        # generic proportional-navigation law (no dedicated L/D-managed glide or
        # air-breathing cruise guidance yet — GENERIC_HOMING_REGIMES). Only fires
        # when the mission-type default is actually used (no explicit Stage 3 GNC
        # pick) and a target makes the chain live; info severity (the flight IS
        # guided, just not regime-optimal). `explicit_gnc` is computed once here
        # and reused by the mission_type → default-chain derivation below.
        # @req SR-GUI-WIRE-001 Rule #16 Rule #34
        explicit_gnc = (
            req.gnc_mode == "fused_reserve"
            or req.navigation_backend is not None
            or req.guidance_backend is not None
            or req.guidance_program is not None
            or req.control_backend is not None
            or req.allocation_backend is not None
        )
        warnings.extend(
            collect_mission_regime_warnings(
                mission_type=req.mission_type,
                target_present=req.target_pose is not None,
                explicit_gnc=explicit_gnc,
            )
        )
        # J-R7.43.2 — Zarchan Ch.5 acceleration-saturation margin (Rule #17 / F13):
        # a missile whose lateral-accel ceiling is below 3× the COMMANDED target
        # maneuver saturates and misses. Fed from the mission's own target_pose
        # maneuver + the guidance accel_cmd_max (NOT manual Design-Studio inputs).
        # The effective guidance backend mirrors the run's own derivation
        # (explicit pick, else the mission-type homing chain) so a mission-type-
        # derived PN run is covered too. `error` severity → ships in sandbox,
        # 422 under strict_physics_check.
        # @req SR-DSN-SANDBOX-WARN-004 Rule #17 Zarchan Ch.5
        from .gnc_factories import (
            default_chain_for_mission_type as _default_chain_for_margin,
        )

        _eff_guidance_for_margin = req.guidance_backend
        if (
            req.gnc_mode != "fused_reserve"
            and _eff_guidance_for_margin is None
        ):
            _derived_for_margin = _default_chain_for_margin(
                req.mission_type, has_target=req.target_pose is not None
            )
            if _derived_for_margin is not None:
                _eff_guidance_for_margin = _derived_for_margin[1]  # (nav, guidance, ...)
        warnings.extend(
            collect_acceleration_margin_warnings(
                guidance_backend=_eff_guidance_for_margin,
                target_acceleration_ned=(
                    list(req.target_pose.acceleration_ned) if req.target_pose is not None else None
                ),
                accel_cmd_max_mps2=(
                    req.guidance_params.accel_cmd_max if req.guidance_params is not None else None
                ),
            )
        )
        # Zarchan Ch.6 honesty (Rule #34 / Rule #36): the production target
        # maneuver is a CONSTANT fixed-direction accel (the simplest evasive
        # class). A hit against it is an OPTIMISTIC bound vs a worst-case
        # time-varying / roll-reversal / barrel-roll / Vertical-S evasive target,
        # so surface an `info` advisory whenever a homing law sees a maneuver —
        # the operator must not read the verdict as evasive-target proof.
        # @req SR-DSN-SANDBOX-WARN-004 Rule #34 Rule #36 Zarchan Ch.6
        warnings.extend(
            collect_target_maneuver_fidelity_warnings(
                guidance_backend=_eff_guidance_for_margin,
                target_acceleration_ned=(
                    list(req.target_pose.acceleration_ned) if req.target_pose is not None else None
                ),
                maneuver_kind=(
                    req.target_pose.maneuver_kind if req.target_pose is not None else "constant"
                ),
            )
        )
        # J-R7.CH7.9 — Zarchan Ch.7: the CONVERSE of the estimator warning above.
        # APN's ½·N·a_T augmentation falls back to the TRUTH target accel when the
        # three-state estimator is OFF (the default) — perfect, zero-lag maneuver
        # knowledge no real missile has. Disclose it (info) for a MANEUVERING
        # target so the optimistic miss is not read as realistic. Independent of
        # the LOS-rate idealization above. Uses the effective guidance (explicit
        # pick, else the mission-type chain) so a derived APN is covered too;
        # never flips the default (Rule #20). @req SR-GUI-TGT-MANEUVER-002 Rule #16 Rule #34
        warnings.extend(
            collect_target_maneuver_truth_warnings(
                guidance_backend=_eff_guidance_for_margin,
                target_present=req.target_pose is not None,
                estimate_target_maneuver=(
                    req.seeker_los_noise.estimate_target_maneuver
                    if req.seeker_los_noise is not None
                    else False
                ),
                target_acceleration_ned=(
                    list(req.target_pose.acceleration_ned) if req.target_pose is not None else None
                ),
            )
        )
        # RC1a/RC1c (underground-launch disclosure) — Rule #13/#36/#74. The
        # schema validator only checks the MSL↔HAE geoid conversion; it never
        # compares the authored launch altitude against the SRTM terrain at its
        # lat/lon. Surface a site authored below its own terrain, which the ECEF
        # integrator would otherwise start underground and silently climb out of.
        # Only the ECEF route-DEM ground-stop path has a terrain datum; flat-NED
        # and the constant-shell compatibility path pass terrain=None → skipped,
        # so those runs stay bit-exact (Rule #20). A missing/corrupt terrain tile
        # is left to the simulator's own fail-loud provider (Rule #13); we do not
        # mask it as "no burial" here beyond skipping this advisory.
        _burial_terrain_provider = _ground_altitude_provider_for_request(req)
        _burial_terrain_hae_m: Optional[float] = None
        if _burial_terrain_provider is not None:
            try:
                _burial_terrain_hae_m = _burial_terrain_provider(
                    float(req.launch_latitude_deg),
                    float(req.launch_longitude_deg),
                )
            except _elevation_mod.ElevationError:
                _burial_terrain_hae_m = None
        warnings.extend(
            collect_launch_site_terrain_warnings(
                launch_altitude_hae_m=req.launch_altitude_hae_m,
                terrain_ground_hae_m=_burial_terrain_hae_m,
            )
        )
        maybe_raise_on_strict(warnings, strict=req.strict_physics_check)
        # A launch site below its own terrain is invalid DATA (like NaN), not a
        # sandbox-explorable physics choice: reject it in BOTH modes so the run
        # never starts the vehicle underground (RC1a/RC1c → 422).
        raise_if_launch_below_terrain(warnings)
        _raise_if_cancelled("simulator construction")

        # J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 Runtime Catalog
        # Integrity. Translate `CatalogTamperedError` raised by the
        # `presets.build_simulator_with_aero_report` mtime-cached
        # runtime verify into HTTP 503 with a remediation pointing the
        # operator to the catalog manifest checker. The check itself
        # is fast (O(1) cache hit on the hot path; only the FIRST run
        # for a given preset after a folder mtime change pays the
        # ~5-15 ms re-hash). F-EXPERT-D10 closure.
        try:
            with materialized_catalog_root(_resolved_request) as catalog_root:
                sim, aero_source, propulsion_source, ground_surface_kind = (
                    _build_full_simulator_from_request(
                        req,
                        rk4_continuous_substeps=rk4_continuous_substeps,
                        reference_gravity_model=(
                            _effective_round_earth_gravity_model
                        ),
                        reference_stage_separation_compatibility=(
                            reference_stage_separation_compatibility
                        ),
                        reference_compatibility_authorized=(
                            reference_compatibility_authorized
                        ),
                        catalog_root_override=catalog_root,
                    )
                )
            _raise_if_cancelled("simulation execution")
        except catalog_integrity.CatalogTamperedError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "cannot run: catalog tampered (manifest drift)",
                    "reason": str(exc),
                    "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                    "preset": req.preset,
                    "remediation": (
                        "Regenerate the catalog manifest in CI "
                        "(`python3 tools/build_catalog_manifest.py --write` after "
                        "verifying the change was intended) or restore the "
                        "tampered file. Run `python3 tools/check_catalog_integrity.py` "
                        "locally to see the per-file drift."
                    ),
                },
            ) from exc
        except catalog_integrity.CatalogManifestMissingError as exc:
            # Strict mode (`JIHAD_CATALOG_RUNTIME_STRICT=1` or
            # `JIHAD_CATALOG_STRICT=1`) — production deploy refuses to
            # run a simulator without a sealed catalog manifest.
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "cannot run: catalog manifest missing (strict mode)",
                    "reason": str(exc),
                    "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                    "remediation": (
                        "Regenerate the sealed manifest: "
                        "`python3 tools/build_catalog_manifest.py --write`"
                    ),
                },
            ) from exc
        except FileNotFoundError as exc:
            # Rule #13 fail-loud + Rule #92 follow-up: an unknown preset
            # (catalog rocket folder absent on disk) raises
            # FileNotFoundError from `catalog_integrity.compute_rocket_
            # integrity` BEFORE the simulator factory ever runs. Pre-J-
            # CATALOG-WIRE.5 this leaked as HTTP 500 (a silent FastAPI
            # default). The 404 here is what `test_montecarlo_endpoint::
            # test_bad_embedded_run_propagates_422` expects (and it also
            # mirrors the contract for every other "unknown rocket"
            # endpoint in the server — Rule #76 authority validation).
            raise HTTPException(
                status_code=404,
                detail={
                    "message": f"unknown preset {req.preset!r}",
                    "reason": str(exc),
                    "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                    "preset": req.preset,
                    "remediation": (
                        "Check the preset id against "
                        "`web/public/data/rocket_models/` directory names. "
                        "The catalog manifest may be stale; rerun "
                        "`python3 tools/build_catalog_manifest.py --write` "
                        "if you've just added a new rocket."
                    ),
                },
            ) from exc

        pos, vel, quat, omega = _initial_state_from_request(req)
        sim.initialize(pos, vel, quat, omega)
        _perf_simulator_ready_at = time.perf_counter()

        # Recontact and plume are post-separation physics.  Attaching their
        # models to a single-stage vehicle is not a harmless no-op: it is an
        # invalid composition that previously appeared "connected" in the
        # report.  Validate against the simulator's actual mass-model topology,
        # not request-holder presence or a preset-name heuristic.
        if int(sim.configured_num_stages) < 2:
            _single_stage_faults: list[str] = []
            if req.recontact_fault is not None:
                _single_stage_faults.append("recontact_fault")
            if req.plume_impingement_fault is not None:
                _single_stage_faults.append("plume_impingement_fault")
            if _single_stage_faults:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "message": "post-separation fault requires a multi-stage vehicle",
                        "faults": _single_stage_faults,
                        "configured_num_stages": int(sim.configured_num_stages),
                        "reason": (
                            "recontact/plume need a physically separated lower-stage body; "
                            "the selected vehicle has only one configured stage"
                        ),
                    },
                )

        # J-AIR.4.1 (G5) — air-drop free-fall before motor ignition. When the
        # operator authored an air launch with drop_delay_s > 0, the motor stays
        # off (zero thrust) for that free-fall, then ignites with the thrust
        # curve shifted by the delay. Honours `LaunchModeSpec.drop_delay_s`
        # (previously reserved / unconsumed — closes air-launch-drop-delay-
        # ignition). 0.0 / ground launch ⇒ immediate ignition (bit-exact legacy).
        if (
            req.launch_mode is not None
            and req.launch_mode.mode == "air"
            and req.launch_mode.drop_delay_s > 0.0
        ):
            sim.set_drop_delay_s(float(req.launch_mode.drop_delay_s))

        # J-R3.6.7 — Cold-gas RCS attach.
        #
        # When the wizard supplied an ``rcs_override``, construct the
        # C++ ColdGasRcsModel + attach it to the simulator BEFORE the
        # main run so propellant accounting matches the simulator dt
        # from tick 0. Validation invariants already fired Pydantic-
        # side; the factory re-checks (cheap belt-and-braces) and
        # surfaces any residual ValueError as 422.
        #
        # The RCS firing command is latched per-tick by the
        # ClosedLoopRunner (when the operator picked a RCS-capable
        # allocator like ``bang-bang``) or stays at all-zero (no firings)
        # on the legacy open-loop path. The model still steps each
        # tick — propellant stays full, tank pressure stays at
        # regulator setpoint, ``RcsReport`` shows zero firings + 100%
        # remaining. That's the honest answer.
        #
        # @req SR-RCS-WIRE-001 SR-RCS-WIRE-002
        if req.rcs_override is not None:
            try:
                thrusters_payload = [t.model_dump() for t in req.rcs_override.thrusters]
                config_kwargs = req.rcs_override.config.model_dump()
                rcs_model = _rcs_factory.build_rcs_model(thrusters_payload, config_kwargs)
                sim.attach_rcs_model(
                    rcs_model,
                    req.rcs_override.initial_propellant_mass_kg,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))

        # Track B (J-TB.5): if the request specifies any GNC backend,
        # honour it via the C++ ``ClosedLoopRunner``. Otherwise fall back
        # to the legacy open-loop ``sim.run()`` path so existing clients
        # that ignore GNC fields still work bit-exactly.
        # @req SR-CTL-TB-001 SR-CTL-TB-002 SR-CTL-TB-006
        # MAJOR-2 — closest-approach miss. None unless the closed-loop branch
        # below runs with an engagement target (Rule #36 provenance).
        miss_out = None
        # Explicit runner termination provenance. False on open-loop and on
        # every legacy closed-loop run without an authored arrival radius.
        terminated_on_target_intercept = False
        # J-GNC-CORE-OBSERVABILITY-FIX — authoritative closed-loop trace. None
        # on the open-loop sim.run() path; populated only from runner.trace.
        gnc_trace_out = None
        # `_hit` is set only on the ClosedLoopRunner intercept path (with a
        # target + success_radius). Default None so the post-run seeker
        # acquisition-reach warning (J-R7.CH7.SEEKER-REACH) is safe on the legacy
        # sim.run() path, where a seeker_override report is still produced but no
        # engagement miss / hit exists (Rule #15 — no UnboundLocalError).
        _hit = None
        # J-R7.68 — Rule #17 acceptance metrics. None unless a supported
        # controller is active (computed just before the response, Rule #36).
        acceptance_out = None
        # J-R7.48 — Stage 2.1 mission_type → default GNC chain. When the
        # operator picked a GUIDED regime (intercept/glide/cruise) and supplied
        # an engagement target but did NOT explicitly choose GNC backends,
        # derive a homing chain (PN → ThreeLoop → fins) so the 6-DOF flight
        # actually differs by regime. Explicit backends always win; unguided
        # regimes (ballistic/data-collection) and guided-without-target stay
        # open-loop (bit-exact legacy). Closes the Rule #16 F12 runtime-reach
        # gap where the dynamics-regime pick never reached the simulator.
        # @req SR-GUI-WIRE-001 Rule #16 Rule #18
        from .gnc_factories import default_chain_for_mission_type

        # `explicit_gnc` was computed once in the warnings block above (reused
        # here so the regime-disclosure and the chain derivation cannot drift).
        eff_nav = req.navigation_backend
        eff_guidance = req.guidance_backend
        eff_control = req.control_backend
        eff_allocation = req.allocation_backend
        if not explicit_gnc:
            derived = default_chain_for_mission_type(
                req.mission_type, has_target=req.target_pose is not None
            )
            if derived is not None:
                eff_nav, eff_guidance, eff_control, eff_allocation = derived
        # J-R7.CH7.13 — Rule #16 / #13 / #23: a target-seeking guidance backend
        # picked WITHOUT an autopilot + allocator silently flew BALLISTIC. The
        # generic chain builder defaults a missing control→PassthroughAutopilot
        # (zero moment) and a missing allocation→BallisticPassthroughAllocator
        # (fixed-zero fins), so the PN/APN acceleration command never reached the
        # fins — the missile never rotated (quat frozen, max_x ≡ 0) and "homing"
        # produced zero lateral motion. When a TARGET is present, fill the
        # missing legs with the PROVEN steering stack (three-loop + fins — the
        # same pair default_chain_for_mission_type uses) so the operator's
        # guidance choice actually steers the airframe. No target ⇒ untouched
        # (the law idles in Standby; bit-exact legacy open-loop — Rule #20). An
        # explicit control/allocation pick always wins (only None legs filled).
        if eff_guidance is not None and req.target_pose is not None:
            from .gnc_factories import TARGET_SEEKING_GUIDANCE_BACKENDS

            if eff_guidance.lower() in TARGET_SEEKING_GUIDANCE_BACKENDS:
                if eff_control is None:
                    eff_control = "three-loop"
                if eff_allocation is None:
                    eff_allocation = "fins"
        gnc_specified = (
            # Rule #73/#101 — mode-only fused_reserve MUST build the runner
            # (single predicate shared with the WS dispatch, below).
            requires_closed_loop(req)
            or eff_nav is not None
            or eff_guidance is not None
            or eff_control is not None
            or eff_allocation is not None
        )
        _derived_gnc_from_mission = not explicit_gnc and any(
            value is not None
            for value in (eff_nav, eff_guidance, eff_control, eff_allocation)
        )

        def _actuator_identity(
            backend: Optional[str],
        ) -> ActuatorRealizationIdentity:
            realization = assess_allocation_realization(
                backend,
                rcs_model_attached=req.rcs_override is not None,
            )
            return ActuatorRealizationIdentity(
                status=realization.status,
                configured_channels=list(realization.configured_channels),
                plant_backed_channels=list(realization.plant_backed_channels),
                unbacked_channels=list(realization.unbacked_channels),
                reason=realization.reason,
            )

        if not gnc_specified:
            _gnc_execution = GncExecutionIdentity(
                closed_loop=False,
                mode="open_loop",
                derived_from_mission_type=False,
                navigation_backend=None,
                navigation_chain_stages=None,
                guidance_source="none",
                guidance_laws=[],
                control_backend=None,
                allocation_backend=None,
                actuator_realization=_actuator_identity(None),
            )
        elif req.gnc_mode == "fused_reserve":
            _gnc_execution = GncExecutionIdentity(
                closed_loop=True,
                mode="fused_reserve",
                derived_from_mission_type=False,
                navigation_backend=eff_nav or "truth",
                navigation_chain_stages=(
                    req.navigation_params.chain.stages
                    if eff_nav == "chain"
                    and req.navigation_params is not None
                    and req.navigation_params.chain is not None
                    else None
                ),
                guidance_source="fused_reserve",
                guidance_laws=["fused-reserve"],
                control_backend="fused-reserve-direct-fin",
                allocation_backend="fused-reserve-direct-fin",
                actuator_realization=_actuator_identity(
                    "fused-reserve-direct-fin"
                ),
            )
        else:
            _guidance_laws = (
                [segment.law_id for segment in req.guidance_program]
                if req.guidance_program
                else [eff_guidance or "passthrough"]
            )
            _gnc_execution = GncExecutionIdentity(
                closed_loop=True,
                mode="separated",
                derived_from_mission_type=_derived_gnc_from_mission,
                navigation_backend=eff_nav or "truth",
                navigation_chain_stages=(
                    req.navigation_params.chain.stages
                    if eff_nav == "chain"
                    and req.navigation_params is not None
                    and req.navigation_params.chain is not None
                    else None
                ),
                guidance_source="program" if req.guidance_program else "single",
                guidance_laws=_guidance_laws,
                control_backend=eff_control or "passthrough",
                allocation_backend=eff_allocation or "fins",
                actuator_realization=_actuator_identity(
                    eff_allocation or "fins"
                ),
            )
        _run_snapshot = build_run_snapshot(
            _resolved_request,
            ground_surface_kind=_run_ground_surface_kind,
            gnc_execution=_gnc_execution,
        )
        # IMU faults require a navigation backend that consumes an IMU sample.
        # A partially specified GNC chain defaults navigation to `truth`, and a
        # fully open-loop run has no runner at all; accepting either would make
        # the authored fault an intentional no-op. Noisy + all Kalman/chain
        # backends have live consumers (the chain propagates the shared IIMU to
        # every child in EstimatorChainNavigation::set_imu).
        _effective_nav_for_faults = str(eff_nav or "truth").lower()
        _imu_fault_paths: list[str] = []
        if _sensor_faults is not None:
            if _sensor_faults.imu_bias_walk is not None:
                _imu_fault_paths.append("sensors.faults.imu_bias_walk")
            if _sensor_faults.imu_saturate is not None:
                _imu_fault_paths.append("sensors.faults.imu_saturate")
        if _imu_fault_paths and (
            not gnc_specified or _effective_nav_for_faults == "truth"
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "IMU fault requires a live IMU-consuming navigation backend",
                    "faults": _imu_fault_paths,
                    "navigation_backend": _effective_nav_for_faults,
                    "supported_navigation_backends": [
                        "noisy", "ekf15", "ekf22", "ukf15", "ckf15", "chain",
                    ],
                    "reason": (
                        "truth/open-loop navigation does not read an IMU sample; "
                        "executing this configuration would be a silent no-op"
                    ),
                },
            )
        # GPS dropout is a publish-gate fault: it only has physical meaning
        # when the active estimator branches on SimSnapshot.gps_available.
        # Truth and noisy-truth do not consume that flag, so accepting the
        # authored fault would produce a reached window with no recipient.
        _gps_aiding_backends = {"ekf15", "ekf22", "ukf15", "ckf15", "chain"}
        if (
            _sensor_faults is not None
            and _sensor_faults.gps_dropout is not None
            and (
                not gnc_specified
                or _effective_nav_for_faults not in _gps_aiding_backends
            )
        ):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": (
                        "GPS dropout requires a navigation backend that "
                        "consumes GPS aiding availability"
                    ),
                    "faults": ["sensors.faults.gps_dropout"],
                    "navigation_backend": _effective_nav_for_faults,
                    "supported_navigation_backends": sorted(_gps_aiding_backends),
                    "reason": (
                        "this backend does not branch on GPS availability; "
                        "executing the fault would be a silent no-op"
                    ),
                },
            )
        # J-R7.CH7.13 — Rule #13 / #16 honest disclosure: a homing run on an
        # airframe with NO live fin control table cannot steer (inert fins → zero
        # control moment → ballistic flight regardless of the guidance command).
        # Surfaces the previously-SILENT inert-fin case (the swallowed
        # fin_deflection_csv load failure) to the operator. Uses the EFFECTIVE
        # guidance (so a mission-type-derived homing law is covered) +
        # fin_control_live from the already-built aero source.
        from ._warnings import collect_fin_control_authority_warnings

        warnings.extend(
            collect_fin_control_authority_warnings(
                guidance_backend=eff_guidance,
                target_present=req.target_pose is not None,
                fin_control_live=bool(getattr(aero_source, "fin_control_live", False)),
            )
        )
        # J-M3-SENSOR-FAULT-OPEN-LOOP — Rule #13 + Rule #99 transparency.
        # Sensor faults only work through the ClosedLoopRunner (GNC path).
        # When the operator authors them on an open-loop run, surface a
        # warning so the silent no-op is visible (not a 422 — sandbox).
        from ._warnings import collect_sensor_fault_open_loop_warnings

        warnings.extend(
            collect_sensor_fault_open_loop_warnings(
                sensors_cfg=req.sensors,
                gnc_specified=gnc_specified,
            )
        )
        # Open-loop runs intentionally have no ClosedLoopRunner. Keep that
        # absence explicit so post-run reliability/warning aggregation cannot
        # confuse "no navigation configured" with "navigation failed".
        runner = None
        # J-FRG (§4.4) — always bound so the RunResponse can read back the
        # executed guidance instance's contract (name + output domain) as an
        # execution attestation, even on open-loop paths where it stays None.
        guidance = None
        if gnc_specified:
            from .gnc_factories import (
                FinAeroMatch,
                build_chain_for_request,
                build_noisy_truth_config_from_sensors_config,
                build_sensor_faults,
                build_sensor_phase_mask,
                build_target_state,
            )

            # J-R7.48 — match the FinAllocator inverse-mixer to the airframe's
            # loaded fin effectiveness (right sign + scale) so a fin-steered run
            # actually converges instead of diverging / saturating with the
            # generic C++ default params. None ⇒ inert-fin / non-fin allocator
            # (harmless — without a live table the fins produce no moment).
            fin_match = None
            if (
                aero_source.fin_control_live
                and aero_source.fin_cm_delta_per_rad is not None
                and aero_source.fin_cn_delta_per_rad is not None
                and aero_source.fin_yaw_moment_delta_per_rad is not None
                and aero_source.s_ref_m2 is not None
                and aero_source.d_ref_m is not None
            ):
                fin_match = FinAeroMatch(
                    cm_delta_per_rad=aero_source.fin_cm_delta_per_rad,
                    cn_delta_per_rad=aero_source.fin_cn_delta_per_rad,
                    yaw_moment_delta_per_rad=(
                        aero_source.fin_yaw_moment_delta_per_rad
                    ),
                    s_ref_m2=aero_source.s_ref_m2,
                    d_ref_m=aero_source.d_ref_m,
                    # J-ROLL-ALLOC-WIRE (2026-07-03) — match the ROLL channel
                    # too so the inverse-mixer inverts roll with the airframe's
                    # real sign + scale (was hard-defaulted to +1.0 ⇒ sign-
                    # inverted roll departure). None ⇒ inert roll (no authority).
                    cl_delta_per_rad=aero_source.fin_roll_ctrl_slope_per_rad,
                )
            # Rule #108 (F2 fix) — the nav filters must mechanize the SAME
            # gravity the plant flies. Compute the plant's launch-site gravity
            # (single-sourced with build_simulator via
            # _resolve_gravity_model_and_origin) and hand it to the filters.
            # Legacy path (flat_ned + no latitude) returns exactly
            # (0,0,9.80665) ⇒ every frozen baseline stays bit-identical
            # (Rule #20).
            _nav_gravity_ned = resolve_launch_site_gravity_ned(
                is_ecef=(req.integration_frame == "ecef"),
                round_earth_gravity_model=(
                    _effective_round_earth_gravity_model
                ),
                launch_latitude_deg=req.launch_latitude_deg,
                launch_longitude_deg=req.launch_longitude_deg,
                launch_altitude_m=req.launch_altitude_m,
                launch_altitude_hae_m=req.launch_altitude_hae_m,
            )
            try:
                # J-R7.1.2 — forward the per-backend tuning params alongside
                # the backend ids so the wizard's slider panels actually
                # influence the simulation. Each block defaults to None ⇒
                # C++ canonical defaults (bit-exact with pre-R7.1.2 callers).
                # @req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001
                # @req SR-NAV-WIRE-PARAMS-001 SR-ALLOC-WIRE-PARAMS-001
                nav, guidance, autopilot, allocator = build_chain_for_request(
                    eff_nav,
                    eff_guidance,
                    eff_control,
                    eff_allocation,
                    dt=req.dt,
                    control_dt=(
                        1.0 / float(req.scheduler_rates.control_rate_hz)
                        if req.scheduler_rates is not None else req.dt
                    ),
                    nav_params=req.navigation_params,
                    guidance_params=req.guidance_params,
                    control_params=req.control_params,
                    allocation_params=req.allocation_params,
                    # J-R-CTRL-1-WIRE-pid-cascade — the operator's Static⟷
                    # Schedule mode. None ⇒ legacy install-if-sidecar-exists;
                    # False ⇒ STATIC (skip the schedule, fly baseline gains);
                    # True ⇒ SCHEDULED (install the per-(Mach,alt) schedule).
                    gain_schedule_enabled=req.gain_schedule_enabled,
                    # J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice A — the
                    # optional artifact identity pin `(artifact_id, jpid_sha256)`
                    # (both fields required, both regex-validated on the
                    # schema). When present, the factory verifies the on-disk
                    # manifest still identifies the same bundle BEFORE
                    # installing the schedule (Rule #67 provenance + Rule #13
                    # fail-loud). Mismatch / drift / concurrent regen ⇒
                    # ValueError → 422 at the endpoint boundary.
                    gain_schedule_pin=req.resolve_gain_schedule_pin(),
                    # J-R7.CH7.16 (Rule #18/#23): design-from-aero LQR. The
                    # factory builds the LQR (A,B,Q,R) from THIS rocket's real
                    # inertia + aero (vs the generic unit-inertia make_default)
                    # when the operator did not pin lqr_q_diag/lqr_r_diag.
                    preset=req.preset,
                    fin_match=fin_match,
                    # J-GNC-PROGRAM (J-GNC-FP plan §3.1): the user-authored
                    # guidance program (state machine) builds a
                    # GuidanceProgramGuidance — the ONLY sequencing path. The
                    # legacy guidance_per_phase 3-bucket path is REMOVED
                    # (rejected 422 at the schema). None ⇒ single-law fallback.
                    guidance_program=req.guidance_program,
                    # J-APE Phase 4 — defense-in-depth. The misapplied-guidance
                    # warnings path already 422s above under strict; forwarding
                    # the flag means the factory ALSO refuses if that path is
                    # ever bypassed (Rule #13, single SSOT collector reused).
                    strict_physics_check=req.strict_physics_check,
                    # Rule #41 (F36) — the boost pitch program CONTINUES from the
                    # operator's launch angle (γ₀ = launch_pitch_deg) instead of a
                    # hardcoded 45°; Rule #37 — the programmed θ(t) ramp uses the
                    # rocket's real motor burn time. Both feed PitchProgramConfig
                    # via gnc_factories._make_pitch_program_config.
                    launch_flight_path_angle_deg=req.launch_pitch_deg,
                    boost_burn_time_s=(
                        propulsion_source.burn_time_s if propulsion_source is not None else None
                    ),
                    # Rule #37 — the programmed pitch program's DEFAULT burnout
                    # pitch is DERIVED from the rocket's thrust-accel (avg thrust
                    # ÷ liftoff mass) via the gravity-turn ODE, not a flat 45°.
                    # None ⇒ factory keeps the C++ default (honest fallback).
                    boost_thrust_accel_mps2=(
                        propulsion_source.avg_thrust_sl_N / sim.snapshot.mass
                        if (
                            propulsion_source is not None
                            and getattr(propulsion_source, "avg_thrust_sl_N", 0.0) > 0.0
                            and getattr(sim.snapshot, "mass", 0.0) > 0.0
                        )
                        else None
                    ),
                    # C2 fix (J-R7.51, Rule #16): thread the Stage 3.1 chip
                    # selection into the chain so the nav="noisy" backend's noise
                    # is resolved from the selected sensors (BMI088 / ZED-F9P /
                    # ideal), not the generic C++ defaults. Pre-fix req.sensors
                    # reached only the SimulatedImu wire (imu_config below),
                    # which NoisyTruthNavigation ignores. None ⇒ legacy default
                    # noise (bit-exact). @req SR-SNS-RESOLVER-001
                    sensors=req.sensors,
                    # ECEF snapshots carry absolute HAE. Opt every navigation
                    # backend into that channel; otherwise it falls back to
                    # -pos_ned.z and reintroduces the tangent-plane altitude
                    # error inside GNC on long-range engagements.
                    long_range_mode=(req.integration_frame == "ecef"),
                    # J-BOOST-ALT-HOLD-DATUM (Rule #2/#41/#101) — the surveyed
                    # launch-site MSL altitude the boost-alt-hold law adds to its
                    # AGL setpoint when nav.alt is MSL (long_range_mode). Matches
                    # nav.alt(t=0) = altitude_msl_m = launch_altitude_m, so a
                    # 200 m AGL loft lands at 200 m above the pad in ECEF too
                    # (flat-NED unchanged: nav.alt pad-relative ⇒ offset 0).
                    launch_altitude_m=req.launch_altitude_m,
                    # Raj Wb is body-relative-inertial.  The reserve law
                    # reconstructs it from launch-fixed-local gyro rates using
                    # the actual mission site's Earth-rate vector, not an
                    # implicit equatorial (0 rad) latitude.
                    launch_latitude_deg=req.launch_latitude_deg,
                    # Rule #108 (F2 fix) — plant launch-site gravity flown by
                    # the nav filters (single-sourced with build_simulator).
                    gravity_ned=_nav_gravity_ned,
                    # J-FRG (Fused Reserve GNC, PLANS/FUSED_RESERVE_GNC/) — the
                    # opt-in merged v4-clone core. "separated" (default) ⇒ the
                    # normal pluggable chain above, byte-identical (Rule #20);
                    # "fused_reserve" ⇒ FusedGnc owns guidance+control (direct
                    # fins, autopilot+allocator bypassed).
                    gnc_mode=req.gnc_mode,
                    # J-FRG control overrides plus the active mission's exact
                    # adopted tetac/psic/zm arrays. Mission tables never fall
                    # back to the vehicle catalog.
                    frg_params=req.frg_params,
                    # Adopted mission reference identity. The factory verifies
                    # the transmitted tetac/psic/zm arrays against this stored
                    # artifact before constructing fused GNC.
                    guidance_reference_package=req.guidance_reference_package,
                    # A source-compatibility artifact is valid only in an
                    # explicitly simulation-only GNC design run. Forward the
                    # typed request purpose to the reference authority guard.
                    run_purpose=req.run_purpose,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
            # Zarchan Ch.4 (σ = √(F/h)): the simulated IMU is sampled once
            # per integration step, so the white-noise sigmas must be
            # discretised with the SAME dt used to build the simulator
            # (``req.dt``). Passing dt here keeps the injected noise PSD
            # invariant to the integration step. @req SR-SNS-RESOLVER-001
            imu_config = (
                build_noisy_truth_config_from_sensors_config(req.sensors, dt_s=req.dt)
                if req.sensors is not None
                else None
            )
            # J-R7.SENSOR-PHASE (Rule #16 F12 closure): thread the Stage 3.1
            # perPhase matrix into the runner so a sensor the operator disabled
            # for a flight phase (e.g. GPS during boost) is actually dropped from
            # the estimator's measurement fusion in that phase. None ⇒ all-on /
            # untouched matrix ⇒ bit-exact legacy (no gate constructed). Only
            # gps/baro/mag are gateable (IMU = propagation backbone).
            # @req SR-SNS-PHASE-GATE-001
            sensor_phase_mask = build_sensor_phase_mask(req.sensors)
            # J-H1-FAULT-WIRE — build the SensorFaultInjection for the runner
            # from the operator-authored fault blocks. None ⇒ no faults ⇒
            # bit-exact legacy (Rule #20). When populated, the runner injects
            # all 8 fault types into the EKF-family backends via the step()
            # chokepoint + the SimulatedImu construction path.
            sensor_faults = build_sensor_faults(req.sensors)
            # J-R7.37.3 — Wire the engagement target into the closed-loop
            # runner so target-seeking guidance backends (PN / APN /
            # optimal-PN / pure-pursuit / CLOS / IGC / bang-bang /
            # sliding-mode / impact-angle) actually compute commands. Before
            # this fix the runner was constructed without ``target=``, so
            # every PN-family selection ran a silent ballistic flight — the
            # C++ ``compute()`` returns ``MissionMode::Standby`` with no
            # target (Rule #16 F12: the wizard option never reached the hot
            # path). ``target_pose`` is the single engagement-target source,
            # shared with the post-run seeker analyser. ``None`` ⇒
            # ``target=None`` ⇒ legacy bit-exact open-loop / Standby path.
            # @req SR-CTL-TB-001 SR-GUI-WIRE-001 Rule #13 Rule #16
            target_obj = (
                build_target_state(req.target_pose) if req.target_pose is not None else None
            )
            # MAJOR-A (Zarchan Ch.3 Fig 3.1) — realistic homing loop. When the
            # request opts into seeker LOS-rate noise, build the C++
            # SeekerLosConfig so proportional navigation consumes a noisy +
            # two-state fading-memory filtered measured LOS rate (Zarchan Ch.7,
            # NOT a finite difference — J-R7.CH7.1) instead of the ideal
            # geometric rate. mrad → rad at the boundary (Rule #25 unit
            # discipline). None ⇒ ideal geometric LOS (bit-exact legacy).
            # @req SR-SIM-SEEKER-LOS-001 Rule #16
            # J-R7.CH8.1 — the seeker_override's FOV + detection-range now GATE
            # the LIVE homing loop (not just the post-run report): build the
            # SeekerLosConfig when EITHER seeker_los_noise (noise) OR
            # seeker_override (acquisition gates) is present, so an out-of-FOV /
            # out-of-range target produces no measured LOS → PN coasts → a real
            # miss. Closes MOCK_DEBT::seeker-acquisition-not-gating-guidance.
            seeker_los_config = None
            if req.seeker_los_noise is not None or req.seeker_override is not None:
                seeker_los_config = m13_py.sim.SeekerLosConfig()
            if req.seeker_los_noise is not None:
                _sln = req.seeker_los_noise
                seeker_los_config.angle_noise_sigma_rad = _sln.angle_noise_sigma_mrad * 1.0e-3
                seeker_los_config.angle_bias_sigma_rad = _sln.angle_bias_sigma_mrad * 1.0e-3
                # J-R7.CH7.1/2 — Zarchan Ch.7 two-state fading-memory factor β,
                # resolved by the single-source policy (gnc_factories): explicit
                # β wins (incl. 0.0 raw experiment); else the DEPRECATED cutoff
                # bridges via β=exp(−π·f_c·dt); else white noise present ⇒ smart
                # default 0.8 (the filter is MANDATORY under noise — never leave
                # a noisy seeker unsmoothed by accident); else 0.0.
                from .gnc_factories import (
                    resolve_seeker_los_beta,
                    resolve_seeker_los_sample_interval_s,
                )

                seeker_los_config.los_rate_filter_beta = resolve_seeker_los_beta(
                    filter_beta=_sln.filter_beta,
                    filter_cutoff_hz=_sln.filter_cutoff_hz,
                    angle_noise_sigma_mrad=_sln.angle_noise_sigma_mrad,
                    dt_s=req.dt,
                )
                # J-R7.CH7.4 — Zarchan Ch.7 seeker sample interval Ts, decoupled
                # from the integration step H (= req.dt). Resolve the operator
                # rate (or the 10 Hz nominal default) to an exact integer
                # multiple of dt so the two-state filter runs at a fixed Ts and
                # Ts/H is an integer (the reference's cardinal requirement).
                seeker_los_config.sample_interval_s = resolve_seeker_los_sample_interval_s(
                    sample_rate_hz=_sln.sample_rate_hz,
                    dt_s=req.dt,
                )
                # J-R7.CH7.5 — opt-in Zarchan Ch.7 target-maneuver estimator.
                seeker_los_config.estimate_target_maneuver = bool(_sln.estimate_target_maneuver)
                if _sln.seed is not None:
                    seeker_los_config.seed = int(_sln.seed)
            # J-R7.CH8.1/.2 — acquisition gates from the tactical seeker_override.
            # The SAME FOV/range/SNR spec that drives the post-run report now
            # gates the live PN (strap-down body-x FOV cone + hard max/min range
            # bracket + J-R7.CH8.2 range-dependent SNR lock, Skolnik radar range
            # equation via the shared seeker_snr primitive). A target outside any
            # gate — or too far for the signal (SNR < threshold) — → no measured
            # LOS → NavState.seeker_gated → PN coasts → a real miss. "Lock" is
            # SNR-driven (the live analogue of the report's SnrTooLow), so wiring
            # SNR wires the lock gate too. reference_range_m (always > 0 from the
            # wire) enables the SNR gate. Spectral band / gimbal dynamics / smoke
            # transmittance remain post-run audit (the report) — documented.
            if req.seeker_override is not None:
                _sov = req.seeker_override
                # J-SEEKER-ACTIVATION — uncage policy. immediate (default) ⇒
                # armed from launch (LOBL, bit-exact legacy); a conditional guard
                # keeps the seeker caged until it fires (LOAL). The runner ANDs
                # `armed` with the physical FOV/range/SNR gates below.
                from .gnc_factories import seeker_activation_guard_ordinal

                seeker_los_config.activation_guard = seeker_activation_guard_ordinal(
                    _sov.activation_guard
                )
                seeker_los_config.activation_guard_value = (
                    float(_sov.activation_guard_value)
                    if _sov.activation_guard_value is not None
                    else float("nan")
                )
                seeker_los_config.fov_half_angle_rad = float(_sov.fov_half_angle_rad)
                seeker_los_config.min_range_m = float(_sov.min_range_m)
                seeker_los_config.max_range_m = float(_sov.max_range_m)
                seeker_los_config.nominal_snr_db = float(_sov.nominal_snr_db)
                seeker_los_config.reference_range_m = float(_sov.reference_range_m)
                seeker_los_config.range_snr_exponent = float(_sov.range_snr_exponent)
                seeker_los_config.snr_threshold_db = float(_sov.snr_threshold_db)
                # J-R7.CH8.3 — spectral / environment gate (modality + env).
                # The SAME denials the post-run report uses (IlluminatorOff /
                # Jammed / DaylightFailure — shared seeker_spectral.hpp) now gate
                # the LIVE intercept: a spectrally-blind seeker (a SARH without
                # its illuminator, an RF seeker under jamming, an optical seeker
                # at night) never locks → NavState.seeker_gated → PN coasts →
                # miss. kind string → SeekerKind index (the gate-on sentinel).
                seeker_los_config.seeker_kind = int(getattr(m13_py.seeker.SeekerKind, _sov.kind))
                seeker_los_config.illuminator_on = bool(_sov.illuminator_on)
                seeker_los_config.countermeasure = bool(_sov.countermeasure)
                seeker_los_config.sun_zenith_rad = float(_sov.sun_zenith_rad)
                seeker_los_config.daylight_zenith_max_rad = float(_sov.daylight_zenith_max_rad)
                # J-R7.CH8.4 — gimbal stabilisation gate. When is_gimballed the
                # strap-down FOV cone is superseded by the gimbal az/el travel
                # envelope (the live analogue of the report's gimbal OutOfFov).
                seeker_los_config.is_gimballed = bool(_sov.is_gimballed)
                seeker_los_config.gimbal_az_limit_rad = float(_sov.gimbal_az_limit_rad)
                seeker_los_config.gimbal_el_limit_rad = float(_sov.gimbal_el_limit_rad)
                # J-R7.CH8.5 — smoke / countermeasure obscuration gate. Build the
                # C++ SmokeInstance list from the authored screens; the live tick
                # integrates the Beer-Lambert LOS transmittance and loses lock
                # when it falls below low_transmittance_threshold (the live
                # analogue of the report's ObscuredByCountermeasure).
                if _sov.smoke_screens:
                    seeker_los_config.smoke_screens = _seeker_factory.build_smoke_instances(
                        _sov.smoke_screens
                    )
                    seeker_los_config.low_transmittance_threshold = float(
                        _sov.low_transmittance_threshold
                    )
            # J-ATH — speed-hold autothrottle. Built only when the operator
            # opted in + enabled; the runner activates it ONLY when the active
            # propulsion is air-breathing (Rule #18 — gated in C++). None ⇒ the
            # engine runs at the simulator default throttle (bit-exact legacy).
            autothrottle_cfg = None
            if req.autothrottle is not None and req.autothrottle.enabled:
                # J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03) — deadband_mach
                # is now LIVE in the C++ AutothrottleConfig + the upstream
                # PH3.4 422 gate is REMOVED. The operator's deadband flows
                # end-to-end to compute() each tick.
                autothrottle_cfg = m13_py.gnc.AutothrottleConfig()
                autothrottle_cfg.target_mach = req.autothrottle.target_mach
                autothrottle_cfg.kp = req.autothrottle.kp
                autothrottle_cfg.ki = req.autothrottle.ki
                # PH3.4 — operator-tunable throttle limits (C++ fields
                # existed since J-ATH but were never wired to the operator
                # API). AutothrottleParams uses ``float = <canonical>``
                # defaults (0.0 / 1.0), so an omitted payload field
                # arrives as the C++ canonical value ⇒ assigning it back
                # is a no-op ⇒ bit-exact pre-PH3.4 (Rule #20).
                autothrottle_cfg.throttle_min = float(req.autothrottle.throttle_min)
                autothrottle_cfg.throttle_max = float(req.autothrottle.throttle_max)
                # J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03) — deadband
                # wired through. Default 0.0 ⇒ no-op ⇒ bit-exact
                # pre-J-SIM-AUTOTHROTTLE-DEADBAND (Rule #20).
                autothrottle_cfg.deadband_mach = float(req.autothrottle.deadband_mach)

            # J-R7.CAL-WIRE-1 — IMU calibration coefficients delivered to the
            # runner's CalibratedImu. When `req.calibration_override` is
            # present, the runner replaces its identity_accel() + identity_gyro()
            # defaults with the operator-supplied accel bias + M matrix + gyro
            # bias.  Only takes effect when `imu_config` is also present (the
            # runner only builds CalibratedImu in that branch).  Rule #16
            # reach closure for the historical mock-calibrate path.
            imu_calibration_cfg = None
            if req.calibration_override is not None:
                imu_calibration_cfg = m13_py.sim.CalibrationConfig()
                imu_calibration_cfg.accel_bias = [
                    req.calibration_override.accel_bias_x_m_s2,
                    req.calibration_override.accel_bias_y_m_s2,
                    req.calibration_override.accel_bias_z_m_s2,
                ]
                # 3×3 row-major → Eigen Matrix3 (Eigen accepts a list of 3 rows).
                imu_calibration_cfg.accel_M = req.calibration_override.accel_matrix
                imu_calibration_cfg.gyro_bias = [
                    req.calibration_override.gyro_bias_x_rad_s,
                    req.calibration_override.gyro_bias_y_rad_s,
                    req.calibration_override.gyro_bias_z_rad_s,
                ]

            rate_config = None
            if req.scheduler_rates is not None:
                # J-PIPELINE.E2E.13.2 — the sim side now consumes the same
                # operator-visible scheduler rates as the board registrar.
                # allocation_rate_hz follows control_rate_hz because the
                # board allocator is invoked inside control_step.
                rate_config = m13_py.sim.RateConfig()
                rate_config.nav_rate_hz = float(req.scheduler_rates.nav_rate_hz)
                rate_config.guidance_rate_hz = float(req.scheduler_rates.guidance_rate_hz)
                rate_config.control_rate_hz = float(req.scheduler_rates.control_rate_hz)
                rate_config.allocation_rate_hz = float(req.scheduler_rates.control_rate_hz)

            try:
                # Only the physical footprint changes the trajectory. The CEP
                # success radius is an acceptance metric and must not stop the
                # vehicle early (Rule #54 name=definition).
                intercept_radius_m = _runner_intercept_radius_m(req)
                runner = m13_py.sim.ClosedLoopRunner(
                    sim=sim,
                    nav=nav,
                    guidance=guidance,
                    autopilot=autopilot,
                    allocator=allocator,
                    target=target_obj,
                    imu_config=imu_config,
                    rates=rate_config,
                    seeker_los=seeker_los_config,
                    sensor_phase_mask=sensor_phase_mask,
                    autothrottle=autothrottle_cfg,
                    imu_calibration=imu_calibration_cfg,
                    faults=sensor_faults,
                    # J-GNC-CTRL-START-DELAY (Rule #105) — the M130 launch-guard
                    # equivalent (t_ctrl). Enforced at the runner tick (the sole
                    # convergence point covering both the direct-fin and cascade
                    # output paths), NOT the autopilot factory. None ⇒ armed from
                    # t=0 (bit-exact legacy, Rule #20).
                    control_start_delay_s=(
                        req.control_params.control_start_delay_s
                        if req.control_params is not None
                        else None
                    ),
                    intercept_radius_m=intercept_radius_m,
                    ideal_guidance_tracking=ideal_guidance_tracking,
                )
                if not include_gnc_trace:
                    runner.set_trace_enabled(False)
            except ValueError as exc:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "message": "closed-loop configuration rejected",
                        "reason": f"{type(exc).__name__}: {exc}",
                    },
                ) from exc
            try:
                if cancellation_token is None:
                    runner.run()  # pure C++ tick loop (SR-CTL-TB-002)
                elif not runner.run_interruptible(cancellation_token):
                    raise _RunCancelled("simulation cancelled at tick boundary")
            except ValueError as exc:
                # Defence in depth: the typed RunRequest preflight uses the
                # same executable command-domain contract and should reject
                # every static mismatch before construction.  If a future law
                # changes its effective output dynamically, keep the C++
                # fail-loud selection error operator-visible as 422 instead of
                # leaking a server 500.  Do not relabel unrelated ValueErrors.
                reason = str(exc)
                if not any(
                    marker in reason
                    for marker in (
                        "cannot select any offered guidance alternative",
                        "incompatible guidance/control command domains",
                        "guidance input domain",
                    )
                ):
                    raise
                raise HTTPException(
                    status_code=422,
                    detail={
                        "message": "guidance/control command-domain mismatch",
                        "reason": reason,
                        "guidance_backend": req.guidance_backend,
                        "control_backend": req.control_backend,
                        "rule": "Rule #18 / Rule #84 — preflight/runtime agreement",
                        "remediation": (
                            "Choose a guidance law whose executable output contract "
                            "matches the selected controller input contract. Dynamic "
                            "Inversion requires angular_acceleration_body; IGC is a "
                            "compatible guidance source."
                        ),
                    },
                ) from exc
            except (
                m13_py.math.DegenerateQuaternionError,
                m13_py.math.DareConvergenceError,
                m13_py.math.DareInputError,
                m13_py.math.BoxQpInputError,
            ) as exc:
                # Rule #13 fail-loud: a controller whose gains drive the closed
                # loop unstable poisons the integrator — the C++ tick aborts with
                # a numerical exception (e.g. a degenerate/NaN quaternion). Pre-
                # fix this leaked as a bare HTTP 500 with a stack trace. Return a
                # structured 422 instead (mirrors the unknown-preset 404 above).
                # The dominant trigger is an optimization-based controller (lqr /
                # linear-mpc / sliding-mode-control / h-infinity) run on UNTUNED
                # default gains: those backends need a gain schedule designed for
                # THIS airframe (the catalog-recommended controller — surfaced by
                # the rule-98 advisory — stays stable on default gains).
                raise HTTPException(
                    status_code=422,
                    detail={
                        "message": "closed-loop run diverged numerically",
                        "reason": f"{type(exc).__name__}: {exc}",
                        "control_backend": req.control_backend,
                        "navigation_backend": req.navigation_backend,
                        "rule": "Rule #13 — Fail-Loud Numerical Hygiene",
                        "remediation": (
                            "The selected controller drove the vehicle state to a "
                            "non-finite value. Optimization-based controllers "
                            "(lqr / linear-mpc / sliding-mode-control / h-infinity) "
                            "require a gain schedule designed for this airframe; "
                            "with default gains they can be unstable. Use the "
                            "catalog-recommended controller, or design/load a gain "
                            "table for this airframe before running."
                        ),
                    },
                ) from exc
            terminated_on_target_intercept = bool(
                runner.terminated_on_target_intercept
            )
            gnc_trace_out = (
                [GncTraceSampleOut.from_sample(sample) for sample in runner.trace]
                if include_gnc_trace
                else None
            )
            warnings.extend(
                collect_guidance_limiting_warnings(trace=gnc_trace_out)
            )
            warnings.extend(
                collect_control_saturation_warnings(trace=gnc_trace_out)
            )
            warnings.extend(
                collect_guidance_parameter_scope_runtime_warnings(
                    trace=gnc_trace_out,
                    guidance_params=req.guidance_params,
                )
            )
            # MAJOR-2 (Zarchan Ch.2/Ch.3) — extract the closest-point-of-
            # approach miss from the runner. ``has_target`` gates provenance
            # (Rule #36): a no-target run leaves ``miss_out = None`` so the UI
            # renders the KPI as unavailable, never a fabricated constant. Each
            # field is finite-guarded so a NaN/Inf from an adversarial geometry
            # surfaces as None (unavailable), never a poisoned number.
            # @req SR-CTL-TB-MISS-001 Rule #12 Rule #36
            em = runner.engagement_miss
            if em.has_target:
                _target_reached = bool(em.target_reached)
                _target_entry_range = (
                    float(em.range_at_target_reach_m)
                    if _target_reached
                    and math.isfinite(em.range_at_target_reach_m)
                    else None
                )
                _target_reach_time = (
                    float(em.time_of_target_reach_s)
                    if _target_reached
                    and math.isfinite(em.time_of_target_reach_s)
                    else None
                )
                _miss_cpa_native = (
                    float(em.miss_distance_m)
                    if em.intercepted and math.isfinite(em.miss_distance_m)
                    else None
                )
                # Signed vertical miss (+up): positive ⇒ target above missile
                # (Zarchan Ch.3). Finite-guarded — NaN surfaces as None, never
                # a poisoned number (Rule #12/#36).
                _miss_vert = (
                    float(em.miss_vertical_m)
                    if em.intercepted and math.isfinite(em.miss_vertical_m)
                    else None
                )
                _min_range = float(em.min_range_m) if math.isfinite(em.min_range_m) else None
                _cpa_inconsistent = (
                    _miss_cpa_native is not None
                    and _min_range is not None
                    and _miss_cpa_native > _min_range + 1e-6
                )
                if _cpa_inconsistent:
                    from ._warnings import RunWarning

                    warnings.append(
                        RunWarning(
                            rule="rule-36-miss-cpa-inconsistent",
                            severity="warn",
                            message=(
                                "Native CPA miss exceeded the observed running "
                                "minimum; reporting running_min_range instead "
                                "of a contradictory intercept KPI."
                            ),
                            details={
                                "native_miss_distance_m": _miss_cpa_native,
                                "min_range_m": _min_range,
                                "basis": "miss_distance_m > min_range_m",
                            },
                        )
                    )
                _miss_cpa = None if _cpa_inconsistent else _miss_cpa_native
                _intercepted = bool(em.intercepted) and not _cpa_inconsistent
                if not _intercepted:
                    _miss_vert = None
                # MAJOR-4 — intercept-accuracy acceptance gate. The achieved
                # miss is the analytic CPA when intercepted, else the running
                # closest approach. `hit` is evaluated ONLY when a threshold
                # was supplied AND a finite miss exists — otherwise None, never
                # a fabricated verdict (Rule #36).
                _resolved_achieved = (
                    _target_entry_range
                    if _target_entry_range is not None
                    else _miss_cpa
                )
                _radius = req.success_radius_m
                _hit = (
                    bool(_resolved_achieved <= _radius)
                    if (_radius is not None and _resolved_achieved is not None)
                    else None
                )
                # J-R7.MISSION-TARGET-SIM-REACH — physical-footprint gate
                # (Stage 2.5 target.radius_m), distinct from the CEP gate above.
                # Same finite-guarded achieved miss; None when no threshold or no
                # finite miss (Rule #36 — no fabricated verdict).
                # Keep the miss-report semantics identical to the runner's
                # physical interception semantics: a non-positive radius is
                # the legacy "no physical footprint configured" sentinel,
                # not an impossible zero-size collision gate.
                _target_radius = (
                    float(req.target_radius_m)
                    if req.target_radius_m is not None
                    and req.target_radius_m > 0.0
                    else None
                )
                _physical_hit = (
                    bool(_resolved_achieved <= _target_radius)
                    if (_target_radius is not None and _resolved_achieved is not None)
                    else None
                )
                # Time-on-target uses the actual radius-entry event when the
                # runner terminated there; otherwise it retains the analytic
                # CPA time. These are distinct provenance fields on the wire.
                _cpa_time_s = (
                    float(em.time_of_cpa_s)
                    if _intercepted and math.isfinite(em.time_of_cpa_s)
                    else None
                )
                _tof_s = (
                    _target_reach_time
                    if _target_reach_time is not None
                    else _cpa_time_s
                )
                _success_tof = req.success_tof_s
                _tof_met = (
                    bool(_tof_s <= _success_tof)
                    if (_success_tof is not None and _tof_s is not None)
                    else None
                )
                miss_out = MissReport(
                    metric_kind=(
                        "target_entry"
                        if _target_reached
                        else ("cpa" if _intercepted else "running_min_range")
                    ),
                    intercepted=_intercepted,
                    miss_distance_m=(
                        _target_entry_range
                        if _target_reached
                        else (_miss_cpa if _miss_cpa is not None else _min_range)
                    ),
                    miss_vertical_m=_miss_vert,
                    time_of_cpa_s=_cpa_time_s,
                    min_range_m=_min_range,
                    target_reached=_target_reached,
                    time_of_target_reach_s=_target_reach_time,
                    range_at_target_reach_m=_target_entry_range,
                    success_radius_m=_radius,
                    hit=_hit,
                    target_radius_m=_target_radius,
                    physical_hit=_physical_hit,
                    success_tof_s=_success_tof,
                    tof_met=_tof_met,
                )
        else:
            if cancellation_token is None:
                sim.run()
            elif not sim.run_interruptible(cancellation_token):
                raise _RunCancelled("simulation cancelled at tick boundary")

        _perf_simulated_at = time.perf_counter()
        hist = [
            _snapshot_with_ground_surface_kind(
                SnapshotOut.from_snap(s),
                ground_surface_kind,
            )
            for s in sim.history
        ]
        # GEODETIC_TARGET_ECEF §6 (item 10) — dual-frame history (NED + geodetic).
        _attach_geodetic_history(
            hist,
            req.launch_latitude_deg,
            req.launch_longitude_deg,
            req.launch_altitude_hae_m,
        )
        _perf_history_ready_at = time.perf_counter()
        # J-R7.RULE51.1/2 — D1-B + D1-C closure (Rule #51 KPI truth-source).
        # Peak altitude / Q / g-load now come from the C++ Simulator's tick-rate
        # accumulators (Simulator::peak_geofence_altitude_m / peak_q_pa /
        # peak_g_load), NOT from the subsampled ``hist`` snapshots. The
        # pre-fix path used ``max((s.altitude for s in hist), default=0.0)``,
        # which lost a 0.05 s peak transient when ``history_min_dt > 0.05``
        # — a structural-limit breach in the boost-coast handover could
        # then silently sign as PASS. The tick-rate accumulators run every
        # ~10 ms regardless of how coarse the history sampling is.
        #
        # ``peak_geofence_altitude_m`` is a misnomer: the C++ tracker
        # populates it for EVERY run (not just when a geofence limit is
        # configured) — the name reflects the geofence evaluation it also
        # supports, but the peak itself is always-on truth.
        # @req SR-CONS-ENVELOPE-001 SR-CONS-GLOAD-001 Rule #51 Rule #36
        peak_alt = float(sim.peak_geofence_altitude_m)
        peak_q_pa_truth = float(sim.peak_q_pa)
        peak_lateral_g_truth = float(sim.peak_g_load)

        # J-R7.71 — open-loop ballistic impact-vs-aim KPI (Rule #16 F12
        # closure for the Page 2.4 deep-inspection finding). The closed-loop
        # branch above already set ``miss_out`` from the runner CPA when a
        # guided regime carried a target; here, a genuinely UNGUIDED ballistic
        # run that still carries a fixed aim point gets a ground-impact-vs-aim
        # CEP computed from the REAL descent (``hist``) so the operator's
        # Stage 2.4 target finally yields an accuracy metric instead of a
        # blank. Guarded so it never overrides a CPA and only fires with an
        # engagement target; honest ``None`` (→ UI "—") when the rocket never
        # returns through the aim altitude (Rule #36 — no fabricated impact).
        # @req SR-GUI-BALLISTIC-MISS-001 Rule #16 Rule #36
        if miss_out is None and req.target_pose is not None:
            miss_out = compute_ballistic_impact_miss(
                hist,
                req.target_pose,
                req.success_radius_m,
                target_radius_m=req.target_radius_m,
                success_tof_s=req.success_tof_s,
            )

        # R3.8.8 — populate the ablation readout from the active simulator
        # authority. For a per-stage run this includes the exact stage,
        # material, radius, and thickness that produced the final state;
        # no root-request value is substituted. @req SR-AER-ABL-003
        ablation_out = _active_ablation_report(sim=sim, req=req)

        # R3.8.9 — emit the spin readout only when stabilization_mode
        # was ``spin``. The Simulator exposes ``spin_omega_rad_s`` and
        # ``spin_stability_factor_sg`` as live accessors; we capture
        # the end-of-run values here. @req SR-AER-SPIN-005
        spin_out = None
        if req.stabilization_mode == "spin":
            initial = req.initial_spin_rate_rad_s
            final = float(sim.spin_omega_rad_s)
            decay_fraction = 0.0 if initial <= 0.0 else max(0.0, 1.0 - final / initial)
            spin_out = SpinReport(
                initial_spin_rate_rad_s=initial,
                final_spin_rate_rad_s=final,
                final_stability_factor_sg=float(sim.spin_stability_factor_sg),
                decay_fraction=decay_fraction,
            )

        # R3.x — Wind + G-load reports. Wind is None on legacy runs;
        # g-load is always populated (peak is informative even when
        # the envelope check is disabled).
        # @req SR-AER-WIND-001 SR-CONS-GLOAD-001
        wind_out = _wind_report(
            sim=sim,
            nodes_supplied=(len(req.wind_profile) if req.wind_profile else 0),
            steady_wind_ned=req.wind_ned,
        )
        # J-ENV-MSIS — sealed provenance of the empirical-atmosphere profile
        # used (None on legacy ISA runs). Rule #36/#88 disclosure.
        atmosphere_prov_out = _atmosphere_provenance_report(req)
        gload_out = _gload_report(sim=sim, g_load_max=req.g_load_max)
        # Structural-envelope + geofence qualification telemetry.
        # @req SR-CONS-ENVELOPE-001
        envelope_out = _envelope_report(sim=sim, req=req)

        # J-R7.RULE51.3 + J-GNC-IMPACT-CLASSIFY — honest end-of-run
        # discriminator (Rule #36 output-provenance, Rule #51.3, Rule #15).
        # Delegated to the shared `_classify_impact_kind` helper (Rule #23) so
        # the REST and WS paths cannot drift (Rule #61). The helper detects a
        # ground return from GROUND TRUTH (flew, then last altitude ≤ ground
        # band, under stop_on_ground_impact) — NOT solely FlightPhase==Impact —
        # so a low-apogee lob that returns to the ground while still in
        # CoastAscent is no longer mislabelled 'horizon' with a bogus "raise
        # the simulation horizon" advisory.
        #
        # Position is the last simulated state — for ground_impact ~zero
        # altitude; for failed the last trustworthy altitude; for horizon
        # whichever altitude the vehicle held at ``duration``. NEVER clamped —
        # sea-skim regimes (Rule #16) keep their sign. @req SR-DSN-IMPACT-EVENT-001
        _last_snap = hist[-1] if hist else None
        _impact_kind, _impact_reason = _classify_impact_kind(
            final_phase=int(sim.flight_phase),
            last_altitude_m=_ground_clearance_or_relative_altitude(_last_snap),
            peak_altitude_m=float(sim.peak_geofence_altitude_m),
            stop_on_ground_impact=bool(req.stop_on_ground_impact),
            simulation_failure_reason=(
                _DIVERGENCE_REASONS[int(sim.divergence_reason)]
                if bool(sim.divergence_detected)
                and (req.strict_physics_check or int(sim.divergence_reason) == 1)
                and 0 <= int(sim.divergence_reason) < len(_DIVERGENCE_REASONS)
                else None
            ),
            target_intercept=terminated_on_target_intercept,
            navigation_failure_reason=(
                f"navigation_failed:{int(runner.navigation_failure_reason)}"
                if runner is not None and bool(runner.navigation_failed)
                else None
            ),
        )
        # Lat/lon are emitted client-side (the run reports body-NED
        # positions, the wizard owns the launch anchor). Carry altitude
        # in metres straight from the final snapshot (unclamped) so the
        # frontend can decide whether to render below the geoid for
        # sea-skim. @req SR-DSN-IMPACT-EVENT-001
        impact_event_out = ImpactEvent(
            kind=_impact_kind,
            t_s=float(sim.time),
            altitude_m=float(_last_snap.altitude) if _last_snap else 0.0,
            geodetic_altitude_hae_m=(
                _last_snap.geodetic_altitude_m if _last_snap else None
            ),
            ground_clearance_m=(
                _last_snap.ground_clearance_m if _last_snap else None
            ),
            ground_surface_kind=ground_surface_kind,
            reason=_impact_reason,
        )

        # J-AER-OVR — Always populate AeroReport. Echoes which aero path
        # the simulator actually consumed (override / catalog_csv /
        # synthetic), so the wizard can render an audit block confirming
        # the user's CSV upload + CA-multiplier selections were honoured.
        # @req SR-AER-OVR-001 SR-AER-CAM-001
        #
        # J-R-AERO-1-WIRE (2026-06-02) — also harvest the aero envelope-
        # exceeded counter from the simulator. The counter increments every
        # tick the C++ aero model clamped at the table edge silently
        # (mach_raw > mach_max AND apply_high_mach_correction == false).
        # Pre-WIRE the counter existed but never reached the wire; now it
        # flows through AeroReport.envelope_exceeded_count → mapRunResponse
        # → Page42Verify banner (Rule #16 runtime reach + Rule #36 output
        # provenance + Rule #13 fail-loud via the warnings collector below).
        # Defensive read: any of the sim accessors may be absent on legacy
        # pybind builds — fall back to (0, None) without breaking the run.
        try:
            _aero_env_count = int(sim.aero_envelope_exceeded_count)
        except (AttributeError, TypeError, ValueError):
            _aero_env_count = 0
        _aero_mach_max: Optional[float] = None
        if aero_source.source == "override" and aero_source.grid_mach_count > 0:
            # For overrides we know the axis was passed in; the sim doesn't
            # store the Mach max directly on a separate accessor, but the
            # grid count is what the operator uploaded.
            _aero_mach_max = None  # let UI fall back to the catalog default
        aero_out = AeroReport(
            source=aero_source.source,
            grid_mach_count=aero_source.grid_mach_count,
            grid_alpha_count=aero_source.grid_alpha_count,
            csv_path=aero_source.csv_path,
            override_filename=aero_source.override_filename,
            user_ca_multiplier=aero_source.user_ca_multiplier,
            envelope_exceeded_count=_aero_env_count,
            grid_mach_max=_aero_mach_max,
            # J-ACCELCAP-MIXMATRIX — echo the run-consumed fin control
            # effectiveness so the wizard's mixing-matrix card renders the
            # ACTUAL per-radian slopes + reference dims the FinAllocator
            # inverse-mixer was matched to (Rule #36 output provenance — the
            # numbers come from the run's own AeroSourceReport). All None/False
            # on synthetic / 3-D / missing fin tables (fins were inert anyway).
            fin_control_live=bool(getattr(aero_source, "fin_control_live", False)),
            fin_drag_live=(
                getattr(aero_source, "fin_drag_source", "default_none")
                == "catalog"
            ),
            fin_hinge_moment_live=bool(
                getattr(aero_source, "fin_ch_d_grid_present", False)
            ),
            fin_drag_mach_count=int(
                getattr(aero_source, "fin_drag_mach_count", 0)
            ),
            fin_drag_delta_count=int(
                getattr(aero_source, "fin_drag_delta_count", 0)
            ),
            fin_cm_delta_per_rad=getattr(aero_source, "fin_cm_delta_per_rad", None),
            fin_cn_delta_per_rad=getattr(aero_source, "fin_cn_delta_per_rad", None),
            fin_yaw_moment_delta_per_rad=getattr(
                aero_source, "fin_yaw_moment_delta_per_rad", None
            ),
            fin_cl_delta_per_rad=getattr(aero_source, "fin_roll_ctrl_slope_per_rad", None),
            s_ref_m2=getattr(aero_source, "s_ref_m2", None),
            d_ref_m=getattr(aero_source, "d_ref_m", None),
        )

        # J-R-AERO-1-WIRE (F-AERO-1 follow-up) — post-run envelope-exceeded
        # advisory. Severity is `error` so strict_physics_check escalates
        # to HTTP 422; sandbox default keeps the run + ships the banner in
        # `response.warnings[]` for the wizard's Page42Verify card.
        # Defensive: if the `_warnings` import lookup failed for any reason
        # we degrade silently (Rule #13 — diagnostics never break the run).
        try:
            from ._warnings import collect_aero_envelope_warnings as _collect_aero_env

            _aero_env_warnings = _collect_aero_env(
                envelope_exceeded_count=_aero_env_count,
                grid_mach_max=_aero_mach_max,
                # J-HMA-ATTR-FIX — the RunRequest field is
                # ``enable_high_mach_corrections`` (app.py:1496 forwards it as
                # the C++ ``apply_high_mach_correction``). The previous
                # ``getattr(req, "apply_high_mach_correction", ...)`` read a
                # non-existent attribute, so this suppression was always False
                # (dead code). When the correction is on the edge-clamp is
                # replaced by the Newtonian blend above the table, so the
                # silent-clamp warning is correctly suppressed.
                high_mach_correction_enabled=bool(req.enable_high_mach_corrections),
            )
            if _aero_env_warnings:
                warnings.extend(_aero_env_warnings)
                # Re-run the strict-mode escalation on the new warning(s).
                # Pre-run warnings already went through `maybe_raise_on_strict`
                # at the top of run_sim; this second call handles the post-
                # run additions. Sandbox path is a no-op.
                from ._warnings import maybe_raise_on_strict as _maybe_strict

                _maybe_strict(_aero_env_warnings, strict=req.strict_physics_check)
        except (ImportError, AttributeError, TypeError) as _diag_err:
            # Rule #13: even a fail-loud helper failing must not silently
            # poison the response. Log a structured diagnostic (Rule #33)
            # and continue — the operator still gets the count on
            # `aero.envelope_exceeded_count`, just without the dedicated
            # warning surface.
            logger.warning(
                "J-R-AERO-1-WIRE collector unavailable: %s",
                type(_diag_err).__name__,
            )

        # J-GNC-DIVERGENCE-GUARD — post-run controller-divergence advisory.
        # A non-finite / non-physical peak lateral g is the fingerprint of a
        # controller whose untuned default gains diverged (the dominant case:
        # lqr / linear-mpc / sliding-mode-control / h-infinity without a
        # designed gain schedule). Pre-fix this shipped as HTTP 200 with an
        # absurd KPI (e.g. 1e14 g) straight to the operator (Rule #36). The
        # extreme cases that fail the C++ tick are caught at runner.run()
        # above (→ 422); this catches the finite-but-non-physical survivors.
        # Error severity → visible banner in sandbox, HTTP 422 under strict.
        try:
            from ._warnings import collect_divergence_warnings as _collect_div

            _div_warnings = _collect_div(
                peak_lateral_g=peak_lateral_g_truth,
                control_backend=req.control_backend,
            )
            if _div_warnings:
                warnings.extend(_div_warnings)
                from ._warnings import maybe_raise_on_strict as _maybe_strict_div

                _maybe_strict_div(_div_warnings, strict=req.strict_physics_check)
        except (ImportError, AttributeError, TypeError) as _div_err:
            logger.warning(
                "J-GNC-DIVERGENCE-GUARD collector unavailable: %s",
                type(_div_err).__name__,
            )

        # J-DIVERGE (root-cause fix) — post-run output-plausibility advisory.
        # When the C++ guard detects a non-physical OUTPUT (NaN/Inf
        # state, q̄ > 10 MPa, or lateral load > 100 g), surface an explicit
        # error-severity banner so the operator never silently reads the
        # fabricated apogee / max-Q as a real measurement. Pairs with the
        # ``reliable=False`` flag below (which blanks the KPIs to "—").
        try:
            from ._warnings import (
                collect_output_divergence_warnings as _collect_outdiv,
            )

            _outdiv_warnings = _collect_outdiv(
                divergence_detected=bool(sim.divergence_detected),
                divergence_reason=int(sim.divergence_reason),
            )
            if _outdiv_warnings:
                warnings.extend(_outdiv_warnings)
                from ._warnings import maybe_raise_on_strict as _maybe_strict_od

                _maybe_strict_od(_outdiv_warnings, strict=req.strict_physics_check)
        except (ImportError, AttributeError, TypeError) as _od_err:
            logger.warning(
                "J-DIVERGE output-divergence collector unavailable: %s",
                type(_od_err).__name__,
            )

        # A navigation failure is independent of numerical physics divergence:
        # the simulator state can remain perfectly finite because the runner
        # deliberately stops *before* the next physics step.  Surface it as a
        # distinct error so a truncated run cannot look successful.
        try:
            from ._warnings import (
                collect_navigation_failure_warnings as _collect_nav_failure,
                maybe_raise_on_strict as _maybe_strict_nav,
            )

            _nav_failure_warnings = _collect_nav_failure(
                navigation_failed=bool(
                    runner is not None and runner.navigation_failed
                ),
                failure_reason=(
                    int(runner.navigation_failure_reason)
                    if runner is not None
                    else 0
                ),
            )
            if _nav_failure_warnings:
                warnings.extend(_nav_failure_warnings)
                _maybe_strict_nav(
                    _nav_failure_warnings,
                    strict=req.strict_physics_check,
                )

            from ._warnings import (
                collect_navigation_degradation_warnings as _collect_nav_degraded,
            )

            _nav_degraded_warnings = _collect_nav_degraded(
                trace=(gnc_trace_out or [])
            )
            if _nav_degraded_warnings:
                warnings.extend(_nav_degraded_warnings)
                _maybe_strict_nav(
                    _nav_degraded_warnings,
                    strict=req.strict_physics_check,
                )
        except (ImportError, AttributeError, TypeError, ValueError) as _nav_err:
            logger.warning(
                "J-NAV-FAIL-CLOSED collector unavailable: %s",
                type(_nav_err).__name__,
            )

        # J-R3.7.4 / Rule #36 — expose every non-solid propulsion source,
        # regardless of whether it came from an explicit request override or
        # from the vehicle catalog.  Testing only ``req.propulsion_override``
        # hid the catalog-owned LRASM turbofan and made the response claim no
        # propulsion details even though a live air-breathing engine ran.
        # Legacy solid-curve runs still return ``None`` so the wizard keeps
        # its historical compact presentation.
        # @req SR-PROP-WIRE-001 SR-PROP-WIRE-002
        propulsion_out = None
        if propulsion_source.kind != "solid":
            propulsion_out = PropulsionReport(
                kind=propulsion_source.kind,
                burn_time_s=propulsion_source.burn_time_s,
                total_impulse_Ns=propulsion_source.total_impulse_Ns,
                avg_thrust_sl_N=propulsion_source.avg_thrust_sl_N,
                avg_isp_s=propulsion_source.avg_isp_s,
                nozzle_exit_area_m2=propulsion_source.nozzle_exit_area_m2,
                propellant_consumed_kg=propulsion_source.propellant_consumed_kg,
                propellant_initial_kg=propulsion_source.propellant_initial_kg,
                reached_steady_state=propulsion_source.reached_steady_state,
                burned_to_grain_outer=propulsion_source.burned_to_grain_outer,
                used_throttle_profile=propulsion_source.used_throttle_profile,
                profile_waypoints=propulsion_source.profile_waypoints,
                min_throttle_commanded=propulsion_source.min_throttle_commanded,
                max_throttle_commanded=propulsion_source.max_throttle_commanded,
                cutoff_below_min_throttle_count=propulsion_source.cutoff_below_min_throttle_count,
            )

        # J-R3.6.6 — Seeker post-run analysis. When the wizard supplied a
        # `seeker_override` + `target_pose`, walk `sim.history` offline
        # and emit a SeekerReport. On every legacy run this stays None
        # so the wizard can hide the panel. The RunRequest validator
        # already guaranteed that target_pose is non-None when
        # seeker_override is set (see schemas.py `_seeker_requires_target`).
        # @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003
        seeker_out = None
        if req.seeker_override is not None and req.target_pose is not None:
            try:
                sov = req.seeker_override
                spec = _seeker_factory.build_seeker_spec(
                    kind=sov.kind,
                    fov_half_angle_rad=sov.fov_half_angle_rad,
                    boresight_az_rad=sov.boresight_az_rad,
                    boresight_el_rad=sov.boresight_el_rad,
                    min_range_m=sov.min_range_m,
                    max_range_m=sov.max_range_m,
                    snr_threshold_db=sov.snr_threshold_db,
                    snr_saturation_db=sov.snr_saturation_db,
                    reference_range_m=sov.reference_range_m,
                    nominal_snr_db=sov.nominal_snr_db,
                    range_snr_exponent=sov.range_snr_exponent,
                    arw_sigma_rad=sov.arw_sigma_rad,
                    bias_sigma_rad=sov.bias_sigma_rad,
                    daylight_zenith_max_rad=sov.daylight_zenith_max_rad,
                    # J-R7.CH8.4 — enable the post-run gimbal envelope gate so
                    # the report's lock count agrees with the live intercept.
                    is_gimballed=sov.is_gimballed,
                    gimbal_az_limit_rad=sov.gimbal_az_limit_rad,
                    gimbal_el_limit_rad=sov.gimbal_el_limit_rad,
                )
            except ValueError as exc:
                # Any invariant the Pydantic layer somehow skipped
                # (e.g. manual client bypass) surfaces as a clean 422.
                raise HTTPException(status_code=422, detail=str(exc))
            tp = req.target_pose
            target_ned = tuple(tp.position_ned)

            # ── J-R11.8.2-SWAP batch #5 — derive new kwargs for
            # compute_extensions when upstream data is available. ──
            # J-R7.CH8.4 — the gimbal GATE (measure() spec.is_gimballed +
            # gimbal.dynamics.angle_limit_rad, set by build_seeker_spec) is what
            # makes the post-run report's lock count reflect the gimbal envelope.
            # The gimbal TELEMETRY (step_gimbal slew/settling) is a SEPARATE
            # path whose pybind signature is a pre-existing follow-up — leave it
            # off (gimbal_spec=None) so the report stays crash-free; the gate is
            # independent of the telemetry.
            _gimbal_spec = None
            _initial_gimbal_state = None

            _target_los_history = None
            try:
                import math as _math

                _los_pairs = []
                for _snap in sim.history:
                    _dx = target_ned[0] - float(_snap.pos_ned[0])
                    _dy = target_ned[1] - float(_snap.pos_ned[1])
                    _dz = target_ned[2] - float(_snap.pos_ned[2])
                    _r = (_dx * _dx + _dy * _dy + _dz * _dz) ** 0.5
                    if _r < 1e-6:
                        continue
                    _az = _math.atan2(_dy / _r, _dx / _r)
                    _el = _math.atan2(
                        -_dz / _r,
                        ((_dx / _r) ** 2 + (_dy / _r) ** 2) ** 0.5,
                    )
                    _los_pairs.append((_az, _el))
                if len(_los_pairs) >= 2:
                    _target_los_history = _los_pairs
            except Exception:
                logger.exception("LOS history computation failed")
                _target_los_history = None

            summary = _seeker_factory.simulate_seeker_trace(
                spec,
                sim.history,
                target_position_ned=target_ned,
                target_velocity_ned=tuple(tp.velocity_ned),
                target_moving=tp.moving,
                sun_zenith_rad=sov.sun_zenith_rad,
                illuminator_on=sov.illuminator_on,
                countermeasure=sov.countermeasure,
                gimbal_spec=_gimbal_spec,
                initial_gimbal_state=_initial_gimbal_state,
                target_los_history=_target_los_history,
                scene_database=None,
                live_image=None,
                # J-R7.CH8.5 — enable the post-run smoke obscuration gate on the
                # SAME deployed screens the live tick integrates (Rule #23).
                smoke_screens=_seeker_factory.build_smoke_instances(sov.smoke_screens),
            )
            seeker_out = SeekerReport(
                kind=summary.kind,
                measurements_total=summary.measurements_total,
                locked_ticks=summary.locked_ticks,
                lock_acquired_time_s=summary.lock_acquired_time_s,
                lock_lost_time_s=summary.lock_lost_time_s,
                lock_duration_s=summary.lock_duration_s,
                max_range_during_lock_m=summary.max_range_during_lock_m,
                min_range_during_lock_m=summary.min_range_during_lock_m,
                peak_snr_db=summary.peak_snr_db,
                final_snr_db=summary.final_snr_db,
                final_los_rate_dps_norm=summary.final_los_rate_dps_norm,
                lost_of_lock_count=summary.lost_of_lock_count,
                primary_fail_reason=summary.primary_fail_reason,
                target_position_ned=list(summary.target_position_ned),
                target_velocity_ned=list(summary.target_velocity_ned),
                # J-R11.8.2 — Extended physics metrics (all Optional;
                # stay None on legacy runs so the Stage 4 panel hides
                # every R11.x section).
                per_band_snr_db=summary.per_band_snr_db,
                psf_fwhm_arcsec=summary.psf_fwhm_arcsec,
                detector_noise_floor_dn=summary.detector_noise_floor_dn,
                atmospheric_attenuation_db=summary.atmospheric_attenuation_db,
                weather_condition=summary.weather_condition,
                background_snr_mean_db=summary.background_snr_mean_db,
                scene_type=summary.scene_type,
                gimbal_settling_time_s=summary.gimbal_settling_time_s,
                gimbal_slew_saturation_events=summary.gimbal_slew_saturation_events,
                gimbal_max_los_rate_dps=summary.gimbal_max_los_rate_dps,
                countermeasure_events=summary.countermeasure_events,
                dsmac_correlation_peak=summary.dsmac_correlation_peak,
                dsmac_position_fix_m=summary.dsmac_position_fix_m,
            )

            # J-R7.CH7.SEEKER-REACH — disclose that the seeker FOV/range/SNR/lock
            # is a POST-RUN audit and does NOT gate the live guidance (Rule
            # #16/#36): a "never locked / OutOfRange" report next to a successful
            # intercept would otherwise mislead. Post-run (needs the report).
            # @req SR-SEE-WIRE-001 Rule #16 Rule #36
            warnings.extend(
                collect_seeker_acquisition_reach_warnings(
                    seeker_report_present=True,
                    locked_ticks=summary.locked_ticks,
                    measurements_total=summary.measurements_total,
                    primary_fail_reason=summary.primary_fail_reason,
                    hit=_hit,
                )
            )

        # J-R3.6.7 — Cold-gas RCS report. Populated only when
        # ``rcs_override`` was set (i.e. the simulator carries a live
        # ColdGasRcsModel) so the wizard hides the panel on legacy runs.
        #
        # The summary is extracted AFTER ``sim.run()``/``runner.run()``
        # finishes — at that point ``rcs_model.state`` reflects every
        # firing pulse the allocator latched + the live tank depletion.
        #
        # @req SR-RCS-WIRE-003
        rcs_out = None
        if req.rcs_override is not None and sim.has_rcs_model:
            summary = _rcs_factory.extract_rcs_summary(
                model=sim.rcs_model,
                initial_propellant_kg=(req.rcs_override.initial_propellant_mass_kg),
                initial_pressure_Pa=(req.rcs_override.config.regulator_pressure_Pa),
            )
            rcs_out = RcsReport(
                n_thrusters=summary.n_thrusters,
                firing_counts=summary.firing_counts,
                total_firings=summary.total_firings,
                initial_propellant_kg=summary.initial_propellant_kg,
                final_propellant_kg=summary.final_propellant_kg,
                propellant_consumed_kg=summary.propellant_consumed_kg,
                propellant_fraction_remaining=(summary.propellant_fraction_remaining),
                final_tank_pressure_Pa=summary.final_tank_pressure_Pa,
                initial_tank_pressure_Pa=summary.initial_tank_pressure_Pa,
                tank_pressure_ratio=summary.tank_pressure_ratio,
                cumulative_impulse_Ns=summary.cumulative_impulse_Ns,
                verdict=summary.verdict,
                most_active_thruster=summary.most_active_thruster,
                thruster_utilization=summary.thruster_utilization,
                final_force_magnitude_N=summary.final_force_magnitude_N,
                final_moment_magnitude_Nm=summary.final_moment_magnitude_Nm,
            )

        # J-R7.68 — Rule #17 acceptance metrics (8 canonical Jackson §VII).
        # Computed for the active controller; None for open-loop runs or
        # controllers without a wired loop model (Rule #16/#36 — no fabricated
        # metrics). See acceptance.compute_acceptance_report.
        if include_control_acceptance:
            _perf_acceptance_started_at = time.perf_counter()
            # The composite computes the six canonical time-domain metrics and
            # the vehicle-trajectory GM/PM without first running (and then
            # discarding) the multi-million-evaluation canonical margin sweep.
            acceptance_out = compute_vehicle_trajectory_acceptance(
                eff_control,
                preset_id=req.preset if isinstance(req.preset, str) else None,
                control_params=req.control_params,
                hist=hist,
            )
            _perf_acceptance_finished_at = time.perf_counter()
        else:
            _perf_acceptance_started_at = time.perf_counter()
            _perf_acceptance_finished_at = _perf_acceptance_started_at

        # J-R7.62 — Rule #17 launcher release diagnostics (Page 2.3 Rule #31 L7
        # closure). Read the 4 launch-phase scalars (exit velocity + tip-off
        # rate + dispersion CEP + release time) off the same `sim` both run
        # branches drove. None unless a non-free_body launcher was attached AND
        # released (Rule #36 — honest "unavailable", never a fabricated zero).
        # Controller-independent, so a ballistic TEL launch surfaces tip-off too.
        launcher_out = launcher_release_metrics(sim)

        # R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed success gate.
        # The achieved terminal speed is ‖vel_ned‖ at the final simulated state
        # (ground impact / end of run) — a real backend value from the same
        # `hist` the response carries, never fabricated. The block is populated
        # only when the operator requested a threshold (>0); otherwise None so
        # the wizard shows "—" (Rule #36). Informational like miss.hit — it
        # does not change the run or the signable verdict status.
        success_out: Optional[SuccessReport] = None
        _min_term_v = req.min_terminal_velocity_mps
        if _min_term_v is not None and _min_term_v > 0.0:
            _term_v: Optional[float] = None
            if hist:
                _vn = hist[-1].vel_ned
                _sp = math.sqrt(sum(c * c for c in _vn))
                if math.isfinite(_sp):
                    _term_v = float(_sp)
            success_out = SuccessReport(
                min_terminal_velocity_mps=float(_min_term_v),
                terminal_velocity_mps=_term_v,
                terminal_velocity_met=(
                    bool(_term_v >= _min_term_v) if _term_v is not None else None
                ),
            )

        # J-DIVERGE (root-cause fix) — flag the result unreliable (and blank the
        # KPIs to "—" in the wizard) when the C++ guard detects a non-
        # physical output. A healthy run stays reliable.
        _reliable, _unreliable_reason = _reliability_from_sim(
            sim=sim, runner=runner
        )
        # J-GNC-FP (plan §5.5) — compact effective-guidance-program summary
        # reduced from the authored program + the per-tick closed-loop trace.
        # None on open-loop / no-guidance runs (Rule #36). `eff_guidance` is the
        # effective single law (explicit or regime-derived) used only as the
        # single_law_default fallback when no program was authored.
        from ._guidance_effective import build_guidance_program_effective

        guidance_program_effective_out = build_guidance_program_effective(
            request_program=req.guidance_program,
            trace=gnc_trace_out,
            guidance_backend=eff_guidance,
            request=req,
        )
        from .fault_reporting import build_fault_injection_report

        fault_injection_out = build_fault_injection_report(
            req,
            sim=sim,
            runner=runner,
            history=hist,
            propulsion_burn_time_s=(
                float(propulsion_source.burn_time_s)
                if propulsion_source is not None
                and getattr(propulsion_source, "burn_time_s", None) is not None
                else None
            ),
        )
        if (
            reference_trajectory
            ._active_firing_inertial_translation_diagnostic_heading_rad()
            is not None
        ):
            reference_trajectory._record_firing_inertial_translation_diagnostic_release(
                observed=bool(
                    sim._firing_inertial_translation_release_memory_observed
                ),
                exact=bool(
                    sim._firing_inertial_translation_release_memory_exact
                ),
            )
        _perf_response_started_at = time.perf_counter()
        response = RunResponse(
            preset=req.preset,
            strict_physics_check=req.strict_physics_check,
            duration=req.duration,
            steps=len(hist),
            final_time=sim.time,
            max_altitude=peak_alt,
            reliable=_reliable,
            unreliable_reason=_unreliable_reason,
            flight_phase_final=sim.flight_phase,
            # J-R7.RULE51.1/2/3 — D1-B/C/D closure. Backend full-rate truth
            # for the sign-off KPIs + honest end-of-run discriminator.
            peak_q_pa=peak_q_pa_truth,
            peak_lateral_g=peak_lateral_g_truth,
            impact_event=impact_event_out,
            launch_geodetic_at_run=(
                GeodeticLaunchOrigin(
                    lat_deg=req.launch_latitude_deg,
                    lon_deg=req.launch_longitude_deg,
                    altitude_msl_m=req.launch_altitude_m,
                    altitude_hae_m=req.launch_altitude_hae_m,
                )
                if req.launch_latitude_deg is not None
                and req.launch_longitude_deg is not None
                and req.launch_altitude_hae_m is not None
                else None
            ),
            target_geodetic_at_run=req.target_geodetic,
            target_pose_at_run=req.target_pose,
            history=hist,
            trajectory=hist,
            gnc_trace=gnc_trace_out,
            # J-GNC-UI-05 §5.9 — backend-derived subsystem health chain from
            # the authoritative closed-loop trace (Rule #3). Open-loop runs
            # (gnc_trace_out None) yield six 'unavailable' nodes (Rule #36).
            subsystem_health=derive_subsystem_health(
                gnc_trace_out,
                actuator_realization=_gnc_execution.actuator_realization,
            ),
            guidance_reference_package=req.guidance_reference_package,
            # J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3, Rule #73/#89) —
            # execution-derived reserve identity from the runner trace (None on
            # non-fused runs). Fails fail-closed if the reserve core never owned
            # the fins, so a result cannot claim a reserve run that never ran.
            # `guidance` is the executed FusedGnc instance — its name +
            # execution_contract() are read back as the §4.4 attestation.
            frg_execution=build_frg_execution(req, runner, guidance),
            # J-GNC-FP (plan §5.5) — effective-program summary (None on
            # open-loop / no-guidance runs). Passed as a plain dict so
            # Pydantic reconstructs the nested model, avoiding any
            # model-identity drift between import sites.
            guidance_program_effective=(
                guidance_program_effective_out.model_dump()
                if guidance_program_effective_out is not None
                else None
            ),
            ablation=ablation_out,
            spin=spin_out,
            wind=wind_out,
            atmosphere_provenance=atmosphere_prov_out,
            g_load=gload_out,
            envelope=envelope_out,
            aero=aero_out,
            propulsion=propulsion_out,
            seeker=seeker_out,
            rcs=rcs_out,
            # J-R7.68 — Rule #17 acceptance metrics (None when N/A, Rule #36).
            acceptance=acceptance_out,
            # J-R7.62 — Rule #17 launcher release sidecar (None when no
            # launcher attached / released, Rule #36). Page 2.3 L7 closure.
            # Passed as a dict so Pydantic reconstructs the nested model,
            # avoiding any model-identity drift between import sites.
            launcher=(
                launcher_out.model_dump()
                if launcher_out is not None
                else None
            ),
            # MAJOR-2 (Zarchan Ch.2/Ch.3) — closest-approach miss. None on
            # open-loop / no-target runs (UI shows unavailable, Rule #36).
            miss=miss_out,
            # R7.PAGE29-REACH (Rule #16 F12) — Stage 2.8 terminal-speed gate.
            # None unless a min_terminal_velocity_mps threshold was requested.
            success=success_out,
            # J-R7.34.5 — Sandbox Mode advisories collected at the top
            # of run_sim (Rule #18 + Rule #32). Empty on healthy runs.
            warnings=warnings,
            fault_injection=fault_injection_out,
            # J-R7.RULE73.1 — Rule #73 SG-9 closure. Run identity captured
            # at the API boundary (canonical-JSON SHA-256 + echoed draft
            # versions + capture timestamp). The wizard's
            # `useSimStore.lastRunSnapshot` reads this and compares
            # `vehicle_draft_version` against `useVehicleStore.serverVersion`
            # to render the stale-run banner when the operator edits
            # between POST and result display.
            run_snapshot=_run_snapshot,
            # J-CWE-PHASE7-CALIBRATION-ECHO — echo the applied calibration
            # so the operator can verify end-to-end (Rule #36).
            calibration_echo=req.calibration_override,
        )
        _perf_finished_at = time.perf_counter()
        logger.info(
            "run timing preset=%s prepare_build=%.3fs simulate=%.3fs "
            "history=%.3fs sidecars_before_acceptance=%.3fs acceptance=%.3fs "
            "sidecars_after_acceptance=%.3fs response_model=%.3fs total=%.3fs "
            "history_rows=%d trace_rows=%d",
            req.preset,
            _perf_simulator_ready_at - _perf_started_at,
            _perf_simulated_at - _perf_simulator_ready_at,
            _perf_history_ready_at - _perf_simulated_at,
            _perf_acceptance_started_at - _perf_history_ready_at,
            _perf_acceptance_finished_at - _perf_acceptance_started_at,
            _perf_response_started_at - _perf_acceptance_finished_at,
            _perf_finished_at - _perf_response_started_at,
            _perf_finished_at - _perf_started_at,
            len(hist),
            len(gnc_trace_out or []),
        )
        return response

    def _execute_run_sim(
        req: RunRequest,
        *,
        ideal_guidance_tracking: bool = False,
        include_control_acceptance: bool = True,
        cancellation_token=None,
        include_gnc_trace: bool = True,
        rk4_continuous_substeps: int = 1,
        reference_gravity_model: Optional[str] = None,
        reference_stage_separation_compatibility: Optional[
            Dict[str, Any]
        ] = None,
        reference_compatibility_authorized: bool = False,
        resolved_request: Optional[ResolvedRunRequest] = None,
    ) -> RunResponse:
        """Execute under one request-scoped catalog authority.

        Catalog-aware warning collectors, preset helpers, and simulator
        construction all see the same sealed sign-time bytes.  ContextVar
        scoping in ``rockets.request_catalog_root`` keeps concurrent signed
        and sandbox requests isolated.
        """

        resolved = resolved_request or resolve_run_request(req)
        with materialized_catalog_root(resolved) as catalog_root:
            with rockets.request_catalog_root(catalog_root):
                return _execute_run_sim_core(
                    resolved.request,
                    ideal_guidance_tracking=ideal_guidance_tracking,
                    include_control_acceptance=include_control_acceptance,
                    cancellation_token=cancellation_token,
                    include_gnc_trace=include_gnc_trace,
                    rk4_continuous_substeps=rk4_continuous_substeps,
                    reference_gravity_model=reference_gravity_model,
                    reference_stage_separation_compatibility=(
                        reference_stage_separation_compatibility
                    ),
                    reference_compatibility_authorized=(
                        reference_compatibility_authorized
                    ),
                    resolved_request=resolved,
                )

    @app.post("/api/runs/{operation_id}/cancel")
    def cancel_run(operation_id: str) -> dict[str, object]:
        """Request native cancellation; safe even if it beats the run POST."""
        try:
            was_active = run_cancellations.cancel(operation_id)
        except InvalidRunOperationId as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "operation_id": operation_id,
            "cancellation_requested": True,
            "was_active": was_active,
        }

    @app.post("/api/runs", response_model=RunResponse)
    def run_sim(
        req: RunRequest,
        operation_id: Annotated[
            Optional[str], Header(alias="X-Jihad-Run-Id")
        ] = None,
        operation_group: Annotated[
            Optional[str], Header(alias="X-Jihad-Run-Group")
        ] = None,
        response_profile: Annotated[
            Optional[str], Header(alias="X-Jihad-Response-Profile")
        ] = None,
    ) -> RunResponse:
        """Public simulation endpoint with cooperative native cancellation."""
        if operation_id is None:
            if operation_group is not None:
                raise HTTPException(
                    status_code=422,
                    detail="X-Jihad-Run-Group requires X-Jihad-Run-Id",
                )
            if response_profile not in (None, "full"):
                raise HTTPException(
                    status_code=422,
                    detail="trajectory response profile requires a cancellable operation id",
                )
            response = _execute_run_sim(req, ideal_guidance_tracking=False)
            if response_profile is not None:
                # Profile-aware clients consume ``history``.  ``trajectory``
                # is a legacy alias containing the same list; retaining it
                # duplicated roughly 1 MiB of JSON on every Live-Lab run and
                # forced Pydantic/FastAPI to serialize the samples twice.
                response = response.model_copy(update={"trajectory": None})
            return response

        if response_profile not in (None, "full", "trajectory"):
            raise HTTPException(
                status_code=422,
                detail="X-Jihad-Response-Profile must be 'full' or 'trajectory'",
            )
        try:
            started = run_cancellations.start(
                operation_id, group_id=operation_group
            )
        except InvalidRunOperationId as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RunOperationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        try:
            response = _execute_run_sim(
                req,
                ideal_guidance_tracking=False,
                cancellation_token=started.token,
                include_gnc_trace=response_profile != "trajectory",
            )
            if response_profile is not None:
                response = response.model_copy(update={"trajectory": None})
            return response
        except _RunCancelled as exc:
            raise HTTPException(
                status_code=499,
                detail={
                    "message": "simulation cancelled",
                    "operation_id": operation_id,
                    "reason": str(exc),
                },
            ) from exc
        finally:
            run_cancellations.finish(operation_id, started.token)

    _fleet_catalog_request_cache: dict[str, RunRequest] = {}
    _fleet_catalog_request_lock = threading.RLock()

    def _catalog_reference_run_request(rocket_id: str) -> RunRequest:
        """Build once, deep-copy per seed so dispersions cannot cross trials."""
        with _fleet_catalog_request_lock:
            cached = _fleet_catalog_request_cache.get(rocket_id)
            if cached is None:
                cached = batch_runs.build_fleet_catalog_run_request(rocket_id)
                _fleet_catalog_request_cache[rocket_id] = cached
            return cached.model_copy(deep=True)

    def _run_fleet_trial(
        run_id: int,
        seed: int,
        mc_cfg,
        target,
        mode: str,
    ):
        """Execute one Fleet sample through the exact ``/api/runs`` pipeline.

        The old Fleet harness called a stale standalone builder and silently
        substituted a 12-km synthetic trajectory when that builder failed.
        This adapter makes the application run service the sole physics path;
        target, launch geometry and supported dispersions are all present on
        the hashed RunRequest that the returned evidence cites.
        """
        from m13_py.mc_runner import RunResult

        if mode not in {"BALLISTIC", "CATALOG_REFERENCE"}:
            raise ValueError(
                f"unsupported canonical Fleet mode {mode!r}"
            )
        if mode == "CATALOG_REFERENCE":
            # Mission, launcher, target and the complete GNC stack come from
            # the locked catalog reference. Fleet range clearance changes only
            # the target distance inside the rocket's measured mission envelope;
            # the catalog bearing/LOS shape, launcher, and complete GNC stack
            # remain authoritative. No global 45°/2600 m stand-in is allowed.
            run_req = _catalog_reference_run_request(mc_cfg.preset)
            requested_range_m = float(target.range_m)
            if mc_cfg.launch_altitude_m is None:
                raise ValueError(
                    "catalog Fleet trial is missing its launch-altitude cell"
                )
            run_req = batch_runs.retarget_fleet_catalog_run_request(
                run_req,
                target,
                launch_altitude_m=float(mc_cfg.launch_altitude_m),
                launch_altitude_kind=mc_cfg.launch_altitude_kind,
                launch_ground_reference_altitude_msl_m=(
                    mc_cfg.launch_ground_reference_altitude_msl_m
                ),
                launch_latitude_deg=mc_cfg.launch_latitude_deg,
                launch_longitude_deg=mc_cfg.launch_longitude_deg,
                atmosphere_profile_id=mc_cfg.atmosphere_profile_id,
            )
        else:
            run_req = RunRequest.model_validate(
                {
                    "preset": mc_cfg.preset,
                    "duration": mc_cfg.duration,
                    "dt": mc_cfg.dt,
                    "launch_pitch_deg": mc_cfg.launch_pitch_deg,
                    "target_pose": {
                        "position_ned": [
                            float(target.range_m),
                            float(target.cross_m),
                            -float(target.altitude_m),
                        ],
                        "velocity_ned": [0.0, 0.0, 0.0],
                        "acceleration_ned": [0.0, 0.0, 0.0],
                        "moving": False,
                        "maneuver_kind": "constant",
                        "maneuver_freq_rad_s": 0.0,
                    },
                }
            )
        disp = MCDispersions(
            wind_sigma_mps=float(mc_cfg.dispersions.wind_sigma_mps),
            aero_drag_pct=float(mc_cfg.dispersions.aero_coeff_pct),
            launch_pitch_sigma_deg=float(
                mc_cfg.dispersions.launch_pitch_sigma_deg
            ),
            launch_heading_sigma_deg=float(
                mc_cfg.dispersions.launch_heading_sigma_deg
            ),
        )
        _applied, skipped = _apply_mc_dispersions(run_req, disp, seed)
        if skipped:
            raise RuntimeError(
                "Fleet requested dispersions without a physical consumer: "
                + ", ".join(sorted(skipped))
            )

        resp = run_sim(run_req)
        last = resp.history[-1] if resp.history else None
        miss_value = None
        if resp.miss is not None:
            candidate = (
                resp.miss.miss_distance_m
                if resp.miss.miss_distance_m is not None
                else resp.miss.min_range_m
            )
            if candidate is not None and math.isfinite(candidate):
                miss_value = float(candidate)
        valid = bool(resp.reliable and last is not None and miss_value is not None)
        reason = ""
        if not resp.reliable:
            reason = resp.unreliable_reason or "run_pipeline_reported_unreliable"
        elif last is None:
            reason = "empty_history"
        elif miss_value is None:
            reason = "target_miss_unavailable"

        effective_launch_altitude_m = float(run_req.launch_altitude_m)
        if (
            mode == "CATALOG_REFERENCE"
            and mc_cfg.launch_altitude_kind == "air_release_agl"
        ):
            if run_req.launch_mode is None or run_req.launch_mode.mode != "air":
                raise RuntimeError(
                    "Fleet air-release cell lost its air-launch configuration"
                )
            effective_launch_altitude_m = float(
                run_req.launch_mode.carrier_altitude_m
            )

        return RunResult(
            run_id=run_id,
            seed=seed,
            max_altitude_m=float(resp.max_altitude or 0.0),
            max_speed_mps=0.0,
            max_q_pa=float(resp.peak_q_pa or 0.0),
            max_g=0.0,
            impact_range_m=float(last.pos_ned[0]) if last is not None else 0.0,
            impact_cross_m=float(last.pos_ned[1]) if last is not None else 0.0,
            flight_time_s=float(resp.final_time or 0.0),
            success=valid,
            failure_reason=reason,
            execution_source="canonical_run_pipeline",
            request_hash_sha256=resp.run_snapshot.request_hash,
            resolved_miss_m=miss_value,
            target_range_m=(
                requested_range_m
                if mode == "CATALOG_REFERENCE"
                else float(target.range_m)
            ),
            launch_altitude_m=effective_launch_altitude_m,
            launch_altitude_kind=mc_cfg.launch_altitude_kind,
            launch_ground_reference_altitude_msl_m=float(
                run_req.launch_altitude_m
            ),
            launch_latitude_deg=run_req.launch_latitude_deg,
            launch_longitude_deg=run_req.launch_longitude_deg,
            atmosphere_profile_id=run_req.atmosphere_profile_id,
        )

    # Fleet authority is configured only after ``run_sim`` exists, ensuring
    # every background cell shares the public endpoint's runtime and guards.
    batch_runs.set_trial_dispatcher(_run_fleet_trial)

    def _reference_gravity_model(req: RunRequest) -> str:
        """Resolve the sealed compatibility profile from an internal subtype."""

        if not isinstance(req, reference_trajectory.ReferenceDesignRunRequest):
            raise HTTPException(
                status_code=422,
                detail=(
                    "reference gravity compatibility is internal to the "
                    "reference-trajectory generator"
                ),
            )
        return req.reference_gravity_model

    def _reference_stage_separation_compatibility(
        req: RunRequest,
    ) -> Optional[Dict[str, Any]]:
        """Resolve sealed source-deck staging physics from the subtype."""

        if not isinstance(req, reference_trajectory.ReferenceDesignRunRequest):
            raise HTTPException(
                status_code=422,
                detail=(
                    "reference stage-separation compatibility is internal "
                    "to the reference-trajectory generator"
                ),
            )
        compatibility = req.reference_stage_separation_compatibility
        return (
            compatibility.model_dump(mode="python")
            if compatibility is not None
            else None
        )

    def _reference_rk4_continuous_substeps(req: RunRequest) -> int:
        """Read the internal refinement seam without widening RunRequest."""

        if not isinstance(req, reference_trajectory.ReferenceDesignRunRequest):
            raise HTTPException(
                status_code=422,
                detail=(
                    "RK4 continuous refinement is internal to the "
                    "reference-trajectory generator"
                ),
            )
        return int(req.reference_rk4_continuous_substeps)

    def _reference_request_with_effective_launch_hae(
        req: RunRequest,
    ) -> RunRequest:
        """Apply a sealed recovered raw-HAE origin after public validation.

        Public ``RunRequest`` must keep MSL/HAE consistent through EGM96. Some
        recovered authoring programs instead passed the same deck altitude
        directly to both atmosphere and ellipsoidal ECEF initialization. The
        internal reference subtype records that provenance explicitly; copying
        its value into the already-validated runtime field here preserves the
        old initial state without exposing a public invariant bypass.
        """

        if not isinstance(req, reference_trajectory.ReferenceDesignRunRequest):
            return req
        recovered_hae_m = req.reference_launch_altitude_hae_m
        if recovered_hae_m is None:
            return req
        return req.model_copy(
            deep=True,
            update={"launch_altitude_hae_m": float(recovered_hae_m)},
        )

    def _run_reference(req: RunRequest) -> RunResponse:
        """Internal ordinary-plant reference run; never an HTTP route."""

        req = _reference_request_with_effective_launch_hae(req)
        return _execute_run_sim(
            req,
            ideal_guidance_tracking=False,
            # Reference-authoring iterations evaluate launch/terminal residuals
            # themselves.  Re-running controller stability sweeps at every
            # candidate cannot affect the plant trajectory and made the modern
            # solver orders of magnitude slower than legacy in-memory
            # ``simulate()``.  Public /api/runs retains the full acceptance
            # report; this internal design lane returns plant/history only.
            include_control_acceptance=False,
            rk4_continuous_substeps=(
                _reference_rk4_continuous_substeps(req)
            ),
            reference_gravity_model=_reference_gravity_model(req),
            reference_stage_separation_compatibility=(
                _reference_stage_separation_compatibility(req)
            ),
            reference_compatibility_authorized=True,
        )

    def _run_design_reference(req: RunRequest) -> RunResponse:
        """Internal design-only trajectory realization; never an HTTP route."""

        req = _reference_request_with_effective_launch_hae(req)
        return _execute_run_sim(
            req,
            ideal_guidance_tracking=True,
            include_control_acceptance=False,
            rk4_continuous_substeps=(
                _reference_rk4_continuous_substeps(req)
            ),
            reference_gravity_model=_reference_gravity_model(req),
            reference_stage_separation_compatibility=(
                _reference_stage_separation_compatibility(req)
            ),
            reference_compatibility_authorized=True,
        )

    reference_trajectory.set_run_dispatcher(
        _run_reference,
        design_dispatcher=_run_design_reference,
    )

    # J-CAT-SCEN.5 — Scenario replay uses the exact same run service
    # function as POST /api/runs. The scenarios router is mounted earlier,
    # but the handler reads this dispatcher at call time.
    _scenarios.set_run_dispatcher(run_sim)

    @app.post("/api/runs/montecarlo", response_model=MonteCarloResponse)
    def run_montecarlo(req: MonteCarloRequest) -> MonteCarloResponse:
        """Single-mission Monte-Carlo miss-dispersion (Zarchan Ch.7 Listing 7.2).

        Runs the SAME closed-loop pipeline as ``/api/runs`` ``n_runs`` times and
        aggregates the miss mean (target-maneuver bias) + std-dev (dispersion) +
        CEP. Each trial varies every configured stochastic source (navigation
        sensor noise and seeker LOS) from one common ``base_seed`` bank —
        Zarchan's "different noise stream per flight" — AND, when
        ``dispersions`` is set,
        deterministic PHYSICAL perturbations (wind / launch angles / mass / CG;
        J-R7.MC-RUN) applied to the per-trial run, so the CEP reflects real
        parameter scatter, not just measurement noise. Only fields the run
        consumes are perturbed (Rule #16); the applied set is echoed in
        ``dispersions_applied`` and any skipped request is disclosed in ``note``
        (Rule #36). The per-trial run REUSES the
        full ``run_sim`` endpoint verbatim (Rule #23 — one run pipeline, no
        divergence), so every fidelity rule (#12/#13/#18/#20/#32) holds per
        trial. A bad config raises 422 on the first trial (fail-loud — Rule #13);
        a degenerate dispersion (no seeker noise ⇒ identical trials) is disclosed
        honestly via ``note`` + ``noise_configured=False`` (Rule #36), never
        silently passed off as a real σ.

        Synchronous (FastAPI threadpool) + bounded ``n_runs<=200`` so it does not
        block the event loop; a large-N async job (+ flight-time sweep, the full
        Listing 7.2 grid) is the documented follow-up (J-R7.CH7.12).

        @req SR-SIM-MONTECARLO-001 Rule #16 Rule #20 Rule #23 Rule #36 Zarchan Ch.7
        """
        from ._warnings import (
            collect_validation_cep_drift_warnings,
            monte_carlo_result_advisory,
        )

        # Resolve and verify the signed vehicle ONCE for the entire campaign.
        # Every trial derives from this immutable effective base; catalog/store
        # state cannot change the vehicle halfway through the batch.
        _mc_base_resolved = resolve_run_request(req.run)
        _mc_base_run = _mc_base_resolved.request

        nav_params = _mc_base_run.navigation_params
        nav_multipliers = (
            nav_params.sensor_noise_multipliers if nav_params is not None else None
        )
        nav_backend = (_mc_base_run.navigation_backend or "").lower()
        nav_noise_configured = (
            nav_backend == "noisy"
            or (
                nav_backend in {"ekf15", "ekf22", "ukf15", "ckf15"}
                and nav_multipliers is not None
                and any(value > 0.0 for value in nav_multipliers.values())
            )
        )
        noise_sources: list[str] = []
        if nav_noise_configured:
            noise_sources.append("navigation_sensors")
        if _mc_base_run.seeker_los_noise is not None:
            noise_sources.append("seeker_los")
        noise_configured = bool(noise_sources)
        # J-R7.MC-RUN: optional per-trial PHYSICAL dispersions (wind / launch
        # angles / mass / CG) through the SAME run pipeline (Rule #23).
        disp = req.dispersions
        applied_names: set[str] = set()
        skipped_names: set[str] = set()
        per_run: list[Optional[float]] = []
        # J-R7.RULE54.1 — D2 / XZ-202 closure (Rule #54 KPI industry-standard
        # formula). Per-trial impact (Δnorth, Δeast) RELATIVE TO THE TARGET in
        # the NED launch frame, so the aggregator can compute true bivariate
        # CEP per Schultz 1987 + RAND R-234 (the "classical CEP" the field
        # name promises). Each entry is the LAST sample of `resp.history` —
        # ballistic impact / closed-loop CPA / technical failure / horizon — minus the
        # request's `target_pose.position_ned`. None for trials with no
        # target (open-loop, no aim point) or no history (degenerate seed).
        impacts_xy: list[Optional[tuple[float, float]]] = []
        statistically_valid_impacts_xy: list[Optional[tuple[float, float]]] = []
        per_run_reliable: list[bool] = []
        statistically_valid_miss: list[float] = []
        n_hit = 0
        n_gate = 0
        trial_request_hashes: list[str] = []
        aggregate_run_snapshot = None
        for i in range(req.n_runs):
            # Reuse the whole run pipeline; vary every configured sensor-noise
            # seed so each trial is an independent noise stream (Rule #20: same
            # base_seed ⇒ bit-identical dispersion). model_copy(deep) keeps the
            # caller's request immutable across trials.
            run_i = _mc_base_run.model_copy(deep=True)
            if nav_noise_configured:
                from .schemas import NavigationParams

                if run_i.navigation_params is None:
                    run_i.navigation_params = NavigationParams(
                        sensor_noise_seed=req.base_seed + i
                    )
                else:
                    run_i.navigation_params = run_i.navigation_params.model_copy(
                        update={"sensor_noise_seed": req.base_seed + i}
                    )
            if run_i.seeker_los_noise is not None:
                run_i.seeker_los_noise = run_i.seeker_los_noise.model_copy(
                    update={"seed": req.base_seed + i}
                )
            if disp is not None:
                a, s = _apply_mc_dispersions(run_i, disp, req.base_seed + i)
                applied_names |= a
                skipped_names |= s
            trial_resolved = derive_resolved_run_request(
                _mc_base_resolved,
                run_i,
            )
            resp = _execute_run_sim(
                trial_resolved.request,
                resolved_request=trial_resolved,
            )
            trial_request_hashes.append(
                trial_resolved.effective_request_hash
            )
            if aggregate_run_snapshot is None:
                aggregate_run_snapshot = resp.run_snapshot
            per_run_reliable.append(bool(resp.reliable))
            m = resp.miss
            # J-R7.RULE54.1 — extract per-trial impact xy in the same loop so
            # the bivariate CEP is built from THE SAME run that produced the
            # scalar miss above (Rule #20 + Rule #36: one run, one truth).
            from ._mc_cep import extract_target_relative_impact_xy

            target_pose_i = run_i.target_pose
            last_pos_ned = resp.history[-1].pos_ned if resp.history else None
            impact_xy = extract_target_relative_impact_xy(
                    last_pos_ned,
                    target_pose_i.position_ned if target_pose_i else None,
                )
            impacts_xy.append(impact_xy)
            statistically_valid_impacts_xy.append(
                impact_xy if resp.reliable else None
            )
            if m is None:
                per_run.append(None)
                continue
            # Radial miss = analytic CPA when intercepted, else closest approach
            # (mirrors mapRunResponse / RunResponse.miss consumption — Rule #36).
            val = m.miss_distance_m if m.miss_distance_m is not None else m.min_range_m
            finite_val = float(val) if val is not None and math.isfinite(val) else None
            per_run.append(finite_val)
            if finite_val is not None and resp.reliable:
                statistically_valid_miss.append(finite_val)
            if resp.reliable and m.hit is not None:
                n_gate += 1
                if m.hit:
                    n_hit += 1

        # Acceptance statistics exclude trials already declared unreliable by
        # the shared run pipeline. Raw per-run values remain on the response so
        # catastrophic navigation tails are diagnosable, but cannot silently
        # contaminate CEP/mean/std as if they were valid samples.
        finite = statistically_valid_miss
        n_valid = len(finite)
        mean = std = cep = mn = mx = None
        cep_ci_low: Optional[float] = None
        cep_ci_high: Optional[float] = None
        # J-R7.RULE54.1 — D2 / XZ-202 closure. Schultz bivariate-Gaussian CEP
        # around the empirical centroid — Rule #54 closure for the `cep` entry
        # in KPI_FORMULA_REGISTRY (RAND R-234 / MIL-STD-1235 / Schultz 1987).
        # Pure dispersion estimator (translation-invariant); pair with
        # `miss_mean_m` for the bias-inclusive picture. None when fewer than
        # 2 finite impacts OR the principal-axis Pearson bound
        # (σ_min/σ_max ≥ 0.3) is violated —
        # Rule #36 honest "unavailable" instead of a fabricated approximation
        # outside the formula's documented regime.
        from ._mc_cep import compute_schultz_bivariate_cep

        cep_bivariate: Optional[float] = compute_schultz_bivariate_cep(
            statistically_valid_impacts_xy
        )
        if n_valid >= 1:
            mean = sum(finite) / n_valid
            mn = min(finite)
            mx = max(finite)
            ordered = sorted(finite)
            cep = ordered[len(ordered) // 2]  # 50th percentile of radial miss
        if n_valid >= 2:
            # Sample variance (ddof=1) — Zarchan Ch.4 noise dispersion estimator.
            var = sum((x - mean) ** 2 for x in finite) / (n_valid - 1)
            std = math.sqrt(var)
            # J-R7.RULE-MC — D3-C closure (Rule #36 output provenance).
            # Bootstrap 95% CI for the sample median (CEP) via percentile
            # method (Efron-Tibshirani 1993, Algorithm 12.1). 1000 resamples
            # is the conventional default for B for the percentile method;
            # at n_valid=10 this gives ~±35% half-width which is exactly
            # the uncertainty an operator should see before signing a
            # small-N CEP. Pre-J-R7.RULE-MC the bare point estimate hid
            # this — an operator reading `cep=6.2 m` had no idea the real
            # 95% CI was `[4.0, 8.4] m`. Bootstrapped with a dedicated
            # sub-RNG so the CI is deterministic per `base_seed`
            # (Rule #20) and decorrelated from the per-trial dispersion
            # draws.
            bootstrap_rng = random.Random((int(req.base_seed) * 2654435761) & 0xFFFFFFFFFFFFFFFF)
            n_resamples = 1000
            resample_medians: list[float] = []
            for _ in range(n_resamples):
                resample = [finite[bootstrap_rng.randrange(n_valid)] for _ in range(n_valid)]
                resample.sort()
                resample_medians.append(resample[n_valid // 2])
            resample_medians.sort()
            # 95% percentile CI: trim 2.5% from each tail.
            low_idx = int(n_resamples * 0.025)
            high_idx = int(n_resamples * 0.975)
            cep_ci_low = resample_medians[low_idx]
            cep_ci_high = resample_medians[high_idx]

        physical_active = bool(applied_names)
        note = None
        if not noise_configured and not physical_active:
            note = (
                "No dispersion configured (no navigation sensor noise, no "
                "seeker LOS noise, and no physical dispersions) — every trial "
                "is deterministic-identical, so "
                "miss_std_m is 0 and the Monte-Carlo adds no information. Enable "
                "seeker LOS-rate noise (Stage 3.3b) or set physical dispersion "
                "sigmas (J-R7.MC-RUN) for a real dispersion."
            )
        # J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE — Phase 5 closure.
        # Rule #98 + Rule #34 + Rule #19. Compare the measured CEP against
        # the catalog's `validation.reference_cep_m` (the published spec
        # CEP with a `reference_source` citation per Rule #19). Ship as
        # `MonteCarloResponse.warnings` so the Vue Page 4.5 Review can
        # render the drift inline with the CEP KPI (Rule #88 disclosure
        # proximity). The collector is defense-in-depth (Rule #12 / #20):
        # silently returns [] when measured_cep_m is None / NaN / <= 0,
        # when the preset is non-string (synthetic / direct ctor), or when
        # the catalog has no validation block — so a degenerate MC, an
        # open-loop run, or a non-catalog rocket never fabricates a
        # warning. Pick `miss_cep_bivariate_m` (the Schultz parametric
        # CEP — the closest match to the `validation.reference_cep_m`
        # definition per RAND R-234 + MIL-STD-1235) when available, else
        # fall back to the bias-inclusive empirical `cep` (the legacy
        # `miss_cep_m`). The reference is a CIRCULAR error probable —
        # the parametric estimator is the like-for-like comparison;
        # the empirical median is the conservative fallback (it's larger
        # than the bivariate estimator when there is aim bias, so the
        # warning is more likely to fire when there's a real problem).
        mc_warnings: list = []
        _rocket_id_for_warn = (
            _mc_base_run.preset
            if isinstance(_mc_base_run.preset, str)
            else None
        )
        _measured_cep_for_warn: Optional[float] = (
            cep_bivariate if cep_bivariate is not None else cep
        )
        if _rocket_id_for_warn is not None and _measured_cep_for_warn is not None:
            mc_warnings = list(
                collect_validation_cep_drift_warnings(
                    rocket_id=_rocket_id_for_warn,
                    measured_cep_m=_measured_cep_for_warn,
                )
            )
        if skipped_names:
            # Rule #36: requested but not applied. J-R7.RULE-MC D3-B now
            # also fires for multi-stage runs that left every stage's
            # `mass_properties` as None (the stages_override path exists
            # but carries no backing data to perturb).
            #
            # Rule #15 + #13 — the skip note groups each skipped σ by the
            # SPECIFIC override surface it needs, so the operator follows
            # the right remediation. A single "needs mass_override" message
            # was misleading: a skipped thrust σ needs propulsion_override
            # (NOT mass_override), and a skipped wind-profile σ needs a
            # wind_profile. The dim→surface map below is the source of truth.
            _MASS_DIMS = {
                "mass",
                "cg",
                "inertia",
                "cg_offset_lateral",
                "cg_offset_vertical",
            }
            _PROPULSION_DIMS = {
                "propellant_mass",
                "thrust_magnitude",
                "isp",
                "burn_duration",
                "thrust_misalignment_pitch",
                "thrust_misalignment_yaw",
            }
            _WIND_PROFILE_DIMS = {
                "wind_profile_magnitude",
                "wind_profile_direction",
                "wind_shear",
            }
            _skipped_mass = sorted(skipped_names & _MASS_DIMS)
            _skipped_prop = sorted(skipped_names & _PROPULSION_DIMS)
            _skipped_wind = sorted(skipped_names & _WIND_PROFILE_DIMS)
            _skipped_other = sorted(
                skipped_names - _MASS_DIMS - _PROPULSION_DIMS - _WIND_PROFILE_DIMS
            )
            _clauses: list[str] = []
            if _skipped_mass:
                _clauses.append(
                    f"{_skipped_mass} need run.mass_override (single-stage) "
                    "OR at least one stage in run.stages_override[] with "
                    "mass_properties set (multi-stage)"
                )
            if _skipped_prop:
                _clauses.append(
                    f"{_skipped_prop} need run.propulsion_override "
                    "(propellant_mass_kg + isp/burn multipliers)"
                )
            if _skipped_wind:
                _clauses.append(f"{_skipped_wind} need an authored run.wind_profile")
            if _skipped_other:
                _clauses.append(f"{_skipped_other} need their backing override surface")
            skipped_note = (
                "Requested dispersion(s) were SKIPPED (not fabricated): "
                + "; ".join(_clauses)
                + "."
            )
            note = skipped_note if note is None else f"{note} {skipped_note}"

        return MonteCarloResponse(
            n_runs=req.n_runs,
            n_valid=n_valid,
            n_unreliable=sum(not value for value in per_run_reliable),
            base_seed=req.base_seed,
            run_snapshot=aggregate_run_snapshot,
            trial_request_hashes=trial_request_hashes,
            noise_sources_configured=noise_sources,
            miss_mean_m=mean,
            miss_std_m=std,
            # J-R7.RULE-MC D3-D — populate BOTH the legacy alias and the
            # honest name. The legacy `miss_cep_m` keeps existing
            # consumers bit-exact; the new `miss_radial_p50_m` carries
            # the same value with a name that matches the formula
            # (Rule #54). J-R7.RULE54.1 (D2 / XZ-202) added the
            # parametric Schultz CEP as `miss_cep_bivariate_m` below
            # plus the per-trial raw 2-D data on `impact_xy_m`.
            miss_cep_m=cep,
            miss_radial_p50_m=cep,
            miss_radial_p50_ci_low_m=cep_ci_low,
            miss_radial_p50_ci_high_m=cep_ci_high,
            # J-R7.RULE54.1 — D2 / XZ-202 closure. True bivariate-Gaussian CEP
            # per Schultz 1987 + RAND R-234 (Rule #54). Pair with
            # `miss_radial_p50_m` for the bias-inclusive empirical CEP.
            miss_cep_bivariate_m=cep_bivariate,
            # Per-trial (Δnorth, Δeast) in NED launch frame, target-centered.
            # None entries ⇒ trial had no target or no history (open-loop /
            # degenerate). Reviewers can recompute any CEP variant from this.
            impact_xy_m=[list(xy) if xy is not None else None for xy in impacts_xy],
            miss_min_m=mn,
            miss_max_m=mx,
            per_run_miss_m=per_run,
            per_run_reliable=per_run_reliable,
            intercept_rate=(n_hit / n_gate if n_gate > 0 else None),
            noise_configured=noise_configured,
            note=note,
            sampling_advisory=monte_carlo_result_advisory(
                n_runs=req.n_runs,
                n_valid=n_valid,
                raw_finite_miss_m=[value for value in per_run if value is not None],
                n_unreliable=sum(not value for value in per_run_reliable),
                finite_impact_count=sum(
                    value is not None for value in statistically_valid_impacts_xy
                ),
                bivariate_cep_available=cep_bivariate is not None,
            ),
            dispersions_applied=sorted(applied_names),
            # J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE (Phase 5 closure)
            warnings=mc_warnings,
        )

    # ────────────────────────────────────────────────────────────────────
    # Phase 19 — Sensitivity Analysis endpoint (J-FAULT.19.x,
    # FAULT_INJECTION_MASTER_PLAN v1.25 § Phase 19).
    # Ranks each MC dimension by its first-order variance contribution
    # to the miss distance. Output: SensitivityReport with a sorted list
    # the Vue Tornado chart consumes directly.
    #
    # Algorithm (one-at-a-time first-order Sobol):
    #   1. Baseline run (all sigmas=0, n_runs=1, deterministic)
    #   2. For each MCDispersions field with σ > 0:
    #        - Build dispersions_isolated (only this σ active, others=0)
    #        - Run n_runs_per_dim trials → cep_isolated_m
    #        - contribution_raw = max(0, cep_isolated - baseline)²
    #   3. Sort dims by contribution_pct = contribution_raw / total × 100
    #
    # Total trials = 1 + n_active_dims × n_runs_per_dim (capped by
    # max_total_trials, default 2000 ≈ 5-15 min). Synchronous endpoint
    # (FastAPI threadpool); a large-N async job is a documented
    # follow-up (J-FAULT.SENSITIVITY-ASYNC).
    #
    # Honest scope (Rule #36): first-order only — dimension interactions
    # (e.g. thrust_misalignment × cg_offset combine non-linearly) need
    # second-order Sobol indices = O(N×n²) trials. Deferred to
    # MOCK_DEBT::sensitivity-second-order-sobol-pending.
    # ────────────────────────────────────────────────────────────────────
    @app.post("/api/runs/sensitivity", response_model=SensitivityReport)
    def run_sensitivity(req: SensitivityRequest) -> SensitivityReport:
        """Rank MC dispersion dimensions by first-order variance contribution.

        Total trials = 1 + n_active_dims × n_runs_per_dim, capped at
        ``max_total_trials`` (default 2000). Returns a SensitivityReport
        with per-dim CEP + contribution_pct, sorted by rank (1=biggest
        contributor). Backend is pure Python — reuses the same
        ``run_sim`` pipeline as ``/api/runs/montecarlo`` (Rule #23).
        Per-dim trial seeds are decorrelated via ``base_seed + i +
        (dim_idx * 10000)`` so each dim explores independent noise
        streams (Rule #20).

        @req SR-SIM-SENSITIVITY-001 Rule #16 Rule #20 Rule #23 Rule #36
        """
        # Enumerate all MCDispersions fields ending in _sigma_* or _pct
        # — the per-dim names that the operator can perturb. This is
        # discovered dynamically from MCDispersions's model_fields so
        # any future sigma (e.g. when Phase 16 K Tier-2 + Phase 17 N
        # full land) automatically participates.
        #
        # Helper: field name (e.g. "mass_sigma_pct") → canonical name
        # used in _apply_mc_dispersions applied/skipped sets (e.g.
        # "mass"). The suffix-strip mapping is the single source of
        # truth for the field-↔-canonical relationship (Rule #23 — no
        # parallel dispatch table to drift out of sync with the
        # _apply_mc_dispersions blocks).
        _SIGMA_SUFFIXES = (
            "_sigma_pct",
            "_sigma_m",
            "_sigma_mps",
            "_sigma_deg",
            "_sigma_c",
            "_sigma_hpa",
        )

        def _field_to_canonical(field_name: str) -> str:
            if field_name == "aero_drag_pct":  # legacy founding name
                return "aero_drag"
            for suffix in _SIGMA_SUFFIXES:
                if field_name.endswith(suffix):
                    return field_name[: -len(suffix)]
            return field_name  # fallback (should not happen for sigmas)

        all_sigma_names: list[str] = []
        for field_name in req.dispersions.model_fields:
            # Sigma fields are recognised by their canonical suffix or
            # the legacy aero_drag_pct exception.
            if (
                any(field_name.endswith(s) for s in _SIGMA_SUFFIXES)
                or field_name == "aero_drag_pct"
            ):
                all_sigma_names.append(field_name)

        # Filter to "active" dims: σ > 0 in the request.
        disp_dict = req.dispersions.model_dump()
        active_dims = [name for name in all_sigma_names if (disp_dict.get(name) or 0.0) > 0.0]

        # Pre-flight: total trial count + cap enforcement (Rule #13 fail-loud
        # before running anything).
        n_active = len(active_dims)
        total_trials = 1 + n_active * req.n_runs_per_dim
        if total_trials > req.max_total_trials:
            raise HTTPException(
                status_code=422,
                detail={
                    "rule": "Rule #13 — Fail-Loud (Phase 19 trial cap)",
                    "message": (
                        f"Computed total trials {total_trials} exceeds "
                        f"max_total_trials={req.max_total_trials}. Lower "
                        f"n_runs_per_dim (currently {req.n_runs_per_dim}) "
                        f"or unset some sigmas (currently {n_active} active)."
                    ),
                    "n_active_dims": n_active,
                    "n_runs_per_dim": req.n_runs_per_dim,
                    "total_trials": total_trials,
                    "max_total_trials": req.max_total_trials,
                },
            )

        # ── Step 1: baseline trial (all sigmas=0, deterministic) ──────
        # We use the same _apply_mc_dispersions infrastructure with an
        # empty MCDispersions so the run hits any cached LOS-noise seed
        # path identically to a real "no-op" MC trial.
        baseline_run = req.run.model_copy(deep=True)
        if baseline_run.seeker_los_noise is not None:
            baseline_run.seeker_los_noise = baseline_run.seeker_los_noise.model_copy(
                update={"seed": req.base_seed}
            )
        baseline_resp = run_sim(baseline_run)
        baseline_miss_m: Optional[float] = None
        if baseline_resp.miss is not None:
            m = baseline_resp.miss
            val = m.miss_distance_m if m.miss_distance_m is not None else m.min_range_m
            if val is not None and math.isfinite(val):
                baseline_miss_m = float(val)

        # ── Step 2: per-dim isolated trial batches ─────────────────────
        from ._warnings import monte_carlo_sampling_advisory  # noqa: F401

        raw_entries: list[dict] = []  # accumulator for sorting
        skipped_dims: set[str] = set()
        all_open_loop = baseline_miss_m is None  # tracks degeneracy

        for dim_idx, dim_name in enumerate(active_dims):
            sigma_val = float(disp_dict.get(dim_name) or 0.0)
            # Build an isolated MCDispersions: only this dim's σ is set,
            # everything else is 0. We use model_copy(update={dim: 0})
            # for each other dim to preserve any non-sigma fields that
            # MCDispersions may carry in future (currently none, but
            # forward-compat).
            zero_disp_fields = {n: 0.0 for n in all_sigma_names if n != dim_name}
            zero_disp_fields[dim_name] = sigma_val
            disp_isolated = MCDispersions(**zero_disp_fields)

            # Run n_runs_per_dim trials with this isolated dispersion.
            # Per-trial seed = base_seed + i + (dim_idx * 10000) so each
            # dim explores a distinct noise stream (Rule #20).
            per_trial_misses: list[Optional[float]] = []
            dim_skipped = False
            for i in range(req.n_runs_per_dim):
                trial_seed = req.base_seed + i + (dim_idx * 10_000)
                run_i = req.run.model_copy(deep=True)
                if run_i.seeker_los_noise is not None:
                    run_i.seeker_los_noise = run_i.seeker_los_noise.model_copy(
                        update={"seed": trial_seed}
                    )
                applied, skipped = _apply_mc_dispersions(run_i, disp_isolated, trial_seed)
                # Map sigma field name → canonical name used in
                # _apply_mc_dispersions's applied/skipped sets.
                canonical_dim = _field_to_canonical(dim_name)
                if canonical_dim in skipped:
                    dim_skipped = True
                resp = run_sim(run_i)
                if resp.miss is not None:
                    m = resp.miss
                    val = m.miss_distance_m if m.miss_distance_m is not None else m.min_range_m
                    if val is not None and math.isfinite(val):
                        per_trial_misses.append(float(val))
                    else:
                        per_trial_misses.append(None)
                else:
                    per_trial_misses.append(None)

            finite = [x for x in per_trial_misses if x is not None]
            n_valid = len(finite)
            cep_isolated_m: Optional[float] = None
            if n_valid >= 1:
                ordered = sorted(finite)
                cep_isolated_m = ordered[len(ordered) // 2]  # median
                all_open_loop = False
            if dim_skipped:
                skipped_dims.add(dim_name)

            # Variance contribution = (cep_isolated - baseline)² when
            # cep > baseline, else 0 (this dim didn't add measurable
            # dispersion — could be skipped or just within noise floor).
            cep_delta_m: Optional[float] = None
            contribution_raw = 0.0
            if cep_isolated_m is not None and baseline_miss_m is not None:
                cep_delta_m = cep_isolated_m - baseline_miss_m
                if cep_delta_m > 0.0:
                    contribution_raw = cep_delta_m**2
            elif cep_isolated_m is not None and baseline_miss_m is None:
                # No baseline reference; use cep_isolated² as the
                # contribution (Rule #36 honest — disclose in note).
                contribution_raw = cep_isolated_m**2

            raw_entries.append(
                {
                    "dimension_name": dim_name,
                    "sigma_value": sigma_val,
                    "cep_isolated_m": cep_isolated_m,
                    "cep_delta_m": cep_delta_m,
                    "contribution_raw": contribution_raw,
                    "n_valid": n_valid,
                }
            )

        # ── Step 3: normalize contributions to percentages + rank ──────
        total_raw = sum(e["contribution_raw"] for e in raw_entries)
        if total_raw > 0:
            for entry in raw_entries:
                entry["contribution_pct"] = (entry["contribution_raw"] / total_raw) * 100.0
        else:
            for entry in raw_entries:
                entry["contribution_pct"] = 0.0

        # Sort by contribution_pct desc; stable on tie (preserve dim
        # discovery order for reproducibility — Rule #20).
        raw_entries.sort(key=lambda e: -e["contribution_pct"])

        # Build SensitivityEntry objects with rank assigned.
        dimensions = [
            SensitivityEntry(
                dimension_name=e["dimension_name"],
                sigma_value=e["sigma_value"],
                cep_isolated_m=e["cep_isolated_m"],
                cep_delta_m=e["cep_delta_m"],
                contribution_pct=e["contribution_pct"],
                n_valid=e["n_valid"],
                rank=rank,
            )
            for rank, e in enumerate(raw_entries, start=1)
        ]

        # ── Step 4: honest disclosure note ──────────────────────────────
        note_parts: list[str] = []
        if n_active == 0:
            note_parts.append(
                "No active dispersions (every σ is 0). Set σ > 0 on the "
                "dims you want to rank in the request's `dispersions` block."
            )
        if baseline_miss_m is None:
            note_parts.append(
                "Baseline run produced no valid miss (no target / no intercept "
                "geometry). Per-dim CEPs are absolute (not deltas) — interpret "
                "with care. Add a target_pose to the run for meaningful baseline."
            )
        if all_open_loop and n_active > 0:
            note_parts.append(
                "ALL isolated trials produced no valid miss — the run config "
                "has no meaningful miss-distance behavior (Rule #36 honest)."
            )
        if skipped_dims:
            note_parts.append(
                f"Dispersions skipped (no backing override): {sorted(skipped_dims)}. "
                "Add run.mass_override or stages_override[].mass_properties for mass/cg/inertia; "
                "add run.propulsion_override for thrust/propellant_mass dispersions."
            )
        note = " ".join(note_parts) if note_parts else None

        return SensitivityReport(
            baseline_miss_m=baseline_miss_m,
            n_dims_tested=n_active,
            n_runs_per_dim=req.n_runs_per_dim,
            total_trials=total_trials,
            dimensions=dimensions,
            note=note,
            base_seed=req.base_seed,
        )

    # -- Live telemetry WebSocket ----------------------------------------
    @app.websocket("/ws/telemetry")
    async def telemetry(ws: WebSocket) -> None:
        """Stream SnapshotOut JSON at the sim's natural rate.

        Protocol (R4.0 — operator-in-the-loop):

        Client → server messages, JSON, ``"type"`` field discriminator:

          * ``{"type": "start", ...RunRequest fields}`` — kicks off the
            simulation. The legacy form (a bare RunRequest payload with
            no ``"type"``) is still accepted as a backwards-compat
            shortcut. Exactly one ``start`` message per connection.

          * ``{"type": "command", "fins": [f0, f1, f2, f3]}`` — latches an
            operator override. Each axis is clipped to ±π/2 rad inside
            the simulator. Sending ``"fins": null`` clears the latched
            override. The simulation is **not** cancelled.

          * ``{"type": "mode", "mode": "Auto"|"Manual"|"Hybrid"}`` — switches
            the control mode mid-flight without restarting.

        Unknown / malformed messages are reported via
        ``{"type": "error", "detail": "..."}`` but do not terminate the run.

        Server → client:

          * ``{"type": "snapshot", "data": {...SnapshotOut...}}`` per stream
            tick (rate gated by ``history_min_dt``).
          * ``{"type": "ack", "kind": "command"|"mode", ...}`` after a
            successful live message.
          * ``{"type": "done", ...}`` terminal frame at end of run.

        @req SR-UX-060 live commands accepted on a running sim
        @req SR-UX-061 mode switch persists across ticks
        """
        await ws.accept()
        try:
            msg = await ws.receive_json()
            # ``type=="start"`` is the canonical form; legacy clients can
            # still send a bare RunRequest as the first message.
            payload = msg
            if isinstance(msg, dict) and msg.get("type") == "start":
                payload = {k: v for k, v in msg.items() if k != "type"}
            req = RunRequest(**payload)
        except Exception as exc:  # allow-silent-except: invalid RunRequest propagated to the WS client via {"type":"error"} frame + close, not silent (Rule #13)
            await ws.send_json({"type": "error", "detail": str(exc)})
            await ws.close()
            return

        # Resolve signed identity before any WS-only validation or simulator
        # construction. This is the same authority boundary REST and
        # Monte-Carlo use; unknown/tampered/unsigned vehicles cannot enter the
        # open-loop side door.
        try:
            _resolved_ws = resolve_run_request(req)
            req = _resolved_ws.request
        except HTTPException as exc:
            await ws.send_json({"type": "error", "detail": exc.detail})
            await ws.close()
            return

        # J-R7.34.5 — Sandbox Mode does NOT extend to WS (the protocol
        # has no `warnings[]` channel). Preserve legacy Rule #18 behaviour
        # explicitly: validate (vehicle_family, stabilization_mode) here
        # and send an error frame on incompatibility BEFORE simulator
        # construction. The REST path (`/api/runs`) handles this via
        # `_warnings.collect_physics_warnings`; the WS path falls back
        # to the pre-J-R7.34 raise-and-close behaviour.
        # @req SR-AER-SPIN-005 Rule #18 Rule #31
        from ._physics_compat import (
            PhysicsIncompatibleError,
            validate_stabilization_for_family,
        )

        try:
            validate_stabilization_for_family(
                req.vehicle_family,
                req.stabilization_mode,
            )
        except PhysicsIncompatibleError as exc:
            await ws.send_json({"type": "error", "detail": exc.to_detail()})
            await ws.close()
            return

        # J-GNC-CORE-OBSERVABILITY-FIX — closed-loop WS parity.
        #
        # The legacy live stream below owns the manual fin-command channel and
        # steps the open-loop simulator directly. That is correct for bare
        # telemetry/manual override runs, but it cuts the GNC observability
        # contract: a WS start payload with navigation/guidance/control/
        # allocation backends used to finish with `data.gnc_trace = null`.
        #
        # Closed-loop runs now delegate to the SAME `/api/runs` pipeline
        # (`run_sim`) that builds ClosedLoopRunner, target/seeker wiring,
        # acceptance/miss sidecars, and authoritative `runner.trace()`. We then
        # stream the resulting history frames and send the full RunResponse in
        # the terminal `done` frame. No shadow chain builder here: REST remains
        # the backend single source of truth (Rule #1 / Rule #23 / Rule #53).
        from .gnc_factories import default_chain_for_mission_type
        from .fault_reporting import has_armed_faults

        _explicit_gnc_ws = (
            # Rule #73/#101 — same closed-loop predicate REST uses, so a
            # mode-only fused_reserve request can never run open-loop on WS.
            requires_closed_loop(req)
            or req.navigation_backend is not None
            or req.guidance_backend is not None
            or req.control_backend is not None
            or req.allocation_backend is not None
        )
        _derived_gnc_ws = (
            default_chain_for_mission_type(req.mission_type, has_target=req.target_pose is not None)
            is not None
        )
        _faulted_ws = has_armed_faults(req)
        if _explicit_gnc_ws or _derived_gnc_ws or _faulted_ws:
            try:
                run_resp = await asyncio.to_thread(
                    _execute_run_sim,
                    req,
                    resolved_request=_resolved_ws,
                )
            except HTTPException as exc:
                await ws.send_json({"type": "error", "detail": exc.detail})
                await ws.close()
                return
            except Exception as exc:  # noqa: BLE001
                logger.exception("WS closed-loop run failed")
                detail = f"{type(exc).__name__}: {exc}"
                await ws.send_json(
                    {
                        "type": "error",
                        "detail": detail,
                    }
                )
                await ws.close()
                raise RuntimeError(f"WS closed-loop run failed: {detail}") from exc

            _telem_validator = _get_telemetry_validator()
            try:
                for snap in run_resp.history:
                    # J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate.
                    # Skip the outbound WS frame when the telemetry_loss
                    # fault is active on the WS or Both channel.
                    if _is_telemetry_suppressed(
                        sim=None, req=req, t_s=float(snap.t),
                        channel_filter="ws",
                    ):
                        continue
                    snap_dict = snap.model_dump()
                    _violations = _telem_validator.check_snapshot(snap_dict, stream="ws_telemetry")
                    payload = {"type": "snapshot", "data": snap_dict}
                    if _violations:
                        payload["mdb_violations"] = [
                            {
                                "param": v.param,
                                "source_field": v.source_field,
                                "value": v.value,
                                "reason": v.reason,
                            }
                            for v in _violations
                        ]
                    await ws.send_json(_json_nan_safe(payload))

                done_payload = {
                    "type": "done",
                    "final_time": run_resp.final_time,
                    "flight_phase": run_resp.flight_phase_final,
                    "max_altitude": run_resp.max_altitude,
                    "data": run_resp.model_dump(),
                }
                # NaN-safe send: a divergent run makes pos_ned / peaks /
                # final_time non-finite; Starlette's ws.send_json would emit
                # invalid bare-NaN JSON. Coerce NaN→null to mirror the REST body
                # exactly (Rule #53 REST↔WS parity).
                await ws.send_json(_json_nan_safe(done_payload))
            except WebSocketDisconnect:
                return
            finally:
                try:
                    await ws.close()
                except Exception:  # noqa: BLE001
                    logger.exception("telemetry closed-loop stream close failed")
            return

        # Rule #31 closure + Rule #15 root-cause fix (2026-05-23) —
        # delegate simulator construction to the same helper that
        # ``/api/runs`` uses so every wizard field (aero override,
        # stabilization, high-mach, ca_multiplier, spin params, stages /
        # geometry / mass / payload overrides) reaches the live-telemetry
        # path identically. The helper raises ``HTTPException`` which we
        # repackage into a WS error frame so the operator's debugger
        # sees the same detail. Pre-fix this called ``build_simulator(...)``
        # directly and dropped 30+ wizard fields silently.
        # @req Rule #16 runtime reach Rule #31 wizard-sim parity
        try:
            with materialized_catalog_root(_resolved_ws) as catalog_root:
                sim, _aero_source, _propulsion_source, ground_surface_kind = (
                    _build_full_simulator_from_request(
                        req,
                        catalog_root_override=catalog_root,
                    )
                )
        except HTTPException as exc:
            await ws.send_json({"type": "error", "detail": str(exc.detail)})
            await ws.close()
            return
        except catalog_integrity.CatalogTamperedError as exc:
            # J-EXPERT-D10.RULE92 (2026-06-05) — Rule #92 closure. WS
            # twin of the REST 503 path above. The live-telemetry
            # operator sees the same Rule #92 detail the REST caller
            # would have seen (Rule #14 cross-protocol parity).
            await ws.send_json(
                {
                    "type": "error",
                    "detail": {
                        "message": "cannot start: catalog tampered (manifest drift)",
                        "reason": str(exc),
                        "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                        "preset": req.preset,
                    },
                }
            )
            await ws.close()
            return
        except catalog_integrity.CatalogManifestMissingError as exc:
            await ws.send_json(
                {
                    "type": "error",
                    "detail": {
                        "message": "cannot start: catalog manifest missing (strict mode)",
                        "reason": str(exc),
                        "rule": "Rule #92 — Runtime Catalog Integrity Discipline",
                    },
                }
            )
            await ws.close()
            return

        runner = None
        terminated_on_target_intercept = False
        _ws_run_snapshot = build_run_snapshot(
            _resolved_ws,
            ground_surface_kind=ground_surface_kind,
        )
        pos, vel, quat, omega = _initial_state_from_request(req)
        sim.initialize(pos, vel, quat, omega)

        # J-M3-SENSOR-FAULT-OPEN-LOOP — Rule #13 + Rule #99 transparency.
        # WS open-loop has no ClosedLoopRunner, so sensor faults are inert.
        from ._warnings import collect_sensor_fault_open_loop_warnings

        _ws_ol_warnings = collect_sensor_fault_open_loop_warnings(
            sensors_cfg=req.sensors,
            gnc_specified=False,  # we are in the open-loop branch
        )

        # J-AIR.4.1 (G5) — air-drop free-fall before ignition (same as the REST
        # run path so live-telemetry matches /api/runs — Rule #31 wizard parity).
        if (
            req.launch_mode is not None
            and req.launch_mode.mode == "air"
            and req.launch_mode.drop_delay_s > 0.0
        ):
            sim.set_drop_delay_s(float(req.launch_mode.drop_delay_s))

        # ----- live-command intake ----------------------------------------
        # Starlette's WebSocket is not safe for concurrent send from
        # multiple coroutines, so we drive both receive and send from
        # the main loop. Each tick we *non-blockingly* poll the WS for
        # an incoming live command, dispatch it to the simulator, and
        # ack synchronously. Polling is implemented via
        # ``asyncio.wait_for(receive_json(), 0)`` — if no message is
        # ready the timeout fires immediately and we resume the sim.
        _MODES = {
            "Auto": m13_py.sim.ControlMode.Auto,
            "Manual": m13_py.sim.ControlMode.Manual,
            "Hybrid": m13_py.sim.ControlMode.Hybrid,
        }

        async def poll_one_command(timeout: float) -> Optional[dict]:
            """Non-blocking single-message poll on the WebSocket.

            Returns the decoded JSON message, ``None`` on timeout, or
            ``None`` on remote disconnect. ``asyncio.wait_for`` cancels
            the inner ``receive_json`` coroutine when the timeout fires
            so the next call gets a fresh future — this keeps us within
            starlette's "one receiver at a time" rule even though we
            recreate the receive coroutine every loop iteration.
            """
            try:
                return await asyncio.wait_for(ws.receive_json(), timeout=timeout)
            except asyncio.TimeoutError:
                return None
            except WebSocketDisconnect:
                return None

        async def dispatch_command(msg: object) -> None:
            """Apply one live command + send its ack. Both directions
            of the WebSocket are owned by this coroutine, so no
            concurrent-send race is possible."""
            if not isinstance(msg, dict):
                await ws.send_json({"type": "error", "detail": "command must be an object"})
                return
            kind = msg.get("type")
            if kind == "command":
                fins = msg.get("fins")
                if fins is None:
                    sim.clear_fin_command()
                    await ws.send_json({"type": "ack", "kind": "command", "cleared": True})
                    return
                if (
                    not isinstance(fins, (list, tuple))
                    or len(fins) != 4
                    or not all(isinstance(x, (int, float)) for x in fins)
                ):
                    await ws.send_json({"type": "error", "detail": "fins must be 4 numbers"})
                    return
                sim.set_fin_command([float(x) for x in fins])
                await ws.send_json(
                    {"type": "ack", "kind": "command", "fins": list(sim.last_fin_override)}
                )
            elif kind == "mode":
                mode_name = msg.get("mode")
                target = _MODES.get(mode_name)
                if target is None:
                    await ws.send_json({"type": "error", "detail": f"unknown mode {mode_name!r}"})
                    return
                sim.set_control_mode(target)
                await ws.send_json({"type": "ack", "kind": "mode", "mode": mode_name})
            else:
                await ws.send_json({"type": "error", "detail": f"unknown message type {kind!r}"})

        # Step through manually so we can yield to the event loop between ticks.
        keep = True
        stream_every = max(1, int(round(req.history_min_dt / req.dt)))
        tick = 0
        try:
            while keep:
                # Drain every queued live command before stepping the
                # sim. A small (1 ms) timeout gives the event loop a
                # turn to flush any messages that the test client has
                # queued but not yet delivered to the handler — with
                # ``timeout=0.0`` the receive coroutine never actually
                # runs, so buffered messages are never observed.
                while True:
                    msg = await poll_one_command(timeout=0.001)
                    if msg is None:
                        break
                    await dispatch_command(msg)

                keep = sim.step([0.0, 0.0, 0.0, 0.0])
                tick += 1
                if tick % stream_every == 0:
                    # J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate.
                    # Skip the outbound WS frame when the telemetry_loss
                    # fault is active on the WS or Both channel.
                    if _is_telemetry_suppressed(
                        sim=sim, req=req, t_s=float(sim.time),
                        channel_filter="ws",
                    ):
                        continue
                    snap = _snapshot_with_ground_surface_kind(
                        SnapshotOut.from_snap(sim.snapshot),
                        ground_surface_kind,
                    )
                    # GEODETIC_TARGET_ECEF §6 (item 10) — attach the geodetic
                    # companion to the LIVE per-tick frame too, from the same
                    # origin used for the done history (req in scope), so a live
                    # globe consumer gets the same long-range geodetic truth the
                    # final history carries (no live↔final divergence — Rule #53).
                    _attach_geodetic_history(
                        [snap],
                        req.launch_latitude_deg,
                        req.launch_longitude_deg,
                        req.launch_altitude_hae_m,
                    )
                    snap_dict = snap.model_dump()
                    # R3.15.5 — runtime MDB validation. Violations are
                    # logged + audited inside the validator; we surface
                    # the count alongside the snapshot so the cockpit
                    # can render a "data hygiene" badge. The snapshot
                    # itself is *not* dropped — see SR-MDB-014: the
                    # WS stream is informational, the WS relay never
                    # silently swallows the source-of-truth payload.
                    _telem_validator = _get_telemetry_validator()
                    _violations = _telem_validator.check_snapshot(snap_dict, stream="ws_telemetry")
                    payload = {"type": "snapshot", "data": snap_dict}
                    if _violations:
                        payload["mdb_violations"] = [
                            {
                                "param": v.param,
                                "source_field": v.source_field,
                                "value": v.value,
                                "reason": v.reason,
                            }
                            for v in _violations
                        ]
                    try:
                        # NaN-safe (Rule #53): a divergent live tick has
                        # non-finite pos_ned; coerce NaN→null like REST.
                        await ws.send_json(_json_nan_safe(payload))
                    except WebSocketDisconnect:
                        return

            # One more drain to catch a command that arrived during the
            # very last tick before announcing termination.
            while True:
                msg = await poll_one_command(timeout=0.0)
                if msg is None:
                    break
                await dispatch_command(msg)

            # J-R7.RULE53.1 — D4-A + D4-B closure (cross-protocol response
            # parity, founding instance for Rule #53).
            #
            # Pre-fix the WS `done` event carried 3 fields
            # (`final_time` + `flight_phase` + `max_altitude`) while the
            # REST `RunResponse` body returned 50+ fields including
            # 11 sidecar reports (ablation/spin/wind/g_load/envelope/aero/
            # propulsion/seeker/rcs/launcher/acceptance) AND the 3 truth
            # peaks added in J-R7.RULE51 (peak_q_pa / peak_lateral_g /
            # impact_event). A Cinema Live mode operator watching a 6-DOF
            # run that violated max-Q in Stage 2.7 saw a green "successful"
            # vehicle frame because the envelope violation never crossed the
            # wire — the visual lied.
            #
            # The fix: the WS `done` event now carries the SAME aggregated
            # data the REST endpoint would, computed by the same helpers.
            # The `data` field is the full Pydantic `RunResponse`
            # (model_dump'd) so a TS consumer can pipe it through
            # `mapRunResponse` identically to a REST result. Bit-exact
            # parity with the REST round-trip (Rule #14 + Rule #53).
            #
            # The legacy 3 fields stay at the top level for backward
            # compatibility — pre-J-R7.RULE53 clients reading
            # `msg.final_time` continue to work bit-exactly. New clients
            # read `msg.data.*` for the full sidecar set.
            hist = [
                _snapshot_with_ground_surface_kind(
                    SnapshotOut.from_snap(s),
                    ground_surface_kind,
                )
                for s in sim.history
            ]
            # GEODETIC_TARGET_ECEF §6 (item 10) — dual-frame history. Mirror the
            # REST path exactly so the WS `done` RunResponse stays bit-parity
            # with the REST round-trip (Rule #14 + Rule #53).
            _attach_geodetic_history(
                hist,
                req.launch_latitude_deg,
                req.launch_longitude_deg,
                req.launch_altitude_hae_m,
            )
            try:
                # Use the same aggregation helpers the REST endpoint does.
                # The simulator is the same one we just stepped, so the
                # accumulators (peak_q_pa / peak_g_load / peak_geofence_
                # altitude_m / envelope_violated / etc.) are populated.
                wind_out_ws = _wind_report(
                    sim=sim,
                    nodes_supplied=(len(req.wind_profile) if req.wind_profile else 0),
                    steady_wind_ned=(
                        list(req.wind_ned)
                        if req.wind_ned is not None
                        else None
                    ),
                )
                # J-ENV-MSIS — sealed atmosphere-profile provenance (shared
                # helper, Rule #23/#61). None on legacy ISA runs.
                atmosphere_prov_out_ws = _atmosphere_provenance_report(req)
                gload_out_ws = _gload_report(sim=sim, g_load_max=req.g_load_max)
                envelope_out_ws = _envelope_report(sim=sim, req=req)

                # J-R7.RULE51 truth peaks: backend full-rate (not subsampled).
                peak_q_pa_truth_ws = float(sim.peak_q_pa)
                peak_lateral_g_truth_ws = float(sim.peak_g_load)
                # Honest end-of-run discriminator — shared helper (Rule #23 /
                # #61): identical ground-truth ground-return detection as the
                # REST path so the WS `done` event cannot drift (J-GNC-IMPACT-CLASSIFY).
                _last_snap_ws = hist[-1] if hist else None
                _impact_kind_ws, _impact_reason_ws = _classify_impact_kind(
                    final_phase=int(sim.flight_phase),
                    last_altitude_m=_ground_clearance_or_relative_altitude(
                        _last_snap_ws
                    ),
                    peak_altitude_m=float(sim.peak_geofence_altitude_m),
                    stop_on_ground_impact=bool(req.stop_on_ground_impact),
                    simulation_failure_reason=(
                        _DIVERGENCE_REASONS[int(sim.divergence_reason)]
                        if bool(sim.divergence_detected)
                        and (req.strict_physics_check or int(sim.divergence_reason) == 1)
                        and 0 <= int(sim.divergence_reason) < len(_DIVERGENCE_REASONS)
                        else None
                    ),
                    target_intercept=terminated_on_target_intercept,
                    navigation_failure_reason=(
                        f"navigation_failed:{int(runner.navigation_failure_reason)}"
                        if runner is not None and bool(runner.navigation_failed)
                        else None
                    ),
                )
                impact_event_out_ws = ImpactEvent(
                    kind=_impact_kind_ws,
                    t_s=float(sim.time),
                    altitude_m=(float(_last_snap_ws.altitude) if _last_snap_ws else 0.0),
                    geodetic_altitude_hae_m=(
                        _last_snap_ws.geodetic_altitude_m
                        if _last_snap_ws else None
                    ),
                    ground_clearance_m=(
                        _last_snap_ws.ground_clearance_m
                        if _last_snap_ws else None
                    ),
                    ground_surface_kind=ground_surface_kind,
                    reason=_impact_reason_ws,
                )
                peak_alt_ws = float(sim.peak_geofence_altitude_m)

                # J-M5 — WS open-loop sidecars (Rule #53 parity closure).
                # Pre-fix these were all None under the incorrect premise
                # "they need ClosedLoopRunner". In truth, only `acceptance`
                # needs the closed-loop pipeline (it measures control-loop
                # quality). The rest read from `sim` / `_aero_source` /
                # `_propulsion_source` / `hist` — all available here.

                # ── ablation ──
                _ablation_ws = _active_ablation_report(sim=sim, req=req)

                # ── spin ──
                _spin_ws = None
                if req.stabilization_mode == "spin":
                    _init_spin = req.initial_spin_rate_rad_s
                    _final_spin = float(sim.spin_omega_rad_s)
                    _decay = 0.0 if _init_spin <= 0.0 else max(0.0, 1.0 - _final_spin / _init_spin)
                    _spin_ws = SpinReport(
                        initial_spin_rate_rad_s=_init_spin,
                        final_spin_rate_rad_s=_final_spin,
                        final_stability_factor_sg=float(sim.spin_stability_factor_sg),
                        decay_fraction=_decay,
                    )

                # ── aero ──
                try:
                    _aero_env_count_ws = int(sim.aero_envelope_exceeded_count)
                except (AttributeError, TypeError, ValueError):
                    _aero_env_count_ws = 0
                _aero_mach_max_ws: Optional[float] = None
                _aero_ws = AeroReport(
                    source=_aero_source.source,
                    grid_mach_count=_aero_source.grid_mach_count,
                    grid_alpha_count=_aero_source.grid_alpha_count,
                    csv_path=_aero_source.csv_path,
                    override_filename=_aero_source.override_filename,
                    user_ca_multiplier=_aero_source.user_ca_multiplier,
                    envelope_exceeded_count=_aero_env_count_ws,
                    grid_mach_max=_aero_mach_max_ws,
                )

                # ── propulsion ──
                _propulsion_ws = None
                # REST/WS parity: catalog-owned live propulsion is just as
                # operator-relevant as an explicit request override.
                if _propulsion_source.kind != "solid":
                    _propulsion_ws = PropulsionReport(
                        kind=_propulsion_source.kind,
                        burn_time_s=_propulsion_source.burn_time_s,
                        total_impulse_Ns=_propulsion_source.total_impulse_Ns,
                        avg_thrust_sl_N=_propulsion_source.avg_thrust_sl_N,
                        avg_isp_s=_propulsion_source.avg_isp_s,
                        nozzle_exit_area_m2=_propulsion_source.nozzle_exit_area_m2,
                        propellant_consumed_kg=_propulsion_source.propellant_consumed_kg,
                        propellant_initial_kg=_propulsion_source.propellant_initial_kg,
                        reached_steady_state=_propulsion_source.reached_steady_state,
                        burned_to_grain_outer=_propulsion_source.burned_to_grain_outer,
                        used_throttle_profile=_propulsion_source.used_throttle_profile,
                        profile_waypoints=_propulsion_source.profile_waypoints,
                        min_throttle_commanded=_propulsion_source.min_throttle_commanded,
                        max_throttle_commanded=_propulsion_source.max_throttle_commanded,
                        cutoff_below_min_throttle_count=_propulsion_source.cutoff_below_min_throttle_count,
                    )

                # ── seeker (offline post-run analysis) ──
                _seeker_ws = None
                if req.seeker_override is not None and req.target_pose is not None:
                    try:
                        _sov_ws = req.seeker_override
                        _spec_ws = _seeker_factory.build_seeker_spec(
                            kind=_sov_ws.kind,
                            fov_half_angle_rad=_sov_ws.fov_half_angle_rad,
                            boresight_az_rad=_sov_ws.boresight_az_rad,
                            boresight_el_rad=_sov_ws.boresight_el_rad,
                            min_range_m=_sov_ws.min_range_m,
                            max_range_m=_sov_ws.max_range_m,
                            snr_threshold_db=_sov_ws.snr_threshold_db,
                            snr_saturation_db=_sov_ws.snr_saturation_db,
                            reference_range_m=_sov_ws.reference_range_m,
                            nominal_snr_db=_sov_ws.nominal_snr_db,
                            range_snr_exponent=_sov_ws.range_snr_exponent,
                            arw_sigma_rad=_sov_ws.arw_sigma_rad,
                            bias_sigma_rad=_sov_ws.bias_sigma_rad,
                            daylight_zenith_max_rad=_sov_ws.daylight_zenith_max_rad,
                            is_gimballed=_sov_ws.is_gimballed,
                            gimbal_az_limit_rad=_sov_ws.gimbal_az_limit_rad,
                            gimbal_el_limit_rad=_sov_ws.gimbal_el_limit_rad,
                        )
                        _tp_ws = req.target_pose
                        _target_ned_ws = tuple(_tp_ws.position_ned)
                        _summary_ws = _seeker_factory.simulate_seeker_trace(
                            _spec_ws,
                            sim.history,
                            target_position_ned=_target_ned_ws,
                            target_velocity_ned=tuple(_tp_ws.velocity_ned),
                            target_moving=_tp_ws.moving,
                            sun_zenith_rad=_sov_ws.sun_zenith_rad,
                            illuminator_on=_sov_ws.illuminator_on,
                            countermeasure=_sov_ws.countermeasure,
                            gimbal_spec=None,
                            initial_gimbal_state=None,
                            target_los_history=None,
                            scene_database=None,
                            live_image=None,
                            smoke_screens=_seeker_factory.build_smoke_instances(
                                _sov_ws.smoke_screens
                            ),
                        )
                        _seeker_ws = SeekerReport(
                            kind=_summary_ws.kind,
                            measurements_total=_summary_ws.measurements_total,
                            locked_ticks=_summary_ws.locked_ticks,
                            lock_acquired_time_s=_summary_ws.lock_acquired_time_s,
                            lock_lost_time_s=_summary_ws.lock_lost_time_s,
                            lock_duration_s=_summary_ws.lock_duration_s,
                            max_range_during_lock_m=_summary_ws.max_range_during_lock_m,
                            min_range_during_lock_m=_summary_ws.min_range_during_lock_m,
                            peak_snr_db=_summary_ws.peak_snr_db,
                            final_snr_db=_summary_ws.final_snr_db,
                            final_los_rate_dps_norm=_summary_ws.final_los_rate_dps_norm,
                            lost_of_lock_count=_summary_ws.lost_of_lock_count,
                            primary_fail_reason=_summary_ws.primary_fail_reason,
                            target_position_ned=list(_summary_ws.target_position_ned),
                            target_velocity_ned=list(_summary_ws.target_velocity_ned),
                            per_band_snr_db=_summary_ws.per_band_snr_db,
                            psf_fwhm_arcsec=_summary_ws.psf_fwhm_arcsec,
                            detector_noise_floor_dn=_summary_ws.detector_noise_floor_dn,
                            atmospheric_attenuation_db=_summary_ws.atmospheric_attenuation_db,
                            weather_condition=_summary_ws.weather_condition,
                            background_snr_mean_db=_summary_ws.background_snr_mean_db,
                            scene_type=_summary_ws.scene_type,
                            gimbal_settling_time_s=_summary_ws.gimbal_settling_time_s,
                            gimbal_slew_saturation_events=_summary_ws.gimbal_slew_saturation_events,
                            gimbal_max_los_rate_dps=_summary_ws.gimbal_max_los_rate_dps,
                            countermeasure_events=_summary_ws.countermeasure_events,
                            dsmac_correlation_peak=_summary_ws.dsmac_correlation_peak,
                            dsmac_position_fix_m=_summary_ws.dsmac_position_fix_m,
                        )
                    except Exception:
                        logger.exception("WS seeker post-run analysis failed")

                # ── rcs ──
                _rcs_ws = None
                if req.rcs_override is not None and sim.has_rcs_model:
                    _rcs_summary_ws = _rcs_factory.extract_rcs_summary(
                        model=sim.rcs_model,
                        initial_propellant_kg=req.rcs_override.initial_propellant_mass_kg,
                        initial_pressure_Pa=req.rcs_override.config.regulator_pressure_Pa,
                    )
                    _rcs_ws = RcsReport(
                        n_thrusters=_rcs_summary_ws.n_thrusters,
                        firing_counts=_rcs_summary_ws.firing_counts,
                        total_firings=_rcs_summary_ws.total_firings,
                        initial_propellant_kg=_rcs_summary_ws.initial_propellant_kg,
                        final_propellant_kg=_rcs_summary_ws.final_propellant_kg,
                        propellant_consumed_kg=_rcs_summary_ws.propellant_consumed_kg,
                        propellant_fraction_remaining=_rcs_summary_ws.propellant_fraction_remaining,
                        final_tank_pressure_Pa=_rcs_summary_ws.final_tank_pressure_Pa,
                        initial_tank_pressure_Pa=_rcs_summary_ws.initial_tank_pressure_Pa,
                        tank_pressure_ratio=_rcs_summary_ws.tank_pressure_ratio,
                        cumulative_impulse_Ns=_rcs_summary_ws.cumulative_impulse_Ns,
                        verdict=_rcs_summary_ws.verdict,
                        most_active_thruster=_rcs_summary_ws.most_active_thruster,
                        thruster_utilization=_rcs_summary_ws.thruster_utilization,
                        final_force_magnitude_N=_rcs_summary_ws.final_force_magnitude_N,
                        final_moment_magnitude_Nm=_rcs_summary_ws.final_moment_magnitude_Nm,
                    )

                # ── launcher ──
                _launcher_ws = launcher_release_metrics(sim)

                # ── success (terminal velocity gate) ──
                _success_ws: Optional[SuccessReport] = None
                _min_term_v_ws = req.min_terminal_velocity_mps
                if _min_term_v_ws is not None and _min_term_v_ws > 0.0:
                    _term_v_ws: Optional[float] = None
                    if hist:
                        _vn_ws = hist[-1].vel_ned
                        _sp_ws = math.sqrt(sum(c * c for c in _vn_ws))
                        if math.isfinite(_sp_ws):
                            _term_v_ws = float(_sp_ws)
                    _success_ws = SuccessReport(
                        min_terminal_velocity_mps=float(_min_term_v_ws),
                        terminal_velocity_mps=_term_v_ws,
                        terminal_velocity_met=(
                            bool(_term_v_ws >= _min_term_v_ws) if _term_v_ws is not None else None
                        ),
                    )

                # ── miss (ballistic impact-vs-aim) ──
                _miss_ws = None
                if req.target_pose is not None:
                    _miss_ws = compute_ballistic_impact_miss(
                        hist,
                        req.target_pose,
                        req.success_radius_m,
                        target_radius_m=req.target_radius_m,
                        success_tof_s=req.success_tof_s,
                    )

                _reliable_ws, _unreliable_reason_ws = _reliability_from_sim(
                    sim=sim, runner=runner
                )
                from .fault_reporting import build_fault_injection_report

                _fault_injection_ws = build_fault_injection_report(
                    req,
                    sim=sim,
                    runner=runner,
                    history=hist,
                    propulsion_burn_time_s=(
                        float(_propulsion_source.burn_time_s)
                        if _propulsion_source is not None
                        and getattr(
                            _propulsion_source,
                            "burn_time_s",
                            None,
                        )
                        is not None
                        else None
                    ),
                )
                from ._warnings import (
                    collect_navigation_degradation_warnings,
                    collect_navigation_failure_warnings,
                )

                _ws_post_warnings = collect_navigation_failure_warnings(
                    navigation_failed=False,
                    failure_reason=0,
                )
                _ws_post_warnings.extend(
                    collect_navigation_degradation_warnings(trace=[])
                )
                done_response = RunResponse(
                    preset=req.preset,
                    strict_physics_check=req.strict_physics_check,
                    duration=req.duration,
                    steps=len(hist),
                    final_time=sim.time,
                    max_altitude=peak_alt_ws,
                    flight_phase_final=sim.flight_phase,
                    peak_q_pa=peak_q_pa_truth_ws,
                    peak_lateral_g=peak_lateral_g_truth_ws,
                    reliable=_reliable_ws,
                    unreliable_reason=_unreliable_reason_ws,
                    impact_event=impact_event_out_ws,
                    launch_geodetic_at_run=(
                        GeodeticLaunchOrigin(
                            lat_deg=req.launch_latitude_deg,
                            lon_deg=req.launch_longitude_deg,
                            altitude_msl_m=req.launch_altitude_m,
                            altitude_hae_m=req.launch_altitude_hae_m,
                        )
                        if req.launch_latitude_deg is not None
                        and req.launch_longitude_deg is not None
                        and req.launch_altitude_hae_m is not None
                        else None
                    ),
                    target_geodetic_at_run=req.target_geodetic,
                    target_pose_at_run=req.target_pose,
                    history=hist,
                    gnc_trace=None,
                    # J-GNC-UI-05 §5.9 — subsystem health stays in cross-protocol
                    # parity (Rule #53) with the REST result: derived from the
                    # same runner.trace even though the full per-tick trace is
                    # omitted from the WS payload for size.
                    subsystem_health=derive_subsystem_health(
                        [GncTraceSampleOut.from_sample(s) for s in runner.trace]
                        if runner is not None and getattr(runner, "trace", None)
                        else None
                    ),
                    guidance_reference_package=req.guidance_reference_package,
                    # J-FRG-CLOSED-LOOP-BACKEND-PARITY (Phase 3) — open-loop WS
                    # branch: gnc_mode is never fused_reserve here (that path
                    # delegates to run_sim), so this stays None (Rule #36).
                    frg_execution=build_frg_execution(req, runner),
                    ablation=_ablation_ws,
                    spin=_spin_ws,
                    wind=wind_out_ws,
                    atmosphere_provenance=atmosphere_prov_out_ws,
                    g_load=gload_out_ws,
                    envelope=envelope_out_ws,
                    aero=_aero_ws,
                    propulsion=_propulsion_ws,
                    seeker=_seeker_ws,
                    rcs=_rcs_ws,
                    # acceptance needs ClosedLoopRunner (control-loop
                    # quality metrics) — stays None on open-loop.
                    acceptance=None,
                    launcher=(
                        _launcher_ws.model_dump()
                        if _launcher_ws is not None
                        else None
                    ),
                    success=_success_ws,
                    miss=_miss_ws,
                    warnings=[*_ws_ol_warnings, *_ws_post_warnings],
                    fault_injection=_fault_injection_ws,
                    run_snapshot=_ws_run_snapshot,
                    # J-CWE-PHASE7-CALIBRATION-ECHO — echo on WS path too.
                    calibration_echo=req.calibration_override,
                )
                done_payload: dict = {
                    "type": "done",
                    # Legacy 3-field shape (pre-J-R7.RULE53 clients).
                    "final_time": sim.time,
                    "flight_phase": sim.flight_phase,
                    "max_altitude": peak_alt_ws,
                    # J-R7.RULE53.1 — full sidecar payload, identical
                    # shape to the REST `/api/runs` body so a TS consumer
                    # can pipe it through `mapRunResponse` 1:1.
                    "data": done_response.model_dump(),
                }
            except Exception as exc:  # noqa: BLE001
                # A partial legacy-shaped success would conceal that the
                # authoritative RunResponse and its identity snapshot were
                # never produced. Fail the protocol loudly instead.
                logger.exception(
                    "WS done aggregation failed",
                )
                await ws.send_json(
                    {
                        "type": "error",
                        "detail": (
                            "terminal run aggregation failed: "
                            f"{type(exc).__name__}: {exc}"
                        ),
                    }
                )
                raise RuntimeError(
                    "terminal WebSocket run aggregation failed"
                ) from exc
            # NaN-safe send (covers both the full and fallback payloads): a
            # divergent run makes pos_ned / peaks / final_time non-finite;
            # coerce NaN→null to mirror the REST body (Rule #53 parity).
            await ws.send_json(_json_nan_safe(done_payload))
        finally:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                logger.exception("telemetry stream tick failed")

    # ---------------------------------------------------------------------
    # Persistent-store hydration at boot (D-MIS "mission not found after
    # restart"). The mission / vehicle / scenario stores are SQLite
    # write-through with an in-memory cache that _ensure_db() fills from
    # disk. The vehicle read path calls _ensure_db() on every list/get, but
    # the mission read paths (list/get) and the sign/patch mutators read
    # the cache directly WITHOUT it — so on a fresh process the first
    # request after a restart saw an empty store and 404'd every
    # pre-restart mission ("mission '…' not found"), even though the row was
    # on disk. Hydrate every persistent store once here so the cache
    # mirrors disk before the first request regardless of which accessor is
    # hit first (Rule #15 single chokepoint; the store docstrings already
    # promise "On startup, _load_all_from_db() populates the dict"). Runs at
    # import time via `app = create_app()` — before uvicorn serves traffic.
    from . import scenarios as _scenarios_boot

    for _store_mod in (vehicles, missions, _scenarios_boot):
        _store_mod._ensure_db()

    # The audit ledger used to hydrate only on the first approval append. A
    # signing-key mismatch therefore left /api/health green and surfaced as a
    # confusing 503 only after the operator entered a workflow. Runtime modes
    # must prove the ledger at boot; tests retain their per-test path fixture
    # and exercise audit._ensure_db() explicitly.
    _hydrate_audit_ledger_at_startup()

    @app.exception_handler(audit.AuditChainCorruptError)
    async def _audit_chain_corrupt_handler(
        _request: Request,
        exc: audit.AuditChainCorruptError,
    ) -> JSONResponse:
        """Sign/approve paths call ``audit.append_internal`` which replays the
        on-disk chain — corruption must surface as 503 with remediation, not
        an opaque 500 (Rule #13 + Rule #66)."""
        return JSONResponse(
            status_code=503,
            content={"detail": audit.audit_chain_error_http_detail(exc)},
        )

    return app


app = create_app()
