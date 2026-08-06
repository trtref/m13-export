/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::HinfScheduler.
//
// Coverage (≥ 20 tests):
//   * Validation — every rejection branch (empty axes / anchors,
//     wrong A_K/B_K/C_K/D_K shapes, dimension drift across anchors,
//     non-finite entries, non-positive moment_max, unsorted /
//     duplicate axes).
//   * Single-point snap — 1×1 grid snaps every query to its only
//     anchor (returns matrices verbatim).
//   * Bilinear at corners — exact-corner queries on a 2×2 grid
//     recover the corresponding anchor matrices.
//   * Bilinear at centre — centre of a 2×2 grid returns the average
//     of the four corners element-wise (each of A_K/B_K/C_K/D_K +
//     moment_max).
//   * Clamping — queries outside the grid on each axis return the
//     nearest edge anchor and raise the appropriate clamp flag.
//   * Lipschitz — small δMach / δalt step produces a proportional
//     small δK (closed-form: ΔK = δ·(K_hi − K_lo)/Δaxis).
//   * controller_order accessor returns n_K from anchors[0].
//   * Adversarial — NaN / Inf in query mach OR altitude → throws.
//
// The fixtures use ALL-CONSTANT matrices on purpose so that bilinear
// blending is trivial to verify by hand (a convex combination of
// constants is the weighted-average constant).
//
// @req SR-CTL-HSCHED-001

#include <gtest/gtest.h>

#include "jihad/gnc/hinf_scheduler.hpp"

#include <cmath>
#include <limits>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::HinfScheduleError;
using jihad::gnc::HinfScheduler;
using jihad::gnc::HinfSchedulePoint;
using jihad::gnc::LqrError;

namespace {

// ---------------------------------------------------------------------------
// Test helpers — keep all anchors constant-valued so a bilinear blend
// is verifiable in one line.
// ---------------------------------------------------------------------------

constexpr int kDefaultOrder = 2;  // n_K = 2 is the smallest order that
                                    // exercises the A_K square check
                                    // while keeping the test matrices
                                    // readable in expectations.

HinfSchedulePoint mk_anchor(Scalar mach, Scalar alt, Scalar value,
                              int n_K = kDefaultOrder) {
    HinfSchedulePoint p;
    p.mach = mach;
    p.altitude_m = alt;
    p.A_K = Eigen::MatrixXd::Constant(n_K, n_K, value);
    p.B_K = Eigen::MatrixXd::Constant(n_K, 6, value);
    p.C_K = Eigen::MatrixXd::Constant(3, n_K, value);
    p.D_K = Eigen::MatrixXd::Constant(3, 6, value);
    p.moment_max = Vector3(0.5, 5.0, 5.0);
    return p;
}

// Build a 2×2 grid: corners (0,0), (1,0), (0,1), (1,1) with the
// supplied constant values. Returns axes-by-value so tests can move
// them into the scheduler ctor.
struct Grid2x2 {
    std::vector<Scalar> mach_axis;
    std::vector<Scalar> alt_axis;
    std::vector<HinfSchedulePoint> anchors;
};

Grid2x2 mk_2x2_grid(Scalar v00, Scalar v10, Scalar v01, Scalar v11,
                      Scalar mach_lo = 0.5, Scalar mach_hi = 2.0,
                      Scalar alt_lo  = 0.0, Scalar alt_hi  = 10000.0) {
    Grid2x2 g;
    g.mach_axis = {mach_lo, mach_hi};
    g.alt_axis  = {alt_lo,  alt_hi};
    // Row-major (mach outer, alt inner) — matches the loader contract.
    g.anchors.push_back(mk_anchor(mach_lo, alt_lo, v00));
    g.anchors.push_back(mk_anchor(mach_lo, alt_hi, v01));
    g.anchors.push_back(mk_anchor(mach_hi, alt_lo, v10));
    g.anchors.push_back(mk_anchor(mach_hi, alt_hi, v11));
    return g;
}

}  // namespace

