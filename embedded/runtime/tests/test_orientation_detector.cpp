// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_orientation_detector.cpp
// @req SR-CAL-001

#include "jihad/runtime/orientation_detector.hpp"

#include <Eigen/Dense>  // .determinant() — explicit, not via common/types.hpp (Rule #15)
#include <gtest/gtest.h>

using jihad::runtime::OrientationDetector;
using jihad::runtime::OrientationDetectorConfig;
using jihad::runtime::Pose;
using jihad::Vector3;
using jihad::Matrix3;

namespace {
constexpr double kG = 9.80665;
}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Classifier
// ─────────────────────────────────────────────────────────────────────
TEST(OrientationDetector, ClassifiesAllSixCanonicalPoses) {
    OrientationDetector d{};
    EXPECT_EQ(d.classify(Vector3( kG,  0.0,  0.0)), Pose::TAIL_DOWN);
    EXPECT_EQ(d.classify(Vector3(-kG,  0.0,  0.0)), Pose::NOSE_DOWN);
    EXPECT_EQ(d.classify(Vector3( 0.0,  kG,  0.0)), Pose::LEFT);
    EXPECT_EQ(d.classify(Vector3( 0.0, -kG,  0.0)), Pose::RIGHT);
    EXPECT_EQ(d.classify(Vector3( 0.0,  0.0,  kG)), Pose::UPSIDE_DOWN);
    EXPECT_EQ(d.classify(Vector3( 0.0,  0.0, -kG)), Pose::RIGHTSIDE_UP);
}

TEST(OrientationDetector, RejectsObliqueOrientation) {
    OrientationDetector d{};
    // 45° tilt about Y: accel split between X and Z.
    EXPECT_EQ(d.classify(Vector3(kG / std::sqrt(2.0), 0.0, -kG / std::sqrt(2.0))),
              Pose::UNKNOWN);
}

TEST(OrientationDetector, NoiseWithinThresholdIsAccepted) {
    OrientationDetector d{};
    EXPECT_EQ(d.classify(Vector3( kG + 0.1, 0.05, -0.1)), Pose::TAIL_DOWN);
    EXPECT_EQ(d.classify(Vector3( 0.05,  kG - 0.2, 0.1)), Pose::LEFT);
}

TEST(OrientationDetector, TightThresholdRejectsLargerNoise) {
    OrientationDetectorConfig cfg;
    cfg.accept_threshold = 0.5;     // very tight
    OrientationDetector d(cfg);
    // 1 m/s² off in the wrong axis is now too much.
    EXPECT_EQ(d.classify(Vector3(kG, 1.0, 0.0)), Pose::UNKNOWN);
}

// ─────────────────────────────────────────────────────────────────────
// expected_body_to_ned() must satisfy
//   accel_meas = -R^T · [0, 0, +g]_NED
// for each canonical pose, matching the convention used by
// `core_cpp::calibration::fit_six_position()`.
// ─────────────────────────────────────────────────────────────────────
TEST(OrientationDetector, ExpectedRotationsReproduceClassifiedPose) {
    OrientationDetector d{};
    const Vector3 g_ned(0.0, 0.0, kG);

    constexpr Pose all[] = {Pose::TAIL_DOWN, Pose::NOSE_DOWN,
                            Pose::LEFT,      Pose::RIGHT,
                            Pose::UPSIDE_DOWN, Pose::RIGHTSIDE_UP};
    for (Pose p : all) {
        const Matrix3 R = d.expected_body_to_ned(p);
        // Round-trip: gravity in body = R^T · [0,0,g], specific force = -that.
        const Vector3 accel_pred = -(R.transpose() * g_ned);
        EXPECT_EQ(d.classify(accel_pred), p)
            << "pose=" << OrientationDetector::label(p)
            << " predicted accel="
            << accel_pred.transpose();
    }
}

TEST(OrientationDetector, ExpectedRotationsAreOrthonormalAndRightHanded) {
    OrientationDetector d{};
    constexpr Pose all[] = {Pose::TAIL_DOWN, Pose::NOSE_DOWN,
                            Pose::LEFT,      Pose::RIGHT,
                            Pose::UPSIDE_DOWN, Pose::RIGHTSIDE_UP};
    for (Pose p : all) {
        const Matrix3 R = d.expected_body_to_ned(p);
        const Matrix3 RtR = R.transpose() * R;
        EXPECT_TRUE(RtR.isApprox(Matrix3::Identity(), 1e-9))
            << "pose=" << OrientationDetector::label(p);
        EXPECT_NEAR(R.determinant(), 1.0, 1e-9)
            << "pose=" << OrientationDetector::label(p);
    }
}

TEST(OrientationDetector, UnknownPoseReturnsIdentity) {
    OrientationDetector d{};
    EXPECT_TRUE(d.expected_body_to_ned(Pose::UNKNOWN).isApprox(Matrix3::Identity()));
}

// ─────────────────────────────────────────────────────────────────────
// Labels are stable, snake_case, distinct.
// ─────────────────────────────────────────────────────────────────────
TEST(OrientationDetector, LabelsAreDistinctAndNonEmpty) {
    constexpr Pose all[] = {Pose::UNKNOWN,    Pose::TAIL_DOWN,
                            Pose::NOSE_DOWN,  Pose::LEFT,
                            Pose::RIGHT,      Pose::UPSIDE_DOWN,
                            Pose::RIGHTSIDE_UP};
    std::set<std::string> seen;
    for (Pose p : all) {
        const char* l = OrientationDetector::label(p);
        ASSERT_NE(l, nullptr);
        EXPECT_GT(std::string(l).size(), 0u);
        seen.insert(l);
    }
    EXPECT_EQ(seen.size(), 7u);
}
