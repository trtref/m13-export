// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::dynamics::RkmIntegrator (Stevens §3.4).
//
// Coverage:
//   * Constructor rejects bad atol / dt_min / dt_max.
//   * Single step on a linear ODE recovers the analytic solution to
//     within `atol + rtol·|x|`.
//   * `integrate_to` on x_dot = -x reaches e^{-t} with relative error
//     ≤ rtol.
//   * Step rejection: oversize dt on a stiff ODE produces an
//     `accepted=false` result with `dt_next < dt`.
//   * Vector ODE (harmonic oscillator) preserves energy within tol.
//   * `dt_min` floor: discontinuous f forces dt below dt_min →
//     RkmIntegratorError.
//
// @req SR-DYN-RKM-001, SR-DYN-RKM-002, SR-DYN-RKM-003, SR-DYN-RKM-004

#include <gtest/gtest.h>

#include "jihad/dynamics/adaptive_integrator.hpp"

#include <Eigen/Core>

#include <cmath>

using jihad::dynamics::AdaptiveStepResult;
using jihad::dynamics::RkmIntegrator;
using jihad::dynamics::RkmIntegratorError;
using jihad::dynamics::RkmOptions;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// 1. Constructor validation.
// ---------------------------------------------------------------------------
TEST(RkmIntegrator, RejectsNegativeTolerance) {
    RkmOptions opts;
    opts.atol = -1e-9;
    EXPECT_THROW(RkmIntegrator{opts}, RkmIntegratorError);
}

TEST(RkmIntegrator, RejectsBadDtWindow) {
    RkmOptions opts;
    opts.dt_min = 0.0;
    EXPECT_THROW(RkmIntegrator{opts}, RkmIntegratorError);

    opts.dt_min = 1.0;
    opts.dt_max = 0.5;
    EXPECT_THROW(RkmIntegrator{opts}, RkmIntegratorError);
}

TEST(RkmIntegrator, StepRejectsZeroDt) {
    RkmIntegrator integ;
    Eigen::VectorXd x(1);  x << 1.0;
    Scalar t = 0;
    auto f = [](const Eigen::VectorXd& y, Scalar) {
        Eigen::VectorXd dy(y.size()); dy << -y(0);
        return dy;
    };
    EXPECT_THROW(integ.step(f, x, t, 0.0), RkmIntegratorError);
}

// ---------------------------------------------------------------------------
// 2. Linear scalar ODE  x' = -x  →  x(t) = exp(-t).
// ---------------------------------------------------------------------------
TEST(RkmIntegrator, ExponentialDecayMatchesAnalytic) {
    RkmIntegrator integ;
    Eigen::VectorXd x(1);  x << 1.0;
    Scalar t = 0;

    auto f = [](const Eigen::VectorXd& y, Scalar) {
        Eigen::VectorXd dy(1); dy(0) = -y(0);
        return dy;
    };

    const int accepted = integ.integrate_to(f, x, t, /*t_final=*/2.0,
                                             /*dt_initial=*/0.1);
    EXPECT_GT(accepted, 0);
    EXPECT_NEAR(t, 2.0, 1e-12);
    const Scalar expected = std::exp(-2.0);
    EXPECT_LT(std::abs(x(0) - expected) / expected, 1e-6);
}

// ---------------------------------------------------------------------------
// 3. Step rejection on a stiff problem.
// ---------------------------------------------------------------------------
// x' = -100·x  (very stiff for explicit RK).  An initial dt of 0.5 is
// way too aggressive — the integrator must reject the first step.
TEST(RkmIntegrator, OversizedDtIsRejected) {
    RkmOptions opts;
    opts.atol = 1e-9;
    opts.rtol = 1e-7;
    RkmIntegrator integ(opts);

    Eigen::VectorXd x(1); x << 1.0;
    Scalar t = 0;
    auto f = [](const Eigen::VectorXd& y, Scalar) {
        Eigen::VectorXd dy(1); dy(0) = -100.0 * y(0);
        return dy;
    };

    auto res = integ.step(f, x, t, /*dt=*/0.5);
    EXPECT_FALSE(res.accepted);
    EXPECT_LT(res.dt_next, 0.5);
    EXPECT_GT(res.relative_error, 1.0);
    // x and t are unchanged on rejection.
    EXPECT_DOUBLE_EQ(x(0), 1.0);
    EXPECT_DOUBLE_EQ(t, 0.0);
}

