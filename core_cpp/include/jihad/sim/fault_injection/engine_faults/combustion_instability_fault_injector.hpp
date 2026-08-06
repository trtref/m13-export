// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/combustion_instability_fault_injector.hpp
//
// C.5 combustion_instability — thrust modulation by an acoustic-band
// sinusoid + broadband random component, intended to test the autopilot's
// notch filter + structural-mode observer's robustness to combustion
// chamber pressure oscillations (longitudinal L*, tangential T1/T2,
// radial — typical 100 Hz to 5 kHz on liquid/hybrid engines).
//
// Founding instance for Phase 3 (J-FAULT.3.5, 2026-06-06). Companion to
// the permanent-physics C.6 `pogo_oscillation` (J-FAULT.3.4 by Agent 2,
// flight_essential `core_cpp/src/dynamics/pogo_oscillation.cpp`) — both
// modulate thrust by a multiplier, but the physics + lifetime + DAL
// classification differ:
//
//   * Pogo (C.6, DAL A, flight_essential) — permanent self-excited
//     oscillation from propellant-line ↔ structural feedback. The model
//     persists for the rest of the run (no Monte Carlo release). Lives
//     in flight code because the FCS / FDIR must observe + suppress it.
//
//   * Combustion instability (C.5, DAL B, design_only) — combustion
//     chamber acoustic mode amplifying noise. The injector is a
//     transient: the operator picks `t_start_s` / `t_end_s` to test the
//     allocator + autopilot under a defined window of chamber-pressure
//     turbulence. Resets cleanly on Monte Carlo trial boundaries.
//
// Background physics
// ──────────────────
//
//   Saturn V F-1 engine (Apollo program) suffered tangential mode
//   instability during development; the solution was baffle injectors.
//   Modern liquid/hybrid engines monitor chamber pressure with
//   piezoelectric transducers + the FCS would detune throttle or shut
//   down on detection. This injector simulates the operator's choice to
//   inject the same disturbance signature in sandbox to verify the
//   detection + response chain.
//
// Mathematical model
// ──────────────────
//
//   multiplier(t) = amplitude · sin(2π·f·(t-t_start)) + noise_σ · η(t)
//
//   where:
//     amplitude     — peak modulation amplitude (fraction, typical 0.05-0.20)
//     f             — acoustic frequency (Hz, typical 100-5000)
//     noise_σ       — broadband random component σ (fraction, typical 0.01-0.05)
//     η(t)          — IID standard normal samples
//
//   The C++ injector evaluates this every tick the fault is active. The
//   manager sums the contribution into `out_thrust_multiplier`; the
//   Simulator multiplies the propulsion thrust by `(1.0 + multiplier)`.
//
//   When inactive (t < t_start OR t > t_end): contributes 0.0 + does NOT
//   draw from the RNG (Rule #30 Liskov contract — no hidden RNG advance).
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — design_only header. Lives in
//                `core_cpp/include/jihad/sim/fault_injection/engine_faults/`
//                (NOT in `dynamics/` like Pogo).
//   * Rule #12 — Holzmann Rule 5 inline assertion density: ctor asserts
//                `frequency_hz > 0`, `amplitude ∈ [0, 0.5]`,
//                `noise_sigma >= 0`, `t_start_s ∈ [0, +inf)`. `apply()`
//                guards on `is_active()` and short-circuits if inactive
//                BEFORE touching the output or the RNG.
//   * Rule #13 — boundary validation lives at the Pydantic
//                `_FaultCombustionInstability` validator; the C++
//                injector trusts the config. Defensive assertions in the
//                ctor catch internal bugs (e.g. a future bug where the
//                resolver forgets to validate).
//   * Rule #20 — RNG by reference. The manager seeds it deterministically
//                from `t_start_s` (cast to uint64_t microseconds) + a
//                fault-id constant. Two runs with the same configuration
//                produce bit-identical waveforms.
//   * Rule #25 — every scalar carries a unit suffix or dimensionless tag
//                (`_hz`, `_pct`, `_s`).
//   * Rule #30 — Liskov contract: `!is_active(t_now_s)` ⇒ apply() is a
//                no-op AND does NOT draw from rng (the apply() early
//                returns BEFORE the dist(rng) call).

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/sim/fault_injection/engine_faults/i_engine_fault_injector.hpp"

#include <cmath>
#include <random>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::propulsion {

// ── CombustionInstabilityFault config ────────────────────────────────
//
// Lives in `jihad::propulsion` namespace (parallel to the existing
// `jihad::dynamics::ServoStuckFault` POD placement next to
// `ActuatorConfig`). Pure POD: no behaviour, no virtuals, no
// design_only dependencies — so it can be a plain member of
// `EngineFaultConfig` without dragging design_only headers into the
// flight binary's include graph (Rule #6).
//
// Default values: a representative "tactical engine longitudinal mode"
// signature (500 Hz acoustic mode at 10% amplitude with 2% broadband
// noise, running for 2 seconds from t=1s onward) so a freshly
// constructed fault produces a meaningful first oscillation without
// forcing the caller to populate every field.
struct CombustionInstabilityFault {
    /// Activation time (seconds since sim start). Inactive when
    /// `t_now_s < t_start_s`.
    using Scalar = jihad::Scalar;

