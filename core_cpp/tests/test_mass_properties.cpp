/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_mass_properties.cpp — GoogleTest unit tests for MassPropertiesModel.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <string>

#include "golden_mass_properties.hpp"
#include "jihad/dynamics/mass_properties.hpp"

using jihad::Matrix3;
using jihad::Vector3;
using jihad::dynamics::InertiaInterpolation;
using jihad::dynamics::GncSeparationLogicConfig;
using jihad::dynamics::MassPropertiesConfig;
using jihad::dynamics::MassPropertiesModel;
using jihad::dynamics::MassThrustCurve;
using jihad::dynamics::SeparationMode;
using jihad::dynamics::SeparationTrigger;
using jihad::dynamics::StagePropertiesConfig;
using jihad::dynamics::StageMassSemantics;
namespace gold = jihad::test::golden::mass_properties;

// ===========================================================================
// Helpers
// ===========================================================================
static inline double bits_to_double(uint64_t b) {
    double d;
    std::memcpy(&d, &b, sizeof(d));
    return d;
}
static inline uint64_t double_to_bits(double d) {
    uint64_t b;
    std::memcpy(&b, &d, sizeof(b));
    return b;
}
static inline uint64_t ulp_distance(double a, double b) {
    if (std::isnan(a) || std::isnan(b)) return UINT64_MAX;
    if (a == b) return 0;
    if ((a < 0) != (b < 0)) {
        if (a == 0.0 && b == 0.0) return 0;
        return UINT64_MAX;
    }
    uint64_t ba = double_to_bits(a);
    uint64_t bb = double_to_bits(b);
    return (ba > bb) ? (ba - bb) : (bb - ba);
}

#define EXPECT_NEAR_ULP(actual, expected, max_ulp)                       \
    do {                                                                 \
        double a_val = (actual);                                         \
        double e_val = bits_to_double(expected);                         \
        uint64_t d = ulp_distance(a_val, e_val);                         \
        EXPECT_LE(d, static_cast<uint64_t>(max_ulp))                     \
            << "actual=" << a_val << "  expected=" << e_val              \
            << "  ulp=" << d;                                            \
    } while (0)

template <typename ArrT>
static std::vector<double> arr_to_vec(const ArrT& bits_arr) {
    std::vector<double> v;
    v.reserve(bits_arr.size());
    for (auto b : bits_arr) v.push_back(bits_to_double(b));
    return v;
}

static void set_gnc_elapsed_separation(StagePropertiesConfig& cfg,
                                       double elapsed_s) {
    cfg.separation_trigger = SeparationTrigger::Burnout;
    cfg.gnc_separation_logic.enabled = true;
    cfg.gnc_separation_logic.minimum_stage_elapsed_s = 0.0;
    cfg.gnc_separation_logic.elapsed_time_enabled = true;
    cfg.gnc_separation_logic.elapsed_time_at_least_s = elapsed_s;
}

// ===========================================================================
// Builders matching generate_golden_mass_properties.py
// ===========================================================================
static StagePropertiesConfig single_linear_cfg() {
    StagePropertiesConfig cfg;
    cfg.mass_dry = 80.0;
    cfg.mass_propellant = 50.0;
    cfg.Ixx_full = 5.0;
    cfg.Iyy_full = 60.0;
    cfg.Izz_full = 60.0;
    cfg.Ixx_empty = 3.5;
    cfg.Iyy_empty = 35.0;
    cfg.Izz_empty = 35.0;
    cfg.xcg_full = 1.5;
    cfg.xcg_empty = 1.2;
    cfg.burn_time = 6.0;
    cfg.Ixy_full = 0.5;
    cfg.Iyz_full = 0.3;
    cfg.Ixy_empty = 0.5;
    cfg.Iyz_empty = 0.3;
    return cfg;
}

static MassPropertiesModel build_linear() {
    MassPropertiesConfig cfg;
    cfg.stages.push_back(single_linear_cfg());
    return MassPropertiesModel(std::move(cfg));
}

static MassPropertiesModel build_nonlinear() {
    // propellant_mass override (50.0) ensures fraction is normalized to the
    // stage's total propellant mass — matches Python's behavior in
    // mass_properties.py::_parse_config().
    auto curve = std::make_shared<MassThrustCurve>(
        arr_to_vec(gold::THRUST_TIME), arr_to_vec(gold::THRUST_VALS),
        arr_to_vec(gold::MFLOW_VALS), /*propellant_mass=*/50.0);
    // Match SINGLE_STAGE_NL_CFG exactly: no off-diagonal Ixy/Iyz terms.
    StagePropertiesConfig sc;
    sc.mass_dry = 80.0;
    sc.mass_propellant = 50.0;
    sc.Ixx_full = 5.0;
    sc.Iyy_full = 60.0;
    sc.Izz_full = 60.0;
    sc.Ixx_empty = 3.5;
    sc.Iyy_empty = 35.0;
    sc.Izz_empty = 35.0;
    sc.xcg_full = 1.5;
    sc.xcg_empty = 1.2;
    sc.burn_time = 6.0;
    sc.thrust_curve = curve;
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    return MassPropertiesModel(std::move(cfg));
}

static MassPropertiesModel build_two_stage(double first_burn_time_s = 8.0) {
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
    s1.burn_time = first_burn_time_s;
    s1.has_motor = true;
    s1.has_fins = true;
    s1.separation_trigger = SeparationTrigger::Burnout;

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

    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(s1));
    cfg.stages.push_back(std::move(s2));
    return MassPropertiesModel(std::move(cfg));
}

static GncSeparationLogicConfig base_gnc_separation_logic() {
    GncSeparationLogicConfig logic;
    logic.enabled = true;
    logic.minimum_stage_elapsed_s = 5.0;
    logic.stop_control_to_belt_s = 0.03;
    logic.belt_to_push_s = 0.05;
    logic.push_to_separation_s = 0.02;
    return logic;
}

static MassPropertiesModel build_gnc_separation_model(
    const GncSeparationLogicConfig& logic) {
    StagePropertiesConfig source = single_linear_cfg();
    source.stage_id = 1;
    source.name = "GNC source stage";
    source.gnc_separation_logic = logic;

    StagePropertiesConfig following = single_linear_cfg();
    following.stage_id = 2;
    following.name = "Following stage";
    following.mass_propellant = 0.0;
    following.has_motor = false;

    MassPropertiesConfig cfg;
    cfg.stages = {source, following};
    return MassPropertiesModel(std::move(cfg));
}

TEST(MassPropertiesGncSeparation, InhibitAndStrictQbarBoundaryMatchSignedPolicy) {
    auto logic = base_gnc_separation_logic();
    logic.dynamic_pressure_enabled = true;
    logic.dynamic_pressure_below_pa = 3000.0;

    auto before_inhibit = build_gnc_separation_model(logic);
    EXPECT_FALSE(before_inhibit.check_separation(4.999, 2999.0, 100.0));

    auto exact_boundary = build_gnc_separation_model(logic);
    EXPECT_FALSE(exact_boundary.check_separation(5.0, 3000.0, 100.0))
        << "the recovered policy is qbar < threshold, not <= threshold";

    auto below_boundary = build_gnc_separation_model(logic);
    EXPECT_FALSE(below_boundary.execute_separation(4.999, 2999.0, 100.0))
        << "direct execution must not bypass the signed minimum inhibit";
    EXPECT_FALSE(below_boundary.execute_separation(5.0, 9000.0, 100.0))
        << "direct execution must not bypass the signed ANY conditions";
    EXPECT_FALSE(below_boundary.check_separation(5.0, 2999.0, 100.0))
        << "the condition latches first; its command sequence must still run";
    EXPECT_TRUE(below_boundary.separation_sequence_active(5.0));
    EXPECT_FALSE(below_boundary.separation_push_command_reached(0, 5.079));
    EXPECT_TRUE(below_boundary.separation_push_command_reached(0, 5.08));
    EXPECT_FALSE(below_boundary.check_separation(5.099, 9000.0, 100.0));
    EXPECT_TRUE(below_boundary.execute_separation(5.10, 9000.0, 100.0));
    EXPECT_EQ(below_boundary.current_stage_idx(), 1);
}

TEST(MassPropertiesGncSeparation, AnyConditionCanLatchTheOneShotSequence) {
    auto elapsed_logic = base_gnc_separation_logic();
    elapsed_logic.elapsed_time_enabled = true;
    elapsed_logic.elapsed_time_at_least_s = 8.0;
    auto elapsed = build_gnc_separation_model(elapsed_logic);
    EXPECT_FALSE(elapsed.check_separation(7.999, 9000.0, 100.0));
    EXPECT_FALSE(elapsed.check_separation(8.0, 9000.0, 100.0));
    EXPECT_TRUE(elapsed.check_separation(8.101, 9000.0, 100.0));

    auto velocity_logic = base_gnc_separation_logic();
    velocity_logic.vertical_velocity_enabled = true;
    velocity_logic.vertical_velocity_below_m_s = 0.0;
    auto exact_velocity = build_gnc_separation_model(velocity_logic);
    EXPECT_FALSE(exact_velocity.check_separation(5.0, 9000.0, 0.0));
    auto descending = build_gnc_separation_model(velocity_logic);
    EXPECT_FALSE(descending.check_separation(5.0, 9000.0, -0.01));
    EXPECT_TRUE(descending.check_separation(5.101, 9000.0, 100.0));

    auto burnout_logic = base_gnc_separation_logic();
    burnout_logic.burnout_enabled = true;
    auto burnout = build_gnc_separation_model(burnout_logic);
    EXPECT_FALSE(burnout.check_separation(5.999, 9000.0, 100.0));
    EXPECT_FALSE(burnout.check_separation(6.0, 9000.0, 100.0));
    EXPECT_TRUE(burnout.check_separation(6.101, 9000.0, 100.0));
}