// ---------------------------------------------------------------------------
// 4. Step acceptance grows the step on an easy problem.
// ---------------------------------------------------------------------------
TEST(RkmIntegrator, StepGrowsAfterEasyAccept) {
    RkmIntegrator integ;
    Eigen::VectorXd x(1); x << 1.0;
    Scalar t = 0;
    auto f = [](const Eigen::VectorXd& y, Scalar) {
        Eigen::VectorXd dy(1); dy(0) = -0.01 * y(0);  // very mild decay
        return dy;
    };

    auto res = integ.step(f, x, t, /*dt=*/1e-4);
    EXPECT_TRUE(res.accepted);
    EXPECT_GT(res.dt_next, 1e-4);
}

// ---------------------------------------------------------------------------
// 5. Harmonic oscillator (vector ODE) — energy preserved.
//
// State = [x; v];  x'' = -x  →  x = cos(t), v = -sin(t).
// Energy  E = ½(x² + v²) = ½ for all t.  Adaptive RKM should hold
// energy to within 1e-6 over 10 periods.
// ---------------------------------------------------------------------------
TEST(RkmIntegrator, HarmonicOscillatorEnergyDrift) {
    RkmOptions opts;
    opts.atol = 1e-10;
    opts.rtol = 1e-9;
    RkmIntegrator integ(opts);

    Eigen::VectorXd x(2);  x << 1.0, 0.0;       // (x, v) = (1, 0)
    Scalar t = 0;
    auto f = [](const Eigen::VectorXd& y, Scalar) {
        Eigen::VectorXd dy(2);
        dy(0) =  y(1);
        dy(1) = -y(0);
        return dy;
    };

    integ.integrate_to(f, x, t, /*t_final=*/2.0 * M_PI * 10.0,
                        /*dt_initial=*/0.01);
    EXPECT_NEAR(t, 2.0 * M_PI * 10.0, 1e-12);

    const Scalar energy_init  = 0.5;
    const Scalar energy_final = 0.5 * (x(0) * x(0) + x(1) * x(1));
    EXPECT_LT(std::abs(energy_final - energy_init), 1e-6);
}

// ---------------------------------------------------------------------------
// 6. dt_min floor: discontinuous f triggers an error.
// ---------------------------------------------------------------------------
TEST(RkmIntegrator, DtCollapseRaises) {
    RkmOptions opts;
    opts.atol = 1e-15;
    opts.rtol = 1e-15;
    opts.dt_min = 1e-3;
    opts.dt_max = 1.0;
    RkmIntegrator integ(opts);

    Eigen::VectorXd x(1); x << 1.0;
    Scalar t = 0;

    // Discontinuous derivative: switches sign at t = 0.5.  Adaptive
    // RKM should keep shrinking dt across the discontinuity until it
    // hits dt_min and gives up.
    auto f = [](const Eigen::VectorXd& y, Scalar tau) {
        Eigen::VectorXd dy(1);
        dy(0) = (tau < 0.5) ? -y(0) : 1e8 * y(0);  // huge jump
        return dy;
    };

    EXPECT_THROW(integ.integrate_to(f, x, t, 1.0, 0.5),
                  RkmIntegratorError);
}

// ---------------------------------------------------------------------------
// 7. Tolerance tightening shrinks per-step error.
//
// Run the same exponential-decay problem with two tolerance levels and
// verify the relative error against the analytic solution shrinks.
// ---------------------------------------------------------------------------
TEST(RkmIntegrator, TighterToleranceReducesError) {
    auto f = [](const Eigen::VectorXd& y, Scalar) {
        Eigen::VectorXd dy(1); dy(0) = -y(0);
        return dy;
    };
    auto run_to = [&](Scalar atol, Scalar rtol) -> Scalar {
        RkmOptions o; o.atol = atol; o.rtol = rtol;
        RkmIntegrator integ(o);
        Eigen::VectorXd x(1); x << 1.0;
        Scalar t = 0;
        integ.integrate_to(f, x, t, 5.0, 0.01);
        return std::abs(x(0) - std::exp(-5.0));
    };
    const Scalar e_loose = run_to(1e-3, 1e-3);
    const Scalar e_tight = run_to(1e-9, 1e-9);
    EXPECT_LT(e_tight, e_loose);
}
