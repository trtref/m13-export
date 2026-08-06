// SPDX-License-Identifier: Apache-2.0
// test_flight_phase.cpp — GoogleTest unit tests for FlightPhaseManager.
// @req SR-FPH-PHASE-STATE-001

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/dynamics/flight_phase.hpp"

using jihad::Vector3;
using jihad::Vector6;
using jihad::dynamics::FlightPhase;
using jihad::dynamics::FlightPhaseConfig;
using jihad::dynamics::FlightPhaseManager;
using jihad::dynamics::FlightPhaseTransitionReason;
using jihad::dynamics::BurnoutEvidence;

// ===========================================================================
// Helpers
// ===========================================================================
static FlightPhaseConfig make_default_config() {
    FlightPhaseConfig c;
    c.burnout_time = 5.0;
    return c;
}

static Vector6 make_state(double pz, double vz) {
    Vector6 s = Vector6::Zero();
    s(2) = pz;
    s(5) = vz;
    return s;
}

static Vector3 zero_accel() { return Vector3::Zero(); }
static Vector3 boost_accel() { return Vector3(3.0 * 9.80665, 0.0, 0.0); }
static Vector3 coast_accel() { return Vector3(0.0, 0.0, 0.0); }

TEST(FlightPhase, StartsOnPad) {
    auto c = make_default_config();
    FlightPhaseManager m{c};
    EXPECT_EQ(m.phase(), FlightPhase::SafeOnPad);
}

TEST(FlightPhase, AutoArmJumpsToArmed) {
    auto c = make_default_config();
    c.auto_arm = true;
    FlightPhaseManager m{c};
    EXPECT_EQ(m.phase(), FlightPhase::Armed);
    EXPECT_TRUE(m.armed());
    EXPECT_TRUE(m.preflight_checks_complete());
    const auto status = m.status();
    EXPECT_EQ(status.phase_epoch, 0U);
    EXPECT_EQ(status.transition_reason,
              FlightPhaseTransitionReason::AutoArmInitialization);
}

TEST(FlightPhase, TransitionStatusCarriesStartTimeReasonAndEpoch) {
    auto c = make_default_config();
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    FlightPhaseManager m{c};

    EXPECT_EQ(m.update(1.0, make_state(0, -1), 0.0, boost_accel(), 1.225, 0.0),
              FlightPhase::Launch);
    auto status = m.status();
    EXPECT_EQ(status.phase, FlightPhase::Launch);
    EXPECT_DOUBLE_EQ(status.phase_start_time_s, 1.0);
    EXPECT_EQ(status.phase_epoch, 1U);
    EXPECT_EQ(status.transition_reason,
              FlightPhaseTransitionReason::LaunchAccelerationConfirmed);

    EXPECT_EQ(m.update(1.001, make_state(-1, -2), 0.0, boost_accel(), 1.225, 1.0),
              FlightPhase::PoweredAscent);
    status = m.status();
    EXPECT_DOUBLE_EQ(status.phase_start_time_s, 1.001);
    EXPECT_EQ(status.phase_epoch, 2U);
    EXPECT_EQ(status.transition_reason,
              FlightPhaseTransitionReason::LaunchHoldElapsed);
}

TEST(FlightPhase, SafeModeIsExplicitReachableLatchedAndTimeChecked) {
    auto c = make_default_config();
    c.auto_arm = true;
    FlightPhaseManager m{c};

    EXPECT_FALSE(m.enter_safe_mode(
        std::numeric_limits<double>::quiet_NaN(),
        FlightPhaseTransitionReason::NavigationFailure));
    EXPECT_EQ(m.phase(), FlightPhase::Armed);
    EXPECT_TRUE(m.enter_safe_mode(
        2.5, FlightPhaseTransitionReason::NavigationFailure));
    const auto status = m.status();
    EXPECT_EQ(status.phase, FlightPhase::SafeMode);
    EXPECT_DOUBLE_EQ(status.phase_start_time_s, 2.5);
    EXPECT_EQ(status.phase_epoch, 1U);
    EXPECT_EQ(status.transition_reason,
              FlightPhaseTransitionReason::NavigationFailure);
    EXPECT_FALSE(m.enter_safe_mode(
        2.6, FlightPhaseTransitionReason::ExternalSafetyRequest));
    EXPECT_EQ(m.update(3.0, make_state(0, 0), 0.0, boost_accel(), 1.225, 0.0),
              FlightPhase::SafeMode);
    EXPECT_EQ(m.phase_epoch(), 1U);
}

