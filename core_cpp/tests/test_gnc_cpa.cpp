// SPDX-License-Identifier: Apache-2.0
// @req SR-GUI-CPA-001
//
// Closest-point-of-approach (CPA) terminal-resolution tests for the
// target-homing guidance laws that carry a "not closing" beam-rider branch
// (PN, Optimal-PN, impact-angle, IGC).
//
// Zarchan "Tactical and Strategic Missile Guidance" Ch.2 terminates the 2-D
// engagement at the closing-velocity sign change (CPA = miss distance). A
// 6-DOF loop cannot stop integrating, so the homing law must instead COAST
// past CPA rather than command max-g along the LOS toward a receding target
// (the legacy beam-rider bug — guidance.cpp:381, optimal_pn_guidance.cpp:99,
// impact_angle_guidance.cpp:90, igc_guidance.cpp:87).
//
// Contract (per law):
//   1. Closing (V_c > threshold)              → homing mode (not Coast), accel set.
//   2. Receding AFTER closing (past CPA)      → Coast, zero lateral command.
//   3. Receding BEFORE any closing (acquire)  → beam-rider preserved (PN only).
//   4. Transient receding then re-closing     → homing resumes (no permanent latch).

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/types.hpp"

#include <gtest/gtest.h>

namespace jgnc = jihad::gnc;
using jihad::Vector3;
using jihad::Scalar;

namespace {

constexpr int kTerminalPhase = 7;  // ≥ 5 (post-burnout) and < 11 → Intercept

jgnc::NavState make_nav(const Vector3& pos, const Vector3& vel, Scalar t) {
    jgnc::NavState n;
    n.t = t;
    n.pos_ned = pos;
    n.vel_ned = vel;
    n.flight_phase = kTerminalPhase;
    return n;
}

jgnc::TargetState stationary_target_at(const Vector3& pos) {
    jgnc::TargetState t;
    t.pos_ned_launch = pos;
    t.has_pos_ned_launch = true;
    t.vel_ned = Vector3::Zero();
    t.moving = false;
    return t;
}

// Stationary target 1 km downrange on the +X axis.
const Vector3 kTarget(1000.0, 0.0, 0.0);

// Closing geometry: missile 100 m cross-range, moving +X → V_c > 0 with a
// non-zero LOS rate (so PN/OPN command a non-zero turn).
jgnc::NavState closing_nav(Scalar t = 0.0) {
    return make_nav(Vector3(0.0, 100.0, 0.0), Vector3(300.0, 0.0, 0.0), t);
}

// Receding geometry: missile has flown 100 m past the target → V_c < 0.
jgnc::NavState receding_nav(Scalar t = 0.1) {
    return make_nav(Vector3(1100.0, 100.0, 0.0), Vector3(300.0, 0.0, 0.0), t);
}

}  // namespace

// ===========================================================================
// PN — the audit's primary instance (guidance.cpp:381)
// ===========================================================================
TEST(GuidanceCpa, PN_CoastsPastClosestApproach) {
    jgnc::PNConfig cfg;
    cfg.N = 4.0;
    cfg.accel_cmd_max = 300.0;
    jgnc::ProportionalNavigationGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    // 1. Closing → Intercept with a real lateral command.
    const auto closing = g.compute(closing_nav(0.0), tgt, kTerminalPhase);
    EXPECT_EQ(closing.mode, jgnc::MissionMode::Intercept);
    ASSERT_TRUE(closing.has_accel_cmd);
    EXPECT_GT(closing.accel_cmd_ned.norm(), 0.0);

    // 2. Past CPA (was closing, now receding) → Coast, ZERO command — NOT the
    //    legacy max-g pursuit along the LOS.
    const auto past_cpa = g.compute(receding_nav(0.1), tgt, kTerminalPhase);
    EXPECT_EQ(past_cpa.mode, jgnc::MissionMode::Coast);
    ASSERT_TRUE(past_cpa.has_accel_cmd);
    EXPECT_TRUE(past_cpa.accel_cmd_ned.isZero())
        << "post-CPA must coast, got |a| = " << past_cpa.accel_cmd_ned.norm();
}

TEST(GuidanceCpa, PN_AcquisitionBeamRiderPreservedBeforeClosing) {
    // First-ever tick is already receding (missile launched pointing away):
    // never closed → beam-rider must still bias toward the target (legacy
    // acquisition behaviour is unchanged).
    jgnc::PNConfig cfg;
    cfg.accel_cmd_max = 300.0;
    jgnc::ProportionalNavigationGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    const auto acq = g.compute(receding_nav(0.0), tgt, kTerminalPhase);
    EXPECT_EQ(acq.mode, jgnc::MissionMode::Intercept);
    ASSERT_TRUE(acq.has_accel_cmd);
    EXPECT_GT(acq.accel_cmd_ned.norm(), 0.0)
        << "pre-closure acquisition must keep the beam-rider command";
}

