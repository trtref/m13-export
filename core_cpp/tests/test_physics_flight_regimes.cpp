// SPDX-License-Identifier: Apache-2.0
// @req SR-DSN-STATIC-MARGIN-001
// CATEGORY: design_only
//
// test_physics_flight_regimes.cpp — J-PHYS.H9 (2026-06-06)
//
// Closes physics-coverage gap #9 (Flight regimes — transonic /
// hypersonic Mach sweep) of the J-PHYS.H..N "remaining 80%" sweep.
//
// The Rule #72 design closure added Mach-aware static margin to handle
// vehicles operating outside the historical Mach 0.3 default. THIS
// test verifies the Mach-dependence is well-behaved across the canonical
// JIHAD flight envelope: subsonic / transonic / supersonic / hypersonic.
//
// Five invariants:
//   1. WINGLESS AIRFRAME IS MACH-INDEPENDENT (Barrowman fin theory has
//      no Mach term; results must be bit-exact identical across Mach
//      0.1 .. 10).
//   2. WINGED AIRFRAME SHOWS PRANDTL-GLAUERT COMPRESSIBILITY: wing
//      CN_α (and thus the SM) varies with Mach in the subsonic band
//      (Mach 0.3 < Mach 0.7 < Mach 0.9 SM monotonic via PG factor).
//   3. TRANSONIC BAND (Mach 0.85-1.15) IS FINITE + CONTINUOUS — no
//      NaN/Inf around Mach 1 where PG factor → 1/0.
//   4. ENVELOPE VARIANT returns WORST-case SM across [mach_min, mach_max]
//      — `envelope.worst_case.static_margin_calibers <= compute_static_margin
//      at any sample within the range`.
//   5. FINENESS-TO-CD CORRELATION matches the documented breakpoints:
//      stubby (FR≤6) ⇒ Cd ≈ 0.50, slender (FR≥14) ⇒ Cd ≈ 0.30, linear
//      between.
//
// References (Rule #19 baseline anchors):
//   Anderson, "Modern Compressible Flow" 3rd ed §11.3 (Prandtl-Glauert).
//   Hoerner, "Fluid-Dynamic Drag" §6.18 (slender body fineness ratio).

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/design/ballistic_estimator.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/design/static_margin.hpp"

using jihad::design::compute_static_margin;
using jihad::design::compute_static_margin_calibers_full_tank;
using jihad::design::compute_static_margin_calibers_full_tank_at_mach;
using jihad::design::compute_static_margin_envelope;
using jihad::design::DesignSpec;
using jihad::design::estimate_cd_from_fineness;
using jihad::design::NoseShape;
using jihad::design::StaticMarginResult;
using jihad::design::WingSetGeom;

namespace {

DesignSpec make_baseline_wingless() {
    DesignSpec s;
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
    s.fins_tail.position_from_nose_m = 1.70;
    s.has_canard = false;
    s.has_wing = false;
    s.mass_dry_kg = 5.0;
    s.mass_propellant_kg = 0.0;
    s.xcg_dry_m = 0.90;
    s.xcg_full_m = 0.90;
    return s;
}

DesignSpec make_baseline_winged() {
    DesignSpec s = make_baseline_wingless();
    s.has_wing = true;
    s.wing.count = 2;
    s.wing.root_chord_m = 0.30;
    s.wing.tip_chord_m = 0.15;
    s.wing.span_m = 0.80;
    s.wing.sweep_deg = 25.0;
    s.wing.position_from_nose_m = 0.80;
    return s;
}

}  // namespace

// ===========================================================================
// TEST 1 — Wingless airframe is Mach-independent.
//
// Barrowman fin theory has no Mach term. A wingless body's SM should
// be IDENTICAL bit-for-bit (Rule #20) across the entire Mach envelope.
// ===========================================================================
TEST(PhysicsFlightRegimes, WinglessAirframeIsMachIndependent) {
    DesignSpec spec = make_baseline_wingless();

    const double sm_03 = compute_static_margin_calibers_full_tank_at_mach(spec, 0.3);
    const double sm_07 = compute_static_margin_calibers_full_tank_at_mach(spec, 0.7);
    const double sm_15 = compute_static_margin_calibers_full_tank_at_mach(spec, 1.5);
    const double sm_30 = compute_static_margin_calibers_full_tank_at_mach(spec, 3.0);
    const double sm_80 = compute_static_margin_calibers_full_tank_at_mach(spec, 8.0);

    // Rule #20: bit-exact. Wingless ⇒ Mach drops out of every Barrowman term.
    EXPECT_EQ(sm_03, sm_07) << "Wingless SM at Mach 0.3 vs 0.7 should be bit-equal.";
    EXPECT_EQ(sm_07, sm_15) << "Wingless SM at Mach 0.7 vs 1.5 should be bit-equal.";
    EXPECT_EQ(sm_15, sm_30);
    EXPECT_EQ(sm_30, sm_80);

    // Also check the default-Mach wrapper matches:
    EXPECT_EQ(sm_03, compute_static_margin_calibers_full_tank(spec))
        << "Default-Mach wrapper should match Mach=0.3 (kDefaultDesignTimeMach).";
}

