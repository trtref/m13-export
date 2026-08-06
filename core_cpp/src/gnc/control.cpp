/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/control.cpp — Implementation of inner-loop controllers.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): Inner-loop control helpers (rate limiters,
// quaternion-error projection, …) are dependencies of every active
// autopilot regardless of the selected outer-loop strategy.

#include "jihad/gnc/control.hpp"

#include "jihad/gnc/body_axis_convention.hpp"
#include "jihad/gnc/allocation.hpp"    // J-CTRL-ALT-HOLD — inverse_mix / FinLayout
#include "jihad/gnc/scheduler_air_data.hpp"  // J-R-CTRL-1-WIRE-pid-cascade — (mach, alt) helper
#include "jihad/gnc/scheduler_stash.hpp"  // J-R-CTRL-1 (Rule #46) — stash-and-warn helper
#include "jihad/math/quaternion.hpp"   // J-ALPHA-AUTH — quaternion_to_rotation_matrix (α/β)

#include "jihad/common/assert.hpp"
#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

namespace {

constexpr Scalar kAccelOuterMinSpeedMps = Scalar{1.0};

// Convert a guidance specific-force command into the kinematic body-rate
// command that rotates the ground-velocity vector. Guidance adds an upward
// specific-force term to cancel gravity; using that force vector directly as
// a nose-pointing quaternion (the former implementation) therefore commanded
// a permanent attitude error even on a straight, zero-LOS-rate trajectory.
//
// The trajectory curvature is set by TOTAL inertial acceleration:
//   omega_ned = v_ned x (a_specific_ned + g_ned) / |v_ned|^2
// Adding g back removes guidance's gravity compensation before deriving the
// turn rate. The cross product rejects tangential acceleration automatically.
// Roll is intentionally zeroed because the skid-to-turn PID owns only the two
// lateral curvature channels through this bridge.
[[nodiscard]] Vector3 accel_specific_to_body_rate(
    const NavState& nav, const Vector3& accel_specific_ned) {
    JIHAD_ASSERT(nav.vel_ned.allFinite());
    JIHAD_ASSERT(accel_specific_ned.allFinite());
    JIHAD_ASSERT(nav.quat.allFinite());

    const Vector3 velocity_ned(nav.vel_ned);
    const Scalar speed_sq_m2ps2 = velocity_ned.squaredNorm();
    const Scalar speed_floor_sq_m2ps2 =
        kAccelOuterMinSpeedMps * kAccelOuterMinSpeedMps;
    if (!std::isfinite(speed_sq_m2ps2) ||
        speed_sq_m2ps2 < speed_floor_sq_m2ps2) {
        return Vector3::Zero();
    }

    const Scalar quat_norm = nav.quat.norm();
    if (!std::isfinite(quat_norm) || quat_norm < Scalar{1e-9}) {
        return Vector3::Zero();
    }

    const Vector3 gravity_ned(Scalar{0}, Scalar{0}, constants::G0);
    const Vector3 inertial_accel_ned = accel_specific_ned + gravity_ned;
    const Vector3 omega_ned =
        velocity_ned.cross(inertial_accel_ned) / speed_sq_m2ps2;
    if (!omega_ned.allFinite()) {
        return Vector3::Zero();
    }

    const Matrix3 body_to_ned =
        jihad::math::quaternion_to_rotation_matrix(nav.quat / quat_norm);
    Vector3 omega_body = body_to_ned.transpose() * omega_ned;
    if (!omega_body.allFinite()) {
        return Vector3::Zero();
    }
    omega_body(0) = Scalar{0};
    return omega_body;
}

}  // namespace

// @req SR-GUI-REF-CONTRACT-001
GuidanceOutputDomain select_autopilot_guidance_input_domain(
    const AutopilotGuidanceInputContract& controller_contract,
    GuidanceOutputDomain guidance_domains,
    GuidanceOutputComposition guidance_composition,
    GuidanceOutputDomain available_domains) {
    if (!autopilot_guidance_input_contract_is_valid(controller_contract)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Autopilot exposed an invalid guidance-input contract"));
    }
    if (!guidance_output_composition_matches_domains(guidance_domains,
                                                     guidance_composition) ||
        !guidance_output_domain_is_valid(available_domains) ||
        !guidance_output_domain_is_subset(available_domains,
                                          guidance_domains)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Guidance exposed invalid output domains/composition to autopilot"));
    }

    if (guidance_composition == GuidanceOutputComposition::None) {
        return GuidanceOutputDomain::Dynamic;
    }
    if (available_domains == GuidanceOutputDomain::Dynamic) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Autopilot selection requires a present guidance command"));
    }

    if (guidance_composition == GuidanceOutputComposition::Single) {
        if (available_domains != guidance_domains ||
            !guidance_output_domain_is_subset(
                guidance_domains, controller_contract.accepted_domains)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Autopilot cannot consume the guidance output domain"));
        }
        return guidance_domains;
    }

    if (guidance_composition == GuidanceOutputComposition::Alternatives) {
        for (std::size_t i = 0u;
             i < static_cast<std::size_t>(
                     controller_contract.alternative_priority_count);
             ++i) {
            const GuidanceOutputDomain candidate =
                controller_contract.alternative_priority[i];
            if (guidance_output_domain_contains(guidance_domains, candidate) &&
                guidance_output_domain_contains(available_domains, candidate)) {
                return candidate;
            }
        }
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Autopilot cannot select any offered guidance alternative"));
    }

    if (guidance_composition == GuidanceOutputComposition::Compound &&
        controller_contract.accepted_compound_domains == guidance_domains &&
        available_domains == guidance_domains) {
        return guidance_domains;
    }
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "Autopilot cannot consume the compound guidance command"));
}

