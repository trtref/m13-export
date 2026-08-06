/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_design_tw_ratio.cpp — Liftoff thrust-to-weight ratio sanity tests.

#include <gtest/gtest.h>

#include "jihad/common/types.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/design/tw_ratio.hpp"

using namespace jihad::design;
using jihad::constants::G0;

static DesignSpec make_baseline() {
    DesignSpec s;
    s.mass_dry_kg        = 80.0;
    s.mass_propellant_kg = 50.0;
    s.thrust_max_N       = 1900.0;
    s.burn_time_s        = 6.0;
    return s;
}

// ---------------------------------------------------------------------------
// 1. Liftoff (full tank) T/W = T / ((m_dry + m_prop) · g₀)
// ---------------------------------------------------------------------------
TEST(DesignTwRatio, LiftoffMatchesAnalytical) {
    const auto s = make_baseline();
    const double expected = s.thrust_max_N / ((s.mass_dry_kg + s.mass_propellant_kg) * G0);
    EXPECT_DOUBLE_EQ(compute_tw_ratio_liftoff(s), expected);
    EXPECT_DOUBLE_EQ(compute_tw_ratio(s, 1.0), expected);
}

// ---------------------------------------------------------------------------
// 2. Burnout (empty tank) T/W is higher than liftoff
// ---------------------------------------------------------------------------
TEST(DesignTwRatio, BurnoutExceedsLiftoff) {
    const auto s = make_baseline();
    EXPECT_GT(compute_tw_ratio_burnout(s), compute_tw_ratio_liftoff(s));
}

// ---------------------------------------------------------------------------
// 3. Burnout = T / (m_dry · g₀)
// ---------------------------------------------------------------------------
TEST(DesignTwRatio, BurnoutMatchesAnalytical) {
    const auto s = make_baseline();
    const double expected = s.thrust_max_N / (s.mass_dry_kg * G0);
    EXPECT_DOUBLE_EQ(compute_tw_ratio_burnout(s), expected);
    EXPECT_DOUBLE_EQ(compute_tw_ratio(s, 0.0), expected);
}

// ---------------------------------------------------------------------------
// 4. Mid-burn (50% propellant) interpolates correctly
// ---------------------------------------------------------------------------
TEST(DesignTwRatio, MidBurnInterpolates) {
    const auto s = make_baseline();
    const double mass_mid = s.mass_dry_kg + 0.5 * s.mass_propellant_kg;
    const double expected = s.thrust_max_N / (mass_mid * G0);
    EXPECT_DOUBLE_EQ(compute_tw_ratio(s, 0.5), expected);
}

// ---------------------------------------------------------------------------
// 5. Pathological inputs return 0.0 (graceful, no NaN/Inf)
// ---------------------------------------------------------------------------
TEST(DesignTwRatio, ZeroThrustReturnsZero) {
    auto s = make_baseline();
    s.thrust_max_N = 0.0;
    EXPECT_DOUBLE_EQ(compute_tw_ratio_liftoff(s), 0.0);
}

TEST(DesignTwRatio, NegativeThrustReturnsZero) {
    auto s = make_baseline();
    s.thrust_max_N = -100.0;
    EXPECT_DOUBLE_EQ(compute_tw_ratio_liftoff(s), 0.0);
}

TEST(DesignTwRatio, ZeroMassReturnsZero) {
    auto s = make_baseline();
    s.mass_dry_kg        = 0.0;
    s.mass_propellant_kg = 0.0;
    EXPECT_DOUBLE_EQ(compute_tw_ratio_liftoff(s), 0.0);
}

// ---------------------------------------------------------------------------
// 6. Fraction outside [0,1] is clamped (caller-friendly)
// ---------------------------------------------------------------------------
TEST(DesignTwRatio, FractionAboveOneClampedToOne) {
    const auto s = make_baseline();
    EXPECT_DOUBLE_EQ(compute_tw_ratio(s, 1.5), compute_tw_ratio(s, 1.0));
}

TEST(DesignTwRatio, FractionBelowZeroClampedToZero) {
    const auto s = make_baseline();
    EXPECT_DOUBLE_EQ(compute_tw_ratio(s, -0.5), compute_tw_ratio(s, 0.0));
}

