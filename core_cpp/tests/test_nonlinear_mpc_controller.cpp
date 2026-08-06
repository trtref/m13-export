// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::NonlinearMpcController.
//
// Coverage (12 cases):
//   * Default factory builds; SCP terminates within max_scp_iters.
//   * Zero state-error → zero output.
//   * Saturation enforced per-axis with saturated=true flag.
//   * Two distinct quat_cmds produce different moments.
//   * Cost decreases under unsaturated SCP feedback.
//   * Constructor rejects bad horizon / nx / nu / dt / max_scp_iters.
//   * Long-horizon unconstrained NMPC ≈ LQR feedback (the SCP-vs-LQR
//     witness — convergence to the unconstrained optimum).
//   * Warm-start does not increase iterations vs cold start.
//   * Trust region bounds the per-iteration input change.
//   * Custom linearizer is consumed (set_dynamics_linearizer round-trip).
//   * Reset clears the internal trajectories.
//   * Name() is the catalog id "nonlinear-mpc".
//
// @req SR-CTL-NMPC-001, SR-CTL-NMPC-002, SR-CTL-NMPC-003

#include <gtest/gtest.h>

#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/nonlinear_mpc_controller.hpp"
#include "jihad/gnc/types.hpp"

#include <cmath>
#include <limits>

using jihad::gnc::ControlCmd;
using jihad::gnc::DynamicsLinearizer;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::LinearizedDynamics;
using jihad::gnc::LqrController;
using jihad::gnc::LqrControllerParams;
using jihad::gnc::NavState;
using jihad::gnc::NonlinearMpcConfigError;
using jihad::gnc::NonlinearMpcController;
using jihad::gnc::NonlinearMpcParams;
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
    c.has_omega_cmd = false;
    return c;
}

NonlinearMpcParams default_params(double dt = 0.01) {
    NonlinearMpcParams p;
    p.horizon = 15;
    p.dt = dt;
    p.nx = 6;
    p.nu = 3;
    p.moment_max = Vector3(5.0, 5.0, 5.0);
    p.max_scp_iters = 3;
    p.scp_tol = 1e-3;
    p.trust_region = 0.5;
    p.warm_start = true;
    return p;
}

// Shared LQR-matched linearizer for the SCP-vs-LQR witness test.
DynamicsLinearizer lqr_matched_linearizer(const LqrControllerParams& plqr) {
    return [plqr](const Eigen::VectorXd& /*x*/, const Eigen::VectorXd& /*u*/,
                  Scalar /*dt*/) {
        LinearizedDynamics ld;
        ld.A = plqr.A;
        ld.B = plqr.B;
        ld.c = Eigen::VectorXd::Zero(plqr.A.rows());
        return ld;
    };
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Default construction + SCP terminates within max_scp_iters.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, DefaultBuildsAndConverges) {
    NonlinearMpcController ctl(default_params());
    NavState n = identity_nav();
    n.omega_body = Vector3(0.05, 0.0, 0.0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_GE(ctl.last_scp_iters(), 1);
    EXPECT_LE(ctl.last_scp_iters(), 3);
    EXPECT_TRUE(std::isfinite(ctl.last_cost()));
    EXPECT_GE(ctl.last_cost(), 0.0);
    EXPECT_EQ(ctl.last_u_trajectory().size(), 15u);
    EXPECT_TRUE(std::isfinite(u.moment_body.norm()));
}

// ---------------------------------------------------------------------------
// 2. Zero state → zero output.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, ZeroStateZeroOutput) {
    NonlinearMpcController ctl(default_params());
    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_LT(u.moment_body.norm(), 1e-9);
    EXPECT_FALSE(u.saturated);
}