// ===========================================================================
// quat_error_axis — small-angle rotation vector (body frame)
// ===========================================================================
Vector3 quat_error_axis(const Vector4& q_cmd, const Vector4& q_meas) {
    Vector4 qm = q_meas;
    Vector4 qc = q_cmd;
    // Rule #12 NaN-safe gate: norm() on a vector containing NaN returns NaN,
    // and `NaN < 1e-9` evaluates to false in IEEE 754, which would let NaN
    // propagate into qm /= nm, the Hamilton product, and ultimately into
    // the body-frame moment command. We reject non-finite quaternions by
    // returning Vector3::Zero() — the same "no attitude error" surface as
    // a degenerate (zero-norm) input, which downstream controllers
    // (PID/LQR/LMPC/H∞/SMC/NMPC) already treat as a safe no-op.
    if (!qm.allFinite() || !qc.allFinite()) return Vector3::Zero();
    const Scalar nm = qm.norm();
    const Scalar nc = qc.norm();
    if (nm < 1e-9 || nc < 1e-9) return Vector3::Zero();
    qm /= nm;
    qc /= nc;

    // q_meas conjugate (scalar-first)
    Vector4 qm_c(qm(0), -qm(1), -qm(2), -qm(3));

    // Hamilton product q_cmd * qm_c (scalar-first convention).
    const Scalar w0 = qc(0), x0 = qc(1), y0 = qc(2), z0 = qc(3);
    const Scalar w1 = qm_c(0), x1 = qm_c(1), y1 = qm_c(2), z1 = qm_c(3);
    const Scalar qe_w = w0 * w1 - x0 * x1 - y0 * y1 - z0 * z1;
    const Scalar qe_x = w0 * x1 + x0 * w1 + y0 * z1 - z0 * y1;
    const Scalar qe_y = w0 * y1 - x0 * z1 + y0 * w1 + z0 * x1;
    const Scalar qe_z = w0 * z1 + x0 * y1 - y0 * x1 + z0 * w1;

    const Scalar sign = (qe_w >= 0.0) ? 1.0 : -1.0;
    return Vector3(2.0 * sign * qe_x, 2.0 * sign * qe_y, 2.0 * sign * qe_z);
}

// ===========================================================================
// PIDCascadeAutopilot
// ===========================================================================
PIDCascadeAutopilot::PIDCascadeAutopilot(PIDCascadeParams params)
    : p_(std::move(params)) {
    // J-GNC-GAINTRACE — seed the gain-trace cache from the static params so a
    // diagnostics_snapshot taken before the first compute() reports the
    // configured gains rather than the struct defaults.
    last_gain_set_.Kp_rate_pitch = p_.Kp_rate_pitch;
    last_gain_set_.Ki_rate_pitch = p_.Ki_rate_pitch;
    last_gain_set_.Kd_rate_pitch = p_.Kd_rate_pitch;
    last_gain_set_.Kp_rate_yaw   = p_.Kp_rate_yaw;
    last_gain_set_.Ki_rate_yaw   = p_.Ki_rate_yaw;
    last_gain_set_.Kd_rate_yaw   = p_.Kd_rate_yaw;
    last_gain_set_.Kp_rate_roll  = p_.Kp_rate_roll;
    last_gain_set_.Ki_rate_roll  = p_.Ki_rate_roll;
    last_gain_set_.Kd_rate_roll  = p_.Kd_rate_roll;
    last_gain_set_.K_att_pitch   = p_.K_att_pitch;
    last_gain_set_.K_att_yaw     = p_.K_att_yaw;
    last_gain_set_.K_att_roll    = p_.K_att_roll;
}

void PIDCascadeAutopilot::reset() {
    omega_int_.setZero();
    last_omega_err_.setZero();
    omega_filt_.setZero();
    last_t_.reset();
    last_moment_.setZero();
    last_quat_cmd_.reset();
    att_int_.setZero();  // J-R7.10.2-INTEGRAL-ARCH-UNIFIED
    alt_hold_state_.reset();  // J-CTRL-ALT-HOLD
}

