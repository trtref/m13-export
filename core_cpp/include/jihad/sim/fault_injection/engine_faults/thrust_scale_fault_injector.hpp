// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/thrust_scale_fault_injector.hpp
//
// C.2 thrust under-performance (scale < 1.0) + C.3 thrust over-performance
// (scale > 1.0) — combined into a single ``ThrustScaleFaultInjector``
// because the two faults differ only in the SIGN of the scale-vs-1.0
// offset; the mechanism (multiply the engine's curve thrust by a constant
// factor over a window) is identical. The operator picks the direction
// via the `scale` value:
//
//   * scale ∈ (0, 1)   ⇒ C.2 under-performance  (motor underperforms)
//   * scale == 1.0     ⇒ no-op (degenerate; allowed for completeness)
//   * scale ∈ (1, 5]   ⇒ C.3 over-performance   (motor overshoots)
//
// Founding instance for J-FAULT.3.2 (Phase 3 sub-session, 2026-06-06).
// REUSES the NEW `IPropulsionSource::set_thrust_scale_override(t_start,
// t_end, scale)` primitive added in the same session — minimal addition
// to the flight_essential interface defaulting to a no-op so legacy
// consumers stay bit-exact (Rule #20). PropulsionModel overrides it to
// multiply BOTH `thrust` AND `mass_flow` by `scale` inside `evaluate()`
// (Isp = F / (m_dot · g0) is preserved by definition). The injector is
// the trigger; the propulsion primitive is the mechanism (Rule #23 —
// same separation as C.1 flameout uses set_burn_terminator_s).
//
// Pattern A (direct engine mutation) — mirror of C.1 flameout. The
// manager calls `apply(engine_, t)` each tick; the injector flips the
// engine's `thrust_scale_override_` member once (idempotent via the
// `armed_` flag) and the engine's `evaluate()` honours it on every
// subsequent RK4 stage query.
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 contract — `apply()` returns
//   early when `is_active(t_now_s)` is false). is_active() additionally
//   guards on NaN/Inf timestamps (Rule #12 — a poisoned `t_now_s` must
//   NOT spuriously fire).
// * At first call with `t_now_s >= t_start_s`: calls
//   `engine.set_thrust_scale_override(cfg.t_start_s, cfg.t_end_s,
//   cfg.scale)` ONCE. The PropulsionModel multiplies `thrust` AND
//   `mass_flow` by `scale` from every subsequent `evaluate()` where
//   `t_start_s <= in.t_s <= t_end_s` (or persistent when t_end_s == 0).
// * Subsequent calls: re-arming is idempotent (the `armed_` flag
//   prevents re-issuing the override every tick — the engine's
//   `thrust_scale_override_` member is already set).
// * On `reset()`: clears the local `armed_` flag so a fresh Monte
//   Carlo trial starts un-fired. The corresponding engine override is
//   released by the `EngineFaultManager::reset()` orchestrator (which
//   calls `engine.clear_thrust_scale_override()` for any armed thrust
//   scale injector — see `engine_fault_manager.cpp::reset()`).
//
// Config validation happens at the Pydantic boundary
// (`_FaultThrustScale` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the config (Rule #13 fail-loud lives in Python
// — `scale <= 0` or non-finite is rejected by the Pydantic validator
// before reaching the injector). Defensive Holzmann Rule 5 assertions
// in the ctor catch internal-bug bypasses (Rule #12).
//
// Why combined (C.2 + C.3) into a single injector
// ─────────────────────────────────────────────────
//
// The taxonomy splits under-performance from over-performance for
// reporting / acceptance-metric clarity (the operator picks "C.2
// scenario" vs "C.3 scenario" when authoring a test plan), but the
// mechanism is byte-identical: both flip the SAME engine hook with the
// SAME data shape, just on opposite sides of 1.0. Spinning up two
// separate POD types + two separate injectors + two separate Pydantic
// classes + two separate Vue sub-sections would triple the wire
// surface area for zero functional difference. Rule #23 (reusability)
// + Rule #24 (open-closed extension) favour the combined shape: the
// operator picks the direction via the SCALAR `scale` value, not via
// two parallel sub-faults. This matches the precedent set by other
// "configurable polarity" faults in JIHAD (e.g. Pogo damping ratio
// ∈ ℝ — positive damping = stable decay, negative = unstable growth,
// SAME `_FaultPogo` POD, one wire field).

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/dynamics/propulsion_source.hpp"  // IPropulsionSource — set_thrust_scale_override call
#include "jihad/sim/fault_injection/engine_faults/i_engine_fault_injector.hpp"

