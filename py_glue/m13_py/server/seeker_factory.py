"""J-R3.6.6 — Seeker post-run analysis factory.

The C++ ``SeekerModel`` (R3.6.3, ``core_cpp/include/jihad/gnc/
seeker_model.hpp``) is stateless: every measurement is a pure function
of (vehicle ``NavState``, ``TargetState``, ``SeekerSpec``, noise
samples). That makes it trivially driveable as a **post-run analysis**
pass: the host ``Simulator`` runs unchanged (no ABI break, no DAL-A
reviewer gate), and we walk the finished ``sim.history`` offline,
calling ``SeekerModel.measure`` for every snapshot.

Why post-run instead of live-attached
-------------------------------------

A live attachment would have to:

* Extend ``Simulator`` to carry a ``SeekerModel`` member.
* Compute target state + noise samples per tick inside the engine.
* Surface the measurement on every ``SimSnapshot`` (ABI bump).
* Pass a DAL-A reviewer because flight code runs on the same class
  (Rule #2 Hardware-First).

For Stage 4 wizard usage (operator wants a "did my seeker lock?"
audit), the live path is overkill. Post-run analysis:

* Reproduces the per-tick measurement bit-exactly (no noise samples
  fed in ⇒ deterministic).
* Aggregates a single ``SeekerTraceSummary`` the wizard renders.
* Has zero impact on legacy runs (only fires when the wizard sets
  ``RunRequest.seeker_override``).

The closed-loop integration (seeker → guidance backend) is a separate
session inside Track B once the closed-loop runner needs target-state
inputs; this module deliberately closes the audit dimension only.

@req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import m13_py

from m13_py.server.seeker_snr_physics import (
    SeekerPhysicsConfig,
    build_seeker_physics_config,
    compute_snr_from_physics,
)
from m13_py.server.seeker_report_extensions import compute_extensions


# ---------------------------------------------------------------------------
# Constants — used by the spec validator + tests.
# ---------------------------------------------------------------------------
SEEKER_KINDS: Tuple[str, ...] = (
    "IR",
    "RFActive",
    "RFSemiActive",
    "Optical",
    "Multispectral",
)


# ---------------------------------------------------------------------------
# SeekerTraceSummary — what /api/runs surfaces as RunResponse.seeker
# ---------------------------------------------------------------------------
@dataclass
class SeekerTraceSummary:
    """Aggregated per-run seeker performance summary."""

    kind: str                                # "IR" / "RFActive" / ...
    measurements_total: int                  # number of ticks walked
    locked_ticks: int                        # ticks where lock == True
    lock_acquired_time_s: Optional[float]    # first time lock == True
    lock_lost_time_s: Optional[float]        # last time lock == True
    lock_duration_s: float                   # cumulative seconds locked
    max_range_during_lock_m: float           # 0 if never locked
    min_range_during_lock_m: float           # 0 if never locked or passive
    peak_snr_db: float                       # max SNR observed while locked
    final_snr_db: float                      # SNR at the last locked tick
    final_los_rate_dps_norm: float           # |LOS rate| (deg/s) at final tick
    lost_of_lock_count: int                  # locked → not-locked transitions
    primary_fail_reason: str                 # most common FailReason label
    target_position_ned: Tuple[float, float, float]
    target_velocity_ned: Tuple[float, float, float]

    # ── J-R11.8.2-BACKEND — Extended physics metrics (all Optional) ──────
    # Every field below defaults to ``None`` so the legacy invocation
    # ``simulate_seeker_trace(spec, history, target_position_ned=…)``
    # without any new kwargs produces an all-``None`` extension block
    # and the Stage 4 panel hides every R11.x section (bit-exact with
    # the pre-R11.8.2 contract).  Populated only when the caller opts
    # in via ``physics_config`` / ``per_tick_gimbal_verdicts`` /
    # ``smoke_screens`` / ``spec.enable_dsmac``.
    #
    # 1:1 mirror of ``SeekerReport`` extensions in
    # ``web/src/api/sim.ts`` and the matching Pydantic block in
    # ``schemas.py``.
    #
    # @req SR-SEE-REPORT-EXT-001
    per_band_snr_db: Optional[Dict[str, float]] = None
    psf_fwhm_arcsec: Optional[float] = None
    detector_noise_floor_dn: Optional[float] = None
    atmospheric_attenuation_db: Optional[float] = None
    weather_condition: Optional[str] = None
    background_snr_mean_db: Optional[float] = None
    scene_type: Optional[str] = None
    gimbal_settling_time_s: Optional[float] = None
    gimbal_slew_saturation_events: Optional[int] = None
    gimbal_max_los_rate_dps: Optional[float] = None
    countermeasure_events: Optional[List[Dict[str, Any]]] = None
    dsmac_correlation_peak: Optional[float] = None
    dsmac_position_fix_m: Optional[float] = None


# ---------------------------------------------------------------------------
# Spec builder
# ---------------------------------------------------------------------------
def build_seeker_spec(
    *,
    kind: str,
    fov_half_angle_rad: float = 0.087,
    boresight_az_rad: float = 0.0,
    boresight_el_rad: float = 0.0,
    min_range_m: float = 50.0,
    max_range_m: float = 30000.0,
    snr_threshold_db: float = 8.0,
    snr_saturation_db: float = 25.0,
    reference_range_m: float = 1000.0,
    nominal_snr_db: float = 20.0,
    range_snr_exponent: float = 4.0,
    arw_sigma_rad: float = 5.0e-4,
    bias_sigma_rad: float = 1.0e-3,
    daylight_zenith_max_rad: float = math.pi / 2,
    is_gimballed: bool = False,
    gimbal_az_limit_rad: float = math.pi,
    gimbal_el_limit_rad: float = math.pi / 2,
):
    """Build a SeekerSpec mirroring the wizard's payload.

    Validation matches the C++ side's invariants but runs Python-side
    so the FastAPI layer can surface a clean 422 before any C++
    allocation happens.

    J-R7.CH8.4 — when ``is_gimballed`` the post-run report's gimbal
    envelope gate is enabled with the operator's az/el travel limits
    (the SAME envelope the live SeekerLosModel gates on, Rule #23).
    """
    if kind not in SEEKER_KINDS:
        raise ValueError(
            f"unknown seeker kind {kind!r} — must be one of {SEEKER_KINDS}"
        )
    if not (fov_half_angle_rad > 0.0):
        raise ValueError("fov_half_angle_rad must be > 0")
    if not (max_range_m > min_range_m):
        raise ValueError("max_range_m must exceed min_range_m")
    if not (snr_saturation_db > snr_threshold_db):
        raise ValueError("snr_saturation_db must exceed snr_threshold_db")
    if not (reference_range_m > 0.0):
        raise ValueError("reference_range_m must be > 0")
    if min_range_m < 0.0:
        raise ValueError("min_range_m must be >= 0")

    spec = m13_py.seeker.SeekerSpec()
    spec.kind = getattr(m13_py.seeker.SeekerKind, kind)
    spec.fov_half_angle_rad = fov_half_angle_rad
    spec.boresight_az_rad = boresight_az_rad
    spec.boresight_el_rad = boresight_el_rad
    spec.min_range_m = min_range_m
    spec.max_range_m = max_range_m
    spec.snr_threshold_db = snr_threshold_db
    spec.snr_saturation_db = snr_saturation_db
    spec.reference_range_m = reference_range_m
    spec.nominal_snr_db = nominal_snr_db
    spec.range_snr_exponent = range_snr_exponent
    spec.arw_sigma_rad = arw_sigma_rad
    spec.bias_sigma_rad = bias_sigma_rad
    spec.daylight_zenith_max_rad = daylight_zenith_max_rad
    # J-R7.CH8.4 — enable the post-run gimbal envelope gate (write-back the
    # nested gimbal spec so the pybind value chain persists the limits).
    spec.is_gimballed = bool(is_gimballed)
    if is_gimballed:
        gctrl = spec.gimbal
        dyn = gctrl.dynamics
        dyn.angle_limit_rad = [gimbal_az_limit_rad, gimbal_el_limit_rad]
        gctrl.dynamics = dyn
        spec.gimbal = gctrl
    return spec


def build_smoke_instances(specs: Optional[List[Any]]) -> List[Any]:
    """J-R7.CH8.5 — build C++ ``SmokeInstance`` objects from wire
    ``SmokeScreenSpec``s. Shared (Rule #23) by the LIVE wire
    (app.py → SeekerLosConfig.smoke_screens) and the POST-RUN analyser
    (simulate_seeker_trace) so the report and the intercept obscure on
    the SAME deployed screens. Returns [] for None / empty input.
    """
    if not specs:
        return []
    out: List[Any] = []
    for ss in specs:
        inst = m13_py.gnc.SmokeInstance()
        inst.deploy_time_s = float(ss.deploy_time_s)
        inst.deploy_position_m = [float(x) for x in ss.deploy_position_ned]
        inst.spec.kind = getattr(m13_py.gnc.SmokeKind, ss.kind)
        inst.spec.initial_density_kg_m3 = float(ss.initial_density_kg_m3)
        inst.spec.expansion_rate_m_s = float(ss.expansion_rate_m_s)
        inst.spec.max_radius_m = float(ss.max_radius_m)
        inst.spec.density_decay_tau_s = float(ss.density_decay_tau_s)
        out.append(inst)
    return out


# ---------------------------------------------------------------------------
# Helpers — kind / fail-reason string handling
# ---------------------------------------------------------------------------
def _kind_to_str(kind_enum) -> str:
    """Strip pybind enum repr down to its tail label (``IR``, ``RFActive``)."""
    raw = repr(kind_enum)
    # Pybind enums repr as "<SeekerKind.IR: 0>"; str() returns "SeekerKind.IR".
    text = str(kind_enum)
    if "." in text:
        return text.split(".", 1)[1]
    # Some pybind builds repr enums as plain int; fall back to attr name.
    for name in SEEKER_KINDS:
        if getattr(m13_py.seeker.SeekerKind, name) == kind_enum:
            return name
    return raw


def _fail_reason_to_str(fr) -> str:
    text = str(fr)
    if "." in text:
        return text.split(".", 1)[1]
    return text


# ---------------------------------------------------------------------------
# Post-run trace
# ---------------------------------------------------------------------------
def simulate_seeker_trace(
    spec,
    history,
    *,
    target_position_ned: Tuple[float, float, float],
    target_velocity_ned: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    target_moving: bool = False,
    sun_zenith_rad: float = 0.0,
    illuminator_on: bool = True,
    countermeasure: bool = False,
    physics_config: Optional[SeekerPhysicsConfig] = None,
    # ── J-R11.8.2-BACKEND new kwargs (optional, backward-compat) ─────────
    per_tick_gimbal_verdicts: Optional[List[str]] = None,
    smoke_screens: Optional[List[Any]] = None,
    # ── J-R11.8.2-SWAP batch #5 — real-pybind kwargs wiring ──────────────
    gimbal_spec: Any = None,
    initial_gimbal_state: Any = None,
    target_los_history: Optional[List[Tuple[float, float]]] = None,
    scene_database: Optional[List[Any]] = None,
    live_image: Any = None,
) -> SeekerTraceSummary:
    """Walk a finished ``sim.history`` and emit a ``SeekerTraceSummary``.

    Each snapshot is mapped to a ``NavState`` + ``TargetState`` and
    pushed through ``SeekerModel.measure``. Noise samples are zero —
    the wizard surfaces nominal-case behaviour; full Monte-Carlo runs
    use the dedicated Monte-Carlo studio (R3.9.2) and bypass this
    summary entirely.

    The optional ``per_tick_gimbal_verdicts`` / ``smoke_screens``
    kwargs (J-R11.8.2-BACKEND) populate the 7 extension groups on
    the returned summary.  When omitted (the legacy invocation) the
    extension fields stay ``None`` and the response is bit-exact
    identical to the pre-R11.8.2 contract.

    @req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003 SR-SEE-REPORT-EXT-001
    """
    if len(history) == 0:
        raise ValueError("simulate_seeker_trace: history must be non-empty")

    model = m13_py.seeker.SeekerModel()

    target = m13_py.gnc.TargetState()
    target.pos_ned_launch = list(target_position_ned)
    target.has_pos_ned_launch = True
    target.vel_ned = list(target_velocity_ned)
    target.moving = target_moving

    measurements_total = 0
    locked_ticks = 0
    lock_acquired_time: Optional[float] = None
    lock_lost_time: Optional[float] = None
    max_range_during_lock = 0.0
    min_range_during_lock = math.inf
    peak_snr_db = -math.inf
    final_snr_db = 0.0
    final_los_rate_norm = 0.0
    lost_of_lock = 0
    previous_locked = False
    fail_counts: Dict[str, int] = {}

    for snap in history:
        nav = m13_py.gnc.NavState()
        nav.t = snap.t
        nav.pos_ned = list(snap.pos_ned)
        nav.vel_ned = list(snap.vel_ned)
        nav.quat = list(snap.quat)
        nav.omega_body = list(snap.omega_body)
        nav.mass = snap.mass
        nav.alt = snap.altitude

        inputs = m13_py.seeker.SeekerInputs()
        inputs.vehicle = nav
        inputs.target = target
        inputs.sun_zenith_rad = sun_zenith_rad
        inputs.illuminator_on = illuminator_on
        inputs.countermeasure = countermeasure
        # arw_body + bias_body default to zero — deterministic nominal run.
        # J-R7.CH8.5 — feed the deployed smoke screens + sim time so the
        # post-run report's measure() gate obscures on the SAME screens the
        # live SeekerLosModel::transmits does (Rule #23 single source). Only
        # real C++ SmokeInstance objects (the production app.py path via
        # build_smoke_instances) drive the measure() gate; the telemetry path
        # (compute_extensions below) separately accepts duck-typed instances for
        # the countermeasure-event report, so a non-SmokeInstance list (a
        # telemetry-only caller) skips the C++ gate it does not exercise.
        if smoke_screens and all(
            isinstance(s, m13_py.gnc.SmokeInstance) for s in smoke_screens
        ):
            inputs.smoke_screens = smoke_screens
            inputs.t_now_s = float(snap.t)

        m = model.measure(spec, inputs)
        measurements_total += 1

        if physics_config is not None:
            kind_str = _kind_to_str(spec.kind)
            rng = float(m.range_m) if m.range_m >= 0 else 0.0
            if rng <= 0.0:
                dx = float(target.pos_ned_launch[0]) - float(snap.pos_ned[0])
                dy = float(target.pos_ned_launch[1]) - float(snap.pos_ned[1])
                dz = float(target.pos_ned_launch[2]) - float(snap.pos_ned[2])
                rng = math.sqrt(dx * dx + dy * dy + dz * dz)

            physics_snr = compute_snr_from_physics(
                seeker_kind=kind_str,
                range_m=rng,
                sun_zenith_rad=sun_zenith_rad,
                ir_target=physics_config.ir_target,
                visual_target=physics_config.visual_target,
                rf_target=physics_config.rf_target,
                atmosphere=physics_config.atmosphere,
                clutter=physics_config.clutter,
                detector=physics_config.detector,
                nominal_snr_db=float(m.snr_db),
            )
            m.snr_db = physics_snr

        if m.locked:
            locked_ticks += 1
            if lock_acquired_time is None:
                lock_acquired_time = float(snap.t)
            lock_lost_time = float(snap.t)
            r = float(m.range_m)
            if r >= 0:
                if r > max_range_during_lock:
                    max_range_during_lock = r
                if r < min_range_during_lock:
                    min_range_during_lock = r
            snr = float(m.snr_db)
            if snr > peak_snr_db:
                peak_snr_db = snr
            final_snr_db = snr
            los_rate = m.los_rate_body_dps
            lx = float(los_rate[0])
            ly = float(los_rate[1])
            lz = float(los_rate[2])
            final_los_rate_norm = math.sqrt(lx * lx + ly * ly + lz * lz)
        else:
            label = _fail_reason_to_str(m.fail_reason)
            fail_counts[label] = fail_counts.get(label, 0) + 1

        if previous_locked and not m.locked:
            lost_of_lock += 1
        previous_locked = m.locked

    # Aggregate-stage post-processing
    if locked_ticks > 0 and len(history) >= 2:
        # Average tick spacing (history may be down-sampled by
        # `history_min_dt`).
        dt = (history[-1].t - history[0].t) / (len(history) - 1)
        lock_duration_s = locked_ticks * dt
    else:
        lock_duration_s = 0.0

    if min_range_during_lock == math.inf:
        min_range_during_lock = 0.0
    if peak_snr_db == -math.inf:
        peak_snr_db = 0.0

    primary_fail = "None"
    if fail_counts:
        primary_fail = max(fail_counts.items(), key=lambda kv: kv[1])[0]

    kind_str = _kind_to_str(spec.kind)

    ext = compute_extensions(
        spec=spec,
        history=history,
        target_position_ned=tuple(float(x) for x in target_position_ned),
        physics_config=physics_config,
        per_tick_gimbal_verdicts=per_tick_gimbal_verdicts,
        smoke_screens=smoke_screens,
        gimbal_spec=gimbal_spec,
        initial_gimbal_state=initial_gimbal_state,
        target_los_history=target_los_history,
        scene_database=scene_database,
        live_image=live_image,
    )

    return SeekerTraceSummary(
        kind=kind_str,
        measurements_total=measurements_total,
        locked_ticks=locked_ticks,
        lock_acquired_time_s=lock_acquired_time,
        lock_lost_time_s=lock_lost_time,
        lock_duration_s=lock_duration_s,
        max_range_during_lock_m=max_range_during_lock,
        min_range_during_lock_m=min_range_during_lock,
        peak_snr_db=peak_snr_db,
        final_snr_db=final_snr_db,
        final_los_rate_dps_norm=final_los_rate_norm,
        lost_of_lock_count=lost_of_lock,
        primary_fail_reason=primary_fail,
        target_position_ned=tuple(float(x) for x in target_position_ned),
        target_velocity_ned=tuple(float(x) for x in target_velocity_ned),
        per_band_snr_db=ext.per_band_snr_db,
        psf_fwhm_arcsec=ext.psf_fwhm_arcsec,
        detector_noise_floor_dn=ext.detector_noise_floor_dn,
        atmospheric_attenuation_db=ext.atmospheric_attenuation_db,
        weather_condition=ext.weather_condition,
        background_snr_mean_db=ext.background_snr_mean_db,
        scene_type=ext.scene_type,
        gimbal_settling_time_s=ext.gimbal_settling_time_s,
        gimbal_slew_saturation_events=ext.gimbal_slew_saturation_events,
        gimbal_max_los_rate_dps=ext.gimbal_max_los_rate_dps,
        countermeasure_events=ext.countermeasure_events,
        dsmac_correlation_peak=ext.dsmac_correlation_peak,
        dsmac_position_fix_m=ext.dsmac_position_fix_m,
    )
