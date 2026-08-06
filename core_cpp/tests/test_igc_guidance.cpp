// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for IgcGuidance (J-R3.4.4).
//
// @req SR-GUI-IGC-001, SR-GUI-IGC-002, SR-GUI-IGC-003
// @req SR-GUI-REF-CONTRACT-001

#include <gtest/gtest.h>

#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"

using jihad::gnc::IgcConfig;
using jihad::gnc::IgcGuidance;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::TargetState;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

NavState make_nav(const Vector3& pos, const Vector3& vel,
                    const Vector3& omega = Vector3::Zero()) {
    NavState n;
    n.t = 0;
    n.pos_ned = pos;
    n.vel_ned = vel;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = omega;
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

TEST(Igc, RejectsBadN) {
    IgcConfig c; c.N = 0;
    EXPECT_THROW(IgcGuidance{c}, std::invalid_argument);
}

TEST(Igc, RejectsBadAccelMax) {
    IgcConfig c; c.accel_cmd_max = -1;
    EXPECT_THROW(IgcGuidance{c}, std::invalid_argument);
}

TEST(Igc, RejectsBadAngularAccelMax) {
    IgcConfig c; c.angular_accel_max = 0;
    EXPECT_THROW(IgcGuidance{c}, std::invalid_argument);
}

TEST(Igc, RejectsBadKigcShape) {
    IgcConfig c; c.K_igc = Eigen::MatrixXd::Zero(2, 4);
    EXPECT_THROW(IgcGuidance{c}, std::invalid_argument);
}

TEST(Igc, AcceptsCorrectKigcShape) {
    IgcConfig c; c.K_igc = Eigen::MatrixXd::Identity(3, 6);
    EXPECT_NO_THROW(IgcGuidance{c});
}

TEST(Igc, NameIsIgc) {
    IgcGuidance g;
    EXPECT_STREQ(g.name(), "igc");
}

TEST(Igc, BoostPhaseReturnsBoost) {
    IgcGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          /*phase=*/3);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
}

TEST(Igc, NoTargetReturnsStandby) {
    IgcGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          std::nullopt, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

TEST(Igc, TerminalAtCloseRange) {
    IgcConfig c; c.accept_radius_m = 5;
    IgcGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3(998, 0, 0), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          11);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    EXPECT_LT(cmd.accel_cmd_ned.norm(), 1e-9);
    EXPECT_TRUE(cmd.has_angular_accel_cmd);
    EXPECT_LT(cmd.angular_accel_cmd_body.norm(), 1e-9);
}

TEST(Igc, AlternativeRealizationsStayAvailableDuringSeekerGatedCoast) {
    IgcGuidance g;
    NavState nav = make_nav(Vector3::Zero(), Vector3(100, 0, 0));
    nav.seeker_gated = true;
    nav.has_los_rate_meas = false;
    const auto cmd = g.compute(
        nav, make_target(Vector3(1000, 0, 0), Vector3::Zero()), 10);
    EXPECT_EQ(cmd.mode, MissionMode::Coast);
    EXPECT_TRUE(cmd.has_accel_cmd);
    EXPECT_TRUE(cmd.has_angular_accel_cmd);
    EXPECT_TRUE(cmd.accel_cmd_ned.isZero());
    EXPECT_TRUE(cmd.angular_accel_cmd_body.isZero());
}

TEST(Igc, AlternativeRealizationsStayAvailableDuringPreClosureAcquisition) {
    IgcGuidance g;
    const auto cmd = g.compute(
        make_nav(Vector3::Zero(), Vector3(-100, 0, 0)),
        make_target(Vector3(1000, 0, 0), Vector3::Zero()), 10);
    EXPECT_EQ(cmd.mode, MissionMode::Intercept);
    EXPECT_TRUE(cmd.has_accel_cmd);
    EXPECT_TRUE(cmd.has_angular_accel_cmd);
    EXPECT_GT(cmd.accel_cmd_ned.norm(), 0.0);
    EXPECT_TRUE(cmd.angular_accel_cmd_body.isZero());
}

