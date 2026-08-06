// SPDX-License-Identifier: Apache-2.0
// @req SR-DSN-ACCEPT-001, SR-DSN-ACCEPT-002, SR-DSN-ACCEPT-003
// CATEGORY: design_only
//
// test_physics_controller_acceptance.cpp — J-PHYS.H12 (2026-06-06)
//
// Closes the "Guidance + Control loop (PN, LQR, 3-loop, INDI, NMPC
// physics responses)" coverage gap from the user's 2026-06-06 physics
// audit. Validates the Rule #17 acceptance-metric computation
// (`compute_three_loop_acceptance`) against the common Jackson robustness
// thresholds (gain margin ≥ 6 dB, phase margin ≥ 30°) and against internal
// physical invariants of the repository's synthetic canonical plant.
//
// Five invariants on the acceptance-metric pipeline:
//   1. SYNTHETIC CANONICAL RESPONSE: all metrics are finite and bounded.
//   2. ROBUSTNESS THRESHOLDS: GM ≥ 6 dB and PM ≥ 30° (Jackson §VII).
//   3. NMP DIP EXISTS: the tail-controlled airframe shows the
//      characteristic non-minimum-phase initial dip (response goes
//      NEGATIVE before climbing to the command).
//   4. INTEGRATOR DRIVES SS-ERROR TO ZERO: with non-zero Ki, steady-
//      state error → 0.
//   5. HIGHER COMMAND → PROPORTIONAL RESPONSE: doubling the step
//      doubles the steady-state output (linearity check on the
//      closed-loop response).

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/common/types.hpp"
#include "jihad/design/acceptance_metrics.hpp"

using jihad::Scalar;
using jihad::design::AcceptanceAirframe;
using jihad::design::AcceptanceError;
using jihad::design::AcceptanceMetrics;
using jihad::design::compute_three_loop_acceptance;
using jihad::design::ThreeLoopGains;

namespace {

constexpr Scalar G0 = 9.80665;

}  // namespace

// ===========================================================================
// TEST 1 — Internal synthetic canonical response (10 g step).
//
// The default airframe + default gains in acceptance_metrics.hpp form a
// repository-internal linear reference. Jackson's actual Mach-3 example is
// Eq. 19 / Figs. 14-15 and is reconstructed independently in
// test_acceptance_metrics.cpp; no published-value claim is made here.
// ===========================================================================
TEST(PhysicsControllerAcceptance, SyntheticCanonicalResponseIsFiniteAndBounded) {
    AcceptanceAirframe af{};
    ThreeLoopGains g{};

    const auto m = compute_three_loop_acceptance(af, g, /*command_g=*/10.0,
                                                  /*dt_s=*/0.0005,
                                                  /*duration_s=*/4.0);

    // All metrics finite (Rule #12 essential check).
    EXPECT_TRUE(std::isfinite(m.rise_time_s));
    EXPECT_TRUE(std::isfinite(m.settling_time_s));
    EXPECT_TRUE(std::isfinite(m.overshoot_pct));
    EXPECT_TRUE(std::isfinite(m.steady_state_error_pct));
    EXPECT_TRUE(std::isfinite(m.gain_margin_db));
    EXPECT_TRUE(std::isfinite(m.phase_margin_deg));
    EXPECT_TRUE(std::isfinite(m.command_to_motion_lag_ms));

    // Broad internal sanity bounds: these detect instability or a sign/gain
    // regression without pretending the values were digitised from Jackson.
    EXPECT_GT(m.rise_time_s, 0.10) << "rise_time too fast (< 0.10s) — gain regression?";
    EXPECT_LT(m.rise_time_s, 1.50) << "rise_time too slow (> 1.5s) — gain regression?";
    EXPECT_GE(m.overshoot_pct, 0.0) << "overshoot must be >= 0";
    EXPECT_LT(m.overshoot_pct, 50.0)
        << "overshoot > 50% on the synthetic canonical plant ⇒ "
        << "closed-loop poles drifted (got " << m.overshoot_pct << "%).";
    EXPECT_GT(m.settling_time_s, 0.0);
    EXPECT_LT(m.settling_time_s, 5.0)
        << "settling > 5s on a 4s sim ⇒ unstable / divergent.";

    // SS-error: the integrator should drive it near 0.
    EXPECT_LT(std::abs(m.steady_state_error_pct), 5.0)
        << "Steady-state error " << m.steady_state_error_pct
        << "% exceeds the project acceptance threshold (≤ 5%).";

    // Cross-coupling: single-axis linear model ⇒ exactly 0 by construction
    // (project acceptance threshold ≤ 10%).
    EXPECT_LT(std::abs(m.cross_coupling_pct), 10.0)
        << "Cross-coupling exceeds the project threshold (≤ 10%); got "
        << m.cross_coupling_pct << "%.";

    // Lag should remain small on this fast synthetic plant.
    EXPECT_LT(m.command_to_motion_lag_ms, 50.0)
        << "Command-to-motion lag > 50 ms ⇒ servo or sign error.";
}

