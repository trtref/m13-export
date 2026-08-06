/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/design/binomial_homing_engagement.hpp
//
// Forward-time engagement simulation of the fifth-order binomial PN homing loop
// with the three NONLINEAR / PARASITIC effects the linear adjoint cannot model:
//
//   * Acceleration saturation — the commanded acceleration is clamped to the
//     missile capability n_CLIM; the "acceleration ratio" n_CLIM/n_T governs
//     how much extra miss saturation adds (large for short flight times).
//   * Radome refraction — a radar seeker's radome bends the incoming wave by
//     r = R·θ_H (R = radome slope, θ_H = gimbal angle), an unwanted feedback
//     path that interacts with the airframe turning-rate time constant.
//   * Turning-rate time constant T_a — the airframe needs T_a to turn its
//     flight-path angle through an equivalent angle of attack; the product
//     R·T_a sets the parasitic-loop stability (large T_a → oscillatory → unstable).
//
// It also drives the loop with realistic target evasive maneuvers (constant
// step, barrel-roll sinusoid, Vertical-S square wave) for miss assessment.
//
// Reference (citation only — Rule #35: identifiers are concept-named):
//   Zarchan, P. (2012). Tactical and Strategic Missile Guidance, 6th ed.,
//   AIAA, Vol. 239. The "Proportional Navigation and Miss Distance" chapter:
//   the homing loop with acceleration saturation; the engagement simulation
//   with radome effects (radome slope R, turning-rate time constant T_a); the
//   thrust-vector-control turning-rate relation T_a = W·V_M/(T·g); and the
//   barrel-roll / Vertical-S practical evasive maneuvers.
//
// Units: unit-agnostic — feed CONSISTENT units. The canonical reference case
//   uses feet (V_c, V_M in ft/s; accelerations via g0 = 32.2 ft/s²). The _m_s
//   suffixes denote the SI default; feet works identically if used throughout.
//
// CATEGORY: design_only  (preliminary-design analysis — never flies; Rule #6)
//
// IEEE 754 audit (Rule #12): tau / closing-velocity / missile-speed / step
//   guarded > 0; t_go floor (1e-5) prevents the 1/t_go LOS division by zero at
//   intercept; non-finite config yields NaN miss, never a poisoned number.
//
// @req SR-DSN-HOMING-ENGAGE-001 Acceleration-saturation miss vs the n_CLIM/n_T ratio.
// @req SR-DSN-HOMING-ENGAGE-002 Radome-slope + turning-rate-T_a parasitic miss/stability.
// @req SR-DSN-HOMING-ENGAGE-003 Turning-rate time constant (aero & thrust-vector forms).
// @req SR-DSN-HOMING-ENGAGE-004 Practical evasive maneuvers (barrel-roll, Vertical-S).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/design/binomial_homing_adjoint.hpp"  // kBinomialSystemOrder

#include <cmath>
#include <limits>
#include <vector>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Turning-rate time constant T_a (the time to turn the flight-path angle γ
// through an equivalent angle of attack α). Two equivalent derivations:
// ---------------------------------------------------------------------------

// Aerodynamic form: T_a = α / γ̇ (angle of attack ÷ flight-path-angle rate).
inline Scalar turning_rate_time_constant_aero(Scalar alpha_rad,
                                              Scalar gamma_dot_rad_s) {
    if (!(std::abs(gamma_dot_rad_s) > Scalar{0}) ||
        !std::isfinite(alpha_rad) || !std::isfinite(gamma_dot_rad_s)) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    }
    return alpha_rad / gamma_dot_rad_s;
}

// Thrust-vector-control form: T_a = W·V_M / (T·g) — proportional to weight and
// velocity, inversely proportional to thrust. An exoatmospheric TVC interceptor
// has a large T_a (its near-hemispherical nose makes the radome slope ≈ 0, so
// the designer watches the R·T_a product for stability).
inline Scalar turning_rate_time_constant_tvc(Scalar weight_n, Scalar speed_m_s,
                                             Scalar thrust_n, Scalar g0_m_s2) {
    if (!(thrust_n > Scalar{0}) || !(g0_m_s2 > Scalar{0}) ||
        !std::isfinite(weight_n) || !std::isfinite(speed_m_s)) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    }
    return weight_n * speed_m_s / (thrust_n * g0_m_s2);
}