// ===========================================================================
// Phase progression
// ===========================================================================
TEST(FlightPhase, SafeOnPadToPreflight) {
    auto c = make_default_config();
    FlightPhaseManager m{c};
    m.set_preflight_complete(true);
    auto p = m.update(0.1, make_state(0, 0), 0.0, zero_accel(), 1.225, 0.0);
    EXPECT_EQ(p, FlightPhase::Preflight);
}

TEST(FlightPhase, ArmedToLaunchOnAccel) {
    auto c = make_default_config();
    c.auto_arm = true;
    FlightPhaseManager m{c};
    // Below threshold: stays Armed
    EXPECT_EQ(m.update(0.0, make_state(0, 0), 0.0, Vector3(1.5 * 9.80665, 0, 0),
                       1.225, 0.0),
              FlightPhase::Armed);
    // Above 2g: → Launch
    EXPECT_EQ(m.update(0.1, make_state(0, -1.0), 0.0, boost_accel(), 1.225, 0.0),
              FlightPhase::Launch);
}

TEST(FlightPhase, LaunchToPoweredAscent) {
    auto c = make_default_config();
    c.auto_arm = true;
    c.launch_hold_s = 0.5;
    FlightPhaseManager m{c};
    m.update(0.1, make_state(0, -1.0), 0.0, boost_accel(), 1.225, 0.0);
    EXPECT_EQ(m.phase(), FlightPhase::Launch);
    // After 0.6s (> launch_hold_s) — should transition.
    auto p = m.update(0.7, make_state(-10, -10), 0.0, boost_accel(), 1.225, 10.0);
    EXPECT_EQ(p, FlightPhase::PoweredAscent);
}

TEST(FlightPhase, PoweredAscentToBurnout) {
    auto c = make_default_config();
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    c.burnout_time = 5.0;
    c.burnout_detection_ratio = 0.8;
    c.burnout_hold_s = 0.2;
    FlightPhaseManager m{c};
    // Sequence to enter PoweredAscent quickly
    m.update(0.0, make_state(0, -1.0), 0.0, boost_accel(), 1.225, 0.0);
    m.update(0.1, make_state(-10, -10), 0.0, boost_accel(), 1.225, 10.0);
    EXPECT_EQ(m.phase(), FlightPhase::PoweredAscent);
    // Stay in PoweredAscent: high accel, high thrust
    for (double t = 0.5; t < 4.0; t += 0.5) {
        m.update(0.1 + t, make_state(-100, -100), 5000.0, boost_accel(), 1.0, 100.0);
    }
    EXPECT_EQ(m.phase(), FlightPhase::PoweredAscent);
    // After 80% of burnout_time, low accel + low thrust → start detection
    m.update(4.5, make_state(-200, -50), 50.0, coast_accel(), 1.0, 200.0);
    m.update(4.8, make_state(-205, -50), 50.0, coast_accel(), 1.0, 205.0);
    EXPECT_EQ(m.phase(), FlightPhase::Burnout);
    EXPECT_TRUE(m.burnout_detected());
    const auto status = m.status();
    EXPECT_EQ(status.transition_reason,
              FlightPhaseTransitionReason::BurnoutConfirmed);
    EXPECT_EQ(status.burnout_evidence,
              BurnoutEvidence::ThrustAndAcceleration);
    EXPECT_DOUBLE_EQ(status.burnout_accel_body_x_m_s2, 0.0);
    EXPECT_DOUBLE_EQ(status.burnout_threshold_m_s2, 9.80665);
}

