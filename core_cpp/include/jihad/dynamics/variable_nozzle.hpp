/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/variable_nozzle.hpp — Convergent-divergent (CD) exhaust
// nozzle primitive for air-breathing and rocket propulsion sizing.
//
// J-R10.0.3 (DAL D, design_only).  Third primitive in the R10 Advanced
// Propulsion Physics track.  Sits downstream of the combustor (R10.0.2),
// which delivers the hot total temperature T_t and total pressure P_t of
// the chamber gas, and converts that stored enthalpy into a high-velocity
// exhaust jet — producing thrust.
//
// Variable-throat (ramjet) or fixed (scramjet / boost rocket) geometry is
// selected via `NozzleKind`.  Standard quasi-1D nozzle flow assumptions
// (Anderson Ch. 5) apply throughout: ideal gas, no friction except the
// lumped `expansion_efficiency`, no heat transfer, and isentropic
// expansion in the diverging section when choked.
//
// Why this matters
// ----------------
// The nozzle is the third leg of every air-breathing flow path
// (inlet → combustor → nozzle) and the only thrust-producing component
// of a rocket motor.  The two dominant figures of merit are
//
//   * exit velocity V_e [m/s]               — controls momentum thrust,
//   * pressure-matching ratio P_e / P_amb  — controls thrust efficiency.
//
// A nozzle that is perfectly matched to ambient (P_e ≈ P_amb) develops
// peak thrust for a given chamber state.  Off-design, two penalties
// appear:
//
//   * Overexpanded  (P_e < P_amb, typically low-altitude operation with
//     a large area-ratio nozzle): the back-pressure differential pushes
//     a normal shock inside the divergent section, decelerating the
//     flow and stealing thrust.  Severe overexpansion can produce
//     **negative** installed thrust.
//
//   * Underexpanded (P_e > P_amb, typically high-altitude operation):
//     the plume continues to expand outside the cowl lip and a Prandtl-
//     Meyer fan recovers most of the would-be thrust; the loss is mild.
//
// Choking criterion
// -----------------
// A CD nozzle reaches sonic conditions at its throat (M_throat = 1) when
// the total-to-ambient pressure ratio exceeds the critical ratio
//
//     P_t / P_amb_critical  =  ((γ + 1) / 2)^{γ / (γ − 1)}
//
// (Anderson Eq. 5.18).  For γ = 1.30 (hot combustion products) this is
// ≈ 1.83; for γ = 1.40 (cold air) it is ≈ 1.89.  Below the critical
// ratio the throat remains subsonic and the nozzle delivers degraded
// (subsonic) thrust — captured by the `Unchoked` verdict.
//
// Variable-geometry support
// -------------------------
// Ramjet engines often modulate throat area `A_t` in flight to keep the
// inlet matched as freestream Mach and altitude vary.  When `kind ==
// VariableThroat`, the per-call `throat_area_command_m2` overrides the
// static geometry (clamped to the [min, max] range declared in
// `NozzleGeometry`).  Scramjets and simple solid-rocket nozzles use
// `FixedConvDiv`, which ignores the command channel.  `PluggedConvDiv`
// is reserved for future plug-nozzle modelling and is currently
// unimplemented (using it will throw `NozzleError`).
//
// Categorisation
// --------------
// `design_only` (Rule #6).  This primitive is part of the design-time
// air-breathing propulsion toolchain; it is **not** linked into the
// flight binary on any current target.  When R10 ramjet hardware lands,
// the flight-side equivalent will be re-implemented with fixed-point
// math, HW-validated nozzle-flow tables, and a separate `flight_essential`
// classification.
//
// Consumer surface (Rule #10)
// ---------------------------
// This file consumes the chamber state produced by R10.0.2 Combustor
// and the freestream ambient pressure from `AtmosphereModel`, and feeds
// thrust + Isp to the multi-stage propulsion stack (Stages 4/5 of the
// mission wizard) for air-breather trajectory sizing.
//
// References
// ----------
// * Anderson, J. D., "Modern Compressible Flow: With Historical
//   Perspective", 3rd ed., McGraw-Hill, 2003.  Ch. 5 (quasi-1D nozzle
//   flow); Eq. 5.18 (critical pressure ratio); Eq. 5.20 (area-Mach
//   relation); Eqs. 3.30/3.31 (isentropic stagnation ratios).
// * Sutton, G. P. & Biblarz, O., "Rocket Propulsion Elements",
//   9th ed., Wiley, 2017.  Ch. 3 (CD nozzle thermodynamics, isentropic
//   flow tables, exit-velocity and Isp definitions); Eq. 3-29 (gross
//   thrust formula).
// * Heiser, W. H. & Pratt, D. T., "Hypersonic Airbreathing Propulsion",
//   AIAA Education Series, 1994.  Ch. 5 (variable-geometry nozzles for
//   ramjet / scramjet propulsion).
//
// @req SR-DSN-NOZZLE-001
// @req SR-DSN-NOZZLE-002
// @req SR-DSN-NOZZLE-003

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// NozzleKind — taxonomy of nozzle topologies.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding NozzleKind requires:
//   - variable_nozzle.cpp throat-area treatment branch
//   - test_variable_nozzle.cpp + propulsion pipeline
//   - DAL B reviewer pass (nozzle topology drives thrust calculation)
// Rationale: 3 topologies cover the existing rocket-engine catalog
// (FixedConvDiv / VariableThroat / PluggedConvDiv). Plug-nozzle is
// reserved (not yet implemented). A new value = new mechanical
// topology with its own area-modulation physics.
enum class NozzleKind {
    FixedConvDiv,        ///< Fixed throat + fixed exit (scramjet, simple rockets).
    VariableThroat,      ///< Variable throat area (ramjet — A_t modulated in flight).
    PluggedConvDiv,      ///< Plug-nozzle topology — reserved; not yet implemented.
};

