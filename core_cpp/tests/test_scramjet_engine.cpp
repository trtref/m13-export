// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the supersonic-combustion air-breathing engine
// primitive (J-R10.2.1 — `compute_scramjet_thrust` /
// `step_scramjet_state`).
//
// Test layout (18 tests total):
//   * Nominal operating point          — 1 (design-point thrust+verdict).
//   * Envelope / lighting / idle gates — 4 (below-light, mach, AoA, idle).
//   * Performance sanity               — 4 (thrust>0, Isp band, exit Mach,
//                                           pressure recovery).
//   * High-enthalpy derate             — 1 (Mach 12 factor + verdict).
//   * State / integration              — 2 (fuel consumed, burn-time accum).
//   * Trend monotonicity               — 2 (throttle, altitude).
//   * Validation throws                — 3 (lighting Mach, enthalpy factor,
//                                           zero fuel).
//   * step_scramjet_state edge cases   — 1 (negative dt throws).
//
// Reference operating point: X-43A Hyper-X cruise sweet-spot (M ≈ 7,
// alt ≈ 30 km, hydrogen fuel).  AIAA-2005-3370 (Mach 6.8) and
// AIAA-2005-3334 (Mach 9.6) flight-test reports anchor the envelope.
//
// @req SR-DSN-SCRAMJET-001
// @req SR-DSN-SCRAMJET-002
// @req SR-DSN-SCRAMJET-003

#include "jihad/dynamics/scramjet_engine.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::dynamics;
using jihad::Scalar;

namespace {

// ---------------------------------------------------------------------------
// X-43-class hydrogen scramjet spec used as the canonical fixture by
// 14 of the 18 tests.  Design point M = 7, alt = 30 km, throttle = 0.7;
// hydrogen LHV 120 MJ/kg with FAR_stoich = 0.0292.  TwoDimensionalRamp
// inlet (15° wedge), supersonic combustor, fixed convergent-divergent
// nozzle with 5:1 area ratio.
// ---------------------------------------------------------------------------
ScramjetEngineSpec make_x43_like_spec() {
    ScramjetEngineSpec spec;
    spec.inlet.kind = InletKind::TwoDimensionalRamp;
    spec.inlet.capture_area_m2 = 0.05;
    spec.inlet.ramp_angle_rad = 15.0 * M_PI / 180.0;
    spec.inlet.design_mach = 7.0;
    spec.air_capture.capture_area_m2 = 0.05;
    spec.air_capture.baseline_efficiency = 0.92;
    spec.air_capture.aoa_loss_exponent = 1.5;
    spec.air_capture.aoa_critical_rad = 0.140;     // 8°
    spec.air_capture.mach_design = 7.0;
    spec.air_capture.mach_loss_slope = 0.03;
    spec.combustor.mode = CombustorMode::Supersonic;
    spec.combustor.chamber_volume_m3 = 0.008;
    spec.combustor.chamber_area_m2 = 0.04;
    spec.combustor.fuel_heating_value_J_per_kg = 120.0e6;  // hydrogen
    spec.combustor.far_stoichiometric = 0.0292;
    spec.combustor.baseline_efficiency = 0.85;
    spec.combustor.ignition_delay_ms = 0.3;
    spec.combustor.minimum_residence_time_s = 5e-5;
    spec.nozzle.kind = NozzleKind::FixedConvDiv;
    spec.nozzle.throat_area_m2 = 0.04;
    spec.nozzle.exit_area_m2 = 0.20;               // 5:1 area ratio
    spec.nozzle.expansion_efficiency = 0.95;
    spec.envelope = envelope_for_scramjet();
    spec.design_mach = 7.0;
    spec.design_altitude_m = 30000;
    spec.fuel_mass_total_kg = 20;
    spec.minimum_lighting_mach = 4.5;
    spec.high_enthalpy_correction = 0.80;
    spec.throttle_min = 0.0;
    spec.throttle_max = 1.0;
    return spec;
}

// ---------------------------------------------------------------------------
// Standard-atmosphere stub: troposphere lapse below 11 km, isothermal
// 216.65 K above.  Returns a populated `ScramjetEngineInputs` ready
// for `compute_scramjet_thrust`.  Caller supplies Mach, altitude, and
// optionally a throttle command (default 0.7 = X-43A cruise band).
// ---------------------------------------------------------------------------
ScramjetEngineInputs ambient_at_scram(Scalar mach, Scalar alt_m,
                                      Scalar throttle = 0.7) {
    ScramjetEngineInputs in;
    in.mach = mach;
    in.altitude_m = alt_m;
    if (alt_m < 11000) {
        in.ambient_temperature_K = 288.15 - 0.0065 * alt_m;
        in.ambient_pressure_Pa =
            101325 * std::pow(in.ambient_temperature_K / 288.15, 5.2561);
    } else {
        in.ambient_temperature_K = 216.65;
        in.ambient_pressure_Pa =
            22632 * std::exp(-(alt_m - 11000) / 6341.6);
    }
    in.ambient_density_kg_m3 =
        in.ambient_pressure_Pa / (287.0 * in.ambient_temperature_K);
    in.throttle = throttle;
    return in;
}

}  // namespace

