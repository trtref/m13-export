// SPDX-License-Identifier: Apache-2.0
// test_nav_air_data.cpp — Air Data Computer correctness.

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/nav/air_data.hpp"

namespace jnav = jihad::nav;
using jihad::Scalar;

TEST(AirData, ZeroPitotGivesZeroSpeed) {
    jnav::AirDataConfig cfg;
    auto ad = jnav::compute_air_data(0.0, cfg.p0, cfg.T0, cfg);
    EXPECT_EQ(ad.ias_m_s, 0.0);
    EXPECT_EQ(ad.cas_m_s, 0.0);
    EXPECT_EQ(ad.tas_m_s, 0.0);
    EXPECT_EQ(ad.mach,    0.0);
    EXPECT_TRUE(ad.valid);
}

TEST(AirData, NegativePitotInvalid) {
    jnav::AirDataConfig cfg;
    auto ad = jnav::compute_air_data(-100.0, cfg.p0, cfg.T0, cfg);
    EXPECT_FALSE(ad.valid);
}

TEST(AirData, IasMatchesIncompressibleFormula) {
    jnav::AirDataConfig cfg;
    Scalar q = 1000.0;     // Pa  → V_ias = sqrt(2*1000/1.225) ≈ 40.41 m/s
    auto ad = jnav::compute_air_data(q, cfg.p0, cfg.T0, cfg);
    Scalar expected = std::sqrt(2.0 * q / cfg.rho0);
    EXPECT_NEAR(ad.ias_m_s, expected, 1e-9);
}

TEST(AirData, MachAtSeaLevelSubsonic) {
    jnav::AirDataConfig cfg;
    // At sea level, M=0.5: q = p0 · ((1 + 0.5·γ·0.25)^(γ/(γ-1)) - 1)
    //                     = 101325 · (1.07^3.5 - 1) ≈ 17804 Pa
    Scalar mach_target = 0.5;
    Scalar q = cfg.p0 * (std::pow(1.0 + 0.5 * (cfg.gamma - 1.0) * mach_target * mach_target,
                                   cfg.gamma / (cfg.gamma - 1.0)) - 1.0);
    auto ad = jnav::compute_air_data(q, cfg.p0, cfg.T0, cfg);
    EXPECT_NEAR(ad.mach, mach_target, 1e-6);
}

TEST(AirData, MachAtSeaLevelTransonic) {
    jnav::AirDataConfig cfg;
    Scalar mach_target = 0.95;
    Scalar q = cfg.p0 * (std::pow(1.0 + 0.5 * (cfg.gamma - 1.0) * mach_target * mach_target,
                                   cfg.gamma / (cfg.gamma - 1.0)) - 1.0);
    auto ad = jnav::compute_air_data(q, cfg.p0, cfg.T0, cfg);
    EXPECT_NEAR(ad.mach, mach_target, 1e-6);
}

TEST(AirData, MachAtSeaLevelSupersonic) {
    jnav::AirDataConfig cfg;
    Scalar mach_target = 2.5;
    // Compute q from supersonic Rayleigh-pitot:
    Scalar e1 = cfg.gamma / (cfg.gamma - 1.0);
    Scalar e2 = 1.0 / (cfg.gamma - 1.0);
    Scalar M2 = mach_target * mach_target;
    Scalar t1 = std::pow((cfg.gamma + 1.0) * M2 / 2.0, e1);
    Scalar t2 = std::pow((cfg.gamma + 1.0) / (2.0 * cfg.gamma * M2 - (cfg.gamma - 1.0)), e2);
    Scalar p_ratio = t1 * t2;
    Scalar q = cfg.p0 * (p_ratio - 1.0);

    auto ad = jnav::compute_air_data(q, cfg.p0, cfg.T0, cfg);
    EXPECT_NEAR(ad.mach, mach_target, 1e-4);   // bisection tolerance
}

TEST(AirData, PressureAltitudeAtSeaLevel) {
    jnav::AirDataConfig cfg;
    Scalar h = jnav::pressure_altitude(cfg.p0, cfg);
    EXPECT_NEAR(h, 0.0, 1e-6);
}

TEST(AirData, PressureAltitudeAtFlightLevel) {
    jnav::AirDataConfig cfg;
    // At 5000 m (FL 164):
    //   p = p0 · (1 - L·h/T0)^(g/(R·L))
    //   p = 101325 · (1 - 0.0065*5000/288.15)^(9.80665/(287.05287*0.0065))
    //   p ≈ 54019 Pa
    Scalar p_5km = cfg.p0 * std::pow(1.0 - cfg.L * 5000.0 / cfg.T0,
                                      cfg.g / (cfg.R_specific * cfg.L));
    Scalar h = jnav::pressure_altitude(p_5km, cfg);
    EXPECT_NEAR(h, 5000.0, 1e-3);
}

TEST(AirData, TasGreaterThanIasAtAltitude) {
    jnav::AirDataConfig cfg;
    // At higher altitude, lower density, so for same q:
    //   IAS uses ρ0 (sea-level), TAS uses ρ_local — TAS > IAS.
    Scalar q = 5000.0;
    Scalar p_h = 50000.0;     // ~5500 m
    Scalar T_h = 252.0;       // K
    auto ad = jnav::compute_air_data(q, p_h, T_h, cfg);
    EXPECT_GT(ad.tas_m_s, ad.ias_m_s);
}

TEST(AirData, DynamicPressureMatchesTasFormula) {
    jnav::AirDataConfig cfg;
    Scalar q_pitot = 10000.0;
    Scalar p_s = cfg.p0;
    Scalar T = cfg.T0;
    auto ad = jnav::compute_air_data(q_pitot, p_s, T, cfg);

    Scalar rho = jnav::density_from_pT(p_s, T, cfg);
    Scalar q_expected = 0.5 * rho * ad.tas_m_s * ad.tas_m_s;
    EXPECT_NEAR(ad.dynamic_pressure_pa, q_expected, 1e-9);
}
