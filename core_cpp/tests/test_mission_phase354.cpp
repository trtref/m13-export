// SPDX-License-Identifier: Apache-2.0
// Phase 3.5.4 unit tests — PIP predictor.

#include "jihad/mission/pip_predictor.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::mission;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// pip_predictor
// ---------------------------------------------------------------------------

TEST(PIPPredictor, FreeFallVerticalGivesPositiveTTI) {
    PIPInputs in;
    in.lat_rad = 33.0 * M_PI / 180.0;
    in.lon_rad = 35.0 * M_PI / 180.0;
    in.alt_m = 10000.0;     // 10 km up
    in.v_up_mps = 0.0;       // pure drop
    const Scalar tti = tti_seconds(in);
    EXPECT_GT(tti, 0.0);
    // t = √(2 h / g) = √(2·10000/9.80665) ≈ 45.2 s
    EXPECT_NEAR(45.2, tti, 0.5);
}

TEST(PIPPredictor, AscendingThenFallingTTILonger) {
    PIPInputs in;
    in.alt_m = 10000.0;
    in.v_up_mps = 100.0;   // still ascending
    EXPECT_GT(tti_seconds(in), 45.2);
}

TEST(PIPPredictor, GroundHorizontalDisplacementMatchesVtimesT) {
    PIPInputs in;
    in.lat_rad = 0.0;
    in.lon_rad = 0.0;
    in.alt_m = 5000.0;
    in.v_up_mps = 0.0;
    in.v_north_mps = 200.0;     // 200 m/s northward
    in.v_east_mps = 0.0;
    auto pip = predict_pip(in);
    const Scalar expected_north = 200.0 * pip.time_to_impact_s;
    EXPECT_NEAR(expected_north, pip.pip_ned[0], 1.0);
    EXPECT_NEAR(0.0, pip.pip_ned[1], 1.0);
}

TEST(PIPPredictor, WindEnlargesCovariance) {
    PIPInputs in;
    in.alt_m = 10000.0;
    in.v_north_mps = 100.0;
    in.wind_sigma_mps = 0.0;
    auto pip0 = predict_pip(in);
    in.wind_sigma_mps = 10.0;
    auto pip1 = predict_pip(in);
    EXPECT_GT(pip1.covariance_ned(0,0), pip0.covariance_ned(0,0));
    EXPECT_GT(pip1.covariance_ned(1,1), pip0.covariance_ned(1,1));
}

TEST(PIPPredictor, MassUncertaintyAffectsRangeAxis) {
    PIPInputs in;
    in.alt_m = 10000.0;
    in.v_north_mps = 100.0;
    in.d_range_d_mass_m_per_kg = 5.0;   // 5 m per kg
    in.mass_sigma_kg = 2.0;            // 2 kg uncertainty
    auto pip = predict_pip(in);
    // sigma_n is hypot(wind, mass·dR/dm) → larger than wind alone
    const Scalar wind_part = in.wind_sigma_mps * pip.time_to_impact_s;
    const Scalar mass_part = 5.0 * 2.0;
    const Scalar exp_var = wind_part * wind_part + mass_part * mass_part;
    EXPECT_NEAR(exp_var, pip.covariance_ned(0, 0), 1.0);
}

TEST(PIPPredictor, RangeRemainingPositive) {
    PIPInputs in;
    in.lat_rad = 0.0;
    in.lon_rad = 0.0;
    in.alt_m = 10000.0;
    in.v_north_mps = 200.0;
    auto pip = predict_pip(in);
    EXPECT_GT(pip.range_remaining_m, 0.0);
}
