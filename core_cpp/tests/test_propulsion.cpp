// SPDX-License-Identifier: Apache-2.0
// test_propulsion.cpp — GoogleTest unit tests for PropulsionModel.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

#include "golden_propulsion.hpp"
#include "jihad/dynamics/propulsion.hpp"

using jihad::dynamics::MotorOnMode;
using jihad::dynamics::PropulsionConfig;
using jihad::dynamics::PropulsionModel;
using jihad::dynamics::ThrustResult;
namespace gold = jihad::test::golden::propulsion;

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

#define EXPECT_NEAR_ULP(actual, expected, max_ulp)                         \
    do {                                                                   \
        double a_val = (actual);                                           \
        double e_val = bits_to_double(expected);                           \
        uint64_t d = ulp_distance(a_val, e_val);                           \
        EXPECT_LE(d, static_cast<uint64_t>(max_ulp))                       \
            << "actual=" << a_val << "  expected=" << e_val                \
            << "  ulp=" << d;                                              \
    } while (0)

template <typename ArrT>
static std::vector<double> arr_to_vec(const ArrT& bits_arr) {
    std::vector<double> v;
    v.reserve(bits_arr.size());
    for (auto b : bits_arr) v.push_back(bits_to_double(b));
    return v;
}

// ===========================================================================
// Builders
// ===========================================================================
static PropulsionModel build_basic() {
    PropulsionConfig cfg;
    cfg.propellant_mass = 8.0;
    return PropulsionModel(arr_to_vec(gold::TIME), arr_to_vec(gold::THRUST),
                           std::nullopt, cfg);
}

static PropulsionModel build_alt() {
    PropulsionConfig cfg;
    cfg.propellant_mass = 8.0;
    cfg.nozzle_exit_area = 0.005;
    cfg.reference_pressure = 101325.0;
    cfg.altitude_correction_enabled = true;
    return PropulsionModel(arr_to_vec(gold::TIME), arr_to_vec(gold::THRUST),
                           std::nullopt, cfg);
}

static PropulsionModel build_scaled() {
    PropulsionConfig cfg;
    cfg.propellant_mass = 8.0;
    cfg.thrust_scale = 1.5;
    return PropulsionModel(arr_to_vec(gold::TIME), arr_to_vec(gold::THRUST),
                           std::nullopt, cfg);
}

static PropulsionModel build_unpowered() {
    PropulsionConfig cfg;
    cfg.unpowered = true;
    cfg.propellant_mass = 0.0;
    return PropulsionModel::make_unpowered(cfg);
}

// ===========================================================================
// Pure helper tests
// ===========================================================================
TEST(Propulsion, Trapezoidal_Constant) {
    std::vector<double> xs = {0.0, 1.0, 2.0, 3.0};
    std::vector<double> ys = {5.0, 5.0, 5.0, 5.0};
    EXPECT_DOUBLE_EQ(PropulsionModel::trapezoidal_integral(xs, ys), 15.0);
}

TEST(Propulsion, Trapezoidal_Triangle) {
    std::vector<double> xs = {0.0, 1.0, 2.0};
    std::vector<double> ys = {0.0, 1.0, 0.0};
    EXPECT_DOUBLE_EQ(PropulsionModel::trapezoidal_integral(xs, ys), 1.0);
}

TEST(Propulsion, FindBurnTime_BasicShape) {
    // Triangle peaks at t=1, returns to zero at t=2.  10% of max = 0.1.
    // Last sample > 0.1 occurs at t=1.5 (value=0.5) since at t=2 value=0.
    std::vector<double> xs = {0.0, 0.5, 1.0, 1.5, 2.0};
    std::vector<double> ys = {0.0, 0.5, 1.0, 0.5, 0.0};
    const double bt = PropulsionModel::find_burn_time(xs, ys);
    // Linear interp from (1.5, 0.5) -> (2.0, 0.0) at threshold 0.1 → t ≈ 1.9.
    EXPECT_NEAR(bt, 1.9, 1e-12);
}

TEST(Propulsion, FindBurnTime_AllZero) {
    std::vector<double> xs = {0.0, 1.0, 2.0};
    std::vector<double> ys = {0.0, 0.0, 0.0};
    EXPECT_DOUBLE_EQ(PropulsionModel::find_burn_time(xs, ys), 0.0);
}

