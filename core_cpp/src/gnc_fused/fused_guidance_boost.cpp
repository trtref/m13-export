/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_boost.cpp — FRG boost guidance law (v4
// M_teta_command / M_psi_command clone). See the header for provenance.

#include "jihad/gnc_fused/fused_guidance_boost.hpp"

#include "jihad/math/quaternion.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::gnc_fused {

namespace {

// Linear interpolation with end-clamping — mirrors v4 gains_interpols
// (PILOT.CPP:1325): below the first / above the last breakpoint returns the
// endpoint value (no extrapolation). Assumes ascending `xs`.
struct InterpSample {
    jihad::Scalar value = 0;
    int lower_index = -1;
    int upper_index = -1;
    jihad::Scalar alpha = 0;
};

InterpSample interp_clamped(const std::vector<jihad::Scalar>& xs,
                            const std::vector<jihad::Scalar>& ys,
                            jihad::Scalar x) noexcept {
    const std::size_t n = std::min(xs.size(), ys.size());
    if (n == 0) return {};
    if (n == 1 || x <= xs[0]) return {ys[0], 0, 0, 0};
    if (x >= xs[n - 1]) {
        const int last = static_cast<int>(n - 1);
        return {ys[n - 1], last, last, 0};
    }
    std::size_t i = 1;
    while (i < n && xs[i] < x) ++i;
    const jihad::Scalar x0 = xs[i - 1];
    const jihad::Scalar x1 = xs[i];
    const jihad::Scalar y0 = ys[i - 1];
    const jihad::Scalar y1 = ys[i];
    const jihad::Scalar dx = x1 - x0;
    if (std::abs(dx) < jihad::Scalar{1e-12}) {
        return {y0, static_cast<int>(i - 1), static_cast<int>(i), 0};
    }
    const jihad::Scalar alpha = (x - x0) / dx;
    return {y0 + (y1 - y0) * alpha, static_cast<int>(i - 1),
            static_cast<int>(i), alpha};
}

constexpr jihad::Scalar kDeg2Rad = 0.017453292519943295;
constexpr jihad::Scalar kRad2Deg = 57.29577951308232;
constexpr jihad::Scalar kMinSpeed_mps = 1.0;  // Rule #12 divide guard

// Every empirical trim number now arrives from the vehicle catalog through
// FrgBoostVelocityTrim.  This engine deliberately holds NO vehicle literals:
// adding a second airframe must never require editing this file (Rule #24).

bool tri_state_ok(FrgTriState guard, bool flag) noexcept {
    return guard == FrgTriState::Any ||
           (guard == FrgTriState::RequireTrue && flag) ||
           (guard == FrgTriState::RequireFalse && !flag);
}

jihad::Scalar eval_poly(const std::vector<jihad::Scalar>& coeffs,
                        jihad::Scalar x) noexcept {
    jihad::Scalar acc = 0;
    jihad::Scalar power = 1;
    for (const jihad::Scalar c : coeffs) {
        acc += c * power;
        power *= x;
    }
    return acc;
}

jihad::Scalar speed_bias_mps(const FrgBoostVelocityTrim& trim) noexcept {
    for (const FrgBoostSpeedBiasRule& rule : trim.speed_bias) {
        if (rule.has_reference_pitch_min &&
            !(trim.reference_pitch_deg > rule.reference_pitch_min_deg)) {
            continue;
        }
        if (rule.has_reference_pitch_max &&
            !(trim.reference_pitch_deg < rule.reference_pitch_max_deg)) {
            continue;
        }
        if (!tri_state_ok(rule.require_guided, trim.guided_mode)) continue;
        return rule.bias_mps;
    }
    return jihad::Scalar{0};
}

jihad::Scalar apply_rule_stage(const std::vector<FrgBoostTrimRule>& stage,
                               jihad::Scalar value_deg,
                               jihad::Scalar coefficient,
                               jihad::Scalar reference_pitch_deg, bool guided,
                               bool trajectory_raise) noexcept {
    for (const FrgBoostTrimRule& rule : stage) {
        if (!rule.matches(value_deg, reference_pitch_deg, guided,
                          trajectory_raise)) {
            continue;
        }
        if (rule.assign) return rule.scale;
        const jihad::Scalar factor =
            rule.use_coefficient ? rule.scale * coefficient : rule.scale;
        return value_deg * factor;
    }
    return value_deg;
}

}  // namespace

bool FrgBoostTrimRule::matches(jihad::Scalar value_deg,
                               jihad::Scalar reference_pitch_deg, bool guided,
                               bool trajectory_raise) const noexcept {
    if (has_value_min && !(value_deg > value_min_deg)) return false;
    if (has_value_max && !(value_deg < value_max_deg)) return false;
    if (has_reference_pitch_min &&
        !(reference_pitch_deg > reference_pitch_min_deg)) {
        return false;
    }
    if (has_reference_pitch_max &&
        !(reference_pitch_deg < reference_pitch_max_deg)) {
        return false;
    }
    if (!tri_state_ok(require_guided, guided)) return false;
    if (!tri_state_ok(require_trajectory_raise, trajectory_raise)) return false;
    return true;
}

jihad::Scalar FrgBoostTrimShape::coefficient(
    jihad::Scalar reference_pitch_deg) const noexcept {
    if (coefficient_num.empty() || coefficient_den.empty()) {
        return jihad::Scalar{1};
    }
    const jihad::Scalar den = eval_poly(coefficient_den, reference_pitch_deg);
    if (!std::isfinite(den) || std::abs(den) < jihad::Scalar{1e-12}) {
        return jihad::Scalar{0};
    }
    const jihad::Scalar num = eval_poly(coefficient_num, reference_pitch_deg);
    const jihad::Scalar value = coefficient_scale * num / den;
    return std::isfinite(value) ? value : jihad::Scalar{0};
}

jihad::Scalar FrgBoostTrimShape::apply(jihad::Scalar value_deg,
                                       jihad::Scalar reference_pitch_deg,
                                       bool guided,
                                       bool trajectory_raise) const noexcept {
    if (stages.empty()) return value_deg;
    const jihad::Scalar coeff = coefficient(reference_pitch_deg);
    for (const std::vector<FrgBoostTrimRule>& stage : stages) {
        value_deg = apply_rule_stage(stage, value_deg, coeff,
                                     reference_pitch_deg, guided,
                                     trajectory_raise);
    }
    return value_deg;
}

FrgGuidanceCmd frg_boost_stage(const FrgBoostReference& ref,
                               const FrgBoostVelocityTrim& trim,
                               bool in_boost2, FrgBoostState& state,
                               const jihad::gnc::NavState& nav,
                               FrgReferenceTrackingDiagnostics* diagnostics) noexcept {
    FrgGuidanceCmd cmd;
    if (ref.empty()) return cmd;  // no authored reference ⇒ neutral

    const jihad::Scalar t = nav.t;
    // Commanded angles (deg → rad), interpolated on the mission clock.
    InterpSample pitch_sample =
        interp_clamped(ref.time_s, ref.pitch_cmd_deg, t);
    InterpSample bearing_sample =
        interp_clamped(ref.time_s, ref.bearing_cmd_deg, t);
    if (ref.has_pre_table_hold && !ref.time_s.empty() &&
        t < ref.time_s.front()) {
        pitch_sample = {ref.pre_table_pitch_deg, -1, -1, 0};
        bearing_sample = {ref.pre_table_bearing_deg, -1, -1, 0};
    }
    const jihad::Scalar tetac = pitch_sample.value * kDeg2Rad;
    const jihad::Scalar psic = bearing_sample.value * kDeg2Rad;

    // ── v4 velocity-loss PITCH trim (theta_p, GUIDANCE.cpp:139-215) ──
    // Energy management: latch a loft trim from the speed deficit vs VburnOut
    // ONCE at Boost2 entry, then ramp it in. Added to the pitch COMMAND (this
    // is guidance, not a control-loop term). Inactive ⇒ pure table tracking.
    jihad::Scalar theta_trim_rad = jihad::Scalar{0};
    if (trim.pitch_active()) {
        const jihad::Scalar vn = nav.vel_ned(0);
        const jihad::Scalar ve = nav.vel_ned(1);
        const jihad::Scalar vd = nav.vel_ned(2);
        const jihad::Scalar vm = std::sqrt(vn * vn + ve * ve + vd * vd);
        if (in_boost2 && !state.pitch_latched && vm > kMinSpeed_mps) {
            const jihad::Scalar bias = speed_bias_mps(trim);
            const jihad::Scalar dv = vm - trim.burnout_speed_mps + bias;
            jihad::Scalar tp = -(dv / vm) * trim.kv * kRad2Deg;
            tp = trim.shape.apply(tp, trim.reference_pitch_deg,
                                  trim.guided_mode,
                                  trim.trajectory_raise_enabled);
            if (trim.has_theta_limit) {
                if (tp > trim.theta_trim_max_deg) tp = trim.theta_trim_max_deg;
                if (tp < trim.theta_trim_min_deg) tp = trim.theta_trim_min_deg;
            }
            state.theta_trim_deg = tp;
            state.pitch_latched = true;
            state.pitch_latch_t_s = t;
        }
        if (state.pitch_latched) {
            jihad::Scalar tp = state.theta_trim_deg;
            const jihad::Scalar elapsed = t - state.pitch_latch_t_s;
            const jihad::Scalar ramp_s = trim.pitch_ramp_s;
            if (ramp_s > jihad::Scalar{0} && elapsed < ramp_s) {
                tp *= elapsed / ramp_s;
            }
            tp = apply_rule_stage(trim.post_ramp_rules, tp,
                                  trim.shape.coefficient(
                                      trim.reference_pitch_deg),
                                  trim.reference_pitch_deg, trim.guided_mode,
                                  trim.trajectory_raise_enabled);
            theta_trim_rad = tp * kDeg2Rad;
        }
    }

    // ── v4 lateral-velocity BEARING trim (psi_p, GUIDANCE.cpp:340-395) ──
    // Cross-track velocity nulling relative to the commanded bearing. Active
    // only when a lateral-velocity reference is authored (v4 vzm_c != 0).
    jihad::Scalar psi_trim_rad = jihad::Scalar{0};
    if (in_boost2 && trim.yaw_active()) {
        const jihad::Scalar vn = nav.vel_ned(0);
        const jihad::Scalar ve = nav.vel_ned(1);
        // Signed cross-track velocity relative to the commanded bearing psic.
        const jihad::Scalar vlat = ve * std::cos(psic) - vn * std::sin(psic);
        jihad::Scalar err =
            (vlat - trim.lateral_ref_speed_mps) / trim.lateral_ref_speed_mps;
        if (std::abs(err) < trim.lateral_deadband) err = jihad::Scalar{0};
        jihad::Scalar pp = -trim.k_lateral * err;
        if (trim.has_psi_limit) {
            if (pp > trim.psi_trim_limit_deg) pp = trim.psi_trim_limit_deg;
            if (pp < -trim.psi_trim_limit_deg) pp = -trim.psi_trim_limit_deg;
        }
        if (!state.yaw_ramp_started) {
            state.yaw_ramp_started = true;
            state.yaw_ramp_t_s = t;
        }
        const jihad::Scalar elapsed = t - state.yaw_ramp_t_s;
        if (trim.psi_ramp_s > jihad::Scalar{0} && elapsed < trim.psi_ramp_s) {
            pp *= elapsed / trim.psi_ramp_s;
        }
        psi_trim_rad = pp * kDeg2Rad;
    }

    // Trimmed commands (v4 Teta00 += theta_pr; Psi00 += psi_p).
    const jihad::Scalar tetac_cmd = tetac + theta_trim_rad;
    const jihad::Scalar psic_cmd = psic + psi_trim_rad;

    // Measured attitude from the body→NED quaternion (tetam / psim).
    const jihad::math::EulerRPY e =
        jihad::math::quaternion_to_euler(jihad::Vector4(nav.quat));
    const jihad::Scalar tetam = e.pitch;
    const jihad::Scalar psim = e.yaw;
    // Command fade-in window, authored per vehicle (source `du_pitch` ramp).
    // An unauthored or degenerate window applies the full error immediately.
    const jihad::Scalar pitch_error_raw = tetac_cmd - tetam;
    jihad::Scalar dp = pitch_error_raw;
    const jihad::Scalar fade_start = trim.command_fade_in_start_s;
    const jihad::Scalar fade_end = trim.command_fade_in_end_s;
    if (fade_end > fade_start) {
        if (t < fade_start) {
            dp = jihad::Scalar{0};
        } else if (t < fade_end) {
            dp = dp * (t - fade_start) / (fade_end - fade_start);
        }
    }
    cmd.du_pitch = dp;
    cmd.du_yaw = psic_cmd - psim;
    if (diagnostics != nullptr) {
        diagnostics->has_attitude_reference = true;
        diagnostics->attitude_lower_index = pitch_sample.lower_index;
        diagnostics->attitude_upper_index = pitch_sample.upper_index;
        diagnostics->attitude_alpha = pitch_sample.alpha;
        diagnostics->pitch_table_rad = tetac;
        diagnostics->bearing_table_rad = psic;
        diagnostics->pitch_trim_rad = theta_trim_rad;
        diagnostics->bearing_trim_rad = psi_trim_rad;
        diagnostics->pitch_effective_cmd_rad = tetac_cmd;
        diagnostics->bearing_effective_cmd_rad = psic_cmd;
        diagnostics->pitch_measured_rad = tetam;
        diagnostics->bearing_measured_rad = psim;
        diagnostics->pitch_error_raw_rad = pitch_error_raw;
        diagnostics->pitch_error_applied_rad = dp;
        diagnostics->bearing_error_rad = cmd.du_yaw;
    }
    return cmd;
}

}  // namespace jihad::gnc_fused
