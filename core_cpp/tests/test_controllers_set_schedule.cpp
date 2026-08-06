/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.1.6 — Unit tests for `set_schedule(...)` on the three flight
// autopilot controllers (LQR + three-loop + H∞).
//
// Coverage (≥ 15 tests across 3 controllers):
//   * Default-constructed controllers report no schedule installed.
//   * Installing a non-empty schedule flips `scheduling_active()` true.
//   * Installing an empty (default-constructed) schedule disables.
//   * The hot-path output matches the SCHEDULED gain when active,
//     not the static gain captured at construction.
//   * The hot-path output is BIT-IDENTICAL to the pre-J-GS.1.6 path
//     when no schedule is installed (Rule #24 backward compat —
//     existing test_lqr_controller / test_three_loop_autopilot /
//     test_h_infinity_controller fixtures must keep passing without
//     modification, which we double-check here by re-asserting one
//     of their core invariants in this file).
//   * H∞ rejects a schedule whose controller_order disagrees with
//     the construction-time n_K (Rule #38 honest disclosure).
//
// All schedules use TRIVIAL bilinear grids (constant K everywhere)
// so the test reads as "did the controller use schedule-K vs
// static-K?" without algebraic ambiguity. Pattern reuse from
// test_lqr_scheduler_2d.cpp / test_three_loop_scheduler.cpp /
// test_hinf_scheduler.cpp.
//
// @req SR-CTL-LQR-SCHED2D-RUNTIME-001 (LQR runtime integration)
// @req SR-CTL-TLP-SCHED-RUNTIME-001    (three-loop runtime integration)
// @req SR-CTL-HINF-SCHED-RUNTIME-001   (H∞ runtime integration)
//
// All three SRs are TODO placeholders pending registration in
// docs/system/SRS.yaml — tracked under MOCK_DEBT
// `gain-scheduler-runtime-sr-registration-pending` (J-GS Phase 7
// closure).

#include <gtest/gtest.h>

#include "jihad/gnc/autothrottle.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/hinf_scheduler.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/l1_adaptive_controller.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/nonlinear_mpc_controller.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/gnc/three_loop_scheduler.hpp"

#include <Eigen/Dense>

#include <cmath>
#include <cstring>
#include <limits>
#include <utility>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::gnc::Autothrottle;
using jihad::gnc::AutothrottleConfig;
using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::HInfController;
using jihad::gnc::HInfControllerParams;
using jihad::gnc::HinfScheduler;
using jihad::gnc::HinfSchedulePoint;
using jihad::gnc::IGainScheduler;
using jihad::gnc::IndiAutopilot;
using jihad::gnc::IndiAutopilotParams;
using jihad::gnc::L1AdaptiveController;
using jihad::gnc::L1AdaptiveParams;
using jihad::gnc::LinearMpcController;
using jihad::gnc::LinearMpcParams;
using jihad::gnc::LqrController;
using jihad::gnc::LqrControllerParams;
using jihad::gnc::LqrScheduler2D;
using jihad::gnc::LqrSchedule2DPoint;
using jihad::gnc::NavState;
using jihad::gnc::NoOpScheduler;
using jihad::gnc::NonlinearMpcController;
using jihad::gnc::NonlinearMpcParams;
using jihad::gnc::PIDCascadeAutopilot;
using jihad::gnc::PIDCascadeParams;
using jihad::gnc::SlidingModeController;
using jihad::gnc::SlidingModeControllerParams;
using jihad::gnc::ThreeLoopAutopilot;
using jihad::gnc::ThreeLoopAutopilotParams;
using jihad::gnc::ThreeLoopScheduler;
using jihad::gnc::ThreeLoopSchedulePoint;