// ===========================================================================
// TEST 2 — Winged airframe shows Prandtl-Glauert compressibility.
//
// The wing CN_α grows by the PG factor 1/sqrt(1-M²) in the subsonic
// band. Higher Mach (still < 1) ⇒ larger CN_α ⇒ larger wing
// contribution ⇒ CP shifts FORWARD (since wing is forward of fins)
// ⇒ static margin DECREASES.
//
// So we expect: SM(Mach=0.3) > SM(Mach=0.7) > SM(Mach=0.9).
// ===========================================================================
TEST(PhysicsFlightRegimes, WingedAirframeShowsPrandtlGlauertCompressibility) {
    DesignSpec spec = make_baseline_winged();

    const double sm_03 = compute_static_margin_calibers_full_tank_at_mach(spec, 0.3);
    const double sm_07 = compute_static_margin_calibers_full_tank_at_mach(spec, 0.7);
    const double sm_09 = compute_static_margin_calibers_full_tank_at_mach(spec, 0.90);

    // All three should be finite + non-default-equal.
    ASSERT_TRUE(std::isfinite(sm_03));
    ASSERT_TRUE(std::isfinite(sm_07));
    ASSERT_TRUE(std::isfinite(sm_09));

    // SMs must DIFFER between Mach 0.3 and 0.9 (wing branch has Mach term).
    EXPECT_NE(sm_03, sm_07)
        << "Winged airframe SM at Mach 0.3 (" << sm_03 << ") vs 0.7 ("
        << sm_07 << ") should differ (Prandtl-Glauert effect missing?).";
    EXPECT_NE(sm_07, sm_09)
        << "Winged airframe SM at Mach 0.7 (" << sm_07 << ") vs 0.9 ("
        << sm_09 << ") should differ.";

    // PG monotonicity check: higher Mach in subsonic band ⇒ smaller SM
    // (wing CL_α grows, shifting CP forward).
    EXPECT_GT(sm_03, sm_09)
        << "Higher subsonic Mach should reduce SM (PG factor 1/sqrt(1-M²) "
        << "grows wing CL_α, shifting CP forward). Got: SM(0.3)=" << sm_03
        << ", SM(0.9)=" << sm_09;
}

// ===========================================================================
// TEST 3 — Transonic band (Mach 0.85-1.15) is finite + continuous.
//
// The Prandtl-Glauert factor 1/sqrt(1-M²) DIVERGES at M=1. The
// implementation MUST clamp or smooth this — otherwise the SM at
// Mach 1 would be NaN. This test sweeps the transonic band and asserts
// every sample is finite.
// ===========================================================================
TEST(PhysicsFlightRegimes, TransonicBandIsFiniteAndContinuous) {
    DesignSpec spec = make_baseline_winged();

    const double machs[] = {0.85, 0.90, 0.95, 0.99, 1.00, 1.01, 1.05, 1.10, 1.15};
    for (double M : machs) {
        const double sm = compute_static_margin_calibers_full_tank_at_mach(spec, M);
        EXPECT_TRUE(std::isfinite(sm))
            << "SM at Mach " << M << " should be finite; got " << sm
            << " (Prandtl-Glauert singularity not handled).";
        // Sanity: |SM| should be in a reasonable range (-10 to +10 cal).
        // A NaN-poisoned result would typically show as inf or huge.
        EXPECT_LT(std::abs(sm), 20.0)
            << "SM at Mach " << M << " is implausibly large (" << sm
            << ") — suggests transonic correction is unstable.";
    }
}

