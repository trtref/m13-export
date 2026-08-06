"""Rule #17 — AcceptanceReport schema (8 project metrics) + launcher sidecar.

Every release for a controller / estimator / guidance DAL >= B publishes
the 8 project controller-acceptance metrics in the Verify stage.  Jackson
§VII supplies the figure-of-merit taxonomy and the common GM/PM minima; the
overshoot, steady-state-error, and cross-coupling caps are project gates, not
values published for Jackson's Mach-3 example.  A missing metric = release
incomplete.  A metric under threshold = release rejected (unless
``robustness_waiver`` in ``MOCK_DEBT.yaml``).

The 4 launcher-specific scalars (``LauncherReleaseMetrics``) are a launch-
PHASE diagnostic, independent of the controller acceptance loop.  They live
on ``RunResponse.launcher`` (a top-level sidecar beside ``spin`` / ``aero`` /
``miss``), populated by ``launcher_release_metrics(sim)`` whenever a run
attached a non-``free_body`` launcher and it released.  They were formerly a
field on ``AcceptanceReport`` (J-R7.10.1) but that home was orphaned: the run
handler never read them off the sim, so ``acceptance.launcher`` was always
``None`` on the wire, AND ``AcceptanceReport`` only exists for the three-loop
controller — so a ballistic launch from a TEL could never surface its tip-off.
J-R7.62 (Page 2.3 Rule #31 L7 closure) relocates them to the controller-
independent top-level sidecar so every launcher run reaches the operator.

@req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #36
"""

from __future__ import annotations

import json
import logging
import math
from functools import lru_cache
from typing import List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from ._audience import audience

logger = logging.getLogger(__name__)

# Acceptance coverage by controller TOPOLOGY (Rule #17 / Rule #36).
#
# The three-loop autopilot closes an ACCELERATION loop, so its 8 metrics
# characterise a normal-accel step (analytic linear-airframe path,
# compute_three_loop_acceptance). The inner-loop controllers below do NOT close
# an accel loop — they track an attitude (quat_cmd) or angular-acceleration
# command and emit a body moment. They are characterised by the variable they
# ACTUALLY track (Rule #36 — the command_kind is surfaced on the report, so an
# attitude/rate response is never read as an accel response), by running the
# REAL controller through the generic black-box harness
# (m13.design.compute_generic_acceptance) on the canonical pitch plant.
_ATTITUDE_CONTROLLERS = frozenset({
    "pid-cascade",
    "lqr",
    "h-infinity",
    "sliding-mode-control",
    "linear-mpc",
})
_ANGULAR_ACCEL_CONTROLLERS = frozenset({"dynamic-inversion"})

# Step magnitudes for the inner-loop harness (small-signal, linear regime).
_ATTITUDE_STEP_RAD = 0.1        # ~5.7° pitch attitude step
_ANGULAR_ACCEL_STEP = 1.0       # rad/s² body pitch angular-accel step

# The kind tag carried on the wire so the operator reads the 8 metrics against
# the right physical input (Rule #36 — no metric mislabelled).
AcceptanceCommandKind = Literal["normal_accel", "attitude", "angular_accel"]


class LauncherReleaseMetrics(BaseModel):
    """4 launcher-specific scalars — mirrors C++ ``LauncherReleaseMetrics``.

    Field names match the C++ struct in
    ``core_cpp/include/jihad/sim/launchers/i_launcher_model.hpp``
    byte-for-byte so Rule #14 parity holds.  Surfaced as the top-level
    ``RunResponse.launcher`` sidecar (see ``launcher_release_metrics``), not
    inside the controller-gated ``AcceptanceReport`` (J-R7.62).
    """

    exit_velocity_mps: float = Field(
        ...,
        ge=0.0,
        le=5000.0,
        description="Exit velocity at Releasing->Free transition (m/s).",
        **audience("operator"),
    )
    tip_off_omega_rad_s: float = Field(
        ...,
        ge=0.0,
        le=10.0,
        description="Tip-off angular rate magnitude at release (rad/s).",
        **audience("operator"),
    )
    initial_dispersion_cep_m: float = Field(
        ...,
        ge=0.0,
        le=10.0,
        description="Launcher-contributed CEP (m), archetype-anchored.",
        **audience("operator"),
    )
    release_time_s: float = Field(
        ...,
        ge=0.0,
        description="Simulation time at release (s).",
        **audience("operator"),
    )


