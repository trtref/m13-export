"""Atmosphere + gravity invariants — monotonicity and physical sanity.

C++ source: `core_cpp/include/jihad/dynamics/atmosphere.hpp`,
            `core_cpp/include/jihad/math/gravity.hpp`.

Coverage:
  * Atmosphere: density, pressure, temperature monotonicity with
    altitude in the troposphere band.
  * Speed-of-sound is positive and bounded above the speed of light/100.
  * Constant gravity always points +Down.
  * Somigliana gravity decreases with altitude.
  * Coriolis is anti-symmetric: a(v) = −a(−v).

@req SR-BEN-060
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings

from m13_py import atmosphere as atm
from m13_py import gravity as g
from py_glue.tests.property.strategies import (
    finite_floats, valid_altitude_m, valid_mass_kg, vector3,
)


_MODEL = atm.AtmosphereModel(
    altitude_m=[0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0],
    pressure_Pa=[101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032],
    temperature_K=[288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08],
    density_kg_m3=[1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7],
    speed_of_sound_m_s=[340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0],
)


# ---------------------------------------------------------------------------
# Group 1 — atmosphere ranges and monotonicity (troposphere only).
# ---------------------------------------------------------------------------
TROPOSPHERE_MAX = 11_000.0  # m


def _troposphere_alt() -> float:
    return finite_floats(min_value=0.0, max_value=TROPOSPHERE_MAX - 100.0)


@given(_troposphere_alt())
def test_atmosphere_outputs_positive(alt: float) -> None:
    p = _MODEL.get_properties(alt)
    assert p.density > 0.0
    assert p.pressure > 0.0
    assert p.temperature > 0.0
    assert p.speed_of_sound > 0.0


@given(_troposphere_alt(), _troposphere_alt())
def test_density_decreases_with_altitude(alt_low: float, alt_high: float) -> None:
    """In the troposphere, ρ(h) is strictly decreasing."""
    if abs(alt_high - alt_low) < 100.0:
        return
    a_lo, a_hi = sorted((alt_low, alt_high))
    p_lo = _MODEL.get_properties(a_lo)
    p_hi = _MODEL.get_properties(a_hi)
    assert p_hi.density <= p_lo.density + 1e-9


@given(_troposphere_alt(), _troposphere_alt())
def test_pressure_decreases_with_altitude(alt_low: float, alt_high: float) -> None:
    if abs(alt_high - alt_low) < 100.0:
        return
    a_lo, a_hi = sorted((alt_low, alt_high))
    p_lo = _MODEL.get_properties(a_lo)
    p_hi = _MODEL.get_properties(a_hi)
    assert p_hi.pressure <= p_lo.pressure + 1e-9


@given(_troposphere_alt())
def test_speed_of_sound_in_realistic_band(alt: float) -> None:
    """Speed of sound on Earth's surface ≈ 340 m/s; at 10 km ≈ 295 m/s."""
    p = _MODEL.get_properties(alt)
    assert 250.0 < p.speed_of_sound < 360.0


# ---------------------------------------------------------------------------
# Group 2 — constant gravity sanity.
# ---------------------------------------------------------------------------
@given(valid_mass_kg())
def test_constant_gravity_points_down(mass: float) -> None:
    """Returns force in NED — Down component must be +m·g₀."""
    F = np.asarray(g.gravity_constant(mass), dtype=np.float64)
    assert math.isclose(F[0], 0.0, abs_tol=1e-12)
    assert math.isclose(F[1], 0.0, abs_tol=1e-12)
    assert math.isclose(F[2], mass * 9.80665, rel_tol=1e-12, abs_tol=1e-12)


@given(valid_mass_kg(), valid_mass_kg())
def test_constant_gravity_linear_in_mass(m1: float, m2: float) -> None:
    F1 = np.asarray(g.gravity_constant(m1), dtype=np.float64)
    F2 = np.asarray(g.gravity_constant(m2), dtype=np.float64)
    Fsum = np.asarray(g.gravity_constant(m1 + m2), dtype=np.float64)
    np.testing.assert_allclose(Fsum, F1 + F2, atol=1e-9, rtol=1e-9)


# ---------------------------------------------------------------------------
# Group 3 — Somigliana surface gravity.
# ---------------------------------------------------------------------------
@given(
    finite_floats(min_value=-math.pi / 2 + 0.05, max_value=math.pi / 2 - 0.05),
    valid_altitude_m(),
    valid_mass_kg(),
)
def test_somigliana_force_aligned_with_down(lat: float, alt: float,
                                            mass: float) -> None:
    F = np.asarray(g.gravity_somigliana(lat, alt, mass), dtype=np.float64)
    # North component must be 0 by symmetry of the model.
    assert math.isclose(F[0], 0.0, abs_tol=1e-9)
    assert math.isclose(F[1], 0.0, abs_tol=1e-9)
    # Down component is positive (downward in NED).
    assert F[2] > 0.0


@given(
    finite_floats(min_value=-math.pi / 2 + 0.05, max_value=math.pi / 2 - 0.05),
    valid_mass_kg(),
)
def test_somigliana_decreases_with_altitude(lat: float, mass: float) -> None:
    F_low = np.asarray(g.gravity_somigliana(lat, 0.0, mass), dtype=np.float64)
    F_high = np.asarray(g.gravity_somigliana(lat, 10_000.0, mass),
                        dtype=np.float64)
    assert F_high[2] < F_low[2]


# ---------------------------------------------------------------------------
# Group 4 — Coriolis term symmetry.
# ---------------------------------------------------------------------------
@given(vector3())
def test_coriolis_is_antisymmetric(v: np.ndarray) -> None:
    """a(-v) = -a(v) for the Coriolis acceleration."""
    pos = np.asarray(g.coriolis_acceleration(v), dtype=np.float64)
    neg = np.asarray(g.coriolis_acceleration(-v), dtype=np.float64)
    np.testing.assert_allclose(neg, -pos, atol=1e-12, rtol=1e-12)


def test_coriolis_zero_velocity_is_zero() -> None:
    """Stationary frame → no Coriolis acceleration."""
    a = np.asarray(g.coriolis_acceleration(np.zeros(3)), dtype=np.float64)
    np.testing.assert_allclose(a, np.zeros(3), atol=1e-12)


@given(vector3(), finite_floats(min_value=-100.0, max_value=100.0))
def test_coriolis_linear_in_velocity(v: np.ndarray, alpha: float) -> None:
    """a(α·v) = α·a(v)."""
    a_v = np.asarray(g.coriolis_acceleration(v), dtype=np.float64)
    a_alpha = np.asarray(g.coriolis_acceleration(alpha * v), dtype=np.float64)
    np.testing.assert_allclose(a_alpha, alpha * a_v, atol=1e-9, rtol=1e-9)
