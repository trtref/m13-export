/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/gimbal_control.hpp — PI controller around GimbalDynamics
// (J-R11.3.2).
//
//
// Purpose
// -------
// Wraps the `GimbalDynamics` primitive (J-R11.3.1) with a closed-loop
// PI controller that drives the gimbal angles toward a commanded
// line-of-sight direction. The controller subtracts the current
// gimbal angle from the commanded target angle, accumulates the error
// through an integrator (with anti-windup clamping when the dynamics
// primitive reports saturation), and emits a torque command for the
// next step.
//
// Per-axis structure (i ∈ {AZ, EL}, mirrored on the elevation axis):
//
//     err   = θ_cmd[i] − θ_actual[i]
//     I[i] += err · dt        (gated by conditional anti-windup —
//                              frozen when last verdict[i] ∈
//                              {SlewLimited, AccelLimited})
//     I[i]  ∈ [−integrator_clamp, +integrator_clamp]   (hard clamp)
//     τ_cmd[i] = Kp[i] · err + Ki[i] · I[i]
//     // then GimbalDynamics integrates:
//     //   J·θ̈ + c·θ̇ + k·θ = τ_cmd[i] − (1−iso)·J·α_body[i]
//     //                       + κ·J·θ̇_other·θ̇_self
//
// References
// ----------
//   * Hilkert, J. M., "Inertially Stabilized Platform Technology —
//     Concepts and Principles", IEEE Control Systems Magazine,
//     Vol. 28, No. 1, February 2008, pp. 26–46 §III — closed-loop
//     architecture for inertially-stabilised platforms; cascaded
//     rate + position loops (this module ships the position-only
//     flavour and exposes the rate hook for future extensions).
//   * Garnell, P., "Guided Weapon Control Systems", 2nd ed.,
//     Pergamon Press, 1980, Chapter 12 §12.3 — typical PI gains
//     for tactical seeker heads, Kp ≈ 80–200 N·m/rad and
//     Ki ≈ 20–100 N·m/(rad·s) for J ≈ 5 g·m² inertia heads.
//   * Zarchan, P., "Tactical and Strategic Missile Guidance",
//     6th ed., AIAA Progress in Astronautics and Aeronautics
//     Vol. 239, 2012, Chapter 16 §16.3 — gimbal slew-rate
//     budgeting against PN terminal-homing demands.
//   * Bohn, C. & Atherton, D. P., "An Analysis Package Comparing
//     PID Anti-Windup Strategies", IEEE Control Systems Magazine,
//     Vol. 15, No. 2, April 1995, pp. 34–40 — the conditional-
//     integration anti-windup pattern used here ("freeze the
//     integrator while the actuator is saturated").
//
// Design notes
// ------------
//   * Pure value types + free functions (mirrors `gimbal_dynamics.hpp`).
//   * Anti-windup uses the dynamics primitive's verdict from the
//     PREVIOUS step (cached on `GimbalControlState`). Any of
//     {SlewLimited, AccelLimited} freezes the integrator on that
//     axis until the verdict returns to Nominal. `Stalled` and
//     `InstabilityRisk` also freeze (the integrator cannot help
//     when the gimbal is at a mechanical stop or diverging).
//   * State holds the integrators + last commanded angles + cached
//     verdicts. Each `step_gimbal_control()` is deterministic given
//     the same (spec, state, inputs).
//   * No internal RNG, no transcendentals on the hot path beyond
//     the optional `los_unit_to_az_el` helper which uses `atan2` +
//     `sqrt` (both bit-exact under `-ffp-contract=off`).
//   * `step_gimbal_control()` can throw `GimbalDynamicsError` ONLY
//     when the wrapped `GimbalSpec` fails `validate_gimbal_spec` —
//     i.e. the caller passed an invalid mechanical spec. With a
//     valid spec the function does not throw.
//   * `los_unit_to_az_el()` is declared `inline` so consumers in
//     `flight_optional` translation units (e.g. `seeker_model.cpp`)
//     can call it without pulling `gimbal_control.cpp` itself into
//     the flight library. The full PI controller stays
//     `design_only`.
//
// @req SR-DSN-GIMBAL-CTRL-001 — PI controller wrapping GimbalDynamics
//                                with conditional-integration anti-
//                                windup, per-axis Kp/Ki, integrator
//                                hard-clamp and verdict cascade.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gimbal_dynamics.hpp"

#include <cmath>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// GimbalControlSpec — PI gains, integrator clamp and the wrapped
// mechanical model. Per-axis gains are exposed as separate scalars
// (rather than `std::array<Scalar, 2>`) so spec literals stay
// readable in tests and YAML round-trips.
// ---------------------------------------------------------------------------
struct GimbalControlSpec {
    /// Proportional gain on the azimuth axis (N·m / rad).
    Scalar kp_az = 100.0;
    /// Integral gain on the azimuth axis (N·m / (rad·s)).
    Scalar ki_az = 30.0;
    /// Proportional gain on the elevation axis (N·m / rad).
    Scalar kp_el = 100.0;
    /// Integral gain on the elevation axis (N·m / (rad·s)).
    Scalar ki_el = 30.0;

