/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/dynamics/air_breathing_deck.hpp — Turbofan / turbojet performance-deck
// engine (live, throttleable). J-PROP.A.3 (PROPULSION_ENGINE_MODELING_PLAN.md).
//
// Why a deck, not a component build-up
// ------------------------------------
// At simulation level a cruise-missile turbofan/turbojet is captured by an
// installed-thrust DECK, not a fan/compressor/turbine thermodynamic stack:
//
//     thrust = throttle · max_thrust_n · lapse(ρ) · ram(M)
//     lapse(ρ) = (ρ / ρ₀)^n            (air-breathing thrust lapse, Mattingly §8)
//     ram(M)   = clamp(1 + c·M, 0, ram_max)   (ram-recovery, documented deck approx)
//     mdot_fuel = thrust · TSFC         (fuel-only — air is free, Rule #2)
//
// This is exactly the abstraction autothrottle needs: thrust ∝ throttle so a PI
// speed-hold can modulate it. The precise Mach dependence of ram(M) is a deck
// approximation (Rule #38) — refinable later with a published engine deck; the
// dominant altitude effect (lapse) is anchored to Mattingly (Rule #19).
//
// Reference engines (Rule #19 — numbers come from datasheets, never fabricated):
//   * Turbofan : Williams F107-class (Tomahawk / AGM-86 ALCM cruise sustainer).
//   * Turbojet : Microturbo TRI 60-class (Storm Shadow / Otomat cruise sustainer).
//
// Determinism (Rule #20): no internal RNG; caller-owned state (fuel_remaining);
// evaluate() pure; advance() integrates fuel by forward-Euler.
//
// IEEE 754 audit (Rule #12):
// - throttle / density / mach gated with isfinite — adversarial input yields
//   zero thrust, never a NaN into the integrator.
// - density floored at 0 ⇒ air-breathing thrust → 0 in vacuum (physically correct).
// - fuel_remaining floored at 0 ⇒ thrust cuts off cleanly at burnout.
// - ref_density invariant asserted (ctor-validated, JIHAD_ASSERT — Holzmann Rule 5).
//
#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/propulsion_source.hpp"

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Engine class (differs only in default lapse exponent + ram coefficient).
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding AirBreathingKind requires:
//   - air_breathing_deck.cpp::air_breathing_kind_name() switch
//   - presets.py engine-kind decoding + wizard YAML enum
//   - DAL B reviewer pass (kind drives lapse / ram-coefficient defaults)
// Rationale: 2 kinds (Turbofan / Turbojet) cover the existing flight
// catalog. Adding a value = a new engine class with its own lapse
// exponent and ram coefficient (e.g. Turboprop), an architectural
// extension.
enum class AirBreathingKind { Turbofan, Turbojet };

const char* air_breathing_kind_name(AirBreathingKind k) noexcept;

// ---------------------------------------------------------------------------
// Static design spec. Unit suffixes per Rule #25.
// ---------------------------------------------------------------------------
struct AirBreathingDeckSpec {
    AirBreathingKind kind = AirBreathingKind::Turbofan;

    Scalar max_thrust_n = 3100.0;        // 100% throttle, sea-level static (datasheet)
    Scalar idle_throttle = 0.15;         // dimensionless [0..1] floor when running
    Scalar tsfc_kg_per_n_s = 2.0e-5;     // thrust-specific fuel consumption (Mattingly)
    Scalar fuel_mass_kg = 100.0;         // onboard fuel load
    Scalar ref_density_kg_m3 = 1.225;    // ρ₀ sea-level for lapse normalisation
    Scalar lapse_exponent = 0.8;         // (ρ/ρ₀)^n — turbofan≈0.8, turbojet≈1.0
    Scalar ram_coeff_per_mach = 0.0;     // ram(M)=1+c·M — turbofan≈0 subsonic, turbojet>0
    Scalar ram_max = 2.5;                // cap on the ram factor
};

// Factory specs with engine-class defaults (Rule #23 reuse: one deck, two presets).
AirBreathingDeckSpec turbofan_deck_spec(Scalar max_thrust_n, Scalar fuel_mass_kg);
AirBreathingDeckSpec turbojet_deck_spec(Scalar max_thrust_n, Scalar fuel_mass_kg);

// ---------------------------------------------------------------------------
// AirBreathingDeckEngine — live throttleable air-breather (IPropulsionSource).
// ---------------------------------------------------------------------------
class AirBreathingDeckEngine : public IPropulsionSource {
   public:
    explicit AirBreathingDeckEngine(AirBreathingDeckSpec spec);

    // Pure per-stage thrust (reads fuel_remaining_ + spec_; no mutation).
    [[nodiscard]] ThrustResult evaluate(const PropulsionInputs& in) const override;

    // Per-tick fuel burn (forward-Euler), floored at zero.
    void advance(const PropulsionInputs& in) override;

    bool is_air_breathing() const noexcept override { return true; }
    const char* propulsion_kind() const noexcept override;

    // ----- Read-only / reset -------------------------------------------------
    Scalar fuel_remaining_kg() const noexcept { return fuel_remaining_kg_; }
    const AirBreathingDeckSpec& spec() const noexcept { return spec_; }
    void reset() noexcept { fuel_remaining_kg_ = spec_.fuel_mass_kg; }

   private:
    AirBreathingDeckSpec spec_;
    Scalar fuel_remaining_kg_ = 0.0;
};

}  // namespace jihad::dynamics