TEST(MassPropertiesGncSeparation, RejectsIgnoredOrContradictoryPolicyPayloads) {
    auto disabled = single_linear_cfg();
    disabled.gnc_separation_logic.elapsed_time_at_least_s = 80.0;
    MassPropertiesConfig disabled_cfg;
    disabled_cfg.stages = {disabled};
    EXPECT_THROW(MassPropertiesModel(std::move(disabled_cfg)),
                 std::invalid_argument);

    auto manual = single_linear_cfg();
    manual.separation_trigger = SeparationTrigger::Manual;
    manual.gnc_separation_logic = base_gnc_separation_logic();
    manual.gnc_separation_logic.elapsed_time_enabled = true;
    manual.gnc_separation_logic.elapsed_time_at_least_s = 80.0;
    MassPropertiesConfig manual_cfg;
    manual_cfg.stages = {manual};
    EXPECT_THROW(MassPropertiesModel(std::move(manual_cfg)),
                 std::invalid_argument);
}

// ===========================================================================
// Validation tests
// ===========================================================================
TEST(MassProperties, RejectsEmptyStages) {
    MassPropertiesConfig cfg;
    EXPECT_THROW(MassPropertiesModel{cfg}, std::invalid_argument);
}

TEST(MassProperties, RejectsZeroDryMass) {
    StagePropertiesConfig sc = single_linear_cfg();
    sc.mass_dry = 0.0;
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    EXPECT_THROW(MassPropertiesModel{cfg}, std::invalid_argument);
}

TEST(MassProperties, RejectsPropellantWithoutMotor) {
    StagePropertiesConfig sc = single_linear_cfg();
    sc.has_motor = false;
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    EXPECT_THROW(MassPropertiesModel{cfg}, std::invalid_argument);
}

TEST(MassProperties, RejectsNegativeIxxFull) {
    StagePropertiesConfig sc = single_linear_cfg();
    sc.Ixx_full = -1.0;
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    EXPECT_THROW(MassPropertiesModel{cfg}, std::invalid_argument);
}

TEST(MassProperties, ParallelAxisTheorem_Trivial) {
    Matrix3 I = Matrix3::Identity();
    Vector3 zero = Vector3::Zero();
    Matrix3 result = MassPropertiesModel::parallel_axis_theorem(I, 5.0, zero);
    EXPECT_TRUE(result.isApprox(I));
}

TEST(MassProperties, ParallelAxisTheorem_XOffset) {
    Matrix3 I = Matrix3::Zero();
    I(0, 0) = 1.0;
    I(1, 1) = 2.0;
    I(2, 2) = 3.0;
    Vector3 offset(1.0, 0.0, 0.0);
    Matrix3 result =
        MassPropertiesModel::parallel_axis_theorem(I, 5.0, offset);
    // Steiner: m * (d²·I − d⊗dᵀ); d=[1,0,0], so adds m*[0,0,0;0,1,0;0,0,1]*1
    EXPECT_DOUBLE_EQ(result(0, 0), 1.0);
    EXPECT_DOUBLE_EQ(result(1, 1), 2.0 + 5.0);
    EXPECT_DOUBLE_EQ(result(2, 2), 3.0 + 5.0);
}

// ===========================================================================
// Parity with golden master — single linear stage
// ===========================================================================
TEST(MassPropertiesParity, SingleLinear) {
    auto m = build_linear();
    for (std::size_t i = 0; i < gold::QUERY_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::QUERY_TIMES[i]);
        SCOPED_TRACE("t=" + std::to_string(t));
        EXPECT_NEAR_ULP(m.get_mass(t), gold::LIN_MASS[i], 4);
        EXPECT_NEAR_ULP(m.get_cg_location(t), gold::LIN_CG[i], 8);
        EXPECT_NEAR_ULP(m.get_mass_flow_rate(t), gold::LIN_MFLOW[i], 4);
        Matrix3 I = m.get_inertia_matrix(t);
        EXPECT_NEAR_ULP(I(0, 0), gold::LIN_IXX[i], 64);
        EXPECT_NEAR_ULP(I(1, 1), gold::LIN_IYY[i], 64);
        EXPECT_NEAR_ULP(I(2, 2), gold::LIN_IZZ[i], 64);
        EXPECT_NEAR_ULP(I(0, 1), gold::LIN_IXY[i], 64);
        EXPECT_NEAR_ULP(I(0, 2), gold::LIN_IXZ[i], 64);
        EXPECT_NEAR_ULP(I(1, 2), gold::LIN_IYZ[i], 64);
    }
}

// ===========================================================================
// Parity — non-linear thrust curve
// ===========================================================================
TEST(MassPropertiesParity, SingleNonLinear) {
    auto m = build_nonlinear();
    for (std::size_t i = 0; i < gold::QUERY_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::QUERY_TIMES[i]);
        SCOPED_TRACE("t=" + std::to_string(t));
        EXPECT_NEAR_ULP(m.get_mass(t), gold::NL_MASS[i], 8);
        EXPECT_NEAR_ULP(m.get_cg_location(t), gold::NL_CG[i], 16);
        EXPECT_NEAR_ULP(m.get_mass_flow_rate(t), gold::NL_MFLOW[i], 16);
        Matrix3 I = m.get_inertia_matrix(t);
        EXPECT_NEAR_ULP(I(0, 0), gold::NL_IXX[i], 128);
        EXPECT_NEAR_ULP(I(1, 1), gold::NL_IYY[i], 128);
        EXPECT_NEAR_ULP(I(2, 2), gold::NL_IZZ[i], 128);
    }
}

// ===========================================================================
// Parity — two-stage rocket (no separation yet)
// ===========================================================================
TEST(MassPropertiesParity, TwoStage_NoSeparation) {
    auto m = build_two_stage();
    for (std::size_t i = 0; i < gold::QUERY_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::QUERY_TIMES[i]);
        SCOPED_TRACE("t=" + std::to_string(t));
        EXPECT_NEAR_ULP(m.get_mass(t), gold::S2_MASS[i], 4);
        EXPECT_NEAR_ULP(m.get_cg_location(t), gold::S2_CG[i], 16);
        Matrix3 I = m.get_inertia_matrix(t);
        EXPECT_NEAR_ULP(I(0, 0), gold::S2_IXX[i], 64);
        EXPECT_NEAR_ULP(I(1, 1), gold::S2_IYY[i], 64);
        EXPECT_NEAR_ULP(I(2, 2), gold::S2_IZZ[i], 64);
    }
}

// ===========================================================================
// Parity — two-stage with separation at t=8.5
// ===========================================================================
TEST(MassPropertiesParity, TwoStage_AfterSeparation) {
    auto m = build_two_stage();
    EXPECT_TRUE(m.execute_separation(8.5));
    EXPECT_EQ(m.current_stage_idx(), 1);

    for (std::size_t i = 0; i < gold::SEP_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::SEP_TIMES[i]);
        SCOPED_TRACE("t=" + std::to_string(t));
        EXPECT_NEAR_ULP(m.get_mass(t), gold::SEP_MASS[i], 4);
        EXPECT_NEAR_ULP(m.get_cg_location(t), gold::SEP_CG[i], 16);
        Matrix3 I = m.get_inertia_matrix(t);
        EXPECT_NEAR_ULP(I(0, 0), gold::SEP_IXX[i], 64);
        EXPECT_NEAR_ULP(I(1, 1), gold::SEP_IYY[i], 64);
        EXPECT_NEAR_ULP(I(2, 2), gold::SEP_IZZ[i], 64);
    }
}

// ===========================================================================
// Parity — mass-driven inertia
// ===========================================================================
TEST(MassPropertiesParity, InertiaFromMass) {
    auto m = build_linear();
    for (std::size_t i = 0; i < gold::TEST_MASSES.size(); ++i) {
        const double mass = bits_to_double(gold::TEST_MASSES[i]);
        SCOPED_TRACE("mass=" + std::to_string(mass));
        Matrix3 I = m.get_inertia_matrix_from_mass(mass);
        EXPECT_NEAR_ULP(I(0, 0), gold::MASS_DRIVEN_IXX[i], 128);
        EXPECT_NEAR_ULP(I(1, 1), gold::MASS_DRIVEN_IYY[i], 128);
        EXPECT_NEAR_ULP(I(2, 2), gold::MASS_DRIVEN_IZZ[i], 128);
    }
}

TEST(MassProperties, CgFromMassUsesLivePropellantFractionNotLinearTime) {
    StagePropertiesConfig stage;
    stage.mass_dry = 100.0;
    stage.mass_propellant = 100.0;
    stage.Ixx_full = stage.Iyy_full = stage.Izz_full = 200.0;
    stage.Ixx_empty = stage.Iyy_empty = stage.Izz_empty = 100.0;
    stage.xcg_full = 2.0;
    stage.xcg_empty = 1.0;
    stage.burn_time = 10.0;

    MassPropertiesConfig cfg;
    cfg.stages = {stage};
    MassPropertiesModel model(std::move(cfg));

    // A time-only model at t=1 s would report 10% consumed (CG=1.9 m).
    EXPECT_DOUBLE_EQ(model.get_cg_location(1.0), 1.9);
    // The integrated plant mass says 50% consumed and is authoritative.
    EXPECT_DOUBLE_EQ(model.get_cg_location_from_mass(150.0), 1.5);
    EXPECT_DOUBLE_EQ(model.get_cg_location_from_mass(200.0), 2.0);
    EXPECT_DOUBLE_EQ(model.get_cg_location_from_mass(100.0), 1.0);
}

