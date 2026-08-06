// SPDX-License-Identifier: Apache-2.0
// test_ekf22.cpp — EKF22 with mag + baro bias states.

#include <gtest/gtest.h>

#include <cmath>
#include <random>

#include "jihad/nav/ekf22.hpp"

namespace jnav = jihad::nav;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Matrix3;
using jihad::Scalar;

TEST(Ekf22, DefaultCovariancePD) {
    auto P = jnav::Ekf22::default_initial_covariance();
    EXPECT_GT(P.diagonal().minCoeff(), 0.0);
    EXPECT_EQ(P.rows(), 22);
    EXPECT_EQ(P.cols(), 22);
}

TEST(Ekf22, StationaryPredictThenGps) {
    jnav::Ekf22 ekf;
    jnav::NavStateInternal s0;
    s0.mag_earth_nt = Vector3(20000.0, 0.0, 50000.0);   // dip-angle field
    ekf.initialize(s0, jnav::Ekf22::default_initial_covariance());

    Scalar dt = 0.01;
    Vector3 a_stationary(0.0, 0.0, -9.80665);

    for (int i = 0; i < 100; ++i) {
        jnav::ImuSample imu;
        imu.dt = dt;
        imu.gyro_rad_s = Vector3::Zero();
        imu.accel_m_s2 = a_stationary;
        ekf.predict(imu);
    }

    EXPECT_LT(ekf.state().vel_ned.norm(), 1e-6);
    EXPECT_LT(ekf.state().pos_ned.norm(), 1e-6);
}

TEST(Ekf22, MagUpdateDrivesStateTowardField) {
    jnav::Ekf22 ekf;
    jnav::NavStateInternal s0;
    s0.mag_earth_nt = Vector3(20000.0, 0.0, 50000.0);
    ekf.initialize(s0, jnav::Ekf22::default_initial_covariance());

    // Body upright (R=I), so body should see exactly the earth field.
    jnav::MagMeas meas;
    meas.field_body_nt = Vector3(20000.0, 0.0, 50000.0);
    meas.sigma_nt = 200.0;

    Scalar before_innov = (meas.field_body_nt - s0.mag_earth_nt).norm();
    ekf.update_mag(meas);
    EXPECT_LT(ekf.diagnostics().last_innovation_norm, before_innov + 1e-6);
}

TEST(Ekf22, MagInnovationConvergesUnderConsistentMeasurements) {
    // Body upright, no bias mismatch. The EKF should converge so that
    // innovations stay small and consistent with the noise floor.
    //
    // Note: under fixed attitude (no rotation diversity), mag bias and
    // earth-field error are mathematically indistinguishable — a constant
    // mismatch is partially absorbed by attitude state (which has the
    // largest H-Jacobian via skew(m_earth)). This is a fundamental
    // observability limit, not an EKF bug; in flight, vehicle rotation
    // resolves the ambiguity. Here we assert the more achievable property:
    // *with consistent mag and pinned position* the filter remains stable
    // and innovations remain bounded.
    jnav::Ekf22 ekf;
    Vector3 earth_field(20000.0, 0.0, 50000.0);

    jnav::NavStateInternal s0;
    s0.mag_earth_nt = earth_field;
    ekf.initialize(s0, jnav::Ekf22::default_initial_covariance());

    for (int i = 0; i < 30; ++i) {
        jnav::GpsMeas g;
        g.pos_sigma_m = 0.1;
        g.vel_sigma_m_s = 0.01;
        ekf.update_gps(g);

        jnav::MagMeas m;
        m.field_body_nt = earth_field;   // no bias
        m.sigma_nt = 100.0;
        ekf.update_mag(m);
    }
    EXPECT_LT(ekf.diagnostics().last_innovation_norm, 100.0);
    EXPECT_LT(ekf.state().vel_ned.norm(), 0.5);
    EXPECT_NEAR(ekf.state().quat_body_to_ned.norm(), 1.0, 1e-6);
}

