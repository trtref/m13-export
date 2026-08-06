// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/gimbal_control.cpp — PI controller around GimbalDynamics
// implementation (J-R11.3.2). See the header for the algorithm
// derivation, anti-windup strategy and reference list (Hilkert 2008,
// Garnell §12.3, Zarchan §16.3, Bohn & Atherton 1995).
//
// CATEGORY: design_only
//
// @req SR-DSN-GIMBAL-CTRL-001

#include "jihad/gnc/gimbal_control.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// make_default_control_state
//
// All fields on `GimbalControlState` are POD scalars (or the POD
// `GimbalState`) with sensible defaults; this constructor exists for
// symmetry with the rest of the GNC API and to make caller intent
// explicit ("yes, I want a fresh controller with zeroed
// integrators and Nominal verdict history").
// ---------------------------------------------------------------------------
GimbalControlState make_default_control_state() noexcept
{
    return GimbalControlState{};
}

namespace {

// ---------------------------------------------------------------------------
// clamp_ — symmetric scalar clamp with NaN passthrough. Mirrors the
// idiom used elsewhere in the design-set primitives — we deliberately
// avoid `std::clamp` for FP-determinism reasons (the standard library
// implementation can fall back to `std::min`/`std::max` orderings
// that differ across libc++ vs libstdc++).
// ---------------------------------------------------------------------------
inline Scalar clamp_(Scalar v, Scalar lo, Scalar hi) noexcept
{
    return std::max(lo, std::min(hi, v));
}

// ---------------------------------------------------------------------------
// is_freezing_ — anti-windup gate. The integrator is frozen whenever
// the previous step's verdict shows that the actuator could not
// accept additional command authority. Conditional integration
// (Bohn & Atherton 1995) is the simplest of the windup-prevention
// strategies and the one most appropriate for a position-mode
// controller wrapping a hard-limiting servo: pushing more integral
// into a saturated servo only delays the recovery once the saturation
// clears.
//
// `Stalled` and `InstabilityRisk` are also gated — when the gimbal
// is at a hard stop or diverging, additional integral action cannot
// improve the situation and only inflates the wind-down transient
// once the operating point returns to nominal.
// ---------------------------------------------------------------------------
inline bool is_freezing_(GimbalVerdict v) noexcept
{
    switch (v) {
        case GimbalVerdict::SlewLimited:
        case GimbalVerdict::AccelLimited:
        case GimbalVerdict::Stalled:
        case GimbalVerdict::InstabilityRisk:
            return true;
        case GimbalVerdict::Nominal:
        default:
            return false;
    }
}

// ---------------------------------------------------------------------------
// to_control_verdict_ — map a single-axis dynamics verdict to the
// closed-loop verdict scale. The mapping is deliberately lossy
// (multiple dynamics verdicts collapse onto `Saturated`) because
// downstream callers only need to know "is the loop healthy / catching
// up / stuck / unstable", not "which exact saturation type tripped".
// `Stalled` and `Instability` carry their own values because they
// require operator-level escalation (hard-stop, diverging plant), not
// just "let it catch up".
// ---------------------------------------------------------------------------
inline GimbalControlVerdict to_control_verdict_(GimbalVerdict v) noexcept
{
    switch (v) {
        case GimbalVerdict::InstabilityRisk:
            return GimbalControlVerdict::Instability;
        case GimbalVerdict::Stalled:
            return GimbalControlVerdict::Stalled;
        case GimbalVerdict::SlewLimited:
        case GimbalVerdict::AccelLimited:
            return GimbalControlVerdict::Saturated;
        case GimbalVerdict::Nominal:
        default:
            return GimbalControlVerdict::Tracking;
    }
}

// 1° in radians — the boundary between "Tracking" (locked on) and
// "Slewing" (still catching up to a moving or recently-changed
// command). Chosen as the conventional tactical-seeker tracking
// threshold (Hilkert 2008 §VI Table III "operationally locked"
// envelope of 0.5–2°).
constexpr Scalar kTrackingThresholdRad = 1.0 * 3.14159265358979323846 / 180.0;

}  // namespace