// ---------------------------------------------------------------------------
// 3. Saturation per-axis when commanded large body-rate.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, SaturatesPerAxis) {
    auto p = default_params();
    p.horizon = 30;
    p.moment_max = Vector3(0.01, 0.5, 0.5);  // tight roll limit
    // Strong rate weight drives the SCP optimum hard.
    p.Q = Eigen::MatrixXd::Identity(6, 6);
    p.Q.diagonal().tail<3>() *= 1000.0;
    p.R = 0.01 * Eigen::MatrixXd::Identity(3, 3);
    NonlinearMpcController ctl(p);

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
// 4. Different rate commands → different moments.  The controller's
// canonical state error is `x = [δθ; ω - ω_des]`, so two distinct
// `omega_cmd` values must produce two distinct moments on a non-zero
// body rate.  We drive via `omega_cmd` (not `quat_cmd`) because the
// rate path is the cleanest single-axis demonstration that the SCP
// loop is actually responding to the command.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, DifferentCommandsDifferentMoments) {
    NonlinearMpcController ctl(default_params());
    NavState n = identity_nav();
    n.omega_body = Vector3(0.0, 0.0, 0.0);

    GuidanceCmd cA;
    cA.has_quat_cmd = false;
    cA.has_omega_cmd = true;
    cA.omega_cmd = Vector3(0.5, 0.0, 0.0);  // roll-rate target

    GuidanceCmd cB;
    cB.has_quat_cmd = false;
    cB.has_omega_cmd = true;
    cB.omega_cmd = Vector3(0.0, 0.5, 0.0);  // pitch-rate target

    auto uA = ctl.compute(n, cA, 0);
    ctl.reset();
    auto uB = ctl.compute(n, cB, 0);

    EXPECT_GT((uA.moment_body - uB.moment_body).norm(), 1e-3)
        << "uA = " << uA.moment_body.transpose()
        << "\n  uB = " << uB.moment_body.transpose();
}

// ---------------------------------------------------------------------------
// 5. Cost decreases under unsaturated SCP feedback (Lyapunov-style witness).
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, CostDecreasesUnderUnsaturatedFeedback) {
    auto p = default_params();
    p.horizon = 30;
    p.moment_max = Vector3(50.0, 50.0, 50.0);
    p.trust_region = 10.0;  // wide enough that SCP is unconstrained
    NonlinearMpcController ctl(p);

    NavState n = identity_nav();
    n.omega_body = Vector3(0.1, 0.0, 0.0);  // small roll-rate error
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u0 = ctl.compute(n, c, 0);

    // Apply the moment to the same identity-inertia plant the controller
    // assumes and check the rate energy decreases.
    const double dt = p.dt;
    const Vector3 omega1 = n.omega_body + dt * u0.moment_body;  // J = I
    EXPECT_LT(omega1.norm(), n.omega_body.norm());
}

// ---------------------------------------------------------------------------
// 6. Constructor input validation.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, RejectsBadHorizon) {
    auto p = default_params();
    p.horizon = 0;
    EXPECT_THROW(NonlinearMpcController{p}, NonlinearMpcConfigError);
}

TEST(NonlinearMpcController, RejectsBadNxNu) {
    auto p = default_params();
    p.nx = 0;
    EXPECT_THROW(NonlinearMpcController{p}, NonlinearMpcConfigError);

    auto p2 = default_params();
    p2.nu = -1;
    EXPECT_THROW(NonlinearMpcController{p2}, NonlinearMpcConfigError);
}

TEST(NonlinearMpcController, RejectsBadDtAndIters) {
    auto p = default_params();
    p.dt = 0;
    EXPECT_THROW(NonlinearMpcController{p}, NonlinearMpcConfigError);

    auto p2 = default_params();
    p2.max_scp_iters = 0;
    EXPECT_THROW(NonlinearMpcController{p2}, NonlinearMpcConfigError);
}

