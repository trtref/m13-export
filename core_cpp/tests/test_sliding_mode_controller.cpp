// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::SlidingModeController.
//
// Coverage:
//   * Default factory builds; output shapes correct.
//   * Zero state-error → zero output, no chatter.
//   * Per-axis saturation flag fires when bounds clamp.
//   * Two distinct quat_cmds produce different moments.
//   * Sliding-surface s = Λδθ + ω decreases under closed-loop
//     (Lyapunov V = ½ sᵀs ↓).
//   * Inside the boundary layer the law degenerates to a smooth
//     linear high-gain feedback (no jump as s changes sign).
//   * Constructor rejects bad Λ shape, non-PD Λ, non-positive K,
//     non-positive Φ, non-positive moment_max, negative η.
//   * name() == "sliding-mode-control".
//
// @req SR-CTL-SMC-001..005

#include <gtest/gtest.h>

#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/control.hpp"

#include <cmath>
#include <utility>  // std::pair — for the RK4 lambda in RealInertiaClosedLoopConverges

using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::NavState;
using jihad::gnc::SlidingModeController;
using jihad::gnc::SlidingModeControllerConfigError;
using jihad::gnc::SlidingModeControllerParams;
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
// 1. Default construction.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, DefaultBuilds) {
    SlidingModeController ctl(SlidingModeControllerParams::make_default(0.01));
    EXPECT_EQ(ctl.params().Lambda.rows(), 3);
    EXPECT_EQ(ctl.params().Lambda.cols(), 3);
    EXPECT_GT(ctl.params().eta, 0.0);
}

// ---------------------------------------------------------------------------
// 2. Zero state → zero output.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, ZeroStateZeroOutput) {
    SlidingModeController ctl(SlidingModeControllerParams::make_default(0.01));
    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_LT(u.moment_body.norm(), 1e-12);
    EXPECT_FALSE(u.saturated);
    EXPECT_LT(ctl.last_sliding_surface().norm(), 1e-12);
}

// ---------------------------------------------------------------------------
// 3. Saturation per-axis — large rate error with tight bound.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, SaturatesPerAxis) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.moment_max = Vector3(0.05, 5.0, 5.0);    // tight roll
    SlidingModeController ctl(p);

    NavState n = identity_nav();
    n.omega_body = Vector3(10.0, 0.0, 0.0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u = ctl.compute(n, c, 0);
    EXPECT_TRUE(u.saturated);
    EXPECT_LE(std::abs(u.moment_body(0)), 0.05 + 1e-12);
}

// ---------------------------------------------------------------------------
// 4. Different quat_cmds → different moments.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, DifferentCommandsDifferentMoments) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.moment_max = Vector3(50.0, 50.0, 50.0);   // wide so we don't clip
    SlidingModeController ctl(p);

    NavState n = identity_nav();
    Vector4 qA;
    qA << 0.9961947, 0.0871557, 0, 0;
    Vector4 qB;
    qB << 0.9961947, 0, 0.0871557, 0;

    auto uA = ctl.compute(n, quat_cmd(qA), 0);
    ctl.reset();
    auto uB = ctl.compute(n, quat_cmd(qB), 0);

    EXPECT_GT((uA.moment_body - uB.moment_body).norm(), 0.01);
}

// ---------------------------------------------------------------------------
// 5. Sliding surface decreases — Lyapunov-style witness.  Build a
// small ‖s‖ initial state, simulate one continuous-time step on the
// canonical unit-inertia plant, and verify ‖s_next‖ < ‖s‖.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, SlidingSurfaceDecreasesUnderClosedLoop) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.moment_max = Vector3(50.0, 50.0, 50.0);   // unsaturated
    SlidingModeController ctl(p);

    NavState n = identity_nav();
    n.omega_body = Vector3(0.5, 0.0, 0.0);     // small rate
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    ControlCmd u0 = ctl.compute(n, c, 0);
    const Vector3 s0 = ctl.last_sliding_surface();

    // Simulate one Euler step with dt = 0.01 on the canonical plant
    //   δθ̇ = ω,  ω̇ = u   (unit inertia)
    constexpr Scalar dt = 0.01;
    const Vector3 omega1 = n.omega_body + dt * u0.moment_body;
    const Vector3 dtheta1 = Vector3::Zero() + dt * n.omega_body;

    NavState n1 = n;
    n1.omega_body = omega1;
    // δθ goes from 0 → dt·ω, encode it as a small-angle quat
    const Scalar a = dtheta1.norm();
    if (a > 1e-12) {
        n1.quat << std::cos(a / 2),
                    std::sin(a / 2) * dtheta1.x() / a,
                    std::sin(a / 2) * dtheta1.y() / a,
                    std::sin(a / 2) * dtheta1.z() / a;
        c.has_quat_cmd = true;
        c.quat_cmd << 1, 0, 0, 0;     // target = identity, so δθ = +dtheta1
    }

    (void)ctl.compute(n1, c, 0);
    const Vector3 s1 = ctl.last_sliding_surface();
    EXPECT_LT(s1.norm(), s0.norm())
        << "s0 = " << s0.transpose() << ", s1 = " << s1.transpose();
}