// J-R-CTRL-1 (Rule #46) — declared_but_scalar stash. The legacy abstract
// `IGainScheduler` path still warns + stashes for diagnostic visibility
// when an UNKNOWN scheduler type is installed (e.g. test stubs, future
// scheduler families), but `compute()` consults the live `scheduler_`
// (added in J-R-CTRL-1-WIRE-pid-cascade) — written by the per-family
// overload `set_schedule(PidCascadeScheduler2D)` below.
void PIDCascadeAutopilot::set_schedule(const IGainScheduler& schedule) noexcept {
    const int anchors = schedule.anchor_count();
    if (anchors > 0) {
        // First non-empty install on this instance — warn once.
        if (!stash_warning_emitted_) {
            scheduler_stash::emit_stash_warning(name(), schedule);
            stash_warning_emitted_ = true;
        }
        stash_kind_ = schedule.kind();
        stash_anchor_count_ = anchors;
    } else {
        // The "disable" idiom — clear the stash without warning. Mirror
        // of LqrController::set_schedule(LqrScheduler2D{}) semantics.
        stash_kind_ = "";
        stash_anchor_count_ = 0;
    }
}

// J-R-CTRL-1-WIRE-pid-cascade (2026-06-03) — per-family overload that
// replaces the stash slot with a live scheduler. `compute()` queries
// `scheduler_.gain_at(mach, altitude_m)` each tick when `scheduling_
// active() == true`, otherwise falls through to the static `p_` gains
// bit-exact (Rule #20). Mirror of `LqrController::set_schedule(
// LqrScheduler2D)`.
//
// Calling with an empty PidCascadeScheduler2D{} clears the live
// scheduler (anchor_count() == 0) — the "disable" idiom — and reverts
// compute() to the static `p_` path. No warning emitted on disable
// (mirrors LQR behaviour).
void PIDCascadeAutopilot::set_schedule(
    PidCascadeScheduler2D scheduler) noexcept {
    scheduler_ = std::move(scheduler);
}

