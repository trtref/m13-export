// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::LqrScheduler.
//
// Coverage:
//   * Empty schedule + non-finite Mach + duplicate Mach throw.
//   * Single-point schedule snaps every query to that point.
//   * Two-point schedule interpolates linearly + clamps outside.
//   * Out-of-order input is sorted by Mach during construction.
//   * Shape mismatch between K matrices is rejected.
//   * Bilinear correctness against hand-computed reference.
//
// @req SR-CTL-LQR-006, SR-CTL-LQR-007

#include <gtest/gtest.h>

#include "jihad/gnc/lqr_scheduler.hpp"

#include <cmath>

using jihad::gnc::LqrScheduleError;
using jihad::gnc::LqrScheduler;
using jihad::gnc::LqrSchedulePoint;
using jihad::Scalar;

namespace {

LqrSchedulePoint mk_point(Scalar mach, Scalar k_value) {
    LqrSchedulePoint p;
    p.mach = mach;
    p.K = Eigen::MatrixXd::Constant(3, 6, k_value);
    return p;
}

}  // namespace

// ---------------------------------------------------------------------------
// Constructor validation
// ---------------------------------------------------------------------------
TEST(LqrScheduler, RejectsEmptySchedule) {
    EXPECT_THROW(LqrScheduler{{}}, LqrScheduleError);
}

TEST(LqrScheduler, RejectsNonFiniteMach) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(mk_point(std::nan(""), 1.0));
    EXPECT_THROW(LqrScheduler{std::move(pts)}, LqrScheduleError);
}

TEST(LqrScheduler, RejectsDuplicateMach) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(mk_point(1.5, 1.0));
    pts.push_back(mk_point(1.5, 2.0));
    EXPECT_THROW(LqrScheduler{std::move(pts)}, LqrScheduleError);
}

TEST(LqrScheduler, RejectsShapeMismatch) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(mk_point(0.5, 1.0));                      // 3x6
    LqrSchedulePoint odd;
    odd.mach = 1.5;
    odd.K = Eigen::MatrixXd::Constant(2, 6, 2.0);          // 2x6
    pts.push_back(odd);
    EXPECT_THROW(LqrScheduler{std::move(pts)}, LqrScheduleError);
}

TEST(LqrScheduler, RejectsNonFiniteK) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(mk_point(0.5, 1.0));
    LqrSchedulePoint bad;
    bad.mach = 1.5;
    bad.K = Eigen::MatrixXd::Constant(3, 6, std::nan(""));
    pts.push_back(bad);
    EXPECT_THROW(LqrScheduler{std::move(pts)}, LqrScheduleError);
}

TEST(LqrScheduler, RejectsEmptyK) {
    std::vector<LqrSchedulePoint> pts;
    LqrSchedulePoint p;
    p.mach = 1.0;  // K left empty
    pts.push_back(p);
    EXPECT_THROW(LqrScheduler{std::move(pts)}, LqrScheduleError);
}

// ---------------------------------------------------------------------------
// Sorting + access
// ---------------------------------------------------------------------------
TEST(LqrScheduler, OutOfOrderInputIsSorted) {
    std::vector<LqrSchedulePoint> pts;
    pts.push_back(mk_point(2.0, 2.0));
    pts.push_back(mk_point(0.5, 0.5));
    pts.push_back(mk_point(1.0, 1.0));

    LqrScheduler s(std::move(pts));
    EXPECT_EQ(s.size(), 3);
    EXPECT_EQ(s.mach_min(), 0.5);
    EXPECT_EQ(s.mach_max(), 2.0);
    EXPECT_EQ(s.points()[0].mach, 0.5);
    EXPECT_EQ(s.points()[1].mach, 1.0);
    EXPECT_EQ(s.points()[2].mach, 2.0);
}

// ---------------------------------------------------------------------------
// Single-point schedule
// ---------------------------------------------------------------------------
TEST(LqrScheduler, SinglePointSnapsEveryQuery) {
    LqrScheduler s({mk_point(1.0, 5.0)});
    EXPECT_EQ(s.gain_at_mach(0.0)(0, 0), 5.0);
    EXPECT_EQ(s.gain_at_mach(1.0)(0, 0), 5.0);
    EXPECT_EQ(s.gain_at_mach(3.0)(0, 0), 5.0);
}

