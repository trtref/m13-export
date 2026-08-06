// SPDX-License-Identifier: Apache-2.0
// Unit tests for the 3-DoF ballistic estimator (design-time).
#include "jihad/design/ballistic_estimator.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/common/types.hpp"

#include <gtest/gtest.h>
#include <cmath>

using namespace jihad::design;

// ─────────────────────────────────────────────────────────────────────────────
// Helper: a reasonable single-stage tactical rocket
// ─────────────────────────────────────────────────────────────────────────────
static DesignSpec make_tactical_spec() {
    DesignSpec s{};
    s.nose.shape = NoseShape::Ogive;
    s.nose.length_m = 0.30;
    s.nose.base_diameter_m = 0.155;
    s.body.length_m = 1.50;
    s.body.diameter_m = 0.155;
    s.fins_tail.count = 4;
    s.fins_tail.root_chord_m = 0.20;
    s.fins_tail.tip_chord_m = 0.10;
    s.fins_tail.semi_span_m = 0.12;
    s.fins_tail.sweep_length_m = 0.05;
    s.fins_tail.position_from_nose_m = 1.60;
    s.has_canard = false;
    s.mass_dry_kg = 80.0;
    s.mass_propellant_kg = 50.0;
    s.xcg_dry_m = 1.20;
    s.xcg_full_m = 1.50;
    s.thrust_max_N = 1900.0;
    s.burn_time_s = 6.0;
    return s;
}

// ─────────────────────────────────────────────────────────────────────────────
// Atmosphere helpers
// ─────────────────────────────────────────────────────────────────────────────
TEST(BallisticAtmo, SeaLevel) {
    EXPECT_DOUBLE_EQ(atmo_density(0.0), 1.225);
}

TEST(BallisticAtmo, DecaysWithAltitude) {
    EXPECT_LT(atmo_density(5000.0), atmo_density(0.0));
    EXPECT_LT(atmo_density(10000.0), atmo_density(5000.0));
}

TEST(BallisticAtmo, NegativeAltClampedToZero) {
    EXPECT_DOUBLE_EQ(atmo_density(-100.0), 1.225);
}

TEST(BallisticSoS, SeaLevel) {
    double a = speed_of_sound(0.0);
    EXPECT_NEAR(a, 340.3, 0.5);  // ISA sea-level ≈ 340.3 m/s
}

TEST(BallisticSoS, DecreasesInTropo) {
    EXPECT_LT(speed_of_sound(10000.0), speed_of_sound(0.0));
}

TEST(BallisticSoS, ConstantAboveTropo) {
    double a11 = speed_of_sound(11000.0);
    double a15 = speed_of_sound(15000.0);
    EXPECT_NEAR(a11, a15, 0.01);  // Should be equal (isothermal)
}

// ─────────────────────────────────────────────────────────────────────────────
// Cd estimation
// ─────────────────────────────────────────────────────────────────────────────
TEST(BallisticCd, SlenderBodyLowerCd) {
    EXPECT_LT(estimate_cd_from_fineness(14.0), estimate_cd_from_fineness(6.0));
}

TEST(BallisticCd, Clamped) {
    EXPECT_DOUBLE_EQ(estimate_cd_from_fineness(4.0), 0.50);
    EXPECT_DOUBLE_EQ(estimate_cd_from_fineness(20.0), 0.30);
}

// ─────────────────────────────────────────────────────────────────────────────
// Full estimator
// ─────────────────────────────────────────────────────────────────────────────
TEST(BallisticEstimator, VerticalLaunchReachesApogee) {
    auto spec = make_tactical_spec();
    auto result = estimate_ballistic_3dof(spec);

    // T/W = 1900/(130*9.81) ≈ 1.49 (marginal) → apogee ~250-350m
    EXPECT_GT(result.apogee_m, 100.0);
    EXPECT_LT(result.apogee_m, 600.0);
}

TEST(BallisticEstimator, HighThrustReachesKilometers) {
    auto spec = make_tactical_spec();
    spec.thrust_max_N = 8000.0;  // T/W ≈ 6.3

    auto result = estimate_ballistic_3dof(spec);

    // High T/W → several km apogee
    EXPECT_GT(result.apogee_m, 2000.0);
    EXPECT_LT(result.apogee_m, 30000.0);
}

