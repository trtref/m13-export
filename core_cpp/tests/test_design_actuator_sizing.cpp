/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_design_actuator_sizing.cpp — Sprint 3 GAPS §4 closure tests.

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/design/actuator_sizing.hpp"

using namespace jihad::design;

// ─── Helpers ────────────────────────────────────────────────────────────────

/// XQ-BLS8145C-equivalent — a "pass" actuator for typical tactical demands.
static ActuatorCapability make_xq_bls() {
    ActuatorCapability c;
    c.id              = "xq-bls8145c";
    c.torque_max_Nm   = 4.2;
    c.rate_max_dps    = 492.0;
    c.delta_max_deg   = 20.0;
    c.model_order     = 2;
    c.tau_servo_s     = 0.0314;
    c.wn_rad_s        = 73.2;
    return c;
}

/// Tiny educational servo — first-order, low torque/rate. Useful for
/// intentional fail-cases.
static ActuatorCapability make_tiny_servo() {
    ActuatorCapability c;
    c.id              = "small-electric-servo";
    c.torque_max_Nm   = 1.0;
    c.rate_max_dps    = 270.0;
    c.delta_max_deg   = 20.0;
    c.model_order     = 1;
    c.tau_servo_s     = 0.015;
    c.wn_rad_s        = 0.0;  // unused for first-order
    return c;
}

// ─── §4.1 Required torque ───────────────────────────────────────────────────

TEST(ActuatorSizingTorque, MatchesSafetyFactorTimesHinge) {
    EXPECT_NEAR(required_actuator_torque_Nm(2.0, 1.5), 3.0, 1e-12);
    EXPECT_NEAR(required_actuator_torque_Nm(2.0, 2.0), 4.0, 1e-12);
}

TEST(ActuatorSizingTorque, AppliesAbsoluteValue) {
    // Hinge moment can be negative when the trim deflection is negative.
    EXPECT_NEAR(required_actuator_torque_Nm(-2.5, 1.5), 3.75, 1e-12);
}

TEST(ActuatorSizingTorque, FallsBackToDefaultSafetyFactor) {
    const double a = required_actuator_torque_Nm(2.0, 0.0);
    const double b = required_actuator_torque_Nm(2.0, DEFAULT_TORQUE_SAFETY_FACTOR);
    EXPECT_NEAR(a, b, 1e-12);
    EXPECT_NEAR(a, 2.0 * DEFAULT_TORQUE_SAFETY_FACTOR, 1e-12);
}

TEST(ActuatorSizingTorque, ZeroHingeReturnsZero) {
    EXPECT_EQ(required_actuator_torque_Nm(0.0, 1.5), 0.0);
}

// ─── §4.2 Required bandwidth + rate ─────────────────────────────────────────

TEST(ActuatorSizingBandwidth, FivePiPerHzScaling) {
    // ω = 5 · 2π · 5 Hz = 50π rad/s ≈ 157.0796
    const double w = required_actuator_bandwidth_rad_s(5.0, 5.0);
    EXPECT_NEAR(w, 50.0 * M_PI, 1e-9);
}

TEST(ActuatorSizingBandwidth, FallsBackToDefaultRatio) {
    const double a = required_actuator_bandwidth_rad_s(5.0, 0.0);
    const double b = required_actuator_bandwidth_rad_s(5.0, DEFAULT_BANDWIDTH_RATIO);
    EXPECT_NEAR(a, b, 1e-12);
}

TEST(ActuatorSizingBandwidth, ZeroControlBwReturnsZero) {
    EXPECT_EQ(required_actuator_bandwidth_rad_s(0.0, 5.0), 0.0);
}

TEST(ActuatorSizingRate, MatchesDeltaTimesOmega) {
    // ω_act = 50π rad/s, δ = 20° → rate = 1000π deg/s ≈ 3141.59
    const double w_act = required_actuator_bandwidth_rad_s(5.0, 5.0);
    const double rate = required_actuator_rate_dps(20.0, w_act);
    EXPECT_NEAR(rate, 20.0 * 50.0 * M_PI, 1e-6);
}

