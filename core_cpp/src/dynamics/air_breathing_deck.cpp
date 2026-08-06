// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/air_breathing_deck.cpp — Turbofan/turbojet deck engine.
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12):
// - All scalar inputs (throttle, density, mach) handle NaN: gated to zero
//   thrust on non-finite, never accepted.
// - density floored at 0 ⇒ air-breathing thrust → 0 in vacuum.
// - fuel_remaining floored at 0 ⇒ clean burnout cutoff.
// - ref_density invariant asserted (ctor-validated; Holzmann Rule 5 density ≥ 1).
//
// @req SR-PROP-AIRBREATH-DECK-001
// @req SR-PROP-AIRBREATH-DECK-002
// @req SR-PROP-AIRBREATH-DECK-003

#include "jihad/dynamics/air_breathing_deck.hpp"

#include "jihad/common/assert.hpp"
#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::dynamics {

namespace {
constexpr Scalar kG0 = 9.80665;
}  // namespace

const char* air_breathing_kind_name(AirBreathingKind k) noexcept {
    switch (k) {
        case AirBreathingKind::Turbofan: return "turbofan";
        case AirBreathingKind::Turbojet: return "turbojet";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
// Factory specs (engine-class defaults; caller supplies the datasheet numbers).
// ---------------------------------------------------------------------------
AirBreathingDeckSpec turbofan_deck_spec(Scalar max_thrust_n, Scalar fuel_mass_kg) {
    AirBreathingDeckSpec s;
    s.kind = AirBreathingKind::Turbofan;
    s.max_thrust_n = max_thrust_n;
    s.fuel_mass_kg = fuel_mass_kg;
    s.lapse_exponent = 0.8;        // high-bypass turbofan lapse (Mattingly §8)
    s.ram_coeff_per_mach = 0.0;    // ~flat over the subsonic cruise band
    s.tsfc_kg_per_n_s = 2.0e-5;    // ~0.7 lb/(lbf·hr) class
    return s;
}

AirBreathingDeckSpec turbojet_deck_spec(Scalar max_thrust_n, Scalar fuel_mass_kg) {
    AirBreathingDeckSpec s;
    s.kind = AirBreathingKind::Turbojet;
    s.max_thrust_n = max_thrust_n;
    s.fuel_mass_kg = fuel_mass_kg;
    s.lapse_exponent = 1.0;        // turbojet lapse closer to density-linear
    s.ram_coeff_per_mach = 0.30;   // gains thrust with ram up to ram_max
    s.tsfc_kg_per_n_s = 3.0e-5;    // turbojets burn richer than turbofans
    return s;
}

// ---------------------------------------------------------------------------
// Construction — validate the spec (fail-fast, Rule #13 fail-loud).
// ---------------------------------------------------------------------------
AirBreathingDeckEngine::AirBreathingDeckEngine(AirBreathingDeckSpec spec)
    : spec_(spec) {
    if (!(spec_.max_thrust_n > 0.0) || !std::isfinite(spec_.max_thrust_n)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AirBreathingDeckEngine: max_thrust_n must be finite and > 0."));
    }
    if (!(spec_.ref_density_kg_m3 > 0.0) || !std::isfinite(spec_.ref_density_kg_m3)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AirBreathingDeckEngine: ref_density_kg_m3 must be finite and > 0."));
    }
    if (!(spec_.fuel_mass_kg >= 0.0) || !std::isfinite(spec_.fuel_mass_kg)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AirBreathingDeckEngine: fuel_mass_kg must be finite and >= 0."));
    }
    if (!(spec_.tsfc_kg_per_n_s >= 0.0) || !std::isfinite(spec_.tsfc_kg_per_n_s)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AirBreathingDeckEngine: tsfc_kg_per_n_s must be finite and >= 0."));
    }
    // Clamp the throttle floor into [0, 1] defensively (a 1.2 idle is nonsense).
    spec_.idle_throttle = std::clamp(spec_.idle_throttle, Scalar{0}, Scalar{1});
    fuel_remaining_kg_ = spec_.fuel_mass_kg;
}

const char* AirBreathingDeckEngine::propulsion_kind() const noexcept {
    return air_breathing_kind_name(spec_.kind);
}

// ---------------------------------------------------------------------------
// evaluate — pure per-stage thrust.
// ---------------------------------------------------------------------------
ThrustResult AirBreathingDeckEngine::evaluate(const PropulsionInputs& in) const {
    // Invariant (Holzmann Rule 5): the ctor guarantees a positive reference
    // density, so the lapse normaliser is always safe to divide by.
    JIHAD_ASSERT(spec_.ref_density_kg_m3 > 0.0);

    ThrustResult r{};
    r.thrust = 0.0;
    r.thrust_base = 0.0;
    r.thrust_pressure_gain = 0.0;
    r.mass_flow = 0.0;
    r.specific_impulse = 0.0;
    r.motor_on = false;

    // Adversarial gate (Rule #12): non-finite command/air state ⇒ engine off,
    // never a NaN thrust. Burnout ⇒ off. Commanded throttle ≤ 0 ⇒ off.
    if (!std::isfinite(in.throttle_0_1) || !std::isfinite(in.density_kg_m3)) {
        return r;
    }
    if (fuel_remaining_kg_ <= 0.0 || in.throttle_0_1 <= 0.0) {
        return r;
    }

    // Throttle clamped into [idle, 1]; density floored ⇒ vacuum gives zero thrust.
    const Scalar throttle = std::clamp(in.throttle_0_1, spec_.idle_throttle, Scalar{1});
    const Scalar density = std::max(Scalar{0}, in.density_kg_m3);
    const Scalar lapse = std::pow(density / spec_.ref_density_kg_m3, spec_.lapse_exponent);

    // ram(M) = 1 + c·M, clamped to [0, ram_max]; NaN Mach ⇒ ram = 1.
    const Scalar mach = std::isfinite(in.mach) ? std::max(Scalar{0}, in.mach) : Scalar{0};
    const Scalar ram = std::clamp(Scalar{1} + spec_.ram_coeff_per_mach * mach,
                                  Scalar{0}, spec_.ram_max);

    const Scalar thrust = throttle * spec_.max_thrust_n * lapse * ram;
    if (!std::isfinite(thrust) || thrust <= 0.0) {
        return r;  // lapse→0 in vacuum, or any residual non-finite ⇒ off
    }

    const Scalar mdot = thrust * spec_.tsfc_kg_per_n_s;  // fuel-only flow
    r.thrust = thrust;
    r.thrust_base = thrust;
    r.thrust_pressure_gain = 0.0;
    r.mass_flow = mdot;
    r.specific_impulse = (mdot > 0.0) ? thrust / (mdot * kG0) : 0.0;
    r.motor_on = true;
    return r;
}

// ---------------------------------------------------------------------------
// advance — forward-Euler fuel burn, once per tick.
// ---------------------------------------------------------------------------
void AirBreathingDeckEngine::advance(const PropulsionInputs& in) {
    const Scalar dt = std::isfinite(in.dt_s) ? std::max(Scalar{0}, in.dt_s) : Scalar{0};
    const Scalar mdot = evaluate(in).mass_flow;
    fuel_remaining_kg_ = std::max(Scalar{0}, fuel_remaining_kg_ - mdot * dt);
    // Post-condition (Holzmann Rule 5): fuel is a physical quantity ≥ 0.
    JIHAD_ASSERT(fuel_remaining_kg_ >= 0.0);
}

}  // namespace jihad::dynamics
