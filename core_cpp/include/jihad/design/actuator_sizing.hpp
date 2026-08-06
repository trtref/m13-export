/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/design/actuator_sizing.hpp — Sprint 3 GAPS §4 closure.
//
//
// Closes the actuator-sizing chain that was deferred in Sprint 2:
//   * §4.1  Hinge moment   → minimum actuator torque         (required_torque)
//   * §4.2  Control bw     → minimum actuator rate (°/s)     (required_rate)
//   * §4.3  Coupling check selected vs required               (evaluate_match)
//
// Background
// ----------
// Sprint 2 produced `ControlAuthorityResult.hinge_moment_Nm` per fin (a real
// physical demand on the servo). Sprint 2 stopped there — the wizard's
// actuator card showed the number but never compared it to the actuator
// chosen on the Hardware page. This header closes that gap with a deterministic,
// allocation-free comparison the UI + the cross-stage coupling rules can
// both consume.
//
// Formulas
// --------
//   τ_required = SF_torque · |M_h|                                       (§4.1)
//
//     SF_torque is the static safety factor applied to the worst-case
//     hinge moment. MIL-HDBK-516 §A.4 names "1.5 ultimate" as the standard
//     baseline for tactical missile actuators (NASA STD-5001A Cat-A). We
//     default to 1.5 and let designs override.
//
//   ω_actuator_required = K_bw_ratio · 2π · BW_control                   (§4.2)
//
//     The classic bandwidth-separation rule: the inner actuator loop must
//     be ≥ K_bw_ratio times the outer (control) loop, otherwise the
//     servo phase lag injects ≥ 30° at the control crossover and PID
//     stability margins disappear.
//     Stevens-Lewis §10.3 + Garnell §7.3: K_bw_ratio = 5 is industry
//     practice for missile autopilots.
//
//   rate_required_dps = δ_max_deg · ω_actuator_required                 (§4.2)
//
//     Slew rate at full-deflection sinusoidal command. Worst-case demand
//     for a sinusoidal δ(t) = δ_max·sin(ω_a·t) is δ_max·ω_a, in deg/s
//     since ω_a is rad/s and δ_max is deg.
//
//   actuator_bw_hz_first_order  = 1 / (2π · τ_servo)
//   actuator_bw_hz_second_order = ω_n / (2π)             (ζ ≥ 0.7 assumed)
//
// References
// ----------
// - MIL-HDBK-516B §A.4.4 (factor of safety on flight-critical actuators).
// - Stevens & Lewis, "Aircraft Control & Simulation", 3rd ed., §10.3.
// - Garnell, "Guided Weapon Control Systems", 2nd ed., §7.3.
// - NASA STD-5001A Cat-A (1.5× ultimate / 1.25× yield for actuator output).
//
// SR backing: SR-DSN-AUTH-001 (torque sizing), SR-DSN-AUTH-002 (rate sizing),
//             SR-DSN-AUTH-003 (R16 coupling rule).
//
// @req SR-DSN-AUTH-001 @req SR-DSN-AUTH-002 @req SR-DSN-AUTH-003

#pragma once

#include <string>

namespace jihad::design {

// -----------------------------------------------------------------------------
// Tunable defaults — exposed as constants so tests + UI can reference them.
// -----------------------------------------------------------------------------

/// Static torque safety factor (MIL-HDBK-516 §A.4 ultimate, 1.5×).
constexpr double DEFAULT_TORQUE_SAFETY_FACTOR = 1.5;

/// Bandwidth-separation ratio between actuator and control loop
/// (Stevens-Lewis §10.3 / Garnell §7.3 industry practice).
constexpr double DEFAULT_BANDWIDTH_RATIO = 5.0;

/// Default outer-control bandwidth (Hz) when caller has not yet picked one.
/// 5 Hz matches the threshold used by the R01 coupling rule in
/// `cross_stage_coupling.cpp` (high-bandwidth ⇒ SM ≥ 1.5 cal).
constexpr double DEFAULT_CONTROL_BANDWIDTH_HZ = 5.0;

/// Two-pi for converting Hz ↔ rad/s.
constexpr double TWO_PI = 6.283185307179586476925286766559;

// -----------------------------------------------------------------------------
// Inputs
// -----------------------------------------------------------------------------

/// Selected actuator's measured / datasheet capability — a strict subset of
/// `ActuatorSpec` (server side) so the C++ design layer is decoupled from
/// pybind / YAML. Caller fills these in from the actuator library entry the
/// vehicle picked in Stage 1.4.
struct ActuatorCapability {
    /// Stall / rated torque at nominal voltage, N·m. > 0 required.
    double torque_max_Nm = 0.0;
    /// Maximum slew rate at no-load, deg/s. > 0 required.
    double rate_max_dps = 0.0;
    /// Mechanical deflection limit (one-sided), deg. > 0 required.
    double delta_max_deg = 0.0;
    /// Servo dynamics order: 1 (first-order τ) or 2 (second-order ω_n).
    /// Anything else collapses to first-order using `tau_servo_s`.
    int model_order = 1;
    /// First-order time constant, s. Used when `model_order == 1`.
    double tau_servo_s = 0.0;
    /// Second-order natural frequency, rad/s. Used when `model_order == 2`.
    double wn_rad_s = 0.0;
    /// Identifier — for human-readable diagnostics only (pass-through).
    std::string id;
};

/// Per-call overrides — leave 0/NaN to use the default constants above.
struct ActuatorSizingOptions {
    /// Hinge-moment magnitude per fin at trim, N·m. Required (>0).
    /// Typically `std::abs(ControlAuthorityResult.hinge_moment_Nm)`.
    double hinge_moment_Nm = 0.0;
    /// Outer-loop control bandwidth, Hz. 0 → DEFAULT_CONTROL_BANDWIDTH_HZ.
    double control_bandwidth_hz = 0.0;
    /// Torque safety factor. 0 → DEFAULT_TORQUE_SAFETY_FACTOR.
    double torque_safety_factor = 0.0;
    /// Actuator-to-control bandwidth ratio. 0 → DEFAULT_BANDWIDTH_RATIO.
    double bandwidth_ratio = 0.0;
};

// -----------------------------------------------------------------------------
// Output
// -----------------------------------------------------------------------------

// CLOSED-ENUM (Rule #24): adding ActuatorMatchVerdict requires:
//   - actuator_sizing.cpp per-axis margin classification branch
//   - test_actuator_sizing.cpp + Page31Sensors design feedback
//   - DAL D reviewer pass (design-time actuator selection)
// Rationale: 4 verdicts cover the margin lattice (Pass margin≥20% / Warn
// <20% / Fail below requirement / NotEvaluated incomplete inputs).
// A new value = new margin policy.
/// Verdict applied per axis (torque OR rate). PASS = chosen actuator meets
/// the required margin. WARN = it meets the spec but with < 20% margin.
/// FAIL = it is below the requirement and must be replaced.
enum class ActuatorMatchVerdict {
    Pass,
    Warn,
    Fail,
    NotEvaluated,  ///< inputs incomplete (e.g. zero capability)
};

/// Both per-axis verdicts and the numbers that drove them. Fully
/// deterministic — two callers passing the same options + capability
/// must get bit-identical results (no allocations, no RNG).
struct ActuatorSizingResult {
    /// Required actuator torque (N·m) = SF · |hinge moment|.
    double required_torque_Nm = 0.0;
    /// Required actuator slew rate (deg/s) at full deflection.
    double required_rate_dps = 0.0;
    /// Required actuator bandwidth (Hz) = bandwidth_ratio · control_bw.
    double required_bandwidth_hz = 0.0;

