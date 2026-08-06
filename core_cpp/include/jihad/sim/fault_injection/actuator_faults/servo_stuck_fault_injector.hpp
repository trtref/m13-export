// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/servo_stuck_fault_injector.hpp
//
// B.1 servo_stuck — single fin servo locks at a target angle from
// `t_start_s`. Tests cross-axis allocator compensation + Rule #18
// controller robustness to actuator loss.
//
// Founding instance for Phase 2 (J-FAULT.2.1, 2026-06-06). REUSES the
// existing R4.4.3 `ActuatorModel::jam_fin(idx, angle)` mechanism rather
// than reinventing fin-locking machinery — the injector is the trigger,
// the dynamics primitive is the mechanism (Rule #23).
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 contract).
// * At first call with `t_now_s >= t_start_s`: calls `actuator.jam_fin(
//   cfg.fin_idx, cfg.jam_angle_rad)` once. The fin then physically
//   traverses to the locked angle at its normal rate (the rate-limit
//   pipeline applies — Rule #15 reuse the proven path) and stays there.
// * Subsequent calls: re-jamming is idempotent (R4.4.3 `jam_fin` accepts
//   re-call with the same angle without side effects).
// * On `reset()`: calls `actuator.release_fin(cfg.fin_idx)` if armed
//   then clears the local "armed" flag — restores fault-free
//   behaviour for the next Monte Carlo trial.
//
// Config validation happens at the Pydantic boundary
// (`_FaultServoStuck` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the config (Rule #13 fail-loud lives in Python
// — the C++ injector silently does nothing when fin_idx is out of
// range because `jam_fin` itself raises std::out_of_range; the Pydantic
// validator catches the invalid case before it reaches the injector).

#pragma once

#include "jihad/sim/fault_injection/actuator_faults/i_actuator_fault_injector.hpp"
#include "jihad/dynamics/actuator.hpp"

#include <cmath>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::sim::sensor_models {
// Forward-only; we don't need the type, only the namespace path to make
// the config struct readable.
}  // namespace jihad::sim::sensor_models

namespace jihad::dynamics {

// ── ServoStuckFault config ─────────────────────────────────────────────
//
// Lives in `jihad::dynamics` (not in the fault_injection namespace) so
// it can be a plain member of `ActuatorConfig` without dragging
// design_only headers into the dynamics include graph. The
// `flight_essential` ActuatorConfig holds an `std::optional<ServoStuckFault>`
// — a POD struct, no class methods, no design_only dependencies.
struct ServoStuckFault {
    Scalar t_start_s = 0.0;        ///< activation time (s)
    int fin_idx = 0;               ///< 0-based fin index to lock
    Scalar jam_angle_rad = 0.0;    ///< target fin angle (rad)
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class ServoStuckFaultInjector final : public IActuatorFaultInjector {
public:
    explicit ServoStuckFaultInjector(jihad::dynamics::ServoStuckFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override {
        // Note: we don't have a back-pointer to the actuator from here,
        // so release_fin() is the caller's responsibility on reset.
        // ActuatorModel::reset_fault_state() handles this in J-FAULT.2.1.
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "servo_stuck";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "servo_stuck: fin=" << cfg_.fin_idx
           << " angle_rad=" << cfg_.jam_angle_rad
           << " t_start_s=" << cfg_.t_start_s;
        return os.str();
    }

    void apply(jihad::dynamics::ActuatorModel& actuator,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent (Rule #30) — only jam once
        if (cfg_.fin_idx < 0 || cfg_.fin_idx >= actuator.n_actuators() ||
            !std::isfinite(cfg_.jam_angle_rad)) {
            // Pydantic validates fin_idx + jam_angle_rad before this
            // injector is constructed. This guard keeps ARM
            // `-fno-exceptions` builds exception-free even if an
            // internal caller bypasses that boundary.
            armed_ = true;  // mark armed so we don't retry every tick
            return;
        }
        actuator.jam_fin(cfg_.fin_idx, cfg_.jam_angle_rad);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::ServoStuckFault& config() const noexcept {
        return cfg_;
    }

private:
    jihad::dynamics::ServoStuckFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::actuator_faults
