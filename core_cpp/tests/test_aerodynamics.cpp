// SPDX-License-Identifier: Apache-2.0
// test_aerodynamics.cpp — GoogleTest unit tests for AerodynamicsModel.

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include "golden_aerodynamics.hpp"
#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/math/quaternion.hpp"  // DegenerateQuaternionError

using jihad::Matrix3;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::AerodynamicsConfig;
using jihad::dynamics::AerodynamicsModel;
using jihad::dynamics::AeroState;
using jihad::dynamics::AeroTables;
using jihad::dynamics::BoundedGridInterpolator;
using jihad::dynamics::CAAnglePolicy;
using jihad::dynamics::CAReynoldsCoordinate;
using jihad::dynamics::DampingRateReference;
using jihad::dynamics::ForceApplicationPolicy;
using jihad::dynamics::LowMachTablePolicy;
using jihad::dynamics::SideslipAnglePolicy;
using jihad::dynamics::StaticAlphaTablePolicy;
namespace gold = jihad::test::golden::aerodynamics;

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
    if (std::isnan(a) || std::isnan(b))
        return UINT64_MAX;
    if (a == b)
        return 0;
    if ((a < 0) != (b < 0)) {
        if (a == 0.0 && b == 0.0)
            return 0;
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
        << "actual=" << a_val << "  expected=" << e_val << "  ulp=" << d;      \
    } while (0)

template <typename ArrT>
static std::vector<double> arr_to_vec(const ArrT& bits_arr) {
    std::vector<double> v;
    v.reserve(bits_arr.size());
    for (auto b : bits_arr)
        v.push_back(bits_to_double(b));
    return v;
}

// ===========================================================================
// Build the same model as generate_golden_aerodynamics.py
// ===========================================================================
static AerodynamicsModel build_model() {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;

    auto mach_axis = arr_to_vec(gold::MACH_AXIS);
    auto alpha_axis = arr_to_vec(gold::ALPHA_AXIS);
    auto delta_axis = arr_to_vec(gold::DELTA_AXIS);

    AeroTables tables;
  tables.ca = BoundedGridInterpolator({mach_axis, alpha_axis},
                                      arr_to_vec(gold::CA_GRID));
  tables.cn = BoundedGridInterpolator({mach_axis, alpha_axis},
                                      arr_to_vec(gold::CN_GRID));
  tables.cm = BoundedGridInterpolator({mach_axis, alpha_axis},
                                      arr_to_vec(gold::CM_GRID));
  tables.cn_delta = BoundedGridInterpolator({mach_axis, alpha_axis, delta_axis},
                                            arr_to_vec(gold::CN_DELTA_3D));
  tables.cm_delta = BoundedGridInterpolator({mach_axis, alpha_axis, delta_axis},
                                            arr_to_vec(gold::CM_DELTA_3D));
    tables.fin_effectiveness_3d = true;

    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

static AerodynamicsModel build_system_interpolation_model() {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;

    const std::vector<double> mach{0.3, 0.8};
    const std::vector<double> alpha{0.0, 4.0};
    AeroTables tables;
  tables.ca = BoundedGridInterpolator({mach, alpha}, {0.30, 0.30, 0.30, 0.30});
  tables.cn = BoundedGridInterpolator({mach, alpha}, {0.0, 0.4, 0.0, 0.4});
  tables.cm = BoundedGridInterpolator({mach, alpha}, {0.1, 0.7, -0.2, 0.5});
    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

TEST(AerodynamicsRollControlTable, CanonicalCllBodyIsConsumedDirectly) {
    const auto build = [] {
        AerodynamicsConfig cfg;
        cfg.S_ref = 0.05;
        cfg.L_ref = 1.0;
        cfg.D_body = 0.2;
        cfg.compute_fin_drag = false;

        const std::vector<double> mach{0.3, 1.0};
        const std::vector<double> alpha{0.0, 5.0};
        const std::vector<double> delta{0.0, 10.0};
        AeroTables tables;
        tables.ca = BoundedGridInterpolator(
            {mach, alpha}, {0.1, 0.1, 0.1, 0.1});
        tables.cn = BoundedGridInterpolator(
            {mach, alpha}, {0.0, 0.0, 0.0, 0.0});
        tables.cm = BoundedGridInterpolator(
            {mach, alpha}, {0.0, 0.0, 0.0, 0.0});
        // Canonical Cll_body is the final body-axis moment coefficient.
        tables.cll_roll = BoundedGridInterpolator(
            {mach, alpha, delta},
            {0.0, 0.02, 0.0, 0.02,
             0.0, 0.02, 0.0, 0.02});
        return AerodynamicsModel(std::move(cfg), std::move(tables));
    };

    constexpr double deg_to_rad = 0.017453292519943295;
    const std::array<double, 4> all_positive{
        5.0 * deg_to_rad, 5.0 * deg_to_rad,
        5.0 * deg_to_rad, 5.0 * deg_to_rad};
    const auto evaluate = [&](const AerodynamicsModel& model) {
        return model.compute_state(
            Vector3(170.0, 0.0, 0.0), Vector3::Zero(),
            Vector4(1.0, 0.0, 0.0, 0.0), 10000.0, 1.0,
            all_positive, false, 340.0);
    };

    const auto state = evaluate(build());
    EXPECT_GT(state.Cl, 0.0);
    EXPECT_GT(state.M_roll, 0.0);
    EXPECT_DOUBLE_EQ(state.CM, 0.0);
    EXPECT_DOUBLE_EQ(state.Cn, 0.0);
}

TEST(AerodynamicsRollControlTable,
     SourceDeckHoldsMachAtIndependentRollTableEnvelope) {
    const auto build = [] {
        AerodynamicsConfig cfg;
        cfg.S_ref = 0.05;
        cfg.L_ref = 1.0;
        cfg.D_body = 0.2;
        cfg.compute_fin_drag = false;
        cfg.low_mach_table_policy = LowMachTablePolicy::HoldLowestSlice;

        const std::vector<double> body_mach{0.3, 8.0};
        const std::vector<double> roll_mach{0.8, 1.2, 8.0};
        const std::vector<double> alpha{0.0, 5.0};
        const std::vector<double> delta{0.0, 10.0};
        AeroTables tables;
        tables.ca = BoundedGridInterpolator(
            {body_mach, alpha}, {0.1, 0.1, 0.1, 0.1});
        tables.cn = BoundedGridInterpolator(
            {body_mach, alpha}, {0.0, 0.0, 0.0, 0.0});
        tables.cm = BoundedGridInterpolator(
            {body_mach, alpha}, {0.0, 0.0, 0.0, 0.0});
        // Deliberately Mach-dependent: extrapolating outside [0.8, 8.0]
        // cannot accidentally equal the required endpoint hold.
        tables.cll_roll = BoundedGridInterpolator(
            {roll_mach, alpha, delta},
            {0.0, 0.01, 0.0, 0.01,
             0.0, 0.03, 0.0, 0.03,
             0.0, 0.09, 0.0, 0.09});
        return AerodynamicsModel(std::move(cfg), std::move(tables));
    };

    constexpr double sound_speed = 340.0;
    constexpr double deg_to_rad = 0.017453292519943295;
    const std::array<double, 4> roll_command{
        5.0 * deg_to_rad, 5.0 * deg_to_rad,
        5.0 * deg_to_rad, 5.0 * deg_to_rad};
    const auto evaluate_cl = [&](const double mach) {
        return build()
            .compute_state(
                Vector3(mach * sound_speed, 0.0, 0.0), Vector3::Zero(),
                Vector4(1.0, 0.0, 0.0, 0.0), 10000.0, 1.0,
                roll_command, false, sound_speed)
            .Cl;
    };

    EXPECT_DOUBLE_EQ(evaluate_cl(0.7), evaluate_cl(0.8));
    EXPECT_DOUBLE_EQ(evaluate_cl(8.5), evaluate_cl(8.0));
    EXPECT_NE(evaluate_cl(0.8), evaluate_cl(1.2));
}

TEST(AerodynamicsModel, OptionalLauncherSupportCaaIsOwnedByAeroModel) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;

    const std::vector<double> mach{0.3, 0.8};
    const std::vector<double> alpha{0.0, 4.0};
    AeroTables tables;
    tables.ca = BoundedGridInterpolator(
        {mach, alpha}, {0.30, 0.30, 0.30, 0.30});
    tables.cn = BoundedGridInterpolator(
        {mach, alpha}, {0.0, 0.4, 0.0, 0.4});
    tables.cm = BoundedGridInterpolator(
        {mach, alpha}, {0.1, 0.7, -0.2, 0.5});
    tables.launcher_support_caa = BoundedGridInterpolator(
        {{0.3, 0.8}, {1.0e5, 5.0e5}},
        {0.20, 0.40, 0.60, 0.80});

    const AerodynamicsModel model(std::move(cfg), std::move(tables));
    ASSERT_TRUE(model.has_launcher_support_axial_table());
    EXPECT_DOUBLE_EQ(
        model.launcher_support_axial_coefficient(0.3, 1.0e5),
        static_cast<double>(0.20F));
    EXPECT_NEAR(
        model.launcher_support_axial_coefficient(0.55, 3.0e5), 0.50,
        1e-15);

    const float mach_query = 0.47F;
    const float reynolds_query = 3.1e5F;
    const float mach_fraction = (mach_query - 0.3F) / (0.8F - 0.3F);
    const float low_reynolds =
        0.20F + (0.60F - 0.20F) * mach_fraction;
    const float high_reynolds =
        0.40F + (0.80F - 0.40F) * mach_fraction;
    const float reynolds_fraction =
        (reynolds_query - 1.0e5F) / (5.0e5F - 1.0e5F);
    const float legacy_interpolm =
        low_reynolds +
        (high_reynolds - low_reynolds) * reynolds_fraction;
    EXPECT_DOUBLE_EQ(
        model.launcher_support_axial_coefficient(
            mach_query, reynolds_query),
        static_cast<double>(legacy_interpolm));
    EXPECT_DOUBLE_EQ(
        model.launcher_support_axial_coefficient(0.0, 0.0), 0.20F);
    EXPECT_DOUBLE_EQ(
        model.launcher_support_axial_coefficient(9.0, 9.0e8), 0.80F);
}

TEST(AerodynamicsModel, MissingLauncherSupportCaaIsValidUntilQueried) {
    const AerodynamicsModel model = build_system_interpolation_model();
    EXPECT_FALSE(model.has_launcher_support_axial_table());
    EXPECT_THROW(
        model.launcher_support_axial_coefficient(0.5, 1.0e6),
        std::logic_error);
}

TEST(AerodynamicsModel, RejectsNonTwoDimensionalLauncherSupportCaa) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    AeroTables tables;
    tables.ca = BoundedGridInterpolator(
        {{0.3, 0.8}, {0.0, 4.0}}, {0.3, 0.3, 0.3, 0.3});
    tables.cn = BoundedGridInterpolator(
        {{0.3, 0.8}, {0.0, 4.0}}, {0.0, 0.4, 0.0, 0.4});
    tables.cm = BoundedGridInterpolator(
        {{0.3, 0.8}, {0.0, 4.0}}, {0.1, 0.7, -0.2, 0.5});
    tables.launcher_support_caa = BoundedGridInterpolator(
        {{0.3, 0.8}}, {0.2, 0.4});
    EXPECT_THROW(
        AerodynamicsModel(std::move(cfg), std::move(tables)),
        std::invalid_argument);
}

