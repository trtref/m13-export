"""Server-side WGS84 geodesy — the single mission-target transform layer.

GEODETIC_TARGET_ECEF_MASTER_PLAN §4.2. A target is a *place on the Earth*; its
single source of truth is a geodetic coordinate ``(lat_deg, lon_deg, alt_m_hae)``
on the WGS84 ellipsoid. Every other view the system flies — relative
range/cross/altitude, NED-launch ``position_ned``, ground range + bearing — is a
*derived* quantity computed here from the geodetic target plus the geodetic
launch origin.

SSOT discipline (this is the whole point of the module): the WGS84 math lives in
exactly one place — the C++ engine (`jihad/math/geodesy.{hpp,cpp}`), exposed to
Python as ``jihad_py.geodesy``. This module is a **thin adapter**, not a second
implementation: it (a) converts the degree-based server/catalog/UI units to the
radian-based engine binding, and (b) composes the engine primitives
(``lla_to_ecef`` / ``ecef_to_lla`` Bowring / ``rot_ecef_to_ned`` / ``ned_to_ecef``
/ Vincenty ``geodesic_distance``) into the named transforms the plan calls for.
No WGS84 constant or formula is duplicated here.

Conventions (plan §4.1 / §11.2):
  * Public API is in **degrees** (lat/lon) and **metres** (alt, NED, ECEF).
  * Altitude is **HAE** — height above the WGS84 ellipsoid (the raw GNSS datum,
    the exact input the geodetic↔ECEF math needs). No geoid model; MSL display
    is deferred (decision 2, §11.2).
  * NED is the local tangent frame anchored at the launch origin
    ``(lat0, lon0, alt0)``: ``[north_m, east_m, down_m]``.
"""

from __future__ import annotations

import math
from typing import Tuple

# C++ geodesy SSOT. Imported at module load (the server already depends on the
# engine binding for every run); a clear ImportError here beats a late, opaque
# failure deep inside a conversion. Mirrors the `import jihad_py`
# pattern used across the server resolvers.
import jihad_py as _jp  # type: ignore[import-not-found]

import numpy as np

_geo = _jp.geodesy

Vec3 = Tuple[float, float, float]


# ---------------------------------------------------------------------------
# LLA <-> ECEF (thin re-exports over the C++ SSOT, degrees in/out)
# ---------------------------------------------------------------------------
def geodetic_to_ecef(lat_deg: float, lon_deg: float, alt_m: float) -> Vec3:
    """Geodetic (deg, deg, m HAE) -> ECEF (x, y, z) metres."""
    xyz = _geo.lla_to_ecef(math.radians(lat_deg), math.radians(lon_deg), float(alt_m))
    return (float(xyz[0]), float(xyz[1]), float(xyz[2]))


def ecef_to_geodetic(x: float, y: float, z: float) -> Vec3:
    """ECEF (x, y, z) metres -> geodetic (lat_deg, lon_deg, alt_m HAE).

    Uses the engine's iterative Bowring inverse (`ecef_to_lla`).
    """
    lat_rad, lon_rad, alt_m = _geo.ecef_to_lla([float(x), float(y), float(z)])
    return (math.degrees(lat_rad), math.degrees(lon_rad), float(alt_m))


# ---------------------------------------------------------------------------
# ECEF <-> NED (full ellipsoidal local-tangent transform)
# ---------------------------------------------------------------------------
def ecef_to_ned(
    ecef_target: Vec3, ecef_origin: Vec3, lat0_deg: float, lon0_deg: float
) -> Vec3:
    """ECEF target -> NED relative to ``ecef_origin``, rotated at the origin lat/lon.

    ``ned = C_ecef_to_ned(lat0, lon0) @ (ecef_target - ecef_origin)``.
    """
    C = np.asarray(_geo.rot_ecef_to_ned(math.radians(lat0_deg), math.radians(lon0_deg)))
    diff = np.asarray(ecef_target, dtype=float) - np.asarray(ecef_origin, dtype=float)
    ned = C @ diff
    return (float(ned[0]), float(ned[1]), float(ned[2]))


