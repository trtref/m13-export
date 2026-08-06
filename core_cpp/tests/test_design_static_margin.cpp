// SPDX-License-Identifier: Apache-2.0
// test_design_static_margin.cpp — Barrowman analytical sanity tests.
//
// These are NOT bit-exact golden tests (Barrowman is an approximation).
// They verify:
//   1. Stable preset rocket → positive static margin
//   2. CG forward → margin increases (stability test)
//   3. Tail fins removed → margin collapses to body-only (always negative)
//   4. Doubling fin span → margin increases
//   5. Wet vs dry CG → margin difference predictable

#include <gtest/gtest.h>

#include "jihad/design/design_spec.hpp"
#include "jihad/design/static_margin.hpp"

using namespace jihad::design;

// Helper: construct a known-stable tactical preset ~2.0 cal margin
static DesignSpec make_stable_preset() {
    DesignSpec s;
    s.nose.shape           = NoseShape::Ogive;
    s.nose.length_m        = 0.30;
    s.nose.base_diameter_m = 0.155;

    s.body.length_m        = 1.70;
    s.body.diameter_m      = 0.155;

    s.fins_tail.count                = 4;
    s.fins_tail.root_chord_m         = 0.20;
    s.fins_tail.tip_chord_m          = 0.10;
    s.fins_tail.semi_span_m          = 0.12;
    s.fins_tail.sweep_length_m       = 0.05;
    s.fins_tail.position_from_nose_m = 1.78;  // root LE near tail

    s.has_canard           = false;
    s.mass_dry_kg          = 80.0;
    s.mass_propellant_kg   = 50.0;
    s.xcg_dry_m            = 1.10;
    s.xcg_full_m           = 1.30;
    s.thrust_max_N         = 1900.0;
    s.burn_time_s          = 6.0;
    return s;
}

// ---------------------------------------------------------------------------
// 1. Sanity: stable preset → positive margin in BOTH tank states.
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, StablePresetIsPositiveBothTankStates) {
    const auto spec = make_stable_preset();

    const double sm_full = compute_static_margin_calibers_full_tank(spec);
    const double sm_dry  = compute_static_margin_calibers_dry(spec);

    EXPECT_GT(sm_full, 0.5);
    EXPECT_LT(sm_full, 5.0);  // sanity upper bound
    EXPECT_GT(sm_dry,  0.5);
    EXPECT_LT(sm_dry,  5.0);
}

// ---------------------------------------------------------------------------
// 2. Wet (full-tank) CG is more aft → margin is LESS than dry case.
//    This is the canonical "design-critical case" warning.
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, FullTankIsWorseThanDry) {
    const auto spec = make_stable_preset();

    const double sm_full = compute_static_margin_calibers_full_tank(spec);
    const double sm_dry  = compute_static_margin_calibers_dry(spec);

    // Full tank → CG more aft (xcg_full > xcg_dry) → CP-CG distance smaller.
    EXPECT_LT(sm_full, sm_dry);

    // The difference should be (xcg_full - xcg_dry) / d_ref calibers.
    const double expected_delta_cal = (spec.xcg_full_m - spec.xcg_dry_m) / spec.body.diameter_m;
    EXPECT_NEAR(sm_dry - sm_full, expected_delta_cal, 1e-12);
}

// ---------------------------------------------------------------------------
// 3. Removing fins entirely → CP collapses to nose alone (very forward) →
//    margin becomes deeply NEGATIVE for any reasonable CG. (Body alone is
//    aerodynamically unstable — every model rocket beginner learns this.)
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, RemovingFinsMakesUnstable) {
    auto spec = make_stable_preset();
    spec.fins_tail.count = 0;  // remove fins

    const double sm = compute_static_margin_calibers_full_tank(spec);
    EXPECT_LT(sm, -1.0);  // deeply negative
}

