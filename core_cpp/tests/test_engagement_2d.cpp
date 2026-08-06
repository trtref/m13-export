// SPDX-License-Identifier: Apache-2.0
//
// test_engagement_2d.cpp — Zarchan Ch.2 engagement anchor.
//
// Validates the flight PN law (jihad::gnc::ProportionalNavigationGuidance)
// against Zarchan "Tactical and Strategic Missile Guidance" Chapter 2 by
// running the textbook two-dimensional point-mass engagement (Listing 2.1)
// to the point of closest approach and checking the published results:
//
//   Case A — 20° heading error, N'=4, non-maneuvering target:
//     near-zero miss; acceleration profile monotonically DECREASING; the
//     initial command equals the Ch.2 closed-form  V_M·HE·N'/t_F.
//   Case A' — N'=5: removes heading error faster ⇒ larger initial accel.
//   Case B — 3 g target maneuver, N'=4, no heading error:
//     near-zero miss; acceleration profile monotonically INCREASING; peak
//     significantly above 3 g and below the linearized bound N'/(N'-2)·n_T.
//
// Coverage map (Rule #29 essential tests for DAL ≥ B guidance):
//   #2 Industry baseline — Zarchan Ch.2 Listing 2.1 + closed-form solutions
//   #9 Reproducibility   — same inputs → bit-identical outputs (Rule #20)
//
// @req SR-DSN-ENGAGEMENT-2D-001 Reproduce Zarchan Ch.2 engagement methodology
// @req SR-DSN-ENGAGEMENT-2D-002 Anchor flight PN against Zarchan Ch.2 results
//
// Frozen regression mirrors:
//   core_cpp/tests/baselines/proportional_navigation/
//       pn_engagement_2d.csv
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <cstddef>
#include <vector>

#include "jihad/design/engagement_2d.hpp"

using jihad::Scalar;
using jihad::design::run_engagement_2d;
using jihad::design::pn_heading_error_accel;
using jihad::design::pn_maneuver_accel;
using jihad::design::Engagement2DConfig;
using jihad::design::Engagement2DResult;

namespace {

constexpr Scalar kPi = 3.14159265358979323846;
constexpr Scalar kDegToRad = kPi / 180.0;
constexpr Scalar kGravityFtS2 = 32.2;  // Zarchan's g for the g-conversion

// Mean of the accel history over [lo_frac, hi_frac] of the sample count.
Scalar mean_accel_window(const Engagement2DResult& r, double lo_frac,
                         double hi_frac) {
    const std::size_t n = r.history.size();
    if (n == 0) return 0.0;
    const std::size_t lo = static_cast<std::size_t>(lo_frac * n);
    const std::size_t hi = static_cast<std::size_t>(hi_frac * n);
    Scalar sum = 0.0;
    std::size_t count = 0;
    for (std::size_t i = lo; i < hi && i < n; ++i) {
        sum += r.history[i].accel;
        ++count;
    }
    return count ? sum / static_cast<Scalar>(count) : 0.0;
}

Engagement2DConfig headingErrorCase(Scalar nav_ratio) {
    Engagement2DConfig c;  // Listing 2.1 default geometry.
    c.missile_speed = 3000.0;
    c.target_speed = 1000.0;
    c.nav_ratio = nav_ratio;
    c.heading_error_rad = -20.0 * kDegToRad;  // HEDEG = -20
    c.target_accel = 0.0;
    c.target_heading_rad = 0.0;
    return c;
}

Engagement2DConfig maneuverCase(Scalar nav_ratio) {
    Engagement2DConfig c;
    c.missile_speed = 3000.0;
    c.target_speed = 1000.0;
    c.nav_ratio = nav_ratio;
    c.heading_error_rad = 0.0;             // on the collision triangle
    c.target_accel = 3.0 * kGravityFtS2;   // XNT = 96.6 ft/s² = 3 g
    c.target_heading_rad = 0.0;
    return c;
}

}  // namespace

// ===========================================================================
// Case A — 20° heading error, N'=4 (Zarchan Fig. 2.2 / 2.3 / 2.7)
// ===========================================================================
TEST(Engagement2D, HeadingError_N4_NearZeroMiss_DecreasingProfile) {
    const auto r = run_engagement_2d(headingErrorCase(4.0));

    ASSERT_TRUE(r.intercepted) << "CPA must be reached (V_c sign change)";
    // With unlimited available acceleration the miss is ~0 (Zarchan: no miss
    // due to heading error when the missile has sufficient accel).
    EXPECT_LT(r.miss_distance, 5.0)
        << "heading-error miss must be ~0 ft, got " << r.miss_distance;

    // Monotonically DECREASING: the command starts at its peak and decays.
    EXPECT_LE(r.peak_accel, r.initial_accel * 1.02)
        << "peak should equal the initial command (decreasing profile)";
    const Scalar head = mean_accel_window(r, 0.0, 0.33);
    const Scalar tail = mean_accel_window(r, 0.66, 1.0);
    EXPECT_GT(head, tail) << "accel must decay over the flight (Zarchan Fig 2.3)";

    // Closed-form anchor (Zarchan Ch.2): n_c(0) = V_M·HE·N'/t_F.
    const Scalar tf = r.time_of_intercept;
    const Scalar closed_form =
        pn_heading_error_accel(3000.0, 20.0 * kDegToRad, 4.0, tf, 0.0);
    EXPECT_NEAR(r.initial_accel, closed_form, 0.20 * closed_form)
        << "initial accel must match Zarchan closed form within 20% "
        << "(nonlinear vs linearized); sim=" << r.initial_accel
        << " closed-form=" << closed_form << " tF=" << tf;
}

