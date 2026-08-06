// SPDX-License-Identifier: Apache-2.0
// jihad/design/actuator_sizing.cpp — Sprint 3 GAPS §4 closure.
//
// CATEGORY: design_only

#include "jihad/design/actuator_sizing.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::design {

// ─── Per-formula primitives ─────────────────────────────────────────────────

double required_actuator_torque_Nm(double hinge_moment_Nm,
                                   double safety_factor) {
    const double sf = (safety_factor > 0.0) ? safety_factor
                                            : DEFAULT_TORQUE_SAFETY_FACTOR;
    return sf * std::abs(hinge_moment_Nm);
}

double required_actuator_bandwidth_rad_s(double control_bandwidth_hz,
                                         double bandwidth_ratio) {
    const double r = (bandwidth_ratio > 0.0) ? bandwidth_ratio
                                             : DEFAULT_BANDWIDTH_RATIO;
    return r * TWO_PI * std::max(0.0, control_bandwidth_hz);
}

double required_actuator_rate_dps(double delta_max_deg,
                                  double actuator_bandwidth_rad_s) {
    if (delta_max_deg <= 0.0 || actuator_bandwidth_rad_s <= 0.0) return 0.0;
    return delta_max_deg * actuator_bandwidth_rad_s;
}

double actuator_bandwidth_hz(int model_order,
                             double tau_servo_s,
                             double wn_rad_s) {
    if (model_order == 2) {
        if (wn_rad_s <= 0.0) return 0.0;
        return wn_rad_s / TWO_PI;
    }
    // Default / first-order path.
    if (tau_servo_s <= 0.0) return 0.0;
    return 1.0 / (TWO_PI * tau_servo_s);
}

// ─── Top-level entry point ──────────────────────────────────────────────────

namespace {

/// Margin = capability / requirement − 1. Result clamped to [-1, +inf).
/// requirement ≤ 0 → margin treated as "infinite" (returns +1.0 sentinel
/// so downstream classification sees it as PASS but the verdict is set to
/// NotEvaluated explicitly when inputs are missing).
double compute_margin(double capability, double requirement) {
    if (requirement <= 0.0) return 1.0;
    return capability / requirement - 1.0;
}

/// Classify a margin into a verdict using the standard 0/+20% bands.
ActuatorMatchVerdict classify(double margin, bool inputs_ok) {
    if (!inputs_ok) return ActuatorMatchVerdict::NotEvaluated;
    if (margin < 0.0) return ActuatorMatchVerdict::Fail;
    if (margin < 0.20) return ActuatorMatchVerdict::Warn;
    return ActuatorMatchVerdict::Pass;
}

/// Rank verdicts so the worst can be picked as overall_verdict. Higher rank
/// = worse. NotEvaluated propagates through unless every axis is in good
/// shape (then it stays NotEvaluated, signalling "fill in the inputs").
int verdict_rank(ActuatorMatchVerdict v) {
    switch (v) {
        case ActuatorMatchVerdict::Pass:         return 0;
        case ActuatorMatchVerdict::Warn:         return 1;
        case ActuatorMatchVerdict::Fail:         return 2;
        case ActuatorMatchVerdict::NotEvaluated: return -1;
    }
    return -1;
}

ActuatorMatchVerdict worst_verdict(ActuatorMatchVerdict a,
                                   ActuatorMatchVerdict b,
                                   ActuatorMatchVerdict c) {
    const int ra = verdict_rank(a);
    const int rb = verdict_rank(b);
    const int rc = verdict_rank(c);
    const int worst = std::max({ra, rb, rc});
    if (worst < 0) return ActuatorMatchVerdict::NotEvaluated;
    if (worst == 2) return ActuatorMatchVerdict::Fail;
    if (worst == 1) return ActuatorMatchVerdict::Warn;
    return ActuatorMatchVerdict::Pass;
}

}  // namespace

ActuatorSizingResult evaluate_actuator_match(
    const ActuatorCapability& cap,
    const ActuatorSizingOptions& opts) {

    ActuatorSizingResult r{};

    // Resolve options vs defaults.
    const double sf       = (opts.torque_safety_factor > 0.0)
                              ? opts.torque_safety_factor
                              : DEFAULT_TORQUE_SAFETY_FACTOR;
    const double bw_ratio = (opts.bandwidth_ratio > 0.0)
                              ? opts.bandwidth_ratio
                              : DEFAULT_BANDWIDTH_RATIO;
    const double bw_ctrl  = (opts.control_bandwidth_hz > 0.0)
                              ? opts.control_bandwidth_hz
                              : DEFAULT_CONTROL_BANDWIDTH_HZ;

    // ─── §4.1 Required torque ─────────────────────────────────────────────
    r.required_torque_Nm = required_actuator_torque_Nm(opts.hinge_moment_Nm, sf);

    // ─── §4.2 Required actuator bandwidth + rate ─────────────────────────
    const double omega_act_req_rad_s =
        required_actuator_bandwidth_rad_s(bw_ctrl, bw_ratio);
    r.required_bandwidth_hz = omega_act_req_rad_s / TWO_PI;
    r.required_rate_dps = required_actuator_rate_dps(cap.delta_max_deg,
                                                     omega_act_req_rad_s);

    // Resolve actuator's own bandwidth from its dynamics order.
    r.actuator_bandwidth_hz = actuator_bandwidth_hz(cap.model_order,
                                                    cap.tau_servo_s,
                                                    cap.wn_rad_s);

    // ─── Margins per axis ────────────────────────────────────────────────
    const bool torque_inputs_ok =
        opts.hinge_moment_Nm > 0.0 && cap.torque_max_Nm > 0.0;
    const bool rate_inputs_ok =
        cap.delta_max_deg > 0.0 && cap.rate_max_dps > 0.0
        && r.required_rate_dps > 0.0;
    const bool bw_inputs_ok =
        r.actuator_bandwidth_hz > 0.0 && r.required_bandwidth_hz > 0.0;

    r.torque_margin    = compute_margin(cap.torque_max_Nm, r.required_torque_Nm);
    r.rate_margin      = compute_margin(cap.rate_max_dps, r.required_rate_dps);
    r.bandwidth_margin = compute_margin(r.actuator_bandwidth_hz,
                                        r.required_bandwidth_hz);

    r.torque_verdict    = classify(r.torque_margin,    torque_inputs_ok);
    r.rate_verdict      = classify(r.rate_margin,      rate_inputs_ok);
    r.bandwidth_verdict = classify(r.bandwidth_margin, bw_inputs_ok);

    r.overall_verdict = worst_verdict(r.torque_verdict,
                                      r.rate_verdict,
                                      r.bandwidth_verdict);

    r.torque_undersized    = (r.torque_verdict    == ActuatorMatchVerdict::Fail);
    r.rate_undersized      = (r.rate_verdict      == ActuatorMatchVerdict::Fail);
    r.bandwidth_undersized = (r.bandwidth_verdict == ActuatorMatchVerdict::Fail);

    return r;
}

const char* verdict_label(ActuatorMatchVerdict v) noexcept {
    switch (v) {
        case ActuatorMatchVerdict::Pass:         return "pass";
        case ActuatorMatchVerdict::Warn:         return "warn";
        case ActuatorMatchVerdict::Fail:         return "fail";
        case ActuatorMatchVerdict::NotEvaluated: return "not_evaluated";
    }
    return "not_evaluated";
}

}  // namespace jihad::design