// ---------------------------------------------------------------------------
// Target evasive-maneuver policy. Step = constant maneuver; BarrelRoll = a
// sinusoid (max acceleration only part of the time); VerticalS = a square wave
// (always at max acceleration, sign flipped by rolling 180°).
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding ManeuverKind requires:
//   - binomial_homing_engagement.cpp::maneuver_accel switch branch
//   - mirror Zarchan Ch.6 maneuver taxonomy (gnc/types.hpp::TargetManeuverKind)
//   - test_binomial_homing.cpp + design-time adjoint tools
//   - DAL D reviewer pass (design-time engagement analysis)
// Rationale: 3 kinds (Step / BarrelRoll / VerticalS) cover Zarchan Ch.6's
// canonical target-maneuver taxonomy. A new value = new evasive policy
// with bespoke closed-form analysis.
enum class ManeuverKind { Step, BarrelRoll, VerticalS };

struct ManeuverPolicy {
    ManeuverKind kind = ManeuverKind::Step;
    Scalar amplitude_g = 1.0;       // n_T amplitude in g
    Scalar frequency_rad_s = 1.0;   // ω for the periodic policies
};

inline Scalar maneuver_accel(const ManeuverPolicy& m, Scalar t_s, Scalar g0_m_s2) {
    const Scalar a = m.amplitude_g * g0_m_s2;
    switch (m.kind) {
        case ManeuverKind::Step:
            return a;
        case ManeuverKind::BarrelRoll:
            return a * std::sin(m.frequency_rad_s * t_s);
        case ManeuverKind::VerticalS:
            return (std::sin(m.frequency_rad_s * t_s) >= Scalar{0}) ? a : -a;
    }
    return a;  // unreachable (enum is exhaustive) — defensive (Rule #27)
}

// ---------------------------------------------------------------------------
// Engagement configuration. Saturation OFF when accel_limit_g <= 0; radome OFF
// when radome_slope == 0; parasitic turning-rate OFF when turning_rate_tau_s == 0.
// ---------------------------------------------------------------------------
struct EngagementConfig {
    int nav_ratio = 3;                  // N'
    Scalar tau_s = 0.5;                 // guidance system time constant T (s)
    Scalar closing_velocity_m_s = 4000.0;  // V_c
    Scalar missile_speed_m_s = 3000.0;  // V_M
    Scalar heading_error_deg = 0.0;     // HE (initial heading error)
    Scalar g0_m_s2 = 32.2;              // 1 g in the chosen units
    Scalar accel_limit_g = 0.0;         // n_CLIM in g (<= 0 ⇒ unlimited)
    Scalar radome_slope = 0.0;          // R (dimensionless; 0 ⇒ no radome)
    Scalar turning_rate_tau_s = 0.0;    // T_a (s; 0 ⇒ no parasitic body-rate)
    ManeuverPolicy maneuver;            // target maneuver (default Step, 1 g)
    Scalar step_s = 0.01;               // Heun (RK2) step
};

namespace detail {

// 8-state forward engagement of the fifth-order binomial loop:
//   [ y, ẏ, n_L, λ̇_filt, x4, x5, θ, θ_H ]
struct EngagementState {
    Scalar y = 0, yd = 0, nl = 0, elamdh = 0, x4 = 0, x5 = 0, th = 0, thh = 0;
};

inline EngagementState engagement_deriv(const EngagementState& s, Scalar t_s,
                                        Scalar flight_time_s,
                                        const EngagementConfig& c) {
    const Scalar n = static_cast<Scalar>(kBinomialSystemOrder);
    const Scalar tau = c.tau_s;
    const Scalar t_go = flight_time_s - t_s + static_cast<Scalar>(1e-5);
    const Scalar lambda = s.y / (c.closing_velocity_m_s * t_go);
    const Scalar eps = lambda - s.th - s.thh + c.radome_slope * s.thh;
    const Scalar dd = n * eps / tau;
    const Scalar elamdhd = n * (dd - s.elamdh) / tau;
    Scalar nc = static_cast<Scalar>(c.nav_ratio) * c.closing_velocity_m_s * s.elamdh;
    if (c.accel_limit_g > Scalar{0}) {
        const Scalar lim = c.accel_limit_g * c.g0_m_s2;  // n_CLIM saturation
        nc = std::max(-lim, std::min(lim, nc));
    }
    const Scalar x4d = n * (nc - s.x4) / tau;
    const Scalar x5d = n * (s.x4 - s.x5) / tau;
    const Scalar nld = n * (s.x5 - s.nl) / tau;
    // Body pitch rate carries the parasitic turning-rate term T_a·ṅ_L/V_M.
    const Scalar thd = s.nl / c.missile_speed_m_s +
                       c.turning_rate_tau_s * nld / c.missile_speed_m_s;
    const Scalar thhd = dd - thd;
    const Scalar n_t = maneuver_accel(c.maneuver, t_s, c.g0_m_s2);
    const Scalar ydd = n_t - s.nl;  // relative acceleration
    return {s.yd, ydd, nld, elamdhd, x4d, x5d, thd, thhd};
}

}  // namespace detail