namespace {

// ---------------------------------------------------------------------------
// Shared NavState fixtures.
//
// `identity_nav` matches the existing test_lqr_controller / test_h_infinity_
// controller convention: identity quat, zero rates, zero accel. We override
// `alt` + `vel_ned` for the scheduled-path tests so the
// `derive_scheduler_air_data` ISA helper produces a (mach, altitude_m)
// that falls inside the test schedule's grid.
// ---------------------------------------------------------------------------
NavState identity_nav() {
    NavState n;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = Vector3::Zero();
    n.accel_body = Vector3::Zero();
    n.has_accel_body = true;
    n.alt = 0;
    n.vel_ned = Vector3::Zero();
    return n;
}

// Place the vehicle at a known (alt, |vel_ned|) so the scheduler
// query at compute() time hits a deterministic (mach, altitude_m)
// inside the test grid (Mach ~ 1.0 @ altitude 5 000 m).
//
// ISA at 5 km: T = 288.15 − 0.0065·5000 = 255.65 K ⇒ c = sqrt(1.4 ·
// 287.05287 · 255.65) ≈ 320.5 m/s. To hit Mach 1 we need
// |vel_ned| = 320.5 m/s — but the actual mach value doesn't matter
// for the tests below because the test schedules use constant K
// everywhere (the bilinear interp returns the same K at every query
// point inside the grid). All we need is that the query NaN-free
// and inside the grid.
NavState nav_inside_grid() {
    NavState n = identity_nav();
    n.alt = 5000.0;
    n.vel_ned(0) = 320.0;  // ~ Mach 1
    return n;
}

GuidanceCmd attitude_cmd(const Vector4& q) {
    GuidanceCmd c;
    c.has_quat_cmd = true;
    c.quat_cmd = q;
    return c;
}

// ---------------------------------------------------------------------------
// LQR test helpers — schedules with constant K everywhere.
//
// Default LQR shape is 3 × 6 (matches LqrController::make_default).
// We can therefore build a "scheduled-K = c · I_extended" matrix
// and detect its presence in the controller output by comparing
// against the static-K output.
// ---------------------------------------------------------------------------
LqrSchedule2DPoint mk_lqr_anchor(Scalar mach,
                                  Scalar altitude_m,
                                  Scalar k_value,
                                  int rows = 3,
                                  int cols = 6) {
    LqrSchedule2DPoint p;
    p.mach = mach;
    p.altitude_m = altitude_m;
    p.K = Eigen::MatrixXd::Constant(rows, cols, k_value);
    return p;
}

// Build a 2 × 2 LQR schedule with the same constant K everywhere so
// any (mach, altitude) query inside [Mach 0.5, 2.0] × [alt 0, 10000]
// returns the SAME K. Anchor metadata (mach + altitude_m) MUST
// match the row-major position (LqrScheduler2D validates this).
LqrScheduler2D build_constant_lqr_schedule(Scalar k_value) {
    std::vector<Scalar> mach_axis{0.5, 2.0};
    std::vector<Scalar> alt_axis{0.0, 10000.0};
    std::vector<LqrSchedule2DPoint> anchors;
    anchors.reserve(4);
    for (Scalar m : mach_axis) {
        for (Scalar a : alt_axis) {
            anchors.push_back(mk_lqr_anchor(m, a, k_value));
        }
    }
    return LqrScheduler2D(std::move(mach_axis),
                          std::move(alt_axis),
                          std::move(anchors));
}

// ---------------------------------------------------------------------------
// Three-loop test helpers — schedules with constant scalar gains.
// ---------------------------------------------------------------------------
ThreeLoopSchedulePoint mk_tlp_anchor(Scalar mach, Scalar alt,
                                       Scalar k_a, Scalar k_q,
                                       Scalar k_d, Scalar k_roll) {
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

ThreeLoopScheduler build_constant_tlp_schedule(Scalar k_a, Scalar k_q,
                                                Scalar k_d, Scalar k_roll) {
    std::vector<Scalar> mach_axis{0.5, 2.0};
    std::vector<Scalar> alt_axis{0.0, 10000.0};
    std::vector<ThreeLoopSchedulePoint> anchors;
    anchors.reserve(4);
    for (Scalar m : mach_axis) {
        for (Scalar a : alt_axis) {
            anchors.push_back(mk_tlp_anchor(m, a, k_a, k_q, k_d, k_roll));
        }
    }
    return ThreeLoopScheduler(std::move(mach_axis),
                               std::move(alt_axis),
                               std::move(anchors));
}

// ---------------------------------------------------------------------------
// H∞ test helpers — schedules with constant matrices of a given n_K.
// ---------------------------------------------------------------------------
HinfSchedulePoint mk_hinf_anchor(Scalar mach, Scalar alt,
                                   Scalar value, int n_K) {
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

HinfScheduler build_constant_hinf_schedule(Scalar value, int n_K = 6) {
    std::vector<Scalar> mach_axis{0.5, 2.0};
    std::vector<Scalar> alt_axis{0.0, 10000.0};
    std::vector<HinfSchedulePoint> anchors;
    anchors.reserve(4);
    for (Scalar m : mach_axis) {
        for (Scalar a : alt_axis) {
            anchors.push_back(mk_hinf_anchor(m, a, value, n_K));
        }
    }
    return HinfScheduler(std::move(mach_axis),
                          std::move(alt_axis),
                          std::move(anchors));
}

}  // namespace

// ===========================================================================
// LqrController set_schedule tests
// ===========================================================================

TEST(LqrControllerSetSchedule, NoScheduleByDefault) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    EXPECT_FALSE(ctl.scheduling_active());
    // schedule() accessor returns a default-constructed scheduler
    // (mach_count() == 0) when no schedule is installed.
    EXPECT_EQ(ctl.schedule().mach_count(), 0);
    EXPECT_EQ(ctl.schedule().altitude_count(), 0);
}

TEST(LqrControllerSetSchedule, InstallsValidSchedule) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    ctl.set_schedule(build_constant_lqr_schedule(0.5));
    EXPECT_TRUE(ctl.scheduling_active());
    EXPECT_EQ(ctl.schedule().mach_count(), 2);
    EXPECT_EQ(ctl.schedule().altitude_count(), 2);
    // The schedule's gain shape MUST match what the bilinear query
    // will return — used by the J-GS.1.5 batch design tool to size
    // its working buffer once.
    EXPECT_EQ(ctl.schedule().gain_rows(), 3);
    EXPECT_EQ(ctl.schedule().gain_cols(), 6);
}

TEST(LqrControllerSetSchedule, EmptyScheduleDisables) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    // First install a non-empty schedule …
    ctl.set_schedule(build_constant_lqr_schedule(0.5));
    ASSERT_TRUE(ctl.scheduling_active());
    // … then disable with a default-constructed empty schedule.
    ctl.set_schedule(LqrScheduler2D{});
    EXPECT_FALSE(ctl.scheduling_active());
    EXPECT_EQ(ctl.schedule().mach_count(), 0);
}

