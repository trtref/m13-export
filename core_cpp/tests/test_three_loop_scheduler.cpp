/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::ThreeLoopScheduler (J-GS.1.2).
//
// Coverage mirrors test_lqr_scheduler.cpp but for the 2-D (mach ×
// altitude) bilinear case:
//
//   * Validation (empty axes, NaN/Inf, duplicate, unsorted, shape
//     mismatch, non-finite gain, non-finite moment_max).
//   * Single-point snap (1×1 grid).
//   * 2×2 bilinear: corners recover anchors, midpoint is the average.
//   * Multi-anchor lookup picks the right bracket on both axes.
//   * Clamping low/high on each axis (no extrapolation).
//   * Lipschitz continuity in Mach and altitude separately.
//   * Hand-computed reference values (the linear interp formula
//     verified against pencil-and-paper).
//   * moment_max[3] is interpolated per-component.
//   * Adversarial inputs (NaN/Inf query) fail-stop (Rule #12).
//   * noexcept factory contract (NullOutput, axis duplicate, anchor
//     shape mismatch, non-finite anchor, success).
//
// @req SR-CTL-TLSCHED-001

#include <gtest/gtest.h>

#include "jihad/gnc/lqr_error.hpp"  // LqrError reuse (Rule #23)
#include "jihad/gnc/three_loop_scheduler.hpp"

#include <cmath>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::LqrError;
using jihad::gnc::ThreeLoopAutopilotParams;
using jihad::gnc::ThreeLoopScheduler;
using jihad::gnc::ThreeLoopScheduleError;
using jihad::gnc::ThreeLoopSchedulePoint;

namespace {

// Build an anchor with all four scheduled gains + the 3-axis
// moment_max derived from a single fingerprint `base` so the
// row-major access tests can identify the source cell.
ThreeLoopSchedulePoint mk_anchor(Scalar mach, Scalar altitude_m,
                                  Scalar k_a, Scalar k_q, Scalar k_d,
                                  Scalar k_roll,
                                  Scalar mx0 = 0.5, Scalar mx1 = 5.0,
                                  Scalar mx2 = 5.0) {
    ThreeLoopSchedulePoint p;
    p.mach = mach;
    p.altitude_m = altitude_m;
    p.k_a = k_a;
    p.k_q = k_q;
    p.k_d = k_d;
    p.k_roll = k_roll;
    p.moment_max = Vector3(mx0, mx1, mx2);
    return p;
}

// Generate a 2×2 grid where each anchor's k_a = 100*i_mach + i_alt
// and k_q/k_d/k_roll/moment_max use offset constants. Easy to
// verify by inspection.
ThreeLoopScheduler make_2x2_scheduler() {
    std::vector<Scalar> mach{1.0, 2.0};
    std::vector<Scalar> alt{0.0, 10000.0};
    std::vector<ThreeLoopSchedulePoint> anchors;
    anchors.reserve(4);
    // row-major: (i_mach, i_alt) ordered (0,0), (0,1), (1,0), (1,1)
    anchors.push_back(mk_anchor(1.0,    0.0,  10.0, 20.0, 30.0, 40.0,
                                 0.5, 5.0, 5.0));
    anchors.push_back(mk_anchor(1.0, 10000.0, 11.0, 21.0, 31.0, 41.0,
                                 0.6, 5.5, 5.5));
    anchors.push_back(mk_anchor(2.0,    0.0,  20.0, 40.0, 60.0, 80.0,
                                 0.5, 6.0, 6.0));
    anchors.push_back(mk_anchor(2.0, 10000.0, 21.0, 41.0, 61.0, 81.0,
                                 0.6, 6.5, 6.5));
    return ThreeLoopScheduler(std::move(mach), std::move(alt),
                               std::move(anchors));
}

}  // namespace

// ===========================================================================
// 1. Throwing constructor — validation
// ===========================================================================

