// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_ramjet_engine.cpp — Unit tests for the subsonic-
// combustion ramjet engine primitive (J-R10.1.1, design_only).
//
// Coverage matrix (20 tests total — one per task-spec contract item)
// ------------------------------------------------------------------
//   Nominal / Idle / off-design verdicts        (5 tests, 1-5)
//   Lean / Rich combustion verdicts             (2 tests, 6-7)
//   Performance scaling (throttle / altitude)   (2 tests, 8-9)
//   Component pass-through diagnostics          (5 tests, 10-14)
//   State advance (fuel + burn time)            (4 tests, 15-18)
//   Spec validation guard rails                 (2 tests, 19-20)
//
// All numeric thresholds are calibrated against the Meteor-class
// geometry helper (`make_meteor_like_spec`) at the Mach 3 / 15 km
// design point; cross-references to Heiser & Pratt (HP) and Anderson
// MCF (Anderson) appear at each non-trivial assertion.
//
// @req SR-DSN-RAMJET-001
// @req SR-DSN-RAMJET-002
// @req SR-DSN-RAMJET-003

#include "jihad/dynamics/ramjet_engine.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::dynamics;
using jihad::Scalar;

namespace {

// ---------------------------------------------------------------------------
// Meteor-like ramjet specification (2-shock cone inlet, kerosene burner,
// fixed CD nozzle).  Geometry numbers are public engineering reference
// scale for an air-to-air ramjet sustainer class; not classified data.
// Used by 17 of the 20 tests below.
// ---------------------------------------------------------------------------
RamjetEngineSpec make_meteor_like_spec() {
    RamjetEngineSpec spec;

    // Inlet — 2-shock cone (12° first, 20° cumulative second).  At
    // design Mach 3 the planar β-θ-M solution gives an attached weak
    // oblique on each cone and a terminal normal shock to subsonic.
    spec.inlet.kind = InletKind::TwoShockCone;
    spec.inlet.capture_area_m2 = 0.015;
    spec.inlet.cone_half_angle_rad = 12.0 * M_PI / 180.0;
    spec.inlet.second_cone_half_angle_rad = 20.0 * M_PI / 180.0;
    spec.inlet.design_mach = 3.0;

    // Air capture — same physical area as the inlet, baseline 95 %
    // clean, AoA cosine model with collapse at 20°, Mach-design = 3
    // with a 5 %/Mach off-design slope (HP §2.5.3 representative).
    spec.air_capture.capture_area_m2 = 0.015;
    spec.air_capture.baseline_efficiency = 0.95;
    spec.air_capture.aoa_loss_exponent = 1.0;
    spec.air_capture.aoa_critical_rad = 0.349;
    spec.air_capture.mach_design = 3.0;
    spec.air_capture.mach_loss_slope = 0.05;

    // Combustor — subsonic Rayleigh, kerosene defaults (43 MJ/kg,
    // FAR_stoich = 0.0683).  Chamber volume 10 L, area 200 cm².
    spec.combustor.mode = CombustorMode::Subsonic;
    spec.combustor.chamber_volume_m3 = 0.01;
    spec.combustor.chamber_area_m2 = 0.02;
    spec.combustor.fuel_heating_value_J_per_kg = 43.0e6;
    spec.combustor.far_stoichiometric = 0.0683;
    spec.combustor.baseline_efficiency = 0.95;

    // Nozzle — fixed CD, area ratio 0.025 / 0.012 ≈ 2.08, η_n = 0.97.
    // Hot-gas γ = 1.30 is wired in compute_ramjet_thrust itself; the
    // NozzleGeometry does not own that field (see variable_nozzle.hpp).
    spec.nozzle.kind = NozzleKind::FixedConvDiv;
    spec.nozzle.throat_area_m2 = 0.012;
    spec.nozzle.exit_area_m2 = 0.025;
    spec.nozzle.expansion_efficiency = 0.97;

    // Envelope — HP §11.3 ramjet defaults (Mach 2-5, alt 0-30 km,
    // α ≤ 15°, β ≤ 5°).
    spec.envelope = envelope_for_ramjet();

    spec.design_mach = 3.0;
    spec.design_altitude_m = 15000;
    spec.fuel_mass_total_kg = 50;
    spec.throttle_min = 0.0;
    spec.throttle_max = 1.0;
    return spec;
}

// ---------------------------------------------------------------------------
// ISA-1976 ambient sampler — two-layer model sufficient for sub-30 km
// altitudes.  Troposphere uses the 6.5 K/km lapse + barometric power
// law (Anderson App. A); above 11 km uses the isothermal stratosphere
// segment with exponential pressure decay.  Density derived from the
// ideal-gas law ρ = P / (R · T) with R = 287 J/(kg·K).
// ---------------------------------------------------------------------------
RamjetEngineInputs ambient_at(Scalar mach, Scalar alt_m,
                              Scalar throttle = 0.7) {
    RamjetEngineInputs in;
    in.mach = mach;
    in.altitude_m = alt_m;
    in.alpha_rad = 0;
    in.beta_rad = 0;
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
// 1. NOMINAL / OFF-DESIGN VERDICTS  (tests 1-5)
// ===========================================================================

// (1) Design-point Meteor-class ramjet at Mach 3 / 15 km / throttle 0.7.
//     Pipeline must reach the nozzle and report Nominal with realistic
//     air-breather thrust (multi-kN) and fuel-specific Isp (> 500 s).
TEST(RamjetEngine, NominalAtDesignPoint) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, RamjetEngineVerdict::Nominal);
    EXPECT_GT(r.thrust_N, 1000.0);
    EXPECT_GT(r.specific_impulse_s, 500.0);
}

