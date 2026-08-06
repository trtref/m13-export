/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/dynamics/spin_stabilization.hpp — R3.8.3 spin-stabilized rocket model.
//
// Purpose
// -------
// Stateless evaluation of the three first-order phenomena that dominate the
// flight of a spin-stabilized rocket (artillery shells, sounding rockets,
// spin-stabilized stages):
//
//   1. **Magnus force** — body-Y / body-Z aerodynamic side-force on a
//      spinning cylinder in cross-flow.  The force scales with dynamic
//      pressure, reference area, body diameter, spin rate, and freestream
//      airspeed.  The Z component additionally couples through sin(β) of
//      sideslip.
//
//   2. **Gyroscopic precession** — for a body with spin angular momentum
//      H = I_x · ω_spin under an applied transverse torque τ, the body
//      precesses at ω_pre = τ / |H| about an axis perpendicular to both H
//      (body-X) and τ.
//
//   3. **Spin decay** — aerodynamic damping of the roll rate via the rolling-
//      moment damping coefficient C_lp.  C_lp is conventionally negative
//      (damping).
//
// In addition, the model exposes the **Murphy gyroscopic stability factor**
// (Sg) and a four-level verdict ladder (Unstable / Marginal / Stable /
// Insufficient) used by mission-design constraint badges.
//
// Stateless / pure
// ----------------
// `evaluate()` and `verdict()` are pure: same inputs → same outputs.  No
// internal state mutation.  The model holds only the immutable spec.
// Integration of ω_spin over time (using `spin_decay_rate_rad_s2`) is the
// caller's responsibility — typically the simulator's RK4 step.
//
// References
// ----------
// * R. McCoy, "Modern Exterior Ballistics", 2nd ed., ch. 9 (Magnus + Sg).
// * B. Etkin, "Dynamics of Atmospheric Flight", §6.10 (gyroscopic torque).
// * C. Murphy, "Free-Flight Motion of Symmetric Missiles", BRL Report 1216
//   (1963), §III.B (Sg stability criterion).
//
// Determinism
// -----------
// * No internal RNG.
// * No transcendentals on the hot path beyond `std::sin` (sideslip term).
// * Compiled with `-ffp-contract=off -fno-fast-math` (project-wide).
// * No dynamic allocation.
//
// @req SR-SPN-001, SR-SPN-002, SR-SPN-003, SR-SPN-004, SR-SPN-005

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

#include <string>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Static spec for the spin-stabilized body
// ---------------------------------------------------------------------------
struct SpinStabilizationSpec {
    std::string name;                                  // diagnostic only

    // ---- Geometry --------------------------------------------------------
    Scalar body_diameter_m = 0.10;                     // > 0 (typical 4")
    // Reference area used for Magnus + Sg formulas.  When the spec is
    // constructed with `0.0`, the model derives it from
    //   S_ref = π · (D/2)²
    // i.e., the cross-sectional area of the body.  Negative → throw.
    Scalar reference_area_m2 = 0.0;

    // ---- Inertia --------------------------------------------------------
    Scalar I_x_kg_m2 = 0.05;                           // roll inertia  (> 0)
    Scalar I_y_kg_m2 = 0.50;                           // pitch inertia (> 0)

    // ---- Aero coefficients ----------------------------------------------
    Scalar magnus_coeff_y_per_rad      = 0.20;         // C_Y_p  (typical 0.1-0.5)
    Scalar magnus_coeff_z_per_rad      = 0.20;         // C_Z_p  (typical 0.1-0.5)
    Scalar pitching_moment_coeff_alpha = 2.5;          // C_Mα per rad (> 0)
    Scalar rolling_damping_coeff       = -0.05;        // C_lp (typically negative)

    // J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07) — uniform scale on the
    // Magnus-force coefficient pair (C_Y_p, C_Z_p) for Monte Carlo
    // dispersion of Magnus-induced side force. The aerodynamics-side
    // `Magnus_multiplier` field on `AerodynamicsConfig` (Phase 16 K
    // Tier-2) is captured-but-inert in the aero compute path because
    // the Magnus moment is computed HERE in `SpinStabilizationModel`.
    // Propagated from `RunRequest.magnus_multiplier` via
    // `_build_spin_model(magnus_multiplier=...)`. Default 1.0 ⇒
    // bit-exact pre-J-MC.AERO.TIER2.MAGNUS-WIRE (Rule #20). Envelope
    // [0.1, 10.0] mirrors the Pydantic + `AerodynamicsConfig` bounds.
    // Applied inside `evaluate()` as a multiplicative scale on the
    // C_Y_p and C_Z_p passed to `magnus_force_body` — keeps the static
    // helper bit-exact for any caller invoking it directly with raw
    // coefficients (a fault-injection / property test, e.g.).
    Scalar magnus_multiplier = 1.0;

    // ---- Numerical floors -----------------------------------------------
    Scalar min_airspeed_m_s    = 1.0;                  // Magnus formula floor (> 0)
    Scalar min_spin_rate_rad_s = 1.0;                  // Precession floor    (> 0)
};

// ---------------------------------------------------------------------------
// Per-call inputs (stateless)
// ---------------------------------------------------------------------------
struct SpinStabilizationInputs {
    Scalar omega_spin_rad_s    = 0.0;                  // body-X angular rate
    Scalar sideslip_rad        = 0.0;                  // β
    Scalar airspeed_m_s        = 0.0;                  // V_∞
    Scalar dynamic_pressure_pa = 0.0;                  // q = ½ρV²
    Scalar applied_torque_y_Nm = 0.0;                  // τ_y in body
    Scalar applied_torque_z_Nm = 0.0;                  // τ_z in body
};

