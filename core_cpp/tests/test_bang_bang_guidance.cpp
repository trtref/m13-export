// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for BangBangGuidance (J-R3.4.5).
//
// @req SR-GUI-BB-001, SR-GUI-BB-002, SR-GUI-BB-003

#include <gtest/gtest.h>

#include "jihad/gnc/bang_bang_guidance.hpp"

using jihad::gnc::BangBangAxisState;
using jihad::gnc::BangBangConfig;
using jihad::gnc::BangBangGuidance;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::TargetState;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

NavState make_nav(const Vector3& pos, const Vector3& vel) {
    NavState n;
    n.t = 0;
    n.pos_ned = pos;
    n.vel_ned = vel;
    n.quat = Vector4(1, 0, 0, 0);
    return n;
}

TargetState make_target(const Vector3& pos, const Vector3& vel) {
    TargetState t;
    t.has_pos_ned_launch = true;
    t.pos_ned_launch = pos;
    t.vel_ned = vel;
    return t;
}

}  // namespace

// ---------------------------------------------------------------------------
// Validation.
// ---------------------------------------------------------------------------
TEST(BangBang, RejectsBadLambda) {
    BangBangConfig c; c.lambda = 0;
    EXPECT_THROW(BangBangGuidance{c}, std::invalid_argument);
}

TEST(BangBang, RejectsBadUMax) {
    BangBangConfig c; c.U_max = -1;
    EXPECT_THROW(BangBangGuidance{c}, std::invalid_argument);
}

TEST(BangBang, RejectsNegativeEpsilon) {
    BangBangConfig c; c.epsilon = -0.1;
    EXPECT_THROW(BangBangGuidance{c}, std::invalid_argument);
}

TEST(BangBang, NameIsBangBang) {
    BangBangGuidance g;
    EXPECT_STREQ(g.name(), "bang-bang");
}

// ---------------------------------------------------------------------------
// Pre-flight: Boost mode.
// ---------------------------------------------------------------------------
TEST(BangBang, PreLaunchReturnsBoost) {
    BangBangGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(100, 0, 0), Vector3::Zero()),
                          /*phase=*/3);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
}

// ---------------------------------------------------------------------------
// No target → Standby.
// ---------------------------------------------------------------------------
TEST(BangBang, NoTargetReturnsStandby) {
    BangBangGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(10, 0, 0)),
                          std::nullopt, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

// ---------------------------------------------------------------------------
// Inside accept radius → Terminal + zero accel + all axes off.
// ---------------------------------------------------------------------------
TEST(BangBang, InsideAcceptRadiusOff) {
    BangBangConfig c; c.accept_radius_m = 5;
    BangBangGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3(98, 0, 0), Vector3(10, 0, 0)),
                          make_target(Vector3(100, 0, 0), Vector3::Zero()),
                          11);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
    for (auto s : g.last_axis_state()) EXPECT_EQ(s, BangBangAxisState::Off);
}

// ---------------------------------------------------------------------------
// Crossrange offset → fires +y axis.
// ---------------------------------------------------------------------------
TEST(BangBang, OffsetTriggersFire) {
    BangBangConfig c; c.U_max = 25; c.epsilon = 0.1; c.lambda = 0.5;
    BangBangGuidance g(c);
    // Missile at origin (stationary), target offset +y → s_y > epsilon
    // → +y firing.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(100, 50, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_NEAR(cmd.accel_cmd_ned(0), 25.0, 1e-9);
    EXPECT_NEAR(cmd.accel_cmd_ned(1), 25.0, 1e-9);
    EXPECT_EQ(g.last_axis_state()[0], BangBangAxisState::PlusFire);
    EXPECT_EQ(g.last_axis_state()[1], BangBangAxisState::PlusFire);
}

// ---------------------------------------------------------------------------
// Dead-zone: when |s| < ε on every axis → no firing.
// ---------------------------------------------------------------------------
TEST(BangBang, DeadZoneSuppressesFire) {
    BangBangConfig c; c.lambda = 0.5; c.epsilon = 100.0;
    BangBangGuidance g(c);
    // Small offset: s = (0.5)·y_axis_offset, ε=100 → no fire.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(50, 1, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(std::abs(cmd.accel_cmd_ned(1)), 1e-9);
    EXPECT_EQ(g.last_axis_state()[1], BangBangAxisState::Off);
}

