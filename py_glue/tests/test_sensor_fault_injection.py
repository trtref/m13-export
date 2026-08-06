"""J-SENSOR-FAULT-INJECTION — end-to-end coverage for the sensor-fault layer.

Closes ``MOCK_DEBT::sensors-faults-not-wired``.

The pre-session validator (``SensorsConfig._reject_unwired_faults``) rejected
every populated ``faults`` block with HTTP 422 because the C++ sensor models
had no fault hook. This session built the backend layer:

  * C++ ``ImuModel`` + ``GpsModel`` + ``MagModel`` grew time-windowed
    fault structs (``ImuGyroStuckFault`` / ``ImuSaturateFault`` /
    ``GpsDropoutFault`` / ``MagAnomalyFault``) honoured in their
    ``corrupt()`` / ``sample()`` overloads (with ``t_now`` parameter).
  * ``NoisyTruthConfig`` grew four matching ``std::optional<...>`` fields
    that ``truth_navigation.cpp`` forwards into the sub-models.
  * Pybind exposes all four fault structs in ``m13_py.gnc``.
  * ``sensor_resolver.apply_sensor_faults_to_noisy_config`` wires
    ``SensorsConfig.faults`` → ``NoisyTruthConfig`` fault fields.
  * ``SensorsConfig._validate_faults_envelope`` replaced the unconditional
    reject with a positive Rule #32 envelope check on
    ``magnitude_deg`` (|x| ≤ 180°).

This file proves the round-trip works:
  * direct pybind tests for the 4 fault types (Rule #12 adversarial),
  * the Rule #20 bit-exact path (no fault set ⇒ no behavioural change),
  * the wire-level FastAPI TestClient path (Rule #14 — populated
    ``faults`` blocks no longer 422, malformed blocks still do).

Audience: Rule #47 expert / researcher. The wizard editor is deferred to
``MOCK_DEBT::sensors-faults-wizard-editor-pending`` — operators populate
``faults`` via the API or a Python fixture today.

@req SR-SIM-SENSOR-IMU-001 SR-SIM-SENSOR-GPS-001 SR-SIM-SENSOR-MAG-001
@req Rule #12 Rule #13 Rule #14 Rule #16 Rule #20 Rule #29 essential #6 Rule #36
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any, Dict

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.gnc_config import (  # noqa: E402
    SensorFaultInjection,
    SensorsConfig,
    _FaultGpsDropout,
    _FaultGyroStuck,
    _FaultImuSaturate,
    _FaultMagAnomaly,
    default_sensors,
)
from m13_py.server.sensor_resolver import (  # noqa: E402
    apply_sensor_faults_to_noisy_config,
)

# m13_py is the pybind shim — present in the built tree. Skip the test
# module gracefully if it's not importable so resolver-only contributors
# still get a clean pytest run.
m13_py = pytest.importorskip(
    "m13_py", reason="pybind11 bindings (m13_py) required for fault injection tests"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _phases_all() -> Dict[str, Dict[str, bool]]:
    return {
        "boost":    {"imu": True, "gps": True, "baro": True, "mag": True},
        "coast":    {"imu": True, "gps": True, "baro": True, "mag": True},
        "terminal": {"imu": True, "gps": True, "baro": True, "mag": True},
    }


def _multipliers_unit() -> Dict[str, float]:
    return {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0}


def _sensors_with_faults(faults: SensorFaultInjection | None) -> SensorsConfig:
    return SensorsConfig(
        mode="ideal",
        per_phase=_phases_all(),
        noise_multipliers=_multipliers_unit(),
        faults=faults,
    )


def _make_noisy_config() -> Any:
    """Fresh NoisyTruthConfig — defaults to no faults."""
    return m13_py.gnc.NoisyTruthConfig()


def _make_imu_model_with(cfg) -> Any:
    """Build an ImuModel directly via the C++ bindings IF they expose
    the sim_sensor_models classes. The current binding surface only
    exposes ``NoisyTruthConfig`` (which is enough for the wire tests),
    so we exercise the fault hooks via ``NoisyTruthNavigation`` instead
    of ``ImuModel`` directly.
    """
    # NOTE: deliberately not exposing sim_sensor_models in pybind to keep
    # the binding surface narrow — NoisyTruthNavigation is the canonical
    # operator-facing surface. The C++ unit tests
    # (core_cpp/tests/test_sensor_fault_injection.cpp) exercise ImuModel
    # directly; here we go through NoisyTruthNavigation.
    return m13_py.gnc.NoisyTruthNavigation(False, cfg)


# ---------------------------------------------------------------------------
# 1. Gyro stuck fault — via the Python resolver path
# ---------------------------------------------------------------------------


def test_apply_sensor_faults_attaches_gyro_stuck_to_noisy_config():
    """The resolver helper wires a SensorsConfig.faults.gyro_stuck block
    into a NoisyTruthConfig.gyro_stuck_fault field — proves the bridge
    survives the Python → pybind axis-string-to-int conversion."""
    sensors = _sensors_with_faults(SensorFaultInjection(
        gyroStuck={"tStartS": 1.5, "axis": "y"},
    ))
    cfg = _make_noisy_config()
    assert cfg.gyro_stuck_fault is None  # default
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.gyro_stuck_fault is not None
    assert cfg.gyro_stuck_fault.t_start_s == pytest.approx(1.5)
    assert cfg.gyro_stuck_fault.axis == 1  # 'y' → 1


@pytest.mark.parametrize("axis_str,axis_int", [("x", 0), ("y", 1), ("z", 2)])
def test_apply_sensor_faults_axis_string_mapping(axis_str: str, axis_int: int):
    """All three axis aliases map to the expected C++ integer index."""
    sensors = _sensors_with_faults(SensorFaultInjection(
        gyroStuck={"tStartS": 0.5, "axis": axis_str},
    ))
    cfg = _make_noisy_config()
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.gyro_stuck_fault.axis == axis_int


def test_apply_sensor_faults_attaches_imu_saturate():
    sensors = _sensors_with_faults(SensorFaultInjection(
        imuSaturate={"tStartS": 1.0, "tEndS": 2.0},
    ))
    cfg = _make_noisy_config()
    assert cfg.imu_saturate_fault is None
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.imu_saturate_fault is not None
    assert cfg.imu_saturate_fault.t_start_s == pytest.approx(1.0)
    assert cfg.imu_saturate_fault.t_end_s == pytest.approx(2.0)
    # Defaults from the C++ struct survive the round trip.
    assert cfg.imu_saturate_fault.accel_max_m_s2 == pytest.approx(100.0)
    assert cfg.imu_saturate_fault.gyro_max_rad_s == pytest.approx(50.0)


def test_apply_sensor_faults_attaches_gps_dropout():
    sensors = _sensors_with_faults(SensorFaultInjection(
        gpsDropout={"tStartS": 0.5, "tEndS": 1.5},
    ))
    cfg = _make_noisy_config()
    assert cfg.gps_dropout_fault is None
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.gps_dropout_fault is not None
    assert cfg.gps_dropout_fault.t_start_s == pytest.approx(0.5)
    assert cfg.gps_dropout_fault.t_end_s == pytest.approx(1.5)


def test_apply_sensor_faults_attaches_mag_anomaly():
    sensors = _sensors_with_faults(SensorFaultInjection(
        magAnomaly={"tStartS": 2.0, "magnitudeDeg": 10.0},
    ))
    cfg = _make_noisy_config()
    assert cfg.mag_anomaly_fault is None
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.mag_anomaly_fault is not None
    assert cfg.mag_anomaly_fault.t_start_s == pytest.approx(2.0)
    assert cfg.mag_anomaly_fault.magnitude_deg == pytest.approx(10.0)


def test_apply_sensor_faults_attaches_baro_drift():
    """J-FAULT.1.7 (Phase 1, taxonomy A.7, 2026-06-06) — verify the
    Pydantic → pybind translation for the new BaroDriftFault. All 3
    fields round-trip: t_start_s + 2 drift rates. The Pydantic
    validator requires at least one non-zero rate (Rule #13 mirror).
    SCOPE NOTE: the field round-trips through pybind onto
    NoisyTruthConfig.baro_drift_fault but NoisyTruthNavigation does
    NOT yet read it (J-R7.9.6 wires BaroModel). This test pins the
    wire round-trip + the resolver branch so the data is in place
    when the model wiring lands."""
    sensors = _sensors_with_faults(SensorFaultInjection(
        baroDrift={
            "tStartS": 1.5,
            "pressureDriftPaPerS": 10.0,
            "altitudeDriftMPerS": 0.5,
        },
    ))
    cfg = _make_noisy_config()
    assert cfg.baro_drift_fault is None
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.baro_drift_fault is not None
    bd = cfg.baro_drift_fault
    assert bd.t_start_s == pytest.approx(1.5)
    assert bd.pressure_drift_pa_per_s == pytest.approx(10.0)
    assert bd.altitude_drift_m_per_s == pytest.approx(0.5)


def test_baro_drift_pydantic_rejects_all_zero_rates():
    """J-FAULT.1.7 — the _FaultBaroDrift validator requires at least
    one non-zero drift rate (all-zero is a no-op; fail loud at the
    Pydantic boundary — Rule #13 mirror, same idiom as
    _FaultImuBiasWalk + _FaultGpsPositionJump)."""
    from pydantic import ValidationError
    from m13_py.server.gnc_config import _FaultBaroDrift

    with pytest.raises(ValidationError, match="non-zero drift rate"):
        _FaultBaroDrift(
            tStartS=2.0,
            pressureDriftPaPerS=0.0,
            altitudeDriftMPerS=0.0,
        )


def test_apply_sensor_faults_attaches_pitot_blocked():
    """J-FAULT.1.8 (Phase 1, taxonomy A.8, 2026-06-06) — verify the
    Pydantic → pybind translation for the new PitotBlockedFault.
    Both fields round-trip: t_start_s + blocked_pressure_pa. SCOPE
    NOTE: same as baro_drift — wire round-trip + resolver branch
    verified, but NoisyTruthNavigation doesn't yet consume the
    field (J-R7.9.6 wires PitotModel)."""
    sensors = _sensors_with_faults(SensorFaultInjection(
        pitotBlocked={
            "tStartS": 3.0,
            "blockedPressurePa": 500.0,  # partial blockage (non-zero residual)
        },
    ))
    cfg = _make_noisy_config()
    assert cfg.pitot_blocked_fault is None
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.pitot_blocked_fault is not None
    pb = cfg.pitot_blocked_fault
    assert pb.t_start_s == pytest.approx(3.0)
    assert pb.blocked_pressure_pa == pytest.approx(500.0)


def test_pitot_blocked_accepts_zero_pressure_as_total_blockage():
    """J-FAULT.1.8 — UNLIKE the other 4 sensor faults that have
    _at_least_one_*_nonzero validators, _FaultPitotBlocked ACCEPTS
    blocked_pressure_pa=0 because that's the canonical "total
    blockage" case (the pitot can't sense ram pressure, the diff-
    pressure transducer reads zero — the operator-typical
    scenario). Only t_start_s<0 is rejected."""
    from m13_py.server.gnc_config import _FaultPitotBlocked

    # 0 Pa is valid (total blockage)
    f = _FaultPitotBlocked(tStartS=1.0, blockedPressurePa=0.0)
    assert f.blocked_pressure_pa == 0.0

    # Default value (blockedPressurePa omitted) also defaults to 0
    f2 = _FaultPitotBlocked(tStartS=2.0)
    assert f2.blocked_pressure_pa == 0.0


def test_apply_sensor_faults_attaches_gps_position_jump():
    """J-FAULT.1.6 (Phase 1, taxonomy A.6, 2026-06-06) — verify the
    Pydantic → pybind translation for the new GPS position-jump fault.
    All 4 fields round-trip: t_start_s + 3 NED deltas. The Pydantic
    validator requires at least one non-zero offset (Rule #13 mirror
    — fail loud on no-op block at the boundary), so this fixture
    sets all three to non-zero distinct values."""
    sensors = _sensors_with_faults(SensorFaultInjection(
        gpsPositionJump={
            "tStartS": 2.0,
            "deltaNM": 50.0,
            "deltaEM": -30.0,
            "deltaDM": 10.0,
        },
    ))
    cfg = _make_noisy_config()
    assert cfg.gps_position_jump_fault is None
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.gps_position_jump_fault is not None
    j = cfg.gps_position_jump_fault
    assert j.t_start_s == pytest.approx(2.0)
    assert j.delta_n_m == pytest.approx(50.0)
    assert j.delta_e_m == pytest.approx(-30.0)
    assert j.delta_d_m == pytest.approx(10.0)


def test_gps_position_jump_pydantic_rejects_all_zero_offsets():
    """J-FAULT.1.6 — the _FaultGpsPositionJump validator requires at
    least one non-zero NED offset (all-zero is a no-op; fail loud
    at the Pydantic boundary rather than silently dropping the
    fault — Rule #13 mirror, same idiom as _FaultImuBiasWalk)."""
    from pydantic import ValidationError
    from m13_py.server.gnc_config import _FaultGpsPositionJump

    with pytest.raises(ValidationError, match="non-zero NED offset"):
        _FaultGpsPositionJump(
            tStartS=1.5,
            deltaNM=0.0,
            deltaEM=0.0,
            deltaDM=0.0,
        )


def test_apply_sensor_faults_attaches_imu_bias_walk():
    """J-FAULT.1.5 (Phase 1, taxonomy A.5, 2026-06-06) — verify the
    Pydantic → pybind translation for the new bias-walk fault. All 7
    fields round-trip: t_start_s + 6 per-axis drift rates (3 accel
    m/s²/s + 3 gyro rad/s/s). The Pydantic validator requires at
    least one non-zero rate (the all-zero config is a no-op + we
    fail loud at the boundary), so this fixture sets a single axis."""
    sensors = _sensors_with_faults(SensorFaultInjection(
        imuBiasWalk={
            "tStartS": 1.5,
            "accelDriftXMS2PerS": 0.05,
            "accelDriftYMS2PerS": -0.10,
            "accelDriftZMS2PerS": 0.20,
            "gyroDriftXRadSPerS": 0.001,
            "gyroDriftYRadSPerS": -0.002,
            "gyroDriftZRadSPerS": 0.003,
        },
    ))
    cfg = _make_noisy_config()
    assert cfg.imu_bias_walk_fault is None
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.imu_bias_walk_fault is not None
    bw = cfg.imu_bias_walk_fault
    assert bw.t_start_s == pytest.approx(1.5)
    assert bw.accel_drift_x_m_s2_per_s == pytest.approx(0.05)
    assert bw.accel_drift_y_m_s2_per_s == pytest.approx(-0.10)
    assert bw.accel_drift_z_m_s2_per_s == pytest.approx(0.20)
    assert bw.gyro_drift_x_rad_s_per_s == pytest.approx(0.001)
    assert bw.gyro_drift_y_rad_s_per_s == pytest.approx(-0.002)
    assert bw.gyro_drift_z_rad_s_per_s == pytest.approx(0.003)


def test_imu_bias_walk_pydantic_rejects_all_zero_rates():
    """J-FAULT.1.5 — the _FaultImuBiasWalk validator requires at least
    one non-zero drift rate (all-zero is a no-op; fail loud at the
    Pydantic boundary rather than silently dropping the fault — Rule
    #13 mirror)."""
    from pydantic import ValidationError
    from m13_py.server.gnc_config import _FaultImuBiasWalk

    with pytest.raises(ValidationError, match="non-zero drift rate"):
        _FaultImuBiasWalk(
            tStartS=2.0,
            accelDriftXMS2PerS=0.0,
            accelDriftYMS2PerS=0.0,
            accelDriftZMS2PerS=0.0,
            gyroDriftXRadSPerS=0.0,
            gyroDriftYRadSPerS=0.0,
            gyroDriftZRadSPerS=0.0,
        )


def test_apply_sensor_faults_no_op_when_faults_is_none():
    """The default wizard payload ships faults=None ⇒ NoisyTruthConfig
    fault fields stay at std::nullopt (None on the Python side). Rule
    #20 bit-exact: no observable change for the legacy live path."""
    sensors = _sensors_with_faults(None)
    cfg = _make_noisy_config()
    apply_sensor_faults_to_noisy_config(cfg, sensors)
    assert cfg.gyro_stuck_fault is None
    assert cfg.imu_saturate_fault is None
    assert cfg.gps_dropout_fault is None
    assert cfg.mag_anomaly_fault is None
    # J-FAULT.1.5 — also verify the new field defaults to None.
    assert cfg.imu_bias_walk_fault is None
    # J-FAULT.1.6 — also verify the new GPS position-jump field defaults to None.
    assert cfg.gps_position_jump_fault is None
    # J-FAULT.1.7 — also verify the new baro_drift field defaults to None.
    assert cfg.baro_drift_fault is None
    # J-FAULT.1.8 — also verify the new pitot_blocked field defaults to None.
    assert cfg.pitot_blocked_fault is None


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_sensor_faults_reject_non_finite_unbounded_values(bad):
    """The shared SensorsConfig boundary must catch non-finite values even
    when an individual sub-model field has no explicit upper/lower bound."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="must be finite"):
        _sensors_with_faults(SensorFaultInjection(
            magAnomaly={"tStartS": 0.0, "magnitudeDeg": bad},
        ))


def test_fault_targeting_globally_disabled_sensor_is_rejected():
    """A configured GPS fault cannot influence a suite whose GPS is off in
    every phase; accepting it would be a silent contradictory no-op."""
    from pydantic import ValidationError

    phases = _phases_all()
    for row in phases.values():
        row["gps"] = False
    with pytest.raises(ValidationError, match="disabled in every phase"):
        SensorsConfig(
            mode="ideal",
            perPhase=phases,
            noiseMultipliers=_multipliers_unit(),
            faults=SensorFaultInjection(
                gpsDropout={"tStartS": 0.5, "tEndS": 1.5},
            ),
        )


def test_contradictory_imu_fault_order_is_deterministic_and_physical():
    """Bias-walk + stuck + saturation may overlap deliberately.  The analog
    bias is applied first, stuck latches that biased sample, and the ADC range
    clips last.  Replaying the same sequence is bit-exact."""
    faults = SensorFaultInjection(
        gyroStuck={"tStartS": 1.0, "axis": "x"},
        imuSaturate={"tStartS": 0.0, "tEndS": 3.0},
        imuBiasWalk={"tStartS": 0.0, "gyroDriftXRadSPerS": 0.5},
    )

    def replay():
        cfg = _make_noisy_config()
        for attr in (
            "sig_accel_bias_x", "sig_accel_bias_y", "sig_accel_bias_z",
            "sig_gyro_bias_x", "sig_gyro_bias_y", "sig_gyro_bias_z",
            "sig_accel_noise", "sig_gyro_noise", "sig_pos_noise",
            "sig_vel_noise", "sig_quat_noise",
        ):
            setattr(cfg, attr, 0.0)
        apply_sensor_faults_to_noisy_config(cfg, _sensors_with_faults(faults))
        nav = _make_imu_model_with(cfg)
        return [
            float(nav.update(t, _make_sim_snapshot(omega=(gx, 0.0, 0.0))).omega_body[0])
            for t, gx in ((0.5, 1.0), (1.0, 2.0), (2.0, 10.0), (4.0, -8.0))
        ]

    first = replay()
    second = replay()
    assert first == second
    assert first == pytest.approx([1.25, 2.5, 2.5, 2.5])


@pytest.mark.parametrize("mask", range(64))
def test_all_core_sensor_fault_combinations_remain_finite_and_deterministic(mask):
    """Exhaust the 2^6 overlap matrix for the live IMU/GPS/mag faults.

    This intentionally includes apparently contradictory pairs such as GPS
    jump+dropout and IMU stuck+saturate+bias-walk.  They are valid fault-stack
    experiments; each must remain finite and replay deterministically.
    """
    templates = (
        ("gyroStuck", {"tStartS": 0.5, "axis": "z"}),
        ("gpsDropout", {"tStartS": 0.5, "tEndS": 1.5}),
        ("magAnomaly", {"tStartS": 0.5, "magnitudeDeg": -179.0}),
        ("imuSaturate", {"tStartS": 0.25, "tEndS": 1.75}),
        ("imuBiasWalk", {"tStartS": 0.0, "accelDriftYMS2PerS": -0.5}),
        ("gpsPositionJump", {
            "tStartS": 0.5, "deltaNM": 1.0e6,
            "deltaEM": -1.0e6, "deltaDM": 1.0e6,
        }),
    )
    selected = {
        name: payload for bit, (name, payload) in enumerate(templates)
        if mask & (1 << bit)
    }

    def replay():
        sensors = _sensors_with_faults(
            SensorFaultInjection.model_validate(selected) if selected else None
        )
        cfg = _make_noisy_config()
        apply_sensor_faults_to_noisy_config(cfg, sensors)
        nav = _make_imu_model_with(cfg)
        out = []
        for index, t in enumerate((0.0, 0.5, 1.0, 2.0)):
            state = nav.update(
                t,
                _make_sim_snapshot(
                    quat=(1.0, 0.0, 0.0, 0.0),
                    omega=(100.0 + index, -100.0, 75.0),
                    accel=(250.0, -250.0 - index, 125.0),
                ),
            )
            row = np.concatenate((
                np.asarray(state.pos_ned), np.asarray(state.vel_ned),
                np.asarray(state.quat), np.asarray(state.omega_body),
                np.asarray(state.accel_body),
            ))
            assert np.all(np.isfinite(row)), f"mask={mask} t={t} row={row}"
            out.append(row)
        return out

    first = replay()
    second = replay()
    for a, b in zip(first, second):
        np.testing.assert_array_equal(a, b)


# ---------------------------------------------------------------------------
# 2. Functional behaviour via NoisyTruthNavigation — gyro stuck
# ---------------------------------------------------------------------------


def _make_sim_snapshot(
    *,
    quat=(1.0, 0.0, 0.0, 0.0),
    omega=(0.0, 0.0, 0.0),
    accel=(0.0, 0.0, 9.81),
) -> Any:
    # `SimSnapshot` vector fields are pybind-bound as numpy ndarrays
    # (Eigen ↔ NumPy zero-copy on assignment). The pre-J-PAGE32 test
    # version assumed a `StoredVec*` constructor was exposed under
    # `m13_py.gnc` — it isn't (only `NoisyTruthConfig.gps_lever_arm_body_m`
    # carries a `StoredVec3` literal type, and that field is still set via
    # numpy in practice). `np.array([...])` is the canonical Python →
    # Eigen vector path the rest of the suite uses (see e.g.
    # `tests/test_ekf15_*.py` `s.position = np.array(...)`).
    s = m13_py.gnc.SimSnapshot()
    s.angular_velocity = np.array(omega, dtype=float)
    s.quaternion = np.array(quat, dtype=float)
    s.accel_body = np.array(accel, dtype=float)
    s.has_accel_body = True
    return s


def test_gyro_stuck_freezes_named_axis_after_t_start():
    """Build a noisy-truth nav with all sigmas zero + a Y-axis gyro_stuck
    fault at t=1.0. Drive the truth gyro with varying values and assert
    the corrupted reading freezes at the value first observed at t_start."""
    cfg = _make_noisy_config()
    # Zero all noise + bias so corrupted = truth (post-fault layer).
    for attr in (
        "sig_accel_bias_x", "sig_accel_bias_y", "sig_accel_bias_z",
        "sig_gyro_bias_x", "sig_gyro_bias_y", "sig_gyro_bias_z",
        "sig_accel_noise", "sig_gyro_noise",
        "sig_pos_noise", "sig_vel_noise", "sig_quat_noise",
    ):
        setattr(cfg, attr, 0.0)
    # Disable the long-range and quat-noise quirks that could otherwise
    # mask the fault behaviour.
    cfg.gps_update_hz = 0.0  # every-tick GPS sample (we ignore GPS here)

    # Inject the fault directly via the pybind binding.
    f = m13_py.gnc.ImuGyroStuckFault()
    f.t_start_s = 1.0
    f.axis = 1  # Y
    cfg.gyro_stuck_fault = f

    nav = _make_imu_model_with(cfg)

    # Helper: run a single nav.update() and return the gyro reading.
    def gyro_at(t: float, gy: float):
        snap = _make_sim_snapshot(omega=(0.1, gy, -0.2))
        ns = nav.update(t, snap)
        return ns.omega_body

    # Before t_start: identity Y.
    pre = gyro_at(0.5, 5.0)
    assert pre[0] == pytest.approx(0.1)
    assert pre[1] == pytest.approx(5.0)
    assert pre[2] == pytest.approx(-0.2)

    # At t_start: latch to 7.0.
    at_start = gyro_at(1.0, 7.0)
    assert at_start[1] == pytest.approx(7.0)

    # After t_start: Y frozen at 7.0 even as truth gyro Y changes.
    post1 = gyro_at(1.5, 99.0)
    assert post1[0] == pytest.approx(0.1)
    assert post1[1] == pytest.approx(7.0)
    assert post1[2] == pytest.approx(-0.2)
    post2 = gyro_at(2.5, -3.0)
    assert post2[1] == pytest.approx(7.0)


# ---------------------------------------------------------------------------
# 3. IMU saturation — within window the reading clamps to the envelope
# ---------------------------------------------------------------------------


def test_imu_saturate_clamps_accel_gyro_in_window():
    cfg = _make_noisy_config()
    for attr in (
        "sig_accel_bias_x", "sig_accel_bias_y", "sig_accel_bias_z",
        "sig_gyro_bias_x", "sig_gyro_bias_y", "sig_gyro_bias_z",
        "sig_accel_noise", "sig_gyro_noise",
        "sig_pos_noise", "sig_vel_noise", "sig_quat_noise",
    ):
        setattr(cfg, attr, 0.0)
    cfg.gps_update_hz = 0.0

    f = m13_py.gnc.ImuSaturateFault()
    f.t_start_s = 1.0
    f.t_end_s = 2.0
    # Defaults: accel_max=100, gyro_max=50.
    cfg.imu_saturate_fault = f

    nav = _make_imu_model_with(cfg)

    def step(t: float, gx: float, ay: float):
        snap = _make_sim_snapshot(
            omega=(gx, 0.0, 0.0),
            accel=(0.0, ay, 0.0),
        )
        return nav.update(t, snap)

    # Before the window: huge values pass through.
    pre = step(0.5, gx=200.0, ay=-300.0)
    assert pre.omega_body[0] == pytest.approx(200.0)
    assert pre.accel_body[1] == pytest.approx(-300.0)

    # Inside the window: clamp to ±50 (gyro) / ±100 (accel).
    inside = step(1.5, gx=200.0, ay=-300.0)
    assert inside.omega_body[0] == pytest.approx(50.0)
    assert inside.accel_body[1] == pytest.approx(-100.0)

    # After the window: identity pass-through again.
    post = step(2.5, gx=200.0, ay=-300.0)
    assert post.omega_body[0] == pytest.approx(200.0)
    assert post.accel_body[1] == pytest.approx(-300.0)


# ---------------------------------------------------------------------------
# 4. Mag anomaly — yaw bias after t_start
# ---------------------------------------------------------------------------


def test_mag_anomaly_adds_constant_heading_bias_after_t_start():
    cfg = _make_noisy_config()
    # Zero quat noise so the legacy mag pipeline is identity.
    cfg.sig_quat_noise = 0.0

    f = m13_py.gnc.MagAnomalyFault()
    f.t_start_s = 1.0
    f.magnitude_deg = 10.0
    cfg.mag_anomaly_fault = f

    nav = _make_imu_model_with(cfg)

    # Identity attitude (quat = [1, 0, 0, 0]).
    snap = _make_sim_snapshot(quat=(1.0, 0.0, 0.0, 0.0))

    # Before fault: output ≈ identity.
    pre = nav.update(0.5, snap)
    assert pre.quat[0] == pytest.approx(1.0, abs=1e-9)
    assert pre.quat[3] == pytest.approx(0.0, abs=1e-9)

    # After fault: pure yaw of 10° = [cos(5°), 0, 0, sin(5°)].
    half = math.radians(10.0) * 0.5
    post = nav.update(1.5, snap)
    assert post.quat[0] == pytest.approx(math.cos(half), abs=1e-9)
    assert post.quat[1] == pytest.approx(0.0, abs=1e-9)
    assert post.quat[2] == pytest.approx(0.0, abs=1e-9)
    assert post.quat[3] == pytest.approx(math.sin(half), abs=1e-9)


# ---------------------------------------------------------------------------
# 5. Validator envelope (Rule #32) — populated faults accepted, out-of-
#    envelope rejected loud (Rule #13)
# ---------------------------------------------------------------------------


def test_validator_accepts_populated_faults_block():
    """Pre-session: this returned a ValueError from _reject_unwired_faults
    with HTTP 422. Post-session: it accepts the block because the backend
    layer is wired."""
    cfg = _sensors_with_faults(SensorFaultInjection(
        gyroStuck={"tStartS": 1.5, "axis": "y"},
        gpsDropout={"tStartS": 0.5, "tEndS": 1.5},
        magAnomaly={"tStartS": 2.0, "magnitudeDeg": 12.0},
        imuSaturate={"tStartS": 0.0, "tEndS": 3.0},
    ))
    # No exception means the validator accepted the block (otherwise
    # SensorsConfig() would raise ValidationError).
    assert cfg.faults is not None
    assert cfg.faults.gyro_stuck is not None
    assert cfg.faults.gps_dropout is not None
    assert cfg.faults.mag_anomaly is not None
    assert cfg.faults.imu_saturate is not None


def test_validator_rejects_mag_anomaly_over_180_degrees():
    """Rule #32 envelope check: |magnitude_deg| > 180 is meaningless
    physically (wraps around to 360-magnitude). Reject loud (Rule #13)."""
    with pytest.raises(Exception) as excinfo:
        _sensors_with_faults(SensorFaultInjection(
            magAnomaly={"tStartS": 1.0, "magnitudeDeg": 360.0},
        ))
    # Pydantic wraps the ValueError — the message should still reference
    # the envelope constraint.
    msg = str(excinfo.value).lower()
    assert "180" in msg or "envelope" in msg


def test_validator_rejects_inverted_window():
    """The per-sub-fault _window_valid validator (existing pre-session)
    still catches inverted windows. Locks the contract that the new
    envelope check did not regress it."""
    with pytest.raises(Exception):
        _sensors_with_faults(SensorFaultInjection(
            imuSaturate={"tStartS": 2.0, "tEndS": 1.0},
        ))


def test_validator_none_faults_remains_no_op():
    """The default wizard payload (faults=None) must still pass the
    new envelope validator without complaint."""
    cfg = _sensors_with_faults(None)
    assert cfg.faults is None


# ---------------------------------------------------------------------------
# 6. Wire-level FastAPI TestClient — Rule #14 cross-boundary parity
# ---------------------------------------------------------------------------


def _build_client() -> TestClient:
    return TestClient(create_app())


def _baseline_request_with_faults(faults: Dict[str, Any] | None) -> Dict[str, Any]:
    """A short ballistic request that exercises the noisy-truth nav path
    (the only place the fault layer takes effect today)."""
    sensors: Dict[str, Any] = {
        "mode": "ideal",
        "perPhase": {
            "boost":    {"imu": True, "gps": True, "baro": True, "mag": True},
            "coast":    {"imu": True, "gps": True, "baro": True, "mag": True},
            "terminal": {"imu": True, "gps": True, "baro": True, "mag": True},
        },
        "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0},
    }
    if faults is not None:
        sensors["faults"] = faults
    return {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 0.2,  # short — we care about the contract, not the trajectory
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
        "sensors": sensors,
    }


def test_wire_post_runs_accepts_populated_faults_block():
    """Pre-session: HTTP 422 with `_reject_unwired_faults` error.
    Post-session: HTTP 200 with a real run that honours the faults
    (the backend layer is wired)."""
    client = _build_client()
    payload = _baseline_request_with_faults({
        "gyroStuck": {"tStartS": 0.1, "axis": "y"},
    })
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.text[:500]}"


def test_wire_post_runs_rejects_mag_anomaly_over_envelope():
    """Rule #32 envelope check propagates through the wire — magnitude
    over 180° → HTTP 422. Operator sees the envelope, not silent acceptance."""
    client = _build_client()
    payload = _baseline_request_with_faults({
        "magAnomaly": {"tStartS": 0.1, "magnitudeDeg": 360.0},
    })
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422
    # Message should reference the envelope constraint.
    body = resp.json()
    assert "180" in str(body).lower() or "envelope" in str(body).lower()


def test_wire_post_runs_rejects_inverted_window():
    """Per-sub-fault _window_valid (existing) still catches inverted
    windows via the wire path."""
    client = _build_client()
    payload = _baseline_request_with_faults({
        "imuSaturate": {"tStartS": 2.0, "tEndS": 1.0},
    })
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


def test_wire_post_runs_accepts_null_faults():
    """The default wizard payload (faults=None) must still produce a 200
    — Rule #20 bit-exact for the live path."""
    client = _build_client()
    payload = _baseline_request_with_faults(None)
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200