#include <cmath>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── ThrustScaleFault config ────────────────────────────────────────────
//
// Lives in `jihad::dynamics` (NOT in the fault_injection namespace) so
// it stays close to its target interface (`IPropulsionSource`) — same
// convention as `FlameoutFault` (C.1) which lives next to its target
// `IPropulsionSource`, and `ServoStuckFault` (B.1) which lives next to
// `ActuatorConfig`. Keeps the design_only injector header out of the
// flight_essential dynamics include graph (Rule #6).
//
// 3 fields: window [t_start_s, t_end_s] + scale factor. The operator
// authors the direction via `scale`:
//
//   * scale ∈ (0, 1)  ⇒ C.2 under-performance
//   * scale ∈ (1, 5]  ⇒ C.3 over-performance
//
// Default values (`t_start_s = 0`, `t_end_s = 0` persistent, `scale =
// 1.0` no-op) make a freshly default-constructed `ThrustScaleFault`
// inert — the operator MUST author non-1.0 scale to see any effect.
// This matches the FlameoutFault default (`t_start_s = 0`) inert-until-
// applied convention.
struct ThrustScaleFault {
    /// Window start (motor-clock seconds, >= 0). Pydantic boundary
    /// rejects negative + NaN/Inf.
    Scalar t_start_s = 0.0;

    /// Window end (motor-clock seconds, >= 0). `t_end_s == 0` is the
    /// persistent / no-end-time sentinel (mirrors C.7 combustion_
    /// instability `t_end_s == 0` semantics for wire-contract
    /// consistency). Otherwise MUST be >= t_start_s (validator
    /// enforces).
    Scalar t_end_s = 0.0;

    /// Multiplicative scale on thrust AND mass_flow (Isp preserved).
    /// Pydantic boundary rejects `scale <= 0` and `scale > 5` (the
    /// 5× ceiling catches unit-confusion — operator typing "50" for
    /// "+50%" would otherwise pass). Default 1.0 = no-op (inert until
    /// the operator authors a real value).
    Scalar scale = 1.0;
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::engine_faults {

class ThrustScaleFaultInjector final : public IEngineFaultInjector {
public:
    explicit ThrustScaleFaultInjector(jihad::dynamics::ThrustScaleFault cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12 density >= 1 per
        // function). Defensive against a future resolver bug that
        // bypasses the Pydantic validator — the loud refusal lives at
        // the Python boundary (Rule #13), but the C++ injector also
        // refuses internal misconfiguration.
        JIHAD_ASSERT(std::isfinite(cfg_.t_start_s));
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(std::isfinite(cfg_.t_end_s));
        JIHAD_ASSERT(cfg_.t_end_s >= 0.0);
        // t_end_s == 0 is the persistent / no-end-time sentinel
        // (matches the wire contract). Any positive value MUST be
        // >= t_start_s (the validator catches the inverted-window
        // case at the Pydantic boundary).
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
        // scale must be finite + strictly positive (NaN/Inf/0/negative
        // would poison every per-tick multiplication in evaluate()).
        JIHAD_ASSERT(std::isfinite(cfg_.scale));
        JIHAD_ASSERT(cfg_.scale > 0.0);
    }

    void reset() noexcept override {
        // The engine's `thrust_scale_override_` is released by the
        // EngineFaultManager::reset() orchestrator (which holds the
        // engine reference); here we just clear the local armed flag.
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // Rule #12 NaN-safe: a NaN/Inf t_now_s must NOT satisfy `>= t_start_s`
        // — without this guard, an adversarial timestamp could spuriously
        // fire the fault. `std::isfinite` returns false for NaN/Inf.
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        // t_end_s == 0 ⇒ persistent (sentinel — matches the wire contract).
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "thrust_scale";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "thrust_scale:"
           << " t_start_s=" << cfg_.t_start_s
           << " t_end_s=" << cfg_.t_end_s
           << " scale=" << cfg_.scale
           << " (" << (cfg_.scale < 1.0 ? "under-performance C.2"
                      : cfg_.scale > 1.0 ? "over-performance C.3" : "no-op")
           << " — thrust *= scale AND mass_flow *= scale; Isp preserved)";
        return os.str();
    }

    void apply(jihad::dynamics::IPropulsionSource& engine,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent (Rule #30) — only set override once
        // Honour the operator's authored window + scale, not the
        // activation tick — keeps the scale window deterministic even
        // when the Simulator's tick clock has finite quantisation.
        engine.set_thrust_scale_override(cfg_.t_start_s, cfg_.t_end_s, cfg_.scale);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::ThrustScaleFault& config() const noexcept {
        return cfg_;
    }

    [[nodiscard]] bool armed() const noexcept { return armed_; }

private:
    jihad::dynamics::ThrustScaleFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::engine_faults
