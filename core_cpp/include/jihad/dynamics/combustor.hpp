/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/combustor.hpp — Air-breathing combustion-chamber primitive
// (ramjet / scramjet) for the JIHAD Advanced Propulsion Physics track.
//
// J-R10.0.2 (DAL D, design_only).  Third primitive in the R10 air-breathing
// foundation, sitting downstream of `air_capture` (J-R10.0.4) and
// `inlet_diffuser` (J-R10.0.1) and upstream of `variable_nozzle` (J-R10.0.3).
// Consumes the inlet-exit stagnation state P_t2, T_t and fuel mass flow,
// adds heat from chemical combustion, and reports the burner-exit
// stagnation state P_t4, T_t4 + chamber-exit Mach + a qualitative verdict
// (Nominal / Lean / Rich / Flameout / ThermallyChoked).
//
// Why two modes?
// --------------
// Air-breathing engines split into two physically distinct regimes at the
// burner:
//
//   * Subsonic combustion (ramjet, M_chamber ~ 0.2-0.6): the diffuser has
//     decelerated the flow to subsonic before injection.  Heat addition is
//     analysed with Rayleigh-flow theory (constant-area, frictionless,
//     heat-add).  Stagnation pressure DROPS as heat is added; if the
//     end-state would require exit Mach > 1, the flow "thermally chokes"
//     and combustion is sizing-limited.  This is the Meteor / SR-71 J58
//     bleed regime.
//
//   * Supersonic combustion (scramjet, M_chamber ~ 1.5-3): the diffuser
//     leaves the flow supersonic; mixing + ignition happen in milliseconds
//     and Rayleigh choke is no longer a binding constraint (the flow can
//     decelerate AND heat at once).  The dominant failure mode is
//     ignition-delay overrun: residence time τ < τ_ign → fuel exits
//     unburned.  This is the X-43A / X-51A / HiFiRE regime.
//
// The two branches share the same energy balance (T_t rise from chemical
// heat release) but use different exit-Mach / pressure-loss models.  See
// Heiser & Pratt Chapters 6 (subsonic) and 7 (supersonic) for the canonical
// treatments.
//
// Engineering approximations (documented inline in .cpp)
// ------------------------------------------------------
//   * Rayleigh flow assumes constant area and constant cp.  Real ramjet
//     combustors are often slightly diverging precisely to relax the
//     choke constraint; we model the textbook constant-area case.
//   * Supersonic stagnation-pressure loss is modelled as a fixed 10 %
//     drop (engineering simplification; real scramjet losses depend on
//     fuel-injection topology and shock-train interaction).
//   * Constant cp = γ·R/(γ−1) with R = 287 J/(kg·K).  No
//     temperature-dependent specific-heat table — adequate for preliminary
//     sizing, NOT for detailed performance prediction.
//   * Combustion efficiency η_c uses a piecewise-linear FAR-based model
//     (see `combustion_efficiency_model` in the .cpp).  No detailed
//     reaction kinetics — flame-holding / equilibrium chemistry are
//     deferred to a later R10.x session.
//
// Categorisation
// --------------
// `design_only` (Rule #6).  Part of the R10 design-time air-breathing
// toolchain; NOT linked into any flight binary on current rocket-boost-
// glide targets.  When dedicated ramjet hardware lands, the equivalent
// flight-side primitive will be re-implemented with HW-validated burner
// maps and fixed-point math.
//
// References
// ----------
//   * Heiser, W. H. & Pratt, D. T., "Hypersonic Airbreathing Propulsion,"
//     AIAA Education Series, 1994.  Ch. 6 (subsonic-combustion ramjet
//     burner), Ch. 7 (supersonic-combustion scramjet burner).
//   * Anderson, J. D., "Modern Compressible Flow: With Historical
//     Perspective," 3rd ed., McGraw-Hill, 2003.  Ch. 3 §3.8-3.9
//     (Rayleigh flow with heat addition); Eqs. 3.83 (T_t/T_t*) and 3.85
//     (P_t/P_t*).
//   * AIAA-2005-3334 and AIAA-2006-7980 (X-43A / X-51A scramjet ground
//     and flight-test reports — HiFiRE-2 supersonic combustion data).
//
// @req SR-DSN-COMBUST-001
// @req SR-DSN-COMBUST-002
// @req SR-DSN-COMBUST-003

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// CombustorMode — selects the heat-addition physics branch.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding CombustorMode requires:
//   - combustor.cpp (Rayleigh vs Brayton branch in compute_combustion)
//   - test_combustor.cpp + ramjet/scramjet engine pipeline
//   - DAL B reviewer pass (drives heat-addition physics)
// Rationale: 2 modes (Subsonic Rayleigh / Supersonic Brayton) cover the
// canonical combustion regimes. A "mixed" mode is intentionally NOT
// supported — would require a new physics model with its own validation.
enum class CombustorMode {
    Subsonic,   ///< Rayleigh-flow heat addition (ramjet, M_in ~ 0.2-0.6).
    Supersonic, ///< Brayton-like supersonic combustion (scramjet, M_in ~ 1.5+).
};

