// SPDX-License-Identifier: Apache-2.0
// test_binomial_homing_engagement.cpp — forward fifth-order binomial homing
// engagement with the nonlinear / parasitic effects: acceleration saturation,
// radome refraction + turning-rate time constant, and practical evasive
// maneuvers.
//
// Anchored to the published preliminary-design numbers (Rule #19 external
// anchor — the reference's own figures + worked examples, cited in the .hpp):
//
//   * Saturation (N'=3, T=0.5 s, t_F=2.5 s ⇒ t_F/T=5, 4 g target): the miss
//     grows from the ~12 (linear, unlimited) value to 18.9 / 31.1 / 58.1 / 112
//     as the acceleration limit tightens to 20 / 16 / 12 / 8 g.
//   * Radome + turning-rate T_a (N'=3, T=0.5 s, R=-0.01): T_a=0 ≈ no-parasitic
//     (small, decaying miss); T_a=10 s ⇒ the parasitic loop is UNSTABLE (the
//     |miss| envelope grows with flight time).
//   * Turning-rate time constant of an exoatmospheric TVC interceptor
//     (V_M=20000 ft/s, T/W=57.3): T_a = W·V_M/(T·g) ≈ 10.8 s; the aerodynamic
//     form α/γ̇ (5° AoA at 5 g) gives the same value.
//   * Vertical-S evasion induces more miss than the barrel roll (it is always
//     at maximum acceleration), approaching the optimal 82.8 coefficient.
//
// @req SR-DSN-HOMING-ENGAGE-001 SR-DSN-HOMING-ENGAGE-002 SR-DSN-HOMING-ENGAGE-003
// @req SR-DSN-HOMING-ENGAGE-004 Rule #19 Rule #20

#include <gtest/gtest.h>

#include <cmath>
#include <vector>

#include "jihad/design/binomial_homing_engagement.hpp"

using namespace jihad;
using namespace jihad::design;

namespace {

constexpr Scalar kPi = 3.14159265358979323846;

// Saturated miss at the worked example point (N'=3, T=0.5, t_F=2.5, 4 g target).
Scalar saturated_example_miss(Scalar accel_limit_g) {
    EngagementConfig c;
    c.nav_ratio = 3;
    c.tau_s = 0.5;
    c.maneuver.kind = ManeuverKind::Step;
    c.maneuver.amplitude_g = 4.0;  // 4 g target maneuver
    c.accel_limit_g = accel_limit_g;
    return std::abs(engagement_miss(2.5, c));
}

}  // namespace

// ── Acceleration saturation curve (Fig 6.16 worked example) ─────────────────
TEST(BinomialHomingEngagement, SaturationMissMatchesPublishedTable) {
    EXPECT_NEAR(saturated_example_miss(0.0), 12.0, 0.20 * 12.0);   // unlimited (linear)
    EXPECT_NEAR(saturated_example_miss(20.0), 18.9, 0.05 * 18.9);
    EXPECT_NEAR(saturated_example_miss(16.0), 31.1, 0.05 * 31.1);
    EXPECT_NEAR(saturated_example_miss(12.0), 58.1, 0.05 * 58.1);
    EXPECT_NEAR(saturated_example_miss(8.0), 112.0, 0.05 * 112.0);
}

// Tighter acceleration limit ⇒ strictly larger miss (saturation hurts).
TEST(BinomialHomingEngagement, TighterAccelLimitIncreasesMiss) {
    const Scalar m_unlimited = saturated_example_miss(0.0);
    const Scalar m20 = saturated_example_miss(20.0);
    const Scalar m16 = saturated_example_miss(16.0);
    const Scalar m12 = saturated_example_miss(12.0);
    const Scalar m8 = saturated_example_miss(8.0);
    EXPECT_GT(m20, m_unlimited);
    EXPECT_GT(m16, m20);
    EXPECT_GT(m12, m16);
    EXPECT_GT(m8, m12);
}

// ── Radome + turning-rate parasitic stability (Fig 6.22) ────────────────────
TEST(BinomialHomingEngagement, ZeroTurningRateRadomeMissDecays) {
    EngagementConfig c;
    c.nav_ratio = 3;
    c.tau_s = 0.5;
    c.radome_slope = -0.01;
    c.turning_rate_tau_s = 0.0;  // no parasitic body rate
    // Stable: the miss is small and decays as the flight time grows.
    EXPECT_LT(std::abs(engagement_miss(10.0, c)), std::abs(engagement_miss(1.0, c)));
    EXPECT_LT(std::abs(engagement_miss(10.0, c)), 2.0);
}