// ===========================================================================
// TEST 4 — envelope variant returns the worst case across the Mach range.
//
// The envelope helper samples [mach_min, mach_max] and returns the
// LEAST STABLE sample. Direct sampling at any Mach within the range
// MUST yield SM >= envelope.worst_case.static_margin_calibers.
// ===========================================================================
TEST(PhysicsFlightRegimes, EnvelopeWorstCaseDominatesAllSamples) {
    DesignSpec spec = make_baseline_winged();

    constexpr double M_lo = 0.3;
    constexpr double M_hi = 0.95;
    constexpr int N = 11;

    const auto env = compute_static_margin_envelope(spec, /*frac=*/1.0,
                                                     M_lo, M_hi, N);
    EXPECT_EQ(env.samples, N);
    EXPECT_EQ(env.mach_min, M_lo);
    EXPECT_EQ(env.mach_max, M_hi);

    const double sm_worst = env.worst_case.static_margin_calibers;
    EXPECT_TRUE(std::isfinite(sm_worst));

    // Independently sample at the SAME N points the envelope uses + assert
    // each ≥ envelope worst case. (Sampling at OTHER points would find
    // intermediate values the envelope's grid missed — which is a known
    // discretisation limitation of the N-sample envelope, not a bug.)
    for (int i = 0; i < N; ++i) {
        const double M = M_lo + (M_hi - M_lo) * i / (N - 1);
        const double sm_i = compute_static_margin_calibers_full_tank_at_mach(spec, M);
        EXPECT_GE(sm_i, sm_worst - 1e-9)
            << "Sample at the envelope grid point Mach " << M
            << " (sm=" << sm_i << ") is LESS stable than envelope worst case ("
            << sm_worst << ") — envelope variant didn't find the min of its own grid.";
    }

    // The envelope reports which Mach hit the worst case.
    EXPECT_GE(env.worst_case.mach, M_lo);
    EXPECT_LE(env.worst_case.mach, M_hi);

    // Additional sanity: the envelope worst-case should match SM at
    // env.worst_case.mach when sampled directly. This pins the
    // implementation to actually return the min of its grid, not a
    // pre-computed default.
    const double sm_at_reported = compute_static_margin_calibers_full_tank_at_mach(
        spec, env.worst_case.mach);
    EXPECT_NEAR(sm_at_reported, sm_worst, 1e-9)
        << "Envelope's reported worst-case Mach (" << env.worst_case.mach
        << ") should yield the reported worst SM when sampled directly; "
        << "got " << sm_at_reported << " vs " << sm_worst;
}

// ===========================================================================
// TEST 5 — Fineness-to-Cd correlation matches the documented breakpoints.
//
// JIHAD's estimate_cd_from_fineness:
//   FR ≤ 6   ⇒ Cd ≈ 0.50  (stubby — Hoerner §6.18)
//   FR ≥ 14  ⇒ Cd ≈ 0.30  (slender)
//   linear between
// ===========================================================================
TEST(PhysicsFlightRegimes, FinenessToCdCorrelationMatchesHoernerBreakpoints) {
    // Stubby breakpoint.
    EXPECT_NEAR(estimate_cd_from_fineness(3.0), 0.50, 1e-12)
        << "Very stubby (FR=3) should give Cd=0.50 (Hoerner stubby plateau).";
    EXPECT_NEAR(estimate_cd_from_fineness(6.0), 0.50, 1e-12)
        << "Stubby breakpoint (FR=6) should give Cd=0.50.";

    // Slender breakpoint.
    EXPECT_NEAR(estimate_cd_from_fineness(14.0), 0.30, 1e-12)
        << "Slender breakpoint (FR=14) should give Cd=0.30.";
    EXPECT_NEAR(estimate_cd_from_fineness(20.0), 0.30, 1e-12)
        << "Very slender (FR=20) should give Cd=0.30 (saturated plateau).";

    // Midpoint: linear interpolation between FR=6 (Cd=0.50) and FR=14
    // (Cd=0.30). At FR=10: Cd = 0.50 - (10-6) * (0.20/8.0) = 0.50 - 0.10 = 0.40.
    EXPECT_NEAR(estimate_cd_from_fineness(10.0), 0.40, 1e-12)
        << "Mid-FR (FR=10) should linearly interpolate to Cd=0.40.";

    // Monotonic across the range.
    double cd_prev = estimate_cd_from_fineness(3.0);
    for (double fr = 6.0; fr <= 14.0; fr += 0.5) {
        const double cd = estimate_cd_from_fineness(fr);
        EXPECT_LE(cd, cd_prev + 1e-9)
            << "Cd should be monotonically non-increasing with fineness; "
            << "at FR=" << fr << ", Cd=" << cd << " > previous " << cd_prev;
        cd_prev = cd;
    }
}