    /// Resolved actuator bandwidth (Hz) — either 1/(2π·τ) or ω_n/(2π).
    double actuator_bandwidth_hz = 0.0;

    /// Margin = capability / requirement − 1.0. ≥ 0 means PASS.
    double torque_margin = 0.0;
    double rate_margin = 0.0;
    double bandwidth_margin = 0.0;

    ActuatorMatchVerdict torque_verdict = ActuatorMatchVerdict::NotEvaluated;
    ActuatorMatchVerdict rate_verdict = ActuatorMatchVerdict::NotEvaluated;
    ActuatorMatchVerdict bandwidth_verdict = ActuatorMatchVerdict::NotEvaluated;

    /// Worst of the three verdicts — drives the badge colour in the UI.
    ActuatorMatchVerdict overall_verdict = ActuatorMatchVerdict::NotEvaluated;

    /// Convenience flags surfaced for the wizard / R16 coupling rule.
    bool torque_undersized = false;     ///< torque_max < required_torque
    bool rate_undersized = false;       ///< rate_max < required_rate
    bool bandwidth_undersized = false;  ///< actuator_bw < required_bw
};

// -----------------------------------------------------------------------------
// Per-formula primitives — exposed for unit tests + WASM reuse.
// -----------------------------------------------------------------------------

/// Required actuator torque, N·m: τ_req = SF · |M_h|.
double required_actuator_torque_Nm(double hinge_moment_Nm,
                                   double safety_factor = DEFAULT_TORQUE_SAFETY_FACTOR);

/// Required actuator angular bandwidth, rad/s:
///   ω_act_req = K_ratio · 2π · BW_ctrl_hz.
double required_actuator_bandwidth_rad_s(double control_bandwidth_hz,
                                         double bandwidth_ratio = DEFAULT_BANDWIDTH_RATIO);

/// Required slew rate at full deflection, deg/s:
///   rate_req = δ_max_deg · ω_act_req.
double required_actuator_rate_dps(double delta_max_deg,
                                  double actuator_bandwidth_rad_s);

/// Resolve actuator bandwidth (Hz) given dynamics order.
///   First-order: 1 / (2π·τ).         Returns 0 if τ ≤ 0.
///   Second-order: ω_n / (2π).         Returns 0 if ω_n ≤ 0.
double actuator_bandwidth_hz(int model_order,
                             double tau_servo_s,
                             double wn_rad_s);

// -----------------------------------------------------------------------------
// Top-level entry point
// -----------------------------------------------------------------------------

/// Compute every Sprint 3 §4 metric for the given actuator capability + the
/// hinge-moment / control-bandwidth options. Returns a fully-filled
/// `ActuatorSizingResult`. When inputs are incomplete (hinge_moment ≤ 0 or
/// any capability ≤ 0) the helper returns NotEvaluated verdicts rather than
/// raising — design-time UI consumers should treat that as "spec incomplete".
[[nodiscard]] ActuatorSizingResult evaluate_actuator_match(
    const ActuatorCapability& cap,
    const ActuatorSizingOptions& opts);

/// Stable string name of a verdict — for telemetry / logging only.
const char* verdict_label(ActuatorMatchVerdict v) noexcept;

}  // namespace jihad::design
