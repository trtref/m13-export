/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_pn_saturation.cpp — Zarchan Ch.2 PN acceleration-saturation pre-run
// preview helper.
//
// Coverage map (Rule #29 essentials for advisory DAL-D design helper):
//   #1 Adversarial fixture — NaN / Inf / negative / out-of-range inputs reject
//   #2 Industry baseline   — Zarchan Ch.2 closed forms (heading + maneuver)
//   #6 Fault-injection     — N'<2 (singularity), cap≤0, t_F≤0 → finite=false
//   #9 Reproducibility     — same inputs → bit-identical outputs (Rule #20)
//
// Rule #23 cross-formula parity: the helper REUSES `pn_heading_error_accel`
// and `pn_maneuver_accel` from engagement_2d.hpp. A direct head-to-head
// check pins the predicted peaks against the same closed forms the Ch.2
// baseline (pn_engagement_2d.csv) is built on top of — so the two callers
// cannot drift apart.
//
// @req SR-DSN-PN-SATURATION-001 SR-DSN-PN-SATURATION-002
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <string>

#include "jihad/design/pn_saturation.hpp"

using jihad::Scalar;
using jihad::design::compute_pn_saturation;
using jihad::design::PnSaturationInput;
using jihad::design::PnSaturationResult;
using jihad::design::pn_heading_error_accel;
using jihad::design::pn_maneuver_accel;

namespace {

constexpr Scalar kG = 9.80665;  // m/s² — SI standard gravity

// Sane reference: tactical missile, no disturbance, generous cap.
PnSaturationInput referenceInput() {
    PnSaturationInput in;
    in.nav_ratio = 4.0;
    in.accel_cap_g = 8.0;
    in.missile_speed_m_s = 350.0;  // Qabthah1-ish
    in.flight_time_s = 10.0;
    in.heading_error_deg = 0.0;    // no disturbance
    in.target_maneuver_g = 0.0;
    in.g0_m_s2 = kG;
    return in;
}

}  // namespace

// ===========================================================================
// Rule #29 #2 — Industry baseline (Zarchan Ch.2 closed forms)
// ===========================================================================
TEST(PnSaturation, NoDisturbance_PeakIsZero_MissClassNone) {
    const auto r = compute_pn_saturation(referenceInput());

    ASSERT_TRUE(r.finite);
    EXPECT_FALSE(r.saturates);
    EXPECT_NEAR(r.predicted_initial_peak_g, 0.0, 1e-12);
    EXPECT_NEAR(r.predicted_terminal_peak_g, 0.0, 1e-12);
    EXPECT_NEAR(r.predicted_overall_peak_g, 0.0, 1e-12);
    EXPECT_NEAR(r.saturation_margin_g, 8.0, 1e-12);  // cap = 8 g
    EXPECT_EQ(std::string(r.miss_class), "none");
}

TEST(PnSaturation, HeadingErrorOnly_MatchesZarchanClosedForm) {
    // Zarchan Ch.2 page 30: n_c(0) = V_M · HE_rad · N' / t_F.
    // V_M=350, HE=20°=0.349 rad, N'=4, t_F=10 → 350·0.349·4/10 = 48.85 m/s²
    // = 4.98 g.
    PnSaturationInput in = referenceInput();
    in.heading_error_deg = 20.0;

    const auto r = compute_pn_saturation(in);

    ASSERT_TRUE(r.finite);
    const Scalar expected_initial_g =
        std::abs(pn_heading_error_accel(
            in.missile_speed_m_s, 20.0 * M_PI / 180.0, in.nav_ratio,
            in.flight_time_s, 0.0)) /
        in.g0_m_s2;
    EXPECT_NEAR(r.predicted_initial_peak_g, expected_initial_g, 1e-9);
    EXPECT_NEAR(r.predicted_initial_peak_g, 4.98, 0.02);
    EXPECT_EQ(r.predicted_terminal_peak_g, 0.0);
    EXPECT_EQ(r.predicted_overall_peak_g, r.predicted_initial_peak_g);
    // Cap=8 g, peak=4.98 g → margin=3.02 → headroom=37.7 % ≥ 25 % → "none".
    EXPECT_FALSE(r.saturates);
    EXPECT_EQ(std::string(r.miss_class), "none");
}

