// SPDX-License-Identifier: Apache-2.0
// test_nav_lever_arm.cpp — Lever-arm compensation correctness.

#include <gtest/gtest.h>

#include "jihad/nav/lever_arm.hpp"
#include "jihad/math/quaternion.hpp"

namespace jnav = jihad::nav;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Matrix3;

TEST(LeverArm, ZeroLeverIsNoOp) {
    Vector3 lever = Vector3::Zero();
    Vector3 pos(100.0, 200.0, -50.0);
    Vector3 vel(10.0, 0.0, -5.0);
    Vector3 omega(0.1, 0.2, 0.3);
    Matrix3 R = Matrix3::Identity();

    EXPECT_EQ(jnav::compensate_position(pos, R, lever), pos);
    EXPECT_EQ(jnav::compensate_velocity(vel, R, omega, lever), vel);
}

TEST(LeverArm, IdentityRotationPosition) {
    Vector3 lever(1.0, 0.0, 0.0);
    Vector3 pos_imu(0.0, 0.0, 0.0);
    Matrix3 R = Matrix3::Identity();

    Vector3 pos_sensor = jnav::project_position(pos_imu, R, lever);
    EXPECT_EQ(pos_sensor, Vector3(1.0, 0.0, 0.0));

    Vector3 recovered = jnav::compensate_position(pos_sensor, R, lever);
    EXPECT_EQ(recovered, pos_imu);
}

TEST(LeverArm, RoundTripPosition) {
    Vector3 lever(0.5, 0.2, -0.1);
    Vector4 q = jihad::math::euler_to_quaternion(0.1, -0.2, 0.3);
    Matrix3 R = jihad::math::quaternion_to_rotation_matrix(q);
    Vector3 pos_imu(123.4, -56.7, 89.0);

    Vector3 pos_sensor = jnav::project_position(pos_imu, R, lever);
    Vector3 recovered  = jnav::compensate_position(pos_sensor, R, lever);

    for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(recovered(i), pos_imu(i), 1e-12);
    }
}

TEST(LeverArm, VelocityRotationOnly) {
    // No rotation rate → velocity = vel_imu.
    Vector3 lever(0.5, 0.0, 0.0);
    Vector3 vel_imu(10.0, 0.0, 0.0);
    Matrix3 R = Matrix3::Identity();
    Vector3 omega = Vector3::Zero();

    Vector3 vel_sensor = jnav::project_velocity(vel_imu, R, omega, lever);
    EXPECT_EQ(vel_sensor, vel_imu);
}

TEST(LeverArm, VelocityCircularMotion) {
    // Pure rotation about Z at 1 rad/s, sensor at 1 m along +X.
    // ω × r = [0,0,1] × [1,0,0] = [0, 1, 0] (sensor moves +Y at 1 m/s).
    Vector3 lever(1.0, 0.0, 0.0);
    Vector3 vel_imu = Vector3::Zero();
    Matrix3 R = Matrix3::Identity();
    Vector3 omega(0.0, 0.0, 1.0);

    Vector3 vel_sensor = jnav::project_velocity(vel_imu, R, omega, lever);
    EXPECT_NEAR(vel_sensor(0), 0.0, 1e-12);
    EXPECT_NEAR(vel_sensor(1), 1.0, 1e-12);
    EXPECT_NEAR(vel_sensor(2), 0.0, 1e-12);

    // Inverse: recover vel_imu.
    Vector3 recovered = jnav::compensate_velocity(vel_sensor, R, omega, lever);
    EXPECT_NEAR(recovered.norm(), 0.0, 1e-12);
}

TEST(LeverArm, SpecificForceCentripetal) {
    // Pure rotation about Z at 2 rad/s, sensor at 0.5 m along +X.
    // Centripetal: ω × (ω × r) = [0,0,2] × ([0,0,2] × [0.5,0,0])
    //                          = [0,0,2] × [0, 1, 0] = [-2, 0, 0]
    // So a_sensor_body = a_imu + [-2, 0, 0] (radially inward).
    Vector3 lever(0.5, 0.0, 0.0);
    Vector3 omega(0.0, 0.0, 2.0);
    Vector3 alpha = Vector3::Zero();
    Vector3 a_imu(0.0, 0.0, 9.81);

    Vector3 a_sensor = jnav::project_specific_force(a_imu, omega, alpha, lever);
    EXPECT_NEAR(a_sensor(0), -2.0, 1e-12);
    EXPECT_NEAR(a_sensor(1),  0.0, 1e-12);
    EXPECT_NEAR(a_sensor(2),  9.81, 1e-12);

    // Inverse: recover a_imu.
    Vector3 recovered = jnav::compensate_specific_force(a_sensor, omega, alpha, lever);
    EXPECT_NEAR((recovered - a_imu).norm(), 0.0, 1e-12);
}

TEST(LeverArm, SpecificForceTangential) {
    // Angular acceleration α about Z at 1 rad/s², sensor at +X.
    // Tangential: α × r = [0,0,1] × [1,0,0] = [0, 1, 0].
    Vector3 lever(1.0, 0.0, 0.0);
    Vector3 omega = Vector3::Zero();
    Vector3 alpha(0.0, 0.0, 1.0);
    Vector3 a_imu = Vector3::Zero();

    Vector3 a_sensor = jnav::project_specific_force(a_imu, omega, alpha, lever);
    EXPECT_NEAR(a_sensor(0), 0.0, 1e-12);
    EXPECT_NEAR(a_sensor(1), 1.0, 1e-12);
    EXPECT_NEAR(a_sensor(2), 0.0, 1e-12);
}
