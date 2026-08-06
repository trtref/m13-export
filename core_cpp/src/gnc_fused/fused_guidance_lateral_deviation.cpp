/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_lateral_deviation.cpp — FRG boost cross-track
// lateral guidance (v4 M_acc_yaw_command_0 clone). See the header for the law +
// provenance + the cross-track frame/sign convention.

#include "jihad/gnc_fused/fused_guidance_lateral_deviation.hpp"

#include <cmath>
#include <cstddef>

namespace jihad::gnc_fused {

namespace {

// Commanded cross-track pos/vel interpolated on the mission clock. Mirrors v4
// (GUIDANCE.cpp:605-628): ZERO below the first knot (or when the first knot is
// the < 0.1 s "profile-not-armed" sentinel); linear between knots; HOLD the
// last knot above the schedule (Rule #12 — v4 read past the array end, which is
// UB; holding the endpoint is the safe, in-range-identical behaviour).
struct CrossCmd {
    jihad::Scalar pos = 0;
    jihad::Scalar vel = 0;
    int lower_index = -1;
    int upper_index = -1;
    jihad::Scalar alpha = 0;
};

CrossCmd interp_cross_cmd(const FrgLateralDeviationConfig& cfg,
                          jihad::Scalar t) noexcept {
    const std::size_t n = cfg.time_s.size();
    // Guard the parallel arrays to a common length (Rule #12): a malformed
    // mission-generated package with mismatched columns must not read out of
    // bounds.
    std::size_t m = n;
    if (cfg.pos_cmd_m.size() < m) m = cfg.pos_cmd_m.size();
    if (cfg.vel_cmd_mps.size() < m) m = cfg.vel_cmd_mps.size();
    if (m == 0) return {};

    // v4: (t < t_z[0] || t_z[0] < 0.1) ⇒ zero command (profile not started).
    if (t < cfg.time_s[0] || cfg.time_s[0] < jihad::Scalar{0.1}) return {};

    // At/above the last knot ⇒ hold the endpoint (safe; v4 in-range identical).
    if (t >= cfg.time_s[m - 1]) {
        const int last = static_cast<int>(m - 1);
        return {cfg.pos_cmd_m[m - 1], cfg.vel_cmd_mps[m - 1], last, last, 0};
    }

    // Lower bracket index i: largest i with time_s[i] ≤ t < time_s[i+1].
    std::size_t i = 0;
    while (i + 1 < m && cfg.time_s[i + 1] <= t) ++i;

    const jihad::Scalar dx = cfg.time_s[i + 1] - cfg.time_s[i];
    if (!(dx > jihad::Scalar{1e-12})) {  // coincident/non-monotone knots
        return {cfg.pos_cmd_m[i], cfg.vel_cmd_mps[i], static_cast<int>(i),
                static_cast<int>(i + 1), 0};
    }
    const jihad::Scalar w = (t - cfg.time_s[i]) / dx;
    return {cfg.pos_cmd_m[i] + w * (cfg.pos_cmd_m[i + 1] - cfg.pos_cmd_m[i]),
            cfg.vel_cmd_mps[i] + w * (cfg.vel_cmd_mps[i + 1] - cfg.vel_cmd_mps[i]),
            static_cast<int>(i), static_cast<int>(i + 1), w};
}

}  // namespace

jihad::Scalar frg_lateral_deviation_accel_cmd(
    const FrgLateralDeviationConfig& cfg, const jihad::gnc::NavState& nav,
    jihad::Scalar qbar_pa,
    FrgReferenceTrackingDiagnostics* diagnostics) noexcept {
    if (!cfg.active()) return jihad::Scalar{0};

    // v4 q (GUIDANCE.cpp:596): q_v4 = q̄_Pa · q_scale. Non-finite/negative q̄ ⇒
    // q_v4 = 0 (thin air ⇒ smallest gain + zero limit, Rule #12), never NaN.
    const jihad::Scalar q_v4 =
        (std::isfinite(qbar_pa) && qbar_pa > jihad::Scalar{0})
            ? qbar_pa * cfg.q_scale
            : jihad::Scalar{0};

    // q-scheduled position/velocity gain k_guidance_yaw (GUIDANCE.cpp:596-598).
    jihad::Scalar k_guid_yaw;
    if (q_v4 < cfg.q_break_lo) {
        k_guid_yaw = cfg.gain_lo;
    } else if (q_v4 < cfg.q_break_hi) {
        k_guid_yaw = cfg.gain_lo + cfg.gain_slope * (q_v4 - cfg.q_break_lo);
    } else {
        k_guid_yaw = cfg.gain_hi;
    }

    // Measured CROSS-TRACK position/velocity (v4 Zm = rmf[2], Vzm = vmf[2]) =
    // the signed projection of the NED position/velocity onto the axis
    // perpendicular (right) to the firing azimuth ψ0. Mirrors the boost module's
    // vlat = ve·cos ψ − vn·sin ψ. `cross_track_sign` aligns this NED-derived
    // measurement to the sign convention of the authored z_c/vz_c profile.
    const jihad::Scalar cpsi = std::cos(cfg.firing_azimuth_rad);
    const jihad::Scalar spsi = std::sin(cfg.firing_azimuth_rad);
    const jihad::Scalar n_pos = nav.pos_ned(0);
    const jihad::Scalar e_pos = nav.pos_ned(1);
    const jihad::Scalar vn = nav.vel_ned(0);
    const jihad::Scalar ve = nav.vel_ned(1);
    const jihad::Scalar Zm = cfg.cross_track_sign * (e_pos * cpsi - n_pos * spsi);
    const jihad::Scalar Vzm = cfg.cross_track_sign * (ve * cpsi - vn * spsi);

    // Commanded cross-track profile → tracking errors (GUIDANCE.cpp:630-632).
    const CrossCmd cmd = interp_cross_cmd(cfg, nav.t);
    const jihad::Scalar z_err = cmd.pos - Zm;
    const jihad::Scalar raw_vz_err = cmd.vel - Vzm;
    const jihad::Scalar vz_err = cfg.k_vz * raw_vz_err;
    jihad::Scalar ayc = k_guid_yaw * (z_err + vz_err);

    // Acceleration-command limit (v4 ac_yaw_limit = q_v4/0.68, capped 2.3).
    jihad::Scalar ac_limit =
        (cfg.limit_div > jihad::Scalar{0}) ? q_v4 / cfg.limit_div : jihad::Scalar{0};
    if (ac_limit > cfg.limit_cap) ac_limit = cfg.limit_cap;
    if (ac_limit < jihad::Scalar{0}) ac_limit = jihad::Scalar{0};
    if (ayc > ac_limit) ayc = ac_limit;
    else if (ayc < -ac_limit) ayc = -ac_limit;

    // Rule #12: a non-finite command (NaN pos/vel from a poisoned nav) ⇒ 0.
    if (!std::isfinite(ayc)) ayc = jihad::Scalar{0};
    if (diagnostics != nullptr) {
        diagnostics->has_lateral_reference = true;
        diagnostics->lateral_lower_index = cmd.lower_index;
        diagnostics->lateral_upper_index = cmd.upper_index;
        diagnostics->lateral_alpha = cmd.alpha;
        diagnostics->lateral_pos_cmd_m = cmd.pos;
        diagnostics->lateral_vel_cmd_mps = cmd.vel;
        diagnostics->lateral_pos_measured_m = Zm;
        diagnostics->lateral_vel_measured_mps = Vzm;
        diagnostics->lateral_pos_error_m = z_err;
        diagnostics->lateral_vel_error_mps = raw_vz_err;
        diagnostics->lateral_vel_error_weighted_m = vz_err;
        diagnostics->lateral_gain = k_guid_yaw;
        diagnostics->lateral_limit_g = ac_limit;
        diagnostics->lateral_accel_cmd_g = ayc;
    }
    return ayc;
}

}  // namespace jihad::gnc_fused