// ===========================================================================
// 1. Validation — every rejection branch.
// ===========================================================================

TEST(HinfScheduler, RejectsEmptyMachAxis) {
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        /*mach_axis=*/{}, /*altitude_axis=*/{0.0}, /*anchors=*/{}, &s);
    EXPECT_EQ(err, LqrError::ScheduleEmpty);
}

TEST(HinfScheduler, RejectsEmptyAltitudeAxis) {
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        /*mach_axis=*/{1.0}, /*altitude_axis=*/{}, /*anchors=*/{}, &s);
    EXPECT_EQ(err, LqrError::ScheduleEmpty);
}

TEST(HinfScheduler, RejectsEmptyAnchors) {
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, /*anchors=*/{}, &s);
    EXPECT_EQ(err, LqrError::ScheduleEmpty);
}

TEST(HinfScheduler, RejectsAnchorCountMismatch) {
    // mach × alt = 2 × 2 = 4 expected; supply 3 anchors.
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    g.anchors.pop_back();
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis), std::move(g.anchors), &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsNullOutput) {
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis), std::move(g.anchors),
        /*out=*/nullptr);
    EXPECT_EQ(err, LqrError::NullOutput);
}

TEST(HinfScheduler, RejectsNonSquareAK) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.A_K = Eigen::MatrixXd::Constant(2, 3, 1.0);  // 2×3, not square
    p.B_K = Eigen::MatrixXd::Constant(3, 6, 1.0);
    p.C_K = Eigen::MatrixXd::Constant(3, 3, 1.0);
    p.D_K = Eigen::MatrixXd::Constant(3, 6, 1.0);
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsBKWrongCols) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.B_K = Eigen::MatrixXd::Constant(kDefaultOrder, 5, 1.0);  // 5 ≠ 6
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsCKWrongRows) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.C_K = Eigen::MatrixXd::Constant(2, kDefaultOrder, 1.0);  // 2 ≠ 3
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsDKWrongShape) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.D_K = Eigen::MatrixXd::Constant(4, 6, 1.0);  // 4 ≠ 3
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsBKRowsNotEqualAKRows) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    // A_K is n_K × n_K = 2×2, but B_K rows = 3 ≠ A_K rows.
    p.B_K = Eigen::MatrixXd::Constant(3, 6, 1.0);
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsCKColsNotEqualAKCols) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.C_K = Eigen::MatrixXd::Constant(3, 4, 1.0);  // 4 ≠ A_K cols (2)
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsMixedControllerOrderAcrossAnchors) {
    // First anchor uses n_K = 2, second anchor uses n_K = 4 — same
    // grid axis but different controller order. Must be rejected.
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    g.anchors[1] = mk_anchor(g.mach_axis.front(), g.alt_axis.back(),
                               4.0, /*n_K=*/4);
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis),
        std::move(g.anchors), &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsNonFiniteAK) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.A_K(0, 0) = std::numeric_limits<Scalar>::quiet_NaN();
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

TEST(HinfScheduler, RejectsNonFiniteBK) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.B_K(1, 2) = std::numeric_limits<Scalar>::infinity();
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

TEST(HinfScheduler, RejectsNonFiniteCK) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.C_K(2, 1) = -std::numeric_limits<Scalar>::infinity();
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

TEST(HinfScheduler, RejectsNonFiniteDK) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.D_K(0, 5) = std::numeric_limits<Scalar>::quiet_NaN();
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

TEST(HinfScheduler, RejectsNonFiniteMomentMax) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.moment_max(1) = std::numeric_limits<Scalar>::quiet_NaN();
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

TEST(HinfScheduler, RejectsNonPositiveMomentMax) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.moment_max(0) = 0.0;  // zero would silently disable the saturator
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsNegativeMomentMax) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.moment_max(2) = -1.0;
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        {1.0}, {0.0}, {std::move(p)}, &s);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(HinfScheduler, RejectsDuplicateMachAxis) {
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    g.mach_axis[1] = g.mach_axis[0];  // duplicate
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis),
        std::move(g.anchors), &s);
    EXPECT_EQ(err, LqrError::DuplicateMach);
}

