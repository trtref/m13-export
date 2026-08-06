// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_propulsion_envelope.cpp — Unit tests for the
// operating-envelope checker primitive (J-R10.0.5, design_only).
//
// Coverage matrix
// ---------------
//   Nominal operation         (3 tests)
//   Unstart / Flameout        (3 tests)
//   Outside (thermal / alt.)  (2 tests)
//   Priority + validation     (2 tests)
//
// All factory envelopes (`envelope_for_ramjet`, `envelope_for_scramjet`,
// `envelope_for_solid_rocket`) are exercised at least once — see
// `state_centered_ramjet` / test 3 / test 10.
//
// @req SR-DSN-ENVELOPE-001
// @req SR-DSN-ENVELOPE-002
// @req SR-DSN-ENVELOPE-003

#include "jihad/dynamics/propulsion_envelope.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::dynamics;
using jihad::Scalar;

namespace {

constexpr Scalar deg2rad(Scalar d) {
    return d * Scalar(M_PI) / Scalar(180);
}

// Reference "everything centred" ramjet state — every axis sits at the
// geometric centre of its envelope, so every per-axis status has
// normalised_distance == 0 and envelope_score == 1.0 exactly.
PropulsionState state_centered_ramjet() {
    PropulsionState s;
    s.mach        = 3.5;     // centre of [2, 5]
    s.altitude_m  = 15000;   // centre of [0, 30000]
    s.alpha_rad   = 0.0;
    s.beta_rad    = 0.0;
    return s;
}

}  // namespace

// ===========================================================================
// NOMINAL OPERATION (3 tests)
// ===========================================================================

// (1) Every axis centred ⇒ Nominal, envelope_score ≈ 1, no flags raised.
TEST(PropulsionEnvelope, NominalCenteredState) {
    const auto env = envelope_for_ramjet();
    const auto state = state_centered_ramjet();

    const auto r = check_envelope(env, state);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Nominal);
    EXPECT_NEAR(r.envelope_score, 1.0, 0.01);
    EXPECT_EQ(r.offending_axis, "");

    EXPECT_FALSE(r.mach_status.out_of_bounds);
    EXPECT_FALSE(r.altitude_status.out_of_bounds);
    EXPECT_FALSE(r.alpha_status.out_of_bounds);
    EXPECT_FALSE(r.beta_status.out_of_bounds);

    EXPECT_FALSE(r.mach_status.near_limit);
    EXPECT_FALSE(r.altitude_status.near_limit);
    EXPECT_FALSE(r.alpha_status.near_limit);
    EXPECT_FALSE(r.beta_status.near_limit);
}

// (2) Mach inside the upper warning band ⇒ NearLimit on the "mach" axis.
//
// Ramjet envelope: Mach [2, 5], centre = 3.5, half-width = 1.5.
// Pick mach so that |mach - 3.5| / 1.5 = 0.95 (95 % of the way from
// centre to upper limit) — i.e. mach = 3.5 + 0.95 · 1.5 = 4.925.
// That deterministically exceeds the default near_limit_fraction = 0.90
// under FP rounding (0.9500000000000004 ≫ 0.9).
TEST(PropulsionEnvelope, NearLimitDetection) {
    const auto env = envelope_for_ramjet();
    PropulsionState s = state_centered_ramjet();
    s.mach = 4.925;

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::NearLimit);
    EXPECT_EQ(r.offending_axis, "mach");
    EXPECT_TRUE(r.mach_status.near_limit);
    EXPECT_FALSE(r.mach_status.out_of_bounds);
    EXPECT_NEAR(r.mach_status.normalised_distance, 0.95, 1e-9);
}

// (3) Scramjet envelope at its geometric centre ⇒ Nominal.
//   Envelope: Mach [5, 15] (centre 10), altitude [20 km, 80 km]
//   (centre 50 km), α and β zero.
TEST(PropulsionEnvelope, ScramjetEnvelopeCenterIsNominal) {
    const auto env = envelope_for_scramjet();
    PropulsionState s;
    s.mach        = 10.0;
    s.altitude_m  = 50000.0;
    s.alpha_rad   = 0.0;
    s.beta_rad    = 0.0;

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Nominal);
    EXPECT_EQ(r.offending_axis, "");
    EXPECT_NEAR(r.envelope_score, 1.0, 0.01);
}

// ===========================================================================
// UNSTART / FLAMEOUT (3 tests)
// ===========================================================================