ControlCmd PIDCascadeAutopilot::compute(const NavState& nav,
                                         const GuidanceCmd& cmd,
                                         int flight_phase) {
    // Explicit schedule owns the control source exclusively. Static policy
    // fields must not leak into scheduled execution merely because they are
    // present in the same catalog/controller parameter object.
    const bool schedule_active = scheduling_active();

    // ── J-CTRL-ALT-HOLD (2026-07-10, Rule #105) — control-layer altitude PID ──
    // When a pure-guidance law hands down a target altitude (has_alt_setpoint)
    // AND this catalog opted into the direct-fin altitude autopilot
    // (alt_hold_kp_per_qbar > 0 + alt_hold_direct_fin_output), close the M130
    // single-loop altitude PID HERE and emit the fin deflection directly — the
    // runner bypasses the allocator (ControlCmd.fin_cmd_direct). This is the
    // exact BoostAltHoldGuidance direct-fin behaviour relocated from guidance
    // to control via the shared helper (altitude_hold_pid.hpp), so a migrated
    // catalog keeps its closed-loop numbers. Runs whenever guidance is active
    // (mode != Standby) to mirror the guidance-side timing; it is NOT subject
    // to the flight_phase<=2 moment gate below because a direct-fin autopilot
    // owns the fins outright (same as the guidance path it replaces). Gate
    // defaults off (kp==0 / has_alt_setpoint false) ⇒ every existing catalog +
    // parity test bit-identical (Rule #20). The cascade-route altitude hold
    // (direct_fin_output=false → accel/attitude) is a documented follow-up.
    if (!schedule_active && cmd.mode != MissionMode::Standby &&
        cmd.has_alt_setpoint &&
        cmd.alt_setpoint_m > Scalar{0} && p_.alt_hold_kp_per_qbar > Scalar{0} &&
        p_.alt_hold_direct_fin_output) {
        // J-BOOST-ALT-HOLD-DATUM — the alt-hold loop runs in AGL. GuidanceCmd
        // carries the ground datum (launch-site MSL altitude on the long-range/
        // ECEF path, 0 on flat-NED); subtract it so alt_now and alt_setpoint_m
        // (also AGL) share the launch datum. Without this the ratio-normalised
        // error divides by the inflated MSL setpoint and collapses ~12x. The q̄
        // schedule below still reads the MSL nav.alt (true local air density).
        const Scalar alt_now = nav.alt - cmd.alt_datum_m;
        const Scalar v_mag = nav.vel_ned.norm();
        const Scalar q_pitch = body_pitch_rate_rad_s(nav.omega_body);
        // cmd.air_alt_msl_offset_m corrects the flat path's pad-relative
        // nav.alt to TRUE MSL so the q̄ schedule sees the real site air
        // density (0 on the ECEF/MSL path — see GuidanceCmd doc).
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick,
                cmd.air_alt_msl_offset_m);
        const Scalar q_kgf = alt_hold_qbar_unit(air.q_dynamic_pa);

        AltitudeHoldPidGains g;
        g.kp_per_qbar = p_.alt_hold_kp_per_qbar;
        g.ki = p_.alt_hold_ki;
        g.kd = p_.alt_hold_kd;
        g.err_norm_scale = p_.alt_hold_err_norm_scale;
        g.integral_clamp = p_.alt_hold_integral_clamp;
        g.p_term_clamp_rad = p_.alt_hold_p_term_clamp_rad;
        g.d_term_clamp_rad = p_.alt_hold_d_term_clamp_rad;
        g.k_rate_damp = p_.alt_hold_k_rate_damp;
        g.rate_filter_beta = p_.alt_hold_rate_filter_beta;
        g.cmd_limit_rad = p_.alt_hold_cmd_limit_rad;

        const Scalar u_cmd = altitude_hold_pid_compute(
            g, alt_hold_state_, nav.t, alt_now, cmd.alt_setpoint_m, v_mag,
            q_pitch, q_kgf);

        ControlCmd c;
        c.moment_body = Vector3::Zero();
        c.force_body = Vector3::Zero();
        c.fin_cmd_direct =
            inverse_mix(-u_cmd, Scalar{0}, Scalar{0}, FinLayout::X);
        c.has_fin_cmd_direct = true;
        c.saturated = false;
        last_moment_.setZero();
        return c;
    }

    if (cmd.mode == MissionMode::Standby || flight_phase <= 2) {
        reset();
        ControlCmd c;
        c.moment_body = Vector3::Zero();
        c.force_body = Vector3::Zero();
        c.saturated = false;
        return c;
    }

    // ----- Determine quaternion command -----------------------------------
    const bool accel_outer_selected =
        !cmd.has_quat_cmd && p_.use_accel_outer && cmd.has_accel_cmd;
    Vector4 quat_cmd;
    if (cmd.has_quat_cmd) {
        quat_cmd = cmd.quat_cmd;
    } else {
        quat_cmd = nav.quat;
    }
    last_quat_cmd_ = quat_cmd;

    // ----- Compute dt FIRST so the outer-loop integral has access ---------
    // (J-R7.10.2-INTEGRAL-ARCH-UNIFIED — was after the outer loop; moved up
    // to feed the attitude-error integrator. Pure-P legacy path stays bit-
    // exact because the integrator only activates when K_att_i_<axis> ≠ 0.)
    Scalar dt = 0.0;
    if (last_t_.has_value()) {
        const Scalar raw_dt = nav.t - *last_t_;
        dt = std::max(Scalar(0.0), raw_dt);
        if (dt > 0.1) dt = 0.0;  // big jump = stage separation, freeze
    }

    // J-R-CTRL-1-WIRE-pid-cascade (2026-06-03) — query the live scheduler
    // ONCE per tick when active. The branch is predictable (`scheduling_
    // active()` never changes inside compute) so the pipeline penalty is
    // one mispredict at the install boundary, not per-tick. When
    // inactive, `gains` mirrors the static `p_` members bit-exact so the
    // downstream code paths can use `gains.*` unconditionally — no
    // per-axis if/else inside the hot loop (Rule #26 RT-bounded).
    //
    // `derive_scheduler_air_data(nav)` mirrors the LQR/three-loop/H∞
    // controllers' query helper (scheduler_air_data.hpp) — same ISA
    // approximation, same NaN guard, same edge-clamp semantics. The
    // scheduler's `gain_at()` throws on NaN inputs (Rule #13 fail-loud)
    // — `derive_scheduler_air_data` clamps non-finite NavState fields
    // BEFORE the call so the only path to throw is a poisoned schedule.
    PidCascadeGainSet gains;
    if (schedule_active) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick,
                cmd.air_alt_msl_offset_m);
        gains = scheduler_.gain_at(air.mach, air.altitude_m);
    } else {
        // Static path — mirror the static `p_` members into `gains`
        // bit-exact (Rule #20). No allocation, no branch.
        gains.Kp_rate_pitch = p_.Kp_rate_pitch;
        gains.Ki_rate_pitch = p_.Ki_rate_pitch;
        gains.Kd_rate_pitch = p_.Kd_rate_pitch;
        gains.Kp_rate_yaw   = p_.Kp_rate_yaw;
        gains.Ki_rate_yaw   = p_.Ki_rate_yaw;
        gains.Kd_rate_yaw   = p_.Kd_rate_yaw;
        gains.Kp_rate_roll  = p_.Kp_rate_roll;
        gains.Ki_rate_roll  = p_.Ki_rate_roll;
        gains.Kd_rate_roll  = p_.Kd_rate_roll;
        gains.K_att_pitch   = p_.K_att_pitch;
        gains.K_att_yaw     = p_.K_att_yaw;
        gains.K_att_roll    = p_.K_att_roll;
    }

    // J-GNC-GAINTRACE — cache the gains actually applied this tick so
    // `diagnostics_snapshot()` can publish the live 12-gain time-history
    // (scheduled subset when active, static `p_` otherwise). Pure observation
    // — does not alter the control output (Rule #20 bit-exact).
    last_gain_set_ = gains;

    // ----- Alpha-hold authority context (J-ALPHA-AUTH, 2026-07-03) --------
    // Derived ONCE per tick, shared by the trim feedforward + the q̄-scaled
    // clamps. All three knobs default 0 ⇒ this block reduces to two false
    // bools and the legacy path stays bit-exact (Rule #20).
    const bool geom_valid = p_.ref_area_m2 > 0.0 && p_.ref_length_m > 0.0;
    const bool alpha_ff_active =
        !schedule_active && p_.alpha_trim_ff_gain > 0.0 && geom_valid &&
        (p_.cm_alpha_per_rad != 0.0 || p_.cn_beta_per_rad != 0.0);
    const bool qbar_int_active = !schedule_active &&
        p_.integral_authority_qbar_coeff > 0.0 && geom_valid;
    const bool qbar_mom_active = !schedule_active &&
        p_.moment_max_qbar_coeff > 0.0 && geom_valid;
    Scalar qbar_sd_nm = 0.0;   // q̄·S_ref·d_ref — aero moment scale (N·m per unit coeff)
    Scalar alpha_rad = 0.0;    // angle of attack (pitch plane)
    Scalar beta_rad = 0.0;     // sideslip (yaw plane)
    if (alpha_ff_active || qbar_int_active || qbar_mom_active) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick,
                cmd.air_alt_msl_offset_m);
        if (std::isfinite(air.q_dynamic_pa) && air.q_dynamic_pa > 0.0) {
            qbar_sd_nm = air.q_dynamic_pa * p_.ref_area_m2 * p_.ref_length_m;
        }
        if (alpha_ff_active && nav.quat.allFinite() &&
            nav.vel_ned.allFinite()) {
            // Velocity in body frame: R(q) is body→NED ⇒ v_b = Rᵀ·v_ned.
            const Matrix3 R_bn =
                jihad::math::quaternion_to_rotation_matrix(nav.quat);
            const Vector3 v_b = R_bn.transpose() * Vector3(nav.vel_ned);
            const Scalar v_mag = v_b.norm();
            if (std::isfinite(v_mag) && v_mag > Scalar(1.0)) {
                //  α = atan2(w, u): velocity below the nose ⇒ nose above
                //  velocity ⇒ α > 0. β = asin(v/V): velocity right of nose.
                alpha_rad = std::atan2(v_b(2), std::max(v_b(0), Scalar(0.1)));
                const Scalar sin_beta =
                    std::clamp(v_b(1) / v_mag, Scalar(-1.0), Scalar(1.0));
                beta_rad = std::asin(sin_beta);
                const Scalar lim = std::abs(p_.alpha_ff_limit_rad);
                alpha_rad = std::clamp(alpha_rad, -lim, lim);
                beta_rad = std::clamp(beta_rad, -lim, lim);
            }
        }
    }

    // ----- Mid loop: quaternion error → omega_cmd -------------------------
    Vector3 omega_cmd;
    if (cmd.has_omega_cmd) {
        omega_cmd = cmd.omega_cmd;
    } else if (accel_outer_selected) {
        omega_cmd = accel_specific_to_body_rate(
            nav, Vector3(cmd.accel_cmd_ned));
        omega_cmd = omega_cmd.cwiseMax(-p_.omega_cmd_max)
                             .cwiseMin(p_.omega_cmd_max);
    } else {
        const Vector3 err = quat_error_axis(quat_cmd, nav.quat);
        // J-R-CTRL-1-WIRE-pid-cascade — outer attitude proportional gains
        // come from `gains` (scheduled or static — same shape either way).
        // The integral gains `K_att_i_*` and the outer-loop tuning knobs
        // (clamp / leak / omega_cmd_max / Kaw_att_back_calc) remain on
        // `p_` because the scheduler payload covers proportional gains
        // only (integral + anti-windup are static tuning policy, NOT
        // envelope-dependent — PH2.1 design intent).
        const Vector3 K_att(gains.K_att_roll, gains.K_att_pitch, gains.K_att_yaw);
        const Vector3 K_att_i(p_.K_att_i_roll, p_.K_att_i_pitch, p_.K_att_i_yaw);

        // Outer-loop integral (J-R7.10.2-INTEGRAL-ARCH-UNIFIED). When all
        // K_att_i_<axis> = 0 (DEFAULT), att_int_ stays zero and the result
        // is bit-exact identical to the legacy P-only path.
        // @req SR-CTL-INTEGRAL-001
        const bool integral_active =
            (p_.K_att_i_roll != 0.0) || (p_.K_att_i_pitch != 0.0) ||
            (p_.K_att_i_yaw != 0.0);
        if (integral_active && dt > 0.0) {
            // Leaky integrator (J-R7.10.2-INTEGRAL-ARCH-UNIFIED). Pure
            // integrator (leak_hz=0) preserves legacy semantics for any
            // user who already enabled K_att_i. leak_hz > 0 shifts the
            // pole to -2π·leak_hz so the GM measurement stays well-
            // defined (industry convention — finite low-freq gain).
            if (p_.att_integrator_leak_hz > Scalar(0.0)) {
                const Scalar decay = std::max(
                    Scalar(0.0),
                    Scalar(1.0) - Scalar(2.0) * Scalar(kPi) *
                                  p_.att_integrator_leak_hz * dt);
                att_int_ = decay * att_int_ + err * dt;
            } else {
                att_int_ += err * dt;
            }
            att_int_ = att_int_.cwiseMax(-p_.att_integrator_clamp)
                               .cwiseMin(p_.att_integrator_clamp);
        }

        omega_cmd = K_att.cwiseProduct(err) + K_att_i.cwiseProduct(att_int_);
        const Vector3 omega_cmd_unsat = omega_cmd;
        omega_cmd = omega_cmd.cwiseMax(-p_.omega_cmd_max).cwiseMin(p_.omega_cmd_max);

        // Anti-windup on the att_int_ when omega_cmd saturates (back-calc).
        // Only active when integral is on AND Kaw_att_back_calc != 0.
        if (integral_active && dt > 0.0) {
            for (int i = 0; i < 3; ++i) {
                if (omega_cmd(i) != omega_cmd_unsat(i)) {
                    const Scalar kaw = p_.Kaw_att_back_calc(i);
                    const Scalar ki = (i == 0) ? p_.K_att_i_roll
                                                 : (i == 1) ? p_.K_att_i_pitch
                                                              : p_.K_att_i_yaw;
                    if (kaw != 0.0 && std::abs(ki) > 1e-12) {
                        att_int_(i) +=
                            kaw * (omega_cmd(i) - omega_cmd_unsat(i)) * dt / ki;
                    } else {
                        // Legacy rollback — undo the integrator increment.
                        att_int_(i) -= err(i) * dt;
                    }
                }
            }
        }
    }

    const Vector3 omega_meas = nav.omega_body;
    if (schedule_active) {
        // Schedule is the sole source in this mode: do not execute either
        // legacy alpha or cutoff-frequency filters authored under Static.
        omega_filt_ = omega_meas;
    } else if (!last_t_.has_value()) {
        omega_filt_ = omega_meas;
    } else if (p_.omega_lpf_cutoff_hz > 0.0) {
        // Zarchan Ch.1 dt-aware fading-memory gain: G = 1 - exp(-2*pi*fc*dt).
        // The filter time constant stays invariant to the control tick rate.
        // dt == 0 (stage-separation freeze or no time progress) => G = 0 =>
        // the filter holds its state (no spurious rate-dependent smoothing).
        Scalar a = 0.0;
        if (dt > 0.0) {
            const Scalar omega_c = 2.0 * kPi * p_.omega_lpf_cutoff_hz;
            a = 1.0 - std::exp(-omega_c * dt);
        }
        omega_filt_ = a * omega_meas + (1.0 - a) * omega_filt_;
    } else {
        // Legacy fixed-alpha path (bit-exact parity; effective tau drifts with
        // tick rate — see omega_lpf_cutoff_hz for the dt-aware alternative).
        const Scalar a = p_.omega_lpf_alpha;
        omega_filt_ = a * omega_meas + (1.0 - a) * omega_filt_;
    }

    const Vector3 e = omega_cmd - omega_filt_;

    // Effective integrator clamp — q̄-scaled integral authority on pitch/yaw
    // when active (J-ALPHA-AUTH knob 2: clamp = c_i·q̄·S·d / Ki so the integral
    // MOMENT term may reach c_i·(q̄·S·d) N·m — the M130 ±5.5·q̄ pattern).
    // Roll always keeps the static clamp (no weathercock on roll).
    Vector3 eff_int_clamp = p_.integrator_clamp;
    if (qbar_int_active && qbar_sd_nm > 0.0) {
        const Scalar authority_nm =
            p_.integral_authority_qbar_coeff * qbar_sd_nm;
        const Scalar ki_p = std::max(std::abs(gains.Ki_rate_pitch), Scalar(1e-9));
        const Scalar ki_y = std::max(std::abs(gains.Ki_rate_yaw), Scalar(1e-9));
        eff_int_clamp(1) = std::max(eff_int_clamp(1), authority_nm / ki_p);
        eff_int_clamp(2) = std::max(eff_int_clamp(2), authority_nm / ki_y);
    }

    // Integrator (anti-windup clamp) — only on forward time progress.
    if (dt > 0.0) {
        omega_int_ += e * dt;
        omega_int_ = omega_int_.cwiseMax(-eff_int_clamp)
                                .cwiseMin(eff_int_clamp);
    }

    // Derivative (raw on error)
    Vector3 de = Vector3::Zero();
    if (dt > 1e-6) {
        de = (e - last_omega_err_) / dt;
    }
    last_omega_err_ = e;

    // J-R-CTRL-1-WIRE-pid-cascade — inner-loop rate PID gains come from
    // `gains` (scheduled or static — same shape). The integrator state
    // `omega_int_` carries the per-tick history; only the gains change.
    const Vector3 Kp(gains.Kp_rate_roll, gains.Kp_rate_pitch, gains.Kp_rate_yaw);
    const Vector3 Ki(gains.Ki_rate_roll, gains.Ki_rate_pitch, gains.Ki_rate_yaw);
    const Vector3 Kd(gains.Kd_rate_roll, gains.Kd_rate_pitch, gains.Kd_rate_yaw);

    Vector3 moment = Kp.cwiseProduct(e) + Ki.cwiseProduct(omega_int_) +
                     Kd.cwiseProduct(de);

    // Trim feedforward (J-ALPHA-AUTH knob 1) — cancel k_ff of the
    // weathercock stiffness so the feedback loop only shapes the residual:
    //   M_ff_pitch = −k_ff·q̄Sd·Cm_α·α   (Cm_α<0 stable ⇒ M_ff>0 for α>0)
    //   M_ff_yaw   = −k_ff·q̄Sd·Cn_β·β   (Cn_β>0 stable ⇒ M_ff<0 for β>0)
    // Added BEFORE the output clamp so saturation accounting sees it.
    if (alpha_ff_active && qbar_sd_nm > 0.0) {
        moment(1) += -p_.alpha_trim_ff_gain * qbar_sd_nm *
                     p_.cm_alpha_per_rad * alpha_rad;
        moment(2) += -p_.alpha_trim_ff_gain * qbar_sd_nm *
                     p_.cn_beta_per_rad * beta_rad;
    }

    // Effective output clamp — q̄-aware pitch/yaw authority when active
    // (J-ALPHA-AUTH knob 3: max(static, c_m·q̄·S·d) — never below the
    // static tuning, so low-q̄ behaviour is unchanged).
    Vector3 eff_moment_max = p_.moment_max;
    if (qbar_mom_active && qbar_sd_nm > 0.0) {
        const Scalar authority_nm = p_.moment_max_qbar_coeff * qbar_sd_nm;
        eff_moment_max(1) = std::max(eff_moment_max(1), authority_nm);
        eff_moment_max(2) = std::max(eff_moment_max(2), authority_nm);
    }
    Vector3 moment_clipped =
        moment.cwiseMax(-eff_moment_max).cwiseMin(eff_moment_max);

    bool saturated = false;
    // Anti-windup: when any per-axis Kaw_back_calc != 0, use back-calculation
    // (smoother, recovers proportionally).  Otherwise fall through to the
    // legacy conditional-integration rollback (preserves parity with the
    // existing 268 parity tests when Kaw_back_calc is left at zero).
    // @req SR-FDI-006
    const bool use_back_calc =
        (p_.Kaw_back_calc(0) != 0.0) || (p_.Kaw_back_calc(1) != 0.0) ||
        (p_.Kaw_back_calc(2) != 0.0);
    for (int i = 0; i < 3; ++i) {
        if (moment_clipped(i) != moment(i)) {
            saturated = true;
            if (dt > 0.0) {
                if (use_back_calc) {
                    // Back-calculation: pull integrator toward the saturated
                    // output by Kaw·(u_sat - u_unsat)·dt.  Note: Ki·omega_int
                    // is the integrator's contribution to the moment, so
                    // dividing by Ki keeps the units self-consistent and
                    // makes Kaw a pure 1/τ rate.
                    // J-R-CTRL-1-WIRE-pid-cascade — Ki comes from `gains`
                    // (scheduled or static) so the back-calc stays
                    // consistent with the moment computation above.
                    const Scalar ki = (i == 0) ? gains.Ki_rate_roll
                                                : (i == 1) ? gains.Ki_rate_pitch
                                                            : gains.Ki_rate_yaw;
                    if (std::abs(ki) > 1e-12) {
                        const Scalar correction =
                            p_.Kaw_back_calc(i) *
                            (moment_clipped(i) - moment(i)) * dt / ki;
                        omega_int_(i) += correction;
                    }
                } else {
                    // Legacy rollback — undo the integrator increment that
                    // pushed us into saturation.
                    omega_int_(i) -= e(i) * dt;
                }
            }
        }
    }

    if (!last_t_.has_value() || nav.t > *last_t_) {
        last_t_ = nav.t;
    }
    last_moment_ = moment_clipped;

    ControlCmd c;
    c.moment_body = moment_clipped;
    c.force_body = Vector3::Zero();
    c.saturated = saturated;
    return c;
}

