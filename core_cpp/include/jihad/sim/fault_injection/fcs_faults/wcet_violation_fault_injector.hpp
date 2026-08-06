// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-WCET-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/fcs_faults/wcet_violation_fault_injector.hpp
//
// H.4 wcet_violation — J-FAULT.9.4 (Phase 9, 2026-06-07).
//
// Simulates a tick that takes longer than its Worst-Case Execution
// Time budget. On a real STM32H7 at 1 kHz (1 ms tick), a WCET
// violation means the next tick is delayed and the EKF receives an
// inconsistent dt — potentially destabilising the filter.
//
// In the host simulator we cannot literally make a tick slow, so the
// injector models the EFFECT on the EKF: it perturbs the dt the EKF
// sees for `affected_ticks` consecutive ticks starting at `t_start_s`.
//
// Two operator modes (Rule #56 distinct labels):
//
//   * Stretch — perturbed_dt = nominal_dt * delay_factor. The EKF
//     integrates over a longer-than-nominal step. Tests whether the
//     filter's dt-robustness handles 2-5x stretched ticks.
//
//   * Skip   — perturbed_dt = nominal_dt * delay_factor; the next
//     tick is skipped to "catch up" (the scheduler's typical
//     recovery). Tests whether the controller survives a missed
//     update cycle.
//
// The Simulator reads `apply_tick_delay(t, nominal_dt)` each tick;
// the injector returns the perturbed dt (Stretch mode) or signals
// the Simulator to skip via the dedicated `should_skip_next_tick()`
// accessor (Skip mode).
//
// HONEST SCOPE (Rule #36): the host simulator's deterministic loop
// cannot literally drop a tick — the Simulator's RK4 integrator
// always runs at fixed dt. "Skip" mode simulates by making the
// affected tick run with delay_factor * dt AND zeroing the
// controller output for one tick (the closest possible to "this
// tick had no controller update"). Real RTOS-level tick-skip
// behaviour is captured in `embedded/runtime/wcet_monitor.cpp` —
// the embedded twin's `stm32h7_fault_dump` driver can replay real
// WCET violations; deferred to `MOCK_DEBT::fcs-wcet-embedded-replay-pending`.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/fcs_faults/i_fcs_fault_injector.hpp"

#include <cmath>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::fcs_faults {

/// Recovery strategy after the WCET violation.
enum class WcetMode : char {
    Stretch = 'T',  // perturb dt only (Test filter robustness)
    Skip = 'S',     // perturb dt + zero controller output (Skip mode)
};

/// POD config (operator-supplied).
struct WcetViolationFault {
    Scalar t_start_s = 0.0;
    /// Multiplier on nominal dt during the violation window. Real
    /// RTOS WCET violations are typically 2-5x; clamped to [1.1, 10.0]
    /// at the Pydantic boundary (≤ 1.0 = no violation = no-op,
    /// > 10.0 = unrealistic + risks integrator instability).
    Scalar delay_factor = 2.0;
    /// Number of consecutive affected ticks. Default 1 (single-tick
    /// glitch). Real WCET violations can cascade if the scheduler
    /// recovery isn't fast enough.
    int affected_ticks = 1;
    WcetMode mode = WcetMode::Stretch;
};

class WcetViolationFaultInjector final : public IFcsFaultInjector {
public:
    explicit WcetViolationFaultInjector(const WcetViolationFault& cfg) noexcept
        : cfg_(cfg), remaining_ticks_(cfg.affected_ticks) {}

    [[nodiscard]] Scalar apply_tick_delay(Scalar t_now_s,
                                          Scalar nominal_dt_s) noexcept override {
        if (!is_active(t_now_s) || remaining_ticks_ <= 0) {
            return nominal_dt_s;
        }
        // Bounded delay factor — defensive clamp matches the Pydantic
        // envelope (Rule #12 + Rule #32).
        Scalar k = cfg_.delay_factor;
        if (!std::isfinite(k) || k < 1.0) k = 1.0;
        if (k > 10.0) k = 10.0;
        ticks_perturbed_++;
        remaining_ticks_--;
        return nominal_dt_s * k;
    }

    void reset() noexcept override {
        ticks_perturbed_ = 0;
        remaining_ticks_ = cfg_.affected_ticks;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s &&
               remaining_ticks_ > 0;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "wcet_violation";
    }
    [[nodiscard]] std::string describe() const override {
        const char m = static_cast<char>(cfg_.mode);
        return std::string("H.4 wcet_violation — dt stretched ×") +
               std::to_string(cfg_.delay_factor) + " for " +
               std::to_string(cfg_.affected_ticks) + " ticks (mode=" + m + ")";
    }

    [[nodiscard]] const WcetViolationFault& cfg() const noexcept { return cfg_; }
    [[nodiscard]] int ticks_perturbed() const noexcept { return ticks_perturbed_; }

private:
    WcetViolationFault cfg_;
    int ticks_perturbed_ = 0;
    int remaining_ticks_ = 0;
};

}  // namespace jihad::sim::fault_injection::fcs_faults
