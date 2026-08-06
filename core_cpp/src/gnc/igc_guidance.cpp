// SPDX-License-Identifier: Apache-2.0
//
// Implementation of IGC Guidance (Shtessel ch.5).
//
// @req SR-GUI-IGC-001, SR-GUI-IGC-002, SR-GUI-IGC-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/igc_guidance.hpp"

#include "jihad/gnc/body_axis_convention.hpp"
#include "jihad/math/quaternion.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

IgcGuidance::IgcGuidance(IgcConfig cfg) : cfg_(std::move(cfg)) {
    if (!(cfg_.N >= 1)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "IgcGuidance: N must be ≥ 1"));
    }
    if (!(cfg_.accel_cmd_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "IgcGuidance: accel_cmd_max must be > 0"));
    }
    if (!(cfg_.angular_accel_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "IgcGuidance: angular_accel_max must be > 0"));
    }
    if (!(cfg_.v_c_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "IgcGuidance: v_c_min must be > 0"));
    }
    if (!(cfg_.rate_loop_tau_s > 0) || !std::isfinite(cfg_.rate_loop_tau_s)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "IgcGuidance: rate_loop_tau_s must be finite and > 0"));
    }
    // If K_igc is supplied, validate shape.
    if (cfg_.K_igc.size() > 0) {
        if (cfg_.K_igc.rows() != 3 || cfg_.K_igc.cols() != 6) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "IgcGuidance: K_igc must be 3×6 (or empty for PN fallback)"));
        }
    }
    last_x_aug_.setZero(6);
}

