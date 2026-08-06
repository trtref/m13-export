/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.6.1 — Adversarial fixtures for the three Mach × altitude
// schedulers (LqrScheduler2D, ThreeLoopScheduler, HinfScheduler).
//
// CATEGORY: design_only
//
// The per-scheduler unit-test files (test_lqr_scheduler_2d.cpp,
// test_three_loop_scheduler.cpp, test_hinf_scheduler.cpp) already
// cover the happy-path validation contract + one adversarial sample
// per scheduler. This file is the **cross-scheduler adversarial sweep
// the GAIN_SCHEDULING_PLAN.md J-GS.6.1 row pins to Rule #12**: every
// adversarial-input class (NaN / Inf / subnormal / negative / empty /
// shape mismatch / memory pressure / boundary-epsilon / element-wise
// poisoning) is exercised against each scheduler so a future ABI
// change to one of them can NEVER silently weaken the fail-loud
// contract on another (Rule #15 — root-cause guard against drift).
//
// Coverage map (≥ 15 tests, distributed across the three schedulers):
//   * LqrScheduler2D (8 cases): element-wise K poisoning, P matrix
//     poisoning, subnormal Mach query, Inf-Inf double clamp,
//     try_from_points contract on empty anchor list, large 50×50
//     stress, query exactly on grid boundaries (no clamp flag), and
//     element-wise K-row poisoning.
//   * ThreeLoopScheduler (4 cases): NaN + Inf both fail-stop on
//     params_at, subnormal mach/alt produces finite gains, every
//     moment_max component (mx0/mx1/mx2) detected non-finite, 50×50
//     stress.
//   * HinfScheduler (5 cases): Inf query fails (different from
//     LqrScheduler2D — H∞ rejects Inf too), zero/negative moment_max
//     rejected per-component, NaN in EACH of A_K/B_K/C_K/D_K detected
//     separately, large controller order (n_K=8) constructs cleanly,
//     mixed NaN/Inf injection in a single anchor.
//   * Cross-scheduler (1 case): same axis NaN injection rejected
//     identically by all three (consistency gate).
//
// Pattern reference: test_lqr_scheduler_2d.cpp (built by J-GS.1.1),
// test_three_loop_scheduler.cpp (built by J-GS.1.2),
// test_hinf_scheduler.cpp (built by J-GS.1.3).
//
// Rule #12 invariants pinned here:
//   1. NaN input is rejected at the boundary (every scheduler).
//   2. ±Inf is rejected (3-loop, H∞) or clamps explicitly (LQR2D) —
//      never silently propagates as a finite-but-poisoned K.
//   3. Constructor-time non-finite in ANY anchor field (axis, mach,
//      altitude_m, K[i,j], A_K/B_K/C_K/D_K[i,j], moment_max[i],
//      P[i,j] when non-empty) routes to NonFiniteAnchor / BadKShape.
//   4. Subnormal but FINITE inputs produce FINITE outputs (no
//      denormal collapse to garbage).
//   5. Memory pressure (large 50×50 grid) constructs and queries
//      without crashes / wrong-cell reads.
//
// @req SR-CTL-LQR-SCHED2D-001, SR-CTL-TLSCHED-001, SR-CTL-HSCHED-001

#include <gtest/gtest.h>

#include "jihad/gnc/hinf_scheduler.hpp"
#include "jihad/gnc/lqr_error.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/three_loop_scheduler.hpp"

#include <cmath>
#include <limits>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::HinfScheduleError;
using jihad::gnc::HinfScheduler;
using jihad::gnc::HinfSchedulePoint;
using jihad::gnc::LqrError;
using jihad::gnc::LqrSchedule2DError;
using jihad::gnc::LqrSchedule2DPoint;
using jihad::gnc::LqrScheduler2D;
using jihad::gnc::ThreeLoopScheduler;
using jihad::gnc::ThreeLoopScheduleError;
using jihad::gnc::ThreeLoopSchedulePoint;