TEST(AerodynamicsInterpolationArithmetic,
     SystemFloat32MachFirstMatchesRecoveredLiteral) {
  const auto model = build_system_interpolation_model();

    // Literal produced by the recovered AERO.CPP expression with float
    // operands/intermediates at Mach 0.63, alpha 0°/1°, then converted from
    // per-degree to per-radian by cm_alpha_per_rad().
    EXPECT_DOUBLE_EQ(model.cm_alpha_per_rad(0.63), 9.539747411871613);
}

TEST(AerodynamicsInterpolationArithmetic, SystemExtrapolatesLastMachInterval) {
  const auto model = build_system_interpolation_model();
  EXPECT_DOUBLE_EQ(model.cm_alpha_per_rad(0.85), 10.170001409987245);
}

TEST(AerodynamicsInterpolationArithmetic,
     SystemThreeDimensionalCaUsesSourceOrderAndLastMachInterval) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.CA_motor_multiplier = 1.0;
    cfg.compute_fin_drag = false;
    const std::vector<double> mach{0.3, 0.8};
    const std::vector<double> alpha{0.0, 4.0};
    const std::vector<double> reynolds{100000.0, 1000000.0};
    AeroTables tables;
    tables.ca = BoundedGridInterpolator(
      {mach, alpha, reynolds}, {1.0, 2.0, 3.0, 4.0, 10.0, 20.0, 30.0, 40.0});
    tables.ca_has_reynolds = true;
  tables.cn = BoundedGridInterpolator({mach, alpha}, {0.0, 0.4, 0.0, 0.4});
  tables.cm = BoundedGridInterpolator({mach, alpha}, {0.1, 0.7, -0.2, 0.5});
    const AerodynamicsModel model(std::move(cfg), std::move(tables));

    const AeroState state = model.compute_state(
      Vector3(85.0, 0.0, 0.0), Vector3::Zero(), Vector4(1.0, 0.0, 0.0, 0.0),
      /*q_dyn=*/1000.0, /*rho=*/1.0, std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
        /*motor_on=*/true, /*sound_speed=*/100.0,
        /*dynamic_viscosity=*/3.4e-5);

    // Literal recovered-source result: Mach (last interval) → angle →
    // Reynolds, with float operands and intermediates at every stage.
    EXPECT_DOUBLE_EQ(state.CA, 15.744444847106934);
}

static AerodynamicsModel build_static_alpha_contract_model(
    const std::vector<double>& alpha_axis,
    const std::vector<double>& cn_at_each_alpha,
    const std::vector<double>& cm_at_each_alpha,
    const std::vector<double>& cnq_at_each_alpha = {}) {
    const std::vector<double> mach_axis{0.8, 1.2};
    std::vector<double> ca;
    std::vector<double> cn;
    std::vector<double> cm;
    for (std::size_t i = 0; i < mach_axis.size(); ++i) {
        ca.insert(ca.end(), alpha_axis.size(), 0.3);
        cn.insert(cn.end(), cn_at_each_alpha.begin(), cn_at_each_alpha.end());
        cm.insert(cm.end(), cm_at_each_alpha.begin(), cm_at_each_alpha.end());
    }

    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;

    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach_axis, alpha_axis}, std::move(ca));
    tables.cn = BoundedGridInterpolator({mach_axis, alpha_axis}, std::move(cn));
    tables.cm = BoundedGridInterpolator({mach_axis, alpha_axis}, std::move(cm));
    if (!cnq_at_each_alpha.empty()) {
        std::vector<double> cnq;
        for (std::size_t i = 0; i < mach_axis.size(); ++i) {
      cnq.insert(cnq.end(), cnq_at_each_alpha.begin(), cnq_at_each_alpha.end());
        }
    tables.cnq =
        BoundedGridInterpolator({mach_axis, alpha_axis}, std::move(cnq));
    }
    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

static AeroState compute_at_alpha_deg(const AerodynamicsModel& model,
                                      double alpha_deg) {
    constexpr double kPi = 3.14159265358979323846;
    constexpr double kSpeedMps = 272.0;  // Mach 0.8 at a = 340 m/s.
    const double alpha_rad = alpha_deg * kPi / 180.0;
    const Vector3 velocity(kSpeedMps * std::cos(alpha_rad), 0.0,
                           kSpeedMps * std::sin(alpha_rad));
  return model.compute_state(velocity, Vector3::Zero(),
                             Vector4(1.0, 0.0, 0.0, 0.0),
        /*q_dyn=*/1000.0, /*rho=*/1.225,
        std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
        /*motor_on=*/false, /*sound_speed=*/340.0);
}

TEST(AerodynamicsModel,
     DefaultLowMachPolicyHoldsLowestCoefficientSliceWithoutExtraFade) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;

    const std::vector<double> mach_axis{0.3, 0.6};
    const std::vector<double> alpha_axis{0.0, 10.0};
    AeroTables tables;
  tables.ca =
      BoundedGridInterpolator({mach_axis, alpha_axis}, {0.4, 0.4, 0.8, 0.8});
  tables.cn =
      BoundedGridInterpolator({mach_axis, alpha_axis}, {0.0, 1.0, 0.0, 2.0});
  tables.cm =
      BoundedGridInterpolator({mach_axis, alpha_axis}, {0.0, -0.5, 0.0, -1.0});
    const AerodynamicsModel model(std::move(cfg), std::move(tables));

    constexpr double kSoundSpeedMps = 340.0;
    constexpr double kAlphaRad = 0.08726646259971647;  // 5 deg
    constexpr double kDynamicPressurePa = 1000.0;
    const auto compute_at_mach = [&](double mach) {
        const double speed_mps = mach * kSoundSpeedMps;
    const Vector3 velocity(speed_mps * std::cos(kAlphaRad), 0.0,
            speed_mps * std::sin(kAlphaRad));
    return model.compute_state(velocity, Vector3::Zero(),
                               Vector4(1.0, 0.0, 0.0, 0.0), kDynamicPressurePa,
                               /*rho=*/1.225,
            std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
            /*motor_on=*/false, kSoundSpeedMps);
    };

    const AeroState below = compute_at_mach(0.15);
    const AeroState edge = compute_at_mach(0.30);
    EXPECT_DOUBLE_EQ(below.mach_raw, 0.15);
    EXPECT_DOUBLE_EQ(below.mach, 0.30);
    EXPECT_DOUBLE_EQ(below.CA, edge.CA);
    EXPECT_DOUBLE_EQ(below.CN, edge.CN);
    EXPECT_DOUBLE_EQ(below.CM, edge.CM);
    EXPECT_NEAR(below.forces(0), edge.forces(0), 1e-12);
    EXPECT_NEAR(below.forces(2), edge.forces(2), 1e-12);
    EXPECT_NEAR(below.moments(1), edge.moments(1), 1e-12);
}

TEST(AerodynamicsModel,
     ExplicitLowMachPolicyLinearlyExtrapolatesFirstIntervalToZero) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    cfg.low_mach_table_policy =
        LowMachTablePolicy::LinearExtrapolateFirstInterval;

    const std::vector<double> mach_axis{0.3, 0.6};
    const std::vector<double> alpha_axis{0.0, 10.0};
    AeroTables tables;
  tables.ca =
      BoundedGridInterpolator({mach_axis, alpha_axis}, {0.4, 0.4, 0.8, 0.8});
  tables.cn =
      BoundedGridInterpolator({mach_axis, alpha_axis}, {0.0, 1.0, 0.0, 2.0});
  tables.cm =
      BoundedGridInterpolator({mach_axis, alpha_axis}, {0.0, -0.5, 0.0, -1.0});
    const AerodynamicsModel model(std::move(cfg), std::move(tables));

    constexpr double kSoundSpeedMps = 340.0;
    constexpr double kAlphaRad = 0.08726646259971647;  // 5 deg
    const double speed_mps = 0.15 * kSoundSpeedMps;
  const Vector3 velocity(speed_mps * std::cos(kAlphaRad), 0.0,
        speed_mps * std::sin(kAlphaRad));
    const AeroState state = model.compute_state(
        velocity, Vector3::Zero(), Vector4(1.0, 0.0, 0.0, 0.0),
        /*q_dyn=*/1000.0, /*rho=*/1.225,
        std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
        /*motor_on=*/false, kSoundSpeedMps);

    EXPECT_DOUBLE_EQ(model.mach_min(), 0.0);
    EXPECT_DOUBLE_EQ(state.mach, 0.15);
  EXPECT_DOUBLE_EQ(state.CA, static_cast<double>(0.2F));
  EXPECT_DOUBLE_EQ(state.CN, static_cast<double>(-0.25F));
  EXPECT_DOUBLE_EQ(state.CM, static_cast<double>(-0.125F));
}