TEST(BallisticEstimator, BurnoutAltPositive) {
    auto spec = make_tactical_spec();
    auto result = estimate_ballistic_3dof(spec);

    EXPECT_GT(result.burnout_alt_m, 0.0);
    EXPECT_GT(result.burnout_speed_mps, 0.0);
}

TEST(BallisticEstimator, MaxQDuringBurn) {
    auto spec = make_tactical_spec();
    auto result = estimate_ballistic_3dof(spec);

    // Max-Q should be positive and occur during/after powered flight
    EXPECT_GT(result.max_q_pa, 0.0);
}

TEST(BallisticEstimator, MaxGReasonable) {
    auto spec = make_tactical_spec();
    auto result = estimate_ballistic_3dof(spec);

    // max_g is the LOAD FACTOR (sensed specific force / g0, gravity excluded).
    // The peak is at burnout (min mass, full thrust) ≈ thrust/(m_dry·g0) minus
    // a small drag term = 1900/(80·9.80665) ≈ 2.42 g − ~0.05 g ≈ 2.37 g.
    EXPECT_GT(result.max_g, 1.0);
    EXPECT_LT(result.max_g, 20.0);
}

// ─────────────────────────────────────────────────────────────────────────────
// max_g semantics (finding #3 fix) — LOAD FACTOR, not kinematic acceleration.
//
// max_g = sensed specific force / g0 (gravity EXCLUDED), matching the 6-DOF
// Simulator's SR-CONS-GLOAD-001 convention. For a vertical launch the peak is
// the burnout thrust-to-weight (minus a little drag). The OLD kinematic
// definition subtracted gravity, reading exactly g·sinθ = 1 g LOWER — so a
// tolerance band around the burnout T/W passes the fix and fails the old code.
// ─────────────────────────────────────────────────────────────────────────────
TEST(BallisticEstimator, MaxGIsLoadFactorNotKinematic) {
    auto spec = make_tactical_spec();  // thrust 1900 N, m_dry 80 kg
    auto r = estimate_ballistic_3dof(spec);

    const double g0 = jihad::constants::G0;
    const double burnout_tw = spec.thrust_max_N / (spec.mass_dry_kg * g0);  // ≈ 2.42

    // Load factor sits just below the no-drag burnout T/W. The kinematic peak
    // the old code reported would be ~1 g lower (≈ 1.42) — outside this band.
    EXPECT_NEAR(r.max_g, burnout_tw, 0.4);
    EXPECT_LT(r.max_g, burnout_tw + 1e-6);  // never exceeds the drag-free T/W
}

TEST(BallisticEstimator, MaxMachPositive) {
    auto spec = make_tactical_spec();
    auto result = estimate_ballistic_3dof(spec);

    EXPECT_GT(result.max_mach, 0.0);
}

TEST(BallisticEstimator, FlightTimeReasonable) {
    auto spec = make_tactical_spec();
    auto result = estimate_ballistic_3dof(spec);

    // Should complete flight before max_t
    EXPECT_GT(result.flight_time_s, spec.burn_time_s);
    EXPECT_LT(result.flight_time_s, 120.0);
}

TEST(BallisticEstimator, HighThrustHigherApogee) {
    auto spec1 = make_tactical_spec();
    auto spec2 = make_tactical_spec();
    spec2.thrust_max_N = 3800.0;  // Double thrust

    auto r1 = estimate_ballistic_3dof(spec1);
    auto r2 = estimate_ballistic_3dof(spec2);

    EXPECT_GT(r2.apogee_m, r1.apogee_m);
}

TEST(BallisticEstimator, MorePropellantHigherApogee) {
    auto spec1 = make_tactical_spec();
    auto spec2 = make_tactical_spec();
    spec2.mass_propellant_kg = 80.0;  // More fuel
    spec2.burn_time_s = 9.6;          // Same thrust, longer burn

    auto r1 = estimate_ballistic_3dof(spec1);
    auto r2 = estimate_ballistic_3dof(spec2);

    EXPECT_GT(r2.apogee_m, r1.apogee_m);
}

