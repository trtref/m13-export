// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the CD-nozzle thrust-and-Isp primitive
// (J-R10.0.3 — `compute_nozzle`).
//
// Reference values come from Sutton & Biblarz "Rocket Propulsion
// Elements" 9th ed. Appendix A, Table A-2 (supersonic isentropic-flow
// tables); cross-checked against Anderson "Modern Compressible Flow"
// 3rd ed., Ch. 5.  For γ = 1.30 (representative of hot combustion
// products) the relevant table entry is
//
//     M = 3.00  →  A/A* = 5.166  (and inversely  A/A* = 5.000 → M ≈ 2.97).
//
// Tests are organised in five blocks: (1-4) choked operation across the
// expansion-regime taxonomy, (5-6) unchoked / no-flow degenerate cases,
// (7) variable-throat command channel, (8-9) thermodynamic invariants,
// (10) input validation.
//
// @req SR-DSN-NOZZLE-001
// @req SR-DSN-NOZZLE-002
// @req SR-DSN-NOZZLE-003

#include "jihad/dynamics/variable_nozzle.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::dynamics;
using jihad::Scalar;

namespace {

// Convenience: build a fixed convergent-divergent geometry with ideal
// (η_n = 1) expansion, so that the energy-conservation test sees an
// exact isentropic relation rather than a velocity damped by η_n.
NozzleGeometry make_fixed_cd(double At, double Ae) {
    NozzleGeometry g;
    g.kind = NozzleKind::FixedConvDiv;
    g.throat_area_m2 = At;
    g.exit_area_m2 = Ae;
    g.expansion_efficiency = 1.0;
    return g;
}

// Convenience: build a per-call input struct for hot combustion
// products (γ = 1.30, R = 287 J/(kg·K)).  Variable-throat command is
// left at the default (zero → ignored).
NozzleInputs nominal_inputs(double P_t, double T_t, double P_amb,
                            double m_dot) {
    NozzleInputs in;
    in.total_pressure_in_Pa = P_t;
    in.total_temperature_in_K = T_t;
    in.ambient_pressure_Pa = P_amb;
    in.m_dot_total_kg_s = m_dot;
    in.gas_constant_J_kg_K = 287.0;
    in.gamma = 1.30;
    return in;
}

}  // namespace

// ===========================================================================
// CHOKED OPERATION (4 tests)
// ===========================================================================

// (1) Sea-level launch with a moderately overexpanded nozzle (A/A* = 5,
//     matched-expansion point at this chamber state sits near A/A* ≈ 3.2).
//     Verifies the choked regime, supersonic exit Mach, plausible exit
//     velocity, and a positive sea-level Isp.
TEST(VariableNozzle, ChokedAtSeaLevelStandard) {
    const auto r = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                  nominal_inputs(2.0e6, 2500.0,
                                                 101325.0, 5.0));

    // The chamber-to-ambient ratio (≈ 20) is well above the γ=1.30
    // critical ratio of ≈ 1.83 ⇒ throat is sonic.
    EXPECT_NEAR(r.throat_mach, 1.0, 1e-9);

    // Supersonic exit Mach in a sane envelope (Sutton table gives ≈ 2.97).
    EXPECT_GT(r.exit_mach, 1.0);
    EXPECT_LT(r.exit_mach, 5.0);

    // Exit velocity must comfortably exceed 1.5 km/s for a γ=1.30 hot
    // exhaust expanded through A/A* = 5.
    EXPECT_GT(r.exit_velocity_m_s, 1500.0);

    // Verdict must be one of the three choked-regime expansion states.
    EXPECT_TRUE(r.verdict == NozzleVerdict::Overexpanded
                || r.verdict == NozzleVerdict::NominalExpansion
                || r.verdict == NozzleVerdict::Underexpanded);

    // Sea-level Isp at A/A* = 5 with these inputs is around 140 s once
    // the overexpansion pressure penalty is accounted for (Sutton Ex.
    // 3-2); we assert a conservative > 100 s floor that catches any
    // sign or magnitude error in either the velocity or the gross-
    // thrust formula.
    EXPECT_GT(r.specific_impulse_s, 100.0);
    EXPECT_LT(r.specific_impulse_s, 300.0);  // sanity upper bound
}

// (2) Pure isentropic area-Mach consistency: for γ = 1.30 the supersonic
//     root at A/A* = 5 lies at M ≈ 2.97 (Sutton Appendix A Table A-2).
//     Tight ±0.05 tolerance verifies the bisection solver converges to
//     the canonical Anderson table value.
TEST(VariableNozzle, AreaRatioMachConsistency) {
    const auto r = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                  nominal_inputs(2.0e6, 2500.0,
                                                 1.0, 1.0));

    // Sutton Appendix A Table A-2 (γ = 1.30): A/A* = 5.166 at M = 3.00;
    // back-interpolating gives M ≈ 2.97 at A/A* = 5.000.  The supersonic
    // bisection bracket [1, 30] converges to ~1e-11 precision per spec,
    // far inside the ±0.05 textbook-table tolerance.
    EXPECT_NEAR(r.exit_mach, 2.97, 0.05);
    EXPECT_NEAR(r.throat_mach, 1.0, 1e-9);
}

