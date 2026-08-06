// SPDX-License-Identifier: Apache-2.0
//
// Tests for R7.3.3b noexcept factories:
//   * LqrController::try_from_params
//   * LqrScheduler::try_from_points
//
// Each factory must:
//   1. Validate input and return a precise LqrError on failure.
//   2. Leave `*out` untouched on every failure path.
//   3. Populate `*out` correctly on success (matching the legacy
//      throwing constructor's behaviour).
//   4. Be marked noexcept at compile time (locked by static_assert).
//
// @req SR-CTL-LQR-LOADER-002 — R7.3.3b

#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/lqr_error.hpp"
#include "jihad/gnc/lqr_scheduler.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <utility>
#include <vector>

using jihad::gnc::LqrController;
using jihad::gnc::LqrControllerParams;
using jihad::gnc::LqrError;
using jihad::gnc::lqr_error_name;
using jihad::gnc::LqrSchedulePoint;
using jihad::gnc::LqrScheduler;

// ---------------------------------------------------------------------------
// LqrController::try_from_params
// ---------------------------------------------------------------------------

TEST(LqrTryFromParams, AcceptsMakeDefault) {
    auto params = LqrControllerParams::make_default(0.01);
    LqrController ctrl;
    auto err = LqrController::try_from_params(params, &ctrl);
    EXPECT_EQ(err, LqrError::Ok) << lqr_error_name(err);
    EXPECT_EQ(ctrl.gain().rows(), 3);
    EXPECT_EQ(ctrl.gain().cols(), 6);
    EXPECT_GT(ctrl.dare_iterations(), 0);  // DARE actually ran
}

TEST(LqrTryFromParams, ProducesSameKAsLegacyConstructor) {
    auto params = LqrControllerParams::make_default(0.01);

    // Legacy throwing path.
    LqrController via_throw(params);

    // Noexcept factory path.
    LqrController via_factory;
    ASSERT_EQ(LqrController::try_from_params(params, &via_factory),
              LqrError::Ok);

    EXPECT_EQ(via_factory.gain().rows(), via_throw.gain().rows());
    EXPECT_EQ(via_factory.gain().cols(), via_throw.gain().cols());
    for (Eigen::Index r = 0; r < via_factory.gain().rows(); ++r) {
        for (Eigen::Index c = 0; c < via_factory.gain().cols(); ++c) {
            EXPECT_DOUBLE_EQ(via_factory.gain()(r, c), via_throw.gain()(r, c));
        }
    }
}

TEST(LqrTryFromParams, RejectsNullOutput) {
    auto params = LqrControllerParams::make_default(0.01);
    EXPECT_EQ(LqrController::try_from_params(params, nullptr),
              LqrError::NullOutput);
}

TEST(LqrTryFromParams, RejectsBadAShape) {
    auto params = LqrControllerParams::make_default(0.01);
    params.A = Eigen::MatrixXd::Identity(5, 5);  // wrong (5×5 vs 6×6)
    LqrController ctrl;
    EXPECT_EQ(LqrController::try_from_params(params, &ctrl),
              LqrError::BadParamShape);
}

TEST(LqrTryFromParams, RejectsBadBShape) {
    auto params = LqrControllerParams::make_default(0.01);
    params.B = Eigen::MatrixXd::Zero(6, 2);  // wrong (6×2 vs 6×3)
    LqrController ctrl;
    EXPECT_EQ(LqrController::try_from_params(params, &ctrl),
              LqrError::BadParamShape);
}

TEST(LqrTryFromParams, RejectsBadQShape) {
    auto params = LqrControllerParams::make_default(0.01);
    params.Q = Eigen::MatrixXd::Identity(7, 7);
    LqrController ctrl;
    EXPECT_EQ(LqrController::try_from_params(params, &ctrl),
              LqrError::BadParamShape);
}

TEST(LqrTryFromParams, RejectsBadRShape) {
    auto params = LqrControllerParams::make_default(0.01);
    params.R = 0.1 * Eigen::MatrixXd::Identity(4, 4);
    LqrController ctrl;
    EXPECT_EQ(LqrController::try_from_params(params, &ctrl),
              LqrError::BadParamShape);
}

TEST(LqrTryFromParams, MapsNonStabilisablePairToError) {
    // Build an (A, B) pair where B is identically zero — the
    // (A, B) pair is not stabilisable, DARE throws DareInputError
    // ("R must be positive definite" might fire first depending on
    // implementation; we accept either NonStabilisable or
    // SolverDidNotConverge).
    auto params = LqrControllerParams::make_default(0.01);
    params.B = Eigen::MatrixXd::Zero(6, 3);
    LqrController ctrl;
    auto err = LqrController::try_from_params(params, &ctrl);
    EXPECT_TRUE(err == LqrError::NonStabilisable ||
                err == LqrError::SolverDidNotConverge)
        << "unexpected: " << lqr_error_name(err);
}

// ---------------------------------------------------------------------------
// LqrScheduler::try_from_points
// ---------------------------------------------------------------------------

namespace {

LqrSchedulePoint make_point(double mach, double scalar) {
    LqrSchedulePoint p;
    p.mach = mach;
    p.K = scalar * Eigen::MatrixXd::Ones(3, 6);
    return p;
}

}  // namespace