TEST(FlightPhase, BurnoutToCoastAscent) {
    auto c = make_default_config();
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    c.burnout_phase_hold_s = 0.5;
    FlightPhaseManager m{c};
    // Run sequence to Burnout (manually inject)
    m.update(0.0, make_state(0, -1.0), 0.0, boost_accel(), 1.225, 0.0);
    m.update(0.1, make_state(-10, -10), 0.0, boost_accel(), 1.225, 10.0);
    for (double t = 0.5; t < 4.0; t += 0.5) {
        m.update(0.1 + t, make_state(-100, -100), 5000.0, boost_accel(), 1.0, 100.0);
    }
    m.update(4.5, make_state(-200, -50), 50.0, coast_accel(), 1.0, 200.0);
    m.update(4.8, make_state(-205, -50), 50.0, coast_accel(), 1.0, 205.0);
    ASSERT_EQ(m.phase(), FlightPhase::Burnout);
    // Below near-space → CoastAscent after hold
    auto p = m.update(5.5, make_state(-205, -50), 0.0, coast_accel(), 1.0, 205.0);
    EXPECT_EQ(p, FlightPhase::CoastAscent);
}

TEST(FlightPhase, ApogeeDetection) {
    auto c = make_default_config();
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    c.burnout_phase_hold_s = 0.0;
    c.apogee_vz_threshold = 5.0;
    c.apogee_zero_threshold = 0.5;
    c.apogee_hold_s = 0.5;
    FlightPhaseManager m{c};
    // Force into CoastAscent quickly
    m.update(0.0, make_state(0, -1.0), 0.0, boost_accel(), 1.225, 0.0);
    m.update(0.1, make_state(-10, -10), 0.0, boost_accel(), 1.225, 10.0);
    for (double t = 0.5; t < 4.0; t += 0.5) {
        m.update(0.1 + t, make_state(-100, -100), 5000.0, boost_accel(), 1.0, 100.0);
    }
    m.update(4.5, make_state(-200, -50), 50.0, coast_accel(), 1.0, 200.0);
    m.update(4.8, make_state(-205, -50), 50.0, coast_accel(), 1.0, 205.0);
    m.update(5.0, make_state(-205, -50), 0.0, coast_accel(), 1.0, 205.0);
    EXPECT_EQ(m.phase(), FlightPhase::CoastAscent);

    // Ascending at vz=-50 for several updates
    m.update(5.5, make_state(-300, -50), 0.0, coast_accel(), 1.0, 300.0);
    m.update(6.0, make_state(-340, -10), 0.0, coast_accel(), 1.0, 340.0);  // slowing
    m.update(6.5, make_state(-345, 0.1), 0.0, coast_accel(), 1.0, 345.0);  // near zero
    m.update(7.0, make_state(-340, 1.0), 0.0, coast_accel(), 1.0, 340.0);  // descending
    auto p = m.update(7.5, make_state(-330, 5.0), 0.0, coast_accel(), 1.0, 330.0);
    EXPECT_EQ(p, FlightPhase::Apogee);
}

