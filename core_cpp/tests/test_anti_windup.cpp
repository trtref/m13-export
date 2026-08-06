// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for back-calc + ObserverAntiWindup (Stevens.G8).
//
// @req SR-CTL-AW-001, SR-CTL-AW-002, SR-CTL-AW-003

#include <gtest/gtest.h>

#include "jihad/gnc/anti_windup.hpp"

using jihad::gnc::AntiWindupError;
using jihad::gnc::apply_back_calc;
using jihad::gnc::ObserverAntiWindup;
using jihad::gnc::ObserverAwParams;
using jihad::gnc::saturate;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// (1) saturate() basics.
// ---------------------------------------------------------------------------
TEST(AntiWindup, SaturateBasics) {
    EXPECT_DOUBLE_EQ(saturate(0.5, -1.0, 1.0), 0.5);
    EXPECT_DOUBLE_EQ(saturate(2.0, -1.0, 1.0), 1.0);
    EXPECT_DOUBLE_EQ(saturate(-3.0, -1.0, 1.0), -1.0);
}

// ---------------------------------------------------------------------------
// (2) Back-calc tracking: integrator stops winding up while saturated.
//
// Setup: integrator with K_aw on a step demand exceeding the actuator.
// Saturated:   u_unsat = K_p·e + ξ, u_sat = u_max.
// With back-calc:  ξ_dot = e − K_aw·(u_unsat − u_sat) → ≈ 0 at steady-state.
// ---------------------------------------------------------------------------
TEST(AntiWindup, BackCalcStopsIntegratorWindup) {
    Scalar xi = 0;
    const Scalar dt = 0.001;
    const Scalar K_aw = 5.0;
    const Scalar u_max = 1.0;
    Scalar e = 10.0;        // huge error — saturating.

    Scalar last_xi = 0;
    for (int k = 0; k < 1000; ++k) {
        Scalar u_unsat = e + xi;        // K_p = 1 implicit
        Scalar u_sat   = std::clamp(u_unsat, -u_max, u_max);
        last_xi = xi;
        apply_back_calc(xi, e, u_unsat, u_sat, K_aw, dt);
    }
    // ξ should converge to a finite steady-state, not blow up.
    EXPECT_LT(std::abs(xi), 100.0);
    EXPECT_LT(std::abs(xi - last_xi), 1.0);  // converged
}

// ---------------------------------------------------------------------------
// (3) Back-calc with K_aw = 0 → no anti-windup → unbounded growth.
// ---------------------------------------------------------------------------
TEST(AntiWindup, NoAntiWindupGrowsUnbounded) {
    Scalar xi = 0;
    Scalar e = 10.0;
    for (int k = 0; k < 1000; ++k) {
        Scalar u_unsat = e + xi;
        Scalar u_sat = std::clamp(u_unsat, -1.0, 1.0);
        apply_back_calc(xi, e, u_unsat, u_sat, /*K_aw=*/0.0, /*dt=*/0.001);
    }
    EXPECT_GT(xi, 9.0);     // ≈ e · 1 sec = 10
}

// ---------------------------------------------------------------------------
// (4) Validation: AntiWindupError on bad shapes.
// ---------------------------------------------------------------------------
TEST(AntiWindup, RejectsNonSquareA) {
    ObserverAwParams p;
    p.A = Eigen::MatrixXd(2, 3); p.A.setZero();
    p.B = Eigen::MatrixXd(2, 1); p.B.setZero();
    p.C = Eigen::MatrixXd(1, 2); p.C.setZero();
    p.K = Eigen::MatrixXd(1, 2); p.K.setZero();
    p.L = Eigen::MatrixXd(2, 1); p.L.setZero();
    p.u_min = Eigen::VectorXd(1); p.u_min(0) = -1;
    p.u_max = Eigen::VectorXd(1); p.u_max(0) = 1;
    EXPECT_THROW(ObserverAntiWindup{p}, AntiWindupError);
}

TEST(AntiWindup, RejectsBadUMaxOrder) {
    ObserverAwParams p;
    p.A = Eigen::MatrixXd::Zero(2, 2);
    p.B = Eigen::MatrixXd::Zero(2, 1);
    p.C = Eigen::MatrixXd::Zero(1, 2);
    p.K = Eigen::MatrixXd::Zero(1, 2);
    p.L = Eigen::MatrixXd::Zero(2, 1);
    p.u_min = Eigen::VectorXd(1); p.u_min(0) = 1.0;
    p.u_max = Eigen::VectorXd(1); p.u_max(0) = -1.0;
    EXPECT_THROW(ObserverAntiWindup{p}, AntiWindupError);
}

// ---------------------------------------------------------------------------
// (5) Observer-AW smoke test on a stable scalar plant.
//   Plant:    ẋ = -x + u,   y = x.
//   Discrete: A_d = exp(-dt) ≈ 1 - dt for small dt.
//   K = [10] (state feedback), L = [5] (observer).
//   Saturation at ±0.5.
// ---------------------------------------------------------------------------
TEST(AntiWindup, ObserverAwTrackingDoesNotBlowUp) {
    ObserverAwParams p;
    p.A = (Eigen::Matrix<Scalar, 1, 1>() << -1.0).finished();
    p.B = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.C = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.K = (Eigen::Matrix<Scalar, 1, 1>() << 10.0).finished();
    p.L = (Eigen::Matrix<Scalar, 1, 1>() << 5.0).finished();
    p.u_min = Eigen::VectorXd(1); p.u_min(0) = -0.5;
    p.u_max = Eigen::VectorXd(1); p.u_max(0) =  0.5;
    p.default_dt = 0.001;
    ObserverAntiWindup aw(p);

    // Drive with a large reference; the controller will saturate.
    Eigen::VectorXd r(1); r(0) = 100.0;
    Eigen::VectorXd y(1); y(0) =   0.0;

    for (int k = 0; k < 500; ++k) {
        auto u_sat = aw.update(r, y);
        EXPECT_LE(u_sat(0), p.u_max(0) + 1e-12);
        EXPECT_GE(u_sat(0), p.u_min(0) - 1e-12);
    }
    EXPECT_TRUE(aw.last_saturated());
    EXPECT_LT(std::abs(aw.x_hat()(0)), 1e9);   // sanity
}

// ---------------------------------------------------------------------------
// (6) Reset clears observer state.
// ---------------------------------------------------------------------------
TEST(AntiWindup, ResetClearsObserver) {
    ObserverAwParams p;
    p.A = (Eigen::Matrix<Scalar, 1, 1>() << -1.0).finished();
    p.B = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.C = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.K = (Eigen::Matrix<Scalar, 1, 1>() << 10.0).finished();
    p.L = (Eigen::Matrix<Scalar, 1, 1>() << 5.0).finished();
    p.u_min = Eigen::VectorXd(1); p.u_min(0) = -0.5;
    p.u_max = Eigen::VectorXd(1); p.u_max(0) =  0.5;
    ObserverAntiWindup aw(p);

    Eigen::VectorXd r(1); r(0) = 100.0;
    Eigen::VectorXd y(1); y(0) =   0.0;
    for (int k = 0; k < 100; ++k) aw.update(r, y);
    EXPECT_NE(aw.x_hat()(0), 0.0);

    aw.reset();
    EXPECT_EQ(aw.x_hat()(0), 0.0);
    EXPECT_FALSE(aw.last_saturated());
}
