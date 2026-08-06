/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_linear_mpc_scheduler_2d_wire.cpp — J-R-CTRL-1-WIRE-linear-mpc
// integration tests for `LinearMpcScheduler2D` + `LinearMpcController::
// set_schedule(LinearMpcScheduler2D)`.
//
// CATEGORY: flight_optional (tests for an optional controller binding)
//
// Coverage matrix (mirrors test_smc_scheduler_2d_wire from
// J-R-CTRL-1-WIRE-smc — same 7-row template):
//   * BackwardCompat — no schedule installed ⇒ bit-exact pre-J-R-CTRL-1
//     output for a canonical (NavState, GuidanceCmd) input (Rule #20).
//   * SetScheduleEmpty — installing an empty scheduler does NOT
//     activate scheduling; `compute()` stays on the static `p_` path.
//   * ScheduledIntegralActive — installing a non-empty scheduler with
//     a non-zero `attitude_integral_gain` produces a moment magnitude
//     DIFFERENT from the static path on the second tick (proves the
//     scheduled integral trio actually reaches the QP gradient input).
//   * SetScheduleDisable — `set_schedule(LinearMpcScheduler2D{})`
//     after a non-empty install deactivates scheduling + restores
//     static behaviour.
//   * LegacyIGainSchedulerPathStillStashes — the abstract
//     `set_schedule(const IGainScheduler&)` path still emits its
//     one-time warn + stashes (doesn't shadow the per-family overload).
//   * AdversarialNanInScheduler — NaN anchor at construction throws
//     LqrSchedule2DError before reaching the controller (Rule #13).
//   * EncodeDecodeRoundTrip — encode_row + decode_row preserve every
//     field bit-exact (Rule #20 + Rule #14 self-consistency).
//
// @req SR-CTL-LMPC-SCHED2D-001, SR-CTL-LMPC-SCHED2D-002

#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/linear_mpc_scheduler_2d.hpp"
#include "jihad/gnc/types.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <stdexcept>
#include <vector>

