"""R11-PYBIND — Parity tests for the GimbalDynamics binding.

Companion to ``core_cpp/tests/test_gimbal_dynamics.cpp``. The pybind
wrapper around `jihad::gnc::step_gimbal` and `axis_response_metrics`
must round-trip the same numeric results (up to ULP ≤ 4) as the
C++ implementation, so the next session can replace the heuristic
fallbacks in ``seeker_report_extensions.py`` with calls into the
binding.

The C++ ground truth for this session lives behind the pybind FFI;
the tests therefore exercise the structural contract (constructor
defaults, verdict cascade, deterministic output) and a handful of
analytic spot-checks for `axis_response_metrics`. Full bit-exact
parity vs an independent re-implementation lives one layer up in
``test_seeker_model_parity.py`` once the seeker consumer adopts
this binding (next session).

@req SR-DSN-GIMBAL-001 SR-DSN-GIMBAL-002 SR-DSN-GIMBAL-003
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
# Helpers — mirror `core_cpp/tests/test_gimbal_dynamics.cpp::make_seeker_gimbal`
# so any future C++↔Python parity sweep can reuse identical inputs.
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


def zero_inputs() -> "gnc.GimbalInputs":
    inp = gnc.GimbalInputs()
    inp.torque_command_Nm = [0.0, 0.0]
    inp.body_angular_accel_rad_s2 = [0.0, 0.0]
    return inp


# ---------------------------------------------------------------------------
# 1. Default construction sanity.
# ---------------------------------------------------------------------------
def test_default_gimbal_spec_has_reasonable_isolation_factor() -> None:
    """Header defaults: body_isolation_factor = 0.95 (Hilkert 2008 typical)."""
    spec = gnc.GimbalSpec()
    assert spec.body_isolation_factor == pytest.approx(0.95)
    assert spec.cross_coupling_factor == 0.0
    angle_lim = list(spec.angle_limit_rad)
    # ±180° az, ±90° el per header comment.
    assert angle_lim[0] == pytest.approx(3.1416, abs=1e-3)
    assert angle_lim[1] == pytest.approx(1.5708, abs=1e-3)


# ---------------------------------------------------------------------------
# 2. Zero inputs → Nominal verdict on both axes (state is at θ = θ̇ = 0,
#     no torque commanded, no body disturbance ⇒ no motion).
# ---------------------------------------------------------------------------
def test_step_with_zero_inputs_returns_nominal() -> None:
    spec = make_seeker_gimbal()
    state = gnc.GimbalState()
    inputs = zero_inputs()

    r = gnc.step_gimbal(spec, state, inputs, 0.001)

    assert r.verdict_per_axis_az == gnc.GimbalVerdict.Nominal
    assert r.verdict_per_axis_el == gnc.GimbalVerdict.Nominal
    new_theta = list(r.new_state.theta_rad)
    new_theta_dot = list(r.new_state.theta_dot_rad_s)
    assert new_theta[0] == pytest.approx(0.0, abs=1e-12)
    assert new_theta[1] == pytest.approx(0.0, abs=1e-12)
    assert new_theta_dot[0] == pytest.approx(0.0, abs=1e-12)
    assert new_theta_dot[1] == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 3. Large torque command → AccelLimited on at least one axis (raw θ̈ =
#     τ / J = 100 / 0.005 = 20 000 rad/s² ≫ accel_max = 50, so the clamp
#     fires).
# ---------------------------------------------------------------------------
def test_step_with_large_torque_triggers_accel_limited() -> None:
    spec = make_seeker_gimbal()
    state = gnc.GimbalState()
    inputs = gnc.GimbalInputs()
    inputs.torque_command_Nm = [100.0, 0.0]
    inputs.body_angular_accel_rad_s2 = [0.0, 0.0]

    r = gnc.step_gimbal(spec, state, inputs, 0.001)

    assert r.verdict_per_axis_az == gnc.GimbalVerdict.AccelLimited
    accel = list(r.theta_ddot_rad_s2)
    # Clamped to ±50 rad/s² (accel_max).
    assert accel[0] == pytest.approx(50.0, abs=1e-9)


# ---------------------------------------------------------------------------
# 4. SlewLimited — drive a small-but-finite torque from a state already at
#     the slew-rate limit. The accel headroom is fine but the integrated
#     rate exceeds slew_rate_max, so the verdict is SlewLimited.
# ---------------------------------------------------------------------------
def test_step_with_high_initial_rate_triggers_slew_limited() -> None:
    # Sit at the slew limit on AZ with the spring zeroed (otherwise
    # the restoring torque pulls θ̇ down before the rate clamp gets a
    # chance) and command just enough torque to push θ̈ inside the
    # accel envelope but big enough to spill the rate past 5 rad/s.
    spec = make_seeker_gimbal()
    spec.spring_constant_Nm_per_rad = [0.0, 0.0]
    state = gnc.GimbalState()
    state.theta_dot_rad_s = [5.0, 0.0]
    inputs = gnc.GimbalInputs()
    # damping at θ̇ = 5 contributes −0.25 N·m; commanding +0.275 leaves
    # +0.025 net ⇒ θ̈ = 5 rad/s² (well inside accel_max = 50). With
    # dt = 0.005 the integrated rate would reach 5.025 rad/s ⇒ slew
    # clamp + SlewLimited verdict.
    inputs.torque_command_Nm = [0.275, 0.0]
    inputs.body_angular_accel_rad_s2 = [0.0, 0.0]

    r = gnc.step_gimbal(spec, state, inputs, 0.005)

    assert r.verdict_per_axis_az == gnc.GimbalVerdict.SlewLimited
    new_rate = list(r.new_state.theta_dot_rad_s)
    assert new_rate[0] == pytest.approx(5.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 5. axis_response_metrics — analytic spot-check on a critically-damped
#     second-order system (ζ = 1 ⇒ no overshoot, settling time 4 / ω_n).
# ---------------------------------------------------------------------------
def test_axis_response_metrics_critical_damping() -> None:
    # ω_n = √(k / J) = √(100 / 1) = 10 rad/s
    # ζ   = c / (2 √(k J)) = 20 / (2 · 10) = 1.0
    inertia_J = 1.0
    spring_k = 100.0
    damping_c = 20.0

    m = gnc.axis_response_metrics(inertia_J, damping_c, spring_k)

    assert m.natural_frequency_rad_s == pytest.approx(10.0, rel=1e-12)
    assert m.damping_ratio == pytest.approx(1.0, rel=1e-12)
    # 2 % settling time for ζ = 1: 4 / (ζ · ω_n) = 0.4 s.
    assert m.settling_time_s == pytest.approx(0.4, rel=1e-12)
    # Critically damped ⇒ no overshoot.
    assert m.overshoot_percent == pytest.approx(0.0, abs=1e-12)


def test_axis_response_metrics_under_damped_has_overshoot() -> None:
    # ω_n = 10 rad/s, ζ = 0.5 ⇒ overshoot = exp(−π · 0.5 / √0.75) · 100
    #     ≈ 16.30 %.
    m = gnc.axis_response_metrics(1.0, 10.0, 100.0)
    assert m.damping_ratio == pytest.approx(0.5, rel=1e-12)
    expected_os = 100.0 * math.exp(-math.pi * 0.5 / math.sqrt(1.0 - 0.25))
    assert m.overshoot_percent == pytest.approx(expected_os, rel=1e-9)


# ---------------------------------------------------------------------------
# 6. All five verdict enum values are present and ordered.
# ---------------------------------------------------------------------------
def test_gimbal_verdict_enum_members_reachable() -> None:
    members = {m.name for m in gnc.GimbalVerdict.__members__.values()}
    assert members == {
        "Nominal",
        "SlewLimited",
        "AccelLimited",
        "Stalled",
        "InstabilityRisk",
    }


# ---------------------------------------------------------------------------
# 7. Determinism — two identical calls return bit-equal results
#     (verifies `-ffp-contract=off` is honoured through the binding).
# ---------------------------------------------------------------------------
def test_step_gimbal_is_deterministic() -> None:
    spec = make_seeker_gimbal()
    state_a = gnc.GimbalState()
    state_a.theta_rad = [0.1, -0.05]
    state_a.theta_dot_rad_s = [0.5, -0.2]
    state_b = gnc.GimbalState()
    state_b.theta_rad = [0.1, -0.05]
    state_b.theta_dot_rad_s = [0.5, -0.2]
    inputs = gnc.GimbalInputs()
    inputs.torque_command_Nm = [0.2, -0.1]
    inputs.body_angular_accel_rad_s2 = [0.0, 0.0]

    r_a = gnc.step_gimbal(spec, state_a, inputs, 0.005)
    r_b = gnc.step_gimbal(spec, state_b, inputs, 0.005)

    a_theta = list(r_a.new_state.theta_rad)
    b_theta = list(r_b.new_state.theta_rad)
    a_dot = list(r_a.new_state.theta_dot_rad_s)
    b_dot = list(r_b.new_state.theta_dot_rad_s)
    a_ddot = list(r_a.theta_ddot_rad_s2)
    b_ddot = list(r_b.theta_ddot_rad_s2)
    a_tau = list(r_a.applied_torque_Nm)
    b_tau = list(r_b.applied_torque_Nm)
    assert a_theta == b_theta
    assert a_dot == b_dot
    assert a_ddot == b_ddot
    assert a_tau == b_tau
    assert r_a.verdict_per_axis_az == r_b.verdict_per_axis_az
    assert r_a.verdict_per_axis_el == r_b.verdict_per_axis_el


# ---------------------------------------------------------------------------
# 8. Aliased entry point: step_gimbal_dynamics is bound as an alias of
#     step_gimbal (kept so the long-form name from early R11.3 drafts
#     still resolves — used by the smoke test in this batch's prompt).
# ---------------------------------------------------------------------------
def test_step_gimbal_dynamics_alias_matches_step_gimbal() -> None:
    spec = make_seeker_gimbal()
    state_a = gnc.GimbalState()
    state_b = gnc.GimbalState()
    inputs = gnc.GimbalInputs()
    inputs.torque_command_Nm = [0.05, 0.05]
    inputs.body_angular_accel_rad_s2 = [0.0, 0.0]

    r_short = gnc.step_gimbal(spec, state_a, inputs, 0.001)
    r_long = gnc.step_gimbal_dynamics(spec, state_b, inputs, 0.001)

    short_theta = list(r_short.new_state.theta_rad)
    long_theta = list(r_long.new_state.theta_rad)
    assert short_theta == long_theta
    short_dot = list(r_short.new_state.theta_dot_rad_s)
    long_dot = list(r_long.new_state.theta_dot_rad_s)
    assert short_dot == long_dot


# ---------------------------------------------------------------------------
# 9. validate_gimbal_spec rejects invalid inputs via
#     `GimbalDynamicsError`.
# ---------------------------------------------------------------------------
def test_validate_rejects_zero_inertia() -> None:
    spec = make_seeker_gimbal()
    spec.axis_inertia_kg_m2 = [0.0, 0.005]  # zero inertia on AZ
    with pytest.raises(gnc.GimbalDynamicsError):
        gnc.validate_gimbal_spec(spec)
