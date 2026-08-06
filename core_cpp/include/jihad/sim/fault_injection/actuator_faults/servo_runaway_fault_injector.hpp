// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/servo_runaway_fault_injector.hpp
//
// B.2 servo_runaway — single fin servo drives to its mechanical stop
// ignoring commands. Worst-case control authority drain. From
// `t_start_s` onward, the fin is locked at `direction * delta_max`
// (where `direction = ±1`); the fin physically traverses to the stop
// at its normal servo rate and then sits there.
//
// J-FAULT.2.1B (Phase 2 sub-session 2, 2026-06-06) — second actuator
// fault. REUSES the same R4.4.3 `ActuatorModel::jam_fin(idx, angle)`
// mechanism as B.1 servo_stuck (Rule #23). The only difference from
// B.1 is the target angle: instead of an operator-chosen value, the
// runaway fault always targets the mechanical stop, queried from the
// model at apply() time (so the fault honours whatever delta_max the
// operator configured for this rocket). The existing `jam_fin` clamp
// to `[delta_min, delta_max]` keeps the saturation flags honest.
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 contract).
// * At first call with `t_now_s >= t_start_s`: queries the model's
//   `delta_max()` / `delta_min()` and calls `actuator.jam_fin(
//   cfg.fin_idx, direction == +1 ? delta_max : delta_min)` once. The
//   armed_ flag prevents re-jamming on subsequent ticks.
// * On `reset()`: clears the armed flag. The manager calls
//   `actuator.release_fin(cfg.fin_idx)` separately so the next trial
//   can re-arm at t_start.
//
// Config validation lives at the Pydantic boundary
// (`_FaultServoRunaway` in `py_glue/m13_py/server/gnc_config.py`).
// Rule #13 — the C++ side trusts the validated input; the Pydantic
// `direction` is constrained to `{-1, +1}` and `fin_idx` to `[0, 3]`.

#pragma once

#include "jihad/sim/fault_injection/actuator_faults/i_actuator_fault_injector.hpp"
#include "jihad/dynamics/actuator.hpp"

#include <cmath>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── ServoRunawayFault config ──────────────────────────────────────────
//
// Lives in `jihad::dynamics` namespace alongside `ServoStuckFault`
// (Rule #23 — actuator-fault PODs cluster with the actuator model).
//
// Two fields:
//   * t_start_s     — activation time (s, ≥ 0)
//   * fin_idx       — 0-based fin index to drive (n_actuators is hard-
//                     clamped to 4 in presets.build_simulator, so valid
//                     indices are 0..3)
//   * direction     — +1 or -1, picks `delta_max` or `delta_min` as the
//                     target. No magnitude field — the magnitude is the
//                     model's mechanical stop (queried via delta_max() /
//                     delta_min() at apply() time).
struct ServoRunawayFault {
    Scalar t_start_s = 0.0;     ///< activation time (s)
    int fin_idx = 0;            ///< 0-based fin index
    int direction = 1;          ///< +1 ⇒ delta_max, -1 ⇒ delta_min
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class ServoRunawayFaultInjector final : public IActuatorFaultInjector {
public:
    explicit ServoRunawayFaultInjector(jihad::dynamics::ServoRunawayFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override {
        // The manager calls `actuator.release_fin(cfg.fin_idx)`
        // separately so the next trial can re-arm at t_start.
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "servo_runaway";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "servo_runaway: fin=" << cfg_.fin_idx
           << " direction=" << (cfg_.direction >= 0 ? "+" : "-")
           << " t_start_s=" << cfg_.t_start_s;
        return os.str();
    }

    void apply(jihad::dynamics::ActuatorModel& actuator,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent — only jam once per arm cycle
        // Target the mechanical stop in the direction the operator
        // chose. delta_max() / delta_min() are queried from THIS
        // actuator so per-rocket envelopes are honoured (e.g. a
        // tactical missile with ±15° fins vs an HGV with ±30°).
        const Scalar target =
            cfg_.direction >= 0 ? actuator.delta_max() : actuator.delta_min();
        if (cfg_.fin_idx < 0 || cfg_.fin_idx >= actuator.n_actuators() ||
            !std::isfinite(target)) {
            // Pydantic validates fin_idx before this injector is
            // constructed; this guard keeps freestanding flight
            // builds free of exception handlers.
            armed_ = true;
            return;
        }
        actuator.jam_fin(cfg_.fin_idx, target);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::ServoRunawayFault& config() const noexcept {
        return cfg_;
    }

private:
    jihad::dynamics::ServoRunawayFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::actuator_faults
