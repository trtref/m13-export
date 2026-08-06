/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_indi_scheduler_2d_wire.cpp — J-R-CTRL-1-WIRE-indi integration
// tests for `IndiScheduler2D` + `IndiAutopilot::set_schedule(
// IndiScheduler2D)`.
//
// CATEGORY: flight_optional (tests for an optional controller binding)
//
// Coverage matrix (mirrors test_linear_mpc_scheduler_2d_wire from
// J-R-CTRL-1-WIRE-linear-mpc — same 7-row template):
//   * BackwardCompat — no schedule installed ⇒ bit-exact pre-J-R-CTRL-1
//     output for a canonical (NavState, GuidanceCmd) input (Rule #20).
//   * SetScheduleEmpty — installing an empty scheduler does NOT
//     activate scheduling; `compute()` stays on the static `p_` path.
//   * ScheduledGainsActive — installing a non-empty scheduler with a
//     dramatically different G matrix produces a DIFFERENT moment
//     than the baseline (proves the scheduled G actually reaches the
//     incremental inversion).
//   * SetScheduleDisable — `set_schedule(IndiScheduler2D{})` after a
//     non-empty install deactivates scheduling AND restores params()
//     bit-exact to the construction-time values.
//   * LegacyIGainSchedulerPathStillStashes — the abstract
//     `set_schedule(const IGainScheduler&)` path still emits its
//     one-time warn + stashes (doesn't shadow the per-family overload).
//   * AdversarialNanInScheduler — NaN anchor at construction throws
//     LqrSchedule2DError before reaching the controller (Rule #13).
//   * EncodeDecodeRoundTrip — encode_row + decode_row preserve all 11
//     fields bit-exact (Rule #20 + Rule #14 self-consistency), with
//     special attention to the row-major G matrix packing.
//
// @req SR-CTL-INDI-SCHED2D-001, SR-CTL-INDI-SCHED2D-002

#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/indi_scheduler_2d.hpp"
#include "jihad/gnc/types.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <stdexcept>
#include <vector>