TEST(MassProperties, CgFromMassPreservesAccumulatedShift) {
    auto model = build_linear();
    const double current_mass = model.total_mass_initial();
    const double nominal = model.get_cg_location_from_mass(current_mass);
    model.shift_cg(0.125, 0.0, 0.0);
    EXPECT_DOUBLE_EQ(
        model.get_cg_location_from_mass(current_mass), nominal + 0.125);
}

TEST(MassProperties, CgFromMassRejectsNonFiniteMass) {
    auto model = build_linear();
    EXPECT_THROW(
        model.get_cg_location_from_mass(
            std::numeric_limits<double>::quiet_NaN()),
        std::invalid_argument);
    EXPECT_THROW(
        model.get_cg_location_from_mass(
            std::numeric_limits<double>::infinity()),
        std::invalid_argument);
}

// ===========================================================================
// Edge cases
// ===========================================================================
TEST(MassProperties, NegativeTimeClamps) {
    auto m = build_linear();
    EXPECT_DOUBLE_EQ(m.get_mass(-1.0), m.get_mass(0.0));
    EXPECT_DOUBLE_EQ(m.get_cg_location(-5.0), m.get_cg_location(0.0));
    EXPECT_DOUBLE_EQ(m.get_mass_flow_rate(-1.0), 0.0);
}

TEST(MassProperties, PostBurnoutMassConstant) {
    auto m = build_linear();
    const double m1 = m.get_mass(7.0);
    const double m2 = m.get_mass(100.0);
    EXPECT_DOUBLE_EQ(m1, m2);
    EXPECT_DOUBLE_EQ(m.get_mass_flow_rate(7.0), 0.0);
}

TEST(MassProperties, SeparationDropsStageMass) {
    auto m = build_two_stage();
    const double m_pre = m.get_mass(8.5);
    EXPECT_TRUE(m.execute_separation(8.5));
    const double m_post = m.get_mass(8.5);
    EXPECT_LT(m_post, m_pre);
    EXPECT_GT(m.total_separation_mass(), 0.0);
}

TEST(MassProperties, BurnoutSeparationUsesBurnoutEpoch) {
    auto m = build_two_stage();
    EXPECT_FALSE(m.check_separation(7.99, 0.0, 0.0));
    EXPECT_TRUE(m.check_separation(8.0, 0.0, 0.0));
    EXPECT_TRUE(m.execute_separation(8.0));
    EXPECT_EQ(m.current_stage_idx(), 1);
}

TEST(MassProperties, DecimalTickAccumulationDoesNotDelayTimedSeparation) {
    auto m = build_two_stage(45.71);
    double accumulated_time_s = 0.0;
    for (int tick = 0; tick < 4572; ++tick) {
        accumulated_time_s += 0.01;
    }
    ASSERT_LT(accumulated_time_s, 45.72);
    EXPECT_TRUE(m.check_separation(accumulated_time_s, 0.0, 0.0));
    EXPECT_FALSE(m.check_separation(accumulated_time_s - 0.01, 0.0, 0.0));
}

TEST(MassProperties,
     BurnoutSeparationUsesPhysicalCurveEndpointNotTenPercentCharacteristic) {
    auto curve = std::make_shared<MassThrustCurve>(
        std::vector<double>{0.0, 1.0, 1.5, 2.0},
        std::vector<double>{0.0, 100.0, 20.0, 0.0});

    StagePropertiesConfig booster;
    booster.stage_id = 1;
    booster.name = "tail-off-booster";
    booster.mass_dry = 10.0;
    booster.mass_propellant = 5.0;
    booster.Ixx_full = booster.Ixx_empty = 1.0;
    booster.Iyy_full = booster.Iyy_empty = 2.0;
    booster.Izz_full = booster.Izz_empty = 2.0;
    booster.xcg_full = booster.xcg_empty = 1.0;
    booster.has_motor = true;
    booster.thrust_curve = curve;
    booster.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig upper = booster;
    upper.stage_id = 2;
    upper.name = "upper";
    upper.mass_propellant = 0.0;
    upper.has_motor = false;
    upper.thrust_curve.reset();

    MassPropertiesConfig cfg;
    cfg.stages = {booster, upper};
    MassPropertiesModel model(std::move(cfg));

    ASSERT_DOUBLE_EQ(curve->get_burnout_time(), 1.5)
        << "fixture must retain a distinct 10%-peak characteristic epoch";
    ASSERT_DOUBLE_EQ(curve->get_depletion_time(), 2.0);
    EXPECT_FALSE(model.check_separation(1.99, 0.0, 0.0))
        << "characteristic burnout must not jettison live tail-off";
    EXPECT_TRUE(model.check_separation(2.0, 0.0, 0.0))
        << "physical depletion endpoint is the separation boundary";
}

TEST(MassProperties, AuthoredStageLengthsTranslateAndRebaseLocalCgFrames) {
    StagePropertiesConfig booster;
    booster.stage_id = 1;
    booster.name = "booster";
    booster.mass_dry = 10.0;
    booster.Ixx_full = booster.Ixx_empty = 1.0;
    booster.Iyy_full = booster.Iyy_empty = 2.0;
    booster.Izz_full = booster.Izz_empty = 2.0;
    booster.xcg_full = booster.xcg_empty = 2.0;
    booster.axial_length_m = 4.0;
    booster.has_motor = false;
    set_gnc_elapsed_separation(booster, 1.0);

    StagePropertiesConfig upper;
    upper.stage_id = 2;
    upper.name = "upper";
    upper.mass_dry = 5.0;
    upper.Ixx_full = upper.Ixx_empty = 0.5;
    upper.Iyy_full = upper.Iyy_empty = 1.0;
    upper.Izz_full = upper.Izz_empty = 1.0;
    upper.xcg_full = upper.xcg_empty = 1.0;
    upper.axial_length_m = 2.0;
    upper.has_motor = false;

    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(booster));
    cfg.stages.push_back(std::move(upper));
    MassPropertiesModel model(std::move(cfg));

    // Upper-stage local CG=1 m lies at x=4+1 m in the attached frame.
    EXPECT_DOUBLE_EQ(model.get_cg_location(0.0),
                     (10.0 * 2.0 + 5.0 * 5.0) / 15.0);
    EXPECT_TRUE(model.execute_separation(1.0));
    EXPECT_EQ(model.current_stage_idx(), 1);
    // After separation the active upper-stage origin is rebased to x=0.
    EXPECT_DOUBLE_EQ(model.get_cg_location(1.0), 1.0);
}

TEST(MassProperties, SeparationFailsAfterFinalStage) {
    auto m = build_two_stage();
    EXPECT_TRUE(m.execute_separation(8.5));
    EXPECT_FALSE(m.execute_separation(20.0));
}

TEST(MassProperties, ResetReturnsToInitialState) {
    auto m = build_two_stage();
    const double m0 = m.get_mass(0.0);
    m.execute_separation(8.5);
    m.reset();
    EXPECT_EQ(m.current_stage_idx(), 0);
    EXPECT_EQ(m.total_separation_mass(), 0.0);
    EXPECT_DOUBLE_EQ(m.get_mass(0.0), m0);
}

// ===========================================================================
// J-R7.11.2 Phase C — Coast stage Burnout-with-coast-timer fallback.
//
// An unpowered stage has no physical burnout event.  Its logical dwell is
// therefore authored explicitly by GNC and never inferred from Vehicle.
//
// This unblocks HGV boost-glide (boost solid + coast glide) and
// Pershing-RV midcourse coast (boost solid + coast RV) end-to-end.
// ===========================================================================

static MassPropertiesModel build_boost_then_coast() {
    // Stage 1: powered solid booster (5 s burn). Stage 2: unpowered
    // coast stage with a signed GNC elapsed-time condition of 12 s.
    StagePropertiesConfig boost;
    boost.stage_id = 1;
    boost.name = "Boost";
    boost.mass_dry = 200.0;
    boost.mass_propellant = 150.0;
    boost.Ixx_full = 10.0;
    boost.Iyy_full = 250.0;
    boost.Izz_full = 250.0;
    boost.Ixx_empty = 6.0;
    boost.Iyy_empty = 120.0;
    boost.Izz_empty = 120.0;
    boost.xcg_full = 3.0;
    boost.xcg_empty = 2.5;
    boost.burn_time = 5.0;
    boost.has_motor = true;
    boost.has_fins = true;
    boost.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig coast;
    coast.stage_id = 2;
    coast.name = "Coast";
    coast.mass_dry = 80.0;
    coast.mass_propellant = 0.0;       // coast carries no propellant
    coast.Ixx_full = 3.0;
    coast.Iyy_full = 50.0;
    coast.Izz_full = 50.0;
    coast.Ixx_empty = 3.0;
    coast.Iyy_empty = 50.0;
    coast.Izz_empty = 50.0;
    coast.xcg_full = 1.0;
    coast.xcg_empty = 1.0;
    coast.burn_time = 0.0;             // no burn on coast
    coast.has_motor = false;           // coast = unpowered
    coast.has_fins = true;
    set_gnc_elapsed_separation(coast, 12.0);

    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(boost));
    cfg.stages.push_back(std::move(coast));
    return MassPropertiesModel(std::move(cfg));
}

