/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/acceptance_metrics.hpp — Rule #17 acceptance-metric computation.
//
// Purpose
// -------
// Computes eight controller-acceptance figures of merit from a commanded
// normal-acceleration STEP on a canonical linear short-period airframe:
//
//   1. rise_time_s            — time to reach 90% of the step command
//   2. settling_time_s        — time to settle within ±2% of the command
//   3. overshoot_pct          — peak overshoot as % of the command
//   4. steady_state_error_pct — steady-state error as % of the command
//   5. cross_coupling_pct     — worst uncommanded-axis motion as % of command
//   6. command_to_motion_lag_ms — delay from command to first motion (ms)
//   7. gain_margin_db         — Bode gain margin of the open loop (≥ 6 dB)
//   8. phase_margin_deg       — Bode phase margin of the open loop (≥ 30°)
//
// Why a linear airframe (Rule #34 approximation)
// ----------------------------------------------
// The full 6-DOF simulator cannot measure a clean accel-step response: the
// synthetic aero leaves fin-control derivatives off by default to keep ~25
// closed-loop regression tests + the C++↔WASM parity bit-exact (Rule #20 /
// Rule #14), and the synthetic rocket's thrust-to-weight never reaches the
// flight phase that arms guidance. So acceptance is computed on a CANONICAL
// linear short-period airframe. This is an INTERNAL canonical plant; it is not
// Jackson's published Mach-3 example and its defaults must not be presented as
// published values. The linear-airframe assumption is the SINGLE acceptance
// approximation and is
// registered in docs/system/APPROXIMATION_REGISTRY.yaml with truth_source =
// the full 6-DOF acceptance run (future, once fin-control aero ships by
// default). The step response + GM/PM are EXACT on the linear model — no
// 2nd-order rule-of-thumb shortcut.
//
// References
// ----------
//   * Jackson, P. B. (2010). "Overview of Missile Flight Control Systems."
//     Johns Hopkins APL Technical Digest, Vol. 29, No. 1, Fig. 6 (three-loop),
//     Eq. 19 + Figs. 14-15 (Mach-3/α=10° published example), and pp. 16-17
//     (time/frequency FOM definitions and common GM/PM requirements).
//     `compute_jackson_published_benchmark` below reproduces that published
//     model; `compute_three_loop_acceptance` does not.
//   * Franklin, Powell, Emami-Naeini, "Feedback Control of Dynamic Systems"
//     — step-response metric definitions (rise / settling / overshoot).
//   * Nesline, F. W. & Zarchan, P. (1984). "Why Modern Controllers Can Go
//     Unstable in Practice." JGCD — three-loop tail-controlled airframe model.
//
// Scope
// -----
//   * Pure C++17 math; depends on Eigen + jihad/design/stability_analyzer.hpp.
//   * No flight footprint — `CATEGORY: design_only` in the .cpp.
//
// @req SR-DSN-ACCEPT-001, SR-DSN-ACCEPT-002, SR-DSN-ACCEPT-003

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/control.hpp"  // AutopilotBackend (generic black-box harness)

#include <stdexcept>
#include <vector>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Errors. Host-only design tool → std::runtime_error (no JIHAD_THROW_OR_TRAP).
// ---------------------------------------------------------------------------
class AcceptanceError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Six time-domain step-response metrics extracted from a sampled response.
// ---------------------------------------------------------------------------
struct StepResponseMetrics {
    Scalar rise_time_s = 0.0;
    Scalar settling_time_s = 0.0;
    Scalar overshoot_pct = 0.0;
    Scalar steady_state_error_pct = 0.0;
    Scalar cross_coupling_pct = 0.0;
    Scalar command_to_motion_lag_ms = 0.0;
};

// ---------------------------------------------------------------------------
// Eight canonical controller-acceptance metrics (mirrors the Python
// AcceptanceReport block byte-for-byte, Rule #14).
// ---------------------------------------------------------------------------
struct AcceptanceMetrics {
    Scalar rise_time_s = 0.0;
    Scalar settling_time_s = 0.0;
    Scalar overshoot_pct = 0.0;
    Scalar steady_state_error_pct = 0.0;
    Scalar cross_coupling_pct = 0.0;
    Scalar gain_margin_db = 0.0;
    Scalar phase_margin_deg = 0.0;
    Scalar command_to_motion_lag_ms = 0.0;
};