TEST(Engagement2D, HeadingError_N5_RemovesErrorFaster) {
    const auto r4 = run_engagement_2d(headingErrorCase(4.0));
    const auto r5 = run_engagement_2d(headingErrorCase(5.0));
    ASSERT_TRUE(r4.intercepted);
    ASSERT_TRUE(r5.intercepted);
    // Zarchan Fig 2.3: higher N' takes out heading error faster ⇒ larger
    // initial acceleration.
    EXPECT_GT(r5.initial_accel, r4.initial_accel)
        << "N'=5 must demand more initial accel than N'=4";
    EXPECT_LT(r5.miss_distance, 5.0);
}

// ===========================================================================
// Case B — 3 g target maneuver, N'=4 (Zarchan Fig. 2.4 / 2.5 / 2.8)
// ===========================================================================
TEST(Engagement2D, Maneuver_3g_N4_NearZeroMiss_IncreasingProfile) {
    const auto r = run_engagement_2d(maneuverCase(4.0));

    ASSERT_TRUE(r.intercepted) << "CPA must be reached against the turn";
    EXPECT_LT(r.miss_distance, 5.0)
        << "maneuver miss must be ~0 ft, got " << r.miss_distance;

    // Monotonically INCREASING: starts near zero (on collision triangle),
    // grows through the flight (Zarchan Fig 2.5).
    EXPECT_LT(r.initial_accel, 0.5 * r.peak_accel)
        << "initial command must be far below the peak (increasing profile)";
    const Scalar head = mean_accel_window(r, 0.0, 0.33);
    const Scalar tail = mean_accel_window(r, 0.66, 1.0);
    EXPECT_GT(tail, head) << "accel must grow over the flight (Zarchan Fig 2.5)";

    // Zarchan Ch.2: peak required accel is significantly higher than the 3 g
    // target maneuver, and the nonlinear value stays below the linearized
    // closed-form bound  N'/(N'-2)·n_T  (Zarchan Fig 2.8: linear overestimates).
    const Scalar three_g = 3.0 * kGravityFtS2;
    const Scalar linear_bound = pn_maneuver_accel(
        4.0, three_g, r.time_of_intercept, r.time_of_intercept);  // = 2·n_T
    EXPECT_GT(r.peak_accel, three_g)
        << "peak accel must exceed the 3 g maneuver";
    EXPECT_LE(r.peak_accel, linear_bound * 1.05)
        << "nonlinear peak must not exceed the linearized bound (Fig 2.8); "
        << "peak=" << r.peak_accel << " bound=" << linear_bound;
}

TEST(Engagement2D, Maneuver_N5_LessAccelThanN4) {
    const auto r4 = run_engagement_2d(maneuverCase(4.0));
    const auto r5 = run_engagement_2d(maneuverCase(5.0));
    ASSERT_TRUE(r4.intercepted);
    ASSERT_TRUE(r5.intercepted);
    // Zarchan Fig 2.5: higher navigation ratio needs less accel for a
    // maneuvering target.
    EXPECT_LT(r5.peak_accel, r4.peak_accel)
        << "N'=5 must need less peak accel than N'=4 for a maneuver";
}

// ===========================================================================
// N'=2 removable singularity in the maneuver closed-form (Zarchan Ch.2).
// The general form N'/(N'-2)·[1 - x^(N'-2)]·n_T is 0/0 at N'=2; L'Hôpital gives
//   lim_{N'→2} n_c = -2·ln(x)·n_T,  x = (t_F - t)/t_F.
// Regression for the pre-fix NaN (audit issue #3).
// ===========================================================================
TEST(Engagement2D, ManeuverAccel_NavRatio2_FiniteNotNaN) {
    const Scalar n_T = 3.0 * kGravityFtS2;
    const Scalar tf = 10.0;
    // Interior of the engagement [0, t_F): every sample must be finite.
    for (Scalar t = 0.0; t < tf - 1e-6; t += 0.5) {
        const Scalar a = pn_maneuver_accel(2.0, n_T, tf, t);
        EXPECT_TRUE(std::isfinite(a))
            << "N'=2 maneuver accel must be finite (no 0/0 NaN), t=" << t;
        EXPECT_GE(a, 0.0) << "required accel is non-negative, t=" << t;
    }
}