// ---------------------------------------------------------------------------
// NozzleVerdict — qualitative operating-state classification.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding NozzleVerdict requires:
//   - variable_nozzle.cpp::classify_health branch
//   - test_variable_nozzle.cpp + propulsion pipeline verdict cascade
//   - DAL B reviewer pass (drives nozzle-health → propulsion verdict)
// Rationale: 6 verdicts cover the canonical nozzle flow regime taxonomy
// (Choked/Unchoked + Over/Under/Nominal expansion + Choked_Unphysical
// reserved error path). A new value = new flow regime, not an enum
// extension.
enum class NozzleVerdict {
    Choked,                ///< Throat M = 1, supercritical flow established.
    Unchoked,              ///< P_t / P_amb below critical — degraded subsonic thrust.
    Overexpanded,          ///< P_exit < P_amb — shock inside the divergent cone.
    Underexpanded,         ///< P_exit > P_amb — plume continues expanding outside.
    NominalExpansion,      ///< P_exit ≈ P_amb (within ±10 %) — near-peak thrust.
    Choked_Unphysical,     ///< Reserved: numerical error path (T_t or P_t ≤ 0).
};

// ---------------------------------------------------------------------------
// NozzleGeometry — static nozzle description (read once per session).
// ---------------------------------------------------------------------------
struct NozzleGeometry {
    /// Topology selector — controls how `throat_area_command_m2` is treated.
    NozzleKind kind = NozzleKind::FixedConvDiv;

    /// Throat (minimum cross-section) area A_t [m²].  Must be > 0 for
    /// `FixedConvDiv`.  For `VariableThroat`, used as a default when the
    /// per-call `throat_area_command_m2` is zero.
    Scalar throat_area_m2 = 0.0;

    /// Exit cross-section area A_e [m²].  Must be > 0 and ≥ throat area.
    Scalar exit_area_m2 = 0.0;

    /// Minimum commandable throat area [m²] (VariableThroat only).  Must
    /// be > 0; the per-call command is clamped to [min, max].
    Scalar throat_area_min_m2 = 0.0;

    /// Maximum commandable throat area [m²] (VariableThroat only).  Must
    /// be ≥ `throat_area_min_m2`.
    Scalar throat_area_max_m2 = 0.0;

    /// Lumped expansion efficiency η_n ∈ (0, 1] — fraction of the ideal
    /// isentropic exit velocity actually realised.  Boundary-layer
    /// thickening, two-dimensional divergence, and finite-rate chemistry
    /// losses fold into this scalar.  Default 0.98 is representative of
    /// a well-designed conical nozzle (Sutton §3.5).
    Scalar expansion_efficiency = 0.98;
};

// ---------------------------------------------------------------------------
// NozzleInputs — per-call chamber + ambient + commanded state.
//
// `total_pressure_in_Pa` and `total_temperature_in_K` typically come
// from the upstream combustor (R10.0.2); `ambient_pressure_Pa` from the
// vehicle's `AtmosphereModel` sampled at current altitude; `m_dot_total`
// from the combustor mass balance (m_dot_air + m_dot_fuel).
// ---------------------------------------------------------------------------
struct NozzleInputs {
    /// Chamber total (stagnation) pressure P_t [Pa].  Must be > 0.
    Scalar total_pressure_in_Pa = 0.0;

    /// Chamber total (stagnation) temperature T_t [K].  Must be > 0.
    Scalar total_temperature_in_K = 0.0;

    /// Ambient back pressure P_amb [Pa] at vehicle altitude.  Must be ≥ 0
    /// (zero = pure vacuum is valid).
    Scalar ambient_pressure_Pa = 0.0;

    /// Total mass flow ṁ_total [kg/s] through the nozzle (= ṁ_air +
    /// ṁ_fuel for an air-breather, = ṁ_propellant for a rocket).  Must
    /// be ≥ 0; zero is interpreted as "no flow → no thrust".
    Scalar m_dot_total_kg_s = 0.0;

    /// Commanded throat area [m²] for `VariableThroat`.  Zero disables
    /// the command channel and falls back to `geom.throat_area_m2`.
    /// Non-zero values are clamped to [throat_area_min_m2, throat_area_max_m2].
    Scalar throat_area_command_m2 = 0.0;