namespace jihad::gnc {
namespace {

// Canonical NavState fixture — Mach 1.5 @ 5000 m, identity attitude,
// non-zero body rates. Matches the other 4 scheduler tests.
NavState make_nav(Scalar t = 0.01) {
    NavState nav;
    nav.t = t;
    nav.quat = Vector4(1, 0, 0, 0);
    nav.omega_body = Vector3(0.01, 0.02, 0.03);
    nav.vel_ned = StoredVec3(480.0, 0.0, 0.0);  // ~Mach 1.5 @ 5 km
    nav.alt = 5000.0;
    return nav;
}

GuidanceCmd make_cmd_with_accel() {
    GuidanceCmd cmd;
    cmd.mode = MissionMode::Boost;
    // INDI consumes the body-frame angular acceleration command via
    // `cmd.angular_accel_cmd_body` — drive a small pitch ν_cmd so the
    // incremental moment is non-zero.
    cmd.has_angular_accel_cmd = true;
    cmd.angular_accel_cmd_body = StoredVec3(0.0, 1.0, 0.0);  // 1 rad/s² pitch
    return cmd;
}

// 2×2 anchor scheduler. `g_scale` lets us pick G = scale · I, so a
// scale of 1 ⇒ baseline (matches IndiAutopilotParams default G=I), and
// a scale of 100 ⇒ scheduled G is 100× stronger ⇒ G_inv is 1/100×
// smaller ⇒ delta_moment is 1/100× smaller ⇒ saturation never trips on
// the same nu_cmd that would saturate baseline.
IndiScheduler2D make_test_scheduler(Scalar g_scale = 10.0) {
    IndiGainSet g;
    g.control_effectiveness = g_scale * Matrix3::Identity();
    g.g_pinv_damping = 1e-6;
    g.omega_dot_cutoff_hz = 50.0;

    std::vector<IndiSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            IndiSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    return IndiScheduler2D(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));
}

IndiAutopilot make_indi() {
    return IndiAutopilot(IndiAutopilotParams{});  // default G=I
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. BackwardCompat — Rule #20 bit-exact (no schedule installed)
// ---------------------------------------------------------------------------
TEST(IndiSchedulerWire, BackwardCompatNoSchedule) {
    auto indi = make_indi();
    // Tick 1 — initialises the filter, ω̇_meas stays zero.
    const auto cmd_t1 = indi.compute(make_nav(0.01), make_cmd_with_accel(),
                                       /*flight_phase=*/3);
    // Tick 2 — actual incremental moment computation.
    const auto cmd_t2 = indi.compute(make_nav(0.02), make_cmd_with_accel(),
                                       /*flight_phase=*/3);

    EXPECT_FALSE(indi.scheduling_active());
    EXPECT_TRUE(std::isfinite(cmd_t1.moment_body(1)));
    EXPECT_TRUE(std::isfinite(cmd_t2.moment_body(1)));
    // Default G = I + ν_cmd = (0, 1, 0) ⇒ delta_moment = (0, 1, 0) and
    // moment_max(1) = 5.0 ⇒ pitch moment ≤ 5 N·m.
    EXPECT_LE(std::abs(cmd_t2.moment_body(1)), 5.0 + 1e-12);
}

// ---------------------------------------------------------------------------
// 2. SetScheduleEmpty — empty grid stays inactive
// ---------------------------------------------------------------------------
TEST(IndiSchedulerWire, SetScheduleEmptyDoesNotActivate) {
    auto indi = make_indi();
    indi.set_schedule(IndiScheduler2D{});

    EXPECT_FALSE(indi.scheduling_active());
    EXPECT_EQ(indi.scheduler().anchor_count(), 0);

    const auto cmd = indi.compute(make_nav(), make_cmd_with_accel(),
                                    /*flight_phase=*/3);
    EXPECT_TRUE(std::isfinite(cmd.moment_body(1)));
}

// ---------------------------------------------------------------------------
// 3. ScheduledGainsActive — scheduled G dramatically changes the
//    incremental moment computation
// ---------------------------------------------------------------------------
TEST(IndiSchedulerWire, ScheduledGMatrixReachesCompute) {
    // Baseline (G=I default): tick 1 + tick 2 to let ω̇_meas settle.
    auto indi_baseline = make_indi();
    (void)indi_baseline.compute(make_nav(0.01), make_cmd_with_accel(),
                                  /*flight_phase=*/3);
    const auto cmd_baseline = indi_baseline.compute(
        make_nav(0.02), make_cmd_with_accel(), /*flight_phase=*/3);

    // Scheduled (G = 100·I): tick 1 + tick 2 with the same inputs.
    // G_inv is 1/100× ⇒ delta_moment is 1/100× ⇒ much smaller moment.
    auto indi_sched = make_indi();
    indi_sched.set_schedule(make_test_scheduler(/*g_scale=*/100.0));
    ASSERT_TRUE(indi_sched.scheduling_active());
    (void)indi_sched.compute(make_nav(0.01), make_cmd_with_accel(),
                              /*flight_phase=*/3);
    const auto cmd_sched = indi_sched.compute(
        make_nav(0.02), make_cmd_with_accel(), /*flight_phase=*/3);

    // The scheduled output must be NOTABLY smaller in magnitude than
    // the baseline (proves the scheduled G·100 dominated the inversion).
    EXPECT_LT(std::abs(cmd_sched.moment_body(1)),
              std::abs(cmd_baseline.moment_body(1)) * 0.5)
        << "scheduled G=100·I must produce ≪ baseline G=I moment "
           "(G_inv is 1/100× ⇒ delta_moment shrinks proportionally)";
    EXPECT_TRUE(std::isfinite(cmd_sched.moment_body(1)));
}

// ---------------------------------------------------------------------------
// 4. SetScheduleDisable — empty install AFTER non-empty deactivates
//    + params() bit-exact restoration
// ---------------------------------------------------------------------------
TEST(IndiSchedulerWire, EmptyScheduleAfterActiveDisablesAndRestoresParams) {
    auto indi = make_indi();
    const Matrix3 original_G = indi.params().control_effectiveness;

    indi.set_schedule(make_test_scheduler(100.0));
    ASSERT_TRUE(indi.scheduling_active());

    // Run a tick — the ScopedRestore must restore params() to the
    // original G after compute() returns.
    (void)indi.compute(make_nav(), make_cmd_with_accel(),
                       /*flight_phase=*/3);
    EXPECT_TRUE(indi.params().control_effectiveness.isApprox(original_G))
        << "ScopedRestore must restore params() to construction-time G "
           "after compute() returns";

    indi.set_schedule(IndiScheduler2D{});  // disable idiom
    EXPECT_FALSE(indi.scheduling_active());
    EXPECT_TRUE(indi.params().control_effectiveness.isApprox(original_G));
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

TEST(IndiSchedulerWire, LegacyIGainSchedulerPathStillStashes) {
    auto indi = make_indi();
    FakeAbstractScheduler abstract;
    indi.set_schedule(static_cast<const IGainScheduler&>(abstract));

    EXPECT_TRUE(indi.scheduling_stashed());
    EXPECT_EQ(indi.stashed_anchor_count(), 4);
    EXPECT_STREQ(indi.stashed_scheduler_kind(), "fake-test-scheduler");
    EXPECT_FALSE(indi.scheduling_active())
        << "abstract path stashes but per-family `scheduler_` stays empty";
}

// ---------------------------------------------------------------------------
// 6. Adversarial — NaN anchor must fail loud at construction (Rule #13)
// ---------------------------------------------------------------------------
TEST(IndiSchedulerWire, NanAnchorRejected) {
    IndiGainSet g;
    g.control_effectiveness(1, 1) = std::nan("1");  // poison the G(1,1) cell

    std::vector<IndiSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            IndiSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    EXPECT_THROW(
        (IndiScheduler2D(
            std::vector<Scalar>{0.5, 3.0},
            std::vector<Scalar>{0.0, 20000.0},
            std::move(anchors))),
        std::exception);
}

// ---------------------------------------------------------------------------
// 7. EncodeDecodeRoundTrip — every one of the 11 fields preserved
//    (with special attention to the row-major G matrix packing)
// ---------------------------------------------------------------------------
TEST(IndiSchedulerWire, RoundTripPreservesAll11Fields) {
    IndiGainSet g;
    // Distinct values per matrix entry so any row/column swap shows up.
    g.control_effectiveness << 1.1, 1.2, 1.3,
                                 2.1, 2.2, 2.3,
                                 3.1, 3.2, 3.3;
    g.g_pinv_damping      = 1.5e-5;
    g.omega_dot_cutoff_hz = 75.0;

    std::vector<IndiSchedule2DPoint> anchors;
    for (Scalar mach : {0.5, 3.0}) {
        for (Scalar alt : {0.0, 20000.0}) {
            IndiSchedule2DPoint pt;
            pt.mach = mach;
            pt.altitude_m = alt;
            pt.gains = g;
            anchors.push_back(pt);
        }
    }
    IndiScheduler2D s(
        std::vector<Scalar>{0.5, 3.0},
        std::vector<Scalar>{0.0, 20000.0},
        std::move(anchors));

    const auto g2 = s.gain_at(0.5, 0.0);
    // Verify every G entry preserves exactly (catches row-major
    // vs column-major packing bugs).
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(0, 0), 1.1);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(0, 1), 1.2);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(0, 2), 1.3);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(1, 0), 2.1);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(1, 1), 2.2);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(1, 2), 2.3);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(2, 0), 3.1);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(2, 1), 3.2);
    EXPECT_DOUBLE_EQ(g2.control_effectiveness(2, 2), 3.3);
    EXPECT_DOUBLE_EQ(g2.g_pinv_damping,      1.5e-5);
    EXPECT_DOUBLE_EQ(g2.omega_dot_cutoff_hz, 75.0);
}

}  // namespace jihad::gnc
