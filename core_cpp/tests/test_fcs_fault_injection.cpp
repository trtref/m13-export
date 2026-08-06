// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-001
//   SR-FAULT-INJECTOR-FCS-WATCHDOG-001
//   SR-FAULT-INJECTOR-FCS-NAN-001
//   SR-FAULT-INJECTOR-FCS-STACK-001
//   SR-FAULT-INJECTOR-FCS-WCET-001
//   SR-FAULT-INJECTOR-FCS-MANAGER-001
// CATEGORY: design_only
//
// core_cpp/tests/test_fcs_fault_injection.cpp
//
// J-FAULT.9 (Phase 9, 2026-06-07) — C++ unit tests for the 4 FCS fault
// injectors + FcsFaultManager. Mirror of `test_engine_fault_injection.cpp`.
//
// Coverage (~20 tests, 5 per fault, Rule #29 essential test #1
// adversarial + Rule #30 Liskov contract):
//   * Watchdog × 5    — defaults / activation / one-shot guard /
//                       reset / non-finite t.
//   * MathNan × 5     — defaults / poisons correct field / target enum
//                       round-trip / one-shot / reset.
//   * StackOverflow × 5 — defaults / activation / one-shot / target
//                       enum / reset.
//   * Wcet × 5        — defaults / dt stretch / multi-tick window /
//                       envelope clamp / reset.

#include <gtest/gtest.h>

#include "jihad/sim/fault_injection/fcs_faults/fcs_fault_manager.hpp"
#include "jihad/sim/simulator.hpp"  // SimSnapshot

#include <cmath>
#include <limits>

namespace fcs = jihad::sim::fault_injection::fcs_faults;
using jihad::Scalar;

// ── H.1 watchdog_timeout ────────────────────────────────────────────

TEST(FcsWatchdogTimeout, DefaultsMatchHeader) {
    fcs::WatchdogTimeoutFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.recovery_delay_s, 0.1);
}

TEST(FcsWatchdogTimeout, ActivationCrossesTStart) {
    fcs::WatchdogTimeoutFault cfg;
    cfg.t_start_s = 1.5;
    cfg.recovery_delay_s = 0.05;
    fcs::WatchdogTimeoutFaultInjector inj(cfg);

    EXPECT_FALSE(inj.is_active(0.0));
    EXPECT_FALSE(inj.is_active(1.49));
    EXPECT_TRUE(inj.is_active(1.5));
    EXPECT_TRUE(inj.is_active(2.0));
}

TEST(FcsWatchdogTimeout, OneShotFiresExactlyOnce) {
    fcs::WatchdogTimeoutFault cfg;
    cfg.t_start_s = 1.0;
    fcs::WatchdogTimeoutFaultInjector inj(cfg);

    EXPECT_FALSE(inj.apply_reset(0.5));  // pre-trigger
    EXPECT_TRUE(inj.apply_reset(1.0));   // FIRES
    EXPECT_FALSE(inj.apply_reset(1.1));  // already fired
    EXPECT_FALSE(inj.apply_reset(5.0));  // still latched
    EXPECT_TRUE(inj.has_fired());
}

TEST(FcsWatchdogTimeout, ResetClearsFiredFlag) {
    fcs::WatchdogTimeoutFault cfg;
    cfg.t_start_s = 1.0;
    fcs::WatchdogTimeoutFaultInjector inj(cfg);

    EXPECT_TRUE(inj.apply_reset(1.0));
    EXPECT_TRUE(inj.has_fired());

    inj.reset();
    EXPECT_FALSE(inj.has_fired());
    // After reset the next cross of t_start should re-fire.
    EXPECT_TRUE(inj.apply_reset(1.0));
}

TEST(FcsWatchdogTimeout, NonFiniteTNeverActivates) {
    fcs::WatchdogTimeoutFault cfg;
    cfg.t_start_s = 0.0;
    fcs::WatchdogTimeoutFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    EXPECT_FALSE(inj.is_active(nan));
    EXPECT_FALSE(inj.apply_reset(nan));
    EXPECT_FALSE(inj.apply_reset(std::numeric_limits<Scalar>::infinity()));
}

// ── H.2 math_nan ────────────────────────────────────────────────────

TEST(FcsMathNan, DefaultsMatchHeader) {
    fcs::MathNanFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_EQ(cfg.target, fcs::NanTarget::Velocity);
}