namespace {

// ---------------------------------------------------------------------------
// LQR2D fixture: 2×2 grid with constant K = k_value per anchor so
// bilinear blending reduces to that constant — easy to spot any
// poisoning that escapes the validator.
// ---------------------------------------------------------------------------
LqrSchedule2DPoint adv_lqr_anchor(Scalar mach, Scalar alt, Scalar k_value,
                                  int rows = 3, int cols = 6) {
    LqrSchedule2DPoint p;
    p.mach = mach;
    p.altitude_m = alt;
    p.K = Eigen::MatrixXd::Constant(rows, cols, k_value);
    return p;
}

LqrScheduler2D make_valid_lqr_2x2() {
    std::vector<Scalar> mach_axis{0.5, 1.5};
    std::vector<Scalar> alt_axis{0.0, 5000.0};
    std::vector<LqrSchedule2DPoint> anchors{
        adv_lqr_anchor(0.5, 0.0, 0.10),
        adv_lqr_anchor(0.5, 5000.0, 0.15),
        adv_lqr_anchor(1.5, 0.0, 0.20),
        adv_lqr_anchor(1.5, 5000.0, 0.25),
    };
    return LqrScheduler2D(std::move(mach_axis), std::move(alt_axis),
                          std::move(anchors));
}

// ---------------------------------------------------------------------------
// Three-loop fixture: 2×2 grid, distinct scalar gains so a clamp
// regression surfaces immediately in the assertion message.
// ---------------------------------------------------------------------------
ThreeLoopSchedulePoint adv_tl_anchor(Scalar mach, Scalar alt, Scalar k_a,
                                     Scalar k_q, Scalar k_d, Scalar k_roll) {
    ThreeLoopSchedulePoint p;
    p.mach = mach;
    p.altitude_m = alt;
    p.k_a = k_a;
    p.k_q = k_q;
    p.k_d = k_d;
    p.k_roll = k_roll;
    p.moment_max = Vector3(0.5, 5.0, 5.0);
    return p;
}

ThreeLoopScheduler make_valid_tl_2x2() {
    std::vector<Scalar> mach_axis{1.0, 2.0};
    std::vector<Scalar> alt_axis{0.0, 10000.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        adv_tl_anchor(1.0, 0.0, 10.0, 20.0, 30.0, 40.0),
        adv_tl_anchor(1.0, 10000.0, 11.0, 21.0, 31.0, 41.0),
        adv_tl_anchor(2.0, 0.0, 20.0, 40.0, 60.0, 80.0),
        adv_tl_anchor(2.0, 10000.0, 21.0, 41.0, 61.0, 81.0),
    };
    return ThreeLoopScheduler(std::move(mach_axis), std::move(alt_axis),
                              std::move(anchors));
}

// ---------------------------------------------------------------------------
// H∞ fixture: 2×2 grid with constant-valued matrices per anchor so a
// bilinear-blend escape from validation is trivially visible.
// ---------------------------------------------------------------------------
constexpr int kAdvHinfDefaultOrder = 2;

HinfSchedulePoint adv_hinf_anchor(Scalar mach, Scalar alt, Scalar value,
                                  int n_K = kAdvHinfDefaultOrder) {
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

HinfScheduler make_valid_hinf_2x2() {
    std::vector<Scalar> mach_axis{0.5, 2.0};
    std::vector<Scalar> alt_axis{0.0, 10000.0};
    // Row-major (mach outer, alt inner) — matches the H∞ test pattern.
    std::vector<HinfSchedulePoint> anchors{
        adv_hinf_anchor(0.5, 0.0, 1.0),
        adv_hinf_anchor(0.5, 10000.0, 2.0),
        adv_hinf_anchor(2.0, 0.0, 3.0),
        adv_hinf_anchor(2.0, 10000.0, 4.0),
    };
    return HinfScheduler(std::move(mach_axis), std::move(alt_axis),
                         std::move(anchors));
}

}  // namespace

// ===========================================================================
// LqrScheduler2D adversarial — 8 cases
// ===========================================================================

// Case 1: element-wise NaN in K matrix (one entry, not the whole
// matrix). The validator must walk every cell, not just sample. The
// per-scheduler test only proves a fully-NaN K is rejected; here we
// pin the partial-poison branch.
TEST(GainScheduleAdversarial, Lqr2DElementWiseNaNInKRejected) {
    std::vector<Scalar> mach_axis{0.5, 1.5};
    std::vector<Scalar> alt_axis{0.0, 5000.0};
    std::vector<LqrSchedule2DPoint> anchors;
    // 4 valid anchors first.
    anchors.push_back(adv_lqr_anchor(0.5, 0.0, 0.10));
    anchors.push_back(adv_lqr_anchor(0.5, 5000.0, 0.15));
    anchors.push_back(adv_lqr_anchor(1.5, 0.0, 0.20));
    anchors.push_back(adv_lqr_anchor(1.5, 5000.0, 0.25));
    // Poison one element (2, 4) of the last anchor's K — leave the
    // rest finite.
    anchors[3].K(2, 4) = std::nan("");
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        std::move(mach_axis), std::move(alt_axis), std::move(anchors), &out);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

// Case 2: non-finite entry in the OPTIONAL P matrix (not K). The
// runtime ignores P (Rule #15 — diagnostic only), but the validator
// still rejects it so a downstream offline-tool consumer can't be
// silently misled.
TEST(GainScheduleAdversarial, Lqr2DNonFinitePMatrixRejected) {
    std::vector<Scalar> mach_axis{0.5, 1.5};
    std::vector<Scalar> alt_axis{0.0, 5000.0};
    std::vector<LqrSchedule2DPoint> anchors;
    for (Scalar m : mach_axis) {
        for (Scalar a : alt_axis) {
            auto p = adv_lqr_anchor(m, a, 0.1);
            // Attach a 6×6 P matrix with one Inf entry on the first
            // anchor only.
            if (m == 0.5 && a == 0.0) {
                p.P = Eigen::MatrixXd::Constant(6, 6, 0.0);
                p.P(1, 1) = std::numeric_limits<Scalar>::infinity();
            }
            anchors.push_back(std::move(p));
        }
    }
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        std::move(mach_axis), std::move(alt_axis), std::move(anchors), &out);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

// Case 3: subnormal Mach query — the smallest positive double that
// is still finite must produce a finite, clamped K (not garbage).
// Subnormals are a known source of "finite-but-poisoned" math on
// fast-math builds; we hold the line at Rule #20 by demanding the
// determinism flags keep subnormal arithmetic well-defined.
TEST(GainScheduleAdversarial, Lqr2DSubnormalMachQueryReturnsFiniteK) {
    auto s = make_valid_lqr_2x2();
    const Scalar subnormal = std::numeric_limits<Scalar>::denorm_min();
    // subnormal is far below mach_min=0.5 ⇒ clamps to bottom edge.
    const auto K = s.gain_at(subnormal, 2500.0);
    EXPECT_TRUE(K.allFinite());
    // Bottom Mach edge interpolated at mid altitude:
    //   K_bottom = (K(0.5, 0) + K(0.5, 5000)) / 2 = (0.10 + 0.15) / 2 = 0.125
    EXPECT_NEAR(K(0, 0), 0.125, 1e-12);
}

// Case 4: BOTH axes Inf simultaneously — every saturation branch
// fires at once; output must still be finite (LQR2D is the only one
// of the three that allows Inf via clamp; H∞ + 3-loop reject it).
TEST(GainScheduleAdversarial, Lqr2DDoubleInfQueryClampsToTopCorner) {
    auto s = make_valid_lqr_2x2();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    const auto q = s.query(inf, inf);
    EXPECT_TRUE(q.K.allFinite());
    EXPECT_TRUE(q.clamped_mach_high);
    EXPECT_TRUE(q.clamped_alt_high);
    // Both axes clamped to top edge ⇒ K = top-right anchor = 0.25.
    EXPECT_NEAR(q.K(0, 0), 0.25, 1e-12);
}

// Case 5: try_from_points with empty anchor list AGAINST non-empty
// axes — the factory must surface BadKShape (size mismatch) rather
// than crash on the front-of-empty access in the post-validate
// reads. Documents the contract explicitly so a refactor that
// reorders the validation steps can't regress to UB.
TEST(GainScheduleAdversarial, Lqr2DEmptyAnchorsAgainstNonEmptyAxesRejected) {
    std::vector<Scalar> mach_axis{1.0, 2.0};
    std::vector<Scalar> alt_axis{0.0, 5000.0};
    std::vector<LqrSchedule2DPoint> anchors;  // empty against 2×2 grid
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        std::move(mach_axis), std::move(alt_axis), std::move(anchors), &out);
    EXPECT_EQ(err, LqrError::BadKShape);
}

