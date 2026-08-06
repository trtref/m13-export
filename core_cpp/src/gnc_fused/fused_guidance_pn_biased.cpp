/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_pn_biased.cpp — FRG terminal vertical
// biased-path law plus independently selectable horizontal law. See the header.

#include "jihad/gnc_fused/fused_guidance_pn_biased.hpp"

#include "jihad/math/quaternion.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::gnc_fused {

namespace {
constexpr jihad::Scalar kG = 9.80665;                 // m/s²
constexpr jihad::Scalar kDeg2Rad = 0.017453292519943295;
constexpr jihad::Scalar kEps = 1e-6;

jihad::Scalar clampv(jihad::Scalar x, jihad::Scalar lim) noexcept {
    if (x > lim) return lim;
    if (x < -lim) return -lim;
    return x;
}
}  // namespace

FrgGuidanceCmd frg_pn_biased_stage(
    const FrgTerminalConfig& cfg, FrgPnBiasedState& st,
    const jihad::gnc::NavState& nav,
    const std::optional<jihad::gnc::TargetState>& target,
    jihad::Scalar qbar_pa, bool terminal_falling_q,
    FrgReferenceTrackingDiagnostics* diagnostics) noexcept {
    FrgGuidanceCmd cmd;
    if (cfg.empty() || !target.has_value() ||
        !target->has_pos_ned_launch) {
        return cmd;  // no law / no usable target ⇒ neutral
    }

    // ── Engagement geometry (vertical plane; NED, down positive) ──
    const jihad::Scalar dN = target->pos_ned_launch(0) - nav.pos_ned(0);
    const jihad::Scalar dE = target->pos_ned_launch(1) - nav.pos_ned(1);
    const jihad::Scalar dD = target->pos_ned_launch(2) - nav.pos_ned(2);
    const jihad::Scalar horizontal_range =
        std::sqrt(dN * dN + dE * dE);
    const jihad::Scalar dyi = -dD;  // target altitude − missile altitude (up +)

    const jihad::Scalar vn = nav.vel_ned(0);
    const jihad::Scalar ve = nav.vel_ned(1);
    const jihad::Scalar vd = nav.vel_ned(2);
    const jihad::Scalar horizontal_speed =
        std::sqrt(vn * vn + ve * ve);
    jihad::Scalar dxi = horizontal_range;
    jihad::Scalar Vxm = horizontal_speed;
    bool pitch_axis_valid = true;
    if (cfg.pitch_axis == FrgTerminalPitchAxis::LaunchToTargetAxis) {
        if (!st.launch_target_axis_initialized) {
            const jihad::Scalar target_n =
                target->pos_ned_launch(0);
            const jihad::Scalar target_e =
                target->pos_ned_launch(1);
            const jihad::Scalar target_horizontal =
                std::hypot(target_n, target_e);
            if (std::isfinite(target_horizontal) &&
                target_horizontal > kEps) {
                st.launch_target_axis_north =
                    target_n / target_horizontal;
                st.launch_target_axis_east =
                    target_e / target_horizontal;
                st.launch_target_axis_initialized = true;
            }
        }
        pitch_axis_valid = st.launch_target_axis_initialized;
        if (pitch_axis_valid) {
            dxi = dN * st.launch_target_axis_north +
                  dE * st.launch_target_axis_east;
            Vxm = vn * st.launch_target_axis_north +
                  ve * st.launch_target_axis_east;
        }
    }
    const jihad::Scalar Vym = -vd;                           // vertical speed (up +)
    const jihad::Scalar Vm_t = std::sqrt(vn * vn + ve * ve + vd * vd);
    if (Vm_t < jihad::Scalar{1.0}) return cmd;  // undefined at rest (Rule #12)

    const jihad::Scalar lambda = std::atan2(dyi, dxi);  // LOS angle (v4 teta_l)
    const jihad::Scalar gama = std::atan2(Vym, Vxm);    // flight-path angle
    jihad::Scalar rxy = std::sqrt(dxi * dxi + dyi * dyi);  // slant range
    const jihad::Scalar vertical_floor =
        std::max(cfg.vertical_range_floor_m, jihad::Scalar{1});
    if (rxy < vertical_floor) rxy = vertical_floor;

    const jihad::Scalar N = cfg.N;
    const jihad::Scalar impact = cfg.impact_angle_deg * kDeg2Rad;
    const FrgTerminalCommandEnvelopeBand* envelope =
        cfg.command_envelope.select(qbar_pa, terminal_falling_q);
    const auto envelope_limit =
        [&](const FrgQRational& curve, jihad::Scalar fallback) noexcept {
            if (curve.num.empty()) return fallback;
            const jihad::Scalar value =
                curve.eval(qbar_pa, cfg.command_envelope.q_floor_pa);
            return (std::isfinite(value) && value > jihad::Scalar{0})
                       ? value
                       : jihad::Scalar{0};
        };
    const jihad::Scalar bias_limit =
        envelope == nullptr
            ? cfg.accel_limit_g
            : envelope_limit(envelope->bias_limit_g, cfg.accel_limit_g);
    const jihad::Scalar pitch_limit =
        std::min(cfg.accel_limit_g,
                 envelope == nullptr
                     ? cfg.accel_limit_g
                     : envelope_limit(envelope->pitch_limit_g,
                                      cfg.accel_limit_g));
    const jihad::Scalar yaw_limit =
        std::min(cfg.yaw_accel_limit_g,
                 envelope == nullptr
                     ? cfg.yaw_accel_limit_g
                     : envelope_limit(envelope->yaw_limit_g,
                                      cfg.yaw_accel_limit_g));
    if (diagnostics != nullptr) {
        diagnostics->terminal_yaw_law = static_cast<int>(cfg.yaw_law);
        diagnostics->terminal_bias_limit_g = bias_limit;
        diagnostics->terminal_pitch_limit_g = pitch_limit;
        diagnostics->terminal_yaw_limit_g = yaw_limit;
        diagnostics->terminal_signed_downrange_m = dxi;
        diagnostics->terminal_forward_velocity_mps = Vxm;
    }

    // LOS_estimate2 returns before touching kkk1/Bref/b_int when the target is
    // behind the fixed firing-frame X axis or above the missile
    // (GUIDANCE.cpp:460-466).  Preserve that state ordering: a blocked sample
    // cannot silently wind the terminal bias integrator.
    bool pitch_gate_blocked = false;
    if (cfg.pitch_gate ==
        FrgTerminalPitchGate::TargetAheadAndNotAbove) {
        pitch_gate_blocked =
            !pitch_axis_valid || dxi < jihad::Scalar{0} ||
            dyi > jihad::Scalar{0};
    } else if (cfg.pitch_gate ==
               FrgTerminalPitchGate::PositiveTargetAxisVelocity) {
        // M397 GUIDANCE.cpp:427 gates M_acc_pitch_command on vmaz.x < 0.
        pitch_gate_blocked = !pitch_axis_valid || Vxm < jihad::Scalar{0};
    }
    if (diagnostics != nullptr) {
        diagnostics->terminal_pitch_gate_blocked =
            pitch_gate_blocked;
    }

    jihad::Scalar ac_pitch = 0;
    if (!pitch_gate_blocked &&
        cfg.pitch_law == FrgTerminalPitchLaw::LosRateAcceleration) {
        // Exact algebraic shape of M397 M_acc_pitch_command
        // (GUIDANCE.cpp:418-449), expressed in the launch-to-target vertical
        // plane.  The source names rxy2 but uses it as squared range and floors
        // that squared quantity directly; preserve that unusual contract.
        const jihad::Scalar range_squared = std::max(
            dxi * dxi + dyi * dyi,
            cfg.pitch_range_squared_floor_m2);
        const jihad::Scalar pitch_plane_speed = std::hypot(Vxm, Vym);
        const jihad::Scalar los_rate =
            -(dyi * Vxm - dxi * Vym) / range_squared;
        const auto euler = jihad::math::quaternion_to_euler(
            jihad::Vector4(nav.quat));
        ac_pitch = cfg.pitch_los_rate_scale *
                   (los_rate * cfg.pitch_los_rate_gain * pitch_plane_speed +
                    std::cos(euler.pitch));
        ac_pitch = clampv(ac_pitch, pitch_limit);
        ac_pitch = clampv(ac_pitch, jihad::Scalar{35.0});
    } else if (!pitch_gate_blocked) {
        // ── Bias integrator (v4 Bref1 / b_int1 / b1; caller-owned) ──
        if (!st.initialized) {
            // First accepted terminal tick: capture Bref (v4 kkk1==0).
            st.initialized = true;
            st.last_t = nav.t;
            st.bref =
                (jihad::Scalar{1} - N) * impact - gama + N * lambda;
            st.b1 = 0;
        } else {
            const jihad::Scalar dt =
                st.last_t.has_value()
                    ? (nav.t - *st.last_t)
                    : jihad::Scalar{0};
            const jihad::Scalar e_bias = st.bref - st.b_int;
            jihad::Scalar b1 =
                (cfg.tau_pn_s > kEps)
                    ? e_bias / cfg.tau_pn_s
                    : jihad::Scalar{0};
            const jihad::Scalar b1_lim = bias_limit * kG / Vm_t;
            b1 = clampv(b1, b1_lim);
            if (std::isfinite(dt) && dt > jihad::Scalar{0}) {
                st.b_int += b1 * dt;
            }
            st.last_t = nav.t;
            st.b1 = b1;
        }

        // ── Biased PN (v4 lambda_dot / gama_dot / ay_com) ──
        const jihad::Scalar lambda_dot =
            (-Vm_t * std::sin(gama - lambda)) / rxy;
        const jihad::Scalar gama_dot = N * lambda_dot;
        const jihad::Scalar ay_com =
            gama_dot * Vm_t + st.b1 * Vm_t;
        // Raj projects gravity through body attitude (GUIDANCE.cpp:505-515),
        // rather than assuming the body is tangent to the velocity vector.
        // In modern canonical axes the source expression is the roll-neutral
        // body-Z gravity component: g*cos(body pitch).  The generic default
        // retains the prior velocity-flight-path behaviour.
        jihad::Scalar gravity_pitch = kG * std::cos(gama);
        if (cfg.gravity_compensation ==
            FrgTerminalGravityCompensation::BodyAttitudeProjection) {
            const auto euler = jihad::math::quaternion_to_euler(
                jihad::Vector4(nav.quat));
            gravity_pitch = kG * std::cos(euler.pitch);
        }
        ac_pitch = (ay_com + gravity_pitch) / kG;
        ac_pitch = clampv(ac_pitch, pitch_limit);
        ac_pitch = clampv(ac_pitch, jihad::Scalar{35.0});
    }

    // ── Yaw: independently selectable horizontal law (no bias) ──
    const jihad::Scalar lambda_h = std::atan2(dE, dN);   // horizontal LOS
    const jihad::Scalar psi_v = std::atan2(ve, vn);      // velocity heading
    const jihad::Scalar horizontal_floor =
        std::max(cfg.horizontal_range_floor_m, kEps);
    jihad::Scalar rxh =
        (horizontal_range > horizontal_floor)
            ? horizontal_range
            : horizontal_floor;
    const jihad::Scalar lambda_h_dot =
        (-horizontal_speed * std::sin(psi_v - lambda_h)) / rxh;
    jihad::Scalar yaw_forward_velocity = 0;
    if (horizontal_range > kEps) {
        yaw_forward_velocity =
            (vn * dN + ve * dE) / horizontal_range;
    }
    const bool yaw_gate_blocked =
        cfg.yaw_gate ==
            FrgTerminalYawGate::PositiveTargetAxisVelocity &&
        (!(horizontal_range > kEps) ||
         yaw_forward_velocity < jihad::Scalar{0});
    if (diagnostics != nullptr) {
        diagnostics->terminal_yaw_gate_blocked = yaw_gate_blocked;
    }
    jihad::Scalar ac_yaw = 0;
    if (!yaw_gate_blocked &&
        cfg.yaw_law == FrgTerminalYawLaw::LosRate) {
        ac_yaw = cfg.yaw_command_sign * cfg.yaw_los_rate_gain *
                 lambda_h_dot * horizontal_speed;
    } else if (!yaw_gate_blocked) {
        ac_yaw =
            cfg.yaw_command_sign *
            (N * lambda_h_dot * horizontal_speed) / kG;
    }
    ac_yaw = clampv(ac_yaw, yaw_limit);

    // ── k_5 engagement ramp (v4 GUIDANCE.cpp:930) ──
    // When entering the terminal phase, ramp the command from 0 to 1 over
    // engagement_ramp_s seconds to prevent departure at the ballistic→terminal
    // transition. Without this, the sudden PN command causes a transient that
    // can destabilize the airframe (Rule #104 instability).
    if (cfg.engagement_ramp_s > kEps) {
        if (!st.entry_t.has_value()) st.entry_t = nav.t;
        const jihad::Scalar dt_entry = nav.t - *st.entry_t;
        const jihad::Scalar k5 = std::min(dt_entry / cfg.engagement_ramp_s,
                                          jihad::Scalar{1});
        ac_pitch *= k5;
        ac_yaw *= k5;
    }

    cmd.du_pitch = ac_pitch;
    cmd.du_yaw = ac_yaw;
    return cmd;
}

}  // namespace jihad::gnc_fused
