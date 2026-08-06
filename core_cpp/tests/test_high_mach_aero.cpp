// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the hypersonic aerodynamic correction library
// (R3.8.1 — HighMachAero).
//
// Reference values are taken from Anderson, "Hypersonic and High-
// Temperature Gas Dynamics", 2nd ed., AIAA, 2006, and cross-checked
// against published equilibrium-air tables (NASA CEA / Tauber 1989).
//
// @req SR-AER-HMA-001
// @req SR-AER-HMA-002
// @req SR-AER-HMA-003
// @req SR-AER-HMA-004

#include <gtest/gtest.h>

#include "jihad/dynamics/high_mach_aero.hpp"

#include <cmath>

using jihad::dynamics::HighMachAero;
using jihad::dynamics::HighMachAeroError;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// (1) Modified-Newtonian Cp_max.
// ---------------------------------------------------------------------------

// Anderson §3.4: at Mach → ∞ with γ=1.4, Cp_max → 1.839.
TEST(HighMachAero, CpMaxApproachesAndersonHypersonicLimit) {
    const Scalar cp_max_high_mach = HighMachAero::cp_max_modified_newtonian(
        20.0, 1.4);
    EXPECT_NEAR(cp_max_high_mach, 1.839, 0.005);
}

// Sanity: the limit at γ → 1 collapses to Newtonian Cp = 2 (exactly).
TEST(HighMachAero, CpMaxApproachesNewtonianAtGammaOne) {
    const Scalar cp_max_g105 = HighMachAero::cp_max_modified_newtonian(
        20.0, 1.05);
    EXPECT_GT(cp_max_g105, 1.95);
    EXPECT_LT(cp_max_g105, HighMachAero::CP_MAX_NEWTONIAN_LIMIT + 1e-9);
}

// Cp_max increases monotonically with Mach for γ=1.4 (Anderson Fig. 3.7).
TEST(HighMachAero, CpMaxMonotonicInMach) {
    Scalar prev = HighMachAero::cp_max_modified_newtonian(1.0, 1.4);
    for (Scalar M = 1.5; M <= 25.0; M += 0.5) {
        const Scalar curr = HighMachAero::cp_max_modified_newtonian(M, 1.4);
        EXPECT_GT(curr, prev) << "M = " << M;
        prev = curr;
    }
}

TEST(HighMachAero, CpMaxRejectsSubsonicMach) {
    EXPECT_THROW(HighMachAero::cp_max_modified_newtonian(0.5, 1.4),
                  HighMachAeroError);
}

TEST(HighMachAero, CpMaxRejectsBadGamma) {
    EXPECT_THROW(HighMachAero::cp_max_modified_newtonian(5.0, 1.0),
                  HighMachAeroError);
    EXPECT_THROW(HighMachAero::cp_max_modified_newtonian(5.0, 0.5),
                  HighMachAeroError);
}

// ---------------------------------------------------------------------------
// (1a) Local Cp via sin² law.
// ---------------------------------------------------------------------------

// At normal incidence (θ=π/2) Cp = Cp_max.
TEST(HighMachAero, CpAtNormalIncidenceEqualsCpMax) {
    const Scalar cp_max = HighMachAero::cp_max_modified_newtonian(8.0, 1.4);
    const Scalar cp = HighMachAero::cp_modified_newtonian(M_PI / 2.0, 8.0,
                                                            1.4);
    EXPECT_NEAR(cp, cp_max, 1e-12);
}

// Shadow side (θ ≤ 0) gives Cp = 0.
TEST(HighMachAero, CpShadowSideZero) {
    EXPECT_EQ(HighMachAero::cp_modified_newtonian(-0.1, 8.0, 1.4), 0.0);
    EXPECT_EQ(HighMachAero::cp_modified_newtonian(0.0, 8.0, 1.4), 0.0);
}

// Sin² scaling — at θ = π/4, Cp = 0.5 · Cp_max.
TEST(HighMachAero, CpSinSquaredScaling) {
    const Scalar cp_max = HighMachAero::cp_max_modified_newtonian(8.0, 1.4);
    const Scalar cp = HighMachAero::cp_modified_newtonian(M_PI / 4.0, 8.0,
                                                            1.4);
    EXPECT_NEAR(cp, 0.5 * cp_max, 1e-12);
}

