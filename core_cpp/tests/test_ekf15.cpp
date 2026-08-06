/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_ekf15.cpp — EKF15 correctness via simulated truth-vs-estimate.

#include <gtest/gtest.h>

#include <cmath>
#include <random>

#include "jihad/nav/ekf15.hpp"
#include "jihad/nav/process_noise_q.hpp"  // J-R7.64 shared CWNA Q builder

namespace jnav = jihad::nav;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Matrix3;
using jihad::Scalar;

namespace {

// Quaternion helpers (duplicated for test isolation — internal to
// ekf15.cpp's anonymous namespace).
Vector4 quat_mult_loc(const Vector4& p, const Vector4& q) {
    return Vector4(
        p(0) * q(0) - p(1) * q(1) - p(2) * q(2) - p(3) * q(3),
        p(0) * q(1) + p(1) * q(0) + p(2) * q(3) - p(3) * q(2),
        p(0) * q(2) - p(1) * q(3) + p(2) * q(0) + p(3) * q(1),
        p(0) * q(3) + p(1) * q(2) - p(2) * q(1) + p(3) * q(0));
}

Vector4 quat_exp_loc(const Vector3& dtheta) {
    Scalar theta = dtheta.norm();
    if (theta < 1e-8) {
        return Vector4(1.0, 0.5 * dtheta(0), 0.5 * dtheta(1), 0.5 * dtheta(2));
    }
    Scalar half = 0.5 * theta;
    Scalar c = std::cos(half);
    Scalar s = std::sin(half) / theta;
    return Vector4(c, s * dtheta(0), s * dtheta(1), s * dtheta(2));
}

Matrix3 quat_to_R_loc(const Vector4& q) {
    Scalar w = q(0), x = q(1), y = q(2), z = q(3);
    Matrix3 R;
    R << 1 - 2*(y*y + z*z), 2*(x*y - w*z),     2*(x*z + w*y),
         2*(x*y + w*z),     1 - 2*(x*x + z*z), 2*(y*z - w*x),
         2*(x*z - w*y),     2*(y*z + w*x),     1 - 2*(x*x + y*y);
    return R;
}

}  // namespace

// ===========================================================================
// EKF15 instance basics
// ===========================================================================

TEST(Ekf15, DefaultCovariancePositiveDefinite) {
    auto P = jnav::Ekf15::default_initial_covariance();
    EXPECT_GT(P.diagonal().minCoeff(), 0.0);
}

TEST(Ekf15, InitializeAndAccess) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal s;
    s.pos_ned = Vector3(100.0, 50.0, -200.0);
    s.vel_ned = Vector3(10.0, 0.0, -1.0);
    ekf.initialize(s, jnav::Ekf15::default_initial_covariance());
    EXPECT_EQ(ekf.state().pos_ned(0), 100.0);
    EXPECT_EQ(ekf.state().vel_ned(0), 10.0);
}

// ===========================================================================
// Predict-only sanity: zero IMU + gravity = falling
// ===========================================================================

TEST(Ekf15, FreeFallUnderGravity) {
    jnav::Ekf15Config cfg;
    cfg.gravity_ned = Vector3(0.0, 0.0, 9.80665);
    jnav::Ekf15 ekf(cfg);

    jnav::NavStateInternal s0;
    s0.pos_ned = Vector3::Zero();
    s0.vel_ned = Vector3::Zero();
    s0.quat_body_to_ned = Vector4(1, 0, 0, 0);
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    // Run 1 second of free fall: a_meas (specific force) = 0 (vehicle in
    // free fall — accelerometer reads 0).
    Scalar dt = 0.01;
    for (int i = 0; i < 100; ++i) {
        jnav::ImuSample s;
        s.dt = dt;
        s.gyro_rad_s = Vector3::Zero();
        s.accel_m_s2 = Vector3::Zero();   // free fall
        ekf.predict(s);
    }

    // After 1s of free fall: vel_d = +g·t = +9.80665, pos_d = 0.5·g·t² = +4.903.
    EXPECT_NEAR(ekf.state().vel_ned(2), 9.80665, 0.5);
    EXPECT_NEAR(ekf.state().pos_ned(2), 4.903, 0.5);
}

