// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for OptimalPnGuidance (R3.4.1 — Bryson optimal PN).
//
// @req SR-GUI-OPN-001, SR-GUI-OPN-002, SR-GUI-OPN-003

#include <gtest/gtest.h>

#include "jihad/gnc/optimal_pn_guidance.hpp"

using jihad::gnc::GuidanceCmd;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::OptimalPnConfig;
using jihad::gnc::OptimalPnGuidance;
using jihad::gnc::TargetState;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

NavState make_nav(Scalar t, const Vector3& pos, const Vector3& vel) {
    NavState n;
    n.t = t;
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
    t.moving = true;
    return t;
}

}  // namespace

// ---------------------------------------------------------------------------
// Construction validation.
// ---------------------------------------------------------------------------
TEST(OptimalPn, RejectsBadNPrime) {
    OptimalPnConfig cfg;
    cfg.N_prime = 0.5;
    EXPECT_THROW(OptimalPnGuidance{cfg}, std::invalid_argument);
}

TEST(OptimalPn, RejectsBadTGoMin) {
    OptimalPnConfig cfg;
    cfg.t_go_min = -0.01;
    EXPECT_THROW(OptimalPnGuidance{cfg}, std::invalid_argument);
}

TEST(OptimalPn, RejectsBadAccelMax) {
    OptimalPnConfig cfg;
    cfg.accel_cmd_max = -1.0;
    EXPECT_THROW(OptimalPnGuidance{cfg}, std::invalid_argument);
}

TEST(OptimalPn, NameIsOptimalPn) {
    OptimalPnGuidance g;
    EXPECT_STREQ(g.name(), "optimal-pn");
}

// ---------------------------------------------------------------------------
// Pre-flight phase: returns Boost mode (no command).
// ---------------------------------------------------------------------------
TEST(OptimalPn, BoostPhaseReturnsBoostMode) {
    OptimalPnGuidance g;
    auto cmd = g.compute(make_nav(0, Vector3(0, 0, -100), Vector3(0, 0, -50)),
                          make_target(Vector3(1000, 0, -100), Vector3::Zero()),
                          /*phase=*/3);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
    EXPECT_FALSE(cmd.has_accel_cmd);
}