// (2) Throttle pinned to zero — pipeline must short-circuit before the
//     solvers run; thrust and Isp both exactly zero, verdict Idle.
TEST(RamjetEngine, IdleAtZeroThrottle) {
    const auto spec = make_meteor_like_spec();
    auto in = ambient_at(3.0, 15000);
    in.throttle = 0.0;

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, RamjetEngineVerdict::Idle);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-12);
    EXPECT_NEAR(r.specific_impulse_s, 0.0, 1e-12);
    EXPECT_NEAR(r.m_dot_fuel_kg_s, 0.0, 1e-12);
}

// (3) Mach 1.5 sits below the ramjet envelope minimum Mach 2.0.  The
//     envelope checker returns Unstart; the engine maps it directly to
//     RamjetEngineVerdict::Unstart (envelope-Unstart and engine-Unstart
//     share the same semantic — inlet cannot ingest enough air).  The
//     task accepts Unstart OR OutOfEnvelope.
TEST(RamjetEngine, UnstartBelowDesignMach) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(1.5, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_TRUE(r.verdict == RamjetEngineVerdict::Unstart
                || r.verdict == RamjetEngineVerdict::OutOfEnvelope);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-12);
}

// (4) Mach 6 sits above the ramjet envelope maximum Mach 5.0.  Envelope
//     returns Outside (thermal / structural ceiling); engine reports
//     OutOfEnvelope with zero thrust.
TEST(RamjetEngine, OutOfEnvelopeAtMach6) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(6.0, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, RamjetEngineVerdict::OutOfEnvelope);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-12);
    EXPECT_EQ(r.envelope_verdict, EnvelopeVerdict::Outside);
}

// (5) α = 25° exceeds the ramjet envelope α_max = 15°.  Envelope returns
//     Flameout (cowl-lip flow separation, Anderson Ch. 4 detached-shock
//     limit).  The engine treats envelope-Flameout as OutOfEnvelope
//     (distinct from a combustor-Flameout, which would imply combustion
//     extinction from short residence / FAR pathology).
TEST(RamjetEngine, OutOfEnvelopeOnHighAoA) {
    const auto spec = make_meteor_like_spec();
    auto in = ambient_at(3.0, 15000, 0.7);
    in.alpha_rad = 25.0 * M_PI / 180.0;

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, RamjetEngineVerdict::OutOfEnvelope);
    EXPECT_NEAR(r.thrust_N, 0.0, 1e-12);
    EXPECT_EQ(r.envelope_verdict, EnvelopeVerdict::Flameout);
}

// ===========================================================================
// 2. LEAN / RICH COMBUSTION  (tests 6-7)
// ===========================================================================

// (6) Throttle 0.1 → equivalence ratio φ ≈ 0.1, well below the default
//     lean-blowout floor φ_lean = 0.5.  Combustor returns Lean; the
//     engine forwards the verdict.  Thrust remains positive because the
//     φ-shape η_c model still releases ≈ 18 % of the fuel energy at
//     φ = 0.1 (see combustor.cpp).  Task contract accepts Lean OR
//     Nominal — Lean is the deterministic outcome for the default
//     combustor thresholds used in `make_meteor_like_spec`.
TEST(RamjetEngine, LeanAtLowThrottle) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.1);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_TRUE(r.verdict == RamjetEngineVerdict::Lean
                || r.verdict == RamjetEngineVerdict::Nominal);
    EXPECT_GT(r.thrust_N, 0.0);
}

