"""J-SENSOR-CALIB-WIRE — differential influence tests (Rule #99 / Rule #59)
for the GPS/Mag calibration knobs.

The companion ``test_sensor_calibration_wire.py`` proves the operator field
REACHES the C++ ``NoisyTruthConfig``. This file proves the field MOVES a real
navigation observable — the behavioural half of Rule #99 (no silent backdoor).

Observable = the ``NoisyTruthNavigation`` passthrough NavState output:
  * GPS lever-arm / latency  → NavState.pos_ned  (position estimate)
  * Mag soft-iron / hard-iron→ NavState.quat     (heading estimate)

The backend is stepped once with a truth snapshot that has non-zero velocity
(so latency lags), non-zero body rates (so the lever arm sweeps), and a 30°
yaw (so the heading distortion is observable). All noise sigmas are zeroed so
the delta is the pure, deterministic calibration effect.

Rule #59 — each knob carries ≥5 cases: default-noop, influence, isolation,
determinism, dose-response.

@req SR-SNS-GPS-LATENCY-001  @req SR-SNS-RESOLVER-001  (DAL B)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

try:
    import m13_py  # noqa: E402

    _g = m13_py.gnc
    _g.NoisyTruthConfig()
    _has_gnc_binding = True
except (ImportError, AttributeError):
    _has_gnc_binding = False

pytestmark = pytest.mark.skipif(
    not _has_gnc_binding,
    reason="m13_py.gnc C++ binding unavailable",
)

# Differential thresholds: perturbations chosen well above float noise.
_POS_EPS = 1.0e-3   # metres
_QUAT_EPS = 1.0e-4  # unit-quaternion distance


def _make_snapshot():
    g = _g
    s = g.SimSnapshot()
    s.position = [1000.0, 500.0, -2000.0]
    s.velocity = [200.0, 50.0, -100.0]  # non-zero → latency lag is visible
    yaw = math.radians(30.0)
    s.quaternion = [math.cos(yaw / 2.0), 0.0, 0.0, math.sin(yaw / 2.0)]
    s.angular_velocity = [0.5, 0.3, 0.8]  # non-zero → lever arm sweeps
    s.mass = 50.0
    return s


def _zeroed_config():
    """A NoisyTruthConfig with every noise/bias sigma forced to zero so the
    only thing that can move the output is the calibration knob under test."""
    cfg = _g.NoisyTruthConfig()
    cfg.seed = 4242
    for name in (
        "sig_pos_noise", "sig_vel_noise", "sig_accel_noise", "sig_gyro_noise",
        "sig_accel_bias_x", "sig_accel_bias_y", "sig_accel_bias_z",
        "sig_gyro_bias_x", "sig_gyro_bias_y", "sig_gyro_bias_z",
        "mag_field_noise_nt", "sig_quat_noise",
    ):
        try:
            setattr(cfg, name, 0.0)
        except AttributeError:
            pass
    return cfg


def _nav_output(mutate):
    """Build a NoisyTruthNavigation from a zeroed config (after ``mutate``),
    step it once, and return (pos_ned, quat) as plain lists."""
    cfg = _zeroed_config()
    mutate(cfg)
    nav = _g.NoisyTruthNavigation(False, cfg)
    ns = nav.update(0.0, _make_snapshot())
    return [float(v) for v in ns.pos_ned], [float(v) for v in ns.quat]


_BASE_POS, _BASE_QUAT = _nav_output(lambda c: None)


def _dpos(pos):
    return math.dist(pos, _BASE_POS)


def _dquat(quat):
    return math.dist(quat, _BASE_QUAT)


# ===========================================================================
# GPS lever-arm  (gps_lever_arm_body_m → pos_ned)
# ===========================================================================


def test_gps_lever_arm_default_is_noop():
    pos, quat = _nav_output(lambda c: setattr(c, "gps_lever_arm_body_m", [0.0, 0.0, 0.0]))
    assert _dpos(pos) == pytest.approx(0.0, abs=1e-12)


def test_gps_lever_arm_moves_position():
    pos, quat = _nav_output(lambda c: setattr(c, "gps_lever_arm_body_m", [1.5, 0.0, -0.5]))
    assert _dpos(pos) > _POS_EPS


def test_gps_lever_arm_does_not_move_heading():
    # Isolation: a lever arm perturbs GPS position, never the mag heading.
    pos, quat = _nav_output(lambda c: setattr(c, "gps_lever_arm_body_m", [1.5, 0.0, -0.5]))
    assert _dquat(quat) == pytest.approx(0.0, abs=1e-12)


def test_gps_lever_arm_is_deterministic():
    p1, _ = _nav_output(lambda c: setattr(c, "gps_lever_arm_body_m", [1.5, 0.0, -0.5]))
    p2, _ = _nav_output(lambda c: setattr(c, "gps_lever_arm_body_m", [1.5, 0.0, -0.5]))
    assert p1 == p2


def test_gps_lever_arm_dose_response():
    small, _ = _nav_output(lambda c: setattr(c, "gps_lever_arm_body_m", [0.5, 0.0, 0.0]))
    large, _ = _nav_output(lambda c: setattr(c, "gps_lever_arm_body_m", [2.0, 0.0, 0.0]))
    assert _dpos(large) > _dpos(small)


# ===========================================================================
# GPS latency  (gps_latency_s → pos_ned lag)
# ===========================================================================


def test_gps_latency_default_is_noop():
    pos, _ = _nav_output(lambda c: setattr(c, "gps_latency_s", 0.0))
    assert _dpos(pos) == pytest.approx(0.0, abs=1e-12)


def test_gps_latency_lags_position():
    pos, _ = _nav_output(lambda c: setattr(c, "gps_latency_s", 0.3))
    assert _dpos(pos) > _POS_EPS


def test_gps_latency_lag_matches_velocity_times_tau():
    # The lag is exactly v_truth · τ (deterministic, velocity unlagged).
    tau = 0.3
    pos, _ = _nav_output(lambda c: setattr(c, "gps_latency_s", tau))
    v = [200.0, 50.0, -100.0]
    expected = math.hypot(*[vi * tau for vi in v])
    assert _dpos(pos) == pytest.approx(expected, rel=1e-6)


def test_gps_latency_does_not_move_heading():
    pos, quat = _nav_output(lambda c: setattr(c, "gps_latency_s", 0.3))
    assert _dquat(quat) == pytest.approx(0.0, abs=1e-12)


def test_gps_latency_dose_response():
    small, _ = _nav_output(lambda c: setattr(c, "gps_latency_s", 0.1))
    large, _ = _nav_output(lambda c: setattr(c, "gps_latency_s", 0.5))
    assert _dpos(large) > _dpos(small)


# ===========================================================================
# Mag hard-iron  (mag_hard_iron_body_nt → quat heading)
# ===========================================================================


def test_mag_hard_iron_default_is_noop():
    _, quat = _nav_output(lambda c: setattr(c, "mag_hard_iron_body_nt", [0.0, 0.0, 0.0]))
    assert _dquat(quat) == pytest.approx(0.0, abs=1e-12)


def test_mag_hard_iron_moves_heading():
    _, quat = _nav_output(lambda c: setattr(c, "mag_hard_iron_body_nt", [5000.0, 0.0, 0.0]))
    assert _dquat(quat) > _QUAT_EPS


def test_mag_hard_iron_does_not_move_position():
    pos, quat = _nav_output(lambda c: setattr(c, "mag_hard_iron_body_nt", [5000.0, 0.0, 0.0]))
    assert _dpos(pos) == pytest.approx(0.0, abs=1e-12)


def test_mag_hard_iron_is_deterministic():
    _, q1 = _nav_output(lambda c: setattr(c, "mag_hard_iron_body_nt", [5000.0, 0.0, 0.0]))
    _, q2 = _nav_output(lambda c: setattr(c, "mag_hard_iron_body_nt", [5000.0, 0.0, 0.0]))
    assert q1 == q2


def test_mag_hard_iron_dose_response():
    _, small = _nav_output(lambda c: setattr(c, "mag_hard_iron_body_nt", [2000.0, 0.0, 0.0]))
    _, large = _nav_output(lambda c: setattr(c, "mag_hard_iron_body_nt", [8000.0, 0.0, 0.0]))
    assert _dquat(large) > _dquat(small)


# ===========================================================================
# Mag soft-iron  (mag_soft_iron_* → quat heading)
# ===========================================================================


def _set_soft(c, **kw):
    for k, v in kw.items():
        setattr(c, f"mag_soft_iron_{k}", v)


def test_mag_soft_iron_default_is_noop():
    # Identity matrix ⇒ heading unchanged (Rule #20 bit-exact skip path).
    _, quat = _nav_output(lambda c: _set_soft(c, xx=1.0, yy=1.0, zz=1.0))
    assert _dquat(quat) == pytest.approx(0.0, abs=1e-12)


def test_mag_soft_iron_offdiag_moves_heading():
    _, quat = _nav_output(lambda c: _set_soft(c, xy=0.15, yx=0.15))
    assert _dquat(quat) > _QUAT_EPS


def test_mag_soft_iron_does_not_move_position():
    pos, quat = _nav_output(lambda c: _set_soft(c, xy=0.15, yx=0.15))
    assert _dpos(pos) == pytest.approx(0.0, abs=1e-12)


def test_mag_soft_iron_is_deterministic():
    _, q1 = _nav_output(lambda c: _set_soft(c, xy=0.15, yx=0.15))
    _, q2 = _nav_output(lambda c: _set_soft(c, xy=0.15, yx=0.15))
    assert q1 == q2


def test_mag_soft_iron_dose_response():
    _, small = _nav_output(lambda c: _set_soft(c, xy=0.05, yx=0.05))
    _, large = _nav_output(lambda c: _set_soft(c, xy=0.20, yx=0.20))
    assert _dquat(large) > _dquat(small)
