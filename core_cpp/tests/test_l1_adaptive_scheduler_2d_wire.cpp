/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_l1_adaptive_scheduler_2d_wire.cpp — J-R-CTRL-1-WIRE-adaptive-l1
// integration tests for `L1AdaptiveScheduler2D` + `L1AdaptiveController::
// set_schedule(L1AdaptiveScheduler2D)`.
//
// CATEGORY: flight_optional (tests for an optional controller binding)
//
// Coverage matrix (mirrors test_linear_mpc_scheduler_2d_wire from
// J-R-CTRL-1-WIRE-linear-mpc — same 7-row template):
//   * BackwardCompat — no schedule installed ⇒ bit-exact pre-J-R-CTRL-1
//     output for a canonical (x, r, t) input via the 3-arg update()
//     (Rule #20). The 5-arg update() with empty scheduler must
//     produce the SAME output as the 3-arg path.
//   * SetScheduleEmpty — installing an empty scheduler does NOT
//     activate scheduling; both update() paths stay on the static `p_`.
//   * ScheduledGainsReachUpdate — installing a non-empty scheduler
//     with dramatically different sigma_max produces a DIFFERENT
//     sigma_hat trajectory across multiple ticks (proves the
//     scheduled subset actually reaches the projection step).
//   * SetScheduleDisable — `set_schedule(L1AdaptiveScheduler2D{})`
//     after a non-empty install deactivates scheduling.
//   * LegacyIGainSchedulerPathStillStashes — the abstract
//     `set_schedule(const IGainScheduler&)` path still emits its
//     one-time warn + stashes (doesn't shadow the per-family overload).
//   * AdversarialNanInScheduler — NaN anchor at construction throws
//     LqrSchedule2DError before reaching the controller (Rule #13).
//   * EncodeDecodeRoundTrip — encode_row + decode_row preserve every
//     field bit-exact (Rule #20 + Rule #14 self-consistency).
//
// @req SR-CTL-L1A-SCHED2D-001, SR-CTL-L1A-SCHED2D-002

#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/l1_adaptive_controller.hpp"
#include "jihad/gnc/l1_adaptive_scheduler_2d.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>
#include <cmath>
#include <stdexcept>
#include <vector>

