// SPDX-License-Identifier: Apache-2.0
// test_rk4_integrator.cpp — GoogleTest unit tests for RK4 helper.

#include <gtest/gtest.h>

#include <cmath>
#include <vector>

#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/dynamics/rk4_integrator.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::GravityModel;
using jihad::dynamics::MassPropertiesConfig;
using jihad::dynamics::MassPropertiesModel;
using jihad::dynamics::RocketDynamics;
using jihad::dynamics::RocketDynamicsConfig;
using jihad::dynamics::StagePropertiesConfig;
using jihad::dynamics::StateDerivative;
using jihad::dynamics::rk4_step;
using jihad::dynamics::rk4_step_with_control;

// ===========================================================================
// 1-D analytic ODE — exponential decay
//   dx/dt = -k*x  →  x(t) = x0 · exp(-k*t)
// ===========================================================================
TEST(RK4, Exponential_1D_Convergence) {
    using Vec1 = Eigen::Matrix<double, 1, 1>;
    const double k = 2.0;
    auto deriv = [k](const Vec1& x, Scalar /*t*/) -> Vec1 {
        return Vec1(-k * x(0));
    };

    Vec1 x = Vec1::Constant(1.0);
    const Scalar dt = 0.001;
    const Scalar t_final = 1.0;
    Scalar t = 0.0;
    while (t < t_final - 0.5 * dt) {
        x = rk4_step(x, t, dt, deriv);
        t += dt;
    }
    const double expected = std::exp(-k * t_final);
    EXPECT_NEAR(x(0), expected, 1e-12);
}

// ===========================================================================
// 2-D harmonic oscillator (energy-conserving check)
//   d/dt [x, v] = [v, -ω²·x]
//   exact period T = 2π/ω
// ===========================================================================
TEST(RK4, HarmonicOscillator_2D) {
    using Vec2 = Eigen::Matrix<double, 2, 1>;
    const double w = 2.0;
    auto deriv = [w](const Vec2& s, Scalar /*t*/) -> Vec2 {
        Vec2 d;
        d(0) = s(1);
        d(1) = -w * w * s(0);
        return d;
    };

    Vec2 s; s << 1.0, 0.0;
    // Choose dt so that integer steps × dt = exact period (avoids time
    // discretization error contaminating the test).
    const int steps = 10000;
    const Scalar T = 2.0 * M_PI / w;
    const Scalar dt = T / steps;
    Scalar t = 0.0;
    for (int i = 0; i < steps; ++i) {
        s = rk4_step(s, t, dt, deriv);
        t += dt;
    }
    // After one period, return to initial state — RK4 is 4th-order accurate.
    EXPECT_NEAR(s(0), 1.0, 1e-9);
    EXPECT_NEAR(s(1), 0.0, 1e-9);
}

// ===========================================================================
// rk4_step_with_control — control sampling at each stage
// ===========================================================================
TEST(RK4, ControlIsSampledAtEachStage) {
    using Vec1 = Eigen::Matrix<double, 1, 1>;
    int control_calls = 0;

    auto deriv = [](const Vec1& /*s*/, Scalar /*t*/, double u) -> Vec1 {
        return Vec1(u);
    };
    auto control = [&control_calls](const Vec1& /*s*/, Scalar /*t*/) {
        ++control_calls;
        return 1.0;
    };

    Vec1 s = Vec1::Constant(0.0);
    Vec1 k1 = Vec1(1.0);
    s = rk4_step_with_control(s, 0.0, 0.1, deriv, control, k1);

    // Three control evaluations during k2/k3/k4 (k1 was supplied externally).
    EXPECT_EQ(control_calls, 3);
    EXPECT_NEAR(s(0), 0.1, 1e-15);  // ∫₀^0.1 1·dτ = 0.1
}

TEST(RK4, ControlOverload_NoK1) {
    using Vec1 = Eigen::Matrix<double, 1, 1>;
    auto deriv = [](const Vec1& /*s*/, Scalar t, double /*u*/) -> Vec1 {
        return Vec1(t);  // dx/dt = t
    };
    auto control = [](const Vec1& /*s*/, Scalar /*t*/) { return 0.0; };

    Vec1 s = Vec1::Constant(0.0);
    s = rk4_step_with_control(s, 0.0, 1.0, deriv, control);
    // ∫₀^1 t dt = 0.5
    EXPECT_NEAR(s(0), 0.5, 1e-15);
}