// ---------------------------------------------------------------------------
// Payload regression — payload_mass_kg is METADATA ONLY (not summed)
//
// mass_dry_kg already includes the warhead (catalog convention). The
// payload_mass_kg field is metadata-only and is NOT added to
// total_dry_mass_kg or total_mass_kg. These tests pin the contract:
//   1. payload=0 ⇒ bit-exact match with legacy 2-component math (Rule #20)
//   2. payload>0 ⇒ NO effect on T/W (metadata only, not summed)
//   3. total_dry_mass_kg = mass_dry_kg (payload NOT added)
// ---------------------------------------------------------------------------
TEST(DesignTwRatio, PayloadZeroIsBitExactLegacy) {
    auto s = make_baseline();
    s.payload_mass_kg = 0.0;
    // The formula is T / ((m_dry + f·m_prop) · g₀). With payload=0,
    // total_dry_mass_kg ≡ mass_dry_kg, so every output equals the
    // legacy analytical expression.
    EXPECT_DOUBLE_EQ(
        compute_tw_ratio_liftoff(s),
        s.thrust_max_N / ((s.mass_dry_kg + s.mass_propellant_kg) * G0));
    EXPECT_DOUBLE_EQ(
        compute_tw_ratio_burnout(s),
        s.thrust_max_N / (s.mass_dry_kg * G0));
}

TEST(DesignTwRatio, PayloadDoesNotAffectLiftoffTW) {
    auto s = make_baseline();
    const double tw_no_payload = compute_tw_ratio_liftoff(s);
    s.payload_mass_kg = 40.0;  // metadata only — should NOT change T/W
    const double tw_with_payload = compute_tw_ratio_liftoff(s);
    // payload_mass_kg is metadata only; it must NOT affect T/W.
    EXPECT_DOUBLE_EQ(tw_with_payload, tw_no_payload);
    // Exact value: T / ((m_dry + m_prop) · g₀) — payload NOT added.
    const double expected = s.thrust_max_N /
        ((s.mass_dry_kg + s.mass_propellant_kg) * G0);
    EXPECT_DOUBLE_EQ(tw_with_payload, expected);
}

TEST(DesignTwRatio, PayloadDoesNotAffectBurnoutTW) {
    auto s = make_baseline();
    const double tw_burnout_no_payload = compute_tw_ratio_burnout(s);
    s.payload_mass_kg = 40.0;
    const double tw_burnout_with_payload = compute_tw_ratio_burnout(s);
    // payload_mass_kg is metadata only; it must NOT affect burnout T/W.
    EXPECT_DOUBLE_EQ(tw_burnout_with_payload, tw_burnout_no_payload);
    const double expected = s.thrust_max_N /
        (s.mass_dry_kg * G0);
    EXPECT_DOUBLE_EQ(tw_burnout_with_payload, expected);
}

TEST(DesignTwRatio, PayloadNotSummedInTotalMassHelper) {
    DesignSpec s;
    s.mass_dry_kg        = 80.0;
    s.mass_propellant_kg = 50.0;
    s.payload_mass_kg    = 25.0;
    // total_dry_mass_kg = mass_dry_kg (payload NOT added)
    EXPECT_DOUBLE_EQ(total_dry_mass_kg(s), 80.0);
    // total_mass_kg(fraction) = dry + f·prop (payload NOT added)
    EXPECT_DOUBLE_EQ(total_mass_kg(s, 1.0), 130.0);   // liftoff
    EXPECT_DOUBLE_EQ(total_mass_kg(s, 0.0), 80.0);    // burnout
    EXPECT_DOUBLE_EQ(total_mass_kg(s, 0.5), 105.0);   // mid-burn
    // Out-of-range fraction is clamped (Rule #32 envelope).
    EXPECT_DOUBLE_EQ(total_mass_kg(s, 2.0), total_mass_kg(s, 1.0));
    EXPECT_DOUBLE_EQ(total_mass_kg(s, -0.5), total_mass_kg(s, 0.0));
}

TEST(DesignTwRatio, RealWorldAtgmExampleMassDryIncludesWarhead) {
    // The F12 example: a 5 kN ATGM (5000 N thrust). mass_dry = 170 kg
    // (12 kg structure + 158 kg warhead, warhead INCLUDED in dry mass).
    // Propellant = 4 kg. T/W = 5000/(174·g₀) ≈ 2.93 — physics-honest.
    DesignSpec s;
    s.mass_dry_kg        = 170.0;  // structure + warhead
    s.mass_propellant_kg = 4.0;
    s.payload_mass_kg    = 0.0;    // metadata only (warhead already in dry)
    s.thrust_max_N       = 5000.0;
    s.burn_time_s        = 6.0;
    const double tw_liftoff = compute_tw_ratio_liftoff(s);
    // Real ATGMs deliver T/W ≈ 1.5-3.5 at liftoff.
    EXPECT_NEAR(tw_liftoff, 2.93, 0.05);
    EXPECT_LT(tw_liftoff, 5.0);
    EXPECT_GT(tw_liftoff, 1.0);   // still strong enough to lift off
}
