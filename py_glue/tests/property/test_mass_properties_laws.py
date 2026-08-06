"""Mass-property algebra laws.

C++ source: `core_cpp/include/jihad/dynamics/mass_properties.hpp` (Phase 2).

The binding exposes the **full 3D** parallel axis theorem:

    I'(o) = I_cm + m · (‖r‖² · I₃ − r r^T)

where r is the offset vector. The properties below derive from this.

Coverage:
  * Symmetry of the result (I = I^T).
  * Identity at zero offset.
  * Linearity in the input inertia.
  * Symmetry under r → −r.
  * Result is positive semi-definite when I_cm is.

@req SR-BEN-060
"""

from __future__ import annotations

import math

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

from m13_py import mass_properties as mp
from py_glue.tests.property.strategies import (
    finite_floats, valid_distance_m, valid_mass_kg,
)


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------
def _symmetric_inertia_3x3() -> st.SearchStrategy[np.ndarray]:
    """Random symmetric positive-semi-definite 3x3 tensor.

    Built as A·A^T + αI so it is always PSD with bounded entries.
    """
    a = finite_floats(min_value=-3.0, max_value=3.0)
    return st.tuples(
        a, a, a, a, a, a, a, a, a,  # 9 entries for A
        finite_floats(min_value=0.1, max_value=5.0),  # α
    ).map(_build_psd)


def _build_psd(t: tuple) -> np.ndarray:
    *vals, alpha = t
    A = np.asarray(vals, dtype=np.float64).reshape(3, 3, order="F").copy(order="F")
    M = A @ A.T + alpha * np.eye(3)
    return np.asfortranarray(M)


def _offset_3() -> st.SearchStrategy[np.ndarray]:
    return st.tuples(
        valid_distance_m(), valid_distance_m(), valid_distance_m(),
    ).map(lambda t: np.asarray(t, dtype=np.float64))


# ---------------------------------------------------------------------------
# Group 1 — formula correctness vs the textbook expression.
# ---------------------------------------------------------------------------
@given(_symmetric_inertia_3x3(), valid_mass_kg(), _offset_3())
def test_parallel_axis_matches_formula(I_cm: np.ndarray, mass: float,
                                       offset: np.ndarray) -> None:
    expected = I_cm + mass * ((offset @ offset) * np.eye(3) - np.outer(offset, offset))
    actual = np.asarray(mp.parallel_axis_theorem(I_cm, mass, offset),
                        dtype=np.float64)
    np.testing.assert_allclose(actual, expected, atol=1e-9, rtol=1e-9)


@given(_symmetric_inertia_3x3(), valid_mass_kg())
def test_parallel_axis_zero_offset_is_identity(I_cm: np.ndarray,
                                               mass: float) -> None:
    out = np.asarray(mp.parallel_axis_theorem(I_cm, mass, np.zeros(3)),
                     dtype=np.float64)
    np.testing.assert_allclose(out, I_cm, atol=1e-12, rtol=1e-12)


# ---------------------------------------------------------------------------
# Group 2 — symmetry properties of the result.
# ---------------------------------------------------------------------------
@given(_symmetric_inertia_3x3(), valid_mass_kg(), _offset_3())
def test_result_is_symmetric(I_cm: np.ndarray, mass: float,
                             offset: np.ndarray) -> None:
    out = np.asarray(mp.parallel_axis_theorem(I_cm, mass, offset),
                     dtype=np.float64)
    np.testing.assert_allclose(out, out.T, atol=1e-12, rtol=1e-12)


@given(_symmetric_inertia_3x3(), valid_mass_kg(), _offset_3())
def test_result_invariant_under_offset_negation(I_cm: np.ndarray,
                                                mass: float,
                                                offset: np.ndarray) -> None:
    pos = np.asarray(mp.parallel_axis_theorem(I_cm, mass, offset),
                     dtype=np.float64)
    neg = np.asarray(mp.parallel_axis_theorem(I_cm, mass, -offset),
                     dtype=np.float64)
    np.testing.assert_allclose(pos, neg, atol=1e-12, rtol=1e-12)


# ---------------------------------------------------------------------------
# Group 3 — algebraic linearity.
# ---------------------------------------------------------------------------
@given(_symmetric_inertia_3x3(), _symmetric_inertia_3x3(),
       valid_mass_kg(), _offset_3())
def test_linear_in_inertia(I_a: np.ndarray, I_b: np.ndarray,
                           mass: float, offset: np.ndarray) -> None:
    """par(I_a + I_b, m, r) = par(I_a, m, r) + (I_b — same correction is
    only added once → effectively par(I_b, m, 0))."""
    big = np.asarray(mp.parallel_axis_theorem(np.asfortranarray(I_a + I_b),
                                              mass, offset),
                     dtype=np.float64)
    a = np.asarray(mp.parallel_axis_theorem(I_a, mass, offset),
                   dtype=np.float64)
    delta = big - a
    np.testing.assert_allclose(delta, I_b, atol=1e-9, rtol=1e-9)


# ---------------------------------------------------------------------------
# Group 4 — physical sanity.
# ---------------------------------------------------------------------------
@given(_symmetric_inertia_3x3(), valid_mass_kg(), _offset_3())
def test_result_is_positive_semi_definite(I_cm: np.ndarray, mass: float,
                                          offset: np.ndarray) -> None:
    """Eigenvalues of the translated inertia tensor must be ≥ 0."""
    out = np.asarray(mp.parallel_axis_theorem(I_cm, mass, offset),
                     dtype=np.float64)
    eigvals = np.linalg.eigvalsh(out)
    assert eigvals.min() >= -1e-9


@given(_symmetric_inertia_3x3(), valid_mass_kg(), _offset_3())
def test_diagonal_increases_with_offset(I_cm: np.ndarray, mass: float,
                                        offset: np.ndarray) -> None:
    """Trace(I') = Trace(I_cm) + 2·m·‖r‖² ≥ Trace(I_cm)."""
    out = np.asarray(mp.parallel_axis_theorem(I_cm, mass, offset),
                     dtype=np.float64)
    expected_delta = 2.0 * mass * float(offset @ offset)
    actual_delta = float(np.trace(out)) - float(np.trace(I_cm))
    assert math.isclose(actual_delta, expected_delta,
                        rel_tol=1e-9, abs_tol=1e-9)


@given(_symmetric_inertia_3x3(), valid_mass_kg(), _offset_3())
def test_result_finite(I_cm: np.ndarray, mass: float,
                       offset: np.ndarray) -> None:
    out = np.asarray(mp.parallel_axis_theorem(I_cm, mass, offset),
                     dtype=np.float64)
    assert np.all(np.isfinite(out))
