// SPDX-License-Identifier: Apache-2.0
//
// Implementation of BangBangGuidance (Wertz §18.6).
//
// @req SR-GUI-BB-001, SR-GUI-BB-002, SR-GUI-BB-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/bang_bang_guidance.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

BangBangGuidance::BangBangGuidance(BangBangConfig cfg) : cfg_(cfg) {
    if (!(cfg_.lambda > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "BangBangGuidance: lambda must be > 0"));
    }
    if (!(cfg_.U_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "BangBangGuidance: U_max must be > 0"));
    }
    if (!(cfg_.epsilon >= 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "BangBangGuidance: epsilon must be ≥ 0"));
    }
    if (!(cfg_.v_m_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "BangBangGuidance: v_m_min must be > 0"));
    }
}

GuidanceCmd BangBangGuidance::compute(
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
    // J-R7.CH8.1 — blind gating seeker (never acquired): the switching surface
    // is built from TRUTH relative state, so the law must COAST rather than
    // steer with data the seeker cannot supply (gate previously PN-only).
    if (nav.seeker_gated && !nav.has_los_rate_meas) {
        c.mode = MissionMode::Coast;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        return c;
    }

    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23):
    // advance pos by vel over the elapsed flight time so the relative position
    // y and velocity ẏ describe the same instant. Stationary targets and
    // t = 0 are returned unchanged.
    const TargetState tgt = target_state_at(*target, nav.t);

    // Relative position and velocity in NED (target − missile).
    const Vector3 r_t = tgt.pos_ned_launch;
    const Vector3 v_t = tgt.vel_ned;
    const Vector3 r_m = nav.pos_ned;
    const Vector3 v_m = nav.vel_ned;

    const Vector3 y     = r_t - r_m;       // relative position
    const Vector3 y_dot = v_t - v_m;        // relative velocity

    const Scalar y_norm = y.norm();
    if (y_norm < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0;
        c.has_time_to_go = true;
        last_axis_state_ = {BangBangAxisState::Off,
                              BangBangAxisState::Off,
                              BangBangAxisState::Off};
        last_switching_surface_ = Vector3::Zero();
        return c;
    }

    // Switching surface per axis: s = ẏ + λ · y.
    const Vector3 s = y_dot + cfg_.lambda * y;
    last_switching_surface_ = s;

    // Per-axis discrete state.
    Vector3 a_cmd = Vector3::Zero();
    AxisStates axes{BangBangAxisState::Off,
                    BangBangAxisState::Off,
                    BangBangAxisState::Off};
    for (int i = 0; i < 3; ++i) {
        // Sign convention: target ahead in +i means y(i) > 0 → command
        // +U to push the missile in the +i direction (positive
        // command means thrusting *toward* target).
        if (s(i) > cfg_.epsilon) {
            a_cmd(i) = +cfg_.U_max;
            axes[i] = BangBangAxisState::PlusFire;
        } else if (s(i) < -cfg_.epsilon) {
            a_cmd(i) = -cfg_.U_max;
            axes[i] = BangBangAxisState::MinusFire;
        } else {
            a_cmd(i) = 0;
            axes[i] = BangBangAxisState::Off;
        }
    }
    last_axis_state_ = axes;

    // Time-to-go heuristic: |y| / max(|ẏ|, v_m_min).
    const Scalar y_dot_mag = std::max(y_dot.norm(), cfg_.v_m_min);

    c.mode = (flight_phase >= cfg_.terminal_phase_threshold)
                  ? MissionMode::Terminal
                  : MissionMode::Midcourse;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    c.time_to_go = y_norm / y_dot_mag;
    c.has_time_to_go = true;
    return c;
}

}  // namespace jihad::gnc