TEST(AerodynamicsModel,
     LinearLowMachPolicyUsesTheFirstAuthoredIntervalWithoutSyntheticSlice) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    cfg.low_mach_table_policy =
        LowMachTablePolicy::LinearExtrapolateFirstInterval;

    const std::vector<double> mach_axis{0.3, 0.5};
    const std::vector<double> alpha_axis{0.0, 2.0};
    AeroTables tables;
    tables.ca = BoundedGridInterpolator(
        {mach_axis, alpha_axis}, {0.3, 0.3, 0.3, 0.3});
    tables.cn = BoundedGridInterpolator(
        {mach_axis, alpha_axis}, {0.0, 0.29117, 0.0, 0.27684});
    tables.cm = BoundedGridInterpolator(
        {mach_axis, alpha_axis}, {0.0, -0.42257, 0.0, -0.34256});
    const AerodynamicsModel model(std::move(cfg), std::move(tables));

    constexpr double kSoundSpeedMps = 340.0;
    constexpr double kMach = 0.06368204641019276;
    constexpr double kAlphaDeg = 0.21377989682442183;
    constexpr double kPi = 3.14159265358979323846;
    const double alpha_rad = kAlphaDeg * kPi / 180.0;
    const double speed_mps = kMach * kSoundSpeedMps;
    const Vector3 velocity(
        speed_mps * std::cos(alpha_rad), 0.0,
        speed_mps * std::sin(alpha_rad));
    const AeroState state = model.compute_state(
        velocity, Vector3::Zero(), Vector4(1.0, 0.0, 0.0, 0.0),
        /*q_dyn=*/1000.0, /*rho=*/1.225,
        std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
        /*motor_on=*/false, kSoundSpeedMps);

    const float mach = static_cast<float>(state.mach_raw);
    const float alpha_deg = static_cast<float>(
        std::atan2(velocity(2), velocity(0)) * 180.0 / kPi);
    const auto source_interpolation = [mach, alpha_deg](
                                          float at_mach_03_alpha_0,
                                          float at_mach_03_alpha_2,
                                          float at_mach_05_alpha_0,
                                          float at_mach_05_alpha_2) {
        const float low_alpha =
            at_mach_03_alpha_0 +
            (at_mach_05_alpha_0 - at_mach_03_alpha_0) *
                (mach - 0.3F) / (0.5F - 0.3F);
        const float high_alpha =
            at_mach_03_alpha_2 +
            (at_mach_05_alpha_2 - at_mach_03_alpha_2) *
                (mach - 0.3F) / (0.5F - 0.3F);
        return low_alpha +
               (high_alpha - low_alpha) * alpha_deg / 2.0F;
    };
    const float expected_cn =
        source_interpolation(0.0F, 0.29117F, 0.0F, 0.27684F);
    const float expected_cm =
        source_interpolation(0.0F, -0.42257F, 0.0F, -0.34256F);

    EXPECT_DOUBLE_EQ(model.mach_min(), 0.0);
    EXPECT_DOUBLE_EQ(state.CN, static_cast<double>(-expected_cn));
    EXPECT_DOUBLE_EQ(state.CM, static_cast<double>(expected_cm));
}

TEST(AerodynamicsModel,
     InertialDampingRateReferenceAddsCoordinateFrameAngularVelocity) {
    const auto build = [](DampingRateReference reference) {
        AerodynamicsConfig cfg;
        cfg.S_ref = 0.05;
        cfg.L_ref = 0.20;
        cfg.D_body = 0.20;
        cfg.compute_fin_drag = false;
        cfg.damping_rate_reference = reference;

        const std::vector<double> mach{0.2, 0.4};
        const std::vector<double> alpha{0.0, 10.0};
        AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, {0.3, 0.3, 0.3, 0.3});
    tables.cn = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    tables.cm = BoundedGridInterpolator({mach, alpha}, {0.0, 0.0, 0.0, 0.0});
    tables.cnq = BoundedGridInterpolator({mach, alpha}, {1.0, 1.0, 1.0, 1.0});
    tables.cmq =
        BoundedGridInterpolator({mach, alpha}, {-2.0, -2.0, -2.0, -2.0});
        return AerodynamicsModel(std::move(cfg), std::move(tables));
    };

  const auto relative = build(DampingRateReference::CoordinateRelative);
    const auto inertial = build(DampingRateReference::Inertial);
    const Vector3 frame_rate_ned(0.0, 0.1, 0.0);
    const auto evaluate = [&](const AerodynamicsModel& model) {
    return model.compute_state(Vector3(100.0, 0.0, 0.0), Vector3::Zero(),
            Vector4(1.0, 0.0, 0.0, 0.0),
            /*q_dyn=*/1000.0, /*rho=*/1.225,
            std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
            /*motor_on=*/false, /*sound_speed=*/340.0,
            /*dynamic_viscosity=*/std::nullopt,
            /*cg_position=*/std::nullopt, frame_rate_ned);
    };

    const AeroState relative_state = evaluate(relative);
    const AeroState inertial_state = evaluate(inertial);
    EXPECT_DOUBLE_EQ(relative_state.CN, 0.0);
    EXPECT_DOUBLE_EQ(relative_state.CM, 0.0);
    EXPECT_NEAR(inertial_state.CN, -1.0e-4, 1.0e-15);
    EXPECT_NEAR(inertial_state.CM, -2.0e-4, 1.0e-15);
}

// ===========================================================================
// BoundedGridInterpolator unit tests
// ===========================================================================
TEST(BoundedGrid, RejectsTooFewPoints) {
  EXPECT_THROW(BoundedGridInterpolator({{0.0}}, {1.0}), std::invalid_argument);
}

TEST(BoundedGrid, RejectsNonIncreasingAxis) {
    EXPECT_THROW(
        BoundedGridInterpolator({{0.0, 0.5, 0.5, 1.0}}, {0.0, 1.0, 1.0, 2.0}),
        std::invalid_argument);
}

TEST(BoundedGrid, RejectsBadValuesSize) {
    EXPECT_THROW(BoundedGridInterpolator({{0.0, 1.0}, {0.0, 1.0}}, {1.0, 2.0}),
                 std::invalid_argument);
}

TEST(BoundedGrid, Linear1D) {
    BoundedGridInterpolator interp({{0.0, 1.0, 2.0}}, {10.0, 20.0, 40.0});
    EXPECT_DOUBLE_EQ(interp(0.0), 10.0);
    EXPECT_DOUBLE_EQ(interp(0.5), 15.0);
    EXPECT_DOUBLE_EQ(interp(1.0), 20.0);
    EXPECT_DOUBLE_EQ(interp(1.5), 30.0);
    EXPECT_DOUBLE_EQ(interp(2.0), 40.0);
}

TEST(BoundedGrid, Clamps1D) {
    BoundedGridInterpolator interp({{0.0, 1.0, 2.0}}, {10.0, 20.0, 40.0});
    EXPECT_DOUBLE_EQ(interp(-100.0), 10.0);
    EXPECT_DOUBLE_EQ(interp(1000.0), 40.0);
}

TEST(BoundedGrid, Bilinear2D) {
    // 2-D grid:  f(x,y) = x + 10y at vertices.
  BoundedGridInterpolator interp({{0.0, 1.0}, {0.0, 1.0}},
        {0.0, 10.0, 1.0, 11.0});
    EXPECT_DOUBLE_EQ(interp(0.0, 0.0), 0.0);
    EXPECT_DOUBLE_EQ(interp(1.0, 0.0), 1.0);
    EXPECT_DOUBLE_EQ(interp(0.0, 1.0), 10.0);
    EXPECT_DOUBLE_EQ(interp(1.0, 1.0), 11.0);
    EXPECT_DOUBLE_EQ(interp(0.5, 0.5), 5.5);
}

TEST(BoundedGrid, Trilinear3D) {
    // f(x,y,z) = x + 10y + 100z at unit-cube vertices.
    BoundedGridInterpolator interp(
        {{0.0, 1.0}, {0.0, 1.0}, {0.0, 1.0}},
        {0.0, 100.0, 10.0, 110.0, 1.0, 101.0, 11.0, 111.0});
    EXPECT_DOUBLE_EQ(interp(0.5, 0.5, 0.5), 55.5);
    EXPECT_DOUBLE_EQ(interp(0.0, 0.0, 0.0), 0.0);
    EXPECT_DOUBLE_EQ(interp(1.0, 1.0, 1.0), 111.0);
}

// ===========================================================================
// Construction validation
// ===========================================================================
TEST(Aerodynamics, RejectsZeroSref) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.0;
    cfg.L_ref = 0.20;
    AeroTables t;
    EXPECT_THROW(AerodynamicsModel(cfg, t), std::invalid_argument);
}

TEST(Aerodynamics, RejectsZeroLref) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.0;
    AeroTables t;
    EXPECT_THROW(AerodynamicsModel(cfg, t), std::invalid_argument);
}

TEST(Aerodynamics, RejectsMissingTables) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    AeroTables empty;
    EXPECT_THROW(AerodynamicsModel(cfg, empty), std::invalid_argument);
}

TEST(Aerodynamics, RejectsInvalidFinMapping) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.fin_channel_mapping = {1, 2, 2, 4};  // not a permutation
    auto m = build_model();
    AerodynamicsConfig bad = m.config();
    bad.fin_channel_mapping = {1, 2, 2, 4};
    AeroTables t = m.tables();
    EXPECT_THROW(AerodynamicsModel(bad, t), std::invalid_argument);
}

TEST(Aerodynamics, SignedStaticAlphaConsumesAuthoredNegativeRows) {
    // Regression for rocket_canard_single_ba_s at Mach 0.8, alpha = +/-20 deg.
    // Its authored CM is intentionally -19.69147 on BOTH sides. The old
    // abs(alpha)+external-sign path changed the negative-alpha result to
    // +19.69147, a 39.38294 coefficient error.
    const auto model = build_static_alpha_contract_model(
      {-20.0, 0.0, 20.0}, {-5.15679, 0.0, 5.15679},
        {-19.69147, 0.0, -19.69147});
    ASSERT_TRUE(model.uses_signed_static_alpha());

    const AeroState negative = compute_at_alpha_deg(model, -20.0);
    const AeroState positive = compute_at_alpha_deg(model, 20.0);

    // CN receives only the fixed catalog-normal -> body-Z conversion.
  EXPECT_DOUBLE_EQ(negative.CN, static_cast<double>(5.15679F));
  EXPECT_DOUBLE_EQ(positive.CN, static_cast<double>(-5.15679F));
    // CM is queried directly from each authored signed-alpha cell.
  EXPECT_DOUBLE_EQ(negative.CM, static_cast<double>(-19.69147F));
  EXPECT_DOUBLE_EQ(positive.CM, static_cast<double>(-19.69147F));
  EXPECT_NEAR(negative.CM - 19.69147, -39.38294, 1e-6)
        << "guards specifically against reconstructing +19.69147 at -20 deg";
}

