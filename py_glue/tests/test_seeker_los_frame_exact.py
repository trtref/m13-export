# SPDX-License-Identifier: Apache-2.0
"""GEODETIC_TARGET_ECEF_MASTER_PLAN Phase-3 item 11 — closure-by-proof.

Item 11 asked for "direct ECEF line-of-sight (no tangent-plane approximation)"
for the seeker / PN guidance. This test proves that requirement is already
satisfied by construction on the current realization, so NO separate ECEF-LOS
code is warranted (writing it would re-express an already-exact geometry in a
constant-rotated frame for zero accuracy gain — Rule #36).

The seeker computes LOS from ``target_ned - missile_ned`` (app.py ~3805) where
BOTH endpoints come from the EXACT geodetic→ECEF→launch-tangent-NED transform
(``geodesy.geodetic_to_ned``), not a flat/spherical approximation. Because
launch-NED is the rigid (constant-rotation) image of ECEF:

  * the relative RANGE is identical in both frames (a tangent/flat approximation
    would distort it by kilometres at these separations), and
  * the LOS ANGULAR RATE — the only quantity PN consumes — is invariant between
    the launch-NED LOS and the true ECEF LOS (a constant rotation preserves the
    angle between successive LOS vectors).

So the launch-NED LOS the seeker uses IS the round-earth ECEF LOS. With the
frame-honest gravity (slice 1b-A) now feeding it a correct round-earth missile
trajectory, the long-range engagement geometry is exact end to end.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from m13_py.server import geodesy

# Launch pad (Riyadh-ish) and a long-range engagement geometry.
_LAT0, _LON0, _ALT0 = 24.7, 46.7, 0.0
_MISSILE_GEO = (26.5, 47.0, 30_000.0)  # ~200 km downrange, 30 km altitude
_TARGET_GEO = (28.0, 47.3, 0.0)        # ~370 km downrange, on the deck


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _norm(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _unit(v):
    n = _norm(v)
    return (v[0] / n, v[1] / n, v[2] / n)


def _angle_between(u, v):
    dot = max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1] + u[2] * v[2]))
    return math.acos(dot)


def test_los_range_identical_ned_vs_ecef_no_tangent_distortion() -> None:
    """The missile→target range is identical (<1 mm over ~190 km) whether
    measured in launch-NED or ECEF — proving the NED frame is the exact rigid
    image of ECEF, with NO tangent-plane range distortion to 'fix'."""
    m_ned = geodesy.geodetic_to_ned(*_MISSILE_GEO, _LAT0, _LON0, _ALT0)
    t_ned = geodesy.geodetic_to_ned(*_TARGET_GEO, _LAT0, _LON0, _ALT0)
    r_ned = _norm(_sub(t_ned, m_ned))

    m_ecef = geodesy.geodetic_to_ecef(*_MISSILE_GEO)
    t_ecef = geodesy.geodetic_to_ecef(*_TARGET_GEO)
    r_ecef = _norm(_sub(t_ecef, m_ecef))

    assert r_ned > 150_000.0  # genuinely long range
    assert abs(r_ned - r_ecef) < 1e-3, (r_ned, r_ecef)


def test_los_rate_invariant_ned_vs_ecef() -> None:
    """The LOS angular change between two successive missile samples (toward a
    fixed target) is identical in launch-NED and ECEF to ~1e-9 rad — so PN sees
    the same closing geometry. This is the seeker-relevant invariant that makes
    a 'direct ECEF LOS' rewrite a no-op."""
    # Two missile samples one guidance step apart (slightly advanced downrange).
    m0_geo = _MISSILE_GEO
    m1_geo = (_MISSILE_GEO[0] + 0.02, _MISSILE_GEO[1] + 0.003,
              _MISSILE_GEO[2] - 50.0)

    def los_ned(m_geo):
        m = geodesy.geodetic_to_ned(*m_geo, _LAT0, _LON0, _ALT0)
        t = geodesy.geodetic_to_ned(*_TARGET_GEO, _LAT0, _LON0, _ALT0)
        return _unit(_sub(t, m))

    def los_ecef(m_geo):
        m = geodesy.geodetic_to_ecef(*m_geo)
        t = geodesy.geodetic_to_ecef(*_TARGET_GEO)
        return _unit(_sub(t, m))

    d_ned = _angle_between(los_ned(m0_geo), los_ned(m1_geo))
    d_ecef = _angle_between(los_ecef(m0_geo), los_ecef(m1_geo))

    assert d_ned > 1e-6  # the LOS actually moved (meaningful test)
    assert abs(d_ned - d_ecef) < 1e-9, (d_ned, d_ecef)


def test_los_direction_is_constant_rotation_of_ecef() -> None:
    """The launch-NED LOS unit vector maps onto the ECEF LOS unit vector under
    the SAME constant launch rotation that relates the two frames — i.e. they
    are the one physical direction, just expressed in two bases."""
    m_ecef = geodesy.geodetic_to_ecef(*_MISSILE_GEO)
    t_ecef = geodesy.geodetic_to_ecef(*_TARGET_GEO)
    los_e = _unit(_sub(t_ecef, m_ecef))

    # Re-express the ECEF relative vector in launch-NED via the geodesy module's
    # own ECEF→NED rotation about the launch origin (a relative vector → use the
    # pad ECEF as the translation reference so only the rotation applies).
    origin_ecef = geodesy.geodetic_to_ecef(_LAT0, _LON0, _ALT0)
    rel_ecef_as_pos = (origin_ecef[0] + (t_ecef[0] - m_ecef[0]),
                       origin_ecef[1] + (t_ecef[1] - m_ecef[1]),
                       origin_ecef[2] + (t_ecef[2] - m_ecef[2]))
    los_n_from_e = _unit(
        geodesy.ecef_to_ned(rel_ecef_as_pos, origin_ecef, _LAT0, _LON0)
    )

    # And the LOS the seeker actually forms in launch-NED.
    m_ned = geodesy.geodetic_to_ned(*_MISSILE_GEO, _LAT0, _LON0, _ALT0)
    t_ned = geodesy.geodetic_to_ned(*_TARGET_GEO, _LAT0, _LON0, _ALT0)
    los_n = _unit(_sub(t_ned, m_ned))

    assert _angle_between(los_n, los_n_from_e) < 1e-9
    # sanity: the two bases genuinely differ (this isn't a trivial identity)
    assert _angle_between(los_n, los_e) > 1e-3