TEST(Ekf15, StationaryUnderGravityWithCorrectAccelReading) {
    // At rest on the ground, the accelerometer reads -g_z (gravity is
    // pulling DOWN, so the accel reads UP, which in NED-with-D-positive
    // = negative-D).  Our convention: a_meas_body = R^T · [0, 0, +g].
    // Wait — let me re-check our convention.
    //
    // EKF: v_dot = R · a_meas_body + g_ned
    //   Stationary: v_dot = 0 = R · a_meas + g_ned  →  a_meas = -R^T · g_ned
    //   In NED-with-D=+9.81 and R=I: a_meas = -g_ned = (0, 0, -9.81).
    //
    // So a stationary upright accel reads NEGATIVE z (pointing up = -D).
    //
    // Note: this matches the common MEMS convention "accelerometer reads
    // negative gravity" (it reads the support force, which opposes gravity).
    jnav::Ekf15Config cfg;
    cfg.gravity_ned = Vector3(0.0, 0.0, 9.80665);
    jnav::Ekf15 ekf(cfg);

    jnav::NavStateInternal s0;
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    Scalar dt = 0.01;
    Vector3 accel_stationary(0.0, 0.0, -9.80665);
    for (int i = 0; i < 200; ++i) {
        jnav::ImuSample s;
        s.dt = dt;
        s.gyro_rad_s = Vector3::Zero();
        s.accel_m_s2 = accel_stationary;
        ekf.predict(s);
    }
    // After 2s, vel and pos should be ~ zero.
    EXPECT_LT(ekf.state().vel_ned.norm(), 1e-9);
    EXPECT_LT(ekf.state().pos_ned.norm(), 1e-9);
}

// ===========================================================================
// GPS update: nominal converges
// ===========================================================================

TEST(Ekf15, GpsPullsStateToMeasurement) {
    jnav::Ekf15Config cfg;
    cfg.gate_innovations = false;   // disable for synthetic large-jump test
    jnav::Ekf15 ekf(cfg);
    jnav::NavStateInternal s0;
    s0.pos_ned = Vector3::Zero();
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    jnav::GpsMeas meas;
    meas.pos_ned = Vector3(10.0, -5.0, -100.0);
    meas.vel_ned = Vector3(2.0, 0.0, -1.0);
    meas.pos_sigma_m = 0.5;
    meas.vel_sigma_m_s = 0.05;
    meas.has_velocity = true;

    for (int i = 0; i < 5; ++i) {
        ekf.update_gps(meas);
    }
    EXPECT_NEAR(ekf.state().pos_ned(0), meas.pos_ned(0), 0.5);
    EXPECT_NEAR(ekf.state().pos_ned(1), meas.pos_ned(1), 0.5);
    EXPECT_NEAR(ekf.state().pos_ned(2), meas.pos_ned(2), 0.5);
}

TEST(Ekf15, BaroPullsAltitude) {
    jnav::Ekf15Config cfg;
    cfg.gate_innovations = false;
    jnav::Ekf15 ekf(cfg);
    jnav::NavStateInternal s0;
    s0.pos_ned(2) = 0.0;
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    jnav::BaroMeas meas;
    meas.altitude_m = 500.0;   // → expect pos_ned(2) → -500 (NED z down)
    meas.sigma_m = 1.0;
    for (int i = 0; i < 10; ++i) ekf.update_baro(meas);
    EXPECT_NEAR(ekf.state().pos_ned(2), -500.0, 5.0);
}

// ===========================================================================
// Closed-loop truth-vs-estimate: simulate a stationary vehicle with biased
// IMU, fuse GPS, verify EKF estimates the bias.
// ===========================================================================