TEST(FlightPhase, ApogeeToMidcourseToTerminalToImpact) {
    auto c = make_default_config();
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    c.burnout_phase_hold_s = 0.0;
    c.apogee_phase_hold_s = 1.0;
    c.terminal_altitude_m = 5000.0;
    c.impact_prep_altitude_m = 100.0;
    c.impact_altitude_m = 10.0;
    c.impact_hold_s = 0.5;
    FlightPhaseManager m{c};

    // Force into Apogee
    m.update(0.0, make_state(0, -1.0), 0.0, boost_accel(), 1.225, 0.0);
    m.update(0.1, make_state(-10, -10), 0.0, boost_accel(), 1.225, 10.0);
    for (double t = 0.5; t < 4.0; t += 0.5) {
        m.update(0.1 + t, make_state(-100, -100), 5000.0, boost_accel(), 1.0, 100.0);
    }
    m.update(4.5, make_state(-200, -50), 50.0, coast_accel(), 1.0, 200.0);
    m.update(4.8, make_state(-205, -50), 50.0, coast_accel(), 1.0, 205.0);
    m.update(5.0, make_state(-205, -50), 0.0, coast_accel(), 1.0, 205.0);
    m.update(5.5, make_state(-300, -50), 0.0, coast_accel(), 1.0, 300.0);
    m.update(6.0, make_state(-340, -10), 0.0, coast_accel(), 1.0, 340.0);
    m.update(6.5, make_state(-345, 0.1), 0.0, coast_accel(), 1.0, 345.0);
    m.update(7.0, make_state(-340, 1.0), 0.0, coast_accel(), 1.0, 340.0);
    m.update(7.5, make_state(-330, 5.0), 0.0, coast_accel(), 1.0, 330.0);
    ASSERT_EQ(m.phase(), FlightPhase::Apogee);

    // Apogee → Midcourse after hold
    auto p = m.update(9.0, make_state(0, 50), 0.0, coast_accel(), 1.0, 0.0);
    EXPECT_EQ(p, FlightPhase::Midcourse);
    // Midcourse → Terminal at altitude 4000, vz>0
    p = m.update(10.0, make_state(4000, 50), 0.0, coast_accel(), 1.225, 4000.0);
    EXPECT_EQ(p, FlightPhase::Terminal);
    // Terminal → ImpactPrep at altitude 50
    p = m.update(20.0, make_state(50, 50), 0.0, coast_accel(), 1.225, 50.0);
    EXPECT_EQ(p, FlightPhase::ImpactPrep);
    // ImpactPrep → Impact at altitude 5
    p = m.update(20.5, make_state(5, 50), 0.0, coast_accel(), 1.225, 5.0);
    EXPECT_EQ(p, FlightPhase::Impact);
    // Impact → MissionComplete after hold
    p = m.update(21.5, make_state(0, 50), 0.0, coast_accel(), 1.225, 0.0);
    EXPECT_EQ(p, FlightPhase::MissionComplete);
}

TEST(FlightPhase, ConsumesExecutedGncSeparationWithoutOwningItsTrigger) {
    auto c = make_default_config();
    c.auto_arm = true;
    FlightPhaseManager m{c};
    EXPECT_TRUE(m.notify_stage_separation(10.0, 3.0));
    EXPECT_EQ(m.phase(), FlightPhase::PoweredAscent);
    EXPECT_EQ(
        m.transition_reason(),
        FlightPhaseTransitionReason::StageSeparationComplete);
    EXPECT_DOUBLE_EQ(m.config().burnout_time, 3.0);
    EXPECT_THROW(
        m.notify_stage_separation(11.0, 0.0),
        std::invalid_argument);
}

// ===========================================================================
// Long-range mode (ECEF position)
// ===========================================================================
TEST(FlightPhase, LongRangeModeVerticalVelocity) {
    auto c = make_default_config();
    c.long_range_mode = true;
    c.auto_arm = true;
    FlightPhaseManager m{c};
    Vector6 s;
    // Position straight up along +X (radial), velocity radially-out 100 m/s.
    s << 6.378e6, 0.0, 0.0, 100.0, 0.0, 0.0;
    // Expected vz = -dot(vel, radial_hat) = -100 (going up).
    auto p = m.update(0.0, s, 0.0, zero_accel(), 1.225, 100.0);
    EXPECT_EQ(p, FlightPhase::Armed);
}