TEST(Igc, AlternativeRealizationsStayAvailableAfterClosestApproach) {
    IgcGuidance g;
    const TargetState target =
        make_target(Vector3(1000, 0, 0), Vector3::Zero());
    // Establish the closure latch, then move past the target while retaining
    // forward velocity. Both equivalent realizations remain explicit zeros,
    // so either compatible controller receives an unambiguous coast command.
    (void)g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)), target, 10);
    const auto cmd = g.compute(
        make_nav(Vector3(1100, 0, 0), Vector3(100, 0, 0)), target, 10);
    EXPECT_EQ(cmd.mode, MissionMode::Coast);
    EXPECT_TRUE(cmd.has_accel_cmd);
    EXPECT_TRUE(cmd.has_angular_accel_cmd);
    EXPECT_TRUE(cmd.accel_cmd_ned.isZero());
    EXPECT_TRUE(cmd.angular_accel_cmd_body.isZero());
}

TEST(Igc, ContractDeclaresControllerSpecificAlternatives) {
    const auto contract = IgcGuidance{}.execution_contract();
    EXPECT_EQ(contract.output_composition,
              jihad::gnc::GuidanceOutputComposition::Alternatives);
    EXPECT_EQ(contract.preferred_output_domain,
              jihad::gnc::GuidanceOutputDomain::AccelerationNed);
}

TEST(Igc, ThreeLoopSelectsAccelerationRealization) {
    using namespace jihad::gnc;
    IgcGuidance guidance;
    ThreeLoopAutopilot controller;
    NavState nav = make_nav(Vector3::Zero(), Vector3(100, 0, 0));
    const GuidanceCmd full = guidance.compute(
        nav, make_target(Vector3(1000, 100, 0), Vector3::Zero()), 10);
    const auto law_contract = guidance.execution_contract();
    const GuidanceOutputDomain selected =
        select_autopilot_guidance_input_domain(
            controller.guidance_input_contract(10), law_contract.output_domain,
            law_contract.output_composition,
            guidance_command_output_domains(full));
    EXPECT_EQ(selected, GuidanceOutputDomain::AccelerationNed);
    const GuidanceCmd command = canonicalize_guidance_command(
        full, law_contract.output_domain, law_contract.output_composition,
        selected);
    EXPECT_TRUE(command.has_accel_cmd);
    EXPECT_FALSE(command.has_angular_accel_cmd);
    const ControlCmd output = controller.compute(nav, command, 10);
    EXPECT_TRUE(output.moment_body.allFinite());
}

TEST(Igc, IndiSelectsAngularAccelerationRealization) {
    using namespace jihad::gnc;
    IgcConfig config;
    config.K_igc = Eigen::MatrixXd::Identity(3, 6);
    IgcGuidance guidance(config);
    IndiAutopilot controller;
    NavState nav = make_nav(Vector3::Zero(), Vector3(100, 0, 0),
                            Vector3(0.0, 0.1, 0.2));
    const GuidanceCmd full = guidance.compute(
        nav, make_target(Vector3(1000, 100, 0), Vector3::Zero()), 10);
    const auto law_contract = guidance.execution_contract();
    const GuidanceOutputDomain selected =
        select_autopilot_guidance_input_domain(
            controller.guidance_input_contract(10), law_contract.output_domain,
            law_contract.output_composition,
            guidance_command_output_domains(full));
    EXPECT_EQ(selected, GuidanceOutputDomain::AngularAccelerationBody);
    const GuidanceCmd command = canonicalize_guidance_command(
        full, law_contract.output_domain, law_contract.output_composition,
        selected);
    EXPECT_FALSE(command.has_accel_cmd);
    EXPECT_TRUE(command.has_angular_accel_cmd);
    const ControlCmd output = controller.compute(nav, command, 10);
    EXPECT_TRUE(output.moment_body.allFinite());
}

TEST(Igc, IncompatibleControllerFailsLoud) {
    using namespace jihad::gnc;
    IgcGuidance guidance;
    const GuidanceCmd full = guidance.compute(
        make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
        make_target(Vector3(1000, 100, 0), Vector3::Zero()), 10);
    const auto law_contract = guidance.execution_contract();
    PassthroughAutopilot incompatible;
    EXPECT_THROW(
        (void)select_autopilot_guidance_input_domain(
            incompatible.guidance_input_contract(10),
            law_contract.output_domain, law_contract.output_composition,
            guidance_command_output_domains(full)),
        std::invalid_argument);
}

// ---------------------------------------------------------------------------
// Fallback PN behaviour when K_igc is empty.
// ---------------------------------------------------------------------------
TEST(Igc, EmptyKigcUsesPnFallback) {
    IgcConfig c; c.N = 4.0;
    IgcGuidance g(c);
    // Crossrange offset → non-zero ω_LOS → command perpendicular to LOS.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 100, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_accel_cmd);
    ASSERT_TRUE(cmd.has_angular_accel_cmd);
    EXPECT_GT(std::abs(cmd.accel_cmd_ned(1)), std::abs(cmd.accel_cmd_ned(0)));
}

