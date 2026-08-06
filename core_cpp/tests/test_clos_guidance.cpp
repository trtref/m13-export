// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for ClosGuidance (J-R3.4.3).
//
// @req SR-GUI-CLOS-001, SR-GUI-CLOS-002, SR-GUI-CLOS-003

#include <gtest/gtest.h>

#include "jihad/gnc/clos_guidance.hpp"

using jihad::gnc::ClosConfig;
using jihad::gnc::ClosGuidance;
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

TargetState make_target(const Vector3& pos) {
    TargetState t;
    t.has_pos_ned_launch = true;
    t.pos_ned_launch = pos;
    t.vel_ned = Vector3::Zero();
    return t;
}

}  // namespace

TEST(Clos, RejectsBadKp) {
    ClosConfig c; c.Kp = 0;
    EXPECT_THROW(ClosGuidance{c}, std::invalid_argument);
}

TEST(Clos, RejectsNegativeKd) {
    ClosConfig c; c.Kd = -1;
    EXPECT_THROW(ClosGuidance{c}, std::invalid_argument);
}

TEST(Clos, NameIsClos) {
    ClosGuidance g;
    EXPECT_STREQ(g.name(), "clos");
}

TEST(Clos, BoostPhaseReturnsBoost) {
    ClosGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(1000, 0, 0)), /*phase=*/3);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
}

TEST(Clos, NoTargetReturnsStandby) {
    ClosGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          std::nullopt, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

TEST(Clos, TerminalAtCloseRange) {
    ClosConfig c; c.accept_radius_m = 5;
    ClosGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3(998, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0)), 11);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
}

// ---------------------------------------------------------------------------
// On-LOS missile → zero command (perfect tracking).
// ---------------------------------------------------------------------------
TEST(Clos, OnLineOfSightZeroCommand) {
    ClosGuidance g;
    // Launcher at origin (default), target at (1000, 0, 0).
    // Missile at (500, 0, 0) on the LOS → d_perp = 0.
    // Velocity (100, 0, 0) along LOS → v_perp = 0.
    auto cmd = g.compute(make_nav(Vector3(500, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0)), 10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
    EXPECT_LT(g.last_d_perp().norm(), 1e-9);
    EXPECT_LT(g.last_v_perp().norm(), 1e-9);
}

// ---------------------------------------------------------------------------
// Off-LOS missile → command back toward LOS.
// ---------------------------------------------------------------------------
TEST(Clos, OffLineCommandsBackToLos) {
    ClosConfig c; c.Kp = 5; c.Kd = 0;
    ClosGuidance g(c);
    // Missile at (500, +10, 0) — 10 m above LOS in +y.
    // d_perp = (0, +10, 0).  Command = -Kp·(0, +10, 0) = (0, -50, 0).
    auto cmd = g.compute(make_nav(Vector3(500, 10, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0)), 10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned(1), -10.0);  // pulling back to LOS
    EXPECT_NEAR(g.last_d_perp()(1), 10.0, 1e-9);
}

// ---------------------------------------------------------------------------
// Damping: missile moving perpendicular to LOS gets damping correction.
// ---------------------------------------------------------------------------
TEST(Clos, PerpendicularVelocityDamped) {
    ClosConfig c; c.Kp = 0.001; c.Kd = 5;  // Kd dominates
    ClosGuidance g(c);
    // Missile on LOS but moving +y → v_perp = (0, +50, 0).
    // a_cmd ≈ -Kd·(0, +50, 0) = (0, -250, 0).
    auto cmd = g.compute(make_nav(Vector3(500, 0, 0), Vector3(100, 50, 0)),
                          make_target(Vector3(1000, 0, 0)), 10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // Saturated command — so y-component is fraction of max.
    EXPECT_LT(cmd.accel_cmd_ned(1), 0);
    EXPECT_NEAR(g.last_v_perp()(1), 50.0, 1e-9);
}

// ---------------------------------------------------------------------------
// Saturation enforces accel_cmd_max.
// ---------------------------------------------------------------------------
TEST(Clos, AccelSaturation) {
    ClosConfig c; c.Kp = 100; c.accel_cmd_max = 5;
    ClosGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3(500, 50, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0)), 10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    ASSERT_TRUE(cmd.has_accel_cmd_raw);
    EXPECT_TRUE(cmd.accel_cmd_limited);
    EXPECT_GT(cmd.accel_cmd_raw_ned.norm(), cmd.accel_cmd_ned.norm());
    EXPECT_LE(cmd.accel_cmd_ned.norm(), 5.0 + 1e-9);
}

// ---------------------------------------------------------------------------
// Custom launcher position → LOS vector flips appropriately.
// ---------------------------------------------------------------------------
TEST(Clos, CustomLauncherShiftsLos) {
    ClosConfig c;
    c.launcher_north_m = 0;
    c.launcher_east_m = -500;       // launcher offset +y direction
    ClosGuidance g(c);
    // Launcher at (0, -500, 0), target at (1000, -500, 0).
    // LOS along +x at y=-500 plane.  Missile at (500, -490, 0)
    // → d_perp = (0, +10, 0).  Command should pull back to y=-500.
    auto cmd = g.compute(make_nav(Vector3(500, -490, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, -500, 0)), 10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned(1), 0);
}

// ---------------------------------------------------------------------------
// Coincident launcher/target → undefined LOS → Standby.
// ---------------------------------------------------------------------------
TEST(Clos, CoincidentLauncherTargetStandby) {
    ClosGuidance g;
    auto cmd = g.compute(make_nav(Vector3(500, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(0, 0, 0)), 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

// ---------------------------------------------------------------------------
// Reset clears state.
// ---------------------------------------------------------------------------
TEST(Clos, ResetClearsState) {
    ClosGuidance g;
    g.compute(make_nav(Vector3(500, 10, 0), Vector3(100, 0, 0)),
              make_target(Vector3(1000, 0, 0)), 10);
    EXPECT_GT(g.last_d_perp().norm(), 0);
    g.reset();
    EXPECT_LT(g.last_d_perp().norm(), 1e-12);
    EXPECT_LT(g.last_v_perp().norm(), 1e-12);
}