// ---------------------------------------------------------------------------
// 7. Long-horizon unconstrained NMPC ≈ LQR feedback.  Match the
// linearizer to the LQR plant, set Q/R to the LQR cost, widen the
// box bounds so the optimum is interior, and confirm u_NMPC ≈ -K·x
// for several initial states.  The trust region is widened too so
// SCP can take the full LQR step in one iteration.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, UnconstrainedMatchesLqrOnHorizonLimit) {
    auto plqr = LqrControllerParams::make_default(0.01);
    LqrController lqr(plqr);

    auto pnmpc = default_params(0.01);
    pnmpc.horizon = 30;
    pnmpc.moment_max = Vector3(1e3, 1e3, 1e3);
    pnmpc.trust_region = 1e3;
    pnmpc.scp_tol = 1e-9;
    pnmpc.max_scp_iters = 8;
    pnmpc.Q = plqr.Q;
    pnmpc.R = plqr.R;
    pnmpc.Qf = lqr.cost_to_go();
    NonlinearMpcController ctl(pnmpc);
    ctl.set_dynamics_linearizer(lqr_matched_linearizer(plqr));

    Eigen::VectorXd states[3];
    states[0] = (Eigen::VectorXd(6) << 0.0, 0.0, 0.0, 0.05, 0.0, 0.0).finished();
    states[1] = (Eigen::VectorXd(6) << 0.0, 0.0, 0.0, 0.0, 0.03, -0.02).finished();
    states[2] = (Eigen::VectorXd(6) << 0.0, 0.0, 0.0, -0.01, 0.02, 0.005).finished();

    const Eigen::MatrixXd K = lqr.gain();

    for (const auto& x0 : states) {
        NavState n = identity_nav();
        n.omega_body = Vector3(x0(3), x0(4), x0(5));
        GuidanceCmd c;
        c.has_quat_cmd = false;
        c.has_omega_cmd = false;

        ctl.reset();
        ControlCmd u = ctl.compute(n, c, 0);
        const Vector3 u_lqr = -K * x0;

        EXPECT_LT((u.moment_body - u_lqr).norm(), 5e-2)
            << "x0 = " << x0.transpose()
            << "\n  NMPC u = " << u.moment_body.transpose()
            << "\n  LQR u  = " << u_lqr.transpose();
    }
}

// ---------------------------------------------------------------------------
// 8. Warm-start does not increase iterations vs cold start.  Apply
// the same command twice and check the second compute() needs no
// more iterations than the first.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, WarmStartDoesNotIncreaseIters) {
    auto p = default_params();
    p.scp_tol = 1e-4;  // tight enough to not bail on iter 1
    p.max_scp_iters = 5;
    NonlinearMpcController ctl(p);

    NavState n = identity_nav();
    Vector4 q;
    q << 0.9961947, 0.0871557, 0.0, 0.0;
    GuidanceCmd c = quat_cmd(q);

    ctl.compute(n, c, 0);
    const int iters_first = ctl.last_scp_iters();
    ctl.compute(n, c, 0);
    const int iters_second = ctl.last_scp_iters();

    EXPECT_LE(iters_second, iters_first);
}

// ---------------------------------------------------------------------------
// 9. Trust region clamps the per-iteration input change.  Set the
// trust region tight, apply a large state error, and confirm the
// returned moment respects ‖u_0‖ ≤ trust_region (since u_ref starts
// at zero on the first call after reset).
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, TrustRegionClampsInputChange) {
    auto p = default_params();
    p.trust_region = 0.1;
    p.moment_max = Vector3(50.0, 50.0, 50.0);  // box wider than trust region
    p.warm_start = false;                       // cold start so u_ref = 0
    p.max_scp_iters = 1;                        // single SCP iter
    NonlinearMpcController ctl(p);

    NavState n = identity_nav();
    n.omega_body = Vector3(5.0, 0.0, 0.0);  // big error
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    // After 1 SCP iter from u_ref = 0, ‖u_0 - 0‖ ≤ trust_region.
    EXPECT_LE(u.moment_body.norm(), p.trust_region + 1e-9);
}

