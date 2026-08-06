// SPDX-License-Identifier: Apache-2.0
// jihad/design/static_margin.cpp — Barrowman analytical implementation.
//
// CATEGORY: design_only

#include "jihad/design/static_margin.hpp"

#include <cmath>

#include "jihad/design/wing_lift.hpp"  // wing_contribution (Rule #18 CP coupling)

namespace jihad::design {

// ---------------------------------------------------------------------------
// Nose cone — shape-dependent x_cp; (CN_α) is universally 2.0 per rad for
// any pointed body of revolution under attached subsonic flow (slender-body
// theory, Barrowman 1967 §3.1).
// ---------------------------------------------------------------------------
AeroContribution nose_contribution(const NoseConeGeom& nose) {
    AeroContribution out;
    out.CN_alpha_per_rad = 2.0;

    // x_cp from NOSE TIP. Per Barrowman §3.1 Table 1.
    double k = 0.5;  // default for parabolic / Von Karman
    switch (nose.shape) {
        case NoseShape::Conical:    k = 2.0 / 3.0;   break;  // 0.6666...
        case NoseShape::Ogive:      k = 0.466;       break;  // tangent ogive
        case NoseShape::Parabolic:  k = 0.500;       break;
        case NoseShape::VonKarman:  k = 0.500;       break;  // approx for k=0
    }
    out.x_cp_m_from_nose = k * nose.length_m;
    return out;
}

// ---------------------------------------------------------------------------
// Trapezoidal fin set with body-fin interference factor.
//
// Barrowman §3.3 (fins) and §3.4 (interference):
//
//   ML  = sqrt(s² + (m + (Ct - Cr)/2)²)            mid-chord-line length
//   CNα_f0 = 4·N·(s/d_ref)² / (1 + sqrt(1 + (2·ML/(Cr+Ct))²))
//   Kfb = 1 + R/(s + R)                            R = body radius at fins
//   CNα_fins = Kfb · CNα_f0
//
//   x_f = XB + m·(Cr + 2·Ct) / (3·(Cr + Ct))
//             + (1/6) · ((Cr + Ct) − (Cr·Ct)/(Cr + Ct))
//
// where XB = position of root LE from nose tip.
// ---------------------------------------------------------------------------
AeroContribution fins_contribution(const FinSetGeom&  f,
                                   double             body_diameter_at_fins_m,
                                   double             d_ref_m) {
    AeroContribution out;
    if (f.count <= 0 || d_ref_m <= 0.0 || body_diameter_at_fins_m <= 0.0) {
        return out;  // degenerate input → zero contribution
    }

    const double Cr = f.root_chord_m;
    const double Ct = f.tip_chord_m;
    const double s  = f.semi_span_m;
    const double m  = f.sweep_length_m;
    const double XB = f.position_from_nose_m;
    const double R  = 0.5 * body_diameter_at_fins_m;

    // Mid-chord-line length (m).
    const double sweep_mid = m + 0.5 * (Ct - Cr);
    const double ML = std::sqrt(s * s + sweep_mid * sweep_mid);

    // Aspect-related denominator.
    const double denom_inner = (Cr + Ct) > 0.0
        ? 1.0 + std::sqrt(1.0 + (2.0 * ML / (Cr + Ct)) * (2.0 * ML / (Cr + Ct)))
        : 0.0;

    if (denom_inner <= 0.0) {
        return out;  // pathological geometry → zero contribution
    }

    // Per-fin-set normal-force slope (no interference yet).
    const double s_over_d = s / d_ref_m;
    const double CNα_f0 = (4.0 * static_cast<double>(f.count) * s_over_d * s_over_d) / denom_inner;

    // Body-fin interference (Pitts-Nielsen-Kaattari 1957, simplified).
    const double Kfb = 1.0 + R / (s + R);

    out.CN_alpha_per_rad = Kfb * CNα_f0;

    // Center of pressure of fin set, axial position from nose tip.
    const double sum_chord = Cr + Ct;
    if (sum_chord <= 0.0) {
        out.x_cp_m_from_nose = XB;
        return out;
    }
    const double term1 = m * (Cr + 2.0 * Ct) / (3.0 * sum_chord);
    const double term2 = (1.0 / 6.0) * (sum_chord - (Cr * Ct) / sum_chord);

    out.x_cp_m_from_nose = XB + term1 + term2;
    return out;
}

// ---------------------------------------------------------------------------
// Aggregate static margin.
//
// Rule #72 (Approximation Regime Coverage Discipline) — SG-8 closure
// (J-R7.RULE72.1). The `mach` parameter selects the Mach the wing branch
// is evaluated at; defaults to `kDefaultDesignTimeMach` (= 0.3) for
// bit-exact backward compat with every pre-fix caller. The wing's
// CN_alpha varies with Mach via Polhamus + Prandtl-Glauert + sweep
// (see wing_lift_curve_slope_per_rad), so off-baseline vehicles (LRASM
// cruise @ Mach 0.7, ATGM @ Mach 2, transonic CP migration @ 0.85-1.15)
// previously got a misleading "stable @ Mach=0.3" badge that didn't
// reflect their operational envelope. The fin + nose branches are
// Mach-independent in Barrowman slender-body theory, so wingless
// airframes are bit-exact identical regardless of the Mach passed
// (no aliasing — verified by tests).
// ---------------------------------------------------------------------------
StaticMarginResult compute_static_margin(const DesignSpec& spec,
                                         double propellant_fraction_remaining,
                                         double mach) {
    StaticMarginResult R;
    R.d_ref_m = reference_diameter_m(spec);
    R.mach    = mach;  // Rule #36 output provenance — what was the input?

    // Sum contributions: nose + tail fins (+ canard fins if present).
    const auto c_nose = nose_contribution(spec.nose);
    const auto c_tail = fins_contribution(spec.fins_tail,
                                          /* body_diameter_at_fins= */ spec.body.diameter_m,
                                          /* d_ref=                */ R.d_ref_m);

    AeroContribution c_canard{};
    if (spec.has_canard) {
        c_canard = fins_contribution(spec.fins_canard,
                                     spec.body.diameter_m,
                                     R.d_ref_m);
    }

    // Wing (fixed lifting surface) — Rule #18 CP coupling + Rule #72 Mach
    // regime coverage. The wing's CN_alpha is referenced to S_ref (same as
    // the fins) so it sums directly. Evaluated at the caller-provided Mach
    // (was hardcoded 0.3 pre-J-R7.RULE72.1 — see header). has_wing=false ⇒
    // zero (bit-exact for every wingless airframe regardless of Mach).
    AeroContribution c_wing{};
    if (spec.has_wing) {
        c_wing = wing_contribution(spec.wing, mach, R.d_ref_m);
    }

    R.CN_alpha_total_per_rad =
        c_nose.CN_alpha_per_rad + c_tail.CN_alpha_per_rad +
        c_canard.CN_alpha_per_rad + c_wing.CN_alpha_per_rad;

    if (R.CN_alpha_total_per_rad <= 0.0) {
        // Pathological: no surfaces → return zero margin (caller should flag)
        R.x_cp_m_from_nose       = 0.0;
        R.x_cg_m_from_nose       = interp_cg_m(spec, propellant_fraction_remaining);
        R.static_margin_calibers = 0.0;
        return R;
    }

    // CN_α-weighted axial CP location.
    R.x_cp_m_from_nose =
        (c_nose.CN_alpha_per_rad   * c_nose.x_cp_m_from_nose
       + c_tail.CN_alpha_per_rad   * c_tail.x_cp_m_from_nose
       + c_canard.CN_alpha_per_rad * c_canard.x_cp_m_from_nose
       + c_wing.CN_alpha_per_rad   * c_wing.x_cp_m_from_nose)
      / R.CN_alpha_total_per_rad;

    R.x_cg_m_from_nose       = interp_cg_m(spec, propellant_fraction_remaining);
    R.static_margin_calibers = (R.x_cp_m_from_nose - R.x_cg_m_from_nose) / R.d_ref_m;
    return R;
}

// ---------------------------------------------------------------------------
// Rule #72 envelope variant — SG-8 closure (J-R7.RULE72.1).
//
// Samples `compute_static_margin` uniformly across [mach_min, mach_max] in
// n_samples points and returns the WORST sample (smallest static margin).
// Designed for the Page 1.9 traffic-light + Rule #18 classification: if the
// vehicle's operational envelope spans Mach 0.3-1.5, the badge MUST reflect
// the least-stable point in that range, not a cherry-picked Mach=0.3.
//
// Determinism: the sweep is uniform + the comparator is `<`, so for any
// fixed (spec, frac, range, N) the result is bit-identical (Rule #20).
// Wingless airframes get a constant function; the loop still runs (caller-
// side determinism) but returns the first sample (Mach==mach_min) as the
// "worst" since all samples are equal — no aliasing, no NaN.
// ---------------------------------------------------------------------------
StaticMarginEnvelopeResult compute_static_margin_envelope(
    const DesignSpec& spec,
    double propellant_fraction_remaining,
    double mach_min,
    double mach_max,
    int    n_samples) {
    StaticMarginEnvelopeResult env;
    env.mach_min = mach_min;
    env.mach_max = mach_max;

    // Defensive: callers may pass garbage (e.g. mach_max < mach_min, or
    // n_samples ≤ 1). Fall back to a single-point evaluation at mach_min so
    // the result is still well-defined + the caller can detect the
    // degeneracy via `env.samples == 1` if they care.
    if (n_samples < 2 || !(mach_max > mach_min)) {
        env.worst_case = compute_static_margin(spec, propellant_fraction_remaining,
                                               mach_min);
        env.samples    = 1;
        return env;
    }

    env.samples = n_samples;
    const double dM = (mach_max - mach_min) / static_cast<double>(n_samples - 1);

    // Initialise with the first sample so we always have a defined worst-case
    // before the comparator runs (no NaN sentinel, no infinity initial value).
    env.worst_case = compute_static_margin(spec, propellant_fraction_remaining,
                                           mach_min);

    for (int i = 1; i < n_samples; ++i) {
        const double M = mach_min + static_cast<double>(i) * dM;
        const auto   s = compute_static_margin(spec, propellant_fraction_remaining, M);
        if (s.static_margin_calibers < env.worst_case.static_margin_calibers) {
            env.worst_case = s;
        }
    }
    return env;
}

// ---------------------------------------------------------------------------
// Convenience wrappers — backward-compat path (bit-exact) + Mach-aware path.
// ---------------------------------------------------------------------------
double compute_static_margin_calibers_full_tank(const DesignSpec& spec) {
    return compute_static_margin(spec, 1.0, kDefaultDesignTimeMach).static_margin_calibers;
}

double compute_static_margin_calibers_dry(const DesignSpec& spec) {
    return compute_static_margin(spec, 0.0, kDefaultDesignTimeMach).static_margin_calibers;
}

double compute_static_margin_calibers_full_tank_at_mach(const DesignSpec& spec,
                                                        double mach) {
    return compute_static_margin(spec, 1.0, mach).static_margin_calibers;
}

double compute_static_margin_calibers_dry_at_mach(const DesignSpec& spec,
                                                  double mach) {
    return compute_static_margin(spec, 0.0, mach).static_margin_calibers;
}

}  // namespace jihad::design