TEST(LqrSchedulerTryFromPoints, AcceptsSingleAnchor) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(1.0, 5.0));
    LqrScheduler s;
    auto err = LqrScheduler::try_from_points(std::move(pts), &s);
    EXPECT_EQ(err, LqrError::Ok) << lqr_error_name(err);
    EXPECT_EQ(s.size(), 1);
}

TEST(LqrSchedulerTryFromPoints, AcceptsMultipleSortedAnchors) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(0.5, 5.0));
    pts.push_back(make_point(1.0, 10.0));
    pts.push_back(make_point(2.0, 20.0));
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s), LqrError::Ok);
    EXPECT_EQ(s.size(), 3);
    EXPECT_DOUBLE_EQ(s.mach_min(), 0.5);
    EXPECT_DOUBLE_EQ(s.mach_max(), 2.0);
}

TEST(LqrSchedulerTryFromPoints, SortsUnsortedInput) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(2.0, 20.0));
    pts.push_back(make_point(0.5, 5.0));
    pts.push_back(make_point(1.0, 10.0));
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s), LqrError::Ok);
    // After sort: 0.5, 1.0, 2.0
    EXPECT_DOUBLE_EQ(s.points()[0].mach, 0.5);
    EXPECT_DOUBLE_EQ(s.points()[1].mach, 1.0);
    EXPECT_DOUBLE_EQ(s.points()[2].mach, 2.0);
}

TEST(LqrSchedulerTryFromPoints, RejectsNullOutput) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(1.0, 5.0));
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), nullptr),
              LqrError::NullOutput);
}

TEST(LqrSchedulerTryFromPoints, RejectsEmptyPoints) {
    std::vector<LqrSchedulePoint> pts;
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s),
              LqrError::ScheduleEmpty);
}

TEST(LqrSchedulerTryFromPoints, RejectsNonFiniteMach) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(std::nan(""), 5.0));
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s),
              LqrError::NonFiniteAnchor);
}

TEST(LqrSchedulerTryFromPoints, RejectsNonFiniteKEntry) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(1.0, 5.0));
    pts[0].K(1, 3) = std::numeric_limits<double>::infinity();
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s),
              LqrError::NonFiniteAnchor);
}

TEST(LqrSchedulerTryFromPoints, RejectsEmptyKMatrix) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(1.0, 0.0));
    pts[0].K = Eigen::MatrixXd();  // 0×0 — empty
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s),
              LqrError::BadKShape);
}

TEST(LqrSchedulerTryFromPoints, RejectsMismatchedKShape) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(0.5, 5.0));        // K is 3×6
    pts.push_back(make_point(1.0, 10.0));       // K is 3×6
    pts.push_back(LqrSchedulePoint{});          // append point with wrong K
    pts.back().mach = 2.0;
    pts.back().K = Eigen::MatrixXd::Ones(2, 4); // wrong (2×4 vs 3×6)
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s),
              LqrError::BadKShape);
}

TEST(LqrSchedulerTryFromPoints, RejectsDuplicateMach) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(make_point(1.0, 5.0));
    pts.push_back(make_point(1.0, 10.0));  // duplicate mach
    LqrScheduler s;
    EXPECT_EQ(LqrScheduler::try_from_points(std::move(pts), &s),
              LqrError::DuplicateMach);
}

TEST(LqrSchedulerTryFromPoints, ProducesSameStateAsLegacyConstructor) {
    std::vector<LqrSchedulePoint> pts_a;
    pts_a.push_back(make_point(0.5, 5.0));
    pts_a.push_back(make_point(1.0, 10.0));
    pts_a.push_back(make_point(2.0, 20.0));
    std::vector<LqrSchedulePoint> pts_b = pts_a;  // copy

    // Legacy throwing constructor.
    LqrScheduler via_throw(std::move(pts_a));

    // Noexcept factory.
    LqrScheduler via_factory;
    ASSERT_EQ(LqrScheduler::try_from_points(std::move(pts_b), &via_factory),
              LqrError::Ok);

    // Equal-length + equal-content schedules → equal queries at any Mach.
    ASSERT_EQ(via_throw.size(), via_factory.size());
    for (double m : {0.0, 0.5, 0.7, 1.0, 1.5, 2.0, 3.0}) {
        const auto K_throw = via_throw.gain_at_mach(m);
        const auto K_factory = via_factory.gain_at_mach(m);
        ASSERT_EQ(K_throw.rows(), K_factory.rows());
        ASSERT_EQ(K_throw.cols(), K_factory.cols());
        for (Eigen::Index r = 0; r < K_throw.rows(); ++r) {
            for (Eigen::Index c = 0; c < K_throw.cols(); ++c) {
                EXPECT_DOUBLE_EQ(K_throw(r, c), K_factory(r, c))
                    << "drift at mach=" << m
                    << " K[" << r << "][" << c << "]";
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Compile-time noexcept guarantees
// ---------------------------------------------------------------------------
static_assert(noexcept(LqrController::try_from_params(
    std::declval<LqrControllerParams>(),
    std::declval<LqrController*>())),
    "LqrController::try_from_params must remain noexcept");

static_assert(noexcept(LqrScheduler::try_from_points(
    std::declval<std::vector<LqrSchedulePoint>>(),
    std::declval<LqrScheduler*>())),
    "LqrScheduler::try_from_points must remain noexcept");