TEST(HinfScheduler, RejectsUnsortedMachAxis) {
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    std::swap(g.mach_axis[0], g.mach_axis[1]);  // descending
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis),
        std::move(g.anchors), &s);
    EXPECT_EQ(err, LqrError::DuplicateMach);
}

TEST(HinfScheduler, RejectsDuplicateAltitudeAxis) {
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    g.alt_axis[1] = g.alt_axis[0];
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis),
        std::move(g.anchors), &s);
    EXPECT_EQ(err, LqrError::DuplicateMach);
}

TEST(HinfScheduler, RejectsUnsortedAltitudeAxis) {
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    std::swap(g.alt_axis[0], g.alt_axis[1]);
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis),
        std::move(g.anchors), &s);
    EXPECT_EQ(err, LqrError::DuplicateMach);
}

TEST(HinfScheduler, RejectsNonFiniteMachAxis) {
    Grid2x2 g = mk_2x2_grid(1, 2, 3, 4);
    g.mach_axis[0] = std::numeric_limits<Scalar>::quiet_NaN();
    HinfScheduler s;
    const LqrError err = HinfScheduler::try_from_points(
        std::move(g.mach_axis), std::move(g.alt_axis),
        std::move(g.anchors), &s);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

// Throwing constructor — sanity-check that a bad input does throw the
// HinfScheduleError type (matches LqrScheduler symmetry).
TEST(HinfScheduler, ThrowingCtorRejectsEmpty) {
    EXPECT_THROW(HinfScheduler s({}, {}, {}), HinfScheduleError);
}

TEST(HinfScheduler, ThrowingCtorRejectsBadShape) {
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0);
    p.A_K = Eigen::MatrixXd::Constant(2, 3, 1.0);
    EXPECT_THROW(HinfScheduler s({1.0}, {0.0}, {std::move(p)}),
                 HinfScheduleError);
}

// ===========================================================================
// 2. Single-point snap — 1×1 grid.
// ===========================================================================

TEST(HinfScheduler, SinglePointSnapsEveryQuery) {
    HinfSchedulePoint p = mk_anchor(1.0, 5000.0, 7.0);
    HinfScheduler s({1.0}, {5000.0}, {p});
    EXPECT_EQ(s.mach_count(), 1);
    EXPECT_EQ(s.altitude_count(), 1);

    // Inside, below, above — every query returns the only anchor.
    for (auto m : {0.0, 1.0, 3.0}) {
        for (auto h : {-1000.0, 5000.0, 50000.0}) {
            auto P = s.params_at(m, h);
            EXPECT_TRUE(P.A_K.isApprox(p.A_K))
                << "mach=" << m << " alt=" << h;
            EXPECT_TRUE(P.B_K.isApprox(p.B_K));
            EXPECT_TRUE(P.C_K.isApprox(p.C_K));
            EXPECT_TRUE(P.D_K.isApprox(p.D_K));
            EXPECT_TRUE(P.moment_max.isApprox(p.moment_max));
        }
    }
}

// ===========================================================================
// 3. Bilinear at corners recovers anchors (all four matrices).
// ===========================================================================