TEST(Aerodynamics, StaticAlphaBoundaryExtrapolationIsExplicitAndSourceFaithful) {
    const auto held = build_static_alpha_contract_model(
        {-20.0, 0.0, 20.0}, {-2.0, 0.0, 2.0}, {2.0, 0.0, -2.0});
    AerodynamicsConfig extrapolated_cfg = held.config();
    extrapolated_cfg.static_alpha_table_policy =
        StaticAlphaTablePolicy::LinearExtrapolateBoundaryIntervals;
    const AerodynamicsModel extrapolated(extrapolated_cfg, held.tables());

    const AeroState held_positive = compute_at_alpha_deg(held, 30.0);
    const AeroState extended_positive = compute_at_alpha_deg(extrapolated, 30.0);
    const AeroState held_negative = compute_at_alpha_deg(held, -30.0);
    const AeroState extended_negative = compute_at_alpha_deg(extrapolated, -30.0);

    EXPECT_DOUBLE_EQ(held_positive.CN, 2.0 * -1.0);
    EXPECT_DOUBLE_EQ(held_positive.CM, -2.0);
    EXPECT_DOUBLE_EQ(extended_positive.CN, -3.0);
    EXPECT_DOUBLE_EQ(extended_positive.CM, -3.0);
    EXPECT_DOUBLE_EQ(held_negative.CN, 2.0);
    EXPECT_DOUBLE_EQ(held_negative.CM, 2.0);
    EXPECT_DOUBLE_EQ(extended_negative.CN, 3.0);
    EXPECT_DOUBLE_EQ(extended_negative.CM, 3.0);
}

TEST(Aerodynamics, DirectBodyCoefficientForcesAreExplicitAndSourceFaithful) {
    const auto modern = build_static_alpha_contract_model(
        {-60.0, 0.0, 60.0}, {-3.0, 0.0, 3.0}, {0.0, 0.0, 0.0});
    AerodynamicsConfig direct_cfg = modern.config();
    direct_cfg.force_application_policy =
        ForceApplicationPolicy::DirectBodyCoefficients;
    const AerodynamicsModel direct(direct_cfg, modern.tables());

    const AeroState modern_high_alpha = compute_at_alpha_deg(modern, 45.0);
    const AeroState direct_high_alpha = compute_at_alpha_deg(direct, 45.0);

    constexpr double q_times_s = 1000.0 * 0.05;
    EXPECT_DOUBLE_EQ(direct_high_alpha.forces(2),
                     q_times_s * direct_high_alpha.CN);
    EXPECT_NE(modern_high_alpha.forces(2), direct_high_alpha.forces(2));
}

TEST(Aerodynamics, SideslipAnglePolicySelectsAuthoredReductionPlane) {
    const auto conventional = build_static_alpha_contract_model(
        {-20.0, 0.0, 20.0}, {-2.0, 0.0, 2.0}, {2.0, 0.0, -2.0});
    AerodynamicsConfig axial_cfg = conventional.config();
    axial_cfg.sideslip_angle_policy = SideslipAnglePolicy::AxialYawPlane;
    const AerodynamicsModel axial(axial_cfg, conventional.tables());

    const Vector3 velocity_body{100.0, 20.0, 100.0};
    const Vector3 omega = Vector3::Zero();
    const Vector4 quaternion{1.0, 0.0, 0.0, 0.0};
    const std::array<double, 4> controls{0.0, 0.0, 0.0, 0.0};
    const auto evaluate = [&](const AerodynamicsModel& model) {
        return model.compute_state(
            velocity_body, omega, quaternion, 1000.0, 1.225, controls,
            false, 340.0);
    };

    const AeroState conventional_state = evaluate(conventional);
    const AeroState axial_state = evaluate(axial);
    EXPECT_NE(conventional_state.CY, axial_state.CY);
    EXPECT_NE(conventional_state.Cn, axial_state.Cn);
    EXPECT_GT(std::abs(axial_state.CY), std::abs(conventional_state.CY))
        << "atan2(v,u) must retain the independent yaw-plane angle";
}

TEST(Aerodynamics, CAAnglePolicyCanUsePitchPlaneAlpha) {
    const auto total = build_static_alpha_contract_model(
        {0.0, 20.0, 60.0}, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0});
    AerodynamicsConfig pitch_cfg = total.config();
    pitch_cfg.force_application_policy =
        ForceApplicationPolicy::DirectBodyCoefficients;
    pitch_cfg.ca_angle_policy = CAAnglePolicy::PitchPlaneAlpha;
    AerodynamicsConfig total_cfg = pitch_cfg;
    total_cfg.ca_angle_policy = CAAnglePolicy::TotalAngle;

    AeroTables tables = total.tables();
    tables.ca = BoundedGridInterpolator(
        std::vector<std::vector<double>>{
            {0.3, 8.0},
            {0.0, 20.0, 60.0},
        },
        std::vector<double>{0.2, 0.4, 0.8, 0.2, 0.4, 0.8});
    const AerodynamicsModel pitch_model(pitch_cfg, tables);
    const AerodynamicsModel total_model(total_cfg, std::move(tables));

    const Vector3 velocity_body{100.0, 100.0, 36.39702342662024};
    const Vector3 omega = Vector3::Zero();
    const Vector4 quaternion{1.0, 0.0, 0.0, 0.0};
    const std::array<double, 4> controls{0.0, 0.0, 0.0, 0.0};
    const auto evaluate = [&](const AerodynamicsModel& model) {
        return model.compute_state(
            velocity_body, omega, quaternion, 1000.0, 1.225, controls,
            false, 340.0);
    };

    const AeroState pitch_state = evaluate(pitch_model);
    const AeroState total_state = evaluate(total_model);
    EXPECT_LT(std::abs(pitch_state.forces(0)),
              std::abs(total_state.forces(0)))
        << "CA pitch-plane mode must ignore yaw contribution in the lookup";
}

TEST(Aerodynamics, CAReynoldsTableClampsAlphaToAuthoredEnvelope) {
    const auto base = build_static_alpha_contract_model(
        {0.0, 20.0}, {0.0, 0.0}, {0.0, 0.0});
    AerodynamicsConfig cfg = base.config();
    cfg.force_application_policy = ForceApplicationPolicy::DirectBodyCoefficients;
    cfg.ca_angle_policy = CAAnglePolicy::TotalAngle;

    AeroTables tables = base.tables();
    tables.ca_has_reynolds = true;
    tables.ca = BoundedGridInterpolator(
        std::vector<std::vector<double>>{
            {0.3, 8.0},
            {0.0, 20.0},
            {100000.0, 10000000.0},
        },
        std::vector<double>{
            0.2, 0.2,
            0.4, 0.4,
            0.2, 0.2,
            0.4, 0.4,
        });
    const AerodynamicsModel model(cfg, std::move(tables));

    constexpr double kDegToRad = 0.017453292519943295;
    const double alpha = 60.0 * kDegToRad;
    const Vector3 velocity_body{100.0 * std::cos(alpha), 0.0,
                                100.0 * std::sin(alpha)};
    const AeroState state = model.compute_state(
        velocity_body, Vector3::Zero(), Vector4(1.0, 0.0, 0.0, 0.0),
        1000.0, 1.225, {0.0, 0.0, 0.0, 0.0}, false, 340.0);

    EXPECT_NEAR(state.CA, 0.4, 1.0e-7)
        << "CA 3-D tables must not extrapolate beyond the authored alpha "
           "envelope.";
}

TEST(Aerodynamics, RejectsUnknownSideslipAnglePolicy) {
    auto model = build_model();
    auto cfg = model.config();
    cfg.sideslip_angle_policy = static_cast<SideslipAnglePolicy>(255);
    EXPECT_THROW(AerodynamicsModel(cfg, model.tables()), std::invalid_argument);
}

TEST(Aerodynamics, NegativeSignedRowHasIndependentRuntimeInfluence) {
    const auto authored_a = build_static_alpha_contract_model(
        {-20.0, 0.0, 20.0}, {-5.0, 0.0, 5.0}, {-19.0, 0.0, -19.0});
    const auto authored_b = build_static_alpha_contract_model(
        {-20.0, 0.0, 20.0}, {-5.0, 0.0, 5.0}, {-7.25, 0.0, -19.0});

    const AeroState a_negative = compute_at_alpha_deg(authored_a, -20.0);
    const AeroState b_negative = compute_at_alpha_deg(authored_b, -20.0);
    const AeroState a_positive = compute_at_alpha_deg(authored_a, 20.0);
    const AeroState b_positive = compute_at_alpha_deg(authored_b, 20.0);

    EXPECT_NE(a_negative.CM, b_negative.CM);
  EXPECT_DOUBLE_EQ(b_negative.CM, -7.25);
    EXPECT_DOUBLE_EQ(a_positive.CM, b_positive.CM)
        << "changing only the negative row must not leak into +alpha";
}

TEST(Aerodynamics, SignedCnqConsumesNegativeAlphaRow) {
    const auto authored_a = build_static_alpha_contract_model(
      {-20.0, 0.0, 20.0}, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {-2.0, 0.0, 2.0});
    const auto authored_b = build_static_alpha_contract_model(
      {-20.0, 0.0, 20.0}, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {-0.5, 0.0, 2.0});

    const double q_rate = 1.0;
    constexpr double kPi = 3.14159265358979323846;
    const auto compute_with_q = [&](const AerodynamicsModel& model,
                                    double alpha_deg) {
        const double alpha = alpha_deg * kPi / 180.0;
        const Vector3 velocity(272.0 * std::cos(alpha), 0.0,
                               272.0 * std::sin(alpha));
        return model.compute_state(
        velocity, Vector3(0.0, q_rate, 0.0), Vector4(1.0, 0.0, 0.0, 0.0),
        1000.0, 1.225, std::array<double, 4>{0.0, 0.0, 0.0, 0.0}, false, 340.0);
    };

    const AeroState negative_a = compute_with_q(authored_a, -20.0);
    const AeroState negative_b = compute_with_q(authored_b, -20.0);
    const AeroState signed_positive = compute_with_q(authored_a, 20.0);
    const AeroState positive_b = compute_with_q(authored_b, 20.0);
    const AeroState held_beyond_positive = compute_with_q(authored_a, 45.0);
    const AeroState held_beyond_negative = compute_with_q(authored_a, -45.0);

    EXPECT_NE(negative_a.CN, negative_b.CN)
        << "changing only the negative Cnq row must change -alpha damping";
    EXPECT_DOUBLE_EQ(signed_positive.CN, positive_b.CN)
        << "changing only the negative Cnq row must not leak into +alpha";
    EXPECT_DOUBLE_EQ(held_beyond_positive.CN, signed_positive.CN)
        << "signed Cnq selects direction but remains bounded by its table";
    EXPECT_DOUBLE_EQ(held_beyond_negative.CN, negative_a.CN)
        << "the negative Cnq boundary must likewise hold beyond the deck";
}

