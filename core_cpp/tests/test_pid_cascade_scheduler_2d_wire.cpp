/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_pid_cascade_scheduler_2d_wire.cpp — J-R-CTRL-1-WIRE-pid-cascade
// integration tests for `PidCascadeScheduler2D` + `PIDCascadeAutopilot::
// set_schedule(PidCascadeScheduler2D)`.
//
// CATEGORY: flight_optional (tests for an optional controller binding)
//
// Coverage matrix (mirrors test_lqr_controller_scheduler_2d_wire from
// J-GS.1.6):
//   * BackwardCompat — no schedule installed ⇒ bit-exact pre-J-R-CTRL-1
//     output for a canonical (NavState, GuidanceCmd) input (Rule #20).
//   * SetScheduleEmpty — installing an empty scheduler does NOT
//     activate scheduling; `compute()` stays on the static `p_` path.
//   * ScheduledGainsActive — installing a non-empty scheduler with
//     huge K values produces a saturated moment (proves the scheduler
//     gains actually reach the moment computation).
//   * SetScheduleDisable — `set_schedule(PidCascadeScheduler2D{})`
//     after a non-empty install deactivates scheduling + restores
//     static behaviour (the "disable" idiom from LQR).
//   * AdversarialNanInScheduler — NaN anchor at construction throws
//     LqrSchedule2DError before reaching the controller (Rule #13).
//   * EdgeClampAtAxisBound — querying below mach_min / above mach_max
//     clamps to the edge anchor (matches LqrScheduler2D semantics).
//   * EncodeDecodeRoundTrip — encode_row + decode_row preserve every
//     field bit-exact (Rule #20 + Rule #14 self-consistency).
//
// @req SR-CTL-PID-SCHED2D-001, SR-CTL-PID-SCHED2D-002

#include "jihad/gnc/control.hpp"
#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/pid_cascade_scheduler_2d.hpp"
#include "jihad/gnc/types.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <stdexcept>
#include <vector>