TEST(MassProperties, CoastStageBurnoutWithCoastTimerFires) {
    // J-R7.11.2 — Boost separates at burnout (t=5s). After that the
    // current_stage_idx_ advances to the coast stage (stage 1). The
    // coast stage's separation should fire when local_t >= 12s, i.e.
    // global t >= 5 + 12 = 17s (when stage_start_times_[1] = 5).
    auto m = build_boost_then_coast();
    // Booster burnout separation at t=5s.
    EXPECT_TRUE(m.check_separation(5.0, 0.0, 0.0));
    EXPECT_TRUE(m.execute_separation(5.0));
    EXPECT_EQ(m.current_stage_idx(), 1);
    // Coast stage: local_t = global_t - 5. At t=10 (local_t=5) the
    // signed elapsed condition remains false until local_t >= 12.
    // Coast stage is the FINAL stage in this 2-stage stack, so the
    // C++ guard `current_stage_idx_ >= num_stages() - 1` returns false
    // unconditionally. To test the timer path we need a 3-stage stack
    // where the coast is in the middle — built below.
    EXPECT_FALSE(m.check_separation(10.0, 0.0, 0.0));
}

static MassPropertiesModel build_boost_coast_terminal() {
    // 3-stage stack: solid boost → unpowered coast (12 s coast timer)
    // → solid terminal. Lets us verify the coast Burnout fallback
    // actually fires on a non-final stage.
    StagePropertiesConfig boost;
    boost.stage_id = 1;
    boost.name = "Boost";
    boost.mass_dry = 200.0;
    boost.mass_propellant = 150.0;
    boost.Ixx_full = 10.0; boost.Iyy_full = 250.0; boost.Izz_full = 250.0;
    boost.Ixx_empty = 6.0; boost.Iyy_empty = 120.0; boost.Izz_empty = 120.0;
    boost.xcg_full = 3.0; boost.xcg_empty = 2.5;
    boost.burn_time = 5.0; boost.has_motor = true; boost.has_fins = true;
    boost.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig coast;
    coast.stage_id = 2;
    coast.name = "Coast";
    coast.mass_dry = 80.0; coast.mass_propellant = 0.0;
    coast.Ixx_full = 3.0; coast.Iyy_full = 50.0; coast.Izz_full = 50.0;
    coast.Ixx_empty = 3.0; coast.Iyy_empty = 50.0; coast.Izz_empty = 50.0;
    coast.xcg_full = 1.0; coast.xcg_empty = 1.0;
    coast.burn_time = 0.0; coast.has_motor = false; coast.has_fins = true;
    set_gnc_elapsed_separation(coast, 12.0);

    StagePropertiesConfig terminal;
    terminal.stage_id = 3;
    terminal.name = "Terminal";
    terminal.mass_dry = 30.0; terminal.mass_propellant = 10.0;
    terminal.Ixx_full = 1.0; terminal.Iyy_full = 20.0; terminal.Izz_full = 20.0;
    terminal.Ixx_empty = 0.8; terminal.Iyy_empty = 15.0; terminal.Izz_empty = 15.0;
    terminal.xcg_full = 0.5; terminal.xcg_empty = 0.4;
    terminal.burn_time = 2.0; terminal.has_motor = true; terminal.has_fins = true;

    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(boost));
    cfg.stages.push_back(std::move(coast));
    cfg.stages.push_back(std::move(terminal));
    return MassPropertiesModel(std::move(cfg));
}

TEST(MassProperties, CoastStageInMiddleFiresAtCoastTimer) {
    // J-R7.11.2 — 3-stage boost → coast → terminal. The coast stage
    // must separate when its signed GNC elapsed condition expires, advancing
    // to the terminal stage. Without the fix the coast stage was
    // stuck (has_motor=false on Burnout → never fires).
    auto m = build_boost_coast_terminal();
    // Boost burnout at t=5s.
    EXPECT_TRUE(m.check_separation(5.0, 0.0, 0.0));
    EXPECT_TRUE(m.execute_separation(5.0));
    EXPECT_EQ(m.current_stage_idx(), 1);
    // Coast: at local_t < 12 (global t < 17) separation must NOT fire.
    EXPECT_FALSE(m.check_separation(10.0, 0.0, 0.0));
    EXPECT_FALSE(m.check_separation(16.99, 0.0, 0.0));
    // At local_t >= 12 (global t >= 17), the coast timer fires.
    EXPECT_TRUE(m.check_separation(17.0, 0.0, 0.0));
    EXPECT_TRUE(m.execute_separation(17.0));
    EXPECT_EQ(m.current_stage_idx(), 2);
}

TEST(MassProperties, CoastStageWithoutGncConditionDoesNotSeparate) {
    // Defensive: an unpowered stage without a GNC policy has no burnout
    // event and must never invent a timer.
    StagePropertiesConfig boost;
    boost.stage_id = 1;
    boost.name = "Boost";
    boost.mass_dry = 200.0; boost.mass_propellant = 150.0;
    boost.Ixx_full = 10.0; boost.Iyy_full = 250.0; boost.Izz_full = 250.0;
    boost.Ixx_empty = 6.0; boost.Iyy_empty = 120.0; boost.Izz_empty = 120.0;
    boost.xcg_full = 3.0; boost.xcg_empty = 2.5;
    boost.burn_time = 5.0; boost.has_motor = true; boost.has_fins = true;
    boost.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig coast;
    coast.stage_id = 2;
    coast.name = "Coast";
    coast.mass_dry = 80.0; coast.mass_propellant = 0.0;
    coast.Ixx_full = 3.0; coast.Iyy_full = 50.0; coast.Izz_full = 50.0;
    coast.Ixx_empty = 3.0; coast.Iyy_empty = 50.0; coast.Izz_empty = 50.0;
    coast.xcg_full = 1.0; coast.xcg_empty = 1.0;
    coast.burn_time = 0.0; coast.has_motor = false; coast.has_fins = true;
    coast.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig terminal;
    terminal.stage_id = 3; terminal.name = "Terminal";
    terminal.mass_dry = 30.0; terminal.mass_propellant = 10.0;
    terminal.Ixx_full = 1.0; terminal.Iyy_full = 20.0; terminal.Izz_full = 20.0;
    terminal.Ixx_empty = 0.8; terminal.Iyy_empty = 15.0; terminal.Izz_empty = 15.0;
    terminal.xcg_full = 0.5; terminal.xcg_empty = 0.4;
    terminal.burn_time = 2.0; terminal.has_motor = true; terminal.has_fins = true;

    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(boost));
    cfg.stages.push_back(std::move(coast));
    cfg.stages.push_back(std::move(terminal));
    MassPropertiesModel m(std::move(cfg));

    EXPECT_TRUE(m.execute_separation(5.0));
    EXPECT_EQ(m.current_stage_idx(), 1);
    // No GNC condition means no automatic request.
    EXPECT_FALSE(m.check_separation(100.0, 0.0, 0.0));
}

// ===========================================================================
// J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — Fairing / DropTank mass-only
// separation events.
//
// Pre-Phase-F.8 every separation event dropped the full stage (mass_dry
// + remaining propellant) and advanced current_stage_idx_. Phase F.8
// branches on separation_mode: Fairing / DropTank drop mass_dry only
// and DO NOT advance the cursor (upper stage's motor keeps firing).
// The one-shot fairing_fired_ guard prevents re-firing on subsequent
// ticks.
// ===========================================================================

static MassPropertiesModel build_two_stage_with_fairing() {
    // Stage 1: powered booster. Stage 2: sustainer with a fairing
    // (mass-only event) Time-triggered at t = 6 s (1 s after booster
    // burnout). The fairing represents an interstage adapter or
    // payload shroud that drops without ending the sustainer burn.
    StagePropertiesConfig boost;
    boost.stage_id = 1;
    boost.name = "Boost";
    boost.mass_dry = 200.0;
    boost.mass_propellant = 150.0;
    boost.Ixx_full = 10.0; boost.Iyy_full = 250.0; boost.Izz_full = 250.0;
    boost.Ixx_empty = 6.0; boost.Iyy_empty = 120.0; boost.Izz_empty = 120.0;
    boost.xcg_full = 3.0; boost.xcg_empty = 2.5;
    boost.burn_time = 5.0; boost.has_motor = true; boost.has_fins = true;
    set_gnc_elapsed_separation(boost, 6.0);
    boost.separation_mode = SeparationMode::Fairing;

    StagePropertiesConfig sustain;
    sustain.stage_id = 2;
    sustain.name = "Sustain";
    sustain.mass_dry = 80.0;
    sustain.mass_propellant = 60.0;
    sustain.Ixx_full = 3.0; sustain.Iyy_full = 50.0; sustain.Izz_full = 50.0;
    sustain.Ixx_empty = 2.0; sustain.Iyy_empty = 30.0; sustain.Izz_empty = 30.0;
    sustain.xcg_full = 1.0; sustain.xcg_empty = 1.0;
    sustain.burn_time = 10.0; sustain.has_motor = true; sustain.has_fins = true;
    sustain.separation_trigger = SeparationTrigger::Burnout;
    sustain.separation_mode = SeparationMode::Cold;

    MassPropertiesConfig cfg;
    cfg.stages = {boost, sustain};
    return MassPropertiesModel(std::move(cfg));
}

TEST(MassProperties, FairingDropsMassDryOnlyNotPropellant) {
    auto m = build_two_stage_with_fairing();
    const double mass_pre = m.get_mass(5.99);
    EXPECT_TRUE(m.check_separation(6.01));
    EXPECT_TRUE(m.execute_separation(6.01));
    const double mass_post = m.get_mass(6.02);
    // Mass dropped by exactly the booster's mass_dry (200 kg) — the
    // remaining propellant + insulation stay with the still-firing stage.
    EXPECT_NEAR(mass_pre - mass_post, 200.0, 5.0);
}

TEST(MassProperties, FairingDoesNotAdvanceStageCursor) {
    auto m = build_two_stage_with_fairing();
    const int idx_pre = m.current_stage_idx();
    EXPECT_TRUE(m.execute_separation(6.01));
    EXPECT_EQ(m.current_stage_idx(), idx_pre)
        << "Fairing event must NOT advance current_stage_idx_";
}

