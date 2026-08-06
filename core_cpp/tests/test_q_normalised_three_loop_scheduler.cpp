/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::QNormalisedThreeLoopScheduler
// (J-GS.5.2-CRUISE-FOLLOWUP H2 POC).
//
// The 8 tests below demonstrate the q-normalisation property:
//   1. ConstructValid2x2 — noexcept factory accepts a sensible grid.
//   2. ParamsAtRecoversAnchorWhenQMatches — if anchor's k_a* = K_a · q_design,
//      params_at(mach, alt, q_design) recovers the original K_a (the
//      round-trip property).
//   3. ParamsAtScalesInverselyWithQ — at fixed (mach, alt), doubling q
//      halves K_a (the run-time invariant).
//   4. ParamsAtZeroQClamps — q=0 (launch pad) is clamped to q_floor
//      (1 Pa) rather than diverging — Rule #12 adversarial guard.
//   5. BilinearInterpOfQFactors — q-invariant factors interpolate as
//      expected; q-divide is applied AFTER the blend.
//   6. NegativeQRejected — q<0 is unphysical and fail-stops via
//      JIHAD_ASSERT (Rule #12).
//   7. NaNQueryArgsFailStop — NaN mach / altitude / q all fail-stop
//      (matches the classical scheduler's contract).
//   8. NullOutputReturnsError — noexcept factory returns LqrError::NullOutput
//      on out=nullptr (Rule #23 — same error semantics as the classical
//      `try_from_points`).
//
// @req SR-CTL-Q-NORMALISED-SCHED-001

#include <gtest/gtest.h>

#include "jihad/common/types.hpp"
#include "jihad/gnc/lqr_error.hpp"
#include "jihad/gnc/q_normalised_three_loop_scheduler.hpp"
#include "jihad/gnc/three_loop_autopilot_params.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::LqrError;
using jihad::gnc::QNormalisedThreeLoopAnchor;
using jihad::gnc::QNormalisedThreeLoopScheduler;
using jihad::gnc::ThreeLoopAutopilotParams;

namespace {

// Build a q-normalised anchor. The caller supplies the PHYSICAL gains
// `(K_a, K_q, K_d, K_roll)` and `q_design_pa`; this helper multiplies
// them by `q_design_pa` to land the q-invariant storage form. This
// makes the test intent explicit (we always reason in physical gains
// + a chosen design point, never in raw `k*` numbers).
QNormalisedThreeLoopAnchor mk_anchor(Scalar mach, Scalar altitude_m,
                                      Scalar k_a_physical,
                                      Scalar k_q_physical,
                                      Scalar k_d_physical,
                                      Scalar k_roll_physical,
                                      Scalar q_design_pa) {
    QNormalisedThreeLoopAnchor a;
    a.mach = mach;
    a.altitude_m = altitude_m;
    a.k_a_star    = k_a_physical    * q_design_pa;
    a.k_q_star    = k_q_physical    * q_design_pa;
    a.k_d_star    = k_d_physical    * q_design_pa;
    a.k_roll_star = k_roll_physical * q_design_pa;
    // moment_max_star stores the PHYSICAL fin authority at this design
    // point (NOT multiplied by q_design). Unlike the four gains, it is
    // bilinearly interpolated without q-division at query time because
    // M_max = q·S·d·|Cm_δ|·δ_max scales WITH q, not inversely.
    a.moment_max_star = Vector3{Scalar{0.5},
                                 Scalar{5.0},
                                 Scalar{5.0}};
    return a;
}

// 2×2 grid suitable for the bilinear tests. All four anchors share the
// SAME `q_design_pa = 50000 Pa` (Mach 0.7 sea-level cruise condition)
// so the "recovers anchor when q matches" test has a single
// well-defined reference q.
QNormalisedThreeLoopScheduler make_2x2_scheduler() {
    constexpr Scalar q_design_pa = Scalar{50000.0};
    std::vector<Scalar> mach{0.5, 1.5};
    std::vector<Scalar> alt{0.0, 10000.0};
    std::vector<QNormalisedThreeLoopAnchor> anchors;
    anchors.reserve(4);
    // row-major: (i_mach, i_alt) = (0,0), (0,1), (1,0), (1,1)
    anchors.push_back(mk_anchor(0.5,     0.0, 10.0, 20.0, 30.0, 40.0,
                                  q_design_pa));
    anchors.push_back(mk_anchor(0.5, 10000.0, 11.0, 21.0, 31.0, 41.0,
                                  q_design_pa));
    anchors.push_back(mk_anchor(1.5,     0.0, 20.0, 40.0, 60.0, 80.0,
                                  q_design_pa));
    anchors.push_back(mk_anchor(1.5, 10000.0, 21.0, 41.0, 61.0, 81.0,
                                  q_design_pa));
    QNormalisedThreeLoopScheduler s;
    EXPECT_EQ(
        QNormalisedThreeLoopScheduler::try_from_points(
            std::move(mach), std::move(alt), std::move(anchors), &s),
        LqrError::Ok);
    return s;
}

}  // namespace

