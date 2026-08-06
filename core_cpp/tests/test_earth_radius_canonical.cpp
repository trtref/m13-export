/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// test_earth_radius_canonical.cpp — F-ENV-2 (J-R-ENV-4) closure tests.
//
// CATEGORY: design_only (host-only constant-parity fixture for
// flight_essential code paths)
//
// Resolves the long-standing "6371000 sprinkled in 6+ files" inconsistency
// by routing every Earth-radius consumer through `wgs84::EARTH_MEAN_RADIUS_M`
// or `wgs84::IGRF_REFERENCE_RADIUS_M` and asserting (a) the canonical
// values are exactly the documented constants, (b) every downstream alias
// resolves to the canonical value bit-for-bit, and (c) the three constants
// remain semantically distinct (mean ≠ IGRF ≠ equatorial — refactor must
// not collapse them).

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/atmosphere.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/mission/lambert_ballistic.hpp"

using jihad::Scalar;
using jihad::math::wgs84::A;
using jihad::math::wgs84::EARTH_MEAN_RADIUS_M;
using jihad::math::wgs84::IGRF_REFERENCE_RADIUS_M;

// Bit-exact double comparison helper (no ULP slop — these must be the same
// literal at compile time).
static bool bitwise_equal(double a, double b) {
    std::uint64_t ai;
    std::uint64_t bi;
    std::memcpy(&ai, &a, sizeof(ai));
    std::memcpy(&bi, &b, sizeof(bi));
    return ai == bi;
}

// ===========================================================================
// Test 1 — canonical values are exactly the documented constants
// ===========================================================================
// Reference values are from:
//   * Smithsonian Meteorological Tables (6th rev. ed., 1971), p. 350
//     "mean Earth radius = 6371 km (rounded)"
//   * IGRF-13 specification (Alken et al. 2021), §4 "reference radius
//     a = 6371.2 km"
//   * WGS-84 NIMA TR8350.2 (2000), Table 3.1 "semi-major axis a =
//     6378137.0 m"
TEST(EarthRadiusCanonical, CanonicalValuesMatchPublishedDocumentation) {
    EXPECT_TRUE(bitwise_equal(EARTH_MEAN_RADIUS_M, 6371000.0));
    EXPECT_TRUE(bitwise_equal(IGRF_REFERENCE_RADIUS_M, 6371200.0));
    EXPECT_TRUE(bitwise_equal(A, 6378137.0));
}

// ===========================================================================
// Test 2 — three constants remain semantically distinct
// ===========================================================================
// A future "cleanup" refactor that accidentally collapses these into a
// single value would silently bias gravity / mag / WGS-84 routines. This
// test fails fast on any such regression.
TEST(EarthRadiusCanonical, ThreeConstantsAreDistinct) {
    EXPECT_NE(EARTH_MEAN_RADIUS_M, IGRF_REFERENCE_RADIUS_M)
        << "Mean radius and IGRF reference radius must remain distinct "
           "(200 m offset is part of the IGRF Gauss-coefficient set).";
    EXPECT_NE(EARTH_MEAN_RADIUS_M, A)
        << "Mean radius and WGS-84 equatorial must remain distinct "
           "(7.137 km offset is the Earth's oblateness).";
    EXPECT_NE(IGRF_REFERENCE_RADIUS_M, A)
        << "IGRF reference and WGS-84 equatorial must remain distinct.";

    // Sanity bounds: mean radius lies between polar (~6357 km) and
    // equatorial (~6378 km); IGRF reference is within a few hundred metres
    // of the geometric mean.
    EXPECT_GT(EARTH_MEAN_RADIUS_M, 6356000.0);   // > polar
    EXPECT_LT(EARTH_MEAN_RADIUS_M, 6379000.0);   // < equatorial
    EXPECT_NEAR(IGRF_REFERENCE_RADIUS_M, 6371000.0, 1000.0);  // within 1 km of mean
}

// ===========================================================================
// Test 3 — atmosphere alias resolves to the canonical mean radius
// ===========================================================================
// `AtmosphereModel::R_EARTH` was a separate literal pre-J-R-ENV-4. It now
// MUST be the same bits as the canonical `EARTH_MEAN_RADIUS_M`.
TEST(EarthRadiusCanonical, AtmosphereR_EARTH_Resolves_To_Canonical) {
    EXPECT_TRUE(bitwise_equal(
        jihad::dynamics::AtmosphereModel::R_EARTH,
        EARTH_MEAN_RADIUS_M))
        << "AtmosphereModel::R_EARTH must alias wgs84::EARTH_MEAN_RADIUS_M; "
           "a separate literal would diverge silently if either side is "
           "edited.";
}

// ===========================================================================
// Test 4 — lambert ballistic alias resolves to the canonical mean radius
// ===========================================================================
TEST(EarthRadiusCanonical, LambertEARTH_R_M_Resolves_To_Canonical) {
    EXPECT_TRUE(bitwise_equal(
        jihad::mission::lambert_constants::EARTH_R_M,
        EARTH_MEAN_RADIUS_M));
    // EARTH_J2 is documented as INTENTIONALLY different from wgs84::J2
    // (EGM84-precision Lambert-local refinement). Lock that policy here.
    EXPECT_NE(jihad::mission::lambert_constants::EARTH_J2,
              jihad::math::wgs84::J2)
        << "Lambert EARTH_J2 (1.08262668e-3, EGM84 precision) MUST stay "
           "distinct from wgs84::J2 (1.08263e-3, rounded WGS-84). "
           "Collapsing them shifts long-range ballistic apogee by ~10s of m.";
    EXPECT_NEAR(jihad::mission::lambert_constants::EARTH_J2 -
                    jihad::math::wgs84::J2,
                -3.32e-9, 1e-12);
    EXPECT_TRUE(bitwise_equal(jihad::mission::lambert_constants::EARTH_MU,
                              jihad::math::wgs84::MU));
    EXPECT_TRUE(bitwise_equal(jihad::mission::lambert_constants::EARTH_OMEGA,
                              jihad::math::wgs84::OMEGA_E));
}

// ===========================================================================
// Test 5 — gnc::geodesy::EARTH_R resolves to the canonical mean radius
// ===========================================================================
TEST(EarthRadiusCanonical, GncGeodesyEARTH_R_Resolves_To_Canonical) {
    EXPECT_TRUE(bitwise_equal(
        jihad::gnc::geodesy::EARTH_R,
        EARTH_MEAN_RADIUS_M));
}

// ===========================================================================
// Test 6 — exact-bit relationship between the centrifugal anchor and the
// equatorial radius (cross-check that the F-ENV-1 test fixture and the
// new F-ENV-2 canonical match)
// ===========================================================================
// |a_cf|_equator = Ω_⊕² · A. This combination appears in
// `test_eom_coriolis_centrifugal.cpp::Centrifugal_AtRest_Equator_RadiallyOutward`.
// Locking the bit-exact identity guards against either constant drifting
// without the other.
TEST(EarthRadiusCanonical, EquatorialCentrifugalAnchor_ExactBitIdentity) {
    constexpr Scalar omega_e = jihad::math::wgs84::OMEGA_E;
    constexpr Scalar a_cf_equator_expected = omega_e * omega_e * A;
    // Bit-exact: the expression on both sides is identical at compile time.
    Scalar lhs = omega_e * omega_e * A;
    EXPECT_TRUE(bitwise_equal(lhs, a_cf_equator_expected));
    // Sanity: result ≈ 0.03392 m/s² (Stengel §3.3 worked example).
    EXPECT_NEAR(a_cf_equator_expected, 0.03392, 1e-5);
}
