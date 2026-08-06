// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-MANAGER-001
// CATEGORY: design_only
//
// core_cpp/src/sim/fault_injection/environment_faults/environment_fault_manager.cpp
//
// J-FAULT.10.0 (Phase 10 foundation, 2026-06-07) — out-of-line bodies
// for the EnvironmentFaultManager dispatcher. Mirrors
// `power_fault_manager.cpp` structurally (simpler than comms because
// there is no RNG to seed — see the `seed()` docstring on the header
// for the documented zero-RNG contract).
//
// REGISTER IN: core_cpp/CMakeLists.txt line ~215 (next to
//              power_fault_manager.cpp). The parent merge will add
//              the following SOURCES entry:
//
//                  src/sim/fault_injection/environment_faults/environment_fault_manager.cpp
//
// REGISTER TEST IN: core_cpp/tests/CMakeLists.txt line ~1223 (next
//              to test_power_fault_injection). The parent merge will
//              add a new add_executable + target_link_libraries +
//              gtest_discover_tests block for
//              test_environment_fault_injection.

#include "jihad/sim/fault_injection/environment_faults/environment_fault_manager.hpp"

namespace jihad::sim::fault_injection::environment_faults {

EnvironmentFaultManager::EnvironmentFaultManager(
    const EnvironmentFaultConfig& cfg) {
    if (cfg.wind_gust) {
        wind_gust_ = std::make_unique<WindGustFaultInjector>(*cfg.wind_gust);
    }
    if (cfg.thermal_layer) {
        thermal_layer_ =
            std::make_unique<ThermalLayerFaultInjector>(*cfg.thermal_layer);
    }
    if (cfg.emi_interference) {
        emi_interference_ = std::make_unique<EmiInterferenceFaultInjector>(
            *cfg.emi_interference);
    }
    if (cfg.solar_flare) {
        solar_flare_ =
            std::make_unique<SolarFlareFaultInjector>(*cfg.solar_flare);
    }
}

EnvironmentFaultManager::~EnvironmentFaultManager() = default;

void EnvironmentFaultManager::step(Scalar t_now_s) noexcept {
    // I.3 + I.4 — window-based predicates. The dispatch return
    // value is consumed by the query accessors (`is_sensor_jammed`,
    // `is_solar_event_active`, `solar_severity`) on demand; calling
    // `apply_window` here advances no state (the injectors are
    // stateless on the window dimension — the per-call window-
    // membership test is the source of truth). We still call the
    // dispatch method for symmetry with the other 6 manager
    // structures + future-proofing (when a window injector grows
    // internal state, this call site already wires the per-tick
    // advance).
    if (emi_interference_) {
        (void)emi_interference_->apply_window(t_now_s);
    }
    if (solar_flare_) {
        (void)solar_flare_->apply_window(t_now_s);
    }

    // I.1 + I.2 — vector / scalar output dispatch. NOT called
    // here because the out-parameter is supplied by the caller
    // (the aero code's wind input for I.1, the atmosphere code's
    // density lookup for I.2). Dispatched on demand via
    // `wind_perturbation_ned(t, out)` + `density_multiplier(t, alt)`.
}

void EnvironmentFaultManager::reset() noexcept {
    // The 4 environment injectors are stateless today (no fired_
    // flag, no remaining_ticks counter, no accumulators) — reset()
    // is a no-op on each. Honour the contract anyway so future
    // stateful environment injectors plug in cleanly without a
    // manager change (Rule #20 — between MC trials).
    if (wind_gust_) wind_gust_->reset();
    if (thermal_layer_) thermal_layer_->reset();
    if (emi_interference_) emi_interference_->reset();
    if (solar_flare_) solar_flare_->reset();
}

}  // namespace jihad::sim::fault_injection::environment_faults
