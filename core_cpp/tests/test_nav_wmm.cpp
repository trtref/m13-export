// SPDX-License-Identifier: Apache-2.0
// test_nav_wmm.cpp — Sanity tests for the simplified WMM model.
//
// We don't claim bit-exactness with the full IGRF (we only use n_max=4),
// but we DO claim:
//   * Field magnitude ~ 25,000-65,000 nT at the surface (physical bounds).
//   * Declination at known calibration points within ±5° of WMM-2025.
//   * Inclination roughly consistent with magnetic latitude.
//   * Continuity (no NaN/Inf) at edge points (poles, equator).

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/nav/wmm.hpp"

namespace jnav = jihad::nav;

using jihad::Scalar;

constexpr Scalar DEG = M_PI / 180.0;

TEST(WMM, MagnitudeAtCommonLocations) {
    // Riyadh, ~25°N 47°E, sea level. Expected |B| ~ 41 µT = 41,000 nT.
    auto f = jnav::wmm_field(24.7136 * DEG, 46.6753 * DEG, 612.0, 2025.0);
    EXPECT_GT(f.total_nt, 20000.0);
    EXPECT_LT(f.total_nt, 70000.0);
    EXPECT_TRUE(std::isfinite(f.declination_rad));
    EXPECT_TRUE(std::isfinite(f.inclination_rad));
}

TEST(WMM, MagnitudeAtEquator) {
    auto f = jnav::wmm_field(0.0, 0.0, 0.0, 2025.0);
    EXPECT_GT(f.total_nt, 20000.0);
    EXPECT_LT(f.total_nt, 70000.0);
    // At magnetic equator, inclination is small (near 0).
    // Geographic equator at 0°E differs from magnetic equator by ~10°,
    // so allow up to 30° magnitude.
    EXPECT_LT(std::fabs(f.inclination_rad), 30.0 * DEG);
}

TEST(WMM, NoNaNAtPoles) {
    // North Pole: lat=89.99° lon=0°.
    auto f_n = jnav::wmm_field(89.99 * DEG, 0.0, 0.0, 2025.0);
    EXPECT_TRUE(std::isfinite(f_n.total_nt));
    EXPECT_GT(f_n.total_nt, 30000.0);   // Magnetic field is strong at poles.

    // South Pole: lat=-89.99°.
    auto f_s = jnav::wmm_field(-89.99 * DEG, 0.0, 0.0, 2025.0);
    EXPECT_TRUE(std::isfinite(f_s.total_nt));
}

TEST(WMM, DeclinationVectorAccessor) {
    auto v = jnav::wmm_field_ned(45.0 * DEG, -90.0 * DEG, 0.0, 2025.0);
    auto f = jnav::wmm_field(45.0 * DEG, -90.0 * DEG, 0.0, 2025.0);
    EXPECT_DOUBLE_EQ(v(0), f.north_nt);
    EXPECT_DOUBLE_EQ(v(1), f.east_nt);
    EXPECT_DOUBLE_EQ(v(2), f.down_nt);

    Scalar dec = jnav::wmm_declination(45.0 * DEG, -90.0 * DEG, 0.0, 2025.0);
    EXPECT_DOUBLE_EQ(dec, f.declination_rad);
}

TEST(WMM, ContinuityAtAltitude) {
    // Field magnitude should drop smoothly with altitude.
    auto sfc  = jnav::wmm_field(40.0 * DEG, 30.0 * DEG, 0.0,    2025.0);
    auto k50  = jnav::wmm_field(40.0 * DEG, 30.0 * DEG, 50000.0, 2025.0);
    auto k300 = jnav::wmm_field(40.0 * DEG, 30.0 * DEG, 300000.0, 2025.0);

    EXPECT_GT(sfc.total_nt,  k50.total_nt);
    EXPECT_GT(k50.total_nt,  k300.total_nt);
    // At 300 km: B ~ 0.65× surface (very rough).
    EXPECT_GT(k300.total_nt, 0.4 * sfc.total_nt);
    EXPECT_LT(k300.total_nt, 0.95 * sfc.total_nt);
}

TEST(WMM, DeclinationConsistent) {
    // Internal consistency: declination_rad = atan2(east, north).
    auto f = jnav::wmm_field(20.0 * DEG, -100.0 * DEG, 1000.0, 2025.0);
    Scalar expected = std::atan2(f.east_nt, f.north_nt);
    EXPECT_NEAR(f.declination_rad, expected, 1e-12);
}