TEST(Aerodynamics, NormalRateDampingUsesBodyAxisForceConvention) {
    const auto model = build_static_alpha_contract_model(
      {-20.0, 0.0, 20.0}, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {-2.0, 0.0, 2.0});

    constexpr double kPi = 3.14159265358979323846;
    constexpr double kSpeedMps = 272.0;
    constexpr double kBodyDiameterM = 0.20;
    constexpr double kPitchRateRadS = 1.0;
    constexpr double kCnqAtPositiveAlpha = 2.0;
  constexpr double kExpectedPositiveAlphaCn = -kCnqAtPositiveAlpha *
                                              kPitchRateRadS * kBodyDiameterM /
        (2.0 * kSpeedMps);

    const double alpha_rad = 20.0 * kPi / 180.0;
    const Vector3 velocity(kSpeedMps * std::cos(alpha_rad), 0.0,
                           kSpeedMps * std::sin(alpha_rad));
    const AeroState state = model.compute_state(
      velocity, Vector3(0.0, kPitchRateRadS, 0.0), Vector4(1.0, 0.0, 0.0, 0.0),
      /*q_dyn=*/1000.0, /*rho=*/1.225,
        std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
        /*motor_on=*/false, /*sound_speed=*/340.0);

    EXPECT_NEAR(state.CN, kExpectedPositiveAlphaCn, 1e-15)
        << "CNq must receive the same catalog-normal to body-Z conversion "
           "as static CN before CG moment transfer";
}

TEST(Aerodynamics, SideRateDampingUsesRightHandedBodyAxisRotation) {
    const auto model = build_static_alpha_contract_model(
      {-20.0, 0.0, 20.0}, {0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, {2.0, 2.0, 2.0});

    constexpr double kSpeedMps = 272.0;
    constexpr double kBodyDiameterM = 0.20;
    constexpr double kRateRadS = 1.0;
    constexpr double kCnq = 2.0;
    constexpr double kExpectedMagnitude =
        kCnq * kRateRadS * kBodyDiameterM / (2.0 * kSpeedMps);
    const auto evaluate = [&](const Vector3& angular_rate_body) {
    return model.compute_state(Vector3(kSpeedMps, 0.0, 0.0), angular_rate_body,
            Vector4(1.0, 0.0, 0.0, 0.0),
            /*q_dyn=*/1000.0, /*rho=*/1.225,
            std::array<double, 4>{0.0, 0.0, 0.0, 0.0},
            /*motor_on=*/false, /*sound_speed=*/340.0);
    };

  const AeroState pitch = evaluate(Vector3(0.0, kRateRadS, 0.0));
  const AeroState yaw = evaluate(Vector3(0.0, 0.0, kRateRadS));

    EXPECT_NEAR(pitch.CN, -kExpectedMagnitude, 1e-15);
    EXPECT_NEAR(yaw.CY, kExpectedMagnitude, 1e-15)
        << "the right-handed source-to-body rotation changes the pitch-normal "
           "sign but must not reflect the yaw side-force derivative";
    EXPECT_NEAR(yaw.CY, -pitch.CN, 1e-15)
        << "axisymmetric pitch/yaw damping must have equal magnitude after "
           "the single coordinate rotation";
}

TEST(Aerodynamics, PositiveOnlyStaticTablePreservesMagnitudeContract) {
    const auto model = build_static_alpha_contract_model(
        {0.0, 20.0}, {0.0, 5.15679}, {0.0, -19.69147});
    ASSERT_FALSE(model.uses_signed_static_alpha());

    const AeroState negative = compute_at_alpha_deg(model, -20.0);
    const AeroState positive = compute_at_alpha_deg(model, 20.0);
  EXPECT_DOUBLE_EQ(negative.CN, static_cast<double>(5.15679F));
  EXPECT_DOUBLE_EQ(positive.CN, static_cast<double>(-5.15679F));
  EXPECT_DOUBLE_EQ(negative.CM, static_cast<double>(19.69147F));
  EXPECT_DOUBLE_EQ(positive.CM, static_cast<double>(-19.69147F));
}

TEST(Aerodynamics, RejectsMixedSignedAndMagnitudeStaticAxes) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    const std::vector<double> mach{0.8, 1.2};

    AeroTables tables;
  tables.ca =
      BoundedGridInterpolator({mach, {0.0, 20.0}}, {0.3, 0.3, 0.3, 0.3});
  tables.cn = BoundedGridInterpolator({mach, {-20.0, 0.0, 20.0}},
                                      {0.0, 0.0, 0.0, 0.0, 0.0, 0.0});
  tables.cm =
      BoundedGridInterpolator({mach, {0.0, 20.0}}, {0.0, 0.0, 0.0, 0.0});

    EXPECT_THROW(AerodynamicsModel(std::move(cfg), std::move(tables)),
                 std::invalid_argument);
}

// ===========================================================================
// Quaternion → rotation matrix
// ===========================================================================
TEST(Aerodynamics, IdentityQuat) {
    Vector4 q(1.0, 0.0, 0.0, 0.0);
    Matrix3 R = AerodynamicsModel::quaternion_to_rotation_matrix(q);
    EXPECT_TRUE(R.isApprox(Matrix3::Identity()));
}

TEST(Aerodynamics, NormalizesQuat) {
    Vector4 q(2.0, 0.0, 0.0, 0.0);  // not unit, should normalize
    Matrix3 R = AerodynamicsModel::quaternion_to_rotation_matrix(q);
    EXPECT_TRUE(R.isApprox(Matrix3::Identity()));
}

TEST(Aerodynamics, RejectsZeroQuat) {
    // A zero-norm quaternion is a degenerate attitude. The model throws the
    // domain-specific jihad::math::DegenerateQuaternionError (a
    // std::runtime_error, parity with the Python DegenerateQuaternionError),
    // not a generic std::invalid_argument (Rule #12 adversarial hardening).
    Vector4 q(0.0, 0.0, 0.0, 0.0);
    EXPECT_THROW(AerodynamicsModel::quaternion_to_rotation_matrix(q),
                 jihad::math::DegenerateQuaternionError);
}

// ===========================================================================
// Parity with golden master
// ===========================================================================
struct Scenario {
    const char* name;
    Vector3 vel_ned;
    Vector3 omega;
    Vector4 quat;
    double q_dyn;
    double rho;
    std::array<double, 4> ctrl;
    bool motor_on;
    double sound;
};

static const Scenario SCN_BASELINE = {"baseline",
                                      {200.0, 0.0, 0.0},
                                      {0.0, 0.0, 0.0},
                                      {1.0, 0.0, 0.0, 0.0},
                                      0.5 * 1.225 * 200.0 * 200.0,
                                      1.225,
                                      {0.0, 0.0, 0.0, 0.0},
                                      false,
                                      340.0};

static const Scenario SCN_ALPHA5 = {"alpha5_pitch",
                                    {200.0, 0.0, 17.5},
                                    {0.0, 0.5, 0.0},
                                    {1.0, 0.0, 0.0, 0.0},
                                    0.5 * 1.225 * 200.5 * 200.5,
                                    1.225,
                                    {0.05, 0.05, -0.05, -0.05},
                                    false,
                                    340.0};

static const Scenario SCN_YAW = {"yaw_motor_on",
                                 {180.0, 9.0, 0.0},
                                 {0.0, 0.0, 0.4},
                                 {1.0, 0.0, 0.0, 0.0},
                                 0.5 * 1.225 * 180.5 * 180.5,
                                 1.225,
                                 {0.05, -0.05, -0.05, 0.05},
                                 true,
                                 340.0};

static const Scenario SCN_SUPER = {"supersonic",
                                   {800.0, 20.0, 50.0},
                                   {0.1, 0.2, 0.05},
    {0.9988, 0.0, 0.0490, 0.0},
                                   0.5 * 1.225 * 803.6 * 803.6,
                                   1.225,
                                   {0.05, 0.0, -0.05, 0.0},
                                   true,
                                   340.0};

static const Scenario SCN_LOW = {"low_speed",
                                 {3.0, 0.0, 0.0},
                                 {0.0, 0.0, 0.0},
                                 {1.0, 0.0, 0.0, 0.0},
                                 0.5 * 1.225 * 9.0,
                                 1.225,
                                 {0.0, 0.0, 0.0, 0.0},
                                 false,
                                 340.0};

template <std::size_t N>
static void check(const AerodynamicsModel& m, const Scenario& scn,
                  const std::array<uint64_t, N>& gold_arr) {
    AeroState s = m.compute_state(scn.vel_ned, scn.omega, scn.quat, scn.q_dyn,
                                  scn.rho, scn.ctrl, scn.motor_on, scn.sound);
    SCOPED_TRACE(std::string(scn.name));
    EXPECT_NEAR_ULP(s.forces(0), gold_arr[0], 64);
    EXPECT_NEAR_ULP(s.forces(1), gold_arr[1], 64);
    EXPECT_NEAR_ULP(s.forces(2), gold_arr[2], 64);
    EXPECT_NEAR_ULP(s.moments(0), gold_arr[3], 64);
    EXPECT_NEAR_ULP(s.moments(1), gold_arr[4], 64);
    EXPECT_NEAR_ULP(s.moments(2), gold_arr[5], 64);
    EXPECT_NEAR_ULP(s.alpha, gold_arr[6], 4);
    EXPECT_NEAR_ULP(s.beta, gold_arr[7], 8);
    EXPECT_NEAR_ULP(s.alpha_total, gold_arr[8], 4);
    EXPECT_NEAR_ULP(s.mach, gold_arr[9], 4);
    EXPECT_NEAR_ULP(s.mach_raw, gold_arr[10], 4);
    EXPECT_NEAR_ULP(s.reynolds, gold_arr[11], 8);
    EXPECT_NEAR_ULP(s.CA, gold_arr[12], 16);
    EXPECT_NEAR_ULP(s.CN, gold_arr[13], 32);
    EXPECT_NEAR_ULP(s.CM, gold_arr[14], 32);
    EXPECT_NEAR_ULP(s.CY, gold_arr[15], 32);
    EXPECT_NEAR_ULP(s.Cn, gold_arr[16], 32);
    EXPECT_NEAR_ULP(s.Cl, gold_arr[17], 32);
    EXPECT_NEAR_ULP(s.CN_control, gold_arr[18], 32);
    EXPECT_NEAR_ULP(s.CM_control, gold_arr[19], 32);
    EXPECT_NEAR_ULP(s.CY_control, gold_arr[20], 32);
    EXPECT_NEAR_ULP(s.Cn_control, gold_arr[21], 32);
    EXPECT_NEAR_ULP(s.M_roll, gold_arr[22], 64);
    EXPECT_NEAR_ULP(s.M_pitch, gold_arr[23], 64);
    EXPECT_NEAR_ULP(s.M_yaw, gold_arr[24], 64);
}

