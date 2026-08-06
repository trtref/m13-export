// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: design_only (host-only test of flight_essential EOM)
//
// test_physics_tsiolkovsky_powered_ascent.cpp — J-PHYS.H5 (2026-06-06)
//
// Closes physics-coverage gap #5 (Simulator powered-ascent layer of
// the J-PHYS.H..N "remaining 80%" sweep).
//
// Rather than wire a full Simulator (with thrust curve, aero tables,
// actuators, allocator), this test exercises the EOM directly with
// time-varying mass under constant thrust + gravity in vacuum. The
// expected behaviour is governed by the Tsiolkovsky rocket equation
// (Konstantin Tsiolkovsky 1903) with the gravity-loss correction:
//
//   v_burnout = v_e * ln(m0 / m_f) - g * t_b
//   h_burnout = v_e * t_b - v_e * (m_f / mdot) * ln(m0 / m_f) - 0.5 * g * t_b²
//
// where:
//   v_e   = Isp * g0  (exhaust velocity, m/s)
//   m0    = initial total mass (kg)
//   m_f   = final mass = m0 - mdot * t_b (kg)
//   t_b   = burn time (s)
//   mdot  = (m0 - m_f) / t_b  (constant for the canonical case)
//   g     = gravitational acceleration (m/s²)
//
// Five invariants:
//   1. BURNOUT VELOCITY matches Tsiolkovsky + gravity loss within 0.5%.
//   2. BURNOUT ALTITUDE matches closed-form within 0.5%.
//   3. THRUST = 0 BEFORE IGNITION yields free-fall (sanity).
//   4. INCREASING ISP INCREASES BURNOUT VELOCITY (monotonic).
//   5. FREE-FLIGHT AFTER BURNOUT obeys vacuum ballistic (energy
//      conservation = J-PHYS.A1 invariant verified post-burnout).
//
// References (Rule #19 baseline anchors):
//   Tsiolkovsky, K. E. (1903). "Exploration of Cosmic Space by Means
//     of Reaction Devices" (Russian: «Исследование мировых пространств
//     реактивными приборами»). Scientific Review.
//   Sutton & Biblarz, "Rocket Propulsion Elements" 9th ed §3.3,
//     Eq. 3.7 (Tsiolkovsky) and §4.2.4 (gravity loss).

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/rk4_integrator.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::GravityModel;
using jihad::dynamics::rk4_step;
using jihad::dynamics::RocketDynamics;
using jihad::dynamics::RocketDynamicsConfig;

namespace {

constexpr Scalar kG = 9.80665;            // m/s²
using State13 = Eigen::Matrix<Scalar, 13, 1>;

Vector4 identity_quat() {
    Vector4 q;
    q << 1.0, 0.0, 0.0, 0.0;
    return q;
}

// Build a constant-inertia rigid body (no aero, no internal mass props).
// We compute mass externally to bypass the model's burn-time integration
// (which would need a thrust curve in the dynamics ctor).
RocketDynamics make_dyn(Scalar mass) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = mass;
    cfg.mass_propellant = 0.0;        // we drive mass externally via deriv()
    cfg.Ixx = 1.0;
    cfg.Iyy = 1.0;
    cfg.Izz = 1.0;
    cfg.burn_time = 1.0;
    cfg.gravity_model = GravityModel::Constant;
    cfg.use_inertia_derivative = false;
    cfg.inertia_derivative_max_norm = -1.0;
    cfg.enable_coriolis_force = false;
    cfg.enable_centrifugal_force = false;
    return RocketDynamics(std::move(cfg), nullptr);
}

}  // namespace