TEST(ThreeLoopScheduler, RejectsEmptyMachAxis) {
    std::vector<Scalar> mach;
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors;
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsEmptyAltitudeAxis) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt;
    std::vector<ThreeLoopSchedulePoint> anchors;
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsNonFiniteMach) {
    std::vector<Scalar> mach{1.0, std::nan("")};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1),
        mk_anchor(2.0, 0.0, 1, 1, 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsNonFiniteAltitude) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0, std::numeric_limits<Scalar>::infinity()};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0,    0.0, 1, 1, 1, 1),
        mk_anchor(1.0, 1000.0, 1, 1, 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsDuplicateMach) {
    std::vector<Scalar> mach{1.0, 1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1),
        mk_anchor(1.0, 0.0, 1, 1, 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsDuplicateAltitude) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0, 0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1),
        mk_anchor(1.0, 0.0, 1, 1, 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsUnsortedMachAxis) {
    std::vector<Scalar> mach{2.0, 1.0};  // decreasing
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(2.0, 0.0, 1, 1, 1, 1),
        mk_anchor(1.0, 0.0, 1, 1, 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsUnsortedAltitudeAxis) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{5000.0, 0.0};  // decreasing
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 5000.0, 1, 1, 1, 1),
        mk_anchor(1.0,    0.0, 1, 1, 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsAnchorCountTooFew) {
    std::vector<Scalar> mach{1.0, 2.0};
    std::vector<Scalar> alt{0.0, 1000.0};
    std::vector<ThreeLoopSchedulePoint> anchors;
    anchors.push_back(mk_anchor(1.0, 0.0, 1, 1, 1, 1));  // only 1 of 4
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsAnchorCountTooMany) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1),
        mk_anchor(2.0, 0.0, 1, 1, 1, 1)};  // 2 of 1
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsNonFiniteKa) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, std::nan(""), 1, 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsNonFiniteKq) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, std::numeric_limits<Scalar>::infinity(), 1, 1)};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

TEST(ThreeLoopScheduler, RejectsNonFiniteMomentMax) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    ThreeLoopSchedulePoint p = mk_anchor(1.0, 0.0, 1, 1, 1, 1);
    p.moment_max[1] = std::nan("");
    std::vector<ThreeLoopSchedulePoint> anchors{p};
    EXPECT_THROW(
        ThreeLoopScheduler(std::move(mach), std::move(alt), std::move(anchors)),
        ThreeLoopScheduleError);
}

// ===========================================================================
// 2. Single-point schedule — snaps every query
// ===========================================================================

TEST(ThreeLoopScheduler, SinglePointSnapsEveryQuery) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{5000.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 5000.0, 2.0, 3.0, 4.0, 5.0,
                   0.7, 6.0, 6.5)};
    ThreeLoopScheduler s(std::move(mach), std::move(alt),
                          std::move(anchors));

    // Anywhere inside or outside the (degenerate) grid → same params.
    for (Scalar test_mach : {0.0, 1.0, 3.0}) {
        for (Scalar test_alt : {-1000.0, 5000.0, 20000.0}) {
            auto p = s.params_at(test_mach, test_alt);
            EXPECT_DOUBLE_EQ(p.K_a, 2.0);
            EXPECT_DOUBLE_EQ(p.K_q, 3.0);
            EXPECT_DOUBLE_EQ(p.K_d, 4.0);
            EXPECT_DOUBLE_EQ(p.K_roll, 5.0);
            EXPECT_DOUBLE_EQ(p.moment_max[0], 0.7);
            EXPECT_DOUBLE_EQ(p.moment_max[1], 6.0);
            EXPECT_DOUBLE_EQ(p.moment_max[2], 6.5);
        }
    }
}

