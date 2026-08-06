"""Python parity tests for the Sprint 3 §4 actuator sizing chain.

These tests pin the Python pybind binding to the same numbers the C++
`test_design_actuator_sizing` suite covers — guaranteeing the wizard sees
exactly what `core_cpp` sees.

@req SR-DSN-AUTH-001 SR-DSN-AUTH-002 SR-DSN-AUTH-003
"""
from __future__ import annotations

import math

import pytest

import m13_py


design = m13_py.design


# ─── Helpers ────────────────────────────────────────────────────────────────


def make_xq_bls() -> design.ActuatorCapability:
    """XQ-BLS8145C — the canonical 'pass' actuator."""
    c = design.ActuatorCapability()
    c.id = "xq-bls8145c"
    c.torque_max_Nm = 4.2
    c.rate_max_dps = 492.0
    c.delta_max_deg = 20.0
    c.model_order = 2
    c.tau_servo_s = 0.0314
    c.wn_rad_s = 73.2
    return c


def make_tiny_servo() -> design.ActuatorCapability:
    c = design.ActuatorCapability()
    c.id = "small-electric-servo"
    c.torque_max_Nm = 1.0
    c.rate_max_dps = 270.0
    c.delta_max_deg = 20.0
    c.model_order = 1
    c.tau_servo_s = 0.015
    c.wn_rad_s = 0.0
    return c


# ─── §4.1 Required torque ───────────────────────────────────────────────────


def test_required_torque_matches_safety_factor_times_hinge():
    assert design.required_actuator_torque_Nm(2.0, 1.5) == pytest.approx(3.0, abs=1e-12)
    assert design.required_actuator_torque_Nm(2.0, 2.0) == pytest.approx(4.0, abs=1e-12)


def test_required_torque_applies_absolute_value():
    assert design.required_actuator_torque_Nm(-2.5, 1.5) == pytest.approx(3.75, abs=1e-12)


def test_required_torque_falls_back_to_default_sf():
    explicit = design.required_actuator_torque_Nm(2.0, design.DEFAULT_TORQUE_SAFETY_FACTOR)
    default = design.required_actuator_torque_Nm(2.0, 0.0)
    assert default == pytest.approx(explicit, abs=1e-12)


def test_required_torque_zero_hinge_returns_zero():
    assert design.required_actuator_torque_Nm(0.0, 1.5) == 0.0


# ─── §4.2 Required bandwidth + rate ────────────────────────────────────────


def test_required_bandwidth_rad_s_matches_formula():
    # ω = 5 · 2π · 5 Hz = 50π rad/s
    assert design.required_actuator_bandwidth_rad_s(5.0, 5.0) == pytest.approx(
        50.0 * math.pi, abs=1e-9
    )


def test_required_bandwidth_falls_back_to_default_ratio():
    explicit = design.required_actuator_bandwidth_rad_s(5.0, design.DEFAULT_BANDWIDTH_RATIO)
    default = design.required_actuator_bandwidth_rad_s(5.0, 0.0)
    assert default == pytest.approx(explicit, abs=1e-12)


def test_required_rate_matches_delta_times_omega():
    w_act = design.required_actuator_bandwidth_rad_s(5.0, 5.0)
    rate = design.required_actuator_rate_dps(20.0, w_act)
    assert rate == pytest.approx(20.0 * 50.0 * math.pi, abs=1e-6)


def test_required_rate_zero_delta_returns_zero():
    assert design.required_actuator_rate_dps(0.0, 100.0) == 0.0
    assert design.required_actuator_rate_dps(20.0, 0.0) == 0.0


# ─── Bandwidth resolution ──────────────────────────────────────────────────


def test_actuator_bandwidth_first_order_from_tau():
    bw = design.actuator_bandwidth_hz(1, 0.015, 0.0)
    assert bw == pytest.approx(1.0 / (2.0 * math.pi * 0.015), abs=1e-9)


def test_actuator_bandwidth_second_order_from_wn():
    bw = design.actuator_bandwidth_hz(2, 0.0, 73.2)
    assert bw == pytest.approx(73.2 / (2.0 * math.pi), abs=1e-9)


def test_actuator_bandwidth_unknown_order_falls_back_to_first_order():
    bw = design.actuator_bandwidth_hz(99, 0.015, 73.2)
    assert bw == pytest.approx(1.0 / (2.0 * math.pi * 0.015), abs=1e-9)


# ─── Top-level evaluator — parity with C++ test ────────────────────────────


def test_evaluate_pass_on_nominal_demand():
    opts = design.ActuatorSizingOptions()
    opts.hinge_moment_Nm = 1.0
    opts.control_bandwidth_hz = 2.0
    r = design.evaluate_actuator_match(make_xq_bls(), opts)
    assert r.torque_verdict == design.ActuatorMatchVerdict.Pass
    assert r.required_torque_Nm == pytest.approx(1.5, abs=1e-12)
    assert r.torque_margin > 1.0


def test_evaluate_fail_on_torque_shortage():
    opts = design.ActuatorSizingOptions()
    opts.hinge_moment_Nm = 5.0  # requires 7.5 N·m
    opts.control_bandwidth_hz = 1.0
    r = design.evaluate_actuator_match(make_xq_bls(), opts)  # 4.2 N·m
    assert r.torque_verdict == design.ActuatorMatchVerdict.Fail
    assert r.torque_undersized is True
    assert r.overall_verdict == design.ActuatorMatchVerdict.Fail


def test_evaluate_warn_in_thin_margin():
    opts = design.ActuatorSizingOptions()
    opts.hinge_moment_Nm = 2.545  # required ≈ 3.818, capability 4.2 → ~10% margin
    opts.control_bandwidth_hz = 0.5
    r = design.evaluate_actuator_match(make_xq_bls(), opts)
    assert r.torque_verdict == design.ActuatorMatchVerdict.Warn
    assert 0.0 <= r.torque_margin < 0.20


def test_evaluate_not_evaluated_when_inputs_incomplete():
    empty = design.ActuatorCapability()
    opts = design.ActuatorSizingOptions()
    opts.hinge_moment_Nm = 2.0
    r = design.evaluate_actuator_match(empty, opts)
    assert r.torque_verdict == design.ActuatorMatchVerdict.NotEvaluated
    assert r.overall_verdict == design.ActuatorMatchVerdict.NotEvaluated
    assert r.torque_undersized is False


def test_evaluate_overall_is_worst_of_three():
    opts = design.ActuatorSizingOptions()
    opts.hinge_moment_Nm = 0.5
    opts.control_bandwidth_hz = 1.5  # rate required ≈ 942 dps > 492 → FAIL
    r = design.evaluate_actuator_match(make_xq_bls(), opts)
    assert r.torque_verdict == design.ActuatorMatchVerdict.Pass
    assert r.rate_verdict == design.ActuatorMatchVerdict.Fail
    assert r.overall_verdict == design.ActuatorMatchVerdict.Fail


def test_evaluate_required_bandwidth_is_ratio_times_control():
    opts = design.ActuatorSizingOptions()
    opts.hinge_moment_Nm = 1.0
    opts.control_bandwidth_hz = 3.0
    opts.bandwidth_ratio = 5.0
    r = design.evaluate_actuator_match(make_xq_bls(), opts)
    assert r.required_bandwidth_hz == pytest.approx(15.0, abs=1e-9)