// ---------------------------------------------------------------------------
// No target → Standby.
// ---------------------------------------------------------------------------
TEST(OptimalPn, NoTargetReturnsStandby) {
    OptimalPnGuidance g;
    auto cmd = g.compute(make_nav(0, Vector3::Zero(), Vector3(100, 0, 0)),
                          std::nullopt, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

// ---------------------------------------------------------------------------
// Intercept radius: returns Terminal with zero accel.
// ---------------------------------------------------------------------------
TEST(OptimalPn, InsideAcceptRadiusReturnsTerminalZeroAccel) {
    OptimalPnConfig cfg; cfg.accept_radius_m = 5.0;
    OptimalPnGuidance g(cfg);
    auto cmd = g.compute(make_nav(0, Vector3(998, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          11);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    EXPECT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
    EXPECT_TRUE(cmd.has_time_to_go);
    EXPECT_NEAR(cmd.time_to_go, 0.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Diverging geometry (V_c ≤ v_c_min): beam-rider fallback at accel_cmd_max.
// ---------------------------------------------------------------------------
TEST(OptimalPn, DivergingGeometryBeamRiderFallback) {
    OptimalPnConfig cfg; cfg.accel_cmd_max = 50.0; cfg.v_c_min = 1.0;
    OptimalPnGuidance g(cfg);
    // Missile at origin moving away from target.
    auto cmd = g.compute(make_nav(0, Vector3::Zero(), Vector3(-50, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    EXPECT_TRUE(cmd.has_accel_cmd);
    // Should command toward target at maximum magnitude.
    EXPECT_NEAR(cmd.accel_cmd_ned.norm(), 50.0, 1e-9);
    EXPECT_GT(cmd.accel_cmd_ned(0), 0);   // pointing +x toward target
}

// ---------------------------------------------------------------------------
// Head-on geometry (collision course, ZEM ≈ 0): command ≈ 0.
// ---------------------------------------------------------------------------
TEST(OptimalPn, HeadOnCollisionCommandIsSmall) {
    OptimalPnGuidance g;
    // Missile at origin moving +x at 100 m/s, target at (1000, 0, 0) static.
    auto cmd = g.compute(make_nav(0, Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    // Perfect collision course → ZEM ≈ 0 → small command.
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1.0);
}

// ---------------------------------------------------------------------------
// Crossrange miss → ZEM-perp non-zero → finite command perpendicular to LOS.
// ---------------------------------------------------------------------------
TEST(OptimalPn, CrossrangeMissCommandsPerpendicular) {
    OptimalPnGuidance g;
    // Missile at origin moving +x at 100 m/s, target at (1000, 50, 0) static.
    // ZEM = R + V_rel·t_go.  R = (1000, 50, 0), V_rel = (-100, 0, 0).
    // t_go = 1000 / 100 = 10.  ZEM = (0, 50, 0).
    // ZEM_perp dropping LOS-aligned component ≈ (0, 50, 0).
    // a_cmd = (3 / 100) · (0, 50, 0) = (0, 1.5, 0).
    auto cmd = g.compute(make_nav(0, Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 50, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // Cross-axis component should be the dominant term.
    EXPECT_GT(std::abs(cmd.accel_cmd_ned(1)), std::abs(cmd.accel_cmd_ned(0)));
    // Sign: pointing +y to chase the offset target.
    EXPECT_GT(cmd.accel_cmd_ned(1), 0);
}

// ---------------------------------------------------------------------------
// Saturation enforces accel_cmd_max.
// ---------------------------------------------------------------------------
TEST(OptimalPn, AccelSaturation) {
    OptimalPnConfig cfg; cfg.accel_cmd_max = 5.0;
    OptimalPnGuidance g(cfg);
    // Big crossrange offset with small t_go → unsaturated would be huge.
    auto cmd = g.compute(make_nav(0, Vector3::Zero(), Vector3(500, 0, 0)),
                          make_target(Vector3(100, 200, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    ASSERT_TRUE(cmd.has_accel_cmd_raw);
    EXPECT_TRUE(cmd.accel_cmd_limited);
    EXPECT_GT(cmd.accel_cmd_raw_ned.norm(), cmd.accel_cmd_ned.norm());
    EXPECT_LE(cmd.accel_cmd_ned.norm(), 5.0 + 1e-9);
}

TEST(OptimalPn, NPrimeScalesRawCommandBeforeLimit) {
    OptimalPnConfig low_cfg;
    low_cfg.N_prime = 2.5;
    low_cfg.accel_cmd_max = 1.0e6;
    OptimalPnConfig high_cfg = low_cfg;
    high_cfg.N_prime = 7.5;
    OptimalPnGuidance low(low_cfg);
    OptimalPnGuidance high(high_cfg);
    const NavState nav =
        make_nav(0, Vector3::Zero(), Vector3(100, 0, 0));
    const TargetState target =
        make_target(Vector3(1000, 100, 0), Vector3::Zero());
    const auto low_cmd = low.compute(nav, target, 10);
    const auto high_cmd = high.compute(nav, target, 10);
    ASSERT_TRUE(low_cmd.has_accel_cmd_raw);
    ASSERT_TRUE(high_cmd.has_accel_cmd_raw);
    EXPECT_FALSE(low_cmd.accel_cmd_limited);
    EXPECT_FALSE(high_cmd.accel_cmd_limited);
    EXPECT_NEAR(high_cmd.accel_cmd_raw_ned.norm(),
                Scalar{3} * low_cmd.accel_cmd_raw_ned.norm(), 1e-9);
}

// ---------------------------------------------------------------------------
// T_go floor prevents gain blow-up at intercept.
// ---------------------------------------------------------------------------
TEST(OptimalPn, TGoFloorPreventsBlowUp) {
    OptimalPnConfig cfg; cfg.t_go_min = 0.1; cfg.accel_cmd_max = 1e6;
    OptimalPnGuidance g(cfg);
    // Very close-range offset target — without t_go floor command is huge.
    auto cmd = g.compute(make_nav(0, Vector3::Zero(), Vector3(99, 0, 0)),
                          make_target(Vector3(100, 1, 0), Vector3::Zero()),
                          11);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e5);
    EXPECT_GE(g.last_t_go(), cfg.t_go_min - 1e-12);
}

// ---------------------------------------------------------------------------
// Reset clears tracker state.
// ---------------------------------------------------------------------------
TEST(OptimalPn, ResetIsIdempotent) {
    OptimalPnGuidance g;
    auto cmd1 = g.compute(make_nav(0, Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    g.reset();
    auto cmd2 = g.compute(make_nav(0, Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    EXPECT_LT((cmd1.accel_cmd_ned - cmd2.accel_cmd_ned).cwiseAbs().maxCoeff(),
              1e-9);
}

// ---------------------------------------------------------------------------
// Maneuvering target (use_apn=true) adds the ½·a_T·t_go² term.
// ---------------------------------------------------------------------------
TEST(OptimalPn, ManeuveringTargetAddsAccelTerm) {
    OptimalPnConfig cfg; cfg.use_apn = true;
    OptimalPnGuidance g(cfg);
    auto t1 = make_target(Vector3(1000, 0, 0), Vector3::Zero());
    auto t2 = t1;
    t2.accel_ned = Vector3(0, 30, 0);    // target accelerating crossrange

    auto cmd_no_accel = g.compute(make_nav(0, Vector3::Zero(),
                                              Vector3(100, 0, 0)),
                                    t1, 10);
    g.reset();
    auto cmd_w_accel = g.compute(make_nav(0, Vector3::Zero(),
                                            Vector3(100, 0, 0)),
                                  t2, 10);
    // The y-axis command should be larger when target is accelerating.
    EXPECT_GT(cmd_w_accel.accel_cmd_ned(1), cmd_no_accel.accel_cmd_ned(1));
}

// ---------------------------------------------------------------------------
// Gravity compensation (shared gravity_comp.hpp, J-R7.45 sign). A dead-ahead,
// same-altitude, stationary target on a perfect collision course zeroes the ZEM
// lateral term, isolating the gravity-comp component. It must command UPWARD
// (−Down); the pre-fix local `+g_perp` here commanded DOWNWARD, doubling the
// drop. Mirrors Guidance.PN_GravityCompensationCommandsUpward (regression for
// the Optimal-PN sign drift found in the Zarchan Ch.6 deep inspection).
// ---------------------------------------------------------------------------
TEST(OptimalPn, GravityCompensationCommandsUpward) {
    OptimalPnConfig cfg;
    cfg.gravity_compensation = true;
    cfg.gravity_magnitude = 9.80665;
    OptimalPnGuidance g(cfg);

    // Missile at 5 km alt flying +N at 400 m/s; target 6 km dead ahead, same
    // altitude, stationary → ZEM_perp = 0, so only gravity comp remains.
    NavState n = make_nav(1.0, Vector3(0.0, 0.0, -5000.0),
                          Vector3(400.0, 0.0, 0.0));
    TargetState t = make_target(Vector3(6000.0, 0.0, -5000.0), Vector3::Zero());

    auto cmd = g.compute(n, t, 7);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_LT(cmd.accel_cmd_ned(2), -0.9 * cfg.gravity_magnitude);  // UPWARD

    // Without gravity comp the collision-course command is ~zero vertically.
    OptimalPnConfig cfg0 = cfg;
    cfg0.gravity_compensation = false;
    OptimalPnGuidance g0(cfg0);
    auto cmd0 = g0.compute(n, t, 7);
    EXPECT_NEAR(cmd0.accel_cmd_ned(2), 0.0, 1e-6);
}
