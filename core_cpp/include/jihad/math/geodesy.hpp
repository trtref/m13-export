/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/math/geodesy.hpp — WGS-84 geodesy + coordinate frame conversions.
//
// Pure stateless functions. Parity with EarthModel methods in
// 6DOF_v4_pure/dynamics/equations_of_motion.py.
//
// Conventions:
//   - Geodetic latitude/longitude in radians.
//   - Altitude is height above WGS-84 ellipsoid (meters).
//   - ECEF: Earth-Centered Earth-Fixed (Cartesian), in meters.
//   - NED: North-East-Down local tangent at given lat/lon.
//   - FUR: Forward-Up-Right local frame (Forward=North, Up=-Down, Right=East).

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::math {

// ---------------------------------------------------------------------------
// WGS-84 constants
// ---------------------------------------------------------------------------
namespace wgs84 {

constexpr Scalar A   = 6378137.0;            // equatorial radius (m)
constexpr Scalar B   = 6356752.314245;       // polar radius (m)
constexpr Scalar F   = 1.0 / 298.257223563;  // flattening
constexpr Scalar E2  = 0.00669437999014;     // first eccentricity squared
constexpr Scalar MU  = 3.986004418e14;       // gravitational parameter (m^3/s^2)
constexpr Scalar J2  = 1.08263e-3;           // 2nd-degree zonal coefficient
constexpr Scalar J3  = -2.53215e-6;          // 3rd-degree zonal coefficient
constexpr Scalar J4  = -1.6204e-6;           // 4th-degree zonal coefficient
constexpr Scalar OMEGA_E = 7.2921159e-5;     // Earth rotation rate (rad/s)

// Alias matching Python (EarthModel.equatorial_radius)
constexpr Scalar EQUATORIAL_RADIUS = A;

// ----- F-ENV-2 (J-R-ENV-4) — canonical "mean Earth" constants ------------
//
// These two constants resolve the long-standing "6371000 sprinkled in 6+
// files" inconsistency by routing every consumer through a single named
// definition. They are SEMANTICALLY distinct from `A` (equatorial) and
// `B` (polar) above and must NOT be substituted for each other.
//
// Why not `(2A+B)/3 ≈ 6371008.8` (the geometric mean)? The rounded
// value `6371000` is what Smithsonian Meteorological Tables, US Standard
// Atmosphere 1976, and IGRF documentation all canonicalise on, and what
// the JIHAD golden CSVs (`test_atmosphere`, `test_mission_*`) were
// generated against. Switching to the unrounded mean would break ULP-grade
// parity with no physical benefit (the 8.8 m difference is 1.4 ppm —
// well below any meaningful gravity/atmosphere/arc-length tolerance).

// Mean Earth radius (spherical approximation, rounded to km per Smithsonian
// Meteorological Tables 6th rev. ed. p. 350). Used in:
//   * geopotential-altitude conversion (`AtmosphereModel`)
//   * inverse-square gravity-with-altitude correction (`AtmosphereModel::g`)
//   * spherical-Earth arc-length ↔ angle conversions (Lambert short-range,
//     guidance NED transforms, area-aim centroid distance)
// Equivalent Python: `R_EARTH = 6_371_000.0` in `6DOF_v4_pure/dynamics/atmosphere.py`.
constexpr Scalar EARTH_MEAN_RADIUS_M = 6371000.0;

// IGRF / WMM reference radius (NOT the geometric mean — this is a
// historical convention fixed by the IGRF coefficient set). Used by
// spherical-harmonic magnetic-field evaluators (`MagModel` / `wmm.cpp`).
// MUST stay at 6371.2 km for the published IGRF Gauss coefficients to
// reproduce their tabulated B-field values; changing it would silently
// rescale every magnetometer prediction.
// Reference: IGRF-13 specification (Alken et al. 2021) §4 + NOAA WMM2020
// technical report §3.1.
constexpr Scalar IGRF_REFERENCE_RADIUS_M = 6371200.0;

}  // namespace wgs84

// ---------------------------------------------------------------------------
// FUR rotation (NED -> FUR)
// ---------------------------------------------------------------------------
//   X_FUR = X_NED  (Forward = North)
//   Y_FUR = -Z_NED (Up      = -Down)
//   Z_FUR = Y_NED  (Right   = East)
inline Matrix3 C_NED_TO_FUR() {
    Matrix3 C;
    C << 1.0, 0.0,  0.0,
         0.0, 0.0, -1.0,
         0.0, 1.0,  0.0;
    return C;
}

inline Matrix3 C_FUR_TO_NED() {
    return C_NED_TO_FUR().transpose();
}

inline Vector3 transform_ned_to_fur(const Vector3& v_ned) {
    return C_NED_TO_FUR() * v_ned;
}

// ---------------------------------------------------------------------------
// LLA <-> ECEF
// ---------------------------------------------------------------------------
//
// lat, lon in radians, alt in meters above the WGS-84 ellipsoid.
//
// ECEF returned as Vector3(x, y, z) in meters.
Vector3 lla_to_ecef(Scalar lat, Scalar lon, Scalar alt);

// Iterative inverse: ECEF -> (lat_rad, lon_rad, alt_m).
// Returns NavLLA struct so users get named fields.
struct NavLLA {
    Scalar lat_rad;
    Scalar lon_rad;
    Scalar alt_m;
};
NavLLA ecef_to_lla(const Vector3& pos_ecef,
                   Scalar tol = 1e-12,
                   int max_iter = 10);

// ---------------------------------------------------------------------------
// Frame rotation matrices
// ---------------------------------------------------------------------------
// 3x3 rotation matrix from ECEF to NED at given (lat, lon) in radians.
// Matches EarthModel.rot_ecef_to_ned exactly (row layout).
Matrix3 rot_ecef_to_ned(Scalar lat, Scalar lon);

inline Matrix3 ecef_to_ned_rotation(Scalar lat, Scalar lon) {
    return rot_ecef_to_ned(lat, lon);  // alias
}

// ---------------------------------------------------------------------------
// Earth rotation / transport rate
// ---------------------------------------------------------------------------
// Earth rotation rate (rad/s) projected onto NED at given latitude (rad).
Vector3 earth_rotation_rate_ned(Scalar lat);

// NED-frame rotation rate = Earth rotation + transport rate (rad/s).
// Inputs: lat, lon in radians; alt in meters; vel_ned = (V_N, V_E, V_D).
Vector3 ned_frame_rotation_rate(Scalar lat, Scalar lon, Scalar alt,
                                const Vector3& vel_ned);

// Transport rate alone (rad/s). Mirrors FrameConsistencyManager.get_transport_rate_ned.
// If the frame is launch-fixed (lat-only, no curvature traversal), pass
// `for_launch_fixed_ned = true` and the function returns a zero vector.
Vector3 transport_rate_ned(Scalar lat, const Vector3& vel_ned, Scalar altitude,
                           bool for_launch_fixed_ned);

// ---------------------------------------------------------------------------
// Geodesic distance (Vincenty's formula with haversine fallback)
// ---------------------------------------------------------------------------
// Returns surface distance (m) between two geodetic points.
// Falls back to haversine if Vincenty fails to converge or for antipodal points.
Scalar geodesic_distance(Scalar lat1, Scalar lon1, Scalar lat2, Scalar lon2);

// Spherical haversine distance (mean Earth radius 6371008.8 m).
Scalar haversine_distance(Scalar lat1, Scalar lon1, Scalar lat2, Scalar lon2);

// ---------------------------------------------------------------------------
// Frame transforms (launch NED <-> current local NED)
// ---------------------------------------------------------------------------
// C_launch_ned_to_current_ned = C_ecef_to_current_ned · C_ecef_to_launch_ned^T
inline Matrix3 launch_ned_to_current_ned(const Matrix3& C_ecef_to_launch_ned,
                                         const Matrix3& C_ecef_to_current_ned) {
    return C_ecef_to_current_ned * C_ecef_to_launch_ned.transpose();
}

// C_current_ned_to_launch_ned = C_ecef_to_launch_ned · C_ecef_to_current_ned^T
inline Matrix3 current_ned_to_launch_ned(const Matrix3& C_ecef_to_launch_ned,
                                         const Matrix3& C_ecef_to_current_ned) {
    return C_ecef_to_launch_ned * C_ecef_to_current_ned.transpose();
}

// ---------------------------------------------------------------------------
// NED relative position helpers
// ---------------------------------------------------------------------------
// Convert NED position (relative to origin) to ECEF, given origin's ECEF and
// the rotation matrix C_ecef_to_ned at the origin.
inline Vector3 ned_to_ecef(const Vector3& pos_ned,
                           const Vector3& origin_ecef,
                           const Matrix3& C_ecef_to_ned_at_origin) {
    return origin_ecef + C_ecef_to_ned_at_origin.transpose() * pos_ned;
}

}  // namespace jihad::math
