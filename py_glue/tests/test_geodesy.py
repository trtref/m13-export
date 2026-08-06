"""GEODETIC_TARGET_ECEF_MASTER_PLAN §9 Phase-1.1 / A5 — geodesy transform layer.

These pin the server-side transform layer (`m13_py.server.geodesy`), a thin
adapter over the C++ geodesy SSOT (`jihad_py.geodesy`). Coverage:
  * geodetic -> ECEF known fixtures (WGS84 axes).
  * A5 round-trips: geodetic->ECEF->geodetic and geodetic->NED->geodetic across
    the globe, within tolerance.
  * the relative-target seed (`ned_to_geodetic`) preserves the FULL NED triple
    (cross-range + altitude slant), the §7.2 requirement.
  * inverse/direct geodesic (Vincenty range, NED-consistent bearing) round-trip.

@req Rule #14 (cross-boundary parity) Rule #16
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402

from m13_py.server import geodesy  # noqa: E402

# WGS84 axes (must match jihad/math/geodesy.hpp wgs84::A / B).
WGS84_A = 6378137.0
WGS84_B = 6356752.314245

# A spread of sites covering both hemispheres, the equator, a pole-adjacent
# latitude, the prime meridian and the antimeridian.
GLOBE_SITES = [
    (15.3694, 44.191, 2250.0),     # Sanaa (Qabthah1 launch site)
    (0.0, 0.0, 0.0),               # equator / prime meridian / sea level
    (51.4779, -0.0015, 47.0),      # Greenwich
    (-33.8688, 151.2093, 58.0),    # Sydney (S hemisphere, E ~ antimeridian-ish)
    (33.0, -118.0, 0.0),           # off California (negative lon)
    (78.0, -100.0, 1200.0),        # high latitude
    (-45.0, 170.0, 300.0),         # S hemisphere, near antimeridian
]


def test_geodetic_to_ecef_known_axis_fixtures() -> None:
    # Equator + prime meridian at sea level sits on the +X axis at a = A.
    x, y, z = geodesy.geodetic_to_ecef(0.0, 0.0, 0.0)
    assert x == pytest.approx(WGS84_A, abs=1e-6)
    assert y == pytest.approx(0.0, abs=1e-6)
    assert z == pytest.approx(0.0, abs=1e-6)

    # Equator + 90E at sea level sits on the +Y axis.
    x, y, z = geodesy.geodetic_to_ecef(0.0, 90.0, 0.0)
    assert x == pytest.approx(0.0, abs=1e-6)
    assert y == pytest.approx(WGS84_A, abs=1e-6)
    assert z == pytest.approx(0.0, abs=1e-6)

    # North pole at sea level sits on the +Z axis at b = B (polar radius).
    x, y, z = geodesy.geodetic_to_ecef(90.0, 0.0, 0.0)
    assert x == pytest.approx(0.0, abs=1e-6)
    assert y == pytest.approx(0.0, abs=1e-6)
    assert z == pytest.approx(WGS84_B, abs=1e-3)


@pytest.mark.parametrize("lat,lon,alt", GLOBE_SITES)
def test_a5_geodetic_ecef_roundtrip(lat: float, lon: float, alt: float) -> None:
    x, y, z = geodesy.geodetic_to_ecef(lat, lon, alt)
    lat2, lon2, alt2 = geodesy.ecef_to_geodetic(x, y, z)
    assert lat2 == pytest.approx(lat, abs=1e-9)
    assert lon2 == pytest.approx(lon, abs=1e-9)
    assert alt2 == pytest.approx(alt, abs=1e-4)  # sub-mm


@pytest.mark.parametrize("lat,lon,alt", GLOBE_SITES)
def test_a5_geodetic_ned_roundtrip(lat: float, lon: float, alt: float) -> None:
    # Anchor each target at a nearby origin (~2 km away) and round-trip.
    lat0, lon0, alt0 = lat + 0.01, lon + 0.01, alt + 10.0
    n, e, d = geodesy.geodetic_to_ned(lat, lon, alt, lat0, lon0, alt0)
    lat2, lon2, alt2 = geodesy.ned_to_geodetic((n, e, d), lat0, lon0, alt0)
    assert lat2 == pytest.approx(lat, abs=1e-9)
    assert lon2 == pytest.approx(lon, abs=1e-9)
    assert alt2 == pytest.approx(alt, abs=1e-4)


def test_seed_preserves_full_ned_triple() -> None:
    # §7.2 — the relative-target seed must consume the FULL [downrange, cross,
    # -altitude] triple so the displayed point coincides with what the engine
    # flies. ned_to_geodetic then geodetic_to_ned must reproduce the triple.
    lat0, lon0, alt0 = 15.3694, 44.191, 2250.0
    ned_in = (3000.0, 500.0, -120.0)  # 3 km down, 0.5 km cross, 120 m up
    lat, lon, alt = geodesy.ned_to_geodetic(ned_in, lat0, lon0, alt0)
    n, e, d = geodesy.geodetic_to_ned(lat, lon, alt, lat0, lon0, alt0)
    assert n == pytest.approx(ned_in[0], abs=1e-3)
    assert e == pytest.approx(ned_in[1], abs=1e-3)
    assert d == pytest.approx(ned_in[2], abs=1e-3)
    # The seeded point is genuinely north-east and above the origin.
    assert lat > lat0 and lon > lon0 and alt > alt0


def test_inverse_geodesic_range_and_bearing() -> None:
    lat0, lon0, alt0 = 15.3694, 44.191, 2250.0
    # Seed a point 3 km due north, then invert: range ~ 3 km, bearing ~ 0 deg.
    north_pt = geodesy.ned_to_geodetic((3000.0, 0.0, 0.0), lat0, lon0, alt0)
    rng, az = geodesy.inverse_geodesic(lat0, lon0, north_pt[0], north_pt[1])
    assert rng == pytest.approx(3000.0, rel=1e-3)
    assert az == pytest.approx(0.0, abs=1e-6)

    # Due east -> bearing ~ 90 deg.
    east_pt = geodesy.ned_to_geodetic((0.0, 3000.0, 0.0), lat0, lon0, alt0)
    _rng, az_e = geodesy.inverse_geodesic(lat0, lon0, east_pt[0], east_pt[1])
    assert az_e == pytest.approx(90.0, abs=1e-6)


def test_direct_inverse_geodesic_roundtrip() -> None:
    lat0, lon0 = 15.3694, 44.191
    for az_in in (0.0, 37.5, 90.0, 200.0, 359.0):
        for rng_in in (500.0, 3000.0, 25_000.0):
            lat2, lon2, _alt2 = geodesy.direct_geodesic(lat0, lon0, az_in, rng_in)
            rng, az = geodesy.inverse_geodesic(lat0, lon0, lat2, lon2)
            assert rng == pytest.approx(rng_in, rel=2e-3)
            # bearing wraps at 360
            d_az = abs((az - az_in + 180.0) % 360.0 - 180.0)
            assert d_az < 1e-3
