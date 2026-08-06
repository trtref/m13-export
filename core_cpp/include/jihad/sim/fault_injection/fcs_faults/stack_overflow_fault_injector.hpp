// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-STACK-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/fcs_faults/stack_overflow_fault_injector.hpp
//
// H.3 stack_overflow — J-FAULT.9.3 (Phase 9, 2026-06-07).
//
// Simulates a per-task-stack-overflow event in the RTOS. On a real
// STM32H7 the RTOS detects the stack-canary violation, kills the
// offending task, then either (a) restarts it from clean state (the
// "graceful degradation" path) or (b) escalates to a system reset
// (the "catastrophic" path).
//
// In the host simulator we cannot actually overflow a stack, so the
// injector models the OBSERVABLE BEHAVIOUR: the affected subsystem
// is "killed" — its contribution to the current tick is zeroed —
// then re-initialised over `recovery_ticks` ticks.
//
// Target subsystem (operator chooses one):
//
//   * Navigation — EKF output is held at the last good state for
//     recovery_ticks; new measurements are ignored. The controller
//     sees stale nav state.
//
//   * Guidance — guidance command is held at last value for
//     recovery_ticks.
//
//   * Control   — controller output (fin commands) is zeroed for
//     recovery_ticks (open-loop free flight during recovery).
//
//   * Allocator — actuator allocator command is held at last value
//     (the autopilot still commands, but actuator mixing is frozen).
//
// One-shot: returns true ONCE on the trigger tick; the Simulator
// handles the multi-tick recovery via its own state machine.
//
// HONEST SCOPE (Rule #36): the host simulator cannot detect a real
// stack canary violation — this is a BEHAVIOURAL stand-in. Real
// stack-overflow detection lives in `embedded/runtime/wcet_monitor.cpp`
// + `embedded/runtime/rt_task.cpp` (Rule #22 maintainability) and
// fires at the RTOS level. Modelling the RTOS-level kill + restart
// in the host simulator needs an embedded twin replay — deferred to
// `MOCK_DEBT::fcs-stack-overflow-embedded-fidelity-pending`.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/fcs_faults/i_fcs_fault_injector.hpp"

#include <cmath>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::fcs_faults {

/// Which RTOS task to kill (operator chooses one).
enum class StackOverflowTarget : char {
    Navigation = 'N',
    Guidance = 'G',
    Control = 'C',
    Allocator = 'A',
};

/// POD config (operator-supplied).
struct StackOverflowFault {
    Scalar t_start_s = 0.0;
    StackOverflowTarget target = StackOverflowTarget::Control;
    /// Number of ticks the affected subsystem is "down". Default 1
    /// (single-tick blip — best case). Real RTOS kill + re-init is
    /// typically 10-50 ticks on a 1 kHz scheduler; operator can pick.
    /// Clamped to [1, 1000] in the Pydantic boundary.
    int recovery_ticks = 1;
};

class StackOverflowFaultInjector final : public IFcsFaultInjector {
public:
    explicit StackOverflowFaultInjector(const StackOverflowFault& cfg) noexcept
        : cfg_(cfg) {}

    [[nodiscard]] bool apply_task_kill(Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s) || fired_) {
            return false;
        }
        fired_ = true;
        return true;
    }

    void reset() noexcept override { fired_ = false; }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "stack_overflow";
    }
    [[nodiscard]] std::string describe() const override {
        const char tgt = static_cast<char>(cfg_.target);
        return std::string("H.3 stack_overflow — task kill at t_start_s target=") +
               tgt + " recovery_ticks=" + std::to_string(cfg_.recovery_ticks);
    }

    [[nodiscard]] const StackOverflowFault& cfg() const noexcept { return cfg_; }
    [[nodiscard]] bool has_fired() const noexcept { return fired_; }

private:
    StackOverflowFault cfg_;
    bool fired_ = false;
};

}  // namespace jihad::sim::fault_injection::fcs_faults
