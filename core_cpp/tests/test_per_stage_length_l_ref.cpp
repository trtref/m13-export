// SPDX-License-Identifier: Apache-2.0
// test_per_stage_length_l_ref.cpp — Page 1.2 Layer 6: per-stage L_ref recompute.
//
// @req SR-DSN-MULTISTAGE-LENGTH-001 Rule #16 + Rule #32

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <vector>

#include "jihad/common/physical_envelope.hpp"
#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/dynamics/aero_interp.hpp"
#include "jihad/dynamics/mass_properties.hpp"

using jihad::dynamics::AerodynamicsConfig;
using jihad::dynamics::AerodynamicsModel;
using jihad::dynamics::AeroTables;
using jihad::dynamics::BoundedGridInterpolator;
using jihad::dynamics::MassPropertiesConfig;
using jihad::dynamics::MassPropertiesModel;
using jihad::dynamics::SeparationTrigger;
using jihad::dynamics::StagePropertiesConfig;

static MassPropertiesModel build_two_stage_with_lengths(double L1, double L2) {
    StagePropertiesConfig s1;
    s1.stage_id = 1;
    s1.name = "Stage 1";
    s1.mass_dry = 200.0;
    s1.mass_propellant = 150.0;
    s1.Ixx_full = 10.0;
    s1.Iyy_full = 250.0;
    s1.Izz_full = 250.0;
    s1.Ixx_empty = 6.0;
    s1.Iyy_empty = 120.0;
    s1.Izz_empty = 120.0;
    s1.xcg_full = 3.0;
    s1.xcg_empty = 2.5;
    s1.burn_time = 8.0;
    s1.has_motor = true;
    s1.has_fins = true;
    s1.separation_trigger = SeparationTrigger::Burnout;
    s1.axial_length_m = L1;

    StagePropertiesConfig s2;
    s2.stage_id = 2;
    s2.name = "Stage 2";
    s2.mass_dry = 50.0;
    s2.mass_propellant = 30.0;
    s2.Ixx_full = 2.0;
    s2.Iyy_full = 40.0;
    s2.Izz_full = 40.0;
    s2.Ixx_empty = 1.5;
    s2.Iyy_empty = 25.0;
    s2.Izz_empty = 25.0;
    s2.xcg_full = 1.0;
    s2.xcg_empty = 0.8;
    s2.burn_time = 4.0;
    s2.has_motor = true;
    s2.has_fins = true;
    s2.axial_length_m = L2;

    MassPropertiesConfig cfg;
    cfg.stages = {s1, s2};
    return MassPropertiesModel(std::move(cfg));
}

TEST(PerStageLength, RemainingAuthoredSumBeforeSeparation) {
    auto m = build_two_stage_with_lengths(1.2, 0.8);
    const auto rem = m.remaining_authored_axial_length_m();
    ASSERT_TRUE(rem.has_value());
    EXPECT_DOUBLE_EQ(*rem, 2.0);
}

TEST(PerStageLength, RemainingAuthoredSumAfterColdSeparation) {
    auto m = build_two_stage_with_lengths(1.2, 0.8);
    ASSERT_TRUE(m.execute_separation(8.5));
    EXPECT_EQ(m.current_stage_idx(), 1);
    const auto rem = m.remaining_authored_axial_length_m();
    ASSERT_TRUE(rem.has_value());
    EXPECT_DOUBLE_EQ(*rem, 0.8);
}

TEST(PerStageLength, RemainingAuthoredNulloptWhenAnyStageMissing) {
    auto m = build_two_stage_with_lengths(1.2, 0.0);
    EXPECT_FALSE(m.remaining_authored_axial_length_m().has_value());
}

static AerodynamicsModel build_minimal_aero(double L_ref) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = L_ref;
    cfg.D_body = 0.13;

    const std::vector<double> mach{0.5, 1.0};
    const std::vector<double> alpha{0.0, 5.0};
  // 2×2 grid, values arbitrary (constructor validation only).
    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    tables.cn = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    tables.cm = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