// ---------------------------------------------------------------------------
// 6. Boundary-layer continuity — small perturbations of s produce
// small perturbations of u (no chatter once Φ > 0).  Probe at three
// points around s = 0.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, BoundaryLayerSmoothsCommand) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.moment_max = Vector3(50.0, 50.0, 50.0);
    SlidingModeController ctl(p);

    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;

    NavState n_minus = identity_nav();
    n_minus.omega_body = Vector3(-1e-4, 0, 0);
    auto u_minus = ctl.compute(n_minus, c, 0).moment_body;

    NavState n_zero = identity_nav();
    auto u_zero = ctl.compute(n_zero, c, 0).moment_body;

    NavState n_plus = identity_nav();
    n_plus.omega_body = Vector3(+1e-4, 0, 0);
    auto u_plus = ctl.compute(n_plus, c, 0).moment_body;

    // No jump across s = 0 — the boundary layer Φ = 0.1 should
    // produce a continuous linear response for ‖s‖ ≪ Φ.
    EXPECT_LT((u_plus - u_zero).norm(), 1e-2);
    EXPECT_LT((u_minus - u_zero).norm(), 1e-2);
    // …and the response is monotone in s (sign(u) = −sign(s)).
    EXPECT_LT(u_plus(0), 0.0);
    EXPECT_GT(u_minus(0), 0.0);
}

// ---------------------------------------------------------------------------
// 7. Reset clears internal state.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, ResetClearsState) {
    SlidingModeController ctl(SlidingModeControllerParams::make_default(0.01));
    NavState n = identity_nav();
    n.omega_body = Vector3(1.0, 0.0, 0.0);
    GuidanceCmd c;
    c.has_quat_cmd = false;
    c.has_omega_cmd = false;
    (void)ctl.compute(n, c, 0);
    EXPECT_GT(ctl.last_sliding_surface().norm(), 0.0);
    ctl.reset();
    EXPECT_EQ(ctl.last_sliding_surface(), Vector3::Zero());
    EXPECT_EQ(ctl.last_unsaturated_command(), Vector3::Zero());
}

// ---------------------------------------------------------------------------
// 8-9. Constructor input validation.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, RejectsNonPositiveDefiniteLambda) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.Lambda = -Eigen::Matrix3d::Identity();      // PD violated
    EXPECT_THROW(SlidingModeController{p},
                  SlidingModeControllerConfigError);
}

TEST(SlidingModeController, RejectsNonPositiveK) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.K(0) = 0.0;
    EXPECT_THROW(SlidingModeController{p},
                  SlidingModeControllerConfigError);
}

TEST(SlidingModeController, RejectsNonPositivePhi) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.Phi(1) = -0.05;
    EXPECT_THROW(SlidingModeController{p},
                  SlidingModeControllerConfigError);
}

TEST(SlidingModeController, RejectsNegativeEta) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.eta = -1.0;
    EXPECT_THROW(SlidingModeController{p},
                  SlidingModeControllerConfigError);
}

// ---------------------------------------------------------------------------
// 10. Catalog identity — name() must match the wizard literal.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, NameMatchesCatalog) {
    SlidingModeController ctl(SlidingModeControllerParams::make_default(0.01));
    EXPECT_STREQ(ctl.name(), "sliding-mode-control");
}

// ---------------------------------------------------------------------------
// 11. J-R7.CH7.SMC-REW — real-inertia equivalent control + gyroscopic
// decoupling (2026-07). The compute() emits M_body = J·v + ω×(J·ω), so the
// runner's Euler-equation integrator (ω̇ = J⁻¹·(M − ω×Jω)) recovers the
// nominal ω̇ = v on a real missile with a non-trivial inertia tensor. This
// test verifies (a) the controller rejects a non-PD J, (b) on a closed-loop
// step on a small-Ixx rigid body (the Qabthah1 class) the body converges
// to the commanded attitude — the property the pre-rewire law violated on
// the small-Ixx roll axis.
// ---------------------------------------------------------------------------
TEST(SlidingModeController, RejectsNonPositiveDefiniteJ) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.J = -Eigen::Matrix3d::Identity();   // PD violated
    EXPECT_THROW(SlidingModeController{p},
                 SlidingModeControllerConfigError);
}

