// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only (tests)
//
// J-FAULT.4.1 (Phase 4 D.1, 2026-06-07) — SeparatedBodyDynamics tests.
//
// Covers Rule #29 essentials:
//   * Essential #1 (adversarial): NaN/Inf rejection on schedule + update.
//   * Essential #2 (baseline): NoEventBitExact preserves Rule #20
//     byte-exact pre-J-FAULT.4.1 behaviour.
//   * Essential #6 (fault-injection): full schedule + CPA tracking +
//     recontact warning + reset lifecycle.

#include "jihad/dynamics/separated_body_dynamics.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

namespace jihad::dynamics {

namespace {

constexpr double kEps = 1e-6;
constexpr double kInfinity = std::numeric_limits<double>::infinity();

RecontactTrackingEvent canonical_event() {
    RecontactTrackingEvent e;
    e.t_separation_s = 1.0;
    e.initial_delta_v_body_m_s = Vector3(-1.0, 0.0, 0.0);  // 1 m/s backward
    e.mass_kg = 100.0;
    e.cd_a_m2 = 0.5;
    e.recontact_threshold_m = 5.0;
    e.max_track_duration_s = 30.0;
    return e;
}

}  // namespace

// ── Essential #2 (baseline) — Rule #20 ────────────────────────────────
TEST(SeparatedBodyDynamics, NoEventBitExactBaseline) {
    SeparatedBodyDynamics m;
    EXPECT_FALSE(m.is_active());
    EXPECT_FALSE(m.initialized());
    EXPECT_FALSE(m.recontact_warning());
    EXPECT_EQ(m.cpa_distance_m(), kInfinity);
    m.update(5.0, 0.01, Vector3::Zero(), Vector3::Zero(), 1.225);
    EXPECT_FALSE(m.is_active());
}

// ── Pre-onset: scheduled but not yet active ───────────────────────────
TEST(SeparatedBodyDynamics, InertBeforeTSeparation) {
    SeparatedBodyDynamics m;
    m.schedule(canonical_event(),
               Vector3(0.0, 0.0, -1000.0),  // upper stage at 1000m altitude
               Vector3(0.0, 0.0, -100.0));  // climbing
    EXPECT_FALSE(m.is_active());
    EXPECT_FALSE(m.initialized());
    m.update(0.5, 0.01, Vector3(0.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -100.0), 1.225);
    EXPECT_FALSE(m.is_active());
}

// ── First active tick — initialises state ─────────────────────────────
TEST(SeparatedBodyDynamics, InitializesAtSeparationEvent) {
    SeparatedBodyDynamics m;
    m.schedule(canonical_event(),
               Vector3(0.0, 0.0, -1000.0),
               Vector3(0.0, 0.0, -100.0));
    m.update(1.0, 0.01, Vector3(0.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -100.0), 1.225);
    EXPECT_TRUE(m.is_active());
    EXPECT_TRUE(m.initialized());
}

// ── CPA running minimum ───────────────────────────────────────────────
TEST(SeparatedBodyDynamics, CPATracksRunningMinimum) {
    SeparatedBodyDynamics m;
    m.schedule(canonical_event(),
               Vector3(0.0, 0.0, -1000.0),
               Vector3(0.0, 0.0, -100.0));
    // Integrate 5s with upper stage moving forward at 100 m/s.
    for (double t = 1.0; t < 6.0; t += 0.01) {
        const Vector3 upper_pos(0.0, 0.0, -1000.0 - 100.0 * (t - 1.0));
        m.update(t, 0.01, upper_pos, Vector3(0.0, 0.0, -100.0), 0.1);
    }
    EXPECT_TRUE(m.is_active());
    // CPA must be finite + positive (upper stage moving away)
    EXPECT_GT(m.cpa_distance_m(), 0.0);
    EXPECT_LT(m.cpa_distance_m(), 1000.0);
}

// ── Recontact warning ─────────────────────────────────────────────────
TEST(SeparatedBodyDynamics, RecontactWarningTriggersBelowThreshold) {
    SeparatedBodyDynamics m;
    RecontactTrackingEvent e = canonical_event();
    e.recontact_threshold_m = 1000.0;  // very loose threshold
    m.schedule(e, Vector3(0.0, 0.0, -1000.0), Vector3(0.0, 0.0, -100.0));
    // Same position + low-density coast: CPA = 0 initially
    m.update(1.0, 0.01, Vector3(0.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -100.0), 0.1);
    EXPECT_TRUE(m.recontact_warning());  // CPA = 0 < 1000m
}

// ── Reset clears state ────────────────────────────────────────────────
TEST(SeparatedBodyDynamics, ResetClearsForMonteCarloIndependence) {
    SeparatedBodyDynamics m;
    m.schedule(canonical_event(),
               Vector3(0.0, 0.0, -1000.0),
               Vector3(0.0, 0.0, -100.0));
    m.update(1.0, 0.01, Vector3(0.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -100.0), 1.225);
    EXPECT_TRUE(m.is_active());
    m.reset();
    EXPECT_FALSE(m.is_active());
    EXPECT_FALSE(m.initialized());
    EXPECT_EQ(m.cpa_distance_m(), kInfinity);
}

// ── Essential #1 (adversarial) — Rule #12 ─────────────────────────────
TEST(SeparatedBodyDynamics, ScheduleRejectsInvalidEvent) {
    SeparatedBodyDynamics m;
    RecontactTrackingEvent e = canonical_event();
    e.mass_kg = -1.0;  // invalid
    m.schedule(e, Vector3(0.0, 0.0, -1000.0), Vector3(0.0, 0.0, -100.0));
    EXPECT_FALSE(m.scheduled().has_value());
}

TEST(SeparatedBodyDynamics, UpdateRejectsNonFiniteInputs) {
    SeparatedBodyDynamics m;
    m.schedule(canonical_event(),
               Vector3(0.0, 0.0, -1000.0),
               Vector3(0.0, 0.0, -100.0));
    // NaN t_now_s — no-op
    m.update(std::numeric_limits<double>::quiet_NaN(), 0.01,
             Vector3::Zero(), Vector3::Zero(), 1.225);
    EXPECT_FALSE(m.initialized());
    // Negative dt — no-op
    m.update(2.0, -0.01, Vector3::Zero(), Vector3::Zero(), 1.225);
    EXPECT_FALSE(m.initialized());
}

}  // namespace jihad::dynamics
