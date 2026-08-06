/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_scheduler_air_data.cpp — J-ATM-UNIFY.3 read-path acceptance.
//
// CATEGORY: design_only
//
// Verifies `derive_scheduler_air_data`'s new authoritative fast path
// (reads `NavState.air_data` when `valid==true`) AND the retained legacy
// ISA/exp fallback (`valid==false`). Phase 3 lands the READER; the runner
// WRITER (Phase 2) sits behind `fill_air_data_` (default ON since
// J-ATM-UNIFY.6, 2026-07-14 — flipped with the guided-golden re-freeze;
// `set_fill_air_data(false)` restores the legacy fallback), so these are
// direct unit tests of the choke point with hand-built `air_data` blocks —
// no runner needed.
//
// Coverage (plan §3.5):
//   (a) fallback bit-exact when valid=false — legacy ISA/exp formula,
//       verified against an independent hand computation
//   (b) valid block short-circuits the legacy path — profile values flow
//       through unchanged, and are DISTINCT from what exp/ISA would produce
//   (c) q_dynamic_pa from the block reaches the controller unchanged
//   (d) datum offset is IGNORED on the valid path (no double-count)
//   (e) determinism — same NavState → bit-exact output
//   +   Rule #12 — a poisoned valid block falls THROUGH to the fallback
//       rather than propagating NaN
//
// @req J-ATM-UNIFY.3 @req SR-ATM-SSOT-001

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

#include "jihad/gnc/scheduler_air_data.hpp"
#include "jihad/gnc/types.hpp"

using jihad::Scalar;
using jihad::gnc::AirDataSource;
using jihad::gnc::derive_scheduler_air_data;
using jihad::gnc::dynamic_pressure_at_boundary;
using jihad::gnc::DynamicPressureSampleBoundary;
using jihad::gnc::NavState;
using jihad::gnc::SchedulerAirData;

namespace {

// Independent re-implementation of the legacy ISA/exp formulas the fallback
// path must reproduce bit-for-bit. Kept separate from the header so a change
// to either side is caught (Rule #59 test-the-tester spirit).
Scalar legacy_mach(Scalar alt_m, Scalar speed_mps) {
    Scalar T = Scalar{288.15} - Scalar{0.0065} * alt_m;
    if (T < Scalar{216.65}) {
        T = Scalar{216.65};
    }
    const Scalar c = std::sqrt(Scalar{1.4} * Scalar{287.05287} * T);
    return speed_mps / c;
}

Scalar legacy_q(Scalar alt_m, Scalar speed_mps) {
    const Scalar h_clamped = (alt_m > Scalar{0}) ? alt_m : Scalar{0};
    const Scalar rho =
        Scalar{1.225} * std::exp(-h_clamped / Scalar{8500.0});
    return Scalar{0.5} * rho * speed_mps * speed_mps;
}

NavState nav_at(Scalar alt_m, Scalar vx, Scalar vy, Scalar vz) {
    NavState nav;
    nav.alt = alt_m;
    nav.vel_ned = jihad::gnc::StoredVec3(vx, vy, vz);
    // air_data defaults to {valid=false, source=Unset} — the fallback path.
    return nav;
}

}  // namespace

// ===========================================================================
// (a) Fallback bit-exact when valid=false — the DEFAULT for every non-runner
// caller. Proves Phase 3 did not perturb any existing trajectory.
// ===========================================================================
TEST(SchedulerAirData, FallbackWhenInvalidMatchesLegacyIsa) {
    // A spread of altitudes incl. below the tropopause + into the stratosphere.
    const Scalar speed = 250.0;  // m/s
    for (const Scalar alt : {0.0, 2500.0, 11000.0, 20000.0}) {
        NavState nav = nav_at(alt, speed, 0.0, 0.0);
        ASSERT_FALSE(nav.air_data.valid);
        const SchedulerAirData got = derive_scheduler_air_data(nav);
        EXPECT_DOUBLE_EQ(got.altitude_m, alt);
        EXPECT_DOUBLE_EQ(got.mach, legacy_mach(alt, speed));
        EXPECT_DOUBLE_EQ(got.q_dynamic_pa, legacy_q(alt, speed));
    }
}

