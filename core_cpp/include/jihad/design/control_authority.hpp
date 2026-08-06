// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/design/control_authority.hpp — Design-time control-authority estimator.
//
// Computes:
//   * Hinge moment per fin               (§3.1)
//   * Aerodynamic control moment          (§3.2)
//   * Trim deflection at design-point α   (§3.3)
//   * Maneuvering margin                  (§3.4 / §3.5)
//   * Achievable lateral acceleration     (§3.6 / §7.1)
//
// The formulas are first-order analytical (Etkin & Reid 2003, NASA-1135 fin
// theory, Barrowman-style CN_α). They are intentionally *design-time* — the
// 6-DoF simulator (which uses real DATCOM tables) remains the authoritative
// source for actual flight prediction. This estimator targets ±15-20 % of
// full sim — sufficient to flag obvious authority shortfalls before a run.
//
// Entry point: compute_control_authority(spec, q_max_pa, opts)
//   * `q_max_pa` typically comes from `estimate_ballistic_3dof().max_q_pa`
//   * `opts` lets callers override α_trim, δ_max, CL_max when the wizard
//     captures real numbers later (Sprint 3+).
//
// SR backing: SR-DSN-CTRL-001 (trim authority), SR-DSN-CTRL-002 (n-max
// achievable). Added when this header lands.
//
// Sprint 3 extension: SR-DSN-STRUCT-NMAX-001 (structural g-limit clamp).
//
// @req SR-DSN-STRUCT-NMAX-001

#pragma once

#include "jihad/design/design_spec.hpp"

namespace jihad::design {

// -----------------------------------------------------------------------------
// Tunable defaults — exposed as constants so tests can reference them.
// -----------------------------------------------------------------------------

/// Maximum mechanical fin deflection cap, rad. 30° per Zarchan/Siouris first cut.
constexpr double DEFAULT_DELTA_MAX_RAD = 30.0 * 3.14159265358979323846 / 180.0;

/// Maximum usable CL of slender body + cruciform fins, dimensionless.
/// Etkin §6.4 upper-bound for design-time clamping.
constexpr double DEFAULT_CL_MAX = 1.5;

/// Representative trim angle of attack, rad. ≈5° per Siouris §4.2 cruise/midcourse.
constexpr double DEFAULT_ALPHA_TRIM_RAD = 5.0 * 3.14159265358979323846 / 180.0;

/// Hinge-moment derivative per radian for low-aspect-ratio rectangular fins.
/// DATCOM 1978 §6.1.5.1 typical range 0.8 – 1.5; we pick 1.2 as the analytical
/// midpoint matching `M_h = q · S_fin · c̄ · Ch_δ · δ`.
constexpr double DEFAULT_CH_DELTA_PER_RAD = 1.2;

/// Authority-saturation threshold per GAPS §3.5: above this ratio of
/// |δ_trim|/δ_max the controller has < 30 % stroke for disturbance rejection.
constexpr double AUTHORITY_SATURATION_THRESHOLD = 0.70;

/// Standard gravity, m/s².
constexpr double G0 = 9.80665;

/// Default structural lateral g-limit (g). MIL-HDBK-310 §C.2 tactical
/// missile category typical ceiling. Caller should override from the
/// vehicle's `StructuralSpec.lateral_g_limit` once that is wired in.
/// Sprint 3 §6.3.
constexpr double DEFAULT_STRUCTURAL_LATERAL_G_LIMIT = 18.0;

/// Default ultimate-load safety factor for the lateral g envelope
/// (NASA STD-5001A Cat-A 1.5× ultimate). Sprint 3 §6.3.
constexpr double DEFAULT_STRUCTURAL_SAFETY_FACTOR = 1.5;

// -----------------------------------------------------------------------------
// Inputs / outputs
// -----------------------------------------------------------------------------

/// Per-call overrides — leave 0/NaN to use the default constants above.
struct ControlAuthorityOptions {
    /// Worst-case dynamic pressure to design against, Pa. Required (>0).
    double q_max_pa             = 0.0;
    /// Trim angle of attack, rad. 0 → use DEFAULT_ALPHA_TRIM_RAD.
    double alpha_trim_rad       = 0.0;
    /// Mechanical deflection cap, rad. 0 → use DEFAULT_DELTA_MAX_RAD.
    double delta_max_rad        = 0.0;
    /// Lift-coefficient cap, dimensionless. 0 → use DEFAULT_CL_MAX.
    double CL_max               = 0.0;
    /// Hinge-moment derivative, per rad. 0 → use DEFAULT_CH_DELTA_PER_RAD.
    double Ch_delta_per_rad     = 0.0;
    /// Override mass — by default uses spec.(mass_dry + mass_propellant).
    /// 0 → derive from spec.
    double mass_kg_override     = 0.0;

