// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-POWER-MANAGER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/power_faults/power_fault_manager.cpp
//
// J-FAULT.8.0 (Phase 8 foundation, 2026-06-07) — out-of-line bodies
// for the PowerFaultManager dispatcher. Mirrors
// `fcs_fault_manager.cpp` structurally.
//
// REGISTER IN: core_cpp/CMakeLists.txt line ~193 (next to
//              engine_fault_manager.cpp + fcs_fault_manager.cpp).
//              The parent merge will add the following SOURCES entry:
//
//                  src/sim/fault_injection/power_faults/power_fault_manager.cpp
//
// REGISTER TEST IN: core_cpp/tests/CMakeLists.txt line ~1196 (next
//              to test_fcs_fault_injection). The parent merge will
//              add a new add_executable + target_link_libraries +
//              gtest_discover_tests block for test_power_fault_injection.

#include "jihad/sim/fault_injection/power_faults/power_fault_manager.hpp"

#include <cmath>

namespace jihad::sim::fault_injection::power_faults {

PowerFaultManager::PowerFaultManager(const PowerFaultConfig& cfg) {
    if (cfg.battery_sag) {
        battery_sag_ =
            std::make_unique<BatterySagFaultInjector>(*cfg.battery_sag);
    }
    if (cfg.bus_undervoltage) {
        bus_undervoltage_ = std::make_unique<BusUndervoltageFaultInjector>(
            *cfg.bus_undervoltage);
    }
    if (cfg.power_surge) {
        power_surge_ =
            std::make_unique<PowerSurgeFaultInjector>(*cfg.power_surge);
    }
}

PowerFaultManager::~PowerFaultManager() = default;

void PowerFaultManager::step(Scalar t_now_s) noexcept {
    // Seed the accumulator at this tick's starting voltage. Each
    // tick reflects ONLY the current tick's fault contribution —
    // we never propagate the prior tick's `current_bus_voltage_V_`
    // forward (the perturbation is time-keyed, not state-keyed).
    //
    // Rule #12 — if the nominal is somehow non-finite (config bug)
    // we refuse to step and leave the accumulator untouched. The
    // caller reads `bus_voltage_V()` next and sees the last good
    // value (the manager's invariant is "accumulator is always
    // finite"). The Pydantic boundary should prevent this; the
    // C++ guard is defence-in-depth.
    if (!std::isfinite(nominal_bus_voltage_V_)) {
        return;
    }
    Scalar v = nominal_bus_voltage_V_;

    // Order matters — see the chaining doc on each injector header.
    //
    //   1. G.1 battery_sag — multiplicative scaling toward target.
    //   2. G.2 bus_undervoltage — FORCE to brownout floor (overrides
    //      whatever G.1 wrote; matches reality where the regulator
    //      dropout dominates the battery's intent).
    //   3. G.3 power_surge — additive transient spike on top of
    //      whatever the bus is at that microsecond.
    //
    // Each injector internally guards on `is_active(t_now_s)` so
    // pre-window calls are cheap no-ops.
    if (battery_sag_) {
        (void)battery_sag_->apply_voltage_perturbation(t_now_s, v);
    }
    if (bus_undervoltage_) {
        (void)bus_undervoltage_->apply_voltage_perturbation(t_now_s, v);
    }
    if (power_surge_) {
        (void)power_surge_->apply_voltage_perturbation(t_now_s, v);
    }

    // Rule #12 — if any injector somehow produced a non-finite
    // result (defensive — they all isfinite-guard themselves), do
    // NOT propagate to the accumulator. Hold the last good value.
    if (std::isfinite(v)) {
        current_bus_voltage_V_ = v;
    }
}

void PowerFaultManager::reset() noexcept {
    // Reset the accumulator to nominal so the next Monte Carlo
    // trial starts from the canonical baseline (Rule #20).
    current_bus_voltage_V_ = nominal_bus_voltage_V_;

    // The 3 power injectors are stateless today (no fired_ flag,
    // no remaining_ticks counter, no accumulators) — reset() is a
    // no-op on each. Honour the contract anyway so future stateful
    // power injectors plug in cleanly without a manager change.
    if (battery_sag_) {
        battery_sag_->reset();
    }
    if (bus_undervoltage_) {
        bus_undervoltage_->reset();
    }
    if (power_surge_) {
        power_surge_->reset();
    }
}

}  // namespace jihad::sim::fault_injection::power_faults