// The datum offset still applies on the fallback path (unchanged behaviour).
TEST(SchedulerAirData, FallbackAppliesDatumOffset) {
    NavState nav = nav_at(/*alt=*/0.0, 200.0, 0.0, 0.0);
    const Scalar offset = 2255.0;  // surveyed launch-site altitude
    const SchedulerAirData got = derive_scheduler_air_data(nav, offset);
    EXPECT_DOUBLE_EQ(got.altitude_m, 2255.0);
    EXPECT_DOUBLE_EQ(got.mach, legacy_mach(2255.0, 200.0));
    EXPECT_DOUBLE_EQ(got.q_dynamic_pa, legacy_q(2255.0, 200.0));
}

// ===========================================================================
// (b)+(c) Valid block short-circuits the legacy path. The block carries
// profile values DELIBERATELY DIFFERENT from what exp/ISA would compute for
// the same nav.alt/vel, proving the fast path reads the block (not the
// formula).
// ===========================================================================
TEST(SchedulerAirData, ValidBlockShortCircuitsLegacy) {
    // nav.alt/vel would give the legacy values, but the block overrides.
    NavState nav = nav_at(/*alt=*/18000.0, 600.0, 0.0, 0.0);
    nav.air_data.valid = true;
    nav.air_data.source = AirDataSource::ProfileDensityGroundSpeed;
    nav.air_data.mach = 2.037;              // profile a(h), not ISA lapse
    nav.air_data.altitude_msl_m = 18000.0;
    nav.air_data.q_dynamic_pa = 12345.0;    // profile ρ, not exp

    const SchedulerAirData got = derive_scheduler_air_data(nav);
    EXPECT_DOUBLE_EQ(got.mach, 2.037);
    EXPECT_DOUBLE_EQ(got.altitude_m, 18000.0);
    EXPECT_DOUBLE_EQ(got.q_dynamic_pa, 12345.0);

    // And prove those are NOT what the legacy path would have produced —
    // otherwise the test would pass even if the fast path were absent.
    EXPECT_NE(got.mach, legacy_mach(18000.0, 600.0));
    EXPECT_NE(got.q_dynamic_pa, legacy_q(18000.0, 600.0));
}

// ===========================================================================
// (d) Datum offset is IGNORED on the valid path — the runner already
// resolved the datum inside altitude_msl_m, so applying it again would
// double-count the launch altitude.
// ===========================================================================
TEST(SchedulerAirData, ValidBlockIgnoresDatumOffset) {
    NavState nav = nav_at(/*alt=*/0.0, 300.0, 0.0, 0.0);
    nav.air_data.valid = true;
    nav.air_data.source = AirDataSource::ProfileDensityGroundSpeed;
    nav.air_data.mach = 0.9;
    nav.air_data.altitude_msl_m = 5000.0;
    nav.air_data.q_dynamic_pa = 33000.0;

    const SchedulerAirData no_offset = derive_scheduler_air_data(nav, 0.0);
    const SchedulerAirData big_offset =
        derive_scheduler_air_data(nav, 2255.0);

    // The offset must not perturb any field on the valid path.
    EXPECT_DOUBLE_EQ(no_offset.altitude_m, big_offset.altitude_m);
    EXPECT_DOUBLE_EQ(no_offset.mach, big_offset.mach);
    EXPECT_DOUBLE_EQ(no_offset.q_dynamic_pa, big_offset.q_dynamic_pa);
    EXPECT_DOUBLE_EQ(big_offset.altitude_m, 5000.0);
}

// ===========================================================================
// Rule #12 — a `valid` block carrying a non-finite field falls THROUGH to
// the legacy path (which zero-fills a poisoned nav) rather than propagating
// NaN into the q-normalised scheduler's JIHAD_ASSERT.
// ===========================================================================
TEST(SchedulerAirData, PoisonedValidBlockFallsThroughToLegacy) {
    NavState nav = nav_at(/*alt=*/3000.0, 200.0, 0.0, 0.0);
    nav.air_data.valid = true;
    nav.air_data.source = AirDataSource::ProfileDensityGroundSpeed;
    nav.air_data.mach = std::numeric_limits<Scalar>::quiet_NaN();  // poison
    nav.air_data.altitude_msl_m = 3000.0;
    nav.air_data.q_dynamic_pa = 20000.0;

    const SchedulerAirData got = derive_scheduler_air_data(nav);
    // Fell through to legacy — finite values derived from nav.alt/vel.
    EXPECT_TRUE(std::isfinite(got.mach));
    EXPECT_DOUBLE_EQ(got.mach, legacy_mach(3000.0, 200.0));
    EXPECT_DOUBLE_EQ(got.q_dynamic_pa, legacy_q(3000.0, 200.0));
}

