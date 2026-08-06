// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_guidance_engagement_golden.cpp
//
// Reusable engagement-golden harness for the homing GuidanceLaw family
// (guidance half of the Gap-A fix, 2026-06-02).
//
// WHY: the Rule #30 contract (test_guidance_law_contract.cpp) exercises every
// law at flight_phase 4, where each homing law is GATED OFF
// (`if (flight_phase < 5) return Standby`). So the contract never pins the
// actual engagement command. The 2026-06-02 mutation campaign
// confirmed this: the core command math (e.g. the ZEM perpendicular-projection
// sign in optimal_pn_guidance.cpp:158) and the phase gate itself survived every
// test.
//
// This harness runs each REAL law at the ACTIVE phase against the canonical
// engagement (contract makers) and freezes the resulting acceleration command.
// A sign flip in the command math, or a phase-gate off-by-one (`< 5` ->
// `<= 5`), shifts the golden out of tolerance and the mutant dies.
//
// @req SR-PER-001

#include <gtest/gtest.h>

#include "jihad/gnc/bang_bang_guidance.hpp"
#include "jihad/gnc/clos_guidance.hpp"
#include "jihad/gnc/contracts/guidance_law_contract.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"

#include <optional>
#include <stdexcept>

namespace jg = jihad::gnc;
namespace ctr = jihad::gnc::contracts;
using jihad::Scalar;

namespace {

// Run a homing law against the canonical engagement at a given flight phase.
jg::GuidanceCmd engage(jg::GuidanceLaw& law, int phase) {
    auto nav = ctr::make_guidance_canonical_nav_state();
    const auto tgt = std::make_optional(ctr::make_guidance_canonical_target());
    return law.compute(nav, tgt, phase);
}

// Reusable assertion (Rule #23): a homing law must be GATED at phase 4
// (Standby, no command) and produce the FROZEN command at phase 5 — which is
// simultaneously the `< 5` gate boundary (a `<= 5` mutant returns Standby here,
// failing the has_accel_cmd assert) and the first active phase (the command
// values pin the engagement math, so a sign flip shifts them out of tolerance).
// Golden values captured 2026-06-02, deterministic per Rule #20.
void expect_engagement_golden(jg::GuidanceLaw& law, Scalar gx, Scalar gy,
                              Scalar gz) {
    const jg::GuidanceCmd c4 = engage(law, 4);
    EXPECT_FALSE(c4.has_accel_cmd)
        << "phase 4 must be gated off (Standby) — homing engages at phase >= 5";

    const jg::GuidanceCmd c5 = engage(law, 5);
    ASSERT_TRUE(c5.has_accel_cmd)
        << "phase 5 must engage (kills the `flight_phase < 5` -> `<= 5` mutant)";
    EXPECT_NEAR(static_cast<double>(c5.accel_cmd_ned(0)), static_cast<double>(gx),
                0.01) << "accel_cmd_ned.x drift";
    EXPECT_NEAR(static_cast<double>(c5.accel_cmd_ned(1)), static_cast<double>(gy),
                0.01) << "accel_cmd_ned.y drift";
    EXPECT_NEAR(static_cast<double>(c5.accel_cmd_ned(2)), static_cast<double>(gz),
                0.01) << "accel_cmd_ned.z drift";
}

}  // namespace

TEST(GuidanceEngagementGolden, OptimalPn) {
    jg::OptimalPnGuidance law;
    expect_engagement_golden(law, 0.18404, 0.0, -1.65638);
}

TEST(GuidanceEngagementGolden, BangBang) {
    jg::BangBangGuidance law;
    expect_engagement_golden(law, 20.0, 0.0, 20.0);
}

TEST(GuidanceEngagementGolden, PurePursuit) {
    jg::PurePursuitGuidance law;
    expect_engagement_golden(law, 4.55587, 0.0, -32.82713);
}

TEST(GuidanceEngagementGolden, Clos) {
    jg::ClosGuidance law;
    expect_engagement_golden(law, 9.95037, 0.0, 99.50372);
}

TEST(GuidanceEngagementGolden, ImpactAngle) {
    jg::ImpactAngleGuidance law;
    expect_engagement_golden(law, 0.36808, 0.0, 46.99318);
}

TEST(GuidanceEngagementGolden, SlidingMode) {
    jg::SlidingModeGuidance law;
    expect_engagement_golden(law, 0.20201, 0.0, -1.81808);
}

// ===========================================================================
// Config-validation boundary tests.
//
// Each homing law validates its config in the ctor:
//   if (!(cfg_.X > 0)) JIHAD_THROW_OR_TRAP(std::invalid_argument(...))
// (on the host JIHAD_THROW_OR_TRAP throws). The Rule #30 contract only ever
// builds the DEFAULT config, so the mutation campaign showed a `>` -> `>=`
// (or `>=` -> `>`) flip on these guards survived — nothing constructs a
// boundary config. These pin BOTH sides of each surviving guard: the
// inclusive-valid value must construct (kills `>=` -> `>`), the just-invalid
// value must throw (kills `>` -> `>=`).
// ===========================================================================