TEST(Propulsion, NominalDepletionBoundaryOwnsExactAndRoundedEndpoint) {
    auto model = build_basic();
    const double boundary_s = model.depletion_time();
    const double tolerance_s =
        jihad::dynamics::event_time_tolerance_s(boundary_s, boundary_s);
    const double rounded_endpoint_s = boundary_s - 4.08e-13;

    EXPECT_FALSE(model.nominal_depletion_boundary_crossed(
        boundary_s - 0.01, boundary_s - 2.0 * tolerance_s));
    EXPECT_TRUE(model.nominal_depletion_boundary_crossed(
        boundary_s - 0.01, rounded_endpoint_s));
    EXPECT_TRUE(model.nominal_depletion_boundary_crossed(
        boundary_s - 0.01, boundary_s));
    EXPECT_TRUE(model.nominal_depletion_boundary_crossed(
        boundary_s - 0.01, boundary_s + 0.01));
    EXPECT_FALSE(model.nominal_depletion_boundary_crossed(
        boundary_s, boundary_s + 0.01));

    model.set_burn_terminator_s(boundary_s - 0.5);
    EXPECT_FALSE(model.nominal_depletion_boundary_crossed(
        boundary_s - 0.01, boundary_s + 0.01));
}

TEST(Propulsion, PrescribedRemainingMassIsExactAndFaultAware) {
    PropulsionConfig cfg;
    cfg.propellant_mass = 0.008;
    PropulsionModel model(
        {0.0, 0.001, 0.002, 0.003, 0.004, 0.005, 0.006},
        {100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 0.0},
        std::vector<double>{0.0, 2.0, 1.0, 3.0, 0.5, 1.5, 0.0},
        cfg);

    const auto at_start = model.prescribed_propellant_remaining_kg(0.0);
    const auto inside_segment =
        model.prescribed_propellant_remaining_kg(0.005);
    const auto at_depletion =
        model.prescribed_propellant_remaining_kg(0.006);
    ASSERT_TRUE(at_start.has_value());
    ASSERT_TRUE(inside_segment.has_value());
    ASSERT_TRUE(at_depletion.has_value());
    EXPECT_DOUBLE_EQ(*at_start, 0.008);
    EXPECT_NEAR(*inside_segment, 0.00075, 1e-15);
    EXPECT_DOUBLE_EQ(*at_depletion, 0.0);

    model.set_thrust_scale_override(0.0, 0.0, 0.5);
    EXPECT_FALSE(model.prescribed_propellant_remaining_kg(0.005).has_value())
        << "a runtime mass-flow modifier must use dynamic accounting";
}

TEST(Propulsion, LinearInterp_OutOfBoundsZero) {
    std::vector<double> xs = {0.0, 1.0, 2.0};
    std::vector<double> ys = {10.0, 20.0, 30.0};
    EXPECT_DOUBLE_EQ(PropulsionModel::linear_interp(xs, ys, -5.0), 0.0);
    EXPECT_DOUBLE_EQ(PropulsionModel::linear_interp(xs, ys, 10.0), 0.0);
    EXPECT_DOUBLE_EQ(PropulsionModel::linear_interp(xs, ys, 0.5), 15.0);
}

// ===========================================================================
// Construction / validation
// ===========================================================================
TEST(Propulsion, Rejects_TooShortArrays) {
    PropulsionConfig cfg;
    EXPECT_THROW(PropulsionModel({0.0}, {0.0}, std::nullopt, cfg),
                 std::invalid_argument);
}

TEST(Propulsion, Rejects_LengthMismatch) {
    PropulsionConfig cfg;
    EXPECT_THROW(PropulsionModel({0.0, 1.0, 2.0}, {0.0, 1.0}, std::nullopt, cfg),
                 std::invalid_argument);
}

TEST(Propulsion, Rejects_NonIncreasingTime) {
    PropulsionConfig cfg;
    EXPECT_THROW(
        PropulsionModel({0.0, 1.0, 0.5}, {0.0, 1.0, 1.0}, std::nullopt, cfg),
        std::invalid_argument);
}

TEST(Propulsion, Rejects_NegativeBurnTimeScale) {
    PropulsionConfig cfg;
    cfg.burn_time_scale = -1.0;
    EXPECT_THROW(
        PropulsionModel({0.0, 1.0}, {0.0, 1.0}, std::nullopt, cfg),
        std::invalid_argument);
}

