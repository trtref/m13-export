// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: design_only (host-only test of flight_essential EOM)
//
// test_physics_rigid_body_euler.cpp — J-PHYS.E1 (2026-06-06)
//
// Closes one of the seven physics-coverage gaps identified in the
// 2026-06-06 deep audit: no machine-checked proof that the production
// 6-DOF EOM solves Euler's rigid-body equations correctly on the
// canonical torque-free analytical cases.
//
// Three TESTs:
//   1. SYMMETRIC TOP — body-frame precession rate matches Goldstein
//      Eq. 5.49: Omega_body = ((I_axial - I_perp) / I_perp) * omega_z.
//      For Iyy = Izz (axial symmetry about body x) with omega_x = const,
//      the transverse components (omega_y, omega_z) trace a circle in
//      the body frame at angular frequency Omega_body.
//
//   2. POINSOT CONSTRUCTION — the body-frame angular-velocity vector
//      traces a closed polhode on the inertia ellipsoid. For our
//      asymmetric case, the polhode is bounded but not periodic in
//      general; the key invariants are conservation of the rotational
//      kinetic energy T = 0.5 * omega^T * I * omega and the angular
//      momentum magnitude ||I*omega|| in the body frame.
//
//   3. QUATERNION NORM DRIFT — over 5000 ticks at 1 kHz the quaternion
//      norm |q| stays within 1e-8 of 1.0. The production EOM does NOT
//      renormalise the quaternion at each step (it returns the raw
//      q_dot from the kinematic equation); the test gates against
//      drift that would indicate a sign error or a missing
//      renormalisation in a downstream consumer.
//
// References (Rule #19 baseline anchors):
//   Goldstein, H., Poole, C., Safko, J. (2002). Classical Mechanics,
//     3rd ed., Addison-Wesley. §5.6 "Torque-Free Motion of a Rigid
//     Body" Eq. 5.49 (precession rate). §5.7 "Heavy Symmetrical Top"
//     for the analogue with gravity.
//   Marion, J. B. & Thornton, S. T. (2003). Classical Dynamics, 5th
//     ed., Saunders. §11.7 "Force-Free Motion of a Symmetric Top".
//
// Rule discipline:
//   - Rule #29 essential #1 + #2 (adversarial + baseline).
//   - Rule #20 (determinism): no RNG, no wall clock.
//   - Rule #11 (scope): tests-only.

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/rk4_integrator.hpp"
#include "jihad/math/quaternion.hpp"

using jihad::Matrix3;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::GravityModel;
using jihad::dynamics::rk4_step;
using jihad::dynamics::RocketDynamics;
using jihad::dynamics::RocketDynamicsConfig;
using jihad::dynamics::StateDerivative;

namespace {

constexpr Scalar kG = 9.80665;
constexpr Scalar kPi = 3.141592653589793;
using State13 = Eigen::Matrix<Scalar, 13, 1>;

// Build a constant-inertia rigid body. NO mass model => I is constant
// from RocketDynamicsConfig::Ixx/Iyy/Izz, NOT time-varying.
RocketDynamics make_rigid_body(Scalar Ixx, Scalar Iyy, Scalar Izz) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = 1.0;
    cfg.mass_propellant = 0.0;
    cfg.Ixx = Ixx;
    cfg.Iyy = Iyy;
    cfg.Izz = Izz;
    cfg.burn_time = 1.0;
    cfg.gravity_model = GravityModel::Constant;
    cfg.use_inertia_derivative = false;
    cfg.inertia_derivative_max_norm = -1.0;
    cfg.enable_coriolis_force = false;
    cfg.enable_centrifugal_force = false;
    return RocketDynamics(std::move(cfg), nullptr);
}

Vector4 identity_quat() {
    Vector4 q;
    q << 1.0, 0.0, 0.0, 0.0;
    return q;
}

}  // namespace