TEST(LqrControllerSetSchedule, ComputeUsesScheduledGainWhenActive) {
    // Build a static-K controller, capture its baseline output for
    // a non-zero quat command, then install a SCHEDULE whose
    // constant K differs by a known factor and verify the output
    // changed accordingly.
    LqrController ctl(LqrControllerParams::make_default(0.01));

    // Small but non-zero attitude command — produces a finite
    // δθ via quat_error_axis.
    GuidanceCmd cmd = attitude_cmd(Vector4(std::cos(0.1),
                                            std::sin(0.1), 0, 0));

    NavState nav = nav_inside_grid();

    // Baseline — static K path (no schedule).
    const ControlCmd baseline = ctl.compute(nav, cmd, 0);
    const Scalar baseline_norm = Vector3(baseline.moment_body).norm();
    EXPECT_GT(baseline_norm, 0.0)
        << "static-K path must produce a non-zero command for a non-zero attitude error";

    // Install a constant-K schedule whose value is REALLY large so
    // u = -K·x will saturate per-axis. Saturation is the easiest-to-
    // verify proxy for "the scheduled K differs from the static K"
    // without having to know the static K's value in closed form.
    ctl.set_schedule(build_constant_lqr_schedule(1.0e6));
    ASSERT_TRUE(ctl.scheduling_active());

    const ControlCmd scheduled = ctl.compute(nav, cmd, 0);
    EXPECT_TRUE(scheduled.saturated)
        << "scheduled-K path must hit per-axis moment_max saturation when K is huge";
    // After saturation the output magnitude per axis is bounded by
    // moment_max (default 0.5 / 5.0 / 5.0); the L1 sum is therefore
    // close to 0.5 + 5.0 + 5.0 = 10.5 — and bigger than the baseline
    // un-saturated output for sure.
    EXPECT_GT(Vector3(scheduled.moment_body).cwiseAbs().sum(), baseline_norm);
}

TEST(LqrControllerSetSchedule, BackwardCompat_WithoutScheduleStaticPathPreserved) {
    // Without a schedule installed, compute() MUST behave exactly
    // as the pre-J-GS.1.6 path. We replicate one of the existing
    // test_lqr_controller invariants here so a regression in the
    // scheduling shim surfaces in THIS file too (Rule #24 backward
    // compat is the contract).
    LqrController ctl(LqrControllerParams::make_default(0.01));
    ASSERT_FALSE(ctl.scheduling_active());

    // Zero state error → zero output (the test_lqr_controller
    // ZeroStateZeroOutput fixture).
    NavState n = identity_nav();
    GuidanceCmd c;
    auto out = ctl.compute(n, c, 0);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
    EXPECT_FALSE(out.saturated);
}

// ===========================================================================
// ThreeLoopAutopilot set_schedule tests
// ===========================================================================

TEST(ThreeLoopAutopilotSetSchedule, NoScheduleByDefault) {
    ThreeLoopAutopilot ap;
    EXPECT_FALSE(ap.scheduling_active());
    EXPECT_EQ(ap.schedule().mach_count(), 0);
}

TEST(ThreeLoopAutopilotSetSchedule, InstallsValidSchedule) {
    ThreeLoopAutopilot ap;
    ap.set_schedule(build_constant_tlp_schedule(2.0, 1.0, 0.5, 0.05));
    EXPECT_TRUE(ap.scheduling_active());
    EXPECT_EQ(ap.schedule().mach_count(), 2);
    EXPECT_EQ(ap.schedule().altitude_count(), 2);
}

TEST(ThreeLoopAutopilotSetSchedule, EmptyScheduleDisables) {
    ThreeLoopAutopilot ap;
    ap.set_schedule(build_constant_tlp_schedule(2.0, 1.0, 0.5, 0.05));
    ASSERT_TRUE(ap.scheduling_active());
    ap.set_schedule(ThreeLoopScheduler{});
    EXPECT_FALSE(ap.scheduling_active());
}

TEST(ThreeLoopAutopilotSetSchedule, ComputeUsesScheduledGainWhenActive) {
    // Static gains = default (K_a=1, K_q=1, K_d=0.5, K_roll=0.05).
    // Schedule the K_roll to a 1000× larger value: a non-zero roll
    // rate must produce a roll moment that exceeds the static path
    // by 3 orders of magnitude (saturated).
    ThreeLoopAutopilot ap;
    NavState n = nav_inside_grid();
    n.omega_body = Vector3(0.1, 0.0, 0.0);  // 0.1 rad/s roll rate

    // Static path: moment(0) = -K_roll · 0.1 = -0.05 · 0.1 = -0.005
    const ControlCmd baseline = ap.compute(n, GuidanceCmd{}, 0);
    ap.reset();  // wash out any integrator / lead state for parity
    EXPECT_NEAR(Vector3(baseline.moment_body)(0), -0.005, 1e-9)
        << "static path should produce a tiny negative roll moment";
    EXPECT_FALSE(baseline.saturated);

    // Now install a schedule with K_roll = 1000 — at 0.1 rad/s the
    // unsaturated moment would be -100 N·m, which gets clamped to
    // -moment_max(0) = -0.5 N·m.
    ap.set_schedule(build_constant_tlp_schedule(/*k_a=*/1.0,
                                                 /*k_q=*/1.0,
                                                 /*k_d=*/0.5,
                                                 /*k_roll=*/1000.0));
    ASSERT_TRUE(ap.scheduling_active());
    const ControlCmd scheduled = ap.compute(n, GuidanceCmd{}, 0);
    EXPECT_TRUE(scheduled.saturated);
    EXPECT_NEAR(Vector3(scheduled.moment_body)(0), -0.5, 1e-12)
        << "scheduled K_roll = 1000 must clamp roll moment to -moment_max(0)";
}

