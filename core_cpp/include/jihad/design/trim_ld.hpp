// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/design/trim_ld.hpp
//
// @req SR-DSN-TRIM-LD-001
//
// Trim L/D estimate — DesignSpec → trim lift-to-drag ratio at a given
// (Mach, altitude). The wizard's Range badge (Stage 1.2 Design
// Constraints) consumes this in place of the pre-J-F-G family-constant
// lookup table (`LIFT_TO_DRAG_BY_FAMILY[family]`) that lived in
// `web/src/composers/familyDesignProfile.ts:215` for the seven
// "horizontal" tactical families (ATGM / AAM / SAM / cruise /
// anti-ship / anti-radiation / loitering / artillery).
//
// Founding instance (Rule #58 self-audit, 2026-06-05 — F-G closure):
// the Range badge displayed `2.9 km` for Qabthah1 by piping a
// dynamics-derived `V_burnout = 249 m/s` into the steady-state glide
// formula `range = V² · (L/D) / (2g)` with `L/D = 0.8` hand-typed as
// a Fleeman class-typical constant. The L/D did NOT respond to fin or
// wing or body geometry changes — a partial Rule #37 (Input-Derived
// Physics) violation that escaped CI because the existing gate
// (`tools/check_input_derived_physics.py`) scopes
// `core_cpp/src/{mission,gnc,dynamics,nav,estimator,sim,design,control}/`
// + `py_glue/m13_py/server/` and does NOT scan `web/src/composers/`
// (the wizard TypeScript layer). This helper closes the loop by
// deriving L/D from the SAME canonical aero building blocks the
// rest of the design library uses (Barrowman wing/fin/nose
// contributions + estimate_cd_from_fineness body axial drag + a
// classical parabolic polar with Oswald induced-drag term).
//
// Methodology — small-alpha 1-g trim glide:
//   1. q = ½·ρ(alt)·v² where v = mach · a_local(alt) (exponential atmo)
//   2. C_L_required = m_wet · g₀ / (q · S_ref)            // 1-g trim
//   3. CN_alpha_total = nose + wing + fin contributions   // Barrowman
//   4. alpha_trim    = C_L_required / CN_alpha_total      // linear
//                       (clamped at ±25° stall)
//   5. C_L           = CN_alpha_total · alpha_trim
//   6. C_D_zero      = estimate_cd_from_fineness(L/D_body)
//      C_D_induced   = max(wing_ca_increment, k·C_L²)
//                       k = 1 / (π · AR_eff · e)  Oswald, e=0.75
//                       AR_eff = wing AR when wings present,
//                                else fall back to 2.0 (slender body)
//   7. L/D = C_L / (C_D_zero + C_D_induced)
//      clamped to [0.05, 12] — physically defensible tactical envelope
//
// Mathematical references (Tier-A — peer-reviewed / mil-spec):
//   * NACA TR-1135 (Allen & Perkins 1951) — slender-body cross-flow
//     drag (informs the 2.0 fallback AR for fin-only airframes).
//   * Fleeman "Tactical Missile Design" 2nd ed. AIAA (2006) — Tables
//     2.3, 9.5, Chapter 9 trim-L/D charts (calibration target; the
//     family-constant table this helper replaces was derived from
//     these tables).
//   * Polhamus 1971 — finite-wing lift theory (informs
//     wing_contribution + wing_ca_increment which this helper
//     consumes verbatim, Rule #23).
//   * Anderson "Fundamentals of Aerodynamics" 5th ed. §5.4 —
//     parabolic drag polar `C_D = C_D_0 + k·C_L²` with Oswald
//     efficiency factor e.
//
// Declared error budget: ±20 % vs full 6-DoF aero-CSV-based truth.
// Rationale: this is an unsteady-flight approximation (steady glide
// at 1-g, linear small-alpha, single Mach point) — twice the
// `ballistic_estimator_3dof` ±10 % budget. For Qabthah1 the helper
// returns ~0.55-0.6 vs the family-typical 0.8 (a real physics signal:
// Qabthah1's stubby fineness 6.3 + small fins puts it below the
// class median). The Range badge is `decision_class: advisory_only`
// (Rule #34) — does not enter certification chain; the 6-DoF
// `mission_envelope.max_range_m` is the authoritative consumer.
//
// Returns 0.0 when the spec lacks the inputs needed for derivation:
//   * d_ref ≤ 0 (no body diameter)
//   * v ≤ 0 (zero airspeed)
//   * CN_alpha_total ≤ 0 (no lifting surfaces — degenerate spec)
//   * m_total ≤ 0 (no mass)
// The TS consumer treats 0.0 as "fall back to family constant"
// (defensive ladder — keeps the wizard responsive on partial drafts
// while still consuming the derived L/D when the spec is complete).

#pragma once

namespace jihad::design {

struct DesignSpec;  // forward decl

// Derive the trim lift-to-drag ratio for a tactical missile airframe
// at the requested (mach, altitude). Returns 0.0 on degenerate spec.
//
// Parameters
//   spec        — full DesignSpec (nose + body + wing + fin_set +
//                 mass_dry_kg + mass_propellant_kg).
//   mach        — Mach number for the aero evaluation point.
//                 Typical: pass the wizard's V_burnout / a_local; a
//                 sensible default is 0.7 (subsonic cruise).
//   altitude_m  — altitude for atmospheric properties (density +
//                 speed of sound). Default 0 (sea level — worst-case
//                 q, conservative L/D estimate).
//
// Returns L/D ∈ [0.05, 12] for valid specs; 0.0 for degenerate inputs.
double derive_trim_ld(const DesignSpec& spec, double mach,
                      double altitude_m = 0.0);

}  // namespace jihad::design