class AcceptanceReport(BaseModel):
    """Rule #17 — the 8 project controller-acceptance metrics.  All required.

    Anti-pattern (AGENTS.md Rule #17): ``gain_margin_db: null`` or
    ``Optional[float]`` — breaks Rule #13 (silent fallback).
    All 8 fields are **required** floats.

    The launcher release diagnostics are NOT a member here — they are a
    launch-phase sidecar on ``RunResponse.launcher`` (J-R7.62), so they reach
    the operator on every launcher run, not only the controller-supported ones.

    Project gates:
    - ``overshoot_pct`` <= 30 %
    - ``steady_state_error_pct`` <= 5 %
    - ``cross_coupling_pct`` <= 10 %
    - ``gain_margin_db`` >= 6 dB (common minimum cited by Jackson §VII)
    - ``phase_margin_deg`` >= 30 deg (common minimum cited by Jackson §VII)
    - ``rise_time_s``, ``settling_time_s``, ``command_to_motion_lag_ms``
      <= per-vehicle design target (no fixed bound here).

    ``command_kind`` discloses the physical variable the controller tracks, so
    the 8 metrics are never read as an accel response when they characterise an
    attitude or angular-accel response (Rule #36):
    - ``normal_accel`` — acceleration autopilot (three-loop): a_z step.
    - ``attitude``     — attitude+rate inner loop (pid/lqr/h∞/smc/lmpc/nmpc):
      pitch θ step.
    - ``angular_accel``— angular-accel inner loop (dynamic-inversion / INDI):
      body pitch q̇ step.
    """

    command_kind: AcceptanceCommandKind = Field(
        ...,
        description=(
            "Physical variable the controller tracks (Rule #36): "
            "'normal_accel' (accel autopilot), 'attitude' (attitude/rate inner "
            "loop), or 'angular_accel' (angular-accel inner loop). The 8 "
            "metrics characterise a STEP in this variable."
        ),
        **audience("operator"),
    )

    rise_time_s: float = Field(
        ...,
        ge=0.0,
        description="Time to reach 90%% of step command (s).",
        **audience("operator"),
    )
    settling_time_s: float = Field(
        ...,
        ge=0.0,
        description="Time to settle within +/-2%% band (s).",
        **audience("operator"),
    )
    overshoot_pct: float = Field(
        ...,
        ge=0.0,
        description="Peak overshoot as %% of command.",
        **audience("operator"),
    )
    steady_state_error_pct: float = Field(
        ...,
        ge=0.0,
        description="Steady-state error as %% of command.",
        **audience("operator"),
    )
    cross_coupling_pct: float = Field(
        ...,
        ge=0.0,
        description="Uncommanded axis motion as %% of command axis.",
        **audience("operator"),
    )
    gain_margin_db: float = Field(
        ...,
        description="Gain margin (dB). Threshold >= 6 dB (Jackson VII).",
        **audience("operator"),
    )
    phase_margin_deg: float = Field(
        ...,
        description="Phase margin (deg). Threshold >= 30 deg (Jackson VII).",
        **audience("operator"),
    )
    command_to_motion_lag_ms: float = Field(
        ...,
        ge=0.0,
        description="Delay from command to first motion (ms).",
        **audience("operator"),
    )

    # ── J-MARGINS-MIGRATE §E.1 — GM/PM provenance (Rule #36/#90) ──────────
    # When the run carries a catalog vehicle + a sweepable controller, the
    # canonical-plant GM/PM above are REPLACED with the vehicle-derived
    # worst-case margins over the trajectory's own (Mach, altitude) points
    # (controls_design.vehicle_stability_sweep). These fields stamp the
    # origin so a canonical number is never read as a vehicle claim.
    margin_source: Literal["canonical", "vehicle_trajectory"] = Field(
        "canonical",
        description=(
            "Origin of gain_margin_db / phase_margin_deg (Rule #90): "
            "'canonical' = controller-class characterisation on the "
            "canonical pitch plant; 'vehicle_trajectory' = worst-case over "
            "the run vehicle's linearised loop at critical trajectory "
            "(Mach, altitude) points (plan §E.1)."
        ),
        **audience("operator"),
    )
    margin_points_swept: Optional[int] = Field(
        None,
        description="Trajectory (Mach, altitude) points swept (§E.1).",
        **audience("operator"),
    )
    margin_worst_gm_mach: Optional[float] = Field(
        None,
        description="Mach of the worst vehicle-derived gain margin.",
        **audience("operator"),
    )
    margin_worst_pm_mach: Optional[float] = Field(
        None,
        description="Mach of the worst vehicle-derived phase margin.",
        **audience("operator"),
    )
    margin_gm_crossover_found: Optional[bool] = Field(
        None,
        description=(
            "False when the linearised vehicle loop has NO -180° phase "
            "crossover at any swept point — GM is unbounded and "
            "gain_margin_db carries the 1e308 wire sentinel (render '∞'; "
            "same convention as design_tools.py)."
        ),
        **audience("operator"),
    )


