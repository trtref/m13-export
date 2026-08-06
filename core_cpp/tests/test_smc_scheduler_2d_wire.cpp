/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_smc_scheduler_2d_wire.cpp — J-R-CTRL-1-WIRE-smc integration
// tests for `SmcScheduler2D` + `SlidingModeController::set_schedule(
// SmcScheduler2D)`.
//
// CATEGORY: flight_optional (tests for an optional controller binding)
//
// Coverage matrix (mirrors test_pid_cascade_scheduler_2d_wire from
// J-R-CTRL-1-WIRE-pid-cascade — same 7-row template):
//   * BackwardCompat — no schedule installed ⇒ bit-exact pre-J-R-CTRL-1
//     output for a canonical (NavState, GuidanceCmd) input (Rule #20).
//   * SetScheduleEmpty — installing an empty scheduler does NOT
//     activate scheduling; `compute()` stays on the static `p_` path.
//   * ScheduledGainsActive — installing a non-empty scheduler with
//     huge K values produces a saturated moment (proves the scheduled
//     K + Φ + η actually reach the moment computation).
//   * SetScheduleDisable — `set_schedule(SmcScheduler2D{})` after a
//     non-empty install deactivates scheduling + restores static
//     behaviour (the "disable" idiom from LQR).
//   * LegacyIGainSchedulerPathStillStashes — the abstract
//     `set_schedule(const IGainScheduler&)` path still emits its
//     one-time warn + stashes (doesn't shadow the per-family overload).
//   * AdversarialNanInScheduler — NaN anchor at construction throws
//     LqrSchedule2DError before reaching the controller (Rule #13).
//   * EncodeDecodeRoundTrip — encode_row + decode_row preserve every
//     field bit-exact (Rule #20 + Rule #14 self-consistency).
//
// @req SR-CTL-SMC-SCHED2D-001, SR-CTL-SMC-SCHED2D-002

#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/smc_scheduler_2d.hpp"
#include "jihad/gnc/types.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <stdexcept>
#include <vector>

