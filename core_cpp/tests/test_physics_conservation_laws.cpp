// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: design_only (host-only test of flight_essential EOM)
//
// test_physics_conservation_laws.cpp — J-PHYS.A1 (2026-06-06)
//
// Closes one of the seven physics-coverage gaps identified in the
// 2026-06-06 deep audit: no unified suite asserting that the production
// `RocketDynamics::calculate_derivatives` honours the three classical
// rigid-body conservation laws on canonical test problems.
//
// Three conservation laws, three TEST cases:
//
//   1. LINEAR MOMENTUM
//      With zero external force (gravity cancelled by an opposing
//      body-frame force), the integrated velocity drift on a free
//      particle stays at the round-off floor over 1000 RK4 steps.
//      Reference: Newton's first law (any classical mechanics text).
//
//   2. ANGULAR MOMENTUM (inertial frame, torque-free rigid body)
//      With zero applied torque AND constant inertia tensor, the
//      angular-momentum vector H_NED = R(t) * I * omega_body(t) stays
//      constant in the inertial NED frame. The body-frame components
//      change (Euler's equations couple omega_x/omega_y/omega_z), but
//      the inertial-frame vector is conserved.
//      Reference: Goldstein "Classical Mechanics" 3rd ed Eq. 5.45.
//
//   3. ENERGY (kinetic + gravitational potential)
//      In vacuum ballistic motion (no aero, no thrust), the sum
//      E = (1/2) m |v|^2 + m g h
//      is conserved within the 4th-order RK4 truncation error budget
//      (relative drift <= 0.01% over 5 s at dt=0.001 s).
//      Reference: any classical mechanics text on conservative forces.
//
// Rule discipline:
//  - Rule #29 essential #1 (adversarial): bookended by NaN/Inf injection
//    that asserts the production path raises (mirrors test_nav_adversarial).
//  - Rule #20 (determinism): no RNG, no wall clock; all seeds explicit.
//  - Rule #19 (industry baseline): each TEST cites the canonical textbook.
//  - Rule #11 (scope): tests-only, zero edits to core_cpp/src/.
//  - Rule #23 (reusability): reuses the helper pattern from
//    test_simulator.cpp and test_eom_coriolis_centrifugal.cpp.
//
// IEEE 754 audit (Rule #12):
//  - All scalar comparisons after potentially divergent integration check
//    std::isfinite on the result first (NaN would fail subsequent EXPECT_*
//    by IEEE-754 semantics, but the explicit ASSERT(allFinite()) makes the
//    failure mode loud).
//  - Energy ratio uses initial E as denominator, which is strictly positive
//    (KE0 > 0 by construction).

#include <gtest/gtest.h>

#include <cmath>
#include <stdexcept>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/rk4_integrator.hpp"
#include "jihad/math/quaternion.hpp"  // for DegenerateQuaternionError

using jihad::Matrix3;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::GravityModel;
using jihad::dynamics::rk4_step;
using jihad::dynamics::RocketDynamics;
using jihad::dynamics::RocketDynamicsConfig;
using jihad::dynamics::StateDerivative;
using jihad::math::quaternion_to_rotation_matrix;

namespace {

// Canonical earth gravity (matches kG in the codebase).
constexpr Scalar kG = 9.80665;

// Build a rigid-body RocketDynamics: constant inertia, no mass model,
// no thrust burn. The angular dynamics are then those of a true rigid
// body, and the linear dynamics are those of a point mass under gravity.
RocketDynamics make_rigid_body(Scalar mass, Scalar Ixx, Scalar Iyy,
                                Scalar Izz) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = mass;
    cfg.mass_propellant = 0.0;          // no burn => constant mass
    cfg.Ixx = Ixx;
    cfg.Iyy = Iyy;
    cfg.Izz = Izz;
    cfg.burn_time = 1.0;                // unused (mass_propellant = 0)
    cfg.gravity_model = GravityModel::Constant;  // [0, 0, +9.80665] NED
    cfg.use_inertia_derivative = false;          // constant inertia
    cfg.inertia_derivative_max_norm = -1.0;     // disabled
    cfg.enable_coriolis_force = false;
    cfg.enable_centrifugal_force = false;
    return RocketDynamics(std::move(cfg), nullptr);  // null mass_model
}

// 13-element state vector used by calculate_derivatives:
//   [0..2]  pos_ned
//   [3..5]  vel_ned
//   [6..9]  quat (wxyz)
//   [10..12] omega_body
using State13 = Eigen::Matrix<Scalar, 13, 1>;