    /// Specific gas constant R [J/(kg·K)].  Dry air = 287; combustion
    /// products of hydrocarbon fuels typically 290–300.  Must be > 0.
    Scalar gas_constant_J_kg_K = 287.0;

    /// Ratio of specific heats γ [-].  Hot combustion products typically
    /// 1.25–1.30 (not 1.4 — cold-air value).  Must lie in (1.0, 5/3].
    Scalar gamma = 1.30;
};

// ---------------------------------------------------------------------------
// NozzleResult — output of `compute_nozzle()`.
// ---------------------------------------------------------------------------
struct NozzleResult {
    /// Mach number at the throat [-].  Equals 1.0 in the choked regime;
    /// strictly less than 1 in the unchoked regime.
    Scalar throat_mach = 0.0;

    /// Mach number at the exit plane [-].  Supersonic in the choked
    /// regime (set by area ratio); subsonic in the unchoked regime
    /// (set by P_e / P_t = P_amb / P_t isentropic).
    Scalar exit_mach = 0.0;

    /// Exit-plane velocity V_e [m/s].  Choked: `expansion_efficiency` ·
    /// M_e · sqrt(γ · R · T_e).  Unchoked: ideal M_e · sqrt(γ · R · T_e).
    Scalar exit_velocity_m_s = 0.0;

    /// Static exit pressure P_e [Pa].  Choked: isentropic from chamber.
    /// Unchoked: equals `ambient_pressure_Pa` (subsonic outflow matches
    /// the back-pressure boundary condition).
    Scalar exit_pressure_Pa = 0.0;

    /// Static exit temperature T_e [K] — isentropic from chamber T_t.
    Scalar exit_temperature_K = 0.0;

    /// Gross thrust F [N] = ṁ · V_e + (P_e − P_amb) · A_e (Sutton Eq. 3-29).
    /// Forced to 0 when `m_dot_total_kg_s ≤ 0` (no flow, no jet).
    Scalar thrust_N = 0.0;

    /// Specific impulse Isp [s] = F / (ṁ · g0) with g0 = 9.80665 m/s².
    /// Returns 0 when `m_dot_total_kg_s ≤ 0`.
    Scalar specific_impulse_s = 0.0;

    /// Throat area actually used in the calculation [m²] — either the
    /// commanded value (clamped) or the static `geom.throat_area_m2`.
    Scalar effective_throat_area_m2 = 0.0;

    /// Area ratio used in the calculation [-] = exit_area_m2 /
    /// effective_throat_area_m2.
    Scalar effective_area_ratio = 0.0;

    /// Qualitative operating-state verdict (see `NozzleVerdict`).
    NozzleVerdict verdict = NozzleVerdict::Choked;
};

// ---------------------------------------------------------------------------
// NozzleError — invariant violation in geometry or per-call inputs.
// Thrown directly (no `JIHAD_THROW_OR_TRAP` indirection — this primitive
// is design-time only).
// ---------------------------------------------------------------------------
class NozzleError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_nozzle_geometry — throws `NozzleError` on any non-physical
// geometry field:
//   * throat_area_m2 ≤ 0 (for FixedConvDiv) OR
//     throat_area_min/max ≤ 0 (for VariableThroat).
//   * exit_area_m2 ≤ 0.
//   * exit_area_m2 < throat_area_m2 (CD must have an expansion section).
//   * For VariableThroat: throat_area_min_m2 > throat_area_max_m2.
//   * expansion_efficiency outside (0, 1].
//
// Called automatically by `compute_nozzle` as its first action; exposed
// publicly for upstream callers (e.g. mission-spec validators) that
// want to fail-fast on geometry input.
// ---------------------------------------------------------------------------
void validate_nozzle_geometry(const NozzleGeometry& geom);

// ---------------------------------------------------------------------------
// compute_nozzle — main entry point.
//
// Algorithm (cited inline in the .cpp at each step):
//   1. validate_nozzle_geometry(geom).
//   2. Validate per-call inputs (P_t > 0, T_t > 0, R > 0, γ ∈ (1, 5/3],
//      ambient ≥ 0, m_dot ≥ 0).
//   3. Resolve effective throat area (clamp command for VariableThroat).
//   4. Choking test against critical pressure ratio (Anderson Eq. 5.18).
//   5a. UNCHOKED branch  — solve subsonic exit Mach from P_e = P_amb;
//                          recover throat Mach via the area-Mach
//                          relation (subsonic root).
//   5b. CHOKED branch    — throat M = 1; solve supersonic exit Mach from
//                          A_e / A_t (Anderson Eq. 5.20, supersonic root);
//                          compute isentropic P_e, T_e; apply η_n to V_e.
//   6. Thrust (Sutton Eq. 3-29) + Isp (= F / (ṁ · g0)).
//   7. Expansion verdict (NominalExpansion / Over- / Underexpanded) in
//      the choked branch only; Unchoked verdict otherwise.
//
// Throws `NozzleError` on bad inputs or numerical failures.
// ---------------------------------------------------------------------------
[[nodiscard]] NozzleResult compute_nozzle(const NozzleGeometry& geom,
                            const NozzleInputs& inputs);

}  // namespace jihad::dynamics