TEST(FcsMathNan, PoisonsCorrectFieldVelocityDefault) {
    fcs::MathNanFault cfg;
    cfg.t_start_s = 1.0;
    fcs::MathNanFaultInjector inj(cfg);

    jihad::sim::SimSnapshot snap{};
    snap.pos_ned = jihad::Vector3(1.0, 2.0, 3.0);
    snap.vel_ned = jihad::Vector3(10.0, 20.0, 30.0);

    inj.apply_nan(0.5, snap);  // pre-trigger → no-op
    EXPECT_DOUBLE_EQ(snap.vel_ned(0), 10.0);

    inj.apply_nan(1.5, snap);  // fires
    EXPECT_TRUE(std::isnan(snap.vel_ned(0)));
    // Untouched components survive
    EXPECT_DOUBLE_EQ(snap.vel_ned(1), 20.0);
    EXPECT_DOUBLE_EQ(snap.vel_ned(2), 30.0);
    EXPECT_DOUBLE_EQ(snap.pos_ned(0), 1.0);
}

TEST(FcsMathNan, TargetEnumRoundTripAttitude) {
    fcs::MathNanFault cfg;
    cfg.t_start_s = 1.0;
    cfg.target = fcs::NanTarget::Attitude;
    fcs::MathNanFaultInjector inj(cfg);

    jihad::sim::SimSnapshot snap{};
    snap.quat = jihad::Vector4(1.0, 0.0, 0.0, 0.0);
    inj.apply_nan(1.0, snap);
    EXPECT_TRUE(std::isnan(snap.quat(0)));
    // Vector components untouched.
    EXPECT_DOUBLE_EQ(snap.quat(1), 0.0);
}

TEST(FcsMathNan, OneShotFiresExactlyOnce) {
    fcs::MathNanFault cfg;
    cfg.t_start_s = 1.0;
    cfg.target = fcs::NanTarget::Position;
    fcs::MathNanFaultInjector inj(cfg);

    jihad::sim::SimSnapshot snap{};
    snap.pos_ned = jihad::Vector3(10.0, 0.0, 0.0);

    inj.apply_nan(1.0, snap);
    EXPECT_TRUE(std::isnan(snap.pos_ned(0)));
    EXPECT_TRUE(inj.has_fired());

    // Restore + check the injector does not re-fire.
    snap.pos_ned = jihad::Vector3(100.0, 0.0, 0.0);
    inj.apply_nan(2.0, snap);
    EXPECT_DOUBLE_EQ(snap.pos_ned(0), 100.0);  // unchanged
}

TEST(FcsMathNan, ResetClearsFiredFlag) {
    fcs::MathNanFault cfg;
    cfg.t_start_s = 1.0;
    cfg.target = fcs::NanTarget::AngularRate;
    fcs::MathNanFaultInjector inj(cfg);

    jihad::sim::SimSnapshot snap{};
    snap.omega_body = jihad::Vector3(1.0, 2.0, 3.0);
    inj.apply_nan(1.0, snap);
    EXPECT_TRUE(std::isnan(snap.omega_body(0)));

    inj.reset();
    snap.omega_body = jihad::Vector3(4.0, 5.0, 6.0);
    inj.apply_nan(1.0, snap);  // re-fires after reset
    EXPECT_TRUE(std::isnan(snap.omega_body(0)));
}

// ── H.3 stack_overflow ──────────────────────────────────────────────

TEST(FcsStackOverflow, DefaultsMatchHeader) {
    fcs::StackOverflowFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_EQ(cfg.target, fcs::StackOverflowTarget::Control);
    EXPECT_EQ(cfg.recovery_ticks, 1);
}

TEST(FcsStackOverflow, ActivationCrossesTStart) {
    fcs::StackOverflowFault cfg;
    cfg.t_start_s = 2.0;
    fcs::StackOverflowFaultInjector inj(cfg);

    EXPECT_FALSE(inj.is_active(1.0));
    EXPECT_TRUE(inj.is_active(2.0));
    EXPECT_TRUE(inj.is_active(3.0));
}