TEST(ThreeLoopScheduler, SinglePointReportsClampOutsideMach) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1)};
    ThreeLoopScheduler s(std::move(mach), std::move(alt),
                          std::move(anchors));

    auto q_lo = s.query(0.5, 0.0);
    EXPECT_TRUE(q_lo.clamped_mach_low);
    EXPECT_FALSE(q_lo.clamped_mach_high);

    auto q_hi = s.query(3.0, 0.0);
    EXPECT_FALSE(q_hi.clamped_mach_low);
    EXPECT_TRUE(q_hi.clamped_mach_high);

    auto q_exact = s.query(1.0, 0.0);
    EXPECT_FALSE(q_exact.clamped_mach_low);
    EXPECT_FALSE(q_exact.clamped_mach_high);
}

// ===========================================================================
// 3. 2×2 grid — corners recover anchors
// ===========================================================================

TEST(ThreeLoopScheduler, CornersRecoverAnchorsExactly) {
    auto s = make_2x2_scheduler();

    // (mach=1.0, alt=0.0) → anchor[0] (k_a=10, k_q=20, k_d=30, k_roll=40)
    auto p00 = s.params_at(1.0, 0.0);
    EXPECT_DOUBLE_EQ(p00.K_a, 10.0);
    EXPECT_DOUBLE_EQ(p00.K_q, 20.0);
    EXPECT_DOUBLE_EQ(p00.K_d, 30.0);
    EXPECT_DOUBLE_EQ(p00.K_roll, 40.0);

    // (mach=1.0, alt=10000) → anchor[1]
    auto p01 = s.params_at(1.0, 10000.0);
    EXPECT_DOUBLE_EQ(p01.K_a, 11.0);
    EXPECT_DOUBLE_EQ(p01.K_q, 21.0);
    EXPECT_DOUBLE_EQ(p01.K_d, 31.0);
    EXPECT_DOUBLE_EQ(p01.K_roll, 41.0);

    // (mach=2.0, alt=0) → anchor[2]
    auto p10 = s.params_at(2.0, 0.0);
    EXPECT_DOUBLE_EQ(p10.K_a, 20.0);
    EXPECT_DOUBLE_EQ(p10.K_q, 40.0);

    // (mach=2.0, alt=10000) → anchor[3]
    auto p11 = s.params_at(2.0, 10000.0);
    EXPECT_DOUBLE_EQ(p11.K_a, 21.0);
    EXPECT_DOUBLE_EQ(p11.K_q, 41.0);
}

TEST(ThreeLoopScheduler, GridCenterIsAverageOfFourCorners) {
    auto s = make_2x2_scheduler();
    // (mach=1.5, alt=5000) is dead-centre. Bilinear with α_m = α_h = 0.5
    // collapses to the arithmetic mean of the four corners.
    //   k_a corners: 10, 11, 20, 21 → mean 15.5
    //   k_q corners: 20, 21, 40, 41 → mean 30.5
    auto p = s.params_at(1.5, 5000.0);
    EXPECT_NEAR(p.K_a, 15.5, 1e-12);
    EXPECT_NEAR(p.K_q, 30.5, 1e-12);
    EXPECT_NEAR(p.K_d, 45.5, 1e-12);
    EXPECT_NEAR(p.K_roll, 60.5, 1e-12);
}

TEST(ThreeLoopScheduler, GridCenterMomentMaxIsAverage) {
    auto s = make_2x2_scheduler();
    auto p = s.params_at(1.5, 5000.0);
    // mx[0] corners: 0.5, 0.6, 0.5, 0.6 → mean 0.55
    // mx[1] corners: 5.0, 5.5, 6.0, 6.5 → mean 5.75
    // mx[2] corners: 5.0, 5.5, 6.0, 6.5 → mean 5.75
    EXPECT_NEAR(p.moment_max[0], 0.55, 1e-12);
    EXPECT_NEAR(p.moment_max[1], 5.75, 1e-12);
    EXPECT_NEAR(p.moment_max[2], 5.75, 1e-12);
}

// ===========================================================================
// 4. Bilinear correctness — hand-computed reference
// ===========================================================================

