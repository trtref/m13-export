// SPDX-License-Identifier: Apache-2.0
//
// test_pn_biased_guidance.cpp — J-M130-FIX3 unit tests for PnBiasedGuidance,
// the biased proportional-navigation + impact-angle law that mirrors M130's
// `pn2` (docs/M130_CRUISE_GAP_REPORT.md §3 fix #3).
//
// The behavioural contract this pins:
//   1. First call seeds the bias reference Bref from the authority-entry
//      geometry (Bref = (1−N)·γ_f − γ + N·λ), using the full authored angle.
//   2. The Bref bias lofts the round: early in flight, against a level target
//      ahead, the vertical accel command exceeds 1g upward (the range-extension
//      mechanism ImpactAngleGuidance's terminal-only form lacks).
//   3. Rule #99 input-influence: a steeper commanded impact angle produces a
//      stronger early loft (monotonic in |impact_angle_deg|).
//   4. The bias integrator drains toward Bref over time (decays into pure PN).
//   5. No target ⇒ Standby. Close range ⇒ Terminal + zero accel (hand-off).
//   6. Rule #12 IEEE-754: a non-finite nav state yields a safe Standby, never a
//      poisoned command.
//   7. Rule #20 determinism: same inputs → bit-identical outputs across two
//      freshly-constructed laws; reset() clears all integrator state.
//   8. name() reports "pn-biased".
//   9. Rule #32: a corrupted config is sanitised in the constructor.
//  10. Seeker LOS-rate measurements drive the planar PN term; a blind seeker
//      coasts, while the seeker-off truth path remains unchanged.
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <optional>

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace {

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::PnBiasedConfig;
using jihad::gnc::PnBiasedGuidance;
using jihad::gnc::TargetState;

NavState make_nav(const Vector3& pos, const Vector3& vel, Scalar t_s = 0.0) {
    NavState n;
    n.t = t_s;
    n.pos_ned = pos;
    n.vel_ned = vel;
    n.quat = Vector4(1, 0, 0, 0);
    n.alt = -pos(2);
    return n;
}

TargetState make_target(const Vector3& pos, const Vector3& vel = Vector3::Zero()) {
    TargetState t;
    t.has_pos_ned_launch = true;
    t.pos_ned_launch = pos;
    t.vel_ned = vel;
    return t;
}

// Vertical accel command in NED down-positive; negative = upward (loft).
Scalar vertical_accel(const GuidanceCmd& c) { return c.accel_cmd_ned(2); }

}  // namespace

// ---------------------------------------------------------------------------
// 1. First call seeds a non-zero bias reference for a lofted shot.
// ---------------------------------------------------------------------------
TEST(PnBiased, FirstCallSeedsBiasReference) {
    PnBiasedConfig cfg;
    cfg.impact_angle_deg = -60.0;
    PnBiasedGuidance law(cfg);
    // Level flight, target far ahead at the same altitude.
    const NavState nav = make_nav(Vector3(0, 0, -500), Vector3(250, 0, 0), 0.5);
    const TargetState tgt = make_target(Vector3(5000, 0, -500));
    law.compute(nav, tgt, /*flight_phase=*/1);
    constexpr Scalar kPi = 3.14159265358979323846;
    EXPECT_NEAR(law.bref(), Scalar{2.0} * kPi / Scalar{3.0}, 1e-12)
        << "Bref must use the full -60 degree terminal angle: "
           "(1-3)*(-60deg)=+120deg";
    // b1 is zero on the initialisation tick (M130 pn2 convention).
    EXPECT_DOUBLE_EQ(law.bias_integral(), 0.0);
}