TEST(Igc, NavigationGainScalesTheUnclippedPnFallbackExactly) {
    IgcConfig low_cfg;
    low_cfg.N = 2.5;
    low_cfg.accel_cmd_max = 1000.0;
    IgcConfig high_cfg = low_cfg;
    high_cfg.N = 9.5;
    IgcGuidance low(low_cfg);
    IgcGuidance high(high_cfg);
    const auto nav = make_nav(Vector3::Zero(), Vector3(100, 0, 0));
    const auto target = make_target(
        Vector3(1000, 100, 0), Vector3::Zero());

    const auto low_cmd = low.compute(nav, target, 10);
    const auto high_cmd = high.compute(nav, target, 10);

    ASSERT_TRUE(low_cmd.has_accel_cmd_raw);
    ASSERT_TRUE(high_cmd.has_accel_cmd_raw);
    EXPECT_FALSE(low_cmd.accel_cmd_limited);
    EXPECT_FALSE(high_cmd.accel_cmd_limited);
    EXPECT_GT(low_cmd.accel_cmd_raw_ned.norm(), 0.0);
    EXPECT_NEAR(
        high_cmd.accel_cmd_raw_ned.norm() /
            low_cmd.accel_cmd_raw_ned.norm(),
        high_cfg.N / low_cfg.N, 1e-12);
}

// ---------------------------------------------------------------------------
// With K_igc supplied → output = -K · x_aug shape.
// ---------------------------------------------------------------------------
TEST(Igc, KigcProducesAngularAccelCommand) {
    IgcConfig c;
    c.K_igc = Eigen::MatrixXd::Identity(3, 6);
    c.angular_accel_max = 1000;  // raise to avoid saturation
    IgcGuidance g(c);
    // Nav with non-zero body angular rate → state contributes.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0),
                                      Vector3(0, 0.1, 0.2)),
                          make_target(Vector3(1000, 50, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_angular_accel_cmd);
    // Command should be non-trivial (state is non-zero).
    EXPECT_GT(cmd.angular_accel_cmd_body.norm(), 0);
}

// ---------------------------------------------------------------------------
// Zero state vector → zero output (with K_igc).
// ---------------------------------------------------------------------------
TEST(Igc, ZeroStateZeroOutput) {
    IgcConfig c;
    c.K_igc = Eigen::MatrixXd::Identity(3, 6);
    IgcGuidance g(c);
    // Perfect collision: zero LOS rate, zero crossrange, zero body rate.
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
                          make_target(Vector3(1000, 0, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_angular_accel_cmd);
    EXPECT_LT(cmd.angular_accel_cmd_body.norm(), 1e-6);
}

// ---------------------------------------------------------------------------
// Saturation enforces angular_accel_max.
// ---------------------------------------------------------------------------
TEST(Igc, AngularAccelSaturation) {
    IgcConfig c;
    c.K_igc = Eigen::MatrixXd::Identity(3, 6) * 1000;
    c.angular_accel_max = 5;
    IgcGuidance g(c);
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0),
                                      Vector3(1, 1, 1)),
                          make_target(Vector3(1000, 200, 0), Vector3::Zero()),
                          10);
    ASSERT_TRUE(cmd.has_angular_accel_cmd);
    ASSERT_TRUE(cmd.has_angular_accel_cmd_raw);
    EXPECT_TRUE(cmd.angular_accel_cmd_limited);
    EXPECT_GT(cmd.angular_accel_cmd_raw_body.norm(),
              cmd.angular_accel_cmd_body.norm());
    EXPECT_LE(cmd.angular_accel_cmd_body.norm(), 5.0 + 1e-9);
    const auto diagnostics = g.diagnostics_snapshot();
    EXPECT_TRUE(diagnostics.has_igc_diagnostics);
    EXPECT_TRUE(diagnostics.igc_predicted_miss_ned.allFinite());
}

// ---------------------------------------------------------------------------
// Reset clears state.
// ---------------------------------------------------------------------------
TEST(Igc, ResetClearsState) {
    IgcGuidance g;
    g.compute(make_nav(Vector3::Zero(), Vector3(100, 0, 0)),
              make_target(Vector3(1000, 50, 0), Vector3::Zero()), 10);
    EXPECT_GT(g.last_x_aug().norm(), 0);
    g.reset();
    EXPECT_LT(g.last_x_aug().norm(), 1e-12);
}
