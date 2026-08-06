// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/nozzle_burn_through_fault_injector.hpp
//
// C.5 nozzle_burn_through — the engine keeps firing but the nozzle
// progressively erodes (heat soak, throat ablation, erosion of the
// pintle) so the exhaust velocity (Isp) declines linearly with time
// after `t_start_s`. Effective thrust accumulates a fractional loss
// at `rate_per_s` per second, clamped at 99% (the engine never
// produces less than 1% of nominal — beyond that the model breaks
// because pintle/throat structural collapse is a different physics
// regime not captured by linear progressive erosion).
//
// J-FAULT.3.3 (Phase 3 sub-session C.5, 2026-06-07). REUSES the new
// `IPropulsionSource::set_isp_degradation_rate(t_start, rate)`
// primitive added in the same session — a minimal addition to the
// flight_essential interface that defaults to a no-op so legacy
// consumers (AirBreathingDeckEngine etc.) stay bit-exact (Rule #20).
// PropulsionModel overrides it to apply `thrust *= (1 - cumulative)`
// + `mass_flow *= (1 - cumulative)` from `evaluate()` once the motor
// clock crosses the start time. The injector is the trigger; the
// propulsion primitive is the mechanism (Rule #23).
//
// PATTERN A injector (direct engine mutation via IPropulsionSource
// setter, mirror of C.1 flameout). The Manager calls
// `apply(engine_, t_now_s)` each tick BEFORE `propulsion_->evaluate
// (...)` so the per-tick degradation factor is current when the
// thrust is integrated. CRITICAL distinction from C.1 flameout:
// flameout sets the burn_terminator ONCE and the engine
// auto-zeroes thereafter. Nozzle burn-through sets the
// degradation schedule ONCE (with t_start_s + rate_per_s) and
// PropulsionModel's `evaluate()` re-computes the cumulative drop
// every tick — so the apply() call only NEEDS to fire once (the
// `armed_` guard makes it idempotent for subsequent ticks).
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 contract — `apply()` returns
//   early when `is_active(t_now_s)` is false).
// * At first call with `t_now_s >= t_start_s`: calls
//   `engine.set_isp_degradation_rate(cfg.t_start_s, cfg.rate_per_s)`
//   once. The PropulsionModel then applies the cumulative
//   degradation factor `(1 - clamp(rate · (t - t_start), 0, 0.99))`
//   to both thrust + mass_flow on every subsequent `evaluate()`.
//   The simulator's motor_on flag is unaffected (the engine is
//   still firing, just degraded) — unlike C.1 flameout which
//   forces motor_on = false.
// * Subsequent calls: re-arming is idempotent (the `armed_` flag
//   prevents re-issuing the override every tick — the engine's
//   `isp_degradation_` member is already set with the same values).
// * On `reset()`: clears the local `armed_` flag so a fresh Monte
//   Carlo trial starts un-fired. The corresponding engine override
//   is released by the `EngineFaultManager::reset()` orchestrator
//   (which calls `engine.clear_isp_degradation()` for any armed
//   nozzle_burn_through injector — see `engine_fault_manager.cpp
//   ::reset()`).
//
// Config validation happens at the Pydantic boundary
// (`_FaultNozzleBurnThrough` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the config (Rule #13 fail-loud lives in
// Python — `rate_per_s <= 0`, `t_start_s < 0`, or non-finite is
// rejected by the Pydantic validator before reaching the injector).
//
// Rule cross-refs:
//   * Rule #6  — `design_only` header. The flight binary never
//                sees this file (the fault is constructed only when
//                the operator opts in via the GncFaultInjectionPanel;
//                flight builds pass an empty EngineFaultConfig so
//                EngineFaultManager is never built).
//   * Rule #12 — Holzmann Rule 5 inline assertion density: ctor
//                asserts `t_start_s >= 0` + `rate_per_s > 0`.
//                `apply()` guards on `is_active()` and short-
//                circuits if inactive BEFORE touching the engine.
//                NaN-safe activation check via `std::isfinite`.
//   * Rule #13 — boundary validation lives at the Pydantic
//                `_FaultNozzleBurnThrough` validator; the C++
//                injector trusts the config. Defensive assertions
//                in the ctor catch internal bugs (e.g. a future
//                resolver bug that bypasses the validator).
//   * Rule #20 — deterministic given the same inputs. No RNG
//                anywhere (this is Pattern A — the engine state
//                mutation is fully deterministic from the cfg).
//   * Rule #25 — every scalar carries a unit suffix or
//                dimensionless tag (`_s`, `_per_s`).
//   * Rule #30 — Liskov contract: `!is_active(t_now_s)` ⇒ apply()
//                is a no-op (the apply() early returns BEFORE
//                touching the engine).
//   * Rule #34 — approximation contract: linear cumulative drop
//                with 99% clamp is a first-order model — see
//                APPROXIMATION_REGISTRY.yaml::
//                nozzle_burn_through_linear_thrust_loss
//                (decision_class: advisory_only until parity test
//                against real motor erosion data lands).

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/dynamics/propulsion_source.hpp"  // IPropulsionSource — set_isp_degradation_rate call
#include "jihad/sim/fault_injection/engine_faults/i_engine_fault_injector.hpp"