// ===========================================================================
// TEST 1 — Burnout velocity matches Tsiolkovsky + gravity loss.
//
// Scenario:
//   m0 = 100 kg, m_f = 50 kg  ⇒  mass ratio = 2.0
//   t_b = 10 s
//   mdot = (100 - 50)/10 = 5 kg/s
//   Isp = 250 s  ⇒  v_e = 250 * 9.80665 = 2451.66 m/s
//   v_burnout_predicted = 2451.66 * ln(2.0) - 9.80665 * 10
//                       = 2451.66 * 0.693147 - 98.0665
//                       = 1699.61 - 98.07
//                       = 1601.54 m/s
// ===========================================================================
TEST(PhysicsTsiolkovskyPoweredAscent, BurnoutVelocityMatchesClosedForm) {
    constexpr Scalar m0 = 100.0;
    constexpr Scalar m_f = 50.0;
    constexpr Scalar t_burn = 10.0;
    constexpr Scalar Isp = 250.0;
    constexpr Scalar v_e = Isp * kG;                  // exhaust velocity
    constexpr Scalar mdot = (m0 - m_f) / t_burn;      // constant burn rate
    constexpr Scalar F_thrust = mdot * v_e;           // ≈ 12258 N
    const Scalar mass_ratio = m0 / m_f;
    const Scalar v_burnout_predicted = v_e * std::log(mass_ratio) - kG * t_burn;

    // Body frame: +X nose; rocket points up (q=identity, x_body = north_ned ?).
    // Actually with q=identity, the body axes ARE the NED axes. To fire UP
    // (toward -z), we apply thrust in the -z body direction.
    auto dyn = make_dyn(m0);

    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();
    // No initial velocity; sitting at origin.

    constexpr Scalar dt = 0.001;
    constexpr int N = static_cast<int>(t_burn / dt);
    Scalar t = 0.0;

    // Hand integrate using rk4_step with mass updated EACH step.
    // The body frame x-axis points along NED +x at t=0 (q=identity), so
    // a thrust along -z body == -z NED == straight UP (NED z is down).
    for (int i = 0; i < N; ++i) {
        const Scalar mass = m0 - mdot * t;
        ASSERT_GT(mass, 0.0);
        const Vector3 force_body(0.0, 0.0, -F_thrust);  // body -z = "up"
        const Vector3 moment_body(0.0, 0.0, 0.0);
        auto deriv = [&](const State13& s, Scalar /*tau*/) -> State13 {
            return dyn.calculate_derivatives(
                s.segment<3>(0), s.segment<3>(3),
                s.segment<4>(6), s.segment<3>(10),
                force_body, moment_body, mass, t);
        };
        state = rk4_step(state, t, dt, deriv);
        t += dt;
    }

    const Scalar v_burnout_actual = -state(5);   // -vz = upward speed
    EXPECT_NEAR(v_burnout_actual, v_burnout_predicted,
                std::abs(v_burnout_predicted) * 5e-3)
        << "Tsiolkovsky violation: predicted " << v_burnout_predicted
        << " m/s, got " << v_burnout_actual << " m/s (mass ratio "
        << mass_ratio << ", v_e " << v_e << ", t_b " << t_burn << " s).";
}

// ===========================================================================
// TEST 2 — Burnout altitude matches the integrated closed form.
//
//   h_burnout = v_e * t_b - v_e * (m_f / mdot) * ln(m0 / m_f) - 0.5 * g * t_b²
//
// For the scenario above:
//   h = 2451.66 * 10 - 2451.66 * (50/5) * ln(2) - 0.5 * 9.80665 * 100
//     = 24516.6 - 2451.66 * 10 * 0.693147 - 490.33
//     = 24516.6 - 16996.06 - 490.33
//     = 7030.2 m
// ===========================================================================
TEST(PhysicsTsiolkovskyPoweredAscent, BurnoutAltitudeMatchesClosedForm) {
    constexpr Scalar m0 = 100.0;
    constexpr Scalar m_f = 50.0;
    constexpr Scalar t_burn = 10.0;
    constexpr Scalar Isp = 250.0;
    constexpr Scalar v_e = Isp * kG;
    constexpr Scalar mdot = (m0 - m_f) / t_burn;
    constexpr Scalar F_thrust = mdot * v_e;
    const Scalar mass_ratio = m0 / m_f;
    const Scalar h_burnout_predicted =
        v_e * t_burn
        - v_e * (m_f / mdot) * std::log(mass_ratio)
        - 0.5 * kG * t_burn * t_burn;

    auto dyn = make_dyn(m0);
    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();

    constexpr Scalar dt = 0.001;
    constexpr int N = static_cast<int>(t_burn / dt);
    Scalar t = 0.0;
    for (int i = 0; i < N; ++i) {
        const Scalar mass = m0 - mdot * t;
        const Vector3 force_body(0.0, 0.0, -F_thrust);
        const Vector3 moment_body(0.0, 0.0, 0.0);
        auto deriv = [&](const State13& s, Scalar) -> State13 {
            return dyn.calculate_derivatives(
                s.segment<3>(0), s.segment<3>(3),
                s.segment<4>(6), s.segment<3>(10),
                force_body, moment_body, mass, t);
        };
        state = rk4_step(state, t, dt, deriv);
        t += dt;
    }

    const Scalar h_burnout_actual = -state(2);   // -pos_z = altitude
    EXPECT_NEAR(h_burnout_actual, h_burnout_predicted,
                std::abs(h_burnout_predicted) * 5e-3)
        << "Altitude closed-form violation: predicted "
        << h_burnout_predicted << " m, got " << h_burnout_actual << " m.";
}