TEST(FcsStackOverflow, OneShotFiresExactlyOnce) {
    fcs::StackOverflowFault cfg;
    cfg.t_start_s = 1.0;
    cfg.target = fcs::StackOverflowTarget::Guidance;
    cfg.recovery_ticks = 5;
    fcs::StackOverflowFaultInjector inj(cfg);

    EXPECT_FALSE(inj.apply_task_kill(0.5));
    EXPECT_TRUE(inj.apply_task_kill(1.0));
    EXPECT_FALSE(inj.apply_task_kill(1.1));
    EXPECT_TRUE(inj.has_fired());
}

TEST(FcsStackOverflow, TargetEnumPropagates) {
    fcs::StackOverflowFault cfg;
    cfg.target = fcs::StackOverflowTarget::Navigation;
    fcs::StackOverflowFaultInjector inj(cfg);
    EXPECT_EQ(inj.cfg().target, fcs::StackOverflowTarget::Navigation);

    cfg.target = fcs::StackOverflowTarget::Allocator;
    fcs::StackOverflowFaultInjector inj2(cfg);
    EXPECT_EQ(inj2.cfg().target, fcs::StackOverflowTarget::Allocator);
}

TEST(FcsStackOverflow, ResetClearsFiredFlag) {
    fcs::StackOverflowFault cfg;
    cfg.t_start_s = 1.0;
    fcs::StackOverflowFaultInjector inj(cfg);

    EXPECT_TRUE(inj.apply_task_kill(1.0));
    inj.reset();
    EXPECT_FALSE(inj.has_fired());
    EXPECT_TRUE(inj.apply_task_kill(1.0));  // re-fires after reset
}

// ── H.4 wcet_violation ──────────────────────────────────────────────

TEST(FcsWcetViolation, DefaultsMatchHeader) {
    fcs::WcetViolationFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.delay_factor, 2.0);
    EXPECT_EQ(cfg.affected_ticks, 1);
    EXPECT_EQ(cfg.mode, fcs::WcetMode::Stretch);
}

TEST(FcsWcetViolation, StretchesDtOnFirstTick) {
    fcs::WcetViolationFault cfg;
    cfg.t_start_s = 1.0;
    cfg.delay_factor = 3.0;
    cfg.affected_ticks = 1;
    fcs::WcetViolationFaultInjector inj(cfg);

    const Scalar nominal = 0.01;
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.5, nominal), nominal);  // pre-trigger
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(1.0, nominal), nominal * 3.0);  // fires
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(1.1, nominal), nominal);  // exhausted
    EXPECT_EQ(inj.ticks_perturbed(), 1);
}

TEST(FcsWcetViolation, MultiTickWindowExhaustsCounter) {
    fcs::WcetViolationFault cfg;
    cfg.t_start_s = 0.0;
    cfg.delay_factor = 2.0;
    cfg.affected_ticks = 3;
    fcs::WcetViolationFaultInjector inj(cfg);

    const Scalar nominal = 0.01;
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.1, nominal), nominal * 2.0);
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.2, nominal), nominal * 2.0);
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.3, nominal), nominal * 2.0);
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.4, nominal), nominal);  // exhausted
    EXPECT_EQ(inj.ticks_perturbed(), 3);
}

TEST(FcsWcetViolation, EnvelopeClampDelayFactor) {
    // Below 1 → clamped to 1 (no-op effect)
    fcs::WcetViolationFault cfg;
    cfg.t_start_s = 0.0;
    cfg.delay_factor = 0.5;  // pathological — Pydantic would reject;
                              // C++ defensively clamps
    cfg.affected_ticks = 1;
    fcs::WcetViolationFaultInjector inj(cfg);
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.0, 0.01), 0.01);  // clamped to nominal

    // Above 10 → clamped to 10
    fcs::WcetViolationFault cfg2;
    cfg2.t_start_s = 0.0;
    cfg2.delay_factor = 50.0;
    cfg2.affected_ticks = 1;
    fcs::WcetViolationFaultInjector inj2(cfg2);
    EXPECT_DOUBLE_EQ(inj2.apply_tick_delay(0.0, 0.01), 0.01 * 10.0);
}

