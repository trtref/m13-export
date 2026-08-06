// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/sim/firing_inertial_translation.hpp"

namespace {

using jihad::Matrix3;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::sim::FiringInertialAngularState;
using jihad::sim::FiringInertialTranslationFrame;
using jihad::sim::FiringInertialTranslationState;

constexpr Scalar kPi =
    Scalar{3.141592653589793238462643383279502884};
constexpr Scalar kLatitudeRad = Scalar{15.333333} * kPi / Scalar{180};
constexpr Scalar kAltitudeM = Scalar{2200};
constexpr Scalar kAzimuthDeg = Scalar{67.2901657697644};
constexpr Scalar kAzimuthRad = kAzimuthDeg * kPi / Scalar{180};

Vector3 geographic_ned_to_launch_ned(const Vector3& geographic_ned) {
    const Scalar cosine = std::cos(kAzimuthRad);
    const Scalar sine = std::sin(kAzimuthRad);
    return Vector3(
        cosine * geographic_ned(0) + sine * geographic_ned(1),
        -sine * geographic_ned(0) + cosine * geographic_ned(1),
        geographic_ned(2));
}

TEST(FiringInertialTranslationFrame, ReconstructsFrozenLaunchConstants) {
    const FiringInertialTranslationFrame frame(
        kLatitudeRad, kAltitudeM, kAzimuthRad);

    const Vector3 expected_radius(
        -4209.866479811735, 6378846.9970105775, 10059.159733557473);
    const Vector3 expected_omega(
        2.715014477949454e-05, 1.9282843658535078e-05,
        -6.487323159435701e-05);
    EXPECT_TRUE(
        frame.launch_radius_firing_m().isApprox(expected_radius, 1.0e-9));
    EXPECT_TRUE(
        frame.earth_omega_firing_rad_s().isApprox(expected_omega, 1.0e-16));
}

TEST(FiringInertialTranslationFrame, TickZeroSeedMatchesFrozenGolden) {
    const FiringInertialTranslationFrame frame(
        kLatitudeRad, kAltitudeM, kAzimuthRad);
    const auto inertial =
        frame.from_ned(Vector3::Zero(), Vector3::Zero(), Scalar{0});

    const Vector3 expected_velocity(
        414.01038774651437, 5.551115123125783e-17,
        173.2677976922347);
    EXPECT_TRUE(inertial.position_relative_inertial_m.isZero(0.0));
    EXPECT_TRUE(
        inertial.velocity_inertial_m_s.isApprox(expected_velocity, 1.0e-12));
}

TEST(FiringInertialTranslationFrame, ProjectsFrozenPointFourSevenSample) {
    const FiringInertialTranslationFrame frame(
        kLatitudeRad, kAltitudeM, kAzimuthRad);
    FiringInertialTranslationState inertial;
    inertial.position_relative_inertial_m =
        Vector3(196.30788266373403, 4.0179309446134575,
                81.42948173653981);
    inertial.velocity_inertial_m_s =
        Vector3(422.2338334810632, 19.176344328648728,
                173.2373564315271);

    Vector3 geographic_position_ned;
    Vector3 geographic_velocity_ned;
    frame.to_ned(inertial, Scalar{0.47}, geographic_position_ned,
                 geographic_velocity_ned);
    const Vector3 launch_position_ned =
        geographic_ned_to_launch_ned(geographic_position_ned);
    const Vector3 launch_velocity_ned =
        geographic_ned_to_launch_ned(geographic_velocity_ned);

    const Vector3 expected_position(
        1.7225088714621961, -0.005537112007004907,
        -4.021469467319548);
    const Vector3 expected_velocity(
        8.221029975464717, -0.026935357943472127,
        -19.191540606544105);
    EXPECT_TRUE(launch_position_ned.isApprox(expected_position, 2.0e-9));
    EXPECT_TRUE(launch_velocity_ned.isApprox(expected_velocity, 2.0e-12));
}

TEST(FiringInertialTranslationFrame, NonzeroTimeRoundTripCloses) {
    const FiringInertialTranslationFrame frame(
        kLatitudeRad, kAltitudeM, kAzimuthRad);
    const Vector3 position_ned(120.0, -8.0, -42.0);
    const Vector3 velocity_ned(310.0, 1.5, -18.0);
    const Scalar time_s = Scalar{23.61};

    const auto inertial = frame.from_ned(position_ned, velocity_ned, time_s);
    Vector3 reconstructed_position_ned;
    Vector3 reconstructed_velocity_ned;
    frame.to_ned(inertial, time_s, reconstructed_position_ned,
                 reconstructed_velocity_ned);

    EXPECT_TRUE(
        reconstructed_position_ned.isApprox(position_ned, 2.0e-9));
    EXPECT_TRUE(
        reconstructed_velocity_ned.isApprox(velocity_ned, 2.0e-12));
}

TEST(FiringInertialTranslationFrame, TickZeroAngularSeedMatchesRecoveredAxes) {
    const FiringInertialTranslationFrame frame(
        kLatitudeRad, kAltitudeM, kAzimuthRad);
    const Scalar aiming_deg = Scalar{0.202296};
    const Scalar heading_deg = kAzimuthDeg - aiming_deg;
    const Vector4 body_to_ned =
        jihad::math::degrees_to_quaternion(
            Scalar{0}, Scalar{70}, heading_deg);

    const auto inertial = frame.angular_from_ned(
        body_to_ned, Vector3::Zero(), Scalar{0});
    const Vector4 expected_quaternion(
        0.8191507678391733, 0.0010125716019991743,
        0.0014461021150787908, 0.5735755425712610);
    const Vector3 expected_rate(
        2.7484123956187406e-05, -1.9132746826634988e-05,
        -6.477696757205387e-05);
    EXPECT_TRUE(
        inertial.attitude_body_old_to_inertial_quat.isApprox(
            expected_quaternion, 3.0e-16));
    for (Eigen::Index axis = 0; axis < expected_rate.size(); ++axis) {
        EXPECT_NEAR(
            inertial.angular_velocity_inertial_old_body_rad_s(axis),
            expected_rate(axis), 3.0e-15);
    }
}

TEST(FiringInertialTranslationFrame, NonzeroTimeAngularRoundTripCloses) {
    const FiringInertialTranslationFrame frame(
        kLatitudeRad, kAltitudeM, kAzimuthRad);
    const Vector4 body_to_ned =
        jihad::math::degrees_to_quaternion(
            Scalar{4.5}, Scalar{37.0}, Scalar{63.0});
    const Vector3 relative_rate(0.12, -0.04, 0.07);
    const Scalar time_s = Scalar{23.61};

    const FiringInertialAngularState inertial =
        frame.angular_from_ned(body_to_ned, relative_rate, time_s);
    Vector4 reconstructed_attitude;
    Vector3 reconstructed_rate;
    frame.angular_to_ned(
        inertial, time_s, reconstructed_attitude, reconstructed_rate,
        &body_to_ned);

    const Matrix3 expected_rotation =
        jihad::math::quaternion_to_rotation_matrix(body_to_ned);
    const Matrix3 reconstructed_rotation =
        jihad::math::quaternion_to_rotation_matrix(
            reconstructed_attitude);
    EXPECT_TRUE(
        reconstructed_rotation.isApprox(expected_rotation, 2.0e-15));
    EXPECT_TRUE(reconstructed_rate.isApprox(relative_rate, 2.0e-15));
}

}  // namespace