TEST(ThreeLoopScheduler, HandComputedBilinearAtQuarterPoint) {
    auto s = make_2x2_scheduler();
    // (mach=1.25, alt=2500) — α_m = 0.25, α_h = 0.25.
    // Weights:
    //   w00 = 0.75 * 0.75 = 0.5625
    //   w10 = 0.25 * 0.75 = 0.1875
    //   w01 = 0.75 * 0.25 = 0.1875
    //   w11 = 0.25 * 0.25 = 0.0625
    // k_a corners: a00=10, a10=20, a01=11, a11=21
    //   k_a(1.25, 2500) = 0.5625*10 + 0.1875*20 + 0.1875*11 + 0.0625*21
    //                   = 5.625 + 3.75 + 2.0625 + 1.3125 = 12.75
    auto p = s.params_at(1.25, 2500.0);
    EXPECT_NEAR(p.K_a, 12.75, 1e-12);

    auto q = s.query(1.25, 2500.0);
    EXPECT_NEAR(q.alpha_mach, 0.25, 1e-12);
    EXPECT_NEAR(q.alpha_alt, 0.25, 1e-12);
    EXPECT_EQ(q.mach_lo_index, 0);
    EXPECT_EQ(q.mach_hi_index, 1);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 1);
    EXPECT_FALSE(q.clamped_mach_low);
    EXPECT_FALSE(q.clamped_mach_high);
    EXPECT_FALSE(q.clamped_alt_low);
    EXPECT_FALSE(q.clamped_alt_high);
}

TEST(ThreeLoopScheduler, MachExactMatchAltInterpolated) {
    auto s = make_2x2_scheduler();
    // (mach=1.0 exact, alt=5000 midway) → α_m=0, α_h=0.5
    //   k_a = 0.5*10 + 0.5*11 = 10.5
    auto p = s.params_at(1.0, 5000.0);
    EXPECT_NEAR(p.K_a, 10.5, 1e-12);

    auto q = s.query(1.0, 5000.0);
    EXPECT_NEAR(q.alpha_mach, 0.0, 1e-12);
    EXPECT_NEAR(q.alpha_alt, 0.5, 1e-12);
}

TEST(ThreeLoopScheduler, AltExactMatchMachInterpolated) {
    auto s = make_2x2_scheduler();
    // (mach=1.5 midway, alt=10000 exact) → α_m=0.5, α_h=0
    //   k_a = 0.5*11 + 0.5*21 = 16.0
    auto p = s.params_at(1.5, 10000.0);
    EXPECT_NEAR(p.K_a, 16.0, 1e-12);
}

// ===========================================================================
// 5. Multi-anchor lookup — pick the right bracket on each axis
// ===========================================================================

TEST(ThreeLoopScheduler, FourMachByThreeAltPicksRightBracket) {
    std::vector<Scalar> mach{0.5, 1.0, 1.5, 2.0};
    std::vector<Scalar> alt{0.0, 5000.0, 10000.0};
    std::vector<ThreeLoopSchedulePoint> anchors;
    anchors.reserve(12);
    for (int i = 0; i < 4; ++i) {
        for (int j = 0; j < 3; ++j) {
            anchors.push_back(mk_anchor(mach[i], alt[j],
                                         /*k_a=*/100.0 * i + j,
                                         /*k_q=*/1, /*k_d=*/1, /*k_roll=*/1));
        }
    }
    ThreeLoopScheduler s(std::move(mach), std::move(alt),
                          std::move(anchors));

    // (Mach=1.25, alt=2500) sits in cell (i_m=1, i_h=0).
    auto q = s.query(1.25, 2500.0);
    EXPECT_EQ(q.mach_lo_index, 1);
    EXPECT_EQ(q.mach_hi_index, 2);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 1);
    EXPECT_NEAR(q.alpha_mach, 0.5, 1e-12);
    EXPECT_NEAR(q.alpha_alt, 0.5, 1e-12);

    // Hand check on k_a:
    //   corners @ (1,0)=100, (2,0)=200, (1,1)=101, (2,1)=201
    //   weights @ α_m=α_h=0.5 → 0.25 each
    //   k_a = 0.25*(100+200+101+201) = 0.25*602 = 150.5
    EXPECT_NEAR(q.params.K_a, 150.5, 1e-12);
}