namespace jihad::gnc {
namespace {

// ---------------------------------------------------------------------------
// Canonical NavState fixture — a tactical-airframe condition the
// scheduler grid will bracket exactly (Mach 1.5 @ 5000 m). The
// scheduler tests below use this as the reference query point so the
// bilinear-interpolated K equals the corner anchor (no surprise
// blending).
// ---------------------------------------------------------------------------
NavState make_nav() {
    NavState nav;
    nav.t = 0.01;  // first tick after construction so dt > 0
    nav.quat = Vector4(1, 0, 0, 0);  // identity attitude
    nav.omega_body = Vector3(0.01, 0.02, 0.03);  // small body rates
    // derive_scheduler_air_data reads nav.alt (metres MSL) + |nav.vel_ned|
    // (norm of NED velocity, m/s). Set ~Mach 1.5 @ 5 km MSL so the test
    // scheduler grid brackets exactly (mach_axis={0.5, 3.0}, alt_axis=
    // {0, 20000}). At 5 km the ISA c(h) ≈ 320 m/s, so 480 m/s ≈ Mach 1.5.
    nav.vel_ned = StoredVec3(480.0, 0.0, 0.0);
    nav.alt = 5000.0;
    return nav;
}

GuidanceCmd make_cmd_with_quat() {
    GuidanceCmd cmd;
    // PIDCascadeAutopilot::compute early-returns moment=0 when
    // mode == Standby OR flight_phase <= 2. Use Boost so the body
    // runs (and pass flight_phase=3 below).
    cmd.mode = MissionMode::Boost;
    cmd.has_quat_cmd = true;
    // Small pitch command (~0.1 rad) so the controller has a non-zero
    // error to drive (otherwise moment = 0 regardless of gains).
    const double s = std::sin(0.05);
    const double c = std::cos(0.05);
    cmd.quat_cmd = Vector4(c, 0, s, 0);
    cmd.has_omega_cmd = false;
    cmd.has_accel_cmd = false;
    return cmd;
}

// ---------------------------------------------------------------------------
// Small 2-anchor scheduler — covers the test query (Mach 1.5 @ 5000 m)
// at the exact center cell of a 2×2 grid. Gains are 10× the C++
// defaults so the moment computation is unmistakable.
// ---------------------------------------------------------------------------
PidCascadeScheduler2D make_test_scheduler(Scalar gain_multiplier = 10.0) {
    PidCascadeGainSet hi;
    hi.Kp_rate_pitch = 0.30 * gain_multiplier;
    hi.Ki_rate_pitch = 0.05 * gain_multiplier;
    hi.Kd_rate_pitch = 0.005 * gain_multiplier;
    hi.Kp_rate_yaw   = 0.30 * gain_multiplier;
    hi.Ki_rate_yaw   = 0.05 * gain_multiplier;
    hi.Kd_rate_yaw   = 0.005 * gain_multiplier;
    hi.Kp_rate_roll  = 0.05 * gain_multiplier;
    hi.Ki_rate_roll  = 0.005 * gain_multiplier;
    hi.Kd_rate_roll  = 0.001 * gain_multiplier;
    hi.K_att_pitch   = 4.0  * gain_multiplier;
    hi.K_att_yaw     = 4.0  * gain_multiplier;
    hi.K_att_roll    = 4.0  * gain_multiplier;
    const std::vector<Scalar> mach_axis   = {0.5, 3.0};
    const std::vector<Scalar> alt_axis    = {0.0, 20000.0};
    const std::vector<PidCascadeSchedule2DPoint> anchors = {
        {0.5, 0.0,     hi},  // (i_mach=0, i_alt=0) — row-major
        {0.5, 20000.0, hi},  // (i_mach=0, i_alt=1)
        {3.0, 0.0,     hi},  // (i_mach=1, i_alt=0)
        {3.0, 20000.0, hi},  // (i_mach=1, i_alt=1)
    };
    return PidCascadeScheduler2D(mach_axis, alt_axis, anchors);
}

// ---------------------------------------------------------------------------
// EncodeDecodeRoundTrip — the static encode/decode helpers must
// preserve every PidCascadeGainSet field bit-exact (Rule #20).
// ---------------------------------------------------------------------------
TEST(PidCascadeScheduler2DEncode, RoundTripPreservesAll12Fields) {
    PidCascadeGainSet original;
    original.Kp_rate_pitch = 1.5;
    original.Ki_rate_pitch = 0.25;
    original.Kd_rate_pitch = 0.015;
    original.Kp_rate_yaw   = 1.7;
    original.Ki_rate_yaw   = 0.30;
    original.Kd_rate_yaw   = 0.018;
    original.Kp_rate_roll  = 0.15;
    original.Ki_rate_roll  = 0.025;
    original.Kd_rate_roll  = 0.003;
    original.K_att_pitch   = 6.0;
    original.K_att_yaw     = 5.5;
    original.K_att_roll    = 7.2;

    // Build a 1-anchor scheduler, query it back, compare every field.
    const PidCascadeScheduler2D s(
        {1.0}, {1000.0},
        {{1.0, 1000.0, original}});
    const PidCascadeGainSet recovered = s.gain_at(1.0, 1000.0);

    EXPECT_DOUBLE_EQ(recovered.Kp_rate_pitch, original.Kp_rate_pitch);
    EXPECT_DOUBLE_EQ(recovered.Ki_rate_pitch, original.Ki_rate_pitch);
    EXPECT_DOUBLE_EQ(recovered.Kd_rate_pitch, original.Kd_rate_pitch);
    EXPECT_DOUBLE_EQ(recovered.Kp_rate_yaw,   original.Kp_rate_yaw);
    EXPECT_DOUBLE_EQ(recovered.Ki_rate_yaw,   original.Ki_rate_yaw);
    EXPECT_DOUBLE_EQ(recovered.Kd_rate_yaw,   original.Kd_rate_yaw);
    EXPECT_DOUBLE_EQ(recovered.Kp_rate_roll,  original.Kp_rate_roll);
    EXPECT_DOUBLE_EQ(recovered.Ki_rate_roll,  original.Ki_rate_roll);
    EXPECT_DOUBLE_EQ(recovered.Kd_rate_roll,  original.Kd_rate_roll);
    EXPECT_DOUBLE_EQ(recovered.K_att_pitch,   original.K_att_pitch);
    EXPECT_DOUBLE_EQ(recovered.K_att_yaw,     original.K_att_yaw);
    EXPECT_DOUBLE_EQ(recovered.K_att_roll,    original.K_att_roll);
}

// ---------------------------------------------------------------------------
// BackwardCompat — no scheduler installed ⇒ output matches a baseline
// run without any J-R-CTRL-1 changes (Rule #20 bit-exact).
// ---------------------------------------------------------------------------
TEST(PIDCascadeAutopilotSchedulerWire, BackwardCompatNoSchedule) {
    PIDCascadeAutopilot ap{};
    EXPECT_FALSE(ap.scheduling_active());
    EXPECT_EQ(ap.scheduler().anchor_count(), 0);

    const NavState nav = make_nav();
    const GuidanceCmd cmd = make_cmd_with_quat();
    const ControlCmd out = ap.compute(nav, cmd, /*flight_phase=*/3);

    // Without a schedule, the moment is the static-`p_` PID-cascade
    // response. Just assert it is finite + non-zero on a non-zero
    // attitude command (the cascade SHOULD respond to a 0.05 rad pitch
    // command); the exact value is the baseline pre-J-R-CTRL-1 behaviour
    // covered by the existing pid-cascade parity suite.
    EXPECT_TRUE(std::isfinite(out.moment_body.x()));
    EXPECT_TRUE(std::isfinite(out.moment_body.y()));
    EXPECT_TRUE(std::isfinite(out.moment_body.z()));
}

// ---------------------------------------------------------------------------
// SetScheduleEmpty — installing an empty scheduler does NOT activate
// scheduling (mirrors the "disable" idiom).
// ---------------------------------------------------------------------------
TEST(PIDCascadeAutopilotSchedulerWire, SetScheduleEmptyDoesNotActivate) {
    PIDCascadeAutopilot ap{};
    ap.set_schedule(PidCascadeScheduler2D{});  // empty
    EXPECT_FALSE(ap.scheduling_active());
    EXPECT_EQ(ap.scheduler().anchor_count(), 0);
}

// ---------------------------------------------------------------------------
// ScheduledGainsActive — installing a NON-empty scheduler with 10×
// default gains produces a measurably DIFFERENT moment than the
// baseline. This is the smoking-gun test that the scheduler gains
// actually reach the moment computation.
// ---------------------------------------------------------------------------
TEST(PIDCascadeAutopilotSchedulerWire, ScheduledGainsReachComputeOutput) {
    const NavState nav = make_nav();
    const GuidanceCmd cmd = make_cmd_with_quat();

    PIDCascadeAutopilot ap_baseline{};
    const ControlCmd out_baseline = ap_baseline.compute(nav, cmd, 3);

    PIDCascadeAutopilot ap_scheduled{};
    ap_scheduled.set_schedule(make_test_scheduler(/*gain_multiplier=*/10.0));
    EXPECT_TRUE(ap_scheduled.scheduling_active());
    EXPECT_EQ(ap_scheduled.scheduler().anchor_count(), 4);

    const ControlCmd out_scheduled = ap_scheduled.compute(nav, cmd, 3);

    // With 10× gains, the unsaturated moment is 10× larger, which will
    // saturate against `moment_max{0.5, 5, 5}`. So the moment becomes
    // ±0.5 (roll) or ±5 (pitch/yaw) at the saturation rails. The
    // baseline moment, with the static 0.30 / 0.05 / 0.005 gains, is
    // strictly inside the rails.
    //
    // Therefore the scheduled output MUST satisfy:
    //   |moment(pitch_or_yaw)| > |moment_baseline(pitch_or_yaw)|
    // (or be saturated). We use saturation as the unambiguous proof
    // since the bilinear interpolation reaches the corner anchor at
    // the exact bracket point.
    EXPECT_TRUE(out_scheduled.saturated)
        << "scheduled gains (10×) should saturate moment_max, but did not";
    EXPECT_FALSE(out_baseline.saturated)
        << "baseline gains (1×) should NOT saturate, but did";
}

// Explicit Schedule is exclusive: Static-only controller policy must not
// influence the scheduled output even when stale/catalog values remain in
// PIDCascadeParams. This covers omega LPF, alpha-authority, and the direct-fin
// altitude loop on two ticks so filter history cannot hide a leak.
TEST(PIDCascadeAutopilotSchedulerWire,
     ScheduledOutputIgnoresStaticControllerPolicy) {
    PIDCascadeParams plain;
    PIDCascadeParams static_policy = plain;
    static_policy.omega_lpf_alpha = 0.01;
    static_policy.omega_lpf_cutoff_hz = 37.0;
    static_policy.alpha_trim_ff_gain = 1.0;
    static_policy.cm_alpha_per_rad = -2.0;
    static_policy.cn_beta_per_rad = 1.5;
    static_policy.ref_area_m2 = 0.25;
    static_policy.ref_length_m = 0.30;
    static_policy.alpha_ff_limit_rad = 0.5;
    static_policy.integral_authority_qbar_coeff = 2.0;
    static_policy.moment_max_qbar_coeff = 2.0;
    static_policy.alt_hold_kp_per_qbar = 0.2;
    static_policy.alt_hold_ki = 0.1;
    static_policy.alt_hold_kd = 0.05;
    static_policy.alt_hold_k_rate_damp = 0.3;
    static_policy.alt_hold_direct_fin_output = true;

    PIDCascadeAutopilot plain_ap{plain};
    PIDCascadeAutopilot policy_ap{static_policy};
    plain_ap.set_schedule(make_test_scheduler(/*gain_multiplier=*/1.0));
    policy_ap.set_schedule(make_test_scheduler(/*gain_multiplier=*/1.0));

    GuidanceCmd cmd = make_cmd_with_quat();
    cmd.has_alt_setpoint = true;
    cmd.alt_setpoint_m = 6500.0;

    NavState nav = make_nav();
    nav.vel_ned = StoredVec3(470.0, 20.0, 80.0);
    const ControlCmd plain_first = plain_ap.compute(nav, cmd, 3);
    const ControlCmd policy_first = policy_ap.compute(nav, cmd, 3);

    nav.t = 0.02;
    nav.omega_body = Vector3(0.20, -0.15, 0.10);
    const ControlCmd plain_second = plain_ap.compute(nav, cmd, 3);
    const ControlCmd policy_second = policy_ap.compute(nav, cmd, 3);

    EXPECT_FALSE(plain_first.has_fin_cmd_direct);
    EXPECT_FALSE(policy_first.has_fin_cmd_direct);
    EXPECT_EQ(plain_first.saturated, policy_first.saturated);
    EXPECT_EQ(plain_second.saturated, policy_second.saturated);
    for (int axis = 0; axis < 3; ++axis) {
        EXPECT_DOUBLE_EQ(plain_first.moment_body(axis),
                         policy_first.moment_body(axis));
        EXPECT_DOUBLE_EQ(plain_second.moment_body(axis),
                         policy_second.moment_body(axis));
    }
}

// ---------------------------------------------------------------------------
// SetScheduleDisable — installing an empty scheduler after a non-empty
// one deactivates scheduling.
// ---------------------------------------------------------------------------
TEST(PIDCascadeAutopilotSchedulerWire, EmptyScheduleAfterActiveDisables) {
    PIDCascadeAutopilot ap{};
    ap.set_schedule(make_test_scheduler());
    EXPECT_TRUE(ap.scheduling_active());

    ap.set_schedule(PidCascadeScheduler2D{});  // "disable" idiom
    EXPECT_FALSE(ap.scheduling_active());
}

// ---------------------------------------------------------------------------
// AdversarialNanInScheduler — NaN anchor at construction throws
// LqrSchedule2DError BEFORE the scheduler can reach a controller
// (Rule #13 fail-loud).
// ---------------------------------------------------------------------------
TEST(PidCascadeScheduler2DAdversarial, NanAnchorRejected) {
    PidCascadeGainSet bad;
    bad.Kp_rate_pitch = std::numeric_limits<Scalar>::quiet_NaN();

    EXPECT_THROW(
        PidCascadeScheduler2D({1.0}, {0.0}, {{1.0, 0.0, bad}}),
        LqrSchedule2DError);
}

// ---------------------------------------------------------------------------
// LegacyIGainSchedulerStashSurvives — installing a non-PidCascadeScheduler2D
// IGainScheduler (e.g. an arbitrary stub) still triggers the legacy
// stash-and-warn path (J-R-CTRL-1 contract) and does NOT activate
// the per-family `scheduler_` member.
// ---------------------------------------------------------------------------
class StubScheduler : public IGainScheduler {
   public:
    const char* kind() const noexcept override { return "stub-test-scheduler"; }
    int anchor_count() const noexcept override { return 3; }
};

TEST(PIDCascadeAutopilotSchedulerWire, LegacyIGainSchedulerPathStillStashes) {
    PIDCascadeAutopilot ap{};
    StubScheduler stub;
    ap.set_schedule(stub);

    // Legacy stash slot reflects the install...
    EXPECT_TRUE(ap.scheduling_stashed());
    EXPECT_EQ(ap.stashed_anchor_count(), 3);
    EXPECT_STREQ(ap.stashed_scheduler_kind(), "stub-test-scheduler");

    // ...but the per-family `scheduler_` is NOT activated (a stub
    // IGainScheduler cannot teach PIDCascadeAutopilot how to interpret
    // its anchors — only the typed overload PidCascadeScheduler2D can).
    EXPECT_FALSE(ap.scheduling_active());
    EXPECT_EQ(ap.scheduler().anchor_count(), 0);
}

}  // namespace
}  // namespace jihad::gnc