TEST(MassProperties, FairingFiresOnlyOnce) {
    auto m = build_two_stage_with_fairing();
    EXPECT_TRUE(m.check_separation(6.01));
    EXPECT_TRUE(m.execute_separation(6.01));
    // After firing the one-shot guard kicks in: check_separation
    // returns false even though the signed elapsed condition still holds.
    EXPECT_FALSE(m.check_separation(6.5))
        << "Fairing event must not re-fire after the one-shot flag is set";
    EXPECT_FALSE(m.check_separation(10.0));
}

TEST(MassProperties, DropTankSemanticsIdenticalToFairing) {
    auto m = build_two_stage_with_fairing();
    // Mutate the boost stage's mode to DropTank — the runtime behaviour
    // must be identical to Fairing (mass-only, no cursor advance, one-shot).
    // We can't mutate cfg in-place after ctor, so build a fresh model.
    StagePropertiesConfig boost;
    boost.stage_id = 1;
    boost.name = "Boost";
    boost.mass_dry = 150.0;  // empty fuel tank mass
    boost.mass_propellant = 0.0;  // tank already drained
    boost.Ixx_full = 5.0; boost.Iyy_full = 100.0; boost.Izz_full = 100.0;
    boost.Ixx_empty = 5.0; boost.Iyy_empty = 100.0; boost.Izz_empty = 100.0;
    boost.xcg_full = 2.0; boost.xcg_empty = 2.0;
    boost.burn_time = 0.0; boost.has_motor = false; boost.has_fins = true;
    set_gnc_elapsed_separation(boost, 3.0);
    boost.separation_mode = SeparationMode::DropTank;

    StagePropertiesConfig cruise;
    cruise.stage_id = 2;
    cruise.name = "Cruise";
    cruise.mass_dry = 50.0;
    cruise.mass_propellant = 30.0;
    cruise.Ixx_full = 2.0; cruise.Iyy_full = 25.0; cruise.Izz_full = 25.0;
    cruise.Ixx_empty = 1.5; cruise.Iyy_empty = 18.0; cruise.Izz_empty = 18.0;
    cruise.xcg_full = 0.8; cruise.xcg_empty = 0.8;
    cruise.burn_time = 15.0; cruise.has_motor = true; cruise.has_fins = true;
    cruise.separation_trigger = SeparationTrigger::Burnout;
    cruise.separation_mode = SeparationMode::Cold;

    MassPropertiesConfig cfg;
    cfg.stages = {boost, cruise};
    MassPropertiesModel m2(std::move(cfg));
    const double mass_pre = m2.get_mass(2.99);
    EXPECT_TRUE(m2.check_separation(3.01));
    EXPECT_TRUE(m2.execute_separation(3.01));
    const double mass_post = m2.get_mass(3.02);
    EXPECT_NEAR(mass_pre - mass_post, 150.0, 2.0);
    EXPECT_EQ(m2.current_stage_idx(), 0) << "DropTank must not advance cursor";
    EXPECT_FALSE(m2.check_separation(5.0)) << "DropTank must be one-shot";
}

TEST(MassProperties, ColdSeparationStillDropsFullStage) {
    // Bit-exact regression: Cold (default) mode still drops the full
    // stage and advances the cursor, identical to pre-Phase-F.8.
    auto m = build_two_stage();
    const double m_pre = m.get_mass(8.5);
    EXPECT_TRUE(m.execute_separation(8.5));
    const double m_post = m.get_mass(8.5);
    EXPECT_LT(m_post, m_pre);
    EXPECT_GT(m.total_separation_mass(), 100.0)
        << "Cold separation must drop the full stage, not just mass_dry";
    EXPECT_EQ(m.current_stage_idx(), 1) << "Cold separation must advance cursor";
}

TEST(MassProperties, HotAndMIRVMassBehaviourMatchesCold) {
    // J-R7.11.7 Phase F.7 — Hot mass timeline is genuinely identical to
    // Cold. The OVERLAP region during hot staging is captured in the
    // Python-side sum-of-curves merge of the thrust profile
    // (`_build_propulsion`); the MASS event still fires at booster
    // burnout (drop full stage + advance cursor), which is physically
    // correct because the booster doesn't physically separate until its
    // motor cuts off.
    //
    // J-R7.11.9 Phase F.9 Session 1 — MIRV behaviour: payload bus drops
    // mass at deployment time (Cold semantics from the C++ side); the
    // per-payload trajectory tracking lives in payload_trajectory.cpp.
    //
    // J-R7.11.10b Phase F.10 closure (2026-06-02) — REMOVED Parallel
    // from this test: Parallel NO LONGER falls through to Cold. It now
    // has its own explicit branch in execute_separation that keeps the
    // cursor on the core stage. The dedicated Parallel test suite above
    // pins the new contract; this test continues to guard the Hot/MIRV
    // alias-to-Cold semantics that the Python side correctly relies on.
    //
    // @req SR-DSN-MULTISTAGE-HOTSTAGING-001
    const std::vector<SeparationMode> alias_to_cold_modes{
        SeparationMode::Hot, SeparationMode::MIRV};
    for (auto mode : alias_to_cold_modes) {
        StagePropertiesConfig boost;
        boost.stage_id = 1; boost.name = "Boost";
        boost.mass_dry = 200.0; boost.mass_propellant = 150.0;
        boost.Ixx_full = 10.0; boost.Iyy_full = 250.0; boost.Izz_full = 250.0;
        boost.Ixx_empty = 6.0; boost.Iyy_empty = 120.0; boost.Izz_empty = 120.0;
        boost.xcg_full = 3.0; boost.xcg_empty = 2.5;
        boost.burn_time = 5.0; boost.has_motor = true; boost.has_fins = true;
        boost.separation_trigger = SeparationTrigger::Burnout;
        boost.separation_mode = mode;

        StagePropertiesConfig sustain;
        sustain.stage_id = 2; sustain.name = "Sustain";
        sustain.mass_dry = 80.0; sustain.mass_propellant = 60.0;
        sustain.Ixx_full = 3.0; sustain.Iyy_full = 50.0; sustain.Izz_full = 50.0;
        sustain.Ixx_empty = 2.0; sustain.Iyy_empty = 30.0; sustain.Izz_empty = 30.0;
        sustain.xcg_full = 1.0; sustain.xcg_empty = 1.0;
        sustain.burn_time = 10.0; sustain.has_motor = true; sustain.has_fins = true;

        MassPropertiesConfig cfg;
        cfg.stages = {boost, sustain};
        MassPropertiesModel m(std::move(cfg));
        EXPECT_TRUE(m.execute_separation(6.0));
        EXPECT_EQ(m.current_stage_idx(), 1)
            << "Mode " << static_cast<int>(mode)
            << " must keep Cold semantics (Hot: Python merge owns overlap; "
            << "MIRV: payload_trajectory.cpp owns the per-payload state).";
    }
}

// ===========================================================================
// MassThrustCurve helper tests
// ===========================================================================
TEST(MassThrustCurve, RejectsMismatchedLength) {
    EXPECT_THROW(
        MassThrustCurve({0.0, 1.0, 2.0}, {0.0, 1.0}),
        std::invalid_argument);
}

TEST(MassThrustCurve, RejectsNonIncreasingTime) {
    EXPECT_THROW(
        MassThrustCurve({0.0, 1.0, 0.5}, {0.0, 100.0, 50.0}),
        std::invalid_argument);
}

TEST(MassThrustCurve, RejectsNegativeThrust) {
    EXPECT_THROW(
        MassThrustCurve({0.0, 1.0}, {0.0, -1.0}),
        std::invalid_argument);
}

TEST(MassThrustCurve, RejectsNonFiniteCurveAndMassFlow) {
    EXPECT_THROW(
        MassThrustCurve(
            {0.0, std::numeric_limits<double>::infinity()}, {0.0, 1.0}),
        std::invalid_argument);
    EXPECT_THROW(
        MassThrustCurve(
            {0.0, 1.0}, {0.0, 1.0},
            std::vector<double>{0.0,
                                std::numeric_limits<double>::quiet_NaN()}),
        std::invalid_argument);
}

TEST(MassThrustCurve, FractionUsesExactPiecewiseLinearPrefixIntegral) {
    MassThrustCurve thrust_derived({0.0, 1.0, 2.0}, {0.0, 2.0, 0.0});
    // Integral[0,.5] = 0.25; total impulse = 2.0.
    EXPECT_DOUBLE_EQ(
        thrust_derived.get_propellant_fraction_consumed(0.5), 0.125);

    MassThrustCurve explicit_mdot(
        {0.0, 1.0, 2.0}, {1.0, 1.0, 0.0},
        std::vector<double>{0.0, 2.0, 0.0}, 4.0);
    // Integral[0,1.5] = 1.75 kg against the 4 kg authored mass.
    EXPECT_DOUBLE_EQ(
        explicit_mdot.get_propellant_fraction_consumed(1.5), 0.4375);
    EXPECT_THROW(
        explicit_mdot.get_propellant_fraction_consumed(
            std::numeric_limits<double>::quiet_NaN()),
        std::invalid_argument);
}

TEST(MassThrustCurve, FractionMonotonicallyIncreasing) {
    MassThrustCurve curve(arr_to_vec(gold::THRUST_TIME),
                          arr_to_vec(gold::THRUST_VALS),
                          arr_to_vec(gold::MFLOW_VALS));
    double prev = 0.0;
    for (double t = 0.0; t <= 6.0; t += 0.1) {
        const double f = curve.get_propellant_fraction_consumed(t);
        EXPECT_GE(f, prev - 1e-15);  // monotonically non-decreasing
        prev = f;
    }
    EXPECT_DOUBLE_EQ(curve.get_propellant_fraction_consumed(6.0), 1.0);
}