// Case 6: 50×50 grid (2,500 anchors) — constructs without crashes,
// queries return finite K, the row-major addressing remains intact
// under memory pressure. Catches accidental O(N²) validation that
// could slip in via a nested grep loop.
TEST(GainScheduleAdversarial, Lqr2DLargeFiftyByFiftyGridStress) {
    std::vector<Scalar> mach_axis(50), alt_axis(50);
    for (int i = 0; i < 50; ++i) {
        mach_axis[i] = 0.1 + i * 0.05;       // 0.10 .. 2.55
        alt_axis[i] = 100.0 * static_cast<Scalar>(i);
    }
    std::vector<LqrSchedule2DPoint> anchors;
    anchors.reserve(50 * 50);
    for (std::size_t i_m = 0; i_m < mach_axis.size(); ++i_m) {
        for (std::size_t i_a = 0; i_a < alt_axis.size(); ++i_a) {
            anchors.push_back(adv_lqr_anchor(
                mach_axis[i_m], alt_axis[i_a],
                0.01 * static_cast<Scalar>(i_m) + 0.001 * static_cast<Scalar>(i_a)));
        }
    }
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        std::move(mach_axis), std::move(alt_axis), std::move(anchors), &out);
    ASSERT_EQ(err, LqrError::Ok);
    EXPECT_EQ(out.mach_count(), 50);
    EXPECT_EQ(out.altitude_count(), 50);
    // Query the centre — must be finite + non-zero.
    const auto K = out.gain_at(1.275, 2450.0);
    EXPECT_TRUE(K.allFinite());
    EXPECT_GT(K(0, 0), 0.0);
}

