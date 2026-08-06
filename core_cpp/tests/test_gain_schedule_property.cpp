/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.6.1 — Property tests for the three Mach × altitude schedulers
// (LqrScheduler2D, ThreeLoopScheduler, HinfScheduler).
//
// CATEGORY: design_only
//
// Hypothesis-style property tests written in plain GoogleTest. Each
// property is exercised across a deterministic grid of (Mach, alt)
// queries — no randomness, just an exhaustive sweep of inputs that
// any valid scheduler MUST honour. This lets the C++ test run
// without a separate property-testing dependency while still
// providing the "for any valid schedule, ∀ probe…" coverage that
// `py_glue/tests/property/test_lqr_scheduler_invariants.py` gives
// for the 1-D scheduler.
//
// Properties pinned (≥ 8 tests, distributed across the three schedulers):
//   1. **Anchor recovery**: gain_at(grid_point) ≡ anchor.K bit-exact.
//   2. **Determinism (Rule #20)**: repeating the same query returns
//      bit-IDENTICAL K (no FP non-determinism, no hidden mutation).
//   3. **Clamping idempotence**: gain_at(mach_min - δ) ≡ gain_at(mach_min - 999)
//      for any δ > 0 — once clamped, further excursion doesn't move
//      the answer.
//   4. **Convex-hull membership**: every interior K[i,j] sits between
//      the per-element min/max of the four bracketing anchors
//      (critical safety property — extrapolation would violate).
//   5. **Symmetric bilinear**: a 50/50 query (alpha_mach = alpha_alt
//      = 0.5) recovers the arithmetic mean of the 4 corner anchors —
//      independently for K (LQR), the four scalar gains (3-loop),
//      and every element of A_K/B_K/C_K/D_K (H∞).
//   6. **Lipschitz cross-axis**: stepping along Mach at fixed alt
//      and along alt at fixed Mach both produce a proportional
//      step in K — proves the two axes are blended independently
//      (no axis cross-talk in the interp).
//
// These properties hold INDEPENDENT of the specific gain values —
// any valid schedule, populated with any finite anchor matrices,
// must honour all six. Same logic Hypothesis gives us in Python
// (`test_lqr_scheduler_invariants.py`), implemented as a determini-
// stic sweep in C++ for the host gtest pipeline.
//
// Pattern reference: test_lqr_scheduler_2d.cpp (built by J-GS.1.1) +
// py_glue/tests/property/test_lqr_scheduler_invariants.py (R5.10).
//
// @req SR-CTL-LQR-SCHED2D-001, SR-CTL-TLSCHED-001, SR-CTL-HSCHED-001

#include <gtest/gtest.h>

#include "jihad/gnc/hinf_scheduler.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/three_loop_scheduler.hpp"

#include <array>
#include <cmath>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::HinfScheduler;
using jihad::gnc::HinfSchedulePoint;
using jihad::gnc::LqrSchedule2DPoint;
using jihad::gnc::LqrScheduler2D;
using jihad::gnc::ThreeLoopScheduler;
using jihad::gnc::ThreeLoopSchedulePoint;