TEST(FcsWcetViolation, ResetRestoresWindow) {
    fcs::WcetViolationFault cfg;
    cfg.t_start_s = 0.0;
    cfg.delay_factor = 2.0;
    cfg.affected_ticks = 2;
    fcs::WcetViolationFaultInjector inj(cfg);

    (void)inj.apply_tick_delay(0.0, 0.01);
    (void)inj.apply_tick_delay(0.1, 0.01);
    EXPECT_EQ(inj.ticks_perturbed(), 2);
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.2, 0.01), 0.01);  // exhausted

    inj.reset();
    EXPECT_EQ(inj.ticks_perturbed(), 0);
    EXPECT_DOUBLE_EQ(inj.apply_tick_delay(0.0, 0.01), 0.01 * 2.0);  // restored
}

// ── FcsFaultManager — dispatcher integration ────────────────────────

TEST(FcsFaultManager, EmptyConfigAnyFalse) {
    fcs::FcsFaultConfig cfg;
    EXPECT_FALSE(cfg.any());
}

TEST(FcsFaultManager, AnyTrueWithSingleFault) {
    fcs::FcsFaultConfig cfg;
    fcs::WatchdogTimeoutFault wd;
    wd.t_start_s = 1.0;
    cfg.watchdog_timeout = wd;
    EXPECT_TRUE(cfg.any());
}

TEST(FcsFaultManager, PreTickReturnsResetOnceThenIdle) {
    fcs::FcsFaultConfig cfg;
    fcs::WatchdogTimeoutFault wd;
    wd.t_start_s = 1.0;
    wd.recovery_delay_s = 0.05;
    cfg.watchdog_timeout = wd;

    fcs::FcsFaultManager mgr(cfg);
    auto a0 = mgr.step_pre_tick(0.5);
    EXPECT_FALSE(a0.should_reset_state);

    auto a1 = mgr.step_pre_tick(1.0);
    EXPECT_TRUE(a1.should_reset_state);
    EXPECT_DOUBLE_EQ(a1.watchdog_recovery_s, 0.05);

    auto a2 = mgr.step_pre_tick(1.1);
    EXPECT_FALSE(a2.should_reset_state);  // one-shot latched
}

TEST(FcsFaultManager, StateCorruptionPoisonsTargetField) {
    fcs::FcsFaultConfig cfg;
    fcs::MathNanFault nan;
    nan.t_start_s = 0.5;
    nan.target = fcs::NanTarget::Velocity;
    cfg.math_nan = nan;

    fcs::FcsFaultManager mgr(cfg);
    jihad::sim::SimSnapshot snap{};
    snap.vel_ned = jihad::Vector3(10.0, 20.0, 30.0);

    mgr.apply_state_corruption(0.5, snap);
    EXPECT_TRUE(std::isnan(snap.vel_ned(0)));
}

TEST(FcsFaultManager, ComputePerturbedDtUsesWcetInjector) {
    fcs::FcsFaultConfig cfg;
    fcs::WcetViolationFault wv;
    wv.t_start_s = 0.0;
    wv.delay_factor = 4.0;
    wv.affected_ticks = 1;
    cfg.wcet_violation = wv;

    fcs::FcsFaultManager mgr(cfg);
    EXPECT_DOUBLE_EQ(mgr.compute_perturbed_dt(0.0, 0.01), 0.04);
    EXPECT_DOUBLE_EQ(mgr.compute_perturbed_dt(0.1, 0.01), 0.01);  // exhausted
}

TEST(FcsFaultManager, ResetClearsAllInjectorState) {
    fcs::FcsFaultConfig cfg;
    fcs::WatchdogTimeoutFault wd;
    wd.t_start_s = 1.0;
    cfg.watchdog_timeout = wd;
    fcs::StackOverflowFault st;
    st.t_start_s = 1.0;
    cfg.stack_overflow = st;
    fcs::WcetViolationFault wv;
    wv.t_start_s = 0.0;
    wv.delay_factor = 2.0;
    wv.affected_ticks = 1;
    cfg.wcet_violation = wv;

    fcs::FcsFaultManager mgr(cfg);
    auto a = mgr.step_pre_tick(1.0);
    EXPECT_TRUE(a.should_reset_state);
    EXPECT_EQ(a.killed_subsystem, 'C');  // default target
    EXPECT_GT(mgr.compute_perturbed_dt(0.0, 0.01), 0.01);

    mgr.reset();
    auto a2 = mgr.step_pre_tick(1.0);
    EXPECT_TRUE(a2.should_reset_state);  // re-fires after reset
    EXPECT_GT(mgr.compute_perturbed_dt(0.0, 0.01), 0.01);  // window restored
}