// Case 7: query exactly on each grid corner — no clamp flag must
// fire. Adversarial because a strictly-less-than vs less-or-equal
// boundary bug would silently flag corner queries as clamped.
TEST(GainScheduleAdversarial, Lqr2DQueryExactlyOnAxisBoundariesDoesNotClamp) {
    auto s = make_valid_lqr_2x2();
    for (Scalar m : {0.5, 1.5}) {
        for (Scalar a : {0.0, 5000.0}) {
            const auto q = s.query(m, a);
            EXPECT_FALSE(q.clamped_mach_low)
                << "spurious clamp_mach_low at (m=" << m << ", a=" << a << ")";
            EXPECT_FALSE(q.clamped_mach_high)
                << "spurious clamp_mach_high at (m=" << m << ", a=" << a << ")";
            EXPECT_FALSE(q.clamped_alt_low)
                << "spurious clamp_alt_low at (m=" << m << ", a=" << a << ")";
            EXPECT_FALSE(q.clamped_alt_high)
                << "spurious clamp_alt_high at (m=" << m << ", a=" << a << ")";
        }
    }
}

// Case 8: poison a SINGLE row of K (whole row, not single element)
// at one anchor — must still be rejected. Documents that Eigen's
// `allFinite()` walks rows, not just the first element of each row.
TEST(GainScheduleAdversarial, Lqr2DSingleRowPoisonInKRejected) {
    std::vector<Scalar> mach_axis{0.5, 1.5};
    std::vector<Scalar> alt_axis{0.0, 5000.0};
    std::vector<LqrSchedule2DPoint> anchors{
        adv_lqr_anchor(0.5, 0.0, 0.10),
        adv_lqr_anchor(0.5, 5000.0, 0.15),
        adv_lqr_anchor(1.5, 0.0, 0.20),
        adv_lqr_anchor(1.5, 5000.0, 0.25),
    };
    // Poison the entire middle row (row 1) of one anchor's K.
    anchors[2].K.row(1).setConstant(std::numeric_limits<Scalar>::infinity());
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        std::move(mach_axis), std::move(alt_axis), std::move(anchors), &out);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

// ===========================================================================
// ThreeLoopScheduler adversarial — 4 cases
// ===========================================================================