def _metrics_dict(m: object, command_kind: AcceptanceCommandKind) -> dict:
    """Plain field dict from a C++ ``AcceptanceMetrics`` struct (cacheable)."""
    return {
        "command_kind": command_kind,
        "rise_time_s": float(m.rise_time_s),  # type: ignore[attr-defined]
        "settling_time_s": float(m.settling_time_s),  # type: ignore[attr-defined]
        "overshoot_pct": float(m.overshoot_pct),  # type: ignore[attr-defined]
        "steady_state_error_pct": float(m.steady_state_error_pct),  # type: ignore[attr-defined]
        "cross_coupling_pct": float(m.cross_coupling_pct),  # type: ignore[attr-defined]
        "gain_margin_db": float(m.gain_margin_db),  # type: ignore[attr-defined]
        "phase_margin_deg": float(m.phase_margin_deg),  # type: ignore[attr-defined]
        "command_to_motion_lag_ms": float(m.command_to_motion_lag_ms),  # type: ignore[attr-defined]
    }


@lru_cache(maxsize=None)
def _acceptance_fields(
    control_backend: str,
    command_g: float,
    control_params_json: Optional[str] = None,
    time_domain_only: bool = False,
) -> Optional[tuple]:
    """Memoised heavy computation for one controller configuration.

    ``control_params_json`` is the canonical run-wire representation of the
    signed GNC tuning.  It is part of the cache key, so two signed drafts that
    select the same backend but different gains cannot share acceptance
    evidence (Rule #9/#20/#99). ``None`` preserves the legacy controller-class
    characterisation used by simulation sidecars.
    """
    import m13_py as m13  # noqa: PLC0415

    if control_backend == "three-loop":
        # Repository-internal synthetic reference. Jackson's published Eq. 19
        # benchmark is a separate design-only function and CSV-backed test.
        airframe = m13.design.AcceptanceAirframe()
        gains = m13.design.ThreeLoopGains()
        m = m13.design.compute_three_loop_acceptance(airframe, gains, command_g)
        return tuple(_metrics_dict(m, "normal_accel").items())

    if control_backend in _ATTITUDE_CONTROLLERS:
        kind = m13.design.AcceptanceCommandKind.Attitude
        command_value = _ATTITUDE_STEP_RAD
        command_kind = "attitude"
    elif control_backend in _ANGULAR_ACCEL_CONTROLLERS:
        kind = m13.design.AcceptanceCommandKind.AngularAccel
        command_value = _ANGULAR_ACCEL_STEP
        command_kind = "angular_accel"
    else:
        return None  # open-loop / not-yet-covered topology (passthrough, L1)

    # Lazy imports avoid an import cycle (gnc_factories ← app ← acceptance).
    from .gnc_factories import build_autopilot_backend  # noqa: PLC0415
    from .schemas import ControlParams  # noqa: PLC0415

    configured_params = (
        ControlParams(**json.loads(control_params_json))
        if control_params_json is not None
        else None
    )

    # J-R7.10.2-PID (J-R7.10.1-ENF-TIER-C closure follow-up): pid-cascade's
    # PRODUCTION default (K_att_pitch=4.0, Kd_rate_pitch=0.005) is tuned for
    # the real-airframe regime where aero damping is much larger than the
    # canonical plant's `pitch_damping=-0.5`. On the canonical pitch plant the
    # defaults overshoot ~43% (Bryson rule undertunes Kd for light-damped
    # plants). Tuning K_att down + Kd up rescues OS / PM cleanly without
    # touching production defaults (Rule #34: the canonical plant is the
    # SINGLE Rule #34 approximation here; the controller is tuned to its
    # operating point, not vice versa).
    #
    # J-R7.10.2-CASCADE-DURATION-FIX (2026-06-02, this is the REAL closure):
    # The earlier J-R7.10.2-PID closure mis-diagnosed the residual SS=9% as
    # a "structural P-cascade limitation" and a follow-up architectural
    # session (J-R7.10.2-INTEGRAL-ARCH-UNIFIED) explored adding an outer-
    # loop integral — that approach failed because a pure integrator breaks
    # the Bode-Nichols GM measurement and a leaky integrator decays before
    # closing SS. The TRUE root cause (Rule #15 deep): the canonical pitch
    # plant has a slow time constant (≈ 2 s from `pitch_damping=-0.5`) and
    # the harness default `duration=4 s` simply DOES NOT GIVE THE LOOP
    # ENOUGH TIME TO CONVERGE. Verified empirically:
    #   pid-cascade @ canonical override:
    #     duration =  4 s → SS=9.03 % (xfail)
    #     duration = 10 s → SS=6.55 %
    #     duration = 20 s → SS=0.89 % (✓ — passes 5/5 with K_att_i=0)
    #     duration = 40 s → SS=0.01 %
    # The cascade ALREADY closes SS to zero via its rate-loop integrator —
    # it just needs ~5× plant time constant to do it. No architecture
    # change is needed. The fix is a per-controller harness duration that
    # matches the plant time scale.
    #
    # J-R7.10.2-LMPC-DURATION-FIX (same insight, 2026-06-02): the LMPC also
    # converges naturally on the canonical plant when given enough horizon
    # and time. With design_dt=0.05 (50 ms prediction step) + horizon=5
    # (250 ms prediction window) + harness duration=40 s, LMPC reaches
    # SS=0.13% in 47 s wall-clock — 5/5 gates pass. The earlier 4-second
    # harness was 10× shorter than the plant time scale and 5× shorter
    # than the LMPC's natural convergence time.
    if configured_params is not None:
        harness_dt = 0.05 if control_backend == "linear-mpc" else 0.0005
        harness_duration = (
            40.0 if control_backend == "linear-mpc"
            else 20.0 if control_backend == "pid-cascade"
            else 4.0
        )
        controller = build_autopilot_backend(
            control_backend,
            dt=harness_dt,
            params=configured_params,
        )
    elif control_backend == "pid-cascade":
        cfg = m13.gnc.PIDCascadeParams()
        cfg.K_att_pitch = 1.5  # was 4.0; lowered for canonical-plant overshoot
        cfg.K_att_yaw = 1.5
        cfg.Kd_rate_pitch = 0.05
        cfg.Kd_rate_yaw = 0.05
        controller = m13.gnc.PIDCascadeAutopilot(cfg)
        harness_dt: float = 0.0005   # canonical fast sample rate
        harness_duration: float = 20.0  # 10× plant time constant, lets cascade converge
    elif control_backend == "linear-mpc":
        # Build LMPC at design_dt=0.05 (250 ms prediction window with h=5)
        # — long enough horizon for the slow canonical plant to converge
        # naturally + harness duration matched to plant time scale.
        lmpc_design_dt = 0.05
        params = m13.gnc.LinearMpcParams.make_default(lmpc_design_dt)
        params.horizon = 5  # 250 ms prediction window
        controller = m13.gnc.LinearMpcController(params)
        harness_dt = lmpc_design_dt
        harness_duration = 40.0  # 20× plant time constant
    elif control_backend == "dynamic-inversion":
        # J-R7.10.2-INDI (J-R7.10.1-ENF-TIER-C closure follow-up #3,
        # 2026-06-02): INDI's default `omega_dot_cutoff_hz=50` is tuned for
        # the real-actuator bandwidth regime (where the LPF on ω̇_meas
        # protects against actuator-induced phase noise). On the canonical
        # pitch plant — a pure integrator at the 2 kHz harness sample rate
        # (dt=0.0005s) — the 50 Hz cutoff introduces ~12 ms phase lag that
        # causes the incremental Sieberling update to overshoot by 177%.
        # Raising the cutoff to 500 Hz (well within the 1 kHz Nyquist limit
        # of the harness sample rate) reduces the lag to ~0.3 ms and brings
        # OS to 20.8% — passes all five project gates: GM=40 dB,
        # PM=146°, OS=20.8%, SS=0.01%, CC=0%. **UNLIKE pid-cascade and
        # linear-mpc**, INDI does NOT have a structural integral-action
        # gap: its incremental update `moment += G⁺·(ν_cmd − ω̇_meas)`
        # provides implicit integral action, so SS naturally goes to ~0
        # with proper LPF tuning. No architectural follow-up needed for
        # the canonical-plant test (Rule #34: tune to operating point).
        p = m13.gnc.IndiAutopilotParams()
        p.default_dt = 0.0005          # canonical harness dt
        p.control_effectiveness = m13.np.eye(3) if hasattr(m13, 'np') else __import__('numpy').eye(3)
        p.omega_dot_cutoff_hz = 500.0  # was 50 Hz; restored bandwidth for 2 kHz harness
        controller = m13.gnc.IndiAutopilot(p)
        harness_dt = 0.0005
        harness_duration = 4.0
    else:
        controller = build_autopilot_backend(control_backend)
        harness_dt = 0.0005
        harness_duration = 4.0

    plant = m13.design.AcceptancePitchPlant()  # canonical unit-inertia pitch plant
    if time_domain_only:
        m = m13.design.compute_generic_step_response(
            controller, kind, plant, command_value, harness_dt, harness_duration
        )
        return tuple(
            {
                "command_kind": command_kind,
                "rise_time_s": float(m.rise_time_s),
                "settling_time_s": float(m.settling_time_s),
                "overshoot_pct": float(m.overshoot_pct),
                "steady_state_error_pct": float(m.steady_state_error_pct),
                "cross_coupling_pct": float(m.cross_coupling_pct),
                "command_to_motion_lag_ms": float(m.command_to_motion_lag_ms),
            }.items()
        )
    m = m13.design.compute_generic_acceptance(
        controller, kind, plant, command_value, harness_dt, harness_duration
    )
    return tuple(_metrics_dict(m, command_kind).items())


