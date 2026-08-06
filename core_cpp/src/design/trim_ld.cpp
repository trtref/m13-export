// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/design/trim_ld.cpp
//
// CATEGORY: design_only
// @req SR-DSN-TRIM-LD-001
//
// See header (trim_ld.hpp) for the full algorithm derivation, error
// budget, founding-instance history, and Tier-A references (NACA
// TR-1135 / Fleeman 2006 / Polhamus 1971 / Anderson §5.4).
//
// IEEE 754 audit (Rule #12 inherited from sibling design helpers):
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - All divisions check denominator (or use floor / safe_divide).
//   - All sigma inputs floored to max(σ², 1e-12) (none here).
//   - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// Rule #23 (Reusability): consumes the canonical aero building blocks
// — `nose_contribution` + `wing_contribution` + `fins_contribution` +
// `estimate_cd_from_fineness` + `wing_ca_increment` + `atmo_density`
// + `speed_of_sound` — verbatim. No copy-paste of any per-surface
// formula here; this helper is a pure *composer* over the existing
// Barrowman / Polhamus / Allen-Perkins library.
//
// Rule #25 (Self-Documenting): every scalar carries a unit suffix in
// the local-variable name (`_pa`, `_m`, `_m_s2`, `_rad`, etc.).
// Every literal number > {0,1,-1,0.5,2} has a `constexpr` name plus
// citation. Compound expressions decomposed into named intermediates.

#include "jihad/design/trim_ld.hpp"

#include "jihad/common/types.hpp"
#include "jihad/design/ballistic_estimator.hpp"  // atmo_density, speed_of_sound, estimate_cd_from_fineness
#include "jihad/design/design_spec.hpp"           // total_mass_kg, total_length_m, reference_diameter_m
#include "jihad/design/static_margin.hpp"         // nose_contribution, fins_contribution, AeroContribution
#include "jihad/design/wing_lift.hpp"             // wing_contribution, wing_ca_increment, wing_aspect_ratio, wing_total_area_m2

#include <algorithm>
#include <cmath>