#include <cmath>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── NozzleBurnThroughFault config ──────────────────────────────────
//
// Lives in `jihad::dynamics` (NOT in the fault_injection namespace) so
// it stays close to its target interface (`IPropulsionSource`) — the
// same convention as `FlameoutFault` (C.1) which lives next to its
// target IPropulsionSource hook + `ServoStuckFault` (B.1) which lives
// next to its target `ActuatorConfig`.
//
// Default values: a representative "mid-burn nozzle erosion onset"
// signature (5% thrust loss per second starting at t=0, so the engine
// loses half of its thrust by t=10s and hits the 99% clamp at t=19.8s)
// so a freshly-constructed fault produces a meaningful first
// degradation curve without forcing the caller to populate every
// field. Production callers will override most defaults from the
// operator UI.
struct NozzleBurnThroughFault {
    /// Activation time (motor-clock seconds, >= 0). The Pydantic
    /// boundary rejects negative + NaN/Inf. `t_start_s = 0` is a
    /// legitimate "nozzle pre-damaged at ignition" scenario (e.g.
    /// the operator wants to test recovery from a manufacturing
    /// defect).
    Scalar t_start_s = 0.0;

    /// Linear thrust loss rate (fraction per second, > 0). Typical
    /// values: 0.01 (slow erosion, full degradation in ~100s) to
    /// 0.20 (catastrophic erosion, full degradation in ~5s).
    /// Default 0.05 = 5% loss per second = half-thrust by t=10s. The
    /// Pydantic boundary enforces `gt=0` + `le=1.0` (more than 100%
    /// loss per second is faster than the simulator's 100 Hz tick
    /// can resolve meaningfully). The cumulative drop is internally
    /// clamped at 0.99 by the PropulsionModel hook.
    Scalar rate_per_s = 0.05;
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::engine_faults {

class NozzleBurnThroughFaultInjector final : public IEngineFaultInjector {
public:
    explicit NozzleBurnThroughFaultInjector(
        jihad::dynamics::NozzleBurnThroughFault cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12 density ≥ 1
        // per function). Defensive against a future resolver bug
        // that bypasses the Pydantic validator — the loud refusal
        // lives at the Python boundary (Rule #13), but the C++
        // injector also refuses internal misconfiguration.
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.rate_per_s > 0.0);
        JIHAD_ASSERT(cfg_.rate_per_s <= 1.0);
    }

    void reset() noexcept override {
        // The engine's `isp_degradation_` override is released by the
        // EngineFaultManager::reset() orchestrator (which holds the
        // engine reference); here we just clear the local armed flag.
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // Rule #12 NaN-safe: a NaN/Inf t_now_s must NOT satisfy
        // `>= t_start_s` — without this guard, an adversarial
        // timestamp could spuriously fire the fault. `std::isfinite`
        // returns false for NaN/Inf.
        if (!std::isfinite(t_now_s)) return false;
        return t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "nozzle_burn_through";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "nozzle_burn_through:"
           << " t_start_s=" << cfg_.t_start_s
           << " rate_per_s=" << cfg_.rate_per_s
           << " (engine progressively loses thrust at rate · (t - t_start),"
              " clamped at 99% cumulative loss)";
        return os.str();
    }

    void apply(jihad::dynamics::IPropulsionSource& engine,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent (Rule #30) — only set hook once
        // Honour the operator's authored cfg (t_start_s + rate_per_s),
        // not the activation tick — this keeps the degradation curve
        // deterministic even when the Simulator's tick clock has finite
        // quantisation. PropulsionModel recomputes cumulative drop on
        // every evaluate() so we only need to install the schedule once.
        engine.set_isp_degradation_rate(cfg_.t_start_s, cfg_.rate_per_s);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::NozzleBurnThroughFault& config()
        const noexcept {
        return cfg_;
    }

    [[nodiscard]] bool armed() const noexcept { return armed_; }

private:
    jihad::dynamics::NozzleBurnThroughFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::engine_faults