// ---------------------------------------------------------------------------
// Discrete output magnitude is always U_max or 0.
// ---------------------------------------------------------------------------
TEST(BangBang, DiscreteOutputMagnitudeOnly) {
    BangBangConfig c; c.U_max = 30; c.epsilon = 0.05;
    BangBangGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(500, 200, -100), Vector3::Zero()),
                          10);
    for (int i = 0; i < 3; ++i) {
        const Scalar a = cmd.accel_cmd_ned(i);
        const bool valid = (std::abs(a) < 1e-9) ||
                           (std::abs(std::abs(a) - 30.0) < 1e-9);
        EXPECT_TRUE(valid) << "axis " << i << " = " << a;
    }
}

// ---------------------------------------------------------------------------
// Lambda moves the actual switching boundary, not merely stored config.
// ---------------------------------------------------------------------------
TEST(BangBang, LambdaFlipsDecisionAndPublishesRuntimeDiagnostics) {
    const auto nav = make_nav(Vector3::Zero(), Vector3::Zero());
    const auto target = make_target(Vector3(100, 100, 0),
                                    Vector3(0, -10, 0));

    BangBangConfig low_cfg;
    low_cfg.lambda = 0.05;
    low_cfg.epsilon = 0.01;
    BangBangGuidance low(low_cfg);
    const auto low_cmd = low.compute(nav, target, 10);
    const auto low_diag = low.diagnostics_snapshot();

    BangBangConfig high_cfg = low_cfg;
    high_cfg.lambda = 0.2;
    BangBangGuidance high(high_cfg);
    const auto high_cmd = high.compute(nav, target, 10);
    const auto high_diag = high.diagnostics_snapshot();

    EXPECT_NEAR(low_diag.bang_bang_switching_surface(1), -5.0, 1e-12);
    EXPECT_NEAR(high_diag.bang_bang_switching_surface(1), 10.0, 1e-12);
    EXPECT_EQ(low_diag.bang_bang_axis_state[1], -1);
    EXPECT_EQ(high_diag.bang_bang_axis_state[1], 1);
    EXPECT_LT(low_cmd.accel_cmd_ned(1), 0.0);
    EXPECT_GT(high_cmd.accel_cmd_ned(1), 0.0);
}

// ---------------------------------------------------------------------------
// U_max changes the commanded magnitude while preserving the decision sign.
// ---------------------------------------------------------------------------
TEST(BangBang, UMaxScalesCommandWithoutChangingSwitchingDecision) {
    const auto nav = make_nav(Vector3::Zero(), Vector3::Zero());
    const auto target = make_target(Vector3(100, 100, 0), Vector3::Zero());

    BangBangConfig low_cfg;
    low_cfg.U_max = 0.1;
    BangBangGuidance low(low_cfg);
    const auto low_cmd = low.compute(nav, target, 10);

    BangBangConfig high_cfg = low_cfg;
    high_cfg.U_max = 2.0;
    BangBangGuidance high(high_cfg);
    const auto high_cmd = high.compute(nav, target, 10);

    EXPECT_EQ(low.last_axis_state()[1], BangBangAxisState::PlusFire);
    EXPECT_EQ(high.last_axis_state()[1], BangBangAxisState::PlusFire);
    EXPECT_NEAR(low.last_switching_surface()(1),
                high.last_switching_surface()(1), 1e-12);
    EXPECT_NEAR(low_cmd.accel_cmd_ned(1), 0.1, 1e-12);
    EXPECT_NEAR(high_cmd.accel_cmd_ned(1), 2.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Negative offset → minus-fire state.
// ---------------------------------------------------------------------------
TEST(BangBang, NegativeOffsetMinusFire) {
    BangBangConfig c; c.epsilon = 0.1;
    BangBangGuidance g(c);
    // Target behind missile: y(0) < 0 → s(0) < 0 → minus fire on x.
    auto cmd = g.compute(make_nav(Vector3(100, 0, 0), Vector3::Zero()),
                          make_target(Vector3(0, 0, 0), Vector3::Zero()),
                          10);
    EXPECT_LT(cmd.accel_cmd_ned(0), 0);
    EXPECT_EQ(g.last_axis_state()[0], BangBangAxisState::MinusFire);
}

// ---------------------------------------------------------------------------
// Reset clears state.
// ---------------------------------------------------------------------------
TEST(BangBang, ResetClearsState) {
    BangBangGuidance g;
    g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
              make_target(Vector3(100, 50, 0), Vector3::Zero()), 10);
    EXPECT_NE(g.last_axis_state()[1], BangBangAxisState::Off);
    g.reset();
    for (auto s : g.last_axis_state()) EXPECT_EQ(s, BangBangAxisState::Off);
    EXPECT_LT(g.last_switching_surface().norm(), 1e-12);
}