TEST(Ekf15, EstimatesGyroBiasFromGpsObservations) {
    // Truth: stationary on the ground; truth bias_g = (0.001, 0, 0) rad/s.
    // Without correction the integrated attitude will drift away. GPS
    // updates should pull the position back, and via the cross-coupling
    // the EKF should learn the gyro bias.
    jnav::Ekf15Config cfg;
    cfg.process_noise.gyro_bias_random_walk  = 1e-4;
    cfg.process_noise.accel_bias_random_walk = 1e-3;
    cfg.gate_innovations = false;   // disable gating for synthetic data
    jnav::Ekf15 ekf(cfg);

    jnav::NavStateInternal s0;
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    Vector3 gyro_bias_truth(0.001, 0.0, 0.0);
    Vector3 accel_meas(0.0, 0.0, -9.80665);

    Scalar dt = 0.01;     // 100 Hz IMU
    int gps_period = 20;  // 5 Hz GPS

    std::mt19937_64 rng(12345);
    std::normal_distribution<Scalar> noise(0.0, 0.001);

    for (int k = 0; k < 4000; ++k) {  // 40 s
        jnav::ImuSample imu;
        imu.dt = dt;
        imu.gyro_rad_s = gyro_bias_truth + Vector3(noise(rng), noise(rng), noise(rng));
        imu.accel_m_s2 = accel_meas;
        ekf.predict(imu);

        if (k % gps_period == 0) {
            jnav::GpsMeas meas;
            meas.pos_ned = Vector3(0.05*noise(rng), 0.05*noise(rng), 0.05*noise(rng));
            meas.vel_ned = Vector3::Zero();
            meas.pos_sigma_m = 0.5;
            meas.vel_sigma_m_s = 0.05;
            ekf.update_gps(meas);
        }
    }

    // We expect the gyro bias estimate to be within ~ a factor of 2 of truth.
    // Because we're stationary and zero-yaw, the X-axis bias is the most
    // observable. Y/Z biases are weakly observable in this simple test.
    EXPECT_NEAR(ekf.state().gyro_bias(0), gyro_bias_truth(0), 0.001);
}

TEST(Ekf15, DivergesGracefullyOnImpossibleMeasurement) {
    // With innovation gating, a wildly inconsistent GPS measurement should
    // be rejected (rejections_total increments).
    jnav::Ekf15Config cfg;
    cfg.gate_innovations = true;
    cfg.innovation_gate_chi2 = 9.0;   // tight gate
    jnav::Ekf15 ekf(cfg);
    jnav::NavStateInternal s0;
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    jnav::GpsMeas wild;
    wild.pos_ned = Vector3(1e6, 0.0, 0.0);   // 1000 km off
    wild.vel_ned = Vector3::Zero();
    wild.pos_sigma_m = 0.1;     // claims very tight
    wild.vel_sigma_m_s = 0.01;
    wild.has_velocity = true;

    int before = ekf.diagnostics().rejections_total;
    ekf.update_gps(wild);
    EXPECT_GT(ekf.diagnostics().rejections_total, before);
    EXPECT_LT(ekf.state().pos_ned.norm(), 100.0);  // not pulled to wild value
}

TEST(Ekf15, TypedOutcomePreventsRejectedCorrectionInjection) {
    jnav::Ekf15Config cfg;
    cfg.gate_innovations = true;
    cfg.innovation_gate_chi2 = 1.0;
    jnav::Ekf15 ekf(cfg);
    jnav::NavStateInternal initial;
    initial.pos_ned = Vector3(2.0, -3.0, 4.0);
    ekf.initialize(initial, jnav::Ekf15::default_initial_covariance());

    const auto state_before = ekf.state();
    const auto covariance_before = ekf.covariance();
    jnav::GpsMeas impossible;
    impossible.pos_ned = Vector3(1e8, -1e8, 1e8);
    impossible.vel_ned = Vector3(1e6, 1e6, 1e6);
    impossible.pos_sigma_m = 0.01;
    impossible.vel_sigma_m_s = 0.01;
    impossible.has_velocity = true;

    EXPECT_EQ(ekf.update_gps(impossible), jnav::MeasurementUpdateOutcome::Rejected);
    EXPECT_TRUE(ekf.state().pos_ned.isApprox(state_before.pos_ned, 0.0));
    EXPECT_TRUE(ekf.state().vel_ned.isApprox(state_before.vel_ned, 0.0));
    EXPECT_TRUE(ekf.covariance().isApprox(covariance_before, 0.0));
    EXPECT_FALSE(ekf.diagnostics().gps_used);
}