// ===========================================================================
// 6. Clamping outside the schedule envelope
// ===========================================================================

TEST(ThreeLoopScheduler, ClampsBelowMachLow) {
    auto s = make_2x2_scheduler();
    auto q = s.query(0.3, 5000.0);  // below mach[0]=1.0
    EXPECT_TRUE(q.clamped_mach_low);
    EXPECT_EQ(q.mach_lo_index, 0);
    EXPECT_EQ(q.mach_hi_index, 0);
    // Falls back to the (mach=1.0, alt=*) row, interpolated on alt
    // only → 0.5*10 + 0.5*11 = 10.5
    EXPECT_NEAR(q.params.K_a, 10.5, 1e-12);
}

TEST(ThreeLoopScheduler, ClampsAboveMachHigh) {
    auto s = make_2x2_scheduler();
    auto q = s.query(5.0, 5000.0);  // above mach[1]=2.0
    EXPECT_TRUE(q.clamped_mach_high);
    EXPECT_EQ(q.mach_lo_index, 1);
    EXPECT_EQ(q.mach_hi_index, 1);
    // Falls back to (mach=2.0, alt=*) → 0.5*20 + 0.5*21 = 20.5
    EXPECT_NEAR(q.params.K_a, 20.5, 1e-12);
}

TEST(ThreeLoopScheduler, ClampsBelowAltLow) {
    auto s = make_2x2_scheduler();
    auto q = s.query(1.5, -1000.0);  // below alt[0]=0
    EXPECT_TRUE(q.clamped_alt_low);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 0);
    // Falls back to the (mach=*, alt=0) column, interp on mach only
    // → 0.5*10 + 0.5*20 = 15.0
    EXPECT_NEAR(q.params.K_a, 15.0, 1e-12);
}

TEST(ThreeLoopScheduler, ClampsAboveAltHigh) {
    auto s = make_2x2_scheduler();
    auto q = s.query(1.5, 50000.0);  // above alt[1]=10000
    EXPECT_TRUE(q.clamped_alt_high);
    EXPECT_EQ(q.alt_lo_index, 1);
    EXPECT_EQ(q.alt_hi_index, 1);
    // Falls back to (mach=*, alt=10000) → 0.5*11 + 0.5*21 = 16.0
    EXPECT_NEAR(q.params.K_a, 16.0, 1e-12);
}

TEST(ThreeLoopScheduler, ClampsBothAxesSimultaneously) {
    auto s = make_2x2_scheduler();
    auto q = s.query(0.1, -500.0);  // below both axes
    EXPECT_TRUE(q.clamped_mach_low);
    EXPECT_TRUE(q.clamped_alt_low);
    EXPECT_DOUBLE_EQ(q.params.K_a, 10.0);  // corner (1.0, 0.0)
}

// ===========================================================================
// 7. Continuity — Lipschitz in each axis separately
// ===========================================================================

TEST(ThreeLoopScheduler, LipschitzInMach) {
    auto s = make_2x2_scheduler();
    // k_a slope in Mach at alt=5000:
    //   (mach=1.0, alt=5000) = 0.5*10 + 0.5*11 = 10.5
    //   (mach=2.0, alt=5000) = 0.5*20 + 0.5*21 = 20.5
    // slope = (20.5 - 10.5) / (2.0 - 1.0) = 10 per Mach.
    // ΔMach = 0.01 → ΔK_a = 0.10
    auto p1 = s.params_at(1.50, 5000.0);
    auto p2 = s.params_at(1.51, 5000.0);
    EXPECT_NEAR(p2.K_a - p1.K_a, 0.10, 1e-9);
}

