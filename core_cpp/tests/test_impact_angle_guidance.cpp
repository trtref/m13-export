// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for ImpactAngleGuidance (J-R3.4.7).
//
// @req SR-GUI-IAC-001, SR-GUI-IAC-002, SR-GUI-IAC-003

#include <gtest/gtest.h>

#include "jihad/gnc/impact_angle_guidance.hpp"

#include <cmath>

using jihad::gnc::ImpactAngleConfig;
using jihad::gnc::ImpactAngleGuidance;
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

TEST(ImpactAngle, RejectsBadN1) {
    ImpactAngleConfig c; c.N1 = 0;
    EXPECT_THROW(ImpactAngleGuidance{c}, std::invalid_argument);
}

TEST(ImpactAngle, RejectsNegativeN2) {
    ImpactAngleConfig c; c.N2 = -1;
    EXPECT_THROW(ImpactAngleGuidance{c}, std::invalid_argument);
}

TEST(ImpactAngle, RejectsBadGammaDesired) {
    ImpactAngleConfig c; c.gamma_desired_rad = 3.0;
    EXPECT_THROW(ImpactAngleGuidance{c}, std::invalid_argument);
}

TEST(ImpactAngle, NameIsImpactAngle) {
    ImpactAngleGuidance g;
    EXPECT_STREQ(g.name(), "impact-angle");
}

TEST(ImpactAngle, BoostPhaseReturnsBoost) {
    ImpactAngleGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          /*phase=*/3);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
}

TEST(ImpactAngle, NoTargetReturnsStandby) {
    ImpactAngleGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          std::nullopt, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

TEST(ImpactAngle, TerminalAtCloseRange) {
    ImpactAngleConfig c; c.accept_radius_m = 5;
    ImpactAngleGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3(998, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          11);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
}

// ---------------------------------------------------------------------------
// IAC adds vertical correction beyond pure PN: the z-axis (down)
// command should differ when gamma error is non-zero.
// ---------------------------------------------------------------------------
TEST(ImpactAngle, GammaErrorAddsVerticalCorrection) {
    // Configure: desired γ = -45° (steep dive). Missile flying level
    // (γ ≈ 0) → gamma error ≈ +45°; needs to dive more → a_z > 0.
    ImpactAngleConfig c;
    c.gamma_desired_rad = -0.785;   // -45°
    c.N2 = 4.0;
    c.accel_cmd_max = 1000;
    ImpactAngleGuidance g(c);

    auto cmd = g.compute(make_nav(Vector3::Zero(),
                                      Vector3(100, 0, 0)),  // flying level
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // a_z > 0 means commanding "down" in NED → drive into a dive.
    EXPECT_GT(cmd.accel_cmd_ned(2), 0);
    EXPECT_GT(g.last_gamma_error(), 0.5);
    const auto diagnostics = g.diagnostics_snapshot();
    EXPECT_TRUE(diagnostics.has_impact_angle_diagnostics);
    EXPECT_NEAR(diagnostics.impact_gamma_error_rad,
                diagnostics.impact_gamma_rad -
                    diagnostics.impact_gamma_desired_rad,
                1e-12);
    EXPECT_GT(diagnostics.impact_correction_accel_ned(2), 0.0);
}

TEST(ImpactAngle, GammaErrorOppositeForClimb) {
    // Desired γ = +30° (climbing). Missile diving (γ ≈ -45°) → error
    // negative → need to pull up → a_z < 0.
    ImpactAngleConfig c;
    c.gamma_desired_rad = 0.523;     // +30°
    ImpactAngleGuidance g(c);
    // Velocity (100, 0, +50) → diving (z down +50).  γ ≈ -atan(50/100) ≈ -26°.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 50)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // z command negative = pull up.
    EXPECT_LT(cmd.accel_cmd_ned(2), 0);
    EXPECT_LT(g.last_gamma_error(), -0.3);
}

// ---------------------------------------------------------------------------
// IAC ≠ PN — when γ is correct, we should still get the PN base term.
// ---------------------------------------------------------------------------
TEST(ImpactAngle, MatchesGammaProducesPnLikeCommand) {
    ImpactAngleConfig c;
    c.gamma_desired_rad = 0;  // level flight
    c.N2 = 4.0;
    c.accel_cmd_max = 1000;
    ImpactAngleGuidance g(c);
    // Missile flying level toward a target with crossrange offset.
    // γ = 0 = γ_d → IAC term ≈ 0; only PN base term active.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 200, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(std::abs(g.last_gamma_error()), 0.01);
    // Y-axis dominates (PN crossrange correction).
    EXPECT_GT(std::abs(cmd.accel_cmd_ned(1)), std::abs(cmd.accel_cmd_ned(2)));
}

// ---------------------------------------------------------------------------
// T_go floor prevents blow-up.
// ---------------------------------------------------------------------------
TEST(ImpactAngle, TGoFloorPreventsBlowUp) {
    ImpactAngleConfig c; c.t_go_min = 0.1; c.accel_cmd_max = 1e6;
    ImpactAngleGuidance g(c);
    // Very close-range: R=1m, V_c=100m/s → t_go=0.01 floor to 0.1.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(99, 0, 0)),
                          make_target(Vector3(100, 0.1, 0), Vector3::Zero()),
                          11);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e5);
    EXPECT_GE(g.last_t_go(), c.t_go_min - 1e-12);
}