// ===========================================================================
// (e) Determinism — same NavState → bit-exact output across repeated calls,
// on BOTH the valid and fallback paths (Rule #20).
// ===========================================================================
TEST(SchedulerAirData, DeterministicRepeatCall) {
    // Valid path.
    NavState nav_v = nav_at(9000.0, 400.0, 30.0, -12.0);
    nav_v.air_data.valid = true;
    nav_v.air_data.source = AirDataSource::ProfileDensityGroundSpeed;
    nav_v.air_data.mach = 1.23;
    nav_v.air_data.altitude_msl_m = 9000.0;
    nav_v.air_data.q_dynamic_pa = 44000.0;
    const SchedulerAirData v1 = derive_scheduler_air_data(nav_v);
    const SchedulerAirData v2 = derive_scheduler_air_data(nav_v);
    EXPECT_DOUBLE_EQ(v1.mach, v2.mach);
    EXPECT_DOUBLE_EQ(v1.altitude_m, v2.altitude_m);
    EXPECT_DOUBLE_EQ(v1.q_dynamic_pa, v2.q_dynamic_pa);

    // Fallback path.
    NavState nav_f = nav_at(9000.0, 400.0, 30.0, -12.0);
    const SchedulerAirData f1 = derive_scheduler_air_data(nav_f);
    const SchedulerAirData f2 = derive_scheduler_air_data(nav_f);
    EXPECT_DOUBLE_EQ(f1.mach, f2.mach);
    EXPECT_DOUBLE_EQ(f1.altitude_m, f2.altitude_m);
    EXPECT_DOUBLE_EQ(f1.q_dynamic_pa, f2.q_dynamic_pa);
}

TEST(SchedulerAirData, DynamicPressureBoundarySelectsDeclaredSample) {
    NavState nav;
    nav.previous_q_dynamic_pa = 123.0;
    nav.has_previous_q_dynamic_pa = true;

    EXPECT_DOUBLE_EQ(
        dynamic_pressure_at_boundary(
            nav, 456.0,
            DynamicPressureSampleBoundary::CurrentSchedulerTick),
        456.0);
    EXPECT_DOUBLE_EQ(
        dynamic_pressure_at_boundary(
            nav, 456.0,
            DynamicPressureSampleBoundary::PreviousSchedulerTick),
        123.0);
}

TEST(SchedulerAirData, MissingOrPoisonedPreviousSampleNeverFallsBackToCurrent) {
    NavState nav;
    EXPECT_DOUBLE_EQ(
        dynamic_pressure_at_boundary(
            nav, 456.0,
            DynamicPressureSampleBoundary::PreviousSchedulerTick),
        0.0);

    nav.has_previous_q_dynamic_pa = true;
    nav.previous_q_dynamic_pa =
        std::numeric_limits<Scalar>::quiet_NaN();
    EXPECT_DOUBLE_EQ(
        dynamic_pressure_at_boundary(
            nav, 456.0,
            DynamicPressureSampleBoundary::PreviousSchedulerTick),
        0.0);

    nav.previous_q_dynamic_pa = -1.0;
    EXPECT_DOUBLE_EQ(
        dynamic_pressure_at_boundary(
            nav, 456.0,
            DynamicPressureSampleBoundary::PreviousSchedulerTick),
        0.0);
}

TEST(SchedulerAirData, PreviousSampleCannotPerturbCurrentBoundaryConsumers) {
    NavState a;
    a.previous_q_dynamic_pa = 10.0;
    a.has_previous_q_dynamic_pa = true;
    NavState b = a;
    b.previous_q_dynamic_pa = 9.9e8;

    const Scalar current_a = dynamic_pressure_at_boundary(
        a, 700.0, DynamicPressureSampleBoundary::CurrentSchedulerTick);
    const Scalar current_b = dynamic_pressure_at_boundary(
        b, 700.0, DynamicPressureSampleBoundary::CurrentSchedulerTick);
    EXPECT_DOUBLE_EQ(current_a, current_b);
    EXPECT_DOUBLE_EQ(current_a, 700.0);
}
