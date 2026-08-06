// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for PurePursuit + LeadCollision (J-R3.4.2).
//
// @req SR-GUI-PP-001, SR-GUI-PP-002, SR-GUI-PP-003

#include <gtest/gtest.h>

#include "jihad/gnc/pure_pursuit_guidance.hpp"

using jihad::gnc::GuidanceCmd;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::PurePursuitConfig;
using jihad::gnc::PurePursuitGuidance;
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
    n.omega_body = Vector3::Zero();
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
TEST(PurePursuit, RejectsBadK) {
    PurePursuitConfig c; c.K = 0;
    EXPECT_THROW(PurePursuitGuidance{c}, std::invalid_argument);
}

TEST(PurePursuit, RejectsBadAccelMax) {
    PurePursuitConfig c; c.accel_cmd_max = -1;
    EXPECT_THROW(PurePursuitGuidance{c}, std::invalid_argument);
}

TEST(PurePursuit, RejectsBadLeadIters) {
    PurePursuitConfig c; c.lead_iterations = 0;
    EXPECT_THROW(PurePursuitGuidance{c}, std::invalid_argument);
}

TEST(PurePursuit, NameDistinguishesPursuitFromLead) {
    PurePursuitConfig c1; c1.lead_collision = false;
    PurePursuitConfig c2; c2.lead_collision = true;
    EXPECT_STREQ(PurePursuitGuidance(c1).name(), "pure-pursuit");
    EXPECT_STREQ(PurePursuitGuidance(c2).name(), "lead-collision");
}

// ---------------------------------------------------------------------------
// Pre-flight phase: returns Boost.
// ---------------------------------------------------------------------------
TEST(PurePursuit, BoostPhaseReturnsBoost) {
    PurePursuitGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(0, 0, -50)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          /*phase=*/3);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
}

// ---------------------------------------------------------------------------
// No target → Standby.
// ---------------------------------------------------------------------------
TEST(PurePursuit, NoTargetReturnsStandby) {
    PurePursuitGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          std::nullopt, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

// ---------------------------------------------------------------------------
// Inside accept radius → Terminal + zero accel.
// ---------------------------------------------------------------------------
TEST(PurePursuit, InsideAcceptRadiusTerminal) {
    PurePursuitConfig c; c.accept_radius_m = 5;
    PurePursuitGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3(998, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          11);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
}

// ---------------------------------------------------------------------------
// Pure-pursuit on collision course (already aligned) → ~zero command.
// ---------------------------------------------------------------------------
TEST(PurePursuit, OnCollisionCourseSmallCmd) {
    PurePursuitGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1.0);
}

// ---------------------------------------------------------------------------
// Pure-pursuit with crossrange offset → command points toward target.
// ---------------------------------------------------------------------------
TEST(PurePursuit, CrossrangeCommandsTowardTarget) {
    PurePursuitGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 200, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // Should command +y to chase the offset target.
    EXPECT_GT(cmd.accel_cmd_ned(1), 0);
    EXPECT_GT(std::abs(cmd.accel_cmd_ned(1)), std::abs(cmd.accel_cmd_ned(0)));
}

// ---------------------------------------------------------------------------
// Saturation enforces accel_cmd_max.
// ---------------------------------------------------------------------------
TEST(PurePursuit, SaturatesAccel) {
    PurePursuitConfig c; c.K = 100; c.accel_cmd_max = 5;
    PurePursuitGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(0, 1000, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    ASSERT_TRUE(cmd.has_accel_cmd_raw);
    EXPECT_TRUE(cmd.accel_cmd_limited);
    EXPECT_GT(cmd.accel_cmd_raw_ned.norm(), cmd.accel_cmd_ned.norm());
    EXPECT_LE(cmd.accel_cmd_ned.norm(), 5.0 + 1e-9);
}

// ---------------------------------------------------------------------------
// Lead-collision predicts target motion → intercept point ahead.
// ---------------------------------------------------------------------------
TEST(PurePursuit, LeadCollisionPredictsAhead) {
    PurePursuitConfig c; c.lead_collision = true;
    PurePursuitGuidance g(c);
    // Target at (1000, 0, 0) moving +y at 50 m/s.  Missile at origin
    // moving +x at 100 m/s.  T_go ≈ 10 s → intercept ≈ (1000, 500, 0).
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3(0, 50, 0)),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // The intercept point should be deflected toward +y.
    EXPECT_GT(g.last_intercept_ned()(1), 100.0);
    // With lead, the y-axis command should be substantial.
    EXPECT_GT(cmd.accel_cmd_ned(1), 0);
}

// ---------------------------------------------------------------------------
// Lead-collision vs pure-pursuit: lead converges faster on a moving
// target — the cross-axis command magnitude should differ noticeably.
// ---------------------------------------------------------------------------
TEST(PurePursuit, LeadCommandsMoreCrossrangeThanPursuit) {
    PurePursuitConfig pp; pp.lead_collision = false;
    PurePursuitConfig lc; lc.lead_collision = true;
    PurePursuitGuidance gp(pp);
    PurePursuitGuidance gl(lc);

    auto nav = make_nav(Vector3::Zero(), Vector3(100, 0, 0));
    auto tgt = make_target(Vector3(1000, 0, 0), Vector3(0, 50, 0));

    auto pp_cmd = gp.compute(nav, tgt, 10);
    auto lc_cmd = gl.compute(nav, tgt, 10);

    // Pure pursuit at t=0 sees no offset → ~zero command.
    // Lead collision predicts offset → larger +y command.
    EXPECT_GT(lc_cmd.accel_cmd_ned(1), pp_cmd.accel_cmd_ned(1));
}

// ---------------------------------------------------------------------------
// Below v_m_min: pre-launch beam-rider fallback.
// ---------------------------------------------------------------------------
TEST(PurePursuit, SlowMissileBeamRider) {
    PurePursuitConfig c; c.v_m_min = 5;
    PurePursuitGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(0.5, 0, 0)),
                          make_target(Vector3(1000, 100, 0), Vector3::Zero()),
                          10);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // Command points toward target in +x and +y.
    EXPECT_GT(cmd.accel_cmd_ned(0), 0);
    EXPECT_GT(cmd.accel_cmd_ned(1), 0);
}

// ---------------------------------------------------------------------------
// Reset is idempotent.
// ---------------------------------------------------------------------------
TEST(PurePursuit, ResetIsIdempotent) {
    PurePursuitConfig c; c.lead_collision = true;
    PurePursuitGuidance g(c);
    auto nav = make_nav(Vector3::Zero(), Vector3(100, 0, 0));
    auto tgt = make_target(Vector3(1000, 0, 0), Vector3(0, 50, 0));
    auto cmd1 = g.compute(nav, tgt, 10);
    g.reset();
    auto cmd2 = g.compute(nav, tgt, 10);
    EXPECT_LT((cmd1.accel_cmd_ned - cmd2.accel_cmd_ned).cwiseAbs().maxCoeff(),
              1e-9);
}