    Scalar t_start_s = 0.0;          ///< window start (s, >= 0)
    Scalar t_end_s = 0.0;            ///< window end (s, 0 ⇒ persistent)
    Scalar frequency_hz = 500.0;     ///< acoustic frequency (Hz, typical 100-5000)
    Scalar amplitude_pct = 0.10;     ///< peak amplitude (fraction, typical 0.05-0.20)
    Scalar noise_sigma_pct = 0.02;   ///< broadband random σ (fraction, typical 0.01-0.05)
};

}  // namespace jihad::propulsion

namespace jihad::sim::fault_injection::engine_faults {

class CombustionInstabilityFaultInjector final : public IEngineFaultInjector {
public:
    explicit CombustionInstabilityFaultInjector(
        jihad::propulsion::CombustionInstabilityFault cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12 density ≥ 1 per
        // function). Defensive against a future resolver bug that
        // bypasses the Pydantic validator — the loud refusal lives at
        // the Python boundary (Rule #13), but the C++ injector also
        // refuses internal misconfiguration.
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        // t_end_s == 0 is the persistent / no-end-time sentinel
        // (matches the prompt contract). Any positive value MUST be
        // >= t_start_s (the validator catches the inverted-window
        // case at the Pydantic boundary).
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
        JIHAD_ASSERT(cfg_.frequency_hz > 0.0);
        JIHAD_ASSERT(cfg_.amplitude_pct >= 0.0 && cfg_.amplitude_pct <= 0.5);
        JIHAD_ASSERT(cfg_.noise_sigma_pct >= 0.0);
    }

    void reset() noexcept override {
        // Stateless injector — nothing to clear. The deterministic RNG
        // seed lives in the EngineFaultManager and is re-applied on
        // its reset() (Rule #20 Monte Carlo independence).
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // NaN-safe (Rule #12): `NaN >= X` evaluates false in IEEE 754,
        // so a poisoned `t_now_s` short-circuits to "inactive" instead
        // of triggering an undefined activation.
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        // t_end_s == 0 ⇒ persistent (sentinel — matches the wire contract)
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "combustion_instability";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "combustion_instability:"
           << " t_start_s=" << cfg_.t_start_s
           << " t_end_s=" << cfg_.t_end_s
           << " frequency_hz=" << cfg_.frequency_hz
           << " amplitude_pct=" << cfg_.amplitude_pct
           << " noise_sigma_pct=" << cfg_.noise_sigma_pct;
        return os.str();
    }

    // J-FAULT.3.0 (foundation): the IEngineFaultInjector base now exposes
    // BOTH `apply(engine, t)` (Pattern A — direct engine mutation,
    // flameout) AND `apply_modulation(t, out, rng)` (Pattern B — scalar
    // multiplier accumulator, combustion_instability). This injector
    // uses Pattern B exclusively, so we override only apply_modulation
    // and inherit the no-op `apply()` default from the base.
    void apply_modulation(Scalar t_now_s,
                          Scalar& out_thrust_multiplier,
                          std::mt19937_64& rng) noexcept override {
        // Rule #30 Liskov: no-op when inactive. CRITICAL — must short
        // circuit BEFORE drawing from rng (a stray draw would advance
        // the global RNG state and silently desynchronise every later
        // sample = bit-exact regression that is incredibly hard to
        // bisect).
        if (!is_active(t_now_s)) return;

        // Sinusoidal component: amplitude · sin(2π·f·(t - t_start))
        const Scalar dt_active = t_now_s - cfg_.t_start_s;
        const Scalar phase =
            Scalar{2.0} * constants::PI * cfg_.frequency_hz * dt_active;
        const Scalar sine_component = cfg_.amplitude_pct * std::sin(phase);

        // Broadband noise component: noise_σ · η  where η ~ N(0, 1).
        // Using std::normal_distribution with a stateful distribution
        // object would carry hidden state across calls (Box-Muller
        // caches the second value). Construct fresh each call to keep
        // the per-tick draw self-contained + deterministic given the
        // RNG state.
        Scalar noise_component = 0.0;
        if (cfg_.noise_sigma_pct > 0.0) {
            std::normal_distribution<Scalar> dist(Scalar{0}, cfg_.noise_sigma_pct);
            noise_component = dist(rng);
        }

        out_thrust_multiplier += sine_component + noise_component;
    }

    [[nodiscard]] const jihad::propulsion::CombustionInstabilityFault& config()
        const noexcept {
        return cfg_;
    }

private:
    jihad::propulsion::CombustionInstabilityFault cfg_;
};

}  // namespace jihad::sim::fault_injection::engine_faults
