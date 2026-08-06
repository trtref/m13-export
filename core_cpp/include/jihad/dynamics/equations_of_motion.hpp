/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: flight_essential

// jihad/dynamics/equations_of_motion.hpp — 6-DOF rigid-body Newton-Euler core.
//
// Parity with 6DOF_v4_pure/dynamics/equations_of_motion.py::RocketDynamics.
//
// State vector layout (13 elements):
//   [ pos_ned (3), vel_ned (3), quat_wxyz (4), omega_body (3) ]
//
// Attitude/rate frame contract:
//   quat_wxyz  = body → launch-fixed NED (the launch basis is a constant
//                 rotation from ECEF, not the moving local-NED basis)
//   omega_body = body angular velocity relative to launch-fixed NED,
//                 expressed in body axes (rad/s)
// Therefore q_dot consumes omega_body directly.  Earth/transport rate must not
// be subtracted from q_dot: that formula belongs to an inertial-rate or
// moving-local-NED state, neither of which is stored here.
//
// Derivative output (13 elements) is the time derivative of the state:
//   [ pos_dot, vel_dot, q_dot, omega_dot ]
//
// Forces and moments are taken in body frame and rotated via the quaternion;
// gravity is added in NED. CG offset (xbc) introduces a moment correction
// that mirrors the legacy code.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/earth_model.hpp"

#include <memory>
#include <optional>

namespace jihad::dynamics {

class MassPropertiesModel;  // fwd decl

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
struct RocketDynamicsConfig {
    // Legacy mode (mass_model == nullptr): constant mass / linear burn.
    Scalar mass_dry = 0.0;             // kg, required when mass_model absent
    Scalar mass_propellant = 0.0;      // kg
    Scalar Ixx = 1.0;
    Scalar Iyy = 1.0;
    Scalar Izz = 1.0;
    Scalar burn_time = 5.0;            // s

    GravityModel gravity_model = GravityModel::Constant;
    Vector3 origin_lla = Vector3::Zero();  // [lat_rad, lon_rad, alt_m]

    // İ (inertia derivative) capping policy:
    //   negative → disabled (use raw values)
    //   0.0      → 'auto' (10 * ||I|| / max(burn_time, 0.1))
    //   positive → fixed cap (kg·m²/s)
    Scalar inertia_derivative_max_norm = 0.0;  // 'auto' default
    Scalar inertia_derivative_dt = 1e-3;       // s

    bool use_inertia_derivative = true;

    // ----- Earth rotation acceleration injection (F-ENV-1, J-R-ENV-3) -------
    // The default 6-DOF EOM treats the launch-fixed NED frame as inertial:
    //   total_forces_ned = aero + thrust + gravity
    // For long-range / inertial trajectories (ICBM, HGV midcourse, cruise
    // > ~200 km) the Earth's rotation produces non-negligible apparent
    // accelerations that must be added to keep the trajectory physical
    // relative to a true inertial frame. Both helpers live in
    // `jihad/math/gravity.hpp` (already tested in `test_geodesy.cpp`).
    //
    // **Default is `false`** to preserve bit-exact behaviour for the tactical
    // golden tests (<50 km — the effect is below noise floor anyway).
    // Enable per-rocket via the Pydantic wire (`enable_coriolis_force`)
    // when the mission envelope crosses the long-range threshold.
    //
    //   enable_coriolis_force   — a_cor = -2·ω_⊕ × v_ECEF, ALWAYS safe to add
    //                              (Coriolis is never absorbed by any of the
    //                               gravity models, so no double-counting).
    //
    //   enable_centrifugal_force — a_cf = -ω_⊕ × (ω_⊕ × r_ECEF).
    //                              ⚠ ONLY enable with `J2` or `J2J3J4` —
    //                              the `Constant` (g₀=9.80665) and
    //                              `Somigliana` (γ_lat) gravity models
    //                              already include the centrifugal term in
    //                              their effective surface gravity, so
    //                              adding it again will DOUBLE-COUNT it
    //                              (~0.034 m/s² spurious upward bias at the
    //                              equator).
    bool enable_coriolis_force = false;
    bool enable_centrifugal_force = false;

