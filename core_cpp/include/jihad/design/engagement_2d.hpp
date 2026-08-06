// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/design/engagement_2d.hpp
//
// Zarchan Ch.2 two-dimensional point-mass missile-target engagement —
// a faithful reproduction of "Tactical and Strategic Missile Guidance"
// (Zarchan, 6th ed., AIAA Vol. 239), Chapter 2, Listing 2.1.
//
// PURPOSE (verification only): Chapter 2 is a *simulation* chapter. Its
// canonical artefact is the closed-loop engagement that (a) propagates a
// missile and a target as point masses, (b) terminates at the point of
// closest approach (CPA) — detected by the closing-velocity sign change —
// and (c) reports the miss distance as the range at that instant. JIHAD's
// production runtime is a full 6-DOF rocket simulator that ends on duration,
// ground impact, target intercept, or technical failure (Rule #6), so it cannot
// reproduce Zarchan's miss-distance methodology directly. This header is
// the missing verification harness: it anchors the *flight* PN law
// (jihad::gnc::ProportionalNavigationGuidance) against Zarchan's textbook
// engagement so the Rule #19 baseline can actually be validated.
//
// Fidelity to Listing 2.1:
//   - Inertial flat-Earth frame; axis 1 = downrange, axis 2 = crossrange.
//   - Second-order Runge-Kutta (Heun predictor-corrector) integration.
//   - Variable step: dt_coarse normally, dt_fine when range < refine_range
//     (Listing 2.1 uses H = 0.01 s, then 0.0002 s when RTM < 1000 ft) so
//     the miss distance at CPA is captured accurately.
//   - Termination when closing velocity V_c changes sign (RTM minimum).
//   - Target: constant-speed coordinated turn, β̇ = n_T / V_T, with the
//     acceleration n_T perpendicular to the target velocity (Zarchan's
//     physical maneuver model — speed is preserved, unlike a fixed
//     inertial-frame acceleration). This is the model JIHAD's CA tracker
//     (Zarchan §2.7 linearized APN) deliberately does NOT use; here we
//     model the true turn so the verification matches the textbook.
//
// The guidance command itself is computed by the *real* flight PN law
// (no duplicated PN math — Rule #23). In the planar reduction,
//   a_cmd = N · V_c · (ω_LOS × R̂)   with   ω_LOS = (R × V_rel)/|R|²
// collapses exactly to Zarchan's scalar
//   n_c = N' · V_c · λ̇ ,  a_M1 = -n_c sin λ ,  a_M2 = n_c cos λ.
//
// Reference: Zarchan, P. (2012). Tactical and Strategic Missile Guidance,
//   6th ed. AIAA Progress in Astronautics and Aeronautics, Vol. 239.
//   Chapter 2, Listing 2.1 (nonlinear engagement) + Listing 2.2 + the
//   closed-form acceleration solutions (heading error, target maneuver).
//
// Units: the model is unit-agnostic — feed consistent units. The canonical
//   Zarchan cases use feet (ft, ft/s, ft/s²) so the outputs match the
//   published figures. Convert acceleration to g with 32.2 ft/s² (Zarchan).
//
// CATEGORY: design_only  (verification harness — never flies; Rule #6)
//
// @req SR-DSN-ENGAGEMENT-2D-001 Reproduce Zarchan Ch.2 engagement methodology
// @req SR-DSN-ENGAGEMENT-2D-002 Anchor flight PN against Zarchan Ch.2 results

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

#include <algorithm>
#include <cmath>
#include <vector>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Engagement configuration (Zarchan Listing 2.1 inputs).
// ---------------------------------------------------------------------------
struct Engagement2DConfig {
    Scalar missile_speed = 3000.0;       // |V_M|  (ft/s in the canonical case)
    Scalar target_speed = 1000.0;        // |V_T|
    Scalar nav_ratio = 4.0;              // N' effective navigation ratio
    Scalar heading_error_rad = 0.0;      // HE — initial deviation from collision
    Scalar target_accel = 0.0;           // n_T — constant-magnitude turn ⊥ V_T

    // Initial positions: axis 1 = downrange, axis 2 = crossrange/altitude.
    Scalar missile_pos_down = 0.0;       // RM1(0)
    Scalar missile_pos_cross = 10000.0;  // RM2(0)
    Scalar target_pos_down = 40000.0;    // RT1(0)
    Scalar target_pos_cross = 10000.0;   // RT2(0)
    Scalar target_heading_rad = 0.0;     // β(0) — target flight-path angle

