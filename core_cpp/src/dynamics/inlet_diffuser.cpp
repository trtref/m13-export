// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/inlet_diffuser.cpp — implementation of the supersonic
// inlet pressure-recovery primitive (J-R10.0.1).
//
// @req SR-DSN-INLET-001 SR-DSN-INLET-002 SR-DSN-INLET-003
//
// CATEGORY: design_only
//
// Algorithm reference map (cited inline at each step):
//   * Isentropic stagnation ratios       Anderson MCF Ch. 3, Eqs. 3.30/3.31
//   * Normal-shock total-pressure ratio  Anderson Eq. 3.114 = NACA 1135 Eq. 100
//                                        (a.k.a. "Rayleigh-Pitot formula")
//   * M after normal shock               Anderson Eq. 3.51
//   * Oblique θ-β-M relation             Anderson Eq. 4.17  = NACA 1135 Eq. 138
//   * Oblique total-pressure ratio       Anderson Eq. 4.13  (Rayleigh-Pitot in Mn1)
//
// The conical-shock model uses the planar β-θ-M relation as engineering
// approximation; full Taylor-Maccoll is deferred to a later R10.x session.

#include "jihad/dynamics/inlet_diffuser.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

namespace {

// ---------------------------------------------------------------------------
// Helper: isentropic stagnation-pressure ratio  P_t / P  =  (1 + ½(γ−1)M²)^{γ/(γ−1)}
// Reference: Anderson MCF Ch. 3, Eq. 3.30.  Returns 1 at M = 0.
// ---------------------------------------------------------------------------
Scalar stagnation_pressure_ratio_isentropic(Scalar mach, Scalar gamma) {
    const Scalar factor = 1.0 + (gamma - 1.0) * 0.5 * mach * mach;
    return std::pow(factor, gamma / (gamma - 1.0));
}

// ---------------------------------------------------------------------------
// Helper: stagnation-pressure ratio P_t2 / P_t1 across a normal shock at
// upstream Mach `mach`.  This is the Rayleigh-Pitot formula:
//
//     P_t2 / P_t1 = [ (γ+1) M² / ((γ−1) M² + 2) ]^{γ/(γ−1)}
//                 · [ (γ+1)     / (2γ M² − (γ−1)) ]^{1/(γ−1)}
//
// Reference: Anderson Eq. 3.114; NACA Report 1135, Eq. 100.
// Strictly < 1 for M > 1 (entropy increases); equals 1 at M = 1.
// For M < 1 the formula is unphysical — caller must short-circuit.
// ---------------------------------------------------------------------------
Scalar rayleigh_pitot_ratio(Scalar mach, Scalar gamma) {
    const Scalar M2 = mach * mach;
    const Scalar gm1 = gamma - 1.0;
    const Scalar gp1 = gamma + 1.0;
    const Scalar first_base = (gp1 * M2) / (gm1 * M2 + 2.0);
    const Scalar second_base = gp1 / (2.0 * gamma * M2 - gm1);
    return std::pow(first_base, gamma / gm1) *
           std::pow(second_base, 1.0 / gm1);
}

// ---------------------------------------------------------------------------
// Helper: β-θ-M residual.  Returns (θ_target − θ_predicted(β, M, γ)) with
// θ_predicted given by Anderson Eq. 4.17:
//
//     tan(θ) = 2 cot(β) · (M² sin²β − 1) / (M² (γ + cos 2β) + 2)
//
// A root of this residual is a valid shock-angle β for the prescribed
// turn θ at freestream Mach M.  Two roots exist when |θ| < θ_max(M):
// the smaller (weak) root and the larger (strong) root.
// ---------------------------------------------------------------------------
Scalar beta_theta_M_residual(Scalar beta, Scalar theta,
                             Scalar mach, Scalar gamma) {
    const Scalar M2 = mach * mach;
    const Scalar sb = std::sin(beta);
    const Scalar sb2 = sb * sb;
    const Scalar cot_beta = std::cos(beta) / sb;
    const Scalar numerator = 2.0 * cot_beta * (M2 * sb2 - 1.0);
    const Scalar denominator = M2 * (gamma + std::cos(2.0 * beta)) + 2.0;
    const Scalar theta_predicted = std::atan(numerator / denominator);
    return theta - theta_predicted;
}

// ---------------------------------------------------------------------------
// Helper: solve θ-β-M for the WEAK shock branch by coarse scan + bisection.
//
// Strategy: scan β ∈ (μ, π/2 − ε) where μ = arcsin(1/M) is the Mach-wave
// angle (lower bound of any oblique shock).  Find the first sign change
// of the residual — this brackets the weak-shock root.  Bisect for ~40
// iterations to converge to < 1e-10 in β.  If no sign change is found,
// the cone/ramp angle exceeds the maximum deflection for the given Mach
// number (detached bow shock) — throw `InletDiffuserError`.
// ---------------------------------------------------------------------------
Scalar solve_oblique_shock_beta(Scalar theta, Scalar mach, Scalar gamma) {
    if (!(mach > 1.0)) {
        throw InletDiffuserError(
            "solve_oblique_shock_beta: requires supersonic mach (M > 1)");
    }
    const Scalar mu = std::asin(1.0 / mach);
    constexpr Scalar eps = 1e-4;
    const Scalar lower = mu + eps;
    const Scalar upper = ::jihad::constants::PI * 0.5 - eps;
    if (!(upper > lower)) {
        throw InletDiffuserError(
            "solve_oblique_shock_beta: degenerate β-range (Mach too low)");
    }

    constexpr int n_scan = 200;
    Scalar prev_beta = lower;
    Scalar prev_res = beta_theta_M_residual(prev_beta, theta, mach, gamma);
    Scalar a = lower;
    Scalar b = lower;
    bool bracketed = false;
    for (int i = 1; i <= n_scan; ++i) {
        const Scalar t = static_cast<Scalar>(i) / static_cast<Scalar>(n_scan);
        const Scalar curr_beta = lower + (upper - lower) * t;
        const Scalar curr_res =
            beta_theta_M_residual(curr_beta, theta, mach, gamma);
        if (prev_res * curr_res < 0.0) {
            a = prev_beta;
            b = curr_beta;
            bracketed = true;
            break;
        }
        prev_beta = curr_beta;
        prev_res = curr_res;
    }

    if (!bracketed) {
        std::ostringstream oss;
        oss << "solve_oblique_shock_beta: no attached oblique shock for "
            << "θ=" << theta << " rad, M=" << mach
            << " (cone/ramp angle exceeds maximum deflection — detached "
               "bow shock; select InletKind::Pitot instead)";
        throw InletDiffuserError(oss.str());
    }

    // Bisection: 40 halvings → bracket width shrinks by 2^40 ≈ 1e12.
    // Starting from ~π/200 ≈ 0.016 rad, this gives final precision
    // ≈ 1e-14 rad, well below the 1e-10 spec target.
    for (int it = 0; it < 40; ++it) {
        const Scalar mid = 0.5 * (a + b);
        const Scalar res_a = beta_theta_M_residual(a, theta, mach, gamma);
        const Scalar res_mid = beta_theta_M_residual(mid, theta, mach, gamma);
        if (res_a * res_mid <= 0.0) {
            b = mid;
        } else {
            a = mid;
        }
    }
    return 0.5 * (a + b);
}

// ---------------------------------------------------------------------------
// Helper: total-pressure ratio across an oblique shock at angle β.
// Anderson Eq. 4.13 — identical algebra to the normal-shock Rayleigh-
// Pitot formula but evaluated in the normal-component Mach Mn1 = M·sin(β).
// ---------------------------------------------------------------------------
Scalar oblique_stagnation_ratio(Scalar mach, Scalar beta, Scalar gamma) {
    const Scalar Mn1 = mach * std::sin(beta);
    return rayleigh_pitot_ratio(Mn1, gamma);
}

// ---------------------------------------------------------------------------
// Helper: subsonic Mach immediately downstream of a normal shock at M1.
// Reference: Anderson Eq. 3.51 —
//
//     M_2²  =  (1 + ½(γ−1) M_1²) / (γ M_1² − ½(γ−1))
//
// In an oblique-shock context, called with Mn1 = M·sin(β) to return Mn2;
// the full downstream Mach is then  M_2 = Mn2 / sin(β − θ).
// ---------------------------------------------------------------------------
Scalar mach_after_normal_shock(Scalar mach_before, Scalar gamma) {
    const Scalar M2 = mach_before * mach_before;
    const Scalar num = 1.0 + (gamma - 1.0) * 0.5 * M2;
    const Scalar den = gamma * M2 - (gamma - 1.0) * 0.5;
    return std::sqrt(num / den);
}

// ---------------------------------------------------------------------------
// Helper: clamp an angle field to [0, π/3]; throw with a clear message
// when out of range.  Used by the input validator below.
// ---------------------------------------------------------------------------
void check_angle_field(Scalar angle, const char* name) {
    constexpr Scalar max_angle = ::jihad::constants::PI / 3.0;
    if (!std::isfinite(angle) || angle < 0.0 || angle > max_angle) {
        std::ostringstream oss;
        oss << "compute_inlet_diffuser: " << name
            << " must be finite and in [0, π/3] rad (got " << angle << ")";
        throw InletDiffuserError(oss.str());
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// compute_inlet_diffuser — top-level entry point.
// ---------------------------------------------------------------------------
InletDiffuserResult compute_inlet_diffuser(
    const InletGeometry& geom,
    const InletFreestream& fs,
    Scalar gamma) {
    // ---------- STEP 1 — Input validation. -------------------------------
    constexpr Scalar gamma_max = 5.0 / 3.0;  // monatomic-gas upper bound
    if (!std::isfinite(gamma) || !(gamma > 1.0) || !(gamma <= gamma_max)) {
        std::ostringstream oss;
        oss << "compute_inlet_diffuser: gamma must lie in (1.0, 5/3] "
               "(got " << gamma << ")";
        throw InletDiffuserError(oss.str());
    }
    if (!std::isfinite(fs.mach) || fs.mach < 0.0) {
        std::ostringstream oss;
        oss << "compute_inlet_diffuser: freestream Mach must be finite and "
               "≥ 0 (got " << fs.mach << ")";
        throw InletDiffuserError(oss.str());
    }
    if (!std::isfinite(fs.static_pressure_Pa) || fs.static_pressure_Pa <= 0.0) {
        std::ostringstream oss;
        oss << "compute_inlet_diffuser: freestream static pressure must be "
               "finite and > 0 Pa (got " << fs.static_pressure_Pa << ")";
        throw InletDiffuserError(oss.str());
    }
    if (!std::isfinite(fs.static_temperature_K)
            || fs.static_temperature_K <= 0.0) {
        std::ostringstream oss;
        oss << "compute_inlet_diffuser: freestream static temperature must "
               "be finite and > 0 K (got " << fs.static_temperature_K << ")";
        throw InletDiffuserError(oss.str());
    }
    if (!std::isfinite(geom.capture_area_m2) || geom.capture_area_m2 <= 0.0) {
        std::ostringstream oss;
        oss << "compute_inlet_diffuser: capture_area_m2 must be finite "
               "and > 0 (got " << geom.capture_area_m2 << ")";
        throw InletDiffuserError(oss.str());
    }
    check_angle_field(geom.cone_half_angle_rad, "cone_half_angle_rad");
    check_angle_field(geom.second_cone_half_angle_rad,
                      "second_cone_half_angle_rad");
    check_angle_field(geom.ramp_angle_rad, "ramp_angle_rad");

    // ---------- STEP 2 — Freestream stagnation properties. ---------------
    // P_t∞ = P_∞ · (1 + ½(γ−1)M²)^{γ/(γ−1)}              [Anderson Eq. 3.30]
    // T_t  = T_∞ · (1 + ½(γ−1)M²)                         [Anderson Eq. 3.31]
    const Scalar M = fs.mach;
    const Scalar temp_factor = 1.0 + (gamma - 1.0) * 0.5 * M * M;
    InletDiffuserResult r;
    r.total_pressure_in_Pa = fs.static_pressure_Pa *
                              stagnation_pressure_ratio_isentropic(M, gamma);
    r.total_temperature_K = fs.static_temperature_K * temp_factor;

    // ---------- STEP 3 — Subsonic case (M < 1): isentropic capture. ------
    if (M < 1.0) {
        r.pressure_recovery = 1.0;
        r.total_pressure_out_Pa = r.total_pressure_in_Pa;
        r.mach_at_throat = M;
        r.verdict = InletDiffuserVerdict::Subsonic;
        return r;
    }

    // ---------- STEP 4 — Supersonic case: branch on inlet kind. ----------
    Scalar eta_d = 0.0;
    Scalar mach_into_terminal_shock = M;  // Mach immediately before the
                                          // final normal shock (or the
                                          // throat in degenerate cases).

    switch (geom.kind) {
        case InletKind::Pitot: {
            // Pure normal shock at freestream Mach.
            // η_d = P_t2/P_t1 from Rayleigh-Pitot (Anderson Eq. 3.114).
            eta_d = rayleigh_pitot_ratio(M, gamma);
            mach_into_terminal_shock = M;
            break;
        }

        case InletKind::OneShockCone: {
            // Single oblique shock at cone half-angle θ_c, then a
            // terminal normal shock to subsonic.
            const Scalar theta = geom.cone_half_angle_rad;
            const Scalar beta = solve_oblique_shock_beta(theta, M, gamma);
            const Scalar eta_obl = oblique_stagnation_ratio(M, beta, gamma);
            // Post-oblique full Mach: M2 = Mn2 / sin(β − θ).
            const Scalar Mn1 = M * std::sin(beta);
            const Scalar Mn2 = mach_after_normal_shock(Mn1, gamma);
            const Scalar M2 = Mn2 / std::sin(beta - theta);
            // Terminal normal shock — only if still supersonic.
            Scalar eta_norm = 1.0;
            if (M2 > 1.0) {
                eta_norm = rayleigh_pitot_ratio(M2, gamma);
            }
            eta_d = eta_obl * eta_norm;
            mach_into_terminal_shock = M2;
            break;
        }

        case InletKind::TwoShockCone: {
            // Two cones in series: first cone deflects flow by θ₁, second
            // by an additional (θ₂ − θ₁).  Each oblique is treated with
            // the planar β-θ-M relation (engineering approximation —
            // ignores wave-on-wave interactions and the curved post-shock
            // streamline).  Then a terminal normal shock to subsonic.
            const Scalar theta1 = geom.cone_half_angle_rad;
            const Scalar theta2 = geom.second_cone_half_angle_rad;
            const Scalar dtheta = theta2 - theta1;

            // First oblique shock at θ₁ from freestream M.
            const Scalar beta1 = solve_oblique_shock_beta(theta1, M, gamma);
            const Scalar eta1 = oblique_stagnation_ratio(M, beta1, gamma);
            const Scalar Mn1 = M * std::sin(beta1);
            const Scalar Mn1_post = mach_after_normal_shock(Mn1, gamma);
            const Scalar M2 = Mn1_post / std::sin(beta1 - theta1);

            // Second oblique shock at (θ₂ − θ₁) from M2 — skip if no
            // additional turn requested or if the flow has already
            // dropped subsonic.
            Scalar eta2 = 1.0;
            Scalar M3 = M2;
            if (dtheta > 0.0 && M2 > 1.0) {
                const Scalar beta2 =
                    solve_oblique_shock_beta(dtheta, M2, gamma);
                eta2 = oblique_stagnation_ratio(M2, beta2, gamma);
                const Scalar Mn2 = M2 * std::sin(beta2);
                const Scalar Mn2_post = mach_after_normal_shock(Mn2, gamma);
                M3 = Mn2_post / std::sin(beta2 - dtheta);
            }

            // Terminal normal shock — only if still supersonic.
            Scalar eta_norm = 1.0;
            if (M3 > 1.0) {
                eta_norm = rayleigh_pitot_ratio(M3, gamma);
            }
            eta_d = eta1 * eta2 * eta_norm;
            mach_into_terminal_shock = M3;
            break;
        }

        case InletKind::TwoDimensionalRamp: {
            // Planar wedge oblique shock + terminal normal shock.
            // The β-θ-M relation for a planar wedge is identical to the
            // cone approximation used above (the conical vs. wedge
            // distinction lives in the post-shock 2-D/conical flow
            // pattern, not in the shock-angle algebra used here).
            const Scalar theta = geom.ramp_angle_rad;
            const Scalar beta = solve_oblique_shock_beta(theta, M, gamma);
            const Scalar eta_obl = oblique_stagnation_ratio(M, beta, gamma);
            const Scalar Mn1 = M * std::sin(beta);
            const Scalar Mn2 = mach_after_normal_shock(Mn1, gamma);
            const Scalar M2 = Mn2 / std::sin(beta - theta);
            Scalar eta_norm = 1.0;
            if (M2 > 1.0) {
                eta_norm = rayleigh_pitot_ratio(M2, gamma);
            }
            eta_d = eta_obl * eta_norm;
            mach_into_terminal_shock = M2;
            break;
        }
    }

    // ---------- STEP 5 — Mach at the throat (post terminal normal). ------
    // Anderson Eq. 3.51 applied to the Mach entering the terminal normal
    // shock.  If that Mach is already ≤ 1 (rare, only when the upstream
    // obliques already drove flow subsonic), there is no terminal shock
    // and the throat Mach equals the pre-throat Mach.
    if (mach_into_terminal_shock > 1.0) {
        r.mach_at_throat =
            mach_after_normal_shock(mach_into_terminal_shock, gamma);
    } else {
        r.mach_at_throat = mach_into_terminal_shock;
    }

    // ---------- STEP 6 — Verdict + sanity check on η_d. ------------------
    // Sanity: η_d must not physically exceed 1.0 (entropy must increase
    // across each shock).  A computed value above 1 indicates a bug.
    if (eta_d > 1.0 + 1e-9) {
        std::ostringstream oss;
        oss << "compute_inlet_diffuser: numerical bug — η_d=" << eta_d
            << " > 1.0; physically impossible (entropy decrease)";
        throw InletDiffuserError(oss.str());
    }

    if (eta_d < 0.30) {
        // Unstart dominates regardless of design-Mach setting.
        r.verdict = InletDiffuserVerdict::Unstart;
    } else if (geom.design_mach > 0.0) {
        const Scalar dM = M - geom.design_mach;
        if (std::abs(dM) < 0.05) {
            r.verdict = InletDiffuserVerdict::Critical;
        } else if (dM < 0.0) {
            r.verdict = InletDiffuserVerdict::Subcritical;
        } else {
            r.verdict = InletDiffuserVerdict::Supercritical;
        }
    } else {
        // No design Mach declared — default to Critical when η_d ≥ 0.30.
        r.verdict = InletDiffuserVerdict::Critical;
    }

    // ---------- STEP 7 — Clamp η_d ∈ [0, 1] for numerical sanity. --------
    eta_d = std::clamp(eta_d, Scalar(0.0), Scalar(1.0));
    r.pressure_recovery = eta_d;
    r.total_pressure_out_Pa = r.total_pressure_in_Pa * eta_d;

    return r;
}

}  // namespace jihad::dynamics
