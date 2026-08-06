/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/design/control_authority.cpp — Sprint 2 GAPS §3 + §7 closure.
//
// CATEGORY: design_only

#include "jihad/design/control_authority.hpp"
#include "jihad/design/static_margin.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::design {

// ─── Geometry primitives ────────────────────────────────────────────────────

double fin_planform_area(const FinSetGeom& fins) {
    return 0.5 * (fins.root_chord_m + fins.tip_chord_m) * fins.semi_span_m;
}

double fin_mean_aerodynamic_chord(const FinSetGeom& fins) {
    const double cr = fins.root_chord_m;
    const double ct = fins.tip_chord_m;
    if (cr + ct <= 0.0) return 0.0;
    return (2.0 / 3.0) * (cr + ct - (cr * ct) / (cr + ct));
}

// ─── Per-formula primitives ─────────────────────────────────────────────────

double hinge_moment_per_fin(double q_pa, double S_fin_m2,
                            double c_mac_m, double delta_rad,
                            double Ch_delta_per_rad) {
    return q_pa * S_fin_m2 * c_mac_m * Ch_delta_per_rad * delta_rad;
}

double control_moment(double q_pa, double S_ref_m2, double d_ref_m,
                      double delta_rad, double CN_delta_per_rad) {
    return q_pa * S_ref_m2 * d_ref_m * CN_delta_per_rad * delta_rad;
}

double cn_delta_approx(double CN_alpha_per_rad,
                       double S_fin_total_m2,
                       double S_ref_m2) {
    if (S_ref_m2 <= 0.0) return 0.0;
    return 0.25 * CN_alpha_per_rad * (S_fin_total_m2 / S_ref_m2);
}

double trim_deflection(double CN_alpha_per_rad,
                       double CN_delta_per_rad,
                       double alpha_trim_rad,
                       double static_margin_calibers) {
    if (std::abs(CN_delta_per_rad) < 1e-9) return 0.0;
    return (CN_alpha_per_rad * alpha_trim_rad * static_margin_calibers)
           / CN_delta_per_rad;
}

double maneuvering_margin(double trim_rad, double delta_max_rad) {
    if (delta_max_rad <= 0.0) return 0.0;
    const double ratio = std::abs(trim_rad) / delta_max_rad;
    return std::clamp(1.0 - ratio, 0.0, 1.0);
}

double n_max_aero_limited(double q_pa, double S_ref_m2,
                          double CL_max, double mass_kg) {
    if (mass_kg <= 0.0) return 0.0;
    return (q_pa * S_ref_m2 * CL_max) / (mass_kg * G0);
}

double n_max_actuator_limited(double q_pa, double S_ref_m2,
                              double CN_delta_per_rad,
                              double delta_avail_rad,
                              double mass_kg) {
    if (mass_kg <= 0.0) return 0.0;
    const double safe = std::max(0.0, delta_avail_rad);
    return (q_pa * S_ref_m2 * CN_delta_per_rad * safe) / (mass_kg * G0);
}

double n_max_structural_limited(double lateral_g_limit,
                                double structural_safety_factor) {
    if (lateral_g_limit <= 0.0) return 0.0;
    const double sf = (structural_safety_factor > 0.0)
                        ? structural_safety_factor
                        : DEFAULT_STRUCTURAL_SAFETY_FACTOR;
    return lateral_g_limit / sf;
}

// ─── Top-level entry point ──────────────────────────────────────────────────

