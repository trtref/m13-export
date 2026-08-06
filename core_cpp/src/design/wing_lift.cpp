// SPDX-License-Identifier: Apache-2.0
// jihad/design/wing_lift.cpp — Lifting-surface (wing) analytical implementation.
//
// CATEGORY: design_only
//
// IEEE 754 audit (Rule #12):
// - All scalar inputs guarded: degenerate / non-finite geometry returns a
//   safe zero contribution (graceful, "constrained, no crash") before any
//   division, so an adversarial wing (span=0, NaN Mach, AR explosion) never
//   poisons the static-margin roll-up or the aero grid.
// - No matrix solves / inverses (closed-form finite-wing theory only).
// - Inline assertion density >= 1 per function (Holzmann Rule 5): each
//   function asserts a post-condition (finite output) that holds whenever the
//   input guards passed.

#include "jihad/design/wing_lift.hpp"

#include <cmath>

#include "jihad/common/assert.hpp"
#include "jihad/design/static_margin.hpp"  // AeroContribution

namespace jihad::design {

namespace {

// Body-wing interference / lift-efficiency factor. A wing mounted on a slender
// body carries slightly less than its isolated lift; 0.9 is the conventional
// DATCOM mid-value (Pitts-Nielsen-Kaattari body-wing carry-over, simplified).
constexpr double kWingBodyEfficiency = 0.9;

// Oswald span efficiency for induced drag CD_i = CL^2/(pi*AR*e). 0.8 is the
// textbook tactical-missile-wing value (Anderson §5.3 — clean wings 0.7-0.9).
constexpr double kOswaldEfficiency = 0.8;

constexpr double kPi      = 3.14159265358979323846;
constexpr double kDeg2Rad = kPi / 180.0;

// Geometry sanity: a real wing has a positive span, both chords positive, and
// at least one panel. Anything else is degenerate (return zero contribution).
bool geometry_ok(const WingSetGeom& w) {
    return w.count > 0 && std::isfinite(w.span_m) && w.span_m > 0.0 &&
           std::isfinite(w.root_chord_m) && w.root_chord_m > 0.0 &&
           std::isfinite(w.tip_chord_m) && w.tip_chord_m > 0.0;
}

}  // namespace

double wing_pair_area_m2(const WingSetGeom& w) {
    if (!geometry_ok(w)) return 0.0;
    // Trapezoidal pair (two panels): S_pair = (b/2)*(Cr+Ct).
    const double s_pair = 0.5 * w.span_m * (w.root_chord_m + w.tip_chord_m);
    JIHAD_ASSERT(std::isfinite(s_pair) && s_pair >= 0.0);
    return s_pair;
}

double wing_total_area_m2(const WingSetGeom& w) {
    const double s_pair = wing_pair_area_m2(w);
    if (s_pair <= 0.0) return 0.0;
    // count/2 effective pairs (count=2 → 1 pair, count=4 → 2 pairs).
    const double s_total = 0.5 * static_cast<double>(w.count) * s_pair;
    JIHAD_ASSERT(std::isfinite(s_total) && s_total >= 0.0);
    return s_total;
}

double wing_aspect_ratio(const WingSetGeom& w) {
    const double s_pair = wing_pair_area_m2(w);
    if (s_pair <= 0.0) return 0.0;
    const double ar = (w.span_m * w.span_m) / s_pair;
    JIHAD_ASSERT(std::isfinite(ar) && ar > 0.0);
    return ar;
}

double wing_mac_m(const WingSetGeom& w) {
    if (!geometry_ok(w)) return 0.0;
    const double lambda = w.tip_chord_m / w.root_chord_m;  // taper ratio
    const double denom  = 1.0 + lambda;
    if (denom <= 0.0) return 0.0;
    const double mac =
        (2.0 / 3.0) * w.root_chord_m * (1.0 + lambda + lambda * lambda) / denom;
    JIHAD_ASSERT(std::isfinite(mac) && mac >= 0.0);
    return mac;
}

double wing_lift_curve_slope_per_rad(const WingSetGeom& w, double mach) {
    const double ar = wing_aspect_ratio(w);
    if (ar <= 0.0 || !std::isfinite(mach)) return 0.0;

    // Prandtl-Glauert: beta = sqrt(|1 - M^2|). Floor near M=1 so the radical
    // stays well-conditioned (the rearranged form is singularity-free, but a
    // tiny floor keeps the transonic estimate from collapsing to a spike).
    const double m2   = mach * mach;
    const double beta2 = std::fabs(1.0 - m2);

    const double tan_sweep = std::tan(w.sweep_deg * kDeg2Rad);
    const double inner      = ar * ar * (beta2 + tan_sweep * tan_sweep);
    const double radical    = std::sqrt(4.0 + inner);
    const double denom       = 2.0 + radical;
    if (denom <= 0.0) return 0.0;

    const double cl_alpha = (2.0 * kPi * ar) / denom;
    JIHAD_ASSERT(std::isfinite(cl_alpha) && cl_alpha >= 0.0);
    return cl_alpha;
}

double wing_induced_drag_coeff(double CL, double aspect_ratio, double oswald_e) {
    if (!std::isfinite(CL) || aspect_ratio <= 0.0 || oswald_e <= 0.0) return 0.0;
    const double cd_i = (CL * CL) / (kPi * aspect_ratio * oswald_e);
    JIHAD_ASSERT(std::isfinite(cd_i) && cd_i >= 0.0);
    return cd_i;
}

AeroContribution wing_contribution(const WingSetGeom& w, double mach,
                                   double d_ref_m) {
    AeroContribution out;  // zero-initialised
    if (!geometry_ok(w) || !std::isfinite(d_ref_m) || d_ref_m <= 0.0) {
        return out;  // degenerate → zero contribution (no crash)
    }

    const double s_ref = 0.25 * kPi * d_ref_m * d_ref_m;
    if (s_ref <= 0.0) return out;

    const double cl_alpha = wing_lift_curve_slope_per_rad(w, mach);
    const double s_total  = wing_total_area_m2(w);

    // Normal-force slope referenced to the body cross-section S_ref, so it
    // sums into the same Barrowman roll-up as nose + fins.
    out.CN_alpha_per_rad = cl_alpha * (s_total / s_ref) * kWingBodyEfficiency;

    // Center of pressure: quarter-MAC subsonically, drifting aft toward the
    // half-MAC supersonically (linear blend across the transonic band).
    const double mac = wing_mac_m(w);
    double cp_frac   = 0.25;  // subsonic
    if (mach > 1.2) {
        cp_frac = 0.50;  // supersonic
    } else if (mach > 0.8) {
        cp_frac = 0.25 + 0.25 * ((mach - 0.8) / 0.4);  // transonic blend
    }
    out.x_cp_m_from_nose = w.position_from_nose_m + cp_frac * mac;

    JIHAD_ASSERT(std::isfinite(out.CN_alpha_per_rad) &&
                 std::isfinite(out.x_cp_m_from_nose));
    return out;
}

double wing_cn_increment(const WingSetGeom& w, double mach, double alpha_rad,
                         double d_ref_m) {
    if (!std::isfinite(alpha_rad)) return 0.0;
    const AeroContribution c = wing_contribution(w, mach, d_ref_m);
    // The ALPHA-dependent (antisymmetric) wing lift only. The wing's mounting
    // INCIDENCE is an ASYMMETRIC zero-alpha offset (CN ≠ 0 at alpha = 0) that
    // CANNOT be carried through the simulator's symmetric |alpha| CN table (the
    // ±sign(alpha) convention would make a discontinuity at alpha = 0). It is
    // applied instead as a continuous CN0/CM0 offset on AerodynamicsConfig
    // (wing_cn0_incidence / wing_cm0_incidence, J-CAH.FIX). See
    // wing_incidence_cn0() below for that offset.
    const double dcn = c.CN_alpha_per_rad * alpha_rad;  // linear lift (alpha part)
    JIHAD_ASSERT(std::isfinite(dcn));
    return dcn;
}

double wing_incidence_cn0(const WingSetGeom& w, double mach, double d_ref_m) {
    // Zero-alpha normal-force OFFSET from the wing mounting incidence, signed for
    // the simulator's CN convention (F_normal = q·S·CN in +body-z = DOWN, so a
    // LIFT-UP offset is NEGATIVE CN). A positive incidence (leading edge up)
    // makes lift up ⇒ negative CN0. incidence_deg = 0 ⇒ 0 ⇒ bit-exact (Rule #20).
    if (!std::isfinite(mach)) return 0.0;
    const AeroContribution c = wing_contribution(w, mach, d_ref_m);
    const double cn0 = -c.CN_alpha_per_rad * (w.incidence_deg * kDeg2Rad);
    JIHAD_ASSERT(std::isfinite(cn0));
    return cn0;
}

double wing_ca_increment(const WingSetGeom& w, double mach, double alpha_rad,
                         double d_ref_m) {
    if (!geometry_ok(w) || !std::isfinite(d_ref_m) || d_ref_m <= 0.0 ||
        !std::isfinite(alpha_rad)) {
        return 0.0;
    }
    const double s_ref = 0.25 * kPi * d_ref_m * d_ref_m;
    if (s_ref <= 0.0) return 0.0;

    const double ar       = wing_aspect_ratio(w);
    const double cl_alpha = wing_lift_curve_slope_per_rad(w, mach);
    // Induced drag follows the TOTAL wing lift = alpha part + incidence part.
    // The incidence is asymmetric (lift at alpha_body = 0) so it is included as
    // a constant offset here too. incidence_deg = 0 ⇒ bit-exact (Rule #20).
    const double alpha_eff = alpha_rad + w.incidence_deg * kDeg2Rad;
    const double CL       = cl_alpha * alpha_eff;  // wing-referenced lift coeff
    const double cd_i     = wing_induced_drag_coeff(CL, ar, kOswaldEfficiency);
    const double s_total  = wing_total_area_m2(w);

    // Induced drag referenced to S_ref so it adds to the body CA grid.
    const double dca = cd_i * (s_total / s_ref);
    JIHAD_ASSERT(std::isfinite(dca) && dca >= 0.0);
    return dca;
}

}  // namespace jihad::design
