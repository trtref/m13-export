"""Track B (J-TB.5) — GNC backend factories for ClosedLoopRunner.

Maps wizard-emitted backend ids (``"truth"``, ``"pn"``, ``"lqr"`` …) to
fully-constructed ``m13_py.gnc.*`` C++ instances. Used by
``/api/runs`` to translate user choices into the four shared_ptrs the
:class:`m13_py.sim.ClosedLoopRunner` factory consumes.

Design rules (Track B charter):
  * **Defaults are honest.** Each factory uses the canonical
    construction documented in TRACK_B_PLAN.md / SRS-CTL-TB-005. Tuning
    knobs ride along ``RunRequest`` only when the wizard sets them.
  * **Unknown id → ValueError**, NOT silent fallback. The caller catches
    the error and surfaces it as HTTP 422 so the user sees the typo
    instead of an unexplained ballistic flight.
  * **Pure C++ on the hot path.** These factories run once per
    ``/api/runs`` invocation. The returned ``shared_ptr``s are the
    constituents the C++ ``ClosedLoopRunner::step()`` calls per tick;
    Python never sees the tick body.

J-R7.1.2 follow-up — Phase B parameter wiring:
  Each factory now accepts an optional ``params`` payload (see
  :class:`schemas.GuidanceParams` / :class:`schemas.ControlParams` /
  :class:`schemas.NavigationParams` / :class:`schemas.AllocationParams`).
  When present, the factory writes the supplied fields into the C++
  Config struct *before* constructing the backend. When absent or
  None, the factory falls through to the C++ canonical defaults —
  bit-exact with every pre-R7.1.2 caller.

@req SR-CTL-TB-002 (no Python in tick body)
@req SR-CTL-TB-006 (every True capability has a factory)
@req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
@req SR-ALLOC-WIRE-PARAMS-001
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Tuple

import numpy as np

import m13_py

_LOG = logging.getLogger(__name__)


# Sentinel used by callers that pass raw Pydantic models without wanting
# to import the schemas module here (avoids a circular import at server
# startup). The factories accept any object with the relevant attributes.
_PARAM_ATTR_PREFIX = ""  # currently unused — kept for future stricter typing.


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------
def _apply_resolved_sigmas_to_noisy_truth(cfg: Any, resolved) -> None:
    """J-R7.9.1 — Apply ResolvedSigmas directly to NoisyTruthConfig fields.

    Bypasses the multiplier-based path entirely. Used when the GNC draft
    arrives via the new SensorsConfig path (mode + chip_ref + overrides).

    None-valued fields in ``resolved`` leave the C++ default untouched.
    """
    for fname in (
        "sig_accel_noise", "sig_gyro_noise",
        "sig_accel_bias_x", "sig_accel_bias_y", "sig_accel_bias_z",
        "sig_gyro_bias_x", "sig_gyro_bias_y", "sig_gyro_bias_z",
        "sig_pos_noise", "sig_vel_noise", "sig_quat_noise",
        # C1 fix (J-R7.50): carry the GPS fix cadence so the chip-selected
        # rate gates the noise injection (dt-independent energy, Zarchan Ch.4).
        "gps_update_hz",
        "accel_scale_factor_x", "accel_scale_factor_y", "accel_scale_factor_z",
        "gyro_scale_factor_x", "gyro_scale_factor_y", "gyro_scale_factor_z",
        "accel_nonortho_xy", "accel_nonortho_xz", "accel_nonortho_yz",
        "gyro_nonortho_xy", "gyro_nonortho_xz", "gyro_nonortho_yz",
        "gyro_g_sens_x", "gyro_g_sens_y", "gyro_g_sens_z",
        "accel_bias_drift_per_c", "gyro_bias_drift_per_c",
        # J-R7.65 — bias random-walk densities (Zarchan Ch.4).
        "gyro_bias_rw_density", "accel_bias_rw_density",
        "imu_bandwidth_hz", "imu_update_hz",
        "imu_accel_limit_m_s2", "imu_gyro_limit_rad_s",
        # J-SENSOR-CALIB-WIRE — scalar calibration knobs. GPS latency (s) +
        # the 9 magnetometer soft-iron matrix entries map 1:1 to the same-
        # named NoisyTruthConfig scalar fields.
        "gps_latency_s",
        "mag_soft_iron_xx", "mag_soft_iron_xy", "mag_soft_iron_xz",
        "mag_soft_iron_yx", "mag_soft_iron_yy", "mag_soft_iron_yz",
        "mag_soft_iron_zx", "mag_soft_iron_zy", "mag_soft_iron_zz",
    ):
        val = getattr(resolved, fname, None)
        if val is not None:
            setattr(cfg, fname, float(val))

    # J-SENSOR-CALIB-WIRE — Vec3 calibration knobs (GPS antenna lever-arm +
    # magnetometer hard-iron bias). The C++ fields are Eigen Vector3 bound via
    # def_property; assemble each component-wise only when the operator set at
    # least one axis, so an all-None override leaves the C++ default (zero
    # vector) untouched (Rule #20 bit-exact). Unset axes read back the current
    # C++ value so a single-axis override does not zero the others.
    _lever = [
        getattr(resolved, "gps_lever_arm_x_m", None),
        getattr(resolved, "gps_lever_arm_y_m", None),
        getattr(resolved, "gps_lever_arm_z_m", None),
    ]
    if any(v is not None for v in _lever):
        cur = list(cfg.gps_lever_arm_body_m)
        cfg.gps_lever_arm_body_m = [
            float(_lever[i]) if _lever[i] is not None else float(cur[i])
            for i in range(3)
        ]
    _hard = [
        getattr(resolved, "mag_hard_iron_x_nt", None),
        getattr(resolved, "mag_hard_iron_y_nt", None),
        getattr(resolved, "mag_hard_iron_z_nt", None),
    ]
    if any(v is not None for v in _hard):
        cur = list(cfg.mag_hard_iron_body_nt)
        cfg.mag_hard_iron_body_nt = [
            float(_hard[i]) if _hard[i] is not None else float(cur[i])
            for i in range(3)
        ]


def build_noisy_truth_config_from_sensors_config(
    sensors_cfg, dt_s: float = 0.01
) -> Any:
    """J-R7.9.1 — End-to-end resolver: SensorsConfig → NoisyTruthConfig.

    Used by callers that already have a parsed ``SensorsConfig`` (e.g.
    via ``/api/gnc-config``). The mode-aware resolution honours the
    library + overrides chain.

    ``dt_s`` is the simulator integration step (seconds). IMU white-noise
    sigmas are discretised as ``σ_step = density / √dt_s`` (Zarchan Ch.4
    σ=√(F/h)), so the caller MUST pass the same ``dt`` used to build the
    simulator (``RunRequest.dt``) for the injected noise PSD to match the
    datasheet. Defaults to 0.01 s (100 Hz canonical) for legacy callers.
    """
    from .sensor_resolver import (  # lazy: avoid circular at import
        apply_sensor_faults_to_noisy_config,
        resolve_sigmas,
    )
    cfg = m13_py.gnc.NoisyTruthConfig()
    resolved = resolve_sigmas(sensors_cfg, dt_s)
    _apply_resolved_sigmas_to_noisy_truth(cfg, resolved)
    # The ClosedLoopRunner attaches this config as its physical SimulatedImu
    # to every EKF-family backend.  Those filters then prefer IIMU samples and
    # skip their internal cfg_.imu_* fallback, so scaling only the navigation
    # wrapper config leaves the Page 3.1 IMU slider behaviorally inert. Reuse
    # the canonical NoisyTruth scaler on the physical sensor config too.
    surface_multipliers = getattr(sensors_cfg, "noise_multipliers", None) or {}
    _apply_noisy_truth_multipliers(cfg, {
        "imu_accel": surface_multipliers.get("imu"),
        "imu_gyro": surface_multipliers.get("imu"),
        "gps_pos": surface_multipliers.get("gps"),
        "gps_vel": surface_multipliers.get("gps"),
        "mag": surface_multipliers.get("mag"),
    })
    # J-SENSOR-FAULT-INJECTION — attach the operator-authored fault hooks
    # AFTER the sigma resolution so they ride on top of the configured
    # noise model. No-op when sensors_cfg.faults is None / empty (Rule
    # #20 bit-exact). The C++ NoisyTruthConfig forwards them into the
    # ImuModel / GpsModel / MagModel sub-models via make_*_cfg helpers
    # in core_cpp/src/gnc/truth_navigation.cpp.
    apply_sensor_faults_to_noisy_config(cfg, sensors_cfg)
    return cfg


def build_sensor_phase_mask(sensors_cfg: Any) -> Any:
    """J-R7.SENSOR-PHASE — map a ``SensorsConfig.per_phase`` matrix onto a C++
    ``SensorPhaseMask`` (Stage 3.1 perPhase widget → ClosedLoopRunner, Rule #16).

    Only ``gps`` / ``baro`` / ``mag`` are gateable: the IMU is the strapdown
    propagation backbone (gating it would stall the predict step, not model a
    flight mode). Each wizard bucket
    (boost/coast/terminal) becomes a mask row the runner writes onto the
    ``gnc::SimSnapshot`` aiding flags each nav tick.

    Returns ``None`` when ``sensors_cfg`` is ``None`` OR when every gateable
    cell is enabled — so an untouched / all-on matrix takes the no-mask path
    and stays bit-exact with every pre-gate run + parity / MCAP-replay fixture
    (Rule #20). The runner only constructs the gate when at least one aiding
    sensor is disabled in at least one phase.
    """
    if sensors_cfg is None:
        return None
    per_phase = getattr(sensors_cfg, "per_phase", None)
    if not per_phase:
        return None
    gateable = ("gps", "baro", "mag")
    phases = ("boost", "coast", "terminal")
    any_off = any(
        not bool(per_phase.get(phase, {}).get(sensor, True))
        for phase in phases
        for sensor in gateable
    )
    if not any_off:
        return None  # all-on ⇒ bit-exact legacy path (no gate constructed)
    mask = m13_py.sim.SensorPhaseMask()
    for phase in phases:
        cells = per_phase.get(phase, {})
        row = getattr(mask, phase)
        row.gps = bool(cells.get("gps", True))
        row.baro = bool(cells.get("baro", True))
        row.mag = bool(cells.get("mag", True))
        setattr(mask, phase, row)
    return mask


def build_sensor_faults(sensors_cfg: Any) -> Any:
    """J-H1-FAULT-WIRE — map ``SensorsConfig.faults`` onto a C++
    ``SensorFaultInjection`` (pybind) for the ``ClosedLoopRunner``.

    Translates all 8 operator-authored sensor fault sub-blocks from the
    Pydantic ``SensorFaultInjection`` model into the matching pybind-bound
    C++ struct. Returns ``None`` when ``sensors_cfg`` is ``None`` or has no
    populated faults — so a fault-free run stays bit-exact (Rule #20).

    The IMU faults (gyro_stuck, imu_saturate) are applied per-tick by the
    runner via ``SimulatedImu::set_*()``. The IMU bias-walk fault is
    forwarded at construction via ``to_imu_config()`` → ``ImuConfig`` →
    ``ImuModel`` (time-gated internally). The snapshot-level faults
    (gps_dropout, mag_anomaly, gps_position_jump, baro_drift) are applied
    to the ``gnc::SimSnapshot`` in ``step()`` before navigation.
    ``pitot_blocked`` remains schema-readable for persisted drafts, but the
    run endpoint rejects it until an EKF airspeed consumer exists; this helper
    must never be mistaken for proof of runtime reachability.
    """
    if sensors_cfg is None:
        return None
    faults = getattr(sensors_cfg, "faults", None)
    if faults is None:
        return None
    # If no sub-fault is populated, return None (bit-exact legacy, Rule #20).
    if not faults.model_dump(exclude_none=True):
        return None

    axis_map = {"x": 0, "y": 1, "z": 2}
    fi = m13_py.sim.SensorFaultInjection()

    gs = faults.gyro_stuck
    if gs is not None:
        fi.gyro_stuck.enabled = True
        fi.gyro_stuck.t_start_s = float(gs.t_start_s)
        fi.gyro_stuck.axis = axis_map[gs.axis]

    sat = faults.imu_saturate
    if sat is not None:
        fi.imu_saturate.enabled = True
        fi.imu_saturate.t_start_s = float(sat.t_start_s)
        fi.imu_saturate.t_end_s = float(sat.t_end_s)

    drop = faults.gps_dropout
    if drop is not None:
        fi.gps_dropout.enabled = True
        fi.gps_dropout.t_start_s = float(drop.t_start_s)
        fi.gps_dropout.t_end_s = float(drop.t_end_s)

    mag = faults.mag_anomaly
    if mag is not None:
        fi.mag_anomaly.enabled = True
        fi.mag_anomaly.t_start_s = float(mag.t_start_s)
        fi.mag_anomaly.magnitude_deg = float(mag.magnitude_deg)

    bw = faults.imu_bias_walk
    if bw is not None:
        fi.imu_bias_walk.enabled = True
        fi.imu_bias_walk.t_start_s = float(bw.t_start_s)
        fi.imu_bias_walk.accel_drift_x_m_s2_per_s = float(bw.accel_drift_x_m_s2_per_s)
        fi.imu_bias_walk.accel_drift_y_m_s2_per_s = float(bw.accel_drift_y_m_s2_per_s)
        fi.imu_bias_walk.accel_drift_z_m_s2_per_s = float(bw.accel_drift_z_m_s2_per_s)
        fi.imu_bias_walk.gyro_drift_x_rad_s_per_s = float(bw.gyro_drift_x_rad_s_per_s)
        fi.imu_bias_walk.gyro_drift_y_rad_s_per_s = float(bw.gyro_drift_y_rad_s_per_s)
        fi.imu_bias_walk.gyro_drift_z_rad_s_per_s = float(bw.gyro_drift_z_rad_s_per_s)

    jump = faults.gps_position_jump
    if jump is not None:
        fi.gps_position_jump.enabled = True
        fi.gps_position_jump.t_start_s = float(jump.t_start_s)
        fi.gps_position_jump.delta_n_m = float(jump.delta_n_m)
        fi.gps_position_jump.delta_e_m = float(jump.delta_e_m)
        fi.gps_position_jump.delta_d_m = float(jump.delta_d_m)

    bd = faults.baro_drift
    if bd is not None:
        fi.baro_drift.enabled = True
        fi.baro_drift.t_start_s = float(bd.t_start_s)
        fi.baro_drift.pressure_drift_pa_per_s = float(bd.pressure_drift_pa_per_s)
        fi.baro_drift.altitude_drift_m_per_s = float(bd.altitude_drift_m_per_s)

    pb = faults.pitot_blocked
    if pb is not None:
        fi.pitot_blocked.enabled = True
        fi.pitot_blocked.t_start_s = float(pb.t_start_s)
        fi.pitot_blocked.blocked_pressure_pa = float(pb.blocked_pressure_pa)

    return fi


def _apply_noisy_truth_multipliers(
    cfg: Any, multipliers: Optional[dict[str, float]]
) -> None:
    """Scale ``NoisyTruthConfig`` per-sensor sigmas by the wizard's
    multipliers. Missing keys leave the field at its C++ default.

    Mapping:
        ``imu_accel`` → sig_accel_noise + sig_accel_bias_*
        ``imu_gyro``  → sig_gyro_noise  + sig_gyro_bias_*
        ``gps_pos``   → sig_pos_noise
        ``gps_vel``   → sig_vel_noise
        ``mag``       → sig_quat_noise (proxy — true mag stand-in until
                       the C++ NoisyTruthConfig grows a dedicated
                       sig_mag_noise field).
    """
    if not multipliers:
        return
    if (mult := multipliers.get("imu_accel")) is not None:
        cfg.sig_accel_noise = float(cfg.sig_accel_noise) * mult
        cfg.sig_accel_bias_x = float(cfg.sig_accel_bias_x) * mult
        cfg.sig_accel_bias_y = float(cfg.sig_accel_bias_y) * mult
        cfg.sig_accel_bias_z = float(cfg.sig_accel_bias_z) * mult
    if (mult := multipliers.get("imu_gyro")) is not None:
        cfg.sig_gyro_noise = float(cfg.sig_gyro_noise) * mult
        cfg.sig_gyro_bias_x = float(cfg.sig_gyro_bias_x) * mult
        cfg.sig_gyro_bias_y = float(cfg.sig_gyro_bias_y) * mult
        cfg.sig_gyro_bias_z = float(cfg.sig_gyro_bias_z) * mult
    if (mult := multipliers.get("gps_pos")) is not None:
        cfg.sig_pos_noise = float(cfg.sig_pos_noise) * mult
    if (mult := multipliers.get("gps_vel")) is not None:
        cfg.sig_vel_noise = float(cfg.sig_vel_noise) * mult
    if (mult := multipliers.get("mag")) is not None:
        cfg.sig_quat_noise = float(cfg.sig_quat_noise) * mult


# ---------------------------------------------------------------------------
# Zarchan Ch.4 (Noise Analysis) σ = √(F/h) — dt-aware white-noise
# discretisation for the design-only NoisyTruthNavigation backend.
# ---------------------------------------------------------------------------
# Canonical sampling reference: 100 Hz (= the resolver's own dt_s=0.01 default
# in build_noisy_truth_config_from_sensors_config). The NoisyTruthConfig
# white-noise defaults (and the wizard multipliers) are per-step σ calibrated
# at this rate.
_CANONICAL_DT_S = 0.01


def _dt_rescale_white_noise(cfg: Any, dt_s: float) -> None:
    """Rescale the NoisyTruth IMU white-noise σ from the canonical 100 Hz
    reference to the actual sim step ``dt_s`` so the injected PSD (σ²·dt) is
    invariant to the integration step (Zarchan Ch.4, σ_step = N/√h).

    Only the white-noise terms (``sig_accel_noise`` + ``sig_gyro_noise``) are
    touched — DC biases (sampled once), per-fix GPS (``sig_pos/vel_noise``) and
    the per-sample attitude error (``sig_quat_noise``) are correctly
    dt-independent, matching the resolver's own treatment
    (``_convert_imu_chip_to_sigmas`` scales density by 1/√dt; bias/GPS/mag do
    not). At the canonical dt the scale is exactly 1.0 ⇒ bit-exact with every
    legacy run. ``dt_s <= 0`` (impossible via the schema-validated
    ``RunRequest.dt`` ge=1e-6) is a no-op, never a silent corruption.
    """
    if dt_s <= 0.0 or dt_s == _CANONICAL_DT_S:
        return
    scale = (_CANONICAL_DT_S / dt_s) ** 0.5
    cfg.sig_accel_noise = float(cfg.sig_accel_noise) * scale
    cfg.sig_gyro_noise = float(cfg.sig_gyro_noise) * scale


# ---------------------------------------------------------------------------
# J-R7.62 — EKF/UKF/CKF Q/R tuning from NavigationParams (Rule #16 wire).
#
# ekf_q_diag = process-noise SPECTRAL DENSITIES (NOT a raw Q diagonal — that
#   would reintroduce the F16 dt-dependence). Mapped onto nav::ProcessNoise;
#   the C++ predict() discretises dt-SAFE (Zarchan Ch.4 σ²·dt): the pos-vel
#   block uses the full CWNA van-Loan form (φ·dt³/3, φ·dt²/2, φ·dt) and the
#   attitude/bias terms use φ·dt — see process_noise_q.hpp. Every entry
#   scales with dt, so this is NOT a raw dt-independent Q diagonal. Layout
#   matches the ProcessNoise field order:
#     15-state (ekf15/ukf15/ckf15): 4 groups
#     22-state (ekf22):             4 groups + 3 EKF22 extras = 7
# ekf_r_diag = per-sensor measurement VARIANCES (the EKF R is isotropic per
#   sensor → σ=√var set on the wrapper sigma fields). Layout:
#     15-state: [gps_pos_var, gps_vel_var, baro_var]          (3)
#     22-state: [gps_pos_var, gps_vel_var, baro_var, mag_var] (4)
# ---------------------------------------------------------------------------
_Q_DENSITY_FIELDS_15: tuple[str, ...] = (
    "accel_noise_density",
    "gyro_noise_density",
    "accel_bias_random_walk",
    "gyro_bias_random_walk",
)
_Q_DENSITY_FIELDS_22: tuple[str, ...] = _Q_DENSITY_FIELDS_15 + (
    "mag_earth_random_walk",
    "mag_bias_random_walk",
    "baro_bias_random_walk",
)


def _apply_ekf_q_diag(cfg: Any, q_diag: Any, *, n_state: int) -> None:
    """Map ekf_q_diag (process-noise densities) → cfg.process_noise (dt-safe).

    The C++ predict() applies Q = diag(density²)·dt, so a per-step PSD that is
    invariant to the integration step (Zarchan Ch.4). Raises ValueError on a
    length mismatch (→ 422 via the run endpoint, Rule #13).
    """
    if q_diag is None:
        return
    fields = _Q_DENSITY_FIELDS_22 if n_state == 22 else _Q_DENSITY_FIELDS_15
    if len(q_diag) != len(fields):
        raise ValueError(
            f"ekf_q_diag must have {len(fields)} process-noise density entries "
            f"for a {n_state}-state filter {fields}; got {len(q_diag)}"
        )
    pn = cfg.process_noise
    for field, val in zip(fields, q_diag):
        setattr(pn, field, float(val))
    cfg.process_noise = pn  # write-back (robust to pybind reference/copy policy)


def _apply_ekf_r_diag(cfg: Any, r_diag: Any, *, has_mag: bool) -> None:
    """Map ekf_r_diag (per-sensor measurement variances) → cfg σ fields (σ=√var).

    The EKF measurement R is isotropic per sensor; the wrapper builds each
    GpsMeas/BaroMeas/MagMeas sigma from these config fields. Schema guarantees
    entries are finite + positive, so √ is safe. Raises ValueError on a length
    mismatch (→ 422, Rule #13).
    """
    if r_diag is None:
        return
    n = 4 if has_mag else 3
    if len(r_diag) != n:
        layout = "[gps_pos_var, gps_vel_var, baro_var" + (
            ", mag_var]" if has_mag else "]")
        raise ValueError(
            f"ekf_r_diag must have {n} per-sensor variance entries {layout}; "
            f"got {len(r_diag)}"
        )
    cfg.gps_pos_sigma_m = float(r_diag[0]) ** 0.5
    cfg.gps_vel_sigma_m_s = float(r_diag[1]) ** 0.5
    cfg.baro_sigma_m = float(r_diag[2]) ** 0.5
    if has_mag:
        cfg.mag_sigma_nt = float(r_diag[3]) ** 0.5


def _apply_ekf15_robustness(cfg: Any, sensors: Any, params: Any = None) -> None:
    """J-R7.NAV-FLOOR + J-EKF15-AIDING (2026-07-10) — EKF15 covariance floor,
    NHC, gravity-leveling, and FDIR reacquire knobs for REALISTIC sensor
    suites (the Qabthah1 ekf15+library divergence fix).

    Root cause (diagnosed via the per-tick gnc_trace): with a realistic biased
    IMU (e.g. BMI088 <2 deg/hour bias stability) and a boost-phase GPS outage, the
    accumulated attitude error is only weakly observable once GPS resumes. The
    aggressive GPS corrections drive the attitude/gyro-bias covariance to ~0
    (over-confidence); the filter can then no longer adjust the bias, the
    velocity innovations grow, the χ²=25 gate locks out, and the estimate
    diverges (covariance trace → 1e13). Recovery must reopen uncertainty from
    the elapsed physical outage; copying simulator truth is forbidden.

    Fix (two complementary levers, both no-ops for ideal/None ⇒ Rule #20):
      * Covariance DIAGONAL floor on attitude + gyro/accel bias: keeps enough
        uncertainty that the GPS-velocity update keeps correcting the bias, so
        the filter never enters the lockout regime.
      * gyro-bias random-walk Q raised from the 1e-5 default so the bias
        estimate stays adaptive through temperature and turn-on drift. Only
        applied when the operator did NOT pass an explicit ekf_q_diag.

    Only EKF15NavConfig exposes the floor knobs ⇒ hasattr guard makes this a
    no-op for the UKF/CKF/EKF22 wrappers. Applied ONLY for library/custom
    sensor modes (a real chip suite); ideal mode injects no bias so the legacy
    path is preserved bit-exact.
    """
    if not hasattr(cfg, "cov_floor_att_rad"):
        return
    mode = str(getattr(sensors, "mode", "") or "").lower() if sensors is not None else ""
    if mode not in ("library", "custom"):
        return

    # J-EKF15-AIDING (2026-07-10) — operator override helper. Each hardcoded
    # literal below becomes ``params.ekf15_<field>`` when the operator supplied
    # a value, else the tuned Qabthah1 default. ``params=None`` ⇒ all-defaults
    # ⇒ bit-exact pre-J-EKF15-AIDING replay (Rule #20). Rule #36 provenance:
    # every value now carries an origin (operator wire OR named default).
    def _pick(field: str, default: float) -> float:
        if params is None:
            return default
        val = getattr(params, field, None)
        if val is None:
            return default
        return float(val)

    # σ floors (variance floor = σ²). Tuned against the Qabthah1 case; safe to
    # adjust from Python without a C++ rebuild (the knobs are bound).
    cfg.cov_floor_att_rad = _pick("ekf15_cov_floor_att_rad", 0.0175)             # ~1.0° attitude
    # Reacquisition uncertainty, not BMI088 bias stability.  The latter is
    # specified in deg/hour and is converted separately by sensor_resolver.
    cfg.cov_floor_gyro_bias_rad_s = _pick("ekf15_cov_floor_gyro_bias_rad_s", 0.02)
    cfg.cov_floor_accel_bias_m_s2 = _pick("ekf15_cov_floor_accel_bias_m_s2", 0.1)        # m/s²
    # J-R7.NAV-NHC — velocity-vector attitude aiding. Makes ATTITUDE observable
    # from the GPS-anchored velocity (the only strong attitude observation the
    # GPS+baro EKF15 has), stopping the coast-phase attitude runaway that
    # otherwise tumbles the missile. aoa_tol = the 1σ trim-AoA the constraint
    # admits (σ = speed·sin(tol)); wide enough not to fight real lift-trim AoA.
    if hasattr(cfg, "velocity_attitude_aoa_tol_rad"):
        cfg.velocity_attitude_aoa_tol_rad = _pick("ekf15_velocity_attitude_aoa_tol_rad", 0.105)   # ~6° trim-AoA tolerance
        cfg.velocity_attitude_min_speed_m_s = _pick("ekf15_velocity_attitude_min_speed_m_s", 30.0)
    # J-NAV-GRAV-15 — gravity / accelerometer-leveling attitude aid. The
    # canonical low-dynamics pitch/roll reference (Titterton & Weston; Groves):
    # makes attitude observable from the measured specific force when the
    # velocity-vector NHC weakens at LOW AIRSPEED (the Qabthah1 low-altitude
    # cruise tumble: EKF15 pitch error → 50° with GPS+baro+mag alone). Gated
    # internally on a near-|g| specific-force magnitude so boost / manoeuvre
    # ticks are skipped. tol = 2.0 m/s² (~0.2 g) admits steady cruise + gentle
    # turns while rejecting thrust / hard pull. ideal/None ⇒ left at 0 (off).
    if hasattr(cfg, "gravity_leveling_accel_tol_m_s2"):
        cfg.gravity_leveling_accel_tol_m_s2 = _pick("ekf15_gravity_leveling_accel_tol_m_s2", 2.0)   # m/s² band around 1 g
        cfg.gravity_leveling_sigma_m_s2 = _pick("ekf15_gravity_leveling_sigma_m_s2", 0.5)           # leveling measurement σ
    # J-NAV-FDIR-REACQ-15 — innovation-gate re-acquisition. Once the attitude
    # estimate diverges past the chi² gate, the floored (small) covariance
    # rejects the very corrections needed to recover (permanent lockout). On
    # SUSTAINED rejection, inflate the attitude (+ gyro-bias) covariance so the
    # absolute aids (mag/gravity) pass the gate and re-acquire — the recovery
    # named PENDING in the Qabthah1 case study. ideal/None ⇒ left at 0 (off).
    if hasattr(cfg, "reacquire_att_sigma_rad"):
        cfg.reacquire_att_sigma_rad = _pick("ekf15_reacquire_att_sigma_rad", 0.5)                     # ~29° re-open window
        cfg.reacquire_gyro_bias_sigma_rad_s = _pick("ekf15_reacquire_gyro_bias_sigma_rad_s", 0.05)    # ~2.9°/s bias re-open
        cfg.reacquire_rejection_accum_threshold = _pick(
            "ekf15_reacquire_rejection_accum_threshold", 30.0,
        )
        cfg.reacquire_rejection_decay = _pick("ekf15_reacquire_rejection_decay", 0.9)
    pn = cfg.process_noise
    # The run wire is authoritative when it carries Q.  Numeric comparison
    # cannot distinguish an explicitly requested small value from a default,
    # and the old comparison silently rewrote Qabthah1's authored 1e-6 to
    # 1e-3.  Inspect provenance, not magnitude.
    explicit_q = params is not None and getattr(params, "ekf_q_diag", None) is not None
    if not explicit_q and float(pn.gyro_bias_random_walk) < 1e-3:
        pn.gyro_bias_random_walk = 1e-3
        cfg.process_noise = pn


def _apply_ekf_wire_sigmas(
    cfg: Any,
    sensors: Any,
    multipliers: Optional[dict[str, float]],
    dt_s: float,
    *,
    has_mag: bool,
    params: Any = None,
    r_diag: Any = None,
) -> None:
    """J-R7.SENSOR-PHASE-FIX — thread sensor chip/override sigmas + noise
    multipliers into the EKF-family wrapper config.

    The EKF-family wrappers are the only real-time consumers of discrete
    GPS/baro/IMU sensor noise wiring in this run path. NoisyTruthConfig has no
    baro / EKF-like fused-measurement field, so this is where the Stage 3.1
    sensor mode + multipliers seam lands for EKF/UKF/CKF.

    Behavior:
      * IMU: chip/override sigma and multiplier reach
        ``imu_accel_noise`` + ``imu_gyro_noise``.
      * GPS: chip/override sigma and update cadence + multiplier reach
        ``gps_pos_sigma_m`` + ``gps_vel_sigma_m_s`` + ``gps_update_hz``.
      * Baro: chip/override sigma + multiplier reach ``baro_sigma_m``.
      * Mag (J-NAV-MAG-15): a resolved mag chip ENABLES mag fusion on every
        wrapper that exposes ``synthesize_mag`` (EKF15 + EKF22) —
        ``mag_sigma_nt`` carries the chip noise in DATASHEET nT (the prior
        wire wrote the rad-proxy ``sig_quat_noise`` into the nT field — a
        unit bug that collapsed R and gated out every mag update) and
        ``mag_update_hz`` carries the chip cadence. No mag chip ⇒ fusion
        stays disabled (bit-exact legacy). UKF15/CKF15 have no mag fusion
        (no ``synthesize_mag``) — the slider is inert there.
      * ``sensors=None`` / ideal mode / unresolved fields ⇒ C++ defaults (bit-
        exact legacy, Rule #20).
      * An explicit ``ekf_r_diag`` is operator authority: it replaces the
        chip-derived GPS/baro/mag measurement sigmas after catalog resolution.
      * Non-identity multipliers scale only the injected physical-noise sigmas;
        they never rewrite R. This permits sensor degradation and estimator
        trust to be studied independently.
      * Multipliers are not applied to unresolved / absent config fields.
    """
    if not hasattr(cfg, "baro_sigma_m"):
        return
    if sensors is not None:
        from .sensor_resolver import resolve_sigmas  # lazy: avoid circular
        resolved = resolve_sigmas(sensors, dt_s)
        # Installation/calibration imperfections affect the synthetic
        # measurements presented to every Kalman wrapper, not only the
        # noisy-truth oracle. The shared nested config prevents four wrapper
        # implementations from drifting apart (Rule #23 / Rule #99).
        if hasattr(cfg, "sensor_model"):
            model = cfg.sensor_model
            lever = [
                resolved.gps_lever_arm_x_m,
                resolved.gps_lever_arm_y_m,
                resolved.gps_lever_arm_z_m,
            ]
            if any(value is not None for value in lever):
                current = list(model.gps_lever_arm_body_m)
                model.gps_lever_arm_body_m = [
                    float(lever[i]) if lever[i] is not None else float(current[i])
                    for i in range(3)
                ]
            if resolved.gps_latency_s is not None:
                model.gps_latency_s = float(resolved.gps_latency_s)
            for axis in ("xx", "xy", "xz", "yx", "yy", "yz", "zx", "zy", "zz"):
                value = getattr(resolved, f"mag_soft_iron_{axis}", None)
                if value is not None:
                    setattr(model, f"mag_soft_iron_{axis}", float(value))
            hard = [
                resolved.mag_hard_iron_x_nt,
                resolved.mag_hard_iron_y_nt,
                resolved.mag_hard_iron_z_nt,
            ]
            if any(value is not None for value in hard):
                current = list(model.mag_hard_iron_body_nt)
                model.mag_hard_iron_body_nt = [
                    float(hard[i]) if hard[i] is not None else float(current[i])
                    for i in range(3)
                ]
            cfg.sensor_model = model
        if resolved.sig_accel_noise is not None:
            cfg.imu_accel_noise = float(resolved.sig_accel_noise)
        if resolved.sig_gyro_noise is not None:
            cfg.imu_gyro_noise = float(resolved.sig_gyro_noise)
        if resolved.sig_pos_noise is not None:
            cfg.gps_pos_sigma_m = float(resolved.sig_pos_noise)
            cfg.gps_pos_noise_sigma_m = float(resolved.sig_pos_noise)
        if resolved.sig_vel_noise is not None:
            cfg.gps_vel_sigma_m_s = float(resolved.sig_vel_noise)
            cfg.gps_vel_noise_sigma_m_s = float(resolved.sig_vel_noise)
        if resolved.gps_update_hz is not None:
            cfg.gps_update_hz = float(resolved.gps_update_hz)
        if resolved.sig_baro_noise_m is not None:
            cfg.baro_sigma_m = float(resolved.sig_baro_noise_m)
            cfg.baro_noise_sigma_m = float(resolved.sig_baro_noise_m)
        # F10 (2026-07-13, Rule #108) — forward the raw pressure sigma (Pa)
        # so the C++ wrapper converts Pa→m at the CURRENT altitude
        # (σ_h = σ_P/(ρ(h)·g0)) instead of the frozen sea-level gradient.
        # hasattr guards older native binaries without the field.
        if resolved.sig_baro_noise_pa is not None and hasattr(cfg, "baro_sigma_pa"):
            cfg.baro_sigma_pa = float(resolved.sig_baro_noise_pa)
            cfg.baro_noise_sigma_pa = float(resolved.sig_baro_noise_pa)
        # J-NAV-MAG-15 — enable mag attitude aiding when the suite carries a
        # resolved mag chip. nT units (MagMeas/R) + chip cadence; the rad
        # proxy (sig_quat_noise) is the noisy backend's channel, NOT this one.
        if hasattr(cfg, "synthesize_mag") and resolved.sig_mag_noise_nt is not None:
            cfg.mag_sigma_nt = float(resolved.sig_mag_noise_nt)
            cfg.mag_noise_sigma_nt = float(resolved.sig_mag_noise_nt)
            if resolved.mag_update_hz is not None:
                cfg.mag_update_hz = float(resolved.mag_update_hz)
            cfg.synthesize_mag = True
    # Operator-authored R is the final base measurement model.  This must run
    # AFTER chip resolution: the previous order applied R first and then
    # silently overwrote it with library sigmas whenever SensorsConfig was
    # present, making the Page-3.2 R editor behaviorally inert (Rules #16/#99).
    _apply_ekf_r_diag(cfg, r_diag, has_mag=has_mag)
    if r_diag is not None and hasattr(cfg, "baro_sigma_pa"):
        # ``baro_sigma_pa > 0`` makes the C++ wrapper ignore baro_sigma_m and
        # derive an altitude-varying sigma from pressure.  ekf_r_diag defines
        # barometer altitude variance directly, so disable that chip-only path
        # when the operator supplies R; otherwise R[2] remains dead data.
        cfg.baro_sigma_pa = 0.0
    _apply_ekf15_robustness(cfg, sensors, params)
    if multipliers:
        imu_accel = multipliers.get("imu_accel")
        if imu_accel is not None and math.isfinite(imu_accel):
            cfg.imu_accel_noise = float(cfg.imu_accel_noise) * float(imu_accel)
        imu_gyro = multipliers.get("imu_gyro")
        if imu_gyro is not None and math.isfinite(imu_gyro):
            cfg.imu_gyro_noise = float(cfg.imu_gyro_noise) * float(imu_gyro)
        gps_pos = multipliers.get("gps_pos")
        if gps_pos is not None and math.isfinite(gps_pos):
            cfg.gps_pos_noise_sigma_m = (
                float(cfg.gps_pos_noise_sigma_m) * float(gps_pos)
            )
        gps_vel = multipliers.get("gps_vel")
        if gps_vel is not None and math.isfinite(gps_vel):
            cfg.gps_vel_noise_sigma_m_s = (
                float(cfg.gps_vel_noise_sigma_m_s) * float(gps_vel)
            )
        baro = multipliers.get("baro")
        if baro is not None and math.isfinite(baro):
            cfg.baro_noise_sigma_m = float(cfg.baro_noise_sigma_m) * float(baro)
            if (
                hasattr(cfg, "baro_sigma_pa")
                and float(cfg.baro_noise_sigma_pa) > 0.0
            ):
                # Library sensors preserve their physical pressure-domain
                # sigma and the C++ wrapper prefers it over baro_sigma_m.
                # Scale that authoritative channel too; otherwise the Page
                # 3.1 Baro slider is inert whenever R is not explicit.
                cfg.baro_noise_sigma_pa = (
                    float(cfg.baro_noise_sigma_pa) * float(baro)
                )
        if has_mag or hasattr(cfg, "synthesize_mag"):
            mag = multipliers.get("mag")
            if mag is not None and math.isfinite(mag):
                cfg.mag_noise_sigma_nt = (
                    float(cfg.mag_noise_sigma_nt) * float(mag)
                )
        # J-R7.SENSOR-PHASE-FIX — the slider only affects estimator behavior
        # once, so if multipliers are requested, enable measurement-noise
        # injection explicitly. Without this flag, EKF-family configs stay
        # deterministic and ignore the sigma changes in practice (only R-scaling
        # changes, which can be too weak in short differential checks).
        if hasattr(cfg, "add_measurement_noise"):
            cfg.add_measurement_noise = True


# ---------------------------------------------------------------------------
# Runtime-reach SSOT (Rule #16 / GAP-1): the set of navigation backends that
# can run as the PRIMARY real-time estimator in the closed-loop run pipeline.
# Anything outside this set is rejected by ``build_navigation_backend`` below
# (→ 422 at /api/runs), so the wizard greys it out instead of advertising a
# pick the runner will reject. Surfaced to the UI via
# ``algorithms_meta.list_backends`` → ``BackendEntry.runnable``. Kept here, next
# to ``_NAV_TABLE``, as the single source of truth so the picker can never
# drift from what actually runs.
#
# Rule #84 (Endpoint Dispatch Consistency) — the pre-flight endpoint
# (``gnc.py::validate_config``) MUST import this set, NOT redefine it.
# That way `RUNNABLE_NAVIGATION_BACKENDS` is the *only* place that decides
# which nav backends are runnable, and the /validate + /runs endpoints can
# never drift. Founding instance D4, 2026-06-05.
RUNNABLE_NAVIGATION_BACKENDS: frozenset[str] = frozenset(
    {"truth", "noisy", "ekf15", "ekf22", "ukf15", "ckf15", "chain"}
)

# ---------------------------------------------------------------------------
# J-PIPELINE.E2E.8.1 (Gap #7, Rule #101 + Rule #84) — the FLIGHT-runnable nav
# subset. The sim needs ``truth`` / ``noisy`` oracles and can run the host-only
# composite ``chain``. None has a board dispatch entry: the oracles require
# plant truth, while the chain needs a separately certified bounded composer.
# Admitting any of them by set subtraction would silently make a newly-added
# server backend flight-runnable before the firmware table implemented it.
#
# The board's ``flight_bindings.cpp::kNavTable`` is a STRICT SUBSET of the
# server's runnable set: it contains ONLY these real estimators. This frozenset
# is the server-side mirror of that table; ``burn.py`` refuses to bake a flight
# binary whose nav backend is outside it (fail-loud at sign time), and
# ``test_flight_runnable_nav_subset`` (Rule #84) asserts the subset relation +
# that the C++ table matches this set exactly.
FLIGHT_RUNNABLE_NAVIGATION_BACKENDS: frozenset[str] = frozenset(
    {"ekf15", "ekf22", "ukf15", "ckf15"}
)
assert FLIGHT_RUNNABLE_NAVIGATION_BACKENDS < RUNNABLE_NAVIGATION_BACKENDS, (
    "FLIGHT_RUNNABLE_NAVIGATION_BACKENDS must be a STRICT subset of "
    "RUNNABLE_NAVIGATION_BACKENDS (the board can only run a subset of what "
    "the sim can run — Rule #84 cross-endpoint dispatch consistency)."
)

# Why each catalogued-but-non-runnable nav backend is excluded from the
# primary-nav picker. These are REAL algorithms (C++ classes exist) — they are
# simply not standalone real-time estimators for the closed loop:
#   * factor-graph → offline post-flight batch smoother (Dellaert-Kaess 2017)
#   * mht          → target-state tracker that feeds GUIDANCE, not nav
NAV_NON_RUNNABLE_REASON: dict[str, str] = {
    "factor-graph": (
        "Offline post-flight batch smoother — not a real-time nav backend."
    ),
    "mht": (
        "Target tracker that feeds guidance — not a standalone nav backend."
    ),
}

# ---------------------------------------------------------------------------
# Rule #84 — Control-side dispatch SSOT (sibling of NAV_* above).
#
# The Pydantic ``ControlBackend`` Literal accepts 8 ids (the catalog) but
# ``build_autopilot_backend`` raises ValueError for ``adaptive`` (the
# L1AdaptiveController is a SISO design-time tool, not an AutopilotBackend).
# Kept HERE so the /validate pre-flight (``gnc.py``) imports these from the
# same module the runtime dispatches from — Rule #23 single-source guarantee
# that closes the dispatch drift FROM THE SOURCE. Founded with the navigation
# sibling in J-D4.RULE84.1 (2026-06-05).
RUNNABLE_CONTROL_BACKENDS: frozenset[str] = frozenset({
    "passthrough", "pid-cascade", "three-loop", "lqr", "linear-mpc",
    "sliding-mode-control", "h-infinity", "dynamic-inversion", "sdre",
})

# Exact runtime-composition SSOT for the controllers wrapped by
# ``AccelToAttitudeAutopilot`` in ``build_autopilot_backend``.  Their bare C++
# registry default consumes attitude_quaternion; the composed runtime backend
# additionally consumes acceleration_ned.  GNC preflight imports this set to
# resolve the same effective contract instead of rejecting PN + LQR/SMC/MPC
# combinations that the runner deliberately adapts.  Adding/removing a wrapper
# requires updating this set and the factory in the same change; contract tests
# pin both directions. @req SR-GUI-REF-CONTRACT-002 Rule #23 Rule #84
ACCEL_TO_ATTITUDE_WRAPPED_CONTROL_BACKENDS: frozenset[str] = frozenset({
    "lqr",
    "linear-mpc",
    "sliding-mode-control",
    "h-infinity",
    "sdre",
})

CONTROL_NON_RUNNABLE_REASON: dict[str, str] = {
    "adaptive": (
        "L1AdaptiveController is a SISO design-time tool, not an "
        "AutopilotBackend. Wrap it in an MIMO adapter before plugging it "
        "into the closed-loop runner (MOCK_DEBT::adaptive-mimo-wrapper-pending)."
    ),
}


# ---------------------------------------------------------------------------
# J-NCS.D1 (2026-06-05) — Guidance + Allocation Rule #84 SSOTs.
#
# The founding D4 closure (J-D4.RULE84.1) only wired the NAV + CONTROL
# sides because those were the surfaces where /validate accepted ids the
# runtime rejected. Guidance + allocation didn't drift at D4 — every
# entry in their dispatch tables IS runnable end-to-end (no `adaptive`
# / `chain` equivalent).
#
# J-NCS.D1 extends Rule #84 to MDB.yaml parity: we want the gate to also
# verify that the wizard's catalog (MDB algorithms with kind=guidance /
# kind=allocation) matches what the runner can execute. To do that the
# gate needs PUBLIC frozensets it can introspect (the existing
# ``_GUIDANCE_TABLE`` + ``_ALLOCATION_TABLE`` are local to their factory
# functions — not greppable from the gate without importing the server).
#
# These two frozensets stay in lock-step with the dispatch tables via
# ``test_runnable_guidance_matches_table`` + the sibling allocation
# test (Rule #59 — the gate's contract requires regression coverage on
# the SSOTs it reads).
RUNNABLE_GUIDANCE_BACKENDS: frozenset[str] = frozenset({
    "passthrough", "ballistic", "pitch-program", "waypoint-3d",
    "glide", "cruise", "boost-alt-hold",
    "pn", "apn", "pn-biased", "optimal-pn", "pure-pursuit", "lead-collision",
    "clos", "igc", "bang-bang", "sliding-mode-guidance", "impact-angle",
})

# J-APE Phase 1 (2026-06-23) — per-law applicable flight phases.
# SSOT consumed by the Pydantic validator + _warnings advisory + UI
# useAlgorithmRegistry. A law listed for phase X means it was DESIGNED
# for that phase (per Zarchan / Bryson / the law's docstring); using
# it in a non-listed phase violates its design assumptions.
#
# Sources (Rule #19):
#   * pn / apn / clos / pure-pursuit / lead-collision — Zarchan Ch.2-4
#     (midcourse + terminal homing)
#   * optimal-pn — Bryson & Ho 1969 §5.3 (terminal-only; minimises
#     control effort subject to miss-distance constraint — requires
#     short time-to-go)
#   * bang-bang — terminal only (switching-curve homing)
#   * impact-angle — terminal only (constrains final attitude)
#   * sliding-mode-guidance — midcourse + terminal (robust, high gain)
#   * pitch-program / gravity-turn — boost only (ascent shaping)
#   * cruise — midcourse (altitude hold + throttle)
#   * glide — midcourse + terminal (lift-to-drag ratio managed descent)
#   * waypoint-3d — boost + midcourse (path following)
#   * passthrough — all phases (no-op identity)
#   * igc — terminal only (integrated guidance-control coupling)
#   * ballistic — all phases (no guidance applied; default fallback)
# TWO-LAYER design (F-BE-3, J-GNC-STRUCT.1 2026-06-29 — NOT a fork, Rule #102):
#   * THIS registry (LAW_APPLICABLE_PHASES) = SOFT run-wire ADVISORY — the
#     design-phase {boost,midcourse,terminal} regime each law was built for
#     (Zarchan/Bryson). Consumed by collect_misapplied_guidance_warnings; warns,
#     never blocks unless strict_physics_check. Keys = run-wire guidance ids,
#     which include the legacy flat alias ``gravity-turn`` (a pitch-program
#     GravityTurn sub-mode accepted by RunRequest.guidance_backend, see
#     test_run_endpoint_launcher_guidance_compat) and EXCLUDE the planning-only
#     ``lambert`` (it remaps to passthrough, no design-regime advisory needed).
#   * gnc_config.GUIDANCE_PHASE_COMPAT = HARD persist VALIDATOR — the wizard
#     bucket {boost,coast,terminal} placement rule for typed GuidanceBackend
#     values in a per_phase/program. Keys = exactly the GuidanceBackend Literal.
#   * bridge: _warnings._FLIGHT_PHASE_CATEGORY_TO_LAW_PHASE maps the detailed
#     FlightPhase category → this registry's law-phase vocabulary.
# Both registries are pinned to the canonical GuidanceBackend Literal by
# test_guidance_phase_registries_parity (Rule #23 — any new law forgotten in
# either registry, or a stray key in either, trips CI).
LAW_APPLICABLE_PHASES: dict[str, frozenset[str]] = {
    "pn":                     frozenset({"midcourse", "terminal"}),
    "apn":                    frozenset({"midcourse", "terminal"}),
    "optimal-pn":             frozenset({"terminal"}),
    "bang-bang":              frozenset({"terminal"}),
    "pitch-program":          frozenset({"boost"}),
    "gravity-turn":           frozenset({"boost"}),
    "clos":                   frozenset({"midcourse", "terminal"}),
    "igc":                    frozenset({"terminal"}),
    "impact-angle":           frozenset({"terminal"}),
    "sliding-mode-guidance":  frozenset({"midcourse", "terminal"}),
    "pure-pursuit":           frozenset({"midcourse", "terminal"}),
    "lead-collision":         frozenset({"midcourse", "terminal"}),
    "cruise":                 frozenset({"midcourse"}),
    "boost-alt-hold":          frozenset({"boost"}),
    # J-M130-FIX3 — biased PN + impact-angle; valid from authority entry
    # (the Bref loft) through terminal impact (M130 pn2).
    "pn-biased":              frozenset({"boost", "midcourse", "terminal"}),
    "glide":                  frozenset({"midcourse", "terminal"}),
    "waypoint-3d":            frozenset({"boost", "midcourse"}),
    "passthrough":            frozenset({"boost", "midcourse", "terminal"}),
    "ballistic":              frozenset({"boost", "midcourse", "terminal"}),
}

# Guidance has no catalog-but-non-runnable ids today — every Pydantic
# Literal value lands in ``_GUIDANCE_TABLE``. The empty dict mirrors
# the control side shape so the gate sees a consistent surface, and
# leaves room for a future entry (e.g. an offline trajectory optimiser
# that catalogues but doesn't dispatch).
GUIDANCE_NON_RUNNABLE_REASON: dict[str, str] = {}


RUNNABLE_ALLOCATION_BACKENDS: frozenset[str] = frozenset({
    "ballistic-passthrough", "fins", "tvc", "rcs", "blended",
})

# Same story as guidance — every allocator id is runnable today.
ALLOCATION_NON_RUNNABLE_REASON: dict[str, str] = {}


# ---------------------------------------------------------------------------
# J-PIPELINE.E2E.24.0 (2026-06-18) — Sliced-binary SSOT alias bridge.
#
# Phase 24 (BINARY_DISTRIBUTION_DECISIONS::binary_scope=B) slices dormant
# algorithms out of the flight binary. TU-exclusion is ALREADY driven by the
# resolver (tools/dependency_resolver.py), keyed on the snake_case `algorithm:`
# id in each core_cpp/src/**/*.deps.yaml. But the dispatch tables + the
# RUNNABLE_* frozensets above use kebab marketing ids. The two namespaces had
# NO programmatic bridge — so the package-sliced `-DJIHAD_INCLUDE_*` guard set
# could only be hand-maintained, which Rule #84 forbids (drift => a mis-sliced
# flight binary). This map IS the bridge: it lets burn.py DERIVE the flag set
# from the qualified FlightGncPackage selection, never a parallel list.
#
#   KEY = dispatch/SSOT backend-id (kebab) — what the operator selects + what
#         the C++ kNavTable/kAutopilotTable/kGuidanceTable dispatch on.
#   VAL = manifest/TU algorithm-id (snake) — the deps.yaml `algorithm:` field
#         the resolver excludes on, AND the stem of the
#         JIHAD_INCLUDE_<VAL.upper()> guard macro (see include_flag_macro).
#
# Only OWN-TU sliceable algorithms appear here. Shared-TU / always-shipped
# fallbacks (passthrough + pid-cascade in control.cpp; the 9 inline guidance
# laws in guidance.cpp; all 5 allocators in allocation.cpp) are NEVER-SLICE:
# they ship unconditionally and MUST NOT receive a guard — slicing a fallback
# bricks the binary (audit blocker #2 / Risk #4). See
# docs/audits/2026-06-18-sliced-binary-design.md §0/§2.
#
# MANY-TO-ONE: `pure-pursuit` AND `lead-collision` both map to
# `pure_pursuit_guidance` (lead-collision = PurePursuit with lead_collision=
# true — one TU). The TU ships if EITHER backend is selected.
SLICEABLE_ALGORITHM_TU: dict[str, str] = {
    # navigation (identity — manifest id == backend id)
    "ekf15": "ekf15",
    "ekf22": "ekf22",
    "ukf15": "ukf15",
    "ckf15": "ckf15",
    # control (snake manifest -> kebab backend)
    "h-infinity": "h_infinity_controller",
    "sliding-mode-control": "sliding_mode_controller",
    "linear-mpc": "linear_mpc_controller",
    "dynamic-inversion": "indi_autopilot",
    "three-loop": "three_loop_autopilot",
    # guidance (snake manifest -> kebab backend)
    "optimal-pn": "optimal_pn_guidance",
    "pure-pursuit": "pure_pursuit_guidance",
    "lead-collision": "pure_pursuit_guidance",   # shares the TU with pure-pursuit
    "clos": "clos_guidance",
    "bang-bang": "bang_bang_guidance",
    "sliding-mode-guidance": "sliding_mode_guidance",
    "impact-angle": "impact_angle_guidance",
    "igc": "igc_guidance",
}

# Backend ids that are RUNNABLE but NEVER sliceable: their class lives in an
# always-shipped shared TU (control.cpp / guidance.cpp / allocation.cpp), so
# there is no TU to drop and no guard to emit. Listed explicitly so the
# Package-slice tests compare this set with the qualified identifiers in
# flight_source_registry, not the broader simulation RUNNABLE_* catalogs.
NEVER_SLICE_BACKENDS: frozenset[str] = frozenset({
    # control — PassthroughAutopilot + PIDCascadeAutopilot live in control.cpp
    "passthrough", "pid-cascade",
    # guidance — inline in guidance.cpp
    "ballistic", "pitch-program", "waypoint-3d", "glide", "cruise",
    "boost-alt-hold",
    "pn", "apn", "pn-biased",
    # allocation — all in allocation.cpp
    "ballistic-passthrough", "fins", "tvc", "rcs", "blended",
})

def include_flag_macro(manifest_id: str) -> str:
    """``JIHAD_INCLUDE_<MANIFEST_ID_UPPER>`` — package-slice guard macro.

    Derived mechanically from the manifest/TU algorithm id (the value side of
    :data:`SLICEABLE_ALGORITHM_TU`), so the macro set can never be a parallel
    hand-maintained list (Rule #84). Non-alnum runs collapse to a single ``_``.

        >>> include_flag_macro("h_infinity_controller")
        'JIHAD_INCLUDE_H_INFINITY_CONTROLLER'
        >>> include_flag_macro("ekf15")
        'JIHAD_INCLUDE_EKF15'
    """
    import re
    return "JIHAD_INCLUDE_" + re.sub(r"[^0-9A-Za-z]+", "_", manifest_id).upper()


# J-PIPELINE.E2E.24.1 — sliceable seeker drivers (HAL ISeeker linked into the
# flight image). Keyed by `FlightGncPackage.seeker.kind` →
# TU/driver id whose macro derives via include_flag_macro. Only IR is linked
# today (gimbal_ir_serial); Optical's rpi_camera_v3 driver exists but is not
# registered into any flight image, so it never ships and is not sliceable here.
# A package whose seeker kind is not in this map (no seeker, RF_*, Multispectral)
# excludes ALL sliceable seeker drivers.
SLICEABLE_SEEKER_DRIVER: dict[str, str] = {
    "IR": "seeker_ir",
}


def sliced_include_defines(
    selected_backend_ids: "Iterable[str]",
    *,
    seeker_kind: "str | None" = None,
) -> list[str]:
    """``[JIHAD_INCLUDE_<ALGO>=0, …]`` for every TU the package omits.

    J-PIPELINE.E2E.24.1 — the single derivation point feeding
    ``tools.firmware_build.run_build(..., include_defs=…)``. Given a qualified
    FlightGncPackage's backend ids plus its optional ``seeker.kind``, return the
    ``MACRO=0`` tokens for every sliceable algorithm/seeker whose translation
    unit is NOT pulled in by the selection. A dormant unit's factory body,
    dispatch row, and (for estimators) header/class/member are then
    ``#if``-guarded out and dead-code-eliminated, shrinking the binary.

    SSOT (Rule #84): both the candidate set and the macro spelling derive from
    :data:`SLICEABLE_ALGORITHM_TU` / :data:`SLICEABLE_SEEKER_DRIVER` +
    :func:`include_flag_macro`, never a hand list. Many-to-one is honoured at
    the TU level — ``pure-pursuit`` and ``lead-collision`` share
    ``pure_pursuit_guidance.cpp``, so selecting either keeps the TU (its macro
    is omitted from the =0 set). :data:`NEVER_SLICE_BACKENDS` ids
    (pid-cascade/passthrough/PN/fins/…) are not in the map, so they are never
    emitted and always ship.
    """
    selected_tus = {
        SLICEABLE_ALGORITHM_TU[b]
        for b in selected_backend_ids
        if b in SLICEABLE_ALGORITHM_TU
    }
    excluded_tus = set(SLICEABLE_ALGORITHM_TU.values()) - selected_tus

    # Seeker drivers: keep only the TU for the selected seeker kind (if any).
    selected_seeker_tu = SLICEABLE_SEEKER_DRIVER.get(seeker_kind or "")
    excluded_seeker_tus = {
        tu for tu in SLICEABLE_SEEKER_DRIVER.values() if tu != selected_seeker_tu
    }

    return sorted(
        f"{include_flag_macro(tu)}=0" for tu in (excluded_tus | excluded_seeker_tus)
    )


def build_navigation_backend(
    name: str,
    *,
    long_range_mode: bool = False,
    dt_s: float = 0.01,
    params: Any = None,
    sensors: Any = None,
    gravity_ned: Any = None,
):
    """Return a ``shared_ptr<NavigationBackend>`` for the given id.

    Supported ids:
        "truth"   → TruthNavigation (perfect-state passthrough)
        "noisy"   → NoisyTruthNavigation (truth + IMU/GPS Gaussian noise)
        "ekf15"   → EKF15Navigation
        "ekf22"   → EKF22Navigation
        "ukf15"   → UKF15Navigation
        "ckf15"   → CKF15Navigation

    ``dt_s`` (J-R7.46.1): the simulator integration step. Only the
    ``"noisy"`` backend uses it — its per-step IMU white-noise σ is
    discretised to ``dt_s`` (Zarchan Ch.4 σ=√(F/h)) so the injected PSD is
    invariant to the tick rate. Defaults to the canonical 100 Hz (0.01 s) ⇒
    bit-exact legacy behaviour; the real-estimator backends ignore it.

    ``params`` (J-R7.1.2): optional :class:`schemas.NavigationParams`.
    Consumed by the noisy-truth backend (per-sensor noise multipliers) AND,
    since J-R7.62, by the EKF/UKF/CKF/EKF22 backends: ``ekf_q_diag``
    (process-noise SPECTRAL DENSITIES → ``cfg.process_noise`` → the filter's
    dt-safe ``Q = diag(density²)·dt``, NOT a raw Q diagonal) + ``ekf_r_diag``
    (per-sensor measurement VARIANCES → the wrapper's per-sensor σ=√var → the
    isotropic measurement R). See ``_apply_ekf_q_diag`` / ``_apply_ekf_r_diag``
    above for the backend-specific layout (4/7 densities, 3/4 variances) +
    length validation (→ 422 on mismatch). ``None`` ⇒ filter defaults
    (bit-exact). Setting them on truth/noisy is a no-op (warned by
    ``_warnings.collect_ekf_tuning_warnings``).

    ``sensors`` (J-R7.51, C2 fix): optional :class:`gnc_config.SensorsConfig`
    (the Stage 3.1 chip selection). When present, the ``"noisy"`` backend's
    base noise is RESOLVED FROM THE SELECTED CHIPS (mode=library datasheet /
    custom overrides / ideal=zero) instead of the generic C++ defaults — so a
    wizard run with a BMI088 + u-blox ZED-F9P actually flies that chip's noise
    (Rule #16). ``None`` ⇒ the legacy default-config path (bit-exact). Only the
    ``"noisy"`` backend consumes it; the EKF-family backends read chip sigmas
    via the ``imu_config``/``SimulatedImu`` wire instead.
    """
    multipliers = (
        getattr(params, "sensor_noise_multipliers", None) if params is not None else None
    )

    def _noisy():
        if sensors is not None:
            # C2 fix (J-R7.51, Rule #16): the wizard-selected sensor chips drive
            # the noisy backend's base noise. The resolver maps the chip catalog
            # (library) / overrides (custom) / zero (ideal) into absolute
            # per-step sigmas AND already discretises the IMU white noise to
            # dt_s (Zarchan Ch.4 σ=√(F/h)) + carries the GPS cadence (C1, J-R7.50).
            # So we must NOT _dt_rescale_white_noise again below — the resolver
            # already did it; a second pass would inflate σ by √(canonical/dt).
            cfg = build_noisy_truth_config_from_sensors_config(sensors, dt_s)
        else:
            # Legacy raw path: C++ default σ (calibrated at the canonical 100 Hz).
            cfg = m13_py.gnc.NoisyTruthConfig()
        # Per-sensor stress sliders apply on top in BOTH paths (Rule #16 — the
        # Stage 3.1 1.0–10× multipliers stay live regardless of mode). The
        # resolver does NOT consume noise_multipliers (they arrive via
        # nav_params), so this is applied exactly once — no double-scaling.
        _apply_noisy_truth_multipliers(cfg, multipliers)
        seed = (
            getattr(params, "sensor_noise_seed", None)
            if params is not None else None
        )
        if seed is not None:
            cfg.seed = int(seed)
        if sensors is None:
            # J-R7.46.1 — Zarchan Ch.4 σ=√(F/h): discretise the default per-step
            # white noise to dt_s so the injected PSD (σ²·dt) is invariant to the
            # integration step (truth_navigation.cpp:158-160). The resolver path
            # already did this, hence the guard. Bias/GPS/mag stay dt-independent.
            _dt_rescale_white_noise(cfg, dt_s)
        return m13_py.gnc.NoisyTruthNavigation(long_range_mode, cfg)

    # J-R7.62: EKF/UKF/CKF family — build the wrapper config + apply the
    # wizard ekf_q_diag (process-noise densities) + ekf_r_diag (per-sensor
    # measurement variances). None ⇒ filter defaults ⇒ bit-exact legacy.
    def _ekf_family():
        q_diag = getattr(params, "ekf_q_diag", None) if params is not None else None
        r_diag = getattr(params, "ekf_r_diag", None) if params is not None else None

        def _apply_gravity(cfg):
            # Rule #108 (F2 fix) — mechanize the plant's launch-site gravity in
            # the filter instead of a hardcoded flat 9.80665. ``None`` (no
            # launch site / legacy caller) leaves the C++ default
            # (0,0,9.80665) ⇒ bit-exact frozen baselines (Rule #20).
            if gravity_ned is not None:
                cfg.gravity_ned = np.asarray(gravity_ned, dtype=float)

        def _apply_sensor_noise_seed(cfg):
            seed = (
                getattr(params, "sensor_noise_seed", None)
                if params is not None else None
            )
            if seed is not None:
                cfg.seed = int(seed)

        if n == "ekf22":
            cfg = m13_py.gnc.EKF22NavConfig()
            _apply_ekf_q_diag(cfg, q_diag, n_state=22)
            _apply_ekf_wire_sigmas(
                cfg, sensors, multipliers, dt_s, has_mag=True, params=params,
                r_diag=r_diag,
            )
            _apply_gravity(cfg)
            _apply_sensor_noise_seed(cfg)
            return m13_py.gnc.EKF22Navigation(long_range_mode, cfg)
        cfg_ctor = {
            "ekf15": m13_py.gnc.EKF15NavConfig,
            "ukf15": m13_py.gnc.UKF15NavConfig,
            "ckf15": m13_py.gnc.CKF15NavConfig,
        }[n]
        nav_ctor = {
            "ekf15": m13_py.gnc.EKF15Navigation,
            "ukf15": m13_py.gnc.UKF15Navigation,
            "ckf15": m13_py.gnc.CKF15Navigation,
        }[n]
        cfg = cfg_ctor()
        _apply_ekf_q_diag(cfg, q_diag, n_state=15)
        _apply_ekf_wire_sigmas(
            cfg, sensors, multipliers, dt_s, has_mag=False, params=params,
            r_diag=r_diag,
        )
        _apply_sensor_noise_seed(cfg)
        _apply_gravity(cfg)
        # J-UKF15-SIGMA (2026-07-10) — UKF-only sigma-point tuning. ekf15 /
        # ckf15 have no alpha/beta/kappa (structurally different filters), so
        # the params are consumed only when the operator picked ``ukf15``.
        # Each None ⇒ C++ default (bit-exact for the pre-J-UKF15-SIGMA path,
        # Rule #20). audience=operator (Rule #47): these are the defining
        # UKF knobs Wan-van der Merwe expect the operator to tune.
        if n == "ukf15" and params is not None:
            if (a := getattr(params, "ukf15_alpha", None)) is not None:
                cfg.alpha = float(a)
            if (b := getattr(params, "ukf15_beta", None)) is not None:
                cfg.beta = float(b)
            if (k := getattr(params, "ukf15_kappa", None)) is not None:
                cfg.kappa = float(k)
        return nav_ctor(long_range_mode, cfg)

    # J-R3.5.x-chain-runner — build EstimatorChainNavigation from the
    # NavigationChainConfig stages. The chain config arrives via the
    # GncConfig.navigation.chain field, which build_chain_for_request
    # threads through the `params` argument.
    _PHASE_MAP = {"boost": 0, "coast": 1, "terminal": 2}
    def _phase_to_int(phase: Any) -> int:
        if phase is None:
            return -1
        s = str(phase).lower()
        return _PHASE_MAP.get(s, -1)

    def _mk_chain_stage(backend_id: str, flight_phase: int,
                        enabled: bool = True):
        # The pybind ``ChainStageConfig`` exposes ONLY the default ctor +
        # def_readwrite fields (see jihad_py_module.cpp:5498-5502) — it has NO
        # keyword constructor. Constructing via ``ChainStageConfig(backend_id=…)``
        # raises TypeError → HTTP 500 at /api/runs for every chain pick.
        # F-CPP-4 (prior session) registered chain → EstimatorChainNavigation in
        # the C++ native registry AND added "chain" to RUNNABLE_NAVIGATION_BACKENDS,
        # but this Python run-wire factory still used the non-existent kwargs ctor
        # (untested path) — so chain validated as runnable yet crashed at runtime
        # (a Rule #84 dispatch drift WORSE than the original D4: 500, not 422).
        # Field assignment is the correct, no-rebuild fix (J-GNC-STRUCT.1).
        s = m13_py.gnc.ChainStageConfig()
        s.backend_id = backend_id
        s.flight_phase = flight_phase
        s.enabled = enabled
        return s

    def _chain():
        chain_cfg = getattr(params, "chain", None) if params is not None else None
        stages_py = []
        if chain_cfg is not None:
            for stage in getattr(chain_cfg, "stages", []):
                stages_py.append(_mk_chain_stage(
                    stage.backend,
                    _phase_to_int(getattr(stage, "phase", None)),
                    stage.enabled,
                ))
        if not stages_py:
            # Default: EKF15 for boost + UKF15 for coast.
            stages_py = [
                _mk_chain_stage("ekf15", 0),
                _mk_chain_stage("ukf15", 1),
            ]
        seed_val = getattr(params, "seed", None) if params is not None else None
        return m13_py.gnc.EstimatorChainNavigation(
            long_range_mode=long_range_mode,
            stages=stages_py,
            seed=seed_val,
        )

    # J-R7.13.2: lookup-table dispatch (Rule #24).
    _NAV_TABLE: dict[str, Any] = {
        "truth": lambda: m13_py.gnc.TruthNavigation(
            long_range_mode=long_range_mode),
        "noisy": _noisy,
        "ekf15": _ekf_family,
        "ekf22": _ekf_family,
        "ukf15": _ekf_family,
        "ckf15": _ekf_family,
        "chain": _chain,
    }
    # Drift guard (Rule #16): the runnable table and the advertised SSOT must
    # never diverge, otherwise the picker would grey out something that runs
    # (or advertise something that 422s). Cheap, factory-construction only.
    assert frozenset(_NAV_TABLE) == RUNNABLE_NAVIGATION_BACKENDS, (
        "RUNNABLE_NAVIGATION_BACKENDS drifted from _NAV_TABLE"
    )
    n = (name or "truth").lower()
    factory = _NAV_TABLE.get(n)
    if factory is None:
        # Rule #13 fail-loud: a non-runnable-but-catalogued backend gets an
        # honest reason; a truly unknown id gets the supported list.
        reason = NAV_NON_RUNNABLE_REASON.get(n)
        if reason is not None:
            raise ValueError(
                f"Navigation backend '{name}' is not runnable as the primary "
                f"real-time estimator: {reason} Runnable backends: "
                f"{', '.join(sorted(RUNNABLE_NAVIGATION_BACKENDS))}.")
        raise ValueError(
            f"Unknown navigation backend '{name}'. "
            f"Supported: {', '.join(_NAV_TABLE)}")
    return factory()


# ---------------------------------------------------------------------------
# Guidance
# ---------------------------------------------------------------------------
# Server-side default LOS-rate fading-memory cutoff (Hz) for the production
# proportional-navigation / augmented-PN run pipeline. Zarchan, "Tactical and
# Strategic Missile Guidance", Ch.6: a guidance loop with NO measurement lag
# (zero-lag) yields OPTIMISTIC miss-distance projections — the headline failure
# mode of an unrealistic guidance model. The §8 fading-memory filter is the
# canonical noise-filter lag of Zarchan's homing loop; applying it deterministically
# (no stochastic noise — that stays opt-in via seeker_los_noise) gives the
# default run a realistic guidance time constant instead of an ideal zero-lag rate.
#
# Why 5 Hz (τ = 1/(2π·f_c) ≈ 31.8 ms):
#   * Inside Zarchan's "5-20 Hz typical for tactical missiles" band (guidance.hpp),
#     at the conservative (more-lag) end — the SAFE direction for miss (Ch.6:
#     larger T ⇒ larger miss; under-estimating T is the optimism this fixes).
#   * Respects the RK4 integration-step bound at the canonical dt = 10 ms: the
#     fastest mode stays the fin servo (τ ≈ 25 ms, τ/2 = 12.5 ms ≥ dt), so this
#     default never trips collect_integration_step_warnings (a higher cutoff such
#     as 10 Hz, τ/2 ≈ 8 ms < 10 ms, WOULD — see _warnings.py).
#
# This is a RUN-PIPELINE (application) policy, NOT the C++ library default:
# PNConfig::los_rate_filter_cutoff_hz stays 0.0 so the ~25 closed-loop unit tests
# + 91 MCAP replay fixtures that construct PNConfig{} directly remain bit-exact
# (Rule #20 determinism). The operator escape hatch is an EXPLICIT 0.0 (design /
# debug zero-lag); leaving the field unset (None) opts into this realistic default.
#
# DUAL ROLE (the field name only tells half the story — J-R7.CH7.10):
#   * WITH seeker noise — the Ch.7 NOISE smoother. But the noisy LOS is filtered
#     UPSTREAM by the two-state β filter (SeekerLosModel) and PN consumes that
#     measured rate directly (guidance.cpp branch A), so THIS PN-side cutoff is
#     BYPASSED — the β filter owns the noise role.
#   * WITHOUT seeker noise (the default path) — the GUIDANCE RESPONSE TIME
#     CONSTANT τ = 1/(2π·f_c). On the clean (truth) geometric ω_LOS it removes no
#     noise; it imposes the realistic finite-bandwidth lag above (guidance.cpp
#     branch C). This is the role the field actually plays by default.
# The dual role is surfaced to the operator by
# `_warnings.collect_guidance_time_constant_warnings` (info `rule-16-guidance-
# time-constant`) so the default lag is explicit, not buried in the field name.
DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ = 5.0


def resolve_los_rate_filter_cutoff_hz(params: Any) -> float:
    """Effective LOS-rate filter cutoff (Hz) the PN/APN run pipeline applies.

    Explicit ``GuidanceParams.los_rate_filter_cutoff_hz`` always wins — including
    an explicit ``0.0`` (the deliberate zero-lag escape hatch). Only an UNSET
    field (params None, or the attribute None) falls through to the realistic
    server default (Zarchan Ch.6 — see ``DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ``).

    Single source of truth so the factory (``_make_pn_config``) and the
    operator-facing integration-step warning (``app.py``) agree on the value
    actually flown (Rule #13 fail-loud / Rule #36 no silent divergence).
    """
    if params is not None:
        fc = getattr(params, "los_rate_filter_cutoff_hz", None)
        if fc is not None:
            return float(fc)
    return DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ


# ── J-R7.CH7.2 — seeker LOS-rate two-state fading-memory factor β resolver ──
#
# Zarchan Ch.7's central premise: under measurement noise the fading-memory
# filter is MANDATORY before forming the PN command — a noisy seeker with NO
# smoothing (β=0, the finite-difference corner) feeds raw differentiated noise
# to the autopilot. So the run pipeline must NEVER leave a noisy seeker
# unsmoothed by ACCIDENT. This resolver applies the smart default; the C++
# SeekerLosConfig.los_rate_filter_beta stays 0.0 (mechanism, not policy — the
# seeker model can't tell "0 = raw experiment" from "0 = unset", since 0 is a
# valid β; the policy lives here at the server boundary, mirroring the PN-side
# cutoff resolver above).
DEFAULT_SEEKER_LOS_BETA = 0.8  # Zarchan Ch.7 nominal (Figs 7.2-7.3)


def resolve_seeker_los_beta(
    *,
    filter_beta: Optional[float],
    filter_cutoff_hz: float,
    angle_noise_sigma_mrad: float,
    dt_s: float,
) -> float:
    """Effective Zarchan Ch.7 two-state memory factor β the run actually flies.

    Policy (single source of truth so the config build + the operator-facing
    warning agree — Rule #13 / #36 no silent divergence):

      1. EXPLICIT ``filter_beta`` always wins — including an explicit ``0.0``
         (the deliberate raw-seeker experiment; surfaced as an error-severity
         advisory by ``collect_seeker_los_filter_warnings``).
      2. else the DEPRECATED ``filter_cutoff_hz > 0`` → dt-aware bridge
         β = exp(−π·f_c·dt) (DEPRECATIONS.yaml::seeker-filter-cutoff-hz).
      3. else white noise is present (β omitted) → ``DEFAULT_SEEKER_LOS_BETA``:
         the filter is mandatory under noise, so a noisy seeker is NEVER left
         unsmoothed by accident (the J-R7.CH7.2 footgun fix).
      4. else (no noise, β omitted) → 0.0 (finite-difference corner, the
         noise-free reduction; bit-exact-ish to the analytic geometry).
    """
    if filter_beta is not None:
        return float(filter_beta)
    if filter_cutoff_hz > 0.0:
        return math.exp(-math.pi * filter_cutoff_hz * dt_s)
    if angle_noise_sigma_mrad > 0.0:
        return DEFAULT_SEEKER_LOS_BETA
    return 0.0


# ── J-R7.CH7.4 — seeker LOS sample interval Ts resolver (Zarchan Ch.7) ──────
#
# Zarchan Ch.7 ("Listing 7.1"): the dynamics integrate every H while the seeker
# filter updates every Ts, and "the ratio Ts/H must be a large integer so that
# effects in between sampling instants are treated properly." The two-state
# filter's β knob is PER-SAMPLE, so Ts must be a property of the SEEKER hardware,
# NOT tied to the integrator dt — otherwise β's effective bandwidth silently
# tracks the integration step and the "β = 0.8 = Zarchan sluggish nominal" the
# docs promise never reproduces.
#
# The default 10 Hz (Ts = 0.1 s) is Zarchan's nominal sample time; at the default
# dt = 0.01 s it gives Ts/H = 10 (a large integer) and pairs with the β = 0.8
# default to reproduce the reference homing loop exactly. Like the β resolver
# above, this is RUN-PIPELINE POLICY — the C++ SeekerLosConfig.sample_interval_s
# stays 0.0 (the legacy sample-every-tick sentinel) so direct C++ callers /
# unit tests / MCAP fixtures remain bit-exact (Rule #20).
DEFAULT_SEEKER_LOS_SAMPLE_RATE_HZ = 10.0  # Zarchan Ch.7 nominal (Ts = 0.1 s)


def resolve_seeker_los_sample_interval_s(
    *,
    sample_rate_hz: Optional[float],
    dt_s: float,
) -> float:
    """Effective seeker sample interval Ts (s) — an exact integer multiple of dt.

    Single source of truth so the config build (``app.py``) and the operator-
    facing advisory (``collect_seeker_los_sample_rate_warnings``) agree on the Ts
    actually flown (Rule #13 / #36 no silent divergence).

    Policy:
      1. ``sample_rate_hz`` (or the 10 Hz Zarchan nominal default when omitted)
         gives the requested interval Ts_req = 1 / rate.
      2. Snap Ts_req to the nearest integer multiple of ``dt_s`` (Zarchan: Ts/H
         must be an integer) with a floor of one stride — the seeker cannot
         sample faster than the integrator advances (Ts ≥ H).

    Returns the realized Ts = stride · dt_s (> 0). The caller assigns it to
    ``SeekerLosConfig.sample_interval_s``; the C++ runner re-validates the
    integer relation as defense-in-depth (Rule #13).
    """
    rate = (
        float(sample_rate_hz)
        if (sample_rate_hz is not None and sample_rate_hz > 0.0)
        else DEFAULT_SEEKER_LOS_SAMPLE_RATE_HZ
    )
    ts_requested_s = 1.0 / rate
    stride = max(1, round(ts_requested_s / dt_s))
    return stride * dt_s


def _apply_guidance_accel_cap(cfg: Any, params: Any) -> None:
    """Forward the shared acceleration-output cap onto any guidance
    config that exposes an ``accel_cmd_max`` field.

    ``GuidanceParams.accel_cmd_max`` (m/s²) is a shared output-channel cap
    slider. Before J-ACCELCAP-MIXMATRIX it reached only PN + optimal-PN; the
    six other homing laws (CLOS / IGC / impact-angle / SMC / pure-pursuit /
    lead-collision) ran on the bare C++ default (100 m/s²) so the slider was
    inert for them. This shared helper (Rule #23 — one source, every continuous
    law) closes the Rule #99 input-influence gap: the same knob now saturates
    every law whose ``compute()`` clips ``a_cmd`` to ``accel_cmd_max``. It is
    not a universal plant limit: a controller that selects another available
    channel (for example ``attitude_quaternion``) does not consume the clipped
    acceleration command.

    ``None`` (unset) ⇒ keep the C++ default (bit-exact, Rule #20). The finite +
    positive guard mirrors the sibling knobs in these factories (Rule #12) — a
    direct caller cannot poison the config even bypassing the Pydantic schema
    (which already enforces ``gt=0.0, le=500.0``).
    """
    if params is None:
        return
    cap = getattr(params, "accel_cmd_max", None)
    if cap is not None and math.isfinite(cap) and cap > 0.0:
        cfg.accel_cmd_max = float(cap)


def _make_pn_config(params: Any) -> Any:
    """Build a ``PNConfig`` honouring ``GuidanceParams.pn_gain`` /
    ``accel_cmd_max`` / ``los_rate_filter_cutoff_hz``.

    ``pn_gain`` / ``accel_cmd_max`` → C++ defaults when unset (N=4.0,
    accel_cmd_max=100.0). The LOS-rate filter is the exception: an UNSET cutoff
    resolves to the realistic server default (``DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ``,
    Zarchan Ch.6) rather than the C++ 0.0 zero-lag — the production run must not
    fly an optimistic zero-lag guidance loop. An explicit ``0.0`` still disables
    the filter (operator opt-out for design/debug zero-lag).

    J-R7.36.x — Zarchan §8 LOS-rate fading-memory wire field. The field flows
    UI → Pydantic GuidanceParams → here → PNConfig → ProportionalNavigation
    → Simulator. Rule #16 wire trail registered in
    docs/system/UI_RUNTIME_REACH.yaml::pn-los-rate-filter-cutoff-hz.
    """
    cfg = m13_py.gnc.PNConfig()
    # Zarchan Ch.6 — realistic guidance lag by default (resolved before the
    # early return so a run with NO GuidanceParams still gets the lag, not 0.0).
    cfg.los_rate_filter_cutoff_hz = resolve_los_rate_filter_cutoff_hz(params)
    if params is None:
        return cfg
    if (n := getattr(params, "pn_gain", None)) is not None:
        cfg.N = float(n)
    _apply_guidance_accel_cap(cfg, params)
    return cfg


def _make_optimal_pn_config(params: Any) -> Any:
    """Build an ``OptimalPnConfig`` honouring ``optimal_pn_n_prime`` /
    ``accel_cmd_max``. None → C++ defaults.
    """
    cfg = m13_py.gnc.OptimalPnConfig()
    if params is None:
        return cfg
    if (npr := getattr(params, "optimal_pn_n_prime", None)) is not None:
        cfg.N_prime = float(npr)
    _apply_guidance_accel_cap(cfg, params)
    return cfg


# ---------------------------------------------------------------------------
# Canonical set of guidance backends that REQUIRE an engagement target.
#
# Every entry's C++ ``compute()`` opens with
# ``if (!target.has_value()) { mode = Standby; return; }`` — verified
# against core_cpp/src/gnc/{guidance, optimal_pn_guidance,
# pure_pursuit_guidance, impact_angle_guidance, igc_guidance,
# bang_bang_guidance, clos_guidance, sliding_mode_guidance}.cpp. Without a
# target (with ``has_pos_ned_launch``) they idle and the vehicle flies
# ballistically.
#
# Consumed by:
#   * app.py — informational only (the runner is always handed the target
#     when ``target_pose`` is present, regardless of backend).
#   * _warnings.collect_guidance_target_warnings — Rule #13 fail-loud: when
#     one of these is selected but no ``target_pose`` is supplied, surface a
#     ``warn`` so the operator sees "guidance idle" instead of misreading a
#     silent ballistic trajectory as a guided intercept.
#
# Single source of truth (Rule #23 / #24): the warning collector imports
# this set rather than re-declaring it, so a new homing law is added once.
TARGET_SEEKING_GUIDANCE_BACKENDS: frozenset[str] = frozenset({
    "pn",
    "apn",
    "optimal-pn",
    "pure-pursuit",
    "lead-collision",
    "clos",
    "igc",
    "bang-bang",
    "sliding-mode-guidance",
    "impact-angle",
    # J-M130-FIX3 — biased PN + impact-angle homes from authority entry
    # (the Bref loft needs the target bearing/range to seed itself).
    "pn-biased",
    # J-AIR.2.1 / 3.1 (G3/G4) — glide + cruise emit an accel_cmd_ned (lift /
    # altitude-hold + cross-track) that needs the autopilot + allocator to
    # realise it on the airframe; an explicit pick without control/allocation
    # auto-fills the proven three-loop + fins stack (app.py), and a pick without
    # a target surfaces the "guidance idle" warn (collect_guidance_target_warnings).
    "glide",
    "cruise",
})

# Single source of truth (Rule #23/#24) for the guidance laws whose C++
# ``compute()`` actually CONSUMES the seeker's measured line-of-sight rate
# (``nav.has_los_rate_meas`` → ``nav.los_rate_meas_ned``). Today only the
# classical proportional-navigation family reads that signal — see the
# ``if (nav.has_los_rate_meas)`` branch in
# ``core_cpp/src/gnc/guidance.cpp`` (PN) which ``AugmentedPnGuidance``
# inherits verbatim; ``PnBiasedGuidance`` consumes the measured rate in its
# planar PN term.
#
# Every OTHER target-seeking law (optimal-PN, pure-pursuit, lead-collision,
# CLOS, IGC, bang-bang, sliding-mode, impact-angle) is a ZEM- or
# geometry-based formulation that derives its command from R / V_rel
# (target position + velocity) directly and NEVER touches
# ``los_rate_meas_ned`` — so enabling ``seeker_los_noise`` has no effect on
# them (the ``optimal_pn_guidance.cpp`` ``omega_LOS`` at the end is purely
# geometric telemetry). This set lets the warnings layer (Rule #16 / #34)
# disclose both gaps: (a) PN/APN running with an idealized noise-free LOS
# rate, and (b) a ZEM law silently ignoring configured seeker noise.
#
# Drift between this set and the C++ branch is a Rule #34 fidelity bug —
# adding a law here REQUIRES wiring it to read ``nav.los_rate_meas_ned``.
# @req SR-SIM-SEEKER-LOS-001 Rule #16 Rule #34
LOS_RATE_CONSUMING_GUIDANCE_BACKENDS: frozenset[str] = frozenset({
    "pn",
    "apn",
    "pn-biased",
})

# Only PN/APN apply the legacy guidance-side IIR when no seeker measurement is
# present. pn-biased consumes the seeker rate directly in its planar term.
PN_SIDE_LOS_FILTER_GUIDANCE_BACKENDS: frozenset[str] = frozenset({
    "pn",
    "apn",
})

# J-R7.CH7.5 — backends that consume the ESTIMATED target acceleration
# (NavState::target_accel_est_ned) from the Zarchan Ch.7 three-state
# target-maneuver estimator. Only the Augmented-PN family applies the
# ½·N·a_T augmentation term that reads it; plain PN (use_apn=false) and the
# ZEM laws ignore it. Drift between this set and the C++ `use_apn` branch is a
# Rule #16 fidelity bug. @req SR-GUI-TGT-MANEUVER-002 Rule #16
TARGET_MANEUVER_CONSUMING_GUIDANCE_BACKENDS: frozenset[str] = frozenset({
    "apn",
})


def _gravity_turn_burnout_pitch_deg(
    gamma0_deg: float, thrust_accel_mps2: float, burn_time_s: float
) -> float:
    """Flight-path angle (deg above horizon) a gravity turn reaches at burnout.

    Integrates the flat-Earth gravity-turn ODE (Zarchan Ch.12 — the same ODE the
    baseline `tools/generate_pitch_program_baseline.py` freezes):
        dV/dt     = aT - g*sin(gamma)
        dgamma/dt = -(g/V)*cos(gamma)
    forward over the rocket's motor burn time, starting from gamma0. Used as the
    DERIVED default for the Programmed-mode burnout pitch (Rule #37 — the default
    is computed from the rocket's thrust-accel + burn time, NOT a flat 45°). The
    operator may still override it via GuidanceParams. Deterministic (Rule #20).
    """
    g0 = 9.80665
    v = 30.0  # m/s post-rail seed (> 0 to avoid the 1/V singularity)
    gamma = math.radians(gamma0_deg)
    dt = 0.05
    n = max(1, int(round(burn_time_s / dt)))
    for _ in range(n):
        # RK4 on (V, gamma); position is irrelevant to the burnout angle.
        def deriv(vv: float, gg: float) -> tuple[float, float]:
            vv = max(vv, 1e-6)
            return (thrust_accel_mps2 - g0 * math.sin(gg),
                    -(g0 / vv) * math.cos(gg))
        k1v, k1g = deriv(v, gamma)
        k2v, k2g = deriv(v + 0.5 * dt * k1v, gamma + 0.5 * dt * k1g)
        k3v, k3g = deriv(v + 0.5 * dt * k2v, gamma + 0.5 * dt * k2g)
        k4v, k4g = deriv(v + dt * k3v, gamma + dt * k3g)
        v += (dt / 6.0) * (k1v + 2 * k2v + 2 * k3v + k4v)
        gamma += (dt / 6.0) * (k1g + 2 * k2g + 2 * k3g + k4g)
    return max(-90.0, min(90.0, math.degrees(gamma)))


def _make_pitch_program_config(
    params: Any,
    *,
    launch_flight_path_angle_deg: Optional[float] = None,
    burn_time_s: Optional[float] = None,
    boost_thrust_accel_mps2: Optional[float] = None,
):
    """Build a ``PitchProgramConfig`` for the boost ascent pitch program.

    Closes the Rule #41 handoff (F36): the boost pitch program CONTINUES from
    the operator's launch angle — ``launch_flight_path_angle_deg`` (threaded from
    ``RunRequest.launch_pitch_deg``) seeds γ₀ instead of the legacy hardcoded 45°.
    ``burn_time_s`` (the rocket motor burn time) drives the programmed θ(t) ramp
    (Rule #37 — derived, not fixed). The wizard selects the mode + burnout pitch
    via :class:`schemas.GuidanceParams`; both modes are anchored to Zarchan Ch.12
    (gravity turn) / Ch.24 (trajectory shaping). @req SR-GUI-PITCHPROG-001
    """
    cfg = m13_py.gnc.PitchProgramConfig()
    if (launch_flight_path_angle_deg is not None
            and math.isfinite(launch_flight_path_angle_deg)):
        cfg.launch_flight_path_angle_deg = float(launch_flight_path_angle_deg)
    if (burn_time_s is not None and math.isfinite(burn_time_s)
            and burn_time_s > 0.0):
        cfg.burn_time_s = float(burn_time_s)
    mode = getattr(params, "pitch_program_mode", None) if params else None
    mode_str = str(mode).lower() if mode is not None else None
    if mode_str == "programmed":
        cfg.mode = m13_py.gnc.PitchProgramMode.Programmed
    elif mode_str == "tabulated":
        cfg.mode = m13_py.gnc.PitchProgramMode.Tabulated
    else:
        cfg.mode = m13_py.gnc.PitchProgramMode.GravityTurn

    # Tabulated θ(t) schedule (J-GNC-PITCHTAB). The schema already validated
    # finiteness / envelope / equal-length / strict monotonicity (Rule #12/#74),
    # so here we just forward the paired arrays; the C++ constructor is the final
    # SSOT that re-sanitises them (a schedule with < 2 points disables the mode
    # and the law fails closed to a γ₀ hold, Rule #13). Time is relative to boost
    # start; θ is ABSOLUTE above horizon (Rule #41 continuity holds via γ₀).
    sched_s = getattr(params, "pitch_program_schedule_s", None) if params else None
    sched_deg = (
        getattr(params, "pitch_program_schedule_deg", None) if params else None
    )
    sched_bearing_deg = (
        getattr(params, "pitch_program_bearing_schedule_deg", None)
        if params else None
    )
    if (cfg.mode == m13_py.gnc.PitchProgramMode.Tabulated
            and sched_s is not None and sched_deg is not None
            and len(sched_s) == len(sched_deg) and len(sched_s) >= 1):
        n = min(len(sched_s), m13_py.gnc.PitchProgramConfig.kMaxSchedulePoints
                if hasattr(m13_py.gnc.PitchProgramConfig, "kMaxSchedulePoints")
                else 16)
        cfg.schedule_count = int(n)
        cfg.schedule_time_s = [float(x) for x in sched_s[:n]]
        cfg.schedule_pitch_deg = [float(x) for x in sched_deg[:n]]
        if (
            sched_bearing_deg is not None
            and len(sched_bearing_deg) == len(sched_s)
        ):
            cfg.schedule_bearing_count = int(n)
            cfg.schedule_bearing_deg = [
                float(x) for x in sched_bearing_deg[:n]
            ]
    burnout = (
        getattr(params, "pitch_program_burnout_pitch_deg", None)
        if params else None
    )
    if burnout is not None and math.isfinite(burnout):
        # Operator override wins (sandbox — R7.34).
        cfg.burnout_pitch_deg = float(burnout)
    elif (cfg.mode == m13_py.gnc.PitchProgramMode.Programmed
          and boost_thrust_accel_mps2 is not None
          and math.isfinite(boost_thrust_accel_mps2)
          and boost_thrust_accel_mps2 > 0.0
          and burn_time_s is not None
          and math.isfinite(burn_time_s)
          and burn_time_s > 0.0):
        # Rule #37 — DERIVE the default burnout pitch from the rocket's
        # thrust-accel + burn time (the gravity-turn burnout angle, Zarchan
        # Ch.12), instead of the flat C++ default 45°. Operator can still tweak.
        cfg.burnout_pitch_deg = _gravity_turn_burnout_pitch_deg(
            cfg.launch_flight_path_angle_deg,
            float(boost_thrust_accel_mps2),
            float(burn_time_s))
    # else: no override + no rocket data → keep the C++ default (45°).
    return cfg


def _make_bang_bang_config(params: Any):
    """Build a ``BangBangConfig`` from the optional GuidanceParams overrides.

    Surfaces the Wertz §18.6 tunables (λ / U_max / ε) the operator sets in
    Stage 3.3; each ``None`` keeps the C++ default. ``U_max`` should match the
    vehicle's RCS capability (pair with an rcs / blended allocator — Rule #18
    guidance↔actuator); deriving its DEFAULT from the RCS spec is tracked as
    ``MOCK_DEBT::bang-bang-umax-vehicle-independent``. Deterministic (Rule #20);
    the pybind field ``lambda`` is exposed as ``lambda_`` (Python keyword).
    @req SR-GUI-BB-001
    """
    cfg = m13_py.gnc.BangBangConfig()
    if params is None:
        return cfg
    lam = getattr(params, "bang_bang_lambda", None)
    if lam is not None and math.isfinite(lam) and lam > 0.0:
        cfg.lambda_ = float(lam)
    u_max = getattr(params, "bang_bang_u_max_mps2", None)
    if u_max is not None and math.isfinite(u_max) and u_max > 0.0:
        cfg.U_max = float(u_max)
    eps = getattr(params, "bang_bang_epsilon", None)
    if eps is not None and math.isfinite(eps) and eps > 0.0:
        cfg.epsilon = float(eps)
    # J-ACCELCAP-MIXMATRIX — the universal accel cap bounds bang-bang too.
    # Bang-bang has no continuous ``accel_cmd_max`` field: it fires the RCS at
    # ±U_max (the thrust-accel magnitude IS its commanded lateral accel). So the
    # universal cap acts as a CEILING on U_max — the vehicle physically cannot
    # pull more than the operator's cap, even via RCS (Rule #99 input influence,
    # honest physical mapping). Applied AFTER any explicit U_max override so the
    # cap is a true upper bound. None ⇒ no clamp (bit-exact, Rule #20).
    cap = getattr(params, "accel_cmd_max", None)
    if cap is not None and math.isfinite(cap) and cap > 0.0:
        cfg.U_max = min(float(cfg.U_max), float(cap))
    return cfg


# ── J-R7.GUIDANCE-PARAMS — operator tunables for the 5 backends that
# previously ran on bare C++ defaults (closes
# MOCK_DEBT::guidance-config-params-ui-reach). Each ``None`` keeps the C++
# default; every override is finite + sign-checked (Rule #12) and
# deterministic (Rule #20). @req SR-GUI-PARAMS-001 ─────────────────────────


def _make_clos_config(params: Any):
    """Build a ``ClosConfig`` from the optional GuidanceParams overrides.

    Surfaces the beam-rider PD gains (Kp / Kd) the operator sets in Stage 3.3,
    plus the universal ``accel_cmd_max`` cap (J-ACCELCAP-MIXMATRIX).
    """
    cfg = m13_py.gnc.ClosConfig()
    if params is None:
        return cfg
    kp = getattr(params, "clos_kp", None)
    if kp is not None and math.isfinite(kp) and kp > 0.0:
        cfg.Kp = float(kp)
    kd = getattr(params, "clos_kd", None)
    if kd is not None and math.isfinite(kd) and kd >= 0.0:
        cfg.Kd = float(kd)
    _apply_guidance_accel_cap(cfg, params)
    return cfg


def _make_igc_config(params: Any):
    """Build an ``IgcConfig`` from the optional GuidanceParams overrides.

    Surfaces the PN-fallback gain N + the angular-accel command limit, plus the
    universal ``accel_cmd_max`` cap (J-ACCELCAP-MIXMATRIX).
    """
    cfg = m13_py.gnc.IgcConfig()
    if params is None:
        return cfg
    n = getattr(params, "igc_n", None)
    if n is not None and math.isfinite(n) and n > 0.0:
        cfg.N = float(n)
    aam = getattr(params, "igc_angular_accel_max_rad_s2", None)
    if aam is not None and math.isfinite(aam) and aam > 0.0:
        cfg.angular_accel_max = float(aam)
    _apply_guidance_accel_cap(cfg, params)
    return cfg


def _make_impact_angle_config(params: Any):
    """Build an ``ImpactAngleConfig`` from the optional GuidanceParams.

    Surfaces N₁ / N₂ + the desired terminal flight-path angle (operator sets
    it in DEGREES; converted to radians for the C++ ``gamma_desired_rad``),
    plus the universal ``accel_cmd_max`` cap (J-ACCELCAP-MIXMATRIX).
    """
    cfg = m13_py.gnc.ImpactAngleConfig()
    if params is None:
        return cfg
    n1 = getattr(params, "impact_angle_n1", None)
    if n1 is not None and math.isfinite(n1) and n1 > 0.0:
        cfg.N1 = float(n1)
    n2 = getattr(params, "impact_angle_n2", None)
    if n2 is not None and math.isfinite(n2) and n2 > 0.0:
        cfg.N2 = float(n2)
    gamma_deg = getattr(params, "impact_angle_gamma_deg", None)
    if gamma_deg is not None and math.isfinite(gamma_deg):
        cfg.gamma_desired_rad = math.radians(float(gamma_deg))
    _apply_guidance_accel_cap(cfg, params)
    return cfg


def _make_sliding_mode_guidance_config(params: Any):
    """Build a ``SlidingModeGuidanceConfig`` from the optional GuidanceParams.

    Surfaces the robust gain K + boundary-layer thickness Φ, plus the universal
    ``accel_cmd_max`` cap (J-ACCELCAP-MIXMATRIX).
    """
    cfg = m13_py.gnc.SlidingModeGuidanceConfig()
    if params is None:
        return cfg
    k = getattr(params, "smc_k", None)
    if k is not None and math.isfinite(k) and k > 0.0:
        cfg.K = float(k)
    phi = getattr(params, "smc_phi", None)
    if phi is not None and math.isfinite(phi) and phi > 0.0:
        cfg.Phi = float(phi)
    _apply_guidance_accel_cap(cfg, params)
    return cfg


def _make_pure_pursuit_config(params: Any, *, lead_collision: bool = False):
    """Build a ``PurePursuitConfig`` from the optional GuidanceParams.

    Surfaces the heading-rate gain K + the universal ``accel_cmd_max`` cap
    (J-ACCELCAP-MIXMATRIX). ``lead_collision`` toggles the
    intercept-prediction mode (the distinct ``lead-collision`` backend) while
    sharing the same tunable (Rule #23) — preserving the J-R7.x lead-collision
    fix (the mode flag must stay set so the option delivers its behaviour).
    """
    cfg = m13_py.gnc.PurePursuitConfig()
    cfg.lead_collision = lead_collision
    if params is None:
        return cfg
    k = getattr(params, "pure_pursuit_k", None)
    if k is not None and math.isfinite(k) and k > 0.0:
        cfg.K = float(k)
    _apply_guidance_accel_cap(cfg, params)
    return cfg


def _make_lead_collision_config(params: Any = None):
    """Lead-collision = pure-pursuit with intercept prediction ON."""
    return _make_pure_pursuit_config(params, lead_collision=True)


def _make_glide_config(params: Any = None):
    """Build a ``GlideConfig`` (J-AIR.2.1, G3) from the optional GuidanceParams.

    ``lift_drag_ratio`` defaults to the C++ MVP 3.0 (matches glide_solver.hpp);
    the wizard may override it via ``GuidanceParams.lift_drag_ratio`` (Rule #16
    wire) once the Stage 3.3 panel surfaces it. ``accel_cmd_max`` is the shared
    saturation knob. Unset fields keep the C++ defaults (bit-exact).
    """
    cfg = m13_py.gnc.GlideConfig()
    if params is None:
        return cfg
    ld = getattr(params, "lift_drag_ratio", None)
    if ld is not None and math.isfinite(ld) and ld > 0.0:
        cfg.lift_drag_ratio = float(ld)
    acc = getattr(params, "accel_cmd_max", None)
    if acc is not None and math.isfinite(acc) and acc > 0.0:
        cfg.accel_cmd_max_mps2 = float(acc)
    # Rule #99: wire the accel-path γ-tracking gain so changing it actually
    # moves the trajectory under the default three-loop / pid autopilot.
    kga = getattr(params, "k_gamma_accel", None)
    if kga is not None and math.isfinite(kga) and kga >= 0.0:
        cfg.k_gamma_accel = float(kga)
    # J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #36
    # provenance + Rule #99 tunability). None ⇒ C++ default (Rule #20).
    at = getattr(params, "glide_alpha_trim_deg", None)
    if at is not None and math.isfinite(at):
        cfg.alpha_trim_deg = float(at)
    kg = getattr(params, "glide_k_gamma", None)
    if kg is not None and math.isfinite(kg) and kg >= 0.0:
        cfg.k_gamma = float(kg)
    return cfg


def _make_cruise_config(params: Any = None):
    """Build a ``CruiseConfig`` (J-AIR.3.1, G4) from the optional GuidanceParams.

    ``cruise_altitude_m`` defaults to 0 ⇒ the law holds the altitude captured at
    the first guided call (the handoff altitude). ``sea_skim_altitude_m`` > 0
    overrides it with a fixed low altitude (anti-ship terminal run-in). Both are
    wizard-overridable via GuidanceParams (Rule #16) once Stage 3.3 surfaces
    them; unset keeps the C++ defaults (bit-exact).
    """
    cfg = m13_py.gnc.CruiseConfig()
    if params is None:
        return cfg
    alt = getattr(params, "cruise_altitude_m", None)
    if alt is not None and math.isfinite(alt) and alt >= 0.0:
        cfg.cruise_altitude_m = float(alt)
    skim = getattr(params, "sea_skim_altitude_m", None)
    if skim is not None and math.isfinite(skim) and skim >= 0.0:
        cfg.sea_skim_altitude_m = float(skim)
    acc = getattr(params, "accel_cmd_max", None)
    if acc is not None and math.isfinite(acc) and acc > 0.0:
        cfg.accel_cmd_max_mps2 = float(acc)
    # Rule #99: wire the accel-path altitude-hold gains so tuning them actually
    # moves the trajectory under the default three-loop / pid autopilot.
    kaa = getattr(params, "k_alt_accel_mps2_per_m", None)
    if kaa is not None and math.isfinite(kaa) and kaa >= 0.0:
        cfg.k_alt_accel_mps2_per_m = float(kaa)
    kva = getattr(params, "k_vz_accel_mps2_per_mps", None)
    if kva is not None and math.isfinite(kva) and kva >= 0.0:
        cfg.k_vz_accel_mps2_per_mps = float(kva)
    kga = getattr(params, "k_gamma_accel", None)
    if kga is not None and math.isfinite(kga) and kga >= 0.0:
        cfg.k_gamma_accel = float(kga)
    # J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-path gains (Rule #36
    # provenance + Rule #99 tunability). Each None ⇒ C++ default ⇒ bit-exact
    # replay of every pre-fix trajectory (Rule #20).
    at = getattr(params, "cruise_alpha_trim_deg", None)
    if at is not None and math.isfinite(at):
        cfg.alpha_trim_deg = float(at)
    ka = getattr(params, "cruise_k_alt", None)
    if ka is not None and math.isfinite(ka) and ka >= 0.0:
        cfg.k_alt = float(ka)
    kv = getattr(params, "cruise_k_vz", None)
    if kv is not None and math.isfinite(kv) and kv >= 0.0:
        cfg.k_vz = float(kv)
    ki = getattr(params, "cruise_k_i", None)
    if ki is not None and math.isfinite(ki) and ki >= 0.0:
        cfg.k_i = float(ki)
    return cfg


def _make_boost_alt_hold_config(
    params: Any = None,
    *,
    launch_alt_m: Optional[float] = None,
    nav_alt_is_msl: bool = False,
):
    """Build a ``BoostAltHoldConfig`` (J-M130-FIX2) from the optional
    GuidanceParams.

    ``boost_alt_hold_altitude_m`` defaults to 0 ⇒ the law captures the altitude
    at the first guided call (level dash). A finite positive value lofts the
    boost climb to that height ABOVE THE LAUNCH SITE (AGL) — the M130
    ``_altitude_autopilot`` set-point. Unset keeps the C++ defaults (bit-exact,
    Rule #20).

    J-BOOST-ALT-HOLD-DATUM (2026-07-13, Rule #2/#41/#101) — ``nav_alt_is_msl`` +
    ``launch_alt_m`` reconcile the AGL setpoint with the datum of the nav.alt
    feedback. On the long-range/ECEF nav path nav.alt is MSL, so the C++ law adds
    ``launch_alt_m`` (the surveyed launch-site altitude, = RunRequest
    ``launch_altitude_m``) to the setpoint; on the flat-NED path nav.alt is
    pad-relative and the offset is 0 (bit-identical, Rule #20). Without this a
    200 m AGL setpoint was read as 200 m MSL at a 2255 m site ⇒ −2055 m error ⇒
    a hard nose-down dive.
    """
    cfg = m13_py.gnc.BoostAltHoldConfig()
    # Datum reconciliation (applies even when params is None — a program with no
    # guidance_params still lofts to the C++ default hold_altitude_m as AGL).
    cfg.nav_alt_is_msl = bool(nav_alt_is_msl)
    if launch_alt_m is not None and math.isfinite(launch_alt_m):
        cfg.launch_alt_m = float(launch_alt_m)
    if params is None:
        return cfg
    alt = getattr(params, "boost_alt_hold_altitude_m", None)
    if alt is not None and math.isfinite(alt) and alt >= 0.0:
        cfg.hold_altitude_m = float(alt)
    acc = getattr(params, "accel_cmd_max", None)
    if acc is not None and math.isfinite(acc) and acc > 0.0:
        cfg.accel_cmd_max_mps2 = float(acc)
    # Rule #99: wire the accel-path altitude-hold gains so tuning them actually
    # moves the trajectory under the default pid / three-loop autopilot.
    kaa = getattr(params, "k_alt_accel_mps2_per_m", None)
    if kaa is not None and math.isfinite(kaa) and kaa >= 0.0:
        cfg.k_alt_accel_mps2_per_m = float(kaa)
    kva = getattr(params, "k_vz_accel_mps2_per_mps", None)
    if kva is not None and math.isfinite(kva) and kva >= 0.0:
        cfg.k_vz_accel_mps2_per_mps = float(kva)
    mel = getattr(params, "max_elevation_deg", None)
    if mel is not None and math.isfinite(mel) and 1.0 <= mel <= 90.0:
        cfg.max_elevation_deg = float(mel)
    # J-BOOST-ALT-HOLD-CASCADE-ROUTE (Rule #18): opt-in direct-fin routing.
    # None ⇒ C++ default (false = cascade path). Catalog authors set true only
    # for airframes tuned to the M130 _altitude_autopilot literal gains.
    dfo = getattr(params, "boost_alt_hold_direct_fin_output", None)
    if dfo is not None:
        cfg.direct_fin_output = bool(dfo)
    # J-M130-DIRECT-FIN-TUNING — PID gains for the quat-cmd path. Wire
    # kp/ki/kd/cmd_limit so lighter/wingless airframes can be retuned without
    # touching C++ defaults (Rule #20 bit-exact when None).
    kp = getattr(params, "boost_alt_hold_kp", None)
    if kp is not None and math.isfinite(kp) and kp > 0.0:
        cfg.kp_per_qbar_kgf = float(kp)
    ki = getattr(params, "boost_alt_hold_ki", None)
    if ki is not None and math.isfinite(ki) and ki >= 0.0:
        cfg.ki = float(ki)
    kd = getattr(params, "boost_alt_hold_kd", None)
    if kd is not None and math.isfinite(kd) and kd >= 0.0:
        cfg.kd = float(kd)
    clim = getattr(params, "boost_alt_hold_cmd_limit_rad", None)
    if clim is not None and math.isfinite(clim) and clim > 0.0:
        cfg.cmd_limit_rad = float(clim)
    # J-QABTHAH1-BOOST-RATE-LOOP (Rule #105) — inner pitch-rate damping gain
    # (constant form). Provides the artificial pitch damping M130 gets from its
    # 4x inertia + wings; low-Iyy wingless airframes need it to kill the boost
    # desaturation ring. M130's exact q̄-scaled APC form was tested and rejected
    # as inferior here (see BoostAltHoldConfig). None ⇒ C++ default 0 (Rule #20).
    krd = getattr(params, "boost_alt_hold_k_rate_damp", None)
    if krd is not None and math.isfinite(krd) and krd >= 0.0:
        cfg.k_rate_damp_rad_per_radps = float(krd)
    return cfg


def _make_pn_biased_config(params: Any = None):
    """Build a ``PnBiasedConfig`` (J-M130-FIX3) from the optional GuidanceParams.

    ``impact_angle_deg`` is the desired terminal flight-path angle (negative =
    diving onto the target); ``tau_bias_s`` is the Bref bias-decay time constant
    (larger = a gentler, longer loft). ``pn_gain`` reuses the shared PN navigation
    ratio N. Unset fields keep the C++ defaults (bit-exact, Rule #20).
    """
    cfg = m13_py.gnc.PnBiasedConfig()
    if params is None:
        return cfg
    n = getattr(params, "pn_gain", None)
    if n is not None and math.isfinite(n) and n >= 1.0:
        cfg.N = float(n)
    ia = getattr(params, "impact_angle_deg", None)
    if ia is not None and math.isfinite(ia) and -89.0 <= ia <= 89.0:
        cfg.impact_angle_deg = float(ia)
    tau = getattr(params, "tau_bias_s", None)
    if tau is not None and math.isfinite(tau) and tau > 0.0:
        cfg.tau_bias_s = float(tau)
    acc = getattr(params, "accel_cmd_max", None)
    if acc is not None and math.isfinite(acc) and acc > 0.0:
        cfg.accel_cmd_max_mps2 = float(acc)
    # J-GUIDANCE-ATT-GAINS (2026-07-10) — attitude-twin knobs (Rule #36
    # provenance + Rule #99 tunability). Each None ⇒ C++ default (Rule #20).
    at = getattr(params, "pn_biased_alpha_trim_deg", None)
    if at is not None and math.isfinite(at):
        cfg.alpha_trim_deg = float(at)
    ka = getattr(params, "pn_biased_k_att_rad_per_mps2", None)
    if ka is not None and math.isfinite(ka) and ka >= 0.0:
        cfg.k_att_rad_per_mps2 = float(ka)
    ab = getattr(params, "pn_biased_att_bias_limit_rad", None)
    if ab is not None and math.isfinite(ab) and ab >= 0.0:
        cfg.att_bias_limit_rad = float(ab)
    return cfg


def build_guidance_backend(
    name: str,
    *,
    params: Any = None,
    launch_flight_path_angle_deg: Optional[float] = None,
    boost_burn_time_s: Optional[float] = None,
    boost_thrust_accel_mps2: Optional[float] = None,
    launch_altitude_m: Optional[float] = None,
    nav_alt_is_msl: bool = False,
):
    """Return a ``shared_ptr<GuidanceLaw>`` for the given id.

    Supported ids:
        "passthrough"            → PassthroughGuidance (no-op standby)
        "ballistic"              → BallisticGuidance (velocity-aligned)
        "pitch-program"          → PitchProgramGuidance (target pitch)
        "waypoint-3d"            → Waypoint3DGuidance
        "pn"                     → ProportionalNavigationGuidance
        "apn"                    → AugmentedPnGuidance
        "optimal-pn"             → OptimalPnGuidance
        "pure-pursuit"           → PurePursuitGuidance (pure-pursuit mode)
        "lead-collision"         → PurePursuitGuidance (lead-collision mode)
        "clos"                   → ClosGuidance
        "igc"                    → IgcGuidance
        "bang-bang"              → BangBangGuidance
        "sliding-mode-guidance"  → SlidingModeGuidance
        "impact-angle"           → ImpactAngleGuidance

    ``params`` (J-R7.1.2): optional :class:`schemas.GuidanceParams`.
    PN/APN consume ``pn_gain`` + ``accel_cmd_max``; Optimal-PN consumes
    ``optimal_pn_n_prime`` + ``accel_cmd_max``. Other backends ignore
    the payload (the wizard never sends params for them).
    """
    # J-R7.13.2: lookup-table dispatch replaces if-else cascade (Rule #24).
    _GUIDANCE_TABLE: dict[str, Any] = {
        "passthrough": lambda: m13_py.gnc.PassthroughGuidance(),
        "ballistic": lambda: m13_py.gnc.BallisticGuidance(min_airspeed=5.0),
        "pitch-program": lambda: m13_py.gnc.PitchProgramGuidance(
            _make_pitch_program_config(
                params,
                launch_flight_path_angle_deg=launch_flight_path_angle_deg,
                burn_time_s=boost_burn_time_s,
                boost_thrust_accel_mps2=boost_thrust_accel_mps2)),
        "waypoint-3d": lambda: m13_py.gnc.Waypoint3DGuidance(
            m13_py.gnc.Waypoint3DConfig()),
        # J-AIR.2.1 / 3.1 (G3/G4) — dedicated air-launch glide + cruise laws.
        "glide": lambda: m13_py.gnc.GlideGuidance(_make_glide_config(params)),
        "cruise": lambda: m13_py.gnc.CruiseGuidance(_make_cruise_config(params)),
        # J-M130-FIX2 — boost-phase climb / altitude-hold (M130 _altitude_autopilot).
        "boost-alt-hold": lambda: m13_py.gnc.BoostAltHoldGuidance(
            _make_boost_alt_hold_config(
                params,
                launch_alt_m=launch_altitude_m,
                nav_alt_is_msl=nav_alt_is_msl)),
        "pn": lambda: m13_py.gnc.ProportionalNavigationGuidance(
            _make_pn_config(params)),
        "apn": lambda: m13_py.gnc.AugmentedPnGuidance(
            _make_pn_config(params)),
        # J-M130-FIX3 — biased PN + impact-angle from segment authority entry.
        "pn-biased": lambda: m13_py.gnc.PnBiasedGuidance(
            _make_pn_biased_config(params)),
        "optimal-pn": lambda: m13_py.gnc.OptimalPnGuidance(
            _make_optimal_pn_config(params)),
        "pure-pursuit": lambda: m13_py.gnc.PurePursuitGuidance(
            _make_pure_pursuit_config(params)),
        # Rule #16 — lead-collision is a DISTINCT law (predicts the intercept
        # point) from pure-pursuit (chases the current position). Pre-fix both
        # built the default config (lead_collision=false) ⇒ identical flight; now
        # the lead mode is enabled so the selectable option delivers its behaviour.
        "lead-collision": lambda: m13_py.gnc.PurePursuitGuidance(
            _make_lead_collision_config(params)),
        "clos": lambda: m13_py.gnc.ClosGuidance(_make_clos_config(params)),
        "igc": lambda: m13_py.gnc.IgcGuidance(_make_igc_config(params)),
        "bang-bang": lambda: m13_py.gnc.BangBangGuidance(
            _make_bang_bang_config(params)),
        "sliding-mode-guidance": lambda: m13_py.gnc.SlidingModeGuidance(
            _make_sliding_mode_guidance_config(params)),
        "impact-angle": lambda: m13_py.gnc.ImpactAngleGuidance(
            _make_impact_angle_config(params)),
    }
    # Drift guard (Rule #16 + F-BE-6, mirrors _NAV_TABLE): the runnable
    # table and the advertised SSOT must never diverge, else the picker
    # would grey out something that runs (or advertise something that
    # 422s). Cheap, factory-construction only.
    assert frozenset(_GUIDANCE_TABLE) == RUNNABLE_GUIDANCE_BACKENDS, (
        "RUNNABLE_GUIDANCE_BACKENDS drifted from _GUIDANCE_TABLE"
    )
    g = (name or "passthrough").lower()
    factory = _GUIDANCE_TABLE.get(g)
    if factory is None:
        raise ValueError(
            f"Unknown guidance backend '{name}'. "
            f"Supported: {', '.join(_GUIDANCE_TABLE)}")
    return factory()


# Some Stage-3 guidance ids are PLANNING solvers, not runtime guidance laws.
# Map them to their runtime equivalent EXPLICITLY (Rule #24 — documented, never
# a silent collapse): "lambert" is the Stage-2.6 ballistic-coast SOLVER; at
# runtime an unpowered ballistic coast applies NO active steering → passthrough.
#
# Cross-language SSOT (F20 landmine, closed J-R7.LAMBERT-LANDMINE): the C++
# registry registers the SAME runtime class for "lambert" — PassthroughGuidance,
# NOT Waypoint3DGuidance — so a future Rule #24 `guidance_registry().create(
# "lambert")` dispatch returns passthrough, matching this remap instead of
# diverging silently. Keep the two in agreement: see the "lambert"
# JIHAD_REGISTER_GUIDANCE in core_cpp/src/gnc/algorithm_registrations.cpp +
# its lock test test_algorithm_registry.cpp::LambertGuidanceAliasesPassthrough.
_GUIDANCE_PLANNING_TO_RUNTIME: dict[str, str] = {
    "lambert": "passthrough",
}


# J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §4.3) —
# ``build_phase_driven_guidance`` is REMOVED. The legacy fixed 3-bucket
# boost/coast/terminal schedule (``PhaseDrivenGuidance``) is no longer built
# from any modern run request; ``build_guidance_program`` below is the ONLY
# sequencing path. The RunRequest field ``guidance_per_phase`` is a rejected
# tombstone (schemas.py) so no caller can reach a per-phase build here.


# SSOT-mirror of core_cpp guidance.hpp::kMaxGuidanceSegments — the fixed cap on
# the segment count of a user-authored guidance program. Pinned equal to the C++
# / embedded constant by a static_assert in flight_bindings.cpp; the RunRequest
# `guidance_program` validator reads it (schemas.py).
MAX_GUIDANCE_SEGMENTS: int = 16

# Guard-name (snake_case wire, Rule #14) → C++ GuidanceGuard enum value. The SSOT
# enum is core_cpp guidance.hpp::GuidanceGuard (mirrored to Python by the pybind
# enum m13_py.gnc.GuidanceGuard). Keep this map in lock-step with that enum + the
# RunRequest `guidance_program[].guard` Literal in schemas.py (Rule #24 closed
# enum — adding a guard touches all three).
_GUIDANCE_GUARD_BY_NAME: dict[str, Any] = {
    "immediate":            m13_py.gnc.GuidanceGuard.Immediate,
    "time_since_start":     m13_py.gnc.GuidanceGuard.TimeSinceStart,
    "time_since_ignition":  m13_py.gnc.GuidanceGuard.TimeSinceIgnition,
    "altitude_above":       m13_py.gnc.GuidanceGuard.AltitudeAbove,
    "altitude_below":       m13_py.gnc.GuidanceGuard.AltitudeBelow,
    "velocity_above":       m13_py.gnc.GuidanceGuard.VelocityAbove,
    "velocity_below":       m13_py.gnc.GuidanceGuard.VelocityBelow,
    "burnout":              m13_py.gnc.GuidanceGuard.Burnout,
    "flight_phase_reached": m13_py.gnc.GuidanceGuard.FlightPhaseReached,
    "range_to_go_below":    m13_py.gnc.GuidanceGuard.RangeToGoBelow,
    "manual":               m13_py.gnc.GuidanceGuard.Manual,
    # until range-to-target is plumbed into the guidance compute site.
}

# Guards that take no threshold (guard_value is meaningless → stored NaN).
_GUIDANCE_GUARD_NO_VALUE: frozenset[str] = frozenset({
    "immediate", "manual", "burnout",
})

_GUIDANCE_REFERENCE_EPOCH_BY_NAME: dict[str, Any] = {
    "law_default": m13_py.gnc.GuidanceReferenceEpoch.LawDefault,
    "mission_start": m13_py.gnc.GuidanceReferenceEpoch.MissionStart,
    "launch": m13_py.gnc.GuidanceReferenceEpoch.Launch,
    "segment_entry": m13_py.gnc.GuidanceReferenceEpoch.SegmentEntry,
}
_GUIDANCE_PREACTIVATION_BY_NAME: dict[str, Any] = {
    "law_default": m13_py.gnc.GuidancePreactivationPolicy.LawDefault,
    "none": m13_py.gnc.GuidancePreactivationPolicy.None_,
    "initialize_only": m13_py.gnc.GuidancePreactivationPolicy.InitializeOnly,
    "full_state_evolution": (
        m13_py.gnc.GuidancePreactivationPolicy.FullStateEvolution),
}
_GUIDANCE_RESET_POLICY_BY_NAME: dict[str, Any] = {
    "law_default": m13_py.gnc.GuidanceResetPolicy.LawDefault,
    "mission_start": m13_py.gnc.GuidanceResetPolicy.MissionStart,
    "segment_entry": m13_py.gnc.GuidanceResetPolicy.SegmentEntry,
}
_GUIDANCE_HANDOFF_BY_NAME: dict[str, Any] = {
    "immediate": m13_py.gnc.GuidanceHandoffKind.Immediate,
    "crossfade": m13_py.gnc.GuidanceHandoffKind.Crossfade,
}

# J-SEEKER-ACTIVATION — seeker uncage guard name → gnc::GuidanceGuard ordinal.
# Reuses the guidance map (including range_to_go_below). Used by the run
# pipeline to fill SeekerLosConfig.activation_guard (int ordinal).
_SEEKER_ACTIVATION_GUARD_BY_NAME: dict[str, Any] = {
    **_GUIDANCE_GUARD_BY_NAME,
}


def seeker_activation_guard_ordinal(name: Any) -> int:
    """A seeker activation-guard name (snake_case wire) → gnc::GuidanceGuard
    ordinal (int) for SeekerLosConfig.activation_guard. Unknown / None → 0
    (Immediate / LOBL). The schema (_SEEKER_ACTIVATION_GUARD_LITERAL) is the
    fail-loud validator; this never raises so a valid run still builds."""
    g = _SEEKER_ACTIVATION_GUARD_BY_NAME.get(
        str(name or "immediate").lower(), m13_py.gnc.GuidanceGuard.Immediate)
    return int(g)


def build_guidance_program(
    program: list,
    *,
    params: Any = None,
    launch_flight_path_angle_deg: Optional[float] = None,
    boost_burn_time_s: Optional[float] = None,
    boost_thrust_accel_mps2: Optional[float] = None,
    launch_altitude_m: Optional[float] = None,
    nav_alt_is_msl: bool = False,
    enforce_phase_applicability: bool = False,
):
    """Build a ``GuidanceProgramGuidance`` from the operator's authored flight
    program — an ordered list of segments carrying the law, exit guard, state
    lifecycle and handoff contract, each
    running until its exit GUARD fires on the live telemetry (then the sequencer
    advances). Generalizes the fixed 3-bucket :func:`build_phase_driven_guidance`
    (boost/coast/terminal) into operator-defined transition conditions. The
    ``ClosedLoopRunner`` already passes ``sim.flight_phase()`` + the nav state
    into ``guidance_->compute(...)`` each tick, which is all the sequencer needs.
    @req SR-MIS-012

    Each ``program`` entry is a dict (or attr-object) with:
        law_id      — a RUNNABLE_GUIDANCE_BACKENDS id (planning ids remapped via
                      _GUIDANCE_PLANNING_TO_RUNTIME, Rule #24).
        guard       — a snake_case GuidanceGuard name (_GUIDANCE_GUARD_BY_NAME).
        guard_value — threshold (s / m / m·s⁻¹ / phase-id); ignored for the
                      no-threshold guards; ``None``/NaN where not applicable.

    Fails loud (ValueError → 422, Rule #13) on an unknown law/guard or a program
    longer than MAX_GUIDANCE_SEGMENTS.
    An empty program degrades to the legacy passthrough default.

    ``launch_flight_path_angle_deg`` + ``boost_burn_time_s`` forward to each
    segment law so a boost-phase pitch program continues from the launch angle
    (Rule #41) over the rocket's burn time (Rule #37).

    ``enforce_phase_applicability`` (J-APE Phase 4 — defense-in-depth) — when
    True, refuses to build a program whose law runs outside its declared
    applicable phase (``LAW_APPLICABLE_PHASES``), raising ``ValueError`` →
    422 (Rule #13). This is the LAST line of defense for callers that bypass
    the server's primary ``collect_misapplied_guidance_warnings`` →
    ``maybe_raise_on_strict`` path (sandbox-warn / strict-422, collected before
    the chain is built). It reuses that EXACT collector (Rule #23 — single
    SSOT, never diverges); segments with ``force_phase_override`` downgrade to
    ``severity='warn'`` and therefore pass (the operator escape hatch). Default
    False preserves the legacy build-anything behaviour for sandbox callers.
    """
    def _field(entry: Any, key: str) -> Any:
        return entry.get(key) if isinstance(entry, dict) \
            else getattr(entry, key, None)

    if not program:
        return build_guidance_backend("passthrough")

    # Defense in depth for callers that bypass both Pydantic wire models.
    # The C++ evaluator treats immediate/manual as non-firing final sentinels;
    # either one in a non-final row can never advance autonomously.
    from .guidance_reference_contracts import validate_program_guard_structure

    validate_program_guard_structure(program)

    # J-APE Phase 4 (2026-06-23) — defense-in-depth runtime fail-loud guard.
    # The PRIMARY enforcement is the server's `collect_misapplied_guidance_
    # warnings` → `maybe_raise_on_strict` path (sandbox-warn / strict-422),
    # collected BEFORE the chain is built. This guard is the LAST line of
    # defense for callers that bypass that path: it reuses the EXACT same
    # collector (Rule #23 — single SSOT) so the two can never diverge, and
    # `force_phase_override` segments (severity='warn') pass through.
    if enforce_phase_applicability:
        from ._warnings import collect_misapplied_guidance_warnings
        misapplied = [
            w for w in collect_misapplied_guidance_warnings(
                guidance_program=program)
            if w.severity == "error"
        ]
        if misapplied:
            detail = "; ".join(
                f"segment {w.details['segment_index']} law "
                f"{w.details['law_id']!r} starts in "
                f"{w.details['resolved_phase']!r} but is designed for "
                f"{w.details['applicable_phases']}"
                for w in misapplied
            )
            raise ValueError(
                "guidance_program violates J-APE phase applicability "
                f"({detail}). Move the segment, pick an applicable law, or set "
                "force_phase_override on the segment. (Strict runtime guard — "
                "the server normally rejects this with HTTP 422 first.)")

    g = m13_py.gnc.GuidanceProgramGuidance()
    for idx, entry in enumerate(program):
        law_id = _field(entry, "law_id")
        guard_name = str(_field(entry, "guard") or "immediate").lower()
        guard_value = _field(entry, "guard_value")
        reference_epoch_name = str(
            _field(entry, "reference_epoch") or "law_default").lower()
        preactivation_name = str(
            _field(entry, "preactivation_policy") or "law_default").lower()
        reset_policy_name = str(
            _field(entry, "reset_policy") or "law_default").lower()
        handoff_name = str(
            _field(entry, "handoff_type") or "immediate").lower()

        guard = _GUIDANCE_GUARD_BY_NAME.get(guard_name)
        if guard is None:
            raise ValueError(
                f"guidance_program[{idx}]: unknown guard '{guard_name}'. "
                f"Supported: {', '.join(sorted(_GUIDANCE_GUARD_BY_NAME))}.")
        if not law_id:
            raise ValueError(f"guidance_program[{idx}]: missing law_id.")
        reference_epoch = _GUIDANCE_REFERENCE_EPOCH_BY_NAME.get(
            reference_epoch_name)
        preactivation = _GUIDANCE_PREACTIVATION_BY_NAME.get(preactivation_name)
        reset_policy = _GUIDANCE_RESET_POLICY_BY_NAME.get(reset_policy_name)
        handoff_kind = _GUIDANCE_HANDOFF_BY_NAME.get(handoff_name)
        for field_name, field_value, supported in (
            ("reference_epoch", reference_epoch,
             _GUIDANCE_REFERENCE_EPOCH_BY_NAME),
            ("preactivation_policy", preactivation,
             _GUIDANCE_PREACTIVATION_BY_NAME),
            ("reset_policy", reset_policy, _GUIDANCE_RESET_POLICY_BY_NAME),
            ("handoff_type", handoff_kind, _GUIDANCE_HANDOFF_BY_NAME),
        ):
            if field_value is None:
                raise ValueError(
                    f"guidance_program[{idx}]: unknown {field_name}; "
                    f"supported: {', '.join(sorted(supported))}.")
        # J-GNC-FP (plan §5.3) — backstop for non-Pydantic callers: a
        # flight-phase guard must target an OFFICIAL natural phase (0–14
        # from the generated FlightPhase mirror). SafeMode (255) is a
        # degraded runtime sentinel, not a program transition target.
        if guard_name == "flight_phase_reached":
            from .enums.flight_phase_generated import FlightPhase as _FP
            _allowed = {int(p) for p in _FP if p is not _FP.SafeMode}
            _v = guard_value
            if (_v is None or not math.isfinite(float(_v))
                    or float(_v) != int(float(_v))
                    or int(float(_v)) not in _allowed):
                _names = ", ".join(
                    f"{_FP(p).name} ({p})" for p in sorted(_allowed))
                raise ValueError(
                    f"guidance_program[{idx}]: guard 'flight_phase_reached' "
                    f"requires an official flight-phase id (0–14); got "
                    f"{_v!r}. SafeMode (255) is never a transition guard. "
                    f"Valid phases: {_names}.")

        runtime_id = _GUIDANCE_PLANNING_TO_RUNTIME.get(
            str(law_id).lower(), law_id)
        law = build_guidance_backend(
            runtime_id, params=params,
            launch_flight_path_angle_deg=launch_flight_path_angle_deg,
            boost_burn_time_s=boost_burn_time_s,
            boost_thrust_accel_mps2=boost_thrust_accel_mps2,
            launch_altitude_m=launch_altitude_m,
            nav_alt_is_msl=nav_alt_is_msl)
        value = (float("nan")
                 if guard_name in _GUIDANCE_GUARD_NO_VALUE or guard_value is None
                 else float(guard_value))
        guard_dwell_s = float(_field(entry, "guard_dwell_s") or 0.0)
        handoff_duration_s = float(
            _field(entry, "handoff_duration_s") or 0.0)
        handoff_slew_rate_mps3 = float(
            _field(entry, "handoff_slew_rate_mps3") or 0.0)
        if not g.add_segment_with_contract(
                guard, value, reference_epoch, preactivation, reset_policy,
                guard_dwell_s, handoff_kind, handoff_duration_s,
                handoff_slew_rate_mps3, law):
            raise ValueError(
                f"guidance_program[{idx}] rejected: capacity exceeded, "
                "non-finite/out-of-range guard or handoff value, or the "
                "authored lifecycle conflicts with the law's execution "
                "contract.")
    return g


_MANEUVER_KIND_BY_NAME = {
    "constant": m13_py.gnc.TargetManeuverKind.Constant,
    "weave": m13_py.gnc.TargetManeuverKind.Weave,
    "vertical_s": m13_py.gnc.TargetManeuverKind.VerticalS,
}


def build_target_state(target_pose: Any) -> Any:
    """Map a ``schemas.TargetPose``-like object → ``m13_py.gnc.TargetState``.

    The wizard authors the engagement target as a ``TargetPose`` (NED launch
    frame: ``position_ned`` / ``velocity_ned`` / ``moving``). The closed-loop
    runner's guidance backends consume a C++ ``TargetState``
    (``pos_ned_launch`` / ``vel_ned`` / ``moving``). This factory is the single
    seam that bridges the two — it mirrors
    ``tools/build_closed_loop_goldens.py::_build_target`` (Rule #23) so the
    live HTTP run path and the golden generator build the target identically.

    ``has_pos_ned_launch`` is set ``True`` because every target-seeking
    guidance law (PN/APN/optimal-PN/...) re-checks it and Standby's when it is
    false (see ``TARGET_SEEKING_GUIDANCE_BACKENDS``).

    MAJOR-D (Zarchan Ch.3): the target acceleration — the constant target
    maneuver that is the centrepiece disturbance of the homing-loop analysis —
    is mapped onto ``TargetState.accel_ned``. ``target_state_at`` then
    propagates the target with constant-acceleration kinematics and APN consumes
    ``accel_ned`` for its feed-forward term. ``moving`` is forced True when the
    velocity OR acceleration is non-zero so a maneuver is never silently treated
    as static (``target_state_at`` returns the launch state unchanged when
    ``moving == False`` — a Rule #16 runtime-reach trap).

    ``target_pose`` is duck-typed (``.position_ned`` / ``.velocity_ned`` /
    ``.acceleration_ned`` / ``.moving``) to avoid importing the Pydantic schema
    here and keep the factory module dependency-light. ``acceleration_ned``
    defaults to zero for older callers that predate MAJOR-D.

    @req SR-CTL-TB-001 SR-GUI-WIRE-001 Rule #16 Rule #23
    """
    t = m13_py.gnc.TargetState()
    t.pos_ned_launch = np.asarray(target_pose.position_ned, dtype=float)
    t.has_pos_ned_launch = True
    vel = np.asarray(target_pose.velocity_ned, dtype=float)
    accel = np.asarray(
        getattr(target_pose, "acceleration_ned", None)
        if getattr(target_pose, "acceleration_ned", None) is not None
        else [0.0, 0.0, 0.0],
        dtype=float,
    )
    t.vel_ned = vel
    t.accel_ned = accel
    # Ch.6 "Practical Evasive Maneuvers" — the maneuver kind shapes accel_ned
    # over time inside ``target_state_at`` (Constant = Ch.5 step / legacy;
    # Weave = barrel-roll sinusoid; VerticalS = square wave). ``accel_ned`` is
    # the amplitude; ``maneuver_freq_rad_s`` is ω for the periodic kinds. Older
    # callers (golden generator, pre-Ch.6 fixtures) lack these attrs ⇒ Constant.
    kind = str(getattr(target_pose, "maneuver_kind", None) or "constant")
    t.maneuver_kind = _MANEUVER_KIND_BY_NAME.get(
        kind, m13_py.gnc.TargetManeuverKind.Constant
    )
    freq = getattr(target_pose, "maneuver_freq_rad_s", None)
    t.maneuver_freq_rad_s = float(freq) if freq is not None else 0.0
    # Force ``moving`` when there is any motion: ``target_state_at`` only
    # propagates (pos += v·t + ½·a·t²) when moving == True, so a maneuvering
    # target tagged moving=False would be silently frozen (Rule #16 / Rule #13).
    any_motion = bool(np.any(vel != 0.0) or np.any(accel != 0.0))
    t.moving = bool(target_pose.moving) or any_motion
    return t


# ---------------------------------------------------------------------------
# Control (autopilot)
# ---------------------------------------------------------------------------
def _apply_pid_gains(cfg: Any, params: Any) -> None:
    """Apply the wizard's PID rate-loop tuning onto ``PIDCascadeParams``.

    Two-stage precedence (J-UI-REACH-PH1.2 — per-axis closure):

    1. ``pid_kp/ki/kd`` (canonical wizard triple) — broadcast to all 3
       axes. None ⇒ skip (leave C++ default).
    2. ``{kp,ki,kd}_{pitch,yaw,roll}`` (per-axis overrides) — applied
       AFTER the broadcast, so a per-axis value WINS over the triple
       on its axis. None ⇒ skip (keeps whatever stage 1 set, or C++
       default if stage 1 also skipped).

    Three operator workflows are supported bit-exact:
      * **All None** — pre-fix legacy bit-exact (C++ defaults everywhere).
      * **Triple only** — pre-J-UI-REACH-PH1.2 behaviour (broadcast).
      * **Triple + per-axis** — new in PH1.2; per-axis surgically retunes
        one channel without touching the others (e.g. high-Kp pitch for
        a long-bodied missile where yaw can stay generic).

    Rule #20 backward compat: any wire that omits the per-axis fields
    behaves exactly like the pre-fix wire on a bit-exact level.
    """
    if params is None:
        return
    # ── Stage 1: canonical triple (broadcast) ─────────────────────────
    if (kp := getattr(params, "pid_kp", None)) is not None:
        kp = float(kp)
        cfg.Kp_rate_pitch = kp
        cfg.Kp_rate_yaw = kp
        cfg.Kp_rate_roll = kp
    if (ki := getattr(params, "pid_ki", None)) is not None:
        ki = float(ki)
        cfg.Ki_rate_pitch = ki
        cfg.Ki_rate_yaw = ki
        cfg.Ki_rate_roll = ki
    if (kd := getattr(params, "pid_kd", None)) is not None:
        kd = float(kd)
        cfg.Kd_rate_pitch = kd
        cfg.Kd_rate_yaw = kd
        cfg.Kd_rate_roll = kd

    # ── Stage 2: per-axis overrides (J-UI-REACH-PH1.2) ────────────────
    # Each per-axis field, when set, overrides whatever Stage 1 wrote
    # (or the C++ default if Stage 1 skipped that gain). Applying in
    # this order means the operator's per-axis pick is authoritative
    # — the broadcast triple is a convenience for the common case.
    for axis in ("pitch", "yaw", "roll"):
        for gain in ("kp", "ki", "kd"):
            field_name = f"{gain}_{axis}"
            value = getattr(params, field_name, None)
            if value is None:
                continue
            cfg_attr = f"{gain.capitalize()}_rate_{axis}"
            setattr(cfg, cfg_attr, float(value))

    # ── Stage 3: outer attitude-loop tuning (J-UI-REACH-PH2.1) ────────
    # The middle layer of the cascade (Accel → Attitude → Rate). Pre-
    # PH2.1 the wizard could only tune the inner rate loop; the
    # attitude loop ran C++ canonical defaults (K_att_*=4.0,
    # K_att_i_*=0.0, omega_cmd_max=5.0). Each per-axis attitude P + I,
    # plus the 3 anti-windup clamps + the leak + the omega saturation,
    # apply directly to ``PIDCascadeParams`` when the operator supplied
    # them. ``None`` ⇒ skip (legacy bit-exact, Rule #20).
    #
    # Per-axis attitude P + I gains
    for axis in ("pitch", "yaw", "roll"):
        for gain_prefix in ("k_att_", "k_att_i_"):
            field_name = f"{gain_prefix}{axis}"
            value = getattr(params, field_name, None)
            if value is None:
                continue
            # `k_att_pitch` → `K_att_pitch`; `k_att_i_pitch` → `K_att_i_pitch`
            # (keep the capitalised K + lowercase axis to match the C++ field).
            cfg_attr = field_name.replace("k_att", "K_att", 1)
            setattr(cfg, cfg_attr, float(value))

    # Anti-windup clamp Vector3 (per-axis): roll, pitch, yaw order matches
    # the C++ ``Vector3 att_integrator_clamp{1.0, 1.0, 1.0}`` element order.
    # **Defensive write** (Rule #20 bit-exact): only assign the Vector3
    # back when at least one per-axis value was supplied. Without this
    # guard, every PID run would write to the Eigen Vector3 field, and
    # the pybind binding bug (unaligned Vector3& ref ⇒ segfault) would
    # fire even on legacy payloads. The binding itself was fixed in
    # ``py_glue/bindings/jihad_py_module.cpp`` (J-UI-REACH-PH2.1 — switched
    # to ``Eigen::Ref<const Vector3>`` + explicit ``Vector3(v)`` copy,
    # mirroring ``LqrControllerParams::moment_max``), but the defensive
    # guard here preserves bit-exact pre-PH2.1 control flow regardless.
    clamp_set = any(
        getattr(params, f"att_integrator_clamp_{axis}", None) is not None
        for axis in ("roll", "pitch", "yaw")
    )
    if clamp_set:
        import numpy as _np
        # Start from the current C++ values so per-axis updates compose.
        existing = getattr(cfg, "att_integrator_clamp", None)
        clamp_array = _np.asarray(existing, dtype=float).copy() if existing is not None \
            else _np.array([1.0, 1.0, 1.0])
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"att_integrator_clamp_{axis}", None)
            if value is None:
                continue
            clamp_array[idx] = float(value)
        cfg.att_integrator_clamp = clamp_array

    # Attitude integrator leak rate (Hz)
    if (leak := getattr(params, "att_integrator_leak_hz", None)) is not None:
        cfg.att_integrator_leak_hz = float(leak)

    # Outer-loop body-rate command saturation (rad/s)
    if (omega := getattr(params, "omega_cmd_max", None)) is not None:
        cfg.omega_cmd_max = float(omega)

    # ── Stage 4: anti-windup back-calculation (expert, per-axis) ──────
    # Same Vector3 pattern as att_integrator_clamp but expert-tagged
    # (the operator UI does NOT surface these; researchers reach them
    # via the API). When None ⇒ keep C++ legacy (0.0 = conditional
    # rollback, the 268-parity-test baseline).
    kaw_set = any(
        getattr(params, f"kaw_att_back_calc_{axis}", None) is not None
        for axis in ("roll", "pitch", "yaw")
    )
    if kaw_set:
        import numpy as _np
        existing_kaw = getattr(cfg, "Kaw_att_back_calc", None)
        kaw_array = _np.asarray(existing_kaw, dtype=float).copy() if existing_kaw is not None \
            else _np.array([0.0, 0.0, 0.0])
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"kaw_att_back_calc_{axis}", None)
            if value is None:
                continue
            kaw_array[idx] = float(value)
        cfg.Kaw_att_back_calc = kaw_array

    # ── Stage 5: rate-loop filter + saturation + clamp (J-UI-REACH-PH2.2)
    # Inner-loop tuning on the gyro feedback path. Two LPF scalars
    # (legacy fixed-alpha and the dt-aware Zarchan cutoff — the cutoff
    # path overrides alpha when > 0, per ``control.cpp:195``); plus the
    # per-axis Vector3 moment saturation and integrator clamp. Same
    # defensive pattern as PH2.1: only assign the Vector3 fields when
    # at least one per-axis value is supplied (Rule #20 bit-exact).

    # LPF scalars (applied uniformly to all 3 body-rate axes via
    # Vector3 math in control.cpp — the "Agent #1 finding" about
    # missing yaw/roll LPF was wrong; the filter is Vector3 not
    # per-axis).
    if (a := getattr(params, "omega_lpf_alpha", None)) is not None:
        cfg.omega_lpf_alpha = float(a)
    if (fc := getattr(params, "omega_lpf_cutoff_hz", None)) is not None:
        cfg.omega_lpf_cutoff_hz = float(fc)

    # Per-axis moment saturation Vector3 (roll/pitch/yaw element order
    # matches the C++ ``Vector3 moment_max{0.5, 5.0, 5.0}``).
    moment_set = any(
        getattr(params, f"moment_max_{axis}", None) is not None
        for axis in ("roll", "pitch", "yaw")
    )
    if moment_set:
        import numpy as _np
        existing_mom = getattr(cfg, "moment_max", None)
        mom_array = _np.asarray(existing_mom, dtype=float).copy() if existing_mom is not None \
            else _np.array([0.5, 5.0, 5.0])
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"moment_max_{axis}", None)
            if value is None:
                continue
            mom_array[idx] = float(value)
        cfg.moment_max = mom_array

    # Per-axis rate-loop integrator clamp Vector3 (default {1, 5, 5}).
    iclamp_set = any(
        getattr(params, f"integrator_clamp_{axis}", None) is not None
        for axis in ("roll", "pitch", "yaw")
    )
    if iclamp_set:
        import numpy as _np
        existing_iclamp = getattr(cfg, "integrator_clamp", None)
        iclamp_array = _np.asarray(existing_iclamp, dtype=float).copy() if existing_iclamp is not None \
            else _np.array([1.0, 5.0, 5.0])
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"integrator_clamp_{axis}", None)
            if value is None:
                continue
            iclamp_array[idx] = float(value)
        cfg.integrator_clamp = iclamp_array

    # ── Stage 6: rate-loop anti-windup back-calc (expert, per-axis) ───
    # Mirror of Stage 4 (attitude-loop Kaw) but on the inner rate loop.
    # Pre-PH2.2 the C++ ``Kaw_back_calc`` field was a complete pybind
    # orphan — the binding did not exist (F46-style unreachable).
    # PH2.2 adds the binding (jihad_py_module.cpp) and surfaces the 3
    # axes via the expert Pydantic fields below. The C++ apply path
    # (control.cpp:244) has been live since Phase 9.8 but no caller
    # could reach it from Python.
    kaw_rate_set = any(
        getattr(params, f"kaw_back_calc_{axis}", None) is not None
        for axis in ("roll", "pitch", "yaw")
    )
    if kaw_rate_set:
        import numpy as _np
        existing_kaw_rate = getattr(cfg, "Kaw_back_calc", None)
        kaw_rate_array = _np.asarray(existing_kaw_rate, dtype=float).copy() if existing_kaw_rate is not None \
            else _np.array([0.0, 0.0, 0.0])
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"kaw_back_calc_{axis}", None)
            if value is None:
                continue
            kaw_rate_array[idx] = float(value)
        cfg.Kaw_back_calc = kaw_rate_array

    # ── Stage 7: alpha-hold authority (J-ALPHA-AUTH, 2026-07-03) ──────
    # The M130-gap closure (docs/M130_CRUISE_GAP_REPORT.md §2.1): let the
    # cascade HOLD a sustained angle of attack against the static-stability
    # weathercock (trim feedforward + q̄-scaled integral/moment authority).
    # Only the FOUR operator-facing policy knobs are wired here. The FOUR
    # aero/geometry inputs (cm_alpha_per_rad, cn_beta_per_rad, ref_area_m2,
    # ref_length_m) are NOT operator-authored — they are catalog-DERIVED by
    # ``_make_pid`` (Rule #37). None ⇒ skip ⇒ C++ default 0.0 ⇒ feature off
    # (Rule #20 bit-exact).
    if (v := getattr(params, "alpha_trim_ff_gain", None)) is not None:
        cfg.alpha_trim_ff_gain = float(v)
    if (v := getattr(params, "alpha_ff_limit_rad", None)) is not None:
        cfg.alpha_ff_limit_rad = float(v)
    if (v := getattr(params, "integral_authority_qbar_coeff", None)) is not None:
        cfg.integral_authority_qbar_coeff = float(v)
    if (v := getattr(params, "moment_max_qbar_coeff", None)) is not None:
        cfg.moment_max_qbar_coeff = float(v)

    # ── Stage 8: control-layer altitude-hold PID (J-CTRL-ALT-HOLD, 2026-07-10)
    # The q̄-scheduled altitude autopilot moved out of BoostAltHoldGuidance
    # and INTO the PID-cascade controller (Rule #102/#104). Guidance hands
    # the setpoint down (GuidanceCmd.alt_setpoint_m); this loop closes it on
    # fin authority. None ⇒ skip ⇒ C++ default (0/off gains) ⇒ feature off
    # (Rule #20 bit-exact). Only a catalog that sets alt_hold_kp_per_qbar > 0
    # AND a guidance law emitting a setpoint activates the loop.
    for _fld in (
        "alt_hold_kp_per_qbar",
        "alt_hold_ki",
        "alt_hold_kd",
        "alt_hold_err_norm_scale",
        "alt_hold_integral_clamp",
        "alt_hold_p_term_clamp_rad",
        "alt_hold_d_term_clamp_rad",
        "alt_hold_k_rate_damp",
        "alt_hold_rate_filter_beta",
        "alt_hold_cmd_limit_rad",
    ):
        if (v := getattr(params, _fld, None)) is not None:
            setattr(cfg, _fld, float(v))
    if (v := getattr(params, "alt_hold_direct_fin_output", None)) is not None:
        cfg.alt_hold_direct_fin_output = bool(v)


def _apply_lqr_weights(cfg: Any, params: Any) -> None:
    """Replace ``LqrControllerParams.Q`` / ``R`` with diagonals when
    the wizard supplies them. The C++ DARE solver re-runs on the new
    weights when ``LqrController`` is constructed.
    """
    if params is None:
        return
    if (q_diag := getattr(params, "lqr_q_diag", None)) is not None:
        cfg.Q = np.diag(np.asarray(q_diag, dtype=np.float64))
    if (r_diag := getattr(params, "lqr_r_diag", None)) is not None:
        cfg.R = np.diag(np.asarray(r_diag, dtype=np.float64))


def _apply_three_loop_gains(cfg: Any, params: Any) -> None:
    """Apply the wizard's three-loop tuning onto ``ThreeLoopAutopilotParams``.

    J-R7.CH7.14 — closes the Gap-1 / Layer-3 wiring. Each field is applied only
    when the operator supplied it; an omitted field keeps the C++ struct default
    (so an all-None ``params`` is bit-exact with the pre-fix generic autopilot —
    Rule #20). ``moment_max`` is the headline lever: its generic {0.5,5,5} N·m
    default pinned the commanded moment at ±5 N·m and crippled homing authority
    (the evidenced `max_x≡0`); raising it to the airframe's real control
    authority lets the autopilot actually steer.
    """
    if params is None:
        return
    if (k_a := getattr(params, "three_loop_k_a", None)) is not None:
        cfg.K_a = float(k_a)
    if (k_q := getattr(params, "three_loop_k_q", None)) is not None:
        cfg.K_q = float(k_q)
    if (k_d := getattr(params, "three_loop_k_d", None)) is not None:
        cfg.K_d = float(k_d)
    if (k_roll := getattr(params, "three_loop_k_roll", None)) is not None:
        cfg.K_roll = float(k_roll)
    # J-UI-REACH-PH2.3 — Outer accel-loop tuning (T_a, K_i_a,
    # accel_int_clamp) + expert default_dt cold-start fallback. Each
    # scalar maps 1:1 to ``ThreeLoopAutopilotParams``. None ⇒ skip ⇒
    # bit-exact pre-PH2.3 path (Rule #20). These are non-scheduled
    # fields (the per-cell 2-D scheduler only overrides K_a/K_q/K_d/
    # K_roll/moment_max), so they apply uniformly across the entire
    # envelope and live cleanly on ``ThreeLoopAutopilotParams``.
    if (t_a := getattr(params, "three_loop_t_a", None)) is not None:
        cfg.T_a = float(t_a)
    if (k_i_a := getattr(params, "three_loop_k_i_a", None)) is not None:
        cfg.K_i_a = float(k_i_a)
    if (a_clamp := getattr(params, "three_loop_accel_int_clamp", None)) is not None:
        cfg.accel_int_clamp = float(a_clamp)
    if (q_cmd_max := getattr(params, "three_loop_q_cmd_max", None)) is not None:
        cfg.q_cmd_max = float(q_cmd_max)
    if (aq := getattr(params, "three_loop_accel_authority_qbar_coeff", None)) is not None:
        cfg.accel_authority_qbar_coeff = float(aq)
    if (af := getattr(params, "three_loop_accel_authority_floor_mps2", None)) is not None:
        cfg.accel_authority_floor_mps2 = float(af)
    if (d_dt := getattr(params, "three_loop_default_dt", None)) is not None:
        cfg.default_dt = float(d_dt)

    if (mm := getattr(params, "three_loop_moment_max", None)) is not None:
        cfg.moment_max = np.asarray(mm, dtype=np.float64)


# J-AIR.2/3 realization — design-from-aero three-loop gain scaling for a
# lift-managing (glide/cruise) run. The generic gains (K_a=1, K_q=1, K_d=0.5,
# moment_max{0.5,5,5}) give a heavy air-launch airframe ~0.02 rad/s² pitch
# authority — too weak to TRIM at the angle of attack the glide/cruise command
# needs, so the commanded lift never materialises (the autopilot-realization
# gap). Scaling K_q / K_d / moment_max by the airframe pitch inertia (Iyy) gives
# adequate authority; K_a is lowered so the accel→rate demand stays achievable.
# k=16 verified robust + stable across the 6 air-launch airframes (dart L/D
# 0.91→1.85 near its aero limit, storm cruise 2.72→3.18) with no divergence.
_LIFT_GAIN_INERTIA_SCALE = 16.0


def _make_three_loop(params: Any, *, lift_inertia_kgm2: Optional[float] = None):
    cfg = m13_py.gnc.ThreeLoopAutopilotParams()
    # When the operator pinned explicit three-loop gains they always win
    # (Rule #20 — their authored value reaches the run unchanged).
    # PH2.3: include the new accel-loop tuning knobs in the "operator
    # touched the three-loop" check, so a payload that sets only the
    # accel-loop fields (e.g. `three_loop_k_i_a` to close SS error)
    # bypasses the lift-inertia scaling exactly like the existing
    # K_a/K_q/K_d/K_roll/moment_max overrides do.
    operator_tuned = params is not None and any(
        getattr(params, f, None) is not None
        for f in ("three_loop_k_a", "three_loop_k_q", "three_loop_k_d",
                  "three_loop_k_roll", "three_loop_moment_max",
                  "three_loop_t_a", "three_loop_k_i_a",
                  "three_loop_accel_int_clamp", "three_loop_default_dt"))
    _apply_three_loop_gains(cfg, params)
    if (lift_inertia_kgm2 is not None and lift_inertia_kgm2 > 0.0
            and not operator_tuned):
        k = _LIFT_GAIN_INERTIA_SCALE
        iyy = float(lift_inertia_kgm2)
        cfg.K_a = 0.5
        cfg.K_q = k * iyy
        cfg.K_d = 0.4 * k * iyy
        cfg.moment_max = np.asarray(
            [max(0.5, 2.0 * k * iyy), 40.0 * k * iyy, 40.0 * k * iyy],
            dtype=np.float64)
    return m13_py.gnc.ThreeLoopAutopilot(cfg)


def _accel_to_attitude(control_id: str, inner: Any) -> Any:
    """Wrap an attitude-regulator controller so it consumes PN/APN's
    ACCELERATION command via the shared accel→attitude conversion (the same
    quat_from_body_x outer loop PIDCascade uses — Rule #23). Without this the
    attitude-only controllers (LQR/SMC/H∞/MPC) receive no command they read and
    hold the current attitude → miss. @req Rule #16 Rule #18 Rule #23."""
    if control_id not in ACCEL_TO_ATTITUDE_WRAPPED_CONTROL_BACKENDS:
        raise RuntimeError(
            f"control backend {control_id!r} is not declared in the "
            "AccelToAttitude runtime-composition registry"
        )
    return m13_py.gnc.AccelToAttitudeAutopilot(inner)


def _raise_adaptive_error():
    # Quote the SAME reason text the Rule #84 pre-flight surfaces at
    # /validate, so an engineer who bypasses /validate and goes straight
    # to /api/runs sees the same diagnostic + the same MOCK_DEBT tag.
    raise ValueError(
        "Control backend 'adaptive': "
        + CONTROL_NON_RUNNABLE_REASON["adaptive"]
    )


def _make_pid(dt: float, params: Any, preset: Optional[str] = None,
              aero_override_derivatives: Optional[Dict[str, float]] = None):
    cfg = m13_py.gnc.PIDCascadeParams()
    _apply_pid_gains(cfg, params)
    _apply_alpha_auth_aero(cfg, params, preset,
                           aero_override_derivatives=aero_override_derivatives)
    return m13_py.gnc.PIDCascadeAutopilot(cfg)


def _apply_alpha_auth_aero(cfg: Any, params: Any, preset: Optional[str],
                           aero_override_derivatives: Optional[Dict[str, float]] = None) -> None:
    """Fill the catalog-DERIVED alpha-hold aero/geometry inputs (Rule #37).

    The four aerodynamic/geometric quantities the alpha-hold feedforward +
    q̄-scaled clamps need (``cm_alpha_per_rad``, ``cn_beta_per_rad``,
    ``ref_area_m2``, ``ref_length_m``) are NOT operator-authored — the
    server derives them from the same aero tables the sim flies
    (``controls_design.resolve_alpha_auth_aero``, J-ALPHA-AUTH). This keeps
    the operator surface to four POLICY knobs (gain/limit/coeffs) while the
    physics comes from the airframe (Rule #18 physics-architecture coupling).

    J-GAP18-MIXED-SOURCE — when ``aero_override_derivatives`` is provided
    (the run has a custom aero CSV override), those derivatives supersede
    the catalog. This guarantees the controller designs from the SAME aero
    the sim flies.

    Precedence: an EXPLICIT operator value on ``params`` (expert override,
    e.g. a researcher probing an off-nominal Cm_α) always wins; otherwise
    the aero_override_derivatives (if any) wins; otherwise the catalog
    derivation fills it. The derivation only runs when the operator actually
    enabled the feature (``alpha_trim_ff_gain`` /
    ``integral_authority_qbar_coeff`` / ``moment_max_qbar_coeff`` > 0) AND a
    preset is known — so a legacy PID run with the knobs off never touches
    the catalog (Rule #20 bit-exact, no extra I/O).
    """
    # Did the operator turn ANY authority knob on? (These were applied by
    # `_apply_pid_gains` Stage 7 already; read them back off the cfg.)
    feature_on = (
        cfg.alpha_trim_ff_gain > 0.0
        or cfg.integral_authority_qbar_coeff > 0.0
        or cfg.moment_max_qbar_coeff > 0.0
    )
    if not feature_on or not preset:
        return

    # Explicit operator/expert overrides win (Rule #20 — authored value
    # reaches the run unchanged). Track which of the 4 aero inputs the
    # operator pinned so the derivation only fills the gaps.
    aero_fields = (
        "cm_alpha_per_rad", "cn_beta_per_rad", "ref_area_m2", "ref_length_m")
    for f in aero_fields:
        v = getattr(params, f, None) if params is not None else None
        if v is not None:
            setattr(cfg, f, float(v))

    needs_derivation = any(
        (getattr(params, f, None) if params is not None else None) is None
        for f in aero_fields
    )
    if not needs_derivation:
        return

    # J-GAP18-MIXED-SOURCE — prefer override derivatives (from the actual
    # aero tables the sim flies) over catalog. This prevents the controller
    # from designing feedforward against aero data the sim doesn't use.
    derived = None
    if aero_override_derivatives:
        derived = aero_override_derivatives
    elif preset:
        try:
            from . import controls_design
            derived = controls_design.resolve_alpha_auth_aero(preset)
        except (ImportError, KeyError, ValueError, OSError):
            derived = None
    if not derived:
        return
    for f in aero_fields:
        # Only fill fields the operator did NOT pin.
        operator_pinned = (
            params is not None and getattr(params, f, None) is not None
        )
        if operator_pinned:
            continue
        val = derived.get(f)
        if val is not None:
            setattr(cfg, f, float(val))


def _make_lqr(dt: float, params: Any):
    cfg = m13_py.gnc.LqrControllerParams.make_default(dt)
    _apply_lqr_weights(cfg, params)
    return m13_py.gnc.LqrController(cfg)


def _apply_hinf_weights_on_params(cfg: Any, params: Any) -> Any:
    """J-HINF-MOMENT-MAX (2026-07-10) — overlay the operator's H∞ per-axis
    ``moment_max`` clamp onto a fresh ``HInfControllerParams`` struct.

    Returns the (possibly mutated) params so the H∞ factory can call it
    inline right before ``HInfController(cfg)``. When ``params`` is None or
    ``h_infinity_moment_max`` is absent the struct is returned unmodified
    (bit-exact legacy path, Rule #20). Kept a free function (not a method
    of a wire class) so it composes with BOTH the design-from-aero path
    (``controls_design.design_hinf``) and the LQG/LTR fallback via
    ``HInfControllerParams.make_lqg_default``.

    The ``moment_max`` binding is a ``def_property`` on a fixed-size
    ``Vector3`` (jihad_py_module.cpp:7613–7621), so a plain numpy
    assignment goes through the safe copy path (Rule #23 same pattern as
    the FinAllocator delta_min/max/trim/scale fix).
    """
    if params is None:
        return cfg
    mm = getattr(params, "h_infinity_moment_max", None)
    if mm is not None:
        cfg.moment_max = np.array([float(x) for x in mm], dtype=float)
    return cfg


def _apply_sdre_weights(cfg: Any, params: Any) -> None:
    """Overlay the wizard's SDRE cost weights + online-solve selector onto
    ``SdreControllerParams``. Each field applied only when supplied (an
    all-None ``params`` keeps the catalog-derived defaults, Rule #20).

    The roll channel is rolled-off by ``_make_sdre`` AFTER this overlay
    (Rule #104), so an operator ``sdre_q_attitude[0]`` / ``sdre_q_rate[0]``
    is intentionally re-zeroed when the airframe carries no roll authority —
    regulating an uncontrollable roll attitude makes the pointwise SD-DARE
    ill-posed.
    """
    if params is None:
        return
    if (q_att := getattr(params, "sdre_q_attitude", None)) is not None:
        cfg.Q_attitude = [float(x) for x in q_att]
    if (q_rate := getattr(params, "sdre_q_rate", None)) is not None:
        cfg.Q_rate = [float(x) for x in q_rate]
    if (r_ctrl := getattr(params, "sdre_r_control", None)) is not None:
        cfg.R_control = [float(x) for x in r_ctrl]
    if (online := getattr(params, "sdre_online_solve", None)) is not None:
        cfg.online_solve = bool(online)
    # J-SDRE-TERMINAL — per-phase weight schedule (Rule #47 operator tier).
    # The toggle + 3 terminal Vec3s reach the C++ controller only when the
    # payload supplies them; each absent field falls through to the C++
    # ``SdreControllerParams`` default (Rule #20 bit-exact when everything
    # is None). ``per_phase_weights=False`` keeps the steady-state weights.
    if (pp := getattr(params, "sdre_per_phase_weights", None)) is not None:
        cfg.per_phase_weights = bool(pp)
    if (q_att_t := getattr(params, "sdre_q_attitude_terminal", None)) is not None:
        cfg.Q_attitude_terminal = [float(x) for x in q_att_t]
    if (q_rate_t := getattr(params, "sdre_q_rate_terminal", None)) is not None:
        cfg.Q_rate_terminal = [float(x) for x in q_rate_t]
    if (r_ctrl_t := getattr(params, "sdre_r_control_terminal", None)) is not None:
        cfg.R_control_terminal = [float(x) for x in r_ctrl_t]


def _make_sdre(dt: float, params: Any, preset: "Optional[str]",
               inertia_override: Optional[Dict[str, float]] = None):
    """Build an ``SdreController`` with a catalog-derived airframe (Rule #37).

    SDRE (Çimen 2008) is a nonlinear attitude regulator. The aero moment
    derivatives + control effectiveness + inertia + geometry are sourced from
    the signed vehicle's own tables via ``controls_design.extract_airframe`` —
    never hand-typed (Rule #37). Pitch and yaw are regulated from their real
    static stiffness (Cm_α / Cn_β), control power (Cm_δ / Cn_δ) and damping
    (Cm_q / Cn_r, by cruciform symmetry). The ROLL channel is ROLLED OFF
    (its attitude + rate state weights are zeroed → zero roll command): a
    cruciform tactical airframe carries no static roll stiffness and the
    catalog exposes no direct roll-fin authority here, so regulating an
    uncontrollable roll attitude would make the pointwise SD-DARE ill-posed
    (the kinematic integrator's cost-to-go cannot meet the residual
    tolerance). This mirrors the Rule #104 roll-off discipline the PID
    cascade uses for the same class of body.

    Path selection: ``online_solve`` defaults True on the linux/accelerated
    server profile (the run endpoint rejects ``mcu + online_solve`` with 422,
    Rule #8, Phase 7). A missing / non-designable preset degrades to the
    mcu-safe ``make_default`` passthrough — an honest zero-airframe controller,
    NOT a fabricated model (Rule #13).

    @req SR-CTL-SDRE-002 SR-CTL-SDRE-003 Rule #37 Rule #104
    """
    cfg = m13_py.gnc.SdreControllerParams.make_default(dt)
    if not preset:
        # No airframe to derive from → honest zero-airframe passthrough.
        _apply_sdre_weights(cfg, params)
        cfg.Q_attitude = [0.0, cfg.Q_attitude[1], cfg.Q_attitude[2]]
        cfg.Q_rate = [0.0, cfg.Q_rate[1], cfg.Q_rate[2]]
        return m13_py.gnc.SdreController(cfg)
    from . import controls_design  # lazy import — avoids circular module load
    try:
        af = controls_design.extract_airframe(preset)
    except (KeyError, ValueError, FileNotFoundError, RuntimeError) as exc:
        _LOG.warning(
            "SDRE airframe extraction unavailable for preset %r (%s: %s); "
            "falling back to zero-airframe passthrough", preset,
            type(exc).__name__, exc)
        _apply_sdre_weights(cfg, params)
        cfg.Q_attitude = [0.0, cfg.Q_attitude[1], cfg.Q_attitude[2]]
        cfg.Q_rate = [0.0, cfg.Q_rate[1], cfg.Q_rate[2]]
        return m13_py.gnc.SdreController(cfg)
    # Pitch plane — real catalog derivatives.
    cfg.cm_alpha_per_rad = float(af.cm_alpha_per_rad)
    cfg.cm_delta_per_rad = float(af.cm_delta_per_rad)
    cfg.cm_q = float(af.cm_q_per_rad)
    # Yaw plane — cruciform symmetry (Cn_β ≈ Cm_α weathercock; Cn_r ≈ Cm_q).
    cfg.cn_beta_per_rad = float(af.cm_alpha_per_rad)
    cfg.cn_delta_per_rad = float(af.cn_delta_per_rad)
    cfg.cn_r = float(af.cm_q_per_rad)
    # Geometry + inertia (Izz ≈ Iyy for an axisymmetric body).
    cfg.ref_area_m2 = float(af.s_ref_m2)
    cfg.ref_length_m = float(af.d_ref_m)
    cfg.Ixx = float(af.ixx_kgm2)
    cfg.Iyy = float(af.iyy_kgm2)
    cfg.Izz = float(af.iyy_kgm2)
    # J-GAP18-MIXED-SOURCE — apply vehicle inertia overrides so the SDRE
    # designs from the SAME inertia the sim integrates. Without this the
    # controller uses catalog Iyy while the sim flies with vehicle Iyy.
    if inertia_override:
        if "Ixx" in inertia_override:
            cfg.Ixx = float(inertia_override["Ixx"])
        if "Iyy" in inertia_override:
            cfg.Iyy = float(inertia_override["Iyy"])
            cfg.Izz = float(inertia_override["Iyy"])  # cruciform symmetry
        if "ref_area_m2" in inertia_override:
            cfg.ref_area_m2 = float(inertia_override["ref_area_m2"])
        if "ref_length_m" in inertia_override:
            cfg.ref_length_m = float(inertia_override["ref_length_m"])
    # Online SD-DARE on the server profile (endpoint gates mcu, Phase 7).
    cfg.online_solve = True
    # Operator overrides (Q/R + path), then enforce roll-off (Rule #104).
    _apply_sdre_weights(cfg, params)
    cfg.Q_attitude = [0.0, cfg.Q_attitude[1], cfg.Q_attitude[2]]
    cfg.Q_rate = [0.0, cfg.Q_rate[1], cfg.Q_rate[2]]
    return m13_py.gnc.SdreController(cfg)


# ---------------------------------------------------------------------------
# J-GS.1.6 — install per-rocket gain schedule on the freshly-built controller.
#
# Closes the Rule #16 runtime-reach gap audit-flagged in 2026-06-02 P2 review:
# Page 3.4b's heatmap editor + the ``POST /gain-table/regenerate`` endpoint
# persisted ``gain_table.json`` sidecars next to each rocket, but
# ``build_autopilot_backend`` NEVER loaded them — so the operator's authored
# schedule could not change the run's gains. The C++ ``set_schedule(*)`` APIs
# (LqrController, ThreeLoopAutopilot, HInfController) all existed since J-GS.1.x
# but had NO PYTHON CALLER until this wire.
#
# The helper sits between the controller construction and the wrap (the
# attitude-regulator wrap via ``_accel_to_attitude`` would otherwise hide the
# inner controller from the scheduler installer). Three contract points:
#
#   1. ``preset`` may be None (the wizard's pre-vehicle exploration path) →
#      no-op, return the controller unchanged.
#   2. ``GainScheduleLoadError`` in legacy/Auto mode logs loud and recovers to
#      static. Explicit Schedule converts it to ValueError so the established
#      endpoint boundary returns a client-visible 422 (Rule #13).
#   3. ``set_schedule`` is bit-exact idempotent: installing twice is fine,
#      installing an empty scheduler disables (lqr_controller.hpp:186-205).
#
# The function name is verbose by design — when reading
# ``build_autopilot_backend`` the wire reads as "install gain schedule if
# available" rather than a cryptic ``_load_sched`` (Rule #25 self-doc).
#
# @req SR-CTL-LQR-GAIN-TABLE-001 SR-CTL-TLP-GAIN-TABLE-001 SR-CTL-HINF-GAIN-TABLE-001
# @req Rule #16 Rule #46
# ---------------------------------------------------------------------------
def _install_gain_schedule_if_available(
    controller: Any, preset: "Optional[str]", controller_kind: str,
    *, enabled: "Optional[bool]" = None,
    artifact_pin: "Optional[Tuple[str, str]]" = None,
    execution_dt_s: "Optional[float]" = None,
) -> Any:
    """Try to install the per-rocket gain schedule onto ``controller``.

    Returns the SAME controller object (the schedule is installed in place
    via C++ ``set_schedule``). Designed to chain inside the
    ``_CONTROL_TABLE`` lambdas: ``_install_gain_schedule_if_available(
        _make_lqr(dt, params), preset, "lqr")``.

    ``enabled`` is the operator's Static⟷Schedule mode (J-R-CTRL-1-WIRE-pid-
    cascade):

    * ``None`` (default) — catalog/runtime default. **J-GNC-GAIN-SCHEDULING-
      MASTER Session 1: the tri-state "Auto" mode is RETIRED.** None now means
      STATIC unless the catalog sidecar EXPLICITLY declares
      ``runtime_default: schedule``. The historical "install if a matching
      sidecar exists on disk" behaviour is removed (plan §10 + G1: "no
      auto-install based on file existence"); a schedule is opt-in only.
    * ``True``  — SCHEDULED mode: install the schedule; absence, corruption,
      or kind mismatch is a typed configuration failure (never static fallback).
    * ``False`` — STATIC mode: do NOT install even if a sidecar exists; the
      controller flies on its static baseline gains.

    ``artifact_pin`` (J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice A) is an
    optional ``(artifact_id, jpid_sha256)`` from
    :meth:`RunRequest.resolve_gain_schedule_pin`. When present, the install
    verifies the on-disk ``gain_table_artifact.json`` against the pin BEFORE
    loading the schedule; any mismatch (identity drift, torn write, out-of-
    transaction JSON edit, tampered binary) raises ``ValueError`` → HTTP 422
    (Rule #13 fail-loud + Rule #67 provenance). The pin also implies "the
    operator wants the schedule" — passing a pin with ``enabled=False`` is a
    contract error (the caller resolves this at the request layer). Absent
    pin ⇒ pre-Session-6 install wire (back-compat unchanged).

    Skip cases (return the controller unmodified, log info-only):

    * ``enabled is False``                  — operator chose STATIC mode
    * ``enabled is None`` and the sidecar does NOT declare
      ``runtime_default: schedule`` — the retired-Auto default is static
    * ``preset`` is None / empty           — no rocket selected, nothing to load
    * sidecar's ``controller_kind`` differs — already logged by the loader

    Loud legacy/Auto recovery (logs warning, returns controller unmodified):

    * Corrupt sidecar / partial grid       — the run proceeds with static gains;
                                              audit trail carries the failure.

    Explicit Schedule raises ``ValueError`` on every unavailable-table path;
    the run endpoint already translates factory ``ValueError`` to HTTP 422.
    Auto preserves the historical visible-recovery behaviour unchanged.
    """
    if enabled is False:
        # STATIC mode — the operator explicitly chose the baseline gains; do
        # not install a schedule even if a sidecar exists (Rule #16 honest:
        # the run wire reflects the operator's mode, not the file's presence).
        _LOG.info(
            "gain schedule install skipped for preset=%s controller=%s: "
            "operator selected STATIC mode (gain_schedule_enabled=False)",
            preset, controller_kind,
        )
        return controller
    if not preset or not isinstance(preset, str):
        if enabled is True:
            raise ValueError(
                "gain_schedule_enabled=true requires a catalog-backed preset "
                "with a matching gain table"
            )
        return controller
    # Lazy import — keeps the m13_py.server boot path light + avoids any
    # module-load ordering surprise (gain_schedule_loader pulls in m13_py
    # which the rest of the factory also relies on).
    from . import gain_schedule_loader as _gsl  # noqa: PLC0415

    # J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice A — artifact identity gate.
    # When the operator supplied an ``(artifact_id, jpid_sha256)`` pin on the
    # RunRequest, verify the on-disk manifest resolves to the same identity
    # BEFORE loading the schedule. The pin closes three failure modes that
    # the pre-Session-6 wire could not distinguish from a normal install:
    #
    #   * silent regenerate — the operator pinned schedule X at request time,
    #     but a concurrent regen wrote schedule Y before the run started.
    #   * out-of-transaction JSON edit — the manifest still names X but the
    #     bytes diverged (F0.7 pattern from Session 5).
    #   * torn write / bit-flip — the binary decoded fine but the SHA differs.
    #
    # ``verify_bundle_integrity`` re-hashes json + bin against the manifest,
    # so we only need to compare the pin against the manifest fields. All
    # three checks raise ``GainArtifactError`` which converts to ``ValueError``
    # at this seam, matching the endpoint's existing 422 translation
    # (Rule #13 fail-loud + Rule #67 provenance).
    if artifact_pin is not None:
        pin_artifact_id, pin_jpid_sha256 = artifact_pin
        rocket_dir = _gsl.rocket_directory(preset)
        if rocket_dir is None:
            raise ValueError(
                f"gain_schedule_artifact_id pinned for preset={preset!r} but "
                "no catalog directory resolves — the run cannot verify the "
                "schedule against a nonexistent rocket (plan §10.1)"
            )
        from . import gain_artifact as _ga  # noqa: PLC0415
        try:
            manifest = _ga.verify_bundle_integrity(rocket_dir)
        except _ga.GainArtifactError as exc:
            raise ValueError(
                f"gain schedule bundle integrity check failed for "
                f"preset={preset!r}: {exc}"
            ) from exc
        if manifest.artifact_id != pin_artifact_id:
            raise ValueError(
                "gain_schedule_artifact_id mismatch for "
                f"preset={preset!r}: request pinned {pin_artifact_id!r} but "
                f"on-disk manifest identifies {manifest.artifact_id!r} "
                "(the schedule was regenerated or replaced between request "
                "authoring and run start — plan §10.1 Session 6)"
            )
        if manifest.jpid_sha256 != pin_jpid_sha256:
            raise ValueError(
                "gain_schedule_jpid_sha256 mismatch for "
                f"preset={preset!r}: request pinned {pin_jpid_sha256!r} but "
                f"on-disk binary hashes to {manifest.jpid_sha256!r} "
                "(byte drift with matching identity string — likely torn "
                "write or out-of-transaction edit — plan §10.1 Session 6)"
            )
        # Sanity: a pinned artifact whose controller_kind does not match the
        # controller under construction is a request-composition bug. Reject
        # it here rather than let the loader emit the softer kind-mismatch
        # info-log downstream (the pin is an explicit contract).
        if manifest.controller_kind != controller_kind:
            raise ValueError(
                f"gain_schedule_artifact_id pinned for preset={preset!r} "
                f"identifies controller_kind={manifest.controller_kind!r} "
                f"but the run requests controller_kind={controller_kind!r} "
                "(plan §10.1 Session 6 — pin must match run controller)"
            )

        # J-GNC-GAIN-SCHEDULING-MASTER Session 6 Slice B — binary-first read.
        # The pin has just been verified: ``verify_bundle_integrity`` re-hashed
        # both ``gain_table.json`` and ``gain_table.bin`` against the manifest,
        # so both files are byte-for-byte the ones Session 5 signed. Move the
        # install path off the JSON copy and onto the binary payload directly
        # for pid-cascade (the only kind with a signed binary format today).
        # This makes the flight-chain identity ``pin ↔ bytes ↔ set_schedule``
        # unbroken — the JSON becomes reference/inspection data. All other
        # kinds (three-loop, LQR, H∞, SMC, INDI, LMPC, SDRE) fall through to
        # the JSON path below; when their own binary formats land, they can
        # register the same way (Rule #23 the loader helper is a single
        # entry point, Rule #67 provenance).
        if controller_kind == _gsl.PID_KIND:
            bin_path = rocket_dir / "gain_table.bin"
            try:
                blob = bin_path.read_bytes()
            except OSError as exc:
                # Impossible in practice — ``verify_bundle_integrity`` just
                # hashed this file — but Rule #13 says name every failure.
                raise ValueError(
                    f"gain schedule binary read failed for preset={preset!r} "
                    f"after pin verification: {exc}"
                ) from exc
            try:
                scheduler = _gsl.build_pid_cascade_scheduler_from_bytes(blob)
            except _gsl.GainScheduleLoadError as exc:
                raise ValueError(
                    f"pinned gain schedule binary failed to build a scheduler "
                    f"for preset={preset!r}: {exc}"
                ) from exc
            controller.set_schedule(scheduler)
            _LOG.info(
                "installed pinned %s gain schedule (binary path) on controller "
                "for preset=%s artifact_id=%s",
                controller_kind,
                preset,
                manifest.artifact_id,
            )
            return controller

    # The q-normalised three-loop schedule targets the SAME ThreeLoopAutopilot
    # as the classical three-loop schedule — it is a q-invariant STORAGE
    # representation of the gains, not a different controller. When the
    # operator selects the three-loop autopilot but the rocket's sidecar is
    # authored as `three-loop-q-normalised`, honour the on-disk kind so the
    # q̄-adaptive schedule actually installs (Rule #16 reach — the rocket
    # data is the source of the controller authority, not a frozen literal).
    if controller_kind == _gsl.THREE_LOOP_KIND:
        try:
            on_disk = _gsl.read_gain_table_json(preset)
        except _gsl.GainScheduleLoadError:
            # Corrupt sidecar — let the load path below emit the typed
            # warning + static-gain recovery; do not brick on the probe.
            on_disk = None
        if isinstance(on_disk, dict) and (
            on_disk.get("controller_kind") == _gsl.THREE_LOOP_QNORM_KIND
        ):
            controller_kind = _gsl.THREE_LOOP_QNORM_KIND

    if controller_kind not in _gsl.supported_kinds():
        # Defensive: a future controller kind without a loader path is a
        # programming bug — log loud + return so the run still completes
        # with the controller's static gains.
        message = (
            "no gain-schedule loader for "
            f"controller_kind={controller_kind!r} (preset={preset})"
        )
        if enabled is True:
            raise ValueError(message)
        _LOG.warning(
            "no gain-schedule loader for controller_kind=%r (preset=%s); "
            "controller runs with static gains",
            controller_kind,
            preset,
        )
        return controller
    if enabled is None:
        # J-GNC-GAIN-SCHEDULING-MASTER Session 1 — the tri-state "Auto" mode is
        # RETIRED (plan §10 + G1: "no third runtime mode; no auto-install based
        # on file existence"). Absent/None now DEFAULTS TO STATIC; a schedule
        # installs on the catalog-default (None) path ONLY when the catalog
        # sidecar EXPLICITLY opts in via ``runtime_default: schedule``. This
        # closes the tri-state hazard where a client that omitted
        # ``gain_schedule_enabled`` silently installed whatever schedule
        # happened to sit on disk (the Qabthah1 departure — measured 2026-07-14
        # as the ONLY fleet rocket whose Auto path differed from Static; every
        # other catalog rocket already fell back to static via the pid-cascade
        # backend kind-mismatch after Rule #104). Explicit Schedule
        # (``enabled is True``) is unchanged and still fail-loud.
        try:
            runtime_default = _gsl.gain_schedule_runtime_default(
                preset,
                controller_kind,
            )
        except _gsl.GainScheduleLoadError:
            # Let the scheduler load below emit the existing typed warning and
            # recovery path. The metadata probe must not create a second policy.
            runtime_default = None
        if runtime_default != _gsl.RUNTIME_DEFAULT_SCHEDULE:
            _LOG.info(
                "gain schedule install skipped for preset=%s controller=%s: "
                "no explicit runtime_default=schedule (default is static; the "
                "retired Auto file-existence install no longer applies)",
                preset,
                controller_kind,
            )
            return controller
    if controller_kind == _gsl.LQR_KIND:
        # JGTB v2 is the execution contract for LQR.  Both simulator and board
        # must consume the same packed bytes; JSON is inspection-only and a
        # design-point controller is not an allowed substitute in scheduled
        # mode.
        rocket_dir = _gsl.rocket_directory(preset)
        bin_path = rocket_dir / "gain_table.bin" if rocket_dir else None
        if bin_path is None or not bin_path.is_file():
            prefix = (
                "explicit gain schedule is unavailable"
                if enabled is True
                else "catalog-default scheduled LQR is unavailable"
            )
            raise ValueError(
                f"{prefix}: scheduled LQR requires gain_table.bin JGTB v2 "
                f"for preset={preset!r}")
        try:
            blob = bin_path.read_bytes()
            artifact = _gsl.decode_lqr_artifact(blob, path=bin_path)
            if artifact.vehicle_id != preset:
                raise _gsl.GainScheduleLoadError(
                    bin_path,
                    f"vehicle_id {artifact.vehicle_id!r} != requested preset {preset!r}")
            if (execution_dt_s is None or not math.isfinite(execution_dt_s)
                    or not math.isclose(
                        artifact.design_dt_s, float(execution_dt_s),
                        rel_tol=0.0, abs_tol=1.0e-12)):
                raise _gsl.GainScheduleLoadError(
                    bin_path,
                    f"design_dt_s={artifact.design_dt_s:g} does not match "
                    f"simulator control period {execution_dt_s!r}")
            scheduler = _gsl.build_lqr_scheduler_from_bytes(blob, path=bin_path)
        except (OSError, _gsl.GainScheduleLoadError) as exc:
            raise ValueError(
                f"scheduled LQR binary contract rejected for preset={preset!r}: {exc}") from exc
        controller.set_schedule(scheduler)
        if not bool(controller.scheduling_active):
            raise ValueError(
                f"scheduled LQR JGTB v2 did not activate for preset={preset!r}")
        _LOG.info(
            "installed LQR schedule from exact JGTB v2 bytes for preset=%s "
            "vehicle_id=%s source_sha256=%s",
            preset, artifact.vehicle_id, artifact.design_source_sha256)
        return controller
    try:
        scheduler = _gsl.load_scheduler_for_controller(preset, controller_kind)
    except _gsl.GainScheduleLoadError as exc:
        if enabled is True:
            raise ValueError(
                "explicit gain schedule could not be loaded for "
                f"preset={preset!r} controller={controller_kind!r}: {exc}"
            ) from exc
        _LOG.warning(
            "gain-schedule load failed for preset=%s controller=%s: %s; "
            "controller runs with static gains",
            preset,
            controller_kind,
            exc,
        )
        return controller
    if scheduler is None:
        # Honest absence — operator has not authored a schedule for this
        # rocket + controller combination. Static gains are the right path.
        if enabled is True:
            raise ValueError(
                "explicit gain schedule is unavailable or has the wrong kind "
                f"for preset={preset!r} controller={controller_kind!r}"
            )
        return controller
    # Installation contract differs by controller (lqr_controller.hpp:226
    # is void noexcept, h_infinity_controller.hpp:148 returns bool with
    # [[nodiscard]]). The pybind shim normalises both into "call + ignore
    # the void return" / "check the bool return"; we treat a False return
    # from H∞ as a loud warning (controller_order mismatch — the schedule
    # would be silently ignored otherwise).
    if controller_kind == _gsl.HINF_KIND:
        installed = bool(controller.set_schedule(scheduler))
        if not installed:
            if enabled is True:
                raise ValueError(
                    "explicit H-infinity gain schedule was rejected for "
                    f"preset={preset!r}: controller_order mismatch"
                )
            _LOG.warning(
                "HInfController.set_schedule rejected schedule for preset=%s "
                "(controller_order mismatch); running with static gains",
                preset,
            )
            return controller
    elif controller_kind == _gsl.THREE_LOOP_QNORM_KIND:
        # q̄-adaptive install path — the schedule stores q-invariant
        # factors and the autopilot recovers the gains per-tick from the
        # current dynamic pressure via derive_scheduler_air_data. This is
        # the entry point that makes the airframe-matched, q̄-scaled gains
        # actually drive the sim (vs the classical set_schedule below,
        # which freezes them at the bilinear design values).
        controller.set_schedule_q_normalised(scheduler)
    else:
        controller.set_schedule(scheduler)
    _LOG.info(
        "installed %s gain schedule on controller for preset=%s",
        controller_kind,
        preset,
    )
    return controller


def _make_attitude_designed(kind: str, preset: "Optional[str]", dt: float,
                            params: Any, default_fn):
    """Build an attitude-regulator controller (LQR / linear-MPC / H∞ / SMC) via
    design-from-aero when a preset is known AND the operator did not pin gains;
    otherwise the generic default.

    J-R7.CH7.16 (LQR) + J-R7.CH7.17 (linear-MPC / H∞ / SMC). Each controller's
    generic ``make_default`` builds the gains from a unit-inertia plant with a
    ``moment_max{0.5,5,5}`` cap, so it received PN's command (via the
    accel→attitude adapter) but tracked it sluggishly / saturated → missed.
    ``controls_design.design_*`` rebuild the model + gains from the airframe's
    real inertia + aero + the real fin authority, with a regulator→tracker
    weighting (Rule #18/#23).

    Rule #13 pattern 3 — SPECIFIC catch + VISIBLE recovery (not a silent
    swallow): a non-designable airframe (missing / malformed aero tables, no
    nominal flight) falls back to the generic controller — a VALID controller
    (not a fabricated result), logged so the degradation is observable.
    """
    pinned = (kind == "lqr" and (
        getattr(params, "lqr_q_diag", None) is not None
        or getattr(params, "lqr_r_diag", None) is not None))
    # J-UI-REACH-PH3.2 — SMC operator-pinned check. When the operator
    # touches ANY of the 10 PH3.2 fields, skip the design-from-aero
    # path and use ``make_default(dt)`` so ``_apply_smc_params`` can
    # overlay the operator values cleanly (mirrors the LQR pinned
    # pattern above — operator overrides represent a deliberate full
    # tuning, not a delta on top of the aero design).
    #
    # J-R7.CH7.SMC-REW (2026-07) — even on the pinned path the controller
    # STILL needs the airframe's inertia tensor J (the equivalent-control
    # law M_body = J·v + ω×J·ω is meaningless with J=Identity on a real
    # missile). design_smc sets J from the airframe, but the pinned path
    # bypasses it; restore J here so an operator-tuned SMC on Qabthah1
    # flies the SAME inertia tensor the design-from-aero SMC uses. Rule
    # #15: this closes the J-debt across both paths, not just one.
    if kind == "sliding-mode-control" and params is not None:
        smc_pinned = any(
            getattr(params, f, None) is not None
            for f in (
                "smc_k_roll", "smc_k_pitch", "smc_k_yaw",
                "smc_phi_roll", "smc_phi_pitch", "smc_phi_yaw",
                "smc_eta",
                "smc_moment_max_roll", "smc_moment_max_pitch",
                "smc_moment_max_yaw",
            )
        )
        if smc_pinned:
            cfg = m13_py.gnc.SlidingModeControllerParams.make_default(dt)
            _apply_smc_airframe_J(cfg, preset)
            _apply_smc_params(cfg, params)
            return m13_py.gnc.SlidingModeController(cfg)
    # J-UI-REACH-PH3.3 — Linear MPC operator-pinned check (same pattern
    # as SMC above). 5 operator-tagged integral-trim fields + 4 expert
    # QP-solver knobs. When ANY is set, skip `design_linear_mpc(preset,
    # dt)` and use `make_default + _apply_lmpc_params` so operator
    # values land cleanly on top of the canonical model.
    if kind == "linear-mpc" and params is not None:
        lmpc_pinned = any(
            getattr(params, f, None) is not None
            for f in (
                "lmpc_attitude_integral_gain",
                "lmpc_attitude_integral_clamp_roll",
                "lmpc_attitude_integral_clamp_pitch",
                "lmpc_attitude_integral_clamp_yaw",
                "lmpc_attitude_integral_leak_hz",
                "lmpc_qp_max_iters",
                "lmpc_qp_eps_pri",
                "lmpc_qp_eps_dual",
                "lmpc_qp_rho",
            )
        )
        if lmpc_pinned:
            cfg = m13_py.gnc.LinearMpcParams.make_default(dt)
            _apply_lmpc_params(cfg, params)
            return m13_py.gnc.LinearMpcController(cfg)
    if not preset or pinned:
        return default_fn()
    from . import controls_design  # lazy import — avoids circular module load
    design_fn, ctor = {
        "lqr": (controls_design.design_lqr, m13_py.gnc.LqrController),
        "linear-mpc": (controls_design.design_linear_mpc,
                       m13_py.gnc.LinearMpcController),
        "h-infinity": (controls_design.design_hinf, m13_py.gnc.HInfController),
        "sliding-mode-control": (controls_design.design_smc,
                                 m13_py.gnc.SlidingModeController),
    }[kind]
    try:
        designed, _af = design_fn(preset, dt=dt)
    except (KeyError, ValueError, FileNotFoundError, RuntimeError) as exc:
        _LOG.warning(
            "%s design-from-aero unavailable for preset %r (%s: %s); "
            "falling back to generic gains", kind, preset,
            type(exc).__name__, exc)
        return default_fn()
    return ctor(designed)


def _apply_lmpc_params(cfg: Any, params: Any) -> None:
    """J-UI-REACH-PH3.3 — apply the wizard's Linear MPC overrides onto
    ``LinearMpcParams``. 5 operator + 4 expert fields covering the
    integral-output-correction trim (J-R7.10.2-INTEGRAL-ARCH-UNIFIED,
    linear_mpc_controller.hpp:127-156) and the BoxQp solver knobs.

    Same defensive Vector3 guard from PH2.2 on the per-axis
    ``attitude_integral_clamp`` — only writes when ≥1 per-axis is set,
    so a payload that only sets the scalar `lmpc_attitude_integral_gain`
    never touches the Vector3 binding path. QP-solver knobs reach the
    ``BoxQpOptions`` nested struct via ``cfg.qp_opts`` (the pybind
    binding `def_readwrite("qp_opts", ...)`).

    The 6×6 ``Q_terminal`` matrix is intentionally NOT touched here —
    per plan it stays expert/design (`Q_terminal matrix (expert)`
    exclusion). The integer ``horizon`` already lives on the Page 3.4
    LMPC tuning pane as a scalar (sufficient operator surface) and
    is NOT in PH3.3 scope.
    """
    if params is None:
        return

    # Integral-trim scalars
    if (g := getattr(params, "lmpc_attitude_integral_gain", None)) is not None:
        cfg.attitude_integral_gain = float(g)
    if (leak := getattr(params, "lmpc_attitude_integral_leak_hz", None)) is not None:
        cfg.attitude_integral_leak_hz = float(leak)

    # Per-axis integrator clamp Vector3 (defensive guard pattern from PH2.2)
    clamp_set = any(
        getattr(params, f"lmpc_attitude_integral_clamp_{axis}", None) is not None
        for axis in ("roll", "pitch", "yaw")
    )
    if clamp_set:
        existing = getattr(cfg, "attitude_integral_clamp", None)
        arr = np.asarray(existing, dtype=float).copy() if existing is not None \
            else np.array([1.0, 1.0, 1.0])
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"lmpc_attitude_integral_clamp_{axis}", None)
            if value is None:
                continue
            arr[idx] = float(value)
        cfg.attitude_integral_clamp = arr

    # Expert QP-solver knobs reach via the nested qp_opts struct. Same
    # Optional-skip discipline — only writes the sub-field the operator
    # supplied, leaving others at their C++ defaults.
    qp = cfg.qp_opts
    if (mi := getattr(params, "lmpc_qp_max_iters", None)) is not None:
        qp.max_iters = int(mi)
    if (ep := getattr(params, "lmpc_qp_eps_pri", None)) is not None:
        qp.eps_pri = float(ep)
    if (ed := getattr(params, "lmpc_qp_eps_dual", None)) is not None:
        qp.eps_dual = float(ed)
    if (rho := getattr(params, "lmpc_qp_rho", None)) is not None:
        qp.rho = float(rho)
    cfg.qp_opts = qp


def _apply_smc_airframe_J(cfg: Any, preset: "Optional[str]") -> None:
    """J-R7.CH7.SMC-REW — install the airframe's real inertia tensor J on
    the operator-pinned SMC params path. ``make_default`` leaves J=Identity
    (the unit-inertia canonical plant); the operator's pinned gains assume
    the SAME plant ``design_smc`` builds from, so without this restore the
    pinned SMC would multiply v by Identity instead of the real Ixx/Iyy/Izz
    → body moment off by a factor of ~30× on Qabthah1. Rule #15 root-cause
    fix: applies to every rocket, not just the design-from-aero path.

    Best-effort (Rule #13 visible recovery): if ``extract_airframe`` raises
    (unknown preset, malformed aero), the controller keeps the Identity
    default + the run logs the fallback so the degradation is observable.
    """
    if not preset:
        return
    try:
        from . import controls_design as _cd  # noqa: PLC0415
        af = _cd.extract_airframe(preset)
    except (KeyError, ValueError, FileNotFoundError, RuntimeError) as exc:
        _LOG.warning(
            "sliding-mode-control airframe J unavailable for preset %r "
            "(%s: %s); running with the canonical Identity J — the body-"
            "moment output will be mis-scaled. Either fix the aero tables "
            "or use the design-from-aero path (no smc_* overrides).",
            preset, type(exc).__name__, exc)
        return
    import numpy as np  # noqa: PLC0415
    cfg.J = np.diag([af.ixx_kgm2, af.iyy_kgm2, af.iyy_kgm2])


def _apply_smc_params(cfg: Any, params: Any) -> None:
    """J-UI-REACH-PH3.2 — apply the wizard's SMC overrides onto
    ``SlidingModeControllerParams``. Each Vector3 field uses the
    PH2.2-style defensive guard: only assign when ≥1 per-axis is set,
    so a payload that only flips ``smc_eta`` never touches the Vector3
    binding path. The scalar ``eta`` is assigned independently.

    The 3×3 ``Lambda`` matrix is intentionally NOT touched here — per
    plan it stays design_time (built from aero by ``design_smc``). The
    operator surface is K / Phi / eta / moment_max only.
    """
    if params is None:
        return

    # Scalar reaching gain (eta) — assigned independently
    if (eta := getattr(params, "smc_eta", None)) is not None:
        cfg.eta = float(eta)

    # Vector3 K, Phi, moment_max — defensive guard per Vector3
    for vec_name, field_prefix, default in (
        ("K", "smc_k", [5.0, 5.0, 5.0]),
        ("Phi", "smc_phi", [0.1, 0.1, 0.1]),
        ("moment_max", "smc_moment_max", [0.5, 5.0, 5.0]),
    ):
        any_set = any(
            getattr(params, f"{field_prefix}_{axis}", None) is not None
            for axis in ("roll", "pitch", "yaw")
        )
        if not any_set:
            continue
        existing = getattr(cfg, vec_name, None)
        arr = np.asarray(existing, dtype=float).copy() if existing is not None \
            else np.array(default)
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"{field_prefix}_{axis}", None)
            if value is None:
                continue
            arr[idx] = float(value)
        setattr(cfg, vec_name, arr)


def _apply_indi_params(cfg: Any, params: Any) -> None:
    """J-UI-REACH-PH3.1 — apply the wizard's INDI overrides onto
    ``IndiAutopilotParams``. Each field is ``Optional`` ⇒ ``None``
    skips the assignment ⇒ legacy C++ default ⇒ bit-exact pre-PH3.1
    path (Rule #20).

    The 5 operator + 2 expert PH3.1 fields all map 1:1 to scalar /
    bool / Vector3 members on the C++ struct. The per-axis moment
    saturation uses the same defensive guard as PH2.2 (only write the
    Vector3 when ≥1 axis override is supplied) so a payload that only
    flips ``indi_throw_on_singular_g`` never touches the Vector3
    field — preserves the pre-PH3.1 binding path bit-exact even if a
    latent alignment bug surfaces in a future driver build.
    """
    if params is None:
        return

    # Scalars / bool — simple Optional skips.
    if (fc := getattr(params, "indi_omega_dot_cutoff_hz", None)) is not None:
        cfg.omega_dot_cutoff_hz = float(fc)
    if (throw := getattr(params, "indi_throw_on_singular_g", None)) is not None:
        cfg.throw_on_singular_g = bool(throw)
    if (damp := getattr(params, "indi_g_pinv_damping", None)) is not None:
        cfg.g_pinv_damping = float(damp)
    if (d_dt := getattr(params, "indi_default_dt", None)) is not None:
        cfg.default_dt = float(d_dt)

    # Per-axis moment saturation Vector3 (roll/pitch/yaw order matches
    # the C++ ``Vector3 moment_max{0.5, 5.0, 5.0}`` element order).
    moment_set = any(
        getattr(params, f"indi_moment_max_{axis}", None) is not None
        for axis in ("roll", "pitch", "yaw")
    )
    if moment_set:
        existing = getattr(cfg, "moment_max", None)
        mom_array = np.asarray(existing, dtype=float).copy() if existing is not None \
            else np.array([0.5, 5.0, 5.0])
        for idx, axis in enumerate(("roll", "pitch", "yaw")):
            value = getattr(params, f"indi_moment_max_{axis}", None)
            if value is None:
                continue
            mom_array[idx] = float(value)
        cfg.moment_max = mom_array


def _make_indi(dt: float, params: Any = None):
    p = m13_py.gnc.IndiAutopilotParams()
    p.default_dt = dt
    p.control_effectiveness = np.eye(3)
    # PH3.1 — apply the wizard's operator overrides on top of the
    # design-time defaults (default_dt + identity G). Operator overrides
    # of ``indi_default_dt`` will overwrite the runner-derived value
    # above (intentional — the expert knob is a deliberate override).
    _apply_indi_params(p, params)
    return m13_py.gnc.IndiAutopilot(p)


def build_autopilot_backend(name: str, *, dt: float = 0.01, params: Any = None,
                            preset: "Optional[str]" = None,
                            lift_managed: bool = False,
                            gain_schedule_enabled: "Optional[bool]" = None,
                            gain_schedule_pin: "Optional[Tuple[str, str]]" = None,
                            aero_override_derivatives: Optional[Dict[str, float]] = None,
                            inertia_override: Optional[Dict[str, float]] = None):
    """Return a ``shared_ptr<AutopilotBackend>`` for the given id.

    ``lift_managed`` (J-AIR.2/3 realization) — True when the run flies a
    lift-managing law (glide / cruise) that needs the autopilot to TRIM the
    airframe at a sustained angle of attack. The three-loop's generic gains
    (K_q=1, moment_max≈5 N·m) are sized for a small tactical missile, so on a
    heavier air-launch airframe they produce ~0.02 rad/s² pitch authority — too
    weak to hold α against the static restoring moment, and the glide/cruise
    command never becomes lift (the autopilot-realization gap). When set, the
    three-loop gains are scaled by the airframe inertia (design-from-aero), so
    the commanded lift is actually realised. Intercept / ballistic runs leave it
    False ⇒ bit-exact legacy gains (zero regression to the proven PN stack).

    Supported ids:
        "passthrough"          → PassthroughAutopilot (zero moment)
        "pid-cascade"          → PIDCascadeAutopilot (canonical defaults)
        "three-loop"           → ThreeLoopAutopilot (Garnell ch.7 defaults)
        "lqr"                  → LqrController (DARE 6-state default)
        "linear-mpc"           → LinearMpcController (default horizon)
        "sliding-mode-control" → SlidingModeController (boundary layer)
        "h-infinity"           → HInfController (LQG/LTR baseline)
        "dynamic-inversion"    → IndiAutopilot (identity G)
        "adaptive"             → L1AdaptiveController (default gains)

    The 7 plug-able controllers (every id above except `passthrough`
    baseline and `adaptive` SISO design-time tool) are exercised end-
    to-end against the R3.3 acceptance fleet by
    `py_glue/tests/test_r33_controller_fleet_matrix.py` — a (3 rockets
    × 7 controllers) = 21-case parametrised pytest that locks closed-
    loop convergence on every combination. See `SR-CTL-R33-MATRIX-001`.

    The R3.5 estimator acceptance (UKF15 vs EKF15 non-regression on
    nonlinear re-entry) is locked in `test_r35_ukf_vs_ekf_reentry.py`.

    ``params`` (J-R7.1.2): optional :class:`schemas.ControlParams`.
    pid-cascade consumes ``pid_kp/ki/kd`` (broadcast to all 3 axes);
    lqr consumes ``lqr_q_diag`` / ``lqr_r_diag``. Other controllers
    ignore the payload until their wizard panels expose tuning.

    @req SR-CTL-R33-MATRIX-001
    @req SR-NAV-UKF-EKF-PARITY-001
    @req SR-CTL-WIRE-PARAMS-001
    """
    # J-AIR.2/3 realization — resolve the airframe pitch inertia for the
    # design-from-aero three-loop scaling, ONLY for a lift-managed (glide/cruise)
    # run on the three-loop autopilot. Any other path leaves it None ⇒ legacy
    # gains (zero regression). A non-resolvable / synthetic preset also stays
    # None (Rule #13 — graceful, no fabricated inertia).
    _lift_inertia_kgm2: Optional[float] = None
    if (lift_managed and (name or "").lower() == "three-loop"
            and isinstance(preset, str) and preset):
        try:
            from .presets import get_preset as _get_preset_for_inertia
            _iyy = float(_get_preset_for_inertia(preset).inertia_full[1])
            if math.isfinite(_iyy) and _iyy > 0.0:
                _lift_inertia_kgm2 = _iyy
        except (KeyError, ValueError, IndexError, TypeError):
            _lift_inertia_kgm2 = None

    # J-R7.13.2: lookup-table dispatch replaces if-else cascade (Rule #24).
    # Adding a new controller = 1 entry here + 1 JIHAD_REGISTER_CONTROL macro.
    #
    # J-GS.1.6 — gain-schedule installation (Rule #16 + #46): several
    # controller families have a 2-D (Mach × altitude) per-rocket gain
    # schedule the wizard can author on Page 3.4b. The schedule is installed
    # AFTER the controller is constructed + BEFORE the attitude adapter wraps
    # it (the wrap hides the inner from ``set_schedule``). Scheduled families:
    # LQR, three-loop, H∞, sliding-mode-control (J-R-CTRL-1-WIRE-smc),
    # PID-cascade (J-R-CTRL-1-WIRE-pid-cascade), and — closing the Python
    # install-path asymmetry (J-GS.INDI-LMPC-WIRE, 2026-06-29) — linear-MPC +
    # dynamic-inversion (INDI). The C++ `compute()` for those two already
    # consumed a live schedule (indi_autopilot.cpp:99-109,
    # linear_mpc_controller.cpp:269-278) and `MDB.yaml` declared them
    # `supports_scheduling: true`, but the factory never reached
    # `set_schedule` — so a committed `gain_table.json` was silently dropped.
    # `passthrough` is the only control family with no schedulable knob.
    # When no sidecar exists the install is a no-op (Rule #20 bit-exact).
    def _make_lqr_execution_controller() -> Any:
        """Construct the controller selected by the runtime mode.

        Scheduled LQR is table-backed from its first usable state: constructing
        an independently designed point controller first would solve DARE for a
        different K (and can even fail at a different dt) before replacing it
        with the signed schedule.  Use only a provisional empty controller on
        every path that will install JGTB v2. Static mode retains the existing
        host-only design-from-aero behaviour.
        """
        schedule_selected = gain_schedule_enabled is True or gain_schedule_pin is not None
        if (not schedule_selected and gain_schedule_enabled is None
                and isinstance(preset, str) and preset):
            from . import gain_schedule_loader as _gsl  # noqa: PLC0415
            try:
                schedule_selected = (
                    _gsl.gain_schedule_runtime_default(preset, "lqr")
                    == _gsl.RUNTIME_DEFAULT_SCHEDULE
                )
            except _gsl.GainScheduleLoadError:
                # Preserve the install helper's existing default-mode policy;
                # it will either skip or surface the malformed artifact.
                schedule_selected = False
        if schedule_selected:
            return m13_py.gnc.LqrController()
        return _make_attitude_designed(
            "lqr", preset, dt, params, lambda: _make_lqr(dt, params))

    _CONTROL_TABLE: dict[str, Any] = {
        "passthrough": lambda: m13_py.gnc.PassthroughAutopilot(),
        # pid-cascade is accel-consuming (no attitude wrap), so the 2-D
        # (Mach × altitude) schedule authored on Page 3.4b installs directly
        # on the controller before return — same pattern as three-loop
        # (J-R-CTRL-1-WIRE-pid-cascade / Rule #16 + #46). When no sidecar
        # exists the install is a no-op and the operator's static/wizard
        # gains remain.
        "pid-cascade": lambda: _install_gain_schedule_if_available(
            _make_pid(dt, params, preset,
                      aero_override_derivatives=aero_override_derivatives),
            preset, "pid-cascade",
            enabled=gain_schedule_enabled,
            artifact_pin=gain_schedule_pin),
        # three-loop is accel-consuming, no attitude wrap → install the
        # schedule directly on the controller and return it.
        "three-loop": lambda: _install_gain_schedule_if_available(
            _make_three_loop(params, lift_inertia_kgm2=_lift_inertia_kgm2),
            preset, "three-loop", enabled=gain_schedule_enabled,
            artifact_pin=gain_schedule_pin),
        # Attitude-regulator family (LQR/SMC/H∞/MPC) consume ONLY quat_cmd; wrap
        # them in the accel→attitude adapter so PN/APN's accel command reaches
        # them (else they hold the launch attitude and miss — Rule #16/#18/#23),
        # AND build them via design-from-aero so they track it (J-R7.CH7.16/.17).
        # The gain schedule is installed on the INNER controller, before the
        # wrap, so ``set_schedule`` actually reaches the LQR/H∞ instance.
        "lqr": lambda: _accel_to_attitude("lqr", _install_gain_schedule_if_available(
            _make_lqr_execution_controller(),
            preset, "lqr", enabled=gain_schedule_enabled,
            artifact_pin=gain_schedule_pin, execution_dt_s=dt)),
        # linear-mpc consumes quat_cmd → accel→attitude wrap (like LQR/H∞/SMC).
        # The 2-D (Mach × altitude) integral-trio schedule is installed on the
        # INNER controller, before the wrap, so ``set_schedule`` reaches the
        # LinearMpcController instance (J-GS.INDI-LMPC-WIRE / Rule #16 + #46 +
        # #99). When no sidecar exists the install is a no-op.
        "linear-mpc": lambda: _accel_to_attitude("linear-mpc",
            _install_gain_schedule_if_available(
                _make_attitude_designed(
                    "linear-mpc", preset, dt, params,
                    lambda: m13_py.gnc.LinearMpcController(
                        m13_py.gnc.LinearMpcParams.make_default(dt))),
                preset, "linear-mpc", enabled=gain_schedule_enabled,
                artifact_pin=gain_schedule_pin)),
        # SMC consumes quat_cmd → accel→attitude wrap (like LQR/H∞). The
        # 2-D (Mach × altitude) schedule authored on Page 3.4b is installed
        # on the INNER controller, before the wrap, so ``set_schedule``
        # reaches the SlidingModeController instance (J-R-CTRL-1-WIRE-smc /
        # Rule #16 + #46). When no sidecar exists the install is a no-op and
        # the operator's static/designed gains remain.
        "sliding-mode-control": lambda: _accel_to_attitude("sliding-mode-control",
            _install_gain_schedule_if_available(
                _make_attitude_designed(
                    "sliding-mode-control", preset, dt, params,
                    lambda: m13_py.gnc.SlidingModeController(
                        m13_py.gnc.SlidingModeControllerParams.make_default(dt))),
                preset, "sliding-mode-control", enabled=gain_schedule_enabled,
                artifact_pin=gain_schedule_pin)),
        "h-infinity": lambda: _accel_to_attitude("h-infinity",
            _install_gain_schedule_if_available(
                _make_attitude_designed(
                    "h-infinity", preset, dt, params,
                    lambda: m13_py.gnc.HInfController(
                        _apply_hinf_weights_on_params(
                            m13_py.gnc.HInfControllerParams.make_lqg_default(
                                dt, 100.0),
                            params))),
                preset, "h-infinity", enabled=gain_schedule_enabled,
                artifact_pin=gain_schedule_pin)),
        # dynamic-inversion (INDI) consumes an angular-acceleration command —
        # no attitude wrap, so the 2-D (Mach × altitude) schedule (G matrix +
        # g_pinv_damping + omega_dot_cutoff_hz) installs directly on the
        # controller before return, same pattern as three-loop / pid-cascade
        # (J-GS.INDI-LMPC-WIRE / Rule #16 + #46 + #99). When no sidecar exists
        # the install is a no-op and the operator's static/wizard gains remain.
        # PH3.1 — ``_make_indi`` passes ``params`` so the operator's wizard
        # knobs reach the C++ struct via ``_apply_indi_params``.
        "dynamic-inversion": lambda: _install_gain_schedule_if_available(
            _make_indi(dt, params), preset, "dynamic-inversion",
            enabled=gain_schedule_enabled,
            artifact_pin=gain_schedule_pin),
        # SDRE consumes quat_cmd → accel→attitude wrap (like LQR/H∞/SMC). The
        # airframe is catalog-derived inside ``_make_sdre`` (Rule #37) and the
        # roll channel is rolled-off (Rule #104). Path A (tabulated) reuses the
        # LQR gain-table schema + ``LqrScheduler2D``, so the 2-D (Mach ×
        # altitude) schedule installs on the INNER controller before the wrap
        # via ``SdreController::set_schedule`` — same pattern as LQR (J-CTRL-SDRE
        # / Rule #16 + #46 + #23). When no ``sdre``-kind sidecar exists the
        # install is a no-op and the online SD-DARE Path B solves K(x) live.
        "sdre": lambda: _accel_to_attitude("sdre", _install_gain_schedule_if_available(
            _make_sdre(dt, params, preset, inertia_override=inertia_override),
            preset, "sdre", enabled=gain_schedule_enabled,
            artifact_pin=gain_schedule_pin)),
        "adaptive": lambda: _raise_adaptive_error(),
    }
    # Drift guard (Rule #16 + F-BE-6, mirrors _NAV_TABLE): the runnable
    # table and the advertised SSOT must never diverge. Note: ``_CONTROL_TABLE``
    # ALSO contains the non-runnable ``adaptive`` id (so the error message
    # surfaces a known-but-unbuildable backend to the operator) — so this
    # assert checks ``RUNNABLE_CONTROL_BACKENDS ⊂ _CONTROL_TABLE`` rather
    # than equality, matching the nav pattern where the runnable SSOT is
    # the subset that actually builds.
    assert RUNNABLE_CONTROL_BACKENDS <= frozenset(_CONTROL_TABLE), (
        "RUNNABLE_CONTROL_BACKENDS drifted from _CONTROL_TABLE"
    )
    c = (name or "passthrough").lower()
    factory = _CONTROL_TABLE.get(c)
    if factory is None:
        raise ValueError(
            f"Unknown control backend '{name}'. "
            f"Supported: {', '.join(_CONTROL_TABLE)}")
    return factory()


# ---------------------------------------------------------------------------
# Allocation
# ---------------------------------------------------------------------------
def _make_blender_params(params: Any) -> Any:
    """Build a ``BlenderParams`` honouring the wizard's q_low/q_high
    overrides. None → C++ defaults (q_low=100 Pa, q_high=1000 Pa).
    """
    cfg = m13_py.gnc.BlenderParams()
    if params is None:
        return cfg
    if (lo := getattr(params, "blender_q_low_pa", None)) is not None:
        cfg.q_low_pa = float(lo)
    if (hi := getattr(params, "blender_q_high_pa", None)) is not None:
        cfg.q_high_pa = float(hi)
    return cfg


# ---------------------------------------------------------------------------
# J-R7.48 — Fin-allocator ↔ aero matching.
#
# The FinAllocator inverts a desired body moment into a fin deflection via
# ``delta = M / (q · s_ref · d_ref · C_delta)`` (allocation.cpp:90). For that
# inverse to be the genuine inverse of the airframe, the four numbers
# ``(cm_delta, cn_delta, s_ref, d_ref)`` MUST match the AerodynamicsModel that
# the same run loaded from ``fin_deflection_coeffs.csv``. The C++ default
# ``FinAllocatorParams`` carries generic placeholders (cm_delta = +0.05) whose
# sign AND scale disagree with every catalog rocket (Qabthah1: cm ≈ −17 /rad)
# — so a run using the default params either steers the WRONG way (positive
# feedback ⇒ divergence) or saturates the fins (~300× over-deflection). This
# dataclass carries the matched numbers, sourced once from
# ``AeroSourceReport`` (presets.py), so the allocator agrees with the plant.
# @req SR-DSN-FLEET-FACTORY-WIRE-002 Rule #18 Rule #23
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FinAeroMatch:
    """Airframe fin coefficients the FinAllocator inverse-mixer must match."""
    cm_delta_per_rad: float   # pitch effectiveness (−ve on a tail airframe)
    cn_delta_per_rad: float   # source normal-force effectiveness Cnd
    yaw_moment_delta_per_rad: float  # canonical body ∂Cn_yaw/∂δ = −Cmd
    s_ref_m2: float
    d_ref_m: float
    # J-ROLL-ALLOC-WIRE (2026-07-03) — signed DIRECT roll effectiveness
    # ∂Cll/∂def_roll [1/rad] from the airframe's roll_aero table. None ⇒
    # the airframe has no usable roll authority ⇒ keep the C++ default
    # (inert, since the plant then makes no roll moment either).
    cl_delta_per_rad: Optional[float] = None


def build_allocator_backend(
    name: str, *, params: Any = None, fin_match: "Optional[FinAeroMatch]" = None,
):
    """Return a ``shared_ptr<ActuatorAllocator>`` for the given id.

    Supported ids:
        "ballistic-passthrough" → fixed-zero 4-fin pattern (default fallback)
        "fins"                  → FinAllocator (X-layout / tail / canonical)
        "tvc"                   → TVCAllocator (gimbal-only)
        "rcs"                   → RCSAllocator (cold-gas)
        "blended"               → BlendedAllocator (fins + tvc + rcs)

    ``params`` (J-R7.1.2): optional :class:`schemas.AllocationParams`.
    Currently consumed by the blended allocator (q_low/q_high
    dynamic-pressure thresholds for the q-based scheduler). The other
    backends ignore the payload — fin geometry, TVC gimbal envelope,
    and RCS thruster array all live on the vehicle / components store
    and flow through different wires (Stage 1.4 components +
    Stage 1.6 mass + Stage 1.7 aero).

    ``fin_match`` (J-R7.48): when the run's aero loaded a real fin
    effectiveness table, the FinAllocator's ``(cm_delta, cn_delta, cl_delta,
    s_ref, d_ref)`` are overwritten with the airframe-matched values so the
    inverse-mixer has the right sign + scale. ``None`` ⇒ C++ default params
    (the legacy inert-fin path; harmless because without a live fin table the
    fins produce no moment regardless). Consumed by the ``fins`` allocator and
    the fin leg of the ``blended`` allocator.
    """
    def _fin_params() -> Any:
        p = m13_py.gnc.FinAllocatorParams()
        if fin_match is not None:
            p.cm_delta = float(fin_match.cm_delta_per_rad)
            # Yaw MOMENT effectiveness is distinct from both pitch Cmd and
            # force Cnd. Source Cmd is about source +Y; canonical yaw is body
            # +Z=-source +Y, so ∂Cn_body/∂δ_yaw = -Cmd. AeroSourceReport
            # derives this once from the same table consumed by the plant.
            p.cn_delta = float(fin_match.yaw_moment_delta_per_rad)
            p.s_ref = float(fin_match.s_ref_m2)
            p.d_ref = float(fin_match.d_ref_m)
            # J-ROLL-ALLOC-WIRE — match the ROLL channel too (was silently
            # left at the +1.0 default ⇒ sign-inverted, mis-scaled roll loop
            # ⇒ positive-feedback roll departure whenever roll gains were
            # active). None ⇒ no usable roll authority ⇒ keep the inert
            # default (the plant then makes no roll moment either).
            if fin_match.cl_delta_per_rad is not None:
                p.cl_delta = float(fin_match.cl_delta_per_rad)
        # J-FINALLOC-UI (2026-07-10) — operator fin tunables layered on top of
        # the DERIVED aero match: dynamic-pressure floor + per-fin trim + per-
        # fin effectiveness scale. ``fin_match`` owns the derived aero (cm/cn/
        # cl/s_ref/d_ref, Rule #37); these are the operator's what-if knobs.
        # Each None \u21d2 the C++ FinAllocatorParams default (bit-exact, Rule
        # #20). Consumed for the ``fins`` allocator + the fin leg of ``blended``.
        if params is not None:
            q_floor = getattr(params, "fin_q_dyn_floor_pa", None)
            if q_floor is not None:
                p.q_dyn_floor = float(q_floor)
            trim_deg = getattr(params, "fin_delta_trim_deg", None)
            if trim_deg is not None:
                # deg \u2192 rad (the allocator's delta_trim is in radians,
                # added after the inverse-mixer — allocation.cpp Step 4).
                p.delta_trim = np.array(
                    [math.radians(float(x)) for x in trim_deg], dtype=float)
            scale = getattr(params, "fin_delta_scale", None)
            if scale is not None:
                p.delta_scale = np.array(
                    [float(x) for x in scale], dtype=float)
        return p

    def _tvc_params() -> Any:
        """Build TVCAllocatorParams from the operator payload.

        J-TVC-UI (2026-07-10) — second half of the founding "rich backend,
        thin UI" allocator gap. Each None ⇒ the C++ default (bit-exact,
        Rule #20). Consumed for the ``tvc`` allocator + the TVC leg of
        ``blended`` (allocation.cpp::TVCAllocator::allocate reads all three).
        """
        p = m13_py.gnc.TVCAllocatorParams()
        if params is not None:
            l_arm = getattr(params, "tvc_l_arm_m", None)
            if l_arm is not None:
                p.L_tvc = float(l_arm)
            gimbal_deg = getattr(params, "tvc_gimbal_max_deg", None)
            if gimbal_deg is not None:
                # allocation.cpp clamps in radians; convert deg→rad here so the
                # wizard's operator-friendly degree unit reaches the mechanical
                # stop the C++ hot path enforces (Rule #99 input influence).
                p.gimbal_max_rad = math.radians(float(gimbal_deg))
            thrust_floor = getattr(params, "tvc_thrust_floor_n", None)
            if thrust_floor is not None:
                p.thrust_floor = float(thrust_floor)
        return p

    def _rcs_params() -> Any:
        """Build RCSAllocatorParams from the operator payload.

        J-RCS-UI (2026-07-10) — third leg of the founding allocator gap.
        ``n_thrusters`` is intentionally NOT exposed — the C++ constructor
        hard-throws on anything but 6 (one pair per body axis, allocation.cpp:
        214), so it is a domain fact rather than an operator knob (Rule #103).
        The 2 genuine tunables reach the hot path on every allocate():
        ``moment_per_thruster_Nm`` scales the duty cycle and ``deadband_Nm``
        gates when an axis fires. Each None \u21d2 C++ default (bit-exact,
        Rule #20). Consumed for the ``rcs`` allocator + the RCS leg of
        ``blended``.
        """
        p = m13_py.gnc.RCSAllocatorParams()
        if params is not None:
            moment = getattr(params, "rcs_moment_per_thruster_nm", None)
            if moment is not None:
                p.moment_per_thruster_Nm = float(moment)
            deadband = getattr(params, "rcs_deadband_nm", None)
            if deadband is not None:
                p.deadband_Nm = float(deadband)
        return p

    def _blended():
        fins = m13_py.gnc.FinAllocator(_fin_params())
        rcs = m13_py.gnc.RCSAllocator(_rcs_params())
        # Simulator plant realization is fins + RCS.  Passing a TVC allocator
        # here used to fan the same low-q moment into both TVC and RCS even
        # though the thrust plant ignores gimbal commands, overstating the
        # configured authority and risking double application once TVC lands.
        return m13_py.gnc.BlendedAllocator(fins, None, rcs,
                                           _make_blender_params(params))

    # J-R7.13.2: lookup-table dispatch (Rule #24).
    _ALLOC_TABLE: dict[str, Any] = {
        "ballistic-passthrough": lambda: m13_py.gnc.BallisticPassthroughAllocator(
            np.zeros(4)),
        "fins": lambda: m13_py.gnc.FinAllocator(_fin_params()),
        "tvc": lambda: m13_py.gnc.TVCAllocator(_tvc_params()),
        "rcs": lambda: m13_py.gnc.RCSAllocator(_rcs_params()),
        "blended": _blended,
    }
    # Drift guard (Rule #16 + F-BE-6, mirrors _NAV_TABLE): the runnable
    # table and the advertised SSOT must never diverge, else the picker
    # would grey out something that runs (or advertise something that
    # 422s). Cheap, factory-construction only.
    assert frozenset(_ALLOC_TABLE) == RUNNABLE_ALLOCATION_BACKENDS, (
        "RUNNABLE_ALLOCATION_BACKENDS drifted from _ALLOC_TABLE"
    )
    a = (name or "fins").lower()
    factory = _ALLOC_TABLE.get(a)
    if factory is None:
        raise ValueError(
            f"Unknown allocation backend '{name}'. "
            f"Supported: {', '.join(_ALLOC_TABLE)}")
    return factory()


# ---------------------------------------------------------------------------
# J-R7.RULE76.MISSIONS — Authority registry inventories.
#
# The Rule #76 (Authority Chain Validation Discipline) lookups in
# :mod:`_authority_validators` need to ask "is this id registered?"
# WITHOUT instantiating a backend. The four ``_*_TABLE`` dicts above
# live INSIDE the build_* functions (they rebuild the lambda closures
# on every call so each closure captures fresh ``params`` / ``preset``
# / ``dt`` / etc), so they can't be hoisted to module-level constants
# without a refactor. Instead, these tiny inventory helpers rebuild
# JUST THE KEY SETS by mirroring the dispatch tables verbatim — and
# the runtime build_* functions are exercised end-to-end by the
# property tests + the R3.3 fleet matrix, so any drift between
# "registered" and "buildable" is caught at the next CI run.
#
# Why mirror instead of import-time computation? Because the lambdas
# in ``_*_TABLE`` reference ``params``, ``dt``, ``preset``, etc that
# are only in scope inside ``build_*``. Computing the key set lazily
# inside the function returns a fresh frozenset every call, which is
# fine for the rare authority-validate path (lock + sign) but wastes
# cycles on the per-tick build path. The dual source is safe BECAUSE
# every entry has a matching dispatch-table key — the F76 founding
# instance closure test pins this verbatim.
#
# @req Rule #76 + Rule #16 (every listed id must be a runner-
#      instantiable backend) + Rule #23 (single canonical source for
#      authority-validate consumers).
# ---------------------------------------------------------------------------


def list_nav_backends() -> "frozenset[str]":
    """Return the set of registered navigation backend ids.

    Mirrors ``_NAV_TABLE`` in :func:`build_navigation_backend`. Pinned
    to ``RUNNABLE_NAVIGATION_BACKENDS`` (the runnable-set SSOT) so
    Rule #76 can never accept a nav id that ``build_navigation_backend``
    would itself reject."""
    return RUNNABLE_NAVIGATION_BACKENDS


def list_guidance_backends() -> "frozenset[str]":
    """Return the set of registered guidance law ids.

    Pinned to ``RUNNABLE_GUIDANCE_BACKENDS`` (the runnable-set SSOT) plus
    the planning-only aliases (``lambert``) that map to a runtime backend
    in ``_GUIDANCE_PLANNING_TO_RUNTIME`` — so the Stage 2.9 planner picks
    survive into the lock manifest. Rule #76 can never accept a guidance
    id that ``build_guidance_backend`` would itself reject, and Rule #23
    keeps this in lock-step with ``_GUIDANCE_TABLE`` from one source.

    F-BE-4 (J-GNC-STRUCT.1, 2026-06-29): was a hardcoded literal mirror
    that could drift from the SSOT silently; now derived from it."""
    return RUNNABLE_GUIDANCE_BACKENDS | frozenset({"lambert"})


def list_control_backends() -> "frozenset[str]":
    """Return the set of registered control / autopilot backend ids.

    Pinned to ``RUNNABLE_CONTROL_BACKENDS`` (the runnable-set SSOT) so
    Rule #76 can never accept a control id that ``build_autopilot_backend``
    would itself reject.

    F-BE-4 (J-GNC-STRUCT.1, 2026-06-29): the hardcoded literal previously
    listed ``adaptive`` — which ``build_autopilot_backend`` REJECTS
    (L1AdaptiveController is a SISO design-time tool, not an
    AutopilotBackend, see ``CONTROL_NON_RUNNABLE_REASON``). That let the
    authority-validate (lock + sign) accept a control backend the runner
    422s on (Rule #76 asymmetry — the nav side already pinned to its
    runnable SSOT in J-D4.RULE84.1). Now symmetric: ``adaptive`` is
    advertised by the MDB catalog (greyed in the picker) but rejected by
    the lock, matching the runtime."""
    return RUNNABLE_CONTROL_BACKENDS


def list_allocation_backends() -> "frozenset[str]":
    """Return the set of registered actuator-allocation backend ids.

    Pinned to ``RUNNABLE_ALLOCATION_BACKENDS`` (the runnable-set SSOT) so
    Rule #76 can never accept an allocation id that
    ``build_allocator_backend`` would itself reject.

    F-BE-4 (J-GNC-STRUCT.1, 2026-06-29): was a hardcoded literal mirror;
    now derived from the SSOT (Rule #23)."""
    return RUNNABLE_ALLOCATION_BACKENDS


# ---------------------------------------------------------------------------
# Convenience: full chain from a RunRequest
# ---------------------------------------------------------------------------
def build_chain_for_request(
    nav_id: Optional[str],
    guidance_id: Optional[str],
    control_id: Optional[str],
    allocation_id: Optional[str],
    *,
    dt: float = 0.01,
    control_dt: Optional[float] = None,
    nav_params: Any = None,
    guidance_params: Any = None,
    control_params: Any = None,
    allocation_params: Any = None,
    fin_match: "Optional[FinAeroMatch]" = None,
    sensors: Any = None,
    guidance_program: Optional[list] = None,
    launch_flight_path_angle_deg: Optional[float] = None,
    boost_burn_time_s: Optional[float] = None,
    boost_thrust_accel_mps2: Optional[float] = None,
    preset: Optional[str] = None,
    gain_schedule_enabled: Optional[bool] = None,
    gain_schedule_pin: "Optional[Tuple[str, str]]" = None,
    strict_physics_check: bool = False,
    long_range_mode: bool = False,
    launch_altitude_m: Optional[float] = None,
    launch_latitude_deg: Optional[float] = None,
    gravity_ned: Any = None,
    gnc_mode: str = "separated",
    frg_params: Any = None,
    guidance_reference_package: Any = None,
    run_purpose: str = "mission_simulation",
):
    """Return ``(nav, guidance, autopilot, allocator)`` shared_ptrs.

    ``None`` defaults to passthrough/truth so a partially-specified request
    still produces a runnable chain (open-loop semantically, but driven
    through the same C++ ``ClosedLoopRunner``).

    J-GNC.ALLOC-DEFAULT-LIVE — an unspecified allocator defaults to the
    LIVE ``fins`` allocator, NOT ``ballistic-passthrough`` (locked fins).
    The old ballistic default was a diagnostic trap: a live controller
    (e.g. three-loop) computed a real control moment, but the locked-fin
    allocator froze every deflection at 0°, so every GNC tuning change
    produced ZERO trajectory effect. With ``fins`` the commanded moment
    reaches the surfaces; a passthrough controller still emits zero moment
    ⇒ zero deflection ⇒ bit-identical open-loop flight, so truly untouched
    runs are unchanged. Ballistic-passthrough stays a first-class EXPLICIT
    choice for genuinely passive airframes (the dart / glide class).

    The four ``*_params`` payloads (J-R7.1.2 Phase B) carry per-backend
    tuning overrides from the wizard. Each is passed through to the
    matching factory; None falls through to C++ defaults.

    ``fin_match`` (J-R7.48) matches the FinAllocator inverse-mixer to the
    airframe's loaded fin effectiveness table; ``None`` ⇒ C++ default params.

    ``sensors`` (J-R7.51, C2 fix): the Stage 3.1 :class:`SensorsConfig`. When
    present it makes the ``"noisy"`` backend resolve its base noise from the
    selected chips (Rule #16); ``None`` ⇒ legacy default-config noise. This is
    the actual run-pipeline caller, so threading ``sensors`` here is what closes
    the C2 gap (the chip selection previously reached only the unused
    ``SimulatedImu`` wire, never the live noisy backend).
    """
    nav = build_navigation_backend(
        nav_id or "truth",
        long_range_mode=long_range_mode,
        dt_s=dt,
        params=nav_params,
        sensors=sensors,
        gravity_ned=gravity_ned,
    )
    # Fused reserve is an alternative guidance/control/allocation authority,
    # not a wrapper around the separated stack. Branch before constructing any
    # separated law, autopilot, schedule, or allocator so stale primary-stack
    # fields cannot be validated or consumed. Navigation remains shared because
    # it supplies the state estimate to FusedGnc.
    if gnc_mode == "fused_reserve":
        from .fused_reserve_loader import build_fused_reserve_config
        from .reference_trajectory import validate_fused_runtime_reference

        validate_fused_runtime_reference(
            preset=preset,
            binding=guidance_reference_package,
            frg_params=frg_params,
            run_purpose=run_purpose,
        )
        frg_cfg = build_fused_reserve_config(
            preset,
            m13_py,
            frg_params=frg_params,
            launch_latitude_deg=launch_latitude_deg,
        )
        return (
            nav,
            m13_py.gnc.FusedGnc(frg_cfg),
            build_autopilot_backend(
                "passthrough", dt=dt, params=None, preset=preset
            ),
            build_allocator_backend("ballistic-passthrough", params=None),
        )

    # Guidance selection (J-GNC-PROGRAM + J-GNC-FP plan §3.1):
    #   1. `guidance_program` — the operator's authored guidance state machine
    #      (ordered {law_id, guard, guard_value} segments) → GuidanceProgramGuidance.
    #      This is the ONLY sequencing path.
    #   2. single `guidance_id` law — used only when no program is present.
    # The legacy `guidance_per_phase` 3-bucket path is REMOVED (rejected with
    # 422 at the schema boundary). The ClosedLoopRunner already passes
    # sim.flight_phase() + the nav state into guidance_->compute(...).
    if guidance_program:
        guidance = build_guidance_program(
            guidance_program, params=guidance_params,
            launch_flight_path_angle_deg=launch_flight_path_angle_deg,
            boost_burn_time_s=boost_burn_time_s,
            boost_thrust_accel_mps2=boost_thrust_accel_mps2,
            # J-BOOST-ALT-HOLD-DATUM (Rule #2/#41/#101) — a boost-alt-hold
            # segment holds its AGL setpoint above the launch site; on the ECEF
            # nav path (long_range_mode) nav.alt is MSL, so forward the surveyed
            # launch altitude + datum so the setpoint is referenced correctly.
            launch_altitude_m=launch_altitude_m,
            nav_alt_is_msl=long_range_mode,
            # J-APE Phase 4 — defense-in-depth: under strict_physics_check the
            # factory itself refuses a misapplied-phase program (Rule #13). The
            # run endpoint already 422s via the warnings path before reaching
            # here; this is the last line of defense if that path is bypassed.
            enforce_phase_applicability=strict_physics_check)
    else:
        guidance = build_guidance_backend(
            guidance_id or "passthrough", params=guidance_params,
            launch_flight_path_angle_deg=launch_flight_path_angle_deg,
            boost_burn_time_s=boost_burn_time_s,
            boost_thrust_accel_mps2=boost_thrust_accel_mps2,
            launch_altitude_m=launch_altitude_m,
            nav_alt_is_msl=long_range_mode)
    # J-AIR.2/3 realization — a lift-managing law (glide / cruise) needs the
    # three-loop scaled to the airframe so the commanded lift is realised. Detect
    # it from the effective guidance (single-law id OR any guidance_program
    # segment law_id).
    _LIFT_MANAGED_GUIDANCE = ("glide", "cruise")

    def _seg_law_id(seg: Any) -> str:
        lid = seg.get("law_id") if isinstance(seg, dict) \
            else getattr(seg, "law_id", None)
        return str(lid or "").lower()

    lift_managed = (
        (str(guidance_id or "").lower() in _LIFT_MANAGED_GUIDANCE)
        or any(_seg_law_id(s) in _LIFT_MANAGED_GUIDANCE
               for s in (guidance_program or []))
    )
    autopilot = build_autopilot_backend(
        control_id or "passthrough",
        dt=(float(control_dt) if control_dt is not None else dt),
        params=control_params, preset=preset,
        lift_managed=lift_managed, gain_schedule_enabled=gain_schedule_enabled,
        gain_schedule_pin=gain_schedule_pin)
    allocator = build_allocator_backend(
        allocation_id or "fins",
        params=allocation_params, fin_match=fin_match)
    return nav, guidance, autopilot, allocator


# ---------------------------------------------------------------------------
# J-R7.48 — mission_type → default GNC chain (Rule #16 + Rule #18).
#
# The Stage 2.1 "Mission type" picker writes a regime label
# (ballistic / glide / cruise / intercept / data-collection). Before this
# wiring it reached the trajectory solver (Page 2.9) + the mission CRUD store
# but NEVER the 6-DOF run — so selecting "Intercept" vs "Ballistic" produced
# the IDENTICAL flight in Stage 4 (Rule #16 F12 runtime-reach gap). This
# resolver closes that: a GUIDED mission type with an engagement target and no
# operator-chosen GNC backend derives a homing chain so the airframe actually
# steers toward the target; an UNGUIDED type (or a guided type without a
# target) stays open-loop, bit-exact with the legacy path.
#
# The intercept homing law is proportional navigation (``pn``) driving the
# ThreeLoopAutopilot through a fin allocator — the same chain proven to divert
# 301 m toward a crossing target on Qabthah1 (vs 0 m ballistic) once the fins
# were made live (J-R7.48 Step 2). J-AIR.2.1 / 3.1 (G3/G4) added DEDICATED
# air-launch laws: glide → ``glide`` (Sänger equilibrium-glide range), cruise →
# ``cruise`` (altitude-hold level flight), each handing off to PN in the
# terminal phase via the per-phase schedule. @req SR-GUI-WIRE-001 Rule #16 #18
GUIDED_MISSION_TYPES: frozenset[str] = frozenset({"intercept", "glide", "cruise"})

# J-AIR.2.1 / 3.1 — glide + cruise now have DEDICATED runtime laws, so neither
# is a proportional-navigation stand-in any more. The set is empty: no guided
# regime falls back to a generic homing law. ``_warnings.collect_mission_regime_
# warnings`` consumes it (lazy import) and becomes a no-op — the honest state is
# "each regime flies its own law" (Rule #16/#34). Kept (not deleted) so the
# warning collectors' single-source-of-truth import stays valid. @req Rule #34
GENERIC_HOMING_REGIMES: frozenset[str] = frozenset()

# Default chain per guided mission type: (nav, guidance, control, allocation).
# Proven steering stack (J-R7.48 Step 2) with the regime-matched guidance law
# (Rule #18 — the guidance matches the mission's physics, not a one-size PN).
# J-AIR.2.1 / 3.1 — regime-matched guidance leg on the proven accel→control
# chain. 3-D launch-target geometry tests show `pid-cascade` closes
# cross-range faster than `three-loop` in this repository's synthetic catalog set for
# the default intercept case while staying within supported `guidance_program`.
_DEFAULT_CHAIN_BY_MISSION: dict[str, tuple[str, str, str, str]] = {
    "intercept": ("truth", "optimal-pn", "three-loop", "fins"),
    "glide": ("truth", "glide", "three-loop", "fins"),
    "cruise": ("truth", "cruise", "three-loop", "fins"),
}
# Back-compat alias (some callers/tests import the intercept default directly).
_GUIDED_DEFAULT_CHAIN = _DEFAULT_CHAIN_BY_MISSION["intercept"]


def default_chain_for_mission_type(
    mission_type: Optional[str], *, has_target: bool,
) -> Optional[tuple[str, str, str, str]]:
    """Resolve a mission_type into a default (nav, guidance, control,
    allocation) backend tuple, or ``None`` to keep the open-loop path.

    Returns a guided chain ONLY when the mission type is in
    :data:`GUIDED_MISSION_TYPES` AND an engagement target is present — a
    target-seeking law with no target idles in ``MissionMode::Standby`` and
    flies ballistically anyway (so deriving the chain would be a no-op that
    only adds confusion). ``None`` (open-loop) for ballistic / data-collection
    (genuinely unguided regimes) and for any guided type without a target.

    J-AIR.2.1 / 3.1 — the guidance leg is now REGIME-MATCHED: intercept→pn,
    glide→glide (equilibrium-glide), cruise→cruise (altitude-hold), instead of
    every guided regime collapsing onto PN (Rule #18).
    """
    if not mission_type:
        return None
    if mission_type in GUIDED_MISSION_TYPES and has_target:
        return _DEFAULT_CHAIN_BY_MISSION.get(mission_type)
    return None
