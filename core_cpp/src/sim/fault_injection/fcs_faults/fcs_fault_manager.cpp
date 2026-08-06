// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-MANAGER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/fcs_faults/fcs_fault_manager.cpp
//
// J-FAULT.9.0 (Phase 9 foundation, 2026-06-07) — out-of-line bodies for
// the FcsFaultManager dispatcher. Mirrors `engine_fault_manager.cpp`.

#include "jihad/sim/fault_injection/fcs_faults/fcs_fault_manager.hpp"

#include "jihad/sim/simulator.hpp"  // SimSnapshot full definition for apply_state_corruption + math_nan apply_nan

#include <limits>

namespace jihad::sim::fault_injection::fcs_faults {

// ── MathNanFaultInjector::apply_nan (out-of-line per circular-include note in header)
//
// Poison ONE SimSnapshot field with NaN at `t_start_s`. The corrupted
// snapshot flows into the history log + the last_snap() accessor that
// the closed-loop EKF/control consumes — so the NaN propagates through
// every downstream calculation that doesn't isfinite-guard its input.
// Tests Rule #12 sanitisation barriers end-to-end.
void MathNanFaultInjector::apply_nan(Scalar t_now_s, SimSnapshot& snap) noexcept {
    if (!is_active(t_now_s) || fired_) {
        return;
    }
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    switch (cfg_.target) {
        case NanTarget::Position:
            snap.pos_ned(0) = nan;
            break;
        case NanTarget::Velocity:
            snap.vel_ned(0) = nan;
            break;
        case NanTarget::Attitude:
            // Poison the scalar component — the quaternion norm check
            // should catch this immediately.
            snap.quat(0) = nan;
            break;
        case NanTarget::AngularRate:
            snap.omega_body(0) = nan;
            break;
    }
    fired_ = true;
}

FcsFaultManager::FcsFaultManager(const FcsFaultConfig& cfg) {
    if (cfg.watchdog_timeout) {
        watchdog_timeout_ = std::make_unique<WatchdogTimeoutFaultInjector>(
            *cfg.watchdog_timeout);
    }
    if (cfg.math_nan) {
        math_nan_ = std::make_unique<MathNanFaultInjector>(*cfg.math_nan);
    }
    if (cfg.stack_overflow) {
        stack_overflow_ = std::make_unique<StackOverflowFaultInjector>(
            *cfg.stack_overflow);
    }
    if (cfg.wcet_violation) {
        wcet_violation_ = std::make_unique<WcetViolationFaultInjector>(
            *cfg.wcet_violation);
    }
}

FcsFaultManager::~FcsFaultManager() = default;

PreTickActions FcsFaultManager::step_pre_tick(Scalar t_now_s) noexcept {
    PreTickActions out;
    if (watchdog_timeout_ && watchdog_timeout_->apply_reset(t_now_s)) {
        out.should_reset_state = true;
        out.watchdog_recovery_s = watchdog_timeout_->cfg().recovery_delay_s;
    }
    if (stack_overflow_ && stack_overflow_->apply_task_kill(t_now_s)) {
        out.killed_subsystem = static_cast<char>(stack_overflow_->cfg().target);
        out.stack_recovery_ticks = stack_overflow_->cfg().recovery_ticks;
    }
    return out;
}

void FcsFaultManager::apply_state_corruption(Scalar t_now_s,
                                              SimSnapshot& snap) noexcept {
    if (math_nan_) {
        math_nan_->apply_nan(t_now_s, snap);
    }
}

Scalar FcsFaultManager::compute_perturbed_dt(Scalar t_now_s,
                                              Scalar nominal_dt_s) noexcept {
    if (wcet_violation_) {
        return wcet_violation_->apply_tick_delay(t_now_s, nominal_dt_s);
    }
    return nominal_dt_s;
}

void FcsFaultManager::reset() noexcept {
    if (watchdog_timeout_) watchdog_timeout_->reset();
    if (math_nan_) math_nan_->reset();
    if (stack_overflow_) stack_overflow_->reset();
    if (wcet_violation_) wcet_violation_->reset();
}

}  // namespace jihad::sim::fault_injection::fcs_faults