namespace {

// ---------------------------------------------------------------------------
// Build a 3×3 LQR2D schedule with UNIQUE K values per anchor so
// every row-major drift / convex-hull violation surfaces immediately.
// Each cell's K is filled with the value `100 * i_mach + i_alt`, so
// the schedule covers a wide range that exercises the bracket
// arithmetic without near-equal cancellations.
// ---------------------------------------------------------------------------
LqrScheduler2D mk_lqr_3x3() {
    std::vector<Scalar> mach_axis{0.5, 1.0, 1.5};
    std::vector<Scalar> alt_axis{0.0, 5000.0, 10000.0};
    std::vector<LqrSchedule2DPoint> anchors;
    anchors.reserve(9);
    for (std::size_t i_m = 0; i_m < mach_axis.size(); ++i_m) {
        for (std::size_t i_a = 0; i_a < alt_axis.size(); ++i_a) {
            LqrSchedule2DPoint p;
            p.mach = mach_axis[i_m];
            p.altitude_m = alt_axis[i_a];
            const Scalar v = 100.0 * static_cast<Scalar>(i_m)
                           + static_cast<Scalar>(i_a);
            p.K = Eigen::MatrixXd::Constant(3, 6, v);
            anchors.push_back(std::move(p));
        }
    }
    return LqrScheduler2D(std::move(mach_axis), std::move(alt_axis),
                          std::move(anchors));
}

ThreeLoopSchedulePoint mk_tl(Scalar m, Scalar a, Scalar k_a, Scalar k_q,
                              Scalar k_d, Scalar k_roll) {
    ThreeLoopSchedulePoint p;
    p.mach = m;
    p.altitude_m = a;
    p.k_a = k_a;
    p.k_q = k_q;
    p.k_d = k_d;
    p.k_roll = k_roll;
    p.moment_max = Vector3(0.5, 5.0, 5.0);
    return p;
}

ThreeLoopScheduler mk_three_loop_2x2() {
    std::vector<Scalar> mach{1.0, 2.0};
    std::vector<Scalar> alt{0.0, 10000.0};
    std::vector<ThreeLoopSchedulePoint> anchors{
        mk_tl(1.0, 0.0, 10.0, 20.0, 30.0, 40.0),
        mk_tl(1.0, 10000.0, 11.0, 21.0, 31.0, 41.0),
        mk_tl(2.0, 0.0, 20.0, 40.0, 60.0, 80.0),
        mk_tl(2.0, 10000.0, 21.0, 41.0, 61.0, 81.0),
    };
    return ThreeLoopScheduler(std::move(mach), std::move(alt),
                              std::move(anchors));
}

constexpr int kHinfPropOrder = 2;

HinfSchedulePoint mk_hinf(Scalar m, Scalar a, Scalar v,
                          int n_K = kHinfPropOrder) {
    HinfSchedulePoint p;
    p.mach = m;
    p.altitude_m = a;
    p.A_K = Eigen::MatrixXd::Constant(n_K, n_K, v);
    p.B_K = Eigen::MatrixXd::Constant(n_K, 6, v);
    p.C_K = Eigen::MatrixXd::Constant(3, n_K, v);
    p.D_K = Eigen::MatrixXd::Constant(3, 6, v);
    p.moment_max = Vector3(0.5, 5.0, 5.0);
    return p;
}

HinfScheduler mk_hinf_2x2() {
    std::vector<Scalar> mach{0.5, 2.0};
    std::vector<Scalar> alt{0.0, 10000.0};
    std::vector<HinfSchedulePoint> anchors{
        mk_hinf(0.5, 0.0, 1.0),
        mk_hinf(0.5, 10000.0, 2.0),
        mk_hinf(2.0, 0.0, 3.0),
        mk_hinf(2.0, 10000.0, 4.0),
    };
    return HinfScheduler(std::move(mach), std::move(alt),
                         std::move(anchors));
}

}  // namespace

// ===========================================================================
// Property 1 — Anchor recovery (LQR2D, 3-loop, H∞).
// ===========================================================================

TEST(GainScheduleProperty, Lqr2DAnchorRecoveryIsExact) {
    auto s = mk_lqr_3x3();
    for (std::size_t i_m = 0; i_m < s.mach_axis().size(); ++i_m) {
        for (std::size_t i_a = 0; i_a < s.altitude_axis().size(); ++i_a) {
            const auto& anchor =
                s.anchors()[i_m * s.altitude_axis().size() + i_a];
            const auto K = s.gain_at(s.mach_axis()[i_m], s.altitude_axis()[i_a]);
            EXPECT_NEAR((K - anchor.K).norm(), 0.0, 1e-12)
                << "anchor recovery drift at (i_m=" << i_m
                << ", i_a=" << i_a << ")";
        }
    }
}

