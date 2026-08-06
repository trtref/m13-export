"""AblationModel parity — Python ↔ C++ closed-form check.

Source: ``core_cpp/src/dynamics/ablation_model.cpp``.

Coverage:

  * `mass_flux_kg_s_m2` matches the analytical η·q/Q formula bit-exactly.
  * Charring materials below the pyrolysis threshold give zero flux.
  * `step()` integrates correctly for a constant-flux probe — closed-
    form Δm, Δs, ΔCG match.
  * Linear-superposition: 10×0.1 s steps equal 1×1.0 s step.
  * CG shift sign is negative (nose ablation moves CG aft).
  * `fraction_remaining` clamps at 0 once the recession exceeds the
    spec limit.
  * Constructor / step input validators raise ``AblationError``.

@req SR-AER-ABL-001
@req SR-AER-ABL-002
@req SR-AER-ABL-003
@req SR-AER-ABL-004
"""

from __future__ import annotations

import numpy as np
import pytest

import m13_py


abl = m13_py.ablation


def _carbon_carbon() -> "abl.AblationMaterial":
    m = abl.AblationMaterial()
    m.heat_of_ablation_J_kg = 2.0e7
    m.density_kg_m3 = 1750.0
    m.efficiency = 0.7
    m.mode = abl.AblationMode.Sublimation
    return m


def _pica() -> "abl.AblationMaterial":
    m = abl.AblationMaterial()
    m.heat_of_ablation_J_kg = 4.5e7
    m.density_kg_m3 = 240.0
    m.efficiency = 0.6
    m.mode = abl.AblationMode.Charring
    m.t_pyrolysis_K = 870.0
    return m


def _default_geom() -> "abl.AblationGeometry":
    g = abl.AblationGeometry()
    g.x_nose_m = 0.50
    g.exposed_area_m2 = 0.01
    g.total_mass_initial_kg = 100.0
    return g


# ---------------------------------------------------------------------------
# 1. Static helper — Tauber Table-2 reference values.
# ---------------------------------------------------------------------------
def test_mass_flux_matches_tauber_carbon_carbon() -> None:
    """C-C @ q=5 MW/m² ⇒ ṁ" = 0.7·5e6 / 2e7 = 0.175 kg/(s·m²)."""
    flux = abl.mass_flux_kg_s_m2(_carbon_carbon(), 5.0e6, 1500.0)
    np.testing.assert_allclose(flux, 0.175, atol=1e-12)


def test_mass_flux_matches_tauber_pica() -> None:
    flux = abl.mass_flux_kg_s_m2(_pica(), 5.0e6, 1500.0)
    np.testing.assert_allclose(flux, 0.6 * 5.0e6 / 4.5e7, atol=1e-12)


def test_charring_below_pyrolysis_returns_zero() -> None:
    flux = abl.mass_flux_kg_s_m2(_pica(), 5.0e6, 500.0)
    assert flux == 0.0


def test_negative_or_zero_flux_returns_zero() -> None:
    assert abl.mass_flux_kg_s_m2(_carbon_carbon(), 0.0, 1500.0) == 0.0
    assert abl.mass_flux_kg_s_m2(_carbon_carbon(), -1e6, 1500.0) == 0.0


# ---------------------------------------------------------------------------
# 2. Forward-Euler step — closed-form reference values.
# ---------------------------------------------------------------------------
def test_one_second_step_matches_closed_form() -> None:
    """A 1 s step at 5 MW/m² with C-C / 0.01 m² / 100 kg / x_nose=0.5 m."""
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    inputs = abl.AblationStepInputs()
    inputs.stagnation_heat_flux_W_m2 = 5.0e6
    inputs.surface_temperature_K = 1500.0

    s = model.step(inputs, 1.0)
    np.testing.assert_allclose(s.mass_loss_kg, 1.75e-3, atol=1e-12)
    np.testing.assert_allclose(s.recession_m, 1.0e-4, atol=1e-12)
    np.testing.assert_allclose(s.cg_shift_x_m, -8.75e-6, atol=1e-12)
    np.testing.assert_allclose(s.last_mdot_kg_s, 1.75e-3, atol=1e-12)