TEST(BinomialHomingEngagement, LargeTurningRateRadomeLoopIsUnstable) {
    EngagementConfig c;
    c.nav_ratio = 3;
    c.tau_s = 0.5;
    c.radome_slope = -0.01;
    c.turning_rate_tau_s = 10.0;  // large T_a ⇒ destabilizing parasitic loop
    // Unstable: the |miss| envelope GROWS with flight time.
    const Scalar early = std::abs(engagement_miss(2.0, c));
    const Scalar late = std::abs(engagement_miss(10.0, c));
    EXPECT_GT(late, early);
    EXPECT_GT(late, 12.0);  // far above the ~0 stable miss
    // And far worse than the zero-T_a case at the same long flight time.
    EngagementConfig stable = c;
    stable.turning_rate_tau_s = 0.0;
    EXPECT_GT(late, 5.0 * std::abs(engagement_miss(10.0, stable)));
}

// ── Turning-rate time constant: aerodynamic & thrust-vector forms agree ─────
TEST(BinomialHomingEngagement, TurningRateTimeConstantTvcMatchesExample) {
    // V_M = 20000 ft/s, T/W = 57.3 (weight=1, thrust=57.3), g = 32.2 ft/s².
    const Scalar ta = turning_rate_time_constant_tvc(1.0, 20000.0, 57.3, 32.2);
    EXPECT_NEAR(ta, 10.8, 0.2);
}

TEST(BinomialHomingEngagement, TurningRateAeroAndTvcAgree) {
    // Aerodynamic form: 5° AoA producing 5 g at V_M = 20000 ⇒ γ̇ = 5·g/V_M.
    const Scalar alpha = 5.0 * kPi / 180.0;
    const Scalar gamma_dot = 5.0 * 32.2 / 20000.0;
    const Scalar ta_aero = turning_rate_time_constant_aero(alpha, gamma_dot);
    const Scalar ta_tvc = turning_rate_time_constant_tvc(1.0, 20000.0, 57.3, 32.2);
    EXPECT_NEAR(ta_aero, 10.8, 0.3);
    EXPECT_NEAR(ta_aero, ta_tvc, 0.2);
}

// ── Practical evasive maneuvers: Vertical-S ≥ barrel-roll, near optimal ──────
TEST(BinomialHomingEngagement, VerticalSInducesMoreMissThanBarrelRoll) {
    auto peak_miss = [](ManeuverKind kind) {
        Scalar peak = 0.0;
        for (Scalar tf = 0.3; tf <= 10.0; tf += 0.1) {
            EngagementConfig c;
            c.nav_ratio = 3;
            c.tau_s = 0.5;
            c.maneuver.kind = kind;
            c.maneuver.amplitude_g = 4.0;
            c.maneuver.frequency_rad_s = 1.0;
            peak = std::max(peak, std::abs(engagement_miss(tf, c)));
        }
        return peak;
    };
    const Scalar vs = peak_miss(ManeuverKind::VerticalS);
    const Scalar br = peak_miss(ManeuverKind::BarrelRoll);
    EXPECT_GT(vs, br);
    // Vertical-S peak approaches the optimal 82.8 coefficient (always max-g).
    EXPECT_GT(vs, 70.0);
    EXPECT_LT(vs, 95.0);
}

// ── Determinism (Rule #20) + adversarial config (Rule #12) ──────────────────
TEST(BinomialHomingEngagement, DeterministicAcrossRuns) {
    EngagementConfig c;
    c.nav_ratio = 4;
    c.maneuver.amplitude_g = 3.0;
    EXPECT_EQ(engagement_miss(3.0, c), engagement_miss(3.0, c));
}

TEST(BinomialHomingEngagement, RejectsNonPositiveConfig) {
    EngagementConfig c;
    c.tau_s = 0.0;
    EXPECT_TRUE(std::isnan(engagement_miss(2.0, c)));
    c.tau_s = 0.5;
    EXPECT_TRUE(std::isnan(engagement_miss(0.0, c)));  // zero flight time
    EXPECT_TRUE(std::isnan(turning_rate_time_constant_tvc(1.0, 100.0, 0.0, 32.2)));
    EXPECT_TRUE(std::isnan(turning_rate_time_constant_aero(0.1, 0.0)));
}

// ── dt-halving convergence (Rule #34 convergence_test) — GAP #4 closure ──────
TEST(BinomialHomingEngagement, SaturationMissConvergesWithStepHalving) {
    // The saturated worked-example miss (12-g limit) must converge as the RK2
    // step halves (shrinking change) and reach the published 58.1 ft.
    auto miss = [](Scalar h) {
        EngagementConfig c;
        c.nav_ratio = 3;
        c.tau_s = 0.5;
        c.maneuver.amplitude_g = 4.0;
        c.accel_limit_g = 12.0;
        c.step_s = h;
        return std::abs(engagement_miss(2.5, c));
    };
    const Scalar d1 = std::abs(miss(0.02) - miss(0.01));
    const Scalar d2 = std::abs(miss(0.01) - miss(0.005));
    EXPECT_LT(d2, d1);  // successive halvings shrink the change (converging)
    EXPECT_NEAR(miss(0.005), 58.1, 0.05 * 58.1);  // converges to the published value
}
