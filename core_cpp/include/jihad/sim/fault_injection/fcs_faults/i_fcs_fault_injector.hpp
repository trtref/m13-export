// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/fcs_faults/i_fcs_fault_injector.hpp
//
// Phase 9 sub-interface for Category-H FCS (Flight Control Computer) faults
// — the FOURTH sub-interface family after Phase 1 sensor (A.*), Phase 2
// actuator (B.*), and Phase 3 engine (C.*) — per Rule #24 open-closed.
//
// Phase 9 scope (4 FCS fault types — H.1-H.4):
//
//   * H.1 watchdog_timeout (J-FAULT.9.1) — flight computer hangs ⇒ the
//     hardware watchdog asserts a reset, the FCS reboots, EKF + control
//     state are re-initialised mid-flight. Tests whether the autopilot
//     can re-acquire stable flight after a forced reset.
//
//   * H.2 math_nan        (J-FAULT.9.2) — a numeric operation produces
//     NaN (0/0, sqrt(-1), log(0)). NaN propagates through every
//     downstream calculation (NaN + anything = NaN, NaN > X = false).
//     Tests whether the navigation + control stack has sanitisation
//     barriers (Rule #12 isfinite checks) that catch + recover before
//     the actuators receive a NaN command.
//
//   * H.3 stack_overflow  (J-FAULT.9.3) — a function call chain exceeds
//     the per-task stack budget (typically 256 KiB on STM32H7). The
//     RTOS catches the violation + kills the offending task; survival
//     depends on whether the system has redundant task instances or
//     graceful degradation.
//
//   * H.4 wcet_violation  (J-FAULT.9.4) — a tick's execution time
//     exceeds its Worst-Case Execution Time budget (e.g. 1 ms tick
//     takes 2 ms). The scheduler logs an overrun + skips the next
//     tick to catch up; tests whether the EKF + control survive
//     non-uniform dt.
//
// (A fifth fault type, memory ECC error, was REMOVED permanently per
// operator decision 2026-06-19 — the host simulator's flat-memory model
// cannot meaningfully simulate a hardware STM32H7 ECC fault, and the
// embedded-twin replay path was declined. It is no longer a planned fault.)
//
// UNLIKE the other 3 sub-interfaces
// ─────────────────────────────────
//
//   * Sensor / actuator / engine injectors target ONE concrete model
//     (ImuModel / ActuatorModel / IPropulsionSource). FCS faults
//     target the SIMULATOR ITSELF — the EKF reset hook for watchdog,
//     the snapshot NaN poisoning for math_nan, the task-kill
//     simulation for stack_overflow, the tick-delay simulation for
//     wcet_violation.
//
//   * No single per-injector "apply()" signature fits all 4 dispatch
//     styles. We follow the engine_faults precedent (distinct named
//     methods, default no-op virtuals) so each concrete injector
//     overrides only the method that matches its mechanism:
//
//       - `apply_reset(t)`         → watchdog_timeout
//       - `apply_nan(t, state)`    → math_nan
//       - `apply_task_kill(t)`     → stack_overflow
//       - `apply_tick_delay(t,dt)` → wcet_violation
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — `design_only` header; never compiled into flight binary.
//   * Rule #12 — every override `isfinite()`-guards inputs.
//   * Rule #13 — overrides return void; misconfiguration caught at the
//     Pydantic boundary (`_FaultWatchdog/Nan/Stack/Wcet` validators).
//   * Rule #20 — deterministic given inputs (no hidden RNG state).
//   * Rule #28 — default no-op for every dispatch method (Liskov
//     non-pure interface).
//   * Rule #30 — every override MUST be a no-op when `!is_active(t)`.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/i_fault_injector.hpp"

namespace jihad::sim {
class Simulator;  // forward declared — state-reset hook
struct SimSnapshot;  // forward declared — NaN-poisoning hook
}  // namespace jihad::sim

namespace jihad::sim::fault_injection::fcs_faults {

class IFcsFaultInjector : public IFaultInjector {
public:
    /// H.1 watchdog_timeout dispatch. Override in injectors that force
    /// a flight-computer reset mid-flight. The Simulator interprets a
    /// non-zero return as "trigger an EKF + control state reset on
    /// this tick".
    ///
    /// Default: no-op (false). Concrete H.1 injector returns true ONCE
    /// when t crosses `t_start_s`, then false on subsequent ticks
    /// (one-shot semantics — a real watchdog reset only fires once).
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30).
    [[nodiscard]] virtual bool apply_reset(Scalar t_now_s) noexcept {
        (void)t_now_s;
        return false;
    }

    /// H.2 math_nan dispatch. Override in injectors that corrupt a
    /// specific Simulator state field with NaN at `t_start_s`. The
    /// caller passes a mutable SimSnapshot reference; the injector
    /// chooses WHICH field to poison based on its config (target
    /// enum: position / velocity / attitude / angular_rate).
    ///
    /// Default: no-op. Concrete H.2 injector mutates exactly one
    /// field per call.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30).
    virtual void apply_nan(Scalar t_now_s, SimSnapshot& snap) noexcept {
        (void)t_now_s;
        (void)snap;
    }

    /// H.3 stack_overflow dispatch. Override in injectors that
    /// simulate a task-kill event. Returns true ONCE when t crosses
    /// `t_start_s` to signal the Simulator to (a) log the kill in the
    /// audit trail, (b) skip the affected subsystem for `recovery_ticks`
    /// ticks (default 1), (c) re-init the subsystem after recovery.
    ///
    /// Default: no-op (false). Concrete H.3 injector returns true on
    /// the trigger tick, false afterward.
    [[nodiscard]] virtual bool apply_task_kill(Scalar t_now_s) noexcept {
        (void)t_now_s;
        return false;
    }

    /// H.4 wcet_violation dispatch. Override in injectors that
    /// simulate a tick taking longer than its WCET budget. Returns
    /// the perturbed dt (typically `nominal_dt * delay_factor`) for
    /// the affected tick; default returns nominal_dt unchanged.
    ///
    /// The Simulator can either (a) feed the perturbed dt to the EKF
    /// (testing dt-robustness) or (b) skip the next tick to catch up
    /// (testing scheduler recovery). The concrete injector's mode
    /// field selects between these two behaviours.
    ///
    /// Default: returns nominal_dt unchanged.
    [[nodiscard]] virtual Scalar apply_tick_delay(Scalar t_now_s,
                                                   Scalar nominal_dt_s) noexcept {
        (void)t_now_s;
        return nominal_dt_s;
    }

    /// FCS fault category — sub-interface owns the override so concrete
    /// derived classes inherit the right tag without each overriding.
    /// Maps to `FaultCategory::Fcs` = 'H' per the canonical taxonomy
    /// (`FAULT_TAXONOMY.yaml` + `i_fault_injector.hpp` enum).
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Fcs;
    }
};

}  // namespace jihad::sim::fault_injection::fcs_faults
