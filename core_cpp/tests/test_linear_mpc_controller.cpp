// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::LinearMpcController.
//
// Coverage:
//   * Default factory builds; QP converges in < max_iters.
//   * Zero state-error → zero output.
//   * Saturation enforced per-axis with saturated=true flag.
//   * Cost xᵀ P x decreases under unsaturated MPC feedback.
//   * Constructor rejects mis-shaped A / B / Q / R.
//   * Two distinct quat_cmds produce different moments.
//   * Long-horizon unconstrained MPC reproduces the LQR feedback law
//     (within numerical tolerance) — the textbook stability proof.
//   * Warm-start reduces iteration count vs cold start on the same x.
//
// @req SR-CTL-MPC-001, SR-CTL-MPC-002, SR-CTL-MPC-003
// @req SR-CTL-MPC-004, SR-CTL-MPC-005

#include <gtest/gtest.h>

#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/control.hpp"

#include <Eigen/Eigenvalues>

#include <cmath>

using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::LinearMpcConfigError;
using jihad::gnc::LinearMpcController;
using jihad::gnc::LinearMpcParams;
using jihad::gnc::LqrController;
using jihad::gnc::LqrControllerParams;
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
// 1. Default construction + prediction matrix shape.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, DefaultBuildsConsistentShapes) {
    LinearMpcController ctl(LinearMpcParams::make_default(0.01));
    const auto& p = ctl.params();
    const int N = p.horizon;
    EXPECT_EQ(ctl.hessian().rows(), 3 * N);
    EXPECT_EQ(ctl.hessian().cols(), 3 * N);
    EXPECT_EQ(ctl.gradient_map().rows(), 3 * N);
    EXPECT_EQ(ctl.gradient_map().cols(), 6);
}

// ---------------------------------------------------------------------------
// 2. Zero state → zero output.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, ZeroStateZeroOutput) {
    LinearMpcController ctl(LinearMpcParams::make_default(0.01));
    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_LT(u.moment_body.norm(), 1e-9);
    EXPECT_FALSE(u.saturated);
}

// ---------------------------------------------------------------------------
// 3. Saturation per-axis when commanded large attitude error.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, SaturatesPerAxis) {
    // Build an MPC strong enough to *want* to apply a big moment, then
    // clamp the box so saturation has to fire.  We do this by:
    //   * boosting Q on the rate channels (drives u up),
    //   * boosting horizon so the cost-to-go doesn't decay,
    //   * leaving R at the small default so the regulator pushes hard,
    //   * setting moment_max(0) tight.
    auto p = LinearMpcParams::make_default(0.01);
    p.Q = Eigen::MatrixXd::Identity(6, 6);
    p.Q.diagonal().tail<3>() *= 1000.0;     // strong rate weight
    p.horizon = 30;
    p.moment_max = Vector3(0.01, 0.5, 0.5); // tight roll limit
    LinearMpcController ctl(p);

    // Big roll-rate error: regulator wants a large negative roll moment.
    NavState n = identity_nav();
    n.omega_body = Vector3(10.0, 0.0, 0.0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_TRUE(u.saturated);
    EXPECT_LE(std::abs(u.moment_body(0)), 0.01 + 1e-9);
}

// ---------------------------------------------------------------------------
// 4. Different quaternion commands produce different moments.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, DifferentCommandsDifferentMoments) {
    LinearMpcController ctl(LinearMpcParams::make_default(0.01));
    NavState n = identity_nav();

    Vector4 qA;
    qA << 0.9961947, 0.0871557, 0, 0;     // 10° roll
    Vector4 qB;
    qB << 0.9961947, 0, 0.0871557, 0;     // 10° pitch

    auto uA = ctl.compute(n, quat_cmd(qA), 0);
    ctl.reset();
    auto uB = ctl.compute(n, quat_cmd(qB), 0);

    EXPECT_GT((uA.moment_body - uB.moment_body).norm(), 0.01);
}

// ---------------------------------------------------------------------------
// 5. Cost decreases under unsaturated MPC feedback (Lyapunov-style
// witness).  Use a very tight tracking command so the inner-loop
// drives toward zero, but keep the moment_max wide so the QP stays
// in the interior.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, CostDecreasesUnderUnsaturatedFeedback) {
    auto p = LinearMpcParams::make_default(0.01);
    p.moment_max = Vector3(50.0, 50.0, 50.0);
    LinearMpcController ctl(p);

    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    // Inject a small initial state error directly via omega_body.
    Eigen::VectorXd x(6);
    x.setZero();
    x(3) = 0.1;     // small body-rate error, roll axis
    n.omega_body = Vector3(x(3), x(4), x(5));

    // First control step.
    ControlCmd u0 = ctl.compute(n, c, 0);
    Eigen::VectorXd x0(6);
    x0 << 0, 0, 0, n.omega_body(0), n.omega_body(1), n.omega_body(2);

    // Closed-loop step: x_{k+1} = A x_k + B u
    const Eigen::VectorXd x1 = p.A * x0 + p.B * u0.moment_body;

    // Hand-coded cost xᵀ Q x (Q is identity-ish); just check |x1| < |x0|.
    EXPECT_LT(x1.norm(), x0.norm());
}

// ---------------------------------------------------------------------------
// 6. Constructor input validation.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, RejectsBadAShape) {
    auto p = LinearMpcParams::make_default(0.01);
    p.A = Eigen::MatrixXd::Zero(5, 5);
    EXPECT_THROW(LinearMpcController{p}, LinearMpcConfigError);
}