// Case 9: BOTH NaN and Inf fail-stop on params_at (3-loop scheduler
// rejects both, unlike LQR2D which clamps Inf). Documents the
// contract divergence explicitly so a future "unify" refactor can't
// silently change one side.
TEST(GainScheduleAdversarial, ThreeLoopNaNAndInfBothFailStop) {
    auto s = make_valid_tl_2x2();
    EXPECT_THROW(s.params_at(std::nan(""), 5000.0), std::invalid_argument);
    EXPECT_THROW(s.params_at(1.5, std::nan("")), std::invalid_argument);
    EXPECT_THROW(s.params_at(std::numeric_limits<Scalar>::infinity(), 5000.0),
                 std::invalid_argument);
    EXPECT_THROW(
        s.params_at(1.5, -std::numeric_limits<Scalar>::infinity()),
        std::invalid_argument);
}

// Case 10: subnormal mach AND alt query — both axes clamped, every
// scalar gain must come back finite. Catches a "subnormal collapses
// to garbage on -ffast-math" regression (Rule #20).
TEST(GainScheduleAdversarial, ThreeLoopSubnormalQueryReturnsFiniteParams) {
    auto s = make_valid_tl_2x2();
    const Scalar subnormal = std::numeric_limits<Scalar>::denorm_min();
    const auto p = s.params_at(subnormal, subnormal);
    EXPECT_TRUE(std::isfinite(p.K_a));
    EXPECT_TRUE(std::isfinite(p.K_q));
    EXPECT_TRUE(std::isfinite(p.K_d));
    EXPECT_TRUE(std::isfinite(p.K_roll));
    EXPECT_TRUE(std::isfinite(p.moment_max(0)));
    EXPECT_TRUE(std::isfinite(p.moment_max(1)));
    EXPECT_TRUE(std::isfinite(p.moment_max(2)));
    // Both axes below min ⇒ snap to (1.0, 0.0) corner = first anchor.
    EXPECT_DOUBLE_EQ(p.K_a, 10.0);
}

// Case 11: EACH moment_max component (mx0, mx1, mx2) detected
// non-finite SEPARATELY. The per-scheduler test only pins mx1; here
// we walk all three so a vectorised validator can't slip past one
// component silently.
TEST(GainScheduleAdversarial, ThreeLoopEveryMomentMaxComponentDetected) {
    for (int comp = 0; comp < 3; ++comp) {
        std::vector<Scalar> mach{1.0};
        std::vector<Scalar> alt{0.0};
        ThreeLoopSchedulePoint p = adv_tl_anchor(1.0, 0.0, 1, 1, 1, 1);
        p.moment_max[comp] = std::nan("");
        std::vector<ThreeLoopSchedulePoint> anchors{p};
        EXPECT_THROW(ThreeLoopScheduler(std::move(mach), std::move(alt),
                                        std::move(anchors)),
                     ThreeLoopScheduleError)
            << "moment_max component " << comp << " escaped validation";
    }
}

// Case 12: 50×50 grid stress test — the row-major addressing must
// remain intact under memory pressure for the 3-loop scheduler too.
TEST(GainScheduleAdversarial, ThreeLoopLargeFiftyByFiftyGridStress) {
    std::vector<Scalar> mach_axis(50), alt_axis(50);
    for (int i = 0; i < 50; ++i) {
        mach_axis[i] = 0.1 + i * 0.05;
        alt_axis[i] = 100.0 * static_cast<Scalar>(i);
    }
    std::vector<ThreeLoopSchedulePoint> anchors;
    anchors.reserve(50 * 50);
    for (std::size_t i_m = 0; i_m < mach_axis.size(); ++i_m) {
        for (std::size_t i_a = 0; i_a < alt_axis.size(); ++i_a) {
            anchors.push_back(adv_tl_anchor(
                mach_axis[i_m], alt_axis[i_a],
                0.01 * static_cast<Scalar>(i_m),
                0.02 * static_cast<Scalar>(i_a),
                0.03,
                0.04));
        }
    }
    ThreeLoopScheduler out;
    const LqrError err = ThreeLoopScheduler::try_from_points(
        std::move(mach_axis), std::move(alt_axis), std::move(anchors), &out);
    ASSERT_EQ(err, LqrError::Ok);
    EXPECT_EQ(out.mach_count(), 50);
    EXPECT_EQ(out.altitude_count(), 50);
    const auto p = out.params_at(1.275, 2450.0);
    EXPECT_TRUE(std::isfinite(p.K_a));
    EXPECT_TRUE(std::isfinite(p.K_q));
}