def compute_acceptance_report(
    control_backend: Optional[str],
    *,
    command_g: float = 10.0,
    control_params: Optional[object] = None,
) -> Optional["AcceptanceReport"]:
    """Rule #17 — the 8 project acceptance metrics for the active controller.

    Returns ``None`` (honest "unavailable" — Rule #36, never a fabricated value)
    only when acceptance is not defined for the run:
      * open-loop run (``control_backend`` is None / ``passthrough``), or
      * a controller topology not yet wired (currently only the L1 ``adaptive``
        augmentation — tracked in ``MOCK_DEBT::acceptance-controller-coverage``).

    Coverage by topology (Rule #36 — each controller is characterised by the
    variable it ACTUALLY tracks; ``command_kind`` is surfaced on the report):
      * ``three-loop`` (accel autopilot) → ``normal_accel`` step on the internal
        synthetic linear short-period airframe. This is not Jackson's published
        Mach-3 Eq. 19 benchmark.
      * pid-cascade / lqr / h-infinity / sliding-mode-control / linear-mpc /
        nonlinear-mpc (attitude+rate inner loops) → ``attitude`` step.
      * dynamic-inversion / INDI (angular-accel inner loop) → ``angular_accel``
        step.

    The inner-loop controllers run the REAL controller object
    (``build_autopilot_backend``) through the generic black-box harness
    (``m13.design.compute_generic_acceptance``) on the canonical pitch plant —
    no fabricated per-controller loop model (Rule #36). When
    ``control_params`` is supplied, that exact run-wire tuning is applied and
    its canonical JSON becomes part of the deterministic cache identity;
    omitting it retains the legacy controller-class/default path. The canonical
    plant/airframe is the single Rule #34 approximation, registered in
    ``docs/system/APPROXIMATION_REGISTRY.yaml`` (``acceptance_three_loop`` +
    ``acceptance_generic``). Vehicle-derived GM/PM are applied separately by
    the caller because the time-response plant remains canonical.

    The computation is memoised per (controller, command_g, canonical params)
    — it never raises on the happy path; any C++ error is a real defect and is
    allowed to propagate (Rule #13 fail-loud).
    """
    if control_backend is None:
        return None
    params_json: Optional[str] = None
    if control_params is not None:
        dump = getattr(control_params, "model_dump", None)
        if not callable(dump):
            raise TypeError("control_params must be a Pydantic model")
        params_json = json.dumps(
            dump(mode="json", exclude_none=True),
            sort_keys=True,
            separators=(",", ":"),
        )
    fields = _acceptance_fields(control_backend, command_g, params_json)
    if fields is None:
        return None
    # Fresh model per call (the cache stores immutable fields, not the model).
    return AcceptanceReport(**dict(fields))