// ---------------------------------------------------------------------------
// 10. Custom linearizer is consumed.  Inject a constant-bias linearizer
// and verify the rollout reflects the bias (cost differs from the
// default linearizer for the same inputs).
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, CustomLinearizerIsConsumed) {
    auto p = default_params();
    NonlinearMpcController ctl_a(p);
    NonlinearMpcController ctl_b(p);

    // Inject a different B matrix into ctl_b's linearizer.
    ctl_b.set_dynamics_linearizer(
        [dt = p.dt](const Eigen::VectorXd& /*x*/,
                    const Eigen::VectorXd& /*u*/, Scalar /*tdt*/) {
            LinearizedDynamics ld;
            ld.A = Eigen::MatrixXd::Identity(6, 6);
            ld.A.block(0, 3, 3, 3) = dt * Eigen::Matrix3d::Identity();
            ld.B = Eigen::MatrixXd::Zero(6, 3);
            // 10× the default B so the controller sees a more responsive
            // plant and computes a smaller moment for the same error.
            ld.B.block(0, 0, 3, 3) = 5.0 * dt * dt * Eigen::Matrix3d::Identity();
            ld.B.block(3, 0, 3, 3) = 10.0 * dt * Eigen::Matrix3d::Identity();
            ld.c = Eigen::VectorXd::Zero(6);
            return ld;
        });

    NavState n = identity_nav();
    n.omega_body = Vector3(0.1, 0.0, 0.0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    auto ua = ctl_a.compute(n, c, 0);
    auto ub = ctl_b.compute(n, c, 0);

    // The two linearizers produce different control commands.
    EXPECT_GT((ua.moment_body - ub.moment_body).norm(), 1e-4)
        << "Default u = " << ua.moment_body.transpose()
        << "\n  Custom  u = " << ub.moment_body.transpose();
}

// ---------------------------------------------------------------------------
// 11. Reset clears internal trajectories.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, ResetClearsInternalState) {
    NonlinearMpcController ctl(default_params());
    NavState n = identity_nav();
    n.omega_body = Vector3(0.05, 0.0, 0.0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ctl.compute(n, c, 0);
    EXPECT_GE(ctl.last_scp_iters(), 1);
    EXPECT_GT(ctl.last_cost(), 0.0);

    ctl.reset();
    EXPECT_EQ(ctl.last_scp_iters(), 0);
    EXPECT_DOUBLE_EQ(ctl.last_cost(), 0.0);
    for (const auto& u : ctl.last_u_trajectory()) {
        EXPECT_DOUBLE_EQ(u.norm(), 0.0);
    }
}

// ---------------------------------------------------------------------------
// 12. Name() is "nonlinear-mpc" — required for catalog wiring.
// ---------------------------------------------------------------------------
TEST(NonlinearMpcController, NameMatchesCatalog) {
    NonlinearMpcController ctl(default_params());
    EXPECT_STREQ(ctl.name(), "nonlinear-mpc");
}

// ===========================================================================
// J-R7.6.4 regression group — quat_cmd path is now wired.
//
// Before the fix, `compute()` discarded q_cmd via a `q_err = q_nav` placeholder
// and built the state error from `2.0 * q_nav.tail<3>()`, making NMPC a
// regulator instead of a tracker. These four tests lock the wired path:
//   13. LQR parity proves the sign convention is the shared R3.3 one
//       (small-angle: δθ = quat_error_axis(q_cmd, q_meas), positive when
//       q_meas needs to rotate +y to reach q_cmd).
//   14. q vs -q give identical control — Krantz et al. 2026 §IV-B's
//       well-conditioned-for-large-angles property (shortest-path via
//       sign(qe_w) flip in the helper).
//   15. 175° about x produces a finite, non-zero (saturated) moment —
//       no NaN/Inf at the near-antipode.
//   16. Rule #12 adversarial: q_cmd = (NaN, 0, 0, 0) → moment stays
//       finite (hardened helper rejects non-finite quaternions to Zero
//       instead of propagating NaN through the SCP loop).
// ===========================================================================

// 13. Unconstrained NMPC with quat_cmd ≈ LQR feedback (sign & magnitude).
TEST(NonlinearMpcController, UnconstrainedQuatCommandMatchesLqr) {
    auto plqr = LqrControllerParams::make_default(0.01);
    LqrController lqr(plqr);

    auto pnmpc = default_params(0.01);
    pnmpc.horizon = 30;
    pnmpc.moment_max = Vector3(1e3, 1e3, 1e3);
    pnmpc.trust_region = 1e3;
    pnmpc.scp_tol = 1e-9;
    pnmpc.max_scp_iters = 8;
    pnmpc.Q = plqr.Q;
    pnmpc.R = plqr.R;
    pnmpc.Qf = lqr.cost_to_go();
    NonlinearMpcController ctl(pnmpc);
    ctl.set_dynamics_linearizer(lqr_matched_linearizer(plqr));

    NavState n = identity_nav();
    Vector4 q_pitch;
    q_pitch << std::cos(0.05), 0.0, std::sin(0.05), 0.0;
    GuidanceCmd c = quat_cmd(q_pitch);

    ctl.reset();
    ControlCmd u_nmpc = ctl.compute(n, c, 0);
    ControlCmd u_lqr = lqr.compute(n, c, 0);

    EXPECT_LT((u_nmpc.moment_body - u_lqr.moment_body).norm(), 5e-2)
        << "NMPC u = " << u_nmpc.moment_body.transpose()
        << "\n  LQR u = " << u_lqr.moment_body.transpose();
    EXPECT_GT(u_nmpc.moment_body.norm(), 1e-6)
        << "quat_cmd path must produce a non-zero command";
}

// 14. q vs -q represent the same physical attitude — same control out.
TEST(NonlinearMpcController, QuatSignFlipEquivalence) {
    NonlinearMpcController ctl_a(default_params());
    NonlinearMpcController ctl_b(default_params());

    NavState n = identity_nav();
    Vector4 q;
    q << 0.9396926, 0.0, 0.3420201, 0.0;
    GuidanceCmd c_pos = quat_cmd(q);
    GuidanceCmd c_neg = quat_cmd(Vector4(-q(0), -q(1), -q(2), -q(3)));

    ControlCmd u_pos = ctl_a.compute(n, c_pos, 0);
    ControlCmd u_neg = ctl_b.compute(n, c_neg, 0);

    EXPECT_LT((u_pos.moment_body - u_neg.moment_body).norm(), 1e-9)
        << "u(q) = "  << u_pos.moment_body.transpose()
        << "\n  u(-q) = " << u_neg.moment_body.transpose();
}

// 15. 175° quat_cmd produces a finite (saturated) moment, no NaN.
TEST(NonlinearMpcController, LargeAngleQuatCommandIsFinite) {
    auto p = default_params();
    p.moment_max = Vector3(0.5, 0.5, 0.5);
    NonlinearMpcController ctl(p);

    NavState n = identity_nav();
    const Scalar half = (175.0 * M_PI / 180.0) / 2.0;
    Vector4 q;
    q << std::cos(half), std::sin(half), 0.0, 0.0;
    GuidanceCmd c = quat_cmd(q);

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_TRUE(std::isfinite(u.moment_body.norm()));
    EXPECT_GT(u.moment_body.norm(), 0.0);
    EXPECT_TRUE(u.saturated)
        << "175° error with tight box should drive at least one axis to its limit";
}

// 16. Rule #12 adversarial — NaN quat_cmd must not poison the SCP loop.
TEST(NonlinearMpcController, RejectsNaNQuatCommand) {
    NonlinearMpcController ctl(default_params());
    NavState n = identity_nav();

    Vector4 q_nan;
    q_nan << std::numeric_limits<Scalar>::quiet_NaN(), 0.0, 0.0, 0.0;
    GuidanceCmd c = quat_cmd(q_nan);

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_TRUE(std::isfinite(u.moment_body.norm()))
        << "NaN q_cmd must not propagate; helper returns Zero, "
           "controller drives to zero state.";
    EXPECT_LT(u.moment_body.norm(), 1e-6)
        << "Zero attitude error + zero body rate ⇒ zero moment";
}