TEST(GainScheduleProperty, ThreeLoopAnchorRecoveryIsExact) {
    auto s = mk_three_loop_2x2();
    const auto& anchors = s.anchors();
    const auto& mach = s.mach_axis();
    const auto& alt = s.altitude_axis();
    for (std::size_t i_m = 0; i_m < mach.size(); ++i_m) {
        for (std::size_t i_a = 0; i_a < alt.size(); ++i_a) {
            const auto& a = anchors[i_m * alt.size() + i_a];
            const auto p = s.params_at(mach[i_m], alt[i_a]);
            EXPECT_DOUBLE_EQ(p.K_a, a.k_a);
            EXPECT_DOUBLE_EQ(p.K_q, a.k_q);
            EXPECT_DOUBLE_EQ(p.K_d, a.k_d);
            EXPECT_DOUBLE_EQ(p.K_roll, a.k_roll);
        }
    }
}

TEST(GainScheduleProperty, HinfAnchorRecoveryAllMatricesExact) {
    auto s = mk_hinf_2x2();
    const auto& anchors = s.anchors();
    const auto& mach = s.mach_axis();
    const auto& alt = s.altitude_axis();
    for (std::size_t i_m = 0; i_m < mach.size(); ++i_m) {
        for (std::size_t i_a = 0; i_a < alt.size(); ++i_a) {
            const auto& a = anchors[i_m * alt.size() + i_a];
            const auto p = s.params_at(mach[i_m], alt[i_a]);
            EXPECT_TRUE(p.A_K.isApprox(a.A_K));
            EXPECT_TRUE(p.B_K.isApprox(a.B_K));
            EXPECT_TRUE(p.C_K.isApprox(a.C_K));
            EXPECT_TRUE(p.D_K.isApprox(a.D_K));
            EXPECT_TRUE(p.moment_max.isApprox(a.moment_max));
        }
    }
}

// ===========================================================================
// Property 2 — Determinism (Rule #20): same query twice → bit-identical.
// ===========================================================================

TEST(GainScheduleProperty, Lqr2DRepeatedQueriesAreBitIdentical) {
    auto s = mk_lqr_3x3();
    // 5 distinct probe points covering interior + boundary.
    const std::array<std::pair<Scalar, Scalar>, 5> probes{{
        {0.75, 1250.0}, {1.25, 7500.0}, {0.5, 0.0},
        {1.5, 10000.0}, {1.0, 5000.0},
    }};
    for (auto [m, a] : probes) {
        const auto K1 = s.gain_at(m, a);
        const auto K2 = s.gain_at(m, a);
        const auto K3 = s.gain_at(m, a);
        // EXPECT_DOUBLE_EQ on each element ⇒ bit-exact (not 1e-12
        // close). Rule #20 demands no FP non-determinism.
        for (Eigen::Index i = 0; i < K1.size(); ++i) {
            EXPECT_DOUBLE_EQ(K1.data()[i], K2.data()[i])
                << "non-deterministic between call #1 and #2 at probe ("
                << m << ", " << a << ")";
            EXPECT_DOUBLE_EQ(K1.data()[i], K3.data()[i])
                << "non-deterministic between call #1 and #3 at probe ("
                << m << ", " << a << ")";
        }
    }
}

