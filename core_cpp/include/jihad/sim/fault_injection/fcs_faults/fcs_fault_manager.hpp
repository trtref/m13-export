// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-MANAGER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/fcs_faults/fcs_fault_manager.hpp
//
// J-FAULT.9.0 (Phase 9 foundation, 2026-06-07) — bridge between the
// flight_essential Simulator + the design_only FCS fault injectors.
//
// Mirrors the Phase 3 `EngineFaultManager` structurally: the
// Simulator owns a `unique_ptr<FcsFaultManager>` (null when no
// faults configured ⇒ Rule #20 bit-exact baseline), constructs it
// AFTER `set_fcs_fault_config` is called, then queries it per-tick
// at THREE distinct hook points:
//
//   1. `step_pre_tick(t)` — Before the EKF + control update.
//      Returns a `PreTickActions` POD telling the Simulator:
//        * should_reset_state — H.1 watchdog_timeout fired
//        * killed_subsystem  — H.3 stack_overflow fired (which task)
//
//   2. `apply_state_corruption(t, snap)` — After the truth-state
//      snapshot is built, BEFORE it's fed to the EKF/control. The
//      manager dispatches to H.2 math_nan to poison the chosen field.
//
//   3. `compute_perturbed_dt(t, nominal_dt)` — Before the EKF predict
//      step. The manager dispatches to H.4 wcet_violation to return
//      the stretched dt.
//
// Why a manager class (Rule #6 design)
// ────────────────────────────────────
//
// The Simulator is flight_essential — its header MUST NOT depend on
// design_only fault headers. The manager isolates the fault state +
// dispatch in design_only territory; the Simulator only sees an
// opaque `set_fcs_fault_config` setter + 3 query methods that hide
// the dispatch detail.
//
// Lifecycle
// ─────────
//
//   * Constructed at sim setup when `cfg.any()` returns true.
//   * `reset()` is called between Monte Carlo trials to clear
//     per-injector fired_ flags + restore the wcet remaining_ticks
//     counter — without reset, fault state would leak across trials
//     (Rule #20 violation).
//   * Lives as `unique_ptr<FcsFaultManager>` on the Simulator;
//     destroyed at sim teardown.
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — every member injector is design_only; this manager
//     transitively design_only (the Simulator's `unique_ptr<>` is
//     forward-declared in the flight header).
//   * Rule #20 — `apply_pre_tick` is deterministic given the same
//     (t, cfg) inputs.
//   * Rule #23 — single source for "dispatch all FCS faults this
//     tick"; no per-injector code duplicated in the Simulator.
//   * Rule #30 — every dispatch method is a no-op when the
//     underlying injector is inactive.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/fcs_faults/math_nan_fault_injector.hpp"
#include "jihad/sim/fault_injection/fcs_faults/stack_overflow_fault_injector.hpp"
#include "jihad/sim/fault_injection/fcs_faults/watchdog_timeout_fault_injector.hpp"
#include "jihad/sim/fault_injection/fcs_faults/wcet_violation_fault_injector.hpp"

#include <memory>
#include <optional>

namespace jihad::sim::fault_injection::fcs_faults {

// ── FcsFaultConfig (design_only POD) ────────────────────────────────
struct FcsFaultConfig {
    /// H.1 watchdog_timeout (J-FAULT.9.1) — hardware watchdog asserts
    /// FCS reset mid-flight. Pattern A — Simulator-state reset.
    std::optional<WatchdogTimeoutFault> watchdog_timeout;

    /// H.2 math_nan (J-FAULT.9.2) — NaN poisoning of a chosen
    /// SimSnapshot field. Pattern B — state corruption.
    std::optional<MathNanFault> math_nan;

    /// H.3 stack_overflow (J-FAULT.9.3) — RTOS task kill.
    /// Pattern C — subsystem disable.
    std::optional<StackOverflowFault> stack_overflow;