TEST(GuidanceCpa, PN_ReengagesAfterTransientClosingVelocityDip) {
    // Closing → transient dip below zero (e.g. maneuvering target) → Coast →
    // closing again → PN resumes. Proves the CPA flag is NOT a permanent latch.
    jgnc::PNConfig cfg;
    cfg.N = 4.0;
    cfg.accel_cmd_max = 300.0;
    jgnc::ProportionalNavigationGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    EXPECT_EQ(g.compute(closing_nav(0.0), tgt, kTerminalPhase).mode,
              jgnc::MissionMode::Intercept);
    EXPECT_EQ(g.compute(receding_nav(0.1), tgt, kTerminalPhase).mode,
              jgnc::MissionMode::Coast);
    const auto reengage = g.compute(closing_nav(0.2), tgt, kTerminalPhase);
    EXPECT_EQ(reengage.mode, jgnc::MissionMode::Intercept);
    EXPECT_GT(reengage.accel_cmd_ned.norm(), 0.0);
}

TEST(GuidanceCpa, PN_MinRangeTracksClosestApproach) {
    jgnc::PNConfig cfg;
    jgnc::ProportionalNavigationGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    EXPECT_TRUE(std::isinf(g.min_range_m())) << "no engagement yet";
    g.compute(closing_nav(0.0), tgt, kTerminalPhase);   // R ≈ 1005 m
    const Scalar after_close = g.min_range_m();
    EXPECT_LT(after_close, 1006.0);
    EXPECT_GT(after_close, 0.0);
    g.compute(receding_nav(0.1), tgt, kTerminalPhase);  // R ≈ 141 m (closer)
    EXPECT_LT(g.min_range_m(), after_close)
        << "min range must shrink to the closest approach";
}

TEST(GuidanceCpa, PN_ResetClearsClosurePhase) {
    jgnc::PNConfig cfg;
    cfg.accel_cmd_max = 300.0;
    jgnc::ProportionalNavigationGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    g.compute(closing_nav(0.0), tgt, kTerminalPhase);    // begins closing
    g.reset();
    EXPECT_TRUE(std::isinf(g.min_range_m()));
    // After reset, a receding first tick is acquisition again (beam-rider),
    // not post-CPA coast.
    const auto acq = g.compute(receding_nav(0.0), tgt, kTerminalPhase);
    EXPECT_EQ(acq.mode, jgnc::MissionMode::Intercept);
    EXPECT_GT(acq.accel_cmd_ned.norm(), 0.0);
}

// ===========================================================================
// Sibling laws — same root-cause pattern (Rule #15 / Rule #23 shared helper)
// ===========================================================================
TEST(GuidanceCpa, OptimalPN_CoastsPastClosestApproach) {
    jgnc::OptimalPnConfig cfg;
    cfg.accel_cmd_max = 300.0;
    jgnc::OptimalPnGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    const auto closing = g.compute(closing_nav(0.0), tgt, kTerminalPhase);
    EXPECT_NE(closing.mode, jgnc::MissionMode::Coast);
    EXPECT_NE(closing.mode, jgnc::MissionMode::Standby);

    const auto past_cpa = g.compute(receding_nav(0.1), tgt, kTerminalPhase);
    EXPECT_EQ(past_cpa.mode, jgnc::MissionMode::Coast);
    ASSERT_TRUE(past_cpa.has_accel_cmd);
    EXPECT_TRUE(past_cpa.accel_cmd_ned.isZero());
}

TEST(GuidanceCpa, ImpactAngle_CoastsPastClosestApproach) {
    jgnc::ImpactAngleConfig cfg;
    cfg.accel_cmd_max = 300.0;
    jgnc::ImpactAngleGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    const auto closing = g.compute(closing_nav(0.0), tgt, kTerminalPhase);
    EXPECT_NE(closing.mode, jgnc::MissionMode::Coast);
    EXPECT_NE(closing.mode, jgnc::MissionMode::Standby);

    const auto past_cpa = g.compute(receding_nav(0.1), tgt, kTerminalPhase);
    EXPECT_EQ(past_cpa.mode, jgnc::MissionMode::Coast);
    ASSERT_TRUE(past_cpa.has_accel_cmd);
    EXPECT_TRUE(past_cpa.accel_cmd_ned.isZero());
}

TEST(GuidanceCpa, Igc_CoastsPastClosestApproach) {
    jgnc::IgcConfig cfg;
    cfg.accel_cmd_max = 300.0;
    jgnc::IgcGuidance g(cfg);
    auto tgt = std::make_optional(stationary_target_at(kTarget));

    const auto closing = g.compute(closing_nav(0.0), tgt, kTerminalPhase);
    EXPECT_NE(closing.mode, jgnc::MissionMode::Coast);
    EXPECT_NE(closing.mode, jgnc::MissionMode::Standby);

    const auto past_cpa = g.compute(receding_nav(0.1), tgt, kTerminalPhase);
    EXPECT_EQ(past_cpa.mode, jgnc::MissionMode::Coast);
    ASSERT_TRUE(past_cpa.has_accel_cmd);
    EXPECT_TRUE(past_cpa.accel_cmd_ned.isZero());
}