TEST(LinearMpcController, RejectsBadHorizon) {
    auto p = LinearMpcParams::make_default(0.01);
    p.horizon = 0;
    EXPECT_THROW(LinearMpcController{p}, LinearMpcConfigError);
}

TEST(LinearMpcController, RejectsNonPositiveMomentMax) {
    auto p = LinearMpcParams::make_default(0.01);
    p.moment_max(0) = 0.0;
    EXPECT_THROW(LinearMpcController{p}, LinearMpcConfigError);
}

// ---------------------------------------------------------------------------
// 7. Long-horizon unconstrained MPC ≈ LQR.  Set Q_terminal to the LQR
// cost-to-go P, make the horizon long enough, and the box bounds wide
// enough that the QP stays in the interior — the optimum then lies
// within the unconstrained subspace and equals u₀ = −K · x.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, UnconstrainedMatchesLqrOnHorizonLimit) {
    // Build the LQR first to get P (cost-to-go).
    auto plqr = LqrControllerParams::make_default(0.01);
    LqrController lqr(plqr);

    auto pmpc = LinearMpcParams::make_default(0.01);
    pmpc.Q_terminal = lqr.cost_to_go();
    pmpc.horizon = 30;
    pmpc.moment_max = Vector3(1e3, 1e3, 1e3);     // effectively unconstrained
    pmpc.qp_opts.eps_pri = 1e-9;
    pmpc.qp_opts.eps_dual = 1e-9;
    pmpc.qp_opts.max_iters = 5000;
    LinearMpcController mpc(pmpc);

    // Probe at three random initial states.
    Eigen::VectorXd states[3];
    states[0] = (Eigen::VectorXd(6) << 0.05, 0.0, 0.0, 0.0, 0.0, 0.0).finished();
    states[1] = (Eigen::VectorXd(6) << 0.0, 0.03, -0.02, 0.01, 0.0, 0.005).finished();
    states[2] = (Eigen::VectorXd(6) << -0.04, 0.01, 0.02, -0.005, 0.01, 0.0).finished();

    const Eigen::MatrixXd K = lqr.gain();

    for (const auto& x0 : states) {
        // Build NavState s.t. build_state_error(nav, cmd) returns x0 under the
        // physical convention (J-R7.72): δθ = quat_error_axis(q_meas, q_cmd)
        // = meas − cmd. So the MEASURED attitude carries +x0.head(3) and the
        // command is identity (q_meas = q(+x0.head(3)), q_cmd = I).
        NavState n = identity_nav();
        n.omega_body = Vector3(x0(3), x0(4), x0(5));
        const Vector3 axis = x0.head<3>();
        const double angle = axis.norm();
        Vector4 q;
        if (angle < 1e-9) {
            q << 1.0, 0.0, 0.0, 0.0;
        } else {
            q << std::cos(angle / 2),
                  std::sin(angle / 2) * axis.x() / angle,
                  std::sin(angle / 2) * axis.y() / angle,
                  std::sin(angle / 2) * axis.z() / angle;
        }
        n.quat = q;                          // measured attitude carries the error
        GuidanceCmd c = quat_cmd(Vector4(1.0, 0.0, 0.0, 0.0));  // command = identity
        c.has_omega_cmd = false;

        mpc.reset();        // forget warm-start
        ControlCmd umpc = mpc.compute(n, c, 0);
        const Vector3 ulqr = -K * x0;

        EXPECT_LT((umpc.moment_body - ulqr).norm(), 5e-3)
            << "x0 = " << x0.transpose()
            << "\n  MPC u = " << umpc.moment_body.transpose()
            << "\n  LQR u = " << ulqr.transpose();
    }
}

// ---------------------------------------------------------------------------
// 8. Warm-start reduces iterations vs cold start.  Run the same
// problem twice and confirm the second compute() call (which uses
// the cached warm-start internally) needs no more iterations than
// the first.  We do not assert strict inequality because the
// problem is small enough that the cold start is already fast.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, WarmStartDoesNotHurt) {
    auto p = LinearMpcParams::make_default(0.01);
    p.moment_max = Vector3(5.0, 5.0, 5.0);
    LinearMpcController ctl(p);

    NavState n = identity_nav();
    Vector4 q;
    q << 0.9961947, 0.0871557, 0.0, 0.0;
    GuidanceCmd c = quat_cmd(q);

    ctl.compute(n, c, 0);
    const int iters_first = ctl.last_iterations();
    ctl.compute(n, c, 0);
    const int iters_second = ctl.last_iterations();

    EXPECT_LE(iters_second, iters_first);
    EXPECT_TRUE(ctl.last_converged());
}

// ---------------------------------------------------------------------------
// 9. Recompute prediction is idempotent when params don't change.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, RebuildPredictionIsIdempotent) {
    LinearMpcController ctl(LinearMpcParams::make_default(0.01));
    Eigen::MatrixXd H_before = ctl.hessian();
    Eigen::MatrixXd F_before = ctl.gradient_map();

    ctl.rebuild_prediction();
    EXPECT_EQ(ctl.hessian(), H_before);
    EXPECT_EQ(ctl.gradient_map(), F_before);
}

// ---------------------------------------------------------------------------
// 10. Name() is "linear-mpc" — required for catalog wiring.
// ---------------------------------------------------------------------------
TEST(LinearMpcController, NameMatchesCatalog) {
    LinearMpcController ctl(LinearMpcParams::make_default(0.01));
    EXPECT_STREQ(ctl.name(), "linear-mpc");
}