// ===========================================================================
// 1. Construction — valid 2×2 grid via the noexcept factory
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, ConstructValid2x2) {
    auto s = make_2x2_scheduler();
    EXPECT_EQ(s.mach_count(), 2);
    EXPECT_EQ(s.altitude_count(), 2);
    EXPECT_EQ(s.anchors().size(), 4u);
    EXPECT_FALSE(s.empty());
}

// ===========================================================================
// 2. Round-trip — params_at recovers the physical gain at q_design.
//
// This is the defining property of q-normalisation: storing
// `k_a* = K_a · q_design` and querying with `q_dynamic_pa = q_design`
// must recover the original `K_a` exactly (modulo bilinear blend on
// the off-anchor case — at the anchor itself it's bit-exact).
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, ParamsAtRecoversAnchorWhenQMatches) {
    auto s = make_2x2_scheduler();
    constexpr Scalar q_design_pa = Scalar{50000.0};

    // At anchor (mach=0.5, alt=0), original physical gains are
    // (K_a, K_q, K_d, K_roll) = (10, 20, 30, 40).
    auto p00 = s.params_at(0.5, 0.0, q_design_pa);
    EXPECT_DOUBLE_EQ(p00.K_a, 10.0);
    EXPECT_DOUBLE_EQ(p00.K_q, 20.0);
    EXPECT_DOUBLE_EQ(p00.K_d, 30.0);
    EXPECT_DOUBLE_EQ(p00.K_roll, 40.0);
    // moment_max storage matches the (0.5, 5.0, 5.0) physical defaults.
    EXPECT_DOUBLE_EQ(p00.moment_max[0], 0.5);
    EXPECT_DOUBLE_EQ(p00.moment_max[1], 5.0);
    EXPECT_DOUBLE_EQ(p00.moment_max[2], 5.0);

    // Anchor (mach=1.5, alt=10000): (20, 40, 60, 80) → at q_design they
    // recover the doubled corner.
    auto p11 = s.params_at(1.5, 10000.0, q_design_pa);
    EXPECT_DOUBLE_EQ(p11.K_a, 21.0);
    EXPECT_DOUBLE_EQ(p11.K_q, 41.0);
    EXPECT_DOUBLE_EQ(p11.K_d, 61.0);
    EXPECT_DOUBLE_EQ(p11.K_roll, 81.0);
}

// ===========================================================================
// 3. Q-scaling — at fixed (mach, alt), K scales as 1/q.
//
// This is the runtime invariant the scheduler is engineered to enforce:
// if the operator measures `q = 2·q_design`, the effective gain must be
// `K_design / 2`. This is what flattens the schedule across the cruise
// envelope (Lipschitz reduction projected ~50× in the design doc).
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, ParamsAtScalesInverselyWithQ) {
    auto s = make_2x2_scheduler();
    constexpr Scalar q_design_pa = Scalar{50000.0};

    // Query at the (0.5, 0) anchor at q_design → K_a = 10.
    auto p_design = s.params_at(0.5, 0.0, q_design_pa);
    EXPECT_DOUBLE_EQ(p_design.K_a, 10.0);

    // Same anchor at 2·q_design → K_a should halve (10 → 5).
    auto p_double = s.params_at(0.5, 0.0, Scalar{2.0} * q_design_pa);
    EXPECT_DOUBLE_EQ(p_double.K_a, 5.0);
    EXPECT_DOUBLE_EQ(p_double.K_q, 10.0);
    EXPECT_DOUBLE_EQ(p_double.K_d, 15.0);
    EXPECT_DOUBLE_EQ(p_double.K_roll, 20.0);

    // Same anchor at q_design/2 → K_a should double (10 → 20).
    auto p_half = s.params_at(0.5, 0.0, q_design_pa / Scalar{2.0});
    EXPECT_DOUBLE_EQ(p_half.K_a, 20.0);
    EXPECT_DOUBLE_EQ(p_half.K_q, 40.0);
    EXPECT_DOUBLE_EQ(p_half.K_d, 60.0);
    EXPECT_DOUBLE_EQ(p_half.K_roll, 80.0);

    // moment_max does NOT scale with q — it stays at the design-point
    // physical authority (bilinear interpolation, no q-division).
    EXPECT_DOUBLE_EQ(p_half.moment_max[1], 5.0);  // unchanged: physical cap
}