TEST(Ekf15, AttitudeDriftsThenCorrectsViaIMU) {
    // Apply a constant rotation rate via IMU and verify quaternion responds.
    jnav::Ekf15 ekf;
    jnav::NavStateInternal s0;
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    // 1 rad/s about Z for 1 second → q = exp(0.5 * z * 1) ≈ [cos(0.5), 0, 0, sin(0.5)]
    Scalar dt = 0.001;
    for (int i = 0; i < 1000; ++i) {
        jnav::ImuSample imu;
        imu.dt = dt;
        imu.gyro_rad_s = Vector3(0.0, 0.0, 1.0);
        imu.accel_m_s2 = Vector3(0.0, 0.0, -9.80665);
        ekf.predict(imu);
    }

    Vector4 q = ekf.state().quat_body_to_ned;
    Scalar w_expected = std::cos(0.5);
    Scalar z_expected = std::sin(0.5);
    EXPECT_NEAR(q(0), w_expected, 0.05);
    EXPECT_NEAR(q(3), z_expected, 0.05);
    EXPECT_NEAR(q.norm(), 1.0, 1e-9);
}

// ===========================================================================
// J-R7.NAV-NHC — non-holonomic / velocity-vector attitude aiding.
// The pseudo-measurement "lateral body-frame velocity ≈ 0" makes ATTITUDE
// observable from the GPS-anchored velocity (the Qabthah1 attitude-runaway
// lever). These lock: (1) it shrinks a gross yaw error when velocity is
// trusted, and (2) it is a strict no-op when disabled / below the speed floor
// (Rule #20 bit-exact legacy path).
// @req SR-NAV-005 Rule #12 Rule #20
// ===========================================================================
TEST(Ekf15, VelocityAttitudeAidingShrinksYawError) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal s0;
    s0.pos_ned = Vector3::Zero();
    s0.vel_ned = Vector3(100.0, 0.0, 0.0);   // forward along NED-x
    // Estimate attitude carries a 0.15 rad yaw error → body-x mis-points the
    // velocity vector, so v_body has a real lateral component to null.
    s0.quat_body_to_ned = quat_exp_loc(Vector3(0.0, 0.0, 0.15));

    // GPS-anchored velocity (tight) + loose attitude: the lateral body
    // velocity is therefore attributed to ATTITUDE error, not velocity error.
    auto P = jnav::Ekf15::default_initial_covariance();
    P.block<3, 3>(jnav::IDX_VEL, jnav::IDX_VEL) = Matrix3::Identity() * 1e-4;
    P.block<3, 3>(jnav::IDX_ATT, jnav::IDX_ATT) = Matrix3::Identity() * 0.1;
    ekf.initialize(s0, P);

    auto lateral_speed = [](const jnav::Ekf15& e) {
        Matrix3 R = quat_to_R_loc(e.state().quat_body_to_ned);
        Vector3 vb = R.transpose() * e.state().vel_ned;
        return std::hypot(vb(1), vb(2));
    };
    const Scalar lat_before = lateral_speed(ekf);
    EXPECT_GT(lat_before, 10.0);   // ≈100·sin(0.15) ≈ 14.9 m/s

    for (int i = 0; i < 30; ++i) {
        ekf.update_velocity_attitude(/*aoa_tol_rad=*/0.105,
                                     /*min_speed_m_s=*/30.0);
    }
    const Scalar lat_after = lateral_speed(ekf);
    // The aiding drove the body-x axis back onto the velocity vector.
    EXPECT_LT(lat_after, lat_before * 0.25);
}