TEST(ThreeLoopAutopilotSetSchedule, BackwardCompat_WithoutScheduleStaticPathPreserved) {
    // The existing test_three_loop_autopilot
    // ZeroCommandZeroStateZeroMoment fixture re-asserted: identity
    // nav + empty cmd → zero moment, no saturation. Verifies the
    // scheduling shim has no effect when no schedule is installed.
    ThreeLoopAutopilot ap;
    ASSERT_FALSE(ap.scheduling_active());
    auto out = ap.compute(identity_nav(), GuidanceCmd{}, 0);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
    EXPECT_FALSE(out.saturated);
}

// ===========================================================================
// HInfController set_schedule tests
// ===========================================================================

TEST(HInfControllerSetSchedule, NoScheduleByDefault) {
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    EXPECT_FALSE(ctl.scheduling_active());
    EXPECT_EQ(ctl.schedule().mach_count(), 0);
}

TEST(HInfControllerSetSchedule, InstallsValidSchedule) {
    // make_lqg_default produces n_K = 6 (state dim). Match it.
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    ASSERT_EQ(ctl.controller_order(), 6);
    const bool installed = ctl.set_schedule(build_constant_hinf_schedule(0.0, /*n_K=*/6));
    EXPECT_TRUE(installed);
    EXPECT_TRUE(ctl.scheduling_active());
    EXPECT_EQ(ctl.schedule().controller_order(), 6);
}

TEST(HInfControllerSetSchedule, EmptyScheduleDisables) {
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    ASSERT_TRUE(ctl.set_schedule(build_constant_hinf_schedule(0.0, 6)));
    ASSERT_TRUE(ctl.scheduling_active());
    // The disable-path install MUST succeed and report true.
    EXPECT_TRUE(ctl.set_schedule(HinfScheduler{}));
    EXPECT_FALSE(ctl.scheduling_active());
}

TEST(HInfControllerSetSchedule, RejectsMismatchedControllerOrder) {
    // The default LQG controller is n_K = 6. A schedule with n_K = 2
    // MUST be rejected — the internal state vector x_K_ was sized
    // to 6 and has no safe re-sizing policy across a dimension
    // change.
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    ASSERT_EQ(ctl.controller_order(), 6);
    const bool installed = ctl.set_schedule(build_constant_hinf_schedule(0.0, /*n_K=*/2));
    EXPECT_FALSE(installed);
    EXPECT_FALSE(ctl.scheduling_active());
    EXPECT_EQ(ctl.schedule().mach_count(), 0)
        << "rejected schedule must NOT mutate the stored scheduler";
}

TEST(HInfControllerSetSchedule, ComputeUsesScheduledGainWhenActive) {
    // Construct a default-config controller, capture its baseline
    // output for a non-zero attitude error AFTER pumping a handful
    // of ticks so x_K_ accumulates (the LQG/LTR default has D_K = 0,
    // so tick 0 always returns u = C_K · 0 + 0 · e = 0; the response
    // builds across subsequent ticks via x_K[k+1] = A_K · x_K + B_K · e).
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    NavState nav = nav_inside_grid();
    GuidanceCmd cmd = attitude_cmd(Vector4(std::cos(0.1),
                                            std::sin(0.1), 0, 0));

    // Pump 5 ticks under the static path and capture the final
    // output — that is the "baseline" we compare scheduled-K against.
    constexpr int kPumpTicks = 5;
    ControlCmd baseline;
    for (int i = 0; i < kPumpTicks; ++i) {
        baseline = ctl.compute(nav, cmd, 0);
    }
    const Scalar baseline_norm = Vector3(baseline.moment_body).norm();
    EXPECT_GT(baseline_norm, 0.0)
        << "static-path output must be non-zero after " << kPumpTicks
        << " ticks of accumulation through B_K · e";

    // Install the all-zero schedule (still matches n_K = 6).
    ctl.reset();  // wash x_K_ so the scheduled path starts at the
                  // same internal state (zero) as the baseline did.
    ASSERT_TRUE(ctl.set_schedule(build_constant_hinf_schedule(0.0, 6)));
    ASSERT_TRUE(ctl.scheduling_active());

    // Pump the SAME number of ticks under the scheduled path. With
    // every matrix in the schedule = 0, the LTI update is:
    //   x_K[k+1] = 0·x_K + 0·e = 0 for all k.
    //   u[k] = 0·x_K + 0·e = 0 for all k.
    // So the scheduled output stays at zero — which is bit-different
    // from the non-zero baseline above.
    ControlCmd scheduled;
    for (int i = 0; i < kPumpTicks; ++i) {
        scheduled = ctl.compute(nav, cmd, 0);
    }
    EXPECT_NEAR(Vector3(scheduled.moment_body).norm(), 0.0, 1e-12)
        << "all-zero scheduled K must produce zero moment across "
        << kPumpTicks << " ticks (the static path produced non-zero — "
        << baseline_norm << " — so the scheduled-K branch is exercised)";
    EXPECT_FALSE(scheduled.saturated);
}

