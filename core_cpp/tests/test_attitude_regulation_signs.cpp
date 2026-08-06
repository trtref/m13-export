// SPDX-License-Identifier: Apache-2.0
// test_attitude_regulation_signs.cpp — closed-loop attitude-regulation sign
// regression for the inner-loop attitude controllers.
//
// WHY THIS EXISTS
// ---------------
// The attitude controllers (PID-cascade, LQR, sliding-mode, H∞, linear-MPC,
// nonlinear-MPC) were validated only against their INTERNAL state model — e.g.
// LqrController's `ClosedLoopIsSchur` checks (A − B·K) is Schur on the model
// `δθ̇ = +ω`. No test ever ran them against the PHYSICAL attitude kinematics.
//
// The physical small-angle error kinematics (with the canonical
// `δθ = quat_error_axis(q_cmd, q_meas) = cmd − meas` and the standard
// `q̇ = ½·q⊗[0,ω]` the 6-DOF uses, equations_of_motion.cpp:208/240-248) is
//     δθ̇ = −ω        (NOT +ω)
// because δθ = cmd − meas and the measured attitude advances at +ω. Concrete
// pitch check: quat_error_axis(pitch(θc), pitch(θm)).y = θc − θm, so its
// derivative is −θ̇m = −ω.
//
// A controller whose internal model assumes `δθ̇ = +ω` while it is fed
// `δθ = cmd − meas` closes a POSITIVE-feedback loop on the real plant and
// DIVERGES. This test runs each controller in a faithful closed loop
// (quaternion kinematics + rigid body, ω̇ = I⁻¹·M) and asserts the commanded
// pitch attitude is actually reached — the property every attitude controller
// must satisfy and that the sign bug violates.

#include <gtest/gtest.h>

#include <cmath>
#include <memory>

#include "jihad/gnc/control.hpp"  // PIDCascadeAutopilot, quat_error_axis
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"

namespace jg = jihad::gnc;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

// Scalar-first Hamilton product a ⊗ b.
Vector4 quat_mul(const Vector4& a, const Vector4& b) {
    return Vector4(
        a(0) * b(0) - a(1) * b(1) - a(2) * b(2) - a(3) * b(3),
        a(0) * b(1) + a(1) * b(0) + a(2) * b(3) - a(3) * b(2),
        a(0) * b(2) - a(1) * b(3) + a(2) * b(0) + a(3) * b(1),
        a(0) * b(3) + a(1) * b(2) - a(2) * b(1) + a(3) * b(0));
}

// Standard body→NED quaternion kinematics: q̇ = ½·q⊗[0,ω] (matches the 6-DOF).
Vector4 quat_deriv(const Vector4& q, const Vector3& omega) {
    const Vector4 omega_q(0.0, omega(0), omega(1), omega(2));
    return 0.5 * quat_mul(q, omega_q);
}

Vector4 pitch_quat(Scalar theta) {
    return Vector4(std::cos(theta * 0.5), 0.0, std::sin(theta * 0.5), 0.0);
}

// Run a controller in a faithful closed loop regulating a commanded pitch
// attitude step on a unit-inertia rigid body. Returns the final |attitude
// error| (rad). The controllers' default gains assume unit inertia (e.g.
// LqrControllerParams::make_default), so I = 1 is the matched plant.
Scalar final_attitude_error(jg::AutopilotBackend& ctrl, Scalar theta_cmd) {
    constexpr Scalar dt = 5e-4;
    constexpr Scalar duration = 12.0;
    constexpr Scalar inertia = 1.0;

    ctrl.reset();
    Vector4 q(1.0, 0.0, 0.0, 0.0);  // start at identity
    Vector3 omega = Vector3::Zero();
    Scalar t = 0.0;

    jg::GuidanceCmd cmd;
    cmd.mode = jg::MissionMode::Intercept;
    cmd.has_quat_cmd = true;
    cmd.quat_cmd = pitch_quat(theta_cmd);

    const int n = static_cast<int>(duration / dt);
    for (int i = 0; i < n; ++i) {
        jg::NavState nav;
        nav.t = t;
        nav.quat = q;
        nav.omega_body = omega;
        nav.flight_phase = 5;
        const jg::ControlCmd c = ctrl.compute(nav, cmd, 5);
        const Vector3 moment = c.moment_body;

        // ZOH the moment; integrate rigid body (ω̇ = M/I) + quaternion (RK4).
        auto deriv = [&](const Vector4& qq, const Vector3& ww) {
            return std::pair<Vector4, Vector3>(quat_deriv(qq, ww),
                                               moment / inertia);
        };
        const auto [kq1, kw1] = deriv(q, omega);
        const auto [kq2, kw2] = deriv(q + 0.5 * dt * kq1, omega + 0.5 * dt * kw1);
        const auto [kq3, kw3] = deriv(q + 0.5 * dt * kq2, omega + 0.5 * dt * kw2);
        const auto [kq4, kw4] = deriv(q + dt * kq3, omega + dt * kw3);
        q += (dt / 6.0) * (kq1 + 2.0 * kq2 + 2.0 * kq3 + kq4);
        omega += (dt / 6.0) * (kw1 + 2.0 * kw2 + 2.0 * kw3 + kw4);
        q.normalize();
        t += dt;
    }

    return jg::quat_error_axis(pitch_quat(theta_cmd), q).norm();
}

constexpr Scalar kCmd = 0.1;  // ~5.7° pitch step
// Convergence threshold: clearly below the command (stable negative feedback),
// distinguishing a converging loop from the pre-fix POSITIVE-feedback
// divergence (which reached 1–2 rad, 10–20× the command). The well-tuned
// controllers (LQR/SMC/H∞) settle < 0.02; the default-tuned PID / linear-MPC
// are stable but slow (≈ 0.03 at 12 s, still decaying — a tuning trait, not a
// sign bug). 0.05 captures "the sign is correct" robustly for all five.
constexpr Scalar kConvergedTol = 0.05;

}  // namespace

// PID-cascade is the reference: it forms negative feedback on the real plant.
TEST(AttitudeRegulationSigns, PidCascadeConverges) {
    jg::PIDCascadeAutopilot ctrl{jg::PIDCascadeParams{}};
    EXPECT_LT(final_attitude_error(ctrl, kCmd), kConvergedTol);
}

// These four MUST also drive the commanded attitude to (near) zero error.
// Before the sign fix they DIVERGE (positive feedback) — this test is the
// proof of the bug and the regression guard for the fix.
TEST(AttitudeRegulationSigns, LqrConverges) {
    jg::LqrController ctrl{jg::LqrControllerParams::make_default(0.01)};
    EXPECT_LT(final_attitude_error(ctrl, kCmd), kConvergedTol);
}

TEST(AttitudeRegulationSigns, SlidingModeConverges) {
    jg::SlidingModeController ctrl{jg::SlidingModeControllerParams::make_default()};
    EXPECT_LT(final_attitude_error(ctrl, kCmd), kConvergedTol);
}

TEST(AttitudeRegulationSigns, HInfinityConverges) {
    jg::HInfController ctrl{jg::HInfControllerParams::make_lqg_default(0.01, 100.0)};
    EXPECT_LT(final_attitude_error(ctrl, kCmd), kConvergedTol);
}

TEST(AttitudeRegulationSigns, LinearMpcConverges) {
    jg::LinearMpcController ctrl{jg::LinearMpcParams::make_default(0.01)};
    EXPECT_LT(final_attitude_error(ctrl, kCmd), kConvergedTol);
}
