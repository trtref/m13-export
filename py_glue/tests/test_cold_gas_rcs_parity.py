# SPDX-License-Identifier: Apache-2.0
"""R3.6.5 parity tests — Python bindings vs the C++ ground truth.

@req SR-PER-002, SR-RCS-001..004
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from m13_py import rcs as r_native


G0 = 9.80665


# ─────────────────────── Pure-Python reference ──────────────────────


def py_thrust_at_pressure(F0: float, P: float, P_ref: float) -> float:
    if P_ref <= 0.0 or P <= 0.0:
        return 0.0
    return F0 * (P / P_ref)


def py_mass_flow(F: float, isp: float) -> float:
    if F <= 0.0 or isp <= 0.0:
        return 0.0
    return F / (isp * G0)


def py_blowdown(p_old: float, m_old: float, m_new: float, gamma: float) -> float:
    if p_old <= 0.0 or m_old <= 0.0 or m_new <= 0.0:
        return 0.0
    if m_new >= m_old:
        return p_old
    ratio = m_new / m_old
    return p_old * (ratio if gamma == 1.0 else math.pow(ratio, gamma))


# ─────────────────────── Helper parity ──────────────────────────────


@pytest.mark.parametrize(
    "F0,P,P_ref",
    [
        (5.0, 2.0e6, 2.0e6),
        (5.0, 1.0e6, 2.0e6),
        (5.0, 0.5e6, 2.0e6),
        (10.0, 3.0e6, 2.0e6),
        (5.0, 0.0,    2.0e6),
    ],
)
def test_thrust_at_pressure_parity(F0: float, P: float, P_ref: float) -> None:
    cpp = r_native.thrust_at_pressure(F0, P, P_ref)
    py  = py_thrust_at_pressure(F0, P, P_ref)
    assert cpp == pytest.approx(py, rel=1e-12)


@pytest.mark.parametrize(
    "F,isp",
    [
        (5.0, 70.0),
        (50.0, 230.0),
        (1.0, 50.0),
        (0.0, 70.0),
        (5.0, 0.0),
    ],
)
def test_mass_flow_parity(F: float, isp: float) -> None:
    cpp = r_native.mass_flow_from_thrust(F, isp)
    py  = py_mass_flow(F, isp)
    assert cpp == pytest.approx(py, rel=1e-12)


@pytest.mark.parametrize(
    "p_old,m_old,m_new,gamma",
    [
        (2.0e6, 1.0, 0.5, 1.0),
        (2.0e6, 1.0, 0.5, 1.4),
        (2.0e6, 1.0, 1.0, 1.0),
        (2.0e6, 1.0, 0.0, 1.0),
        (2.0e6, 1.0, 0.001, 1.4),
    ],
)
def test_blowdown_parity(p_old, m_old, m_new, gamma) -> None:
    cpp = r_native.pressure_after_blowdown(p_old, m_old, m_new, gamma)
    py  = py_blowdown(p_old, m_old, m_new, gamma)
    assert cpp == pytest.approx(py, rel=1e-12)


# ─────────────────────── Spec helpers ───────────────────────────────


def _yaw_plus():
    s = r_native.RcsThrusterSpec()
    s.name = "yaw+"
    s.direction_body = [0.0, 1.0, 0.0]
    s.position_body  = [1.0, 0.0, 0.0]
    s.nominal_thrust_N = 5.0
    s.specific_impulse_s = 70.0
    s.min_pulse_width_s = 0.020
    s.impulse_bit_Ns    = 0.05
    return s


def _yaw_minus():
    s = _yaw_plus()
    s.name = "yaw-"
    s.direction_body = [0.0, -1.0, 0.0]
    return s


def _default_cfg():
    c = r_native.RcsConfig()
    c.tank_volume_m3        = 0.003
    c.regulator_pressure_Pa = 2.0e6
    c.shutoff_pressure_Pa   = 0.5e6
    c.gamma_adiabatic       = 1.0
    return c


# ─────────────────────── End-to-end model parity ────────────────────


def test_idle_step_no_thrust() -> None:
    m = r_native.ColdGasRcsModel([_yaw_plus(), _yaw_minus()], _default_cfg())
    m.initialize(0.5)
    s = m.step([False, False], 0.05)
    assert s.last_thrust_total_N == 0.0
    assert s.propellant_mass_kg == pytest.approx(0.5)
    assert np.allclose(np.asarray(s.last_force_body_N), np.zeros(3))


def test_single_thruster_force_matches_python() -> None:
    cfg = _default_cfg()
    spec = _yaw_plus()
    m = r_native.ColdGasRcsModel([spec], cfg)
    m.initialize(0.5)
    s = m.step([True], 0.05)

    # Python reference: full pressure → F = nominal in +Y direction.
    F_expected = py_thrust_at_pressure(spec.nominal_thrust_N,
                                        cfg.regulator_pressure_Pa,
                                        cfg.regulator_pressure_Pa)
    assert s.last_thrust_total_N == pytest.approx(F_expected, rel=1e-12)

    F_vec = np.asarray(s.last_force_body_N)
    np.testing.assert_allclose(F_vec, np.array([0.0, F_expected, 0.0]),
                                atol=1e-9)

    M_vec = np.asarray(s.last_moment_body_Nm)
    # arm × F = (1,0,0) × (0,F,0) = (0,0,F)
    np.testing.assert_allclose(M_vec, np.array([0.0, 0.0, F_expected]),
                                atol=1e-9)


def test_opposing_thrusters_cancel_translation() -> None:
    m = r_native.ColdGasRcsModel([_yaw_plus(), _yaw_minus()], _default_cfg())
    m.initialize(0.5)
    s = m.step([True, True], 0.05)
    np.testing.assert_allclose(np.asarray(s.last_force_body_N),
                                np.zeros(3), atol=1e-9)


def test_short_pulse_below_min_pulse_width_is_suppressed() -> None:
    spec = _yaw_plus()
    spec.min_pulse_width_s = 0.030
    m = r_native.ColdGasRcsModel([spec], _default_cfg())
    m.initialize(0.5)
    s = m.step([True], 0.020)
    assert s.last_thrust_total_N == 0.0
    assert s.last_active[0] is False


def test_blowdown_matches_python_after_n_steps() -> None:
    cfg = _default_cfg()
    spec = _yaw_plus()
    m = r_native.ColdGasRcsModel([spec], cfg)
    m_init = 0.05
    m.initialize(m_init)

    p_py = cfg.regulator_pressure_Pa
    m_py = m_init
    dt = 0.05

    for _ in range(20):
        m.step([True], dt)
        F = py_thrust_at_pressure(spec.nominal_thrust_N, p_py,
                                   cfg.regulator_pressure_Pa)
        mdot = py_mass_flow(F, spec.specific_impulse_s)
        m_old = m_py
        m_py = max(0.0, m_py - mdot * dt)
        p_py = py_blowdown(p_py, m_old, m_py, cfg.gamma_adiabatic)

    # Final state should match the manual simulation.
    assert m.state.propellant_mass_kg == pytest.approx(m_py, rel=1e-9)
    assert m.state.tank_pressure_Pa  == pytest.approx(p_py,  rel=1e-9)


def test_depleted_tank_produces_no_thrust() -> None:
    m = r_native.ColdGasRcsModel([_yaw_plus()], _default_cfg())
    m.initialize(0.001)                            # 1 g
    for _ in range(2000):
        m.step([True], 0.05)
    s = m.step([True], 0.05)
    assert s.last_thrust_total_N == 0.0
    assert m.pressure_verdict() == r_native.RcsVerdict.Depleted


def test_verdict_progression() -> None:
    m = r_native.ColdGasRcsModel([_yaw_plus()], _default_cfg())
    m.initialize(0.05)
    assert m.pressure_verdict() == r_native.RcsVerdict.Nominal
    seen_warning = False
    seen_depleted = False
    for _ in range(2000):
        m.step([True], 0.05)
        v = m.pressure_verdict()
        if v == r_native.RcsVerdict.Warning:
            seen_warning = True
        elif v == r_native.RcsVerdict.Depleted:
            seen_depleted = True
            break
    assert seen_warning
    assert seen_depleted


# ─────────────────────── Validation parity ──────────────────────────


def test_empty_thruster_list_raises() -> None:
    with pytest.raises(ValueError):
        r_native.ColdGasRcsModel([], _default_cfg())


def test_zero_dt_raises() -> None:
    m = r_native.ColdGasRcsModel([_yaw_plus()], _default_cfg())
    m.initialize(0.5)
    with pytest.raises(ValueError):
        m.step([True], 0.0)


def test_command_size_mismatch_raises() -> None:
    m = r_native.ColdGasRcsModel([_yaw_plus(), _yaw_minus()], _default_cfg())
    m.initialize(0.5)
    with pytest.raises(ValueError):
        m.step([True], 0.05)