TEST(Propulsion, RejectsMalformedOrNonFiniteMassFlow) {
    PropulsionConfig cfg;
    cfg.propellant_mass = 4.0;
    EXPECT_THROW(
        PropulsionModel({0.0, 1.0}, {1.0, 0.0},
                        std::vector<double>{1.0}, cfg),
        std::invalid_argument);
    EXPECT_THROW(
        PropulsionModel(
            {0.0, 1.0}, {1.0, 0.0},
            std::vector<double>{1.0,
                                std::numeric_limits<double>::quiet_NaN()},
            cfg),
        std::invalid_argument);
    EXPECT_THROW(
        PropulsionModel({0.0, 1.0}, {1.0, 0.0},
                        std::vector<double>{1.0, -0.1}, cfg),
        std::invalid_argument);
}

TEST(Propulsion, RejectsNonFiniteCurveOrConfiguration) {
    PropulsionConfig cfg;
    cfg.propellant_mass = 4.0;
    EXPECT_THROW(
        PropulsionModel(
            {0.0, std::numeric_limits<double>::infinity()}, {1.0, 0.0},
            std::nullopt, cfg),
        std::invalid_argument);

    cfg.propellant_mass = std::numeric_limits<double>::quiet_NaN();
    EXPECT_THROW(
        PropulsionModel({0.0, 1.0}, {1.0, 0.0}, std::nullopt, cfg),
        std::invalid_argument);
}

TEST(Propulsion, Unpowered_HasZeroDiagnostics) {
    auto m = build_unpowered();
    EXPECT_TRUE(m.unpowered());
    EXPECT_DOUBLE_EQ(m.total_impulse(), 0.0);
    EXPECT_DOUBLE_EQ(m.burn_time(), 0.0);
    EXPECT_DOUBLE_EQ(m.average_thrust(), 0.0);
    EXPECT_FALSE(m.altitude_correction_enabled());
}

TEST(Propulsion, RemainingMassUsesCumulativeGeneratedMassFlow) {
    PropulsionConfig cfg;
    cfg.propellant_mass = 4.0;
    PropulsionModel model({0.0, 1.0, 2.0}, {0.0, 2.0, 0.0},
                          std::nullopt, cfg);

    // At t=0.5 the triangular thrust curve has delivered 1/8 of its
    // total impulse, hence 0.5 kg (not 1.0 kg from a linear-time model).
    EXPECT_DOUBLE_EQ(model.propellant_mass_remaining(0.0), 4.0);
    EXPECT_DOUBLE_EQ(model.propellant_mass_remaining(0.5), 3.5);
    EXPECT_DOUBLE_EQ(model.propellant_mass_remaining(2.0), 0.0);
}

TEST(Propulsion, RemainingMassUsesExplicitMassFlowAndEndpointReconciliation) {
    PropulsionConfig cfg;
    cfg.propellant_mass = 4.0;
    PropulsionModel model({0.0, 1.0, 2.0}, {1.0, 1.0, 0.0},
                          std::vector<double>{0.0, 2.0, 0.0}, cfg);

    EXPECT_DOUBLE_EQ(model.propellant_mass_remaining(1.0), 3.0);
    EXPECT_DOUBLE_EQ(model.propellant_mass_remaining(1.5), 2.25);
    EXPECT_DOUBLE_EQ(model.propellant_mass_remaining(2.0), 0.0);
    EXPECT_THROW(
        {
            const auto ignored = model.propellant_mass_remaining(
                std::numeric_limits<double>::quiet_NaN());
            (void)ignored;
        },
        std::invalid_argument);
}

TEST(Propulsion, RemainingMassRetainsResidualForScaledMassFlow) {
    PropulsionConfig cfg;
    cfg.propellant_mass = 4.0;
    cfg.thrust_scale = 0.5;
    PropulsionModel model({0.0, 1.0, 2.0}, {0.0, 2.0, 0.0},
                          std::nullopt, cfg);

    EXPECT_DOUBLE_EQ(model.propellant_mass_remaining(2.0), 2.0);
}

