"""Quaternion algebra laws — proven across thousands of random samples.

The C++ side of these functions lives in `core_cpp/include/jihad/math/
quaternion.hpp`. Property failures here mean a bug in the production
binding, not in the test (the test asserts only universal truths).

Coverage:
  * Norm preservation under conjugation, multiplication, inversion.
  * Identity / inverse / associativity laws.
  * Rotation isometry (length-preserving + handedness).
  * Round-trips (Euler ↔ quaternion ↔ rotation matrix).
  * Slerp endpoints + bounded length.

@req SR-BEN-060
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, assume, given, settings

from m13_py import math as jm
from py_glue.tests.property.strategies import (  # noqa: E402
    quaternions, small_rotations, unit_vector3, vector3,
    finite_floats, small_floats,
)


_TOL = 1e-9
_TOL_LOOSE = 1e-7

QW, QX, QY, QZ = 0, 1, 2, 3


def _norm(q: np.ndarray) -> float:
    return float(np.linalg.norm(q))


def _qmul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.asarray(jm.quaternion_multiply(a, b), dtype=np.float64)


def _qconj(q: np.ndarray) -> np.ndarray:
    return np.asarray(jm.quaternion_conjugate(q), dtype=np.float64)


def _qrotate(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate v by q via R(q)·v — uses the production rotation matrix."""
    R = np.asarray(jm.quaternion_to_rotation_matrix(q), dtype=np.float64)
    return R @ v


# ---------------------------------------------------------------------------
# Group 1 — norm and conjugation.
# ---------------------------------------------------------------------------
@given(quaternions())
def test_unit_quaternion_norm_is_one(q: np.ndarray) -> None:
    assert math.isclose(_norm(q), 1.0, abs_tol=_TOL)


@given(quaternions())
def test_conjugate_preserves_norm(q: np.ndarray) -> None:
    qc = _qconj(q)
    assert math.isclose(_norm(qc), _norm(q), abs_tol=_TOL)


@given(quaternions())
def test_double_conjugate_is_identity(q: np.ndarray) -> None:
    qcc = _qconj(_qconj(q))
    np.testing.assert_allclose(qcc, q, atol=_TOL)


@given(quaternions())
def test_conjugate_negates_imaginary_components(q: np.ndarray) -> None:
    qc = _qconj(q)
    assert math.isclose(qc[QW], q[QW], abs_tol=_TOL)
    assert math.isclose(qc[QX], -q[QX], abs_tol=_TOL)
    assert math.isclose(qc[QY], -q[QY], abs_tol=_TOL)
    assert math.isclose(qc[QZ], -q[QZ], abs_tol=_TOL)


# ---------------------------------------------------------------------------
# Group 2 — multiplication algebra.
# ---------------------------------------------------------------------------
@given(quaternions(), quaternions())
def test_norm_multiplicative(q1: np.ndarray, q2: np.ndarray) -> None:
    """|q1 ⊗ q2| = |q1| × |q2|, hence still 1 for unit quaternions."""
    p = _qmul(q1, q2)
    assert math.isclose(_norm(p), _norm(q1) * _norm(q2), abs_tol=_TOL_LOOSE)


@given(quaternions(), quaternions(), quaternions())
def test_multiplication_associative(q1: np.ndarray, q2: np.ndarray, q3: np.ndarray) -> None:
    left = _qmul(_qmul(q1, q2), q3)
    right = _qmul(q1, _qmul(q2, q3))
    np.testing.assert_allclose(left, right, atol=_TOL_LOOSE)


@given(quaternions())
def test_inverse_via_conjugate_yields_identity(q: np.ndarray) -> None:
    """For unit q: q ⊗ q* = identity (1, 0, 0, 0)."""
    p = _qmul(q, _qconj(q))
    np.testing.assert_allclose(p, [1.0, 0.0, 0.0, 0.0], atol=_TOL_LOOSE)


# ---------------------------------------------------------------------------
# Group 3 — rotation isometry (length, handedness).
# ---------------------------------------------------------------------------
@given(quaternions(), vector3())
def test_rotation_preserves_length(q: np.ndarray, v: np.ndarray) -> None:
    v_rot = _qrotate(q, v)
    assert math.isclose(float(np.linalg.norm(v_rot)), float(np.linalg.norm(v)),
                        abs_tol=_TOL_LOOSE, rel_tol=1e-7)