// Quaternion that represents a zero-rotation (body axes aligned with NED).
Vector4 identity_quat() {
    Vector4 q;
    q << 1.0, 0.0, 0.0, 0.0;
    return q;
}

}  // namespace

// ===========================================================================
// LAW 1 — Linear momentum conservation.
//
// Set up a free particle (constant identity orientation, zero angular
// velocity) and cancel gravity with an opposing body-frame force. Net
// force is then exactly zero, so by Newton's first law the velocity is
// invariant. Integrate 1000 RK4 steps and assert the velocity drift is
// at the round-off floor.
//
// Why the cancellation is exact:
//   The body z-axis coincides with the NED z-axis (identity quaternion),
//   so gravity_NED = [0, 0, +g*m] / m = [0, 0, +g] and the body force
//   F_body = [0, 0, -g*m] rotates to F_NED = [0, 0, -g*m]. The two add
//   to zero before division by mass.
// ===========================================================================
TEST(PhysicsConservationLaws, LinearMomentum_FreeParticleNoNetForce) {
    constexpr Scalar mass = 1.0;
    auto dyn = make_rigid_body(mass, 1.0, 1.0, 1.0);

    State13 state;
    state.setZero();
    state.segment<3>(0) = Vector3(0.0, 0.0, -100.0);   // 100 m above NED origin
    state.segment<3>(3) = Vector3(10.0, 5.0, -3.0);    // initial velocity
    state.segment<4>(6) = identity_quat();             // body == NED
    state.segment<3>(10) = Vector3::Zero();            // no angular velocity

    const Vector3 v0 = state.segment<3>(3);

    // Body-frame force that exactly cancels gravity (since R = I).
    const Vector3 force_body_cancel(0.0, 0.0, -mass * kG);
    const Vector3 moment_body(0.0, 0.0, 0.0);

    auto deriv = [&](const State13& s, Scalar t) -> State13 {
        const Vector3 pos = s.segment<3>(0);
        const Vector3 vel = s.segment<3>(3);
        const Vector4 quat = s.segment<4>(6);
        const Vector3 omega = s.segment<3>(10);
        StateDerivative d = dyn.calculate_derivatives(
            pos, vel, quat, omega, force_body_cancel, moment_body, mass, t);
        return d;
    };

    constexpr Scalar dt = 0.001;
    constexpr int steps = 1000;
    Scalar t = 0.0;
    for (int i = 0; i < steps; ++i) {
        state = rk4_step(state, t, dt, deriv);
        t += dt;
    }

    ASSERT_TRUE(state.allFinite());
    const Vector3 v_final = state.segment<3>(3);
    const Vector3 dv = v_final - v0;

    // The cancellation is algebraically exact, so the only drift is RK4
    // round-off on a constant derivative. A few ULPs per step accumulated
    // over 1000 steps stays well below 1e-9 m/s on a 10 m/s velocity.
    EXPECT_LT(dv.norm(), 1e-9)
        << "velocity drift over 1000 steps was " << dv.norm() << " m/s "
        << "(expected < 1e-9 because net force was algebraically zero)";

    // Position drift: pos_final == pos_0 + v0 * (steps * dt) exactly under
    // zero net force. Tolerance is the RK4 round-off floor on a linear
    // trajectory.
    const Vector3 expected_pos = state.segment<3>(0).eval();  // capture once
    const Vector3 pos_check = Vector3(0.0, 0.0, -100.0) + v0 * (steps * dt);
    EXPECT_NEAR((expected_pos - pos_check).norm(), 0.0, 1e-9)
        << "position drift exceeded RK4 round-off floor on a linear trajectory";
}