// ===========================================================================
// J-R7.11.10b Phase F.10 closure — Strap-on Parallel separation semantics.
//
// Closes MOCK_DEBT::strap-on-mass-cursor-followup (kind: silent_fallback,
// added in J-R7.11.10 2026-05-22). Before this closure, a stage with
// SeparationMode::Parallel fell through to the Cold/sequential drop branch
// in execute_separation, which:
//   - dropped the strap-on's mass into total_separation_mass_ (correct)
//   - BUT advanced current_stage_idx_ past the core (incorrect — the core
//     is still firing, the strap-on jettison should leave the core's
//     stage cursor unchanged)
//   - polluted the per-stage telemetry / phase-manager queries that key
//     off current_stage_idx_
//
// The fix (mass_properties.cpp:execute_separation Parallel branch + new
// parallel_dropped_ accumulator) gives Parallel the same cursor-stay
// semantics as Fairing/DropTank but with FULL mass drop (dry +
// propellant + insulation) instead of mass_dry only — pairing the C++
// mass timeline with the Python-side strap-on thrust merge at
// presets.py:2882-2941.
// ===========================================================================

static MassPropertiesModel build_core_plus_strap_on() {
    // Core (stage 0) — long-duration sustainer with its own motor.
    // Strap-on (stage 1) — short-duration parallel booster, jettisons
    // at t = 4 s (1 s after its own burnout at t = 3 s, giving a
    // realistic clearance delay).
    StagePropertiesConfig core;
    core.stage_id = 1;
    core.name = "Core";
    core.mass_dry = 300.0;
    core.mass_propellant = 200.0;
    core.Ixx_full = 15.0; core.Iyy_full = 400.0; core.Izz_full = 400.0;
    core.Ixx_empty = 10.0; core.Iyy_empty = 200.0; core.Izz_empty = 200.0;
    core.xcg_full = 4.0; core.xcg_empty = 3.5;
    core.burn_time = 10.0; core.has_motor = true; core.has_fins = true;
    core.separation_mode = SeparationMode::Cold;  // never separates here

    StagePropertiesConfig strap;
    strap.stage_id = 2;
    strap.name = "StrapOn";
    strap.mass_dry = 50.0;
    strap.mass_propellant = 100.0;
    strap.mass_insulation = 10.0;
    strap.Ixx_full = 5.0; strap.Iyy_full = 80.0; strap.Izz_full = 80.0;
    strap.Ixx_empty = 3.0; strap.Iyy_empty = 40.0; strap.Izz_empty = 40.0;
    strap.xcg_full = 2.0; strap.xcg_empty = 1.8;
    strap.burn_time = 3.0; strap.has_motor = true; strap.has_fins = false;
    set_gnc_elapsed_separation(strap, 4.0);
    strap.separation_mode = SeparationMode::Parallel;

    MassPropertiesConfig cfg;
    // Production ordering: the non-parallel core owns the cursor and the
    // following Parallel record is its independently timed strap-on child.
    cfg.stages = {core, strap};
    return MassPropertiesModel(std::move(cfg));
}

TEST(MassProperties, ParallelDropsFullStrapMassNotCursor) {
    // Strap-on at t = 4 s: should drop FULL remaining mass (dry +
    // propellant + insulation, but propellant is fully consumed at
    // burn_time = 3 s so only mass_dry + mass_insulation*0 remain at
    // t=4 — actually let's check the calc more carefully).
    auto m = build_core_plus_strap_on();
    const double mass_pre = m.get_mass(3.99);
    EXPECT_TRUE(m.check_separation(4.01));
    EXPECT_TRUE(m.execute_separation(4.01));
    const double mass_post = m.get_mass(4.02);
    // At t = 4 s, the strap-on burnout was at t = 3 s, so propellant
    // fraction consumed = 1.0 → remaining propellant = 0 + insulation
    // also consumed proportionally → 0. So the dropped mass is just
    // mass_dry = 50 kg. (The point of the test is that the FULL
    // remaining mass drops — when the strap-on separates mid-burn,
    // remaining propellant must also drop; tested in the next case.)
    EXPECT_NEAR(mass_pre - mass_post, 50.0, 1.0);
}

TEST(MassProperties, ParallelMidBurnDropsFullRemainingMass) {
    // Mid-burn test: build a strap-on that separates at t = 1.5 s
    // (mid-burn, 50% of propellant consumed). The dropped mass MUST
    // include the remaining propellant + insulation, not just mass_dry
    // (this distinguishes Parallel semantics from Fairing/DropTank).
    StagePropertiesConfig strap;
    strap.stage_id = 1;
    strap.name = "StrapOn";
    strap.mass_dry = 50.0;
    strap.mass_propellant = 100.0;
    strap.mass_insulation = 10.0;
    strap.Ixx_full = 5.0; strap.Iyy_full = 80.0; strap.Izz_full = 80.0;
    strap.Ixx_empty = 3.0; strap.Iyy_empty = 40.0; strap.Izz_empty = 40.0;
    strap.xcg_full = 2.0; strap.xcg_empty = 1.8;
    strap.burn_time = 3.0; strap.has_motor = true; strap.has_fins = false;
    set_gnc_elapsed_separation(strap, 1.5);
    strap.separation_mode = SeparationMode::Parallel;

    StagePropertiesConfig core;
    core.stage_id = 2;
    core.name = "Core";
    core.mass_dry = 300.0; core.mass_propellant = 200.0;
    core.Ixx_full = 15.0; core.Iyy_full = 400.0; core.Izz_full = 400.0;
    core.Ixx_empty = 10.0; core.Iyy_empty = 200.0; core.Izz_empty = 200.0;
    core.xcg_full = 4.0; core.xcg_empty = 3.5;
    core.burn_time = 10.0; core.has_motor = true; core.has_fins = true;
    core.separation_mode = SeparationMode::Cold;

    MassPropertiesConfig cfg;
    cfg.stages = {core, strap};
    MassPropertiesModel m(std::move(cfg));

    EXPECT_TRUE(m.execute_separation(1.5));
    // For a linear-burn assumption (constant thrust), 50% of 100 kg
    // propellant + 50% of 10 kg insulation = 55 kg remaining + 50 kg
    // dry = ~105 kg total. The exact propellant fraction depends on
    // the (default uniform) burn curve — give a wide tolerance to
    // accept either uniform or thrust-curve-driven consumption while
    // still rejecting "mass_dry only" semantics (which would give 50 kg).
    EXPECT_GT(m.total_separation_mass(), 60.0)
        << "Parallel must drop strap-on's full remaining mass "
        << "(dry + remaining propellant + insulation), not mass_dry only "
        << "(== Fairing semantics; the MOCK_DEBT-closing distinction).";
    EXPECT_LT(m.total_separation_mass(), 180.0)
        << "Parallel must not drop core's mass too — only the strap-on.";
}

TEST(MassProperties, ParallelDoesNotAdvanceStageCursor) {
    // The defining behaviour: Parallel jettisons the strap-on without
    // advancing the cursor. The core stage remains current_stage_idx_.
    auto m = build_core_plus_strap_on();
    const int idx_pre = m.current_stage_idx();
    EXPECT_TRUE(m.execute_separation(4.01));
    EXPECT_EQ(m.current_stage_idx(), idx_pre)
        << "Parallel separation event MUST NOT advance current_stage_idx_ "
        << "— the core continues firing. MOCK_DEBT::"
        << "strap-on-mass-cursor-followup closure regression guard.";
}

TEST(MassProperties, ParallelChildOwnsEventWhileCoreRemainsActive) {
    auto m = build_core_plus_strap_on();
    EXPECT_EQ(m.current_stage_idx(), 0);
    EXPECT_EQ(m.pending_separation_stage_index(3.99), -1);
    EXPECT_EQ(m.pending_separation_stage_index(4.0), 1)
        << "the strap-on record, not the active core, owns the event";
    EXPECT_EQ(m.pending_separation_stage_index(4.01), 1);
    ASSERT_TRUE(m.execute_separation(4.0));
    EXPECT_EQ(m.current_stage_idx(), 0);
    EXPECT_FALSE(m.check_separation(10.0))
        << "a trailing strap-on is never promoted to a sequential stage";
}

TEST(MassProperties, ParallelBoundaryDenseTraceIsBelowExactAboveStable) {
    auto m = build_core_plus_strap_on();
    constexpr double dt = 0.01;
    EXPECT_EQ(m.pending_separation_stage_index(4.0 - 2.0 * dt), -1);
    EXPECT_EQ(m.pending_separation_stage_index(4.0 - dt), -1);
    EXPECT_EQ(m.pending_separation_stage_index(4.0), 1);
    EXPECT_EQ(m.pending_separation_stage_index(4.0 + dt), 1);
    EXPECT_EQ(m.pending_separation_stage_index(4.0 + 2.0 * dt), 1);
}

TEST(MassProperties, ParallelMassDrivenCgAndInertiaPreserveIndependentCurves) {
    auto m = build_core_plus_strap_on();
    constexpr double t = 1.5;
    const double live_mass = m.get_mass(t);
    EXPECT_NEAR(m.get_cg_location_from_mass(live_mass),
                m.get_cg_location(t), 1e-11);
    EXPECT_NEAR((m.get_inertia_matrix_from_mass(live_mass) -
                 m.get_inertia_matrix(t))
                    .norm(),
                0.0, 1e-9)
        << "the 3 s strap-on and 10 s core must not share one burn fraction";
}

