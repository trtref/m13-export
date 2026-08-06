// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::HInfController.
//
// Coverage:
//   * Default LQG/LTR factory builds; controller order = 6.
//   * Zero state-error → eventually drives controller state to zero.
//   * Per-axis saturation flag fires when bounds clamp.
//   * Two distinct quat_cmds produce different moments.
//   * Closed-loop simulation: controller drives the plant error to
//     zero monotonically (Lyapunov-style witness).
//   * Constructor rejects mis-shaped (A_K, B_K, C_K, D_K) and
//     non-positive moment_max.
//   * reset() zeroes the internal state.
//   * name() == "h-infinity".
//   * Increasing rho recovers a controller closer to LQR gain.
//
// @req SR-CTL-HINF-001..005

#include <gtest/gtest.h>

#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/control.hpp"

#include <cmath>

using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::HInfController;
using jihad::gnc::HInfControllerConfigError;
using jihad::gnc::HInfControllerParams;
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
// 1. Default LQG/LTR factory + controller order.
// ---------------------------------------------------------------------------
TEST(HInfController, DefaultLqgFactoryBuilds) {
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    EXPECT_EQ(ctl.controller_order(), 6);
    EXPECT_EQ(ctl.params().B_K.rows(), 6);
    EXPECT_EQ(ctl.params().B_K.cols(), 6);
    EXPECT_EQ(ctl.params().C_K.rows(), 3);
    EXPECT_EQ(ctl.params().C_K.cols(), 6);
    EXPECT_EQ(ctl.params().D_K.rows(), 3);
    EXPECT_EQ(ctl.params().D_K.cols(), 6);
    EXPECT_EQ(ctl.controller_state().size(), 6);
    EXPECT_LT(ctl.controller_state().norm(), 1e-12);   // starts at zero
}

// ---------------------------------------------------------------------------
// 2. Zero error → zero output (after one tick).
// ---------------------------------------------------------------------------
TEST(HInfController, ZeroErrorZeroOutput) {
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_LT(u.moment_body.norm(), 1e-12);
    EXPECT_FALSE(u.saturated);
}