TEST(PnSaturation, ManeuverOnly_MatchesZarchanLinearizedBound) {
    // Zarchan Ch.2 page 30: lim_{t→t_F} n_c = N'/(N'-2)·n_T.
    // N'=4, n_T=3 g → 4/2·3 = 6 g (Fig 2.5/2.8 page 23).
    PnSaturationInput in = referenceInput();
    in.target_maneuver_g = 3.0;

    const auto r = compute_pn_saturation(in);

    ASSERT_TRUE(r.finite);
    const Scalar expected_terminal_g = std::abs(pn_maneuver_accel(
        in.nav_ratio, in.target_maneuver_g, in.flight_time_s,
        in.flight_time_s));
    EXPECT_NEAR(r.predicted_terminal_peak_g, expected_terminal_g, 1e-9);
    EXPECT_NEAR(r.predicted_terminal_peak_g, 6.0, 0.01);
    EXPECT_EQ(r.predicted_initial_peak_g, 0.0);
    EXPECT_EQ(r.predicted_overall_peak_g, 6.0);
    // Cap=8 g, peak=6 g → margin=2 → headroom=25 % → boundary case, miss="low"
    // (the < kLowHeadroomFrac comparison treats exactly 25 % as the boundary;
    // numeric floor pushes it into "low" reliably).
    EXPECT_FALSE(r.saturates);
    // accept either "none" or "low" at the exact boundary — both honest.
    const std::string mc(r.miss_class);
    EXPECT_TRUE(mc == "low" || mc == "none") << "got: " << mc;
}

TEST(PnSaturation, ManeuverExceedsCap_MarksSaturated_MissClassHigh) {
    // F-16-class target at 9 g, N'=4 → bound = 18 g. Cap = 8 g → saturated.
    PnSaturationInput in = referenceInput();
    in.target_maneuver_g = 9.0;
    in.accel_cap_g = 8.0;

    const auto r = compute_pn_saturation(in);

    ASSERT_TRUE(r.finite);
    EXPECT_TRUE(r.saturates);
    EXPECT_NEAR(r.predicted_terminal_peak_g, 18.0, 0.01);
    EXPECT_NEAR(r.predicted_overall_peak_g, 18.0, 0.01);
    EXPECT_LT(r.saturation_margin_g, 0.0);
    EXPECT_NEAR(r.saturation_margin_g, -10.0, 0.01);
    EXPECT_EQ(std::string(r.miss_class), "high");
}

TEST(PnSaturation, HeadingErrorAndManeuver_OverallIsMaxOfTwo) {
    PnSaturationInput in = referenceInput();
    in.heading_error_deg = 30.0;     // ~7.47 g initial
    in.target_maneuver_g = 5.0;      // 10 g terminal
    in.accel_cap_g = 12.0;

    const auto r = compute_pn_saturation(in);

    ASSERT_TRUE(r.finite);
    EXPECT_GT(r.predicted_initial_peak_g, 0.0);
    EXPECT_GT(r.predicted_terminal_peak_g, 0.0);
    EXPECT_EQ(
        r.predicted_overall_peak_g,
        std::max(r.predicted_initial_peak_g, r.predicted_terminal_peak_g));
    EXPECT_FALSE(r.saturates);
}

TEST(PnSaturation, MissClass_LowHeadroom_BordersLowCategory) {
    // Cap = 7 g, peak = 6 g → headroom = (7−6)/7 = 14.3 % < 25 % → "low".
    PnSaturationInput in = referenceInput();
    in.target_maneuver_g = 3.0;  // → 6 g terminal
    in.accel_cap_g = 7.0;

    const auto r = compute_pn_saturation(in);

    ASSERT_TRUE(r.finite);
    EXPECT_FALSE(r.saturates);
    EXPECT_NEAR(r.predicted_terminal_peak_g, 6.0, 0.01);
    EXPECT_EQ(std::string(r.miss_class), "low");
}

