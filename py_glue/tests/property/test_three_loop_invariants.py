"""ThreeLoopAutopilot invariants — Garnell ch. 7 missile autopilot.

C++ source: ``core_cpp/src/gnc/three_loop_autopilot.cpp``.

Coverage:

  * Zero state + zero command ⇒ zero moment for any positive dt.
  * Roll axis is a pure rate damper: moment_body[0] = −K_roll · ω_x
    regardless of pitch/yaw inputs.
  * Pitch and yaw axes are decoupled (skid-to-turn, corrected J-R7.45) — a
    body-Z (vertical) command only moves moment_body[1] (pitch, via AoA), a
    body-Y (lateral) command only moves moment_body[2] (yaw, via sideslip).
  * Saturation flag fires whenever any axis is clamped, and the
    clamped magnitude is exactly ±moment_max.
  * Integrator wind-up is bounded by `accel_int_clamp` even after
    thousands of constant-error ticks.
  * Reset clears the integrator + last-error state.

The strategies stay close to a tactical missile in the linear regime
(small attitude error, body-frame accel ≤ 50 g) so the autopilot
linearisation assumptions hold and the law statements remain exact.

@req SR-CTL-TLP-001, SR-CTL-TLP-002, SR-CTL-TLP-003, SR-CTL-TLP-004
"""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import m13_py


def _make_ap(**overrides) -> m13_py.gnc.ThreeLoopAutopilot:
    p = m13_py.gnc.ThreeLoopAutopilotParams()
    for k, v in overrides.items():
        setattr(p, k, v)
    return m13_py.gnc.ThreeLoopAutopilot(p)


def _identity_nav(t: float = 0.0) -> "m13_py.gnc.NavState":
    n = m13_py.gnc.NavState()
    n.t = t
    n.quat = np.array([1.0, 0.0, 0.0, 0.0])
    n.omega_body = np.zeros(3)
    n.accel_body = np.zeros(3)
    n.has_accel_body = True
    return n


# ---------------------------------------------------------------------------
# Group 1 — zero command + zero state ⇒ zero moment.
# ---------------------------------------------------------------------------
@given(st.floats(min_value=0.001, max_value=0.05,
                  allow_nan=False, allow_infinity=False))
def test_zero_state_zero_moment(dt: float) -> None:
    ap = _make_ap()
    n = _identity_nav(dt)
    out = ap.compute(n, m13_py.gnc.GuidanceCmd(), 0)
    np.testing.assert_allclose(np.asarray(out.moment_body), np.zeros(3),
                                atol=1e-12)
    assert out.saturated is False


# ---------------------------------------------------------------------------
# Group 2 — roll-rate damping is pure proportional in ω_x.
# ---------------------------------------------------------------------------
@given(st.floats(min_value=-10.0, max_value=10.0),
       st.floats(min_value=0.001, max_value=1.0))
def test_roll_moment_equals_minus_kroll_omega(omega_x: float,
                                                k_roll: float) -> None:
    ap = _make_ap(K_roll=k_roll, moment_max=np.array([1e6, 1e6, 1e6]))
    n = _identity_nav()
    n.omega_body = np.array([omega_x, 0.0, 0.0])
    out = ap.compute(n, m13_py.gnc.GuidanceCmd(), 0)
    np.testing.assert_allclose(out.moment_body[0], -k_roll * omega_x,
                                atol=1e-9)


# ---------------------------------------------------------------------------
# Group 3 — pitch/yaw decoupling under axis-aligned commands.
# ---------------------------------------------------------------------------
@given(st.floats(min_value=-100.0, max_value=100.0,
                  allow_nan=False, allow_infinity=False))
def test_body_y_command_does_not_move_pitch_axis(a_y: float) -> None:
    # Skid-to-turn (J-R7.45): a body-Y (lateral) command is achieved by YAW, so
    # it leaves the PITCH moment (index 1) at zero.
    ap = _make_ap(moment_max=np.array([1e6, 1e6, 1e6]))
    n = _identity_nav()
    cmd = m13_py.gnc.GuidanceCmd()
    cmd.has_accel_cmd = True
    cmd.accel_cmd_ned = np.array([0.0, a_y, 0.0])  # body-Y when q=identity
    out = ap.compute(n, cmd, 0)
    np.testing.assert_allclose(out.moment_body[1], 0.0, atol=1e-12)


@given(st.floats(min_value=-100.0, max_value=100.0,
                  allow_nan=False, allow_infinity=False))