    // Integration controls (Listing 2.1 numerics).
    Scalar dt_coarse = 0.01;             // H normally
    Scalar dt_fine = 0.0002;             // H when range < refine_range
    Scalar refine_range = 1000.0;        // switch to fine step below this range
    Scalar max_time = 60.0;              // loop upper bound (Holzmann Rule 2)

    bool use_apn = false;                // false = pure PN (Ch.2 canonical)
};

struct EngagementSample {
    Scalar time = 0.0;
    Scalar accel = 0.0;   // |n_c| command magnitude (raw units, e.g. ft/s²)
    Scalar range = 0.0;   // RTM at the sample
    Scalar vc = 0.0;      // closing velocity at the sample
    Scalar speed = 0.0;   // missile speed |V_M| at the sample
};

struct Engagement2DResult {
    Scalar miss_distance = 0.0;       // RTM at CPA (always ≥ 0, distance formula)
    Scalar time_of_intercept = 0.0;   // t when V_c changed sign
    Scalar peak_accel = 0.0;          // max |n_c| over the flight
    Scalar initial_accel = 0.0;       // |n_c(0)|
    bool intercepted = false;         // CPA reached within max_time
    std::vector<EngagementSample> history;  // |n_c| sampled ~every 0.1 s
};

// ---------------------------------------------------------------------------
// Zarchan Ch.2 closed-form (linearized) acceleration solutions — used as the
// analytical anchor the simulation is checked against (Rule #19).
// ---------------------------------------------------------------------------

// Heading-error response:  n_c = (V_M·HE·N'/t_F)·(1 - t/t_F)^(N'-2).
inline Scalar pn_heading_error_accel(Scalar missile_speed, Scalar he_rad,
                                          Scalar nav_ratio, Scalar t_flight,
                                          Scalar t) {
    return (missile_speed * he_rad * nav_ratio / t_flight) *
           std::pow(1.0 - t / t_flight, nav_ratio - 2.0);
}

// Target-maneuver response:  n_c = [N'/(N'-2)]·[1 - (1 - t/t_F)^(N'-2)]·n_T.
//
// N'=2 is a REMOVABLE singularity (Zarchan Ch.2): the N'/(N'-2) factor and the
// [1 - x^(N'-2)] term (x = (t_F - t)/t_F) form a 0/0 that L'Hôpital resolves to
//   lim_{N'→2} n_c = -2·ln(x)·n_T .
// Without this branch the general form returns NaN at exactly N'=2 (2/0 · 0) and
// suffers catastrophic cancellation for N' ≈ 2 (a huge N'/(N'-2) times a tiny
// [1 - x^(N'-2)]). The reference itself notes N'=2.01 / 1.99 already approximate
// the limit, so the limit form is used across a small band around 2.
// The limit diverges as x→0 (t→t_F): the N'=2 maneuver case demands unbounded
// terminal acceleration — that is the physical Fig. 2.10 boundary, not a bug.
inline Scalar pn_maneuver_accel(Scalar nav_ratio, Scalar target_accel,
                                     Scalar t_flight, Scalar t) {
    const Scalar x = 1.0 - t / t_flight;       // time-to-go fraction (t_F - t)/t_F
    constexpr Scalar kNavRatio2Band = 1e-3;    // |N'-2| below this → L'Hôpital form
    if (std::abs(nav_ratio - 2.0) < kNavRatio2Band) {
        return -2.0 * std::log(x) * target_accel;
    }
    return (nav_ratio / (nav_ratio - 2.0)) *
           (1.0 - std::pow(x, nav_ratio - 2.0)) * target_accel;
}

