/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the air-breathing combustion-chamber primitive
// (J-R10.0.2 — `compute_combustion`).
//
// Test layout:
//   * Nominal operation        — 4 tests (subsonic stoich / lean / rich,
//                                supersonic stoich).
//   * Thermodynamics           — 3 tests (energy balance, zero-fuel
//                                pass-through, Rayleigh pressure loss).
//   * Verdict transitions      — 3 tests (thermal choke, residence-time
//                                flameout, scramjet ignition-delay).
//   * Input validation         — 2 tests (zero chamber volume, zero air).
//
// Reference relations used in expected-value derivations:
//   * cp = γ·R/(γ−1) with R = 287 J/(kg·K)  →  cp(γ=1.4) = 1004.5 J/(kg·K)
//   * Rayleigh T_t/T_t* at M=0.3, γ=1.4   →  0.3469 (Anderson Eq. 3.83)
//   * Rayleigh T_t/T_t* at M=0.5, γ=1.4   →  0.6914
//   * Rayleigh T_t/T_t* at M=0.2, γ=1.4   →  0.1736
//
// @req SR-DSN-COMBUST-001
// @req SR-DSN-COMBUST-002
// @req SR-DSN-COMBUST-003

#include "jihad/dynamics/combustor.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::dynamics;
using jihad::Scalar;

namespace {

// Canonical kerosene-fuelled subsonic ramjet burner — used by 8 of the
// 12 tests.  Chamber volume 10 L, area 200 cm²; defaults otherwise.
CombustorSpec make_subsonic_kerosene() {
    CombustorSpec s;
    s.mode = CombustorMode::Subsonic;
    s.chamber_volume_m3 = 0.01;       // 10 L
    s.chamber_area_m2 = 0.02;         // 200 cm²
    s.fuel_heating_value_J_per_kg = 43.0e6;
    s.far_stoichiometric = 0.0683;
    s.baseline_efficiency = 0.95;
    return s;
}

// Canonical hydrogen-fuelled scramjet burner — used by the supersonic
// tests.  Smaller chamber (5 L); 0.5 ms ignition delay representative of
// dual-mode scramjet ground-test data.
CombustorSpec make_supersonic_h2() {
    CombustorSpec s;
    s.mode = CombustorMode::Supersonic;
    s.chamber_volume_m3 = 0.005;
    s.chamber_area_m2 = 0.01;
    s.fuel_heating_value_J_per_kg = 120.0e6;    // H₂
    s.far_stoichiometric = 0.0292;              // stoichiometric H₂ in air
    s.baseline_efficiency = 0.85;
    s.ignition_delay_ms = 0.5;                  // 0.5 ms typical scramjet
    s.minimum_residence_time_s = 1.0e-4;
    return s;
}

constexpr Scalar kCpAir = 1004.5;   // cp for γ=1.4, R=287 J/(kg·K).

}  // namespace

// ===========================================================================
// NOMINAL OPERATION (4 tests)
// ===========================================================================

// (1) Subsonic ramjet at design stoichiometric kerosene — verdict Nominal,
//     η_c near baseline, dT substantial (heat actually released).
TEST(Combustor, SubsonicNominalAtStoichiometric) {
    const auto s = make_subsonic_kerosene();
    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 2.0 * 0.0683;   // φ = 1.0
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    const auto r = compute_combustion(s, in);

    EXPECT_EQ(r.verdict, CombustorVerdict::Nominal);
    EXPECT_GT(r.combustion_efficiency, 0.93);
    EXPECT_GT(r.total_temperature_out_K - in.total_temperature_in_K, 1500.0);
    const Scalar expected_heat =
        in.m_dot_fuel_kg_s * 43.0e6 * r.combustion_efficiency;
    EXPECT_NEAR(r.heat_release_W, expected_heat, 1.0);
    EXPECT_NEAR(r.far, in.m_dot_fuel_kg_s / in.m_dot_air_kg_s, 1e-12);
    EXPECT_NEAR(r.equivalence_ratio, 1.0, 1e-12);
}

// (2) Lean operation (φ = 0.3 below the φ_lean = 0.5 blowout floor):
//     verdict Lean, η_c reduced (model ramps eta_c down toward 0 in the
//     lean limit), but heat is still released so T_t still rises.
TEST(Combustor, SubsonicLeanOperation) {
    const auto s = make_subsonic_kerosene();
    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 0.3 * 0.0683 * 2.0;   // φ = 0.3
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    const auto r = compute_combustion(s, in);

    EXPECT_EQ(r.verdict, CombustorVerdict::Lean);
    EXPECT_LT(r.combustion_efficiency, s.baseline_efficiency * 0.7);
    EXPECT_GT(r.total_temperature_out_K, in.total_temperature_in_K);
    EXPECT_NEAR(r.equivalence_ratio, 0.3, 1e-12);
}