// ===========================================================================
// TEST 1 — Symmetric top precession rate (Goldstein Eq. 5.49).
//
// For a body with Iyy = Izz = I_perp and Ixx = I_axial, Euler's
// equations
//     I_x * omega_x_dot = (Iyy - Izz) * omega_y * omega_z = 0
//     I_y * omega_y_dot = (Izz - Ixx) * omega_z * omega_x
//     I_z * omega_z_dot = (Ixx - Iyy) * omega_x * omega_y
// reduce (under Iyy = Izz) to
//     omega_x_dot = 0                                  -> omega_x = const
//     omega_y_dot = ((I_axial - I_perp) / I_perp) * omega_z * omega_x
//     omega_z_dot = -((I_axial - I_perp) / I_perp) * omega_y * omega_x
//
// Let Omega = ((I_axial - I_perp) / I_perp) * omega_x. Then
//     omega_y(t) = A * cos(Omega * t + phi)
//     omega_z(t) = A * sin(Omega * t + phi)
// (or sign-flipped for the opposite-handed convention).
//
// We initialise omega_x = 2.0 rad/s, omega_y = 0.5, omega_z = 0,
// integrate for one full precession period, and assert omega returns
// to (approximately) the initial transverse component.
//
// Tolerance: RK4 4th-order on a smooth periodic problem with N steps
// per period ~ 1000 gives O(1e-6) phase error on the transverse
// component. We use a generous 0.5% to handle the period determination
// (which is itself O(dt) in resolution).
// ===========================================================================
TEST(PhysicsRigidBodyEuler,
     SymmetricTop_BodyFramePrecessionRateMatchesGoldsteinEq549) {
    // I_axial != I_perp (axially symmetric about body x).
    constexpr Scalar I_axial = 1.0;   // Ixx
    constexpr Scalar I_perp = 4.0;    // Iyy = Izz
    auto dyn = make_rigid_body(I_axial, I_perp, I_perp);

    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();
    constexpr Scalar omega_x_init = 2.0;
    constexpr Scalar omega_y_init = 0.5;
    state.segment<3>(10) = Vector3(omega_x_init, omega_y_init, 0.0);

    // Goldstein Eq. 5.49 precession rate in the BODY frame.
    const Scalar Omega = ((I_axial - I_perp) / I_perp) * omega_x_init;
    const Scalar period = 2.0 * kPi / std::abs(Omega);

    // Gravity-cancelling body force; we don't care about translation.
    const Vector3 force_body(0.0, 0.0, -kG);  // m = 1.0
    const Vector3 moment_body(0.0, 0.0, 0.0);

    auto deriv = [&](const State13& s, Scalar t) -> State13 {
        return dyn.calculate_derivatives(
            s.segment<3>(0), s.segment<3>(3), s.segment<4>(6), s.segment<3>(10),
            force_body, moment_body, /*mass=*/1.0, t);
    };

    constexpr Scalar dt = 0.001;
    const int n_steps = static_cast<int>(std::round(period / dt));
    Scalar t = 0.0;
    for (int i = 0; i < n_steps; ++i) {
        state = rk4_step(state, t, dt, deriv);
        t += dt;
    }
    ASSERT_TRUE(state.allFinite());

    // After one full precession period the transverse omega components
    // should return to their initial values (modulo period-discretisation
    // error of O(dt)).
    const Vector3 omega_after = state.segment<3>(10);
    EXPECT_NEAR(omega_after(0), omega_x_init, 1e-6)
        << "omega_x drifted by " << (omega_after(0) - omega_x_init)
        << " (expected constant under symmetric-top dynamics).";

    const Scalar transverse_init =
        std::sqrt(omega_y_init * omega_y_init + 0.0);
    const Scalar transverse_after =
        std::sqrt(omega_after(1) * omega_after(1) +
                  omega_after(2) * omega_after(2));
    // Magnitude of the transverse spin is exactly invariant (Goldstein).
    EXPECT_LT(std::abs(transverse_after - transverse_init), 1e-6)
        << "Transverse spin magnitude drifted by "
        << (transverse_after - transverse_init)
        << " (expected exact invariant; period was " << period << " s).";

    // After one period, the transverse vector returns to initial within
    // RK4 phase budget (~0.5% of |omega|).
    const Vector3 omega_xy_init(0.0, omega_y_init, 0.0);
    const Vector3 omega_xy_after(0.0, omega_after(1), omega_after(2));
    const Scalar phase_error = (omega_xy_after - omega_xy_init).norm();
    EXPECT_LT(phase_error, 0.005 * std::abs(omega_y_init))
        << "Phase error after one full precession period was " << phase_error
        << " rad/s (budget 0.5% of initial amplitude).";
}