TEST(MassProperties, ParallelJettisonUpdatesMassCgAndInertiaAtomically) {
    auto m = build_core_plus_strap_on();
    const double mass_before = m.get_mass(3.999999);
    const double cg_before = m.get_cg_location(3.999999);
    const Matrix3 inertia_before = m.get_inertia_matrix(3.999999);

    ASSERT_TRUE(m.execute_separation(4.0));

    const double mass_after = m.get_mass(4.0);
    const double cg_after = m.get_cg_location(4.0);
    const Matrix3 inertia_after = m.get_inertia_matrix(4.0);
    EXPECT_GT(mass_before - mass_after, 49.0);
    EXPECT_NE(cg_before, cg_after);
    EXPECT_LT(inertia_after.trace(), inertia_before.trace());
    EXPECT_EQ(m.current_stage_idx(), 0);
}

TEST(MassProperties, ParallelRecordsCannotBeConfigurationSnapshots) {
    StagePropertiesConfig core;
    core.mass_dry = 100.0;
    core.mass_propellant = 100.0;
    core.burn_time = 10.0;
    core.Ixx_full = core.Ixx_empty = 1.0;
    core.Iyy_full = core.Iyy_empty = 2.0;
    core.Izz_full = core.Izz_empty = 2.0;

    StagePropertiesConfig strap = core;
    strap.mass_dry = 20.0;
    strap.mass_propellant = 30.0;
    strap.burn_time = 3.0;
    strap.separation_mode = SeparationMode::Parallel;

    MassPropertiesConfig cfg;
    cfg.stage_mass_semantics = StageMassSemantics::ConfigurationSnapshots;
    cfg.stages = {core, strap};
    EXPECT_THROW(MassPropertiesModel{std::move(cfg)}, std::invalid_argument);
}

TEST(MassProperties, MultipleParallelChildrenSeparateBeforeCursorSkipsToUpper) {
    auto powered = [](int id, const char* name, double dry, double prop,
                      double burn) {
        StagePropertiesConfig stage;
        stage.stage_id = id;
        stage.name = name;
        stage.mass_dry = dry;
        stage.mass_propellant = prop;
        stage.burn_time = burn;
        stage.has_motor = true;
        stage.Ixx_full = stage.Ixx_empty = 1.0;
        stage.Iyy_full = stage.Iyy_empty = 2.0;
        stage.Izz_full = stage.Izz_empty = 2.0;
        return stage;
    };
    auto core = powered(1, "Core", 100.0, 100.0, 10.0);
    auto left = powered(2, "Left strap", 10.0, 20.0, 2.0);
    left.separation_mode = SeparationMode::Parallel;
    auto right = powered(3, "Right strap", 12.0, 24.0, 3.0);
    right.separation_mode = SeparationMode::Parallel;
    auto upper = powered(4, "Upper", 30.0, 20.0, 5.0);

    MassPropertiesConfig cfg;
    cfg.stages = {core, left, right, upper};
    MassPropertiesModel m(std::move(cfg));

    EXPECT_EQ(m.pending_separation_stage_index(2.0), 1);
    ASSERT_TRUE(m.execute_separation(2.0));
    EXPECT_EQ(m.current_stage_idx(), 0);
    EXPECT_EQ(m.pending_separation_stage_index(3.0), 2);
    ASSERT_TRUE(m.execute_separation(3.0));
    EXPECT_EQ(m.current_stage_idx(), 0);
    EXPECT_EQ(m.pending_separation_stage_index(10.0), 0);
    ASSERT_TRUE(m.execute_separation(10.0));
    EXPECT_EQ(m.current_stage_idx(), 3)
        << "parallel child records must never become active stages";
}

TEST(MassProperties, CotimedParallelChildrenDropInOneAtomicTransaction) {
    auto powered = [](int id, const char* name, double dry, double prop,
                      double burn) {
        StagePropertiesConfig stage;
        stage.stage_id = id;
        stage.name = name;
        stage.mass_dry = dry;
        stage.mass_propellant = prop;
        stage.burn_time = burn;
        stage.has_motor = true;
        stage.Ixx_full = stage.Ixx_empty = 1.0;
        stage.Iyy_full = stage.Iyy_empty = 2.0;
        stage.Izz_full = stage.Izz_empty = 2.0;
        return stage;
    };
    auto core = powered(1, "Core", 100.0, 100.0, 10.0);
    auto left = powered(2, "Left strap", 10.0, 20.0, 2.0);
    left.separation_mode = SeparationMode::Parallel;
    auto right = powered(3, "Right strap", 12.0, 24.0, 2.0);
    right.separation_mode = SeparationMode::Parallel;

    MassPropertiesConfig cfg;
    cfg.stages = {core, left, right};
    MassPropertiesModel m(std::move(cfg));
    const double before = m.get_mass(2.0);

    ASSERT_TRUE(m.execute_separation(2.0));
    EXPECT_EQ(m.current_stage_idx(), 0);
    EXPECT_EQ(m.separation_times().size(), 2U);
    EXPECT_NEAR(before - m.get_mass(2.0), 22.0, 1e-12);
    EXPECT_FALSE(m.check_separation(2.01));
}

TEST(MassProperties, CoreCannotAdvancePastAnAttachedParallelChild) {
    auto powered = [](int id, const char* name, double burn) {
        StagePropertiesConfig stage;
        stage.stage_id = id;
        stage.name = name;
        stage.mass_dry = 10.0;
        stage.mass_propellant = 10.0;
        stage.burn_time = burn;
        stage.has_motor = true;
        stage.Ixx_full = stage.Ixx_empty = 1.0;
        stage.Iyy_full = stage.Iyy_empty = 2.0;
        stage.Izz_full = stage.Izz_empty = 2.0;
        return stage;
    };
    auto core = powered(1, "Core", 2.0);
    auto strap = powered(2, "Strap", 3.0);
    strap.separation_mode = SeparationMode::Parallel;
    set_gnc_elapsed_separation(strap, 3.0);
    auto upper = powered(3, "Upper", 1.0);

    MassPropertiesConfig cfg;
    cfg.stages = {core, strap, upper};
    MassPropertiesModel m(std::move(cfg));
    EXPECT_THROW(m.check_separation(2.0), std::logic_error)
        << "advancing the core would orphan the still-attached strap-on";
    EXPECT_FALSE(m.execute_separation(1.0))
        << "the fire-and-forget API must not bypass child ownership";
}

TEST(MassProperties, ParallelFiresOnlyOnce) {
    // One-shot guard: after the strap-on jettisons, subsequent
    // check_separation calls must return false for that stage even
    // though the signed elapsed condition
    // still holds. Otherwise total_separation_mass_ would balloon and
    // the simulator would call execute_separation on every tick.
    auto m = build_core_plus_strap_on();
    EXPECT_TRUE(m.check_separation(4.01));
    EXPECT_TRUE(m.execute_separation(4.01));
    EXPECT_FALSE(m.check_separation(4.5))
        << "Parallel event must not re-fire after one-shot flag is set "
        << "(reuses fairing_fired_[idx]).";
    EXPECT_FALSE(m.check_separation(10.0));
}

TEST(MassProperties, ParallelResetClearsAccumulator) {
    // reset() must zero parallel_dropped_ so a re-run starts clean.
    auto m = build_core_plus_strap_on();
    EXPECT_TRUE(m.execute_separation(4.01));
    const double total_after = m.total_separation_mass();
    EXPECT_GT(total_after, 0.0);

    m.reset();
    EXPECT_DOUBLE_EQ(m.total_separation_mass(), 0.0)
        << "reset() must zero the separation accumulator";
    // After reset, a fresh separation event must fire again (one-shot
    // guard reset). This proves both the accumulator zeroing AND the
    // fairing_fired_ vector reset are wired correctly.
    EXPECT_TRUE(m.check_separation(4.01));
    EXPECT_TRUE(m.execute_separation(4.01));
    EXPECT_NEAR(m.total_separation_mass(), total_after, 1e-9)
        << "After reset + identical event sequence, total_separation_mass_ "
        << "must match the pre-reset value (Rule #20 determinism).";
}

// ===========================================================================
// J-R7.11.10b Phase F.10 closure — Hot / MIRV explicit branch documentation.
//
// Closes the silent-fall-through case where SeparationMode::Hot and
// SeparationMode::MIRV used to drop through to the Cold/sequential drop
// branch without an explicit case + comment. Phase F.7 (J-R7.11.7,
// 2026-05-22) and F.9 Session 1 (J-R7.11.9-S1, 2026-05-22) made the
// Python side (sum-of-curves merge for Hot, payload_trajectory.cpp spawn
// for MIRV) PHYSICALLY CORRECT, but the C++ runtime documentation was
// silent about WHY Cold semantics is the right C++ behaviour for these
// modes today. These regression tests pin the contract.
// ===========================================================================