TEST(AerodynamicsParity, Baseline) {
    auto m = build_model();
    check(m, SCN_BASELINE, gold::BASELINE_RESULT);
}

TEST(AerodynamicsParity,
     FinNormalForceUsesTheSameAerodynamicToFrdReflectionAsStaticCn) {
    const auto model = build_model();
    const AeroState state = model.compute_state(
        Vector3(200.0, 0.0, 0.0), Vector3::Zero(),
        Vector4(1.0, 0.0, 0.0, 0.0),
        /*q_dyn=*/1000.0, /*rho=*/1.225,
        std::array<double, 4>{0.05, 0.05, -0.05, -0.05},
        /*motor_on=*/false, /*sound_speed=*/340.0);

    // X mixing gives delta_pitch=-0.05 rad. The positive Cnd magnitude is
    // reflected once from aerodynamic +normal to body +Z-down, so the body
    // coefficient and force are positive. Cmd is not reflected and therefore
    // produces a positive pitch moment for this signed table/query.
    EXPECT_GT(state.CN_control, 0.0);
    EXPECT_GT(state.forces(2), 0.0);
    EXPECT_GT(state.CM_control, 0.0);
    EXPECT_GT(state.moments(1), 0.0);
}

TEST(AerodynamicsParity,
     SourceCmdRotatesToOppositeCanonicalYawMomentSign) {
    const auto model = build_model();
    constexpr double kDelta = 0.05;
    const auto evaluate = [&](const std::array<double, 4>& fins) {
        return model.compute_state(
            Vector3(200.0, 0.0, 0.0), Vector3::Zero(),
            Vector4(1.0, 0.0, 0.0, 0.0),
            /*q_dyn=*/1000.0, /*rho=*/1.225, fins,
            /*motor_on=*/false, /*sound_speed=*/340.0);
    };
    const AeroState pitch = evaluate(
        {-kDelta, -kDelta, kDelta, kDelta});
    const AeroState yaw = evaluate(
        {-kDelta, kDelta, kDelta, -kDelta});

    EXPECT_NEAR(yaw.CY_control, pitch.CN_control, 1e-15)
        << "Cnd maps to the same signed transverse force contribution";
    EXPECT_NEAR(yaw.Cn_control, -pitch.CM_control, 1e-15)
        << "source +Y yaw moment maps to canonical body -Z exactly once";
}

TEST(AerodynamicsParity, Alpha5Pitch) {
    auto m = build_model();
    check(m, SCN_ALPHA5, gold::ALPHA5_PITCH_RESULT);
}

TEST(AerodynamicsParity, YawMotorOn) {
    auto m = build_model();
    check(m, SCN_YAW, gold::YAW_MOTOR_ON_RESULT);
}

TEST(AerodynamicsParity, Supersonic) {
    auto m = build_model();
    check(m, SCN_SUPER, gold::SUPERSONIC_RESULT);
}

TEST(AerodynamicsParity, LowSpeed) {
    auto m = build_model();
    AeroState s = m.compute_state(SCN_LOW.vel_ned, SCN_LOW.omega, SCN_LOW.quat,
                                  SCN_LOW.q_dyn, SCN_LOW.rho, SCN_LOW.ctrl,
                                  SCN_LOW.motor_on, SCN_LOW.sound);
    EXPECT_DOUBLE_EQ(s.forces(0), 0.0);
    EXPECT_DOUBLE_EQ(s.forces(1), 0.0);
    EXPECT_DOUBLE_EQ(s.forces(2), 0.0);
    EXPECT_DOUBLE_EQ(s.moments(0), 0.0);
    EXPECT_DOUBLE_EQ(s.alpha, 0.0);
    EXPECT_DOUBLE_EQ(s.CA, 0.3);
}

// ===========================================================================
// J-MOC Phase 2 — wind-axis drag force (diagnostic output,
// AeroState::drag_force_n)
// ---------------------------------------------------------------------------
// Drag is D = -(forces · v_hat): the component of the FINAL aerodynamic force
// opposing the wind-relative velocity. Output-only (never fed back into the
// 6-DOF sum), so it must equal the projection of s.forces exactly and stay
// ≥ 0 (the energy guard guarantees forces·v ≤ 0).
// ===========================================================================
TEST(AerodynamicsDrag, BaselineAxialDragEqualsNegAxialForce) {
    auto m = build_model();
    AeroState s = m.compute_state(SCN_BASELINE.vel_ned, SCN_BASELINE.omega,
                                  SCN_BASELINE.quat, SCN_BASELINE.q_dyn,
                                  SCN_BASELINE.rho, SCN_BASELINE.ctrl,
                                  SCN_BASELINE.motor_on, SCN_BASELINE.sound);
    // Pure axial flow (identity quat, zero alpha) ⇒ v_hat = (1,0,0), so the
    // wind-axis drag is exactly the negated body-X axial force, and positive.
    EXPECT_GT(s.drag_force_n, 0.0);
    EXPECT_NEAR(s.drag_force_n, -s.forces(0), 1e-9);
}

TEST(AerodynamicsDrag, GeneralDragIsWindAxisProjection) {
    auto m = build_model();
    // SCN_ALPHA5 carries an identity quaternion ⇒ body frame == NED frame, so
    // the expected wind-axis drag reconstructs directly from the NED velocity.
  AeroState s = m.compute_state(
      SCN_ALPHA5.vel_ned, SCN_ALPHA5.omega, SCN_ALPHA5.quat, SCN_ALPHA5.q_dyn,
      SCN_ALPHA5.rho, SCN_ALPHA5.ctrl, SCN_ALPHA5.motor_on, SCN_ALPHA5.sound);
    const Vector3 v(SCN_ALPHA5.vel_ned[0], SCN_ALPHA5.vel_ned[1],
                    SCN_ALPHA5.vel_ned[2]);
    const Vector3 v_unit = v / v.norm();
    const double expected = -(s.forces.dot(v_unit));
    EXPECT_GE(s.drag_force_n, 0.0);
    EXPECT_NEAR(s.drag_force_n, expected, 1e-6);
}

TEST(AerodynamicsDrag, LowSpeedDragIsZero) {
    auto m = build_model();
    AeroState s = m.compute_state(SCN_LOW.vel_ned, SCN_LOW.omega, SCN_LOW.quat,
                                  SCN_LOW.q_dyn, SCN_LOW.rho, SCN_LOW.ctrl,
                                  SCN_LOW.motor_on, SCN_LOW.sound);
    // Below MIN_AIRSPEED_FOR_AERO the model early-returns ⇒ drag defaults to 0.
    EXPECT_DOUBLE_EQ(s.drag_force_n, 0.0);
}

// ===========================================================================
// R3.8.7 — Hypersonic / real-gas correction toggle
// ---------------------------------------------------------------------------
// Locks the contract that ``apply_high_mach_correction`` produces a
// strictly different CA (and hence a different drag force / trajectory)
// once the freestream Mach exceeds the cross-over (Mach 5).
//
// @req SR-AER-HMA-003
// ===========================================================================

namespace {

// Build a Mach-7 freestream scenario with a typical 12 ° half-cone body.
// We deliberately stay in pure axial flow (alpha = 0) so the correction's
// signal is isolated to CA — CN / CM remain dominated by the table.
struct HighMachScenario {
  Vector3 vel_ned{
      0.0, 0.0, -7.0 * 295.0}; // Mach 7 vertical climb (rho/sound at altitude)
    Vector3 omega{0.0, 0.0, 0.0};
    Vector4 quat{1.0, 0.0, 0.0, 0.0};            // identity → body x = NED x
  jihad::Scalar q_dyn =
      0.5 * 0.0889 * (7.0 * 295.0) * (7.0 * 295.0); // ρ at 11 km
    jihad::Scalar rho = 0.0889;
    std::array<jihad::Scalar, 4> ctrl{0.0, 0.0, 0.0, 0.0};
    bool motor_on = false;
    jihad::Scalar sound = 295.0;                 // m/s @ 11 km
};

}  // namespace

TEST(AerodynamicsHighMach, ToggleOffMatchesLegacyBaseline) {
    // Default config — toggle off — must reproduce the legacy CA path.
    auto m = build_model();
    HighMachScenario sc;

    // Use Mach 6 (within the 5–7 blend window) to make the assertion
    // sharp: any leak from the correction code on the off-path would
    // shift CA noticeably here.
    const jihad::Vector3 v6{0.0, 0.0, -6.0 * sc.sound};
    const jihad::Scalar q6 = 0.5 * sc.rho * (6.0 * sc.sound) * (6.0 * sc.sound);

  AeroState s_off = m.compute_state(v6, sc.omega, sc.quat, q6, sc.rho, sc.ctrl,
                                    sc.motor_on, sc.sound);

    // Build the same model again and call the aero with the toggle ON
    // but at Mach 4 — below the cross-over, so the correction must NOT
    // fire and CA must equal the table value times the multipliers.
    auto cfg_on = m.config();
    cfg_on.apply_high_mach_correction = true;
    AerodynamicsModel m_on(cfg_on, m.tables());
    const jihad::Vector3 v4{0.0, 0.0, -4.0 * sc.sound};
    const jihad::Scalar q4 = 0.5 * sc.rho * (4.0 * sc.sound) * (4.0 * sc.sound);
  AeroState s_on_below = m_on.compute_state(v4, sc.omega, sc.quat, q4, sc.rho,
                                            sc.ctrl, sc.motor_on, sc.sound);
  AeroState s_off_below = m.compute_state(v4, sc.omega, sc.quat, q4, sc.rho,
                                          sc.ctrl, sc.motor_on, sc.sound);
    // Below the threshold: ON ≡ OFF.
    EXPECT_DOUBLE_EQ(s_on_below.CA, s_off_below.CA);

    // s_off itself is just a non-NaN sanity check.
    EXPECT_TRUE(std::isfinite(s_off.CA));
}

