/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of ThreeLoopAutopilot.  See header for the loop
// topology + design references.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Three-loop autopilot (rate / attitude / position)
// ships only on missions that pick it as the controller. Classical tactical
// stack — no offline tuning artifact required.
//
// @req SR-CTL-TLP-001, SR-CTL-TLP-002, SR-CTL-TLP-003

#include "jihad/gnc/three_loop_autopilot.hpp"

#include "jihad/gnc/anti_windup.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"
#include "jihad/gnc/scheduler_deprecation.hpp"  // J-GS.QNORM.F Rule #24 lane

#include <algorithm>
#include <cmath>
#include <cstdio>  // J-GS.QNORM.F — std::fputs(stderr) bridge until J-R7.33.2
#include <utility>

// J-3LOOP-YAW-FIX (2026-07-04): The yaw sign asymmetry that was observed
// (positive feedback on yaw) was NOT a three-loop sign error — it was caused
// by the allocator using cn_delta from the Cnd (force) CSV column instead of
// the canonical yaw-moment derivative. Source Cmd supplies pitch authority;
// after the fixed source-to-body rotation yaw authority is -Cmd. The allocator
// now receives that derived moment coefficient, so the autopilot remains in
// canonical FRD axes and needs no table- or fin-location-specific sign branch.

namespace jihad::gnc {

namespace {
inline Scalar clamp(Scalar v, Scalar lim) {
    if (v >  lim) return  lim;
    if (v < -lim) return -lim;
    return v;
}

[[nodiscard]] bool quaternion_to_rotation_matrix_noexcept(
    const Vector4& q_in, Matrix3& R_body_to_ned) noexcept {
    if (!std::isfinite(q_in(0)) || !std::isfinite(q_in(1)) ||
        !std::isfinite(q_in(2)) || !std::isfinite(q_in(3))) {
        return false;
    }

    const Scalar norm = q_in.norm();
    if (!std::isfinite(norm) || norm < constants::QUAT_NORM_THRESHOLD) {
        return false;
    }

    const Vector4 q = q_in / norm;
    const Scalar q0 = q(0);
    const Scalar q1 = q(1);
    const Scalar q2 = q(2);
    const Scalar q3 = q(3);

    R_body_to_ned(0, 0) = Scalar{1} - Scalar{2} * (q2 * q2 + q3 * q3);
    R_body_to_ned(0, 1) = Scalar{2} * (q1 * q2 - q0 * q3);
    R_body_to_ned(0, 2) = Scalar{2} * (q1 * q3 + q0 * q2);
    R_body_to_ned(1, 0) = Scalar{2} * (q1 * q2 + q0 * q3);
    R_body_to_ned(1, 1) = Scalar{1} - Scalar{2} * (q1 * q1 + q3 * q3);
    R_body_to_ned(1, 2) = Scalar{2} * (q2 * q3 - q0 * q1);
    R_body_to_ned(2, 0) = Scalar{2} * (q1 * q3 - q0 * q2);
    R_body_to_ned(2, 1) = Scalar{2} * (q2 * q3 + q0 * q1);
    R_body_to_ned(2, 2) = Scalar{1} - Scalar{2} * (q1 * q1 + q2 * q2);

    return R_body_to_ned.allFinite();
}

}  // namespace

ThreeLoopAutopilot::ThreeLoopAutopilot(ThreeLoopAutopilotParams params)
    : p_(std::move(params)) {}

void ThreeLoopAutopilot::reset() {
    accel_int_      = Vector3::Zero();
    last_accel_err_ = Vector3::Zero();
    last_t_.reset();
}

// ---------------------------------------------------------------------------
// J-GS.1.6 — set_schedule — install a 2-D (Mach × altitude) gain
// schedule. Activation policy: empty axis on either dimension means
// "no schedule installed" (revert to static `p_`).
//
// Move semantics: `std::vector<...>::operator=(std::vector&&)` is
// noexcept on both `mach_axis_` and `altitude_axis_`, and
// `ThreeLoopSchedulePoint` is trivially-movable (no Eigen matrices,
// only scalars + a `Vector3` + a `std::string` for labels — all
// noexcept-movable). The whole method therefore honours Rule #26.
//
// J-GS.QNORM Phase D — mutual exclusion with the q-normalised path:
// installing a non-empty classical schedule auto-disables a
// previously-active q-normalised schedule. The q-normalised
// `scheduler_` storage is preserved so the operator can swap back via
// `set_schedule_q_normalised` without rebuilding from anchors — only
// the `*_scheduling_active_` boolean is the gate (Rule #38 honest
// disclosure of the mutual-exclusion contract; documented in the
// header).
// ---------------------------------------------------------------------------
void ThreeLoopAutopilot::set_schedule(ThreeLoopScheduler schedule) noexcept {
    const bool has_anchors = schedule.mach_count() > 0
                          && schedule.altitude_count() > 0;

    // ── Rule #24 deprecation lane (J-GS.QNORM.F) ─────────────────────
    //
    // Emit a one-time soft warning when the installed schedule spans a
    // wide envelope (q_max / q_min > 5×). The classical scheduler
    // stores gains that scale with dynamic pressure, so the |Δk|/Δaxis
    // rate is dominated by q variation and trips the lipschitz CI gate.
    // The `QNormalisedThreeLoopScheduler` (J-GS.QNORM Phase D — see
    // `set_schedule_q_normalised` below) stores q-invariant factors and
    // divides by runtime q from `nav.air_data`, producing ~50× smoother
    // schedules.
    //
    // Tactical airframes (A1, q variation ~2×) are NOT flagged — the
    // helper's q_max/q_min > 5 threshold is calibrated to fire only on
    // cruise / SAM / SRBM / HGV envelopes (10 rockets currently failing
    // the lipschitz gate with default bounds; see LIPSCHITZ_BOUNDS.yaml
    // for the per-archetype bounds workaround).
    //
    // Sink: stderr via `std::fputs` — identical precedent to
    // `core_cpp/src/rt/heap_guard.cpp:64`. Migrates to structured_logger
    // when J-R7.33.2 lands (Rule #33). Documented at
    // `docs/system/DEPRECATIONS.yaml::three-loop-scheduler-classical-for-
    // wide-envelope::warning_emitted_at` (Rule #24 lane registry).
    //
    // The check runs at the INSTALL boundary (here), NOT in `compute()`
    // (the tick body) — Rule #26 real-time bounded execution: no warning
    // can be triggered from the hot path. The heuristic is pure scalar
    // arithmetic (Rule #21 portability — ISO C++17 across GCC + ARM
    // + WASM, no allocations, deterministic per Rule #20).
    if (has_anchors
        && deprecation::schedule_envelope_recommends_q_normalisation(schedule)) {
        std::fputs(
            "WARN: jihad::gnc::ThreeLoopAutopilot::set_schedule — installed "
            "schedule has q variation > 5x across envelope. Consider migrating "
            "to QNormalisedThreeLoopScheduler via "
            "set_schedule_q_normalised (see "
            "docs/Q_NORMALISED_SCHEDULER_DESIGN.md + "
            "tools/build_gain_schedule.py --q-normalised). The classical "
            "scheduler stays valid but produces extreme |dK|/d(axis) rates "
            "that trip the lipschitz CI gate. "
            "[Rule #24 deprecation lane — J-GS.QNORM.F]\n",
            stderr);
    }

    scheduler_ = std::move(schedule);
    scheduling_active_ = has_anchors;
    if (has_anchors) {
        // Mutual exclusion — only one schedule may be active.
        q_normalised_scheduling_active_ = false;
    }
}

// ---------------------------------------------------------------------------
// J-GS.QNORM Phase D — set_schedule_q_normalised — install a
// Q-NORMALISED 2-D gain schedule.
//
// Same activation policy as `set_schedule`: empty axis on either
// dimension means "no schedule installed" (and the autopilot reverts
// to whichever schedule was active before, OR to static `p_` if none).
//
// Mutual exclusion contract (documented in the header): activating a
// non-empty q-normalised schedule auto-disables any classical
// schedule that was previously active. The classical `scheduler_`
// storage is preserved so the operator can re-enable it later via
// `set_schedule` without rebuilding from anchors.
//
// `noexcept` justification (Rule #26 hot-path-friendly ABI even
// though the call site is boot/phase-transition, not the tick body):
// `QNormalisedThreeLoopScheduler` holds two `std::vector<...>`s
// (axes + anchors), both of which move-assign noexcept. No
// allocation occurs in the move.
// ---------------------------------------------------------------------------
void ThreeLoopAutopilot::set_schedule_q_normalised(
    QNormalisedThreeLoopScheduler schedule) noexcept {
    const bool has_anchors = schedule.mach_count() > 0
                          && schedule.altitude_count() > 0;
    q_normalised_scheduler_ = std::move(schedule);
    q_normalised_scheduling_active_ = has_anchors;
    if (has_anchors) {
        // Mutual exclusion — only one schedule may be active.
        scheduling_active_ = false;
    }
}

ControlCmd ThreeLoopAutopilot::compute(const NavState& nav,
                                        const GuidanceCmd& cmd,
                                        int /*flight_phase*/) {
    // ── 0a. J-GS.1.6 / J-GS.QNORM Phase D — select active params ────
    //
    // Three operating modes (mutually exclusive — enforced by the
    // `set_schedule*` methods, see header):
    //
    //   1. q-normalised schedule active → query
    //      q_normalised_scheduler_.params_at(mach, alt, q_dynamic_pa);
    //      the scheduler divides q-invariant `k_*_star` by the
    //      current `q_dynamic_pa` to recover physical gains.
    //   2. Classical schedule active → query
    //      scheduler_.params_at(mach, alt); the scheduler returns
    //      bilinearly-interpolated `K_*` directly.
    //   3. Neither active → use static `p_` (bit-exact pre-J-GS.1.6
    //      backward-compatible path, Rule #24).
    //
    // In modes 1 and 2 the scheduler ONLY overrides
    // {K_a, K_q, K_d, K_roll, moment_max} from `p_`. The non-scheduled
    // fields (T_a, K_i_a, accel_int_clamp, default_dt) always survive
    // from `p_` — they describe integrator + lead behaviour the offline
    // design tools do NOT vary across (M, h) cells (different time
    // scale). This is the contract documented in
    // three_loop_scheduler.hpp:182-186 + q_normalised_three_loop_
    // scheduler.hpp:147-149 (identical for both schedulers — Rule #23).
    //
    // ThreeLoopAutopilotParams is a plain-old-data struct (no Eigen
    // matrices, just 6 Scalars + a Vector3 + a Scalar dt), so the
    // baseline copy + the field overrides are allocation-free.
    ThreeLoopAutopilotParams params = p_;
    // J-GS.QNORM Phase D: q-normalised takes precedence when both
    // are active (defensive — the set_schedule* mutual-exclusion
    // contract already prevents this state, but the explicit
    // `else if` documents the priority for the reader). The
    // q-normalised path is the more capable of the two (it
    // additionally exploits `q_dynamic_pa`), so promoting it to
    // first-check matches the intent of operators who installed
    // both during a swap.
    if (q_normalised_scheduling_active_) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        // params_at(mach, altitude_m, q_dynamic_pa) returns a fully-
        // formed ThreeLoopAutopilotParams with the four physical K_*
        // recovered by `k_*_star / max(q_dynamic_pa, q_floor)` and
        // moment_max in the same q-invariant convention. We copy the
        // SCHEDULED subset over `p_` so the non-scheduled fields
        // (T_a, K_i_a, accel_int_clamp, default_dt) survive
        // unchanged — same convention as the classical path below.
        const ThreeLoopAutopilotParams scheduled =
            q_normalised_scheduler_.params_at(
                air.mach, air.altitude_m, air.q_dynamic_pa);
        params.K_a        = scheduled.K_a;
        params.K_q        = scheduled.K_q;
        params.K_d        = scheduled.K_d;
        params.K_roll     = scheduled.K_roll;
        params.moment_max = scheduled.moment_max;
    } else if (scheduling_active_) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        // params_at() returns a default-constructed
        // ThreeLoopAutopilotParams with the SCHEDULED scalar gains +
        // moment_max populated; we copy ONLY those fields back into
        // our combined struct so the non-scheduled fields from `p_`
        // survive (lead time constant, integrator gain, anti-windup
        // bound, default_dt). This is the contract documented in
        // three_loop_scheduler.hpp:182-186.
        const ThreeLoopAutopilotParams scheduled =
            scheduler_.params_at(air.mach, air.altitude_m);
        params.K_a        = scheduled.K_a;
        params.K_q        = scheduled.K_q;
        params.K_d        = scheduled.K_d;
        params.K_roll     = scheduled.K_roll;
        params.moment_max = scheduled.moment_max;
    }

    // J-GNC-GAINTRACE — cache the 4 scheduled gains ACTUALLY applied this tick
    // ([K_a, K_q, K_d, K_roll]) so `diagnostics_snapshot()` publishes the live
    // gain time-history. Pure observation — never alters control (Rule #20).
    last_gains_[0] = params.K_a;
    last_gains_[1] = params.K_q;
    last_gains_[2] = params.K_d;
    last_gains_[3] = params.K_roll;

    // ── 0. dt bookkeeping ───────────────────────────────────────────
    Scalar dt = params.default_dt;
    if (last_t_.has_value()) {
        const Scalar candidate = nav.t - *last_t_;
        if (std::isfinite(candidate) && candidate > 0) {
            dt = candidate;
        }
    }
    last_t_ = nav.t;

    // ── 1. Build acceleration command in body frame ─────────────────
    Vector3 accel_cmd_body = Vector3::Zero();
    if (cmd.has_accel_cmd) {
        const Vector4 q = nav.quat;
        Eigen::Matrix<Scalar, 3, 3> R_body_to_ned;
        if (!quaternion_to_rotation_matrix_noexcept(q, R_body_to_ned)) {
            // Degenerate quat — preserve the legacy identity fallback without
            // exceptions so ARM STRICT can build this flight_optional path.
            R_body_to_ned.setIdentity();
        }
        // Body = R^T · NED.
        accel_cmd_body = R_body_to_ned.transpose() * Vector3(cmd.accel_cmd_ned);
    }

    // ── 1b. q̄-scheduled command saturation (M130 Acc_sat, Rule #104) ─
    // Cap the lateral acceleration COMMAND to what the airframe can deliver at
    // the current dynamic pressure: Acc_sat = coeff · q̄ (floored). Without
    // this, a fixed PN command (e.g. 2 g) at low q̄ (apogee, Mach 0.3) is far
    // beyond the achievable a_max ≈ q̄·S·CN_max/m, so the loop over-commands,
    // drives the vehicle past departure α and tumbles. Off by default (coeff=0
    // ⇒ bit-exact legacy, Rule #20); catalog-derived per airframe (Rule #37).
    if (params.accel_authority_qbar_coeff > Scalar{0}) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        Scalar acc_sat = params.accel_authority_qbar_coeff * air.q_dynamic_pa;
        if (!(acc_sat > params.accel_authority_floor_mps2)) {
            acc_sat = params.accel_authority_floor_mps2;
        }
        accel_cmd_body(1) = clamp(accel_cmd_body(1), acc_sat);
        accel_cmd_body(2) = clamp(accel_cmd_body(2), acc_sat);
    }

    // ── 2. Acceleration error (only lateral components matter) ──────
    Vector3 accel_meas_body = Vector3::Zero();
    if (nav.has_accel_body) {
        accel_meas_body = Vector3(nav.accel_body);
    }

    Vector3 accel_err = accel_cmd_body - accel_meas_body;
    // X-axis (longitudinal / forward) is *not* regulated by this
    // autopilot — that is propulsion's job.  Zero it explicitly so
    // the integrator and lead terms are not polluted.
    accel_err(0) = 0;

    // ── 3. Acceleration loop: integrator + lead ─────────────────────
    //
    // J-GS.1.6: integrator gain (K_i_a), lead time constant (T_a),
    // and anti-windup bound (accel_int_clamp) come from `params` —
    // for the static path that is identical to `p_` (bit-exact
    // backward compat), for the scheduled path the scheduler does
    // NOT override these fields (see params_at() contract in
    // three_loop_scheduler.hpp), so the static p_ values bleed
    // through unchanged via the copy in step 0a.
    if (params.K_i_a != Scalar{0}) {
        accel_int_ += accel_err * dt;
        // Anti-windup: clamp per axis (Y, Z).
        accel_int_(1) = clamp(accel_int_(1), params.accel_int_clamp);
        accel_int_(2) = clamp(accel_int_(2), params.accel_int_clamp);
    }

    Vector3 accel_lead = Vector3::Zero();
    if (params.T_a > Scalar{0} && dt > Scalar{0}) {
        accel_lead = (accel_err - last_accel_err_) / dt;
    }
    last_accel_err_ = accel_err;

    // q_cmd is the body-rate demand: K_a·a_err + K_i·∫a_err + K_a·T_a·da_err/dt
    // (Garnell §7.4). SKID-TO-TURN AXIS MAP: a body-Z (vertical) acceleration
    // is produced by PITCH (rotation about body-Y, via α → CN); a body-Y
    // (lateral) acceleration by YAW (rotation about body-Z, via β → CY).
    // Channel signs are ASYMMETRIC because the body-frame axes have
    // opposite polarity relative to their rotation axes:
    //   * pitch: −Z_body accel (upward loft) requires +ω_y (nose up →
    //     α>0 → lift up) → LEADING MINUS on the pitch expression.
    //   * yaw:  −Y_body accel (leftward push)  requires −ω_z (nose left →
    //     β>0 → aero side force pushes body left) → NO LEADING MINUS.
    // Using leading minus on both (the pre-fix baseline) inverted the yaw
    // command and produced a persistent lateral drift on straight-ahead
    // engagements (Qabthah1: 884m east miss @ 3270m → 107m after fix).
    Vector3 q_cmd_unsat = Vector3::Zero();
    q_cmd_unsat(1) = -(params.K_a   * accel_err(2)             // pitch ← body-Z error
                     + params.K_i_a * accel_int_(2)
                     + params.K_a   * params.T_a * accel_lead(2));
    q_cmd_unsat(2) =  (params.K_a   * accel_err(1)             // yaw ← body-Y error
                     + params.K_i_a * accel_int_(1)
                     + params.K_a   * params.T_a * accel_lead(1));
    Vector3 q_cmd = q_cmd_unsat;

    // ── 3b. Rate-command limiter (Rule #104 root-cause fix) ─────────
    // Bound the rate demand to a physically-achievable body rate BEFORE the
    // rate loop. An unbounded q_cmd (K_a·accel_err ≈ 18 rad/s at low q̄)
    // pins the moment at moment_max and drives a growing bang-bang limit-
    // cycle → departure. Clamping here de-saturates the rate loop so a step
    // accel command produces a bounded rate ramp instead of an impossible
    // instantaneous demand (mirrors PIDCascadeParams::omega_cmd_max). Roll
    // (index 0) is a pure damper, no command to limit.
    if (params.q_cmd_max > Scalar{0}) {
        q_cmd(1) = clamp(q_cmd(1), params.q_cmd_max);
        q_cmd(2) = clamp(q_cmd(2), params.q_cmd_max);
    }

    // ── 4. Rate (middle) + Damping (inner) loops ────────────────────
    const Vector3 omega(nav.omega_body);
    Vector3 moment_unsat;
    moment_unsat(0) = -params.K_roll * omega(0);                                  // roll damper
    moment_unsat(1) = params.K_q * (q_cmd(1) - omega(1)) - params.K_d * omega(1); // pitch
    moment_unsat(2) = params.K_q * (q_cmd(2) - omega(2)) - params.K_d * omega(2); // yaw
    Vector3 moment = moment_unsat;

    // ── 5. Saturation per axis ──────────────────────────────────────
    bool saturated = false;
    for (int i = 0; i < 3; ++i) {
        const Scalar lim = params.moment_max(i);
        if (moment(i) >  lim) { moment(i) =  lim; saturated = true; }
        if (moment(i) < -lim) { moment(i) = -lim; saturated = true; }
    }

    // ── 5b. Actuator-aware back-calculation for the accel integrator ──
    //
    // The pre-fix controller only hard-clamped accel_int_. When K_i_a was
    // enabled, q_cmd or moment saturation could therefore keep integrating a
    // physically unrealizable demand until that state clamp was reached. Feed
    // the REALIZED outer-loop command back into the shared anti-windup helper:
    //
    //   I += dt*e                         (already applied in step 3)
    //   I += dt*(-Kaw*(u_unsat-u_real))   (the correction below)
    //
    // For K_a>0, choose the standard tracking time T_t=T_i=K_a/K_i, hence
    // K_aw=1/(T_t*K_i)=1/K_a. An integral-only outer loop (K_a=0) uses one
    // sample as T_t, which projects its integrator contribution onto the
    // realizable command in that tick. No new operator knob is introduced.
    // When neither limiter is active,
    // u_unsat==u_real and the guarded correction is bit-identically absent.
    //
    // q_real is recovered by algebraically inverting the rate-loop moment law
    // after the final moment clamp. If K_q is zero/degenerate, q_cmd after its
    // own limiter remains the best realizable command and the state clamp stays
    // as the final safety bound. Fixed-size scalars only: no hot-path allocation
    // (Rule #26).
    constexpr Scalar kGainEpsilon = 1e-12;
    if (params.K_i_a > kGainEpsilon && params.K_a >= Scalar{0} &&
        std::isfinite(dt) && dt > Scalar{0}) {
        const bool pitch_q_limited = q_cmd(1) != q_cmd_unsat(1);
        const bool yaw_q_limited = q_cmd(2) != q_cmd_unsat(2);
        const bool pitch_moment_limited = moment(1) != moment_unsat(1);
        const bool yaw_moment_limited = moment(2) != moment_unsat(2);

        Scalar q_pitch_real = q_cmd(1);
        Scalar q_yaw_real = q_cmd(2);
        if (std::abs(params.K_q) > kGainEpsilon && pitch_moment_limited) {
            q_pitch_real =
                (moment(1) + (params.K_q + params.K_d) * omega(1)) / params.K_q;
        }
        if (std::abs(params.K_q) > kGainEpsilon && yaw_moment_limited) {
            q_yaw_real =
                (moment(2) + (params.K_q + params.K_d) * omega(2)) / params.K_q;
        }

        const Scalar tracking_time_s =
            params.K_a > kGainEpsilon ? params.K_a / params.K_i_a : dt;
        const Scalar kaw =
            Scalar{1} / (tracking_time_s * params.K_i_a);
        const Scalar pitch_outer_unsat = -q_cmd_unsat(1);
        const Scalar pitch_outer_real = -q_pitch_real;
        const Scalar yaw_outer_unsat = q_cmd_unsat(2);
        const Scalar yaw_outer_real = q_yaw_real;
        if (pitch_q_limited || pitch_moment_limited) {
            apply_back_calc(accel_int_(2), Scalar{0}, pitch_outer_unsat,
                            pitch_outer_real, kaw, dt);
        }
        if (yaw_q_limited || yaw_moment_limited) {
            apply_back_calc(accel_int_(1), Scalar{0}, yaw_outer_unsat,
                            yaw_outer_real, kaw, dt);
        }
        accel_int_(1) = clamp(accel_int_(1), params.accel_int_clamp);
        accel_int_(2) = clamp(accel_int_(2), params.accel_int_clamp);
    }

    ControlCmd out;
    out.moment_body = moment;
    out.force_body  = Vector3::Zero();
    out.saturated   = saturated;
    return out;
}

}  // namespace jihad::gnc
