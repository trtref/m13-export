// SPDX-License-Identifier: Apache-2.0
//
// Implementation of CLOS / Beam Rider Guidance (Garnell ch.9).
//
// @req SR-GUI-CLOS-001, SR-GUI-CLOS-002, SR-GUI-CLOS-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/clos_guidance.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

ClosGuidance::ClosGuidance(ClosConfig cfg) : cfg_(cfg) {
    if (!(cfg_.Kp > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ClosGuidance: Kp must be > 0"));
    }
    if (cfg_.Kd < 0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ClosGuidance: Kd must be ≥ 0"));
    }
    if (!(cfg_.accel_cmd_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ClosGuidance: accel_cmd_max must be > 0"));
    }
    if (!(cfg_.v_m_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ClosGuidance: v_m_min must be > 0"));
    }
}

GuidanceCmd ClosGuidance::compute(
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

    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23):
    // the launcher→target beam must track the *current* target position for a
    // moving target. Stationary targets and t = 0 are returned unchanged.
    const TargetState tgt = target_state_at(*target, nav.t);

    const Vector3 r_launcher(cfg_.launcher_north_m,
                              cfg_.launcher_east_m,
                              cfg_.launcher_down_m);
    const Vector3 r_target = tgt.pos_ned_launch;
    const Vector3 r_missile = nav.pos_ned;
    const Vector3 v_missile = nav.vel_ned;

    // LOS vector and unit vector (launcher → target).
    const Vector3 los = r_target - r_launcher;
    const Scalar los_norm = los.norm();
    if (los_norm < 1e-9) {
        // Launcher and target coincide — undefined LOS.
        c.mode = MissionMode::Standby;
        return c;
    }
    const Vector3 los_hat = los / los_norm;

    // Vector from launcher to missile.
    const Vector3 lm = r_missile - r_launcher;

    // Project onto LOS to get parallel component, then subtract.
    const Scalar lm_parallel = lm.dot(los_hat);
    const Vector3 d_perp = lm - lm_parallel * los_hat;
    last_d_perp_ = d_perp;

    // Distance to target.
    const Vector3 r_to_target = r_target - r_missile;
    const Scalar dist_to_target = r_to_target.norm();
    if (dist_to_target < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0;
        c.has_time_to_go = true;
        last_d_perp_ = Vector3::Zero();
        last_v_perp_ = Vector3::Zero();
        return c;
    }

    // Perpendicular velocity component.
    const Scalar v_parallel = v_missile.dot(los_hat);
    const Vector3 v_perp = v_missile - v_parallel * los_hat;
    last_v_perp_ = v_perp;

    // PD law: a_cmd = -K_p · d_perp - K_d · v_perp.
    Vector3 a_cmd = -cfg_.Kp * d_perp - cfg_.Kd * v_perp;
    c.accel_cmd_raw_ned = a_cmd;
    c.has_accel_cmd_raw = true;

    // Saturate.
    const Scalar a_mag = a_cmd.norm();
    if (a_mag > cfg_.accel_cmd_max) {
        a_cmd *= cfg_.accel_cmd_max / a_mag;
        c.accel_cmd_limited = true;
    }

    // Time-to-go: distance / closing speed along LOS direction.
    const Scalar v_m_norm = v_missile.norm();
    if (v_m_norm > cfg_.v_m_min) {
        c.time_to_go = dist_to_target / v_m_norm;
        c.has_time_to_go = true;
    }

    c.mode = (flight_phase >= cfg_.terminal_phase_threshold)
                  ? MissionMode::Terminal
                  : MissionMode::Midcourse;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    return c;
}

}  // namespace jihad::gnc
