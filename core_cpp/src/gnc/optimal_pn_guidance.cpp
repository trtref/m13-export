// SPDX-License-Identifier: Apache-2.0
//
// Implementation of `OptimalPnGuidance` (R3.4.1).
//
// References:
//   * Bryson & Ho 1969 — "Applied Optimal Control" §14.6
//   * Ben-Asher & Yaesh 1998 — "Advances in Missile Guidance Theory"
//   * Zarchan — "Tactical and Strategic Missile Guidance" 6th ed., ch. 9
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Ships only on missions that pick OPN as the
// guidance law (vs PurePursuit / SMG / IGC / CLOS / ImpactAngle / BangBang).
//
// @req SR-GUI-OPN-001, SR-GUI-OPN-002, SR-GUI-OPN-003

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/gravity_comp.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

OptimalPnGuidance::OptimalPnGuidance(OptimalPnConfig cfg)
    : cfg_(cfg) {
    if (!(cfg_.N_prime >= Scalar{1})) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "OptimalPnGuidance: N_prime must be ≥ 1 (Bryson optimal value "
            "for constant-velocity target is 3)"));
    }
    if (!(cfg_.t_go_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "OptimalPnGuidance: t_go_min must be > 0 (gain blow-up floor)"));
    }
    if (!(cfg_.v_c_min > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "OptimalPnGuidance: v_c_min must be > 0"));
    }
    if (!(cfg_.accel_cmd_max > 0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "OptimalPnGuidance: accel_cmd_max must be > 0"));
    }
}