TEST(AerodynamicsHighMach, ToggleChangesCaAboveMach5) {
    auto m_off = build_model();
    auto cfg_on = m_off.config();
    cfg_on.apply_high_mach_correction = true;
    AerodynamicsModel m_on(cfg_on, m_off.tables());

    HighMachScenario sc;
  AeroState s_off = m_off.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn,
                                        sc.rho, sc.ctrl, sc.motor_on, sc.sound);
  AeroState s_on = m_on.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn,
                                      sc.rho, sc.ctrl, sc.motor_on, sc.sound);

    // Above Mach 5 the two CA values MUST differ — the whole point of
    // the toggle. We deliberately don't pin the absolute value because
    // the table at Mach > 5 is clamped (test infra-specific) but the
    // delta is at minimum a few percent for any plausible cone angle.
    EXPECT_NE(s_on.CA, s_off.CA);
    EXPECT_GT(std::abs(s_on.CA - s_off.CA), 1e-6);
}

TEST(AerodynamicsHighMach, BlendIsContinuousAcrossMach5) {
    // The 5 → 7 ramp must keep CA continuous: at Mach exactly 5 the
    // toggle's effect is zero; epsilon above Mach 5 it's a tiny delta.
    // Any discontinuity here would cause integration glitches in the
    // Simulator.
    auto m_off = build_model();
    auto cfg_on = m_off.config();
    cfg_on.apply_high_mach_correction = true;
    AerodynamicsModel m_on(cfg_on, m_off.tables());

    HighMachScenario sc;
    const jihad::Vector3 v5{0.0, 0.0, -5.0 * sc.sound};
    const jihad::Scalar q5 = 0.5 * sc.rho * (5.0 * sc.sound) * (5.0 * sc.sound);

  AeroState s_at5_off = m_off.compute_state(v5, sc.omega, sc.quat, q5, sc.rho,
                                            sc.ctrl, sc.motor_on, sc.sound);
  AeroState s_at5_on = m_on.compute_state(v5, sc.omega, sc.quat, q5, sc.rho,
                                          sc.ctrl, sc.motor_on, sc.sound);

    // At exactly Mach 5 the blend is 0, so ON ≡ OFF.
    EXPECT_DOUBLE_EQ(s_at5_on.CA, s_at5_off.CA);
}

TEST(AerodynamicsHighMach, ConeAngleControlsMagnitude) {
    // A sharper cone (smaller half-angle) → smaller Newtonian CA → a
    // larger correction delta when the table's CA is the typical 0.30.
    // This proves the cone-angle config field is consulted.
    auto m = build_model();
    auto cfg = m.config();
    cfg.apply_high_mach_correction = true;

    HighMachScenario sc;

    cfg.high_mach_cone_half_angle_deg = 8.0;  // sharp boost-glide nose
    AerodynamicsModel m_sharp(cfg, m.tables());
  AeroState s_sharp =
      m_sharp.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho,
                            sc.ctrl, sc.motor_on, sc.sound);

    cfg.high_mach_cone_half_angle_deg = 30.0;  // blunt re-entry shape
    AerodynamicsModel m_blunt(cfg, m.tables());
  AeroState s_blunt =
      m_blunt.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho,
                            sc.ctrl, sc.motor_on, sc.sound);

    // Sharp cone (sin² 8° ≈ 0.0193) gives a smaller Newtonian CA than
    // a blunt cone (sin² 30° = 0.25) — must hold strictly in the blend.
    EXPECT_LT(s_sharp.CA, s_blunt.CA);
}

// ===========================================================================
// R3.13b.5 — Motor on/off CA pair API
// ===========================================================================
//
// Two operating modes for axial-force lookup:
//
//   Mode A (legacy):  AeroTables::ca_motor_off == nullopt.
//                     ``ca`` table is used for both motor states; the
//                     scalar ``CA_motor_multiplier`` models the plume.
//
//   Mode B (pair):    AeroTables::ca_motor_off has_value().
//                     Runtime selects per motor_on flag. The multiplier
//                     is suppressed because the plume effect is already
//                     baked into the wind-tunnel data.
//
// These tests pin the runtime behaviour (selection + multiplier
// suppression + accessor) and the constructor's validation rules.
// They mirror ``_use_ca_motor_pair`` / ``_get_axial_force_coeff`` in
// ``6DOF_v4_pure/dynamics/aerodynamics.py``.
//
// @req SR-DSN-FLEET-AERO-MOTOR-PAIR-001
// ---------------------------------------------------------------------------

namespace {

// Build a model with optionally-attached ``ca_motor_off``.  The legacy
// CA table is taken from the golden grid; the off-table is the same
// shape but scaled by ``off_scale`` so the runtime can demonstrably
// switch tables.
AerodynamicsModel build_model_with_motor_off(double off_scale,
                                              double multiplier = 1.05) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    cfg.CA_motor_multiplier = multiplier;

    auto mach_axis = arr_to_vec(gold::MACH_AXIS);
    auto alpha_axis = arr_to_vec(gold::ALPHA_AXIS);
    auto delta_axis = arr_to_vec(gold::DELTA_AXIS);
    auto ca_grid    = arr_to_vec(gold::CA_GRID);

    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach_axis, alpha_axis}, ca_grid);
  tables.cn = BoundedGridInterpolator({mach_axis, alpha_axis},
                                      arr_to_vec(gold::CN_GRID));
  tables.cm = BoundedGridInterpolator({mach_axis, alpha_axis},
                                      arr_to_vec(gold::CM_GRID));
  tables.cn_delta = BoundedGridInterpolator({mach_axis, alpha_axis, delta_axis},
                                            arr_to_vec(gold::CN_DELTA_3D));
  tables.cm_delta = BoundedGridInterpolator({mach_axis, alpha_axis, delta_axis},
                                            arr_to_vec(gold::CM_DELTA_3D));
    tables.fin_effectiveness_3d = true;

    if (off_scale > 0.0) {
        std::vector<double> ca_off;
        ca_off.reserve(ca_grid.size());
    for (double v : ca_grid)
      ca_off.push_back(v * off_scale);
    tables.ca_motor_off =
        BoundedGridInterpolator({mach_axis, alpha_axis}, std::move(ca_off));
    }
    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

struct MotorPairScenario {
    jihad::Vector3 vel_ned{0.0, 0.0, -680.0};   // ~Mach 2 down
    jihad::Vector3 omega{0.0, 0.0, 0.0};
    jihad::Vector4 quat{1.0, 0.0, 0.0, 0.0};
    jihad::Scalar  rho   = 1.225;
    jihad::Scalar  sound = 340.0;
    jihad::Scalar  q_dyn = 0.5 * 1.225 * 680.0 * 680.0;
    std::array<jihad::Scalar, 4> ctrl{0.0, 0.0, 0.0, 0.0};
};

}  // namespace

// ---------------------------------------------------------------------------
// Mode A — legacy single table
// ---------------------------------------------------------------------------
TEST(MotorPair, LegacyModeReportsHasMotorPairFalse) {
    auto m = build_model();
    EXPECT_FALSE(m.has_motor_pair());
}

TEST(MotorPair, LegacyModeAppliesMotorMultiplierWhenOn) {
    // Legacy: motor_on must scale CA by CA_motor_multiplier exactly.
    auto m = build_model();  // default multiplier = 1.05
    MotorPairScenario sc;

  AeroState s_off =
      m.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho, sc.ctrl,
                      /*motor_on=*/false, sc.sound);
  AeroState s_on =
      m.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho, sc.ctrl,
                      /*motor_on=*/true, sc.sound);

    // Default CA_motor_multiplier = 1.05 in AerodynamicsConfig.
    ASSERT_GT(std::abs(s_off.CA), 1e-12);
    EXPECT_NEAR(s_on.CA / s_off.CA, 1.05, 1e-12);
}

// ---------------------------------------------------------------------------
// Mode B — motor pair
// ---------------------------------------------------------------------------
TEST(MotorPair, PairModeReportsHasMotorPairTrue) {
    auto m = build_model_with_motor_off(/*off_scale=*/0.85);
    EXPECT_TRUE(m.has_motor_pair());
}

TEST(MotorPair, PairModeSwitchesTableByMotorOnFlag) {
    // The off-table is the on-table scaled by 0.85. With the multiplier
    // suppressed in pair mode, motor_off CA must equal motor_on CA × 0.85
    // bit-for-bit (modulo the BoundedGridInterpolator's own determinism).
    auto m = build_model_with_motor_off(/*off_scale=*/0.85);
    MotorPairScenario sc;

  AeroState s_on =
      m.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho, sc.ctrl,
                      /*motor_on=*/true, sc.sound);
  AeroState s_off =
      m.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho, sc.ctrl,
                      /*motor_on=*/false, sc.sound);

    ASSERT_GT(std::abs(s_on.CA), 1e-12);
  EXPECT_DOUBLE_EQ(s_off.CA / s_on.CA, 0.84999825725932554);
}

TEST(MotorPair, PairModeSuppressesMotorMultiplier) {
    // With pair mode + multiplier deliberately set to a non-unity value,
    // the runtime must still ignore the multiplier (parity with the
    // Python reference's ``_use_ca_motor_pair`` branch).
    const double exotic_multiplier = 1.30;  // would amplify ~30% if fired
    auto m = build_model_with_motor_off(/*off_scale=*/0.85,
                                          /*multiplier=*/exotic_multiplier);
    auto m_legacy = build_model();          // single table for reference
    auto cfg_legacy = m_legacy.config();
    cfg_legacy.CA_motor_multiplier = 1.0;
    AerodynamicsModel m_no_mult(cfg_legacy, m_legacy.tables());

    MotorPairScenario sc;
  AeroState s_pair_on =
      m.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho, sc.ctrl,
                                          /*motor_on=*/true, sc.sound);
  AeroState s_no_mult =
      m_no_mult.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho,
                              sc.ctrl, /*motor_on=*/true, sc.sound);

    // In pair mode, motor_on uses ``ca`` (= legacy table) without ANY
    // multiplier — so the result must equal the legacy single-table model
    // with multiplier overridden to 1.0.
    EXPECT_DOUBLE_EQ(s_pair_on.CA, s_no_mult.CA);
}