TEST(HinfScheduler, CornerExactlyRecoversAnchorAllMatrices) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    // Lower-left corner — should recover anchor index 0 exactly.
    auto P00 = s.params_at(g.mach_axis[0], g.alt_axis[0]);
    EXPECT_TRUE(P00.A_K.isApprox(g.anchors[0].A_K));
    EXPECT_TRUE(P00.B_K.isApprox(g.anchors[0].B_K));
    EXPECT_TRUE(P00.C_K.isApprox(g.anchors[0].C_K));
    EXPECT_TRUE(P00.D_K.isApprox(g.anchors[0].D_K));

    // Lower-right corner (mach_hi, alt_lo) = row-major index 2.
    auto P10 = s.params_at(g.mach_axis[1], g.alt_axis[0]);
    EXPECT_TRUE(P10.A_K.isApprox(g.anchors[2].A_K));
    EXPECT_TRUE(P10.B_K.isApprox(g.anchors[2].B_K));
    EXPECT_TRUE(P10.C_K.isApprox(g.anchors[2].C_K));
    EXPECT_TRUE(P10.D_K.isApprox(g.anchors[2].D_K));

    // Upper-left corner (mach_lo, alt_hi) = row-major index 1.
    auto P01 = s.params_at(g.mach_axis[0], g.alt_axis[1]);
    EXPECT_TRUE(P01.A_K.isApprox(g.anchors[1].A_K));
    EXPECT_TRUE(P01.B_K.isApprox(g.anchors[1].B_K));
    EXPECT_TRUE(P01.C_K.isApprox(g.anchors[1].C_K));
    EXPECT_TRUE(P01.D_K.isApprox(g.anchors[1].D_K));

    // Upper-right corner (mach_hi, alt_hi) = row-major index 3.
    auto P11 = s.params_at(g.mach_axis[1], g.alt_axis[1]);
    EXPECT_TRUE(P11.A_K.isApprox(g.anchors[3].A_K));
    EXPECT_TRUE(P11.B_K.isApprox(g.anchors[3].B_K));
    EXPECT_TRUE(P11.C_K.isApprox(g.anchors[3].C_K));
    EXPECT_TRUE(P11.D_K.isApprox(g.anchors[3].D_K));
}

TEST(HinfScheduler, BracketIndicesAtCornersAreSelfSame) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    auto q = s.query(g.mach_axis[0], g.alt_axis[0]);
    EXPECT_EQ(q.mach_lo_index, 0);
    EXPECT_EQ(q.mach_hi_index, 0);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 0);
    EXPECT_EQ(q.alpha_mach, 0);
    EXPECT_EQ(q.alpha_alt, 0);
    EXPECT_FALSE(q.clamped_mach_low);
    EXPECT_FALSE(q.clamped_mach_high);
    EXPECT_FALSE(q.clamped_alt_low);
    EXPECT_FALSE(q.clamped_alt_high);
}

// ===========================================================================
// 4. Bilinear at centre = average of 4 corners (each matrix).
// ===========================================================================

TEST(HinfScheduler, CentreOfTwoByTwoIsAverageOfCornersEachMatrix) {
    // Constant-valued anchors → bilinear blend at the centre =
    // arithmetic mean. Use distinct corner values so the blend is
    // non-trivial.
    const Scalar v00 = 1.0;
    const Scalar v10 = 5.0;
    const Scalar v01 = 9.0;
    const Scalar v11 = 13.0;
    const Scalar expected = 0.25 * (v00 + v10 + v01 + v11);  // 7.0
    Grid2x2 g = mk_2x2_grid(v00, v10, v01, v11);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    const Scalar mach_mid = 0.5 * (g.mach_axis[0] + g.mach_axis[1]);
    const Scalar alt_mid  = 0.5 * (g.alt_axis[0]  + g.alt_axis[1]);

    auto q = s.query(mach_mid, alt_mid);
    EXPECT_NEAR(q.alpha_mach, 0.5, 1e-12);
    EXPECT_NEAR(q.alpha_alt,  0.5, 1e-12);

    // Each matrix is constant-valued at the corresponding `expected`;
    // verify every element of A_K, B_K, C_K, D_K matches.
    for (Eigen::Index r = 0; r < q.params.A_K.rows(); ++r) {
        for (Eigen::Index c = 0; c < q.params.A_K.cols(); ++c) {
            EXPECT_NEAR(q.params.A_K(r, c), expected, 1e-12)
                << "A_K(" << r << "," << c << ")";
        }
    }
    for (Eigen::Index r = 0; r < q.params.B_K.rows(); ++r) {
        for (Eigen::Index c = 0; c < q.params.B_K.cols(); ++c) {
            EXPECT_NEAR(q.params.B_K(r, c), expected, 1e-12)
                << "B_K(" << r << "," << c << ")";
        }
    }
    for (Eigen::Index r = 0; r < q.params.C_K.rows(); ++r) {
        for (Eigen::Index c = 0; c < q.params.C_K.cols(); ++c) {
            EXPECT_NEAR(q.params.C_K(r, c), expected, 1e-12)
                << "C_K(" << r << "," << c << ")";
        }
    }
    for (Eigen::Index r = 0; r < q.params.D_K.rows(); ++r) {
        for (Eigen::Index c = 0; c < q.params.D_K.cols(); ++c) {
            EXPECT_NEAR(q.params.D_K(r, c), expected, 1e-12)
                << "D_K(" << r << "," << c << ")";
        }
    }
    // moment_max is identical at every anchor in this fixture, so the
    // bilinear blend recovers it bit-exact.
    EXPECT_TRUE(q.params.moment_max.isApprox(Vector3(0.5, 5.0, 5.0)));
}