    /// H.4 wcet_violation (J-FAULT.9.4) — tick exceeds WCET budget.
    /// Pattern D — dt perturbation.
    std::optional<WcetViolationFault> wcet_violation;

    /// (A fifth fault, memory ECC error, was REMOVED permanently per
    /// operator decision 2026-06-19 — the host simulator's flat-memory
    /// model cannot meaningfully simulate a hardware STM32H7 ECC fault.)

    [[nodiscard]] bool any() const noexcept {
        return watchdog_timeout.has_value() || math_nan.has_value() ||
               stack_overflow.has_value() || wcet_violation.has_value();
    }
};

/// What the Simulator should do at the START of a tick (pre EKF update).
/// Computed by `step_pre_tick(t)`. All-false ⇒ no FCS action this tick.
struct PreTickActions {
    /// H.1 — watchdog reset fired this tick. Simulator should re-init
    /// EKF state from the current truth snapshot + zero controller
    /// integrators + suspend control output for `watchdog_recovery_s`.
    bool should_reset_state = false;
    /// Recovery duration (s) for the H.1 reset, copied from the cfg.
    Scalar watchdog_recovery_s = 0.0;

    /// H.3 — stack_overflow killed a task this tick. Simulator should
    /// freeze the named subsystem for `stack_recovery_ticks` ticks.
    /// `killed_subsystem` is one of {'N','G','C','A','_'} ('_' = none).
    char killed_subsystem = '_';
    int stack_recovery_ticks = 0;
};

// ── FcsFaultManager ─────────────────────────────────────────────────
class FcsFaultManager {
public:
    explicit FcsFaultManager(const FcsFaultConfig& cfg);
    ~FcsFaultManager();

    FcsFaultManager(const FcsFaultManager&) = delete;
    FcsFaultManager& operator=(const FcsFaultManager&) = delete;
    FcsFaultManager(FcsFaultManager&&) = delete;
    FcsFaultManager& operator=(FcsFaultManager&&) = delete;

    /// Pre-EKF tick dispatch — checks H.1 watchdog + H.3 stack_overflow.
    /// Returns the discrete actions the Simulator must take this tick.
    [[nodiscard]] PreTickActions step_pre_tick(Scalar t_now_s) noexcept;

    /// State-corruption dispatch — H.2 math_nan. Called AFTER the
    /// truth snapshot is built, BEFORE it reaches the EKF/control.
    void apply_state_corruption(Scalar t_now_s, SimSnapshot& snap) noexcept;

    /// dt-perturbation dispatch — H.4 wcet_violation. Called BEFORE
    /// the EKF predict step. Returns the (possibly stretched) dt
    /// the EKF should use this tick.
    [[nodiscard]] Scalar compute_perturbed_dt(Scalar t_now_s,
                                              Scalar nominal_dt_s) noexcept;

    /// Reset all injectors between Monte Carlo trials. Clears
    /// fired_ flags + restores wcet remaining_ticks counter +
    /// resets internal accumulators. Rule #20 requirement.
    void reset() noexcept;

    // Const accessors for diagnostics + tests.
    [[nodiscard]] const WatchdogTimeoutFaultInjector* watchdog_timeout()
        const noexcept {
        return watchdog_timeout_.get();
    }
    [[nodiscard]] const MathNanFaultInjector* math_nan() const noexcept {
        return math_nan_.get();
    }
    [[nodiscard]] const StackOverflowFaultInjector* stack_overflow()
        const noexcept {
        return stack_overflow_.get();
    }
    [[nodiscard]] const WcetViolationFaultInjector* wcet_violation()
        const noexcept {
        return wcet_violation_.get();
    }

private:
    std::unique_ptr<WatchdogTimeoutFaultInjector> watchdog_timeout_;
    std::unique_ptr<MathNanFaultInjector> math_nan_;
    std::unique_ptr<StackOverflowFaultInjector> stack_overflow_;
    std::unique_ptr<WcetViolationFaultInjector> wcet_violation_;
};

}  // namespace jihad::sim::fault_injection::fcs_faults