def geodetic_to_ned(
    lat_deg: float,
    lon_deg: float,
    alt_m: float,
    lat0_deg: float,
    lon0_deg: float,
    alt0_m: float,
) -> Vec3:
    """Geodetic target -> NED relative to the geodetic origin (full ellipsoidal).

    The exact ``geodetic -> ECEF -> ENU/NED`` chain (plan §4.1). This is the run
    input for an *explicit/operator-authored* geodetic target; a relative
    capability target keeps its byte-exact relative NED path (plan A1).
    """
    ecef_t = geodetic_to_ecef(lat_deg, lon_deg, alt_m)
    ecef_o = geodetic_to_ecef(lat0_deg, lon0_deg, alt0_m)
    return ecef_to_ned(ecef_t, ecef_o, lat0_deg, lon0_deg)


def ned_to_geodetic(
    ned: Vec3, lat0_deg: float, lon0_deg: float, alt0_m: float
) -> Vec3:
    """NED (relative to the geodetic origin) -> geodetic (lat_deg, lon_deg, alt_m).

    The **canonical seed** for a relative catalog target (plan §4.2 / §7.2):
    consumes the FULL NED triple ``[downrange, cross, -altitude]`` so the seeded
    geodetic point lands exactly where the engine flies (cross-range and the
    altitude slant are preserved). Display-only — never fed back into the run
    path (plan A1). Also the engine -> map display inverse.
    """
    origin_ecef = np.asarray(geodetic_to_ecef(lat0_deg, lon0_deg, alt0_m), dtype=float)
    C = np.asarray(_geo.rot_ecef_to_ned(math.radians(lat0_deg), math.radians(lon0_deg)))
    ecef = _geo.ned_to_ecef(np.asarray(ned, dtype=float), origin_ecef, C)
    return ecef_to_geodetic(float(ecef[0]), float(ecef[1]), float(ecef[2]))


# ---------------------------------------------------------------------------
# Geodesic problems (decision 3, §11.3)
# ---------------------------------------------------------------------------
def inverse_geodesic(
    lat1_deg: float, lon1_deg: float, lat2_deg: float, lon2_deg: float
) -> Tuple[float, float]:
    """Inverse geodesic: (range_m, azimuth_deg) from point 1 to point 2.

    ``range_m`` is the ellipsoidal surface distance via the engine's Vincenty
    solver (haversine fallback for the near-antipodal case — never reached in
    this system, decision 3). ``azimuth_deg`` is the initial bearing taken from
    the local-NED projection (``atan2(east, north)``), so it matches exactly the
    heading the flat-NED engine flies (consistent with
    ``RunRequest._aim_launch_heading_at_target``). Normalised to ``[0, 360)``.
    """
    range_m = float(
        _geo.geodesic_distance(
            math.radians(lat1_deg),
            math.radians(lon1_deg),
            math.radians(lat2_deg),
            math.radians(lon2_deg),
        )
    )
    # Initial bearing from the local tangent at point 1 (alt cancels in azimuth).
    n, e, _d = geodetic_to_ned(lat2_deg, lon2_deg, 0.0, lat1_deg, lon1_deg, 0.0)
    azimuth_deg = math.degrees(math.atan2(e, n)) % 360.0
    return (range_m, azimuth_deg)


def direct_geodesic(
    lat1_deg: float, lon1_deg: float, azimuth_deg: float, range_m: float
) -> Vec3:
    """Direct geodesic: place a point ``range_m`` at ``azimuth_deg`` from point 1.

    Returns ``(lat_deg, lon_deg, alt_m)`` (alt = origin alt, i.e. on the local
    tangent at sea-level offset 0). Phase-1 implementation projects the
    range/bearing onto the local NED tangent then runs ``ned_to_geodetic`` — the
    exact companion of :func:`inverse_geodesic` (round-trips within tolerance at
    all Phase-1 ranges). Used ONLY by the deferred §8.3 explicit range+azimuth
    catalog path; a true Vincenty/Karney direct solver is the future upgrade
    behind this same signature (decision 3/4). Note: this drops cross-range and
    the altitude slant by construction, so it is NOT the seed for a relative
    catalog target — that uses :func:`ned_to_geodetic` on the full NED triple.
    """
    az = math.radians(azimuth_deg)
    ned = (range_m * math.cos(az), range_m * math.sin(az), 0.0)
    return ned_to_geodetic(ned, lat1_deg, lon1_deg, 0.0)