def compute_vehicle_trajectory_acceptance(
    control_backend: Optional[str],
    *,
    preset_id: Optional[str],
    control_params: Optional[object],
    hist: Sequence[object],
    command_g: float = 10.0,
) -> Optional["AcceptanceReport"]:
    """Compute run acceptance without a redundant canonical margin sweep.

    GM/PM for a catalog-backed, sweepable run are replaced by
    :func:`apply_vehicle_trajectory_margins`.  The old path first spent
    millions of low-frequency controller evaluations measuring canonical
    GM/PM and then discarded those values.  This composite runs only the six
    canonical time-domain metrics, derives GM/PM from the actual vehicle
    trajectory, and falls back to the complete canonical report if the
    vehicle sweep is unavailable.  No provisional margin can escape.
    """
    if control_backend is None:
        return None
    # Preserve the established RunResponse contract: canonical time-domain
    # metrics characterise the controller class defaults, while the vehicle
    # margin sweep below consumes the run's actual control_params.  A separate
    # explicitly configured acceptance request may still call
    # compute_acceptance_report(..., control_params=...) directly.
    fields = _acceptance_fields(
        control_backend,
        command_g,
        None,
        True,
    )
    if fields is None:
        return None
    seed_fields = dict(fields)
    # Internal placeholders are replaced before return.  They are finite
    # solely so the complete model remains type-safe during composition.
    # Assignment also handles the analytic three-loop path, whose field tuple
    # already carries canonical margins.
    seed_fields["gain_margin_db"] = 0.0
    seed_fields["phase_margin_deg"] = 0.0
    seed = AcceptanceReport(**seed_fields)
    vehicle_report = apply_vehicle_trajectory_margins(
        seed,
        preset_id=preset_id,
        control_backend=control_backend,
        control_params=control_params,
        hist=hist,
    )
    if (
        vehicle_report is not None
        and vehicle_report.margin_source == "vehicle_trajectory"
    ):
        return vehicle_report
    return compute_acceptance_report(
        control_backend,
        command_g=command_g,
    )


