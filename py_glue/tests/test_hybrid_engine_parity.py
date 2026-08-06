# SPDX-License-Identifier: Apache-2.0
"""R3.7.2 parity tests — Python bindings vs the C++ ground truth.

@req SR-PER-002, SR-HE-001..005
"""

from __future__ import annotations

import math

import pytest

from m13_py import hybrid_engine as he


PI   = math.pi
G0   = 9.80665
P_SL = 101325.0


# ─────────────────────── Pure-Python reference ──────────────────────


def py_regression(a, n, m, G_ox, L):
    if a <= 0.0 or G_ox <= 0.0 or L <= 0.0:
        return 0.0
    r = a * (G_ox ** n)
    if m != 0.0:
        r *= (L ** m)
    return r


def py_fuel_flow(rho, r, L, r_dot):
    if rho <= 0.0 or r <= 0.0 or L <= 0.0 or r_dot <= 0.0:
        return 0.0
    A_burn = 2.0 * PI * r * L
    return rho * A_burn * r_dot


def py_isp(spec, of_ratio, p_amb):
    p = max(0.0, min(p_amb, P_SL))
    t = p / P_SL

    def _interp(sl, vac):
        return t * sl + (1.0 - t) * vac

    isp_lean   = _interp(spec.isp_sl_lean_s,   spec.isp_vac_lean_s)
    isp_design = _interp(spec.isp_sl_design_s, spec.isp_vac_design_s)
    isp_rich   = _interp(spec.isp_sl_rich_s,   spec.isp_vac_rich_s)

    if of_ratio <= spec.of_lean:
        return isp_lean
    if of_ratio >= spec.of_rich:
        return isp_rich
    if of_ratio <= spec.of_design:
        f = (of_ratio - spec.of_lean) / (spec.of_design - spec.of_lean)
        return isp_lean + f * (isp_design - isp_lean)
    f = (of_ratio - spec.of_design) / (spec.of_rich - spec.of_design)
    return isp_design + f * (isp_rich - isp_design)


# ─────────────────────── Helper parity ──────────────────────────────


@pytest.mark.parametrize(
    "a,n,m,G,L",
    [
        (9.1e-5, 0.65, 0.0,  100.0,  0.30),
        (9.1e-5, 0.65, 0.0,  500.0,  0.30),
        (9.1e-5, 0.65, 0.0,    0.0,  0.30),
        (9.1e-5, 0.65, 0.10, 200.0,  0.30),
        (5.0e-5, 0.50, 0.0,  300.0,  0.50),
    ],
)
def test_regression_parity(a, n, m, G, L):
    cpp = he.regression_rate_m_s(a, n, m, G, L)
    py  = py_regression(a, n, m, G, L)
    assert cpp == pytest.approx(py, rel=1e-12)


@pytest.mark.parametrize(
    "rho,r,L,r_dot",
    [
        (950.0, 0.015, 0.30, 1.0e-3),
        (950.0, 0.030, 0.30, 1.0e-3),
        (950.0, 0.015, 0.50, 1.0e-3),
        (920.0, 0.020, 0.30, 5.0e-4),
        (950.0, 0.0,   0.30, 1.0e-3),   # zero radius
    ],
)
def test_fuel_flow_parity(rho, r, L, r_dot):
    cpp = he.fuel_mass_flow_kg_s(rho, r, L, r_dot)
    py  = py_fuel_flow(rho, r, L, r_dot)
    assert cpp == pytest.approx(py, rel=1e-12)


def _default_spec():
    s = he.HybridEngineSpec()
    s.fuel_density_kg_m3   = 950.0
    s.grain_outer_radius_m = 0.05
    s.grain_length_m       = 0.30
    s.initial_port_radius_m = 0.015
    s.regression_a_m_s     = 9.1e-5
    s.regression_n         = 0.65
    s.regression_m         = 0.0
    s.isp_sl_lean_s        = 200.0
    s.isp_sl_design_s      = 240.0
    s.isp_sl_rich_s        = 220.0
    s.isp_vac_lean_s       = 230.0
    s.isp_vac_design_s     = 270.0
    s.isp_vac_rich_s       = 250.0
    s.of_lean              = 3.0
    s.of_design            = 6.0
    s.of_rich              = 9.0
    s.max_ox_flow_kg_s     = 1.0
    s.of_low_factor        = 0.5
    s.of_high_factor       = 1.5
    return s


@pytest.mark.parametrize(
    "of, p_amb",
    [
        (1.0, P_SL),     # below lean → clamps to lean
        (3.0, P_SL),     # exactly lean
        (4.5, P_SL),     # mid lean→design
        (6.0, P_SL),     # exactly design
        (7.5, P_SL),     # mid design→rich
        (9.0, P_SL),     # exactly rich
        (12.0, P_SL),    # above rich → clamps to rich
        (6.0, 0.0),      # vacuum
        (6.0, P_SL/2),   # mid altitude
    ],
)
def test_isp_parity(of, p_amb):
    spec = _default_spec()
    cpp = he.isp_at_of_and_ambient(spec, of, p_amb)
    py  = py_isp(spec, of, p_amb)
    assert cpp == pytest.approx(py, rel=1e-12)