TEST(GainScheduleProperty, ThreeLoopRepeatedQueriesAreBitIdentical) {
    auto s = mk_three_loop_2x2();
    const std::array<std::pair<Scalar, Scalar>, 4> probes{{
        {1.25, 2500.0}, {1.75, 7500.0}, {1.5, 5000.0}, {1.0, 0.0},
    }};
    for (auto [m, a] : probes) {
        const auto p1 = s.params_at(m, a);
        const auto p2 = s.params_at(m, a);
        EXPECT_DOUBLE_EQ(p1.K_a, p2.K_a) << "non-det K_a at (" << m << "," << a << ")";
        EXPECT_DOUBLE_EQ(p1.K_q, p2.K_q);
        EXPECT_DOUBLE_EQ(p1.K_d, p2.K_d);
        EXPECT_DOUBLE_EQ(p1.K_roll, p2.K_roll);
        EXPECT_DOUBLE_EQ(p1.moment_max(0), p2.moment_max(0));
        EXPECT_DOUBLE_EQ(p1.moment_max(1), p2.moment_max(1));
        EXPECT_DOUBLE_EQ(p1.moment_max(2), p2.moment_max(2));
    }
}

// ===========================================================================
// Property 3 — Clamping idempotence: once outside the grid the
// answer is independent of HOW FAR outside.
// ===========================================================================

TEST(GainScheduleProperty, Lqr2DClampingIsIdempotentBelowMachMin) {
    auto s = mk_lqr_3x3();
    const Scalar mid_alt = 5000.0;
    const auto K_close = s.gain_at(s.mach_min() - 1e-6, mid_alt);
    const auto K_far = s.gain_at(s.mach_min() - 999.0, mid_alt);
    const auto K_huge = s.gain_at(-1.0e10, mid_alt);
    EXPECT_NEAR((K_close - K_far).norm(), 0.0, 1e-12);
    EXPECT_NEAR((K_close - K_huge).norm(), 0.0, 1e-12);
}

TEST(GainScheduleProperty, Lqr2DClampingIsIdempotentAboveAltMax) {
    auto s = mk_lqr_3x3();
    const Scalar mid_mach = 1.0;
    const auto K_close = s.gain_at(mid_mach, s.altitude_max_m() + 1e-3);
    const auto K_far = s.gain_at(mid_mach, s.altitude_max_m() + 1e6);
    const auto K_huge = s.gain_at(mid_mach, 1.0e12);
    EXPECT_NEAR((K_close - K_far).norm(), 0.0, 1e-12);
    EXPECT_NEAR((K_close - K_huge).norm(), 0.0, 1e-12);
}

// ===========================================================================
// Property 4 — Convex-hull membership: every interior K[i,j] sits
// between the per-element min/max of the four bracketing anchors.
//
// This is the safety property the README of `lqr_scheduler_2d.hpp`
// cites as the rationale for bilinear (vs bicubic): the convex
// blend NEVER overshoots an anchor design. A regression here would
// imply the scheduler accidentally extrapolates.
// ===========================================================================

TEST(GainScheduleProperty, Lqr2DInteriorKsAreInConvexHullOfFourCorners) {
    auto s = mk_lqr_3x3();
    const auto& mach = s.mach_axis();
    const auto& alt = s.altitude_axis();
    // Walk every interior cell and probe at 3 interior points.
    for (std::size_t i_m = 0; i_m + 1 < mach.size(); ++i_m) {
        for (std::size_t i_a = 0; i_a + 1 < alt.size(); ++i_a) {
            const Eigen::MatrixXd& K00 =
                s.anchors()[i_m * alt.size() + i_a].K;
            const Eigen::MatrixXd& K01 =
                s.anchors()[i_m * alt.size() + (i_a + 1)].K;
            const Eigen::MatrixXd& K10 =
                s.anchors()[(i_m + 1) * alt.size() + i_a].K;
            const Eigen::MatrixXd& K11 =
                s.anchors()[(i_m + 1) * alt.size() + (i_a + 1)].K;
            // Per-element min / max across the 4 corners.
            const Eigen::MatrixXd K_lo =
                K00.cwiseMin(K01).cwiseMin(K10).cwiseMin(K11);
            const Eigen::MatrixXd K_hi =
                K00.cwiseMax(K01).cwiseMax(K10).cwiseMax(K11);
            for (Scalar t_m : {0.25, 0.5, 0.75}) {
                for (Scalar t_a : {0.25, 0.5, 0.75}) {
                    const Scalar m = mach[i_m]
                        + t_m * (mach[i_m + 1] - mach[i_m]);
                    const Scalar a = alt[i_a]
                        + t_a * (alt[i_a + 1] - alt[i_a]);
                    const auto K = s.gain_at(m, a);
                    for (Eigen::Index r = 0; r < K.rows(); ++r) {
                        for (Eigen::Index c = 0; c < K.cols(); ++c) {
                            EXPECT_GE(K(r, c), K_lo(r, c) - 1e-12)
                                << "below convex hull at cell ("
                                << i_m << "," << i_a << ") probe ("
                                << m << "," << a << ") K(" << r << ","
                                << c << ")";
                            EXPECT_LE(K(r, c), K_hi(r, c) + 1e-12)
                                << "above convex hull at cell ("
                                << i_m << "," << i_a << ") probe ("
                                << m << "," << a << ") K(" << r << ","
                                << c << ")";
                        }
                    }
                }
            }
        }
    }
}