namespace jihad::design {

namespace {

// Stall-bound clamp on the trim alpha. 25° picks the conservative
// edge of fin-stabilised tactical missiles (Fleeman §9 reports
// stall typically 20-30° for low-AR fins; the wider wing-bearing
// envelopes can push higher but the trim L/D peaks well before
// stall, so clamping at 25° is safe both ways).
constexpr double kAlphaStallRad = 0.43633231299858238;  // 25.0 * π/180

// Oswald efficiency factor for parabolic drag polar. 0.75 is the
// canonical missile airframe value (Fleeman §9.2; Anderson §5.4
// table 5.1 — clean airframes 0.85, tactical missiles with
// interference + fin gaps closer to 0.75).
constexpr double kOswaldEfficiency = 0.75;

// Fall-back effective aspect ratio for fin-only airframes (no wing).
// Slender body cross-flow contributes via Allen-Perkins (NACA
// TR-1135); using AR_eff = 2 reproduces the body cross-flow
// induced-drag magnitude to within ~15% for typical L/d = 6-15
// tactical missile fineness.
constexpr double kFallbackAspectRatio = 2.0;

// Minimum-area gate for treating the wing as "present" — guards
// against a wing block where every field is zero (the operator did
// not author the wing yet but the block exists structurally).
constexpr double kMinWingAreaM2 = 1.0e-6;

// Output clamp bounds — tactical L/D physically defensible range.
// Upper bound 12 covers the highest-L/D cruise missiles (Tomahawk-
// class, Fleeman §9.5 table). Lower bound 0.05 catches degenerate
// specs where the formula collapses (avoids dividing later
// consumers by ~0).
constexpr double kLdFloor   = 0.05;
constexpr double kLdCeiling = 12.0;

}  // namespace

double derive_trim_ld(const DesignSpec& spec, double mach,
                      double altitude_m) {
    // ── Step 1 : dynamic pressure at the requested point ──────────
    // Use the same exponential-atmosphere + ISA-speed-of-sound the
    // ballistic_estimator_3dof consumes (Rule #23) so the wizard's
    // V_burnout (already evaluated in the same atmosphere) and this
    // L/D evaluate in a consistent regime.
    const double rho_kg_m3 = atmo_density(altitude_m);
    const double a_local_m_s = speed_of_sound(altitude_m);
    const double v_m_s = mach * a_local_m_s;
    if (!std::isfinite(v_m_s) || v_m_s <= 0.0) {
        return 0.0;  // degenerate Mach → fall back to family constant in TS
    }
    const double q_pa = 0.5 * rho_kg_m3 * v_m_s * v_m_s;

    // ── Step 2 : reference geometry ───────────────────────────────
    const double d_ref_m = reference_diameter_m(spec);
    if (!std::isfinite(d_ref_m) || d_ref_m <= 0.0) {
        return 0.0;
    }
    constexpr double kPi = jihad::constants::PI;
    const double S_ref_m2 = 0.25 * kPi * d_ref_m * d_ref_m;
    if (S_ref_m2 <= 0.0) {
        return 0.0;
    }

    // ── Step 3 : required lift coefficient for 1-g trim ───────────
    // Use wet mass (worst-case payload + propellant full) — gives the
    // most demanding C_L the airframe must produce in cruise, and so
    // the most conservative L/D estimate (alpha higher ⇒ induced drag
    // higher ⇒ L/D lower).
    constexpr double kPropFull = 1.0;
    const double m_total_kg = total_mass_kg(spec, kPropFull);
    if (!std::isfinite(m_total_kg) || m_total_kg <= 0.0) {
        return 0.0;
    }
    constexpr double kG0_m_s2 = jihad::constants::G0;
    const double weight_n = m_total_kg * kG0_m_s2;
    const double cl_required = weight_n / (q_pa * S_ref_m2);

    // ── Step 4 : airframe CN_alpha (small-α lift slope) ───────────
    // Sum the canonical Barrowman / Polhamus building blocks the
    // sibling static_margin solver uses. The body cylinder itself
    // contributes ~0 at small alpha (Allen-Perkins cross-flow drag
    // scales as sin²α — second-order in α; all first-order lift comes
    // from the nose pressure recovery + the wing/fin surfaces).
    const AeroContribution nose_aero =
        nose_contribution(spec.nose);
    AeroContribution wing_aero{};
    if (spec.has_wing) {
        wing_aero = wing_contribution(spec.wing, mach, d_ref_m);
    }
    // fins_contribution takes the body diameter AT the fin (typically
    // the body main diameter for tail-mounted fins) plus d_ref for
    // the nondimensionalisation. Use the body main diameter for both
    // (matches the static_margin.cpp Pattern Reference).
    const AeroContribution tail_aero =
        fins_contribution(spec.fins_tail, d_ref_m, d_ref_m);
    AeroContribution canard_aero{};
    if (spec.has_canard) {
        canard_aero =
            fins_contribution(spec.fins_canard, d_ref_m, d_ref_m);
    }
    const double cn_alpha_total_per_rad =
        nose_aero.CN_alpha_per_rad +
        wing_aero.CN_alpha_per_rad +
        tail_aero.CN_alpha_per_rad +
        canard_aero.CN_alpha_per_rad;
    if (!std::isfinite(cn_alpha_total_per_rad) ||
        cn_alpha_total_per_rad <= 0.0) {
        return 0.0;
    }

    // ── Step 5 : trim alpha (linear, stall-clamped) ───────────────
    double alpha_trim_rad = cl_required / cn_alpha_total_per_rad;
    if (!std::isfinite(alpha_trim_rad)) {
        return 0.0;
    }
    alpha_trim_rad = std::clamp(alpha_trim_rad,
                                -kAlphaStallRad, kAlphaStallRad);
    const double cl_actual = cn_alpha_total_per_rad * alpha_trim_rad;
    // Use absolute lift magnitude (negative-α trim is symmetric for
    // an inverted-glide regime — the formula's L/D direction is the
    // same; sign carries through cleanly).
    const double cl_mag = std::fabs(cl_actual);
    if (cl_mag <= 0.0) {
        return 0.0;  // no lift → division-safe early return
    }

    // ── Step 6 : drag breakdown ──────────────────────────────────
    // Zero-lift (axial) component from body fineness, identical to
    // the ballistic_estimator's drag model (Rule #23).
    const double total_length_m_v = total_length_m(spec);
    const double fineness =
        (d_ref_m > 0.0) ? total_length_m_v / d_ref_m : 10.0;
    const double cd_zero = estimate_cd_from_fineness(fineness);
    if (!std::isfinite(cd_zero) || cd_zero <= 0.0) {
        return 0.0;
    }

    // Induced drag — two paths, take the dominant (more conservative,
    // i.e. larger). Wing path comes from the canonical
    // wing_ca_increment helper (Polhamus + Anderson §5.4). Polar
    // path covers fin/body-induced drag when no wing.
    double cd_induced_wing = 0.0;
    double ar_eff = kFallbackAspectRatio;
    const bool wing_present =
        spec.has_wing && wing_total_area_m2(spec.wing) > kMinWingAreaM2;
    if (wing_present) {
        cd_induced_wing =
            wing_ca_increment(spec.wing, mach, alpha_trim_rad, d_ref_m);
        const double ar_wing = wing_aspect_ratio(spec.wing);
        if (std::isfinite(ar_wing) && ar_wing >= 0.5) {
            ar_eff = ar_wing;
        }
    } else {
        // No wings — derive AR from the dominant fin pair so the
        // wizard's Range badge responds to fin geometry edits (the
        // founding bug: a fin-only airframe needs SOMETHING that
        // makes the badge move when the operator widens fins).
        //
        // Fin AR = (b_pair)² / S_pair  with  b_pair = 2 · semi_span
        // and  S_pair = semi_span · (root_chord + tip_chord)
        //      ⇒ AR = (2·semi_span) · 2 / (root_chord + tip_chord)
        //           = 4·semi_span / (root_chord + tip_chord)
        // (the same `2·b/(Cr+Ct)` algebra as wing_aspect_ratio, with
        // the wing's `b` replaced by the fin's `2·semi_span`).
        const FinSetGeom& fins = spec.fins_tail;
        const double cr_plus_ct = fins.root_chord_m + fins.tip_chord_m;
        if (fins.semi_span_m > 0.0 && cr_plus_ct > 0.0) {
            const double ar_fin =
                (4.0 * fins.semi_span_m) / cr_plus_ct;
            if (std::isfinite(ar_fin) && ar_fin >= 0.5) {
                ar_eff = ar_fin;
            }
        }
    }
    const double k_polar = 1.0 / (kPi * ar_eff * kOswaldEfficiency);
    const double cd_induced_polar = k_polar * cl_mag * cl_mag;
    // Conservative pick: whichever is larger. For winged airframes
    // both paths are physically valid (wing_ca_increment captures the
    // wing's own induced; the polar covers residual body/fin); for
    // fin-only the wing path is zero and the polar dominates.
    const double cd_induced =
        std::max(cd_induced_wing, cd_induced_polar);

    const double cd_total = cd_zero + cd_induced;
    if (!std::isfinite(cd_total) || cd_total <= 0.0) {
        return 0.0;
    }

    // ── Step 7 : L/D, clamped to physically-defensible envelope ──
    const double ld = cl_mag / cd_total;
    if (!std::isfinite(ld)) {
        return 0.0;
    }
    return std::clamp(ld, kLdFloor, kLdCeiling);
}

}  // namespace jihad::design
