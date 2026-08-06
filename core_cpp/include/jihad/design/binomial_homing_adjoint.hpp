// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/design/binomial_homing_adjoint.hpp
//
// High-order (binomial) proportional-navigation homing-loop miss-distance
// theory via the method of adjoints. A single-lag loop uses one guidance time
// constant; this module instead models the realistic
// MULTI-lag loop: a fifth-order binomial guidance system whose transfer
// function is  n_L/n_c = 1 / (1 + sT/n)^n  with system order n = 5 (one lag for
// the seeker, one for the noise filter, three for the flight-control system).
//
// WHY (the modeling gap this closes): a zero- or single-lag guidance model is a
// SERIOUS UNDER-ESTIMATE of the miss induced by target maneuver when the flight
// time is not an order of magnitude larger than the guidance time constant. The
// realistic loop is higher order; its normalized miss-distance design curves
// (step / ramp / parabolic maneuver) are the preliminary-design analyst's core
// tool. One backward-time adjoint run yields the miss for ALL flight times.
//
// Reference (citation only — Rule #35: identifiers are concept-named):
//   Zarchan, P. (2012). Tactical and Strategic Missile Guidance, 6th ed.,
//   AIAA, Vol. 239. The "Proportional Navigation and Miss Distance" chapter:
//   the fifth-order binomial guidance adjoint program (step/ramp/parabolic
//   normalized miss curves), and the optimal target evasive-maneuver analysis
//   (bang-bang policy → induced miss = 2·Σ|lobe extrema| · T²·n_T).
//
// Normalization (the chapter's convention, dimensionless design curves):
//   abscissa  = t_F / T          (normalized flight time, here T = tau_s = 1)
//   ordinate  = Miss / (T²·n_T)   for a step maneuver  [n_T in g]
//             = Miss / (T³·r_T)   for a ramp maneuver  [r_T = jerk, g/s]
//             = Miss / (T⁴·p_T)   for a parabolic maneuver [p_T, g/s²]
//   The closing velocity cancels in the guidance loop, so its value does not
//   affect the normalized curves. To recover a physical miss, multiply the
//   curve value by  T²·n_T  (step), T³·r_T (ramp), or T⁴·p_T (parabolic).
//
// CATEGORY: design_only  (preliminary-design analysis — never flies; Rule #6)
//
// IEEE 754 audit (Rule #12): tau/closing-velocity/step guarded > 0; t_go floor
//   (1e-5) prevents the N'·Y/t_go division by zero at t → 0; non-finite config
//   yields an empty result / NaN coefficient, never a poisoned number.
//
// @req SR-DSN-BINOMIAL-ADJOINT-001 Reproduce the fifth-order binomial step/ramp/
//      parabolic normalized miss design curves (method of adjoints).
// @req SR-DSN-BINOMIAL-ADJOINT-002 Optimal evasive-maneuver induced miss = the
//      doubled sum of the |lobe extrema| of the step miss-sensitivity curve.

#pragma once

#include "jihad/common/types.hpp"

#include <cmath>
#include <limits>
#include <vector>