def test_step_linear_superposition() -> None:
    """N steps of dt = T/N reproduce a single step of dt = T."""
    inputs = abl.AblationStepInputs()
    inputs.stagnation_heat_flux_W_m2 = 5.0e6
    inputs.surface_temperature_K = 1500.0

    one = abl.AblationModel(_carbon_carbon(), _default_geom())
    one.step(inputs, 1.0)

    many = abl.AblationModel(_carbon_carbon(), _default_geom())
    for _ in range(10):
        many.step(inputs, 0.1)

    np.testing.assert_allclose(one.state.mass_loss_kg,
                                 many.state.mass_loss_kg, atol=1e-12)
    np.testing.assert_allclose(one.state.recession_m,
                                 many.state.recession_m, atol=1e-12)
    np.testing.assert_allclose(one.state.cg_shift_x_m,
                                 many.state.cg_shift_x_m, atol=1e-12)


def test_cg_shift_is_negative_when_nose_ablates() -> None:
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    inputs = abl.AblationStepInputs()
    inputs.stagnation_heat_flux_W_m2 = 5.0e6
    inputs.surface_temperature_K = 1500.0
    model.step(inputs, 5.0)
    assert model.state.cg_shift_x_m < 0.0


def test_zero_flux_stays_pristine() -> None:
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    inputs = abl.AblationStepInputs()
    inputs.stagnation_heat_flux_W_m2 = 0.0
    inputs.surface_temperature_K = 1500.0
    for _ in range(100):
        model.step(inputs, 0.01)
    assert model.state.mass_loss_kg == 0.0
    assert model.state.recession_m == 0.0
    assert model.state.cg_shift_x_m == 0.0


# ---------------------------------------------------------------------------
# 3. Reset + `fraction_remaining`.
# ---------------------------------------------------------------------------
def test_reset_clears_state() -> None:
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    inputs = abl.AblationStepInputs()
    inputs.stagnation_heat_flux_W_m2 = 5.0e6
    inputs.surface_temperature_K = 1500.0
    model.step(inputs, 1.0)
    assert model.state.mass_loss_kg > 0.0
    model.reset()
    assert model.state.mass_loss_kg == 0.0
    assert model.state.recession_m == 0.0
    assert model.state.cg_shift_x_m == 0.0
    assert model.state.simulation_time_s == 0.0


def test_fraction_remaining_clamps_to_zero_when_burned_through() -> None:
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    inputs = abl.AblationStepInputs()
    inputs.stagnation_heat_flux_W_m2 = 5.0e7   # 10× harder
    inputs.surface_temperature_K = 1500.0
    for _ in range(1000):
        model.step(inputs, 1.0)
    assert model.fraction_remaining(0.001) == 0.0


def test_fraction_remaining_starts_at_one() -> None:
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    np.testing.assert_allclose(model.fraction_remaining(0.005), 1.0,
                                 atol=1e-12)


# ---------------------------------------------------------------------------
# 4. Constructor / step validators raise.
# ---------------------------------------------------------------------------
def test_construction_rejects_bad_efficiency() -> None:
    mat = _carbon_carbon()
    mat.efficiency = 0.0
    with pytest.raises(abl.AblationError):
        abl.AblationModel(mat, _default_geom())


def test_construction_rejects_zero_area() -> None:
    geom = _default_geom()
    geom.exposed_area_m2 = 0.0
    with pytest.raises(abl.AblationError):
        abl.AblationModel(_carbon_carbon(), geom)


def test_step_rejects_non_positive_dt() -> None:
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    inputs = abl.AblationStepInputs()
    inputs.stagnation_heat_flux_W_m2 = 5.0e6
    inputs.surface_temperature_K = 1500.0
    with pytest.raises(abl.AblationError):
        model.step(inputs, 0.0)
    with pytest.raises(abl.AblationError):
        model.step(inputs, -0.1)


def test_fraction_remaining_rejects_bad_limit() -> None:
    model = abl.AblationModel(_carbon_carbon(), _default_geom())
    with pytest.raises(abl.AblationError):
        model.fraction_remaining(0.0)