// ---------------------------------------------------------------------------
// CombustorVerdict — qualitative operating-state classification.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding CombustorVerdict requires:
//   - combustor.cpp::classify_health branch + thermally-choked path
//   - test_combustor.cpp + ramjet/scramjet aggregate verdict cascade
//   - DAL B reviewer pass (drives engine pipeline classification)
// Rationale: 5 verdicts cover the canonical combustor health lattice
// (Nominal + Lean/Rich blowout + Flameout + ThermallyChoked). Each maps
// to a distinct physical regime. A new value = new combustion failure
// mode, not an enum extension.
enum class CombustorVerdict {
    Nominal,         ///< 0.85 ≲ η_c ≤ 1.0, φ within stable flammability window.
    Lean,            ///< φ < lean_blowout_ratio · 1 — partial / weak combustion.
    Rich,            ///< φ > rich_blowout_ratio — fuel-rich quench.
    Flameout,        ///< τ < τ_min, OR η_c < 0.30, OR (supersonic) τ_ign > τ.
    ThermallyChoked, ///< Subsonic only — heat addition would drive M_out > 1.
};

// ---------------------------------------------------------------------------
// CombustorSpec — static burner configuration (read once per session).
// ---------------------------------------------------------------------------
struct CombustorSpec {
    /// Combustion-physics branch.  Subsonic for ramjet, Supersonic for
    /// scramjet.  No "mixed" mode is supported in this primitive.
    CombustorMode mode = CombustorMode::Subsonic;

    /// Chamber internal volume [m³].  Used for residence-time computation
    /// τ = V·ρ_chamber / ṁ_total.  Must be > 0.
    Scalar chamber_volume_m3 = 0.0;

    /// Chamber cross-section area [m²].  Used for cross-section velocity
    /// and Rayleigh-flow geometry assumptions.  Must be > 0.
    Scalar chamber_area_m2 = 0.0;

    /// Lower heating value of the fuel [J/kg].  Defaults to typical
    /// kerosene 43 MJ/kg (JP-7 ≈ 43.5, RP-1 ≈ 43.0).  H₂ ≈ 120 MJ/kg.
    /// Must be > 0.
    Scalar fuel_heating_value_J_per_kg = 43.0e6;

    /// Stoichiometric fuel-to-air mass ratio FAR_stoich [-].  Defaults to
    /// kerosene-in-air ≈ 0.0683.  H₂-in-air ≈ 0.0292.  Must be in (0, 0.5].
    Scalar far_stoichiometric = 0.0683;

    /// Lean-blowout equivalence-ratio fraction φ_lean / 1 [-].  When the
    /// operating equivalence ratio φ = FAR / FAR_stoich drops below this
    /// value, the flame holder cannot sustain combustion → Lean verdict.
    /// Must lie in (0, 1].
    Scalar lean_blowout_ratio = 0.50;