// ---------------------------------------------------------------------------
// (2) γ_effective.
// ---------------------------------------------------------------------------

// At cold (room temperature) the fit returns ~1.40.
TEST(HighMachAero, GammaEffectiveColdAir) {
    EXPECT_NEAR(HighMachAero::gamma_effective(300.0), 1.40, 0.02);
}

// At very high stagnation (≥ 6000 K) γ saturates near 1.20.
TEST(HighMachAero, GammaEffectiveHighTSaturates) {
    const Scalar g = HighMachAero::gamma_effective(8000.0);
    EXPECT_GE(g, 1.18);
    EXPECT_LE(g, 1.22);
}

TEST(HighMachAero, GammaEffectiveMonotoneDecreasing) {
    Scalar prev = HighMachAero::gamma_effective(100.0);
    for (Scalar T = 500.0; T <= 8000.0; T += 250.0) {
        const Scalar curr = HighMachAero::gamma_effective(T);
        EXPECT_LE(curr, prev) << "T = " << T;
        prev = curr;
    }
}

TEST(HighMachAero, GammaEffectiveRejectsZeroOrNegT) {
    EXPECT_THROW(HighMachAero::gamma_effective(0.0), HighMachAeroError);
    EXPECT_THROW(HighMachAero::gamma_effective(-1.0), HighMachAeroError);
}

// ---------------------------------------------------------------------------
// Stagnation temperature.
// ---------------------------------------------------------------------------

// Anderson §6.2 worked example: T_∞=300 K, M=5, γ=1.4 → T_0 = 1800 K.
TEST(HighMachAero, StagnationTemperatureReferenceCase) {
    const Scalar T0 = HighMachAero::stagnation_temperature_K(300.0, 5.0, 1.4);
    EXPECT_NEAR(T0, 1800.0, 1e-9);
}

TEST(HighMachAero, StagnationTemperatureZeroMachReturnsFreestream) {
    EXPECT_NEAR(HighMachAero::stagnation_temperature_K(288.15, 0.0, 1.4),
                288.15, 1e-12);
}

// ---------------------------------------------------------------------------
// (3) Eckert reference temperature.
// ---------------------------------------------------------------------------

// At M=0 and adiabatic wall T_w=T_∞, T* = T_∞.
TEST(HighMachAero, EckertReferenceM0WallEqualsFreestream) {
    EXPECT_NEAR(HighMachAero::eckert_reference_temperature_K(300.0, 0.0,
                                                               300.0),
                300.0, 1e-12);
}

// Anderson §6.5 worked example: T_∞=300 K, M=5, T_w=600 K
// → T*/T_∞ = 1 + 0.032·25 + 0.58·(2−1) = 2.38, T* = 714 K.
TEST(HighMachAero, EckertReferenceWorkedExample) {
    const Scalar T_star = HighMachAero::eckert_reference_temperature_K(
        300.0, 5.0, 600.0);
    EXPECT_NEAR(T_star, 714.0, 0.5);
}

// Higher Mach → higher T* (monotone in M for fixed T_w).
TEST(HighMachAero, EckertReferenceMonotoneInMach) {
    Scalar prev = HighMachAero::eckert_reference_temperature_K(300.0, 0.5,
                                                                 300.0);
    for (Scalar M = 1.0; M <= 10.0; M += 0.5) {
        const Scalar curr = HighMachAero::eckert_reference_temperature_K(
            300.0, M, 300.0);
        EXPECT_GT(curr, prev) << "M = " << M;
        prev = curr;
    }
}

// ---------------------------------------------------------------------------
// (4) Van Driest II compressibility factor.
// ---------------------------------------------------------------------------

// At M ≈ 0 the factor → 1 (incompressible limit).
TEST(HighMachAero, VanDriestFactorIncompressibleLimit) {
    EXPECT_NEAR(HighMachAero::van_driest_II_factor(0.0, 300.0, 300.0, 1.4),
                1.0, 1e-9);
}

