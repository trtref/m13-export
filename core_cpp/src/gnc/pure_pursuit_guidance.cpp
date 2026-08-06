// SPDX-License-Identifier: Apache-2.0
//
// Implementation of PurePursuit + LeadCollision (Yanushevsky ch.3).
//
// @req SR-GUI-PP-001, SR-GUI-PP-002, SR-GUI-PP-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

PurePursuitGuidance::PurePursuitGuidance(PurePursuitConfig cfg)
    : cfg_(cfg) {
    if (!(cfg_.K > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PurePursuitGuidance: K must be > 0"));
    }
    if (!(cfg_.accel_cmd_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PurePursuitGuidance: accel_cmd_max must be > 0"));
    }
    if (cfg_.lead_iterations < 1) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PurePursuitGuidance: lead_iterations must be ≥ 1"));
    }
    if (!(cfg_.v_m_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PurePursuitGuidance: v_m_min must be > 0"));
    }
}

GuidanceCmd PurePursuitGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    GuidanceCmd c;
    if (!target.has_value()) {
        c.mode = MissionMode::Standby;
        return c;
    }
    if (flight_phase < 5) {
        c.mode = MissionMode::Boost;
        return c;
    }
    if (!target->has_pos_ned_launch) {
        c.mode = MissionMode::Standby;
        return c;
    }
    // J-R7.CH8.1 — blind gating seeker (never acquired): pursuit homes on the
    // TRUTH target position, so it must COAST rather than steer with data the
    // seeker cannot supply (gate previously existed only in PN).
    if (nav.seeker_gated && !nav.has_los_rate_meas) {
        c.mode = MissionMode::Coast;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        return c;
    }

    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23):
    // advance pos by vel so the lead-collision base point r_t and v_t describe
    // the same instant. Stationary targets and t = 0 are returned unchanged.
    const TargetState tgt = target_state_at(*target, nav.t);
    const Vector3 r_t = tgt.pos_ned_launch;
    const Vector3 v_t = tgt.vel_ned;
    const Vector3 r_m = nav.pos_ned;
    const Vector3 v_m = nav.vel_ned;
    const Scalar v_m_norm = v_m.norm();

    // Lead-collision iteration: r_int = r_t + v_t · T_go.
    Vector3 intercept = r_t;
    Scalar t_go = 0;

    if (cfg_.lead_collision && v_m_norm > cfg_.v_m_min) {
        for (int i = 0; i < cfg_.lead_iterations; ++i) {
            const Vector3 R = intercept - r_m;
            const Scalar R_mag = R.norm();
            if (R_mag < cfg_.accept_radius_m) {
                t_go = 0;
                break;
            }
            // Closing speed against the *current* intercept estimate.
            // Use the missile speed as the closing-rate proxy: since
            // we always re-aim toward `intercept`, the missile travels
            // toward it at ≈ v_m_norm.
            t_go = R_mag / v_m_norm;
            intercept = r_t + v_t * t_go;
        }
    }
    last_t_go_ = t_go;
    last_intercept_ned_ = intercept;

    const Vector3 R = intercept - r_m;
    const Scalar R_mag = R.norm();

    if (R_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0;
        c.has_time_to_go = true;
        return c;
    }

    const Vector3 R_hat = R / R_mag;

    // Pre-launch: missile too slow to use velocity-rotation form.
    // Command toward the intercept at a fraction of accel_cmd_max.
    if (v_m_norm < cfg_.v_m_min) {
        c.mode = MissionMode::Boost;
        c.accel_cmd_ned = R_hat * cfg_.accel_cmd_max * 0.1;
        c.has_accel_cmd = true;
        return c;
    }

    // Pure-pursuit law: a_cmd = K · (R̂ · ‖v_m‖ − v_m).
    //
    // This rotates the velocity vector toward R̂ at angular rate
    // approximately `K` (rad/s) when missile speed is constant.
    Vector3 a_cmd = cfg_.K * (R_hat * v_m_norm - v_m);
    c.accel_cmd_raw_ned = a_cmd;
    c.has_accel_cmd_raw = true;

    // Saturate.
    const Scalar a_mag = a_cmd.norm();
    if (a_mag > cfg_.accel_cmd_max) {
        a_cmd *= cfg_.accel_cmd_max / a_mag;
        c.accel_cmd_limited = true;
    }

    c.mode = (flight_phase >= cfg_.terminal_phase_threshold)
                  ? MissionMode::Terminal
                  : MissionMode::Midcourse;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    if (cfg_.lead_collision) {
        c.time_to_go = t_go;
    } else {
        c.time_to_go = R_mag / v_m_norm;
    }
    c.has_time_to_go = true;
    return c;
}

}  // namespace jihad::gnc