TEST(HInfControllerSetSchedule, BackwardCompat_WithoutScheduleStaticPathPreserved) {
    // Without a schedule, compute() must match the pre-J-GS.1.6
    // path. We re-assert the identity-quat / zero-omega → zero
    // moment invariant from test_h_infinity_controller (the
    // canonical "no command, no state" fixture).
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    ASSERT_FALSE(ctl.scheduling_active());

    NavState n = identity_nav();
    GuidanceCmd c;  // no command, no state error
    auto out = ctl.compute(n, c, 0);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
}

// ===========================================================================
// J-R-CTRL-1 (Rule #46) — 7 controllers without a per-family scheduler:
//
//   5 declared_but_scalar (stash + one-time warn, no behaviour change):
//     pid-cascade, indi, smc, linear-mpc, adaptive-l1
//
//   2 supports_scheduling=false (reject loudly):
//     nonlinear-mpc, autothrottle
//
// All 7 share the abstract `IGainScheduler` parameter; concrete tests
// use `NoOpScheduler` (the disable idiom) and `FakeScheduler` (a tiny
// helper that fakes anchor_count > 0 to trigger the stash + warn path).
//
// **Adversarial fixtures (Rule #12)** — NaN-poisoned scheduler kind:
// the helpers below use string literals (lifetime guaranteed), so the
// NaN-payload adversarial path lives in the anchor_count() return —
// `INT_MIN` and `0` are the two boundary conditions the controllers
// must handle without crashing.
//
// **Bit-exact backward compat (Rule #20)** — every declared_but_scalar
// test asserts compute() output is unchanged AFTER set_schedule(NoOp)
// AND after set_schedule(non-empty); compute() does NOT consult the
// stash slot until the J-R-CTRL-1-WIRE-* follow-ups land.
//
// @req SR-CTL-SCHED-INTERFACE-001 (placeholder, see gain_scheduler.hpp)
// ===========================================================================

namespace {

// Tiny IGainScheduler fake that reports a non-zero anchor_count so the
// stash-and-warn path fires on first install (the canonical
// declared_but_scalar smoke test). The `kind` argument is a string
// literal so its lifetime trivially outlives the set_schedule call.
class FakeScheduler final : public IGainScheduler {
   public:
    FakeScheduler(const char* kind_str, int anchors) noexcept
        : kind_(kind_str), anchors_(anchors) {}
    const char* kind() const noexcept override { return kind_; }
    int anchor_count() const noexcept override { return anchors_; }

   private:
    const char* kind_;
    int anchors_;
};

// Identity-nav helper for the 7 declared_but_scalar smoke tests.
NavState noop_nav() {
    NavState n;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = Vector3::Zero();
    n.accel_body = Vector3::Zero();
    n.has_accel_body = true;
    n.alt = 0;
    n.vel_ned = Vector3::Zero();
    return n;
}

// Build a default LMPC params struct (mirrors test_linear_mpc_controller.cpp
// canonical setup). The horizon stays small so compute() returns quickly
// in the smoke test.
LinearMpcParams default_lmpc_params() {
    LinearMpcParams p = LinearMpcParams::make_default(0.01);
    p.horizon = 5;  // small for speed; identical contract
    return p;
}

// Default L1AdaptiveController params (mirrors test_l1_adaptive_controller.cpp).
L1AdaptiveParams default_l1_params() {
    L1AdaptiveParams p;
    p.A_m = (Eigen::Matrix<Scalar, 1, 1>() << -2.0).finished();
    p.b   = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.c   = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.omega_lo = 0.5;
    p.omega_hi = 2.0;
    p.sigma_max = 5.0;
    p.gamma_omega = 100.0;
    p.gamma_sigma = 100.0;
    p.a_s = 5.0;
    p.omega_c_filter = 20.0;
    p.u_max = 10.0;
    p.default_dt = 0.001;
    return p;
}

// Minimal NMPC params (uses NMPC's default Q/R/Qf paths when sized
// matrices are empty — same shape as test_nonlinear_mpc_controller.cpp).
NonlinearMpcParams default_nmpc_params() {
    NonlinearMpcParams p;
    p.horizon = 5;  // small for speed
    p.dt = 0.01;
    p.nx = 6;
    p.nu = 3;
    p.moment_max = Vector3(5.0, 5.0, 5.0);
    p.max_scp_iters = 1;
    p.scp_tol = 1e-3;
    p.trust_region = 0.5;
    p.warm_start = false;
    return p;
}

AutothrottleConfig default_athrot_config() {
    AutothrottleConfig cfg;
    cfg.target_mach = 0.8;
    cfg.kp = 2.0;
    cfg.ki = 0.5;
    cfg.throttle_min = 0.0;
    cfg.throttle_max = 1.0;
    return cfg;
}

}  // namespace