// (3) High-altitude underexpanded operation: same nozzle, near-vacuum
//     back pressure ⇒ P_e ≫ P_amb, plume keeps expanding outside the
//     cowl, and the gross thrust exceeds the sea-level value because
//     the (P_e − P_amb) · A_e term becomes strongly positive instead
//     of negative.
TEST(VariableNozzle, HighAltitudeUnderexpanded) {
    const auto sea = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                    nominal_inputs(2.0e6, 2500.0,
                                                   101325.0, 5.0));
    const auto alt = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                    nominal_inputs(2.0e6, 2500.0,
                                                   10.0, 5.0));

    EXPECT_EQ(alt.verdict, NozzleVerdict::Underexpanded);
    // P_e > P_amb is the defining feature of underexpansion (back
    // pressure 10 Pa is hardcoded in the input above).
    EXPECT_GT(alt.exit_pressure_Pa, 10.0);

    // Vacuum thrust > sea-level thrust for the same chamber state and
    // overexpanded geometry — this is the fundamental "altitude bonus"
    // captured by the (P_e − P_amb) · A_e term.
    EXPECT_GT(alt.thrust_N, sea.thrust_N);

    // Both runs are in the choked regime (same chamber state).
    EXPECT_NEAR(alt.throat_mach, 1.0, 1e-9);
}

// (4) Sea-level overexpansion with a second-stage-grade area ratio
//     (A/A* = 50, typical for vacuum-optimised upper stages flown at
//     sea level by accident or design).  Static exit pressure collapses
//     to a few kPa, well below atmospheric ⇒ Overexpanded verdict.
TEST(VariableNozzle, SeaLevelOverexpanded) {
    const auto r = compute_nozzle(make_fixed_cd(0.01, 0.50),
                                  nominal_inputs(2.0e6, 2500.0,
                                                 101325.0, 5.0));

    EXPECT_EQ(r.verdict, NozzleVerdict::Overexpanded);
    EXPECT_LT(r.exit_pressure_Pa, 101325.0);
    // Throat still chokes (chamber-to-throat ratio is dominated by
    // chamber stagnation, not by the gigantic area ratio downstream).
    EXPECT_NEAR(r.throat_mach, 1.0, 1e-9);
}

// ===========================================================================
// UNCHOKED / SUBSONIC (2 tests)
// ===========================================================================

// (5) High back pressure relative to chamber stagnation ⇒ the throat
//     fails to reach sonic conditions and the entire nozzle operates
//     subsonically.  Exit Mach is set by P_e = P_amb (subsonic outflow
//     matches the back-pressure boundary condition) rather than by the
//     geometric area ratio.
TEST(VariableNozzle, UnchokedAtHighAmbient) {
    // P_t = 1e5, P_amb = 1.5e5: ambient strictly exceeds chamber
    // stagnation pressure ⇒ no driving Δp ⇒ M_e collapses to zero.
    const auto r = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                  nominal_inputs(1.0e5, 2500.0,
                                                 1.5e5, 0.5));

    EXPECT_EQ(r.verdict, NozzleVerdict::Unchoked);
    EXPECT_LT(r.throat_mach, 1.0);
    EXPECT_LT(r.exit_mach, 1.0);
    EXPECT_LT(r.exit_velocity_m_s, 100.0);  // "small" — well below sonic
}

// (6) Zero commanded mass flow ⇒ no actual jet ⇒ zero thrust and
//     zero Isp.  Without the explicit guard in the thrust formula
//     the residual (P_e − P_amb) · A_e term would leak a non-zero
//     value here — this test pins the guard.
TEST(VariableNozzle, NoMassFlowZeroThrust) {
    const auto r = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                  nominal_inputs(2.0e6, 2500.0,
                                                 101325.0, 0.0));

    EXPECT_NEAR(r.thrust_N, 0.0, 1e-9);
    EXPECT_NEAR(r.specific_impulse_s, 0.0, 1e-12);
    EXPECT_FALSE(std::isnan(r.specific_impulse_s));
    EXPECT_FALSE(std::isnan(r.thrust_N));
}

// ===========================================================================
// VARIABLE THROAT (1 test)
// ===========================================================================