// ---------------------------------------------------------------------------
// 4. Doubling fin semi-span → larger CN_α_fins → CP shifts aft → margin
//    increases.
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, BiggerFinsImproveMargin) {
    const auto spec_baseline = make_stable_preset();
    auto spec_big_fins       = spec_baseline;
    spec_big_fins.fins_tail.semi_span_m *= 2.0;

    const double sm_baseline = compute_static_margin_calibers_full_tank(spec_baseline);
    const double sm_big      = compute_static_margin_calibers_full_tank(spec_big_fins);

    EXPECT_GT(sm_big, sm_baseline);
}

// ---------------------------------------------------------------------------
// 5. Moving CG forward → margin increases by exactly Δx / d_ref calibers.
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, ForwardCgIncreasesMarginLinearly) {
    auto spec = make_stable_preset();

    const double sm_orig = compute_static_margin_calibers_full_tank(spec);

    const double dx = -0.10;  // shift CG forward 10 cm
    spec.xcg_full_m += dx;

    const double sm_new = compute_static_margin_calibers_full_tank(spec);
    const double expected = sm_orig - dx / spec.body.diameter_m;
    EXPECT_NEAR(sm_new, expected, 1e-12);
}

// ---------------------------------------------------------------------------
// 6. Nose-shape switching changes x_cp slightly but keeps the sign.
//    Conical (k=2/3) shifts CP back → margin smaller than ogive (k=0.466).
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, ConicalNoseHasMoreAftCpThanOgive) {
    auto spec_ogive   = make_stable_preset();
    auto spec_conical = make_stable_preset();
    spec_ogive.nose.shape   = NoseShape::Ogive;
    spec_conical.nose.shape = NoseShape::Conical;

    const auto r_ogive   = compute_static_margin(spec_ogive,   1.0);
    const auto r_conical = compute_static_margin(spec_conical, 1.0);

    // Conical x_cp_nose = 0.6666 * L_n  >  ogive x_cp_nose = 0.466 * L_n
    // Net x_cp_total is weighted; conical should be slightly aft of ogive.
    EXPECT_GT(r_conical.x_cp_m_from_nose, r_ogive.x_cp_m_from_nose);
}

// ---------------------------------------------------------------------------
// 7. Adding canard fins forward → CP moves FORWARD (toward nose) → margin
//    DECREASES (canards are destabilizing).
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, ForwardCanardDecreasesMargin) {
    auto spec = make_stable_preset();
    const double sm_no_canard = compute_static_margin_calibers_full_tank(spec);

    spec.has_canard                       = true;
    spec.fins_canard                      = spec.fins_tail;       // same shape
    spec.fins_canard.position_from_nose_m = 0.40;                 // forward

    const double sm_with_canard = compute_static_margin_calibers_full_tank(spec);

    EXPECT_LT(sm_with_canard, sm_no_canard);
}

// ---------------------------------------------------------------------------
// 8. The intermediate AeroContribution structures expose meaningful values
//    for diagnostics / overlay panels.
// ---------------------------------------------------------------------------
TEST(DesignStaticMargin, NoseContributionMatchesShapeTable) {
    NoseConeGeom n;
    n.length_m        = 1.0;
    n.base_diameter_m = 0.155;

    n.shape = NoseShape::Conical;
    auto c1 = nose_contribution(n);
    EXPECT_DOUBLE_EQ(c1.CN_alpha_per_rad, 2.0);
    EXPECT_NEAR(c1.x_cp_m_from_nose, 2.0/3.0, 1e-12);

    n.shape = NoseShape::Ogive;
    auto c2 = nose_contribution(n);
    EXPECT_NEAR(c2.x_cp_m_from_nose, 0.466, 1e-12);

    n.shape = NoseShape::Parabolic;
    auto c3 = nose_contribution(n);
    EXPECT_DOUBLE_EQ(c3.x_cp_m_from_nose, 0.5);

    n.shape = NoseShape::VonKarman;
    auto c4 = nose_contribution(n);
    EXPECT_DOUBLE_EQ(c4.x_cp_m_from_nose, 0.5);
}