    /// Rich-blowout equivalence-ratio fraction φ_rich / 1 [-].  When φ
    /// exceeds this value, fuel-rich quench / soot dominates and the
    /// flame extinguishes → Rich verdict.  Must be > 1.0 (otherwise no
    /// rich operation possible).
    Scalar rich_blowout_ratio = 2.50;

    /// Design-point combustion efficiency [-].  Sets the upper bound on
    /// η_c at peak (φ ≈ 1).  Real ramjets ≈ 0.95-0.99; scramjets at
    /// flight Mach typically 0.80-0.90 due to mixing limits.  Must lie
    /// in (0, 1].
    Scalar baseline_efficiency = 0.95;

    /// Characteristic ignition delay [ms] for supersonic combustion.  If
    /// τ_ign > τ_residence, fuel exits unburned → Flameout.  Set to 0 to
    /// disable this check (subsonic combustion or pre-mixed fuel).  Must
    /// be ≥ 0.
    Scalar ignition_delay_ms = 0.0;

    /// Minimum residence time τ_min [s] for the flame to anchor.  Below
    /// this value, the flow blows the flame downstream → Flameout
    /// regardless of FAR.  Defaults to 100 µs (typical ramjet
    /// flame-holder residence floor).  Must be > 0.
    Scalar minimum_residence_time_s = 1.0e-4;
};

// ---------------------------------------------------------------------------
// CombustorInputs — per-call burner inlet state + fuel command.
// ---------------------------------------------------------------------------
struct CombustorInputs {
    /// Air mass flow into the chamber ṁ_air [kg/s].  Supplied by the
    /// upstream `air_capture` primitive.  Must be > 0.
    Scalar m_dot_air_kg_s = 0.0;

    /// Fuel mass flow into the chamber ṁ_fuel [kg/s].  Throttle command
    /// from the engine controller.  May be 0 (pass-through with no
    /// heat addition).  Must be ≥ 0.
    Scalar m_dot_fuel_kg_s = 0.0;

    /// Chamber-inlet stagnation pressure P_t2 [Pa].  Supplied by the
    /// upstream `inlet_diffuser` primitive (= η_d · P_t∞).  Must be > 0.
    Scalar total_pressure_in_Pa = 0.0;

    /// Chamber-inlet stagnation temperature T_t [K].  Same value as
    /// freestream T_t (shocks are adiabatic).  Must be > 0.
    Scalar total_temperature_in_K = 0.0;

    /// Chamber-inlet Mach number M_2 [-].  Subsonic ≈ 0.2-0.6 for ramjet
    /// after the diffuser; supersonic ≈ 1.5-3 for scramjet.  Must be ≥ 0.
    Scalar mach_in = 0.0;
};

// ---------------------------------------------------------------------------
// CombustorResult — output of `compute_combustion`.
// ---------------------------------------------------------------------------
struct CombustorResult {
    /// Actual fuel-air ratio FAR = ṁ_fuel / ṁ_air [-].
    Scalar far = 0.0;

    /// Equivalence ratio φ = FAR / FAR_stoich [-].  φ = 1 is
    /// stoichiometric; φ < 1 lean; φ > 1 rich.
    Scalar equivalence_ratio = 0.0;

    /// Combustion efficiency η_c [-] ∈ [0, 1].  Fraction of fuel energy
    /// actually converted into heat.  Set by the FAR-based model
    /// `combustion_efficiency_model` (see .cpp).
    Scalar combustion_efficiency = 0.0;

    /// Burner-exit stagnation temperature T_t4 [K] = T_t + ΔT, with the
    /// rise computed from the energy balance Q̇ = ṁ_total · cp · ΔT.
    Scalar total_temperature_out_K = 0.0;

    /// Burner-exit stagnation pressure P_t4 [Pa].  Subsonic mode applies
    /// the Rayleigh-flow loss (Anderson Eq. 3.85); supersonic mode uses
    /// a fixed 10 % loss (engineering simplification — see .cpp).
    Scalar total_pressure_out_Pa = 0.0;