// (7) Lift throttle_max to 3.0 to permit fuel-rich operation, then
//     command throttle = 2.6 → φ = 2.6, just past the default
//     rich-blowout ratio φ_rich = 2.5.  Combustor verdict goes Rich
//     (the task description names "2.5 (3x stoich)"; we use 2.6 because
//     2.5 sits at the boundary and combustor.cpp uses a strict > test).
TEST(RamjetEngine, RichAtHighThrottle) {
    auto spec = make_meteor_like_spec();
    spec.throttle_max = 3.0;
    auto in = ambient_at(3.0, 15000);
    in.throttle = 2.6;

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_EQ(r.verdict, RamjetEngineVerdict::Rich);
    EXPECT_EQ(r.combustor_verdict, CombustorVerdict::Rich);
}

// ===========================================================================
// 3. PERFORMANCE SCALING  (tests 8-9)
// ===========================================================================

// (8) Linear-ish thrust scaling with throttle: at a fixed flight
//     condition, throttle 0.9 produces strictly more thrust than
//     throttle 0.3.  No tight numeric bound — the rich-shape η_c
//     introduces mild nonlinearity — but the ordering is monotone
//     across the lean-to-near-stoich band (HP §6.3 model property).
TEST(RamjetEngine, ThrustScalesWithThrottle) {
    const auto spec = make_meteor_like_spec();
    const auto in_lo = ambient_at(3.0, 15000, 0.3);
    const auto in_hi = ambient_at(3.0, 15000, 0.9);

    const auto r_lo = compute_ramjet_thrust(spec, in_lo);
    const auto r_hi = compute_ramjet_thrust(spec, in_hi);

    EXPECT_GT(r_hi.thrust_N, r_lo.thrust_N);
}

// (9) Denser air at low altitude → larger ingested ṁ_air → larger
//     thrust at fixed Mach / throttle.  ISA density drops ≈ 5×
//     between 5 km and 25 km, so the thrust ordering is obvious.
TEST(RamjetEngine, ThrustDecreasesWithAltitude) {
    const auto spec = make_meteor_like_spec();
    const auto in_low = ambient_at(3.0, 5000, 0.7);
    const auto in_high = ambient_at(3.0, 25000, 0.7);

    const auto r_low = compute_ramjet_thrust(spec, in_low);
    const auto r_high = compute_ramjet_thrust(spec, in_high);

    EXPECT_GT(r_low.thrust_N, r_high.thrust_N);
}

// ===========================================================================
// 4. COMPONENT PASS-THROUGH DIAGNOSTICS  (tests 10-14)
// ===========================================================================

// (10) 2-shock cone inlet at design Mach 3 must deliver a pressure
//      recovery comfortably above the Pitot single-shock value (≈ 0.33).
//      The two-stage compression keeps η_d in the 0.5-1.0 band; the
//      sanity floor 0.5 ensures we did not silently fall back to a
//      worse-than-Pitot path.
TEST(RamjetEngine, PressureRecoveryFromInlet) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_GE(r.pressure_recovery, 0.5);
    EXPECT_LE(r.pressure_recovery, 1.0);
}

// (11) Heat addition must lift the combustor-exit total temperature
//      substantially above 1000 K — kerosene at near-stoichiometric
//      adds ≈ 1500-2000 K to T_t, so the floor of 1000 K is safely
//      above any noise margin from the Rayleigh inverse.
TEST(RamjetEngine, T_t4_AboveT_tIn) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_GT(r.T_t4_K, 1000.0);
}

// (12) Choked CD nozzle at design point must produce supersonic exit
//      flow.  For area ratio ≈ 2.08 and γ = 1.30, the supersonic root
//      of the area-Mach relation is M_e ≈ 2.2, comfortably above 1.
TEST(RamjetEngine, ExitMachSupersonic) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_GT(r.exit_mach, 1.0);
}

// (13) Exit velocity for a kerosene ramjet at design point sits in the
//      1500-1800 m/s band.  The 800 m/s floor catches gross mis-wiring
//      of the nozzle (e.g. forgetting η_n or feeding cold-air γ instead
//      of hot-gas γ = 1.30) without hand-tuning a tight band.
TEST(RamjetEngine, ExitVelocityHigh) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    EXPECT_GT(r.exit_velocity_m_s, 800.0);
}

// (14) Mass-flow conservation: the fuel-specific Isp definition is
//      F / (ṁ_fuel · g0), so back-computing ṁ_fuel from thrust and Isp
//      must reproduce the result struct's ṁ_fuel field exactly.  This
//      is a tautology of the pipeline — confirms no accidental
//      double-divide or mis-scaling between thrust and Isp.
TEST(RamjetEngine, MassFlowConservation) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);

    const auto r = compute_ramjet_thrust(spec, in);

    const Scalar reconstructed =
        r.thrust_N / (r.specific_impulse_s * 9.80665);
    EXPECT_NEAR(reconstructed, r.m_dot_fuel_kg_s,
                std::max(1e-9, r.m_dot_fuel_kg_s * 1e-9));
    EXPECT_GT(r.m_dot_air_kg_s, 0.0);
    EXPECT_GT(r.m_dot_fuel_kg_s, 0.0);
}

