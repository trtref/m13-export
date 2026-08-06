// SPDX-License-Identifier: Apache-2.0
// test_nav_alignment.cpp — Coarse leveling / gyrocompassing / mag heading.

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/math/geodesy.hpp"
#include "jihad/math/quaternion.hpp"
#include "jihad/nav/alignment.hpp"

namespace jnav = jihad::nav;
namespace jm = jihad::math;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Matrix3;
using jihad::Scalar;

constexpr Scalar DEG = M_PI / 180.0;

TEST(Alignment, CoarseLevelUprightZeroTilt) {
    // Stationary, body Z down: accel reads [0, 0, +g].
    Vector3 a(0.0, 0.0, 9.80665);
    auto al = jnav::coarse_level(a, 0.0);
    EXPECT_TRUE(al.ok);
    EXPECT_NEAR(al.roll_rad,  0.0, 1e-12);
    EXPECT_NEAR(al.pitch_rad, 0.0, 1e-12);
    EXPECT_NEAR(al.yaw_rad,   0.0, 1e-12);
    EXPECT_FALSE(al.heading_observable);
}

TEST(Alignment, CoarseLevelPitchedUp) {
    // Body pitched +30° → accel sees [-g·sin(30°), 0, +g·cos(30°)]
    Scalar pitch = 30.0 * DEG;
    Scalar g = 9.80665;
    Vector3 a(-g * std::sin(pitch), 0.0, g * std::cos(pitch));
    auto al = jnav::coarse_level(a, 0.0);
    EXPECT_TRUE(al.ok);
    EXPECT_NEAR(al.pitch_rad, pitch, 1e-9);
    EXPECT_NEAR(al.roll_rad,  0.0,   1e-9);
}

TEST(Alignment, CoarseLevelRolled) {
    // Body rolled +20° → accel sees [0, +g·sin(20°), +g·cos(20°)]
    Scalar roll = 20.0 * DEG;
    Scalar g = 9.80665;
    Vector3 a(0.0, g * std::sin(roll), g * std::cos(roll));
    auto al = jnav::coarse_level(a, 0.0);
    EXPECT_TRUE(al.ok);
    EXPECT_NEAR(al.roll_rad,  roll, 1e-9);
    EXPECT_NEAR(al.pitch_rad, 0.0,  1e-9);
}

TEST(Alignment, CoarseLevelDegenerateZeroAccel) {
    auto al = jnav::coarse_level(Vector3::Zero(), 0.0);
    EXPECT_FALSE(al.ok);
}

TEST(Alignment, MagneticHeadingNorth) {
    // Body upright, mag points purely north (no declination).
    Scalar g = 9.80665;
    Vector3 a(0.0, 0.0, g);
    Vector3 m(20000.0, 0.0, 50000.0);  // strong N component, dip-angle field

    auto al = jnav::magnetic_heading(a, m, 0.0);
    EXPECT_TRUE(al.ok);
    EXPECT_TRUE(al.heading_observable);
    EXPECT_NEAR(al.yaw_rad, 0.0, 1e-9);
}

TEST(Alignment, MagneticHeadingEast) {
    // Body upright but rotated 90° clockwise (east-pointing) → mag points
    // along body -Y (since body rotated +π/2 in yaw, world-N becomes body -Y).
    Scalar g = 9.80665;
    Vector3 a(0.0, 0.0, g);
    Vector3 m(0.0, -20000.0, 50000.0);   // N-component projected onto body -Y

    auto al = jnav::magnetic_heading(a, m, 0.0);
    EXPECT_TRUE(al.ok);
    EXPECT_NEAR(al.yaw_rad, 90.0 * DEG, 1e-9);
}

TEST(Alignment, MagneticHeadingWithDeclination) {
    // East declination of 10° — true heading = mag + 10°.
    Scalar g = 9.80665;
    Vector3 a(0.0, 0.0, g);
    Vector3 m(20000.0, 0.0, 50000.0);   // mag-north reading
    Scalar dec = 10.0 * DEG;

    auto al = jnav::magnetic_heading(a, m, dec);
    EXPECT_NEAR(al.yaw_rad, dec, 1e-9);
}

TEST(Alignment, GyrocompassFlatEarth) {
    // At equator (φ=0), Earth-rate is fully horizontal (along N).
    // Stationary, upright, yaw=0 → gyro reads ω_E along body +X.
    Scalar g = 9.80665;
    Vector3 a(0.0, 0.0, g);
    Vector3 omega(jm::wgs84::OMEGA_E, 0.0, 0.0);

    auto al = jnav::gyrocompass(a, omega, 0.0);
    EXPECT_TRUE(al.ok);
    EXPECT_TRUE(al.heading_observable);
    EXPECT_NEAR(al.yaw_rad, 0.0, 1e-9);
}

TEST(Alignment, GyrocompassMidLatitude) {
    // At 30°N, Earth-rate has both N and D components.
    // Stationary, upright, yaw=ψ → gyro reads ω_E·cos(φ)·cos(ψ) on body +X
    //                               and -ω_E·cos(φ)·sin(ψ) on body +Y.
    Scalar phi = 30.0 * DEG;
    Scalar psi = 45.0 * DEG;
    Scalar g = 9.80665;
    Vector3 a(0.0, 0.0, g);

    Scalar oh = jm::wgs84::OMEGA_E * std::cos(phi);
    Scalar od = -jm::wgs84::OMEGA_E * std::sin(phi);
    // After yaw rotation of ψ: gyro_body in level frame =
    //   [ω_h·cos(ψ), -ω_h·sin(ψ), ω_d]
    Vector3 omega(oh * std::cos(psi), -oh * std::sin(psi), od);

    auto al = jnav::gyrocompass(a, omega, phi);
    EXPECT_TRUE(al.ok);
    EXPECT_NEAR(al.yaw_rad, psi, 1e-6);
}

TEST(Alignment, GyrocompassPolarUnobservable) {
    // At ±85°, heading is barely observable; at ≥85° we mark heading_observable=false (>80°).
    Scalar g = 9.80665;
    Vector3 a(0.0, 0.0, g);
    Vector3 omega(0.0, 0.0, -jm::wgs84::OMEGA_E);

    auto al = jnav::gyrocompass(a, omega, 85.0 * DEG);
    EXPECT_FALSE(al.heading_observable);
    EXPECT_FALSE(al.ok);
}

TEST(Alignment, TransferAlignmentPropagatesMaster) {
    // Master has yaw=30°, slave has 1° pitch misalignment.
    Vector4 q_master = jm::euler_to_quaternion(0.0, 0.0, 30.0 * DEG);
    Vector3 misalign(0.0, 1.0 * DEG, 0.0);
    auto al = jnav::transfer_alignment(q_master, misalign);
    EXPECT_TRUE(al.ok);
    EXPECT_NEAR(al.pitch_rad, 1.0 * DEG, 1e-9);
    EXPECT_NEAR(al.yaw_rad, 30.0 * DEG, 1e-6);
    EXPECT_NEAR(al.attitude_uncertainty_rad, 1.0 * DEG, 1e-12);
}
