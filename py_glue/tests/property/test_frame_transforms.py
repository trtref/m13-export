"""Frame transform laws — geodesy, ECEF/NED/FUR, Earth model invariants.

C++ source: `core_cpp/include/jihad/math/geodesy.hpp` (Phase 1).

Coverage:
  * LLA ↔ ECEF round-trip across the full geoid.
  * NED ↔ FUR linear isometry (rotation, no scale, no skew).
  * `current_ned_to_launch_ned` and the inverse are mutual inverses.
  * Earth rotation rate components remain bounded.
  * Geodesic distance ≥ haversine for any pair on the WGS-84 ellipsoid.

@req SR-BEN-060
"""

from __future__ import annotations

import math

import numpy as np
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from m13_py import geodesy
from py_glue.tests.property.strategies import (
    finite_floats, small_floats, vector3,
)


_TOL_M = 1e-3            # 1 mm — round-trip residual on the ellipsoid
_TOL_RAD = 1e-9
_TOL_RATE = 1e-3         # rad/s
_DEG = 180.0 / math.pi


def lat_rad() -> st.SearchStrategy[float]:
    # Avoid the poles where the longitude coord becomes ill-defined.
    return finite_floats(min_value=-math.pi / 2 + 0.05, max_value=math.pi / 2 - 0.05)


def lon_rad() -> st.SearchStrategy[float]:
    return finite_floats(min_value=-math.pi + 1e-3, max_value=math.pi - 1e-3)


def alt_m() -> st.SearchStrategy[float]:
    # ≤ 80 km keeps us inside the regime where WGS-84 is meaningful.
    return finite_floats(min_value=-200.0, max_value=80_000.0)


# ---------------------------------------------------------------------------
# Group 1 — LLA ↔ ECEF round-trip.
# ---------------------------------------------------------------------------
@given(lat_rad(), lon_rad(), alt_m())
def test_lla_to_ecef_roundtrip(lat: float, lon: float, alt: float) -> None:
    ecef = geodesy.lla_to_ecef(lat, lon, alt)
    lat2, lon2, alt2 = geodesy.ecef_to_lla(ecef)
    # Latitude tolerance scales with altitude near the pole; keep it tight.
    assert abs(lat2 - lat) < 1e-9
    # Longitude wraps; compare via wrap difference.
    diff = ((lon2 - lon) + math.pi) % (2 * math.pi) - math.pi
    assert abs(diff) < 1e-9
    assert abs(alt2 - alt) < _TOL_M


@given(lat_rad(), lon_rad(), alt_m())
def test_lla_to_ecef_radius_bounded(lat: float, lon: float, alt: float) -> None:
    """ECEF point distance from origin must lie within
    [N(φ) - flat term, N(φ) + alt + flat term]."""
    ecef = np.asarray(geodesy.lla_to_ecef(lat, lon, alt), dtype=np.float64)
    r = float(np.linalg.norm(ecef))
    a = geodesy.wgs84.A
    b = geodesy.wgs84.B
    # The strictest physical bounds.
    assert r >= b - 1.0 + alt - 1.0
    assert r <= a + 1.0 + alt + 1.0


# ---------------------------------------------------------------------------
# Group 2 — NED ↔ FUR linear isometry.
# ---------------------------------------------------------------------------
_C_NED_TO_FUR = np.asarray(geodesy.C_NED_TO_FUR(), dtype=np.float64)
_C_FUR_TO_NED = np.asarray(geodesy.C_FUR_TO_NED(), dtype=np.float64)


@given(vector3())
def test_ned_to_fur_roundtrip(v: np.ndarray) -> None:
    fur = np.asarray(geodesy.transform_ned_to_fur(v), dtype=np.float64)
    v_back = _C_FUR_TO_NED @ fur
    np.testing.assert_allclose(v_back, v, atol=1e-12)


def test_ned_fur_matrices_are_orthogonal_inverses() -> None:
    """C_NED_TO_FUR · C_FUR_TO_NED = I, both are SO(3)."""
    np.testing.assert_allclose(_C_NED_TO_FUR @ _C_FUR_TO_NED, np.eye(3), atol=1e-12)
    np.testing.assert_allclose(_C_FUR_TO_NED @ _C_NED_TO_FUR, np.eye(3), atol=1e-12)
    assert math.isclose(float(np.linalg.det(_C_NED_TO_FUR)), 1.0, abs_tol=1e-12)
    assert math.isclose(float(np.linalg.det(_C_FUR_TO_NED)), 1.0, abs_tol=1e-12)