GuidanceCmd IgcGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    GuidanceCmd c;
    has_runtime_diagnostics_ = false;
    last_predicted_miss_ = Vector3::Zero();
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
        // IGC offers equivalent acceleration and angular-acceleration
        // realizations. Emit both explicit zeros so the active controller can
        // select its native channel without inheriting stale ZOH demand.
        c.angular_accel_cmd_raw_body = Vector3::Zero();
        c.has_angular_accel_cmd_raw = true;
        c.angular_accel_cmd_body = Vector3::Zero();
        c.has_angular_accel_cmd = true;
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

    if (R_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_raw_ned = Vector3::Zero();
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.angular_accel_cmd_raw_body = Vector3::Zero();
        c.has_angular_accel_cmd_raw = true;
        c.angular_accel_cmd_body = Vector3::Zero();
        c.has_angular_accel_cmd = true;
        c.time_to_go = 0;
        c.has_time_to_go = true;
        last_x_aug_.setZero();
        return c;
    }

    const Vector3 R_hat = R / R_mag;
    const Scalar V_c = -V_rel.dot(R_hat);
    // CPA phase tracking (Zarchan Ch.2). NaN V_c → false (IEEE 754, Rule #12).
    closure_.update(R_mag, /*closing_now=*/V_c >= cfg_.v_c_min);

    // Below v_c_min, no closing.
    if (V_c < cfg_.v_c_min) {
        if (closure_.has_begun_closing()) {
            // Past closest approach (Zarchan Ch.2). Coast rather than thrash
            // the airframe at max-g along the LOS toward a receding target;
            // IGC resumes if V_c recovers (≥ v_c_min).
            c.mode = MissionMode::Coast;
            c.accel_cmd_raw_ned = Vector3::Zero();
            c.has_accel_cmd_raw = true;
            c.accel_cmd_ned = Vector3::Zero();
            c.has_accel_cmd = true;
            c.angular_accel_cmd_raw_body = Vector3::Zero();
            c.has_angular_accel_cmd_raw = true;
            c.angular_accel_cmd_body = Vector3::Zero();
            c.has_angular_accel_cmd = true;
            last_x_aug_.setZero();
            return c;
        }
        // Pre-closure acquisition beam-rider (legacy behaviour, unchanged).
        Vector3 a_cmd = cfg_.accel_cmd_max * R_hat;
        c.mode = MissionMode::Intercept;
        c.accel_cmd_raw_ned = a_cmd;
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = a_cmd;
        c.has_accel_cmd = true;
        // The acquisition acceleration has no state-feedback angular demand;
        // keep the equivalent INDI realization as an explicit zero so the
        // controller-side selector can choose either native representation.
        c.angular_accel_cmd_raw_body = Vector3::Zero();
        c.has_angular_accel_cmd_raw = true;
        c.angular_accel_cmd_body = Vector3::Zero();
        c.has_angular_accel_cmd = true;
        last_x_aug_.setZero();
        return c;
    }

    // LOS rate.
    const Vector3 omega_LOS = R.cross(V_rel) / (R_mag * R_mag);
    const Scalar t_go = R_mag / V_c;
    const Vector3 zero_effort_miss = R + V_rel * t_go;
    last_predicted_miss_ =
        zero_effort_miss - zero_effort_miss.dot(R_hat) * R_hat;
    has_runtime_diagnostics_ = true;

    // Keep crossrange offset relative to missile velocity for the augmented
    // state.  ``R - R.dot(R_hat) * R_hat`` is identically zero, so the former
    // unused expression was not a miss estimate; the actual constant-velocity
    // predicted miss is published above.
    const Scalar v_m_norm = v_m.norm();
    Vector3 v_m_hat;
    if (v_m_norm > Scalar{1e-9}) {
        v_m_hat = v_m / v_m_norm;
    } else {
        v_m_hat = Vector3::UnitX();
    }
    const Vector3 R_xrange = R - R.dot(v_m_hat) * v_m_hat;

    // NED→body rotation. K_igc's column layout is documented in BODY yaw/
    // pitch components (igc_guidance.hpp), and x_aug pairs the kinematic
    // signals with body angular rates — so the NED quantities must be
    // rotated into the body frame first. The previous code read the NED
    // east/down components directly, which is only correct for a due-north
    // heading (frame-mixing bug: cross-coupled yaw/pitch for any other
    // heading). nav.quat is body→NED scalar-first; its rotation matrix
    // transposed gives NED→body. A degenerate quaternion (non-finite /
    // near-zero norm — Rule #12) degrades to identity (≡ legacy behaviour).
    Matrix3 C_bn = Matrix3::Identity();
    {
        const Vector4 q(nav.quat);
        if (q.allFinite() && q.norm() > Scalar{1e-6}) {
            C_bn = math::quaternion_to_rotation_matrix(q).transpose();
        }
    }
    const Vector3 omega_LOS_body = C_bn * omega_LOS;
    const Vector3 R_xrange_body = C_bn * R_xrange;

    // Augmented state x_aug ∈ ℝ⁶ (ALL components in the body frame):
    //   [0,1] = ω_LOS yaw, pitch components (drop roll component)
    //   [2,3] = crossrange position error  (yaw plane, pitch plane)
    //   [4,5] = body angular rate          (yaw, pitch)
    Eigen::VectorXd x_aug(6);
    x_aug(0) = omega_LOS_body(2);  // body yaw axis (+z down)
    x_aug(1) = omega_LOS_body(1);  // body pitch axis (+y right)
    x_aug(2) = R_xrange_body(1);   // yaw-plane crossrange (body y)
    x_aug(3) = R_xrange_body(2);   // pitch-plane crossrange (body z)
    x_aug(4) = body_yaw_rate_rad_s(nav.omega_body);
    x_aug(5) = body_pitch_rate_rad_s(nav.omega_body);
    last_x_aug_ = x_aug;

    Vector3 angular_accel_cmd = Vector3::Zero();
    Vector3 angular_accel_raw = Vector3::Zero();
    bool angular_accel_limited = false;

    // Translational accel command (NED) — the dimensionally correct PN form
    // in BOTH branches. The previous K_igc branch derived it as ω̇ × v
    // (rad/s² × m/s = m/s³ — a jerk, not an acceleration); the velocity-
    // rotation identity is a = ω × v (RATE × velocity), so an angular-
    // ACCELERATION command cannot be mapped to a translational acceleration
    // without an extra time constant. The PN form is the law's own fallback
    // twin and keeps the accel channel exact.
    Vector3 a_cmd = cfg_.N * V_c * omega_LOS.cross(R_hat);

    if (cfg_.K_igc.size() > 0) {
        // u = -K_igc · x_aug   ∈ ℝ³ (body angular acceleration command)
        Eigen::VectorXd u = -cfg_.K_igc * x_aug;
        angular_accel_cmd = Vector3(u(0), u(1), u(2));
        angular_accel_raw = angular_accel_cmd;

        // Saturate per axis independently for simplicity.
        for (int i = 0; i < 3; ++i) {
            if (std::abs(angular_accel_cmd(i)) > cfg_.angular_accel_max) {
                angular_accel_cmd(i) = std::copysign(
                    cfg_.angular_accel_max, angular_accel_cmd(i));
                angular_accel_limited = true;
            }
        }
    } else if (v_m_norm > Scalar{1e-3}) {
        // Fallback angular-acceleration channel. ω_des = v × a / |v|² is the
        // velocity-rotation RATE (rad/s) the PN command implies — one time
        // derivative short of the rad/s² the INDI/NDI wire consumes (the
        // pre-fix unit bug emitted it directly). Convert via the first-order
        // rate-tracking law ω̇_cmd = (ω_des − ω_body) / τ, with ω_des rotated
        // into the body frame to match ω_body (no NED/body mixing).
        const Vector3 omega_des_ned = v_m.cross(a_cmd) / (v_m_norm * v_m_norm);
        const Vector3 omega_des_body = C_bn * omega_des_ned;
        angular_accel_cmd =
            (omega_des_body - Vector3(nav.omega_body)) / cfg_.rate_loop_tau_s;
        angular_accel_raw = angular_accel_cmd;
    }

    // Saturate translational accel.
    c.accel_cmd_raw_ned = a_cmd;
    c.has_accel_cmd_raw = true;
    const Scalar a_mag = a_cmd.norm();
    if (a_mag > cfg_.accel_cmd_max) {
        a_cmd *= cfg_.accel_cmd_max / a_mag;
        c.accel_cmd_limited = true;
    }
    // Saturate angular accel norm (in addition to per-axis above).
    const Scalar w_mag = angular_accel_cmd.norm();
    if (w_mag > cfg_.angular_accel_max) {
        angular_accel_cmd *= cfg_.angular_accel_max / w_mag;
        angular_accel_limited = true;
    }

    c.mode = (flight_phase >= cfg_.terminal_phase_threshold)
                  ? MissionMode::Terminal
                  : MissionMode::Intercept;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    c.angular_accel_cmd_raw_body = angular_accel_raw;
    c.has_angular_accel_cmd_raw = true;
    c.angular_accel_cmd_limited = angular_accel_limited;
    c.angular_accel_cmd_body = angular_accel_cmd;
    c.has_angular_accel_cmd = true;
    c.time_to_go = t_go;
    c.has_time_to_go = true;
    c.los_los_rate = omega_LOS;
    c.has_los_los_rate = true;
    return c;
}

}  // namespace jihad::gnc