TEST(ThreeLoopScheduler, LipschitzInAlt) {
    auto s = make_2x2_scheduler();
    // k_a slope in alt at mach=1.5:
    //   (1.5, 0)     = 0.5*10 + 0.5*20 = 15.0
    //   (1.5, 10000) = 0.5*11 + 0.5*21 = 16.0
    // slope = (16-15) / 10000 = 1e-4 per metre.
    // Δalt = 100 → ΔK_a = 0.01
    auto p1 = s.params_at(1.5, 5000.0);
    auto p2 = s.params_at(1.5, 5100.0);
    EXPECT_NEAR(p2.K_a - p1.K_a, 0.01, 1e-9);
}

// ===========================================================================
// 8. Adversarial inputs (Rule #12) — NaN/Inf query → fail-stop.
//
// Both throw on the host (JIHAD_ASSERT routes through std::invalid_argument
// on the exceptions build). Tests guard against silent acceptance.
// ===========================================================================

TEST(ThreeLoopScheduler, NaNMachQueryFailStops) {
    auto s = make_2x2_scheduler();
    EXPECT_THROW(s.params_at(std::nan(""), 5000.0), std::invalid_argument);
}

TEST(ThreeLoopScheduler, InfMachQueryFailStops) {
    auto s = make_2x2_scheduler();
    EXPECT_THROW(
        s.params_at(std::numeric_limits<Scalar>::infinity(), 5000.0),
        std::invalid_argument);
}

TEST(ThreeLoopScheduler, NaNAltQueryFailStops) {
    auto s = make_2x2_scheduler();
    EXPECT_THROW(s.params_at(1.5, std::nan("")), std::invalid_argument);
}

TEST(ThreeLoopScheduler, InfAltQueryFailStops) {
    auto s = make_2x2_scheduler();
    EXPECT_THROW(
        s.params_at(1.5, -std::numeric_limits<Scalar>::infinity()),
        std::invalid_argument);
}

// ===========================================================================
// 9. noexcept factory contract — same shape as LqrScheduler::try_from_points
// ===========================================================================

TEST(ThreeLoopSchedulerTryFromPoints, NullOutputReturnsError) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1)};
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), nullptr),
              LqrError::NullOutput);
}

TEST(ThreeLoopSchedulerTryFromPoints, AcceptsValidGrid) {
    std::vector<Scalar> mach{1.0, 2.0};
    std::vector<Scalar> alt{0.0, 10000.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0,    0.0, 10, 20, 30, 40),
        mk_anchor(1.0, 10000.0, 11, 21, 31, 41),
        mk_anchor(2.0,    0.0, 20, 40, 60, 80),
        mk_anchor(2.0, 10000.0, 21, 41, 61, 81)};
    ThreeLoopScheduler s;
    ASSERT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::Ok);
    EXPECT_EQ(s.mach_count(), 2);
    EXPECT_EQ(s.altitude_count(), 2);
    EXPECT_EQ(s.anchors().size(), 4u);
    // Centre query should hit the average we proved earlier.
    EXPECT_NEAR(s.params_at(1.5, 5000.0).K_a, 15.5, 1e-12);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsEmptyMachAxis) {
    std::vector<Scalar> mach;
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors;
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::ScheduleEmpty);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsEmptyAltAxis) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt;
    std::vector<ThreeLoopSchedulePoint> anchors;
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::ScheduleEmpty);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsNonFiniteAxisValue) {
    std::vector<Scalar> mach{1.0, std::nan("")};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1),
        mk_anchor(2.0, 0.0, 1, 1, 1, 1)};
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::NonFiniteAnchor);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsDuplicateAxisValue) {
    std::vector<Scalar> mach{1.0, 1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, 1, 1, 1),
        mk_anchor(1.0, 0.0, 1, 1, 1, 1)};
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::DuplicateMach);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsUnsortedAxis) {
    std::vector<Scalar> mach{2.0, 1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(2.0, 0.0, 1, 1, 1, 1),
        mk_anchor(1.0, 0.0, 1, 1, 1, 1)};
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::BadKShape);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsAnchorCountMismatch) {
    std::vector<Scalar> mach{1.0, 2.0};
    std::vector<Scalar> alt{0.0, 1000.0};
    std::vector<ThreeLoopSchedulePoint> anchors;
    anchors.push_back(mk_anchor(1.0, 0.0, 1, 1, 1, 1));  // 1, expected 4
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::BadKShape);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsNonFiniteAnchorGain) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_anchor(1.0, 0.0, 1, std::numeric_limits<Scalar>::infinity(),
                   1, 1)};
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::NonFiniteAnchor);
}