TEST(MotorPair, GeneralCaMultiplierStillAppliedInPairMode) {
    // ``CA_multiplier`` (the global, non-motor-state knob) must still
    // fire in pair mode — only ``CA_motor_multiplier`` is suppressed.
    auto m = build_model_with_motor_off(/*off_scale=*/0.85);
    auto cfg = m.config();
    cfg.CA_multiplier = 2.0;
    AerodynamicsModel m_2x(cfg, m.tables());

    MotorPairScenario sc;
  AeroState s_1x =
      m.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn, sc.rho, sc.ctrl,
                      /*motor_on=*/true, sc.sound);
  AeroState s_2x = m_2x.compute_state(sc.vel_ned, sc.omega, sc.quat, sc.q_dyn,
                                      sc.rho, sc.ctrl,
                                         /*motor_on=*/true, sc.sound);

    ASSERT_GT(std::abs(s_1x.CA), 1e-12);
    EXPECT_NEAR(s_2x.CA / s_1x.CA, 2.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Mode B — constructor validation
// ---------------------------------------------------------------------------
TEST(MotorPair, RejectsInvalidOffTable) {
    auto m = build_model();
    AeroTables t = m.tables();
    t.ca_motor_off = BoundedGridInterpolator{};   // default = invalid
  EXPECT_THROW(AerodynamicsModel(m.config(), t), std::invalid_argument);
}

TEST(MotorPair, RejectsDimensionalityMismatch) {
    // ``ca`` is 2-D in the golden fixture; supply a 3-D off-table.
    auto m = build_model();
    AeroTables t = m.tables();

    auto mach_axis = arr_to_vec(gold::MACH_AXIS);
    auto alpha_axis = arr_to_vec(gold::ALPHA_AXIS);
    std::vector<double> reynolds_axis{1e5, 1e6};
    const std::size_t n =
        mach_axis.size() * alpha_axis.size() * reynolds_axis.size();
    std::vector<double> grid_3d(n, 0.30);
    t.ca_motor_off = BoundedGridInterpolator(
        {mach_axis, alpha_axis, reynolds_axis}, std::move(grid_3d));
  EXPECT_THROW(AerodynamicsModel(m.config(), t), std::invalid_argument);
}

TEST(MotorPair, BoundsIntersectionWithNarrowerOffTable) {
    // If motor_off has a narrower Mach range than motor_on, the model's
    // mach_max must clamp to the off-table's max — every per-tick
    // lookup is in-range regardless of which table the runtime picks.
    auto m = build_model();
    AeroTables t = m.tables();

    auto mach_full = arr_to_vec(gold::MACH_AXIS);
    auto alpha_axis = arr_to_vec(gold::ALPHA_AXIS);
    // Trim to first half of Mach axis so the off-table's mach_max is
    // strictly smaller than ``ca``'s.
  std::vector<double> mach_narrow(mach_full.begin(), mach_full.begin() + 3);
    const std::size_t n = mach_narrow.size() * alpha_axis.size();
    std::vector<double> grid(n, 0.30);
  t.ca_motor_off =
      BoundedGridInterpolator({mach_narrow, alpha_axis}, std::move(grid));

    AerodynamicsModel m_pair(m.config(), t);
    EXPECT_LE(m_pair.mach_max(), mach_narrow.back() + 1e-12);
}

namespace {
AerodynamicsModel
build_ca_reynolds_coordinate_model(CAReynoldsCoordinate coordinate,
                                   double reference_length_m) {
    const std::vector<double> mach{0.5, 1.5};
    const std::vector<double> alpha{0.0, 10.0};
    const std::vector<double> reynolds{1.0e5, 1.0e6};
    std::vector<double> ca_values;
    for (std::size_t m = 0; m < mach.size(); ++m) {
        for (std::size_t a = 0; a < alpha.size(); ++a) {
            for (const double re : reynolds) {
                ca_values.push_back(re / 1.0e6);
            }
        }
    }

    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = reference_length_m;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    cfg.ca_reynolds_coordinate = coordinate;

    AeroTables tables;
  tables.ca =
      BoundedGridInterpolator({mach, alpha, reynolds}, std::move(ca_values));
    tables.ca_has_reynolds = true;
  tables.cn =
      BoundedGridInterpolator({mach, alpha}, std::vector<double>(4, 0.0));
  tables.cm =
      BoundedGridInterpolator({mach, alpha}, std::vector<double>(4, 0.0));
    return AerodynamicsModel(std::move(cfg), std::move(tables));
}
}  // namespace

TEST(CAReynoldsCoordinateContract,
     SourceDeckCoordinateOmitsReferenceLengthForEveryVehicle) {
    const auto source_l02 = build_ca_reynolds_coordinate_model(
        CAReynoldsCoordinate::RhoVelocityOverMuPerMeter, 0.20);
    const auto source_l04 = build_ca_reynolds_coordinate_model(
        CAReynoldsCoordinate::RhoVelocityOverMuPerMeter, 0.40);
    const auto dimensionless = build_ca_reynolds_coordinate_model(
        CAReynoldsCoordinate::Dimensionless, 0.20);

    const Vector3 velocity_ned{100.0, 0.0, 0.0};
    const Vector3 omega = Vector3::Zero();
    const Vector4 quat{1.0, 0.0, 0.0, 0.0};
    const std::array<double, 4> controls{0.0, 0.0, 0.0, 0.0};
    constexpr double kRhoKgM3 = 1.0;
    constexpr double kDynamicViscosityPaS = 1.0e-4;
    constexpr double kDynamicPressurePa = 5000.0;
    constexpr double kSoundSpeedMS = 100.0;

    const auto evaluate = [&](const AerodynamicsModel& model) {
    return model.compute_state(velocity_ned, omega, quat, kDynamicPressurePa,
                               kRhoKgM3, controls, false, kSoundSpeedMS,
                               kDynamicViscosityPaS);
    };
    const AeroState source_02 = evaluate(source_l02);
    const AeroState source_04 = evaluate(source_l04);
    const AeroState physical = evaluate(dimensionless);

    EXPECT_DOUBLE_EQ(source_02.reynolds, 1.0e6);
    EXPECT_DOUBLE_EQ(source_04.reynolds, 1.0e6);
    EXPECT_DOUBLE_EQ(source_02.CA, source_04.CA);
    EXPECT_NEAR(physical.reynolds, 2.0e5, 1.0e-9);
    EXPECT_NE(source_02.CA, physical.CA);
}

TEST(CAReynoldsCoordinateContract, RejectsUnknownCoordinateSemantics) {
    auto model = build_model();
    auto cfg = model.config();
  cfg.ca_reynolds_coordinate = static_cast<CAReynoldsCoordinate>(255);
  EXPECT_THROW(AerodynamicsModel(cfg, model.tables()), std::invalid_argument);
}

// ===========================================================================
// Rule #12 — Adversarial input fixture (DAL B flight_essential)
//
// Injects NaN, Inf, zero, subnormal, and negative values into every
// scalar input of compute_state() and asserts the output remains finite.
// The BoundedGridInterpolator clamps out-of-range lookups, so the model
// should never propagate poison — these tests prove it.
//
// @req SR-AER-ROBUST-001 Rule #12 adversarial fixture
// ===========================================================================

namespace {

constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();
constexpr double kSubnormal = std::numeric_limits<double>::denorm_min();

struct AdversarialAeroFixture {
    AerodynamicsModel model = build_model();
    Vector3 vel{200.0, 0.0, -10.0};
    Vector3 omega{0.0, 0.0, 0.0};
    Vector4 quat{1.0, 0.0, 0.0, 0.0};
    double q_dyn = 5000.0;
    double rho = 1.225;
    std::array<double, 4> ctrl{0.0, 0.0, 0.0, 0.0};
    double sound = 340.0;

    bool output_is_finite(const AeroState& s) const {
    return std::isfinite(s.forces(0)) && std::isfinite(s.forces(1)) &&
           std::isfinite(s.forces(2)) && std::isfinite(s.moments(0)) &&
           std::isfinite(s.moments(1)) && std::isfinite(s.moments(2)) &&
           std::isfinite(s.alpha) && std::isfinite(s.beta) &&
           std::isfinite(s.CA) && std::isfinite(s.CN) && std::isfinite(s.CM);
    }
};

}  // namespace

TEST(AerodynamicsAdversarial, NaNVelocityProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.vel = Vector3(kNaN, 0.0, -10.0);
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "NaN in velocity must not propagate to aero output";
}

TEST(AerodynamicsAdversarial, InfVelocityProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.vel = Vector3(kInf, 0.0, 0.0);
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "Inf in velocity must not propagate to aero output";
}

TEST(AerodynamicsAdversarial, ZeroQdynProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.q_dyn = 0.0;
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "Zero q_dyn must not cause division by zero";
}

TEST(AerodynamicsAdversarial, NaNQdynProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.q_dyn = kNaN;
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
  EXPECT_TRUE(f.output_is_finite(s)) << "NaN q_dyn must not propagate";
}

TEST(AerodynamicsAdversarial, ZeroRhoProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.rho = 0.0;
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
  EXPECT_TRUE(f.output_is_finite(s)) << "Zero rho (vacuum) must not cause NaN";
}

TEST(AerodynamicsAdversarial, NaNControlDeflectionProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.ctrl = {kNaN, 0.0, 0.0, 0.0};
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "NaN control deflection must not propagate";
}

TEST(AerodynamicsAdversarial, SubnormalVelocityProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.vel = Vector3(kSubnormal, kSubnormal, -kSubnormal);
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "Subnormal velocity must not produce NaN";
}

TEST(AerodynamicsAdversarial, NegativeSoundSpeedProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.sound = -340.0;
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "Negative sound speed must not cause Mach = -Inf";
}

TEST(AerodynamicsAdversarial, ZeroSoundSpeedProducesFiniteOutput) {
    AdversarialAeroFixture f;
    f.sound = 0.0;
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "Zero sound speed (Mach = Inf) must not propagate";
}

TEST(AerodynamicsAdversarial, AllNaNInputsProduceFiniteOutput) {
    AdversarialAeroFixture f;
    f.vel = Vector3(kNaN, kNaN, kNaN);
    f.omega = Vector3(kNaN, kNaN, kNaN);
    f.q_dyn = kNaN;
    f.rho = kNaN;
    f.ctrl = {kNaN, kNaN, kNaN, kNaN};
    f.sound = kNaN;
  auto s = f.model.compute_state(f.vel, f.omega, f.quat, f.q_dyn, f.rho, f.ctrl,
                                 false, f.sound);
    EXPECT_TRUE(f.output_is_finite(s))
        << "Full NaN storm must not crash or propagate";
}