// At hypersonic Mach (M=8, T_w=T_∞=300 K, γ=1.4) the factor must be
// > 1 (Cf decreases relative to incompressible) — Anderson Fig. 6.10.
TEST(HighMachAero, VanDriestFactorGreaterThanOneAtHighMach) {
    const Scalar Fc = HighMachAero::van_driest_II_factor(8.0, 300.0, 300.0,
                                                           1.4);
    EXPECT_GT(Fc, 1.5);
    EXPECT_LT(Fc, 6.0);  // sanity upper bound
}

// Monotone in M: Fc grows with Mach for fixed wall ratio (Anderson
// Fig. 6.10 shows Fc rising from 1 at M=0 to ~5 at M=10).
TEST(HighMachAero, VanDriestFactorMonotoneInMach) {
    Scalar prev = 1.0;
    for (Scalar M = 0.5; M <= 10.0; M += 0.5) {
        const Scalar curr = HighMachAero::van_driest_II_factor(M, 300.0,
                                                                 300.0, 1.4);
        EXPECT_GE(curr, prev - 1e-12) << "M = " << M;
        prev = curr;
    }
}

// ---------------------------------------------------------------------------
// (4a) Schultz-Grunow Cf incompressible reference values.
// ---------------------------------------------------------------------------

// At Re = 1e7 the Schultz-Grunow Cf ≈ 0.0026 (Anderson Tab. 6.1).
TEST(HighMachAero, SchultzGrunowReferenceValue) {
    const Scalar Cf = HighMachAero::cf_schultz_grunow_incompressible(1e7);
    EXPECT_NEAR(Cf, 0.0026, 0.0002);
}

TEST(HighMachAero, SchultzGrunowMonotoneDecreasing) {
    Scalar prev = HighMachAero::cf_schultz_grunow_incompressible(1e6);
    for (Scalar Re = 5e6; Re <= 1e9; Re *= 2.0) {
        const Scalar curr = HighMachAero::cf_schultz_grunow_incompressible(Re);
        EXPECT_LT(curr, prev) << "Re = " << Re;
        prev = curr;
    }
}

// ---------------------------------------------------------------------------
// (4b) Combined Van Driest II Cf.
// ---------------------------------------------------------------------------

// Compressible Cf < incompressible Cf at hypersonic Mach.
TEST(HighMachAero, CompressibleCfBelowIncompressible) {
    const Scalar Cf_inc =
        HighMachAero::cf_schultz_grunow_incompressible(1e7);
    const Scalar Cf_comp = HighMachAero::cf_van_driest_2(1e7, 8.0, 300.0,
                                                           300.0, 1.4);
    EXPECT_LT(Cf_comp, Cf_inc);
    EXPECT_GT(Cf_comp, 0.0);
}

// ---------------------------------------------------------------------------
// (5) Adiabatic wall temperature.
// ---------------------------------------------------------------------------

// At r=0.89, M=5, γ=1.4, T_∞=300:
//   T_aw = 300·(1 + 0.89·0.2·25) = 300·5.45 = 1635 K
TEST(HighMachAero, AdiabaticWallReferenceCase) {
    const Scalar T_aw = HighMachAero::adiabatic_wall_temperature_K(
        300.0, 5.0, 1.4, 0.89);
    EXPECT_NEAR(T_aw, 1635.0, 1.0);
}

// At r=1 the formula collapses to T_0.
TEST(HighMachAero, AdiabaticWallAtRecoveryOneMatchesT0) {
    const Scalar T_aw = HighMachAero::adiabatic_wall_temperature_K(
        300.0, 5.0, 1.4, 1.0);
    const Scalar T0 = HighMachAero::stagnation_temperature_K(300.0, 5.0, 1.4);
    EXPECT_NEAR(T_aw, T0, 1e-9);
}

TEST(HighMachAero, AdiabaticWallRejectsBadRecovery) {
    EXPECT_THROW(HighMachAero::adiabatic_wall_temperature_K(300, 5, 1.4, 0.0),
                  HighMachAeroError);
    EXPECT_THROW(HighMachAero::adiabatic_wall_temperature_K(300, 5, 1.4, 1.5),
                  HighMachAeroError);
}
