// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/nav/wmm.hpp — World Magnetic Model (simplified IGRF-style).
//
// Provides Earth's magnetic field vector and declination at a given
// geodetic location and epoch. Used by:
//   * Initial alignment (gyrocompassing reference)
//   * EKF22 magnetometer update (predicted field to compare against)
//   * Mag-bearing ground checks
//
// Implementation: low-degree (n_max=4) spherical harmonic expansion
// using IGRF-13 (epoch 2020.0) Schmidt-quasi-normalized coefficients.
// Accuracy at altitude < 100 km is ~ 0.5° declination, ~50 nT magnitude
// — enough for tactical missile timeframes (years << secular drift).
//
// All inputs in radians/meters; outputs in nanoTesla (nT) for raw field
// and radians for declination/inclination.
//
// References:
//   * IGRF-13: https://www.ngdc.noaa.gov/IAGA/vmod/igrf.html
//   * Schmidt semi-normalized form: Winch & Ivers (2006)
//
// All functions are stateless and deterministic (no allocation).

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::nav {

// Geomagnetic field components in NED (local tangent plane), nanoTesla.
//   north  = X component  (pointing geographic north)
//   east   = Y component  (pointing east)
//   down   = Z component  (pointing down)
// Plus precomputed declination/inclination/intensity for convenience.
struct MagneticField {
    Scalar north_nt;        // nT
    Scalar east_nt;         // nT
    Scalar down_nt;         // nT
    Scalar total_nt;        // |F| nT
    Scalar horizontal_nt;   // sqrt(N² + E²) nT
    Scalar declination_rad; // atan2(east, north)  — positive east of true north
    Scalar inclination_rad; // atan2(down, horizontal) — dip angle
};

// ---------------------------------------------------------------------------
// Field at geodetic location and epoch
// ---------------------------------------------------------------------------
//   lat_rad, lon_rad : geodetic coordinates (radians)
//   alt_m            : height above WGS-84 ellipsoid (meters)
//   year_decimal     : decimal year (e.g. 2025.5 for July 2025)
//
// Returns the field vector in NED (nT) plus convenience scalars.
//
// Implementation uses IGRF-13 base coefficients with linear secular
// variation extrapolation from epoch 2020.0. For epochs > 2030 the
// extrapolation drift becomes significant — caller's responsibility.
MagneticField wmm_field(Scalar lat_rad, Scalar lon_rad, Scalar alt_m,
                        Scalar year_decimal);

// ---------------------------------------------------------------------------
// Declination (radians) — convenience scalar accessor.
// Returns angle from geographic north to magnetic north, positive east.
// ---------------------------------------------------------------------------
Scalar wmm_declination(Scalar lat_rad, Scalar lon_rad, Scalar alt_m,
                       Scalar year_decimal);

// ---------------------------------------------------------------------------
// Direct field vector in NED (Vector3, nT).
// Useful when you only need the vector for an EKF measurement model.
// ---------------------------------------------------------------------------
Vector3 wmm_field_ned(Scalar lat_rad, Scalar lon_rad, Scalar alt_m,
                      Scalar year_decimal);

// ---------------------------------------------------------------------------
// Default reference epoch — used as a sane default by callers that don't
// have a real-time clock available (boot before GPS lock).
// ---------------------------------------------------------------------------
constexpr Scalar WMM_DEFAULT_EPOCH = 2025.0;

}  // namespace jihad::nav