TEST(HinfScheduler, MomentMaxBlendsAcrossAnchors) {
    // Anchors with distinct moment_max — verify component-wise blend.
    HinfSchedulePoint p00 = mk_anchor(0.5, 0.0,    1.0);
    HinfSchedulePoint p10 = mk_anchor(2.0, 0.0,    1.0);
    HinfSchedulePoint p01 = mk_anchor(0.5, 10000., 1.0);
    HinfSchedulePoint p11 = mk_anchor(2.0, 10000., 1.0);
    p00.moment_max = Vector3(1.0, 10.0, 100.0);
    p10.moment_max = Vector3(2.0, 20.0, 200.0);
    p01.moment_max = Vector3(3.0, 30.0, 300.0);
    p11.moment_max = Vector3(4.0, 40.0, 400.0);
    HinfScheduler s({0.5, 2.0}, {0.0, 10000.0},
                     {p00, p01, p10, p11});  // row-major (mach, alt)

    auto q = s.query(1.25, 5000.0);  // centre
    // Bilinear of {1,2,3,4} at α=0.5,0.5 = 0.25·(1+2+3+4) = 2.5
    EXPECT_NEAR(q.params.moment_max(0), 2.5, 1e-12);
    EXPECT_NEAR(q.params.moment_max(1), 25.0, 1e-12);
    EXPECT_NEAR(q.params.moment_max(2), 250.0, 1e-12);
}

// ===========================================================================
// 5. Clamping in Mach and altitude (low + high).
// ===========================================================================

TEST(HinfScheduler, ClampsBelowMachLow) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0,
                              /*mach_lo=*/0.5, /*mach_hi=*/2.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    auto q = s.query(/*mach=*/0.1, /*alt=*/0.0);
    EXPECT_TRUE(q.clamped_mach_low);
    EXPECT_FALSE(q.clamped_mach_high);
    EXPECT_EQ(q.mach_lo_index, 0);
    EXPECT_EQ(q.mach_hi_index, 0);
    // Below-low + alt at lower edge ⇒ anchor (mach_lo, alt_lo) = idx 0.
    EXPECT_TRUE(q.params.A_K.isApprox(g.anchors[0].A_K));
}

TEST(HinfScheduler, ClampsAboveMachHigh) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0,
                              /*mach_lo=*/0.5, /*mach_hi=*/2.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    auto q = s.query(/*mach=*/5.0, /*alt=*/0.0);
    EXPECT_FALSE(q.clamped_mach_low);
    EXPECT_TRUE(q.clamped_mach_high);
    EXPECT_EQ(q.mach_lo_index, 1);
    EXPECT_EQ(q.mach_hi_index, 1);
    // Above-high + alt at lower edge ⇒ anchor (mach_hi, alt_lo) = idx 2.
    EXPECT_TRUE(q.params.A_K.isApprox(g.anchors[2].A_K));
}