// ===========================================================================
// NOMINAL DESIGN POINT (1 test)
// ===========================================================================

// (1) Cruise sweet-spot: X-43-class spec at M=7 / 30 km / 70 % throttle.
// Expect a healthy Nominal verdict with substantial thrust — anything
// over a few hundred newtons confirms the full inlet-capture-combustor-
// nozzle chain is producing useful momentum.  AIAA-2005-3370 reports
// X-43A net thrust in the kilonewton band at this operating point.
TEST(ScramjetEngine, NominalAtDesignPoint) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, ScramjetEngineVerdict::Nominal);
    EXPECT_GT(r.thrust_N, 500.0);
}

// ===========================================================================
// ENVELOPE / LIGHTING / IDLE GATES (4 tests)
// ===========================================================================

// (2) Mach 3 is well below the 4.5 ignition floor — the supersonic-
// combustion ignition-delay window cannot be hit and fuel exits unburned.
// BelowLightingMach must outrank the envelope `Unstart` verdict (also
// raised at M < 5) per the documented priority cascade.
TEST(ScramjetEngine, BelowLightingMachReturnsBelowLighting) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(3.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, ScramjetEngineVerdict::BelowLightingMach);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-9);
}

// (3) Mach 17 is past the scramjet envelope's `mach_max` (15) — thermal
// and material limits make the operating point non-recoverable; the
// envelope returns `Outside`, which maps to OutOfEnvelope at the engine
// level.
TEST(ScramjetEngine, OutOfEnvelopeAtMach17) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(17.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, ScramjetEngineVerdict::OutOfEnvelope);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-9);
}

// (4) α = 12° exceeds the scramjet envelope's 8° AoA limit — inlet
// flow separates off the cowl lip and the envelope verdict is
// `Flameout`, which also maps to OutOfEnvelope (alpha/beta departure
// is just as non-recoverable as a Mach ceiling breach).
TEST(ScramjetEngine, OutOfEnvelopeOnHighAoA) {
    const auto spec = make_x43_like_spec();
    auto in = ambient_at_scram(7.0, 30000.0, 0.7);
    in.alpha_rad = 12.0 * M_PI / 180.0;

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, ScramjetEngineVerdict::OutOfEnvelope);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-9);
}

// (5) Throttle = 0 is the explicit "engine off" command — short-circuit
// to Idle with no thrust regardless of how favourable the freestream is.
TEST(ScramjetEngine, IdleAtZeroThrottle) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.0);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, ScramjetEngineVerdict::Idle);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-9);
}

// ===========================================================================
// HIGH-ENTHALPY DERATE (1 test)
// ===========================================================================