// (3) Rich operation (φ = 3.0 above the φ_rich = 2.5 blowout limit):
//     verdict Rich, η_c collapses to ≈ 0.30 · baseline per the rich-
//     blowout model.
TEST(Combustor, SubsonicRichOperation) {
    const auto s = make_subsonic_kerosene();
    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 3.0 * 0.0683 * 2.0;   // φ = 3.0
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    const auto r = compute_combustion(s, in);

    EXPECT_EQ(r.verdict, CombustorVerdict::Rich);
    EXPECT_NEAR(r.combustion_efficiency, s.baseline_efficiency * 0.30,
                s.baseline_efficiency * 0.05);
    EXPECT_NEAR(r.equivalence_ratio, 3.0, 1e-12);
}

// (4) Scramjet stoichiometric H₂ at M_in = 2.5 — verdict Nominal, the
//     supersonic exit Mach must be strictly below the inflow Mach
//     (heat addition decelerates supersonic flow), and η_c is near
//     baseline.
TEST(Combustor, SupersonicNominal) {
    const auto s = make_supersonic_h2();
    CombustorInputs in;
    in.m_dot_air_kg_s = 10.0;
    in.m_dot_fuel_kg_s = 10.0 * 0.0292;        // φ = 1.0
    in.total_pressure_in_Pa = 1.0e6;
    in.total_temperature_in_K = 1200.0;
    in.mach_in = 2.5;

    const auto r = compute_combustion(s, in);

    EXPECT_EQ(r.verdict, CombustorVerdict::Nominal);
    EXPECT_LT(r.mach_out, in.mach_in);
    EXPECT_GT(r.combustion_efficiency, 0.80);
    EXPECT_NEAR(r.equivalence_ratio, 1.0, 1e-12);
}

// ===========================================================================
// THERMODYNAMICS (3 tests)
// ===========================================================================

// (5) Energy balance must round-trip exactly: the reported T_t_out − T_t_in
//     must equal Q̇ / (ṁ_total · cp) to within 1 K.  Sanity check that
//     compute_combustion does not silently clamp T_t_out (which would
//     break the conservation contract — see .cpp Step 4).
TEST(Combustor, EnergyBalanceConsistency) {
    const auto s = make_subsonic_kerosene();
    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 2.0 * 0.0683;
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    const auto r = compute_combustion(s, in);

    const Scalar m_dot_total = in.m_dot_air_kg_s + in.m_dot_fuel_kg_s;
    const Scalar expected_dT =
        in.m_dot_fuel_kg_s * 43.0e6 * r.combustion_efficiency
        / (m_dot_total * kCpAir);
    const Scalar actual_dT =
        r.total_temperature_out_K - in.total_temperature_in_K;
    EXPECT_NEAR(actual_dT, expected_dT, 1.0);
}

// (6) Zero fuel → no heat addition; T_t_out must equal T_t_in exactly,
//     η_c = 0, heat release = 0, FAR = 0.
TEST(Combustor, NoFuelNoHeating) {
    const auto s = make_subsonic_kerosene();
    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 0.0;                  // KEY: no fuel
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    const auto r = compute_combustion(s, in);

    EXPECT_NEAR(r.total_temperature_out_K, in.total_temperature_in_K, 1e-9);
    EXPECT_NEAR(r.combustion_efficiency, 0.0, 1e-12);
    EXPECT_NEAR(r.heat_release_W, 0.0, 1e-9);
    EXPECT_NEAR(r.far, 0.0, 1e-12);
}

// (7) Subsonic mode with moderate (non-choking) heat addition must show
//     the Rayleigh-flow stagnation-pressure loss — at least 1 % of the
//     inflow stagnation pressure.  M_in = 0.2 keeps the operating point
//     comfortably away from thermal choking so the Rayleigh inverse
//     yields a sub-sonic exit Mach (i.e. exercises the genuine bisection
//     branch, not the choke-clamp).
TEST(Combustor, PressureLossSubsonic) {
    const auto s = make_subsonic_kerosene();
    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 0.6 * 0.0683 * 2.0;   // φ = 0.6 (slightly lean)
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.2;

    const auto r = compute_combustion(s, in);

    EXPECT_LT(r.total_pressure_out_Pa, in.total_pressure_in_Pa);
    const Scalar loss_frac =
        (in.total_pressure_in_Pa - r.total_pressure_out_Pa)
        / in.total_pressure_in_Pa;
    EXPECT_GT(loss_frac, 0.01);
    EXPECT_LT(r.mach_out, 1.0);   // genuine subsonic exit (no choke clamp)
}

