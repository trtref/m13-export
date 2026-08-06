#!/usr/bin/env python3
"""Parity test: legacy RK4 step (rocket_6dof_sim._rk4_step) vs C++ rk4_step.

Reference: 6DOF_v4_pure/rocket_6dof_sim.py:2570 _rk4_step

Implements the same classical RK4 in pure NumPy and compares one-step output
to the C++ helper for several fixture states / dynamics.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402


# ---------------------------------------------------------------------------
# ULP helper
# ---------------------------------------------------------------------------


def bits_of(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", float(x)))[0]


def ulp_distance(a: float, b: float) -> int:
    return abs(bits_of(a) - bits_of(b))


def assert_close(a, b, max_ulp=4, label=""):
    a_arr = np.asarray(a, dtype=float).flatten()
    b_arr = np.asarray(b, dtype=float).flatten()
    assert a_arr.shape == b_arr.shape
    for i, (x, y) in enumerate(zip(a_arr, b_arr)):
        if x == y:
            continue
        d = ulp_distance(x, y)
        assert d <= max_ulp, f"{label}[{i}]: a={x!r} b={y!r} ULP={d}"


# ---------------------------------------------------------------------------
# Reference Python RK4 (mirrors rocket_6dof_sim._rk4_step)
# ---------------------------------------------------------------------------
def py_rk4_step(state, t, dt, deriv_fn):
    k1 = np.asarray(deriv_fn(state, t), dtype=float)
    k2 = np.asarray(deriv_fn(state + 0.5 * dt * k1, t + 0.5 * dt), dtype=float)
    k3 = np.asarray(deriv_fn(state + 0.5 * dt * k2, t + 0.5 * dt), dtype=float)
    k4 = np.asarray(deriv_fn(state + dt * k3, t + dt), dtype=float)
    return state + (dt / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4)


def py_rk4_step_with_control(state, t, dt, deriv_fn, control_fn, k1=None):
    if k1 is None:
        u1 = control_fn(state, t)
        k1 = np.asarray(deriv_fn(state, t, u1), dtype=float)
    state2 = state + 0.5 * dt * k1
    u2 = control_fn(state2, t + 0.5 * dt)
    k2 = np.asarray(deriv_fn(state2, t + 0.5 * dt, u2), dtype=float)

    state3 = state + 0.5 * dt * k2
    u3 = control_fn(state3, t + 0.5 * dt)
    k3 = np.asarray(deriv_fn(state3, t + 0.5 * dt, u3), dtype=float)

    state4 = state + dt * k3
    u4 = control_fn(state4, t + dt)
    k4 = np.asarray(deriv_fn(state4, t + dt, u4), dtype=float)

    return state + (dt / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4)


# ---------------------------------------------------------------------------
# Tests — bit-exact parity
# ---------------------------------------------------------------------------
def test_exponential_decay():
    k = 2.5
    deriv = lambda s, t: -k * s  # noqa: E731

    state = np.array([1.0, 0.5, 2.0])
    py_out = py_rk4_step(state, 0.0, 0.01, deriv)
    cpp_out = m13_py.eom.rk4_step(state, 0.0, 0.01, deriv)
    assert_close(py_out, cpp_out, max_ulp=4, label="decay")


def test_harmonic_oscillator():
    w = 1.5
    def deriv(s, t):
        return np.array([s[1], -w * w * s[0]])

    state = np.array([1.0, 0.0])
    py_out = py_rk4_step(state, 0.0, 0.05, deriv)
    cpp_out = m13_py.eom.rk4_step(state, 0.0, 0.05, deriv)
    assert_close(py_out, cpp_out, max_ulp=4, label="harmonic")


def test_time_dependent_deriv():
    def deriv(s, t):
        # dx/dt = sin(t), dy/dt = cos(t)
        return np.array([np.sin(t), np.cos(t)])

    state = np.array([0.0, 0.0])
    py_out = py_rk4_step(state, 0.5, 0.1, deriv)
    cpp_out = m13_py.eom.rk4_step(state, 0.5, 0.1, deriv)
    assert_close(py_out, cpp_out, max_ulp=4, label="time_dep")


def test_high_dimensional():
    """13-dim state with non-trivial coupling."""
    A = np.random.RandomState(42).randn(13, 13) * 0.1
    def deriv(s, t):
        return A @ s + np.sin(t) * np.ones(13)

    state = np.random.RandomState(7).randn(13)
    py_out = py_rk4_step(state, 1.0, 0.02, deriv)
    cpp_out = m13_py.eom.rk4_step(state, 1.0, 0.02, deriv)
    assert_close(py_out, cpp_out, max_ulp=8, label="13d")


def test_with_control_no_k1():
    def deriv(s, t, u):
        return np.array([s[1], -u])  # spring with control as restoring force
    def control(s, t):
        return 2.0 * s[0]  # P controller

    state = np.array([1.0, 0.0])
    py_out = py_rk4_step_with_control(state, 0.0, 0.05, deriv, control)
    cpp_out = m13_py.eom.rk4_step_with_control(state, 0.0, 0.05, deriv, control)
    assert_close(py_out, cpp_out, max_ulp=4, label="with_control_no_k1")


def test_with_control_with_k1():
    def deriv(s, t, u):
        return np.array([s[1], -u])
    def control(s, t):
        return 2.0 * s[0]

    state = np.array([1.0, 0.0])
    u1 = control(state, 0.0)
    k1 = np.asarray(deriv(state, 0.0, u1), dtype=float)
    py_out = py_rk4_step_with_control(state, 0.0, 0.05, deriv, control, k1=k1)
    cpp_out = m13_py.eom.rk4_step_with_control(state, 0.0, 0.05, deriv, control,
                                                 k1=k1)
    assert_close(py_out, cpp_out, max_ulp=4, label="with_control_k1")


def test_full_rocket_one_step():
    """End-to-end: integrate one step of full rocket dynamics."""
    eom = m13_py.eom

    mp = m13_py.mass_properties.MassPropertiesModel(stages=[{
        "mass_dry": 80.0, "mass_propellant": 50.0,
        "Ixx_full": 5.0, "Iyy_full": 60.0, "Izz_full": 60.0,
        "Ixx_empty": 3.5, "Iyy_empty": 35.0, "Izz_empty": 35.0,
        "xcg_full": 1.5, "xcg_empty": 1.2, "burn_time": 6.0,
    }])
    rd = eom.RocketDynamics(
        gravity_model=eom.GravityModel.Constant,
        origin_lla=np.array([np.radians(24.5), 0.0, 0.0]),
        mass_properties_model=mp,
    )

    F_body = np.array([2000.0, 0.0, 0.0])
    M_body = np.zeros(3)

    def deriv(s, t):
        pos = s[0:3]
        vel = s[3:6]
        q = s[6:10]
        omega = s[10:13]
        return rd.calculate_derivatives(
            pos, vel, q, omega, F_body, M_body, rd.get_mass(t), t=t,
        )

    state = np.zeros(13)
    state[6] = 1.0  # identity quaternion

    py_next = py_rk4_step(state, 1.0, 0.01, deriv)
    cpp_next = eom.rk4_step(state, 1.0, 0.01, deriv)
    assert_close(py_next, cpp_next, max_ulp=8, label="rocket_step")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