TEST(ActuatorSizingRate, ZeroDeltaReturnsZero) {
    EXPECT_EQ(required_actuator_rate_dps(0.0, 100.0), 0.0);
    EXPECT_EQ(required_actuator_rate_dps(20.0, 0.0), 0.0);
}

// ─── Bandwidth resolution from dynamics order ──────────────────────────────

TEST(ActuatorSizingBandwidth, FirstOrderFromTau) {
    // BW = 1/(2π·τ). τ=0.015 → BW ≈ 10.61 Hz
    const double bw = actuator_bandwidth_hz(1, 0.015, 0.0);
    EXPECT_NEAR(bw, 1.0 / (TWO_PI * 0.015), 1e-9);
}

TEST(ActuatorSizingBandwidth, SecondOrderFromOmegaN) {
    // BW = ω_n/(2π). ω_n=73.2 → BW ≈ 11.65 Hz
    const double bw = actuator_bandwidth_hz(2, 0.0, 73.2);
    EXPECT_NEAR(bw, 73.2 / TWO_PI, 1e-9);
}

TEST(ActuatorSizingBandwidth, ZeroDynamicsReturnsZero) {
    EXPECT_EQ(actuator_bandwidth_hz(1, 0.0, 0.0), 0.0);
    EXPECT_EQ(actuator_bandwidth_hz(2, 0.0, 0.0), 0.0);
}

TEST(ActuatorSizingBandwidth, UnknownOrderFallsBackToFirstOrder) {
    // model_order=99 must NOT crash; fall back to first-order using τ.
    const double bw = actuator_bandwidth_hz(99, 0.015, 73.2);
    EXPECT_NEAR(bw, 1.0 / (TWO_PI * 0.015), 1e-9);
}

// ─── Top-level evaluator — Pass / Warn / Fail ──────────────────────────────

TEST(ActuatorSizingFull, PassOnNominalDemand) {
    // Hinge ~1 N·m → required ~1.5 N·m. XQ has 4.2 N·m → ~180% margin → PASS.
    // BW_ctrl=2 Hz → required_bw=10 Hz, XQ=11.65 Hz → 16.5% margin → WARN (< 20%).
    // Rate: 20° × 2π × 10 Hz = 1257 dps > 492 → FAIL.
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm     = 1.0;
    opts.control_bandwidth_hz = 2.0;
    const auto r = evaluate_actuator_match(make_xq_bls(), opts);

    EXPECT_EQ(r.torque_verdict,    ActuatorMatchVerdict::Pass);
    EXPECT_EQ(r.rate_verdict,      ActuatorMatchVerdict::Fail);
    EXPECT_EQ(r.bandwidth_verdict, ActuatorMatchVerdict::Warn);
    EXPECT_NEAR(r.required_torque_Nm, 1.5, 1e-12);
    EXPECT_GT(r.torque_margin, 1.0);
}

TEST(ActuatorSizingFull, FailOnTorqueShortage) {
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 5.0;       // requires 7.5 N·m
    opts.control_bandwidth_hz = 1.0;
    const auto r = evaluate_actuator_match(make_xq_bls(), opts);  // 4.2 N·m
    EXPECT_EQ(r.torque_verdict, ActuatorMatchVerdict::Fail);
    EXPECT_TRUE(r.torque_undersized);
    EXPECT_EQ(r.overall_verdict, ActuatorMatchVerdict::Fail);
}

TEST(ActuatorSizingFull, WarnInThinMargin) {
    // Torque margin 10% only — should land in WARN band.
    // SF=1.5 → required = SF·hinge. cap=4.2 N·m → required = 4.2/1.10 = 3.818
    // → hinge = 3.818/1.5 = 2.545
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 2.545;
    opts.control_bandwidth_hz = 0.5;  // keep rate/bw demands low
    const auto r = evaluate_actuator_match(make_xq_bls(), opts);
    EXPECT_EQ(r.torque_verdict, ActuatorMatchVerdict::Warn);
    EXPECT_GE(r.torque_margin, 0.0);
    EXPECT_LT(r.torque_margin, 0.20);
}

