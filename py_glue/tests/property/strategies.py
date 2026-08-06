"""Shared Hypothesis strategies for the R5.10 suite.

Each strategy returns Python primitives or numpy arrays the C++
bindings accept. All strategies stay inside physically meaningful
ranges so the resulting examples are realistic — we are stress-testing
the algorithms, not the type system.

@req SR-BEN-060
"""

from __future__ import annotations

import math

import numpy as np
from hypothesis import strategies as st


# ---------------------------------------------------------------------------
# Scalar strategies — finite floats only by default.
# ---------------------------------------------------------------------------
def finite_floats(
    min_value: float = -1e6,
    max_value: float = 1e6,
    allow_subnormal: bool = False,
) -> st.SearchStrategy[float]:
    """Floats in [min, max], no NaN, no Inf, optional subnormal ban."""
    return st.floats(
        min_value=min_value,
        max_value=max_value,
        allow_nan=False,
        allow_infinity=False,
        allow_subnormal=allow_subnormal,
        width=64,
    )


def small_floats() -> st.SearchStrategy[float]:
    """Numerically friendly range that keeps cross products well-conditioned."""
    return finite_floats(min_value=-1e3, max_value=1e3)


# ---------------------------------------------------------------------------
# Vector strategies — produces numpy float64 arrays.
# ---------------------------------------------------------------------------
def vector3(component: st.SearchStrategy[float] | None = None) -> st.SearchStrategy[np.ndarray]:
    """3-vector with finite components."""
    base = component if component is not None else small_floats()
    return st.tuples(base, base, base).map(
        lambda t: np.asarray(t, dtype=np.float64)
    )


def nonzero_vector3(component: st.SearchStrategy[float] | None = None) -> st.SearchStrategy[np.ndarray]:
    """Vector with norm > 1e-6 — lets us divide / normalise safely."""
    return vector3(component).filter(
        lambda v: float(np.linalg.norm(v)) > 1e-6
    )


def unit_vector3() -> st.SearchStrategy[np.ndarray]:
    """Random unit-length 3-vector."""
    return nonzero_vector3().map(
        lambda v: v / float(np.linalg.norm(v))
    )


# ---------------------------------------------------------------------------
# Quaternion strategies — order is (w, x, y, z) per `m13_py.math`.
# ---------------------------------------------------------------------------
@st.composite
def quaternions(draw: st.DrawFn) -> np.ndarray:
    """Unit quaternion (w, x, y, z), |q| ≈ 1."""
    # Sample from a 4D Gaussian then normalise — uniform on S³.
    w = draw(finite_floats(min_value=-1.0, max_value=1.0))
    x = draw(finite_floats(min_value=-1.0, max_value=1.0))
    y = draw(finite_floats(min_value=-1.0, max_value=1.0))
    z = draw(finite_floats(min_value=-1.0, max_value=1.0))
    n = math.sqrt(w * w + x * x + y * y + z * z)
    if n < 1e-12:
        # Fall back to identity if we sampled a near-zero quaternion.
        return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float64)
    return np.array([w / n, x / n, y / n, z / n], dtype=np.float64)


@st.composite
def small_rotations(draw: st.DrawFn, max_angle_deg: float = 45.0) -> np.ndarray:
    """Quaternion drawn from rotations of bounded magnitude.

    Useful when a property only holds for non-singular rotations (the
    NED↔FUR test, for example, breaks at 180° because of the antipodal
    sign ambiguity).
    """
    axis = draw(unit_vector3())
    angle = draw(finite_floats(
        min_value=-math.radians(max_angle_deg),
        max_value=math.radians(max_angle_deg),
    ))
    half = angle / 2.0
    s = math.sin(half)
    return np.array([math.cos(half), axis[0] * s, axis[1] * s, axis[2] * s],
                    dtype=np.float64)


# ---------------------------------------------------------------------------
# Domain-specific ranges — physically valid only.
# ---------------------------------------------------------------------------
def valid_mach() -> st.SearchStrategy[float]:
    """Mach number sweep across subsonic → hypersonic regimes we care about."""
    return finite_floats(min_value=0.0, max_value=8.0)


def valid_altitude_m() -> st.SearchStrategy[float]:
    """Altitude in metres, sea level → 80 km exo-atmosphere boundary."""
    return finite_floats(min_value=-100.0, max_value=80_000.0)


def valid_alpha_rad() -> st.SearchStrategy[float]:
    """Angle of attack in radians, ±25° clip — past stall is undefined."""
    a = math.radians(25.0)
    return finite_floats(min_value=-a, max_value=a)


def valid_mass_kg() -> st.SearchStrategy[float]:
    """Mass in kg, 0.1 → 1000 covers tactical and small launch vehicles."""
    return finite_floats(min_value=0.1, max_value=1_000.0)


def valid_distance_m() -> st.SearchStrategy[float]:
    """Distance in metres, used for parallel-axis offsets."""
    return finite_floats(min_value=-50.0, max_value=50.0)


def valid_inertia_kg_m2() -> st.SearchStrategy[float]:
    """Moment of inertia about an axis through the centre of mass."""
    return finite_floats(min_value=1e-6, max_value=1e4)
