// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/design/static_margin.hpp — Barrowman analytical static margin.
//
// Provides closed-form, design-time estimates of:
//   * (CN_α)_total      — overall normal-force slope coefficient (per radian)
//   * x_cp              — center of pressure axial location (m from nose tip)
//   * static_margin     — (x_cp - x_cg) / d_ref, in body-diameters (calibers)
//
// Reference: J. S. Barrowman, "The Practical Calculation of the Aerodynamic
// Characteristics of Slender Finned Vehicles", NASA TM X-73256 (1967).
//
// Validity envelope (as a *design-time* estimate):
//   * Subsonic to low-supersonic: M ≤ 1.5  (Barrowman is incompressible-ideal)
//   * Small angle of attack: α ≤ ~10°
//   * Long, slender body: L/D ≥ 6
//   * Fins are flat plates, attached at body surface (no body offset)
//
// Outside this envelope, the estimate degrades to ~±20% of full-fidelity
// CFD. SR-UX-042 documents this as "design-time tolerance ±15%". The
// constraint badge UI marks values explicitly with an "ESTIMATE" badge per
// DAL-C classification (DESIGN_TIME_FEEDBACK_PLAN.md §13).

#pragma once

#include "jihad/design/design_spec.hpp"

namespace jihad::design {

// ---------------------------------------------------------------------------
// Per-surface contribution returned by individual Barrowman calculators.
//
// CN_alpha_per_rad — normal force coefficient slope, units 1/rad.
//                    Reference area is implicitly the body cross-section
//                    (S_ref = π * d_ref² / 4); both surfaces use the same.
// x_cp_m_from_nose — axial position of the surface's center of pressure,
//                    measured from the nose tip in meters.
// ---------------------------------------------------------------------------
struct AeroContribution {
    double CN_alpha_per_rad   = 0.0;
    double x_cp_m_from_nose   = 0.0;
};

// ---------------------------------------------------------------------------
// Barrowman per-surface formulas.
// ---------------------------------------------------------------------------

// Nose cone: CN_α = 2.0 (for any pointed shape with attached flow), and the
// x_cp depends on the shape:
//   Conical:    x_cp = 0.666 * L_n
//   Ogive:      x_cp = 0.466 * L_n   (tangent ogive, common amateur shape)
//   Parabolic:  x_cp = 0.500 * L_n
//   VonKarman:  x_cp = 0.500 * L_n   (approximation; exact is 0.5 for k=0)
AeroContribution nose_contribution(const NoseConeGeom& nose);

// Trapezoidal fin set with body interference (Kfb factor).
//
//   d_ref_m — reference diameter for nondimensionalization (body main diameter)
//   body_diameter_at_fins_m — actual local diameter where fins attach
//                              (used to compute fin radius R = d_at_fins/2 for
//                               body-fin interference)
//
// Returns (CN_α)_fins · K_fb and the fin set's center-of-pressure axial
// location (from nose tip).
AeroContribution fins_contribution(const FinSetGeom&  fins,
                                   double             body_diameter_at_fins_m,
                                   double             d_ref_m);

// ---------------------------------------------------------------------------
// Aggregate result for the whole vehicle.
// ---------------------------------------------------------------------------
struct StaticMarginResult {
    double CN_alpha_total_per_rad = 0.0;  // sum across surfaces
    double x_cp_m_from_nose       = 0.0;  // weighted by CN_α
    double x_cg_m_from_nose       = 0.0;  // copied from spec at requested loading
    double static_margin_calibers = 0.0;  // (x_cp - x_cg) / d_ref
    double d_ref_m                = 0.0;  // for traceability
    double mach                   = 0.0;  // Mach the wing branch was evaluated at
                                          // (Rule #36 output provenance + Rule #72)
};

// ---------------------------------------------------------------------------
// Rule #72 (Approximation Regime Coverage Discipline) — SG-8 closure.
//
// The wing branch uses Polhamus + Prandtl-Glauert compressibility + quarter-
// chord sweep correction (see wing_lift.hpp::wing_lift_curve_slope_per_rad),
// so its CN_α (and therefore the vehicle's CP + static margin) DOES vary
// with Mach. Pre-J-R7.RULE72.1 the Mach was hardcoded inside the solver to
// 0.3, which silently mis-classified every vehicle whose operational
// envelope sat outside Mach 0.25-0.4 (LRASM cruise at 0.7, ATGM at 2.0,
// transonic CP-migration regime at 0.85-1.15 — all invisible to the badge).
//
// The default value 0.3 is the historical hardcoded baseline, kept here as
// the default to preserve bit-exact backward compat (Rule #20) for every
// pre-J-R7.RULE72.1 caller. New callers SHOULD pass the operational Mach
// (or use the envelope variant below for worst-case across a range).
// ---------------------------------------------------------------------------
constexpr double kDefaultDesignTimeMach = 0.3;

// ---------------------------------------------------------------------------
// Top-level entry point.
//
// propellant_fraction_remaining ∈ [0, 1]:
//   1.0 → wet (full propellant) — typically gives the *worst* (most-aft) CG
//   0.0 → dry (burnout)         — typically gives the *best* (most-forward) CG
//
// The CG migrates as propellant burns. Stability must hold at *both* extremes
// — full-tank static margin is the design-critical case for tactical missiles
// since CG is most aft when propellant tank is full.
//
// mach (Rule #72 — added J-R7.RULE72.1): the Mach the wing branch is evaluated
// at. Defaults to kDefaultDesignTimeMach for bit-exact backward compat with
// every pre-fix caller; new callers SHOULD pass their vehicle's operational
// Mach. The fin + nose branches are Mach-independent in Barrowman (slender-
// body theory, Mach drops out), so wingless airframes get bit-exact-identical
// results regardless of the Mach passed (no-op + no aliasing).
// ---------------------------------------------------------------------------
[[nodiscard]] StaticMarginResult compute_static_margin(
    const DesignSpec& spec,
    double propellant_fraction_remaining,
    double mach = kDefaultDesignTimeMach);

// ---------------------------------------------------------------------------
// Rule #72 envelope variant — SG-8 closure.
//
// Samples the static margin uniformly across [mach_min, mach_max] in
// `n_samples` points and returns the WORST case (the sample with the
// smallest `static_margin_calibers`, i.e. the least stable). Use this on
// any vehicle whose operational envelope spans a Mach range where the wing
// branch's CN_α changes appreciably (essentially anything outside Mach
// 0.25-0.4 — see wing_lift docs for the Prandtl-Glauert + transonic
// behaviour).
//
// The reported `worst_case.mach` names the Mach the worst SM was found at,
// so the operator-facing UI can render "Static margin: +0.4 cal @ Mach 0.9
// (transonic CP-shift)" instead of a single misleading number.
//
// Wingless airframes (no spec.has_wing) get the constant Barrowman result;
// the envelope still samples N points (for caller-side determinism) but
// returns the same number at the lowest Mach (= the function is constant).
// ---------------------------------------------------------------------------
struct StaticMarginEnvelopeResult {
    StaticMarginResult worst_case;     // worst (least-stable) SM sample
    double             mach_min  = 0.0;
    double             mach_max  = 0.0;
    int                samples   = 0;  // how many samples were taken
};

[[nodiscard]] StaticMarginEnvelopeResult compute_static_margin_envelope(
    const DesignSpec& spec,
    double propellant_fraction_remaining,
    double mach_min,
    double mach_max,
    int    n_samples = 11);

// Convenience: returns just the static margin in calibers at full-tank
// (worst-case for stability) at the default-baseline Mach (0.3). Used by
// the live constraint badge UI. Bit-exact backward compat — calls into the
// new Mach-aware overload with kDefaultDesignTimeMach.
double compute_static_margin_calibers_full_tank(const DesignSpec& spec);

// Convenience: returns just the static margin in calibers at burnout
// (best-case for stability) at the default-baseline Mach (0.3).
double compute_static_margin_calibers_dry(const DesignSpec& spec);

// Rule #72 Mach-aware convenience wrappers — for callers that know their
// vehicle's operational Mach (e.g. a wizard that has the mission cruise
// speed in hand). Bit-equivalent to `compute_static_margin(spec, frac,
// mach).static_margin_calibers`.
double compute_static_margin_calibers_full_tank_at_mach(const DesignSpec& spec,
                                                        double mach);
double compute_static_margin_calibers_dry_at_mach(const DesignSpec& spec,
                                                  double mach);

}  // namespace jihad::design