// ===========================================================================
// J-AIR.GNC.REALIZE.2 — RANGE-aware terminal homing handoff (CoastAscent→Terminal)
// ===========================================================================
// A free-flight cruise/glide enters at CoastAscent (start_in_free_flight). The
// handoff to terminal homing (PN) is RANGE-PRIMARY when terminal_range_m > 0 AND
// the simulator passes a finite range — so PN engages NEAR the target even when
// the body is still high (a shallow-descending cruise). When terminal_range_m = 0
// (glide) OR the range is unknown (+∞), it falls back to the altitude+descent
// trigger. Each transition is gated on start_in_free_flight.
TEST(FlightPhase, CruiseRangeHandoffFiresWithinRange) {
    auto c = make_default_config();
    c.start_in_free_flight = true;       // enters at CoastAscent
    c.terminal_range_m = 6000.0;         // range handoff enabled (cruise)
    c.terminal_altitude_m = 5000.0;
    FlightPhaseManager m{c};
    ASSERT_EQ(m.phase(), FlightPhase::CoastAscent);
    // High altitude (8 km > terminal_altitude) so the ALTITUDE handoff cannot
    // fire — but within 4 km range of the target ⇒ hand off BY RANGE.
    auto p = m.update(1.0, make_state(-8000.0, 10.0), 0.0, coast_accel(), 0.4,
                      8000.0, std::nullopt, /*range_to_target_m=*/4000.0);
    EXPECT_EQ(p, FlightPhase::Terminal);
}

TEST(FlightPhase, CruiseRangeHandoffWaitsBeyondRange) {
    auto c = make_default_config();
    c.start_in_free_flight = true;
    c.terminal_range_m = 6000.0;
    c.terminal_altitude_m = 5000.0;
    FlightPhaseManager m{c};
    // High altitude + still 7 km out (> terminal_range) ⇒ NOT terminal yet
    // (range handoff active ⇒ the altitude fallback is suppressed).
    auto p = m.update(1.0, make_state(-8000.0, 10.0), 0.0, coast_accel(), 0.4,
                      8000.0, std::nullopt, /*range_to_target_m=*/7000.0);
    EXPECT_NE(p, FlightPhase::Terminal);
    EXPECT_EQ(p, FlightPhase::CoastAscent);
}

TEST(FlightPhase, GlideAltitudeHandoffWhenRangeDisabled) {
    auto c = make_default_config();
    c.start_in_free_flight = true;
    c.terminal_range_m = 0.0;            // disabled ⇒ glide altitude handoff
    c.terminal_altitude_m = 5000.0;
    FlightPhaseManager m{c};
    // Descending below the terminal altitude ⇒ hand off BY ALTITUDE (the proven
    // glider path; range is irrelevant here even if passed).
    auto p = m.update(1.0, make_state(-4000.0, 10.0), 0.0, coast_accel(), 0.7,
                      4000.0, std::nullopt, /*range_to_target_m=*/1000.0);
    EXPECT_EQ(p, FlightPhase::Terminal);
}

TEST(FlightPhase, RangeUnknownFallsBackToAltitude) {
    auto c = make_default_config();
    c.start_in_free_flight = true;
    c.terminal_range_m = 6000.0;         // enabled, but no range passed below
    c.terminal_altitude_m = 5000.0;
    FlightPhaseManager m{c};
    // Range +∞ (default) ⇒ range handoff cannot fire ⇒ altitude fallback applies:
    // descending below the terminal altitude ⇒ Terminal.
    auto p = m.update(1.0, make_state(-4000.0, 10.0), 0.0, coast_accel(), 0.7,
                      4000.0);  // range_to_target_m defaults to +∞
    EXPECT_EQ(p, FlightPhase::Terminal);
}

TEST(FlightPhase, RangeHandoffGatedOnFreeFlight) {
    auto c = make_default_config();
    c.start_in_free_flight = false;      // normal ground launch
    c.terminal_range_m = 6000.0;
    FlightPhaseManager m{c};
    // Not in free flight ⇒ starts on the pad, never auto-enters CoastAscent, so
    // the range handoff is inert (a ground launch is unaffected).
    EXPECT_EQ(m.phase(), FlightPhase::SafeOnPad);
    auto p = m.update(1.0, make_state(-8000.0, 10.0), 0.0, coast_accel(), 0.4,
                      8000.0, std::nullopt, /*range_to_target_m=*/100.0);
    EXPECT_NE(p, FlightPhase::Terminal);
}