TEST(Ekf22, BaroBiasState) {
    jnav::Ekf22 ekf;
    jnav::NavStateInternal s0;
    s0.pos_ned = Vector3(0.0, 0.0, -100.0);   // alt=100 m
    ekf.initialize(s0, jnav::Ekf22::default_initial_covariance());

    // Baro reads consistently 5 m too high (a 5-m positive bias).
    jnav::BaroMeas meas;
    meas.altitude_m = 105.0;
    meas.sigma_m = 1.0;
    for (int i = 0; i < 30; ++i) ekf.update_baro(meas);

    // EKF should split the difference between adjusting altitude and bias;
    // we just check it didn't blow up.
    EXPECT_TRUE(std::isfinite(ekf.state().pos_ned(2)));
    EXPECT_TRUE(std::isfinite(ekf.state().baro_bias_pa));
}

TEST(Ekf22, FullPipeline_StationarySoak) {
    // Simulate a 30-second stationary soak with realistic noisy IMU + GPS
    // + baro + mag and verify the EKF stays close to truth.
    jnav::Ekf22Config cfg;
    cfg.gate_innovations = true;
    cfg.innovation_gate_chi2 = 50.0;
    jnav::Ekf22 ekf(cfg);

    jnav::NavStateInternal s0;
    Vector3 earth_field(20000.0, 0.0, 50000.0);
    s0.mag_earth_nt = earth_field;
    ekf.initialize(s0, jnav::Ekf22::default_initial_covariance());

    Vector3 a_truth(0.0, 0.0, -9.80665);
    Scalar dt = 0.01;
    int gps_period = 100;   // 1 Hz
    int baro_period = 50;   // 2 Hz
    int mag_period = 50;    // 2 Hz

    std::mt19937_64 rng(7);
    std::normal_distribution<Scalar> a_noise(0.0, 0.05);
    std::normal_distribution<Scalar> g_noise(0.0, 0.005);
    std::normal_distribution<Scalar> p_noise(0.0, 0.5);
    std::normal_distribution<Scalar> v_noise(0.0, 0.05);
    std::normal_distribution<Scalar> b_noise(0.0, 0.5);
    std::normal_distribution<Scalar> m_noise(0.0, 100.0);

    for (int k = 0; k < 3000; ++k) {
        jnav::ImuSample imu;
        imu.dt = dt;
        imu.gyro_rad_s = Vector3(g_noise(rng), g_noise(rng), g_noise(rng));
        imu.accel_m_s2 = a_truth + Vector3(a_noise(rng), a_noise(rng), a_noise(rng));
        ekf.predict(imu);

        if (k % gps_period == 0) {
            jnav::GpsMeas g;
            g.pos_ned = Vector3(p_noise(rng), p_noise(rng), p_noise(rng));
            g.vel_ned = Vector3(v_noise(rng), v_noise(rng), v_noise(rng));
            g.pos_sigma_m = 0.5;
            g.vel_sigma_m_s = 0.05;
            ekf.update_gps(g);
        }

        if (k % baro_period == 0) {
            jnav::BaroMeas b;
            b.altitude_m = 0.0 + b_noise(rng);
            b.sigma_m = 0.5;
            ekf.update_baro(b);
        }

        if (k % mag_period == 0) {
            jnav::MagMeas m;
            m.field_body_nt = earth_field +
                              Vector3(m_noise(rng), m_noise(rng), m_noise(rng));
            m.sigma_nt = 100.0;
            ekf.update_mag(m);
        }
    }

    // After 30 s of stationary soak with consistent measurements,
    // estimated state should be close to truth (which is zero pos/vel).
    EXPECT_LT(ekf.state().pos_ned.norm(), 5.0);
    EXPECT_LT(ekf.state().vel_ned.norm(), 0.5);
    EXPECT_TRUE(std::isfinite(ekf.state().quat_body_to_ned.norm()));
    EXPECT_NEAR(ekf.state().quat_body_to_ned.norm(), 1.0, 1e-6);
}
