// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/variable_nozzle.cpp — implementation of the CD-nozzle
// thrust-and-Isp primitive (J-R10.0.3).
//
// @req SR-DSN-NOZZLE-001 SR-DSN-NOZZLE-002 SR-DSN-NOZZLE-003
//
// CATEGORY: design_only
//
// Algorithm reference map (cited inline at each step):
//   * Isentropic T_t / T                   Anderson MCF Ch. 3, Eq. 3.31
//   * Isentropic P_t / P                   Anderson MCF Ch. 3, Eq. 3.30
//   * Critical pressure ratio (choke)      Anderson Eq. 5.18
//   * Area-Mach relation A / A*            Anderson Eq. 5.20
//   * Gross-thrust formula                 Sutton & Biblarz Eq. 3-29
//   * Variable-throat ramjet rationale     Heiser & Pratt Ch. 5
//
// All bisection solvers run with 40 iterations — bracket width shrinks
// by 2^40 ≈ 1e12, giving final Mach precision below 1e-9 from the
// starting widths of 30 (supersonic) and 1 (subsonic).

#include "jihad/dynamics/variable_nozzle.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

namespace {

// Standard gravity used to convert thrust to specific impulse [m/s²].
// Hardcoded here per task spec — independent of `jihad::constants::G0`
// to make the formula self-contained for review.
constexpr Scalar G0 = 9.80665;

// ---------------------------------------------------------------------------
// Helper: isentropic static-to-total temperature ratio
//
//     T / T_t  =  1 / (1 + ½ (γ − 1) M²)                  (Anderson Eq. 3.31)
//
// Returns 1 at M = 0; monotonically decreasing as M grows.
// ---------------------------------------------------------------------------
Scalar isentropic_T_over_T_t(Scalar mach, Scalar gamma) {
    return Scalar(1) / (Scalar(1) + Scalar(0.5) * (gamma - Scalar(1))
                                       * mach * mach);
}

// ---------------------------------------------------------------------------
// Helper: isentropic static-to-total pressure ratio
//
//     P / P_t  =  (1 + ½ (γ − 1) M²)^{−γ / (γ − 1)}        (Anderson Eq. 3.30)
//
// Returns 1 at M = 0; equals (2 / (γ + 1))^{γ / (γ − 1)} at M = 1.
// ---------------------------------------------------------------------------
Scalar isentropic_P_over_P_t(Scalar mach, Scalar gamma) {
    const Scalar factor = Scalar(1) + Scalar(0.5) * (gamma - Scalar(1))
                                          * mach * mach;
    return std::pow(factor, -gamma / (gamma - Scalar(1)));
}

// ---------------------------------------------------------------------------
// Helper: area-Mach relation A / A*
//
//     A / A*  =  (1/M) · [ (2 / (γ + 1)) · (1 + ½(γ − 1) M²) ]^{(γ+1)/(2(γ−1))}
//
// Anderson Eq. 5.20.  A* is the hypothetical sonic-throat area.  The
// function is U-shaped with minimum A/A* = 1 at M = 1 and tends to
// infinity at both M → 0 and M → ∞.  Two roots exist for any A/A* > 1.
// ---------------------------------------------------------------------------
Scalar area_ratio_from_mach(Scalar mach, Scalar gamma) {
    const Scalar gp1 = gamma + Scalar(1);
    const Scalar gm1 = gamma - Scalar(1);
    const Scalar inner = (Scalar(2) / gp1)
                         * (Scalar(1) + Scalar(0.5) * gm1 * mach * mach);
    const Scalar exponent = gp1 / (Scalar(2) * gm1);
    return (Scalar(1) / mach) * std::pow(inner, exponent);
}

// ---------------------------------------------------------------------------
// Helper: supersonic-root solver for the area-Mach relation.
//
// Given a target area ratio A/A* ≥ 1, returns the unique M > 1 such that
// `area_ratio_from_mach(M, γ) == target`.  Strategy: 40-iteration
// bisection on [1.0 + 1e-6, 30.0].  Throws if `target < 1` (no
// supersonic root) or if the bracket fails to contain the target
// (target > 30 → exit Mach in genuinely hypersonic territory, beyond
// the validity of any 1D ideal-gas model anyway).
// ---------------------------------------------------------------------------
Scalar solve_supersonic_M_from_area_ratio(Scalar A_ratio, Scalar gamma) {
    if (!(A_ratio >= Scalar(1))) {
        std::ostringstream oss;
        oss << "solve_supersonic_M_from_area_ratio: A/A* must be ≥ 1 "
               "(got " << A_ratio << ")";
        throw NozzleError(oss.str());
    }
    Scalar lo = Scalar(1) + Scalar(1e-6);
    Scalar hi = Scalar(30);
    const Scalar lo_ratio = area_ratio_from_mach(lo, gamma);
    const Scalar hi_ratio = area_ratio_from_mach(hi, gamma);
    if (!(A_ratio >= lo_ratio && A_ratio <= hi_ratio)) {
        std::ostringstream oss;
        oss << "solve_supersonic_M_from_area_ratio: target "
            << A_ratio << " outside bracket [" << lo_ratio
            << ", " << hi_ratio << "] for γ=" << gamma;
        throw NozzleError(oss.str());
    }
    // Area-Mach is monotonically increasing for M > 1, so a standard
    // sign-preserving bisection converges to the unique supersonic root.
    for (int it = 0; it < 40; ++it) {
        const Scalar mid = Scalar(0.5) * (lo + hi);
        const Scalar mid_ratio = area_ratio_from_mach(mid, gamma);
        if (mid_ratio < A_ratio) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return Scalar(0.5) * (lo + hi);
}

// ---------------------------------------------------------------------------
// Helper: subsonic-root solver for the isentropic pressure ratio
//
//     P / P_t  =  (1 + ½(γ − 1) M²)^{−γ / (γ − 1)}
//
// Given a target P / P_t, returns M ∈ (0, 1) satisfying the relation.
// P / P_t is monotonically decreasing from 1 (at M = 0) down to the
// critical value (2 / (γ + 1))^{γ / (γ − 1)} at M = 1.  Targets outside
// this band are clamped via the bisection bracket: target > 1 converges
// to M → 0; target below critical converges to M → 1.
// ---------------------------------------------------------------------------
Scalar solve_subsonic_M_from_pressure_ratio(Scalar P_over_P_t, Scalar gamma) {
    Scalar lo = Scalar(1e-6);
    Scalar hi = Scalar(1) - Scalar(1e-6);
    for (int it = 0; it < 40; ++it) {
        const Scalar mid = Scalar(0.5) * (lo + hi);
        const Scalar mid_ratio = isentropic_P_over_P_t(mid, gamma);
        if (mid_ratio > P_over_P_t) {
            // Mach is too small (ratio decreases with M) — raise lo.
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return Scalar(0.5) * (lo + hi);
}

// ---------------------------------------------------------------------------
// Helper: subsonic-root solver for the area-Mach relation.  Used to
// recover throat Mach in the unchoked branch from a known subsonic exit
// Mach via continuity (A_e / A_t = Φ(M_e) / Φ(M_t)).
//
// Φ(M) = A/A* is monotonically decreasing on (0, 1] from +∞ at M → 0
// down to 1 at M = 1.  Bisection on [1e-4, 1] converges to the unique
// subsonic root for any target ≥ 1.
// ---------------------------------------------------------------------------
Scalar solve_subsonic_M_from_area_function(Scalar phi_target, Scalar gamma) {
    Scalar lo = Scalar(1e-4);
    Scalar hi = Scalar(1);
    for (int it = 0; it < 40; ++it) {
        const Scalar mid = Scalar(0.5) * (lo + hi);
        const Scalar mid_phi = area_ratio_from_mach(mid, gamma);
        if (mid_phi > phi_target) {
            // Φ is large here (M too small) — increase M.
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return Scalar(0.5) * (lo + hi);
}

// ---------------------------------------------------------------------------
// Throw helper — consistent message format across all validators.
// ---------------------------------------------------------------------------
[[noreturn]] void throw_bad(const char* field, Scalar value,
                            const char* requirement) {
    std::ostringstream oss;
    oss << "VariableNozzle: " << field << " = "
        << static_cast<double>(value)
        << " violates requirement (" << requirement << ")";
    throw NozzleError(oss.str());
}

}  // namespace

// ---------------------------------------------------------------------------
// Geometry validation — throws `NozzleError` on any non-physical field.
// ---------------------------------------------------------------------------
void validate_nozzle_geometry(const NozzleGeometry& geom) {
    if (!(geom.exit_area_m2 > Scalar(0))) {
        throw_bad("exit_area_m2", geom.exit_area_m2, "> 0");
    }
    if (geom.kind == NozzleKind::VariableThroat) {
        if (!(geom.throat_area_min_m2 > Scalar(0))) {
            throw_bad("throat_area_min_m2", geom.throat_area_min_m2, "> 0");
        }
        if (!(geom.throat_area_max_m2 > Scalar(0))) {
            throw_bad("throat_area_max_m2", geom.throat_area_max_m2, "> 0");
        }
        if (!(geom.throat_area_min_m2 <= geom.throat_area_max_m2)) {
            throw_bad("throat_area_min_m2", geom.throat_area_min_m2,
                      "<= throat_area_max_m2");
        }
        // For VariableThroat the geometric throat_area_m2 is the default
        // fall-back when no command is supplied; require it positive too.
        if (!(geom.throat_area_m2 > Scalar(0))) {
            throw_bad("throat_area_m2", geom.throat_area_m2,
                      "> 0 (VariableThroat default)");
        }
        if (!(geom.exit_area_m2 >= geom.throat_area_min_m2)) {
            throw_bad("exit_area_m2", geom.exit_area_m2,
                      ">= throat_area_min_m2 (CD requires expansion)");
        }
    } else {
        if (!(geom.throat_area_m2 > Scalar(0))) {
            throw_bad("throat_area_m2", geom.throat_area_m2, "> 0");
        }
        if (!(geom.exit_area_m2 >= geom.throat_area_m2)) {
            throw_bad("exit_area_m2", geom.exit_area_m2,
                      ">= throat_area_m2 (CD requires expansion)");
        }
    }
    if (!(geom.expansion_efficiency > Scalar(0)
          && geom.expansion_efficiency <= Scalar(1))) {
        throw_bad("expansion_efficiency", geom.expansion_efficiency,
                  "in (0, 1]");
    }
    if (geom.kind == NozzleKind::PluggedConvDiv) {
        throw NozzleError(
            "VariableNozzle: NozzleKind::PluggedConvDiv is reserved but "
            "not yet implemented (see header doc)");
    }
}

// ---------------------------------------------------------------------------
// Main computation — see header docstring for the high-level algorithm.
// ---------------------------------------------------------------------------
NozzleResult compute_nozzle(const NozzleGeometry& geom,
                            const NozzleInputs& inputs) {
    // ---------- STEP 1 — Geometry invariants. ----------------------------
    validate_nozzle_geometry(geom);

    // ---------- STEP 2 — Per-call input validation. ----------------------
    constexpr Scalar gamma_max = Scalar(5) / Scalar(3);  // monatomic-gas cap
    if (!std::isfinite(inputs.gamma)
        || !(inputs.gamma > Scalar(1))
        || !(inputs.gamma <= gamma_max)) {
        throw_bad("inputs.gamma", inputs.gamma, "in (1.0, 5/3]");
    }
    if (!(inputs.gas_constant_J_kg_K > Scalar(0))) {
        throw_bad("inputs.gas_constant_J_kg_K",
                  inputs.gas_constant_J_kg_K, "> 0");
    }
    if (!(inputs.total_pressure_in_Pa > Scalar(0))) {
        throw_bad("inputs.total_pressure_in_Pa",
                  inputs.total_pressure_in_Pa, "> 0");
    }
    if (!(inputs.total_temperature_in_K > Scalar(0))) {
        throw_bad("inputs.total_temperature_in_K",
                  inputs.total_temperature_in_K, "> 0");
    }
    if (!(inputs.ambient_pressure_Pa >= Scalar(0))) {
        throw_bad("inputs.ambient_pressure_Pa",
                  inputs.ambient_pressure_Pa, ">= 0");
    }
    if (!(inputs.m_dot_total_kg_s >= Scalar(0))) {
        throw_bad("inputs.m_dot_total_kg_s",
                  inputs.m_dot_total_kg_s, ">= 0");
    }

    const Scalar gamma = inputs.gamma;
    const Scalar R = inputs.gas_constant_J_kg_K;
    const Scalar P_t = inputs.total_pressure_in_Pa;
    const Scalar T_t = inputs.total_temperature_in_K;
    const Scalar P_amb = inputs.ambient_pressure_Pa;
    const Scalar m_dot = inputs.m_dot_total_kg_s;

    // ---------- STEP 3 — Effective throat area resolution. ---------------
    // For VariableThroat with a non-zero command, the command takes
    // precedence and is clamped to the declared [min, max] envelope.
    Scalar A_t = geom.throat_area_m2;
    if (geom.kind == NozzleKind::VariableThroat
        && inputs.throat_area_command_m2 > Scalar(0)) {
        A_t = std::clamp(inputs.throat_area_command_m2,
                         geom.throat_area_min_m2,
                         geom.throat_area_max_m2);
    }
    const Scalar A_e = geom.exit_area_m2;
    const Scalar area_ratio = A_e / A_t;

    NozzleResult r;
    r.effective_throat_area_m2 = A_t;
    r.effective_area_ratio = area_ratio;

    // ---------- STEP 4 — Choking test (Anderson Eq. 5.18). ---------------
    //
    //     critical = ((γ + 1) / 2)^{γ / (γ − 1)}
    //     P_amb_threshold = P_t / critical
    //
    // The throat reaches M = 1 only when the back pressure falls below
    // this threshold.  Above it, the entire nozzle operates subsonically.
    const Scalar critical_Pt_over_P =
        std::pow((gamma + Scalar(1)) * Scalar(0.5), gamma / (gamma - Scalar(1)));
    const Scalar P_amb_threshold = P_t / critical_Pt_over_P;

    if (P_amb > P_amb_threshold) {
        // ------- STEP 5a — UNCHOKED BRANCH (subsonic everywhere). --------
        // Subsonic outflow matches the ambient back-pressure boundary
        // condition: P_e = P_amb.  Solve the isentropic pressure ratio
        // for the subsonic exit Mach.  When P_amb > P_t (backflow edge
        // case) the bisection collapses to M_e ≈ 0 — physically a
        // stagnant column with no jet, captured below with V_e ≈ 0.
        const Scalar target_Pe_over_Pt = P_amb / P_t;
        const Scalar M_e = solve_subsonic_M_from_pressure_ratio(
            target_Pe_over_Pt, gamma);

        const Scalar T_e = T_t * isentropic_T_over_T_t(M_e, gamma);
        const Scalar V_e = M_e * std::sqrt(gamma * R * T_e);

        // Recover throat Mach via continuity: Φ(M_e) and Φ(M_t) must
        // satisfy A_e / A_t = Φ(M_e) / Φ(M_t), hence Φ(M_t) =
        // (A_t / A_e) · Φ(M_e).  Subsonic root by construction since
        // the throat is the maximum-Mach station in a subsonic CD nozzle.
        Scalar throat_mach = Scalar(0);
        if (M_e > Scalar(1e-5)) {
            const Scalar phi_e = area_ratio_from_mach(M_e, gamma);
            const Scalar phi_t = (A_t / A_e) * phi_e;
            // phi_t is by construction ≤ phi_e (since A_t < A_e) but
            // still ≥ 1; the subsonic root is uniquely defined.
            throat_mach = solve_subsonic_M_from_area_function(phi_t, gamma);
        }
        // else: M_e ≈ 0 → M_t ≈ 0 (stagnant column).

        // Thrust: the pressure term (P_e − P_amb) · A_e vanishes by
        // construction because the subsonic exit matches ambient back
        // pressure (P_e = P_amb).  Gross thrust collapses to the
        // momentum contribution alone, and to zero when ṁ ≤ 0.
        Scalar thrust;
        Scalar Isp;
        if (m_dot > Scalar(0)) {
            thrust = m_dot * V_e;
            Isp = thrust / (m_dot * G0);
        } else {
            thrust = Scalar(0);
            Isp = Scalar(0);
        }

        r.throat_mach = throat_mach;
        r.exit_mach = M_e;
        r.exit_velocity_m_s = V_e;
        r.exit_pressure_Pa = P_amb;
        r.exit_temperature_K = T_e;
        r.thrust_N = thrust;
        r.specific_impulse_s = Isp;
        r.verdict = NozzleVerdict::Unchoked;
        return r;
    }

    // ---------- STEP 5b — CHOKED BRANCH (M_throat = 1). ------------------
    // Throat is sonic.  Exit Mach is set purely by the geometric area
    // ratio via the supersonic root of the area-Mach relation.
    const Scalar M_e = solve_supersonic_M_from_area_ratio(area_ratio, gamma);
    if (!std::isfinite(M_e)) {
        throw NozzleError(
            "compute_nozzle: failed to find a supersonic exit Mach");
    }

    const Scalar T_e = T_t * isentropic_T_over_T_t(M_e, gamma);
    const Scalar P_e_ideal = P_t * isentropic_P_over_P_t(M_e, gamma);
    const Scalar V_e_ideal = M_e * std::sqrt(gamma * R * T_e);
    // Lumped expansion-efficiency loss (boundary-layer thickening,
    // two-dimensional divergence, finite-rate chemistry).  Applied to
    // velocity per task spec — pressure is left at the ideal isentropic
    // value, since η_n on P_e would double-count the kinetic-energy
    // deficit already captured in V_e.
    const Scalar V_e = geom.expansion_efficiency * V_e_ideal;
    const Scalar P_e = P_e_ideal;

    // ---------- STEP 6 — Gross thrust (Sutton & Biblarz Eq. 3-29). -------
    //
    //     F  =  ṁ · V_e  +  (P_e − P_amb) · A_e
    //
    // The pressure term turns negative for overexpansion (P_e < P_amb)
    // and positive for underexpansion.  When ṁ ≤ 0 we treat the nozzle
    // as having no exit jet (no pressure boundary actually develops);
    // thrust collapses to zero rather than picking up a spurious
    // (P_e − P_amb) · A_e contribution from the isentropic calculation.
    Scalar thrust;
    Scalar Isp;
    if (m_dot > Scalar(0)) {
        thrust = m_dot * V_e + (P_e - P_amb) * A_e;
        Isp = thrust / (m_dot * G0);
    } else {
        thrust = Scalar(0);
        Isp = Scalar(0);
    }

    // ---------- STEP 7 — Expansion verdict (choked-only). ----------------
    // Use a small floor on P_amb to avoid divide-by-zero in the pure-
    // vacuum case (which is unambiguously Underexpanded since any
    // positive P_e exceeds 0).
    constexpr Scalar P_amb_floor = Scalar(1);   // 1 Pa
    const Scalar P_amb_safe = std::max(P_amb, P_amb_floor);
    const Scalar pressure_match_ratio = P_e / P_amb_safe;
    constexpr Scalar match_tol = Scalar(0.10);  // ±10 %

    NozzleVerdict verdict;
    if (std::abs(pressure_match_ratio - Scalar(1)) <= match_tol) {
        verdict = NozzleVerdict::NominalExpansion;
    } else if (P_e < P_amb) {
        verdict = NozzleVerdict::Overexpanded;
    } else {
        verdict = NozzleVerdict::Underexpanded;
    }

    // ---------- STEP 8 — Populate and return. ----------------------------
    r.throat_mach = Scalar(1);
    r.exit_mach = M_e;
    r.exit_velocity_m_s = V_e;
    r.exit_pressure_Pa = P_e;
    r.exit_temperature_K = T_e;
    r.thrust_N = thrust;
    r.specific_impulse_s = Isp;
    r.verdict = verdict;
    return r;
}

}  // namespace jihad::dynamics