// (7) `VariableThroat` overrides `geom.throat_area_m2` with the per-call
//     command (clamped to [min, max]).  Reducing the throat from the
//     default 0.01 to 0.005 doubles the effective area ratio from 5 to
//     10, which lifts the supersonic exit Mach (Sutton Table A-2:
//     A/A* = 10 → M ≈ 3.59 at γ = 1.30).
TEST(VariableNozzle, VariableThroatRespectsCommand) {
    NozzleGeometry g;
    g.kind = NozzleKind::VariableThroat;
    g.throat_area_m2 = 0.01;          // default — unused when command > 0
    g.throat_area_min_m2 = 0.005;
    g.throat_area_max_m2 = 0.02;
    g.exit_area_m2 = 0.05;
    g.expansion_efficiency = 1.0;

    NozzleInputs in = nominal_inputs(2.0e6, 2500.0, 101325.0, 5.0);
    in.throat_area_command_m2 = 0.005;  // commanded throat, in-range

    const auto r_var = compute_nozzle(g, in);
    const auto r_fixed = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                        nominal_inputs(2.0e6, 2500.0,
                                                       101325.0, 5.0));

    EXPECT_NEAR(r_var.effective_throat_area_m2, 0.005, 1e-12);
    EXPECT_NEAR(r_var.effective_area_ratio, 10.0, 1e-12);
    EXPECT_GT(r_var.exit_mach, r_fixed.exit_mach);
}

// ===========================================================================
// THERMODYNAMIC SANITY (2 tests)
// ===========================================================================

// (8) Steady, adiabatic, isentropic CD nozzle ⇒ total enthalpy is
//     conserved between chamber stagnation and exit:
//
//         h_t  =  h_e  +  V_e² / 2
//         c_p T_t  =  c_p T_e  +  V_e² / 2
//
//     For γ = 1.30, R = 287 J/(kg·K):  c_p = γR/(γ−1) ≈ 1243.67 J/(kg·K).
//     η_n = 1.0 in the helper, so V_e is the ideal isentropic value
//     and the relation closes to machine precision modulo the bisection
//     tolerance.
TEST(VariableNozzle, EnergyConservation) {
    const auto r = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                  nominal_inputs(2.0e6, 2500.0,
                                                 101325.0, 5.0));

    constexpr Scalar gamma = 1.30;
    constexpr Scalar R = 287.0;
    constexpr Scalar cp = gamma * R / (gamma - 1.0);   // ≈ 1243.67
    constexpr Scalar T_t = 2500.0;

    const Scalar lhs = 0.5 * r.exit_velocity_m_s * r.exit_velocity_m_s
                       + cp * r.exit_temperature_K;
    const Scalar rhs = cp * T_t;

    // 1 % is generous: the underlying isentropic relations are exact;
    // the only error source is the bisection's finite precision in M_e
    // (~1e-11), which translates to roughly 1e-9 relative in the
    // enthalpy balance.
    EXPECT_NEAR(lhs, rhs, 0.01 * rhs);
}

// (9) Holding chamber state and ambient fixed, increasing area ratio
//     in the underexpanded regime drives exit Mach upward (more
//     expansion ⇒ more conversion of stagnation enthalpy to kinetic
//     energy), which lifts both V_e and net thrust ⇒ Isp grows.  We
//     run both nozzles at high altitude (P_amb ≈ 100 Pa) so both stay
//     underexpanded — at sea level the A/A* = 20 nozzle would suffer
//     severe overexpansion losses and the trend reverses.
TEST(VariableNozzle, IspIncreasesWithAreaRatio) {
    const auto r_small = compute_nozzle(make_fixed_cd(0.01, 0.05),
                                        nominal_inputs(2.0e6, 2500.0,
                                                       100.0, 5.0));
    const auto r_large = compute_nozzle(make_fixed_cd(0.01, 0.20),
                                        nominal_inputs(2.0e6, 2500.0,
                                                       100.0, 5.0));

    EXPECT_GT(r_large.exit_mach, r_small.exit_mach);
    EXPECT_GT(r_large.exit_velocity_m_s, r_small.exit_velocity_m_s);
    EXPECT_GT(r_large.specific_impulse_s, r_small.specific_impulse_s);
}

// ===========================================================================
// INPUT VALIDATION (1 test)
// ===========================================================================

// (10) Geometry validator rejects (a) a CD nozzle whose exit area is
//      smaller than its throat area (no expansion section — degenerate)
//      and (b) a zero throat area (sonic mass flow is undefined).
TEST(VariableNozzle, ThrowsOnInvalidGeometry) {
    NozzleGeometry bad_no_expansion;
    bad_no_expansion.kind = NozzleKind::FixedConvDiv;
    bad_no_expansion.throat_area_m2 = 0.05;
    bad_no_expansion.exit_area_m2 = 0.01;  // exit < throat — invalid
    bad_no_expansion.expansion_efficiency = 1.0;
    EXPECT_THROW(validate_nozzle_geometry(bad_no_expansion), NozzleError);

    NozzleGeometry bad_zero_throat;
    bad_zero_throat.kind = NozzleKind::FixedConvDiv;
    bad_zero_throat.throat_area_m2 = 0.0;  // zero throat — invalid
    bad_zero_throat.exit_area_m2 = 0.05;
    bad_zero_throat.expansion_efficiency = 1.0;
    EXPECT_THROW(validate_nozzle_geometry(bad_zero_throat), NozzleError);
}
