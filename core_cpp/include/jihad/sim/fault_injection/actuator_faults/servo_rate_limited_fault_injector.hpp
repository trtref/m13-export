// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/servo_rate_limited_fault_injector.hpp
//
// B.3 servo_rate_limited — single fin servo's rate-limit ceiling drops
// from `t_start_s` onward. Tests the controller's response to degraded
// actuator bandwidth (PWM jitter, motor brown-out, mechanical binding,
// commanded slew rate exceeds available current). Distinct from B.1
// servo_stuck (which fixes the fin angle) + B.2 servo_runaway (which
// drives the fin to the mechanical stop) — here the fin still follows
// commands, just slower.
//
// J-FAULT.2.1C (Phase 2 sub-session 3, 2026-06-06) — third actuator
// fault. UNLIKE B.1 + B.2 (which reuse the R4.4.3 `jam_fin` mechanism),
// B.3 requires a NEW per-fin rate cap mechanism on `ActuatorModel`:
// `set_fin_rate_max(idx, rate_max_rad_s)` overrides the model's
// nominal `rate_max_` for the named fin only. The injector calls this
// once at `t_start_s` and `clear_fin_rate_max(idx)` once on `reset()`
// (per-trial Monte Carlo independence — without it, the override leaks
// into the next trial).
//
// This is the first actuator fault that needed NEW dynamics machinery
// rather than reusing a proven primitive (Rule #15 root-cause —
// jam_fin couldn't model bandwidth degradation honestly, so a clean
// per-fin override was added rather than patching jam_fin to fake it).
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 contract).
// * At first call with `t_now_s >= t_start_s`: calls
//   `actuator.set_fin_rate_max(cfg.fin_idx, cfg.rate_max_rad_s)` once.
//   The fin continues to follow commands BUT its per-tick `max_change`
//   collapses from `rate_max_ * dt` to `rate_max_rad_s * dt` for this
//   fin only.
// * Subsequent calls: the armed flag guards against re-applying the
//   override on every tick (idempotent — applying the same cap is a
//   no-op anyway, but the guard keeps the manager fast).
// * On `reset()`: clears the armed flag. The manager's
//   `release_and_clear` overload calls `actuator.clear_fin_rate_max(
//   idx)` separately so the next Monte Carlo trial starts with the
//   nominal rate restored.
//
// Config validation happens at the Pydantic boundary
// (`_FaultServoRateLimited` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the validated input; the Pydantic
// `@model_validator` rejects `rate_max_rad_s <= 0` (Rule #13 fail-loud:
// a zero rate cap would be a silent jam, indistinguishable from B.1
// at angle 0 but routed through the wrong layer).

#pragma once

#include "jihad/sim/fault_injection/actuator_faults/i_actuator_fault_injector.hpp"
#include "jihad/dynamics/actuator.hpp"
#include "jihad/common/assert.hpp"

#include <cmath>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── ServoRateLimitedFault config ───────────────────────────────────
//
// Lives in `jihad::dynamics` namespace alongside `ServoStuckFault`
// + `ServoRunawayFault` (Rule #23 — actuator-fault PODs cluster with
// the actuator model).
//
// Three fields:
//   * t_start_s        — activation time (s, ≥ 0)
//   * fin_idx          — 0-based fin index to throttle (n_actuators is
//                        hard-clamped to 4 in presets.build_simulator,
//                        so valid indices are 0..3)
//   * rate_max_rad_s   — replacement rate ceiling (rad/s, > 0). Lower
//                        than the model's nominal `rate_max_` to
//                        actually degrade the fin; the Pydantic
//                        boundary doesn't enforce this comparison
//                        because per-rocket nominals vary (a 0.5 rad/s
//                        cap might already be a degradation on a
//                        300°/s ≈ 5.24 rad/s tactical missile but a
//                        boost on a 5°/s legacy hobby servo).
struct ServoRateLimitedFault {
    Scalar t_start_s = 0.0;          ///< activation time (s)
    int fin_idx = 0;                 ///< 0-based fin index
    Scalar rate_max_rad_s = 0.0;     ///< replacement rate ceiling (rad/s)
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class ServoRateLimitedFaultInjector final : public IActuatorFaultInjector {
public:
    explicit ServoRateLimitedFaultInjector(
        jihad::dynamics::ServoRateLimitedFault cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertion density (Rule #12). Validated
        // again here even though the Pydantic boundary already gate-keeps
        // — the C++ struct can be constructed directly by tests / future
        // catalog drivers that bypass Pydantic, so the invariants live
        // with the type.
        JIHAD_ASSERT(cfg_.fin_idx >= 0 && cfg_.fin_idx < 4);
        JIHAD_ASSERT(cfg_.rate_max_rad_s > 0.0);
    }

    void reset() noexcept override {
        // The manager calls `actuator.clear_fin_rate_max(cfg.fin_idx)`
        // separately so the next trial can re-arm at t_start.
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // IEEE 754 audit (Rule #12): NaN propagates as false (correct —
        // an undefined time means "not yet" rather than "always").
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "servo_rate_limited";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "servo_rate_limited: fin=" << cfg_.fin_idx
           << " rate_max=" << cfg_.rate_max_rad_s << " rad/s"
           << " t_start_s=" << cfg_.t_start_s;
        return os.str();
    }

    void apply(jihad::dynamics::ActuatorModel& actuator,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent (Rule #30) — only cap once
        // set_fin_rate_max is noexcept + bounds-checks internally; no
        // try/catch needed (Rule #13 — if the cfg's fin_idx is out of
        // range the model swallows it silently AND the JIHAD_ASSERT in
        // the ctor catches it earlier on host builds).
        actuator.set_fin_rate_max(cfg_.fin_idx, cfg_.rate_max_rad_s);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::ServoRateLimitedFault& config()
        const noexcept {
        return cfg_;
    }

private:
    jihad::dynamics::ServoRateLimitedFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::actuator_faults
