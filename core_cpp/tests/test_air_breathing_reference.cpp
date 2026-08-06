// SPDX-License-Identifier: Apache-2.0
// test_air_breathing_reference.cpp — J-PROP.A.4 ramjet/scramjet IPropulsionSource.
//
// @req SR-PROP-AIRBREATH-DECK-001 SR-PROP-AIRBREATH-DECK-002 SR-PROP-AIRBREATH-DECK-003

#include "jihad/dynamics/air_breathing_reference.hpp"
#include "jihad/dynamics/propulsion_source.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <memory>

using jihad::dynamics::IPropulsionSource;
using jihad::dynamics::PropulsionInputs;
using jihad::dynamics::RamjetEngineSource;
using jihad::dynamics::ScramjetEngineSource;
using jihad::dynamics::reference_meteor_ramjet_spec;
using jihad::dynamics::reference_x43_scramjet_spec;

namespace {

// ISA ~15 km — inside the ramjet envelope (Mach 2–5).
PropulsionInputs ramjet_design_point(double throttle = 1.0) {
    PropulsionInputs in;
    in.t_s = 0.0;
    in.dt_s = 0.01;
    in.throttle_0_1 = throttle;
    in.mach = 3.0;
    in.altitude_m = 15000.0;
    in.ambient_pressure_Pa = 12111.0;
    in.ambient_temperature_K = 216.65;
    in.density_kg_m3 = 0.1948;
    return in;
}

// ISA ~30 km — inside the scramjet envelope (Mach 5–15).
PropulsionInputs scramjet_design_point(double throttle = 1.0) {
    PropulsionInputs in;
    in.t_s = 0.0;
    in.dt_s = 0.01;
    in.throttle_0_1 = throttle;
    in.mach = 7.0;
    in.altitude_m = 30000.0;
    in.ambient_pressure_Pa = 1197.0;
    in.ambient_temperature_K = 226.5;
    in.density_kg_m3 = 0.0184;
    return in;
}

}  // namespace

// --- Ramjet produces thrust at its design point (SR-...-001) -----------------
TEST(RamjetSource, ThrustAtDesignPoint) {
    RamjetEngineSource eng(reference_meteor_ramjet_spec(/*fuel=*/50.0, /*A=*/0.015));
    const auto r = eng.evaluate(ramjet_design_point());
    EXPECT_GT(r.thrust, 0.0);          // air-breathing thrust in-envelope
    EXPECT_GT(r.mass_flow, 0.0);       // fuel-only flow
    EXPECT_TRUE(r.motor_on);
    EXPECT_TRUE(std::isfinite(r.thrust));
}

// --- Ramjet makes ZERO thrust below ignition Mach (out of envelope) ----------
TEST(RamjetSource, ZeroThrustBelowIgnitionMach) {
    RamjetEngineSource eng(reference_meteor_ramjet_spec(50.0, 0.015));
    PropulsionInputs slow = ramjet_design_point();
    slow.mach = 0.5;  // a ramjet cannot light at Mach 0.5 (needs a booster)
    slow.altitude_m = 0.0;
    slow.ambient_pressure_Pa = 101325.0;
    slow.ambient_temperature_K = 288.15;
    slow.density_kg_m3 = 1.225;
    const auto r = eng.evaluate(slow);
    EXPECT_EQ(r.thrust, 0.0);
    EXPECT_FALSE(r.motor_on);
}

// --- Throttle 0 ⇒ engine off ------------------------------------------------
TEST(RamjetSource, ZeroThrottleOff) {
    RamjetEngineSource eng(reference_meteor_ramjet_spec(50.0, 0.015));
    EXPECT_EQ(eng.evaluate(ramjet_design_point(0.0)).thrust, 0.0);
}