namespace detail {

struct State2D {
    Scalar rm1, rm2;  // missile position
    Scalar vm1, vm2;  // missile velocity
    Scalar rt1, rt2;  // target position
    Scalar beta;      // target flight-path angle
};

// Zarchan target velocity components: VT1 = -V_T cos β, VT2 = V_T sin β.
inline Scalar target_v1(const Engagement2DConfig& c, Scalar beta) {
    return -c.target_speed * std::cos(beta);
}
inline Scalar target_v2(const Engagement2DConfig& c, Scalar beta) {
    return c.target_speed * std::sin(beta);
}

inline Scalar range_to_target(const State2D& s) {
    const Scalar d1 = s.rt1 - s.rm1;
    const Scalar d2 = s.rt2 - s.rm2;
    return std::sqrt(d1 * d1 + d2 * d2);
}

// Closing velocity V_c = -(RTM·VTM)/RTM (positive while approaching).
inline Scalar closing_velocity(const Engagement2DConfig& c,
                               const State2D& s) {
    const Scalar d1 = s.rt1 - s.rm1;
    const Scalar d2 = s.rt2 - s.rm2;
    const Scalar r = std::sqrt(d1 * d1 + d2 * d2);
    if (r <= 0.0) return 0.0;
    const Scalar vtm1 = target_v1(c, s.beta) - s.vm1;
    const Scalar vtm2 = target_v2(c, s.beta) - s.vm2;
    return -(d1 * vtm1 + d2 * vtm2) / r;
}

// Missile lateral acceleration from the *flight* PN law (planar reduction).
inline void pn_accel(gnc::ProportionalNavigationGuidance& pn,
                     const Engagement2DConfig& c,
                     const State2D& s, Scalar& am1, Scalar& am2) {
    gnc::NavState nav;
    // This harness propagates the target itself (the coordinated-turn Heun
    // step below), so `s` already holds the target state at the current
    // instant. ProportionalNavigationGuidance resolves the target through
    // target_state_at(target, nav.t), which advances a *launch* snapshot by
    // vel·t. Passing nav.t = 0 keeps that a no-op so the supplied current
    // snapshot is used as-is; any nav.t > 0 would advance the already-current
    // moving target a second time (vel·t error), homing the missile on a
    // phantom and destroying the Zarchan Ch.2 miss distance.
    nav.t = 0.0;
    nav.pos_ned = Vector3(s.rm1, s.rm2, 0.0);
    nav.vel_ned = Vector3(s.vm1, s.vm2, 0.0);
    nav.flight_phase = 11;

    gnc::TargetState tgt;
    tgt.has_pos_ned_launch = true;
    tgt.pos_ned_launch = Vector3(s.rt1, s.rt2, 0.0);
    tgt.vel_ned = Vector3(target_v1(c, s.beta), target_v2(c, s.beta), 0.0);
    tgt.moving = true;
    if (c.use_apn) {
        // Centripetal acceleration of the constant-speed turn, ⊥ V_T:
        //   d/dt[V_T(-cos β, sin β)] = n_T (sin β, cos β).
        tgt.accel_ned = Vector3(c.target_accel * std::sin(s.beta),
                                c.target_accel * std::cos(s.beta), 0.0);
    }

    const gnc::GuidanceCmd cmd =
        pn.compute(nav, std::optional<gnc::TargetState>(tgt), 11);
    am1 = cmd.accel_cmd_ned(0);
    am2 = cmd.accel_cmd_ned(1);
}

}  // namespace detail