// ---------------------------------------------------------------------------
// Saturation at accel_cmd_max.
// ---------------------------------------------------------------------------
TEST(ImpactAngle, AccelSaturation) {
    ImpactAngleConfig c; c.accel_cmd_max = 5; c.N2 = 100;
    ImpactAngleGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(500, 200, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    ASSERT_TRUE(cmd.has_accel_cmd_raw);
    EXPECT_TRUE(cmd.accel_cmd_limited);
    EXPECT_GT(cmd.accel_cmd_raw_ned.norm(), cmd.accel_cmd_ned.norm());
    EXPECT_LE(cmd.accel_cmd_ned.norm(), 5.0 + 1e-9);
}

TEST(ImpactAngle, N1AndN2ScaleTheirOwnPublishedTerms) {
    ImpactAngleConfig base;
    base.N1 = 3.0;
    base.N2 = 2.0;
    base.gamma_desired_rad = -0.7853981633974483;
    base.accel_cmd_max = 1.0e6;
    ImpactAngleConfig scaled = base;
    scaled.N1 = 6.0;
    scaled.N2 = 8.0;
    ImpactAngleGuidance low(base);
    ImpactAngleGuidance high(scaled);
    const NavState nav =
        make_nav(Vector3::Zero(), Vector3(100, 0, 0));
    const TargetState target =
        make_target(Vector3(1000, 100, 0), Vector3::Zero());
    (void)low.compute(nav, target, 10);
    (void)high.compute(nav, target, 10);
    const auto low_diag = low.diagnostics_snapshot();
    const auto high_diag = high.diagnostics_snapshot();
    EXPECT_NEAR(high_diag.impact_pn_accel_ned.norm(),
                Scalar{2} * low_diag.impact_pn_accel_ned.norm(), 1e-9);
    EXPECT_NEAR(high_diag.impact_correction_accel_ned.norm(),
                Scalar{4} * low_diag.impact_correction_accel_ned.norm(), 1e-9);
}

// ---------------------------------------------------------------------------
// Reset clears state.
// ---------------------------------------------------------------------------
TEST(ImpactAngle, ResetClearsState) {
    ImpactAngleGuidance g;
    g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
              make_target(Vector3(1000, 0, 0), Vector3::Zero()), 10);
    EXPECT_GT(g.last_t_go(), 0);
    g.reset();
    EXPECT_NEAR(g.last_t_go(), 0.0, 1e-12);
}