// ===========================================================================
// HinfScheduler adversarial — 5 cases
// ===========================================================================

// Case 13: H∞ rejects Inf in query — different contract from
// LqrScheduler2D (which clamps). Documents the divergence so a
// refactor that swings one to the other surfaces in CI.
TEST(GainScheduleAdversarial, HinfInfQueryFailStopsUnlikeLqr2D) {
    auto s = make_valid_hinf_2x2();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_THROW(s.query(inf, 5000.0), HinfScheduleError);
    EXPECT_THROW(s.query(1.0, inf), HinfScheduleError);
    EXPECT_THROW(s.query(-inf, 5000.0), HinfScheduleError);
    EXPECT_THROW(s.query(1.0, -inf), HinfScheduleError);
}

// Case 14: every moment_max component (0/1/2) detected zero or
// negative SEPARATELY. The per-scheduler test only pins component
// 0 (zero) and component 2 (negative); here we walk both kinds
// against every component.
TEST(GainScheduleAdversarial, HinfEveryMomentMaxComponentRejectsZeroAndNegative) {
    for (int comp = 0; comp < 3; ++comp) {
        for (Scalar bad_val : {0.0, -0.5}) {
            HinfSchedulePoint p = adv_hinf_anchor(1.0, 0.0, 1.0);
            p.moment_max(comp) = bad_val;
            HinfScheduler out;
            const LqrError err = HinfScheduler::try_from_points(
                {1.0}, {0.0}, {std::move(p)}, &out);
            EXPECT_EQ(err, LqrError::BadKShape)
                << "moment_max[" << comp << "] = " << bad_val
                << " escaped validation";
        }
    }
}

// Case 15: NaN in EACH of A_K/B_K/C_K/D_K detected SEPARATELY. The
// per-scheduler test pins each via a single sample but doesn't walk
// the four-matrix grid — here we make sure every controller-matrix
// validator branch fires (Rule #15 — explicit > implicit).
TEST(GainScheduleAdversarial, HinfNaNInEachControllerMatrixDetected) {
    // A_K poison.
    {
        HinfSchedulePoint p = adv_hinf_anchor(1.0, 0.0, 1.0);
        p.A_K(0, 1) = std::nan("");
        HinfScheduler out;
        EXPECT_EQ(LqrError::NonFiniteAnchor,
                  HinfScheduler::try_from_points({1.0}, {0.0}, {std::move(p)},
                                                   &out));
    }
    // B_K poison.
    {
        HinfSchedulePoint p = adv_hinf_anchor(1.0, 0.0, 1.0);
        p.B_K(0, 3) = std::nan("");
        HinfScheduler out;
        EXPECT_EQ(LqrError::NonFiniteAnchor,
                  HinfScheduler::try_from_points({1.0}, {0.0}, {std::move(p)},
                                                   &out));
    }
    // C_K poison.
    {
        HinfSchedulePoint p = adv_hinf_anchor(1.0, 0.0, 1.0);
        p.C_K(2, 0) = std::nan("");
        HinfScheduler out;
        EXPECT_EQ(LqrError::NonFiniteAnchor,
                  HinfScheduler::try_from_points({1.0}, {0.0}, {std::move(p)},
                                                   &out));
    }
    // D_K poison.
    {
        HinfSchedulePoint p = adv_hinf_anchor(1.0, 0.0, 1.0);
        p.D_K(1, 5) = std::nan("");
        HinfScheduler out;
        EXPECT_EQ(LqrError::NonFiniteAnchor,
                  HinfScheduler::try_from_points({1.0}, {0.0}, {std::move(p)},
                                                   &out));
    }
}