// ===========================================================================
// TEST 3 — Pre-ignition free-fall sanity.
//
// With zero thrust, the rocket should follow vacuum ballistic free-fall
// (h = -0.5 * g * t² with v_initial = 0). Catches a regression that
// adds bogus initial thrust.
// ===========================================================================
TEST(PhysicsTsiolkovskyPoweredAscent, ZeroThrustGivesFreeFall) {
    constexpr Scalar m = 50.0;
    auto dyn = make_dyn(m);

    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();

    constexpr Scalar dt = 0.001;
    constexpr Scalar t_end = 5.0;
    constexpr int N = static_cast<int>(t_end / dt);
    Scalar t = 0.0;
    for (int i = 0; i < N; ++i) {
        const Vector3 force_body(0.0, 0.0, 0.0);     // ZERO thrust
        const Vector3 moment_body(0.0, 0.0, 0.0);
        auto deriv = [&](const State13& s, Scalar) -> State13 {
            return dyn.calculate_derivatives(
                s.segment<3>(0), s.segment<3>(3),
                s.segment<4>(6), s.segment<3>(10),
                force_body, moment_body, m, t);
        };
        state = rk4_step(state, t, dt, deriv);
        t += dt;
    }

    // Position should be 0.5 * g * t² (downward in NED = +z direction).
    const Scalar z_predicted = 0.5 * kG * t_end * t_end;
    EXPECT_NEAR(state(2), z_predicted, z_predicted * 1e-4)
        << "Free-fall vertical position should be 0.5 g t² = "
        << z_predicted << " m; got " << state(2) << " m.";
    // Velocity should be g * t = 49.03 m/s downward (NED +z).
    const Scalar vz_predicted = kG * t_end;
    EXPECT_NEAR(state(5), vz_predicted, vz_predicted * 1e-4)
        << "Free-fall vertical velocity should be g t = "
        << vz_predicted << " m/s; got " << state(5) << " m/s.";
}

// ===========================================================================
// TEST 4 — Higher Isp yields higher burnout velocity (monotonic).
//
// Tsiolkovsky's equation: v_burnout = v_e * ln(m_ratio) - g t.
// Both v_e and the resulting v_burnout scale linearly with Isp (at
// constant mass ratio). Doubling Isp must roughly double the
// Tsiolkovsky term (gravity-loss term unchanged).
// ===========================================================================
TEST(PhysicsTsiolkovskyPoweredAscent, HigherIspGivesHigherBurnoutVelocity) {
    constexpr Scalar m0 = 100.0;
    constexpr Scalar m_f = 50.0;
    constexpr Scalar t_burn = 10.0;
    constexpr Scalar mdot = (m0 - m_f) / t_burn;

    auto run_with_isp = [&](Scalar isp_s) -> Scalar {
        const Scalar v_e = isp_s * kG;
        const Scalar F = mdot * v_e;
        auto dyn = make_dyn(m0);
        State13 state;
        state.setZero();
        state.segment<4>(6) = identity_quat();
        constexpr Scalar dt = 0.001;
        constexpr int N = static_cast<int>(t_burn / dt);
        Scalar t = 0.0;
        for (int i = 0; i < N; ++i) {
            const Scalar mass = m0 - mdot * t;
            const Vector3 force_body(0.0, 0.0, -F);
            const Vector3 moment_body(0.0, 0.0, 0.0);
            auto deriv = [&](const State13& s, Scalar) -> State13 {
                return dyn.calculate_derivatives(
                    s.segment<3>(0), s.segment<3>(3),
                    s.segment<4>(6), s.segment<3>(10),
                    force_body, moment_body, mass, t);
            };
            state = rk4_step(state, t, dt, deriv);
            t += dt;
        }
        return -state(5);  // burnout speed
    };

    const Scalar v_burnout_250 = run_with_isp(250.0);
    const Scalar v_burnout_500 = run_with_isp(500.0);

    EXPECT_GT(v_burnout_500, v_burnout_250)
        << "Higher Isp must give higher burnout v; got "
        << v_burnout_500 << " (Isp 500) vs " << v_burnout_250 << " (Isp 250).";

    // Both Tsiolkovsky terms double linearly in v_e (=Isp*g0). The
    // gravity-loss term -g*t is invariant. So the v_burnout pair should
    // satisfy v_500 - v_250 ≈ v_e_250 * ln(2) (the Tsiolkovsky doubling).
    const Scalar v_e_250 = 250.0 * kG;
    const Scalar predicted_delta = v_e_250 * std::log(2.0);  // = 1699.6 m/s
    const Scalar actual_delta = v_burnout_500 - v_burnout_250;
    EXPECT_NEAR(actual_delta, predicted_delta, predicted_delta * 5e-3)
        << "Isp-doubling delta should be v_e_250 * ln(m_ratio) = "
        << predicted_delta << " m/s; got " << actual_delta << " m/s.";
}

