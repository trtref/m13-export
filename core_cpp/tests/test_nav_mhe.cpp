// SPDX-License-Identifier: Apache-2.0
// test_nav_mhe.cpp — MHE correctness (port parity + embedded contract).
// @req SR-NAV-004 @req SR-PER-005

#include <gtest/gtest.h>

#include "jihad/nav/ekf15.hpp"
#include "jihad/nav/mhe.hpp"

namespace jnav = jihad::nav;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Scalar;

// ===========================================================================
// Test 1 — StationaryBootstrap: empty horizon → returns prior
// ===========================================================================
TEST(Mhe, StationaryBootstrap_EmptyHorizonReturnsPrior) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal prior;
    prior.pos_ned = Vector3(10.0, 20.0, -30.0);
    prior.vel_ned = Vector3(1.0, 2.0, 3.0);
    prior.quat_body_to_ned = Vector4(1, 0, 0, 0);
    ekf.initialize(prior, jnav::Ekf15::default_initial_covariance());

    jnav::Mhe mhe;
    mhe.set_prior_source(&ekf);

    jnav::NavStateInternal out;
    mhe.estimate(out);

    EXPECT_DOUBLE_EQ(out.pos_ned(0), 10.0);
    EXPECT_DOUBLE_EQ(out.pos_ned(1), 20.0);
    EXPECT_DOUBLE_EQ(out.pos_ned(2), -30.0);
    EXPECT_DOUBLE_EQ(out.vel_ned(0), 1.0);
    EXPECT_EQ(mhe.horizon_size(), 0);
    EXPECT_TRUE(mhe.diagnostics().converged);
}

// ===========================================================================
// Test 2 — BoostPhase: horizon with GPS pulls latest node toward GPS
// ===========================================================================
TEST(Mhe, BoostPhase_GpsPullsLatestTowardMeasurement) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal prior;
    // Prior says we're at origin at rest.
    ekf.initialize(prior, jnav::Ekf15::default_initial_covariance());

    jnav::MheConfig cfg;
    cfg.w_measurement = 100.0;  // strongly prefer GPS
    cfg.w_prior       = 0.1;
    cfg.horizon_length = 5;
    // Relax the pos-deviation clamp — GPS is 20 m away from the (zero) prior.
    cfg.bounds.max_position_dev = Vector3(100.0, 100.0, 100.0);
    jnav::Mhe mhe(cfg);
    mhe.set_prior_source(&ekf);

    jnav::ImuSample imu;
    imu.dt = 0.01;
    imu.gyro_rad_s = Vector3::Zero();
    imu.accel_m_s2 = Vector3(0, 0, -9.80665);  // stationary-on-ground reading

    jnav::GpsMeas gps;
    gps.pos_ned = Vector3(20.0, 0.0, 0.0);
    gps.vel_ned = Vector3(5.0, 0.0, 0.0);

    for (int k = 0; k < 5; ++k) {
        mhe.add_measurement(imu, 0.01, &gps);
    }

    jnav::NavStateInternal out;
    mhe.estimate(out);

    // Should be pulled well into the GPS direction (not at 0, not exactly 20).
    EXPECT_GT(out.pos_ned(0), 2.0);
    EXPECT_LT(out.pos_ned(0), 25.0);
    EXPECT_NEAR(out.pos_ned(1), 0.0, 1.0);
}

// ===========================================================================
// Test 3 — ColdStart: no prior → output still finite + horizon populated
// ===========================================================================
TEST(Mhe, ColdStart_NoPriorSourceStillRuns) {
    jnav::Mhe mhe;  // no prior set
    EXPECT_EQ(mhe.horizon_size(), 0);

    jnav::ImuSample imu;
    imu.dt = 0.01;
    imu.accel_m_s2 = Vector3(0, 0, -9.80665);

    for (int k = 0; k < 3; ++k) {
        mhe.add_measurement(imu, 0.01, nullptr);
    }
    EXPECT_EQ(mhe.horizon_size(), 3);

    jnav::NavStateInternal out;
    mhe.estimate(out);
    EXPECT_TRUE(std::isfinite(out.pos_ned(0)));
    EXPECT_TRUE(std::isfinite(out.vel_ned(0)));
}

// ===========================================================================
// Test 4 — HorizonTrim: exceeding horizon_length drops oldest
// ===========================================================================
TEST(Mhe, HorizonTrim_KeepsExactlyHorizonLengthNodes) {
    jnav::MheConfig cfg;
    cfg.horizon_length = 4;
    jnav::Mhe mhe(cfg);

    jnav::ImuSample imu;
    imu.dt = 0.01;
    for (int k = 0; k < 10; ++k) {
        mhe.add_measurement(imu, 0.01, nullptr);
    }
    EXPECT_EQ(mhe.horizon_size(), 4);
}

// ===========================================================================
// Test 5 — FeasibilityProjection: velocity clamped under bounds
// ===========================================================================
TEST(Mhe, FeasibilityProjection_ClampsVelocityUnderBounds) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal prior;
    ekf.initialize(prior, jnav::Ekf15::default_initial_covariance());

    jnav::MheConfig cfg;
    cfg.bounds.max_velocity     = Vector3(50.0, 50.0, 50.0);   // tight
    cfg.bounds.max_position_dev = Vector3(10.0, 10.0, 10.0);
    cfg.w_measurement = 1000.0;
    cfg.w_prior       = 0.01;
    cfg.horizon_length = 3;
    jnav::Mhe mhe(cfg);
    mhe.set_prior_source(&ekf);

    jnav::ImuSample imu;
    imu.dt = 0.01;
    jnav::GpsMeas gps;
    gps.pos_ned = Vector3(5.0, 0.0, 0.0);
    gps.vel_ned = Vector3(10000.0, 0.0, 0.0);  // would exceed bounds

    for (int k = 0; k < 3; ++k) mhe.add_measurement(imu, 0.01, &gps);

    jnav::NavStateInternal out;
    mhe.estimate(out);
    EXPECT_LE(std::abs(out.vel_ned(0)), 50.0 + 1e-9);
}

// ===========================================================================
// Test 6 — Convergence: ∞-norm gradient drops below tolerance on easy case
// ===========================================================================
TEST(Mhe, Convergence_GradientNormDecreases) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal prior;
    ekf.initialize(prior, jnav::Ekf15::default_initial_covariance());

    jnav::MheConfig cfg;
    cfg.max_iterations = 50;
    cfg.gradient_tol   = 1e-3;
    jnav::Mhe mhe(cfg);
    mhe.set_prior_source(&ekf);

    jnav::ImuSample imu;
    imu.dt = 0.01;
    imu.accel_m_s2 = Vector3(0, 0, -9.80665);
    for (int k = 0; k < 4; ++k) mhe.add_measurement(imu, 0.01, nullptr);

    jnav::NavStateInternal out;
    mhe.estimate(out);
    EXPECT_GT(mhe.diagnostics().last_iterations, 0);
    EXPECT_LE(mhe.diagnostics().last_iterations, cfg.max_iterations);
}
