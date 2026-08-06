// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::LqrController.
//
// Coverage:
//   * Default factory builds, DARE converges in < 5 000 iter.
//   * Zero state-error → zero output.
//   * Saturation enforced per-axis with saturated=true.
//   * Closed-loop (A − B·K)·x decreases the cost x^T P x monotonically.
//   * Constructor rejects mis-shaped A / B / Q / R.
//   * Two distinct quat_cmds produce different moment outputs.
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-004, SR-CTL-LQR-005

#include <gtest/gtest.h>

#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/control.hpp"

#include <Eigen/Eigenvalues>

#include <cmath>

using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::LqrConfigError;
using jihad::gnc::LqrController;
using jihad::gnc::LqrControllerParams;
using jihad::gnc::LqrSchedule2DPoint;
using jihad::gnc::LqrScheduler2D;
using jihad::gnc::NavState;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

NavState identity_nav() {
    NavState n;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = Vector3::Zero();
    return n;
}

GuidanceCmd quat_cmd(const Vector4& q) {
    GuidanceCmd c;
    c.has_quat_cmd = true;
    c.quat_cmd = q;
    return c;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Default construction + DARE convergence.
// ---------------------------------------------------------------------------
TEST(LqrController, DefaultParamsConverge) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    EXPECT_GT(ctl.dare_iterations(), 0);
    EXPECT_LT(ctl.dare_iterations(), 5000);
    EXPECT_EQ(ctl.gain().rows(), 3);
    EXPECT_EQ(ctl.gain().cols(), 6);
    EXPECT_TRUE(ctl.cost_to_go().isApprox(ctl.cost_to_go().transpose(), 1e-9));
}

// ---------------------------------------------------------------------------
// 2. Zero state error → zero output.
// ---------------------------------------------------------------------------
TEST(LqrController, ZeroStateZeroOutput) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    NavState n = identity_nav();
    GuidanceCmd c;  // no quat_cmd, no omega_cmd → δθ=0, ω_err=0
    auto out = ctl.compute(n, c, 0);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
    EXPECT_FALSE(out.saturated);
}

// ---------------------------------------------------------------------------
// 3. Distinct commands produce distinct outputs.
// ---------------------------------------------------------------------------
TEST(LqrController, DifferentCommandsDifferentMoments) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    NavState n = identity_nav();

    // Pitch by ~0.1 rad about Y.
    Vector4 q1(std::cos(0.05), 0.0, std::sin(0.05), 0.0);
    // Yaw by ~0.1 rad about Z.
    Vector4 q2(std::cos(0.05), 0.0, 0.0, std::sin(0.05));

    auto u1 = ctl.compute(n, quat_cmd(q1), 0);
    auto u2 = ctl.compute(n, quat_cmd(q2), 0);

    EXPECT_GT((Vector3(u1.moment_body) - Vector3(u2.moment_body)).norm(), 1e-3);
}

// ---------------------------------------------------------------------------
// 4. Per-axis saturation flag is set.
// ---------------------------------------------------------------------------
TEST(LqrController, SaturatesPerAxis) {
    auto p = LqrControllerParams::make_default(0.01);
    p.moment_max = Vector3(0.001, 0.001, 0.001);  // very tight
    LqrController ctl(p);

    NavState n = identity_nav();
    Vector4 q_big(std::cos(0.5), std::sin(0.5), 0.0, 0.0);  // 1 rad roll
    auto out = ctl.compute(n, quat_cmd(q_big), 0);
    EXPECT_TRUE(out.saturated);
    EXPECT_LE(std::abs(out.moment_body(0)), 0.001 + 1e-12);
    EXPECT_LE(std::abs(out.moment_body(1)), 0.001 + 1e-12);
    EXPECT_LE(std::abs(out.moment_body(2)), 0.001 + 1e-12);
}