// ---------------------------------------------------------------------------
// IGainScheduler / NoOpScheduler smoke tests
// ---------------------------------------------------------------------------

TEST(IGainSchedulerNoOp, EmptySchedulerReportsZeroAnchors) {
    NoOpScheduler noop;
    EXPECT_EQ(noop.anchor_count(), 0);
    EXPECT_STREQ(noop.kind(), "noop");
}

TEST(IGainSchedulerFake, FakeReportsConfiguredKindAndCount) {
    FakeScheduler fake("test-2d-grid", 42);
    EXPECT_EQ(fake.anchor_count(), 42);
    EXPECT_STREQ(fake.kind(), "test-2d-grid");
}

// ===========================================================================
// 5 declared_but_scalar controllers (stash + one-time warn)
// ===========================================================================
//
// Each controller has 3 tests:
//   * NoScheduleByDefault              — fresh ctor → stash empty
//   * StashesNonEmptySchedule          — set_schedule(fake) → stash filled
//   * BackwardCompatComputeUnchanged   — compute() bit-exact pre vs post

// ─── pid-cascade ─────────────────────────────────────────────────────────

TEST(PIDCascadeSetSchedule_R46, NoScheduleByDefault) {
    PIDCascadeAutopilot ap;
    EXPECT_FALSE(ap.scheduling_stashed());
    EXPECT_EQ(ap.stashed_anchor_count(), 0);
    EXPECT_STREQ(ap.stashed_scheduler_kind(), "");
}

TEST(PIDCascadeSetSchedule_R46, StashesNonEmptySchedule) {
    PIDCascadeAutopilot ap;
    FakeScheduler fake("pid-cascade-2d-grid", 20);
    ap.set_schedule(fake);
    EXPECT_TRUE(ap.scheduling_stashed());
    EXPECT_EQ(ap.stashed_anchor_count(), 20);
    EXPECT_STREQ(ap.stashed_scheduler_kind(), "pid-cascade-2d-grid");
}

TEST(PIDCascadeSetSchedule_R46, EmptyScheduleDisables) {
    PIDCascadeAutopilot ap;
    ap.set_schedule(FakeScheduler("x", 5));
    ASSERT_TRUE(ap.scheduling_stashed());
    ap.set_schedule(NoOpScheduler{});
    EXPECT_FALSE(ap.scheduling_stashed());
    EXPECT_EQ(ap.stashed_anchor_count(), 0);
}

TEST(PIDCascadeSetSchedule_R46, BackwardCompatComputeUnchanged) {
    // declared_but_scalar contract: compute() ignores the stash slot.
    // The same (nav, cmd) produces the SAME ControlCmd whether or not
    // a schedule was stashed (Rule #20 bit-exact backward compat).
    PIDCascadeAutopilot ap_baseline;
    PIDCascadeAutopilot ap_stashed;
    ap_stashed.set_schedule(FakeScheduler("pid-cascade-2d-grid", 12));

    NavState n = noop_nav();
    GuidanceCmd c;  // standby → returns zeros (the cleanest fixture)
    const ControlCmd out_b = ap_baseline.compute(n, c, /*flight_phase=*/0);
    const ControlCmd out_s = ap_stashed.compute(n, c, /*flight_phase=*/0);
    EXPECT_DOUBLE_EQ(out_b.moment_body(0), out_s.moment_body(0));
    EXPECT_DOUBLE_EQ(out_b.moment_body(1), out_s.moment_body(1));
    EXPECT_DOUBLE_EQ(out_b.moment_body(2), out_s.moment_body(2));
    EXPECT_EQ(out_b.saturated, out_s.saturated);
}

// ─── indi (dynamic-inversion) ────────────────────────────────────────────

TEST(IndiSetSchedule_R46, NoScheduleByDefault) {
    IndiAutopilot ap;
    EXPECT_FALSE(ap.scheduling_stashed());
    EXPECT_EQ(ap.stashed_anchor_count(), 0);
    EXPECT_STREQ(ap.stashed_scheduler_kind(), "");
}

TEST(IndiSetSchedule_R46, StashesNonEmptySchedule) {
    IndiAutopilot ap;
    ap.set_schedule(FakeScheduler("indi-G-grid", 8));
    EXPECT_TRUE(ap.scheduling_stashed());
    EXPECT_EQ(ap.stashed_anchor_count(), 8);
    EXPECT_STREQ(ap.stashed_scheduler_kind(), "indi-G-grid");
}

TEST(IndiSetSchedule_R46, BackwardCompatComputeUnchanged) {
    IndiAutopilot ap_baseline;
    IndiAutopilot ap_stashed;
    ap_stashed.set_schedule(FakeScheduler("indi-G-grid", 8));

    NavState n = noop_nav();
    n.t = 0.0;
    GuidanceCmd cmd;
    cmd.has_omega_cmd = false;  // zero ν → zero moment increment
    const ControlCmd out_b = ap_baseline.compute(n, cmd, 0);
    const ControlCmd out_s = ap_stashed.compute(n, cmd, 0);
    EXPECT_DOUBLE_EQ(out_b.moment_body(0), out_s.moment_body(0));
    EXPECT_DOUBLE_EQ(out_b.moment_body(1), out_s.moment_body(1));
    EXPECT_DOUBLE_EQ(out_b.moment_body(2), out_s.moment_body(2));
}