// ---------------------------------------------------------------------------
// Per-call output state
// ---------------------------------------------------------------------------
struct SpinStabilizationState {
    // Magnus body-frame force (N).  X-component is always zero.
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> magnus_force_body_N =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();

    // Precession rate vector in body frame (rad/s).  X-component is always
    // zero (precession is about a transverse axis).  Y component reflects
    // pitch precession from a yaw torque (τ_z); Z component reflects yaw
    // precession from a pitch torque (τ_y).
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> precession_omega_body_rad_s =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();

    // dω_spin / dt (rad/s²).  Negative for damped (C_lp < 0) configs.
    Scalar spin_decay_rate_rad_s2 = 0.0;

    // Murphy gyroscopic stability factor (dimensionless).
    Scalar stability_factor_sg = 0.0;
};

// ---------------------------------------------------------------------------
// Verdict ladder
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SpinVerdict requires:
//   - spin_stabilization.cpp::spin_verdict_label() switch
//   - test_spin_stabilization.cpp + stability cascade
//   - DAL B reviewer pass (Murphy criterion thresholds — flight critical)
// Rationale: 4 verdicts cover the Murphy gyroscopic-stability ladder
// (Unstable Sg<1 / Marginal 1≤Sg<2 / Stable Sg≥2 / Insufficient — cannot
// evaluate). A new value = new stability criterion, an architectural
// research direction.
enum class SpinVerdict {
    Unstable,        // Sg < 1                     (yaw-of-repose grows)
    Marginal,        // 1 ≤ Sg < 2                 (acceptable for short flight)
    Stable,          // Sg ≥ 2                     (Murphy criterion)
    Insufficient,    // ω_spin < floor OR airspeed < floor — cannot evaluate
};

const char* spin_verdict_label(SpinVerdict v) noexcept;

// ---------------------------------------------------------------------------
// Spin-stabilization model
// ---------------------------------------------------------------------------
class SpinStabilizationModel {
   public:
    explicit SpinStabilizationModel(SpinStabilizationSpec spec);

    // Stateless evaluation: takes inputs, returns derived state.
    SpinStabilizationState evaluate(const SpinStabilizationInputs& in) const;

    // Verdict — pure given inputs and the state from `evaluate`.
    SpinVerdict verdict(const SpinStabilizationInputs& in,
                        const SpinStabilizationState& s) const noexcept;

    // ---- Pure helpers (testable in isolation) ---------------------------

    // Magnus body-frame force (N).
    //   F_y =  C_Yp · q · S_ref · ω_spin · D / V_∞
    //   F_z = -C_Zp · q · S_ref · ω_spin · D / V_∞ · sin(β)
    //
    // Returns the zero vector when:
    //   * V_∞ ≤ 0
    //   * q  ≤ 0
    //   * ω_spin = 0 (exact)
    //   * D ≤ 0 OR S_ref ≤ 0
    static Eigen::Matrix<Scalar, 3, 1>
    magnus_force_body(Scalar Cyp, Scalar Czp,
                      Scalar q_pa, Scalar S_ref_m2,
                      Scalar D_m, Scalar omega_spin_rad_s,
                      Scalar V_inf_m_s, Scalar sideslip_rad) noexcept;

    // Gyroscopic precession rate in body frame (rad/s).
    //   ω_pitch_pre = -τ_z / (I_x · ω_spin)        (about body-Y)
    //   ω_yaw_pre   = +τ_y / (I_x · ω_spin)        (about body-Z)
    //
    // Returns the zero vector when ω_spin = 0 (exact) OR I_x ≤ 0.
    static Eigen::Matrix<Scalar, 3, 1>
    precession_omega_body(Scalar I_x_kg_m2, Scalar omega_spin_rad_s,
                          Scalar tau_y_Nm, Scalar tau_z_Nm) noexcept;

    // Spin decay rate (rad/s²).
    //   dω_spin/dt = (C_lp · q · S_ref · D / I_x) · ω_spin
    //
    // Returns 0 when q ≤ 0 OR ω_spin = 0 (exact) OR I_x ≤ 0 OR D ≤ 0
    // OR S_ref ≤ 0.
    static Scalar spin_decay_rate_rad_s2(Scalar Clp, Scalar q_pa,
                                         Scalar S_ref_m2, Scalar D_m,
                                         Scalar I_x_kg_m2,
                                         Scalar omega_spin_rad_s) noexcept;

    // Murphy stability factor (dimensionless).
    //   Sg = (I_x · ω_spin)² / (4 · I_y · q · S_ref · D · C_Mα)
    //
    // Returns 0 when ω_spin = 0 (exact) OR q ≤ 0 OR I_y ≤ 0 OR D ≤ 0
    // OR S_ref ≤ 0 OR C_Mα ≤ 0.
    static Scalar stability_factor_sg(Scalar I_x_kg_m2, Scalar I_y_kg_m2,
                                      Scalar omega_spin_rad_s,
                                      Scalar q_pa, Scalar S_ref_m2,
                                      Scalar D_m, Scalar Cma) noexcept;

    // ---- Accessors ------------------------------------------------------
    const SpinStabilizationSpec& spec() const noexcept { return spec_; }

   private:
    SpinStabilizationSpec spec_;
};

}  // namespace jihad::dynamics
