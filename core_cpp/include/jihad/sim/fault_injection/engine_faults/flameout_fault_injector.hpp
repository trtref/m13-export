// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/flameout_fault_injector.hpp
//
// C.1 flameout — engine quits before the thrust curve naturally
// completes. The motor produces zero thrust + zero mass flow once
// `t_motor_clock >= cfg.t_start_s` (motor clock = sim time minus the
// drop-delay offset, matching `PropulsionInputs::t_s`).
//
// Founding instance for Phase 3 (J-FAULT.3.0 + J-FAULT.3.1, 2026-06-06).
// REUSES the NEW `IPropulsionSource::set_burn_terminator_s(t)` primitive
// added in the same session — a minimal addition to the flight_essential
// interface that defaults to a no-op so legacy consumers (and the
// AirBreathingDeckEngine path) stay bit-exact (Rule #20). PropulsionModel
// overrides it to short-circuit `evaluate()` once the motor clock crosses
// the terminator. The injector is the trigger; the propulsion primitive
// is the mechanism (Rule #23).
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 contract — `apply()` returns
//   early when `is_active(t_now_s)` is false).
// * At first call with `t_now_s >= t_start_s`: calls
//   `engine.set_burn_terminator_s(cfg.t_start_s)` once. The
//   PropulsionModel then returns zero `ThrustResult` from every
//   subsequent `evaluate()` where `in.t_s >= cfg.t_start_s`. The
//   Simulator's `motor_on` flag follows naturally (motor_on goes false
//   on the same tick the flameout activates).
// * Subsequent calls: re-arming is idempotent (the `armed_` flag
//   prevents re-issuing the override every tick — the engine's
//   `burn_terminator_s_` member is already set).
// * On `reset()`: clears the local `armed_` flag so a fresh Monte
//   Carlo trial starts un-fired. The corresponding engine override is
//   released by the `EngineFaultManager::reset()` orchestrator (which
//   calls `engine.clear_burn_terminator()` for any armed flameout
//   injector — see `engine_fault_manager.cpp::reset()`).
//
// Config validation happens at the Pydantic boundary
// (`_FaultFlameout` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the config (Rule #13 fail-loud lives in Python
// — `t_start_s < 0` or non-finite is rejected by the Pydantic
// validator before reaching the injector).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/propulsion_source.hpp"  // IPropulsionSource — set_burn_terminator_s call
#include "jihad/sim/fault_injection/engine_faults/i_engine_fault_injector.hpp"

#include <cmath>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── FlameoutFault config ───────────────────────────────────────────────
//
// Lives in `jihad::dynamics` (NOT in the fault_injection namespace) so
// it stays close to its target interface (`IPropulsionSource`) — the
// same convention as `ServoStuckFault` (B.1) which lives in
// `jihad::dynamics` next to its target `ActuatorConfig`.
struct FlameoutFault {
    /// Motor-clock time at which the engine flames out (s). Must be
    /// finite + non-negative (Pydantic boundary rejects negative +
    /// NaN/Inf). `t_start_s = 0` is a legitimate "flameout at
    /// ignition" scenario.
    Scalar t_start_s = 0.0;
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::engine_faults {

class FlameoutFaultInjector final : public IEngineFaultInjector {
public:
    explicit FlameoutFaultInjector(jihad::dynamics::FlameoutFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override {
        // The engine's `burn_terminator_s_` override is released by the
        // EngineFaultManager::reset() orchestrator (which holds the
        // engine reference); here we just clear the local armed flag.
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // Rule #12 NaN-safe: a NaN/Inf t_now_s must NOT satisfy `>= t_start_s`
        // — without this guard, an adversarial timestamp could spuriously
        // fire the fault. `std::isfinite` returns false for NaN/Inf.
        if (!std::isfinite(t_now_s)) return false;
        return t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "flameout";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "flameout: t_start_s=" << cfg_.t_start_s
           << " (engine produces zero thrust + zero mass_flow from this "
              "motor-clock instant onward)";
        return os.str();
    }

    void apply(jihad::dynamics::IPropulsionSource& engine,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent (Rule #30) — only set terminator once
        // Honour the operator's authored t_start_s, not the activation
        // tick — this keeps the flameout instant deterministic even
        // when the Simulator's tick clock has finite quantisation.
        engine.set_burn_terminator_s(cfg_.t_start_s);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::FlameoutFault& config() const noexcept {
        return cfg_;
    }

    [[nodiscard]] bool armed() const noexcept { return armed_; }

private:
    jihad::dynamics::FlameoutFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::engine_faults