// ===========================================================================
// TEST 2 — Poinsot construction invariants on an asymmetric body.
//
// For ANY rigid body with no external torque, the following are
// conserved (Goldstein §5.6 — Poinsot construction):
//   (a) Rotational kinetic energy: T = 0.5 * omega^T * I * omega
//   (b) Body-frame angular momentum magnitude: ||I * omega||
//   (c) The angular-velocity vector traces a "polhode" on the inertia
//       ellipsoid; this is the curve where the energy ellipsoid
//       (constant T) intersects the angular-momentum sphere (constant
//       ||I*omega||) -- both curves are in body-frame coordinates.
//
// We verify (a) and (b) over a 5-second integration with asymmetric
// inertia (1, 2, 3) and a non-trivial initial omega. Both should be
// preserved within RK4 truncation budget (~1e-6 relative drift).
// ===========================================================================
TEST(PhysicsRigidBodyEuler,
     AsymmetricBody_KineticEnergyAndBodyAngularMomentumConserved) {
    auto dyn = make_rigid_body(/*Ixx=*/1.0, /*Iyy=*/2.0, /*Izz=*/3.0);

    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();
    // Initial omega along (1, 1, 1) / sqrt(3), magnitude 1 rad/s.
    state.segment<3>(10) = Vector3(1.0, 1.0, 1.0).normalized();

    const Matrix3 I_body =
        (Matrix3() << 1.0, 0.0, 0.0, 0.0, 2.0, 0.0, 0.0, 0.0, 3.0).finished();

    auto T_rot = [&](const State13& s) -> Scalar {
        const Vector3 om = s.segment<3>(10);
        return 0.5 * om.dot(I_body * om);
    };
    auto H_body_norm = [&](const State13& s) -> Scalar {
        const Vector3 om = s.segment<3>(10);
        return (I_body * om).norm();
    };

    const Scalar T0 = T_rot(state);
    const Scalar H0 = H_body_norm(state);

    const Vector3 force_body(0.0, 0.0, -kG);
    const Vector3 moment_body(0.0, 0.0, 0.0);

    auto deriv = [&](const State13& s, Scalar t) -> State13 {
        return dyn.calculate_derivatives(
            s.segment<3>(0), s.segment<3>(3), s.segment<4>(6), s.segment<3>(10),
            force_body, moment_body, 1.0, t);
    };

    constexpr Scalar dt = 0.001;
    constexpr int N = 5000;  // 5 s
    Scalar t = 0.0;
    Scalar max_dT_rel = 0.0;
    Scalar max_dH_rel = 0.0;

    for (int i = 0; i < N; ++i) {
        state = rk4_step(state, t, dt, deriv);
        t += dt;
        ASSERT_TRUE(state.allFinite()) << "state diverged at step " << i;
        max_dT_rel = std::max(max_dT_rel, std::abs(T_rot(state) - T0) / T0);
        max_dH_rel = std::max(max_dH_rel, std::abs(H_body_norm(state) - H0) / H0);
    }

    // RK4 truncation budget on smooth O(1) quantities over 5000 steps:
    // 1e-7 relative drift is comfortable.
    EXPECT_LT(max_dT_rel, 1e-7)
        << "Rotational kinetic energy drifted by " << max_dT_rel * 100
        << "% over 5 s (Poinsot invariant; budget 1e-5%).";

    EXPECT_LT(max_dH_rel, 1e-7)
        << "Body-frame angular momentum magnitude drifted by " << max_dH_rel * 100
        << "% over 5 s (Poinsot invariant; budget 1e-5%).";
}