// ===========================================================================
// VERDICT TRANSITIONS (3 tests)
// ===========================================================================

// (8) Severe subsonic thermal choke — high inflow Mach + low T_t_in + φ
//     in the "mid-range" (so neither Lean nor Rich) drives the energy-
//     balance T_t_out far above T_t* (Rayleigh choking total
//     temperature).  Expect ThermallyChoked verdict and mach_out clamped
//     to exactly 1.0.
TEST(Combustor, ThermalChokingDetected) {
    auto s = make_subsonic_kerosene();
    s.chamber_volume_m3 = 0.005;               // smaller chamber

    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 2.0 * 0.0683 * 2.0;   // φ = 2.0 (mid rich)
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 400.0;          // lower T_t → lower T_t*
    in.mach_in = 0.5;                           // higher M_in → lower T_t*

    const auto r = compute_combustion(s, in);

    EXPECT_EQ(r.verdict, CombustorVerdict::ThermallyChoked);
    EXPECT_NEAR(r.mach_out, 1.0, 1e-12);
}

// (9) Minimum residence time set unrealistically high (1 s).  Any
//     reasonable air mass flow through the 10 L chamber gives τ in the
//     millisecond range — three orders of magnitude below the floor →
//     Flameout regardless of FAR.
TEST(Combustor, FlameoutOnTooShortResidence) {
    auto s = make_subsonic_kerosene();
    s.minimum_residence_time_s = 1.0;          // 1 second floor

    CombustorInputs in;
    in.m_dot_air_kg_s = 10.0;
    in.m_dot_fuel_kg_s = 10.0 * 0.0683;
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    const auto r = compute_combustion(s, in);

    EXPECT_EQ(r.verdict, CombustorVerdict::Flameout);
    EXPECT_LT(r.residence_time_s, s.minimum_residence_time_s);
}

// (10) Scramjet with absurd ignition delay (100 ms — physically larger
//      than the entire flow transit time) — fuel exits unburned →
//      Flameout (ignition-delay branch of the verdict cascade).
TEST(Combustor, ScramjetIgnitionDelayCausesFlameout) {
    auto s = make_supersonic_h2();
    s.ignition_delay_ms = 100.0;               // wildly long delay

    CombustorInputs in;
    in.m_dot_air_kg_s = 10.0;
    in.m_dot_fuel_kg_s = 10.0 * 0.0292;
    in.total_pressure_in_Pa = 1.0e6;
    in.total_temperature_in_K = 1200.0;
    in.mach_in = 2.5;

    const auto r = compute_combustion(s, in);

    EXPECT_EQ(r.verdict, CombustorVerdict::Flameout);
    EXPECT_GT(s.ignition_delay_ms, r.residence_time_s * 1000.0);
}

// ===========================================================================
// INPUT VALIDATION (2 tests)
// ===========================================================================

// (11) chamber_volume_m3 = 0 must throw CombustorError out of
//      validate_combustor_spec / compute_combustion.
TEST(Combustor, ThrowsOnZeroChamberVolume) {
    auto s = make_subsonic_kerosene();
    s.chamber_volume_m3 = 0.0;                  // invalid

    CombustorInputs in;
    in.m_dot_air_kg_s = 2.0;
    in.m_dot_fuel_kg_s = 0.1;
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    EXPECT_THROW(compute_combustion(s, in), CombustorError);
}

// (12) m_dot_air = 0 must throw — no combustion is possible without an
//      oxidiser stream.
TEST(Combustor, ThrowsOnZeroAirFlow) {
    const auto s = make_subsonic_kerosene();
    CombustorInputs in;
    in.m_dot_air_kg_s = 0.0;                    // invalid
    in.m_dot_fuel_kg_s = 0.1;
    in.total_pressure_in_Pa = 200000.0;
    in.total_temperature_in_K = 600.0;
    in.mach_in = 0.3;

    EXPECT_THROW(compute_combustion(s, in), CombustorError);
}