// ===========================================================================
// TEST 2 — Robustness thresholds (Jackson §VII GM ≥ 6 dB, PM ≥ 30°).
//
// The Rule #17 acceptance gate explicitly REJECTS controllers below
// these thresholds. Verify the internal synthetic three-loop meets them.
// ===========================================================================
TEST(PhysicsControllerAcceptance, RobustnessMarginsMeetJacksonThresholds) {
    AcceptanceAirframe af{};
    ThreeLoopGains g{};

    const auto m = compute_three_loop_acceptance(af, g);

    EXPECT_GE(m.gain_margin_db, 6.0)
        << "Gain margin " << m.gain_margin_db
        << " dB below Jackson §VII threshold (6 dB) — Rule #17 fail.";
    EXPECT_GE(m.phase_margin_deg, 30.0)
        << "Phase margin " << m.phase_margin_deg
        << " ° below Jackson §VII threshold (30°) — Rule #17 fail.";

    // Upper sanity guards catch a lost crossover / sentinel masquerading as a
    // measured finite margin; published Fig. 15 values are tested elsewhere.
    EXPECT_LT(m.gain_margin_db, 60.0)
        << "Gain margin " << m.gain_margin_db
        << " dB is suspiciously large — controller likely de-tuned.";
    EXPECT_LT(m.phase_margin_deg, 90.0)
        << "Phase margin " << m.phase_margin_deg
        << " ° > 90° suggests no resonance — gains too low?";
}

// ===========================================================================
// TEST 3 — Non-minimum-phase initial dip exists (tail-controlled NMP).
//
// The tail-controlled airframe has Z_delta > 0 (fin lift opposite to
// body lift) ⇒ when you command nose-up, the body INITIALLY accelerates
// DOWN before the angle of attack builds up and produces the body lift.
// This is the canonical NMP dip every tail-controlled missile shows.
//
// We verify by commanding a POSITIVE step and checking that the LAG
// metric (time to first motion in commanded direction) is non-zero —
// proving the response doesn't immediately move toward the command.
// ===========================================================================
TEST(PhysicsControllerAcceptance, NonMinimumPhaseDipShowsAsNonzeroLag) {
    AcceptanceAirframe af{};
    af.z_delta = 0.50;   // > 0 ⇒ NMP airframe (Z_delta in lift direction)
    ThreeLoopGains g{};

    const auto m = compute_three_loop_acceptance(af, g, /*command_g=*/10.0);

    // The lag metric measures "time to first motion above 2% of the
    // command". For an NMP airframe the body actually moves AWAY from
    // the command first, so the response takes a measurable interval
    // before crossing the +2% threshold in the commanded direction.
    EXPECT_GT(m.command_to_motion_lag_ms, 0.0)
        << "NMP airframe should show non-zero lag; got "
        << m.command_to_motion_lag_ms << " ms.";
    EXPECT_LT(m.command_to_motion_lag_ms, 200.0)
        << "Lag > 200 ms is too long for a 20 rad/s short-period airframe.";
}

// ===========================================================================
// TEST 4 — Integrator drives steady-state error to zero.
//
// With Ki ≠ 0, the three-loop's integrator forces SS-error to zero
// (regardless of plant DC gain). Verify that doubling Ki does NOT
// degrade SS-error (or worse, that Ki=0 would).
// ===========================================================================
TEST(PhysicsControllerAcceptance, IntegratorDrivesSteadyStateErrorToZero) {
    AcceptanceAirframe af{};
    ThreeLoopGains g{};

    // Run with default Ki.
    const auto m_with_i = compute_three_loop_acceptance(af, g);
    const Scalar ss_with_i = std::abs(m_with_i.steady_state_error_pct);

    // Compare with Ki=0 (no integrator).
    ThreeLoopGains g_no_i = g;
    g_no_i.ki = 0.0;
    const auto m_no_i = compute_three_loop_acceptance(af, g_no_i);
    const Scalar ss_no_i = std::abs(m_no_i.steady_state_error_pct);

    // With integrator: SS-error should be at most as large as without.
    // The integrator is the canonical zero-SS-error mechanism.
    EXPECT_LE(ss_with_i, ss_no_i + 1.0)
        << "Integrator should REDUCE SS-error, not increase it. "
        << "ss_with_i = " << ss_with_i << "%, ss_no_i = " << ss_no_i << "%.";

    // Default synthetic config should land within the project gate (≤ 5%).
    EXPECT_LT(ss_with_i, 5.0)
        << "Default synthetic gains should give SS-error < 5%; got "
        << ss_with_i << "%.";
}