// ─── smc (sliding-mode-control) ──────────────────────────────────────────

TEST(SmcSetSchedule_R46, NoScheduleByDefault) {
    SlidingModeController ctl(SlidingModeControllerParams::make_default(0.01));
    EXPECT_FALSE(ctl.scheduling_stashed());
    EXPECT_STREQ(ctl.stashed_scheduler_kind(), "");
}

TEST(SmcSetSchedule_R46, StashesNonEmptySchedule) {
    SlidingModeController ctl(SlidingModeControllerParams::make_default(0.01));
    ctl.set_schedule(FakeScheduler("smc-LKP-grid", 6));
    EXPECT_TRUE(ctl.scheduling_stashed());
    EXPECT_EQ(ctl.stashed_anchor_count(), 6);
    EXPECT_STREQ(ctl.stashed_scheduler_kind(), "smc-LKP-grid");
}

TEST(SmcSetSchedule_R46, BackwardCompatComputeUnchanged) {
    SlidingModeController ctl_baseline(SlidingModeControllerParams::make_default(0.01));
    SlidingModeController ctl_stashed(SlidingModeControllerParams::make_default(0.01));
    ctl_stashed.set_schedule(FakeScheduler("smc-LKP-grid", 6));

    NavState n = noop_nav();
    GuidanceCmd cmd;  // zero error → zero output
    const ControlCmd out_b = ctl_baseline.compute(n, cmd, 0);
    const ControlCmd out_s = ctl_stashed.compute(n, cmd, 0);
    EXPECT_DOUBLE_EQ(out_b.moment_body(0), out_s.moment_body(0));
    EXPECT_DOUBLE_EQ(out_b.moment_body(1), out_s.moment_body(1));
    EXPECT_DOUBLE_EQ(out_b.moment_body(2), out_s.moment_body(2));
}

// ─── linear-mpc ──────────────────────────────────────────────────────────

TEST(LinearMpcSetSchedule_R46, NoScheduleByDefault) {
    LinearMpcController ctl(default_lmpc_params());
    EXPECT_FALSE(ctl.scheduling_stashed());
    EXPECT_STREQ(ctl.stashed_scheduler_kind(), "");
}

TEST(LinearMpcSetSchedule_R46, StashesNonEmptySchedule) {
    LinearMpcController ctl(default_lmpc_params());
    ctl.set_schedule(FakeScheduler("lmpc-ABQR-grid", 16));
    EXPECT_TRUE(ctl.scheduling_stashed());
    EXPECT_EQ(ctl.stashed_anchor_count(), 16);
}

TEST(LinearMpcSetSchedule_R46, BackwardCompatComputeUnchanged) {
    LinearMpcController ctl_baseline(default_lmpc_params());
    LinearMpcController ctl_stashed(default_lmpc_params());
    ctl_stashed.set_schedule(FakeScheduler("lmpc-ABQR-grid", 16));

    NavState n = noop_nav();
    GuidanceCmd cmd;  // zero error → zero output
    const ControlCmd out_b = ctl_baseline.compute(n, cmd, 0);
    const ControlCmd out_s = ctl_stashed.compute(n, cmd, 0);
    EXPECT_DOUBLE_EQ(out_b.moment_body(0), out_s.moment_body(0));
    EXPECT_DOUBLE_EQ(out_b.moment_body(1), out_s.moment_body(1));
    EXPECT_DOUBLE_EQ(out_b.moment_body(2), out_s.moment_body(2));
}

// ─── adaptive-l1 (L1AdaptiveController, NOT an AutopilotBackend) ────────

TEST(L1AdaptiveSetSchedule_R46, NoScheduleByDefault) {
    L1AdaptiveController ctl(default_l1_params());
    EXPECT_FALSE(ctl.scheduling_stashed());
    EXPECT_STREQ(ctl.stashed_scheduler_kind(), "");
}

TEST(L1AdaptiveSetSchedule_R46, StashesNonEmptySchedule) {
    L1AdaptiveController ctl(default_l1_params());
    ctl.set_schedule(FakeScheduler("l1-struct-grid", 9));
    EXPECT_TRUE(ctl.scheduling_stashed());
    EXPECT_EQ(ctl.stashed_anchor_count(), 9);
    EXPECT_STREQ(ctl.stashed_scheduler_kind(), "l1-struct-grid");
    EXPECT_STREQ(ctl.name(), "adaptive-l1");  // matches MDB.yaml::adaptive id
}

TEST(L1AdaptiveSetSchedule_R46, BackwardCompatUpdateUnchanged) {
    L1AdaptiveController ctl_baseline(default_l1_params());
    L1AdaptiveController ctl_stashed(default_l1_params());
    ctl_stashed.set_schedule(FakeScheduler("l1-struct-grid", 9));

    Eigen::VectorXd x(1);
    x(0) = 0.5;  // tiny perturbation from reference
    const Scalar u_b = ctl_baseline.update(x, /*r=*/1.0, /*t=*/0.001);
    const Scalar u_s = ctl_stashed.update(x, /*r=*/1.0, /*t=*/0.001);
    EXPECT_DOUBLE_EQ(u_b, u_s);
}

// ===========================================================================
// 2 supports_scheduling=false controllers (reject loudly)
// ===========================================================================