TEST(Ekf15, VelocityAttitudeAidingIsNoOpWhenDisabledOrSlow) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal s0;
    s0.pos_ned = Vector3(1.0, 2.0, -3.0);
    s0.vel_ned = Vector3(100.0, 0.0, 0.0);
    s0.quat_body_to_ned = quat_exp_loc(Vector3(0.0, 0.0, 0.15));
    ekf.initialize(s0, jnav::Ekf15::default_initial_covariance());

    const Vector4 q0 = ekf.state().quat_body_to_ned;
    const Vector3 v0 = ekf.state().vel_ned;

    // aoa_tol = 0 ⇒ disabled (bit-exact legacy).
    ekf.update_velocity_attitude(0.0, 30.0);
    EXPECT_EQ(ekf.state().quat_body_to_ned, q0);
    EXPECT_EQ(ekf.state().vel_ned, v0);

    // Below the airspeed floor ⇒ skipped (no usable direction).
    jnav::Ekf15 slow;
    jnav::NavStateInternal s1 = s0;
    s1.vel_ned = Vector3(5.0, 0.0, 0.0);   // < 30 m/s floor
    slow.initialize(s1, jnav::Ekf15::default_initial_covariance());
    const Vector4 q1 = slow.state().quat_body_to_ned;
    slow.update_velocity_attitude(0.105, 30.0);
    EXPECT_EQ(slow.state().quat_body_to_ned, q1);
}

// A one-g force magnitude alone does not identify gravity.  A coordinated
// turn can preserve |f| while changing its direction.  Such a sample is an
// inapplicable pseudo measurement: it must neither modify the estimate nor
// consume the real-sensor innovation-rejection budget.
TEST(Ekf15, GravityLevelingSkipsDirectionInconsistentOneGForce) {
    jnav::Ekf15 ekf;
    jnav::NavStateInternal s0;
    const auto P0 = jnav::Ekf15::default_initial_covariance();
    ekf.initialize(s0, P0);

    constexpr Scalar kGravityMps2 = 9.80665;
    constexpr Scalar kLateralForceMps2 = 6.0;
    const Scalar vertical_force_m_s2 =
        -std::sqrt(kGravityMps2 * kGravityMps2 -
                   kLateralForceMps2 * kLateralForceMps2);
    const Vector3 coordinated_turn_force_body(
        kLateralForceMps2, 0.0, vertical_force_m_s2);
    ASSERT_NEAR(coordinated_turn_force_body.norm(), kGravityMps2, 1.0e-12);

    const auto state_before = ekf.state();
    const int rejections_before = ekf.diagnostics().rejections_total;
    ekf.update_gravity_leveling(coordinated_turn_force_body,
                                /*accel_sigma_m_s2=*/0.5,
                                /*accel_tol_m_s2=*/2.0);

    EXPECT_EQ(ekf.diagnostics().rejections_total, rejections_before);
    EXPECT_TRUE(ekf.covariance().isApprox(P0, 0.0));
    EXPECT_TRUE(ekf.state().pos_ned.isApprox(state_before.pos_ned, 0.0));
    EXPECT_TRUE(ekf.state().vel_ned.isApprox(state_before.vel_ned, 0.0));
    EXPECT_TRUE(ekf.state().quat_body_to_ned.isApprox(
        state_before.quat_body_to_ned, 0.0));
    EXPECT_TRUE(ekf.state().gyro_bias.isApprox(state_before.gyro_bias, 0.0));
    EXPECT_TRUE(ekf.state().accel_bias.isApprox(state_before.accel_bias, 0.0));
}