// ---------------------------------------------------------------------------
// Two-point linear interpolation
// ---------------------------------------------------------------------------
TEST(LqrScheduler, TwoPointInterpolatesAtMidpoint) {
    LqrScheduler s({mk_point(1.0, 10.0), mk_point(2.0, 20.0)});
    auto K = s.gain_at_mach(1.5);
    EXPECT_NEAR(K(0, 0), 15.0, 1e-12);
}

TEST(LqrScheduler, TwoPointAlphaIsCorrect) {
    LqrScheduler s({mk_point(1.0, 10.0), mk_point(2.0, 20.0)});
    auto q = s.query(1.25);
    EXPECT_EQ(q.lo_index, 0);
    EXPECT_EQ(q.hi_index, 1);
    EXPECT_NEAR(q.alpha, 0.25, 1e-12);
    EXPECT_NEAR(q.K(0, 0), 12.5, 1e-12);
    EXPECT_FALSE(q.clamped_low);
    EXPECT_FALSE(q.clamped_high);
}

TEST(LqrScheduler, ClampsBelowLowestMach) {
    LqrScheduler s({mk_point(1.0, 10.0), mk_point(2.0, 20.0)});
    auto q = s.query(0.3);
    EXPECT_EQ(q.lo_index, 0);
    EXPECT_EQ(q.hi_index, 0);
    EXPECT_TRUE(q.clamped_low);
    EXPECT_NEAR(q.K(0, 0), 10.0, 1e-12);
}

TEST(LqrScheduler, ClampsAboveHighestMach) {
    LqrScheduler s({mk_point(1.0, 10.0), mk_point(2.0, 20.0)});
    auto q = s.query(5.0);
    EXPECT_EQ(q.lo_index, 1);
    EXPECT_EQ(q.hi_index, 1);
    EXPECT_TRUE(q.clamped_high);
    EXPECT_NEAR(q.K(0, 0), 20.0, 1e-12);
}

TEST(LqrScheduler, ExactMatchOnAnchor) {
    LqrScheduler s({mk_point(1.0, 10.0), mk_point(2.0, 20.0)});
    auto K = s.gain_at_mach(1.0);
    EXPECT_NEAR(K(0, 0), 10.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Multi-point schedule
// ---------------------------------------------------------------------------
TEST(LqrScheduler, FourPointSchedulePicksRightBracket) {
    LqrScheduler s({
        mk_point(0.5,  5.0),
        mk_point(1.0, 10.0),
        mk_point(1.5, 15.0),
        mk_point(2.0, 20.0),
    });
    // 1.25 is between the second and third anchors.
    auto q = s.query(1.25);
    EXPECT_EQ(q.lo_index, 1);
    EXPECT_EQ(q.hi_index, 2);
    EXPECT_NEAR(q.alpha, 0.5, 1e-12);
    EXPECT_NEAR(q.K(0, 0), 12.5, 1e-12);
}

TEST(LqrScheduler, EveryAnchorRecoversItsK) {
    LqrScheduler s({
        mk_point(0.5,  5.0),
        mk_point(1.0, 10.0),
        mk_point(1.5, 15.0),
        mk_point(2.0, 20.0),
    });
    EXPECT_NEAR(s.gain_at_mach(0.5)(0, 0),  5.0, 1e-12);
    EXPECT_NEAR(s.gain_at_mach(1.0)(0, 0), 10.0, 1e-12);
    EXPECT_NEAR(s.gain_at_mach(1.5)(0, 0), 15.0, 1e-12);
    EXPECT_NEAR(s.gain_at_mach(2.0)(0, 0), 20.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Continuity — small ΔMach gives small ΔK.
// ---------------------------------------------------------------------------
TEST(LqrScheduler, GainIsLipschitzInMach) {
    LqrScheduler s({mk_point(0.5, 5.0), mk_point(2.0, 20.0)});
    // Slope = (20 - 5) / (2.0 - 0.5) = 10 → step of 0.01 must move K
    // by 0.10.
    auto K1 = s.gain_at_mach(1.0);
    auto K2 = s.gain_at_mach(1.01);
    EXPECT_NEAR((K2 - K1).norm(),
                std::sqrt(static_cast<double>(K1.size())) * 0.10, 1e-9);
}