// ---------------------------------------------------------------------------
// 2. The Bref bias lofts the round: early vertical accel exceeds 1g upward.
// ---------------------------------------------------------------------------
TEST(PnBiased, BiasLoftsEarlyFlight) {
    PnBiasedConfig cfg;
    cfg.impact_angle_deg = -60.0;
    PnBiasedGuidance law(cfg);
    const TargetState tgt = make_target(Vector3(5000, 0, -500));
    const NavState n0 = make_nav(Vector3(0, 0, -500), Vector3(250, 0, 0), 0.5);
    law.compute(n0, tgt, 1);
    const NavState n1 = make_nav(Vector3(125, 0, -500), Vector3(250, 0, 0), 1.0);
    const GuidanceCmd c = law.compute(n1, tgt, 1);
    ASSERT_TRUE(c.has_accel_cmd);
    EXPECT_LT(vertical_accel(c), -9.80665)
        << "the Bref bias must loft the round above 1g early in flight";
    ASSERT_TRUE(c.has_quat_cmd);
}

// ---------------------------------------------------------------------------
// 3. Rule #99 — steeper commanded impact angle ⇒ stronger early loft.
// ---------------------------------------------------------------------------
TEST(PnBiased, SteeperImpactAngleLoftsMore) {
    auto loft_for = [](Scalar impact_deg) {
        PnBiasedConfig cfg;
        cfg.impact_angle_deg = impact_deg;
        PnBiasedGuidance law(cfg);
        const TargetState tgt = make_target(Vector3(5000, 0, -500));
        const NavState n0 = make_nav(Vector3(0, 0, -500), Vector3(250, 0, 0), 0.5);
        law.compute(n0, tgt, 1);
        const NavState n1 =
            make_nav(Vector3(125, 0, -500), Vector3(250, 0, 0), 1.0);
        return -vertical_accel(law.compute(n1, tgt, 1));  // upward magnitude
    };
    const Scalar shallow = loft_for(-10.0);
    const Scalar steep = loft_for(-70.0);
    EXPECT_GT(steep, shallow)
        << "a steeper terminal impact angle must loft harder from launch";
}

// ---------------------------------------------------------------------------
// 4. The bias integrator drains toward Bref (decays into pure PN).
// ---------------------------------------------------------------------------
TEST(PnBiased, BiasIntegratorDrainsTowardReference) {
    PnBiasedConfig cfg;
    cfg.impact_angle_deg = -60.0;
    cfg.tau_bias_s = 5.0;
    PnBiasedGuidance law(cfg);
    const TargetState tgt = make_target(Vector3(8000, 0, -500));
    Scalar prev_gap = std::numeric_limits<Scalar>::infinity();
    for (int k = 0; k < 20; ++k) {
        const Scalar t = 0.5 + 0.1 * k;
        const NavState nav =
            make_nav(Vector3(250.0 * t, 0, -500), Vector3(250, 0, 0), t);
        law.compute(nav, tgt, 1);
        if (k >= 2) {
            const Scalar gap = std::abs(law.bref() - law.bias_integral());
            EXPECT_LE(gap, prev_gap + 1e-9)
                << "the bias integral must close on Bref, not diverge";
            prev_gap = gap;
        }
    }
    EXPECT_GT(std::abs(law.bias_integral()), 0.0)
        << "the integrator must accumulate after the first tick";
}

// ---------------------------------------------------------------------------
// 4b. Rule #99 — tau is a time constant: smaller drains the same Bref faster.
// ---------------------------------------------------------------------------
TEST(PnBiased, TauBiasControlsDecayRateInTheDeclaredDirection) {
    auto remaining_gap = [](Scalar tau_s) {
        PnBiasedConfig cfg;
        cfg.impact_angle_deg = -60.0;
        cfg.tau_bias_s = tau_s;
        PnBiasedGuidance law(cfg);
        const TargetState tgt = make_target(Vector3(50000, 0, -500));
        for (int k = 0; k <= 150; ++k) {
            const Scalar t = Scalar{0.1} * static_cast<Scalar>(k);
            law.compute(make_nav(Vector3(250.0 * t, 0, -500),
                                 Vector3(250, 0, 0), t),
                        tgt, 1);
        }
        return std::abs(law.bref() - law.bias_integral());
    };

    const Scalar fast_gap = remaining_gap(3.0);
    const Scalar slow_gap = remaining_gap(50.0);
    EXPECT_LT(fast_gap, slow_gap)
        << "tau=3 s must converge closer to Bref than tau=50 s at t=15 s";
    EXPECT_LT(fast_gap, Scalar{0.02} * slow_gap)
        << "the fast time constant must leave less than 2% of the gap left "
           "by the slow time constant";
    EXPECT_GT(slow_gap, Scalar{1.0});
}

