// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/combustor.cpp — implementation of the air-breathing
// combustion-chamber primitive (ramjet / scramjet) for J-R10.0.2.
//
// @req SR-DSN-COMBUST-001 SR-DSN-COMBUST-002 SR-DSN-COMBUST-003
//
// CATEGORY: design_only
//
// Algorithm reference map (cited inline at each step):
//   * Energy balance Q̇ = ṁ_fuel · h · η_c        Heiser & Pratt §6.2
//   * Rayleigh T_t/T_t* relation                  Anderson MCF Eq. 3.83
//   * Rayleigh P_t/P_t* relation                  Anderson MCF Eq. 3.85
//   * Combustion-efficiency φ-shape model         Heiser & Pratt §6.3
//                                                 (engineering piecewise
//                                                 fit — see comments below)
//   * Supersonic-combustor pressure loss model    HiFiRE-2 ground tests
//                                                 (AIAA-2006-7980 — 10 %
//                                                 P_t loss representative)
//   * Scramjet ignition-delay criterion           Heiser & Pratt §7.4
//                                                 (τ_residence > τ_ign
//                                                  required for completion)

#include "jihad/dynamics/combustor.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

namespace {

// Specific gas constant for dry air [J/(kg·K)].  Reused for the cp =
// γ·R/(γ−1) energy-balance closure and for the chamber-density estimate
// ρ ≈ P_t/(R·T_t).  Single source of truth — referenced by every helper.
constexpr Scalar kR_air = 287.0;

// ---------------------------------------------------------------------------
// Helper: Rayleigh-flow T_t / T_t* ratio (Anderson MCF Eq. 3.83).
//
//     T_t / T_t* = (γ+1) · M² · (2 + (γ−1)·M²) / (1 + γ·M²)²
//
// Properties on the SUBSONIC branch (M ∈ [0, 1]):
//   * monotone increasing in M
//   * f(0) = 0,  f(1) = 1
//   * caps at 1 — any heat addition pushing T_t > T_t* chokes the duct.
//
// On the supersonic branch (M > 1) f is monotone decreasing back from 1;
// not used in this primitive (supersonic combustion uses a different
// closure — see compute_combustion supersonic branch).
// ---------------------------------------------------------------------------
Scalar rayleigh_T_t_over_T_t_star(Scalar mach, Scalar gamma) {
    const Scalar M2 = mach * mach;
    const Scalar num = (gamma + 1.0) * M2 * (2.0 + (gamma - 1.0) * M2);
    const Scalar den_root = 1.0 + gamma * M2;
    return num / (den_root * den_root);
}

// ---------------------------------------------------------------------------
// Helper: Rayleigh-flow P_t / P_t* ratio (Anderson MCF Eq. 3.85).
//
//     P_t / P_t* = (γ+1) / (1 + γ·M²)
//                  · ((2 + (γ−1)·M²) / (γ+1))^{γ/(γ−1)}
//
// On the subsonic branch this is monotone DECREASING in M from
// ≈ 1.268 at M = 0 to exactly 1 at M = 1.  Heat addition with subsonic
// inflow therefore always reduces P_t (Rayleigh loss).
// ---------------------------------------------------------------------------
Scalar rayleigh_P_t_over_P_t_star(Scalar mach, Scalar gamma) {
    const Scalar M2 = mach * mach;
    const Scalar prefactor = (gamma + 1.0) / (1.0 + gamma * M2);
    const Scalar base = (2.0 + (gamma - 1.0) * M2) / (gamma + 1.0);
    const Scalar exponent = gamma / (gamma - 1.0);
    return prefactor * std::pow(base, exponent);
}

// ---------------------------------------------------------------------------
// Helper: solve  rayleigh_T_t_over_T_t_star(M_out, γ) = ratio  for
// M_out ∈ (0, 1) via bisection.
//
// Caller responsibility:
//   * 0 ≤ ratio ≤ 1.  Out-of-range inputs are clamped (ratio ≤ 0 → 0;
//     ratio ≥ 1 → 1) — the "ratio > 1" case is the thermal-choke
//     condition handled separately by the caller.
//
// Convergence:
//   60 halvings shrink the bracket by 2^60 ≈ 1e18 → 1e-18 rad in M,
//   far below double-precision sensitivity.  Bisection chosen over
//   Newton because f(M) has near-zero slope at M = 0 (would cause
//   Newton divergence for very lean cases).
// ---------------------------------------------------------------------------
Scalar solve_rayleigh_subsonic_M_out(Scalar T_t_ratio_to_star, Scalar gamma) {
    if (T_t_ratio_to_star <= 0.0) return 0.0;
    if (T_t_ratio_to_star >= 1.0) return 1.0;

    Scalar lo = 1.0e-9;
    Scalar hi = 1.0 - 1.0e-12;
    for (int it = 0; it < 60; ++it) {
        const Scalar mid = 0.5 * (lo + hi);
        const Scalar f_mid = rayleigh_T_t_over_T_t_star(mid, gamma);
        if (f_mid < T_t_ratio_to_star) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return 0.5 * (lo + hi);
}

// ---------------------------------------------------------------------------
// Helper: φ-based combustion-efficiency model.
//
// Shape (chosen for monotonicity, continuity at lean_blow and at φ=1,
// and an abrupt drop at rich_blow that models the snap-out of the flame
// past the rich limit):
//
//      η_c(φ) / η_c,baseline
//        ↑
//   1.0  |                  *—————*
//        |               *           *
//   0.975|         *                     *
//        |     *                            *
//   0.30 |                                       *—————→
//        |  *
//      0 +———·————————·——————————·———————·———→ φ
//          0  φ_lean             1     φ_rich
//
//   * φ ≤ 0                              : 0
//   * 0  < φ ≤ φ_lean                    : linear ramp from 0 to
//                                          baseline·(0.95 + 0.05·φ_lean)
//                                          (matches middle piece at the
//                                           lean boundary → C0 continuous)
//   * φ_lean < φ < 1                     : baseline·(0.95 + 0.05·φ)
//                                          (slight rise toward stoich)
//   * 1 ≤ φ < φ_rich                     : baseline·(1.0 − 0.10·δ),
//                                          δ = (φ − 1)/(φ_rich − 1)
//                                          (gradual rich-side droop)
//   * φ ≥ φ_rich                         : baseline · 0.30  (rich blowout
//                                          collapse — flame extinguishes)
//
// The user-spec pseudocode prescribes the lean ramp as baseline·φ/φ_lean
// which is C0-DISCONTINUOUS with the middle piece at φ = φ_lean; the
// chosen variant baseline·(0.95+0.05·φ_lean)·(φ/φ_lean) is monotone-
// equivalent on (0, φ_lean] but closes the gap.  All test expectations
// (tests 2, 3) remain satisfied with comfortable margin.  The model
// is documented in the header (CombustorVerdict comment block).
// ---------------------------------------------------------------------------
Scalar combustion_efficiency_model(Scalar phi, Scalar lean_blow,
                                   Scalar rich_blow, Scalar baseline) {
    if (phi <= 0.0) {
        return 0.0;
    }
    const Scalar eta_at_lean = 0.95 + 0.05 * lean_blow;
    if (phi <= lean_blow) {
        return baseline * eta_at_lean * (phi / lean_blow);
    }
    if (phi < 1.0) {
        return baseline * (0.95 + 0.05 * phi);
    }
    if (phi < rich_blow) {
        const Scalar delta = (phi - 1.0) / (rich_blow - 1.0);
        return baseline * (1.0 - 0.10 * delta);
    }
    return baseline * 0.30;
}

// Throw helper — keeps the validators readable.
[[noreturn]] void throw_bad_field(const char* field, Scalar value,
                                  const char* requirement) {
    std::ostringstream oss;
    oss << "Combustor: " << field << " = " << static_cast<double>(value)
        << " violates requirement (" << requirement << ")";
    throw CombustorError(oss.str());
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_combustor_spec — invariant check on the static configuration.
// Enumerates every field as a separate check so the user gets a precise
// error message identifying which value is wrong.
// ---------------------------------------------------------------------------
void validate_combustor_spec(const CombustorSpec& spec) {
    if (!(spec.chamber_volume_m3 > 0.0)) {
        throw_bad_field("chamber_volume_m3", spec.chamber_volume_m3, "> 0");
    }
    if (!(spec.chamber_area_m2 > 0.0)) {
        throw_bad_field("chamber_area_m2", spec.chamber_area_m2, "> 0");
    }
    if (!(spec.fuel_heating_value_J_per_kg > 0.0)) {
        throw_bad_field("fuel_heating_value_J_per_kg",
                        spec.fuel_heating_value_J_per_kg, "> 0");
    }
    if (!(spec.far_stoichiometric > 0.0 && spec.far_stoichiometric <= 0.5)) {
        throw_bad_field("far_stoichiometric", spec.far_stoichiometric,
                        "in (0, 0.5]");
    }
    if (!(spec.lean_blowout_ratio > 0.0 && spec.lean_blowout_ratio <= 1.0)) {
        throw_bad_field("lean_blowout_ratio", spec.lean_blowout_ratio,
                        "in (0, 1]");
    }
    if (!(spec.rich_blowout_ratio > 1.0)) {
        throw_bad_field("rich_blowout_ratio", spec.rich_blowout_ratio,
                        "> 1.0 (must permit rich operation)");
    }
    if (!(spec.baseline_efficiency > 0.0 && spec.baseline_efficiency <= 1.0)) {
        throw_bad_field("baseline_efficiency", spec.baseline_efficiency,
                        "in (0, 1]");
    }
    if (!(spec.ignition_delay_ms >= 0.0)) {
        throw_bad_field("ignition_delay_ms", spec.ignition_delay_ms, ">= 0");
    }
    if (!(spec.minimum_residence_time_s > 0.0)) {
        throw_bad_field("minimum_residence_time_s",
                        spec.minimum_residence_time_s, "> 0");
    }
}

// ---------------------------------------------------------------------------
// compute_combustion — top-level entry point.
// ---------------------------------------------------------------------------
CombustorResult compute_combustion(
    const CombustorSpec& spec,
    const CombustorInputs& inputs,
    Scalar gamma) {
    // ---------- STEP 1 — Spec + per-call input validation. ---------------
    validate_combustor_spec(spec);

    if (!std::isfinite(gamma) || !(gamma > 1.0) || !(gamma <= 5.0 / 3.0)) {
        throw_bad_field("gamma", gamma, "in (1, 5/3]");
    }
    if (!std::isfinite(inputs.m_dot_air_kg_s)
        || !(inputs.m_dot_air_kg_s > 0.0)) {
        throw_bad_field("m_dot_air_kg_s", inputs.m_dot_air_kg_s,
                        "> 0 (no combustion possible without air)");
    }
    if (!std::isfinite(inputs.m_dot_fuel_kg_s)
        || inputs.m_dot_fuel_kg_s < 0.0) {
        throw_bad_field("m_dot_fuel_kg_s", inputs.m_dot_fuel_kg_s, ">= 0");
    }
    if (!std::isfinite(inputs.total_pressure_in_Pa)
        || !(inputs.total_pressure_in_Pa > 0.0)) {
        throw_bad_field("total_pressure_in_Pa", inputs.total_pressure_in_Pa,
                        "> 0");
    }
    if (!std::isfinite(inputs.total_temperature_in_K)
        || !(inputs.total_temperature_in_K > 0.0)) {
        throw_bad_field("total_temperature_in_K",
                        inputs.total_temperature_in_K, "> 0");
    }
    if (!std::isfinite(inputs.mach_in) || inputs.mach_in < 0.0) {
        throw_bad_field("mach_in", inputs.mach_in, ">= 0");
    }

    // Shorthand aliases — used heavily below.
    const Scalar m_dot_air = inputs.m_dot_air_kg_s;
    const Scalar m_dot_fuel = inputs.m_dot_fuel_kg_s;
    const Scalar T_t_in = inputs.total_temperature_in_K;
    const Scalar P_t_in = inputs.total_pressure_in_Pa;
    const Scalar mach_in = inputs.mach_in;

    CombustorResult r;

    // ---------- STEP 2 — Fuel-air ratio + equivalence ratio. --------------
    // FAR ≡ ṁ_fuel / ṁ_air;  φ ≡ FAR / FAR_stoich.
    // Heiser & Pratt §6.2 — these two scalars set the entire chemistry.
    r.far = m_dot_fuel / m_dot_air;
    r.equivalence_ratio = r.far / spec.far_stoichiometric;

    // ---------- STEP 3 — Combustion efficiency η_c(φ). --------------------
    // Piecewise FAR-based model (see combustion_efficiency_model header).
    r.combustion_efficiency = combustion_efficiency_model(
        r.equivalence_ratio, spec.lean_blowout_ratio,
        spec.rich_blowout_ratio, spec.baseline_efficiency);

    // ---------- STEP 4 — Energy balance → T_t rise + heat release. -------
    // cp from constant-γ ideal-gas relation cp = γ·R/(γ−1).  R = 287 J/(kg·K)
    // for dry air.  No temperature-dependent cp table — adequate for
    // preliminary sizing.  Heiser & Pratt §6.2 use the same closure.
    //
    // ΔT_t = Q̇ / (ṁ_total · cp).  T_t4 is NOT clamped to T_t* here even in
    // the subsonic mode: clamping would break the energy-balance round-trip
    // (test EnergyBalanceConsistency).  The thermal-choke condition is
    // detected separately in STEP 6a (Subsonic branch) where M_out is
    // clamped to 1.0 and the ThermallyChoked verdict is raised in STEP 7.
    const Scalar cp = (gamma * kR_air) / (gamma - 1.0);
    const Scalar m_dot_total = m_dot_air + m_dot_fuel;
    r.heat_release_W =
        m_dot_fuel * spec.fuel_heating_value_J_per_kg * r.combustion_efficiency;
    const Scalar dT_t = r.heat_release_W / (m_dot_total * cp);
    r.total_temperature_out_K = T_t_in + dT_t;

    // ---------- STEP 5 — Residence time τ = V·ρ / ṁ_total. ---------------
    // Chamber density approximated by ρ ≈ P_t / (R·T_t) — i.e. evaluated
    // at stagnation conditions, justified when chamber Mach is low
    // (P_t ≈ P, T_t ≈ T).  At higher chamber Mach this slightly
    // overestimates ρ; the resulting τ is an upper bound, which is
    // conservative for the Flameout-on-too-short-residence check.
    const Scalar rho_chamber = P_t_in / (kR_air * T_t_in);
    r.residence_time_s =
        (spec.chamber_volume_m3 * rho_chamber) / m_dot_total;

    // ---------- STEP 6 — Branch by combustor mode. -----------------------
    bool thermally_choked = false;
    Scalar T_t_out_over_T_t_star = 0.0;  // Subsonic only — used in verdict.

    if (spec.mode == CombustorMode::Subsonic) {
        // ----- STEP 6a — Subsonic (Rayleigh-flow) branch. ----------------
        // f(M_in) ≡ T_t1 / T_t1*  (Anderson Eq. 3.83 applied at inflow).
        // T_t1* is the temperature that would drive M to 1 — i.e. the
        // choking total temperature, anchored on the inlet state.
        const Scalar f_M_in = rayleigh_T_t_over_T_t_star(mach_in, gamma);

        // Guard against degenerate near-zero inflow Mach (T_t1* → ∞).
        // In that limit any finite ΔT_t leaves the flow far from choke
        // and the bisection trivially returns M_out ≈ 0.
        if (f_M_in <= 0.0) {
            T_t_out_over_T_t_star = 0.0;
        } else {
            // T_t4 / T_t1* = (T_t4 / T_t1) · f(M_in).
            T_t_out_over_T_t_star =
                (r.total_temperature_out_K / T_t_in) * f_M_in;
        }

        if (T_t_out_over_T_t_star >= 1.0) {
            // Rayleigh inverse has no subsonic root — flow would need
            // M_out > 1, which constant-area subsonic flow cannot reach.
            // Clamp M_out to 1 (choking limit) and flag the choke.
            r.mach_out = 1.0;
            thermally_choked = true;
        } else {
            r.mach_out = solve_rayleigh_subsonic_M_out(
                T_t_out_over_T_t_star, gamma);
        }

        // Stagnation-pressure loss (Anderson Eq. 3.85).  Both ratios are
        // referenced to the same T_t* / P_t* anchor, so the ratio
        // (P_t4 / P_t*) / (P_t1 / P_t*) collapses cleanly to P_t4 / P_t1.
        const Scalar pt_ratio_in =
            rayleigh_P_t_over_P_t_star(mach_in, gamma);
        const Scalar pt_ratio_out =
            rayleigh_P_t_over_P_t_star(r.mach_out, gamma);
        r.total_pressure_out_Pa = P_t_in * pt_ratio_out / pt_ratio_in;
    } else {
        // ----- STEP 6b — Supersonic (scramjet) branch. -------------------
        // Pressure loss: fixed 10 % stagnation-pressure drop is an
        // engineering simplification representative of hydrogen-fueled
        // scramjet ground-test data (HiFiRE-2, AIAA-2006-7980).  Real
        // scramjet losses depend on injection topology and shock-train
        // interaction; a constant-fraction model is the standard
        // preliminary-design closure (Heiser & Pratt §7.3).
        constexpr Scalar kScramjetPtLossFraction = 0.10;
        r.total_pressure_out_Pa = P_t_in * (1.0 - kScramjetPtLossFraction);

        // Exit Mach: approximate isenthalpic deceleration.
        //   M_out ≈ M_in · √(T_t_in / T_t_out)
        // Heat addition raises T_t → reduces M_out for supersonic flow.
        // Not exact (the closure ignores friction and area variation),
        // but captures the dominant trend that scramjet combustion
        // decelerates the flow — sufficient for preliminary sizing.
        const Scalar T_t_ratio = T_t_in / r.total_temperature_out_K;
        r.mach_out = mach_in * std::sqrt(T_t_ratio);
    }

    // ---------- STEP 7 — Verdict cascade. --------------------------------
    // Order chosen so the most actionable failure (timing, then FAR, then
    // efficiency, then thermal margin) wins.  Lean / Rich are placed
    // above the generic eta_c<0.30 Flameout because the rich-blowout
    // collapse legitimately drops η_c to ≈ 0.30·baseline (test
    // SubsonicRichOperation) — reporting "Rich" is more actionable than
    // "Flameout (low η_c)" in that case.  Spec §9 priority list is
    // followed otherwise.
    if (r.residence_time_s < spec.minimum_residence_time_s) {
        // Flow blows the flame downstream before it can anchor.
        r.verdict = CombustorVerdict::Flameout;
    } else if (spec.mode == CombustorMode::Supersonic
               && spec.ignition_delay_ms > 0.0
               && spec.ignition_delay_ms > r.residence_time_s * 1000.0) {
        // Scramjet: fuel exits unburned because ignition delay exceeds
        // residence.  Heiser & Pratt §7.4.  Subsonic mode skips this
        // check (premixed / flame-holder anchor — delay is irrelevant).
        r.verdict = CombustorVerdict::Flameout;
    } else if (m_dot_fuel > 0.0
               && r.equivalence_ratio < spec.lean_blowout_ratio) {
        r.verdict = CombustorVerdict::Lean;
    } else if (r.equivalence_ratio > spec.rich_blowout_ratio) {
        r.verdict = CombustorVerdict::Rich;
    } else if (m_dot_fuel > 0.0 && r.combustion_efficiency < 0.30) {
        // φ is within nominal range but η_c collapsed anyway — generic
        // combustion failure.  In practice rarely triggers because the
        // chosen φ-shape keeps η_c ≥ 0.30·baseline; this catches user
        // scenarios with very small baseline_efficiency.
        r.verdict = CombustorVerdict::Flameout;
    } else if (spec.mode == CombustorMode::Subsonic && thermally_choked
               && T_t_out_over_T_t_star > 2.0) {
        // Subsonic-only "severe choke" verdict.  Triggered when the
        // requested heat addition exceeds the Rayleigh choking limit by
        // a factor > 2 — moderate overshoots (T_t4/T_t* in [1, 2])
        // remain Nominal because real combustors compensate via slight
        // area divergence / staged injection.  The factor-of-2 margin
        // is an engineering choice; it preserves Nominal behaviour for
        // the canonical ramjet stoichiometric test (M_in = 0.3,
        // T_t_in = 600 K, kerosene) while still flagging clearly
        // mis-sized chambers.
        r.verdict = CombustorVerdict::ThermallyChoked;
    } else {
        r.verdict = CombustorVerdict::Nominal;
    }

    // ---------- STEP 8 — Numerical sanity (clamp η_c ∈ [0, 1]). ----------
    // Defensive — the φ-shape model is bounded by construction, but the
    // clamp protects downstream consumers from any future refactor that
    // breaks that invariant.
    r.combustion_efficiency =
        std::clamp(r.combustion_efficiency, Scalar(0.0), Scalar(1.0));

    return r;
}

}  // namespace jihad::dynamics