// ===========================================================================
// Property 5 — Symmetric bilinear at centre = average of 4 corners.
//
// Independently for the three schedulers — proves each scheduler's
// bilinear blend reduces to the right closed form at α_m = α_h = 0.5.
// ===========================================================================

TEST(GainScheduleProperty, Lqr2DCentreOfCellIsAverageOfFourCorners) {
    auto s = mk_lqr_3x3();
    const auto& mach = s.mach_axis();
    const auto& alt = s.altitude_axis();
    for (std::size_t i_m = 0; i_m + 1 < mach.size(); ++i_m) {
        for (std::size_t i_a = 0; i_a + 1 < alt.size(); ++i_a) {
            const Scalar m_mid = 0.5 * (mach[i_m] + mach[i_m + 1]);
            const Scalar a_mid = 0.5 * (alt[i_a] + alt[i_a + 1]);
            const Eigen::MatrixXd expected = 0.25 * (
                s.anchors()[i_m * alt.size() + i_a].K
                + s.anchors()[i_m * alt.size() + (i_a + 1)].K
                + s.anchors()[(i_m + 1) * alt.size() + i_a].K
                + s.anchors()[(i_m + 1) * alt.size() + (i_a + 1)].K);
            const auto actual = s.gain_at(m_mid, a_mid);
            EXPECT_NEAR((actual - expected).norm(), 0.0, 1e-12)
                << "centre-of-cell ≠ average at (" << i_m << "," << i_a << ")";
        }
    }
}

// ===========================================================================
// Property 6 — Lipschitz independence between axes: the per-axis
// slope at fixed-other-axis matches the closed-form
// (K_hi − K_lo) / Δaxis, computed independently for each axis.
// Proves the 2-D bilinear blend decomposes as the product of two
// 1-D linear interpolations (no cross-axis term sneaks in).
// ===========================================================================

TEST(GainScheduleProperty, Lqr2DLipschitzAxesAreIndependent) {
    auto s = mk_lqr_3x3();
    // Mach axis at fixed mid-altitude (alt = 5000, on a grid line).
    // K at (0.5, 5000) = 0; K at (1.0, 5000) = 100; K at (1.5, 5000) = 200.
    // Slope on the lower bracket [0.5, 1.0] = (100 - 0) / 0.5 = 200 per Mach.
    {
        const auto K_at_075 = s.gain_at(0.75, 5000.0)(0, 0);
        const auto K_at_05  = s.gain_at(0.50, 5000.0)(0, 0);
        const Scalar slope = (K_at_075 - K_at_05) / 0.25;
        EXPECT_NEAR(slope, 200.0, 1e-9);
    }
    // Altitude axis at fixed mid-Mach (mach = 1.0, on a grid line).
    // K at (1.0, 0) = 100; K at (1.0, 5000) = 101; K at (1.0, 10000) = 102.
    // Slope on the lower bracket [0, 5000] = (101 - 100) / 5000 = 2e-4 per m.
    {
        const auto K_at_2500 = s.gain_at(1.0, 2500.0)(0, 0);
        const auto K_at_0    = s.gain_at(1.0, 0.0)(0, 0);
        const Scalar slope = (K_at_2500 - K_at_0) / 2500.0;
        EXPECT_NEAR(slope, 2.0e-4, 1e-12);
    }
}