TEST(PnBiased, LifecycleStartsAtAuthoritySegmentEntry) {
    const auto contract = PnBiasedGuidance().execution_contract();
    EXPECT_EQ(contract.reference_epoch,
              jihad::gnc::GuidanceReferenceEpoch::SegmentEntry);
    EXPECT_EQ(contract.preactivation,
              jihad::gnc::GuidancePreactivationPolicy::None);
    EXPECT_EQ(contract.reset_policy,
              jihad::gnc::GuidanceResetPolicy::SegmentEntry);
}

// ---------------------------------------------------------------------------
// 5a. No target ⇒ Standby.
// ---------------------------------------------------------------------------
TEST(PnBiased, NoTargetReturnsStandby) {
    PnBiasedGuidance law;
    const NavState nav = make_nav(Vector3(0, 0, -500), Vector3(250, 0, 0), 0.5);
    const GuidanceCmd c = law.compute(nav, std::nullopt, 1);
    EXPECT_EQ(c.mode, MissionMode::Standby);
    EXPECT_FALSE(c.has_accel_cmd);
}

// ---------------------------------------------------------------------------
// 5b. Close range ⇒ Terminal + zero accel (hand-off).
// ---------------------------------------------------------------------------
TEST(PnBiased, CloseRangeHandsOff) {
    PnBiasedConfig cfg;
    cfg.accept_radius_m = 5.0;
    PnBiasedGuidance law(cfg);
    const TargetState tgt = make_target(Vector3(1000, 0, -500));
    const NavState nav = make_nav(Vector3(998, 0, -500), Vector3(300, 0, 0), 1.0);
    const GuidanceCmd c = law.compute(nav, tgt, 11);
    EXPECT_EQ(c.mode, MissionMode::Terminal);
    ASSERT_TRUE(c.has_accel_cmd);
    EXPECT_LT(c.accel_cmd_ned.norm(), 1e-9);
}

// ---------------------------------------------------------------------------
// 6. Rule #12 — non-finite nav state ⇒ safe Standby.
// ---------------------------------------------------------------------------
TEST(PnBiased, NonFiniteNavStandsBySafely) {
    PnBiasedGuidance law;
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const TargetState tgt = make_target(Vector3(5000, 0, -500));
    const NavState nav = make_nav(Vector3(nan, 0, -500), Vector3(250, 0, 0), 0.5);
    const GuidanceCmd c = law.compute(nav, tgt, 1);
    EXPECT_EQ(c.mode, MissionMode::Standby);
    EXPECT_FALSE(c.has_accel_cmd);
    EXPECT_FALSE(c.has_quat_cmd);
}

// ---------------------------------------------------------------------------
// 7a. Rule #20 — deterministic across two freshly-constructed laws.
// ---------------------------------------------------------------------------
TEST(PnBiased, DeterministicAcrossInstances) {
    PnBiasedConfig cfg;
    cfg.impact_angle_deg = -45.0;
    const TargetState tgt = make_target(Vector3(6000, 200, -800));
    auto run = [&]() {
        PnBiasedGuidance law(cfg);
        GuidanceCmd last;
        for (int k = 0; k < 5; ++k) {
            const Scalar t = 0.5 + 0.1 * k;
            const NavState nav =
                make_nav(Vector3(250.0 * t, 10.0 * t, -800), Vector3(250, 10, 0), t);
            last = law.compute(nav, tgt, 1);
        }
        return last;
    };
    const GuidanceCmd a = run();
    const GuidanceCmd b = run();
    ASSERT_TRUE(a.has_accel_cmd && b.has_accel_cmd);
    EXPECT_EQ(a.accel_cmd_ned(0), b.accel_cmd_ned(0));
    EXPECT_EQ(a.accel_cmd_ned(1), b.accel_cmd_ned(1));
    EXPECT_EQ(a.accel_cmd_ned(2), b.accel_cmd_ned(2));
}