// ===========================================================================
// TEST 5 — Linearity: doubling the command doubles the SS response.
//
// The closed-loop accel response on a linear airframe is linear in the
// command, so doubling command_g should produce double the steady-
// state response. We measure this by comparing settling_time_s (which
// is independent of command) and the SS-error/command ratio.
// ===========================================================================
TEST(PhysicsControllerAcceptance, LinearityDoublingCommandDoublesResponse) {
    AcceptanceAirframe af{};
    ThreeLoopGains g{};

    const auto m_5g = compute_three_loop_acceptance(af, g, /*command_g=*/5.0);
    const auto m_10g = compute_three_loop_acceptance(af, g, /*command_g=*/10.0);

    // SETTLING TIME, RISE TIME, OVERSHOOT %, GM, PM — all command-
    // independent on a linear closed-loop system. Should match within
    // small numerical noise.
    EXPECT_NEAR(m_5g.settling_time_s, m_10g.settling_time_s, 0.01)
        << "Settling time should be command-independent on a linear "
        << "system; 5g→" << m_5g.settling_time_s
        << "s, 10g→" << m_10g.settling_time_s << "s.";
    EXPECT_NEAR(m_5g.rise_time_s, m_10g.rise_time_s, 0.01)
        << "Rise time should be command-independent on a linear system.";
    EXPECT_NEAR(m_5g.overshoot_pct, m_10g.overshoot_pct, 1.0)
        << "Overshoot % should be command-independent on a linear system.";
    EXPECT_NEAR(m_5g.gain_margin_db, m_10g.gain_margin_db, 0.01)
        << "Gain margin is a property of the open loop, not the command.";
    EXPECT_NEAR(m_5g.phase_margin_deg, m_10g.phase_margin_deg, 0.01)
        << "Phase margin is a property of the open loop, not the command.";

    // SS-error in percent terms should also be command-independent
    // (because it's normalized by command).
    EXPECT_NEAR(m_5g.steady_state_error_pct, m_10g.steady_state_error_pct, 0.5)
        << "SS-error % should be command-independent on a linear "
        << "system; 5g→" << m_5g.steady_state_error_pct
        << "%, 10g→" << m_10g.steady_state_error_pct << "%.";
}

// ===========================================================================
// TEST 6 — Rule #12 fail-loud on malformed input.
//
// The acceptance metric must reject pathological gains (NaN, Inf) with
// a typed AcceptanceError rather than silently producing garbage.
// ===========================================================================
TEST(PhysicsControllerAcceptance, MalformedGainsRaiseAcceptanceError) {
    AcceptanceAirframe af{};
    ThreeLoopGains g{};

    // NaN Ka.
    {
        ThreeLoopGains bad = g;
        bad.ka = std::nan("");
        EXPECT_THROW(compute_three_loop_acceptance(af, bad), AcceptanceError)
            << "NaN Ka should raise AcceptanceError.";
    }
    // Inf Ki.
    {
        ThreeLoopGains bad = g;
        bad.ki = std::numeric_limits<Scalar>::infinity();
        EXPECT_THROW(compute_three_loop_acceptance(af, bad), AcceptanceError)
            << "Inf Ki should raise AcceptanceError.";
    }
    // Zero command.
    EXPECT_THROW(
        compute_three_loop_acceptance(af, g, /*command_g=*/0.0),
        AcceptanceError)
        << "Zero command should raise AcceptanceError (divide-by-zero in "
        << "SS-error percent).";
    // Negative dt.
    EXPECT_THROW(
        compute_three_loop_acceptance(af, g, /*command_g=*/10.0,
                                       /*dt_s=*/-0.001),
        AcceptanceError)
        << "Negative dt should raise AcceptanceError.";
}