// (6) At M = 12 the high-enthalpy factor drops to
//   0.80 + (1 − 0.80) · (15 − 12) / 7 ≈ 0.886
// which is well below the 0.99 nominal-vs-derated gate.  The engine
// still produces thrust (no kill verdict), but the verdict reflects the
// derated regime.  Spec allows Nominal here when factor ≥ 0.99; with
// the 0.80 floor and M = 12 the test always lands on HighEnthalpyDerated.
TEST(ScramjetEngine, HighEnthalpyDeratedAtMach12) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(12.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_LT(r.applied_enthalpy_factor, 1.0);
    const bool ok =
        (r.verdict == ScramjetEngineVerdict::HighEnthalpyDerated)
        || (r.verdict == ScramjetEngineVerdict::Nominal
            && r.applied_enthalpy_factor >= 0.99);
    EXPECT_TRUE(ok);
}

// ===========================================================================
// PERFORMANCE SANITY (4 tests)
// ===========================================================================

// (7) Sanity floor on the design-point thrust — a useful air-breather
// must produce significantly more than the dead-band threshold of 100 N
// at its cruise condition.
TEST(ScramjetEngine, NominalThrustGreaterThanZero) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_GT(r.thrust_N, 100.0);
}

// (8) Hydrogen-fuelled scramjets routinely report Isp ≈ 1500–3500 s
// (X-43A peak ≈ 2500–3000 s, X-51A ≈ 1600 s on JP-7).  The
// air-breathing Isp convention (F / (ṁ_fuel · g0)) places us inside
// that band at the design point — the floor of 1500 s is a
// conservative lower bound that distinguishes scramjets from rockets.
TEST(ScramjetEngine, IspAboveRamjetRange) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_GT(r.specific_impulse_s, 1500.0);
}

// (9) With a 5:1 area ratio the choked-flow supersonic exit Mach lands
// near 3.2 (γ = 1.4 in this primitive — see file-header note).  A value
// strictly greater than 3 confirms the nozzle reached the
// supersonic-supersonic regime on every pass.
TEST(ScramjetEngine, ExitMachVeryHigh) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_GT(r.exit_mach, 3.0);
}

// (10) Hypersonic flow makes the inlet very leaky in total-pressure
// terms — at M = 10 the wedge-oblique + terminal-normal shock train
// gives η_d ≈ 0.02.  Anything under 0.20 confirms we are firmly in the
// "low-η_d hypersonic" regime that motivates the scramjet's tolerance
// of poor diffuser recovery.
TEST(ScramjetEngine, PressureRecoveryLowAtHighMach) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(10.0, 30000.0, 0.7);

    const auto r = compute_scramjet_thrust(spec, in);

    EXPECT_LT(r.pressure_recovery, 0.20);
}

// ===========================================================================
// STATE INTEGRATION (2 tests)
// ===========================================================================

// (11) Five seconds of burn at the design point drains a noticeable
// amount of fuel — m_dot_fuel ≈ 0.035 kg/s (hydrogen at φ = 0.7) gives
// ~0.17 kg consumed, well above the 1e-9 floating-point noise floor.
TEST(ScramjetEngine, FuelConsumedOverTime) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.7);
    const auto result = compute_scramjet_thrust(spec, in);

    ScramjetEngineState state;
    state.fuel_remaining_kg = 20.0;
    state.accumulated_burn_time_s = 0.0;
    state = step_scramjet_state(spec, state, result, 5.0);

    EXPECT_LT(state.fuel_remaining_kg, 20.0);
}

// (18) Five 0.1-second steps land precisely on 0.5 s of accumulated
// burn time; the integration is a plain sum so the only error source
// is double-precision roundoff (≪ 1e-9 here).  Stays in the state
// integration section despite the user-list ordering.
TEST(ScramjetEngine, StateAccumulatesBurnTime) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.7);
    const auto result = compute_scramjet_thrust(spec, in);

    ScramjetEngineState state;
    state.fuel_remaining_kg = 20.0;
    for (int i = 0; i < 5; ++i) {
        state = step_scramjet_state(spec, state, result, 0.1);
    }

    EXPECT_NEAR(state.accumulated_burn_time_s, 0.5, 1e-9);
}