// ===========================================================================
// 5. STATE ADVANCE (FUEL + BURN TIME)  (tests 15-18)
// ===========================================================================

// (15) Forward-Euler one-second step at the design point must consume
//      a non-zero amount of fuel (ṁ_fuel ≈ 0.1 kg/s × 1 s = 0.1 kg).
//      The 50 kg tank loses < 1 kg, so the new fuel is strictly less
//      than the starting 50 kg but well above zero.
TEST(RamjetEngine, StateAdvanceConsumesFuel) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);
    const auto r = compute_ramjet_thrust(spec, in);

    RamjetEngineState state;
    state.fuel_remaining_kg = spec.fuel_mass_total_kg;  // 50 kg
    state.accumulated_burn_time_s = 0.0;

    const auto next = step_ramjet_state(spec, state, r, 1.0);

    EXPECT_LT(next.fuel_remaining_kg, state.fuel_remaining_kg);
    EXPECT_GT(next.fuel_remaining_kg, 0.0);
    EXPECT_NEAR(state.fuel_remaining_kg - next.fuel_remaining_kg,
                r.m_dot_fuel_kg_s * 1.0, 1e-9);
}

// (16) Ten consecutive 0.1 s steps must accumulate to exactly 1.0 s of
//      burn time (within double-precision tolerance).  Tests that
//      accumulated_burn_time_s is a simple additive accumulator with
//      no hidden non-linearity.
TEST(RamjetEngine, StateAccumulatesBurnTime) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);
    const auto r = compute_ramjet_thrust(spec, in);

    RamjetEngineState state;
    state.fuel_remaining_kg = spec.fuel_mass_total_kg;
    state.accumulated_burn_time_s = 0.0;

    for (int i = 0; i < 10; ++i) {
        state = step_ramjet_state(spec, state, r, 0.1);
    }

    EXPECT_NEAR(state.accumulated_burn_time_s, 1.0, 1e-9);
}

// (17) dt = 0 must be the identity: fuel and burn time both unchanged.
//      Important for runners that may emit a zero-dt "settle" step at
//      controller boundaries (mode-switch instants).
TEST(RamjetEngine, ZeroDtPreservesState) {
    const auto spec = make_meteor_like_spec();
    const auto in = ambient_at(3.0, 15000, 0.7);
    const auto r = compute_ramjet_thrust(spec, in);

    RamjetEngineState state;
    state.fuel_remaining_kg = 25.0;
    state.accumulated_burn_time_s = 7.5;

    const auto next = step_ramjet_state(spec, state, r, 0.0);

    EXPECT_NEAR(next.fuel_remaining_kg, state.fuel_remaining_kg, 1e-12);
    EXPECT_NEAR(next.accumulated_burn_time_s,
                state.accumulated_burn_time_s, 1e-12);
}

// (18) Negative dt is rejected (engines cannot run backwards in time).
//      Throws RamjetEngineError with a message naming the dt_s field.
TEST(RamjetEngine, NegativeDtThrows) {
    const auto spec = make_meteor_like_spec();
    RamjetEngineState state;
    state.fuel_remaining_kg = 50.0;
    RamjetEngineResult r{};
    r.m_dot_fuel_kg_s = 0.1;

    EXPECT_THROW(step_ramjet_state(spec, state, r, -0.1),
                 RamjetEngineError);
}

// ===========================================================================
// 6. SPEC VALIDATION GUARD RAILS  (tests 19-20)
// ===========================================================================

// (19) A spec with zero fuel-tank capacity cannot represent a real
//      engine — validate_ramjet_engine_spec rejects it loudly so the
//      caller is forced to set a meaningful tank size.
TEST(RamjetEngine, ValidateThrowsOnZeroFuel) {
    auto spec = make_meteor_like_spec();
    spec.fuel_mass_total_kg = 0.0;

    EXPECT_THROW(validate_ramjet_engine_spec(spec), RamjetEngineError);
}

// (20) An inverted throttle authority (min > max) describes an empty
//      operating band; the validator rejects it before any thrust call
//      can hit a downstream solver with a malformed clamp range.
TEST(RamjetEngine, ValidateThrowsOnInvertedThrottle) {
    auto spec = make_meteor_like_spec();
    spec.throttle_min = 0.8;
    spec.throttle_max = 0.3;

    EXPECT_THROW(validate_ramjet_engine_spec(spec), RamjetEngineError);
}