AutopilotGuidanceInputContract
PIDCascadeAutopilot::guidance_input_contract(int) const noexcept {
    AutopilotGuidanceInputContract contract;
    const auto append = [&contract](GuidanceOutputDomain domain) {
        contract.accepted_domains = contract.accepted_domains | domain;
        contract.alternative_priority[contract.alternative_priority_count++] =
            domain;
    };

    // The altitude-setpoint channel is executable only for the implemented
    // direct-fin altitude loop. A live gain schedule deliberately disables
    // that static-policy branch, so the runtime contract mirrors compute().
    if (!scheduling_active() && p_.alt_hold_kp_per_qbar > Scalar{0} &&
        p_.alt_hold_direct_fin_output) {
        append(GuidanceOutputDomain::AltitudeSetpoint);
    }
    append(GuidanceOutputDomain::AttitudeQuaternion);
    if (p_.use_accel_outer) {
        append(GuidanceOutputDomain::AccelerationNed);
    }
    return contract;
}

// ===========================================================================
// PhaseDrivenAutopilot
// ===========================================================================
PhaseDrivenAutopilot::PhaseDrivenAutopilot(
    std::vector<AutopilotPhaseRange> schedule,
    std::shared_ptr<AutopilotBackend> fallback,
    std::optional<Scalar> transition_rate_limit)
    : schedule_(std::move(schedule)),
      fallback_(std::move(fallback)),
      transition_rate_limit_(transition_rate_limit) {
    if (schedule_.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("PhaseDrivenAutopilot: schedule cannot be empty"));
    }
    if (!fallback_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("PhaseDrivenAutopilot: fallback cannot be null"));
    }
}

