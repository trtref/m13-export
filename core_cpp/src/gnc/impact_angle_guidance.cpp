// SPDX-License-Identifier: Apache-2.0
//
// Implementation of ImpactAngleGuidance (Ryoo-Cho-Tahk 2005).
//
// @req SR-GUI-IAC-001, SR-GUI-IAC-002, SR-GUI-IAC-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

ImpactAngleGuidance::ImpactAngleGuidance(ImpactAngleConfig cfg)
    : cfg_(cfg) {
    if (!(cfg_.N1 >= 1)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ImpactAngleGuidance: N1 must be ≥ 1"));
    }
    if (!(cfg_.N2 >= 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ImpactAngleGuidance: N2 must be ≥ 0"));
    }
    if (!(cfg_.t_go_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ImpactAngleGuidance: t_go_min must be > 0"));
    }
    if (!(cfg_.v_c_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ImpactAngleGuidance: v_c_min must be > 0"));
    }
    if (!(cfg_.accel_cmd_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ImpactAngleGuidance: accel_cmd_max must be > 0"));
    }
    // Sanity-check the desired angle is within ±π/2 + small slack.
    if (std::abs(cfg_.gamma_desired_rad) > Scalar{1.7}) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ImpactAngleGuidance: gamma_desired_rad outside "
            "[-π/2, π/2]; check sign convention"));
    }
}

GuidanceCmd ImpactAngleGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    GuidanceCmd c;
    has_runtime_diagnostics_ = false;
    last_gamma_ = Scalar{0};
    last_gamma_error_ = Scalar{0};
    last_a_pn_ = Vector3::Zero();
    last_a_iac_ = Vector3::Zero();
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

    const Vector3 R = r_t - r_m;
    const Vector3 V_rel = v_t - v_m;
    const Scalar R_mag = R.norm();

    // Hand-off.
    if (R_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_raw_ned = Vector3::Zero();
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0;
        c.has_time_to_go = true;
        last_t_go_ = 0;
        last_gamma_error_ = 0;
        return c;
    }

    const Vector3 R_hat = R / R_mag;
    const Scalar V_c = -V_rel.dot(R_hat);
    // CPA phase tracking (Zarchan Ch.2). NaN V_c → false (IEEE 754, Rule #12).
    closure_.update(R_mag, /*closing_now=*/V_c >= cfg_.v_c_min);

    // Below v_c_min, no time-to-go.
    if (V_c < cfg_.v_c_min) {
        if (closure_.has_begun_closing()) {
            // Past closest approach (Zarchan Ch.2). Coast rather than thrash
            // the airframe at max-g along the LOS toward a receding target;
            // the impact-angle law resumes if V_c recovers (≥ v_c_min).
            c.mode = MissionMode::Coast;
            c.accel_cmd_raw_ned = Vector3::Zero();
            c.has_accel_cmd_raw = true;
            c.accel_cmd_ned = Vector3::Zero();
            c.has_accel_cmd = true;
            last_t_go_ = 0;
            last_gamma_error_ = 0;
            return c;
        }
        // Pre-closure acquisition beam-rider (legacy behaviour, unchanged).
        Vector3 a_cmd = cfg_.accel_cmd_max * R_hat;
        c.mode = MissionMode::Intercept;
        c.accel_cmd_raw_ned = a_cmd;
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = a_cmd;
        c.has_accel_cmd = true;
        last_t_go_ = 0;
        last_gamma_error_ = 0;
        return c;
    }

    // Time-to-go (floored).
    const Scalar t_go = std::max(R_mag / V_c, cfg_.t_go_min);
    last_t_go_ = t_go;

    // LOS rate (PN-like base term).
    const Vector3 omega_LOS = R.cross(V_rel) / (R_mag * R_mag);

    // Current vertical-plane flight-path angle:
    //   γ = atan2(-v_z_NED_down, sqrt(v_n² + v_e²))
    //
    // NED z is *down*, so a positive climb has v_z < 0.  The flight
    // path angle is measured from the local horizontal upward.
    const Scalar v_horiz =
        std::sqrt(v_m(0) * v_m(0) + v_m(1) * v_m(1));
    const Scalar gamma = std::atan2(-v_m(2), std::max(v_horiz, Scalar{1e-9}));
    const Scalar gamma_err = gamma - cfg_.gamma_desired_rad;
    last_gamma_ = gamma;
    last_gamma_error_ = gamma_err;

    // Base PN-like command in NED.
    Vector3 a_pn = cfg_.N1 * V_c * omega_LOS.cross(R_hat);
    last_a_pn_ = a_pn;

    // Impact-angle correction term — applies to the *vertical*
    // component only.  In NED the "down" axis is +z, so a downward
    // correction is +z.  The sign of the correction follows the
    // gamma error:
    //
    //   if γ > γ_d (too shallow), need to dive more → a_z > 0 (+down)
    //   if γ < γ_d (too steep), pull up → a_z < 0 (-down)
    Vector3 a_iac = Vector3::Zero();
    a_iac(2) = cfg_.N2 * V_c * gamma_err / t_go;
    last_a_iac_ = a_iac;
    has_runtime_diagnostics_ = true;

    Vector3 a_cmd = a_pn + a_iac;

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
                  : MissionMode::Intercept;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    c.time_to_go = t_go;
    c.has_time_to_go = true;
    c.los_los_rate = omega_LOS;
    c.has_los_los_rate = true;
    return c;
}

}  // namespace jihad::gnc
