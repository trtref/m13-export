// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
//
// test_gnc_types_air_data.cpp — J-ATM-UNIFY.1 (Phase 1) container test.
//
// Phase 1 only introduces the AirDataState value type + NavState::air_data
// member. No consumer wired yet (runner-fill in Phase 2, scheduler read in
// Phase 3), so this test is deliberately narrow: it locks the defaults +
// pass-by-value semantics so Phase 2 can't ship a subtle silent-copy or
// default-changed regression.

#include "jihad/gnc/types.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

namespace {

TEST(AirDataState, DefaultsAreFailLoud) {
    jihad::gnc::AirDataState a{};
    EXPECT_FALSE(a.valid);
    EXPECT_EQ(a.source, jihad::gnc::AirDataSource::Unset);
    EXPECT_DOUBLE_EQ(a.mach, 0.0);
    EXPECT_DOUBLE_EQ(a.altitude_msl_m, 0.0);
    EXPECT_DOUBLE_EQ(a.q_dynamic_pa, 0.0);
    EXPECT_DOUBLE_EQ(a.density_kg_m3, 0.0);
    EXPECT_DOUBLE_EQ(a.speed_of_sound_mps, 0.0);
}

TEST(AirDataState, SourceEnumUnderlyingValues) {
    // CLOSED-ENUM (Rule #24) — pybind mirror + telemetry stamping rely on the
    // integer values below staying stable.
    EXPECT_EQ(static_cast<uint8_t>(jihad::gnc::AirDataSource::Unset), 0);
    EXPECT_EQ(static_cast<uint8_t>(jihad::gnc::AirDataSource::IsaFallback), 1);
    EXPECT_EQ(static_cast<uint8_t>(jihad::gnc::AirDataSource::ProfileDensityGroundSpeed), 2);
    EXPECT_EQ(static_cast<uint8_t>(jihad::gnc::AirDataSource::TruthReferenceVRel), 3);
    EXPECT_EQ(static_cast<uint8_t>(jihad::gnc::AirDataSource::SensedAirData), 4);
}

TEST(DynamicPressureSampleBoundary, EnumUnderlyingValuesAreStable) {
    EXPECT_EQ(
        static_cast<uint8_t>(
            jihad::gnc::DynamicPressureSampleBoundary::CurrentSchedulerTick),
        0);
    EXPECT_EQ(
        static_cast<uint8_t>(
            jihad::gnc::DynamicPressureSampleBoundary::PreviousSchedulerTick),
        1);
}

TEST(AirDataState, PassByValueCopiesEveryField) {
    jihad::gnc::AirDataState src{};
    src.mach = 1.85;
    src.altitude_msl_m = 12345.5;
    src.q_dynamic_pa = 78901.25;
    src.density_kg_m3 = 0.30267;
    src.speed_of_sound_mps = 295.07;
    src.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
    src.valid = true;

    jihad::gnc::AirDataState dst = src;    // value copy
    EXPECT_TRUE(dst.valid);
    EXPECT_EQ(dst.source, jihad::gnc::AirDataSource::ProfileDensityGroundSpeed);
    EXPECT_DOUBLE_EQ(dst.mach, 1.85);
    EXPECT_DOUBLE_EQ(dst.altitude_msl_m, 12345.5);
    EXPECT_DOUBLE_EQ(dst.q_dynamic_pa, 78901.25);
    EXPECT_DOUBLE_EQ(dst.density_kg_m3, 0.30267);
    EXPECT_DOUBLE_EQ(dst.speed_of_sound_mps, 295.07);

    // Mutating the copy must NOT reach back (pure value type, Rule #23 SSOT).
    dst.mach = 99.0;
    EXPECT_DOUBLE_EQ(src.mach, 1.85);
}

TEST(NavState, EmbedsDefaultAirDataStateWithoutSideEffects) {
    jihad::gnc::NavState n{};
    // Existing fields untouched (spot-check — full field inventory belongs
    // to test_gnc_navigation.cpp; here we only prove the new member did not
    // shift or default-corrupt anything).
    EXPECT_DOUBLE_EQ(n.t, 0.0);
    EXPECT_DOUBLE_EQ(n.mass, 0.0);
    EXPECT_EQ(n.flight_phase, 0);
    EXPECT_FALSE(n.has_los_rate_meas);
    EXPECT_FALSE(n.has_target_accel_est);
    EXPECT_FALSE(n.has_previous_q_dynamic_pa);
    EXPECT_DOUBLE_EQ(n.previous_q_dynamic_pa, 0.0);

    // Air-data block defaults to the fail-loud value (consumers must ignore
    // it until Phase 3 flips the runner flag).
    EXPECT_FALSE(n.air_data.valid);
    EXPECT_EQ(n.air_data.source, jihad::gnc::AirDataSource::Unset);
    EXPECT_DOUBLE_EQ(n.air_data.mach, 0.0);
    EXPECT_DOUBLE_EQ(n.air_data.density_kg_m3, 0.0);
}

TEST(NavState, AirDataAssignmentPersistsAcrossCopy) {
    jihad::gnc::NavState n{};
    n.air_data.mach = 2.4;
    n.air_data.altitude_msl_m = 20000.0;
    n.air_data.q_dynamic_pa = 55555.0;
    n.air_data.density_kg_m3 = 0.0889;
    n.air_data.speed_of_sound_mps = 295.1;
    n.air_data.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
    n.air_data.valid = true;
    n.previous_q_dynamic_pa = 44444.0;
    n.has_previous_q_dynamic_pa = true;

    // Whole-NavState copy — mirrors how the runner returns nav_buf_ by value.
    jihad::gnc::NavState c = n;
    EXPECT_TRUE(c.air_data.valid);
    EXPECT_EQ(c.air_data.source, jihad::gnc::AirDataSource::ProfileDensityGroundSpeed);
    EXPECT_DOUBLE_EQ(c.air_data.mach, 2.4);
    EXPECT_DOUBLE_EQ(c.air_data.altitude_msl_m, 20000.0);
    EXPECT_DOUBLE_EQ(c.air_data.q_dynamic_pa, 55555.0);
    EXPECT_DOUBLE_EQ(c.air_data.density_kg_m3, 0.0889);
    EXPECT_DOUBLE_EQ(c.air_data.speed_of_sound_mps, 295.1);
    EXPECT_TRUE(c.has_previous_q_dynamic_pa);
    EXPECT_DOUBLE_EQ(c.previous_q_dynamic_pa, 44444.0);
}

}  // namespace