// --- Fuel burns + cuts off at burnout ---------------------------------------
TEST(RamjetSource, FuelBurnsAndCutsOff) {
    RamjetEngineSource eng(reference_meteor_ramjet_spec(/*fuel=*/0.3, 0.015));
    EXPECT_GT(eng.evaluate(ramjet_design_point()).thrust, 0.0);
    PropulsionInputs in = ramjet_design_point();
    in.dt_s = 0.5;
    for (int i = 0; i < 200000 && eng.fuel_remaining_kg() > 0.0; ++i) {
        eng.advance(in);
    }
    EXPECT_EQ(eng.fuel_remaining_kg(), 0.0);
    EXPECT_EQ(eng.evaluate(in).thrust, 0.0);  // burnout ⇒ no thrust
}

// --- Adversarial: NaN/Inf inputs ⇒ zero thrust, NO throw (Rule #12/#26) ------
TEST(RamjetSource, AdversarialGatedNoThrow) {
    RamjetEngineSource eng(reference_meteor_ramjet_spec(50.0, 0.015));
    const double nan = std::numeric_limits<double>::quiet_NaN();
    PropulsionInputs bad = ramjet_design_point();
    bad.mach = nan;
    EXPECT_NO_THROW({ EXPECT_EQ(eng.evaluate(bad).thrust, 0.0); });
    PropulsionInputs bad_rho = ramjet_design_point();
    bad_rho.density_kg_m3 = nan;
    EXPECT_EQ(eng.evaluate(bad_rho).thrust, 0.0);
    PropulsionInputs bad_dt = ramjet_design_point();
    bad_dt.dt_s = nan;
    EXPECT_NO_THROW(eng.advance(bad_dt));
    EXPECT_TRUE(std::isfinite(eng.fuel_remaining_kg()));
}

// --- Determinism (Rule #20) --------------------------------------------------
TEST(RamjetSource, Deterministic) {
    RamjetEngineSource a(reference_meteor_ramjet_spec(40.0, 0.015));
    RamjetEngineSource b(reference_meteor_ramjet_spec(40.0, 0.015));
    PropulsionInputs in = ramjet_design_point(0.8);
    for (int i = 0; i < 30; ++i) {
        EXPECT_EQ(a.evaluate(in).thrust, b.evaluate(in).thrust);
        a.advance(in);
        b.advance(in);
        EXPECT_EQ(a.fuel_remaining_kg(), b.fuel_remaining_kg());
    }
}

// --- Scramjet produces thrust at its design point ----------------------------
TEST(ScramjetSource, ThrustAtDesignPoint) {
    ScramjetEngineSource eng(reference_x43_scramjet_spec(/*fuel=*/30.0, /*A=*/0.05));
    const auto r = eng.evaluate(scramjet_design_point());
    EXPECT_GT(r.thrust, 0.0);
    EXPECT_GT(r.mass_flow, 0.0);
    EXPECT_TRUE(r.motor_on);
}

// --- Scramjet ZERO thrust below lighting Mach --------------------------------
TEST(ScramjetSource, ZeroThrustBelowLightingMach) {
    ScramjetEngineSource eng(reference_x43_scramjet_spec(30.0, 0.05));
    PropulsionInputs slow = scramjet_design_point();
    slow.mach = 3.0;  // below minimum_lighting_mach (4.5)
    const auto r = eng.evaluate(slow);
    EXPECT_EQ(r.thrust, 0.0);
    EXPECT_FALSE(r.motor_on);
}

// --- Both usable through the IPropulsionSource interface ----------------------
TEST(AirBreathingReference, UsableThroughInterface) {
    std::unique_ptr<IPropulsionSource> ram =
        std::make_unique<RamjetEngineSource>(reference_meteor_ramjet_spec(50.0, 0.015));
    std::unique_ptr<IPropulsionSource> scram =
        std::make_unique<ScramjetEngineSource>(reference_x43_scramjet_spec(30.0, 0.05));
    EXPECT_TRUE(ram->is_air_breathing());
    EXPECT_STREQ(ram->propulsion_kind(), "ramjet");
    EXPECT_GT(ram->evaluate(ramjet_design_point()).thrust, 0.0);
    EXPECT_TRUE(scram->is_air_breathing());
    EXPECT_STREQ(scram->propulsion_kind(), "scramjet");
    EXPECT_GT(scram->evaluate(scramjet_design_point()).thrust, 0.0);
}