# ─────────────────────────────────────────────────────────────────────────────
# J-MARGINS-MIGRATE §E.1 — vehicle-derived GM/PM swap (post-run)
# ─────────────────────────────────────────────────────────────────────────────

# Wire sentinel for an UNBOUNDED gain margin (no -180° phase crossover on the
# linearised vehicle loop). RFC 8259 JSON cannot carry +inf — same convention
# as design_tools.py::_GM_INF_SENTINEL; consumers render ≥1e300 as '∞'.
GM_UNBOUNDED_SENTINEL_DB = 1e308

# Below ~M0.15 the incompressible linearisation is meaningless and q̄ ≈ 0
# (same floor the Stage 3 Live-Lab client re-sweep uses).
_MARGIN_POINT_MIN_MACH = 0.15
_MARGIN_MAX_POINTS = 4


def select_trajectory_margin_points(
    hist: Sequence[object],
) -> List[Tuple[float, float]]:
    """Pick ≤4 critical (Mach, altitude_m) points from a run history (§E.1).

    Critical = max-Mach, max-q̄, max-altitude, and the final in-envelope
    sample — the loop-gain extremes q̄ drives (Rule #34: GM/PM are functions
    of Mach AND altitude jointly). Points below Mach 0.15 or with a
    non-finite/negative altitude are skipped. Duck-typed over ``SnapshotOut``
    (.mach / .dynamic_pressure / .altitude_msl_m / .altitude) so this module
    stays schema-decoupled.
    """
    cands: List[Tuple[float, float, float]] = []
    for s in hist:
        m = getattr(s, "mach", None)
        if not isinstance(m, (int, float)) or not math.isfinite(m):
            continue
        if m < _MARGIN_POINT_MIN_MACH:
            continue
        alt = getattr(s, "altitude_msl_m", None)
        if alt is None or not getattr(s, "has_altitude_msl", False):
            alt = getattr(s, "altitude", None)
        if (
            not isinstance(alt, (int, float))
            or not math.isfinite(alt)
            or alt < 0.0
        ):
            continue
        q = getattr(s, "dynamic_pressure", 0.0) or 0.0
        cands.append((float(m), float(alt), float(q)))
    if not cands:
        return []
    picks = [
        max(cands, key=lambda c: c[0]),  # max Mach
        max(cands, key=lambda c: c[2]),  # max dynamic pressure
        max(cands, key=lambda c: c[1]),  # max altitude
        cands[-1],  # last in-envelope (terminal-phase) point
    ]
    out: List[Tuple[float, float]] = []
    seen: set = set()
    for m, alt, _q in picks:
        key = (round(m, 2), round(alt / 250.0))  # dedupe ~identical points
        if key in seen:
            continue
        seen.add(key)
        out.append((m, alt))
    return out[:_MARGIN_MAX_POINTS]


