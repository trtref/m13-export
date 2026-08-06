// SPDX-License-Identifier: Apache-2.0
// test_air_breathing_deck.cpp — J-PROP.A.3 turbofan/turbojet deck engine.
//
// @req SR-PROP-AIRBREATH-DECK-001 SR-PROP-AIRBREATH-DECK-002 SR-PROP-AIRBREATH-DECK-003

#include "jihad/dynamics/air_breathing_deck.hpp"
#include "jihad/dynamics/propulsion_source.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <memory>

using jihad::dynamics::AirBreathingDeckEngine;
using jihad::dynamics::AirBreathingKind;
using jihad::dynamics::IPropulsionSource;
using jihad::dynamics::PropulsionInputs;
using jihad::dynamics::turbofan_deck_spec;
using jihad::dynamics::turbojet_deck_spec;

namespace {

PropulsionInputs sea_level(double throttle, double mach = 0.0) {
    PropulsionInputs in;
    in.t_s = 0.0;
    in.dt_s = 0.01;
    in.throttle_0_1 = throttle;
    in.ambient_pressure_Pa = 101325.0;
    in.density_kg_m3 = 1.225;  // ρ₀
    in.mach = mach;
    in.altitude_m = 0.0;
    return in;
}

}  // namespace

// --- Throttle linearity: thrust ∝ throttle at fixed (ρ, M) (SR-...-001) ------
TEST(AirBreathingDeck, ThrustLinearInThrottle) {
    AirBreathingDeckEngine eng(turbofan_deck_spec(/*max_thrust_n=*/3100.0,
                                                  /*fuel_mass_kg=*/100.0));
    const double full = eng.evaluate(sea_level(1.0)).thrust;
    const double half = eng.evaluate(sea_level(0.5)).thrust;
    EXPECT_NEAR(full, 3100.0, 1e-9);            // 100% @ SL static = max_thrust
    EXPECT_NEAR(half, 0.5 * full, 1e-9);        // linear in throttle
}

// --- Idle floor: commanded below idle clamps up to idle, not zero ------------
TEST(AirBreathingDeck, IdleFloorClamp) {
    auto spec = turbofan_deck_spec(3100.0, 100.0);
    spec.idle_throttle = 0.2;
    AirBreathingDeckEngine eng(spec);
    const double below_idle = eng.evaluate(sea_level(0.05)).thrust;
    EXPECT_NEAR(below_idle, 0.2 * 3100.0, 1e-9);  // clamped to idle
    // Commanded 0 ⇒ engine OFF (distinct from idle).
    EXPECT_EQ(eng.evaluate(sea_level(0.0)).thrust, 0.0);
}

// --- Altitude lapse matches (ρ/ρ₀)^n (Mattingly §8, Rule #19) ----------------
TEST(AirBreathingDeck, AltitudeLapseMatchesPowerLaw) {
    auto spec = turbofan_deck_spec(3100.0, 100.0);
    spec.lapse_exponent = 0.8;
    AirBreathingDeckEngine eng(spec);
    PropulsionInputs hi = sea_level(1.0);
    hi.density_kg_m3 = 0.4135;  // ~10 km ISA density
    const double expected = 3100.0 * std::pow(0.4135 / 1.225, 0.8);
    EXPECT_NEAR(eng.evaluate(hi).thrust, expected, 1e-6);
}

// --- Vacuum: air-breather makes zero thrust with no air ----------------------
TEST(AirBreathingDeck, ZeroThrustInVacuum) {
    AirBreathingDeckEngine eng(turbofan_deck_spec(3100.0, 100.0));
    PropulsionInputs vac = sea_level(1.0);
    vac.density_kg_m3 = 0.0;
    const auto r = eng.evaluate(vac);
    EXPECT_EQ(r.thrust, 0.0);
    EXPECT_FALSE(r.motor_on);
}

// --- Turbojet ram gain vs turbofan flat over Mach (SR-...-002) ---------------
TEST(AirBreathingDeck, TurbojetRamGainTurbofanFlat) {
    AirBreathingDeckEngine fan(turbofan_deck_spec(3100.0, 100.0));
    AirBreathingDeckEngine jet(turbojet_deck_spec(3100.0, 100.0));
    const double fan_m0 = fan.evaluate(sea_level(1.0, 0.0)).thrust;
    const double fan_m08 = fan.evaluate(sea_level(1.0, 0.8)).thrust;
    EXPECT_NEAR(fan_m0, fan_m08, 1e-9);          // turbofan ~flat subsonic
    const double jet_m0 = jet.evaluate(sea_level(1.0, 0.0)).thrust;
    const double jet_m08 = jet.evaluate(sea_level(1.0, 0.8)).thrust;
    EXPECT_GT(jet_m08, jet_m0);                   // turbojet gains with ram
}