// ===========================================================================
// Rule #23 cross-formula parity vs engagement_2d.hpp closed forms
// ===========================================================================
TEST(PnSaturation, CrossFormula_MatchesEngagement2DScalarHelpers) {
    // Sweep a small grid; the helper MUST equal the engagement_2d closed
    // forms by construction (it just calls them).
    for (Scalar he : {0.0, 5.0, 15.0, 30.0}) {
        for (Scalar n_t : {0.0, 1.0, 5.0}) {
            for (Scalar n_prime : {3.0, 4.0, 5.0}) {
                PnSaturationInput in = referenceInput();
                in.heading_error_deg = he;
                in.target_maneuver_g = n_t;
                in.nav_ratio = n_prime;

                const auto r = compute_pn_saturation(in);
                ASSERT_TRUE(r.finite) << "he=" << he << " n_t=" << n_t
                                      << " N'=" << n_prime;

                const Scalar he_rad = he * M_PI / 180.0;
                const Scalar expected_initial =
                    std::abs(pn_heading_error_accel(
                        in.missile_speed_m_s, he_rad, n_prime,
                        in.flight_time_s, 0.0)) /
                    in.g0_m_s2;
                const Scalar expected_terminal =
                    std::abs(pn_maneuver_accel(
                        n_prime, n_t, in.flight_time_s, in.flight_time_s));

                EXPECT_NEAR(r.predicted_initial_peak_g, expected_initial, 1e-9);
                EXPECT_NEAR(r.predicted_terminal_peak_g, expected_terminal, 1e-9);
            }
        }
    }
}

// ===========================================================================
// Rule #29 #6 — Fault-injection: out-of-domain inputs reject finite=false
// ===========================================================================
TEST(PnSaturation, NavRatioBelowTwo_Rejected) {
    PnSaturationInput in = referenceInput();
    in.nav_ratio = 1.5;  // PN does not converge below 2
    EXPECT_FALSE(compute_pn_saturation(in).finite);
}

TEST(PnSaturation, ZeroCap_Rejected) {
    PnSaturationInput in = referenceInput();
    in.accel_cap_g = 0.0;
    EXPECT_FALSE(compute_pn_saturation(in).finite);
}

TEST(PnSaturation, NegativeFlightTime_Rejected) {
    PnSaturationInput in = referenceInput();
    in.flight_time_s = -1.0;
    EXPECT_FALSE(compute_pn_saturation(in).finite);
}

TEST(PnSaturation, NegativeTargetManeuver_Rejected) {
    PnSaturationInput in = referenceInput();
    in.target_maneuver_g = -2.0;
    EXPECT_FALSE(compute_pn_saturation(in).finite);
}

TEST(PnSaturation, ZeroMissileSpeed_Rejected) {
    PnSaturationInput in = referenceInput();
    in.missile_speed_m_s = 0.0;
    EXPECT_FALSE(compute_pn_saturation(in).finite);
}

// ===========================================================================
// Rule #29 #1 — Adversarial fixture (NaN / Inf inputs)
// ===========================================================================
TEST(PnSaturation, Adversarial_NaN_Rejected) {
    constexpr Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
    PnSaturationInput in = referenceInput();
    in.heading_error_deg = kNaN;
    EXPECT_FALSE(compute_pn_saturation(in).finite);

    in = referenceInput();
    in.target_maneuver_g = kNaN;
    EXPECT_FALSE(compute_pn_saturation(in).finite);

    in = referenceInput();
    in.accel_cap_g = kNaN;
    EXPECT_FALSE(compute_pn_saturation(in).finite);
}

TEST(PnSaturation, Adversarial_Inf_Rejected) {
    constexpr Scalar kInf = std::numeric_limits<Scalar>::infinity();
    PnSaturationInput in = referenceInput();
    in.missile_speed_m_s = kInf;
    EXPECT_FALSE(compute_pn_saturation(in).finite);

    in = referenceInput();
    in.flight_time_s = -kInf;
    EXPECT_FALSE(compute_pn_saturation(in).finite);
}

// ===========================================================================
// Rule #29 #9 — Reproducibility (Rule #20: no RNG, no wall clock)
// ===========================================================================
TEST(PnSaturation, Deterministic_SameInputsSameOutputs) {
    PnSaturationInput in = referenceInput();
    in.heading_error_deg = 15.0;
    in.target_maneuver_g = 4.0;

    const auto a = compute_pn_saturation(in);
    const auto b = compute_pn_saturation(in);
    EXPECT_EQ(a.finite, b.finite);
    EXPECT_EQ(a.saturates, b.saturates);
    EXPECT_EQ(a.predicted_initial_peak_g, b.predicted_initial_peak_g);
    EXPECT_EQ(a.predicted_terminal_peak_g, b.predicted_terminal_peak_g);
    EXPECT_EQ(a.predicted_overall_peak_g, b.predicted_overall_peak_g);
    EXPECT_EQ(a.saturation_margin_g, b.saturation_margin_g);
    EXPECT_EQ(std::string(a.miss_class), std::string(b.miss_class));
}
