# SPDX-License-Identifier: Apache-2.0
"""R3.6.1 parity tests — Python bindings vs the C++ ground truth.

The C++ side is the source of truth. The Python implementation here is a
pure-Python re-derivation of the same physics; we then compare the two
under bit-tight tolerances. ULP ≤ 4 for transcendental-free arithmetic.

@req SR-PER-002, SR-ENV-001, SR-ENV-002, SR-ENV-003
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from m13_py import thermal as t_native


# ─────────────────────── Pure-Python reference ──────────────────────

K_SG = 1.7415e-4
SIGMA = 5.670374419e-8


def py_sutton_graves(rho: float, V: float, R_n: float) -> float:
    if rho <= 0.0 or V <= 0.0 or R_n <= 0.0:
        return 0.0
    return K_SG * math.sqrt(rho / R_n) * V * V * V


def py_step_one_node(
    T_K: float,
    *,
    mass: float,
    cp: float,
    area: float,
    emissivity: float,
    absorptivity: float,
    aero_frac: float,
    rho: float,
    V: float,
    R_n: float,
    solar_zenith: float,
    solar_flux: float,
    sink_T: float,
    dt: float,
) -> float:
    """Forward Euler, single-node, no inter-node conductance.
    Mirrors `ThermalModel::step` for one component.
    """
    q_aero = aero_frac * py_sutton_graves(rho, V, R_n)
    q_solar = max(0.0, math.cos(solar_zenith)) * solar_flux * absorptivity
    Q_in = (q_aero + q_solar) * area
    Q_rad = emissivity * SIGMA * area * (T_K**4 - sink_T**4)
    dT = (Q_in - Q_rad) / (mass * cp)
    return T_K + dt * dT


# ─────────────────────── Sutton-Graves parity ───────────────────────


@pytest.mark.parametrize(
    "rho, V, Rn",
    [
        (3.0e-4, 11000.0, 0.50),    # Apollo-CM peak heating
        (1.0e-3, 7500.0, 0.30),
        (5.0e-2, 3000.0, 0.10),
        (1.0, 500.0, 0.05),
        (0.05, 2000.0, 1.0),
    ],
)
def test_sutton_graves_matches_python(rho: float, V: float, Rn: float) -> None:
    cpp = t_native.sutton_graves_flux(rho, V, Rn)
    py = py_sutton_graves(rho, V, Rn)
    assert cpp == pytest.approx(py, rel=1e-12, abs=1e-9)


def test_sutton_graves_returns_zero_for_invalid_inputs() -> None:
    assert t_native.sutton_graves_flux(0.0, 1000.0, 0.1) == 0.0
    assert t_native.sutton_graves_flux(1.0, 0.0, 0.1) == 0.0
    assert t_native.sutton_graves_flux(1.0, 1000.0, 0.0) == 0.0
    assert t_native.sutton_graves_flux(-1.0, 1000.0, 0.1) == 0.0


# ─────────────────────── Single-node step parity ────────────────────


def _make_single_node_model(
    *,
    mass: float = 5.0,
    cp: float = 900.0,
    emissivity: float = 0.85,
    absorptivity: float = 0.30,
    area: float = 0.05,
    aero_frac: float = 1.0,
    t_max: float = 350.0,
    nose_radius: float = 0.30,
    solar_flux: float = 1361.0,
    sink_T: float = 220.0,
):
    spec = t_native.ThermalComponentSpec()
    spec.name = "avionics"
    spec.mass_kg = mass
    spec.specific_heat_J_kgK = cp
    spec.emissivity = emissivity
    spec.absorptivity_solar = absorptivity
    spec.exposed_area_m2 = area
    spec.t_min_K = 218.15
    spec.t_max_K = t_max
    spec.aero_heat_fraction = aero_frac
    cfg = t_native.ThermalConfig()
    cfg.nose_radius_m = nose_radius
    cfg.solar_flux_W_m2 = solar_flux
    cfg.sink_temperature_K = sink_T
    return t_native.ThermalModel([spec], cfg), spec, cfg


def test_step_no_input_radiates_to_sink() -> None:
    m, spec, cfg = _make_single_node_model()
    m.initialize(np.array([300.0]))
    inp = t_native.ThermalStepInputs()
    inp.airspeed_m_s = 0.0
    inp.density_kg_m3 = 0.0
    inp.solar_zenith_rad = math.pi  # back-side, no solar
    s = m.step(inp, 0.5)

    py_T = py_step_one_node(
        300.0,
        mass=spec.mass_kg, cp=spec.specific_heat_J_kgK,
        area=spec.exposed_area_m2,
        emissivity=spec.emissivity,
        absorptivity=spec.absorptivity_solar,
        aero_frac=spec.aero_heat_fraction,
        rho=0.0, V=0.0, R_n=cfg.nose_radius_m,
        solar_zenith=math.pi,
        solar_flux=cfg.solar_flux_W_m2,
        sink_T=cfg.sink_temperature_K,
        dt=0.5,
    )
    assert float(s.component_temps_K[0]) == pytest.approx(py_T, rel=1e-12)
    # Sanity: with no inputs and T > sink, radiation cools the node.
    assert float(s.component_temps_K[0]) < 300.0


def test_step_aero_heating_dominates_at_hypersonic() -> None:
    m, spec, cfg = _make_single_node_model(emissivity=0.0)  # no rad loss
    m.initialize(np.array([300.0]))
    inp = t_native.ThermalStepInputs()
    inp.airspeed_m_s = 2000.0
    inp.density_kg_m3 = 0.5
    inp.solar_zenith_rad = math.pi  # no solar
    s = m.step(inp, 0.1)

    py_T = py_step_one_node(
        300.0,
        mass=spec.mass_kg, cp=spec.specific_heat_J_kgK,
        area=spec.exposed_area_m2,
        emissivity=0.0, absorptivity=spec.absorptivity_solar,
        aero_frac=spec.aero_heat_fraction,
        rho=0.5, V=2000.0, R_n=cfg.nose_radius_m,
        solar_zenith=math.pi,
        solar_flux=cfg.solar_flux_W_m2,
        sink_T=cfg.sink_temperature_K,
        dt=0.1,
    )
    assert float(s.component_temps_K[0]) == pytest.approx(py_T, rel=1e-10)
    assert float(s.component_temps_K[0]) > 300.0


def test_step_solar_heating_zenith_clamped() -> None:
    m, spec, cfg = _make_single_node_model(emissivity=0.0)
    m.initialize(np.array([280.0]))
    inp = t_native.ThermalStepInputs()
    inp.airspeed_m_s = 0.0
    inp.density_kg_m3 = 0.0
    inp.solar_zenith_rad = 0.0  # sun overhead → cos = 1
    s = m.step(inp, 1.0)

    py_T = py_step_one_node(
        280.0,
        mass=spec.mass_kg, cp=spec.specific_heat_J_kgK,
        area=spec.exposed_area_m2,
        emissivity=0.0, absorptivity=spec.absorptivity_solar,
        aero_frac=spec.aero_heat_fraction,
        rho=0.0, V=0.0, R_n=cfg.nose_radius_m,
        solar_zenith=0.0,
        solar_flux=cfg.solar_flux_W_m2,
        sink_T=cfg.sink_temperature_K,
        dt=1.0,
    )
    assert float(s.component_temps_K[0]) == pytest.approx(py_T, rel=1e-12)
    assert float(s.component_temps_K[0]) > 280.0


def test_step_solar_eclipse_no_heat() -> None:
    """cos(zenith) clamped to 0 when sun is below horizon."""
    m_rad, _, _ = _make_single_node_model(emissivity=0.0, absorptivity=0.30)
    m_eclipse, _, _ = _make_single_node_model(emissivity=0.0, absorptivity=0.0)
    for m in (m_rad, m_eclipse):
        m.initialize(np.array([280.0]))
    inp = t_native.ThermalStepInputs()
    inp.solar_zenith_rad = math.pi          # sun on back side
    s_rad = m_rad.step(inp, 1.0)
    s_eclipse = m_eclipse.step(inp, 1.0)
    # Both should produce the same T because solar contribution is clamped 0.
    assert float(s_rad.component_temps_K[0]) == pytest.approx(
        float(s_eclipse.component_temps_K[0]), rel=1e-12)


# ─────────────────────── Envelope check parity ──────────────────────


def test_envelope_check_under_max_is_nominal() -> None:
    m, _, _ = _make_single_node_model(t_max=400.0)
    m.initialize(np.array([300.0]))
    chk = m.check_envelope()
    assert not chk.envelope_violated
    assert chk.worst_margin >= 1.0


def test_envelope_check_over_max_is_violated() -> None:
    m, spec, _ = _make_single_node_model(t_max=300.0)
    m.initialize(np.array([330.0]))
    chk = m.check_envelope()
    assert chk.envelope_violated
    # `violated_components` is a list of human-readable names.
    assert spec.name in chk.violated_components


# ─────────────────────── Stiffness ratio ────────────────────────────


def test_stiffness_ratio_shrinks_as_dt_grows() -> None:
    # stiffness_ratio = smallest_tau / dt, which is finite only when there
    # is at least one inter-node conductance.  Build a 2-node model so the
    # ratio is well-defined.
    s1 = t_native.ThermalComponentSpec()
    s1.name = "a"; s1.mass_kg = 1.0; s1.specific_heat_J_kgK = 900.0
    s1.exposed_area_m2 = 0.0; s1.emissivity = 0.0; s1.t_max_K = 600.0
    s2 = t_native.ThermalComponentSpec()
    s2.name = "b"; s2.mass_kg = 1.0; s2.specific_heat_J_kgK = 900.0
    s2.exposed_area_m2 = 0.0; s2.emissivity = 0.0; s2.t_max_K = 600.0
    cfg = t_native.ThermalConfig()
    m = t_native.ThermalModel([s1, s2], cfg)
    m.add_conductance(0, 1, 50.0)            # tau = 900 / 50 = 18 s
    m.initialize(np.array([300.0, 300.0]))
    r1 = m.stiffness_ratio(1.0)              # 18
    r2 = m.stiffness_ratio(10.0)             # 1.8
    assert r1 > r2
    # Closed-form check on the analytical tau.
    assert r1 == pytest.approx(900.0 / 50.0 / 1.0, rel=1e-12)


# ─────────────────────── Multi-node conductance ─────────────────────


def test_two_node_conductance_drives_equilibration() -> None:
    s1 = t_native.ThermalComponentSpec()
    s1.name = "hot"; s1.mass_kg = 1.0; s1.specific_heat_J_kgK = 900.0
    s1.exposed_area_m2 = 0.0; s1.emissivity = 0.0  # radiationless
    s1.t_max_K = 600.0
    s2 = t_native.ThermalComponentSpec()
    s2.name = "cold"; s2.mass_kg = 1.0; s2.specific_heat_J_kgK = 900.0
    s2.exposed_area_m2 = 0.0; s2.emissivity = 0.0
    s2.t_max_K = 600.0
    cfg = t_native.ThermalConfig()
    m = t_native.ThermalModel([s1, s2], cfg)
    m.add_conductance(0, 1, 50.0)            # 50 W/K coupling
    m.initialize(np.array([400.0, 300.0]))

    inp = t_native.ThermalStepInputs()
    inp.solar_zenith_rad = math.pi
    for _ in range(200):
        m.step(inp, 0.5)
    Tf = m.state.component_temps_K
    # Hot node cools, cold node warms, both converge near average.
    assert Tf[0] < 400.0
    assert Tf[1] > 300.0
    assert abs(Tf[0] - Tf[1]) < 5.0          # near-equilibrium after 100 s