    // Sprint 3 §6.3 — Structural g-limit → guidance n_max clamp.
    /// Lateral structural g-limit (g). 0 → use DEFAULT_STRUCTURAL_LATERAL_G_LIMIT.
    /// Typically wired from `StructuralSpec.lateral_g_limit`.
    double lateral_g_limit            = 0.0;
    /// Ultimate-load safety factor. 0 → use DEFAULT_STRUCTURAL_SAFETY_FACTOR.
    double structural_safety_factor   = 0.0;
};

struct ControlAuthorityResult {
    /// Hinge moment magnitude per fin at trim conditions, N·m.
    double hinge_moment_Nm           = 0.0;
    /// Aerodynamic control moment magnitude at trim, N·m.
    double control_moment_Nm         = 0.0;
    /// Deflection magnitude needed to balance pitch at design α, rad.
    double trim_deflection_rad       = 0.0;
    /// Same in degrees for display.
    double trim_deflection_deg       = 0.0;
    /// Mechanical deflection cap actually used, rad.
    double delta_max_rad             = 0.0;
    /// Maneuvering margin = 1 − |δ_trim|/δ_max, clamped to [0, 1].
    double maneuvering_margin        = 0.0;
    /// Aero-limited achievable lateral acceleration, g.
    double n_max_aero_g              = 0.0;
    /// Actuator-limited achievable lateral acceleration (with trim taken out), g.
    double n_max_actuator_g          = 0.0;
    /// Structural-limited lateral acceleration, g (Sprint 3 §6.3).
    /// = lateral_g_limit / structural_safety_factor.
    double n_max_structural_g        = 0.0;
    /// min(aero, actuator, structural) — what the vehicle can actually
    /// deliver without breaking, g.
    double n_max_achievable_g        = 0.0;
    /// True iff |δ_trim| > AUTHORITY_SATURATION_THRESHOLD · δ_max  (§3.5).
    bool   authority_saturated       = false;
    /// True iff the structural limit is the binding constraint on n_max.
    /// Surfaced by R-COUP-NMAX so the wizard can explain the clamp.
    bool   structural_limited        = false;
    /// First-order CN_δ derived from CN_α + fin/body area ratio.
    double CN_delta_per_rad          = 0.0;
};

// -----------------------------------------------------------------------------
// Geometry primitives — exposed for unit tests + wizard reuse.
// -----------------------------------------------------------------------------

/// Single-fin trapezoidal planform area: 0.5·(c_r + c_t)·s.
double fin_planform_area(const FinSetGeom& fins);

/// Mean aerodynamic chord of a trapezoidal fin (NASA-1135 §3):
///   c̄ = (2/3)·(c_r + c_t − c_r·c_t/(c_r + c_t))
double fin_mean_aerodynamic_chord(const FinSetGeom& fins);

// -----------------------------------------------------------------------------
// Per-formula primitives — exposed for unit tests.
// -----------------------------------------------------------------------------

/// Single-fin hinge moment, N·m: M_h = q · S_fin · c̄ · Ch_δ · δ.
double hinge_moment_per_fin(double q_pa, double S_fin_m2,
                            double c_mac_m, double delta_rad,
                            double Ch_delta_per_rad = DEFAULT_CH_DELTA_PER_RAD);

/// Whole-vehicle aerodynamic control moment, N·m:
///   M_c = q · S_ref · d_ref · CN_δ · δ
double control_moment(double q_pa, double S_ref_m2, double d_ref_m,
                      double delta_rad, double CN_delta_per_rad);

/// First-cut CN_δ from body composite CN_α and the fin/body area ratio
/// (Siouris §4): CN_δ ≈ 0.25 · CN_α · (S_fin_total / S_ref).
double cn_delta_approx(double CN_alpha_per_rad,
                       double S_fin_total_m2,
                       double S_ref_m2);

/// Trim deflection magnitude from steady-pitch balance:
///   |δ_trim| = (CN_α · α · SM) / CN_δ           (returns 0 if CN_δ ≈ 0)
double trim_deflection(double CN_alpha_per_rad,
                       double CN_delta_per_rad,
                       double alpha_trim_rad,
                       double static_margin_calibers);

/// Maneuvering margin clamped to [0, 1].
double maneuvering_margin(double trim_rad, double delta_max_rad);

/// Aero-limited n_max in g: q · S · CL_max / (m · g₀).
double n_max_aero_limited(double q_pa, double S_ref_m2,
                          double CL_max, double mass_kg);

/// Actuator-limited n_max in g (uses |δ_avail| = max(0, δ_max − |δ_trim|)):
///   q · S · CN_δ · |δ_avail| / (m · g₀)
double n_max_actuator_limited(double q_pa, double S_ref_m2,
                              double CN_delta_per_rad,
                              double delta_avail_rad,
                              double mass_kg);

/// Structural-limited n_max in g (Sprint 3 §6.3).
///   n_max_struct = lateral_g_limit / structural_safety_factor
/// Returns 0 if either input is non-positive.
double n_max_structural_limited(double lateral_g_limit,
                                double structural_safety_factor =
                                    DEFAULT_STRUCTURAL_SAFETY_FACTOR);

// -----------------------------------------------------------------------------
// Top-level entry point
// -----------------------------------------------------------------------------

/// Compute every Sprint 2 metric for the given spec. Returns a fully-filled
/// `ControlAuthorityResult`. When inputs are degenerate (q_max ≤ 0, mass ≤ 0,
/// fin geometry zero) the helper returns zero-initialised values rather than
/// raising — design-time UI consumers should treat that as "spec incomplete".
[[nodiscard]] ControlAuthorityResult compute_control_authority(
    const DesignSpec& spec,
    const ControlAuthorityOptions& opts);

}  // namespace jihad::design