TEST(HinfScheduler, ClampsBelowAltLow) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0,
                              0.5, 2.0,
                              /*alt_lo=*/0.0, /*alt_hi=*/10000.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    auto q = s.query(/*mach=*/0.5, /*alt=*/-100.0);
    EXPECT_TRUE(q.clamped_alt_low);
    EXPECT_FALSE(q.clamped_alt_high);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 0);
    // (mach_lo, alt_lo) = idx 0.
    EXPECT_TRUE(q.params.A_K.isApprox(g.anchors[0].A_K));
}

TEST(HinfScheduler, ClampsAboveAltHigh) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0,
                              0.5, 2.0, 0.0, 10000.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    auto q = s.query(/*mach=*/0.5, /*alt=*/50000.0);
    EXPECT_FALSE(q.clamped_alt_low);
    EXPECT_TRUE(q.clamped_alt_high);
    EXPECT_EQ(q.alt_lo_index, 1);
    EXPECT_EQ(q.alt_hi_index, 1);
    // (mach_lo, alt_hi) = idx 1.
    EXPECT_TRUE(q.params.A_K.isApprox(g.anchors[1].A_K));
}

TEST(HinfScheduler, ClampsBothAxesSimultaneously) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    auto q = s.query(/*mach=*/10.0, /*alt=*/100000.0);
    EXPECT_TRUE(q.clamped_mach_high);
    EXPECT_TRUE(q.clamped_alt_high);
    // (mach_hi, alt_hi) = idx 3.
    EXPECT_TRUE(q.params.A_K.isApprox(g.anchors[3].A_K));
}

// ===========================================================================
// 6. Lipschitz in Mach + Altitude.
// ===========================================================================

TEST(HinfScheduler, LipschitzInMachInteriorBracket) {
    // 2×1 grid: only Mach varies, altitude is a single point so the
    // alt-blend degenerates.  Verify a small δMach produces the
    // closed-form linear δK = δ · (v_hi - v_lo) / Δmach.
    HinfSchedulePoint p_lo = mk_anchor(0.5, 0.0,  5.0);
    HinfSchedulePoint p_hi = mk_anchor(2.0, 0.0, 20.0);
    HinfScheduler s({0.5, 2.0}, {0.0}, {p_lo, p_hi});

    const Scalar mach1 = 1.0;
    const Scalar mach2 = 1.01;
    const Scalar dmach = mach2 - mach1;
    const Scalar slope = (20.0 - 5.0) / (2.0 - 0.5);  // 10.0
    const Scalar expected_delta_per_elem = slope * dmach;

    auto K1 = s.params_at(mach1, 0.0).A_K;
    auto K2 = s.params_at(mach2, 0.0).A_K;
    EXPECT_NEAR((K2 - K1).norm(),
                std::sqrt(static_cast<double>(K1.size()))
                  * expected_delta_per_elem,
                1e-9);
}

TEST(HinfScheduler, LipschitzInAltitudeInteriorBracket) {
    // 1×2 grid: only altitude varies. Same closed-form check.
    HinfSchedulePoint p_lo = mk_anchor(1.0,    0.0,  5.0);
    HinfSchedulePoint p_hi = mk_anchor(1.0, 10000.0, 35.0);
    HinfScheduler s({1.0}, {0.0, 10000.0}, {p_lo, p_hi});

    const Scalar alt1 = 5000.0;
    const Scalar alt2 = 5100.0;  // δ = 100 m
    const Scalar dalt = alt2 - alt1;
    const Scalar slope = (35.0 - 5.0) / (10000.0 - 0.0);  // 3e-3 / m
    const Scalar expected_delta_per_elem = slope * dalt;

    auto K1 = s.params_at(1.0, alt1).A_K;
    auto K2 = s.params_at(1.0, alt2).A_K;
    EXPECT_NEAR((K2 - K1).norm(),
                std::sqrt(static_cast<double>(K1.size()))
                  * expected_delta_per_elem,
                1e-9);
}