def test_initial_fuel_mass_parity():
    spec = _default_spec()
    cpp = he.initial_fuel_mass_kg(spec)
    py  = (spec.fuel_density_kg_m3
           * PI * spec.grain_length_m
           * (spec.grain_outer_radius_m**2
              - spec.initial_port_radius_m**2))
    assert cpp == pytest.approx(py, rel=1e-12)


# ─────────────────────── End-to-end behaviour ───────────────────────


def _cmd(mdot, p=P_SL):
    inp = he.HybridEngineInputs()
    inp.oxidizer_flow_command_kg_s = mdot
    inp.ambient_pressure_Pa = p
    return inp


def test_disarmed_no_thrust():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    s = e.step(_cmd(0.5), 0.01)
    assert s.thrust_N == 0.0
    assert not s.is_running


def test_armed_produces_thrust():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    e.arm()
    s = e.step(_cmd(0.5), 0.01)
    assert s.thrust_N > 0.0
    assert s.is_running


def test_disarm_stops_thrust():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    e.arm()
    e.step(_cmd(0.5), 0.01)
    e.disarm()
    s = e.step(_cmd(0.5), 0.01)
    assert s.thrust_N == 0.0
    assert not s.is_running


def test_zero_ox_flow_zeros_thrust():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    e.arm()
    s = e.step(_cmd(0.0), 0.01)
    assert s.thrust_N == 0.0


def test_ox_flow_clamped_to_max():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(5.0)
    e.arm()
    s = e.step(_cmd(10.0), 0.01)
    assert s.oxidizer_flow_kg_s == pytest.approx(1.0, rel=1e-9)


def test_port_grows_during_burn():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    e.arm()
    r0 = e.state.port_radius_m
    for _ in range(50):
        e.step(_cmd(0.5), 0.05)
    assert e.state.port_radius_m > r0


def test_oxidizer_drains():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(0.10)
    e.arm()
    for _ in range(200):
        e.step(_cmd(0.3), 0.05)
    assert e.state.oxidizer_mass_remaining_kg == 0.0


def test_impulse_monotonic():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    e.arm()
    last = 0.0
    for _ in range(50):
        e.step(_cmd(0.3), 0.01)
        assert e.state.cumulative_impulse_Ns >= last - 1e-12
        last = e.state.cumulative_impulse_Ns


def test_of_drift_grows_at_constant_ox_flow():
    """Marxman with n=0.65 → mdot_fuel ∝ r^(-0.30) at fixed mdot_ox →
    O/F INCREASES as the port opens (canonical hybrid drift)."""
    e = he.HybridEngine(_default_spec())
    e.load_propellant(5.0)
    e.arm()
    e.step(_cmd(0.5), 0.01)
    of_initial = e.state.of_ratio
    for _ in range(200):
        e.step(_cmd(0.5), 0.05)
    of_late = e.state.of_ratio
    assert of_late > of_initial


def test_thrust_higher_in_vacuum():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    e.arm()
    s_sl = e.step(_cmd(0.5, P_SL), 0.01)
    F_sl = s_sl.thrust_N
    s_vac = e.step(_cmd(0.5, 0.0), 0.01)
    F_vac = s_vac.thrust_N
    assert F_vac > F_sl


def test_thrust_matches_mdot_total_isp_g0():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    e.arm()
    s = e.step(_cmd(0.5), 0.01)
    expected = (s.oxidizer_flow_kg_s + s.fuel_flow_kg_s) * s.isp_s * G0
    assert s.thrust_N == pytest.approx(expected, rel=1e-9)


def test_depleted_verdict_after_full_burn():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(0.05)
    e.arm()
    for _ in range(5000):
        e.step(_cmd(0.5), 0.05)
    assert e.verdict() == he.HybridEngineVerdict.Depleted


# ─────────────────────── Spec validation parity ─────────────────────


def test_zero_density_raises():
    spec = _default_spec()
    spec.fuel_density_kg_m3 = 0.0
    with pytest.raises(ValueError):
        he.HybridEngine(spec)


def test_port_larger_than_outer_raises():
    spec = _default_spec()
    spec.initial_port_radius_m = spec.grain_outer_radius_m
    with pytest.raises(ValueError):
        he.HybridEngine(spec)


def test_step_before_load_raises():
    e = he.HybridEngine(_default_spec())
    with pytest.raises(RuntimeError):
        e.step(_cmd(0.5), 0.01)


def test_zero_dt_raises():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    with pytest.raises(ValueError):
        e.step(_cmd(0.5), 0.0)


def test_non_finite_input_raises():
    e = he.HybridEngine(_default_spec())
    e.load_propellant(2.0)
    bad = he.HybridEngineInputs()
    bad.oxidizer_flow_command_kg_s = float("nan")
    bad.ambient_pressure_Pa = P_SL
    with pytest.raises(ValueError):
        e.step(bad, 0.01)