// ---------------------------------------------------------------------------
// Run the Zarchan Ch.2 engagement and return miss / time / accel history.
// ---------------------------------------------------------------------------
[[nodiscard]] inline Engagement2DResult run_engagement_2d(
    const Engagement2DConfig& c) {
    using detail::State2D;

    // Initial conditions (Zarchan Listing 2.1).
    State2D s;
    s.rm1 = c.missile_pos_down;
    s.rm2 = c.missile_pos_cross;
    s.rt1 = c.target_pos_down;
    s.rt2 = c.target_pos_cross;
    s.beta = c.target_heading_rad;

    // LOS angle λ and theoretical lead angle L (collision triangle):
    //   λ = atan2(RTM2, RTM1),  L = asin(V_T·sin(β+λ)/V_M).
    const Scalar lambda =
        std::atan2(s.rt2 - s.rm2, s.rt1 - s.rm1);
    const Scalar lead_arg = std::clamp(
        c.target_speed * std::sin(s.beta + lambda) / c.missile_speed, -1.0, 1.0);
    const Scalar lead = std::asin(lead_arg);
    const Scalar theta = lambda + lead + c.heading_error_rad;
    s.vm1 = c.missile_speed * std::cos(theta);
    s.vm2 = c.missile_speed * std::sin(theta);

    gnc::PNConfig pncfg;
    pncfg.N = c.nav_ratio;
    pncfg.accel_cmd_max = 1e12;     // effectively unlimited (Zarchan idealization)
    pncfg.accept_radius_m = 1e-6;   // never early-terminate before CPA
    pncfg.use_apn = c.use_apn;
    gnc::ProportionalNavigationGuidance pn(pncfg);

    Engagement2DResult out;
    Scalar t = 0.0;
    Scalar next_sample_t = 0.0;
    const Scalar beta_dot = c.target_accel / c.target_speed;  // β̇ = n_T/V_T

    while (t < c.max_time) {
        // ── Geometry at the current (sane) state ──────────────────────
        const Scalar d1 = s.rt1 - s.rm1;
        const Scalar d2 = s.rt2 - s.rm2;
        const Scalar r = std::sqrt(d1 * d1 + d2 * d2);
        const Scalar vtm1 = detail::target_v1(c, s.beta) - s.vm1;
        const Scalar vtm2 = detail::target_v2(c, s.beta) - s.vm2;
        const Scalar vrel2 = vtm1 * vtm1 + vtm2 * vtm2;
        const Scalar rdotv = d1 * vtm1 + d2 * vtm2;
        const Scalar vc = (r > 0.0) ? -rdotv / r : 0.0;

        // Already receding — closest approach is behind us (defensive).
        if (vc <= 0.0) {
            out.miss_distance = r;
            out.time_of_intercept = t;
            out.intercepted = true;
            break;
        }

        // Recorded command at the current sane state.
        Scalar am1_0, am2_0;
        detail::pn_accel(pn, c, s, am1_0, am2_0);
        const Scalar a0 = std::sqrt(am1_0 * am1_0 + am2_0 * am2_0);
        if (t == 0.0) out.initial_accel = a0;
        if (a0 > out.peak_accel) out.peak_accel = a0;
        if (t >= next_sample_t) {
            out.history.push_back(
                {t, a0, r, vc, std::sqrt(s.vm1 * s.vm1 + s.vm2 * s.vm2)});
            next_sample_t += 0.1;
        }

        const Scalar h = (r < c.refine_range) ? c.dt_fine : c.dt_coarse;

        // ── Closest-approach guard (Zarchan zero-effort-miss) ─────────
        // PN's ω_LOS = (R × V_rel)/R² is singular at R → 0. Rather than
        // integrate through the singularity (which flings the point mass —
        // and, against a maneuvering target, transiently inflates the
        // recorded command because the residual perpendicular rate does not
        // vanish proportionally to R), detect that closest approach is
        // within one coarse step and report the analytic miss — the
        // perpendicular straight-line closest approach |R + V_rel·t_cpa|.
        // Over the ≤ dt_coarse window the relative motion is straight to
        // sub-foot precision, so this is exact (Zarchan Ch.2 ZEM identity).
        const Scalar t_cpa = (vrel2 > 0.0) ? -rdotv / vrel2 : 0.0;
        if (t_cpa <= c.dt_coarse) {
            const Scalar miss1 = d1 + vtm1 * t_cpa;
            const Scalar miss2 = d2 + vtm2 * t_cpa;
            out.miss_distance = std::sqrt(miss1 * miss1 + miss2 * miss2);
            out.time_of_intercept = t + t_cpa;
            out.intercepted = true;
            break;
        }

        // ── Heun (2nd-order RK) step — Zarchan Listing 2.1 ────────────
        State2D s1;
        s1.rm1 = s.rm1 + h * s.vm1;
        s1.rm2 = s.rm2 + h * s.vm2;
        s1.vm1 = s.vm1 + h * am1_0;
        s1.vm2 = s.vm2 + h * am2_0;
        s1.rt1 = s.rt1 + h * detail::target_v1(c, s.beta);
        s1.rt2 = s.rt2 + h * detail::target_v2(c, s.beta);
        s1.beta = s.beta + h * beta_dot;

        Scalar am1_1, am2_1;
        detail::pn_accel(pn, c, s1, am1_1, am2_1);

        s.rm1 += 0.5 * h * (s.vm1 + s1.vm1);
        s.rm2 += 0.5 * h * (s.vm2 + s1.vm2);
        s.vm1 += 0.5 * h * (am1_0 + am1_1);
        s.vm2 += 0.5 * h * (am2_0 + am2_1);
        s.rt1 += 0.5 * h * (detail::target_v1(c, s.beta) +
                            detail::target_v1(c, s1.beta));
        s.rt2 += 0.5 * h * (detail::target_v2(c, s.beta) +
                            detail::target_v2(c, s1.beta));
        s.beta += h * beta_dot;  // β̇ constant ⇒ trapezoid = h·β̇
        t += h;
    }

    if (!out.intercepted) {
        // Ran out the clock without reaching closest approach.
        out.miss_distance = detail::range_to_target(s);
        out.time_of_intercept = t;
    }
    return out;
}

}  // namespace jihad::design