// ===========================================================================
// 7. controller_order accessor.
// ===========================================================================

TEST(HinfScheduler, ControllerOrderFromAnchorsZero) {
    // Build a single-point schedule with n_K = 4 to verify the
    // accessor returns the anchor's A_K row count.
    HinfSchedulePoint p = mk_anchor(1.0, 0.0, 1.0, /*n_K=*/4);
    HinfScheduler s({1.0}, {0.0}, {p});
    EXPECT_EQ(s.controller_order(), 4);
    EXPECT_EQ(s.mach_count(), 1);
    EXPECT_EQ(s.altitude_count(), 1);
}

TEST(HinfScheduler, ControllerOrderConsistentAcross2x2Grid) {
    // All anchors share n_K = 2 (the default) — accessor returns 2.
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);
    EXPECT_EQ(s.controller_order(), kDefaultOrder);
}

// ===========================================================================
// 8. Adversarial — NaN / Inf in query.
// ===========================================================================

TEST(HinfScheduler, QueryRejectsNanMach) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);
    EXPECT_THROW(s.query(std::numeric_limits<Scalar>::quiet_NaN(), 5000.0),
                 HinfScheduleError);
}

TEST(HinfScheduler, QueryRejectsPositiveInfMach) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);
    EXPECT_THROW(s.query(std::numeric_limits<Scalar>::infinity(), 5000.0),
                 HinfScheduleError);
}

TEST(HinfScheduler, QueryRejectsNegativeInfMach) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);
    EXPECT_THROW(s.query(-std::numeric_limits<Scalar>::infinity(), 5000.0),
                 HinfScheduleError);
}

TEST(HinfScheduler, QueryRejectsNanAltitude) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);
    EXPECT_THROW(s.query(1.0, std::numeric_limits<Scalar>::quiet_NaN()),
                 HinfScheduleError);
}

TEST(HinfScheduler, QueryRejectsInfAltitude) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);
    EXPECT_THROW(s.query(1.0, std::numeric_limits<Scalar>::infinity()),
                 HinfScheduleError);
}

// ===========================================================================
// 9. Accessors — round-trip the stored data.
// ===========================================================================

TEST(HinfScheduler, AccessorsRoundTripData) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0,
                              0.5, 2.0, 0.0, 10000.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    ASSERT_EQ(s.mach_count(), 2);
    ASSERT_EQ(s.altitude_count(), 2);
    EXPECT_EQ(s.mach_axis().front(), 0.5);
    EXPECT_EQ(s.mach_axis().back(),  2.0);
    EXPECT_EQ(s.altitude_axis().front(),  0.0);
    EXPECT_EQ(s.altitude_axis().back(),  10000.0);
    ASSERT_EQ(static_cast<int>(s.anchors().size()), 4);
}

// ===========================================================================
// 10. params_at parity with query — params_at is just query().params.
// ===========================================================================

TEST(HinfScheduler, ParamsAtMatchesQueryParams) {
    Grid2x2 g = mk_2x2_grid(1.0, 2.0, 3.0, 4.0);
    HinfScheduler s(g.mach_axis, g.alt_axis, g.anchors);

    const Scalar mach = 1.0;
    const Scalar alt  = 3000.0;
    auto q = s.query(mach, alt);
    auto p = s.params_at(mach, alt);

    EXPECT_TRUE(p.A_K.isApprox(q.params.A_K));
    EXPECT_TRUE(p.B_K.isApprox(q.params.B_K));
    EXPECT_TRUE(p.C_K.isApprox(q.params.C_K));
    EXPECT_TRUE(p.D_K.isApprox(q.params.D_K));
    EXPECT_TRUE(p.moment_max.isApprox(q.params.moment_max));
}
