/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/gimbal_dynamics.hpp — Two-axis gimbal dynamics primitive
// (J-R11.3.1).
//
// Purpose
// -------
// First primitive in track R11.3 (Gimbal Dynamics). Models the
// mechanical response of a two-axis (azimuth, elevation)
// inertially-stabilised seeker head as a pair of coupled damped
// second-order systems with body-isolation, hard slew/acceleration
// saturation, mechanical-stop angle limits, and cross-axis
// gyroscopic coupling.
//
// Governing equation per axis (Ekstrand 2001 §III, Hilkert 2008 §II,
// Garnell §12.2):
//
//     J · θ̈ + c · θ̇ + k · θ = τ_cmd − (1 − iso) · J · α_body
//                              + τ_cross
//
// where
//     J        — axis inertia (kg·m²)
//     c        — viscous damping (N·m·s/rad)
//     k        — spring restoring constant (N·m/rad)
//     τ_cmd    — torque commanded by the gimbal servo (N·m)
//     iso      — body-isolation factor in [0, 1]; 1 = perfect
//                isolation, 0 = rigid coupling
//     α_body   — vehicle angular acceleration on this axis (rad/s²)
//     τ_cross  — simplified cross-axis gyroscopic torque
//                  κ · J · θ̇_other · θ̇_self
//                with cross_coupling_factor κ ∈ [0, 1]
//
// The resulting θ̈ is clamped to ±accel_max (torque saturation), the
// integrated θ̇ to ±slew_rate_max (rate saturation), and θ to
// ±angle_limit (hard mechanical stop). Each saturation type maps to
// a distinct value of `GimbalVerdict`.
//
// Distinction from sibling primitives
// -----------------------------------
//   * `CameraIntrinsics` (J-R11.0.1) — the lens itself: maps pixel
//     coordinates to world rays. Does not move.
//   * `PsfModel` (J-R11.0.2) — optical spread of a point source on
//     the focal plane. Does not move.
//   * `GimbalDynamics` (this file) — the *head that moves*. Models
//     how the line-of-sight rotates under servo torque commands and
//     vehicle vibration. Feeds the LOS-rate signal that downstream
//     guidance laws (e.g. proportional navigation) consume.
//
// References
// ----------
//   * Ekstrand, B., "Equations of Motion for a Two-Axes Gimbal
//     System", IEEE Transactions on Aerospace and Electronic
//     Systems, Vol. 37, No. 3, July 2001, pp. 1083–1091 — Lagrangian
//     derivation of the cross-coupled torque equations underpinning
//     the gyroscopic term used here.
//   * Hilkert, J. M., "Inertially Stabilized Platform Technology —
//     Concepts and Principles", IEEE Control Systems Magazine,
//     Vol. 28, No. 1, February 2008, pp. 26–46 — body-isolation
//     transmissibility, mechanical-disturbance model, and typical
//     mechanical-platform isolation values (0.85–0.98) that the
//     default `body_isolation_factor = 0.95` is taken from.
//   * Zarchan, P., "Tactical and Strategic Missile Guidance", 6th
//     ed., AIAA Progress in Astronautics and Aeronautics Vol. 239,
//     2012, Chapter 16 — seeker dynamics, slew-rate limiting and
//     its impact on terminal-homing performance.
//   * Garnell, P., "Guided Weapon Control Systems", 2nd ed.,
//     Pergamon Press, 1980, Chapter 12 — gimbal servo loop, hard-
//     stop modelling and conventional damping ratios for tactical
//     gyro-stabilised heads (0.2 ≤ ζ ≤ 0.7).
//
// Design notes
// ------------
//   * Pure value types and free functions; no internal state. Two
//     calls with identical inputs produce identical outputs bit-
//     for-bit (subject to `-ffp-contract=off`).
//   * Integration is **semi-implicit Euler** (a.k.a. symplectic
//     Euler / Newmark-β with β = 0):
//
//         θ̇_{n+1} = θ̇_n + θ̈_n · dt
//         θ_{n+1} = θ_n + θ̇_{n+1} · dt
//
//     For damped second-order systems with non-negative ζ and ω_n,
//     this is unconditionally stable for any dt ≪ 1/ω_n — far
//     better than explicit Euler, which goes unstable for any
//     spring stiffness once damping drops below a stiffness-
//     dependent threshold. The caller is responsible for keeping
//     dt comfortably below the smallest natural period; a factor
//     of 10 is usually plenty for tactical seeker bandwidths
//     (ω_n ≈ 20 rad/s ⇒ dt = 1 ms gives factor 50 margin).
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`. The
//     code supports seeker simulation, image-jitter studies and
//     control-loop bandwidth budgeting. Production flight code uses
//     hardware-specialised drivers (BLDC commutation, encoder
//     feedback, ASIC current loops) that compile out of this file
//     entirely.
//   * Negative `damping_coefficient_Nms` is intentionally NOT
//     rejected by `validate_gimbal_spec` — instead it surfaces in
//     the verdict pipeline as `InstabilityRisk`, a non-throwing
//     diagnostic that lets callers observe the divergence in
//     simulation rather than crashing the run. Zero damping is
//     allowed (some gyro-stiffness-only platforms exist), and zero
//     spring is allowed (free-floating axes whose centring is
//     supplied by the outer control loop rather than mechanical
//     centring). Callers that want strict spec rejection of either
//     case can layer their own screen in front of `step_gimbal`.
//
// @req SR-DSN-GIMBAL-001 — Gimbal specification validation
//                           (inertia, spring, slew, accel, isolation,
//                           coupling, angle-limit range checks).
// @req SR-DSN-GIMBAL-002 — Semi-implicit Euler step of the two-axis
//                           damped second-order system with body-
//                           isolation subtraction and cross-axis
//                           gyroscopic coupling.
// @req SR-DSN-GIMBAL-003 — Per-axis verdict classification
//                           (Nominal / SlewLimited / AccelLimited /
//                           Stalled / InstabilityRisk) plus the
//                           AxisResponse diagnostic metrics
//                           (ω_n, ζ, settling time, overshoot).

#pragma once

#include "jihad/common/types.hpp"

#include <array>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// GimbalSpec — mechanical and saturation parameters of a 2-axis gimbal.
//
// Index convention: [0] = azimuth (yaw), [1] = elevation (pitch).
// All angles in radians, torques in N·m, inertias in kg·m².
// ---------------------------------------------------------------------------
struct GimbalSpec {
    /// Per-axis inertia (kg·m²). [0] = azimuth (yaw),
    /// [1] = elevation (pitch). Must be > 0 for both axes — the
    /// integrator divides torque by inertia to obtain θ̈.
    std::array<Scalar, 2> axis_inertia_kg_m2 = {0.0, 0.0};

    /// Per-axis viscous damping (N·m·s/rad). Zero is allowed
    /// (gyro-stiffness-only platforms exist); negative is allowed
    /// by the validator but surfaces at runtime as
    /// `InstabilityRisk` — the resulting system has positive
    /// real-part poles, and the verdict pipeline simulates the
    /// divergence rather than rejecting the spec outright.
    std::array<Scalar, 2> damping_coefficient_Nms = {0.0, 0.0};

    /// Per-axis spring constant (N·m/rad). 0 = free axis (no
    /// mechanical centring tendency; the outer control loop
    /// supplies the equilibrium torque). Negative values are
    /// rejected by the validator (no physical interpretation).
    std::array<Scalar, 2> spring_constant_Nm_per_rad = {0.0, 0.0};

    /// Per-axis slew rate (rad/s) — maximum angular velocity the
    /// gimbal mechanism can sustain. Integrated rates exceeding
    /// this magnitude are clamped, with verdict `SlewLimited` (or
    /// `AccelLimited` when the torque saturated first).
    std::array<Scalar, 2> slew_rate_max_rad_s = {0.0, 0.0};

    /// Per-axis acceleration limit (rad/s²) — maximum |θ̈| before
    /// the torque is clamped to ±accel_max · J, with verdict
    /// `AccelLimited`.
    std::array<Scalar, 2> accel_max_rad_s2 = {0.0, 0.0};

    /// Cross-axis coupling factor in [0, 1]. Scales the simplified
    /// gyroscopic torque κ · J · θ̇_other · θ̇_self transferred
    /// between the two gimbal frames. 0 disables the coupling
    /// (ideal decoupled axes); 1 applies full kinematic transfer.
    Scalar cross_coupling_factor = 0.0;

    /// Body-isolation factor in [0, 1]. 1 = perfect isolation
    /// (vehicle motion never reaches the gimbal); 0 = rigid
    /// coupling (gimbal sees the full vehicle angular
    /// acceleration). Typical real-world mechanical gimbals sit in
    /// 0.85–0.98 (Hilkert 2008 §III Table I).
    Scalar body_isolation_factor = 0.95;

    /// Absolute gimbal travel limit (rad). Beyond ±angle_limit the
    /// hard mechanical stop engages: θ is clamped to the limit, θ̇
    /// is forced to 0, and the verdict becomes `Stalled`. Defaults
    /// to ±180° azimuth and ±90° elevation — the standard travel
    /// envelope of a strapdown tactical-seeker gimbal.
    std::array<Scalar, 2> angle_limit_rad = {3.1416, 1.5708};
};

// ---------------------------------------------------------------------------
// GimbalState — instantaneous angle and rate per axis.
// ---------------------------------------------------------------------------
struct GimbalState {
    /// Current angle (rad) per axis. [0] = azimuth, [1] = elevation.
    std::array<Scalar, 2> theta_rad = {0.0, 0.0};
    /// Current angular rate (rad/s) per axis.
    std::array<Scalar, 2> theta_dot_rad_s = {0.0, 0.0};
};

// ---------------------------------------------------------------------------
// GimbalInputs — commanded torque + vehicle disturbance for one step.
// ---------------------------------------------------------------------------
struct GimbalInputs {
    /// Servo-commanded torque (N·m) per axis. Sign convention:
    /// positive rotates θ in the positive direction defined by the
    /// gimbal mount.
    std::array<Scalar, 2> torque_command_Nm = {0.0, 0.0};
    /// Vehicle angular acceleration (rad/s²) projected onto each
    /// gimbal axis — the disturbance source that the body-
    /// isolation factor attenuates.
    std::array<Scalar, 2> body_angular_accel_rad_s2 = {0.0, 0.0};
};

// ---------------------------------------------------------------------------
// GimbalVerdict — single-axis qualitative state after a step.
//
// The hierarchy is exclusive: a given axis exits a step with exactly
// one verdict. When multiple conditions could trigger:
//   * `AccelLimited` dominates `SlewLimited` — torque saturation
//     happens first in the pipeline (Garnell §12.3 servo-loop
//     ordering), so the rate clamp does not overwrite the prior
//     accel verdict.
//   * `Stalled` dominates everything operational — the gimbal
//     physically cannot move past the hard stop, so the angle
//     clamp wins over any rate/accel saturation.
//   * `InstabilityRisk` is set last and dominates every other
//     verdict — system divergence supersedes operational
//     saturation because the saturation will not contain a
//     diverging mode.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding GimbalVerdict requires:
//   - gimbal_dynamics.cpp::step branch + saturation precedence rule
//   - gimbal_control.hpp::GimbalControlVerdict cascade mapping
//   - test_gimbal_dynamics.cpp + downstream hand-over policy
//   - DAL B reviewer pass (drives gimbal-failure → tracker handover)
// Rationale: 5 verdicts cover the gimbal dynamics health lattice
// ordered by severity (Nominal < SlewLimited < AccelLimited < Stalled
// < InstabilityRisk). The precedence is hard-coded in `step`; reordering
// values breaks the cascade. A new value = new mechanical failure mode.
enum class GimbalVerdict {
    Nominal,            ///< Operating freely, no saturation.
    SlewLimited,        ///< Integrated rate exceeded slew_rate_max; clamped.
    AccelLimited,       ///< Commanded θ̈ exceeded accel_max; clamped.
    Stalled,            ///< Angle reached angle_limit; θ̇ forced to 0.
    InstabilityRisk     ///< Negative damping — diverging system.
};

// ---------------------------------------------------------------------------
// GimbalStepResult — output of one integration step.
// ---------------------------------------------------------------------------
struct GimbalStepResult {
    /// Post-step state (θ, θ̇) for both axes.
    GimbalState new_state;
    /// Per-axis verdict for this step (see `GimbalVerdict`).
    GimbalVerdict verdict_per_axis_az = GimbalVerdict::Nominal;
    GimbalVerdict verdict_per_axis_el = GimbalVerdict::Nominal;
    /// Effective torque actually applied after accel-limit clamping
    /// (= θ̈ · J), in N·m per axis. Useful for actuator-power
    /// budgeting and back-driveability analysis.
    std::array<Scalar, 2> applied_torque_Nm = {0.0, 0.0};
    /// Computed angular acceleration (rad/s²) per axis, after the
    /// accel limit has been applied (so always within ±accel_max).
    std::array<Scalar, 2> theta_ddot_rad_s2 = {0.0, 0.0};
};

// ---------------------------------------------------------------------------
// GimbalDynamicsError — thrown on invalid spec parameters or a
// non-positive timestep.
//
// `design_only` code uses `std::runtime_error` subclasses directly —
// not the `JIHAD_THROW_OR_TRAP` macro reserved for flight code under
// the mcu profile where exceptions are forbidden.
// ---------------------------------------------------------------------------
class GimbalDynamicsError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_gimbal_spec — sanity-check the mechanical parameters.
//
// Throws `GimbalDynamicsError` for any of:
//   * `axis_inertia_kg_m2[i] <= 0` — must be strictly positive (the
//     integrator divides torque by inertia to obtain θ̈).
//   * `spring_constant_Nm_per_rad[i] < 0` — no physical meaning.
//   * `slew_rate_max_rad_s[i] <= 0` — the gimbal must allow some
//     motion.
//   * `accel_max_rad_s2[i] <= 0`.
//   * `cross_coupling_factor` outside [0, 1].
//   * `body_isolation_factor` outside [0, 1].
//   * `angle_limit_rad[i] <= 0`.
//
// Each check uses the `!(x op y)` pattern so that NaN — which fails
// every IEEE-754 comparison — is rejected as well.
//
// Negative `damping_coefficient_Nms` is intentionally NOT rejected
// here so that the runtime verdict pipeline can observe and label
// it as `InstabilityRisk`. Callers that want strict rejection of
// divergent specs can additionally screen `damping_coefficient_Nms`
// themselves before calling `step_gimbal`.
// ---------------------------------------------------------------------------
void validate_gimbal_spec(const GimbalSpec& spec);

// ---------------------------------------------------------------------------
// step_gimbal — advance the state by one timestep `dt_s`.
//
// Algorithm (per axis i ∈ {0 = AZ, 1 = EL}, other = 1 − i):
//   1. τ ← τ_cmd[i]
//   2. τ ← τ − (1 − iso) · J[i] · α_body[i]
//        (body-isolation residual torque from vehicle motion;
//        iso = 1 zeroes the disturbance entirely.)
//   3. τ ← τ + κ · J[i] · θ̇[other] · θ̇[i]
//        (cross-axis gyroscopic coupling.)
//   4. τ ← τ − c[i] · θ̇[i] − k[i] · θ[i]
//        (passive damping + spring restoring torque, evaluated at
//        the current state — explicit on the dissipative terms.)
//   5. θ̈_raw ← τ / J[i]
//   6. θ̈ ← clamp(θ̈_raw, ±accel_max[i])
//        (sets verdict = AccelLimited if clamped.)
//   7. θ̇_new ← θ̇[i] + θ̈ · dt   (semi-implicit step in rate.)
//   8. θ̇_new ← clamp(θ̇_new, ±slew_rate_max[i])
//        (sets verdict = SlewLimited if clamped AND not already
//        AccelLimited — the accel saturation came first and wins.)
//   9. θ_new ← θ[i] + θ̇_new · dt (semi-implicit step in angle.)
//  10. if |θ_new| > angle_limit[i]:
//        θ_new ← ±angle_limit[i]  (clamped to the closer stop)
//        θ̇_new ← 0  (hard mechanical stop arrests motion)
//        verdict ← Stalled  (overrides any previous verdict.)
//  11. if c[i] < 0:
//        verdict ← InstabilityRisk
//        (overrides every other verdict — instability supersedes
//        operational saturation.)
//
// Throws `GimbalDynamicsError` when `validate_gimbal_spec` fails or
// when `dt_s <= 0`.
// ---------------------------------------------------------------------------
[[nodiscard]] GimbalStepResult step_gimbal(
    const GimbalSpec& spec,
    const GimbalState& state,
    const GimbalInputs& inputs,
    Scalar dt_s);

// ---------------------------------------------------------------------------
// AxisResponse — second-order diagnostic metrics for one axis.
//
// Useful for spec sanity-checks and control-bandwidth budgets. All
// fields are derived from (J, c, k) of one axis:
//
//   ω_n            = √(k / J)                            (natural ω)
//   ζ              = c / (2 · √(k · J))                  (damping ratio)
//   t_settle (2%)  = 4 / (ζ · ω_n)                       (2 %-criterion)
//   overshoot (%)  = 100 · exp(−π · ζ / √(1 − ζ²))       if 0 < ζ < 1
//                  = 0                                    if ζ ≥ 1 or ζ ≤ 0
//
// When `k == 0` the axis is free-floating: there is no restoring
// force, so ω_n = 0, the damping ratio is reported as +∞ (the
// over-damped degenerate limit; the system is first-order in θ̇,
// not second-order), and `settling_time_s` is +∞ (no equilibrium
// to converge to). The overshoot field stays at 0 in this case.
// ---------------------------------------------------------------------------
struct AxisResponse {
    Scalar natural_frequency_rad_s = 0.0;
    Scalar damping_ratio           = 0.0;
    Scalar settling_time_s         = 0.0;
    Scalar overshoot_percent       = 0.0;
};

// ---------------------------------------------------------------------------
// axis_response_metrics — compute ω_n, ζ, settling time, overshoot.
//
// Throws `GimbalDynamicsError` when `inertia_J <= 0` or
// `spring_k < 0` (or either is NaN). Negative damping is allowed —
// it produces a negative ζ, which the caller can use to confirm
// divergence quantitatively. `spring_k == 0` triggers the free-
// floating-axis branch described under `AxisResponse`.
// ---------------------------------------------------------------------------
AxisResponse axis_response_metrics(Scalar inertia_J,
                                    Scalar damping_c,
                                    Scalar spring_k);

}  // namespace jihad::gnc