void PhaseDrivenAutopilot::reset() {
    last_moment_.reset();
    last_active_name_.clear();
    transition_blending_ = false;
    last_active_backend_ = nullptr;
    for (auto& r : schedule_) r.backend->reset();
    fallback_->reset();
}

AutopilotBackend& PhaseDrivenAutopilot::select(int flight_phase) {
    for (auto& r : schedule_) {
        if (flight_phase >= r.low && flight_phase <= r.high) return *r.backend;
    }
    return *fallback_;
}

const AutopilotBackend& PhaseDrivenAutopilot::select(int flight_phase) const {
    for (const auto& r : schedule_) {
        if (flight_phase >= r.low && flight_phase <= r.high) return *r.backend;
    }
    return *fallback_;
}

AutopilotGuidanceInputContract PhaseDrivenAutopilot::guidance_input_contract(
    int flight_phase) const noexcept {
    return select(flight_phase).guidance_input_contract(flight_phase);
}

ControlCmd PhaseDrivenAutopilot::compute(const NavState& nav,
                                          const GuidanceCmd& cmd,
                                          int flight_phase) {
    AutopilotBackend& ap = select(flight_phase);
    last_active_backend_ = &ap;
    ControlCmd out = ap.compute(nav, cmd, flight_phase);

    // Backend-handoff slew limiter (multi-tick). The pre-fix version clamped
    // ONLY on the tick the backend name changed, so the full moment step
    // landed unlimited one tick later. The blend now LATCHES at the switch
    // and keeps clamping until the new backend's moment is within the limit.
    if (transition_rate_limit_.has_value() && *transition_rate_limit_ > 0.0 &&
        last_moment_.has_value()) {
        if (!last_active_name_.empty() && ap.name() != last_active_name_) {
            transition_blending_ = true;
        }
        if (transition_blending_) {
            Vector3 delta = out.moment_body - *last_moment_;
            const Scalar d_mag = delta.norm();
            if (d_mag > *transition_rate_limit_) {
                delta *= *transition_rate_limit_ / d_mag;
                out.moment_body = *last_moment_ + delta;
            } else {
                transition_blending_ = false;  // converged — hand over fully
            }
        }
    }

    last_moment_ = out.moment_body;
    last_active_name_ = ap.name();
    return out;
}

AutopilotDiagnostics PhaseDrivenAutopilot::diagnostics_snapshot() const noexcept {
    if (last_active_backend_ != nullptr) {
        return last_active_backend_->diagnostics_snapshot();
    }
    if (fallback_) {
        return fallback_->diagnostics_snapshot();
    }
    return {};
}

}  // namespace jihad::gnc
