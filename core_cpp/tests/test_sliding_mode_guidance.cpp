// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for SlidingModeGuidance (J-R3.4.6).
//
// @req SR-GUI-SMG-001, SR-GUI-SMG-002, SR-GUI-SMG-003

#include <gtest/gtest.h>

#include "jihad/gnc/sliding_mode_guidance.hpp"

using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::SlidingModeGuidance;
using jihad::gnc::SlidingModeGuidanceConfig;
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

TEST(SlidingMode, RejectsBadK) {
    SlidingModeGuidanceConfig c; c.K = 0;
    EXPECT_THROW(SlidingModeGuidance{c}, std::invalid_argument);
}

TEST(SlidingMode, RejectsNegativePhi) {
    SlidingModeGuidanceConfig c; c.Phi = -0.01;
    EXPECT_THROW(SlidingModeGuidance{c}, std::invalid_argument);
}

TEST(SlidingMode, RejectsBadAccelMax) {
    SlidingModeGuidanceConfig c; c.accel_cmd_max = 0;
    EXPECT_THROW(SlidingModeGuidance{c}, std::invalid_argument);
}

TEST(SlidingMode, NameIsSlidingMode) {
    SlidingModeGuidance g;
    EXPECT_STREQ(g.name(), "sliding-mode-guidance");
}

TEST(SlidingMode, BoostPhaseReturnsBoost) {
    SlidingModeGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          /*phase=*/3);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
}

TEST(SlidingMode, NoTargetReturnsStandby) {
    SlidingModeGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          std::nullopt, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

TEST(SlidingMode, TerminalAtCloseRange) {
    SlidingModeGuidanceConfig c; c.accept_radius_m = 5;
    SlidingModeGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3(998, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          11);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
}

TEST(SlidingMode, OnCollisionCourseSmallS) {
    SlidingModeGuidance g;
    // Perfect collision: ω_LOS ≈ 0 → sat(s) ≈ 0 → small command.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(g.last_sliding_surface().norm(), 1e-6);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1.0);
}

TEST(SlidingMode, NonZeroLosRateSaturatesToK) {
    SlidingModeGuidanceConfig c; c.K = 30; c.Phi = 0.001;
    SlidingModeGuidance g(c);
    // Crossrange offset → non-zero ω_LOS in z-axis.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 100, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // With small Φ, sat(s/Φ) saturates → command magnitude ≈ K.
    // Direction is ω × R̂ — non-trivial, but magnitude check works.
    EXPECT_GT(cmd.accel_cmd_ned.norm(), 5.0);
}

TEST(SlidingMode, BoundaryLayerLimitsChatter) {
    SlidingModeGuidanceConfig c1; c1.Phi = 1e-6;    // narrow
    SlidingModeGuidanceConfig c2; c2.Phi = 1.0;       // wide
    SlidingModeGuidance g1(c1);
    SlidingModeGuidance g2(c2);

    auto nav = make_nav(Vector3::Zero(), Vector3(100, 0, 0));
    auto tgt = make_target(Vector3(1000, 1, 0), Vector3::Zero());  // tiny offset

    auto cmd1 = g1.compute(nav, tgt, 10);
    auto cmd2 = g2.compute(nav, tgt, 10);
    // Wide boundary layer attenuates the command for a small ω_LOS.
    EXPECT_LE(cmd2.accel_cmd_ned.norm(), cmd1.accel_cmd_ned.norm() + 1e-6);
    const auto narrow = g1.diagnostics_snapshot();
    const auto wide = g2.diagnostics_snapshot();
    EXPECT_TRUE(narrow.has_smc_guidance_diagnostics);
    EXPECT_TRUE(wide.has_smc_guidance_diagnostics);
    EXPECT_TRUE(narrow.smc_outside_boundary_layer);
    EXPECT_FALSE(wide.smc_outside_boundary_layer);
    EXPECT_GT(narrow.smc_boundary_output.norm(),
              wide.smc_boundary_output.norm());
}

TEST(SlidingMode, IdealModeSignFunction) {
    SlidingModeGuidanceConfig c; c.Phi = 0; c.K = 30;
    SlidingModeGuidance g(c);
    // Even for tiny ω_LOS, ideal sliding (Phi=0) gives full K command.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0.001, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // Non-trivial direction since cross-product but magnitude > 0.
    EXPECT_GT(cmd.accel_cmd_ned.norm(), 1e-6);
}

TEST(SlidingMode, AccelSaturation) {
    SlidingModeGuidanceConfig c; c.K = 1000; c.accel_cmd_max = 5;
    SlidingModeGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 200, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    ASSERT_TRUE(cmd.has_accel_cmd_raw);
    EXPECT_TRUE(cmd.accel_cmd_limited);
    EXPECT_GT(cmd.accel_cmd_raw_ned.norm(), cmd.accel_cmd_ned.norm());
    EXPECT_LE(cmd.accel_cmd_ned.norm(), 5.0 + 1e-9);
}

TEST(SlidingMode, ResetClearsState) {
    SlidingModeGuidance g;
    g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
              make_target(Vector3(1000, 50, 0), Vector3::Zero()), 10);
    EXPECT_GT(g.last_sliding_surface().norm(), 0);
    g.reset();
    EXPECT_LT(g.last_sliding_surface().norm(), 1e-12);
    EXPECT_FALSE(g.last_was_chattering());
}