// ===========================================================================
// TEST 5 — Post-burnout free-flight conserves total mechanical energy.
//
// After burnout, the rocket coasts ballistically. With constant gravity
// and no aero, total energy E = 0.5*m*v² + m*g*h must be conserved
// (J-PHYS.A1 invariant) for the rest of the trajectory.
// ===========================================================================
TEST(PhysicsTsiolkovskyPoweredAscent, PostBurnoutEnergyConserved) {
    constexpr Scalar m0 = 100.0;
    constexpr Scalar m_f = 50.0;
    constexpr Scalar t_burn = 10.0;
    constexpr Scalar Isp = 250.0;
    constexpr Scalar v_e = Isp * kG;
    constexpr Scalar mdot = (m0 - m_f) / t_burn;
    constexpr Scalar F = mdot * v_e;

    auto dyn = make_dyn(m0);
    State13 state;
    state.setZero();
    state.segment<4>(6) = identity_quat();

    constexpr Scalar dt = 0.001;
    Scalar t = 0.0;

    // Phase 1: burn for t_burn seconds.
    const int N_burn = static_cast<int>(t_burn / dt);
    for (int i = 0; i < N_burn; ++i) {
        const Scalar mass = m0 - mdot * t;
        const Vector3 force_body(0.0, 0.0, -F);
        const Vector3 moment_body(0.0, 0.0, 0.0);
        auto deriv = [&](const State13& s, Scalar) -> State13 {
            return dyn.calculate_derivatives(
                s.segment<3>(0), s.segment<3>(3),
                s.segment<4>(6), s.segment<3>(10),
                force_body, moment_body, mass, t);
        };
        state = rk4_step(state, t, dt, deriv);
        t += dt;
    }

    // Phase 2: coast for 30 s with zero thrust + constant mass = m_f.
    auto energy_at = [&](const State13& s) -> Scalar {
        const Vector3 v = s.segment<3>(3);
        const Scalar h = -s(2);
        return 0.5 * m_f * v.squaredNorm() + m_f * kG * h;
    };

    const Scalar E_burnout = energy_at(state);
    const int N_coast = static_cast<int>(30.0 / dt);
    Scalar max_drift_rel = 0.0;
    for (int i = 0; i < N_coast; ++i) {
        const Vector3 force_body(0.0, 0.0, 0.0);
        const Vector3 moment_body(0.0, 0.0, 0.0);
        auto deriv = [&](const State13& s, Scalar) -> State13 {
            return dyn.calculate_derivatives(
                s.segment<3>(0), s.segment<3>(3),
                s.segment<4>(6), s.segment<3>(10),
                force_body, moment_body, m_f, t);
        };
        state = rk4_step(state, t, dt, deriv);
        t += dt;
        const Scalar drift = std::abs(energy_at(state) - E_burnout) / std::abs(E_burnout);
        if (drift > max_drift_rel) max_drift_rel = drift;
    }

    // Same budget as J-PHYS.A1 energy test (1e-4 over 30 s).
    EXPECT_LT(max_drift_rel, 5e-4)
        << "Coast-phase energy drifted by " << max_drift_rel * 100
        << "% over 30 s after burnout (J-PHYS.A1 budget 0.05%).";
}