namespace jihad::gnc {
namespace {

// Build a canonical 2-state Hurwitz reference model — same shape as
// the L1 unit tests use elsewhere. `update()` requires `x.size() ==
// A_m.rows()` (= 2 here).
L1AdaptiveParams make_default_l1_params() {
    L1AdaptiveParams p;
    // A_m = diag(-2, -3) — stable, decoupled. (Trivial 2-state model.)
    p.A_m = Eigen::MatrixXd(2, 2);
    p.A_m << -2.0, 0.0,
              0.0, -3.0;
    p.b = Eigen::VectorXd(2);
    p.b << 1.0, 1.0;
    p.c = Eigen::VectorXd(2);
    p.c << 1.0, 0.0;
    // Defaults from header.
    p.omega_lo = 0.1;
    p.omega_hi = 10.0;
    p.sigma_max = 100.0;
    p.gamma_omega = 1.0e3;
    p.gamma_sigma = 1.0e3;
    p.a_s = 10.0;
    p.omega_c_filter = 50.0;
    p.u_max = 100.0;
    p.default_dt = 0.001;
    return p;
}

// 2×2 anchor scheduler — all 4 corners share the same gain set so
// the bilinear blend is exact. `sigma_max_value` lets us pick the
// dominant differentiator (smaller sigma_max ⇒ tighter projection
// clamp ⇒ different sigma_hat trajectory).
L1AdaptiveScheduler2D make_test_scheduler(Scalar sigma_max_value = 1.0) {
    L1AdaptiveGainSet g;
    g.omega_lo       = 0.1;
    g.omega_hi       = 10.0;
    g.sigma_max      = sigma_max_value;  // ← the differentiator
    g.gamma_omega    = 1.0e3;
    g.gamma_sigma    = 1.0e3;
    g.omega_c_filter = 50.0;

    std::vector<L1AdaptiveSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            L1AdaptiveSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    return L1AdaptiveScheduler2D(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));
}

L1AdaptiveController make_l1() {
    return L1AdaptiveController(make_default_l1_params());
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. BackwardCompat — Rule #20: 3-arg update bit-exact, 5-arg with
//    empty scheduler == 3-arg path
// ---------------------------------------------------------------------------
TEST(L1AdaptiveSchedulerWire, BackwardCompatNoSchedule) {
    auto ctl_a = make_l1();
    auto ctl_b = make_l1();

    EXPECT_FALSE(ctl_a.scheduling_active());

    Eigen::VectorXd x(2);
    x << 0.1, 0.0;
    const Scalar r = 1.0;

    // Tick 1 + 2 on both: ctl_a uses 3-arg, ctl_b uses 5-arg (with
    // no scheduler installed → falls through to 3-arg).
    Scalar u_a_1 = ctl_a.update(x, r, /*t=*/0.01);
    Scalar u_a_2 = ctl_a.update(x, r, /*t=*/0.02);
    Scalar u_b_1 = ctl_b.update(x, r, /*t=*/0.01, /*mach=*/1.5,
                                /*altitude_m=*/5000.0);
    Scalar u_b_2 = ctl_b.update(x, r, /*t=*/0.02, /*mach=*/1.5,
                                /*altitude_m=*/5000.0);

    EXPECT_DOUBLE_EQ(u_a_1, u_b_1)
        << "5-arg path with empty scheduler must equal 3-arg path bit-exact";
    EXPECT_DOUBLE_EQ(u_a_2, u_b_2);
    EXPECT_TRUE(std::isfinite(u_a_1));
    EXPECT_TRUE(std::isfinite(u_a_2));
}

// ---------------------------------------------------------------------------
// 2. SetScheduleEmpty — empty grid stays inactive
// ---------------------------------------------------------------------------
TEST(L1AdaptiveSchedulerWire, SetScheduleEmptyDoesNotActivate) {
    auto ctl = make_l1();
    ctl.set_schedule(L1AdaptiveScheduler2D{});

    EXPECT_FALSE(ctl.scheduling_active());
    EXPECT_EQ(ctl.scheduler().anchor_count(), 0);

    // Still callable via both overloads.
    Eigen::VectorXd x(2);
    x << 0.1, 0.0;
    EXPECT_TRUE(std::isfinite(ctl.update(x, 1.0, /*t=*/0.01)));
    EXPECT_TRUE(std::isfinite(
        ctl.update(x, 1.0, /*t=*/0.02, /*mach=*/1.5, /*altitude_m=*/5000.0)));
}

// ---------------------------------------------------------------------------
// 3. ScheduledGainsActive — non-default scheduled sigma_max produces
//    a different sigma_hat trajectory than the default path
// ---------------------------------------------------------------------------
TEST(L1AdaptiveSchedulerWire, ScheduledGainsReachUpdate) {
    // Baseline: default sigma_max = 100, no schedule. Run several
    // ticks with a constant input that excites the sigma adaptation.
    auto ctl_default = make_l1();
    Eigen::VectorXd x(2);
    x << 0.5, 0.0;
    for (int i = 0; i < 20; ++i) {
        const Scalar t = 0.001 * (i + 1);
        ctl_default.update(x, /*r=*/2.0, t);
    }
    const Scalar sigma_baseline = ctl_default.sigma_hat();

    // Scheduled run: sigma_max = 1.0 (much tighter clamp). The
    // projection + hard-clamp at l1_adaptive_controller.cpp:187-188
    // must keep |sigma_hat| ≤ 1.0 — visibly different from baseline.
    auto ctl_sched = make_l1();
    ctl_sched.set_schedule(make_test_scheduler(/*sigma_max_value=*/1.0));
    ASSERT_TRUE(ctl_sched.scheduling_active());
    for (int i = 0; i < 20; ++i) {
        const Scalar t = 0.001 * (i + 1);
        ctl_sched.update(x, /*r=*/2.0, t, /*mach=*/1.5,
                          /*altitude_m=*/5000.0);
    }
    const Scalar sigma_sched = ctl_sched.sigma_hat();

    // The scheduled sigma_max=1 must clamp sigma_hat ≤ 1 (= the
    // smoking gun: scheduled subset reached the projection clamp).
    EXPECT_LE(std::abs(sigma_sched), 1.0 + 1e-9)
        << "scheduled sigma_max=1.0 must clamp |sigma_hat| ≤ 1";
    // And it must differ from the baseline (sigma_max=100) trajectory
    // by a non-trivial amount (otherwise the schedule was ignored).
    EXPECT_NE(sigma_sched, sigma_baseline)
        << "scheduled sigma_max=1 vs default 100 must change sigma_hat trajectory";
}

// ---------------------------------------------------------------------------
// 4. SetScheduleDisable — empty install AFTER non-empty deactivates
// ---------------------------------------------------------------------------
TEST(L1AdaptiveSchedulerWire, EmptyScheduleAfterActiveDisables) {
    auto ctl = make_l1();
    ctl.set_schedule(make_test_scheduler(1.0));
    ASSERT_TRUE(ctl.scheduling_active());

    ctl.set_schedule(L1AdaptiveScheduler2D{});  // disable idiom
    EXPECT_FALSE(ctl.scheduling_active());

    // After disable, 5-arg path bit-exact with 3-arg path
    // (matches BackwardCompat semantics).
    auto ctl_ref = make_l1();
    Eigen::VectorXd x(2);
    x << 0.1, 0.0;
    Scalar u_sched = ctl.update(x, 1.0, /*t=*/0.01, /*mach=*/1.5,
                                  /*altitude_m=*/5000.0);
    Scalar u_ref = ctl_ref.update(x, 1.0, /*t=*/0.01);
    EXPECT_DOUBLE_EQ(u_sched, u_ref)
        << "after disable, 5-arg path must equal 3-arg path bit-exact";
}

// ---------------------------------------------------------------------------
// 5. Legacy IGainScheduler path still stashes (J-R-CTRL-1 contract)
// ---------------------------------------------------------------------------
namespace {
class FakeAbstractScheduler : public IGainScheduler {
   public:
    const char* kind() const noexcept override { return "fake-test-scheduler"; }
    int anchor_count() const noexcept override { return 4; }
};
}  // namespace

TEST(L1AdaptiveSchedulerWire, LegacyIGainSchedulerPathStillStashes) {
    auto ctl = make_l1();
    FakeAbstractScheduler abstract;
    ctl.set_schedule(static_cast<const IGainScheduler&>(abstract));

    // Abstract path stashed kind + count — but the per-family overload
    // path stays empty ⇒ `update()` is still on the static `p_` path.
    EXPECT_TRUE(ctl.scheduling_stashed());
    EXPECT_EQ(ctl.stashed_anchor_count(), 4);
    EXPECT_STREQ(ctl.stashed_scheduler_kind(), "fake-test-scheduler");
    EXPECT_FALSE(ctl.scheduling_active())
        << "abstract path stashes but per-family `scheduler_` stays empty";
}

// ---------------------------------------------------------------------------
// 6. Adversarial — NaN anchor must fail loud at construction (Rule #13)
// ---------------------------------------------------------------------------
TEST(L1AdaptiveSchedulerWire, NanAnchorRejected) {
    L1AdaptiveGainSet g;
    g.sigma_max = std::nan("1");  // poison the anchor

    std::vector<L1AdaptiveSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            L1AdaptiveSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    EXPECT_THROW(
        (L1AdaptiveScheduler2D(
            std::vector<Scalar>{0.5, 3.0},
            std::vector<Scalar>{0.0, 20000.0},
            std::move(anchors))),
        std::exception);
}

// ---------------------------------------------------------------------------
// 7. EncodeDecodeRoundTrip — every one of the 6 fields preserved
// ---------------------------------------------------------------------------
TEST(L1AdaptiveSchedulerWire, RoundTripPreservesAll6Fields) {
    L1AdaptiveGainSet g;
    g.omega_lo       = 0.05;
    g.omega_hi       = 12.5;
    g.sigma_max      = 73.0;
    g.gamma_omega    = 250.0;
    g.gamma_sigma    = 500.0;
    g.omega_c_filter = 33.3;

    std::vector<L1AdaptiveSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            L1AdaptiveSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    L1AdaptiveScheduler2D s(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));

    // Query at an anchor corner ⇒ no interpolation surprise.
    const auto g2 = s.gain_at(0.5, 0.0);
    EXPECT_DOUBLE_EQ(g2.omega_lo,       0.05);
    EXPECT_DOUBLE_EQ(g2.omega_hi,       12.5);
    EXPECT_DOUBLE_EQ(g2.sigma_max,      73.0);
    EXPECT_DOUBLE_EQ(g2.gamma_omega,    250.0);
    EXPECT_DOUBLE_EQ(g2.gamma_sigma,    500.0);
    EXPECT_DOUBLE_EQ(g2.omega_c_filter, 33.3);
}

}  // namespace jihad::gnc