TEST(LqrController, ScheduledMomentLimitReplacesStaticFallbackLimit) {
    auto p = LqrControllerParams::make_default(0.01);
    p.moment_max = Vector3(100.0, 100.0, 100.0);
    LqrController ctl(p);
    LqrSchedule2DPoint point;
    point.mach = 0.0;
    point.altitude_m = 0.0;
    point.K = ctl.gain();
    point.moment_max = Vector3(0.002, 0.003, 0.004);
    ctl.set_schedule(LqrScheduler2D({0.0}, {0.0}, {point}));

    NavState n = identity_nav();
    Vector4 q_big(std::cos(0.5), std::sin(0.5), 0.0, 0.0);
    const auto out = ctl.compute(n, quat_cmd(q_big), 0);
    EXPECT_TRUE(out.saturated);
    EXPECT_LE(std::abs(out.moment_body(0)), 0.002 + 1e-12);
    EXPECT_LE(std::abs(out.moment_body(1)), 0.003 + 1e-12);
    EXPECT_LE(std::abs(out.moment_body(2)), 0.004 + 1e-12);
}

// ---------------------------------------------------------------------------
// 5. Closed-loop cost x^T P x is non-increasing under the unsaturated
//    LQR feedback (Lyapunov decrease).  This is the textbook
//    optimality property — a regression here means the gain is wrong.
// ---------------------------------------------------------------------------
TEST(LqrController, CostDecreasesUnderUnsaturatedFeedback) {
    auto p = LqrControllerParams::make_default(0.01);
    // Loose saturation so we exercise the unsaturated dynamics.
    p.moment_max = Vector3(1e6, 1e6, 1e6);
    LqrController ctl(p);

    Eigen::VectorXd x(6);
    x << 0.10, -0.05, 0.02, 0.00, 0.00, 0.00;

    Eigen::MatrixXd Acl = p.A - p.B * ctl.gain();
    const Scalar cost_initial = x.transpose() * ctl.cost_to_go() * x;
    Scalar cost_prev = cost_initial;
    for (int k = 0; k < 200; ++k) {
        x = Acl * x;
        const Scalar cost = x.transpose() * ctl.cost_to_go() * x;
        // Lyapunov decrease — allow tiny numerical noise; the
        // underlying inequality is strict.
        EXPECT_LE(cost, cost_prev + 1e-12);
        cost_prev = cost;
    }
    // The cost is the Lyapunov function — guarantee at least an
    // order-of-magnitude shrink so a regression that breaks the
    // gain (e.g. wrong sign) is caught even if monotonicity holds.
    EXPECT_LT(cost_prev, cost_initial * 1e-1);
}

// ---------------------------------------------------------------------------
// 6. Closed-loop A − B·K is Schur stable.
// ---------------------------------------------------------------------------
TEST(LqrController, ClosedLoopIsSchur) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    Eigen::MatrixXd Acl = ctl.params().A - ctl.params().B * ctl.gain();
    Eigen::EigenSolver<Eigen::MatrixXd> es(Acl);
    Scalar rho = 0;
    for (int i = 0; i < es.eigenvalues().size(); ++i) {
        rho = std::max(rho, std::abs(es.eigenvalues()(i)));
    }
    EXPECT_LT(rho, 1.0 - 1e-6);
}

// ---------------------------------------------------------------------------
// 7. Constructor rejects bad shapes.
// ---------------------------------------------------------------------------
TEST(LqrController, RejectsBadAShape) {
    auto p = LqrControllerParams::make_default(0.01);
    p.A = Eigen::MatrixXd::Identity(5, 5);  // wrong size
    EXPECT_THROW(LqrController{p}, LqrConfigError);
}

TEST(LqrController, RejectsBadBShape) {
    auto p = LqrControllerParams::make_default(0.01);
    p.B = Eigen::MatrixXd::Zero(6, 4);
    EXPECT_THROW(LqrController{p}, LqrConfigError);
}

// ---------------------------------------------------------------------------
// 8. recompute_gain() is idempotent.
// ---------------------------------------------------------------------------
TEST(LqrController, RecomputeGainIsIdempotent) {
    LqrController ctl(LqrControllerParams::make_default(0.01));
    Eigen::MatrixXd K_first = ctl.gain();
    ctl.recompute_gain();
    EXPECT_TRUE(ctl.gain().isApprox(K_first, 1e-12));
}