    /// Hard clamp on the integrator state (rad·s). Beyond this the
    /// integrator is clipped — this is the safety net BEYOND the
    /// dynamics-verdict-driven freezing. 0.5 rad·s with default
    /// Ki = 30 caps the integral contribution to ±15 N·m which sits
    /// comfortably inside the ±25 N·m mechanical envelope of the
    /// default tactical-seeker gimbal (J = 5 g·m², accel_max =
    /// 50 rad/s² ⇒ τ_max = 0.25 N·m for the seeker spec used in
    /// `test_gimbal_dynamics.cpp`).
    Scalar integrator_clamp = 0.5;

    /// The wrapped mechanical model. Copied here so a single
    /// `GimbalControlSpec` is the only thing callers pass around.
    GimbalSpec dynamics;
};

// ---------------------------------------------------------------------------
// GimbalControlState — persistent state across `step_gimbal_control`
// calls. Caller is responsible for initialising via
// `make_default_control_state()` (or zero-init for the trivially-
// constructible fields).
//
// The previous-step verdicts are cached HERE rather than read from
// `dynamics.last_*` because `GimbalState` (the primitive) does NOT
// carry verdict history — it only holds (θ, θ̇). Anti-windup needs
// the previous-step decision to freeze the integrator on the same
// tick that the dynamics reported saturation.
// ---------------------------------------------------------------------------
struct GimbalControlState {
    /// Mechanical state of the gimbal — (θ, θ̇) per axis.
    GimbalState dynamics;

    /// Integral accumulator on the azimuth axis (rad·s).
    Scalar integrator_az = 0.0;
    /// Integral accumulator on the elevation axis (rad·s).
    Scalar integrator_el = 0.0;

    /// Last commanded azimuth angle (rad). Useful for caller-side
    /// jitter monitoring or for the "did the operator move the
    /// reticule this tick?" diagnostic in tooling.
    Scalar last_cmd_az_rad = 0.0;
    /// Last commanded elevation angle (rad).
    Scalar last_cmd_el_rad = 0.0;

    /// Verdict reported by the dynamics primitive on the PREVIOUS
    /// step, per axis. Drives the anti-windup freeze for the
    /// current step. Initial value `Nominal` means the first step
    /// runs with the integrator unfrozen — caller intuition matches
    /// "start fresh, accumulate from zero".
    GimbalVerdict last_verdict_az = GimbalVerdict::Nominal;
    GimbalVerdict last_verdict_el = GimbalVerdict::Nominal;
};

/// Zero-init helper. The default-constructed state is already
/// well-defined (POD with zeroed scalars and Nominal verdicts), but
/// this entry point exists for symmetry with the rest of the GNC
/// API where every primitive has a `make_default_*_state()`
/// constructor.
GimbalControlState make_default_control_state() noexcept;

// ---------------------------------------------------------------------------
// GimbalControlInputs — per-step set-points and disturbance.
// ---------------------------------------------------------------------------
struct GimbalControlInputs {
    /// Desired gimbal angles (rad, body frame). Body-frame
    /// convention: +X forward, +Y right, +Z down; azimuth = yaw
    /// about body-Z, elevation = pitch about body-Y, positive
    /// elevation lifts the nose (matches `seeker_model.cpp::in_fov`).
    Scalar target_az_rad = 0.0;
    Scalar target_el_rad = 0.0;

    /// Vehicle angular acceleration projected onto each gimbal
    /// axis (rad/s²). Forwarded verbatim to `GimbalDynamics` for
    /// body-isolation compensation (multiplied by `(1 − iso)·J`
    /// inside the primitive).
    Scalar body_alpha_az_rad_s2 = 0.0;
    Scalar body_alpha_el_rad_s2 = 0.0;

    /// Integration timestep (seconds). Typical 200 Hz seeker
    /// servo loop = 5 ms. The dynamics primitive uses semi-
    /// implicit Euler internally — caller must keep dt comfortably
    /// below the smallest natural period (factor of ~10 is plenty
    /// for tactical bandwidths around ω_n ≈ 20 rad/s).
    Scalar dt_s = 0.005;
};

// ---------------------------------------------------------------------------
// GimbalControlVerdict — closed-loop verdict.
//
// Strictly broader than `GimbalVerdict` because the controller can
// be in `Slewing` (catching up to a target) even when the dynamics
// primitive reports `Nominal`. The cascade order matches the
// failure severity:
//
//     Tracking  (best)
//     Slewing
//     Saturated
//     Stalled
//     Instability (worst)
//
// Integer order of the enum corresponds to severity so the verdict
// cascade across two axes can pick the worst with `std::max` on
// `static_cast<int>(...)`.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding GimbalControlVerdict requires:
//   - gimbal_control.cpp PI step verdict branch + cascade across axes
//   - test_gimbal_control.cpp + guidance handover policy
//   - DAL B reviewer pass (drives gimbal health → lock-handover decision)
// Rationale: 5 verdicts cover the gimbal control health lattice ordered
// by severity (Tracking → Slewing → Saturated → Stalled → Instability).
// Integer values ARE the severity index used by `std::max` cascade —
// renumbering breaks the cascade math. A new value = new mechanical
// failure mode, not an enum extension.
enum class GimbalControlVerdict {
    Tracking    = 0,  ///< |err| ≤ tracking_threshold AND dynamics Nominal
    Slewing     = 1,  ///< |err| > tracking_threshold AND dynamics Nominal
    Saturated   = 2,  ///< dynamics ∈ {SlewLimited, AccelLimited}
    Stalled     = 3,  ///< dynamics == Stalled (mechanical hard-stop)
    Instability = 4,  ///< dynamics == InstabilityRisk
};