// ---------------------------------------------------------------------------
// Published Jackson Mach-3 / α=10° pitch-acceleration benchmark.
//
// Jackson publishes the complete linear transfer functions, actuator model,
// controller topology, and gains for this example (Eq. 19, Fig. 6, pp. 19-20).
// Keeping it separate from the repository's synthetic canonical plant avoids
// turning an internal tuning target into a false external baseline.
// ---------------------------------------------------------------------------
struct JacksonPitchAccelerationCase {
    Scalar mach = 3.0;
    Scalar alpha_deg = 10.0;
    Scalar az_numerator_gain = 0.2038;
    Scalar az_zero_rad_s = 34.3;
    Scalar airframe_pole_decay_rad_s = 0.56;
    Scalar airframe_pole_imag_rad_s = 9.32;
    Scalar q_numerator_gain = -131.0;
    Scalar q_zero_rad_s = 1.0;
    Scalar actuator_wn_rad_s = 150.0;
    Scalar actuator_zeta = 0.7;
    Scalar kdc = 1.1;
    Scalar ka = 4.5;
    Scalar ki = 14.3;
    Scalar kr = -0.37;
};

struct JacksonPublishedMetrics {
    Scalar steady_state_response = 0.0;
    Scalar time_constant_s = 0.0;
    Scalar overshoot_pct_of_steady_state = 0.0;
    Scalar minimum_response = 0.0;
    Scalar gain_margin_db = 0.0;
    Scalar phase_margin_deg = 0.0;
};

// Reconstructs Jackson Eq. 19 + the second-order actuator and closes the exact
// Fig. 6 feedback topology for a unit acceleration step. The time constant is
// the first 63.212% crossing of the analytically derived steady response;
// overshoot is relative to that steady response. GM/PM use the negative return
// ratio at the actuator-input break shown in Fig. 15.
JacksonPublishedMetrics compute_jackson_published_benchmark(
    const JacksonPitchAccelerationCase& published = {},
    Scalar dt_s = 0.0001,
    Scalar duration_s = 1.0);

// ---------------------------------------------------------------------------
// extract_step_metrics — pure time-series extractor (no airframe, no autopilot).
//
// Given a sampled step response, computes the 6 time-domain metrics by the
// textbook definitions (Franklin-Powell):
//   * rise        — first crossing of 0.9·command (linear interpolation).
//   * overshoot   — (peak − command)/command·100, 0 if no overshoot.
//   * settling    — last time |achieved − command| > 0.02·|command|.
//   * ss_error    — |command − final|/|command|·100 (final = mean of last 5%).
//   * cross_coup  — max|achieved_cross|/|command|·100 over the run.
//   * lag         — first time |achieved_primary| > 0.02·|command| (first motion).
//
// `t_s` strictly increasing, same length as the other vectors (≥ 4 samples).
// `command_value` is the step magnitude (the target, same units as achieved).
// `achieved_cross` may be empty → cross_coupling_pct = 0.
//
// Rule #12: NaN/Inf-safe. Throws AcceptanceError on malformed input
// (size mismatch, < 4 samples, non-finite command, |command| ≈ 0).
// ---------------------------------------------------------------------------
StepResponseMetrics extract_step_metrics(
    const std::vector<Scalar>& t_s,
    const std::vector<Scalar>& achieved_primary,
    const std::vector<Scalar>& achieved_cross,
    Scalar command_value);

// ---------------------------------------------------------------------------
// Canonical linear short-period airframe (synthetic internal stand-in).
//
// Dimensional short-period model, states [α (rad), q (rad/s)]:
//
//     α̇  = Z_alpha·α + q + Z_delta·δ
//     q̇  = M_alpha·α + M_q·q + M_delta·δ
//     a_z = -V·(Z_alpha·α + Z_delta·δ)      [normal acceleration, m/s²]
//
// Sign convention (stable tail-controlled missile, verified consistent):
//   * Z_alpha < 0 (lift slope), M_alpha < 0 (statically stable / restoring),
//     M_q < 0 (pitch damping), M_delta > 0 (positive δ ⇒ nose-up),
//     Z_delta > 0 (fin lift opposite to steady body lift ⇒ the tail-control
//     NON-MINIMUM-PHASE "wrong-way" initial dip).
//   * a_z DC gain w.r.t. δ is positive; a_z(0⁺) is negative (the NMP dip).
//
// Defaults define the repository's synthetic canonical plant. They are not
// values published by Jackson and carry no external-baseline claim.
// ---------------------------------------------------------------------------
struct AcceptanceAirframe {
    // Short-period ω_af = √(Z_α·M_q − M_α) ≈ 20 rad/s, ζ_af ≈ 0.5 — a realistic
    // tail-controlled missile airframe FASTER than the ~4 rad/s closed-loop
    // crossover so the accel loop is controller-dominated (Jackson §VII regime).
    // DC authority a_z/δ ≈ 470 m/s²/rad, q/δ ≈ 0.52 (steady turn kinematics).
    Scalar z_alpha = -1.0;    // 1/s   (lift slope, < 0)
    Scalar m_alpha = -381.0;  // 1/s²  (static stability, < 0 ⇒ ω_af≈21)
    Scalar m_q = -48.0;       // 1/s   (pitch damping, < 0 ⇒ well-damped short period)
    Scalar z_delta = 0.50;    // 1/s   (fin lift, > 0 ⇒ NMP dip)
    Scalar m_delta = 400.0;   // 1/s²  (fin control moment, > 0)
    Scalar velocity_mps = 900.0;  // m/s  (≈ Mach 3 at 10 km)
};