// ---------------------------------------------------------------------------
// 7b. reset() clears the integrator state.
// ---------------------------------------------------------------------------
TEST(PnBiased, ResetClearsState) {
    PnBiasedGuidance law;
    const TargetState tgt = make_target(Vector3(5000, 0, -500));
    for (int k = 0; k < 5; ++k) {
        const Scalar t = 0.5 + 0.1 * k;
        law.compute(make_nav(Vector3(250.0 * t, 0, -500), Vector3(250, 0, 0), t),
                    tgt, 1);
    }
    EXPECT_NE(law.bias_integral(), 0.0);
    law.reset();
    EXPECT_DOUBLE_EQ(law.bref(), 0.0);
    EXPECT_DOUBLE_EQ(law.bias_integral(), 0.0);
}

// ---------------------------------------------------------------------------
// 8. name() reports "pn-biased".
// ---------------------------------------------------------------------------
TEST(PnBiased, NameIsPnBiased) {
    PnBiasedGuidance law;
    EXPECT_STREQ(law.name(), "pn-biased");
}

// ---------------------------------------------------------------------------
// 9. Rule #32 — a corrupted config is sanitised in the constructor.
// ---------------------------------------------------------------------------
TEST(PnBiased, CorruptConfigSanitised) {
    PnBiasedConfig cfg;
    cfg.N = -5.0;                                              // invalid
    cfg.tau_bias_s = 0.0;                                      // invalid
    cfg.gravity_magnitude = std::numeric_limits<Scalar>::quiet_NaN();
    PnBiasedGuidance law(cfg);
    EXPECT_GE(law.config().N, 1.0);
    EXPECT_GT(law.config().tau_bias_s, 0.0);
    EXPECT_TRUE(std::isfinite(law.config().gravity_magnitude));
    // And a normal call still produces a finite command.
    const TargetState tgt = make_target(Vector3(5000, 0, -500));
    const NavState nav = make_nav(Vector3(0, 0, -500), Vector3(250, 0, 0), 0.5);
    const GuidanceCmd c = law.compute(nav, tgt, 1);
    if (c.has_accel_cmd) EXPECT_TRUE(c.accel_cmd_ned.allFinite());
}

// ---------------------------------------------------------------------------
// 10. Seeker LOS wiring: measured elevation rate, blind-seeker coast, and
//     legacy truth geometry when no seeker is configured.
// ---------------------------------------------------------------------------
TEST(PnBiased, ConsumesMeasuredLosRateAndCoastsWhenBlind) {
    const TargetState tgt = make_target(Vector3(1000, 100, -100));
    const NavState nav = make_nav(Vector3::Zero(), Vector3(250, 0, 0), 0.5);

    PnBiasedGuidance truth_law;
    const GuidanceCmd truth = truth_law.compute(nav, tgt, 1);
    ASSERT_TRUE(truth.has_accel_cmd);

    NavState measured_nav = nav;
    measured_nav.has_los_rate_meas = true;
    // Current LOS horizontal normal is (-0.1, 0.995, 0), so this produces a
    // deliberately different measured elevation rate in the planar law.
    measured_nav.los_rate_meas_ned = Vector3(0.0, 0.05, 0.0);
    PnBiasedGuidance measured_law;
    const GuidanceCmd measured = measured_law.compute(measured_nav, tgt, 1);
    ASSERT_TRUE(measured.has_accel_cmd);
    EXPECT_GT((Vector3(measured.accel_cmd_ned) -
               Vector3(truth.accel_cmd_ned)).norm(), 1.0);

    NavState blind_nav = nav;
    blind_nav.seeker_gated = true;
    PnBiasedGuidance blind_law;
    const GuidanceCmd blind = blind_law.compute(blind_nav, tgt, 1);
    EXPECT_EQ(blind.mode, MissionMode::Coast);
    ASSERT_TRUE(blind.has_accel_cmd);
    EXPECT_EQ(blind.accel_cmd_ned, Vector3::Zero());
}