// ===========================================================================
// Parity with golden master
// ===========================================================================
TEST(PropulsionParity, BasicDiagnostics) {
    auto m = build_basic();
    EXPECT_NEAR_ULP(m.total_impulse(), gold::BASIC_TOTAL_IMPULSE, 4);
    EXPECT_NEAR_ULP(m.burn_time(), gold::BASIC_BURN_TIME, 4);
    EXPECT_NEAR_ULP(m.depletion_time(), gold::BASIC_DEPLETION_TIME, 0);
    EXPECT_NEAR_ULP(m.average_thrust(), gold::BASIC_AVG_THRUST, 8);
    EXPECT_NEAR_ULP(m.mass_flow_rate(), gold::BASIC_MASS_FLOW_RATE, 4);
    EXPECT_NEAR_ULP(m.scaled_total_impulse(), gold::BASIC_SCALED_TOTAL_IMPULSE, 0);
    EXPECT_NEAR_ULP(m.scaled_average_thrust(), gold::BASIC_SCALED_AVG_THRUST, 8);
}

TEST(PropulsionParity, BasicThrustAtTimes) {
    auto m = build_basic();
    for (std::size_t i = 0; i < gold::QUERY_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::QUERY_TIMES[i]);
        SCOPED_TRACE("t=" + std::to_string(t));
        ThrustResult r = m.get_thrust(t);
        EXPECT_NEAR_ULP(r.thrust, gold::BASIC_THRUST[i], 4);
        EXPECT_NEAR_ULP(r.thrust_base, gold::BASIC_THRUST_BASE[i], 4);
        EXPECT_NEAR_ULP(r.thrust_pressure_gain, gold::BASIC_PRESSURE_GAIN[i], 0);
        EXPECT_NEAR_ULP(r.mass_flow, gold::BASIC_MASS_FLOW[i], 8);
        EXPECT_NEAR_ULP(r.specific_impulse, gold::BASIC_ISP[i], 8);
        EXPECT_EQ(r.motor_on ? 1.0 : 0.0, bits_to_double(gold::BASIC_MOTOR_ON[i]));
    }
}

TEST(PropulsionParity, AltitudeCorrected) {
    auto m = build_alt();
    EXPECT_NEAR_ULP(m.total_impulse(), gold::ALT_TOTAL_IMPULSE, 4);
    EXPECT_TRUE(m.altitude_correction_enabled());
    for (std::size_t i = 0; i < gold::QUERY_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::QUERY_TIMES[i]);
        const double amb = bits_to_double(gold::ALT_AMBIENT[i]);
        SCOPED_TRACE("t=" + std::to_string(t) + " amb=" + std::to_string(amb));
        ThrustResult r = m.get_thrust(t, amb);
        EXPECT_NEAR_ULP(r.thrust, gold::ALT_THRUST[i], 8);
        EXPECT_NEAR_ULP(r.thrust_base, gold::ALT_THRUST_BASE[i], 4);
        EXPECT_NEAR_ULP(r.thrust_pressure_gain, gold::ALT_PRESSURE_GAIN[i], 4);
        EXPECT_NEAR_ULP(r.mass_flow, gold::ALT_MASS_FLOW[i], 8);
        EXPECT_NEAR_ULP(r.specific_impulse, gold::ALT_ISP[i], 16);
    }
}

TEST(PropulsionParity, Scaled) {
    auto m = build_scaled();
    EXPECT_NEAR_ULP(m.scaled_total_impulse(), gold::SCALED_SCALED_TOTAL_IMPULSE, 4);
    for (std::size_t i = 0; i < gold::QUERY_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::QUERY_TIMES[i]);
        SCOPED_TRACE("t=" + std::to_string(t));
        ThrustResult r = m.get_thrust(t);
        EXPECT_NEAR_ULP(r.thrust, gold::SCALED_THRUST[i], 4);
        EXPECT_NEAR_ULP(r.mass_flow, gold::SCALED_MASS_FLOW[i], 8);
    }
}

TEST(PropulsionParity, Unpowered) {
    auto m = build_unpowered();
    EXPECT_DOUBLE_EQ(m.total_impulse(), 0.0);
    EXPECT_DOUBLE_EQ(m.burn_time(), 0.0);
    for (std::size_t i = 0; i < gold::QUERY_TIMES.size(); ++i) {
        const double t = bits_to_double(gold::QUERY_TIMES[i]);
        ThrustResult r = m.get_thrust(t);
        EXPECT_DOUBLE_EQ(r.thrust, 0.0);
        EXPECT_DOUBLE_EQ(r.mass_flow, 0.0);
        EXPECT_DOUBLE_EQ(r.specific_impulse, 0.0);
    }
}
