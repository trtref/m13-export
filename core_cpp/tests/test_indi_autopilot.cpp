// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for IndiAutopilot (Sieberling 2010 / R3.3.7).
//
// @req SR-CTL-INDI-001, SR-CTL-INDI-002, SR-CTL-INDI-003

#include <gtest/gtest.h>

#include "jihad/gnc/indi_autopilot.hpp"

#include <cmath>

using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::IndiAutopilot;
using jihad::gnc::IndiAutopilotParams;
using jihad::gnc::NavState;
using jihad::Matrix3;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

NavState identity_nav(Scalar t = 0) {
    NavState n;
    n.t = t;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = Vector3::Zero();
    return n;
}

}  // namespace

// ---------------------------------------------------------------------------
// Construction + naming.
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, NameAndDefaults) {
    IndiAutopilot ap;
    EXPECT_STREQ(ap.name(), "dynamic-inversion");
    EXPECT_EQ(ap.last_moment().norm(), 0.0);
}

// ---------------------------------------------------------------------------
// Reset clears state.
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, ResetClearsLastMoment) {
    IndiAutopilot ap;
    NavState n = identity_nav(0.01);
    GuidanceCmd c;
    c.has_angular_accel_cmd = true;
    c.angular_accel_cmd_body = Vector3(0.5, 0.5, 0.5);
    ap.compute(n, c, 0);
    ap.compute(identity_nav(0.02), c, 0);
    EXPECT_GT(ap.last_moment().norm(), 0.0);
    ap.reset();
    EXPECT_EQ(ap.last_moment().norm(), 0.0);
}

// ---------------------------------------------------------------------------
// Zero ν, zero ω, identity G — moment is zero.
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, ZeroCommandZeroOmegaZeroMoment) {
    IndiAutopilot ap;
    auto out = ap.compute(identity_nav(), GuidanceCmd{}, 0);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
    EXPECT_FALSE(out.saturated);
}

// ---------------------------------------------------------------------------
// Increment formula: with G = I and constant ν_cmd over multiple
// steps, the moment converges toward ν_cmd (since ω̇_meas → ν_cmd in
// steady-state under perfect tracking, the increment shrinks to 0).
//
// We verify that *one* step at zero ω, zero history yields exactly
//     u_cmd = u_prev + I⁻¹·(ν_cmd − ω̇_meas) = 0 + ν_cmd
// because both `u_prev` and `ω̇_meas` are zero on the first call after
// reset (filter has not seen any prior ω yet).
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, FirstTickIncrementEqualsNuCmd) {
    IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Identity();
    p.moment_max = Vector3(100, 100, 100);
    IndiAutopilot ap(p);

    NavState n = identity_nav(0.01);
    GuidanceCmd c;
    c.has_angular_accel_cmd = true;
    c.angular_accel_cmd_body = Vector3(0.7, -0.3, 0.2);

    auto out = ap.compute(n, c, 0);
    EXPECT_NEAR(out.moment_body(0),  0.7, 1e-9);
    EXPECT_NEAR(out.moment_body(1), -0.3, 1e-9);
    EXPECT_NEAR(out.moment_body(2),  0.2, 1e-9);
}

// ---------------------------------------------------------------------------
// G = 2·I should halve the moment (G⁺ scales the increment).
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, ControlEffectivenessScalesInverse) {
    IndiAutopilotParams p;
    p.control_effectiveness = 2.0 * Matrix3::Identity();
    p.moment_max = Vector3(100, 100, 100);
    IndiAutopilot ap(p);

    GuidanceCmd c;
    c.has_angular_accel_cmd = true;
    c.angular_accel_cmd_body = Vector3(1.0, 0.0, 0.0);

    auto out = ap.compute(identity_nav(0.01), c, 0);
    EXPECT_NEAR(out.moment_body(0), 0.5, 1e-9);
}

// ---------------------------------------------------------------------------
// Saturation per axis triggers `saturated=true`.
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, SaturationFires) {
    IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Identity();
    p.moment_max = Vector3(0.5, 1.0, 1.0);
    IndiAutopilot ap(p);

    GuidanceCmd c;
    c.has_angular_accel_cmd = true;
    c.angular_accel_cmd_body = Vector3(10.0, 0.0, 0.0);

    auto out = ap.compute(identity_nav(0.01), c, 0);
    EXPECT_TRUE(out.saturated);
    EXPECT_NEAR(out.moment_body(0), 0.5, 1e-12);
}

// ---------------------------------------------------------------------------
// Singular G with `throw_on_singular_g=true` raises.
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, SingularGThrowsWhenRequested) {
    IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Zero();
    p.throw_on_singular_g = true;
    IndiAutopilot ap(p);

    GuidanceCmd c;
    c.has_angular_accel_cmd = true;
    c.angular_accel_cmd_body = Vector3(0.1, 0.0, 0.0);

    EXPECT_THROW(ap.compute(identity_nav(0.01), c, 0), std::runtime_error);
}

// ---------------------------------------------------------------------------
// Singular G with damped pinv falls back gracefully (no throw).
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, SingularGFallsBackToDampedPinv) {
    IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Zero();
    p.throw_on_singular_g = false;
    p.g_pinv_damping = 1.0;
    IndiAutopilot ap(p);

    GuidanceCmd c;
    c.has_angular_accel_cmd = true;
    c.angular_accel_cmd_body = Vector3(0.1, 0.0, 0.0);

    EXPECT_NO_THROW(ap.compute(identity_nav(0.01), c, 0));
}

// ---------------------------------------------------------------------------
// Override `set_control_effectiveness()` is reflected in the next call.
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, SetControlEffectivenessOverride) {
    IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Identity();
    p.moment_max = Vector3(100, 100, 100);
    IndiAutopilot ap(p);

    Matrix3 G_new = 4.0 * Matrix3::Identity();
    ap.set_control_effectiveness(G_new);

    GuidanceCmd c;
    c.has_angular_accel_cmd = true;
    c.angular_accel_cmd_body = Vector3(1.0, 0.0, 0.0);

    auto out = ap.compute(identity_nav(0.01), c, 0);
    EXPECT_NEAR(out.moment_body(0), 0.25, 1e-9);
}

// ---------------------------------------------------------------------------
// Filtered ω: with constant ω, ω̇_meas should converge to zero
// (steady-state derivative of a constant signal).
// ---------------------------------------------------------------------------
TEST(IndiAutopilot, OmegaDotConvergesToZeroForConstantOmega) {
    IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Identity();
    p.omega_dot_cutoff_hz = 100.0;
    p.moment_max = Vector3(100, 100, 100);
    IndiAutopilot ap(p);

    GuidanceCmd c;  // no command — observer-only test
    NavState n;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = Vector3(1.0, 0.0, 0.0);   // constant 1 rad/s on roll

    for (int k = 0; k < 200; ++k) {
        n.t = 0.001 * k;
        ap.compute(n, c, 0);
    }
    EXPECT_LT(std::abs(ap.last_omega_dot_meas()(0)), 1e-3);
}