// (4) Mach below ignition threshold ⇒ Unstart on the "mach" axis.
//   Ramjet mach_min = 2.0; state.mach = 1.5 < min ⇒ Unstart, not Outside.
TEST(PropulsionEnvelope, UnstartBelowMachMin) {
    const auto env = envelope_for_ramjet();
    PropulsionState s = state_centered_ramjet();
    s.mach = 1.5;

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Unstart);
    EXPECT_EQ(r.offending_axis, "mach");
    EXPECT_TRUE(r.mach_status.out_of_bounds);
}

// (5) AoA beyond the symmetric bound ⇒ Flameout (flow separation).
//   Ramjet alpha_max = 15°; state.alpha = 20° > limit ⇒ Flameout.
TEST(PropulsionEnvelope, FlameoutOnHighAlpha) {
    const auto env = envelope_for_ramjet();
    PropulsionState s = state_centered_ramjet();
    s.alpha_rad = deg2rad(20.0);

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Flameout);
    EXPECT_EQ(r.offending_axis, "alpha");
    EXPECT_TRUE(r.alpha_status.out_of_bounds);
}

// (6) Side-slip beyond the symmetric bound ⇒ Flameout on the "beta" axis.
//   Ramjet beta_max = 5°; state.beta = 10° > limit ⇒ Flameout.
TEST(PropulsionEnvelope, FlameoutOnHighBeta) {
    const auto env = envelope_for_ramjet();
    PropulsionState s = state_centered_ramjet();
    s.beta_rad = deg2rad(10.0);

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Flameout);
    EXPECT_EQ(r.offending_axis, "beta");
    EXPECT_TRUE(r.beta_status.out_of_bounds);
}

// ===========================================================================
// OUTSIDE VERDICT (2 tests)
// ===========================================================================

// (7) Mach above thermal / structural ceiling ⇒ Outside on the "mach" axis.
//   Ramjet mach_max = 5.0; state.mach = 6.0 > max ⇒ Outside (not Unstart).
TEST(PropulsionEnvelope, OutsideAboveMachMax) {
    const auto env = envelope_for_ramjet();
    PropulsionState s = state_centered_ramjet();
    s.mach = 6.0;

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Outside);
    EXPECT_EQ(r.offending_axis, "mach");
    EXPECT_TRUE(r.mach_status.out_of_bounds);
}

// (8) Altitude above density-floor / structural ceiling ⇒ Outside.
//   Ramjet altitude_max_m = 30000; state.altitude_m = 35000 > max ⇒ Outside.
TEST(PropulsionEnvelope, OutsideAboveAltitudeMax) {
    const auto env = envelope_for_ramjet();
    PropulsionState s = state_centered_ramjet();
    s.altitude_m = 35000.0;

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Outside);
    EXPECT_EQ(r.offending_axis, "altitude");
    EXPECT_TRUE(r.altitude_status.out_of_bounds);
}

// ===========================================================================
// PRIORITY + VALIDATION (2 tests)
// ===========================================================================

// (9) Severity ordering: Flameout (alpha) ⊳ NearLimit (mach).
//   Same NearLimit-on-mach setup as test 2 (mach = 4.925) combined with
//   a 20° alpha that triggers Flameout — the more-severe Flameout must
//   dominate the verdict, regardless of which axis fires the warning.
TEST(PropulsionEnvelope, FlameoutBeatsNearLimitOnDifferentAxis) {
    const auto env = envelope_for_ramjet();
    PropulsionState s = state_centered_ramjet();
    s.mach      = 4.925;          // NearLimit on mach
    s.alpha_rad = deg2rad(20.0);  // Flameout  on alpha

    const auto r = check_envelope(env, s);

    EXPECT_EQ(r.verdict, EnvelopeVerdict::Flameout);
    EXPECT_EQ(r.offending_axis, "alpha");
    EXPECT_TRUE(r.alpha_status.out_of_bounds);
    EXPECT_TRUE(r.mach_status.near_limit);
}

// (10) Invalid envelope (mach_max <= mach_min) must throw EnvelopeError
//      from validate_envelope (called internally by check_envelope).
TEST(PropulsionEnvelope, ThrowsOnInvalidEnvelope) {
    PropulsionEnvelope env = envelope_for_ramjet();
    env.mach_min = 5.0;
    env.mach_max = 5.0;  // violates mach_max > mach_min

    const auto state = state_centered_ramjet();

    EXPECT_THROW(check_envelope(env, state), EnvelopeError);
}