// ===========================================================================
// LAW 2 — Angular momentum conservation (torque-free rigid body).
//
// Goldstein 3rd ed §5.6 Eq. 5.45: for a rigid body with no applied
// torque, the angular-momentum vector H is constant in any inertial
// frame. JIHAD stores angular velocity in body axes and the rotation
// q maps body -> NED, so:
//
//   H_NED(t) = R(t) * I_body * omega_body(t)
//
// must be constant within RK4 truncation. The BODY components of
// omega and H are NOT constant (Euler equations couple them), only the
// NED-frame H is. This test asserts both:
//   (a) ||H_NED(t)|| = ||H_NED(0)|| within 1e-10 (norm invariant)
//   (b) max |H_NED(t)_i - H_NED(0)_i| / ||H_NED(0)|| < 1e-7 (vector invariant)
//
// The asymmetric inertia tensor (Ixx != Iyy != Izz) makes this a real
// test of the Euler-equation cross terms omega x (I*omega). A diagonal
// I = c*I_3 would conserve omega trivially; the off-diagonal coupling
// only shows up when Ixx, Iyy, Izz differ.
// ===========================================================================
TEST(PhysicsConservationLaws,
     AngularMomentum_TorqueFreeAsymmetricRigidBody_NedFrameInvariant) {
    constexpr Scalar mass = 1.0;
    // Asymmetric inertia (intermediate axis is unstable, but at low
    // perturbation we still hold conservation over a finite window).
    constexpr Scalar Ixx = 1.0;
    constexpr Scalar Iyy = 2.0;
    constexpr Scalar Izz = 3.0;
    auto dyn = make_rigid_body(mass, Ixx, Iyy, Izz);

    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();
    // Initial angular velocity along (1, 1, 1) / sqrt(3) at 1 rad/s.
    // Non-trivial along all three principal axes => exercises every
    // off-diagonal coupling term in Euler's equations.
    state.segment<3>(10) = Vector3(1.0, 1.0, 1.0).normalized();

    auto H_ned = [&](const State13& s) -> Vector3 {
        const Vector4 q = s.segment<4>(6);
        const Vector3 omega_body = s.segment<3>(10);
        Matrix3 I_body = Matrix3::Zero();
        I_body(0, 0) = Ixx;
        I_body(1, 1) = Iyy;
        I_body(2, 2) = Izz;
        const Matrix3 R = quaternion_to_rotation_matrix(q);
        return R * (I_body * omega_body);
    };

    const Vector3 H0 = H_ned(state);
    const Scalar H0_norm = H0.norm();
    ASSERT_GT(H0_norm, 0.0);

    // Use zero force AND zero gravity cancellation. Gravity does NOT
    // couple to angular dynamics in this EOM (no CG offset), so we let
    // the translation drift freely and only check H_NED.
    const Vector3 force_body(0.0, 0.0, -mass * kG);  // cancels gravity in NED
    const Vector3 moment_body(0.0, 0.0, 0.0);        // torque-free

    auto deriv = [&](const State13& s, Scalar t) -> State13 {
        return dyn.calculate_derivatives(
            s.segment<3>(0), s.segment<3>(3), s.segment<4>(6), s.segment<3>(10),
            force_body, moment_body, mass, t);
    };

    constexpr Scalar dt = 0.001;
    constexpr int steps = 2000;  // 2 s of integration
    Scalar t = 0.0;

    Scalar max_norm_drift = 0.0;
    Scalar max_vec_drift = 0.0;
    for (int i = 0; i < steps; ++i) {
        state = rk4_step(state, t, dt, deriv);
        t += dt;
        ASSERT_TRUE(state.allFinite()) << "state went non-finite at step " << i;

        const Vector3 H_t = H_ned(state);
        max_norm_drift = std::max(max_norm_drift, std::abs(H_t.norm() - H0_norm));
        max_vec_drift = std::max(max_vec_drift, (H_t - H0).norm() / H0_norm);
    }

    // Norm-of-H invariant: the analytical bound is 0 exactly; the RK4
    // budget is a few ULPs * step count on a smooth O(1) quantity.
    EXPECT_LT(max_norm_drift, 1e-10)
        << "||H_NED|| drifted by " << max_norm_drift
        << " (expected < 1e-10 for a torque-free rigid body)";

    // Vector-of-H invariant: includes the rotation-matrix application,
    // so a larger budget (1e-7 relative). Confirms the direction of H
    // is preserved in the inertial frame.
    EXPECT_LT(max_vec_drift, 1e-7)
        << "|H_NED - H0| / ||H0|| reached " << max_vec_drift
        << " (expected < 1e-7 for RK4 on a 2-second window)";
}