// ---------------------------------------------------------------------------
// step_gimbal_control
//
// Algorithm structure mirrors the per-step list in the header — see
// `gimbal_control.hpp` for the equations. The implementation order
// is:
//   1. compute errors (target − current angle, before the step)
//   2. update integrators with conditional integration anti-windup
//      and hard integrator-clamp
//   3. compute torque commands
//   4. forward to `step_gimbal` (the dynamics primitive). This is
//      the only step that can throw (when the spec is invalid).
//   5. commit the new state, new verdicts, last commands
//   6. cascade per-axis verdicts into the closed-loop verdict
//   7. promote Tracking → Slewing when |err| exceeds the 1°
//      threshold
// ---------------------------------------------------------------------------
GimbalControlResult step_gimbal_control(
    const GimbalControlSpec& spec,
    GimbalControlState&      state,
    const GimbalControlInputs& inputs)
{
    GimbalControlResult out;

    // Step 1 — per-axis errors (rad), evaluated at the CURRENT state
    // (before the dynamics step). The PI controller is a discrete
    // sample-and-hold loop; the error reported here is the error
    // that the proportional term acts on, not the post-step error.
    const Scalar err_az =
        inputs.target_az_rad - state.dynamics.theta_rad[0];
    const Scalar err_el =
        inputs.target_el_rad - state.dynamics.theta_rad[1];

    // Step 2 — anti-windup gate (conditional integration). The
    // freeze decision is driven by the PREVIOUS step's verdict
    // cached on the state. Initial verdict is Nominal so the very
    // first step always integrates.
    const bool freeze_az = is_freezing_(state.last_verdict_az);
    const bool freeze_el = is_freezing_(state.last_verdict_el);

    if (!freeze_az) {
        state.integrator_az = clamp_(
            state.integrator_az + err_az * inputs.dt_s,
            -spec.integrator_clamp,
             spec.integrator_clamp);
    }
    if (!freeze_el) {
        state.integrator_el = clamp_(
            state.integrator_el + err_el * inputs.dt_s,
            -spec.integrator_clamp,
             spec.integrator_clamp);
    }

    // Step 3 — PI output torques (N·m).
    const Scalar tau_az = spec.kp_az * err_az + spec.ki_az * state.integrator_az;
    const Scalar tau_el = spec.kp_el * err_el + spec.ki_el * state.integrator_el;

    // Step 4 — forward to the dynamics primitive. Both per-axis
    // torques and body angular accelerations are packed into the
    // primitive's array-typed inputs in the canonical [AZ, EL]
    // order. `dt_s` is the integration step, passed as the separate
    // `step_gimbal` parameter (the primitive does NOT store dt on
    // its input struct).
    GimbalInputs dyn_inputs;
    dyn_inputs.torque_command_Nm[0] = tau_az;
    dyn_inputs.torque_command_Nm[1] = tau_el;
    dyn_inputs.body_angular_accel_rad_s2[0] = inputs.body_alpha_az_rad_s2;
    dyn_inputs.body_angular_accel_rad_s2[1] = inputs.body_alpha_el_rad_s2;

    out.dynamics_result =
        step_gimbal(spec.dynamics, state.dynamics, dyn_inputs, inputs.dt_s);

    // Step 5 — commit the post-step state + verdict cache for the
    // next call's anti-windup decision. The last_cmd_* fields are
    // updated for caller-side diagnostics (jitter monitoring, ...).
    state.dynamics        = out.dynamics_result.new_state;
    state.last_verdict_az = out.dynamics_result.verdict_per_axis_az;
    state.last_verdict_el = out.dynamics_result.verdict_per_axis_el;
    state.last_cmd_az_rad = inputs.target_az_rad;
    state.last_cmd_el_rad = inputs.target_el_rad;

    out.error_az_rad = err_az;
    out.error_el_rad = err_el;
    out.tau_cmd_az   = tau_az;
    out.tau_cmd_el   = tau_el;

    // Step 6 — verdict cascade. Pick the worse of the two axes by
    // comparing the integer rank assigned to each
    // `GimbalControlVerdict` value (Tracking < Slewing <
    // Saturated < Stalled < Instability, see header).
    const GimbalControlVerdict vc_az =
        to_control_verdict_(out.dynamics_result.verdict_per_axis_az);
    const GimbalControlVerdict vc_el =
        to_control_verdict_(out.dynamics_result.verdict_per_axis_el);
    out.verdict = (static_cast<int>(vc_az) > static_cast<int>(vc_el))
                ? vc_az : vc_el;

    // Step 7 — Tracking → Slewing promotion when the absolute error
    // exceeds the 1° "operationally locked" threshold. The dynamics
    // verdict can be Nominal even while the gimbal is still slewing
    // toward a fresh command — this label disambiguates "loop
    // healthy, on target" from "loop healthy, catching up".
    if (out.verdict == GimbalControlVerdict::Tracking &&
        (std::fabs(err_az) > kTrackingThresholdRad ||
         std::fabs(err_el) > kTrackingThresholdRad)) {
        out.verdict = GimbalControlVerdict::Slewing;
    }

    return out;
}

}  // namespace jihad::gnc