// ===========================================================================
// 4. Adversarial: q = 0 (launch pad) is clamped to q_floor = 1 Pa.
//
// The classical scheduler would divide by zero here. The q-normalised
// scheduler must clamp safely (Rule #12) so the launch-pad query
// returns large-but-finite gains rather than Inf or NaN. Asserting
// the EXACT clamp value documents the contract (`kQFloorPa = 1.0 Pa`
// in the .cpp file).
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, ParamsAtZeroQClamps) {
    auto s = make_2x2_scheduler();
    constexpr Scalar q_design_pa = Scalar{50000.0};

    // q = 0 → clamped to q_floor = 1 Pa.
    // At anchor (0.5, 0), k_a* = 10 * 50000 = 5e5.
    // Effective K_a = k_a* / 1 = 5e5.
    auto p_zero = s.params_at(0.5, 0.0, Scalar{0});
    EXPECT_TRUE(std::isfinite(p_zero.K_a));
    EXPECT_TRUE(std::isfinite(p_zero.K_q));
    EXPECT_TRUE(std::isfinite(p_zero.K_d));
    EXPECT_TRUE(std::isfinite(p_zero.K_roll));
    EXPECT_DOUBLE_EQ(p_zero.K_a, Scalar{10.0} * q_design_pa);
    EXPECT_DOUBLE_EQ(p_zero.K_q, Scalar{20.0} * q_design_pa);
    EXPECT_DOUBLE_EQ(p_zero.K_d, Scalar{30.0} * q_design_pa);

    // Same for q = 0.5 Pa (below the 1-Pa floor) — must round up.
    auto p_subfloor = s.params_at(0.5, 0.0, Scalar{0.5});
    EXPECT_DOUBLE_EQ(p_subfloor.K_a, Scalar{10.0} * q_design_pa);

    // At exactly q = 1 Pa the floor is a no-op.
    auto p_at_floor = s.params_at(0.5, 0.0, Scalar{1.0});
    EXPECT_DOUBLE_EQ(p_at_floor.K_a, Scalar{10.0} * q_design_pa);
}

// ===========================================================================
// 5. Bilinear interpolation operates on the q-invariant factors.
//
// Off-anchor queries: the centre of the 2×2 grid at q_design should
// give the average of the four corners' PHYSICAL gains, because the
// blend happens in `k*` space and then divides by q_design. This is
// the property the design doc § "Backward compatibility" notes is
// bit-exact only at design q.
//
// Centre query at (mach=1.0, alt=5000, q=q_design):
//   k_a* corners: 5e5, 5.5e5, 1e6, 1.05e6 (= 10/11/20/21 × 50000)
//   k_a*  centre = 0.25·(5+5.5+10+10.5)·1e5 = 7.75e5
//   K_a   = 7.75e5 / 50000 = 15.5
// Matches the classical scheduler's centre-average property exactly.
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, BilinearInterpOfQFactors) {
    auto s = make_2x2_scheduler();
    constexpr Scalar q_design_pa = Scalar{50000.0};

    auto p_centre = s.params_at(1.0, 5000.0, q_design_pa);
    EXPECT_NEAR(p_centre.K_a, 15.5, 1e-9);
    EXPECT_NEAR(p_centre.K_q, 30.5, 1e-9);
    EXPECT_NEAR(p_centre.K_d, 45.5, 1e-9);
    EXPECT_NEAR(p_centre.K_roll, 60.5, 1e-9);

    // Same centre query at 2·q_design → all gains halve (linear in 1/q
    // AFTER the bilinear blend in k*).
    auto p_centre_2q = s.params_at(1.0, 5000.0,
                                    Scalar{2.0} * q_design_pa);
    EXPECT_NEAR(p_centre_2q.K_a, 7.75, 1e-9);
    EXPECT_NEAR(p_centre_2q.K_q, 15.25, 1e-9);

    // Edge query: (mach=0.5, alt=5000) — alpha_alt = 0.5, alpha_mach = 0
    // → interpolates along the alt axis only.
    //   k_a* (0.5, 0)     = 5e5
    //   k_a* (0.5, 10000) = 5.5e5
    //   k_a* edge centre  = 5.25e5
    //   K_a               = 5.25e5 / 50000 = 10.5
    auto p_edge = s.params_at(0.5, 5000.0, q_design_pa);
    EXPECT_NEAR(p_edge.K_a, 10.5, 1e-9);
}