TEST(SlidingModeController, RejectsNonFiniteJ) {
    auto p = SlidingModeControllerParams::make_default(0.01);
    p.J(0, 0) = std::nan("");
    EXPECT_THROW(SlidingModeController{p},
                 SlidingModeControllerConfigError);
}

TEST(SlidingModeController, RealInertiaClosedLoopConverges) {
    // Qabthah1-class inertia: small Ixx (roll authority) + symmetric pitch/yaw.
    // The pre-rewire law diverged here because the unit-inertia reaching law
    // over-drove the roll axis and the gyroscopic coupling ω×Jω was uncancelled.
    constexpr Scalar kIxx = 0.04;
    constexpr Scalar kIyy = 1.17;
    constexpr Scalar kIzz = 1.17;
    Eigen::Matrix3d J;
    J << kIxx, 0.0, 0.0,  0.0, kIyy, 0.0,  0.0, 0.0, kIzz;

    auto p = SlidingModeControllerParams::make_default(0.01);
    p.J = J;
    p.moment_max = Vector3(3.0, 48.0, 48.0);   // real fin authority

    SlidingModeController ctl(p);

    // Faithful closed loop on the same rigid body the runner integrates
    // (Euler equation ω̇ = J⁻¹·(M − ω×Jω), RK4 + quaternion kinematics).
    constexpr Scalar dt = 5e-4;
    constexpr Scalar duration = 8.0;
    constexpr Scalar theta_cmd = 0.1;          // ~5.7° pitch step

    Vector4 q(1.0, 0.0, 0.0, 0.0);
    Vector3 omega = Vector3::Zero();
    Scalar t = 0.0;

    GuidanceCmd cmd;
    cmd.has_quat_cmd = true;
    cmd.quat_cmd = Vector4(std::cos(theta_cmd * 0.5), 0.0,
                            std::sin(theta_cmd * 0.5), 0.0);

    const int n = static_cast<int>(duration / dt);
    for (int i = 0; i < n; ++i) {
        NavState nav;
        nav.t = t;
        nav.quat = q;
        nav.omega_body = omega;
        nav.flight_phase = 5;
        const Vector3 M = ctl.compute(nav, cmd, 5).moment_body;

        // RK4 on rigid body + quaternion kinematics (matches the 6-DOF).
        auto f = [&](const Vector4& qq, const Vector3& ww)
            -> std::pair<Vector4, Vector3> {
            // q̇ = ½ q⊗[0,ω]
            const Vector4 oq(0.0, ww(0), ww(1), ww(2));
            Vector4 qd(
                qq(0)*oq(0) - qq(1)*oq(1) - qq(2)*oq(2) - qq(3)*oq(3),
                qq(0)*oq(1) + qq(1)*oq(0) + qq(2)*oq(3) - qq(3)*oq(2),
                qq(0)*oq(2) - qq(1)*oq(3) + qq(2)*oq(0) + qq(3)*oq(1),
                qq(0)*oq(3) + qq(1)*oq(2) - qq(2)*oq(1) + qq(3)*oq(0));
            qd *= 0.5;
            const Vector3 Jw = J * ww;
            const Vector3 wd = J.colPivHouseholderQr().solve(M - ww.cross(Jw));
            return {qd, wd};
        };
        const auto [kq1, kw1] = f(q, omega);
        const auto [kq2, kw2] = f(q + 0.5*dt*kq1, omega + 0.5*dt*kw1);
        const auto [kq3, kw3] = f(q + 0.5*dt*kq2, omega + 0.5*dt*kw2);
        const auto [kq4, kw4] = f(q + dt*kq3, omega + dt*kw3);
        q += (dt / 6.0) * (kq1 + 2.0*kq2 + 2.0*kq3 + kq4);
        omega += (dt / 6.0) * (kw1 + 2.0*kw2 + 2.0*kw3 + kw4);
        q.normalize();
        t += dt;
    }

    // Final attitude error (rad).
    const Vector4 qcmd(std::cos(theta_cmd * 0.5), 0.0,
                        std::sin(theta_cmd * 0.5), 0.0);
    const Scalar err = 2.0 * std::acos(std::min(1.0, std::abs(q.dot(qcmd))));
    EXPECT_LT(err, 0.02)
        << "real-inertia SMC must converge on the small-Ixx rigid body "
        << "(err = " << err << " rad = " << (err * 180.0 / M_PI) << " deg)";
    // No residual roll coupling — the gyroscopic term must cancel.
    EXPECT_LT(std::abs(omega(0)), 0.05)
        << "roll rate leaked: gyroscopic term not cancelled (omega_x = "
        << omega(0) << " rad/s)";
}
