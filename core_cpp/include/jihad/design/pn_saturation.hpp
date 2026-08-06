/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/design/pn_saturation.hpp
//
// Zarchan Ch.2 PN acceleration-saturation pre-run preview — predicts whether
// the airframe's acceleration cap is big enough to satisfy the PN guidance
// law for the authored heading error and target maneuver before the operator
// burns a 6-DOF run.
//
// Reference: Zarchan, P. (2012). Tactical and Strategic Missile Guidance, 6th
//   ed. AIAA Progress in Astronautics and Aeronautics, Vol. 239. ISBN 978-1-
//   60086-894-8. Chapter 2:
//
//   * Eq. (heading error), page 30:
//       n_c(0) = V_M · HE · N' / t_F
//     — peak PN acceleration required to remove the initial heading error.
//   * Eq. (target maneuver), page 30 (with the page-23 + page-31 bound):
//       lim_{t→t_F} n_c = N' / (N' − 2) · n_T
//     — terminal peak acceleration required to chase a constant target
//       maneuver (the linearized bound is OPTIMISTIC vs the 6-DOF run; see
//       Fig. 2.8 page 23 — "the linear model overestimates the missile
//       acceleration requirements due to a maneuvering target", which is
//       exactly the conservative direction we want for a pre-run preview).
//
// PURPOSE (advisory only — Rule #34): the run pipeline silently clamps the PN
// command at `PNConfig::accel_cmd_max` (guidance.cpp:1027). Post-run, the
// operator sees the consequence in `Page45Review`'s acceptance metrics
// (overshoot, settling, SS-error all degrade once the PN command saturates).
// PRE-RUN, today, the operator sees nothing — so they discover the
// saturation only after waiting for the run. This helper computes the
// Zarchan closed-form upper bounds for both disturbance kinds, compares
// them to the airframe cap, and produces an honest `saturates: bool` +
// margin + miss-class verdict the wizard can render BEFORE the run.
//
// Reuse policy (Rule #23): the two Zarchan closed-forms `n_c =
// V_M·HE·N'/t_F·(1 − t/t_F)^(N'−2)` and `n_c = N'/(N'−2)·[1 − (1−t/t_F)^(N'−2)]·n_T`
// already live in engagement_2d.hpp as `pn_heading_error_accel` and
// `pn_maneuver_accel`. This header simply wraps them, takes the t=0 / t=t_F
// peaks, and adds a saturation comparator + a coarse miss-class label.
// A Rule #23 cross-formula parity test pins the wrapping against the same
// formulas the engagement_2d.cpp baseline already exercises end-to-end.
//
// CATEGORY: design_only  (never flies — operator-facing advisory; Rule #6)
//
// @req SR-DSN-PN-SATURATION-001 Reproduce Zarchan Ch.2 PN acceleration peak
//                                closed forms as a pre-run advisory.
// @req SR-DSN-PN-SATURATION-002 Compare predicted peak vs airframe cap; emit
//                                an honest saturates / margin / miss-class
//                                verdict that the Page 3.3 wizard surfaces
//                                behind an <EstimateBadge> (Rule #34).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/design/engagement_2d.hpp"  // pn_heading_error_accel, pn_maneuver_accel (Rule #23)

#include <cmath>
#include <limits>
#include <string_view>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Input: PN parameters + airframe cap + the two disturbance magnitudes.
// All angles in degrees / accelerations in g / speeds in m/s — matches the
// operator-facing wizard fields directly (Rule #25 unit suffixes).
// ---------------------------------------------------------------------------
struct PnSaturationInput {
    // PN parameters (Page 3.3 Guidance inputs).
    Scalar nav_ratio = 4.0;            // N' — Zarchan typical 3-5
    Scalar accel_cap_g = 8.0;          // PNConfig::accel_cmd_max ÷ g0
    // Engagement geometry (from launcher pose + target pose + V_M).
    Scalar missile_speed_m_s = 350.0;  // V_M
    Scalar flight_time_s = 10.0;       // t_F — slant_range / V_M estimate
    // Disturbances.
    Scalar heading_error_deg = 0.0;    // HE — from Gap 1 (or 0 if adopted)
    Scalar target_maneuver_g = 0.0;    // n_T — from Page 2.5 MovingTargetSpec.maneuver_g
    // Standard-gravity reference for the g conversion (Zarchan uses 32.2 ft/s²;
    // SI uses 9.80665 m/s² — JIHAD is SI throughout).
    Scalar g0_m_s2 = 9.80665;
};