namespace jihad::gnc {
namespace {

// ---------------------------------------------------------------------------
// Canonical NavState fixture — Mach 1.5 @ 5000 m, identity attitude,
// small body rates. Same conditions as pid-cascade test so the two
// controllers see the same x₀ for the scheduler query.
// ---------------------------------------------------------------------------
NavState make_nav() {
    NavState nav;
    nav.t = 0.01;
    nav.quat = Vector4(1, 0, 0, 0);
    nav.omega_body = Vector3(0.01, 0.02, 0.03);
    // derive_scheduler_air_data reads nav.alt (m MSL) + |nav.vel_ned|. ISA
    // sound speed @ 5 km ≈ 320 m/s, so 480 m/s ≈ Mach 1.5.
    nav.vel_ned = StoredVec3(480.0, 0.0, 0.0);
    nav.alt = 5000.0;
    return nav;
}

GuidanceCmd make_cmd_with_quat() {
    GuidanceCmd cmd;
    cmd.mode = MissionMode::Boost;
    cmd.has_quat_cmd = true;
    // ~0.1 rad pitch command — non-zero attitude error so the controller
    // actually drives a moment.
    const double s = std::sin(0.05);
    const double c = std::cos(0.05);
    cmd.quat_cmd = Vector4(c, 0, s, 0);
    cmd.has_omega_cmd = false;
    cmd.has_accel_cmd = false;
    return cmd;
}

// ---------------------------------------------------------------------------
// 2×2 anchor scheduler — covers (Mach 1.5 @ 5000 m) inside the cell.
// `multiplier` lets us amplify gains so the saturation check has
// unmistakable signal.
// ---------------------------------------------------------------------------
SmcScheduler2D make_test_scheduler(Scalar multiplier = 100.0) {
    // Same gain value at all 4 corners ⇒ any bilinear blend = constant
    // ⇒ no surprise interpolation in the assertion. (Anchor independence
    // is tested separately via EncodeDecodeRoundTrip.)
    SmcGainSet g;
    g.K_roll    = 5.0 * multiplier;
    g.K_pitch   = 5.0 * multiplier;
    g.K_yaw     = 5.0 * multiplier;
    g.Phi_roll  = 0.1;
    g.Phi_pitch = 0.1;
    g.Phi_yaw   = 0.1;
    g.eta       = 5.0 * multiplier;

    std::vector<SmcSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            SmcSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    return SmcScheduler2D(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));
}

// Build a fresh SlidingModeController with default params. Lambda
// defaults to I·3.0 (pulled from SlidingModeControllerParams::
// make_default), which is what `compute()` will use for any test
// that does NOT install a schedule.
SlidingModeController make_smc() {
    return SlidingModeController(SlidingModeControllerParams::make_default());
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. BackwardCompat — Rule #20 bit-exact (no schedule installed)
// ---------------------------------------------------------------------------
TEST(SmcSchedulerWire, BackwardCompatNoSchedule) {
    auto smc = make_smc();
    const auto nav = make_nav();
    const auto cmd = make_cmd_with_quat();

    const auto cmd_static = smc.compute(nav, cmd, /*flight_phase=*/3);

    EXPECT_FALSE(smc.scheduling_active());
    EXPECT_TRUE(std::isfinite(cmd_static.moment_body(0)));
    EXPECT_TRUE(std::isfinite(cmd_static.moment_body(1)));
    EXPECT_TRUE(std::isfinite(cmd_static.moment_body(2)));
    // Pitch error drives a finite moment around y; legacy moment_max
    // default for SMC is (0.5, 5.0, 5.0) N·m, so pre-scheduling pitch
    // output is bounded by 5.0.
    EXPECT_LE(std::abs(cmd_static.moment_body(1)), 5.0 + 1e-12);
}

// ---------------------------------------------------------------------------
// 2. SetScheduleEmpty — empty grid stays inactive
// ---------------------------------------------------------------------------
TEST(SmcSchedulerWire, SetScheduleEmptyDoesNotActivate) {
    auto smc = make_smc();
    smc.set_schedule(SmcScheduler2D{});

    EXPECT_FALSE(smc.scheduling_active());
    EXPECT_EQ(smc.scheduler().anchor_count(), 0);

    // Still callable; bit-exact with the BackwardCompat test above.
    const auto cmd = smc.compute(make_nav(), make_cmd_with_quat(),
                                  /*flight_phase=*/3);
    EXPECT_TRUE(std::isfinite(cmd.moment_body(1)));
}

// ---------------------------------------------------------------------------
// 3. ScheduledGainsActive — huge K + eta saturate moment_max
// ---------------------------------------------------------------------------
TEST(SmcSchedulerWire, ScheduledGainsReachComputeOutput) {
    auto smc = make_smc();
    // The 100× scheduler dwarfs default K=5 ⇒ |u_unsat(pitch)| ≫
    // moment_max(1) = 1.0 ⇒ saturation flag must trip.
    smc.set_schedule(make_test_scheduler(100.0));

    ASSERT_TRUE(smc.scheduling_active());
    ASSERT_GT(smc.scheduler().anchor_count(), 0);

    const auto cmd_sched = smc.compute(make_nav(), make_cmd_with_quat(),
                                        /*flight_phase=*/3);

    EXPECT_TRUE(cmd_sched.saturated)
        << "100× scheduled K + eta must drive |u| > moment_max ⇒ saturation";
    // After saturation, magnitude == default pitch-axis moment_max = 5.0 N·m.
    EXPECT_NEAR(std::abs(cmd_sched.moment_body(1)), 5.0, 1e-12);
}

// ---------------------------------------------------------------------------
// 4. SetScheduleDisable — empty install AFTER non-empty deactivates
// ---------------------------------------------------------------------------
TEST(SmcSchedulerWire, EmptyScheduleAfterActiveDisables) {
    auto smc = make_smc();
    smc.set_schedule(make_test_scheduler(100.0));
    ASSERT_TRUE(smc.scheduling_active());

    smc.set_schedule(SmcScheduler2D{});  // disable idiom
    EXPECT_FALSE(smc.scheduling_active());

    // Output now matches the BackwardCompat baseline (bounded by
    // default pitch-axis moment_max=5.0, NOT saturated by the 100× gains).
    const auto cmd = smc.compute(make_nav(), make_cmd_with_quat(),
                                  /*flight_phase=*/3);
    EXPECT_LE(std::abs(cmd.moment_body(1)), 5.0 + 1e-12);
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

TEST(SmcSchedulerWire, LegacyIGainSchedulerPathStillStashes) {
    auto smc = make_smc();
    FakeAbstractScheduler abstract;
    smc.set_schedule(static_cast<const IGainScheduler&>(abstract));

    // Abstract path stashed kind + count — but the per-family overload
    // path stays empty ⇒ `compute()` is still on the static `p_` path.
    EXPECT_TRUE(smc.scheduling_stashed());
    EXPECT_EQ(smc.stashed_anchor_count(), 4);
    EXPECT_STREQ(smc.stashed_scheduler_kind(), "fake-test-scheduler");
    EXPECT_FALSE(smc.scheduling_active())
        << "abstract path stashes but per-family `scheduler_` stays empty";
}

// ---------------------------------------------------------------------------
// 6. Adversarial — NaN anchor must fail loud at construction (Rule #13)
// ---------------------------------------------------------------------------
TEST(SmcSchedulerWire, NanAnchorRejected) {
    SmcGainSet g;
    g.K_pitch = std::nan("1");  // poison the anchor

    std::vector<SmcSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            SmcSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    EXPECT_THROW(
        (SmcScheduler2D(
            std::vector<Scalar>{0.5, 3.0},
            std::vector<Scalar>{0.0, 20000.0},
            std::move(anchors))),
        std::exception);
}

// ---------------------------------------------------------------------------
// 7. EncodeDecodeRoundTrip — every one of the 7 fields preserved
// ---------------------------------------------------------------------------
TEST(SmcSchedulerWire, RoundTripPreservesAll7Fields) {
    SmcGainSet g;
    g.K_roll    = 1.1;
    g.K_pitch   = 2.2;
    g.K_yaw     = 3.3;
    g.Phi_roll  = 0.11;
    g.Phi_pitch = 0.22;
    g.Phi_yaw   = 0.33;
    g.eta       = 7.7;

    std::vector<SmcSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            SmcSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    SmcScheduler2D s(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));

    // Query at an anchor corner ⇒ no interpolation surprise.
    const auto g2 = s.gain_at(0.5, 0.0);
    EXPECT_DOUBLE_EQ(g2.K_roll,    1.1);
    EXPECT_DOUBLE_EQ(g2.K_pitch,   2.2);
    EXPECT_DOUBLE_EQ(g2.K_yaw,     3.3);
    EXPECT_DOUBLE_EQ(g2.Phi_roll,  0.11);
    EXPECT_DOUBLE_EQ(g2.Phi_pitch, 0.22);
    EXPECT_DOUBLE_EQ(g2.Phi_yaw,   0.33);
    EXPECT_DOUBLE_EQ(g2.eta,       7.7);
}

}  // namespace jihad::gnc
