"""R11-PYBIND — Parity tests for the GimbalControlLoop binding.

Companion to ``core_cpp/tests/test_gimbal_control.cpp``. Mirrors the
C++ test fixture (`make_default_control_spec`) so the integer-level
verdict cascade and the analytic LOS→(az, el) conversion are
reachable from Python.

@req SR-DSN-GIMBAL-CTRL-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

gnc = m13_py.gnc

PI = math.pi


# ---------------------------------------------------------------------------
# Fixture parity with ``core_cpp/tests/test_gimbal_control.cpp``.
# ---------------------------------------------------------------------------
def make_seeker_gimbal() -> "gnc.GimbalSpec":
    s = gnc.GimbalSpec()
    s.axis_inertia_kg_m2 = [0.005, 0.005]
    s.damping_coefficient_Nms = [0.05, 0.05]
    s.spring_constant_Nm_per_rad = [2.0, 2.0]
    s.slew_rate_max_rad_s = [5.0, 5.0]
    s.accel_max_rad_s2 = [50.0, 50.0]
    s.cross_coupling_factor = 0.0
    s.body_isolation_factor = 0.95
    s.angle_limit_rad = [PI / 2.0, PI / 3.0]
    return s


def make_default_control_spec() -> "gnc.GimbalControlSpec":
    s = gnc.GimbalControlSpec()
    s.kp_az = 100.0
    s.ki_az = 30.0
    s.kp_el = 100.0
    s.ki_el = 30.0
    s.integrator_clamp = 0.5
    s.dynamics = make_seeker_gimbal()
    return s


# ---------------------------------------------------------------------------
# 1. make_default_control_state — zero integrators, Nominal verdicts.
# ---------------------------------------------------------------------------
def test_default_control_state_is_zero_initialised() -> None:
    st = gnc.make_default_control_state()
    assert st.integrator_az == 0.0
    assert st.integrator_el == 0.0
    assert st.last_cmd_az_rad == 0.0
    assert st.last_cmd_el_rad == 0.0
    assert st.last_verdict_az == gnc.GimbalVerdict.Nominal
    assert st.last_verdict_el == gnc.GimbalVerdict.Nominal
    theta = list(st.dynamics.theta_rad)
    theta_dot = list(st.dynamics.theta_dot_rad_s)
    assert theta == [0.0, 0.0]
    assert theta_dot == [0.0, 0.0]


# ---------------------------------------------------------------------------
# 2–4. los_unit_to_az_el — three analytic spot-checks against the
#     header's documented sanity-check table.
# ---------------------------------------------------------------------------
def test_los_unit_forward_returns_zero_az_zero_el() -> None:
    r = gnc.los_unit_to_az_el(1.0, 0.0, 0.0)
    assert r.az_rad == pytest.approx(0.0, abs=1e-12)
    assert r.el_rad == pytest.approx(0.0, abs=1e-12)


def test_los_unit_right_returns_half_pi_az() -> None:
    r = gnc.los_unit_to_az_el(0.0, 1.0, 0.0)
    assert r.az_rad == pytest.approx(PI / 2.0, abs=1e-12)
    assert r.el_rad == pytest.approx(0.0, abs=1e-12)


def test_los_unit_straight_up_returns_positive_half_pi_el() -> None:
    # +Z is down in body frame, so LOS = (0, 0, -1) points straight up.
    r = gnc.los_unit_to_az_el(0.0, 0.0, -1.0)
    assert r.az_rad == pytest.approx(0.0, abs=1e-12)
    assert r.el_rad == pytest.approx(PI / 2.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 5. Zero error → Tracking verdict (matches C++
#     `StepWithZeroErrorReturnsTracking`).
# ---------------------------------------------------------------------------
def test_step_with_zero_error_returns_tracking() -> None:
    spec = make_default_control_spec()
    st = gnc.make_default_control_state()
    inp = gnc.GimbalControlInputs()
    inp.target_az_rad = 0.0
    inp.target_el_rad = 0.0
    inp.dt_s = 0.005

    r = gnc.step_gimbal_control(spec, st, inp)

    assert r.verdict == gnc.GimbalControlVerdict.Tracking
    assert r.error_az_rad == pytest.approx(0.0, abs=1e-12)
    assert r.error_el_rad == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 6. Large error → Slewing or Saturated (catching up — matches C++
#     `StepWithLargeErrorReturnsSlewing`).
# ---------------------------------------------------------------------------
def test_step_with_large_error_returns_slewing_or_saturated() -> None:
    spec = make_default_control_spec()
    st = gnc.make_default_control_state()
    inp = gnc.GimbalControlInputs()
    inp.target_az_rad = 30.0 * PI / 180.0
    inp.target_el_rad = 0.0
    inp.dt_s = 0.005

    r = gnc.step_gimbal_control(spec, st, inp)

    assert r.verdict in {
        gnc.GimbalControlVerdict.Slewing,
        gnc.GimbalControlVerdict.Saturated,
    }
    assert abs(r.error_az_rad) > 1.0 * PI / 180.0


# ---------------------------------------------------------------------------
# 7. Integrator clamp — saturate the integrator and confirm the value
#     never exceeds spec.integrator_clamp.
# ---------------------------------------------------------------------------
def test_integrator_respects_clamp() -> None:
    spec = make_default_control_spec()
    spec.dynamics.spring_constant_Nm_per_rad = [0.0, 0.0]  # no restoring
    spec.integrator_clamp = 0.01
    spec.kp_az = 0.0  # pure-integrator probe
    spec.ki_az = 1.0
    st = gnc.make_default_control_state()
    inp = gnc.GimbalControlInputs()
    inp.target_az_rad = 1.0
    inp.target_el_rad = 0.0
    inp.dt_s = 0.005

    for _ in range(100):
        gnc.step_gimbal_control(spec, st, inp)
        assert abs(st.integrator_az) <= spec.integrator_clamp + 1e-15


# ---------------------------------------------------------------------------
# 8. Determinism — two state copies + identical (spec, inputs) ⇒
#     bit-equal outputs across the step.
# ---------------------------------------------------------------------------
def test_step_gimbal_control_is_deterministic() -> None:
    spec = make_default_control_spec()
    st_a = gnc.make_default_control_state()
    st_b = gnc.make_default_control_state()
    inp = gnc.GimbalControlInputs()
    inp.target_az_rad = 0.1
    inp.target_el_rad = -0.05
    inp.body_alpha_az_rad_s2 = 0.0
    inp.body_alpha_el_rad_s2 = 0.0
    inp.dt_s = 0.005

    r_a = gnc.step_gimbal_control(spec, st_a, inp)
    r_b = gnc.step_gimbal_control(spec, st_b, inp)

    assert r_a.error_az_rad == r_b.error_az_rad
    assert r_a.error_el_rad == r_b.error_el_rad
    assert r_a.tau_cmd_az == r_b.tau_cmd_az
    assert r_a.tau_cmd_el == r_b.tau_cmd_el
    assert r_a.verdict == r_b.verdict
    assert list(r_a.dynamics_result.new_state.theta_rad) == list(
        r_b.dynamics_result.new_state.theta_rad
    )
    assert st_a.integrator_az == st_b.integrator_az


# ---------------------------------------------------------------------------
# 9. GimbalControlVerdict enum coverage.
# ---------------------------------------------------------------------------
def test_gimbal_control_verdict_enum_members_reachable() -> None:
    members = {m.name for m in gnc.GimbalControlVerdict.__members__.values()}
    assert members == {
        "Tracking",
        "Slewing",
        "Saturated",
        "Stalled",
        "Instability",
    }


# ---------------------------------------------------------------------------
# 10. The wrapped dynamics_result inside GimbalControlResult is the same
#      type as a standalone step_gimbal output — i.e. the binding nests
#      structurally and not by value-copy of a private type.
# ---------------------------------------------------------------------------
def test_control_result_contains_dynamics_result_struct() -> None:
    spec = make_default_control_spec()
    st = gnc.make_default_control_state()
    inp = gnc.GimbalControlInputs()
    inp.target_az_rad = 0.0
    inp.dt_s = 0.005

    r = gnc.step_gimbal_control(spec, st, inp)
    assert isinstance(r.dynamics_result, gnc.GimbalStepResult)
    assert isinstance(r.dynamics_result.verdict_per_axis_az, gnc.GimbalVerdict)