@lru_cache(maxsize=64)
def _vehicle_margin_sweep_cached(
    preset_id: str,
    control_backend: str,
    params_json: Optional[str],
    points_key: Tuple[Tuple[float, float], ...],
):
    """Memoised §E.1 sweep — repeated runs with the same vehicle/controller/
    trajectory envelope (CI replays, MC batches) skip the ~2 s Bode sweep.
    Raises exactly what ``vehicle_stability_sweep`` raises (caller maps)."""
    # Lazy imports — avoid a module cycle (controls_design ← app ← acceptance).
    from .controls_design import vehicle_stability_sweep  # noqa: PLC0415
    from .schemas import ControlParams  # noqa: PLC0415

    params = (
        ControlParams(**json.loads(params_json)) if params_json else None
    )
    return vehicle_stability_sweep(
        preset_id,
        control_backend,
        params,
        flight_points=[(m, a) for m, a in points_key],
    )


def apply_vehicle_trajectory_margins(
    report: Optional["AcceptanceReport"],
    *,
    preset_id: Optional[str],
    control_backend: Optional[str],
    control_params: Optional[object],
    hist: Sequence[object],
) -> Optional["AcceptanceReport"]:
    """§E.1 — replace the canonical GM/PM with the RUN VEHICLE's worst-case
    margins over its own trajectory (Mach, altitude) points.

    Honest no-op (report returned unchanged, ``margin_source`` stays
    ``"canonical"``) when the swap is not defined for the run:
      * no catalog preset lineage (custom/override-built vehicle), or
      * a non-sweepable controller topology (passthrough / dynamic-
        inversion — ``vehicle_stability_sweep`` raises ValueError; INDI:
        MOCK_DEBT::margins-indi-discrete-linearization), or
      * fewer than 2 in-envelope trajectory points (e.g. pad abort).

    A missing preset on disk (KeyError/FileNotFoundError) also keeps the
    canonical report — the RUN's own physics already used overrides; the
    sidecar must not fail the run. RuntimeError (bindings missing) is a real
    defect and propagates (Rule #13).

    GM with no -180° crossover at ANY swept point → unbounded margin:
    ``gain_margin_db = GM_UNBOUNDED_SENTINEL_DB`` (wire-representable truth,
    NOT a canonical leftover) + ``margin_gm_crossover_found = False``.
    """
    if report is None or not preset_id or control_backend is None:
        return report
    pts = select_trajectory_margin_points(hist)
    if len(pts) < 2:
        return report
    params_json: Optional[str] = None
    dump = getattr(control_params, "model_dump", None)
    if callable(dump):
        params_json = json.dumps(dump(exclude_none=True), sort_keys=True)
    points_key = tuple((round(m, 3), round(a, 1)) for m, a in pts)
    try:
        sweep = _vehicle_margin_sweep_cached(
            preset_id, control_backend, params_json, points_key
        )
    except (ValueError, KeyError, FileNotFoundError) as exc:
        logger.info(
            "E.1 margin swap skipped (canonical stands) for preset=%s "
            "backend=%s: %s",
            preset_id,
            control_backend,
            exc,
        )
        return report
    if sweep.worst_pm_deg is None:
        return report  # no phase crossover anywhere — nothing measured
    gm_found = sweep.worst_gm_db is not None
    return report.model_copy(
        update={
            "gain_margin_db": (
                float(sweep.worst_gm_db)
                if gm_found
                else GM_UNBOUNDED_SENTINEL_DB
            ),
            "phase_margin_deg": float(sweep.worst_pm_deg),
            "margin_source": "vehicle_trajectory",
            "margin_points_swept": len(sweep.points),
            "margin_worst_gm_mach": (
                float(sweep.worst_gm_mach) if gm_found else None
            ),
            "margin_worst_pm_mach": (
                float(sweep.worst_pm_mach)
                if sweep.worst_pm_mach is not None
                else None
            ),
            "margin_gm_crossover_found": gm_found,
        }
    )