// ===========================================================================
// 6. Adversarial: q < 0 is unphysical and fail-stops.
//
// Rule #12 adversarial — negative dynamic pressure is impossible
// (q = ½ρV² ≥ 0 by construction). JIHAD_ASSERT routes through
// std::invalid_argument on the host exceptions build.
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, NegativeQRejected) {
    auto s = make_2x2_scheduler();
    EXPECT_THROW(s.params_at(1.0, 5000.0, Scalar{-1.0}),
                  std::invalid_argument);
    EXPECT_THROW(s.params_at(1.0, 5000.0, Scalar{-1e-9}),
                  std::invalid_argument);
}

// ===========================================================================
// 7. Adversarial: NaN/Inf on any query argument fail-stops.
//
// Matches the classical scheduler's contract (test_three_loop_scheduler
// NaNMachQueryFailStops / InfMachQueryFailStops): a NaN here is
// upstream sensor poisoning, not a recoverable runtime condition.
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, NaNQueryArgsFailStop) {
    auto s = make_2x2_scheduler();
    constexpr Scalar nan_v = std::numeric_limits<Scalar>::quiet_NaN();
    constexpr Scalar inf_v = std::numeric_limits<Scalar>::infinity();

    // NaN mach
    EXPECT_THROW(s.params_at(nan_v, 5000.0, 50000.0),
                  std::invalid_argument);
    // NaN altitude
    EXPECT_THROW(s.params_at(1.0, nan_v, 50000.0),
                  std::invalid_argument);
    // NaN q
    EXPECT_THROW(s.params_at(1.0, 5000.0, nan_v),
                  std::invalid_argument);
    // +Inf q
    EXPECT_THROW(s.params_at(1.0, 5000.0, inf_v),
                  std::invalid_argument);
    // -Inf q (also negative, but doubly rejected)
    EXPECT_THROW(s.params_at(1.0, 5000.0, -inf_v),
                  std::invalid_argument);
}

// ===========================================================================
// 8. Noexcept factory — null output returns LqrError::NullOutput.
//
// Rule #23 — identical error semantics to the classical
// ThreeLoopScheduler::try_from_points. Also covers ScheduleEmpty
// + NonFiniteAnchor branches for completeness.
// ===========================================================================

TEST(QNormalisedThreeLoopScheduler, NullOutputReturnsError) {
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    std::vector<QNormalisedThreeLoopAnchor> anchors{
        mk_anchor(1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 50000.0)};
    EXPECT_EQ(QNormalisedThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors),
                  nullptr),
              LqrError::NullOutput);
}

TEST(QNormalisedThreeLoopScheduler, EmptyMachAxisReturnsScheduleEmpty) {
    std::vector<Scalar> mach;
    std::vector<Scalar> alt{0.0};
    std::vector<QNormalisedThreeLoopAnchor> anchors;
    QNormalisedThreeLoopScheduler s;
    EXPECT_EQ(QNormalisedThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::ScheduleEmpty);
}

TEST(QNormalisedThreeLoopScheduler, NonFiniteAnchorReturnsError) {
    constexpr Scalar nan_v = std::numeric_limits<Scalar>::quiet_NaN();
    std::vector<Scalar> mach{1.0};
    std::vector<Scalar> alt{0.0};
    QNormalisedThreeLoopAnchor bad =
        mk_anchor(1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 50000.0);
    bad.k_a_star = nan_v;  // poison after construction
    std::vector<QNormalisedThreeLoopAnchor> anchors{bad};
    QNormalisedThreeLoopScheduler s;
    EXPECT_EQ(QNormalisedThreeLoopScheduler::try_from_points(
                  std::move(mach), std::move(alt), std::move(anchors), &s),
              LqrError::NonFiniteAnchor);
}