// ---------------------------------------------------------------------------
// Result: predicted peaks + comparison + miss-class verdict.
// ---------------------------------------------------------------------------
//
// Miss-class verdict scale (Zarchan Ch.2 page 23: "If the missile does not
// have the acceleration required by the guidance law, a miss will result"):
//
//   "none"   — both peaks fit inside the cap with ≥ 25 % headroom; the run
//              is expected to converge cleanly (no acceleration-induced
//              miss).
//   "low"    — both peaks fit, but headroom < 25 %; the linear bound
//              over-estimates by a factor of ~2 for a constant target
//              maneuver (Fig 2.8), so a small miss may show in the run
//              with non-zero command lag, drag, etc.
//   "high"   — either peak exceeds the cap; the run will saturate the
//              control authority and the miss is expected to grow O(margin).
//   "unknown" — inputs were non-finite / out of range and the helper
//              could not compute the peaks (Rule #13 — surface as `finite =
//              false`, the endpoint maps to HTTP 422).
//
// The thresholds (25 % headroom; "low" vs "high" split at the cap itself)
// are pragmatic operator-facing categories, not certification verdicts —
// the 6-DOF run is the authoritative truth source (Rule #34).
struct PnSaturationResult {
    Scalar predicted_initial_peak_g = 0.0;   // V_M · HE_rad · N' / t_F  ÷ g0
    Scalar predicted_terminal_peak_g = 0.0;  // N' / (N' − 2) · n_T_g
    Scalar predicted_overall_peak_g = 0.0;   // max of the two
    Scalar accel_cap_g = 0.0;                // echo of the input cap
    Scalar saturation_margin_g = 0.0;        // cap − overall_peak (+ = headroom, − = saturated)
    bool   saturates = false;                // overall_peak > cap
    std::string_view miss_class = "unknown"; // "none" | "low" | "high" | "unknown"
    bool finite = false;
};

namespace detail {

// Headroom split between "none" and "low" — Rule #34 pragmatic categorisation.
inline constexpr Scalar kPnSaturationLowHeadroomFrac = 0.25;
// Degree → radian (mirrors the engagement_2d header's local constant).
inline constexpr Scalar kPnSaturationDegToRad = 3.14159265358979323846 / 180.0;

}  // namespace detail