TEST(Engagement2D, ManeuverAccel_NavRatio2_MatchesLHopitalLimit) {
    const Scalar n_T = 3.0 * kGravityFtS2;
    const Scalar tf = 10.0;
    for (const Scalar t : {2.0, 5.0, 8.0}) {
        const Scalar x = 1.0 - t / tf;
        const Scalar expected = -2.0 * std::log(x) * n_T;  // L'Hôpital limit
        const Scalar got = pn_maneuver_accel(2.0, n_T, tf, t);
        EXPECT_NEAR(got, expected, 1e-9 * (1.0 + std::abs(expected)))
            << "N'=2 must equal -2·ln(x)·n_T, t=" << t;
    }
}

TEST(Engagement2D, ManeuverAccel_NavRatio2_ContinuousWithGeneralForm) {
    // The N'=2 limit branch must agree with the general form just outside the
    // band (Zarchan: N'=1.99 / 2.01 already approximate the limit).
    const Scalar n_T = 96.6;
    const Scalar tf = 10.0;
    const Scalar t = 5.0;
    const Scalar at_2     = pn_maneuver_accel(2.0,    n_T, tf, t);  // limit
    const Scalar above_2  = pn_maneuver_accel(2.0011, n_T, tf, t);  // general
    const Scalar below_2  = pn_maneuver_accel(1.9989, n_T, tf, t);  // general
    EXPECT_NEAR(at_2, above_2, 0.01 * at_2)
        << "limit must match general form just above 2";
    EXPECT_NEAR(at_2, below_2, 0.01 * at_2)
        << "limit must match general form just below 2";
}

TEST(Engagement2D, ManeuverAccel_NavRatio2_IncreasesTowardIntercept) {
    // Zarchan Fig 2.10: the maneuver accel demand grows through the flight and
    // (for N'=2) diverges at intercept.
    const Scalar n_T = 96.6;
    const Scalar tf = 10.0;
    const Scalar early = pn_maneuver_accel(2.0, n_T, tf, 1.0);
    const Scalar mid   = pn_maneuver_accel(2.0, n_T, tf, 5.0);
    const Scalar late  = pn_maneuver_accel(2.0, n_T, tf, 9.0);
    EXPECT_LT(early, mid);
    EXPECT_LT(mid, late) << "N'=2 maneuver accel must increase toward intercept";
}

// ===========================================================================
// Reproducibility (Rule #20 / #29 essential #9) — no RNG, no wall clock.
// ===========================================================================
TEST(Engagement2D, Deterministic_SameInputsSameOutputs) {
    const auto a = run_engagement_2d(headingErrorCase(4.0));
    const auto b = run_engagement_2d(headingErrorCase(4.0));
    EXPECT_EQ(a.miss_distance, b.miss_distance);
    EXPECT_EQ(a.time_of_intercept, b.time_of_intercept);
    EXPECT_EQ(a.peak_accel, b.peak_accel);
    EXPECT_EQ(a.initial_accel, b.initial_accel);
}

// ===========================================================================
// Frozen regression — guards against silent drift (Rule #19). Values are
// produced by run_engagement_2d (feet / ft·s⁻²) and mirrored in
//   core_cpp/tests/baselines/proportional_navigation/
//       pn_engagement_2d.csv
// Tolerances catch any structural/algorithm change while tolerating cross-
// compiler floating-point noise (same-build reproducibility is bit-exact —
// see Engagement2D.Deterministic_SameInputsSameOutputs).
// ===========================================================================
TEST(Engagement2D, FrozenRegression_HeadingError_N4) {
    const auto r = run_engagement_2d(headingErrorCase(4.0));
    EXPECT_NEAR(r.time_of_intercept, 10.5835686277, 1e-3)
        << "drift — re-harvest + update the CSV if the model legitimately "
           "changed (see baselines/proportional_navigation/)";
    EXPECT_LT(r.miss_distance, 1e-3);                  // ~0 (8.5e-9 ft)
    EXPECT_NEAR(r.peak_accel, 391.860467357, 0.3);    // ft/s² (12.17 g)
}

TEST(Engagement2D, FrozenRegression_Maneuver_N4) {
    const auto r = run_engagement_2d(maneuverCase(4.0));
    EXPECT_NEAR(r.time_of_intercept, 10.4502809476, 1e-3);
    EXPECT_LT(r.miss_distance, 1e-2);                  // ~0 (2.2e-3 ft)
    EXPECT_NEAR(r.peak_accel, 143.826835228, 0.3);    // ft/s² (4.47 g)
}