// Case 16: large controller order (n_K = 8) constructs cleanly + the
// query returns matrices with the expected dimensions. Catches a
// hard-coded n_K = 2 assumption that could leak in via a default
// argument somewhere in the realisation interp path.
TEST(GainScheduleAdversarial, HinfLargeControllerOrderEightWorks) {
    HinfSchedulePoint p = adv_hinf_anchor(1.0, 0.0, 1.0, /*n_K=*/8);
    HinfScheduler s({1.0}, {0.0}, {std::move(p)});
    EXPECT_EQ(s.controller_order(), 8);
    const auto params = s.params_at(1.0, 0.0);
    EXPECT_EQ(params.A_K.rows(), 8);
    EXPECT_EQ(params.A_K.cols(), 8);
    EXPECT_EQ(params.B_K.rows(), 8);
    EXPECT_EQ(params.B_K.cols(), 6);
    EXPECT_EQ(params.C_K.rows(), 3);
    EXPECT_EQ(params.C_K.cols(), 8);
    EXPECT_EQ(params.D_K.rows(), 3);
    EXPECT_EQ(params.D_K.cols(), 6);
}

// Case 17: mixed NaN/Inf injection — A_K has NaN AND D_K has Inf in
// the same anchor. Documents that the validator catches the FIRST
// non-finite entry (whichever the row-major sweep hits first) and
// returns NonFiniteAnchor regardless of which matrix is the worst
// offender (one error code, not a union).
TEST(GainScheduleAdversarial, HinfMixedNaNAndInfInSameAnchorRejected) {
    HinfSchedulePoint p = adv_hinf_anchor(1.0, 0.0, 1.0);
    p.A_K(0, 0) = std::nan("");
    p.D_K(1, 1) = std::numeric_limits<Scalar>::infinity();
    HinfScheduler out;
    const LqrError err =
        HinfScheduler::try_from_points({1.0}, {0.0}, {std::move(p)}, &out);
    EXPECT_EQ(err, LqrError::NonFiniteAnchor);
}

// ===========================================================================
// Cross-scheduler consistency — 1 case
// ===========================================================================

// Case 18: NaN injected into the SAME axis position is rejected by
// ALL THREE schedulers with the same error code (NonFiniteAnchor).
// A regression here would imply the validators have drifted apart —
// which is exactly the kind of silent divergence Rule #15 + Rule #23
// (one helper, three consumers) are written to prevent.
TEST(GainScheduleAdversarial, AllSchedulersRejectNaNAxisIdentically) {
    const std::vector<Scalar> bad_mach{1.0, std::nan(""), 2.0};
    const std::vector<Scalar> alt{0.0, 5000.0};

    // LQR2D — 3×2 grid, 6 anchors (whose K finite-ness is irrelevant
    // because the axis is poisoned first).
    {
        std::vector<LqrSchedule2DPoint> anchors;
        for (Scalar m : bad_mach) {
            for (Scalar a : alt) {
                anchors.push_back(adv_lqr_anchor(m, a, 0.1));
            }
        }
        LqrScheduler2D out;
        const LqrError err = LqrScheduler2D::try_from_points(
            bad_mach, alt, std::move(anchors), &out);
        EXPECT_EQ(err, LqrError::NonFiniteAnchor)
            << "LqrScheduler2D did not reject NaN axis as NonFiniteAnchor";
    }

    // ThreeLoopScheduler — same shape, scalar gains instead of K.
    {
        std::vector<ThreeLoopSchedulePoint> anchors;
        for (Scalar m : bad_mach) {
            for (Scalar a : alt) {
                anchors.push_back(adv_tl_anchor(m, a, 1, 1, 1, 1));
            }
        }
        ThreeLoopScheduler out;
        const LqrError err = ThreeLoopScheduler::try_from_points(
            bad_mach, alt, std::move(anchors), &out);
        EXPECT_EQ(err, LqrError::NonFiniteAnchor)
            << "ThreeLoopScheduler did not reject NaN axis as NonFiniteAnchor";
    }

    // HinfScheduler — same shape, full LTI realisation per anchor.
    {
        std::vector<HinfSchedulePoint> anchors;
        for (Scalar m : bad_mach) {
            for (Scalar a : alt) {
                anchors.push_back(adv_hinf_anchor(m, a, 1.0));
            }
        }
        HinfScheduler out;
        const LqrError err = HinfScheduler::try_from_points(
            bad_mach, alt, std::move(anchors), &out);
        EXPECT_EQ(err, LqrError::NonFiniteAnchor)
            << "HinfScheduler did not reject NaN axis as NonFiniteAnchor";
    }
}