// ---------------------------------------------------------------------------
// compute_pn_saturation — main entry point. Pure / NaN-safe / deterministic.
// ---------------------------------------------------------------------------
[[nodiscard]] inline PnSaturationResult compute_pn_saturation(
    const PnSaturationInput& input) noexcept {
    PnSaturationResult out;
    out.accel_cap_g = input.accel_cap_g;

    // Rule #12 — reject non-finite inputs at the gate. The caller sees
    // `finite = false` (the endpoint maps to HTTP 422).
    const bool inputs_finite =
        std::isfinite(input.nav_ratio) &&
        std::isfinite(input.accel_cap_g) &&
        std::isfinite(input.missile_speed_m_s) &&
        std::isfinite(input.flight_time_s) &&
        std::isfinite(input.heading_error_deg) &&
        std::isfinite(input.target_maneuver_g) &&
        std::isfinite(input.g0_m_s2);
    if (!inputs_finite) {
        return out;  // finite = false, miss_class = "unknown"
    }

    // Rule #32 — physical envelope sanity. The PN floor is N ≥ 2 (the law
    // does not converge below — guidance.cpp:842-843 enforces ≥ 1 internally
    // but the OPERATOR floor is 2 because the maneuver closed-form has a
    // removable singularity at N = 2 that we do not want to evaluate here).
    // The Zarchan formulas only apply for N' ≥ 2 + finite positive missile
    // speed + positive flight time + positive cap + non-negative
    // disturbances. n_T = 0 + HE = 0 is the degenerate case (no
    // disturbance) → both peaks zero → trivially within any positive cap.
    if (input.nav_ratio < 2.0 ||
        input.missile_speed_m_s <= 0.0 ||
        input.flight_time_s <= 0.0 ||
        input.accel_cap_g <= 0.0 ||
        input.target_maneuver_g < 0.0 ||
        input.g0_m_s2 <= 0.0) {
        return out;
    }

    // ── Heading-error peak (Zarchan Ch.2 page 30) ──────────────────────
    //
    // The closed-form `pn_heading_error_accel(V_M, HE_rad, N', t_F, t)`
    // evaluated at t = 0 is `V_M · HE_rad · N' / t_F` — the maximum (the
    // profile is monotonically decreasing for N' > 2). The helper from
    // engagement_2d.hpp returns m/s²; we convert to g via input.g0_m_s2.
    //
    // HE is provided as a magnitude in degrees; sign does not affect the
    // peak (the closed form scales linearly in HE — the operator's amber
    // "off by Xº" copy on Page 2.3 already reports the absolute value).
    const Scalar he_rad =
        std::abs(input.heading_error_deg) * detail::kPnSaturationDegToRad;
    const Scalar initial_peak_m_s2 = pn_heading_error_accel(
        input.missile_speed_m_s, he_rad, input.nav_ratio,
        input.flight_time_s, 0.0);
    out.predicted_initial_peak_g = std::abs(initial_peak_m_s2) / input.g0_m_s2;

    // ── Target-maneuver peak (Zarchan Ch.2 page 30, Fig 2.10) ──────────
    //
    // `pn_maneuver_accel(N', n_T, t_F, t)` is monotonically increasing in
    // t and reaches `N' / (N' − 2) · n_T` at t = t_F (Zarchan Eq. with
    // L'Hôpital handling for the N'=2 removable singularity which the
    // helper already implements). Evaluating at t = t_F gives the terminal
    // peak; the helper returns the value in the same units as n_T (we
    // pass and receive g throughout the maneuver branch — Zarchan's
    // closed form is unit-agnostic and linear in n_T).
    const Scalar terminal_peak_g = pn_maneuver_accel(
        input.nav_ratio, input.target_maneuver_g, input.flight_time_s,
        input.flight_time_s);
    out.predicted_terminal_peak_g = std::abs(terminal_peak_g);

    // ── Overall peak + comparator ──────────────────────────────────────
    out.predicted_overall_peak_g = std::max(
        out.predicted_initial_peak_g, out.predicted_terminal_peak_g);

    out.saturation_margin_g =
        out.accel_cap_g - out.predicted_overall_peak_g;
    out.saturates = out.predicted_overall_peak_g > out.accel_cap_g;

    // ── Miss-class verdict (pragmatic operator-facing categories) ──────
    //
    // Both disturbance peaks at zero (stationary target + zero HE — the
    // ideal Gap-1-adopted launch) collapses to "none" trivially without
    // needing the headroom test, because overall_peak = 0 ≤ any cap.
    if (out.saturates) {
        out.miss_class = "high";
    } else {
        const Scalar headroom_frac =
            (out.accel_cap_g > 0.0)
                ? (out.saturation_margin_g / out.accel_cap_g)
                : 0.0;
        out.miss_class =
            (headroom_frac < detail::kPnSaturationLowHeadroomFrac)
                ? "low"
                : "none";
    }

    out.finite = true;
    return out;
}

}  // namespace jihad::design