// ===========================================================================
// LAW 3 — Energy conservation (kinetic + gravitational potential).
//
// Vacuum vertical ascent: no thrust, no aero, no torque. The total
// mechanical energy E = (1/2) m |v|^2 + m g h must be constant within
// the RK4 4th-order truncation budget over a 5-second flight (well
// inside the burn-free regime so mass stays at mass_dry).
//
// Tolerance budget:
//   Apogee_t      = v0 / g                = 0.51 s
//   Apogee_alt    = v0^2 / (2g)           = 1.27 m  (v0 = 5 m/s)
//   E0            = 0.5 * 1 * 25          = 12.5 J  (referenced at z = 0)
//   RK4 budget    = relative drift O(h^4) per step, accumulated linearly
//                   => <= 0.01% over 5 s at dt = 0.001 is generous.
//
// We measure drift as max over the trajectory of |E(t) - E(0)| / E(0).
// ===========================================================================
TEST(PhysicsConservationLaws, Energy_VerticalAscentInVacuum) {
    constexpr Scalar mass = 1.0;
    auto dyn = make_rigid_body(mass, 1.0, 1.0, 1.0);

    State13 state;
    state.setZero();
    state.segment<3>(0) = Vector3(0.0, 0.0, 0.0);
    state.segment<3>(3) = Vector3(0.0, 0.0, -5.0);  // 5 m/s straight up (NED z down)
    state.segment<4>(6) = identity_quat();
    state.segment<3>(10) = Vector3::Zero();

    // No applied force (zero body force; gravity is the only force).
    const Vector3 force_body(0.0, 0.0, 0.0);
    const Vector3 moment_body(0.0, 0.0, 0.0);

    auto deriv = [&](const State13& s, Scalar t) -> State13 {
        return dyn.calculate_derivatives(
            s.segment<3>(0), s.segment<3>(3), s.segment<4>(6), s.segment<3>(10),
            force_body, moment_body, mass, t);
    };

    auto energy = [&](const State13& s) -> Scalar {
        const Vector3 v = s.segment<3>(3);
        const Scalar h = -s(2);  // NED z down => altitude = -pos_z
        return 0.5 * mass * v.squaredNorm() + mass * kG * h;
    };

    const Scalar E0 = energy(state);

    constexpr Scalar dt = 0.001;
    constexpr int steps = 5000;  // 5 s
    Scalar t = 0.0;
    Scalar max_drift_rel = 0.0;

    for (int i = 0; i < steps; ++i) {
        state = rk4_step(state, t, dt, deriv);
        t += dt;
        ASSERT_TRUE(state.allFinite()) << "state went non-finite at step " << i;

        const Scalar E_t = energy(state);
        const Scalar drift_rel = std::abs(E_t - E0) / std::abs(E0);
        max_drift_rel = std::max(max_drift_rel, drift_rel);
    }

    // 0.01% RK4 budget on a 5-second smooth trajectory.
    EXPECT_LT(max_drift_rel, 1e-4)
        << "energy drift " << max_drift_rel * 100.0 << "% (budget 0.01%) "
        << "over 5 s of vacuum vertical ascent";
}

// ===========================================================================
// Adversarial bookend (Rule #29 essential #1, Rule #12 mirror).
//
// Confirms that the production calculate_derivatives raises when fed
// NaN quaternion or NaN omega — the test fixture is then safe to trust
// (a regression that silently propagates NaN would invalidate every
// conservation assertion above).
// ===========================================================================
TEST(PhysicsConservationLaws, Adversarial_NaNQuaternionRaises) {
    auto dyn = make_rigid_body(1.0, 1.0, 1.0, 1.0);
    Vector4 bad_quat;
    bad_quat << std::nan(""), 0.0, 0.0, 1.0;
    // calculate_derivatives constructs the rotation matrix first; the
    // quaternion -> R helper throws jihad::math::DegenerateQuaternionError
    // on NaN/Inf BEFORE calculate_derivatives' own quaternion_derivative
    // check has a chance to raise std::invalid_argument. We accept the
    // first-loud path. This is Rule #13 fail-loud honoured at the math
    // boundary instead of the EOM boundary; both throw, which is the
    // only thing this test asserts.
    EXPECT_THROW(
        {
            (void)dyn.calculate_derivatives(
                Vector3::Zero(), Vector3::Zero(), bad_quat, Vector3::Zero(),
                Vector3::Zero(), Vector3::Zero(), 1.0, 0.0);
        },
        jihad::math::DegenerateQuaternionError);
}

TEST(PhysicsConservationLaws, Adversarial_NaNOmegaRaises) {
    auto dyn = make_rigid_body(1.0, 1.0, 1.0, 1.0);
    Vector3 bad_omega;
    bad_omega << 0.0, std::nan(""), 0.0;
    EXPECT_THROW(
        {
            (void)dyn.calculate_derivatives(
                Vector3::Zero(), Vector3::Zero(), identity_quat(), bad_omega,
                Vector3::Zero(), Vector3::Zero(), 1.0, 0.0);
        },
        std::invalid_argument);
}