// ===========================================================================
// TEST 3 — Quaternion norm drift over 5000 ticks at 1 kHz.
//
// The production quaternion-derivative formula is the standard
//   q_dot = 0.5 * Omega(q) * omega
// which (in the absence of explicit renormalisation) maintains |q|=1
// to O(dt^4) per step over RK4. After 5000 steps the drift should
// be < 1e-8.
//
// This test catches a regression that would silently break the
// quaternion unit-norm invariant (e.g., a sign error in
// quaternion_derivative or a missing factor of 0.5).
// ===========================================================================
TEST(PhysicsRigidBodyEuler,
     QuaternionUnitNormDrift_BoundedOver5000Ticks) {
    auto dyn = make_rigid_body(1.0, 2.0, 3.0);

    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();
    state.segment<3>(10) = Vector3(0.3, -0.7, 0.4);  // moderate spin

    const Vector3 force_body(0.0, 0.0, -kG);
    const Vector3 moment_body(0.0, 0.0, 0.0);

    auto deriv = [&](const State13& s, Scalar t) -> State13 {
        return dyn.calculate_derivatives(
            s.segment<3>(0), s.segment<3>(3), s.segment<4>(6), s.segment<3>(10),
            force_body, moment_body, 1.0, t);
    };

    constexpr Scalar dt = 0.001;
    constexpr int N = 5000;
    Scalar t = 0.0;
    Scalar max_norm_drift = 0.0;

    for (int i = 0; i < N; ++i) {
        state = rk4_step(state, t, dt, deriv);
        t += dt;
        ASSERT_TRUE(state.allFinite()) << "state diverged at step " << i;
        const Scalar q_norm = state.segment<4>(6).norm();
        max_norm_drift = std::max(max_norm_drift, std::abs(q_norm - 1.0));
    }

    // RK4 quaternion-norm drift budget: O(dt^4 * N) = O(1e-12 * 5000)
    // = O(1e-8). The actual value is usually much tighter because the
    // q_dot formula is structurally norm-preserving to O(omega^2 * dt^2).
    EXPECT_LT(max_norm_drift, 1e-8)
        << "Quaternion norm drifted by " << max_norm_drift
        << " from unity over 5000 ticks (budget 1e-8).";
}

// ===========================================================================
// TEST 4 — Sanity: zero initial omega stays exactly zero.
//
// With omega = 0 and moment = 0, all of omega_dot, q_dot collapse to
// zero exactly. The state should remain at the initial value to
// machine precision over thousands of ticks. This catches a stuck
// derivative or a hidden state pollution from the EOM helper functions.
// ===========================================================================
TEST(PhysicsRigidBodyEuler, ZeroOmega_ZeroTorque_StaysAtRest) {
    auto dyn = make_rigid_body(1.0, 2.0, 3.0);

    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();
    // omega = 0 by setZero().

    const Vector3 force_body(0.0, 0.0, -kG);
    const Vector3 moment_body(0.0, 0.0, 0.0);

    auto deriv = [&](const State13& s, Scalar t) -> State13 {
        return dyn.calculate_derivatives(
            s.segment<3>(0), s.segment<3>(3), s.segment<4>(6), s.segment<3>(10),
            force_body, moment_body, 1.0, t);
    };

    constexpr Scalar dt = 0.001;
    constexpr int N = 2000;
    Scalar t = 0.0;
    for (int i = 0; i < N; ++i) {
        state = rk4_step(state, t, dt, deriv);
        t += dt;
    }

    ASSERT_TRUE(state.allFinite());
    EXPECT_LT(state.segment<3>(10).norm(), 1e-14)
        << "Omega grew from zero to " << state.segment<3>(10).norm()
        << " under zero torque (machine-precision regression).";
    EXPECT_LT((state.segment<4>(6) - identity_quat()).norm(), 1e-14)
        << "Quaternion drifted from identity under zero omega (drift "
        << (state.segment<4>(6) - identity_quat()).norm() << ").";
}
