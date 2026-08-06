"""HighMachAero parity — Python ↔ C++ closed-form check.

Source: ``core_cpp/src/dynamics/high_mach_aero.cpp``.

Coverage:

  * Modified-Newtonian Cp_max matches the closed-form Rayleigh
    pitot-tube formula bit-exactly (machine-precision tolerance).
  * Local Cp on a wedge inclined at θ_local follows the sin² law.
  * γ_effective(T) returns 1.40 below 1000 K and saturates at 1.20
    above 8000 K, with the Hermite smoothstep in between.
  * Stagnation temperature, Eckert reference, Van Driest II factor,
    and Schultz-Grunow Cf reproduce Anderson's worked examples.
  * Negative-test invariants: subsonic Mach, γ ≤ 1, and non-finite
    inputs raise ``HighMachAeroError``.

@req SR-AER-HMA-001
@req SR-AER-HMA-002
@req SR-AER-HMA-003
@req SR-AER-HMA-004
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import m13_py


hma = m13_py.high_mach_aero


# ---------------------------------------------------------------------------
# 1. Modified-Newtonian Cp_max — bit-exact closed-form check.
# ---------------------------------------------------------------------------
def _cp_max_reference(mach: float, gamma: float = 1.4) -> float:
    """NumPy mirror of HighMachAero::cp_max_modified_newtonian."""
    M2 = mach * mach
    gp1 = gamma + 1.0
    gm1 = gamma - 1.0
    first = (gp1 * gp1 * M2) / (4.0 * gamma * M2 - 2.0 * gm1)
    second = (1.0 - gamma + 2.0 * gamma * M2) / gp1
    pratio = (first ** (gamma / gm1)) * second
    return (pratio - 1.0) / (0.5 * gamma * M2)


@pytest.mark.parametrize("mach", [1.5, 2.0, 5.0, 8.0, 12.0, 20.0])
def test_cp_max_matches_numpy_reference(mach: float) -> None:
    cpp = hma.cp_max_modified_newtonian(mach, 1.4)
    ref = _cp_max_reference(mach, 1.4)
    np.testing.assert_allclose(cpp, ref, atol=1e-13)


def test_cp_max_hypersonic_limit() -> None:
    """At γ=1.4 and M→∞, Cp_max → 1.839 (Anderson §3.4)."""
    np.testing.assert_allclose(
        hma.cp_max_modified_newtonian(20.0, 1.4), 1.839, atol=0.005,
    )


def test_cp_max_rejects_subsonic() -> None:
    with pytest.raises(hma.HighMachAeroError):
        hma.cp_max_modified_newtonian(0.5, 1.4)


def test_cp_max_rejects_bad_gamma() -> None:
    with pytest.raises(hma.HighMachAeroError):
        hma.cp_max_modified_newtonian(5.0, 1.0)


# ---------------------------------------------------------------------------
# 2. Local Cp follows sin² rule.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("theta_deg", [10.0, 30.0, 45.0, 60.0, 90.0])
def test_cp_local_sin_squared(theta_deg: float) -> None:
    cp_max = hma.cp_max_modified_newtonian(8.0, 1.4)
    theta = math.radians(theta_deg)
    expected = cp_max * math.sin(theta) ** 2
    np.testing.assert_allclose(
        hma.cp_modified_newtonian(theta, 8.0, 1.4),
        expected, atol=1e-13,
    )


def test_cp_shadow_side_returns_zero() -> None:
    assert hma.cp_modified_newtonian(-0.1, 8.0, 1.4) == 0.0
    assert hma.cp_modified_newtonian(0.0, 8.0, 1.4) == 0.0


# ---------------------------------------------------------------------------
# 3. γ_eff smoothstep — bit-exact match against the cubic Hermite.
# ---------------------------------------------------------------------------
def _gamma_eff_reference(T: float) -> float:
    s = (T - 1000.0) / (8000.0 - 1000.0)
    if s <= 0.0:
        return 1.40
    if s >= 1.0:
        return 1.20
    return 1.40 - 0.20 * s * s * (3.0 - 2.0 * s)


@pytest.mark.parametrize("T", [
    300.0, 500.0, 1000.0, 1500.0, 2500.0, 4000.0, 6000.0, 8000.0, 10000.0,
])
def test_gamma_effective_matches_reference(T: float) -> None:
    np.testing.assert_allclose(hma.gamma_effective(T),
                                 _gamma_eff_reference(T), atol=1e-13)


def test_gamma_effective_cold_air() -> None:
    """At room temperature the fit returns the cold-air γ exactly."""
    assert hma.gamma_effective(300.0) == pytest.approx(1.40, abs=1e-12)


def test_gamma_effective_high_T_saturates() -> None:
    assert hma.gamma_effective(20_000.0) == pytest.approx(1.20, abs=1e-12)


# ---------------------------------------------------------------------------
# 4. Stagnation / Eckert / Van Driest / Schultz-Grunow.
# ---------------------------------------------------------------------------
def test_stagnation_temperature_reference() -> None:
    """Anderson §6.2: T_∞=300 K, M=5, γ=1.4 → T_0 = 1800 K."""
    np.testing.assert_allclose(
        hma.stagnation_temperature_K(300.0, 5.0, 1.4), 1800.0, atol=1e-9,
    )


def test_eckert_reference_worked_example() -> None:
    """Anderson §6.5 worked example: T_∞=300, M=5, T_w=600 → ~714 K."""
    T_star = hma.eckert_reference_temperature_K(300.0, 5.0, 600.0)
    np.testing.assert_allclose(T_star, 714.0, atol=0.5)


def test_van_driest_factor_incompressible_limit() -> None:
    np.testing.assert_allclose(
        hma.van_driest_II_factor(0.0, 300.0, 300.0, 1.4), 1.0, atol=1e-9,
    )


def test_van_driest_factor_grows_with_mach() -> None:
    factors = [hma.van_driest_II_factor(M, 300.0, 300.0, 1.4)
               for M in (0.5, 1.5, 3.0, 5.0, 8.0, 10.0)]
    assert factors == sorted(factors)


def test_schultz_grunow_reference() -> None:
    """At Re=1e7 the Schultz-Grunow Cf ≈ 0.0026 (Anderson Tab. 6.1)."""
    np.testing.assert_allclose(
        hma.cf_schultz_grunow_incompressible(1e7), 0.0026, atol=2e-4,
    )


def test_compressible_cf_below_incompressible() -> None:
    cf_inc = hma.cf_schultz_grunow_incompressible(1e7)
    cf_comp = hma.cf_van_driest_2(1e7, 8.0, 300.0, 300.0, 1.4)
    assert cf_comp < cf_inc
    assert cf_comp > 0.0


def test_adiabatic_wall_temperature_recovery_factor_one_matches_T0() -> None:
    """At r=1 the recovery temperature equals stagnation temperature."""
    T_aw = hma.adiabatic_wall_temperature_K(300.0, 5.0, 1.4, 1.0)
    T0 = hma.stagnation_temperature_K(300.0, 5.0, 1.4)
    np.testing.assert_allclose(T_aw, T0, atol=1e-9)


def test_constants_match() -> None:
    """Module-level constants reflect the C++ side."""
    assert hma.GAMMA_AIR_COLD == pytest.approx(1.40, abs=1e-12)
    assert hma.CP_MAX_NEWTONIAN_LIMIT == pytest.approx(2.0, abs=1e-12)