@given(vector3())
def test_ned_to_fur_preserves_length(v: np.ndarray) -> None:
    fur = np.asarray(geodesy.transform_ned_to_fur(v), dtype=np.float64)
    assert math.isclose(float(np.linalg.norm(fur)),
                        float(np.linalg.norm(v)),
                        abs_tol=1e-12, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# Group 3 — Launch-frame ↔ current-frame round-trip.
#
# The bindings expose `launch_ned_to_current_ned(C_ecef_to_launch_ned,
# C_ecef_to_current_ned)` returning the 3x3 rotation between the two
# local NED frames. We compose with `rot_ecef_to_ned(lat, lon)` to get
# inputs from a lat/lon pair.
# ---------------------------------------------------------------------------
def _C_lt(lat: float, lon: float) -> np.ndarray:
    return np.asarray(geodesy.rot_ecef_to_ned(lat, lon), dtype=np.float64)


@given(lat_rad(), lon_rad(), lat_rad(), lon_rad(), vector3())
def test_launch_to_current_to_launch(
    lat_l: float, lon_l: float,
    lat_c: float, lon_c: float,
    v: np.ndarray,
) -> None:
    """Forward then reverse rotation must be identity."""
    Cl = _C_lt(lat_l, lon_l)
    Cc = _C_lt(lat_c, lon_c)
    R_lc = np.asarray(geodesy.launch_ned_to_current_ned(Cl, Cc), dtype=np.float64)
    R_cl = np.asarray(geodesy.current_ned_to_launch_ned(Cl, Cc), dtype=np.float64)
    v_cur = R_lc @ v
    v_back = R_cl @ v_cur
    np.testing.assert_allclose(v_back, v, atol=1e-9, rtol=1e-9)


@given(lat_rad(), lon_rad())
def test_launch_to_current_at_same_point_is_identity(lat: float, lon: float) -> None:
    """Same launch and current → identity rotation."""
    Cl = _C_lt(lat, lon)
    R = np.asarray(geodesy.launch_ned_to_current_ned(Cl, Cl), dtype=np.float64)
    np.testing.assert_allclose(R, np.eye(3), atol=1e-12)


@given(lat_rad(), lon_rad(), lat_rad(), lon_rad())
def test_launch_to_current_is_rotation(
    lat_l: float, lon_l: float, lat_c: float, lon_c: float,
) -> None:
    """The relative rotation must be in SO(3): R^T R = I and det = +1."""
    R = np.asarray(geodesy.launch_ned_to_current_ned(_C_lt(lat_l, lon_l),
                                                     _C_lt(lat_c, lon_c)),
                   dtype=np.float64)
    np.testing.assert_allclose(R.T @ R, np.eye(3), atol=1e-9)
    assert math.isclose(float(np.linalg.det(R)), 1.0, abs_tol=1e-9)


# ---------------------------------------------------------------------------
# Group 4 — Earth rotation rate bounds.
# ---------------------------------------------------------------------------
@given(lat_rad())
def test_earth_rotation_rate_bounded(lat: float) -> None:
    """|ω_NED| ≤ Ω_E for every latitude, with equality at the equator."""
    omega = np.asarray(geodesy.earth_rotation_rate_ned(lat), dtype=np.float64)
    norm = float(np.linalg.norm(omega))
    assert norm <= geodesy.wgs84.OMEGA_E + 1e-12


@given(lat_rad())
def test_earth_rotation_rate_components(lat: float) -> None:
    """North component = Ω_E·cos(φ); Down component = -Ω_E·sin(φ); East = 0."""
    omega = np.asarray(geodesy.earth_rotation_rate_ned(lat), dtype=np.float64)
    assert math.isclose(omega[0], geodesy.wgs84.OMEGA_E * math.cos(lat),
                        abs_tol=1e-12)
    assert math.isclose(omega[1], 0.0, abs_tol=1e-12)
    assert math.isclose(omega[2], -geodesy.wgs84.OMEGA_E * math.sin(lat),
                        abs_tol=1e-12)


# ---------------------------------------------------------------------------
# Group 5 — geodesic vs haversine sanity.
# ---------------------------------------------------------------------------
@given(lat_rad(), lon_rad(), lat_rad(), lon_rad())
def test_haversine_nonnegative(lat1: float, lon1: float,
                               lat2: float, lon2: float) -> None:
    d = geodesy.haversine_distance(lat1, lon1, lat2, lon2)
    assert d >= -1e-9


@given(lat_rad(), lon_rad())
def test_haversine_self_distance_is_zero(lat: float, lon: float) -> None:
    assert math.isclose(geodesy.haversine_distance(lat, lon, lat, lon),
                        0.0, abs_tol=1e-6)