@given(quaternions())
def test_rotation_matrix_determinant_is_plus_one(q: np.ndarray) -> None:
    R = np.asarray(jm.quaternion_to_rotation_matrix(q), dtype=np.float64)
    assert math.isclose(float(np.linalg.det(R)), 1.0, abs_tol=1e-9)


@given(quaternions())
def test_rotation_matrix_orthogonal(q: np.ndarray) -> None:
    R = np.asarray(jm.quaternion_to_rotation_matrix(q), dtype=np.float64)
    np.testing.assert_allclose(R @ R.T, np.eye(3), atol=_TOL_LOOSE)


@given(quaternions(), quaternions(), vector3())
def test_composition_equals_consecutive_rotation(
    q1: np.ndarray, q2: np.ndarray, v: np.ndarray,
) -> None:
    """rotate(q1 ⊗ q2, v) == rotate(q1, rotate(q2, v))."""
    direct = _qrotate(_qmul(q1, q2), v)
    sequential = _qrotate(q1, _qrotate(q2, v))
    np.testing.assert_allclose(direct, sequential, atol=1e-7, rtol=1e-7)


# ---------------------------------------------------------------------------
# Group 4 — round-trips.
# ---------------------------------------------------------------------------
@given(small_rotations(max_angle_deg=80.0))
def test_quaternion_to_matrix_roundtrip(q: np.ndarray) -> None:
    """Quaternion → matrix → quaternion recovers the same rotation."""
    R = np.asarray(jm.quaternion_to_rotation_matrix(q), dtype=np.float64)
    q_back = np.asarray(jm.rotation_matrix_to_quaternion(R), dtype=np.float64)
    # Quaternions q and -q encode the same rotation; align signs first.
    if np.dot(q, q_back) < 0:
        q_back = -q_back
    np.testing.assert_allclose(q_back, q, atol=1e-7)


@given(
    finite_floats(min_value=-math.pi / 2 + 0.1, max_value=math.pi / 2 - 0.1),
    finite_floats(min_value=-math.pi / 4, max_value=math.pi / 4),
    finite_floats(min_value=-math.pi, max_value=math.pi),
)
def test_euler_quaternion_roundtrip(roll: float, pitch: float, yaw: float) -> None:
    """Euler → quaternion → Euler recovers the angles (away from gimbal lock)."""
    q = jm.euler_to_quaternion(roll, pitch, yaw)
    back = jm.quaternion_to_euler(q)
    # Both wrap-around at ±π for yaw; compare via wrapped diff.
    def wrap(a: float) -> float:
        return (a + math.pi) % (2 * math.pi) - math.pi
    assert abs(wrap(back[0] - roll))  < 1e-6
    assert abs(wrap(back[1] - pitch)) < 1e-6
    assert abs(wrap(back[2] - yaw))   < 1e-6


# ---------------------------------------------------------------------------
# Group 5 — slerp behaviour.
# ---------------------------------------------------------------------------
@given(quaternions(), quaternions())
def test_slerp_endpoints(q1: np.ndarray, q2: np.ndarray) -> None:
    """slerp(q1, q2, 0) == q1 (up to sign), slerp(q1, q2, 1) == q2."""
    s0 = np.asarray(jm.quaternion_slerp(q1, q2, 0.0), dtype=np.float64)
    s1 = np.asarray(jm.quaternion_slerp(q1, q2, 1.0), dtype=np.float64)
    if np.dot(s0, q1) < 0:
        s0 = -s0
    if np.dot(s1, q2) < 0:
        s1 = -s1
    np.testing.assert_allclose(s0, q1, atol=1e-7)
    np.testing.assert_allclose(s1, q2, atol=1e-7)


@given(quaternions(), quaternions(),
       finite_floats(min_value=0.0, max_value=1.0))
def test_slerp_yields_unit_quaternion(q1: np.ndarray, q2: np.ndarray, t: float) -> None:
    s = np.asarray(jm.quaternion_slerp(q1, q2, t), dtype=np.float64)
    assert math.isclose(_norm(s), 1.0, abs_tol=_TOL_LOOSE)