    /// Chamber-exit Mach number M_4 [-].  Subsonic mode solves the
    /// Rayleigh inverse (bisection); supersonic mode uses an isenthalpic
    /// simplification.  Clamped to 1.0 if the subsonic flow thermally
    /// chokes.
    Scalar mach_out = 0.0;

    /// Residence time τ [s] = V_chamber · ρ_chamber / ṁ_total.  Used by
    /// the Flameout and ignition-delay checks.
    Scalar residence_time_s = 0.0;

    /// Total heat release rate Q̇ [W] = ṁ_fuel · h_fuel · η_c.
    Scalar heat_release_W = 0.0;

    /// Qualitative operating-state classification.  Priority (highest
    /// first): Flameout > Lean > Rich > ThermallyChoked > Nominal.
    /// See `compute_combustion` documentation in the .cpp for the
    /// detailed cascade.
    CombustorVerdict verdict = CombustorVerdict::Nominal;
};

// ---------------------------------------------------------------------------
// CombustorError — invariant violation in spec / inputs, or unrecoverable
// numerical failure in the Rayleigh-flow inverse.
// ---------------------------------------------------------------------------
class CombustorError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_combustor_spec — invariant check on the static configuration.
//
// Throws `CombustorError` if any of the following holds:
//   * chamber_volume_m3 ≤ 0
//   * chamber_area_m2 ≤ 0
//   * fuel_heating_value_J_per_kg ≤ 0
//   * far_stoichiometric ≤ 0 or > 0.5 (sanity bound — H₂ ≈ 0.029, kerosene
//     ≈ 0.068; nothing realistic exceeds 0.5)
//   * lean_blowout_ratio not in (0, 1]
//   * rich_blowout_ratio ≤ 1.0 (must permit rich operation)
//   * baseline_efficiency not in (0, 1]
//   * ignition_delay_ms < 0
//   * minimum_residence_time_s ≤ 0
// ---------------------------------------------------------------------------
void validate_combustor_spec(const CombustorSpec& spec);

// ---------------------------------------------------------------------------
// compute_combustion — main entry point.
//
// Algorithm (cited inline in the .cpp at each step):
//   1. validate_combustor_spec(spec) + per-call input validation.
//   2. FAR = ṁ_fuel / ṁ_air;  φ = FAR / FAR_stoich.
//   3. η_c(φ) from the FAR-based model (Heiser & Pratt §6.3 motivation,
//      piecewise-linear engineering shape — see .cpp).
//   4. Energy balance:
//        Q̇ = ṁ_fuel · h_fuel · η_c
//        cp = γ·R / (γ−1),     R = 287 J/(kg·K)
//        ΔT_t = Q̇ / (ṁ_total · cp)
//        T_t4 = T_t + ΔT_t                       (no clamping — see .cpp)
//   5. Residence time τ = V_chamber · ρ_chamber / ṁ_total
//      with ρ_chamber ≈ P_t / (R · T_t) (low-chamber-Mach approximation).
//   6. Branch by `mode`:
//        Subsonic:    Rayleigh-flow inverse for M_out (Anderson Eqs.
//                     3.83 / 3.85).  If T_t4 / T_t* > 1 → mach_out = 1.0
//                     (thermal-choke flag) and the Rayleigh inverse
//                     returns the choking-limit M.
//        Supersonic:  M_out = M_in · √(T_t / T_t4)  (isenthalpic-like
//                     simplification);  P_t4 = 0.90 · P_t2  (fixed
//                     10 % loss engineering simplification).
//   7. Verdict cascade (highest severity wins; see CombustorVerdict).
//   8. Return populated CombustorResult.
//
// Default `gamma = 1.4` corresponds to dry air at ambient temperature.
// ---------------------------------------------------------------------------
[[nodiscard]] CombustorResult compute_combustion(
    const CombustorSpec& spec,
    const CombustorInputs& inputs,
    Scalar gamma = 1.4);

}  // namespace jihad::dynamics