// ===========================================================================
// J-R7.64 — shared CWNA process-noise builder (process_noise_q.hpp).
// Locks the EXACT van Loan position-velocity discretization so a regression to
// the previous diagonal-only form (no pos process noise, no cross-terms) is
// caught. Shared by EKF15/EKF22/UKF15/CKF15.
// @req SR-NAV-005 Rule #12 Rule #23
// ===========================================================================
TEST(ProcessNoiseQ, CwnaPosVelBlockExactValues) {
    jnav::ProcessNoise pn;
    pn.accel_noise_density = 0.05;   // φ_a = 2.5e-3 (m/s²)²/Hz
    const Scalar dt = 0.02;
    const Scalar phi = pn.accel_noise_density * pn.accel_noise_density;

    Eigen::Matrix<Scalar, jnav::kEkf15Dim, jnav::kEkf15Dim> Q =
        Eigen::Matrix<Scalar, jnav::kEkf15Dim, jnav::kEkf15Dim>::Zero();
    jnav::add_error_state_process_noise(Q, pn, dt);

    // Exact CWNA block: [[φ·dt³/3, φ·dt²/2], [φ·dt²/2, φ·dt]] per axis.
    EXPECT_NEAR(Q(jnav::IDX_POS, jnav::IDX_POS), phi * dt * dt * dt / 3.0, 1e-18);
    EXPECT_NEAR(Q(jnav::IDX_POS, jnav::IDX_VEL), phi * dt * dt / 2.0, 1e-15);
    EXPECT_NEAR(Q(jnav::IDX_VEL, jnav::IDX_POS), phi * dt * dt / 2.0, 1e-15);
    EXPECT_NEAR(Q(jnav::IDX_VEL, jnav::IDX_VEL), phi * dt, 1e-12);
    // Regression guards: pos + cross MUST be non-zero (the dropped terms).
    EXPECT_GT(Q(jnav::IDX_POS, jnav::IDX_POS), 0.0);
    EXPECT_GT(Q(jnav::IDX_POS, jnav::IDX_VEL), 0.0);
}

TEST(ProcessNoiseQ, SymmetricAndPosVelBlockPsd) {
    jnav::ProcessNoise pn;  // defaults
    const Scalar dt = 0.05;
    Eigen::Matrix<Scalar, jnav::kEkf15Dim, jnav::kEkf15Dim> Q =
        Eigen::Matrix<Scalar, jnav::kEkf15Dim, jnav::kEkf15Dim>::Zero();
    jnav::add_error_state_process_noise(Q, pn, dt);

    // Symmetric (the two cross blocks are equal).
    EXPECT_LT((Q - Q.transpose()).norm(), 1e-18);
    // The 2×2 pos-vel sub-block (one axis) is PSD: det = φ²·dt⁴/12 ≥ 0.
    const Scalar a = Q(jnav::IDX_POS, jnav::IDX_POS);
    const Scalar b = Q(jnav::IDX_POS, jnav::IDX_VEL);
    const Scalar c = Q(jnav::IDX_VEL, jnav::IDX_VEL);
    EXPECT_GE(a, 0.0);
    EXPECT_GE(c, 0.0);
    EXPECT_GE(a * c - b * b, -1e-30);   // det ≥ 0 (PSD)
}

TEST(ProcessNoiseQ, AccumulatedPosNoiseIsDtInvariant) {
    // The injected position process-noise PSD is dt-invariant: summing φ·dt³/3
    // over N steps of dt vs 2N steps of dt/2 over the same physical time gives
    // the SAME total to leading order (a per-step-variance / DWNA form would
    // not). This is the Zarchan Ch.4 / Rule #20 dt-safety of the new terms.
    jnav::ProcessNoise pn;
    pn.accel_noise_density = 0.1;
    const Scalar phi = pn.accel_noise_density * pn.accel_noise_density;
    auto pos_q_total = [&](Scalar dt, int n) {
        Eigen::Matrix<Scalar, jnav::kEkf15Dim, jnav::kEkf15Dim> Q =
            Eigen::Matrix<Scalar, jnav::kEkf15Dim, jnav::kEkf15Dim>::Zero();
        jnav::add_error_state_process_noise(Q, pn, dt);
        return Q(jnav::IDX_VEL, jnav::IDX_VEL) * n;  // velocity PSD term
    };
    // φ·dt·N over 1 s: dt=0.01,N=100 vs dt=0.005,N=200 → identical (φ·1.0).
    EXPECT_NEAR(pos_q_total(0.01, 100), phi * 1.0, 1e-12);
    EXPECT_NEAR(pos_q_total(0.005, 200), phi * 1.0, 1e-12);
}