namespace jihad::design {

// Guidance system order n of the binomial loop 1/(1+sT/n)^n. Five = seeker +
// noise filter + three flight-control lags (the canonical realistic model).
inline constexpr int kBinomialSystemOrder = 5;

// ---------------------------------------------------------------------------
// Configuration for the binomial homing-loop adjoint sweep.
// ---------------------------------------------------------------------------
struct BinomialAdjointConfig {
    int nav_ratio = 3;                  // N' (effective navigation ratio)
    Scalar tau_s = 1.0;                 // guidance system time constant T (s)
    Scalar closing_velocity_m_s = 4000.0;  // V_c (cancels in the loop — see header)
    Scalar maneuver_g = 1.0;            // step n_T in g (curves are linear in it)
    Scalar maneuver_jerk_g_s = 1.0;     // ramp r_T in g/s
    Scalar maneuver_yank_g_s2 = 1.0;    // parabolic p_T in g/s²
    Scalar g0_m_s2 = 32.2;              // 1 g in the chosen units (ft/s² canonical)
    Scalar final_time_s = 10.0;         // t_F sweep upper bound
    Scalar step_s = 0.01;               // Heun (RK2) step
    Scalar sample_interval_s = 0.1;     // history sampling cadence
};

// One sample of the three normalized miss curves at a normalized flight time.
struct BinomialAdjointSample {
    Scalar normalized_flight_time = 0.0;  // t_F / T
    Scalar step_miss = 0.0;               // Miss/(T²·n_T)   (step maneuver)
    Scalar ramp_miss = 0.0;               // Miss/(T³·r_T)   (ramp maneuver)
    Scalar parabolic_miss = 0.0;          // Miss/(T⁴·p_T)   (parabolic maneuver)
};

namespace detail {

// The 10-state adjoint of the fifth-order binomial PN homing loop. States
// x1..x2: miss integrators; x3,x4: kinematic adjoint; x5..x8: the binomial lag
// chain (order-5 factors); x9,x10: the ramp/parabolic integrators of x1.
struct BinomialAdjointState {
    Scalar x[11] = {0};  // 1-indexed x[1..10] (x[0] unused) to mirror the source
};

inline BinomialAdjointState binomial_adjoint_deriv(const BinomialAdjointState& s,
                                                   Scalar t_go_s,
                                                   const BinomialAdjointConfig& c) {
    constexpr Scalar kTgoFloorS = static_cast<Scalar>(1e-5);
    const Scalar tgo = t_go_s + kTgoFloorS;
    const Scalar n = static_cast<Scalar>(kBinomialSystemOrder);
    const Scalar np = static_cast<Scalar>(c.nav_ratio);
    const Scalar vc = c.closing_velocity_m_s;
    const Scalar tau = c.tau_s;
    // Y1 — the commanded acceleration adjoint, folding the first two binomial
    // lags (order-n factors).
    const Scalar y1 = n * (n * s.x[5] / tau + s.x[4]) / tau;
    BinomialAdjointState d;
    d.x[1] = s.x[2];
    d.x[2] = s.x[3];
    d.x[3] = y1 / (vc * tgo);
    d.x[4] = -y1;
    d.x[5] = -n * s.x[5] / tau + n * s.x[6] * np * vc / tau;
    d.x[6] = -n * s.x[6] / tau + n * s.x[7] / tau;
    d.x[7] = -n * s.x[7] / tau + n * s.x[8] / tau;
    d.x[8] = -n * s.x[8] / tau - s.x[2];
    d.x[9] = s.x[1];    // ramp integrator
    d.x[10] = s.x[9];   // parabolic integrator
    return d;
}

}  // namespace detail

// ---------------------------------------------------------------------------
// run_binomial_adjoint — one backward-time Heun (RK2) integration yielding the
// normalized step / ramp / parabolic miss curves over the flight-time sweep.
// Returns an empty vector on non-finite / non-positive config (Rule #12/#13).
// ---------------------------------------------------------------------------
inline std::vector<BinomialAdjointSample> run_binomial_adjoint(
    const BinomialAdjointConfig& c) {
    std::vector<BinomialAdjointSample> out;
    if (!(c.tau_s > Scalar{0}) || !(c.closing_velocity_m_s > Scalar{0}) ||
        !(c.step_s > Scalar{0}) || !(c.final_time_s > Scalar{0}) ||
        !(c.g0_m_s2 > Scalar{0}) || c.nav_ratio < 1) {
        return out;
    }
    using detail::BinomialAdjointState;
    BinomialAdjointState s;
    s.x[3] = 1.0;  // unit impulse on the kinematic adjoint integrator

    const Scalar h = c.step_s;
    Scalar t = static_cast<Scalar>(1e-5);
    Scalar since_sample = c.sample_interval_s;
    const Scalar t_end = c.final_time_s - static_cast<Scalar>(1e-5);
    // The published ordinates are Miss/(T²·n_T) with n_T in g, so the per-g
    // miss is g0·x1 (= the source's XNT·X1 with XNT = 1 g).
    const Scalar per_g = c.g0_m_s2;

    while (t <= t_end) {
        const BinomialAdjointState d0 = detail::binomial_adjoint_deriv(s, t, c);
        BinomialAdjointState pred;
        for (int i = 1; i <= 10; ++i) pred.x[i] = s.x[i] + h * d0.x[i];
        const Scalar t_next = t + h;
        const BinomialAdjointState d1 =
            detail::binomial_adjoint_deriv(pred, t_next, c);
        for (int i = 1; i <= 10; ++i)
            s.x[i] = Scalar{0.5} * (s.x[i] + pred.x[i] + h * d1.x[i]);
        t = t_next;

        since_sample += h;
        if (since_sample >= c.sample_interval_s - static_cast<Scalar>(1e-9)) {
            since_sample = 0.0;
            BinomialAdjointSample sample;
            sample.normalized_flight_time = t / c.tau_s;
            sample.step_miss = c.maneuver_g * per_g * s.x[1];
            sample.ramp_miss = c.maneuver_jerk_g_s * per_g * s.x[9];
            sample.parabolic_miss = c.maneuver_yank_g_s2 * per_g * s.x[10];
            out.push_back(sample);
        }
    }
    return out;
}

// ---------------------------------------------------------------------------
// optimal_evasive_miss — the worst-case (optimal) target evasive-maneuver
// induced miss coefficient for the given navigation ratio.
//
// The optimal bang-bang policy aligns the target acceleration with the sign of
// the step miss-sensitivity curve, flipping ±n_T at each lobe so the missile
// effectively sees 2·n_T. The induced miss is therefore
//
//     Miss_opt / (T²·n_T) = 2 · Σ |extrema of the step miss-sensitivity curve|
//
// (one lobe for N'=3, two for N'=4, three for N'=5 — the maxima count grows
// with N'). Returns NaN on a degenerate sweep (Rule #12).
// ---------------------------------------------------------------------------
inline Scalar optimal_evasive_miss(int nav_ratio, Scalar closing_velocity_m_s = 4000.0,
                                   Scalar final_time_s = 10.0,
                                   Scalar step_s = 0.01) {
    BinomialAdjointConfig c;
    c.nav_ratio = nav_ratio;
    c.tau_s = 1.0;
    c.maneuver_g = 1.0;
    // Canonical ft/s²-per-g so the coefficient is in the published ft/(s²·g)
    // convention (Miss = C·T²·n_T, T in s, n_T in g, miss in ft → 82.8/97.8/124.6).
    c.g0_m_s2 = 32.2;
    c.closing_velocity_m_s = closing_velocity_m_s;
    c.final_time_s = final_time_s;
    c.step_s = step_s;
    const auto samples = run_binomial_adjoint(c);
    if (samples.size() < 3) return std::numeric_limits<Scalar>::quiet_NaN();

    // Sum |value| at every turning point (sign change of the discrete slope)
    // of the step miss-sensitivity curve whose magnitude is a genuine lobe
    // (above a small floor so the decaying tail does not add noise).
    constexpr Scalar kLobeFloor = static_cast<Scalar>(1.0);
    Scalar sum_abs = 0.0;
    for (std::size_t i = 1; i + 1 < samples.size(); ++i) {
        const Scalar left = samples[i].step_miss - samples[i - 1].step_miss;
        const Scalar right = samples[i + 1].step_miss - samples[i].step_miss;
        const Scalar v = samples[i].step_miss;
        if (left * right < Scalar{0} && std::abs(v) > kLobeFloor) {
            sum_abs += std::abs(v);
        }
    }
    return Scalar{2.0} * sum_abs;
}

}  // namespace jihad::design