ControlAuthorityResult compute_control_authority(
    const DesignSpec& spec,
    const ControlAuthorityOptions& opts) {

    ControlAuthorityResult r{};

    // Resolve options vs defaults.
    const double q_pa          = opts.q_max_pa;
    const double alpha_trim    = (opts.alpha_trim_rad   > 0.0) ? opts.alpha_trim_rad   : DEFAULT_ALPHA_TRIM_RAD;
    const double delta_max     = (opts.delta_max_rad    > 0.0) ? opts.delta_max_rad    : DEFAULT_DELTA_MAX_RAD;
    const double CL_max        = (opts.CL_max           > 0.0) ? opts.CL_max           : DEFAULT_CL_MAX;
    const double Ch_delta      = (opts.Ch_delta_per_rad > 0.0) ? opts.Ch_delta_per_rad : DEFAULT_CH_DELTA_PER_RAD;

    r.delta_max_rad = delta_max;

    // Pick the active control fin set. Canard takes pitch authority when
    // present (matches Python 6DoF `fin_location='canard'` semantics + the
    // wizard's `RocketSpec.canardFins ?? tailFins` selection).
    const FinSetGeom& fins = spec.has_canard ? spec.fins_canard : spec.fins_tail;
    const double S_fin_one  = fin_planform_area(fins);
    const double c_mac      = fin_mean_aerodynamic_chord(fins);
    const double S_fin_tot  = static_cast<double>(fins.count) * S_fin_one;

    // Reference area + diameter from the body geometry.
    const double d_ref = spec.body.diameter_m;
    const double S_ref = 3.14159265358979323846 * d_ref * d_ref / 4.0;

    // Mass: full-tank is the worst case (max α + max-Q + maximum inertia).
    // J-R7.10.6 — include payload (warhead/cargo) in the worst-case
    // liftoff mass via total_mass_kg, so the control-authority margin
    // bounds the real vehicle the operator is composing, not just the
    // bare stack. Pre-J-R7.10.6 specs (payload=0) are bit-exact.
    const double mass = (opts.mass_kg_override > 0.0)
                          ? opts.mass_kg_override
                          : total_mass_kg(spec, 1.0);

    // Degenerate spec → return zeros (UI shows "Awaiting full geometry").
    if (q_pa <= 0.0 || mass <= 0.0 || S_fin_one <= 0.0 || c_mac <= 0.0
        || d_ref <= 0.0) {
        return r;
    }

    // Static margin at full-tank (worst case for trim demand) — re-uses the
    // canonical Barrowman engine, no duplication.
    const StaticMarginResult sm = compute_static_margin(spec, 1.0);
    const double SM_cal         = sm.static_margin_calibers;
    const double CN_alpha       = sm.CN_alpha_total_per_rad;

    // CN_δ via the 0.25·CN_α·(S_fin_total/S_ref) approximation.
    r.CN_delta_per_rad = cn_delta_approx(CN_alpha, S_fin_tot, S_ref);

    // Trim deflection (sign carried so callers can plot signed bars).
    r.trim_deflection_rad = trim_deflection(CN_alpha, r.CN_delta_per_rad,
                                            alpha_trim, SM_cal);
    r.trim_deflection_deg = r.trim_deflection_rad * 180.0 / 3.14159265358979323846;

    // Maneuvering margin + saturation flag.
    r.maneuvering_margin = maneuvering_margin(r.trim_deflection_rad, delta_max);
    r.authority_saturated = std::abs(r.trim_deflection_rad)
                            > AUTHORITY_SATURATION_THRESHOLD * delta_max;

    // Hinge moment + control moment at trim.
    r.hinge_moment_Nm   = hinge_moment_per_fin(q_pa, S_fin_one, c_mac,
                                                r.trim_deflection_rad,
                                                Ch_delta);
    r.control_moment_Nm = control_moment(q_pa, S_ref, d_ref,
                                          r.trim_deflection_rad,
                                          r.CN_delta_per_rad);

    // n_max (aero) + n_max (actuator) + n_max (structural).
    r.n_max_aero_g = n_max_aero_limited(q_pa, S_ref, CL_max, mass);
    const double delta_avail = delta_max - std::abs(r.trim_deflection_rad);
    r.n_max_actuator_g = n_max_actuator_limited(q_pa, S_ref,
                                                 r.CN_delta_per_rad,
                                                 delta_avail, mass);

    // Sprint 3 §6.3 — structural lateral g-limit / safety factor.
    const double lat_g_limit = (opts.lateral_g_limit > 0.0)
                                  ? opts.lateral_g_limit
                                  : DEFAULT_STRUCTURAL_LATERAL_G_LIMIT;
    const double struct_sf   = (opts.structural_safety_factor > 0.0)
                                  ? opts.structural_safety_factor
                                  : DEFAULT_STRUCTURAL_SAFETY_FACTOR;
    r.n_max_structural_g = n_max_structural_limited(lat_g_limit, struct_sf);

    // 3-way clamp: vehicle delivers min(aero, actuator, structural) g.
    r.n_max_achievable_g = std::min({r.n_max_aero_g,
                                     r.n_max_actuator_g,
                                     r.n_max_structural_g});
    r.structural_limited = (r.n_max_structural_g > 0.0)
                            && (r.n_max_structural_g
                                <= std::min(r.n_max_aero_g, r.n_max_actuator_g));

    return r;
}

}  // namespace jihad::design