TEST(PerStageLength, AerodynamicsSetReferenceLengthUpdatesConfig) {
    AerodynamicsModel model = build_minimal_aero(2.0);
    model.set_reference_length(0.8);
    EXPECT_DOUBLE_EQ(model.config().L_ref, 0.8);
}

TEST(PerStageLength, AerodynamicsRejectsOutOfEnvelopeLref) {
    EXPECT_THROW(build_minimal_aero(100.0), std::invalid_argument);
}

TEST(PerStageLength, AerodynamicsRequiresIndependentBodyDiameter) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 2.0;
    cfg.D_body = 0.0;
    const std::vector<double> mach{0.5, 1.0};
    const std::vector<double> alpha{0.0, 5.0};
    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    tables.cn = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    tables.cm = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    EXPECT_THROW(AerodynamicsModel(std::move(cfg), std::move(tables)),
                 std::invalid_argument)
        << "D_body must not silently inherit axial L_ref";
}

// `L_ref` has one convention on every path: body AXIAL LENGTH. Diameter is an
// independent required scalar in D_body. This prevents Reynolds and moment
// transfer from changing according to the builder used.
TEST(PerStageLength, AerodynamicsAcceptsLongBodyLref) {
    EXPECT_NO_THROW(build_minimal_aero(9.85915));  // ZO_n body length
    EXPECT_NO_THROW(build_minimal_aero(0.61));   // tactical axial body length
    EXPECT_NO_THROW(build_minimal_aero(50.0));   // inclusive frame-length ceiling
    EXPECT_THROW(build_minimal_aero(0.076), std::invalid_argument)
        << "a caliber must not be accepted as axial L_ref";
}

TEST(PerStageLength, AerodynamicsSetReferenceLengthRejectsOutOfEnvelope) {
    AerodynamicsModel model = build_minimal_aero(2.0);
    EXPECT_THROW(model.set_reference_length(60.0), std::invalid_argument);
}

// ──────────────────────────────────────────────────────────────────────
// Rule #32 native-caller defense — MassPropertiesModel ctor envelope check
// ──────────────────────────────────────────────────────────────────────
//
// Gap B closure (Page 1.2 deep-inspection follow-up, 2026-05-24): the
// pybind binding (jihad_py_module.cpp:1166-1168) already asserts every
// per-stage axial_length_m crossing the /api/runs wire. Native C++
// callers (fleet_runner, ctest, future scripts) build
// StagePropertiesConfig.axial_length_m directly though — until this
// session the envelope assertion was never invoked on their path. The
// MassPropertiesModel ctor is the natural choke point; these tests
// pin every out-of-band value to throw + every in-band value to pass.
//
// The ``axial_length_m == 0`` sentinel ("not authored") must stay
// silent — covered by ``RemainingAuthoredNulloptWhenAnyStageMissing``
// above and ``AcceptsZeroSentinelInCtor`` here.
//
// @req SR-DSN-MULTISTAGE-LENGTH-001 Rule #32 + Rule #12

static StagePropertiesConfig minimal_stage_with_length(double L_m) {
    StagePropertiesConfig s;
    s.stage_id = 1;
    s.name = "Stage 1";
    s.mass_dry = 100.0;
    s.mass_propellant = 50.0;
    s.Ixx_full = 5.0;
    s.Iyy_full = 100.0;
    s.Izz_full = 100.0;
    s.Ixx_empty = 3.0;
    s.Iyy_empty = 60.0;
    s.Izz_empty = 60.0;
    s.xcg_full = 2.0;
    s.xcg_empty = 1.8;
    s.burn_time = 5.0;
    s.has_motor = true;
    s.has_fins = true;
    s.axial_length_m = L_m;
    return s;
}