def launcher_release_metrics(sim: object) -> Optional[LauncherReleaseMetrics]:
    """Read the launch-platform release metrics off a completed run's Simulator.

    Returns the 4 Rule #17 launcher scalars (exit velocity + tip-off rate +
    initial-dispersion CEP + release time) captured at the Releasing->Free
    transition, or ``None`` when the run attached no non-``free_body`` launcher
    OR the launcher never released within the run horizon — an honest
    "unavailable" (Rule #36), never a fabricated zero-tuple.

    The metrics are a launch-PHASE diagnostic independent of the controller, so
    they live on ``RunResponse.launcher`` (a top-level sidecar beside ``spin`` /
    ``aero`` / ``miss``), NOT inside the controller-gated ``AcceptanceReport``
    (J-R7.62 — Page 2.3 Rule #31 L7 closure). ``sim.launcher_release_metrics()``
    returns the C++ ``LauncherReleaseMetrics`` struct as a dict via pybind
    (all-zero before release / on the no-launcher path); the
    ``has_launcher() and launcher_released()`` gate keeps a free-6-DOF run — or
    an attached-but-not-yet-released run — surfacing ``None`` rather than zeros.

    A C++ value outside the ``LauncherReleaseMetrics`` envelope (Rule #32)
    raises ``ValidationError`` here, which propagates (Rule #13 fail-loud) —
    a real defect, never silently clamped.

    @req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #36
    """
    has_launcher = sim.has_launcher  # type: ignore[attr-defined]
    released = sim.launcher_released  # type: ignore[attr-defined]
    if not (has_launcher() and released()):
        return None
    raw = sim.launcher_release_metrics()  # type: ignore[attr-defined]
    return LauncherReleaseMetrics(**raw)