// ===========================================================================
// 13-element rocket state — couples to RocketDynamics
// ===========================================================================
static MassPropertiesModel make_mass_model() {
    StagePropertiesConfig sc;
    sc.mass_dry = 80.0;
    sc.mass_propellant = 50.0;
    sc.Ixx_full = 5.0;
    sc.Iyy_full = 60.0;
    sc.Izz_full = 60.0;
    sc.Ixx_empty = 3.5;
    sc.Iyy_empty = 35.0;
    sc.Izz_empty = 35.0;
    sc.xcg_full = 1.5;
    sc.xcg_empty = 1.2;
    sc.burn_time = 6.0;
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    return MassPropertiesModel(std::move(cfg));
}

TEST(RK4, Rocket13DOF_OneStep) {
    auto mp = make_mass_model();
    RocketDynamicsConfig c;
    c.gravity_model = GravityModel::Constant;
    c.use_inertia_derivative = true;
    c.inertia_derivative_max_norm = 0.0;
    c.inertia_derivative_dt = 1e-3;
    RocketDynamics rd(c, &mp);

    using Vec13 = Eigen::Matrix<double, 13, 1>;
    Vec13 state = Vec13::Zero();
    state(6) = 1.0;  // identity quaternion w=1

    // Constant body forces (no thrust scaling), zero moments.
    const Vector3 F_body(2000.0, 0.0, 0.0);
    const Vector3 M_body = Vector3::Zero();

    auto deriv = [&](const Vec13& s, Scalar t) -> Vec13 {
        const Vector3 pos = s.segment<3>(0);
        const Vector3 vel = s.segment<3>(3);
        const Vector4 q = s.segment<4>(6);
        const Vector3 omega = s.segment<3>(10);
        return rd.calculate_derivatives(pos, vel, q, omega, F_body, M_body,
                                         rd.get_mass(t), t);
    };

    const Scalar dt = 0.01;
    Vec13 next = rk4_step(state, 0.0, dt, deriv);

    // Sanity: after one tiny step the position should advance by ½·a·dt²
    // due to gravity + thrust.  Accel x ≈ +2000/130 = +15.38 m/s² (body→NED).
    // Plus gravity ≈ +9.806 m/s² in Z.
    EXPECT_NEAR(next(0), 0.0, 1e-3);  // pos x small
    EXPECT_NEAR(next(2), 0.5 * 9.80665 * dt * dt, 1e-9);
    EXPECT_GT(next(3), 0.0);  // vel x increasing (thrust along +X body)
    // Quaternion still near identity since no torque.
    EXPECT_NEAR(next(6), 1.0, 1e-9);
}

// ===========================================================================
// Compare RK4 to exact analytic solution on a thrust-free, drag-free fall.
// ===========================================================================
TEST(RK4, FreeFall_AgainstAnalytic) {
    auto mp = make_mass_model();
    RocketDynamicsConfig c;
    c.gravity_model = GravityModel::Constant;
    c.use_inertia_derivative = false;  // simpler comparison
    RocketDynamics rd(c, &mp);

    using Vec13 = Eigen::Matrix<double, 13, 1>;
    Vec13 state = Vec13::Zero();
    state(6) = 1.0;
    state(2) = -1000.0;  // 1 km altitude (NED Z down)

    auto deriv = [&](const Vec13& s, Scalar t) -> Vec13 {
        const Vector3 pos = s.segment<3>(0);
        const Vector3 vel = s.segment<3>(3);
        const Vector4 q = s.segment<4>(6);
        const Vector3 omega = s.segment<3>(10);
        return rd.calculate_derivatives(pos, vel, q, omega,
                                         Vector3::Zero(), Vector3::Zero(),
                                         rd.get_mass(t), t);
    };

    const Scalar dt = 0.01;
    Scalar t = 0.0;
    Vec13 s = state;
    for (int i = 0; i < 100; ++i) {  // 1.0 second total
        s = rk4_step(s, t, dt, deriv);
        t += dt;
    }
    const double expected_z = -1000.0 + 0.5 * 9.80665 * t * t;
    const double expected_vz = 9.80665 * t;
    EXPECT_NEAR(s(2), expected_z, 1e-6);
    EXPECT_NEAR(s(5), expected_vz, 1e-6);
}