// ===========================================================================
// TREND MONOTONICITY (2 tests)
// ===========================================================================

// (12) Throttle controls fuel mass flow → equivalence ratio → heat
// release → T_t4 → exit velocity → thrust.  A 3× throttle change at
// the design point must move thrust in the same direction — anything
// else would indicate a sign error in the fuel scheduler.
TEST(ScramjetEngine, ThrottleDownsizesThrust) {
    const auto spec = make_x43_like_spec();
    const auto in_high = ambient_at_scram(7.0, 30000.0, 0.9);
    const auto in_low = ambient_at_scram(7.0, 30000.0, 0.3);

    const auto r_high = compute_scramjet_thrust(spec, in_high);
    const auto r_low = compute_scramjet_thrust(spec, in_low);

    EXPECT_GT(r_high.thrust_N, r_low.thrust_N);
}

// (13) Lower altitude = denser air = more mass flow through the inlet
// (everything downstream scales linearly with ṁ_air).  Standard
// atmosphere gives ρ(25 km) ≈ 0.04 kg/m³ vs ρ(40 km) ≈ 0.0038 kg/m³ —
// roughly an order of magnitude, so the thrust ordering must hold by a
// comfortable margin.
TEST(ScramjetEngine, AltitudeAffectsThrust) {
    const auto spec = make_x43_like_spec();
    const auto in_low_alt = ambient_at_scram(7.0, 25000.0, 0.7);
    const auto in_high_alt = ambient_at_scram(7.0, 40000.0, 0.7);

    const auto r_low_alt = compute_scramjet_thrust(spec, in_low_alt);
    const auto r_high_alt = compute_scramjet_thrust(spec, in_high_alt);

    EXPECT_GT(r_low_alt.thrust_N, r_high_alt.thrust_N);
}

// ===========================================================================
// VALIDATION THROWS (3 tests)
// ===========================================================================

// (14) A negative `minimum_lighting_mach` is physically meaningless —
// the validator must reject the spec before any compute pass.
TEST(ScramjetEngine, ValidateThrowsOnNegativeLightingMach) {
    auto spec = make_x43_like_spec();
    spec.minimum_lighting_mach = -1.0;

    EXPECT_THROW(validate_scramjet_engine_spec(spec), ScramjetEngineError);
}

// (15) `high_enthalpy_correction` is a multiplicative derate floor in
// (0, 1] — values above 1 (which would IMPROVE thrust with Mach) are
// nonsensical and must be rejected.
TEST(ScramjetEngine, ValidateThrowsOnEnthalpyFactorOutOfRange) {
    auto spec = make_x43_like_spec();
    spec.high_enthalpy_correction = 1.5;

    EXPECT_THROW(validate_scramjet_engine_spec(spec), ScramjetEngineError);
}

// (16) A scramjet with zero on-board fuel cannot fly — the validator
// rejects the spec to guarantee `step_scramjet_state` always has a
// well-defined initial fuel mass.
TEST(ScramjetEngine, ValidateThrowsOnZeroFuel) {
    auto spec = make_x43_like_spec();
    spec.fuel_mass_total_kg = 0.0;

    EXPECT_THROW(validate_scramjet_engine_spec(spec), ScramjetEngineError);
}

// ===========================================================================
// step_scramjet_state EDGE CASES (1 test)
// ===========================================================================

// (17) Negative dt is unphysical — the forward-Euler update reverses
// fuel consumption and time accumulation, both of which violate the
// engine state invariants.  Reject loudly.
TEST(ScramjetEngine, NegativeDtThrows) {
    const auto spec = make_x43_like_spec();
    const auto in = ambient_at_scram(7.0, 30000.0, 0.7);
    const auto result = compute_scramjet_thrust(spec, in);
    ScramjetEngineState state;
    state.fuel_remaining_kg = 20.0;

    EXPECT_THROW(step_scramjet_state(spec, state, result, -1.0),
                 ScramjetEngineError);
}