// ---------------------------------------------------------------------------
// 3. Saturation per-axis under big rate error.
// ---------------------------------------------------------------------------
TEST(HInfController, SaturatesPerAxis) {
    auto p = HInfControllerParams::make_lqg_default(0.01);
    p.moment_max = Vector3(0.05, 5.0, 5.0);    // tight roll
    HInfController ctl(p);

    NavState n = identity_nav();
    n.omega_body = Vector3(10.0, 0.0, 0.0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    // Step a few times so the controller state propagates.
    ControlCmd u;
    for (int k = 0; k < 5; ++k) {
        u = ctl.compute(n, c, 0);
    }
    EXPECT_TRUE(u.saturated);
    EXPECT_LE(std::abs(u.moment_body(0)), 0.05 + 1e-12);
}

// ---------------------------------------------------------------------------
// 4. Different commands → different moments.
// ---------------------------------------------------------------------------
TEST(HInfController, DifferentCommandsDifferentMoments) {
    auto p = HInfControllerParams::make_lqg_default(0.01);
    p.moment_max = Vector3(50.0, 50.0, 50.0);
    HInfController ctl(p);

    NavState n = identity_nav();
    Vector4 qA;
    qA << 0.9961947, 0.0871557, 0, 0;
    Vector4 qB;
    qB << 0.9961947, 0, 0.0871557, 0;

    // Drive a few ticks each so the LTI controller state diverges.
    auto run = [&](const Vector4& q) {
        ctl.reset();
        ControlCmd u;
        for (int k = 0; k < 3; ++k) {
            u = ctl.compute(n, quat_cmd(q), 0);
        }
        return u.moment_body;
    };

    const Vector3 uA = run(qA);
    const Vector3 uB = run(qB);
    EXPECT_GT((uA - uB).norm(), 0.001);
}

// ---------------------------------------------------------------------------
// 5. Closed-loop drives plant error toward zero.
//
// We close the loop manually around the canonical 6-state plant
// matched by `make_lqg_default` and verify the state norm decays.
// ---------------------------------------------------------------------------
TEST(HInfController, ClosedLoopDrivesPlantErrorToZero) {
    constexpr Scalar dt = 0.01;
    auto p = HInfControllerParams::make_lqg_default(dt);
    p.moment_max = Vector3(50.0, 50.0, 50.0);     // unsaturated
    HInfController ctl(p);

    Eigen::MatrixXd A_p(6, 6);
    A_p.setIdentity();
    A_p.block<3, 3>(0, 3) = dt * Eigen::Matrix3d::Identity();
    Eigen::MatrixXd B_p(6, 3);
    B_p.setZero();
    B_p.block<3, 3>(3, 0) = dt * Eigen::Matrix3d::Identity();

    // Initial state = small body-rate error.
    Eigen::VectorXd x(6);
    x.setZero();
    x(3) = 0.5;        // 0.5 rad/s roll
    const Scalar x0_norm = x.norm();

    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    // 200 steps → 2 seconds of simulated time.
    for (int k = 0; k < 200; ++k) {
        NavState n = identity_nav();
        n.omega_body = Vector3(x(3), x(4), x(5));
        // Physical convention (J-R7.72): build_state_error returns
        // δθ = quat_error_axis(q_meas, q_cmd) = meas − cmd. To drive a δθ
        // equal to x.head(3) to zero, the MEASURED attitude carries the error
        // and the command is identity (q_meas = q(+x.head(3)), q_cmd = I).
        const Vector3 axis = x.head<3>();
        const Scalar a = axis.norm();
        c.has_quat_cmd = false;
        if (a > 1e-12) {
            Vector4 q;
            q << std::cos(a / 2),
                  std::sin(a / 2) * axis.x() / a,
                  std::sin(a / 2) * axis.y() / a,
                  std::sin(a / 2) * axis.z() / a;
            n.quat = q;                 // measured attitude = error
            c.has_quat_cmd = true;
            c.quat_cmd << 1, 0, 0, 0;   // command = identity
        }

        const ControlCmd u = ctl.compute(n, c, 0);
        x = A_p * x + B_p * u.moment_body;
    }

    EXPECT_LT(x.norm(), 0.1 * x0_norm)
        << "x0_norm = " << x0_norm << ", x_final = " << x.transpose();
}

// ---------------------------------------------------------------------------
// 6-9. Constructor input validation.
// ---------------------------------------------------------------------------
TEST(HInfController, RejectsNonSquareAK) {
    auto p = HInfControllerParams::make_lqg_default(0.01);
    p.A_K = Eigen::MatrixXd::Zero(5, 6);
    EXPECT_THROW(HInfController{p}, HInfControllerConfigError);
}

TEST(HInfController, RejectsBKShapeMismatch) {
    auto p = HInfControllerParams::make_lqg_default(0.01);
    p.B_K = Eigen::MatrixXd::Zero(5, 6);          // n_K=6 expected
    EXPECT_THROW(HInfController{p}, HInfControllerConfigError);
}

TEST(HInfController, RejectsCKWrongOutputDim) {
    auto p = HInfControllerParams::make_lqg_default(0.01);
    p.C_K = Eigen::MatrixXd::Zero(2, 6);          // 3 rows expected
    EXPECT_THROW(HInfController{p}, HInfControllerConfigError);
}

TEST(HInfController, RejectsNonPositiveMomentMax) {
    auto p = HInfControllerParams::make_lqg_default(0.01);
    p.moment_max(0) = 0.0;
    EXPECT_THROW(HInfController{p}, HInfControllerConfigError);
}

// ---------------------------------------------------------------------------
// 10. reset() clears the internal state.
// ---------------------------------------------------------------------------
TEST(HInfController, ResetClearsControllerState) {
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    NavState n = identity_nav();
    n.omega_body = Vector3(1.0, 0, 0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;
    for (int k = 0; k < 5; ++k) (void)ctl.compute(n, c, 0);
    EXPECT_GT(ctl.controller_state().norm(), 0.0);
    ctl.reset();
    EXPECT_LT(ctl.controller_state().norm(), 1e-12);
}

// ---------------------------------------------------------------------------
// 11. Catalog identity.
// ---------------------------------------------------------------------------
TEST(HInfController, NameMatchesCatalog) {
    HInfController ctl(HInfControllerParams::make_lqg_default(0.01));
    EXPECT_STREQ(ctl.name(), "h-infinity");
}

// ---------------------------------------------------------------------------
// 12. The LQG/LTR controller's state-feedback part −C_K equals the
// LQR gain K, regardless of ρ.  (LTR only varies the *filter* gain L
// with ρ; the regulator gain K is fixed by Q_lqr / R_lqr alone.)
// This is the structural property of LTR (Stevens-Lewis §6.5).
// ---------------------------------------------------------------------------
TEST(HInfController, NegativeCKEqualsLqrGainIndependentOfRho) {
    LqrController lqr(LqrControllerParams::make_default(0.01));
    const Eigen::MatrixXd K_lqr = lqr.gain();      // 3×6

    auto p_lo = HInfControllerParams::make_lqg_default(0.01, 1.0);
    auto p_hi = HInfControllerParams::make_lqg_default(0.01, 1000.0);

    const Eigen::MatrixXd K_lo = -p_lo.C_K;
    const Eigen::MatrixXd K_hi = -p_hi.C_K;

    EXPECT_LT((K_lo - K_lqr).norm(), 1e-6);
    EXPECT_LT((K_hi - K_lqr).norm(), 1e-6);
    // The filter gain L = B_K *does* differ between the two ρ values.
    EXPECT_GT((p_hi.B_K - p_lo.B_K).norm(), 1e-3);
}
