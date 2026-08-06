// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-WATCHDOG-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/fcs_faults/watchdog_timeout_fault_injector.hpp
//
// H.1 watchdog_timeout — J-FAULT.9.1 (Phase 9, 2026-06-07).
//
// Simulates a hardware-watchdog-induced flight-computer reset mid-flight.
// At `t_start_s` the injector signals the Simulator to perform a "warm
// reset" of the navigation + control state:
//
//   * EKF state is re-initialised from the most recent SimSnapshot
//     (the truth state is the best the post-reset FCS can do — Rule
//     #36 honest: a real FCS would start from sensor readings, which
//     would have unknown bias until the next bias-estimation cycle).
//
//   * Control state (integrators, anti-windup state, gain schedules)
//     is reset to its t=0 baseline.
//
//   * The reset takes `recovery_delay_s` seconds during which the
//     control output is held at zero (open-loop free flight — the
//     duration models the IWDG reset + RTOS boot + EKF warm-up).
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator does NOT actually reboot. It only resets the
//     EKF + control state — the underlying truth state vector (the
//     rigid-body integrator) is untouched.
//   * On the real embedded target the watchdog reset would also clear
//     RAM (modulo backup SRAM regions). Modelling that fidelity needs
//     the embedded twin's `stm32h7_fault_dump` driver; deferred to
//     `MOCK_DEBT::fcs-watchdog-embedded-fidelity-pending`.
//
// One-shot: returns true ONCE on the trigger tick, then false forever
// (the Simulator handles the multi-tick recovery via its own state
// machine, not via repeated injector dispatch).
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s before activation.
//   * Rule #20 — deterministic: same t_start_s ⇒ same trigger tick.
//   * Rule #30 — apply_reset returns false when !is_active.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/fcs_faults/i_fcs_fault_injector.hpp"

#include <cmath>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::fcs_faults {

/// POD config (operator-supplied).
struct WatchdogTimeoutFault {
    /// Mission time (s) at which the watchdog-induced reset fires.
    Scalar t_start_s = 0.0;
    /// Duration (s) the FCS is unavailable during reboot + warm-up.
    /// During this window the autopilot output is held at zero. Real
    /// STM32H7 IWDG reset + RTOS boot + EKF warm-up is ~50-200 ms;
    /// default 0.1 s sits mid-range.
    Scalar recovery_delay_s = 0.1;
};

class WatchdogTimeoutFaultInjector final : public IFcsFaultInjector {
public:
    explicit WatchdogTimeoutFaultInjector(const WatchdogTimeoutFault& cfg) noexcept
        : cfg_(cfg) {}

    [[nodiscard]] bool apply_reset(Scalar t_now_s) noexcept override {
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
        return "watchdog_timeout";
    }
    [[nodiscard]] std::string describe() const override {
        return "H.1 watchdog_timeout — forced FCS reset at t_start_s with "
               + std::to_string(cfg_.recovery_delay_s) + "s recovery window";
    }

    [[nodiscard]] const WatchdogTimeoutFault& cfg() const noexcept {
        return cfg_;
    }
    [[nodiscard]] bool has_fired() const noexcept { return fired_; }

private:
    WatchdogTimeoutFault cfg_;
    bool fired_ = false;  // one-shot guard
};

}  // namespace jihad::sim::fault_injection::fcs_faults