// ---------------------------------------------------------------------------
// engagement_miss — the relative separation y at intercept (t = flight_time),
// i.e. the miss distance, by forward Heun (RK2) integration. NaN on a
// non-finite / non-positive config (Rule #12/#13).
// ---------------------------------------------------------------------------
inline Scalar engagement_miss(Scalar flight_time_s, const EngagementConfig& c) {
    if (!(c.tau_s > Scalar{0}) || !(c.closing_velocity_m_s > Scalar{0}) ||
        !(c.missile_speed_m_s > Scalar{0}) || !(c.step_s > Scalar{0}) ||
        !(flight_time_s > Scalar{0}) || c.nav_ratio < 1) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    }
    using detail::EngagementState;
    EngagementState s;
    s.yd = -c.missile_speed_m_s * c.heading_error_deg / static_cast<Scalar>(57.3);

    const Scalar h = c.step_s;
    Scalar t = 0.0;
    const Scalar t_end = flight_time_s - static_cast<Scalar>(1e-5);
    auto add = [](const EngagementState& a, const EngagementState& d, Scalar k) {
        return EngagementState{a.y + k * d.y,   a.yd + k * d.yd,
                               a.nl + k * d.nl, a.elamdh + k * d.elamdh,
                               a.x4 + k * d.x4, a.x5 + k * d.x5,
                               a.th + k * d.th, a.thh + k * d.thh};
    };
    while (t <= t_end) {
        const EngagementState d0 = detail::engagement_deriv(s, t, flight_time_s, c);
        const EngagementState pred = add(s, d0, h);
        const EngagementState d1 =
            detail::engagement_deriv(pred, t + h, flight_time_s, c);
        // Heun corrector: s = 0.5*(s + pred + h*d1)
        const EngagementState corr = add(pred, d1, h);
        s = EngagementState{
            Scalar{0.5} * (s.y + corr.y),     Scalar{0.5} * (s.yd + corr.yd),
            Scalar{0.5} * (s.nl + corr.nl),   Scalar{0.5} * (s.elamdh + corr.elamdh),
            Scalar{0.5} * (s.x4 + corr.x4),   Scalar{0.5} * (s.x5 + corr.x5),
            Scalar{0.5} * (s.th + corr.th),   Scalar{0.5} * (s.thh + corr.thh)};
        t += h;
    }
    return s.y;
}

// One point of a flight-time-vs-miss sweep.
struct EngagementMissSample {
    Scalar flight_time_s = 0.0;
    Scalar miss = 0.0;
};

// ---------------------------------------------------------------------------
// engagement_miss_sweep — miss vs flight time over [t_start, t_end] at dt. The
// miss-distance sensitivity curve the analyst reads (e.g. radome stability:
// the |miss| envelope grows with flight time when R·T_a is destabilizing).
// ---------------------------------------------------------------------------
inline std::vector<EngagementMissSample> engagement_miss_sweep(
    const EngagementConfig& c, Scalar t_start_s, Scalar t_end_s, Scalar dt_s) {
    std::vector<EngagementMissSample> out;
    if (!(dt_s > Scalar{0}) || !(t_end_s >= t_start_s) || !(t_start_s > Scalar{0})) {
        return out;
    }
    for (Scalar tf = t_start_s; tf <= t_end_s + Scalar{1e-9}; tf += dt_s) {
        out.push_back({tf, engagement_miss(tf, c)});
    }
    return out;
}

}  // namespace jihad::design