    // ----- Frame-honest gravity (J-GEO-ECEF.TRUE-INTEGRATOR slice 1b-A) -----
    // The default gravity dispatch returns the J2/J2J3J4 acceleration in the
    // **LOCAL**-NED basis at the body's sub-point (`gravity_j2` rotates by
    // `rot_ecef_to_ned(lla_of_pos)`), but `calculate_derivatives` consumes it as
    // a vector in the **launch**-fixed NED frame it actually integrates in.
    // Launch-NED and local-NED coincide at the pad but diverge with downrange
    // displacement, so the mismatch injects a spurious horizontal gravity term
    // that grows with range (~0.46 m/s², 4.7% of g, at 300 km) — the root of the
    // documented "long-range basis-rotation" error. `|g|` is unaffected; it is a
    // pure *direction* error.
    //
    // When true, gravity is instead evaluated in ECEF at the true position and
    // rotated into the launch-NED frame with the SAME constant launch rotation
    // used for the apparent forces:
    //   gravity_NED = mass · C_ECEF→NED · g_ECEF(ned_to_ecef(pos), model)
    // making every translational term (gravity + Coriolis + centrifugal)
    // frame-consistent at all ranges. Coriolis/centrifugal are already evaluated
    // this way above, so this closes the last inconsistency.
    //
    // **Default false** ⇒ the flat_ned / tactical golden path is byte-exact
    // (Rule #20). Enable on the `ecef` integration frame (long-range / inertial
    // trajectories), alongside `enable_coriolis_force` + `enable_centrifugal_force`.
    // Equivalent in physics to the standalone `translational_accel_ecef` core
    // (with zero body force) — see `test_eom_ecef.cpp`.
    bool frame_honest_gravity = false;
};

// ---------------------------------------------------------------------------
// Output of calculate_derivatives() — 13-element vector (Eigen::Matrix<13,1>)
// ---------------------------------------------------------------------------
using StateDerivative = Eigen::Matrix<Scalar, 13, 1>;

class RocketDynamics {
   public:
    // Raw-pointer constructor — caller guarantees mass_model outlives this
    // instance (used by C++ test fixtures where ownership is on the stack).
    RocketDynamics(RocketDynamicsConfig config,
                   const MassPropertiesModel* mass_model = nullptr);

    // Owning constructor — RocketDynamics holds a shared_ptr to mass_model so
    // it stays alive even when the original Python / C++ wrapper is released.
    // Required for the pybind11 Simulator binding because Python wrappers may
    // be reaped before the C++ shared_ptr graph drops them.
    RocketDynamics(RocketDynamicsConfig config,
                   std::shared_ptr<const MassPropertiesModel> mass_model);

    // ----- Time-driven evaluators ------------------------------------------
    Scalar get_mass(Scalar t) const;
    Matrix3 get_inertia_matrix(Scalar t) const;
    Matrix3 get_inertia_matrix_from_mass(Scalar current_mass) const;
    Scalar get_cg_location(Scalar t) const;
    Scalar get_mass_flow_rate(Scalar t) const;

    // Canonical gravity force used by both free-flight EOM and launcher
    // support dynamics.  Keeping this public read-only query prevents a
    // launcher from inventing a second gravity model (Rule #108).
    Vector3 gravity_force_ned(const Vector3& position_ned,
                              Scalar mass) const;

    // İ via central difference at ±dt around `t`, with auto-capping and
    // suppression near separation / burnout / depletion events.
    Matrix3 get_inertia_derivative(
        Scalar t, std::optional<Scalar> dt = std::nullopt) const;
    // Same derivative used when mass is an integrated Runge-Kutta state rather
    // than a time lookup. Alternate integrators use it to reconstruct the
    // exact angular load selected by the canonical EOM.
    Matrix3 get_inertia_derivative_from_mass(
        Scalar current_mass, Scalar mass_flow, Scalar dry_mass) const;

    // ----- Quaternion helpers ----------------------------------------------
    static Matrix3 quaternion_to_rotation_matrix(const Vector4& q);
    static Vector4 quaternion_derivative(
        const Vector4& q,
        const Vector3& omega_body_relative_launch_ned);

    // Rotating-coordinate rigid-body closure.
    //
    // `omega_relative_body` is ω_B/N (body relative to the launch-fixed
    // coordinate frame N), while `frame_omega_body` is ω_N/I expressed in
    // body axes. The inertial body rate is therefore
    //
    //     omega_inertial_body = omega_relative_body + frame_omega_body.
    //
    // Euler's equation is written for that inertial rate. Because the
    // coordinate-frame rate is fixed in N but expressed in the rotating body,
    // d(frame_omega_body)/dt = -omega_relative_body × frame_omega_body.
    // Solving for the stored relative-rate derivative gives:
    //
    //   I r_dot = M - w×(Iw) - I_dot w + I(r×Omega).
    //
    // A zero `frame_omega_body` reduces algebraically to the established
    // inertial-frame Euler equation. This helper is the single source used by
    // the ordinary EOM and alternate Runge-Kutta substage paths.
    static Vector3 relative_angular_acceleration_body(
        const Matrix3& inertia_body_kg_m2,
        const Matrix3& inertia_derivative_body_kg_m2_s,
        const Vector3& omega_relative_body_rad_s,
        const Vector3& frame_omega_body_rad_s,
        const Vector3& total_moment_body_Nm,
        bool use_inertia_derivative);