// --- Fuel burn + clean burnout cutoff (SR-...-003) --------------------------
TEST(AirBreathingDeck, FuelBurnsAndCutsOff) {
    auto spec = turbofan_deck_spec(3100.0, /*fuel_mass_kg=*/0.5);  // tiny tank
    AirBreathingDeckEngine eng(spec);
    EXPECT_GT(eng.evaluate(sea_level(1.0)).thrust, 0.0);
    // Burn it down: advance many ticks at full throttle.
    PropulsionInputs in = sea_level(1.0);
    in.dt_s = 0.1;
    for (int i = 0; i < 100000 && eng.fuel_remaining_kg() > 0.0; ++i) {
        eng.advance(in);
    }
    EXPECT_EQ(eng.fuel_remaining_kg(), 0.0);
    EXPECT_EQ(eng.evaluate(in).thrust, 0.0);     // burnout ⇒ zero thrust
    EXPECT_FALSE(eng.evaluate(in).motor_on);
}

// --- Adversarial: NaN/Inf throttle or density ⇒ zero thrust, no NaN (Rule #12)
TEST(AirBreathingDeck, AdversarialInputsGatedToZero) {
    AirBreathingDeckEngine eng(turbofan_deck_spec(3100.0, 100.0));
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();

    PropulsionInputs bad_thr = sea_level(nan);
    EXPECT_EQ(eng.evaluate(bad_thr).thrust, 0.0);

    PropulsionInputs bad_rho = sea_level(1.0);
    bad_rho.density_kg_m3 = nan;
    EXPECT_EQ(eng.evaluate(bad_rho).thrust, 0.0);

    PropulsionInputs inf_mach = sea_level(1.0);
    inf_mach.mach = inf;  // gated to 0 ⇒ ram=1, finite thrust
    const auto r = eng.evaluate(inf_mach);
    EXPECT_TRUE(std::isfinite(r.thrust));
    EXPECT_GT(r.thrust, 0.0);

    // advance with NaN dt must not poison fuel state.
    PropulsionInputs nan_dt = sea_level(1.0);
    nan_dt.dt_s = nan;
    eng.advance(nan_dt);
    EXPECT_TRUE(std::isfinite(eng.fuel_remaining_kg()));
}

// --- Determinism: same inputs → bit-identical output (Rule #20) --------------
TEST(AirBreathingDeck, DeterministicOutput) {
    AirBreathingDeckEngine a(turbojet_deck_spec(2500.0, 80.0));
    AirBreathingDeckEngine b(turbojet_deck_spec(2500.0, 80.0));
    PropulsionInputs in = sea_level(0.73, 0.85);
    in.density_kg_m3 = 0.9;
    for (int i = 0; i < 50; ++i) {
        const auto ra = a.evaluate(in);
        const auto rb = b.evaluate(in);
        EXPECT_EQ(ra.thrust, rb.thrust);
        EXPECT_EQ(ra.mass_flow, rb.mass_flow);
        a.advance(in);
        b.advance(in);
        EXPECT_EQ(a.fuel_remaining_kg(), b.fuel_remaining_kg());
    }
}

// --- Polymorphism: usable through IPropulsionSource (Phase B contract) -------
TEST(AirBreathingDeck, UsableThroughInterface) {
    std::unique_ptr<IPropulsionSource> src =
        std::make_unique<AirBreathingDeckEngine>(turbofan_deck_spec(3100.0, 100.0));
    EXPECT_TRUE(src->is_air_breathing());
    EXPECT_STREQ(src->propulsion_kind(), "turbofan");
    EXPECT_GT(src->evaluate(sea_level(1.0)).thrust, 0.0);
}

// --- reset() restores fuel ---------------------------------------------------
TEST(AirBreathingDeck, ResetRestoresFuel) {
    AirBreathingDeckEngine eng(turbofan_deck_spec(3100.0, 10.0));
    PropulsionInputs in = sea_level(1.0);
    in.dt_s = 1.0;
    for (int i = 0; i < 5; ++i) eng.advance(in);
    EXPECT_LT(eng.fuel_remaining_kg(), 10.0);
    eng.reset();
    EXPECT_EQ(eng.fuel_remaining_kg(), 10.0);
}