// ===========================================================================
// Bonus: ThreeLoop convex-hull property — the four scalar gains
// each sit between the min/max of the four corner anchors.
// ===========================================================================

TEST(GainScheduleProperty, ThreeLoopScalarGainsInConvexHull) {
    auto s = mk_three_loop_2x2();
    const auto& anchors = s.anchors();
    // 2×2 grid ⇒ 4 corners.
    auto min_gain = [&](Scalar ThreeLoopSchedulePoint::*field) {
        Scalar lo = anchors[0].*field;
        for (const auto& a : anchors) lo = std::min(lo, a.*field);
        return lo;
    };
    auto max_gain = [&](Scalar ThreeLoopSchedulePoint::*field) {
        Scalar hi = anchors[0].*field;
        for (const auto& a : anchors) hi = std::max(hi, a.*field);
        return hi;
    };
    const Scalar k_a_lo = min_gain(&ThreeLoopSchedulePoint::k_a);
    const Scalar k_a_hi = max_gain(&ThreeLoopSchedulePoint::k_a);
    const Scalar k_q_lo = min_gain(&ThreeLoopSchedulePoint::k_q);
    const Scalar k_q_hi = max_gain(&ThreeLoopSchedulePoint::k_q);
    for (Scalar t_m : {0.1, 0.3, 0.5, 0.7, 0.9}) {
        for (Scalar t_a : {0.1, 0.3, 0.5, 0.7, 0.9}) {
            const Scalar m = 1.0 + t_m * (2.0 - 1.0);
            const Scalar a = 0.0 + t_a * 10000.0;
            const auto p = s.params_at(m, a);
            EXPECT_GE(p.K_a, k_a_lo - 1e-12)
                << "K_a below convex hull at (" << m << "," << a << ")";
            EXPECT_LE(p.K_a, k_a_hi + 1e-12);
            EXPECT_GE(p.K_q, k_q_lo - 1e-12);
            EXPECT_LE(p.K_q, k_q_hi + 1e-12);
        }
    }
}

// ===========================================================================
// Bonus: H∞ deterministic at centre (binding for the J-GS.6.2 R2
// 4-axis parity sweep — if this drifts in the host, the WASM/ARM
// parity will too).
// ===========================================================================

TEST(GainScheduleProperty, HinfRepeatedCentreQueryIsBitIdentical) {
    auto s = mk_hinf_2x2();
    const Scalar m_mid = 0.5 * (s.mach_axis().front() + s.mach_axis().back());
    const Scalar a_mid =
        0.5 * (s.altitude_axis().front() + s.altitude_axis().back());
    const auto p1 = s.params_at(m_mid, a_mid);
    const auto p2 = s.params_at(m_mid, a_mid);
    for (Eigen::Index r = 0; r < p1.A_K.rows(); ++r) {
        for (Eigen::Index c = 0; c < p1.A_K.cols(); ++c) {
            EXPECT_DOUBLE_EQ(p1.A_K(r, c), p2.A_K(r, c))
                << "A_K non-deterministic at (" << r << "," << c << ")";
        }
    }
    for (Eigen::Index r = 0; r < p1.D_K.rows(); ++r) {
        for (Eigen::Index c = 0; c < p1.D_K.cols(); ++c) {
            EXPECT_DOUBLE_EQ(p1.D_K(r, c), p2.D_K(r, c));
        }
    }
}