// ---------------------------------------------------------------------------
// Synthetic acceleration-autopilot gains (PI-on-accel + rate damping fed
// directly to the fin):
//
//   ε        = a_cmd − a_z                  (acceleration error, m/s²)
//   ẋ_I      = ε                            (integrator)
//   δ_cmd    = Ka·ε + Ki·x_I − Kr·q         (P + I on accel error − rate damping)
//   δ̇       = (δ_cmd − δ)/τ_actuator        (first-order fin servo)
//
// UNIT/SCALE NOTE (Rule #25): these gains are this-topology-specific (Ka in
// rad/(m/s²), Ki in rad/(m/s²·s), Kr in rad/(rad/s)=s). They are NOT Jackson's
// printed Kdc=1.1/Ka=4.5/Ki=14.3/Kr=-0.37 — those are for Fig. 6 and the
// published Eq. 19 airframe. No equivalence is claimed between these internal
// gains and Jackson's benchmark.
// ---------------------------------------------------------------------------
struct ThreeLoopGains {
    Scalar ka = 0.00035;           // rad/(m/s²)   proportional accel→fin
    Scalar ki = 0.0077;            // rad/(m/s²·s) integral accel→fin
    Scalar kr = 0.030;             // s            rate damping q→fin
    Scalar actuator_tau_s = 0.008; // internal first-order fin-servo lag
};

// ---------------------------------------------------------------------------
// compute_three_loop_acceptance — the 8 metrics for a three-loop autopilot.
//
//   1. Builds the 4-state closed loop [α, q, x_I, δ] (airframe + integrator +
//      actuator), integrates a `command_g`·g₀ normal-accel step with RK4, and
//      extracts the 6 time-domain metrics from the achieved-accel series.
//   2. Builds the open-loop L(s) (accel loop broken at the accelerometer) and
//      computes GM/PM via jihad::design::gain_margin / phase_margin.
//
// `command_g` is the step magnitude in g (e.g. 10.0). `dt_s` is the
// integration step (≤ 1 ms recommended). `duration_s` must cover settling.
//
// Cross-coupling for a single-axis linear model is 0 by construction; the
// caller (a future 3-axis variant) supplies the cross series. Here it is 0.
//
// Rule #12: throws AcceptanceError on non-finite gains / airframe, dt ≤ 0,
// duration ≤ 0, or zero command.
// ---------------------------------------------------------------------------
AcceptanceMetrics compute_three_loop_acceptance(
    const AcceptanceAirframe& airframe,
    const ThreeLoopGains& gains,
    Scalar command_g = 10.0,
    Scalar dt_s = 0.0005,
    Scalar duration_s = 4.0);