TEST(ActuatorSizingFull, FailOnTinyServoForRealisticDemand) {
    // Tiny servo on a 4 N·m hinge — undersized everywhere.
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 4.0;
    opts.control_bandwidth_hz = 5.0;
    const auto r = evaluate_actuator_match(make_tiny_servo(), opts);  // 1 N·m, BW≈10.6Hz
    EXPECT_EQ(r.torque_verdict, ActuatorMatchVerdict::Fail);
    EXPECT_TRUE(r.torque_undersized);
    EXPECT_EQ(r.overall_verdict, ActuatorMatchVerdict::Fail);
}

TEST(ActuatorSizingFull, NotEvaluatedWhenInputsIncomplete) {
    ActuatorCapability empty{};
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 2.0;
    const auto r = evaluate_actuator_match(empty, opts);
    EXPECT_EQ(r.torque_verdict,    ActuatorMatchVerdict::NotEvaluated);
    EXPECT_EQ(r.rate_verdict,      ActuatorMatchVerdict::NotEvaluated);
    EXPECT_EQ(r.bandwidth_verdict, ActuatorMatchVerdict::NotEvaluated);
    EXPECT_EQ(r.overall_verdict,   ActuatorMatchVerdict::NotEvaluated);
    EXPECT_FALSE(r.torque_undersized);
}

TEST(ActuatorSizingFull, OverallIsWorstOfThree) {
    // Torque PASS, BW PASS, but rate FAIL → overall must be FAIL.
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 0.5;        // torque PASS (1.5 ≪ 4.2)
    opts.control_bandwidth_hz = 1.5;   // BW required ≈ 7.5 Hz, actuator ≈ 11.65 ⇒ PASS
                                       // rate required = 20° · 5·2π·1.5 ≈ 942 dps > 492 ⇒ FAIL
    const auto r = evaluate_actuator_match(make_xq_bls(), opts);
    EXPECT_EQ(r.torque_verdict,    ActuatorMatchVerdict::Pass);
    EXPECT_EQ(r.rate_verdict,      ActuatorMatchVerdict::Fail);
    EXPECT_EQ(r.bandwidth_verdict, ActuatorMatchVerdict::Pass);
    EXPECT_EQ(r.overall_verdict,   ActuatorMatchVerdict::Fail);
}

TEST(ActuatorSizingFull, MarginIsCapacityOverRequiredMinusOne) {
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 1.0;
    opts.control_bandwidth_hz = 0.5;
    const auto r = evaluate_actuator_match(make_xq_bls(), opts);
    // required torque = 1.5 N·m, capability 4.2 → margin = 4.2/1.5 - 1 = 1.8
    EXPECT_NEAR(r.torque_margin, 4.2 / 1.5 - 1.0, 1e-12);
}

TEST(ActuatorSizingFull, RequiredBandwidthIsRatioTimesControl) {
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 1.0;
    opts.control_bandwidth_hz = 3.0;
    opts.bandwidth_ratio = 5.0;
    const auto r = evaluate_actuator_match(make_xq_bls(), opts);
    EXPECT_NEAR(r.required_bandwidth_hz, 5.0 * 3.0, 1e-9);
}

TEST(ActuatorSizingFull, DegenerateHingeReturnsNotEvaluatedForTorque) {
    ActuatorSizingOptions opts{};
    opts.hinge_moment_Nm = 0.0;
    opts.control_bandwidth_hz = 2.0;
    const auto r = evaluate_actuator_match(make_xq_bls(), opts);
    EXPECT_EQ(r.torque_verdict, ActuatorMatchVerdict::NotEvaluated);
    // Rate + BW have valid inputs and should still be evaluated.
    EXPECT_NE(r.rate_verdict,      ActuatorMatchVerdict::NotEvaluated);
    EXPECT_NE(r.bandwidth_verdict, ActuatorMatchVerdict::NotEvaluated);
}

TEST(ActuatorSizingFull, LabelsAreStable) {
    EXPECT_STREQ(verdict_label(ActuatorMatchVerdict::Pass),         "pass");
    EXPECT_STREQ(verdict_label(ActuatorMatchVerdict::Warn),         "warn");
    EXPECT_STREQ(verdict_label(ActuatorMatchVerdict::Fail),         "fail");
    EXPECT_STREQ(verdict_label(ActuatorMatchVerdict::NotEvaluated), "not_evaluated");
}