GuidanceCmd OptimalPnGuidance::compute(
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
    // J-R7.CH8.1 — a GATING seeker that never acquired (no measured LOS rate)
    // means the missile has no target information; this law homes on TRUTH
    // geometry (R, V_rel, ZEM), so it must COAST instead of steering with
    // privileged data the seeker cannot supply (the gate previously existed
    // only in ProportionalNavigationGuidance — duplicated-path drift).
    if (nav.seeker_gated && !nav.has_los_rate_meas) {
        c.mode = MissionMode::Coast;
        c.accel_cmd_raw_ned = Vector3::Zero();
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        return c;
    }

    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23):
    // advance pos_ned_launch by vel_ned (+ ½·a·t² for a maneuvering target)
    // over the elapsed flight time so R, V_rel, and the ZEM below describe the
    // same instant. Stationary targets and t = 0 are returned unchanged.
    const TargetState tgt_ext = target_state_at(*target, nav.t);

    // Position vector (target − missile) in NED.
    Vector3 tgt_ned;
    if (tgt_ext.has_pos_ned_launch) {
        tgt_ned = tgt_ext.pos_ned_launch;
    } else {
        // OPN expects pre-resolved NED targets (matches PN convention) —
        // skip lat/lon → NED to keep the law numerically clean.
        c.mode = MissionMode::Standby;
        return c;
    }

    // Rule #12: a non-finite target/own-state geometry would propagate NaN
    // through R, V_c, the ZEM and the commanded acceleration — every IEEE-754
    // comparison below short-circuits to "false" so the accept/closing gates
    // would NOT catch it. Reject to Standby so no NaN accel reaches the loop.
    if (!tgt_ned.allFinite() || !nav.pos_ned.allFinite() ||
        !nav.vel_ned.allFinite() || !tgt_ext.vel_ned.allFinite()) {
        c.mode = MissionMode::Standby;
        return c;
    }

    const Vector3 R = tgt_ned - nav.pos_ned;
    const Vector3 V_rel = tgt_ext.vel_ned - nav.vel_ned;
    const Scalar R_mag = R.norm();

    // Hand-off at intercept radius.
    if (R_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_raw_ned = Vector3::Zero();
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0;
        c.has_time_to_go = true;
        last_t_go_ = 0;
        last_zem_ = Vector3::Zero();
        last_v_c_ = 0;
        return c;
    }

    const Vector3 R_hat = R / R_mag;
    // Closing velocity (positive when missile is closing on target).
    const Scalar V_c = -V_rel.dot(R_hat);
    last_v_c_ = V_c;
    // CPA phase tracking (Zarchan Ch.2). Closing predicate matches the
    // not-closing branch below; NaN V_c → false (IEEE 754, Rule #12).
    closure_.update(R_mag, /*closing_now=*/V_c >= cfg_.v_c_min);

    // Not closing (below the closing-speed floor → T_go undefined).
    if (V_c < cfg_.v_c_min) {
        if (closure_.has_begun_closing()) {
            // Past closest approach (Zarchan Ch.2). The 6-DOF loop cannot
            // terminate like the textbook 2-D sim, so coast (no lateral
            // command) rather than thrashing the airframe at max-g along the
            // LOS toward a receding target. The ZEM law resumes if V_c
            // recovers (≥ v_c_min).
            c.mode = MissionMode::Coast;
            c.accel_cmd_raw_ned = Vector3::Zero();
            c.has_accel_cmd_raw = true;
            c.accel_cmd_ned = Vector3::Zero();
            c.has_accel_cmd = true;
            last_t_go_ = 0;
            last_zem_ = Vector3::Zero();
            return c;
        }
        // Pre-closure acquisition beam-rider: command toward the target to
        // establish a collision course (legacy behaviour, unchanged).
        Vector3 a_cmd = cfg_.accel_cmd_max * R_hat;
        c.mode = MissionMode::Intercept;
        c.accel_cmd_raw_ned = a_cmd;
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = a_cmd;
        c.has_accel_cmd = true;
        last_t_go_ = 0;
        last_zem_ = Vector3::Zero();
        return c;
    }

    // T_go estimate, floored to prevent gain blow-up.
    const Scalar t_go = std::max(R_mag / V_c, cfg_.t_go_min);
    last_t_go_ = t_go;

    // Decompose relative motion into LOS-perp components.
    //
    //   ZEM = R + V_rel·t_go  (constant-velocity target)
    //   ZEM = R + V_rel·t_go + ½·a_T·t_go²  (CA target / APN extension)
    //
    // The optimal command is the LOS-perp component of:
    //
    //   a_cmd = (N' / t_go²) · ZEM_perp
    //
    // Algebraically equivalent to the PN form when ZEM is purely
    // kinematic, but the optimal-control derivation justifies the
    // particular gain `N'/t_go²` rather than `N·V_c·λ̇`.
    Vector3 zem = R + V_rel * t_go;
    if (cfg_.use_apn) {
        // J-R7.CH7.5 (Zarchan Ch.7) — use the three-state target-maneuver
        // estimate (NavState::target_accel_est_ned) when the opt-in estimator is
        // wired; otherwise fall back to the supplied (truth in sim) target accel.
        const Vector3 a_t = nav.has_target_accel_est
                                ? Vector3(nav.target_accel_est_ned)
                                : Vector3(tgt_ext.accel_ned);
        zem += Scalar{0.5} * a_t * t_go * t_go;
    }
    last_zem_ = zem;

    // Perpendicular component of ZEM (drop the LOS-aligned part —
    // that's range error, not crossrange miss).
    const Vector3 zem_perp = zem - zem.dot(R_hat) * R_hat;

    // Optimal command magnitude / direction.
    Vector3 a_cmd = (cfg_.N_prime / (t_go * t_go)) * zem_perp;

    if (cfg_.gravity_compensation) {
        // Specific-force gravity compensation — shared single source of truth
        // (gravity_comp.hpp, J-R7.45 sign). The term commands an UPWARD specific
        // force. The previous local `a_cmd += g_perp` here used the pre-J-R7.45
        // sign, commanding DOWNWARD and doubling the gravity drop (Rule #15).
        a_cmd += gravity_compensation_accel(cfg_.gravity_magnitude, R_hat);
    }

    // Publish the exact pre-limit request before applying the authoritative
    // acceleration cap.  Tests/telemetry can now prove whether the cap bit.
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

    // Useful for telemetry / debugging — caller can read it back as
    // `los_los_rate` even though it's an OPN-flavoured quantity.
    const Vector3 omega_LOS = R.cross(V_rel) / (R_mag * R_mag);
    c.los_los_rate = omega_LOS;
    c.has_los_los_rate = true;
    return c;
}

}  // namespace jihad::gnc
