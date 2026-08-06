# SPDX-License-Identifier: Apache-2.0
"""R3.7.1 parity tests — Python bindings vs the C++ ground truth.

@req SR-PER-002, SR-LE-001..006
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from m13_py import liquid_engine as le


G0 = 9.80665
P_SL = 101325.0


# ─────────────────────── Pure-Python reference ──────────────────────


def py_isp(isp_sl: float, isp_vac: float, p_amb: float) -> float:
    p = max(0.0, min(p_amb, P_SL))
    t = p / P_SL
    return t * isp_sl + (1.0 - t) * isp_vac


def py_thrust(throttle: float, F_sl: float, F_vac: float, p_amb: float) -> float:
    p = max(0.0, min(p_amb, P_SL))
    t = p / P_SL
    nominal = t * F_sl + (1.0 - t) * F_vac
    k = max(0.0, min(throttle, 1.0))
    return k * nominal


def py_slew(actual: float, command: float, rate: float, dt: float) -> float:
    if rate <= 0.0 or dt <= 0.0:
        return command
    step = rate * dt
    delta = command - actual
    if delta >  step: return actual + step
    if delta < -step: return actual - step
    return command


# ─────────────────────── Helper parity ──────────────────────────────


@pytest.mark.parametrize(
    "isp_sl,isp_vac,p_amb",
    [
        (250.0, 280.0, P_SL),
        (250.0, 280.0, 0.0),
        (250.0, 280.0, P_SL / 2.0),
        (300.0, 350.0, 50000.0),
        (200.0, 200.0, 12345.0),     # equal sl & vac
    ],
)
def test_isp_parity(isp_sl, isp_vac, p_amb) -> None:
    cpp = le.isp_at_ambient_pressure(isp_sl, isp_vac, p_amb)
    py  = py_isp(isp_sl, isp_vac, p_amb)
    assert cpp == pytest.approx(py, rel=1e-12)


@pytest.mark.parametrize(
    "throttle,F_sl,F_vac,p_amb",
    [
        (1.0, 1000.0, 1100.0, P_SL),
        (1.0, 1000.0, 1100.0, 0.0),
        (0.5, 1000.0, 1100.0, P_SL / 2.0),
        (-0.5, 1000.0, 1100.0, P_SL),  # clamped to 0
        (1.5, 1000.0, 1100.0, 0.0),     # clamped to 1
        (0.0, 1000.0, 1100.0, P_SL),    # zero
    ],
)
def test_thrust_parity(throttle, F_sl, F_vac, p_amb) -> None:
    cpp = le.thrust_at_ambient(throttle, F_sl, F_vac, p_amb)
    py  = py_thrust(throttle, F_sl, F_vac, p_amb)
    assert cpp == pytest.approx(py, rel=1e-12)


@pytest.mark.parametrize(
    "actual,command,rate,dt",
    [
        (0.0, 1.0, 5.0, 0.05),
        (0.5, 0.0, 5.0, 0.05),
        (0.0, 0.5, 10.0, 0.10),
        (0.5, 0.5, 5.0, 0.05),
        (0.0, 1.0, 0.0, 0.05),         # zero rate
        (0.0, 1.0, 5.0, 0.0),          # zero dt
    ],
)
def test_slew_parity(actual, command, rate, dt) -> None:
    cpp = le.slew_throttle(actual, command, rate, dt)
    py  = py_slew(actual, command, rate, dt)
    assert cpp == pytest.approx(py, rel=1e-12)


# ─────────────────────── Spec helper ────────────────────────────────


def _make_spec(mode=le.LiquidEngineMode.PressureFed,
                pump_tau: float = 0.0) -> "le.LiquidEngineSpec":
    s = le.LiquidEngineSpec()
    s.name = "test"
    s.mode = mode
    s.nominal_thrust_sl_N      = 1000.0
    s.nominal_thrust_vac_N     = 1100.0
    s.isp_sl_s                 = 250.0
    s.isp_vac_s                = 280.0
    s.nominal_chamber_pressure_Pa = 2.0e6
    s.mixture_ratio            = 2.30
    s.min_throttle             = 0.40
    s.max_throttle             = 1.00
    s.throttle_rate_per_s      = 5.0
    s.pump_spool_tau_s         = pump_tau
    s.throat_area_m2           = 5.0e-4
    s.thrust_coefficient_cf    = 1.55
    s.thermal_efficiency       = 1.0
    return s


def _full_input():
    inp = le.LiquidEngineInputs()
    inp.throttle_command = 1.0
    inp.ambient_pressure_Pa = P_SL
    return inp


# ─────────────────────── End-to-end behaviour ───────────────────────


def test_disarmed_engine_produces_no_thrust() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0)
    s = e.step(_full_input(), 0.05)
    assert s.thrust_N == 0.0
    assert not s.is_running


def test_armed_engine_reaches_full_thrust_at_sl() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0)
    e.arm()
    for _ in range(30):
        e.step(_full_input(), 0.01)
    s = e.state
    assert s.is_running
    assert s.throttle_actual == pytest.approx(1.0, rel=1e-9)
    assert s.thrust_N == pytest.approx(1000.0, rel=1e-9)


def test_thrust_higher_in_vacuum() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0); e.arm()
    for _ in range(30): e.step(_full_input(), 0.01)
    F_sl = e.state.thrust_N

    vac = le.LiquidEngineInputs()
    vac.throttle_command = 1.0
    vac.ambient_pressure_Pa = 0.0
    e.step(vac, 0.01)
    F_vac = e.state.thrust_N
    assert F_vac > F_sl


def test_below_min_throttle_cuts_off() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0); e.arm()
    for _ in range(30): e.step(_full_input(), 0.01)
    cmd = le.LiquidEngineInputs()
    cmd.throttle_command = 0.20      # below min 0.40
    cmd.ambient_pressure_Pa = P_SL
    for _ in range(30): e.step(cmd, 0.01)
    assert e.state.thrust_N == 0.0
    assert not e.state.is_running


def test_pump_fed_lags_pressure_fed() -> None:
    pf  = le.LiquidEngine(_make_spec(le.LiquidEngineMode.PressureFed))
    pmp = le.LiquidEngine(_make_spec(le.LiquidEngineMode.PumpFed,
                                        pump_tau=0.20))
    for eng in (pf, pmp):
        eng.load_propellant(10.0); eng.arm()
    pf.step(_full_input(), 0.05)
    pmp.step(_full_input(), 0.05)
    # Pressure-fed pump_speed_norm matches throttle_actual exactly.
    assert pf.state.pump_speed_norm == pytest.approx(
        pf.state.throttle_actual, rel=1e-12)
    # Pump-fed lags behind throttle_actual.
    assert pmp.state.pump_speed_norm < pmp.state.throttle_actual


def test_mass_flow_matches_thrust_over_isp_g0() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0); e.arm()
    for _ in range(30): e.step(_full_input(), 0.01)
    s = e.state
    isp_sl = py_isp(250.0, 280.0, P_SL)
    expected = s.thrust_N / (isp_sl * G0)
    assert s.mass_flow_kg_s == pytest.approx(expected, rel=1e-9)


def test_propellant_drains_to_zero() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(0.5)
    e.arm()
    for _ in range(2000):
        e.step(_full_input(), 0.05)
    assert e.state.propellant_mass_kg == 0.0
    assert e.verdict() == le.LiquidEngineVerdict.Depleted


def test_cumulative_impulse_monotonic() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0); e.arm()
    last = 0.0
    for _ in range(50):
        e.step(_full_input(), 0.01)
        assert e.state.cumulative_impulse_Ns >= last - 1e-12
        last = e.state.cumulative_impulse_Ns


def test_disarm_zeros_thrust() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0); e.arm()
    for _ in range(30): e.step(_full_input(), 0.01)
    e.disarm()
    s = e.step(_full_input(), 0.01)
    assert s.thrust_N == 0.0
    assert not s.is_running


def test_low_throttle_verdict() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0); e.arm()
    cmd = le.LiquidEngineInputs()
    cmd.throttle_command = 0.40
    cmd.ambient_pressure_Pa = P_SL
    for _ in range(50): e.step(cmd, 0.01)
    assert e.verdict() == le.LiquidEngineVerdict.LowThrottle


# ─────────────────────── Spec validation parity ─────────────────────


def test_zero_thrust_spec_raises() -> None:
    spec = _make_spec()
    spec.nominal_thrust_sl_N = 0.0
    with pytest.raises(ValueError):
        le.LiquidEngine(spec)


def test_min_above_max_throttle_raises() -> None:
    spec = _make_spec()
    spec.min_throttle = 0.9
    spec.max_throttle = 0.5
    with pytest.raises(ValueError):
        le.LiquidEngine(spec)


def test_step_before_load_raises() -> None:
    e = le.LiquidEngine(_make_spec())
    with pytest.raises(RuntimeError):
        e.step(_full_input(), 0.01)


def test_zero_dt_raises() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0)
    with pytest.raises(ValueError):
        e.step(_full_input(), 0.0)


def test_non_finite_input_raises() -> None:
    e = le.LiquidEngine(_make_spec())
    e.load_propellant(10.0)
    bad = le.LiquidEngineInputs()
    bad.throttle_command = float("nan")
    bad.ambient_pressure_Pa = P_SL
    with pytest.raises(ValueError):
        e.step(bad, 0.01)