// ---------------------------------------------------------------------------
// Generic black-box acceptance harness (Rule #17 controller coverage).
//
// The three-loop autopilot is an ACCELERATION autopilot (it closes a loop on
// measured normal acceleration), so its 8 metrics characterise an accel STEP
// (compute_three_loop_acceptance above). The other production controllers —
// pid-cascade, lqr, h-infinity, sliding-mode, linear-mpc, nonlinear-mpc — are
// attitude+rate INNER loops (they track quat_cmd / omega_cmd and emit a body
// moment), and dynamic-inversion (INDI) tracks a body ANGULAR-ACCELERATION
// command. They do NOT close an acceleration loop, so "accel-step acceptance"
// does not physically apply to them.
//
// This harness characterises each such controller by the variable it ACTUALLY
// tracks (Rule #36 — no metric is presented as something it is not; the caller
// surfaces the AcceptanceCommandKind alongside the numbers). It runs the REAL
// controller object (no fabricated per-controller loop model, Rule #36) in a
// closed loop on a canonical rigid-body pitch plant, and measures the open-loop
// gain/phase margins by a consistent sinusoidal injection of the controller
// (its true K(jω)) multiplied by the analytic plant G(jω).
//
// The canonical pitch plant (unit inertia by default) matches the design
// assumption the production controllers ship with (e.g. LqrControllerParams::
// make_default is a unit-inertia double integrator); the light aero pitch-
// damping is the single Rule #34 approximation, registered in
// docs/system/APPROXIMATION_REGISTRY.yaml::acceptance_generic.
// ---------------------------------------------------------------------------

// CLOSED-ENUM (Rule #24): adding AcceptanceCommandKind requires:
//   - acceptance_metrics.cpp::acceptance_command_kind_name() switch
//   - compute_generic_acceptance/three_loop_acceptance branch + Page42Verify
//   - Rule #36 output-provenance: the kind disclosed on the wire so the 8
//     metrics are never mis-read as an accel response
//   - DAL D reviewer pass (design-time acceptance metrics)
// Rationale: 3 kinds (NormalAccel / Attitude / AngularAccel) cover the
// canonical autopilot-tracked variables — accel autopilots (three-loop),
// attitude+rate inner loops (PID/LQR/H∞/SMC/LMPC/NMPC), angular-accel
// inner loops (dynamic-inversion / INDI). A new kind = new controller
// class with its own tracked variable.
// The physical variable a controller tracks — disclosed on the wire so the 8
// metrics are never read as an accel response when they are an attitude/rate
// response (Rule #36).
enum class AcceptanceCommandKind {
    NormalAccel,   // acceleration autopilot — a_z step (three-loop)
    Attitude,      // attitude+rate inner loop — pitch θ step (pid/lqr/h∞/smc/lmpc/nmpc)
    AngularAccel,  // angular-accel inner loop — q̇ step (dynamic-inversion / INDI)
};

const char* acceptance_command_kind_name(AcceptanceCommandKind k) noexcept;

// Canonical rigid-body pitch plant driven by the controller's body moment:
//   θ̇ = q ;  q̇ = moment_y / inertia_kgm2 + pitch_damping · q
// Unit inertia is the controllers' design assumption; pitch_damping (< 0) is a
// light aero restoring/damping term (the single Rule #34 approximation here).
struct AcceptancePitchPlant {
    Scalar inertia_kgm2 = 1.0;    // I_yy (kg·m²) — unit-inertia design stand-in
    Scalar pitch_damping = -0.5;  // 1/s aero pitch damping (< 0, stable)
};

// Run only the time-domain step portion of the generic harness.  This is the
// correct primitive when a caller will replace GM/PM with margins measured on
// the run vehicle's own trajectory.  It avoids the independent canonical
// frequency sweep (millions of controller evaluations at low frequency)
// without weakening any returned metric: this function has no GM/PM fields.
//
// Validation and step-response semantics are identical to
// compute_generic_acceptance().
StepResponseMetrics compute_generic_step_response(
    jihad::gnc::AutopilotBackend& controller,
    AcceptanceCommandKind kind,
    const AcceptancePitchPlant& plant = {},
    Scalar command_value = 0.1,
    Scalar dt_s = 0.0005,
    Scalar duration_s = 4.0);

// Run the REAL controller on the canonical pitch plant and return the 8
// canonical metrics for a step in its tracked variable:
//   * Attitude     → command_value is a pitch attitude step (rad).
//   * AngularAccel → command_value is a body pitch angular-accel step (rad/s²).
//   * NormalAccel  → rejected (use compute_three_loop_acceptance for the accel
//                    autopilot; this harness is for the inner-loop controllers).
//
// Rule #12: throws AcceptanceError on non-finite plant, dt ≤ 0, duration ≤ 0,
// zero/non-finite command, or NormalAccel kind.
AcceptanceMetrics compute_generic_acceptance(
    jihad::gnc::AutopilotBackend& controller,
    AcceptanceCommandKind kind,
    const AcceptancePitchPlant& plant = {},
    Scalar command_value = 0.1,
    Scalar dt_s = 0.0005,
    Scalar duration_s = 4.0);

}  // namespace jihad::design
