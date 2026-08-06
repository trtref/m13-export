// SPDX-License-Identifier: Apache-2.0
//
// Implementation of SlidingModeGuidance (Yanushevsky ch.7).
//
// @req SR-GUI-SMG-001, SR-GUI-SMG-002, SR-GUI-SMG-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

namespace {

// Saturation function: sat(x/Φ).  When Φ → 0, becomes sign(x).
inline Scalar sat(Scalar x, Scalar Phi) {
    if (Phi <= 0) return (x > 0) ? Scalar{1} : (x < 0) ? Scalar{-1} : Scalar{0};
    const Scalar y = x / Phi;
    return std::clamp(y, Scalar{-1}, Scalar{1});
}

}  // namespace

SlidingModeGuidance::SlidingModeGuidance(SlidingModeGuidanceConfig cfg)
    : cfg_(cfg) {
    if (!(cfg_.K > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SlidingModeGuidance: K must be > 0"));
    }
    if (cfg_.Phi < 0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SlidingModeGuidance: Phi must be ≥ 0"));
    }
    if (!(cfg_.accel_cmd_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SlidingModeGuidance: accel_cmd_max must be > 0"));
    }
    if (!(cfg_.v_c_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SlidingModeGuidance: v_c_min must be > 0"));
    }
}

GuidanceCmd SlidingModeGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    GuidanceCmd c;
    has_runtime_diagnostics_ = false;
    last_s_ = Vector3::Zero();
    last_boundary_output_ = Vector3::Zero();
    last_chatter_ = false;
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
    // J-R7.CH8.1 — blind gating seeker (never acquired): this law homes on
    // TRUTH geometry, so it must COAST rather than steer with data the seeker
    // cannot supply (gate previously existed only in PN — duplicated-path drift).
    if (nav.seeker_gated && !nav.has_los_rate_meas) {
        c.mode = MissionMode::Coast;
        c.accel_cmd_raw_ned = Vector3::Zero();
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        return c;
    }

    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23):
    // advance pos by vel over the elapsed flight time so R and V_rel describe
    // the same instant. Stationary targets and t = 0 are returned unchanged.
    const TargetState tgt = target_state_at(*target, nav.t);
    const Vector3 r_t = tgt.pos_ned_launch;
    const Vector3 v_t = tgt.vel_ned;
    const Vector3 r_m = nav.pos_ned;
    const Vector3 v_m = nav.vel_ned;

    const Vector3 R = r_t - r_m;        // line-of-sight vector
    const Vector3 V_rel = v_t - v_m;    // relative velocity
    const Scalar R_mag = R.norm();

    // Hand-off at intercept.
    if (R_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_raw_ned = Vector3::Zero();
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0;
        c.has_time_to_go = true;
        last_s_ = Vector3::Zero();
        last_chatter_ = false;
        return c;
    }

    const Vector3 R_hat = R / R_mag;

    // LOS rate: ω_LOS = R × V_rel / R²
    const Vector3 omega_LOS = R.cross(V_rel) / (R_mag * R_mag);
    last_s_ = omega_LOS;

    // Sliding-mode law: a_cmd = K · (sat(ω_LOS / Φ) × R̂).
    //
    // This shares the (· × R̂) geometry of PN — the command lies in the
    // plane perpendicular to the LOS — but it is NOT the PN command. PN is
    // a_cmd = N · V_c · (ω_LOS × R̂) (linear in the LOS rate and scaled by
    // closing velocity); here each LOS-rate component is first passed
    // through the boundary-layer saturation sat(·/Φ) and scaled by the
    // fixed switching gain K, with no closing-velocity factor. The result
    // is a robust reaching law toward the sliding surface s = ω_LOS = 0,
    // not proportional navigation.
    Vector3 sat_s;
    for (int i = 0; i < 3; ++i) {
        sat_s(i) = sat(omega_LOS(i), cfg_.Phi);
    }
    last_boundary_output_ = sat_s;

    Vector3 a_cmd = cfg_.K * sat_s.cross(R_hat);

    c.accel_cmd_raw_ned = a_cmd;
    c.has_accel_cmd_raw = true;

    // Saturate.
    const Scalar a_mag = a_cmd.norm();
    if (a_mag > cfg_.accel_cmd_max) {
        a_cmd *= cfg_.accel_cmd_max / a_mag;
        c.accel_cmd_limited = true;
    }

    // Chattering detection: if any axis exceeds its boundary layer
    // (i.e., we are *outside* the boundary layer and the command is
    // saturated to ±K·1), mark chatter.  Useful for telemetry — wide
    // boundary-layer tuning suppresses chatter.
    last_chatter_ = false;
    if (cfg_.Phi > 0) {
        for (int i = 0; i < 3; ++i) {
            if (std::abs(omega_LOS(i)) > cfg_.Phi) {
                last_chatter_ = true;
                break;
            }
        }
    } else {
        last_chatter_ = (omega_LOS.norm() > 0);
    }
    has_runtime_diagnostics_ = true;

    // Closing velocity for time-to-go.
    const Scalar V_c = -V_rel.dot(R_hat);
    if (V_c > cfg_.v_c_min) {
        c.time_to_go = R_mag / V_c;
        c.has_time_to_go = true;
    }

    c.mode = (flight_phase >= cfg_.terminal_phase_threshold)
                  ? MissionMode::Terminal
                  : MissionMode::Intercept;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    c.los_los_rate = omega_LOS;
    c.has_los_los_rate = true;
    return c;
}

}  // namespace jihad::gnc