// ---------------------------------------------------------------------------
// GimbalControlResult — output of one PI step.
// ---------------------------------------------------------------------------
struct GimbalControlResult {
    /// Worst-case verdict across both axes (see cascade order in
    /// `GimbalControlVerdict`).
    GimbalControlVerdict verdict = GimbalControlVerdict::Tracking;

    /// Mirror of the wrapped dynamics step output. Carries the
    /// post-step (θ, θ̇), per-axis dynamics verdict, applied
    /// torque, and θ̈.
    GimbalStepResult dynamics_result;

    /// Per-axis tracking error AT the time of the decision
    /// (target − current angle BEFORE the step). Rad.
    Scalar error_az_rad = 0.0;
    Scalar error_el_rad = 0.0;

    /// PI-output torque commands emitted on this step (N·m).
    /// These are the values FED to `GimbalDynamics`, BEFORE the
    /// primitive's own accel/slew clamping.
    Scalar tau_cmd_az = 0.0;
    Scalar tau_cmd_el = 0.0;
};

// ---------------------------------------------------------------------------
// step_gimbal_control — advance the controller + dynamics by one dt.
//
// Algorithm (per axis):
//   1. err   = target − state.dynamics.theta_rad
//   2. freeze = is_saturated(state.last_verdict)
//             — true when verdict ∈ {SlewLimited, AccelLimited,
//               Stalled, InstabilityRisk}.
//   3. if !freeze: integrator += err · dt
//                  integrator  = clamp(integrator,
//                                       ±spec.integrator_clamp)
//   4. τ_cmd = Kp · err + Ki · integrator
//   5. Forward (τ_cmd, body_alpha, dt) to `step_gimbal` — receive
//      `GimbalStepResult` and copy `new_state` into
//      `state.dynamics`.
//   6. Cache the new per-axis verdicts into `state.last_verdict_*`.
//   7. Cascade the two-axis verdicts into the `GimbalControlVerdict`
//      report. If the worst is `Tracking` but |err| exceeds a 1°
//      threshold, the verdict flips to `Slewing` (visual indicator
//      that the controller is still catching up).
//
// Throws
// ------
//   `GimbalDynamicsError` — only when `spec.dynamics` fails
//   `validate_gimbal_spec()` (axis_inertia ≤ 0, etc.) or when
//   `inputs.dt_s ≤ 0`. With a valid spec and dt the function does
//   not throw.
// ---------------------------------------------------------------------------
[[nodiscard]] GimbalControlResult step_gimbal_control(
    const GimbalControlSpec& spec,
    GimbalControlState&      state,
    const GimbalControlInputs& inputs);

// ---------------------------------------------------------------------------
// AzEl — convenience pair carrying (azimuth, elevation) in radians.
// ---------------------------------------------------------------------------
struct AzEl {
    Scalar az_rad = 0.0;
    Scalar el_rad = 0.0;
};

// ---------------------------------------------------------------------------
// los_unit_to_az_el — convert a body-frame LOS unit vector into
// the (azimuth, elevation) pair that the gimbal needs to point at.
//
// Body-frame convention: +X forward, +Y right, +Z down (matches
// `seeker_model::in_fov`). Definitions:
//
//     az = atan2(LOS.y, LOS.x)
//     el = atan2(−LOS.z, sqrt(LOS.x² + LOS.y²))
//
// Sanity checks:
//   * LOS = ( 1, 0,  0) → az =  0,      el =  0
//   * LOS = ( 0, 1,  0) → az = +π/2,    el =  0
//   * LOS = ( 0, 0,  1) → az =  0,      el = −π/2   (straight down)
//   * LOS = ( 0, 0, −1) → az =  0,      el = +π/2   (straight up)
//
// Declared `inline` so consumers in `flight_optional` translation
// units (e.g. `seeker_model.cpp`) can use the helper without
// linking against `gimbal_control.cpp` itself (which is
// `design_only`). The body of the function is pure arithmetic.
// ---------------------------------------------------------------------------
inline AzEl los_unit_to_az_el(Scalar los_x,
                              Scalar los_y,
                              Scalar los_z) noexcept
{
    AzEl out;
    out.az_rad = std::atan2(los_y, los_x);
    out.el_rad = std::atan2(-los_z,
                            std::sqrt(los_x * los_x + los_y * los_y));
    return out;
}

}  // namespace jihad::gnc