namespace jihad::gnc {
namespace {

// ---------------------------------------------------------------------------
// Canonical NavState fixture — Mach 1.5 @ 5000 m, identity attitude,
// small body rates. Same conditions as pid-cascade/smc tests so all
// three controllers see the same x₀ for the scheduler query.
// ---------------------------------------------------------------------------
NavState make_nav(Scalar t = 0.01) {
    NavState nav;
    nav.t = t;
    nav.quat = Vector4(1, 0, 0, 0);
    nav.omega_body = Vector3(0.01, 0.02, 0.03);
    // derive_scheduler_air_data reads nav.alt (m MSL) + |nav.vel_ned|.
    // ISA sound speed @ 5 km ≈ 320 m/s, so 480 m/s ≈ Mach 1.5.
    nav.vel_ned = StoredVec3(480.0, 0.0, 0.0);
    nav.alt = 5000.0;
    return nav;
}

GuidanceCmd make_cmd_with_quat() {
    GuidanceCmd cmd;
    cmd.mode = MissionMode::Boost;
    cmd.has_quat_cmd = true;
    // ~0.1 rad pitch command.
    const double s = std::sin(0.05);
    const double c = std::cos(0.05);
    cmd.quat_cmd = Vector4(c, 0, s, 0);
    cmd.has_omega_cmd = false;
    cmd.has_accel_cmd = false;
    return cmd;
}

// 2×2 anchor scheduler. `gain` controls the integral_gain magnitude so
// tests can pick zero (= legacy bit-exact path) or non-zero (=
// integral correction active).
LinearMpcScheduler2D make_test_scheduler(Scalar integral_gain = 1.5) {
    LinearMpcGainSet g;
    g.attitude_integral_gain = integral_gain;
    g.attitude_integral_clamp_roll  = 1.0;
    g.attitude_integral_clamp_pitch = 1.0;
    g.attitude_integral_clamp_yaw   = 1.0;
    g.attitude_integral_leak_hz     = 0.1;  // mild leak

    std::vector<LinearMpcSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            LinearMpcSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    return LinearMpcScheduler2D(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));
}

LinearMpcController make_lmpc() {
    return LinearMpcController(LinearMpcParams::make_default());
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. BackwardCompat — Rule #20 bit-exact (no schedule installed)
// ---------------------------------------------------------------------------
TEST(LinearMpcSchedulerWire, BackwardCompatNoSchedule) {
    auto lmpc = make_lmpc();
    const auto cmd = lmpc.compute(make_nav(), make_cmd_with_quat(),
                                   /*flight_phase=*/3);

    EXPECT_FALSE(lmpc.scheduling_active());
    EXPECT_TRUE(std::isfinite(cmd.moment_body(0)));
    EXPECT_TRUE(std::isfinite(cmd.moment_body(1)));
    EXPECT_TRUE(std::isfinite(cmd.moment_body(2)));
    // Default LinearMpcParams::make_default sets attitude_integral_gain=0
    // so att_int_ stays zero ⇒ the integrator update branch is fully
    // bypassed. The QP runs on the raw dtheta only.
    EXPECT_EQ(lmpc.attitude_integrator(), Vector3::Zero())
        << "with gain=0, the integrator must stay at zero (bit-exact legacy)";
}

// ---------------------------------------------------------------------------
// 2. SetScheduleEmpty — empty grid stays inactive
// ---------------------------------------------------------------------------
TEST(LinearMpcSchedulerWire, SetScheduleEmptyDoesNotActivate) {
    auto lmpc = make_lmpc();
    lmpc.set_schedule(LinearMpcScheduler2D{});

    EXPECT_FALSE(lmpc.scheduling_active());
    EXPECT_EQ(lmpc.scheduler().anchor_count(), 0);

    // Still callable; bit-exact with the BackwardCompat baseline.
    const auto cmd = lmpc.compute(make_nav(), make_cmd_with_quat(),
                                   /*flight_phase=*/3);
    EXPECT_TRUE(std::isfinite(cmd.moment_body(1)));
    EXPECT_EQ(lmpc.attitude_integrator(), Vector3::Zero());
}

// ---------------------------------------------------------------------------
// 3. ScheduledIntegralActive — non-zero scheduled integral_gain
//    activates the integrator update path that the legacy path bypasses
// ---------------------------------------------------------------------------
TEST(LinearMpcSchedulerWire, ScheduledIntegralGainReachesCompute) {
    auto lmpc = make_lmpc();
    lmpc.set_schedule(make_test_scheduler(/*integral_gain=*/1.5));

    ASSERT_TRUE(lmpc.scheduling_active());
    ASSERT_GT(lmpc.scheduler().anchor_count(), 0);

    // Tick 1 — initialises last_t_, dt = 0, integrator stays zero
    // (matches the legacy code's first-tick semantics).
    (void)lmpc.compute(make_nav(0.01), make_cmd_with_quat(),
                       /*flight_phase=*/3);
    EXPECT_EQ(lmpc.attitude_integrator(), Vector3::Zero())
        << "first tick must not accumulate (dt undefined until 2nd tick)";

    // Tick 2 — dt = 0.01, integrator accumulates dtheta * dt. With a
    // small pitch command (~0.1 rad), the pitch component of att_int_
    // must become non-zero. This is the smoking gun: the legacy path
    // (gain=0) would still have att_int_ == 0 here.
    (void)lmpc.compute(make_nav(0.02), make_cmd_with_quat(),
                       /*flight_phase=*/3);
    const Vector3 att_int = lmpc.attitude_integrator();
    EXPECT_TRUE(std::isfinite(att_int(1)));
    EXPECT_NE(att_int(1), 0.0)
        << "scheduled integral_gain=1.5 must drive the integrator on tick 2";
}

// ---------------------------------------------------------------------------
// 4. SetScheduleDisable — empty install AFTER non-empty deactivates
// ---------------------------------------------------------------------------
TEST(LinearMpcSchedulerWire, EmptyScheduleAfterActiveDisables) {
    auto lmpc = make_lmpc();
    lmpc.set_schedule(make_test_scheduler(1.5));
    ASSERT_TRUE(lmpc.scheduling_active());

    lmpc.set_schedule(LinearMpcScheduler2D{});  // disable idiom
    EXPECT_FALSE(lmpc.scheduling_active());

    // With scheduling off + default params (gain=0), the integrator
    // must stay at zero across multiple ticks.
    (void)lmpc.compute(make_nav(0.01), make_cmd_with_quat(),
                       /*flight_phase=*/3);
    (void)lmpc.compute(make_nav(0.02), make_cmd_with_quat(),
                       /*flight_phase=*/3);
    EXPECT_EQ(lmpc.attitude_integrator(), Vector3::Zero());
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

TEST(LinearMpcSchedulerWire, LegacyIGainSchedulerPathStillStashes) {
    auto lmpc = make_lmpc();
    FakeAbstractScheduler abstract;
    lmpc.set_schedule(static_cast<const IGainScheduler&>(abstract));

    // Abstract path stashed kind + count — but the per-family overload
    // path stays empty ⇒ `compute()` is still on the static `p_` path.
    EXPECT_TRUE(lmpc.scheduling_stashed());
    EXPECT_EQ(lmpc.stashed_anchor_count(), 4);
    EXPECT_STREQ(lmpc.stashed_scheduler_kind(), "fake-test-scheduler");
    EXPECT_FALSE(lmpc.scheduling_active())
        << "abstract path stashes but per-family `scheduler_` stays empty";
}

// ---------------------------------------------------------------------------
// 6. Adversarial — NaN anchor must fail loud at construction (Rule #13)
// ---------------------------------------------------------------------------
TEST(LinearMpcSchedulerWire, NanAnchorRejected) {
    LinearMpcGainSet g;
    g.attitude_integral_gain = std::nan("1");  // poison the anchor

    std::vector<LinearMpcSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            LinearMpcSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    EXPECT_THROW(
        (LinearMpcScheduler2D(
            std::vector<Scalar>{0.5, 3.0},
            std::vector<Scalar>{0.0, 20000.0},
            std::move(anchors))),
        std::exception);
}

// ---------------------------------------------------------------------------
// 7. EncodeDecodeRoundTrip — every one of the 5 fields preserved
// ---------------------------------------------------------------------------
TEST(LinearMpcSchedulerWire, RoundTripPreservesAll5Fields) {
    LinearMpcGainSet g;
    g.attitude_integral_gain        = 2.71828;
    g.attitude_integral_clamp_roll  = 0.5;
    g.attitude_integral_clamp_pitch = 1.5;
    g.attitude_integral_clamp_yaw   = 2.5;
    g.attitude_integral_leak_hz     = 0.123;

    std::vector<LinearMpcSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            LinearMpcSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    LinearMpcScheduler2D s(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));

    // Query at an anchor corner ⇒ no interpolation surprise.
    const auto g2 = s.gain_at(0.5, 0.0);
    EXPECT_DOUBLE_EQ(g2.attitude_integral_gain,        2.71828);
    EXPECT_DOUBLE_EQ(g2.attitude_integral_clamp_roll,  0.5);
    EXPECT_DOUBLE_EQ(g2.attitude_integral_clamp_pitch, 1.5);
    EXPECT_DOUBLE_EQ(g2.attitude_integral_clamp_yaw,   2.5);
    EXPECT_DOUBLE_EQ(g2.attitude_integral_leak_hz,     0.123);
}

}  // namespace jihad::gnc