TEST(PerStageLength, MassPropertiesAcceptsZeroSentinelInCtor) {
    // Zero is the "not authored" sentinel; ctor must accept it silently
    // so legacy single-stage rockets (pre-J-R7.31.8) keep working.
    MassPropertiesConfig cfg;
    cfg.stages = {minimal_stage_with_length(0.0)};
    EXPECT_NO_THROW({ MassPropertiesModel m(std::move(cfg)); });
}

TEST(PerStageLength, MassPropertiesAcceptsBoundaryLengths) {
    // 0.05 m and 30.0 m are the inclusive envelope bounds — both must pass.
    MassPropertiesConfig low;
    low.stages = {minimal_stage_with_length(
        jihad::physical_envelope::kVehicleStageAxialLengthMinM)};
    EXPECT_NO_THROW({ MassPropertiesModel m(std::move(low)); });

    MassPropertiesConfig high;
    high.stages = {minimal_stage_with_length(
        jihad::physical_envelope::kVehicleStageAxialLengthMaxM)};
    EXPECT_NO_THROW({ MassPropertiesModel m(std::move(high)); });
}

TEST(PerStageLength, MassPropertiesRejectsBelowMin) {
    // 0.04 m is below the 0.05 m floor (physical-envelope registry).
    MassPropertiesConfig cfg;
    cfg.stages = {minimal_stage_with_length(0.04)};
    EXPECT_THROW({ MassPropertiesModel m(std::move(cfg)); },
                 std::invalid_argument);
}

TEST(PerStageLength, MassPropertiesRejectsAboveMax) {
    // 31.0 m exceeds the 30.0 m ceiling (Saturn-V S-IC is out of scope).
    MassPropertiesConfig cfg;
    cfg.stages = {minimal_stage_with_length(31.0)};
    EXPECT_THROW({ MassPropertiesModel m(std::move(cfg)); },
                 std::invalid_argument);
}

TEST(PerStageLength, MassPropertiesRejectsNaN) {
    // Rule #12 adversarial — NaN must reject (assert_*'s isfinite gate).
    MassPropertiesConfig cfg;
    cfg.stages = {minimal_stage_with_length(
        std::numeric_limits<double>::quiet_NaN())};
    EXPECT_THROW({ MassPropertiesModel m(std::move(cfg)); },
                 std::invalid_argument);
}

TEST(PerStageLength, MassPropertiesRejectsInfinity) {
    // Rule #12 adversarial — +Inf must reject (assert_*'s isfinite gate).
    MassPropertiesConfig cfg;
    cfg.stages = {minimal_stage_with_length(
        std::numeric_limits<double>::infinity())};
    EXPECT_THROW({ MassPropertiesModel m(std::move(cfg)); },
                 std::invalid_argument);
}

TEST(PerStageLength, MassPropertiesRejectsNegativeAuthored) {
    // Rule #12 + Rule #13 — Negative lengths are nonsensical AND
    // observable (they slip past the ``== 0`` sentinel gate, run into
    // the envelope check, and fail there). Pinning this contract
    // means a caller can never silently pass ``-0.5`` and have the
    // simulator treat it as "not authored" — they get a loud error
    // instead, surfacing the bug at construction time.
    MassPropertiesConfig cfg;
    cfg.stages = {minimal_stage_with_length(-0.5)};
    EXPECT_THROW({ MassPropertiesModel m(std::move(cfg)); },
                 std::invalid_argument);
}

TEST(PerStageLength, MassPropertiesRejectsBadValueOnSecondStage) {
    // Multi-stage path — the offending stage is the second one. The ctor
    // must still detect it (the loop iterates over all stages, not just
    // the first).
    MassPropertiesConfig cfg;
    cfg.stages = {
        minimal_stage_with_length(1.0),   // ok
        minimal_stage_with_length(50.0),  // out-of-envelope
    };
    EXPECT_THROW({ MassPropertiesModel m(std::move(cfg)); },
                 std::invalid_argument);
}