    // Exact inverse of `relative_angular_acceleration_body`: recover the held
    // physical moment selected at an outer-step boundary from the evaluated
    // relative angular acceleration. Diagnostic integrators can use it to
    // hold loads while reevaluating rate-dependent terms at substages.
    static Vector3 moment_from_relative_angular_acceleration_body(
        const Matrix3& inertia_body_kg_m2,
        const Matrix3& inertia_derivative_body_kg_m2_s,
        const Vector3& omega_relative_body_rad_s,
        const Vector3& frame_omega_body_rad_s,
        const Vector3& relative_angular_acceleration_body_rad_s2,
        bool use_inertia_derivative);

    // ----- Heart of the engine ---------------------------------------------
    // position, velocity in launch-fixed NED; quaternion body→launch-NED
    // [w,x,y,z]; angular_velocity is body relative to launch-NED, expressed in
    // body axes.  It is not an inertial body rate.
    // forces_body, moments_body in body frame.
    // Setting use_mass_based_inertia=true uses I(mass) instead of I(t) — used
    // when thrust scaling or error injection is active and mass differs from
    // the schedule.
    StateDerivative calculate_derivatives(
        const Vector3& position, const Vector3& velocity,
        const Vector4& quaternion, const Vector3& angular_velocity,
        const Vector3& forces_body, const Vector3& moments_body,
        Scalar mass, Scalar t = 0.0,
        bool use_mass_based_inertia = false,
        Scalar mass_flow = 0.0, Scalar dry_mass = 0.0,
        Scalar xbc = 0.0,
        bool preserve_quaternion_norm = false) const;

    // ----- True-ECEF translational acceleration (GEODETIC_TARGET_ECEF Phase 3,
    //       J-GEO-ECEF.TRUE-INTEGRATOR slice 1a) -----------------------------
    // Isolated, frame-honest core of the round-earth translational integrator.
    // Unlike `calculate_derivatives` (which integrates in a launch-fixed NED
    // frame and — bug J-GEO-ECEF — adds LOCAL-NED gravity to launch-NED forces,
    // a ~0.46 m/s² / 4.7%-of-g spurious horizontal at 300 km), this evaluates
    // EVERY term in ECEF at the TRUE position, so there is no basis-rotation
    // mismatch at any range:
    //   v̇_ecef = C_localNED→ecef(r) · R(q) · F_body / m   (body→local-NED→ECEF)
    //            + g_ecef(r, model)                          (gravity in ECEF)
    //            + a_cor(v_ecef)  [if enabled]               (-2 ω⊕ × v)
    //            + a_cf(r_ecef)   [if enabled]               (-ω⊕ × (ω⊕ × r))
    // `quaternion` is body→**local**-NED (D2): the local vertical at r_ecef,
    // NOT the launch frame. Reuses only baseline-anchored primitives
    // (math::gravity_ecef / coriolis_acceleration / centrifugal_acceleration,
    // math::ecef_to_lla / rot_ecef_to_ned) — no new geodesy math (Rule #36).
    // NaN-safe (Rule #12): a non-finite input traps in debug, returns the
    // gravity-only term otherwise (never silently propagates NaN into v̇).
    // Pure function (no member mutation); the launch-NED path is byte-untouched
    // (Rule #20) — this method is additive and only the `ecef` frame calls it.
    Vector3 translational_accel_ecef(const Vector3& r_ecef,
                                     const Vector3& v_ecef,
                                     const Vector4& quaternion_body_to_local_ned,
                                     const Vector3& forces_body,
                                     Scalar mass) const;

    // ----- Read-only ------------------------------------------------------
    const RocketDynamicsConfig& config() const noexcept { return cfg_; }
    const EarthModel& earth() const noexcept { return earth_; }
    bool uses_mass_model() const noexcept { return mass_model_ != nullptr; }

   private:
    RocketDynamicsConfig cfg_;
    // When constructed via the shared_ptr ctor we hold a strong reference
    // here so the model outlives `this`; otherwise it stays null and we rely
    // on the caller to guarantee lifetime.  `mass_model_` is the actual
    // pointer used at runtime in either path.
    std::shared_ptr<const MassPropertiesModel> mass_model_owned_;
    const MassPropertiesModel* mass_model_;
    EarthModel earth_;
};

}  // namespace jihad::dynamics