TEST(ThreeLoopSchedulerTryFromPoints, RejectsNonFiniteMomentMax) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    ThreeLoopSchedulePoint p = mk_anchor(1.0, 0.0, 1, 1, 1, 1);
    p.moment_max[2] = std::nan("");
    std::vector<ThreeLoopSchedulePoint> anchors{p};
    ThreeLoopScheduler s;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::NonFiniteAnchor);
}

TEST(ThreeLoopSchedulerTryFromPoints, FailureLeavesOutputUntouched) {
    // Build a valid scheduler first.
    auto good = make_2x2_scheduler();
    ThreeLoopScheduler target;
    {
        // Populate the target with valid data so we can verify a
        // subsequent FAILED try_from_points leaves it alone.
        std::vector<Scalar> mach{1.0, 2.0};
        std::vector<Scalar> alt{0.0, 10000.0};
        std::vector<ThreeLoopSchedulePoint> anchors{
            mk_anchor(1.0,    0.0, 10, 20, 30, 40),
            mk_anchor(1.0, 10000.0, 11, 21, 31, 41),
            mk_anchor(2.0,    0.0, 20, 40, 60, 80),
            mk_anchor(2.0, 10000.0, 21, 41, 61, 81)};
        ASSERT_EQ(ThreeLoopScheduler::try_from_points(
                      std::move(mach), std::move(alt), std::move(anchors),
                      &target),
                  LqrError::Ok);
    }
    const auto original_count = target.anchors().size();

    // Now run a FAILING factory and prove target is untouched.
    std::vector<Scalar> bad_mach;  // empty
    std::vector<Scalar> bad_alt;
    std::vector<ThreeLoopSchedulePoint> bad_anchors;
    EXPECT_EQ(ThreeLoopScheduler::try_from_points(
                  std::move(bad_mach), std::move(bad_alt),
                  std::move(bad_anchors), &target),
              LqrError::ScheduleEmpty);
    EXPECT_EQ(target.anchors().size(), original_count);
    EXPECT_EQ(target.mach_count(), 2);
    EXPECT_EQ(target.altitude_count(), 2);
}

// ===========================================================================
// 10. Non-scheduled fields use ThreeLoopAutopilotParams defaults
// ===========================================================================

TEST(ThreeLoopScheduler, NonScheduledFieldsUseStructDefaults) {
    auto s = make_2x2_scheduler();
    auto p = s.params_at(1.5, 5000.0);
    // The defaults come from ThreeLoopAutopilotParams{} — we don't
    // hard-code them here (they're allowed to evolve), we just
    // verify the scheduler doesn't accidentally zero them.
    ThreeLoopAutopilotParams defaults{};
    EXPECT_DOUBLE_EQ(p.T_a, defaults.T_a);
    EXPECT_DOUBLE_EQ(p.K_i_a, defaults.K_i_a);
    EXPECT_DOUBLE_EQ(p.accel_int_clamp, defaults.accel_int_clamp);
    EXPECT_DOUBLE_EQ(p.default_dt, defaults.default_dt);
}