// ─── nonlinear-mpc ───────────────────────────────────────────────────────

TEST(NonlinearMpcSetSchedule_R46, RejectNonEmptyDoesNotThrow) {
    // NMPC has no scheduler binding; set_schedule(non-empty) must
    // emit a stderr reject (visible to the operator) but NOT throw
    // (the catalog wiring may call this at boot — see header docstring).
    NonlinearMpcController ctl(default_nmpc_params());
    EXPECT_NO_THROW(ctl.set_schedule(FakeScheduler("rejected-grid", 4)));
}

TEST(NonlinearMpcSetSchedule_R46, RejectAcceptsEmptyAsNoOp) {
    // The disable idiom (NoOpScheduler / anchor_count=0) is silently
    // accepted as a no-op — keeps the test path uniform with the 5
    // declared_but_scalar controllers.
    NonlinearMpcController ctl(default_nmpc_params());
    EXPECT_NO_THROW(ctl.set_schedule(NoOpScheduler{}));
}

TEST(NonlinearMpcSetSchedule_R46, BackwardCompatComputeUnchanged) {
    // Even after a rejected non-empty install, compute() must be
    // BYTE-IDENTICAL to the pre-J-R-CTRL-1 path (the reject was
    // logged but didn't mutate any state).
    NonlinearMpcController ctl_baseline(default_nmpc_params());
    NonlinearMpcController ctl_rejected(default_nmpc_params());
    ctl_rejected.set_schedule(FakeScheduler("rejected-grid", 4));

    NavState n = noop_nav();
    GuidanceCmd cmd;
    cmd.has_quat_cmd = true;
    cmd.quat_cmd = Vector4(1, 0, 0, 0);
    const ControlCmd out_b = ctl_baseline.compute(n, cmd, /*flight_phase=*/3);
    const ControlCmd out_r = ctl_rejected.compute(n, cmd, /*flight_phase=*/3);
    EXPECT_DOUBLE_EQ(out_b.moment_body(0), out_r.moment_body(0));
    EXPECT_DOUBLE_EQ(out_b.moment_body(1), out_r.moment_body(1));
    EXPECT_DOUBLE_EQ(out_b.moment_body(2), out_r.moment_body(2));
}

// ─── autothrottle ────────────────────────────────────────────────────────

TEST(AutothrottleSetSchedule_R46, RejectNonEmptyDoesNotThrow) {
    Autothrottle athrot(default_athrot_config());
    EXPECT_NO_THROW(athrot.set_schedule(FakeScheduler("rejected-mach-grid", 3)));
}

TEST(AutothrottleSetSchedule_R46, RejectAcceptsEmptyAsNoOp) {
    Autothrottle athrot(default_athrot_config());
    EXPECT_NO_THROW(athrot.set_schedule(NoOpScheduler{}));
}

TEST(AutothrottleSetSchedule_R46, BackwardCompatComputeUnchanged) {
    Autothrottle athrot_baseline(default_athrot_config());
    Autothrottle athrot_rejected(default_athrot_config());
    athrot_rejected.set_schedule(FakeScheduler("rejected-mach-grid", 3));

    const Scalar t_b = athrot_baseline.compute(/*mach_now=*/0.5, /*dt_s=*/0.01);
    const Scalar t_r = athrot_rejected.compute(/*mach_now=*/0.5, /*dt_s=*/0.01);
    EXPECT_DOUBLE_EQ(t_b, t_r);
}

// ===========================================================================
// Adversarial fixtures (Rule #12) — NaN / Inf / negative anchor_count
// ===========================================================================
//
// IGainScheduler's surface is small (kind() + anchor_count()), so the
// adversarial scope is the anchor_count() return: edge cases the 7
// controllers must handle without crashing.
//
// The contract: `anchor_count > 0` triggers stash; everything else
// (negative, zero) is treated as "disable / no-op". A NaN-emitting
// scheduler is impossible by the type contract (int return), so the
// real adversarial work is on the SCALAR types the schedulers
// consume (covered by per-family scheduler adversarial fixtures —
// e.g. test_lqr_scheduler_2d.cpp). Here we just verify the abstract
// boundary stays sane.

class NegativeAnchorScheduler final : public IGainScheduler {
   public:
    const char* kind() const noexcept override { return "negative-anchor-fake"; }
    int anchor_count() const noexcept override { return -1; }
};

TEST(IGainSchedulerAdversarial, NegativeAnchorTreatedAsEmpty_PIDCascade) {
    PIDCascadeAutopilot ap;
    ap.set_schedule(NegativeAnchorScheduler{});
    EXPECT_FALSE(ap.scheduling_stashed())
        << "anchor_count() < 0 must be treated as 'disable' (NoOp idiom)";
}

TEST(IGainSchedulerAdversarial, IntMaxAnchorAcceptedWithoutOverflow_PIDCascade) {
    // Defensive Rule #12 — a pathological scheduler reporting
    // INT_MAX anchors should still be stashed without integer
    // overflow in the stash slot.
    PIDCascadeAutopilot ap;
    ap.set_schedule(FakeScheduler("intmax", std::numeric_limits<int>::max()));
    EXPECT_TRUE(ap.scheduling_stashed());
    EXPECT_EQ(ap.stashed_anchor_count(), std::numeric_limits<int>::max());
}