TEST(GuidanceConfigValidation, OptimalPn) {
    using jg::OptimalPnConfig;
    using jg::OptimalPnGuidance;
    EXPECT_NO_THROW(OptimalPnGuidance(OptimalPnConfig{}));
    { OptimalPnConfig c; c.N_prime = 1.0; EXPECT_NO_THROW(OptimalPnGuidance{c}); }
    { OptimalPnConfig c; c.N_prime = 0.5; EXPECT_THROW(OptimalPnGuidance{c}, std::invalid_argument); }
    { OptimalPnConfig c; c.t_go_min = 0.0; EXPECT_THROW(OptimalPnGuidance{c}, std::invalid_argument); }
    { OptimalPnConfig c; c.v_c_min = 0.0; EXPECT_THROW(OptimalPnGuidance{c}, std::invalid_argument); }
    { OptimalPnConfig c; c.accel_cmd_max = 0.0; EXPECT_THROW(OptimalPnGuidance{c}, std::invalid_argument); }
}

TEST(GuidanceConfigValidation, BangBang) {
    using jg::BangBangConfig;
    using jg::BangBangGuidance;
    EXPECT_NO_THROW(BangBangGuidance(BangBangConfig{}));
    { BangBangConfig c; c.U_max = 0.0; EXPECT_THROW(BangBangGuidance{c}, std::invalid_argument); }
    { BangBangConfig c; c.epsilon = 0.0; EXPECT_NO_THROW(BangBangGuidance{c}); }
    { BangBangConfig c; c.v_m_min = 0.0; EXPECT_THROW(BangBangGuidance{c}, std::invalid_argument); }
}

TEST(GuidanceConfigValidation, PurePursuit) {
    using jg::PurePursuitConfig;
    using jg::PurePursuitGuidance;
    EXPECT_NO_THROW(PurePursuitGuidance(PurePursuitConfig{}));
    { PurePursuitConfig c; c.accel_cmd_max = 0.0; EXPECT_THROW(PurePursuitGuidance{c}, std::invalid_argument); }
    { PurePursuitConfig c; c.lead_iterations = 1; EXPECT_NO_THROW(PurePursuitGuidance{c}); }
    { PurePursuitConfig c; c.lead_iterations = 0; EXPECT_THROW(PurePursuitGuidance{c}, std::invalid_argument); }
    { PurePursuitConfig c; c.v_m_min = 0.0; EXPECT_THROW(PurePursuitGuidance{c}, std::invalid_argument); }
}

TEST(GuidanceConfigValidation, ImpactAngle) {
    using jg::ImpactAngleConfig;
    using jg::ImpactAngleGuidance;
    EXPECT_NO_THROW(ImpactAngleGuidance(ImpactAngleConfig{}));
    { ImpactAngleConfig c; c.N1 = 1.0; EXPECT_NO_THROW(ImpactAngleGuidance{c}); }
    { ImpactAngleConfig c; c.N2 = 0.0; EXPECT_NO_THROW(ImpactAngleGuidance{c}); }
    { ImpactAngleConfig c; c.t_go_min = 0.0; EXPECT_THROW(ImpactAngleGuidance{c}, std::invalid_argument); }
    { ImpactAngleConfig c; c.v_c_min = 0.0; EXPECT_THROW(ImpactAngleGuidance{c}, std::invalid_argument); }
    { ImpactAngleConfig c; c.accel_cmd_max = 0.0; EXPECT_THROW(ImpactAngleGuidance{c}, std::invalid_argument); }
    { ImpactAngleConfig c; c.gamma_desired_rad = 1.7; EXPECT_NO_THROW(ImpactAngleGuidance{c}); }
    { ImpactAngleConfig c; c.gamma_desired_rad = 1.8; EXPECT_THROW(ImpactAngleGuidance{c}, std::invalid_argument); }
}

TEST(GuidanceConfigValidation, Clos) {
    using jg::ClosConfig;
    using jg::ClosGuidance;
    EXPECT_NO_THROW(ClosGuidance(ClosConfig{}));
    { ClosConfig c; c.accel_cmd_max = 0.0; EXPECT_THROW(ClosGuidance{c}, std::invalid_argument); }
    { ClosConfig c; c.v_m_min = 0.0; EXPECT_THROW(ClosGuidance{c}, std::invalid_argument); }
}

TEST(GuidanceConfigValidation, SlidingMode) {
    using jg::SlidingModeGuidance;
    using jg::SlidingModeGuidanceConfig;
    EXPECT_NO_THROW(SlidingModeGuidance(SlidingModeGuidanceConfig{}));
    { SlidingModeGuidanceConfig c; c.v_c_min = 0.0; EXPECT_THROW(SlidingModeGuidance{c}, std::invalid_argument); }
}