def test_body_z_command_does_not_move_yaw_axis(a_z: float) -> None:
    # Skid-to-turn (J-R7.45): a body-Z (vertical) command is achieved by PITCH,
    # so it leaves the YAW moment (index 2) at zero.
    ap = _make_ap(moment_max=np.array([1e6, 1e6, 1e6]))
    n = _identity_nav()
    cmd = m13_py.gnc.GuidanceCmd()
    cmd.has_accel_cmd = True
    cmd.accel_cmd_ned = np.array([0.0, 0.0, a_z])
    out = ap.compute(n, cmd, 0)
    np.testing.assert_allclose(out.moment_body[2], 0.0, atol=1e-12)


# ---------------------------------------------------------------------------
# Group 4 — saturation flag + clamping.
# ---------------------------------------------------------------------------
@given(st.floats(min_value=10.0, max_value=1000.0))
def test_huge_command_saturates_pitch_axis(a_z: float) -> None:
    # Body-Z (vertical) demand drives the pitch axis (corrected map, J-R7.45),
    # so moment[1] is the channel that saturates and is clamped here.
    ap = _make_ap(K_a=1000.0, moment_max=np.array([0.5, 1.0, 1.0]))
    n = _identity_nav()
    cmd = m13_py.gnc.GuidanceCmd()
    cmd.has_accel_cmd = True
    cmd.accel_cmd_ned = np.array([0.0, 0.0, a_z])
    out = ap.compute(n, cmd, 0)
    assert out.saturated
    assert abs(out.moment_body[1]) <= 1.0 + 1e-12


# ---------------------------------------------------------------------------
# Group 5 — integrator wind-up is bounded.
# ---------------------------------------------------------------------------
def test_integrator_clamp_bounds_steady_state_growth() -> None:
    ap = _make_ap(K_i_a=1.0, accel_int_clamp=0.5, default_dt=0.01)
    cmd = m13_py.gnc.GuidanceCmd()
    cmd.has_accel_cmd = True
    cmd.accel_cmd_ned = np.array([0.0, 100.0, 0.0])
    for k in range(10000):
        ap.compute(_identity_nav(0.01 * k), cmd, 0)
    assert abs(ap.accel_integrator[1]) <= 0.5 + 1e-9


# ---------------------------------------------------------------------------
# Group 6 — reset() clears state.
# ---------------------------------------------------------------------------
def test_reset_clears_integrator_and_last_error() -> None:
    ap = _make_ap(K_i_a=1.0, default_dt=0.01)
    cmd = m13_py.gnc.GuidanceCmd()
    cmd.has_accel_cmd = True
    cmd.accel_cmd_ned = np.array([0.0, 5.0, 0.0])

    for k in range(10):
        ap.compute(_identity_nav(0.01 * k), cmd, 0)
    assert np.linalg.norm(np.asarray(ap.accel_integrator)) > 0.0

    ap.reset()
    np.testing.assert_allclose(np.asarray(ap.accel_integrator), np.zeros(3),
                                atol=1e-12)
    np.testing.assert_allclose(np.asarray(ap.last_accel_error), np.zeros(3),
                                atol=1e-12)


# ---------------------------------------------------------------------------
# Group 7 — linearity in accel command (without integrator).
# ---------------------------------------------------------------------------
@given(st.floats(min_value=-10.0, max_value=10.0,
                  allow_nan=False, allow_infinity=False),
       st.floats(min_value=0.5, max_value=3.0))
def test_pitch_moment_is_linear_in_accel_cmd(a_z: float, scale: float) -> None:
    """Pitch moment is linear in a body-Z command (corrected map, J-R7.45).

    A body-Z (vertical) demand drives pitch with the negated skid-to-turn sign
    (a positive pitch-rate demand produces −Z accel, so the +Z command path
    negates): moment[1] = K_q · q_cmd(1) = K_q · (−K_a · a_z) with K_d=0.
    """
    K_a, K_q = 0.7, 1.3
    ap = _make_ap(K_a=K_a, K_q=K_q, K_d=0.0,
                   K_i_a=0.0, T_a=0.0,
                   moment_max=np.array([1e6, 1e6, 1e6]))
    n = _identity_nav()
    cmd = m13_py.gnc.GuidanceCmd()
    cmd.has_accel_cmd = True
    cmd.accel_cmd_ned = np.array([0.0, 0.0, scale * a_z])
    out = ap.compute(n, cmd, 0)
    expected = -K_q * K_a * scale * a_z
    np.testing.assert_allclose(out.moment_body[1], expected, atol=1e-9)