TEST(MassProperties, HotStagingExplicitBranchBehavesAsCold) {
    // Hot staging: Python-side sum-of-curves merge (presets.py:2942)
    // embeds the upper-stage thrust overlap into the booster's profile,
    // so the C++ runtime sees a single curve. The C++ separation event
    // drops the booster's mass at the merged seam (booster's burnout
    // time + |ignition_delay_s|) — Cold semantics from the C++ side.
    //
    // This test is the regression guard: it builds an identical 2-stage
    // config differing ONLY in separation_mode (Hot vs Cold) and proves
    // the C++ runtime treats them identically (same total_separation_mass
    // + same cursor advance). When/if MOCK_DEBT::hot-staging-native-cpp-
    // overlap closes the Python-merge dependency, this test will need to
    // be re-tuned (the C++ Hot branch will then track overlap mass natively).
    auto build_with_mode = [](SeparationMode mode) -> MassPropertiesModel {
        StagePropertiesConfig boost;
        boost.stage_id = 1;
        boost.name = "Boost";
        boost.mass_dry = 200.0;
        boost.mass_propellant = 150.0;
        boost.Ixx_full = 10.0; boost.Iyy_full = 250.0; boost.Izz_full = 250.0;
        boost.Ixx_empty = 6.0; boost.Iyy_empty = 120.0; boost.Izz_empty = 120.0;
        boost.xcg_full = 3.0; boost.xcg_empty = 2.5;
        boost.burn_time = 5.0; boost.has_motor = true;
        boost.separation_trigger = SeparationTrigger::Burnout;
        boost.separation_mode = mode;

        StagePropertiesConfig sustain;
        sustain.stage_id = 2;
        sustain.name = "Sustain";
        sustain.mass_dry = 80.0;
        sustain.mass_propellant = 60.0;
        sustain.Ixx_full = 3.0; sustain.Iyy_full = 50.0; sustain.Izz_full = 50.0;
        sustain.Ixx_empty = 2.0; sustain.Iyy_empty = 30.0; sustain.Izz_empty = 30.0;
        sustain.xcg_full = 1.0; sustain.xcg_empty = 1.0;
        sustain.burn_time = 10.0; sustain.has_motor = true;
        sustain.separation_mode = SeparationMode::Cold;

        MassPropertiesConfig cfg;
        cfg.stages = {boost, sustain};
        return MassPropertiesModel(std::move(cfg));
    };

    auto m_cold = build_with_mode(SeparationMode::Cold);
    auto m_hot = build_with_mode(SeparationMode::Hot);

    // Fire both separations at the same time + same trigger condition.
    EXPECT_TRUE(m_cold.execute_separation(5.01));
    EXPECT_TRUE(m_hot.execute_separation(5.01));

    // Cursor: both advance (Cold/Hot share advance semantics in C++).
    EXPECT_EQ(m_cold.current_stage_idx(), m_hot.current_stage_idx())
        << "Hot must advance cursor like Cold (Python merge owns overlap).";
    // Mass: both drop the booster's full remaining mass at separation.
    EXPECT_DOUBLE_EQ(m_cold.total_separation_mass(),
                     m_hot.total_separation_mass())
        << "Hot must drop identical mass to Cold (Python merge already "
        << "consumed the upper stage's thrust during overlap, the C++ "
        << "mass timeline drops only the booster at the merged seam).";
}

TEST(MassProperties, MIRVExplicitBranchBehavesAsCold) {
    // Same regression guard for MIRV: payload bus deployment uses
    // Cold semantics at the C++ mass-properties layer because the
    // per-payload trajectory tracking lives in payload_trajectory.cpp
    // (Python-side spawn, J-R7.11.9 Phase F.9 Session 1). When/if
    // MOCK_DEBT::mirv-payload-bus-runtime closes the per-payload state
    // extension, this test will need to be re-tuned.
    auto build_mirv = [](SeparationMode mode) {
        StagePropertiesConfig boost;
        boost.stage_id = 1;
        boost.name = "Boost";
        boost.mass_dry = 200.0; boost.mass_propellant = 150.0;
        boost.Ixx_full = 10.0; boost.Iyy_full = 250.0; boost.Izz_full = 250.0;
        boost.Ixx_empty = 6.0; boost.Iyy_empty = 120.0; boost.Izz_empty = 120.0;
        boost.xcg_full = 3.0; boost.xcg_empty = 2.5;
        boost.burn_time = 5.0; boost.has_motor = true;
        boost.separation_trigger = SeparationTrigger::Burnout;
        boost.separation_mode = mode;

        StagePropertiesConfig bus;
        bus.stage_id = 2;
        bus.name = "Bus";
        bus.mass_dry = 80.0; bus.mass_propellant = 0.0;
        bus.Ixx_full = 3.0; bus.Iyy_full = 50.0; bus.Izz_full = 50.0;
        bus.Ixx_empty = 3.0; bus.Iyy_empty = 50.0; bus.Izz_empty = 50.0;
        bus.xcg_full = 1.0; bus.xcg_empty = 1.0;
        bus.has_motor = false;
        bus.separation_mode = SeparationMode::Cold;

        MassPropertiesConfig cfg;
        cfg.stages = {boost, bus};
        return MassPropertiesModel(std::move(cfg));
    };

    auto m_cold = build_mirv(SeparationMode::Cold);
    auto m_mirv = build_mirv(SeparationMode::MIRV);
    EXPECT_TRUE(m_cold.execute_separation(5.01));
    EXPECT_TRUE(m_mirv.execute_separation(5.01));
    EXPECT_EQ(m_cold.current_stage_idx(), m_mirv.current_stage_idx());
    EXPECT_DOUBLE_EQ(m_cold.total_separation_mass(),
                     m_mirv.total_separation_mass());
}

TEST(MassProperties, TwoStageConfigurationSnapshotsAreNeverAdded) {
    StagePropertiesConfig intact;
    intact.stage_id = 1;
    intact.name = "intact-stage-1";
    intact.mass_dry = 199.584;
    intact.mass_propellant = 422.979;
    intact.Ixx_full = 13.11;
    intact.Iyy_full = 532.429;
    intact.Izz_full = 532.428;
    intact.Ixx_empty = 5.289;
    intact.Iyy_empty = 312.449;
    intact.Izz_empty = 312.449;
    intact.xcg_full = 2.458;
    intact.xcg_empty = 2.029;
    intact.burn_time = 23.5;
    intact.axial_length_m = 4.188;
    intact.has_motor = true;

    StagePropertiesConfig warhead;
    warhead.stage_id = 2;
    warhead.name = "post-separation-warhead";
    warhead.mass_dry = 107.217;
    warhead.mass_propellant = 0.0;
    warhead.Ixx_full = warhead.Ixx_empty = 1.827;
    warhead.Iyy_full = warhead.Iyy_empty = 13.738;
    warhead.Izz_full = warhead.Izz_empty = 13.738;
    warhead.xcg_full = warhead.xcg_empty = 1.058;
    warhead.axial_length_m = 1.567;
    warhead.has_motor = false;

    MassPropertiesConfig cfg;
    cfg.stage_mass_semantics = StageMassSemantics::ConfigurationSnapshots;
    cfg.stages = {intact, warhead};
    MassPropertiesModel model(std::move(cfg));

    EXPECT_DOUBLE_EQ(model.total_mass_initial(), 622.563);
    EXPECT_DOUBLE_EQ(model.get_mass(0.0), 622.563);
    EXPECT_DOUBLE_EQ(model.get_cg_location(0.0), 2.458);
    EXPECT_DOUBLE_EQ(model.get_inertia_matrix(0.0)(1, 1), 532.429);
    ASSERT_TRUE(model.remaining_authored_axial_length_m().has_value());
    EXPECT_DOUBLE_EQ(*model.remaining_authored_axial_length_m(), 4.188);

    EXPECT_DOUBLE_EQ(model.get_mass(23.5), 199.584);
    EXPECT_DOUBLE_EQ(model.get_cg_location(23.5), 2.029);
    EXPECT_DOUBLE_EQ(model.get_inertia_matrix(23.5)(1, 1), 312.449);

    ASSERT_TRUE(model.execute_separation(23.5));
    EXPECT_DOUBLE_EQ(model.get_mass(23.5), 107.217);
    EXPECT_DOUBLE_EQ(model.get_cg_location(23.5), 1.058);
    EXPECT_DOUBLE_EQ(model.get_inertia_matrix(23.5)(1, 1), 13.738);
    EXPECT_NEAR(model.total_separation_mass(), 92.367, 1e-12);
    ASSERT_TRUE(model.remaining_authored_axial_length_m().has_value());
    EXPECT_DOUBLE_EQ(*model.remaining_authored_axial_length_m(), 1.567);
}

TEST(MassProperties, RejectsSnapshotSequenceThatWouldCreateMass) {
    StagePropertiesConfig current = single_linear_cfg();
    current.mass_dry = 80.0;
    current.mass_propellant = 20.0;
    StagePropertiesConfig following = single_linear_cfg();
    following.mass_dry = 75.0;
    following.mass_propellant = 10.0;

    MassPropertiesConfig cfg;
    cfg.stage_mass_semantics = StageMassSemantics::ConfigurationSnapshots;
    cfg.stages = {current, following};
    EXPECT_THROW(MassPropertiesModel(std::move(cfg)), std::invalid_argument);
}

TEST(MassProperties, RejectsSingleConfigurationSnapshot) {
    MassPropertiesConfig cfg;
    cfg.stage_mass_semantics = StageMassSemantics::ConfigurationSnapshots;
    cfg.stages = {single_linear_cfg()};
    EXPECT_THROW(MassPropertiesModel(std::move(cfg)), std::invalid_argument);
}

TEST(MassProperties, LinearTensorInterpolationMatchesAuthoredMidpoint) {
    StagePropertiesConfig stage;
    stage.mass_dry = 100.0;
    stage.mass_propellant = 100.0;
    stage.Ixx_full = 20.0;
    stage.Iyy_full = 200.0;
    stage.Izz_full = 220.0;
    stage.Ixx_empty = 10.0;
    stage.Iyy_empty = 100.0;
    stage.Izz_empty = 120.0;
    stage.xcg_full = stage.xcg_empty = 1.0;
    stage.burn_time = 10.0;
    stage.inertia_interpolation = InertiaInterpolation::LinearTensor;

    MassPropertiesConfig cfg;
    cfg.stages = {stage};
    MassPropertiesModel model(std::move(cfg));

    const Matrix3 midpoint = model.get_inertia_matrix(5.0);
    EXPECT_DOUBLE_EQ(midpoint(0, 0), 15.0);
    EXPECT_DOUBLE_EQ(midpoint(1, 1), 150.0);
    EXPECT_DOUBLE_EQ(midpoint(2, 2), 170.0);
}