TEST(BallisticEstimator, AngledLaunchLowerApogee) {
    // Use high T/W so gravity loss is negligible — then angled
    // launch truly produces lower altitude (geometry dominates).
    auto spec = make_tactical_spec();
    spec.thrust_max_N = 8000.0;  // T/W ≈ 6.3

    BallisticOptions opt_vert{};
    opt_vert.launch_angle_deg = 90.0;

    BallisticOptions opt_angled{};
    opt_angled.launch_angle_deg = 60.0;

    auto r_vert = estimate_ballistic_3dof(spec, opt_vert);
    auto r_angled = estimate_ballistic_3dof(spec, opt_angled);

    // High T/W + significant angle → altitude projection clearly lower
    EXPECT_LT(r_angled.apogee_m, r_vert.apogee_m);
}

TEST(BallisticEstimator, CdOverrideAffectsResult) {
    auto spec = make_tactical_spec();

    BallisticOptions opt_low{};
    opt_low.cd_override = 0.2;

    BallisticOptions opt_high{};
    opt_high.cd_override = 0.8;

    auto r_low = estimate_ballistic_3dof(spec, opt_low);
    auto r_high = estimate_ballistic_3dof(spec, opt_high);

    // Lower drag → higher apogee
    EXPECT_GT(r_low.apogee_m, r_high.apogee_m);
}

TEST(BallisticEstimator, ZeroThrustFalls) {
    auto spec = make_tactical_spec();
    spec.thrust_max_N = 0.0;

    auto result = estimate_ballistic_3dof(spec);

    // No thrust → no apogee (stays on ground or effectively zero)
    EXPECT_LE(result.apogee_m, 1.0);
}

// ─────────────────────────────────────────────────────────────────────────────
// Descent drag (J-R7.36.4-FIX) — regression guard.
//
// The estimator once zeroed drag for v<0, modelling an unphysical drag-free
// free-fall descent. The fix makes drag oppose velocity in BOTH directions
// (copysign(q·Cd·S, v)). The crisp, model-agnostic invariant: the impact speed
// must be STRICTLY below the drag-free free-fall speed sqrt(2·g·apogee). The
// old code hit that value EXACTLY (descent acceleration = -g, independent of
// Cd/mass/area), so this assertion fails on the old code and passes on the fix.
// ─────────────────────────────────────────────────────────────────────────────
TEST(BallisticEstimator, DescentIsDragDeceleratedNotFreeFall) {
    auto spec = make_tactical_spec();
    spec.thrust_max_N = 8000.0;  // tall apogee → a meaningful descent

    BallisticOptions o{};
    o.cd_override = 1.5;  // clear (but realizable) descent drag → robust margin
    o.max_t_s = 600.0;
    auto r = estimate_ballistic_3dof(spec, o);

    const double g = jihad::constants::G0;
    const double v_freefall = std::sqrt(2.0 * g * r.apogee_m);

    EXPECT_GT(r.impact_speed_mps, 0.0)         // it came back down
        << "apogee=" << r.apogee_m;
    // Drag bled descent energy → impact strictly (and clearly) below free-fall.
    // Old code: impact == v_freefall (free-fall). Fix: impact < 0.9·v_freefall.
    EXPECT_LT(r.impact_speed_mps, 0.90 * v_freefall)
        << "impact=" << r.impact_speed_mps << " v_freefall=" << v_freefall;
}

// Symmetry sanity: a HIGHER descent drag must yield a LOWER impact speed
// (impossible under the old drag-free descent, where impact depends only on
// apogee). Holding the same airframe, raise cd_override and check impact drops
// relative to the apogee-implied free-fall speed.
TEST(BallisticEstimator, HigherDragLowersImpactRelativeToFreeFall) {
    auto spec = make_tactical_spec();
    spec.thrust_max_N = 8000.0;

    const double g = jihad::constants::G0;
    auto frac = [&](double cd) {
        BallisticOptions o{}; o.cd_override = cd; o.max_t_s = 600.0;
        auto r = estimate_ballistic_3dof(spec, o);
        return r.impact_speed_mps / std::sqrt(2.0 * g * r.apogee_m);
    };

    // impact / free-fall ratio must shrink as drag rises (monotone descent drag).
    EXPECT_GT(frac(0.5), frac(2.5));
}
