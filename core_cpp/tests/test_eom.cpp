// SPDX-License-Identifier: Apache-2.0
// test_eom.cpp — GoogleTest unit tests for RocketDynamics + EarthModel.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include "golden_eom.hpp"
#include "jihad/dynamics/earth_model.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/mass_properties.hpp"

using jihad::Matrix3;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::EarthModel;
using jihad::dynamics::GravityModel;
using jihad::dynamics::MassPropertiesConfig;
using jihad::dynamics::MassPropertiesModel;
using jihad::dynamics::RocketDynamics;
using jihad::dynamics::RocketDynamicsConfig;
using jihad::dynamics::StagePropertiesConfig;
using jihad::dynamics::StateDerivative;
namespace gold = jihad::test::golden::eom;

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

// ===========================================================================
// Build the same models as generator
// ===========================================================================
static const Vector3 ORIGIN_LLA = []() {
    auto v = arr_to_vec(gold::ORIGIN_LLA);
    return Vector3(v[0], v[1], v[2]);
}();

static RocketDynamicsConfig make_legacy_cfg() {
    RocketDynamicsConfig c;
    c.mass_dry = 80.0;
    c.mass_propellant = 50.0;
    c.Ixx = 5.0;
    c.Iyy = 60.0;
    c.Izz = 60.0;
    c.burn_time = 6.0;
    c.gravity_model = GravityModel::Constant;
    c.origin_lla = ORIGIN_LLA;
    c.use_inertia_derivative = true;
    c.inertia_derivative_max_norm = 0.0;  // 'auto'
    c.inertia_derivative_dt = 1e-3;
    return c;
}

static MassPropertiesModel make_mass_model() {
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
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    return MassPropertiesModel(std::move(cfg));
}

// ===========================================================================
// Earth model
// ===========================================================================
TEST(EarthModel, OriginRoundtrip) {
    EarthModel em(ORIGIN_LLA);
    Vector3 zero_ned = Vector3::Zero();
    Vector3 ecef = em.ned_to_ecef(zero_ned);
    EXPECT_TRUE(ecef.isApprox(em.origin_ecef(), 1e-9));
}

TEST(EarthModel, ConstantGravity) {
    EarthModel em(ORIGIN_LLA);
    Vector3 force = em.compute_gravity(Vector3::Zero(), 100.0,
                                       GravityModel::Constant);
    EXPECT_DOUBLE_EQ(force(0), 0.0);
    EXPECT_DOUBLE_EQ(force(1), 0.0);
    EXPECT_DOUBLE_EQ(force(2), 980.665);
}

TEST(EarthModel, FiringFrameJ2ReproducesExecutedSourceDeckAtLaunch) {
    constexpr double kDegreesToRadians =
        3.141592653589793238462643383279502884 / 180.0;
    const Vector3 source_deck_origin(15.333333 * kDegreesToRadians,
                                     44.183333 * kDegreesToRadians, 2200.0);
    EarthModel em(source_deck_origin);
    const Vector3 accel =
        em.compute_gravity(Vector3::Zero(), 1.0,
                           GravityModel::FiringFrameJ2);

    // Independent executed-source evidence from SUBNAV.CPP::Gacc at the
    // authored launch site. East is zero by axisymmetry; north is nonzero
    // because geodetic down and the geocentric radius are not parallel.
    EXPECT_NEAR(accel(0), 0.008702570607467403, 2e-12);
    EXPECT_NEAR(accel(1), 0.0, 1e-15);
    EXPECT_NEAR(accel(2), 9.808686758234881, 2e-12);
    EXPECT_NEAR(accel.norm(), 9.808690618829175, 2e-12);
}

TEST(EarthModel, FiringFrameProfileReproducesSourceRotationAtLaunch) {
    constexpr double kDegreesToRadians =
        3.141592653589793238462643383279502884 / 180.0;
    const Vector3 source_deck_origin(15.333333 * kDegreesToRadians,
                                     44.183333 * kDegreesToRadians, 2200.0);
    const EarthModel recovered(
        source_deck_origin, GravityModel::FiringFrameJ2);
    const EarthModel operational(source_deck_origin);

    EXPECT_DOUBLE_EQ(recovered.rotation_rate_rad_s(), 7.29211533e-5);
    EXPECT_DOUBLE_EQ(operational.rotation_rate_rad_s(), 7.2921159e-5);
    EXPECT_TRUE(operational.rotating_frame_position_ecef(Vector3::Zero())
                    .isApprox(operational.origin_ecef(), 1e-12));

    const Vector3 recovered_centrifugal_ned =
        recovered.C_ecef_to_ned() *
        recovered.centrifugal_acceleration_ecef(
            recovered.rotating_frame_position_ecef(Vector3::Zero()));
    // Independent SUBMATH/M273N source-deck evaluation at the authored pad:
    // the old Earth figure + old rotation rate produce this exact launch-NED
    // apparent acceleration before propulsion starts.
    EXPECT_NEAR(recovered_centrifugal_ned(0),
                -0.008654245302450141, 2e-15);
    EXPECT_NEAR(recovered_centrifugal_ned(1), 0.0, 2e-15);
    EXPECT_NEAR(recovered_centrifugal_ned(2),
                -0.03156243755971751, 2e-15);
}

TEST(EarthModel, FiringFrameProfileReproducesSourceGeodeticAltitude) {
    constexpr double kDegreesToRadians =
        3.141592653589793238462643383279502884 / 180.0;
    const Vector3 source_deck_origin(15.333333 * kDegreesToRadians,
                                     44.183333 * kDegreesToRadians, 2200.0);
    const EarthModel recovered(
        source_deck_origin, GravityModel::FiringFrameJ2);

    // Independent execution of M273N.CPP rf0 + SUBNAV.CPP MATRIXf2e +
    // SUBSYS.CPP NED_function at the authored launch point.
    EXPECT_NEAR(
        recovered.recovered_firing_frame_geodetic_altitude_m(
            Vector3::Zero(), 67.290166 * kDegreesToRadians),
        2199.998882613145, 2e-9);
}

TEST(EarthModel, InertialHeldVectorRotatesInEarthFixedCoordinates) {
    constexpr double kDegreesToRadians =
        3.141592653589793238462643383279502884 / 180.0;
    const Vector3 source_deck_origin(15.333333 * kDegreesToRadians,
                                     44.183333 * kDegreesToRadians, 2200.0);
    const EarthModel recovered(
        source_deck_origin, GravityModel::FiringFrameJ2);
    const Vector3 boundary_vector_ned(12.0, -3.0, 50.0);
    const double offset_s = 0.01;
    const Vector3 rotated =
        recovered.inertial_held_vector_ned_at_offset(
            boundary_vector_ned, offset_s);
    const Vector3 earth_axis_ned(
        std::cos(source_deck_origin(0)), 0.0,
        -std::sin(source_deck_origin(0)));
    const Vector3 first_order =
        boundary_vector_ned -
        offset_s * recovered.rotation_rate_rad_s() *
            earth_axis_ned.cross(boundary_vector_ned);

    EXPECT_TRUE(rotated.allFinite());
    EXPECT_NEAR((rotated - first_order).norm(), 0.0, 3e-11);
    EXPECT_NEAR(rotated.norm(), boundary_vector_ned.norm(), 1e-13);
}

TEST(EarthModel, ParseModel) {
    EXPECT_EQ(EarthModel::parse_model("constant"), GravityModel::Constant);
    EXPECT_EQ(EarthModel::parse_model("somigliana"), GravityModel::Somigliana);
    EXPECT_EQ(EarthModel::parse_model("j2"), GravityModel::J2);
    EXPECT_EQ(EarthModel::parse_model("firing_frame_j2"),
              GravityModel::FiringFrameJ2);
    EXPECT_EQ(EarthModel::parse_model("j2_j3_j4"), GravityModel::J2J3J4);
    EXPECT_EQ(EarthModel::parse_model("unknown"), GravityModel::Constant);
}

// ===========================================================================
// Quaternion helpers parity
// ===========================================================================
TEST(EOM, QuaternionToRotationMatrix) {
    auto qv = arr_to_vec(gold::QD_Q);
    Vector4 q(qv[0], qv[1], qv[2], qv[3]);
    Matrix3 R = RocketDynamics::quaternion_to_rotation_matrix(q);
    auto Rflat = arr_to_vec(gold::QD_R_FLAT);
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j) {
            EXPECT_NEAR(R(i, j), Rflat[i * 3 + j], 1e-15);
        }
    }
}

TEST(EOM, QuaternionDerivative) {
    auto qv = arr_to_vec(gold::QD_Q);
    auto wv = arr_to_vec(gold::QD_W);
    Vector4 q(qv[0], qv[1], qv[2], qv[3]);
    Vector3 w(wv[0], wv[1], wv[2]);
    Vector4 qdot = RocketDynamics::quaternion_derivative(q, w);
    EXPECT_NEAR_ULP(qdot(0), gold::QDOT[0], 4);
    EXPECT_NEAR_ULP(qdot(1), gold::QDOT[1], 4);
    EXPECT_NEAR_ULP(qdot(2), gold::QDOT[2], 4);
    EXPECT_NEAR_ULP(qdot(3), gold::QDOT[3], 4);
}

TEST(EOM, QuaternionRejectsZero) {
    Vector4 q(0.0, 0.0, 0.0, 0.0);
    EXPECT_THROW(RocketDynamics::quaternion_to_rotation_matrix(q),
                 std::runtime_error);
}

// ===========================================================================
// Construction validation
// ===========================================================================
TEST(EOM, RejectsZeroDryMassWhenNoModel) {
    RocketDynamicsConfig c = make_legacy_cfg();
    c.mass_dry = 0.0;
    EXPECT_THROW({ RocketDynamics rd(c); }, std::invalid_argument);
}

TEST(EOM, AcceptsZeroDryMassWithModel) {
    auto mp = make_mass_model();
    RocketDynamicsConfig c = make_legacy_cfg();
    c.mass_dry = 0.0;  // ignored when mass_model present
    EXPECT_NO_THROW({ RocketDynamics rd(c, &mp); });
}

// ===========================================================================
// Time-driven evaluators (legacy mode)
// ===========================================================================
TEST(EOM, LegacyMass) {
    RocketDynamics rd(make_legacy_cfg());
    EXPECT_DOUBLE_EQ(rd.get_mass(0.0), 130.0);
    EXPECT_DOUBLE_EQ(rd.get_mass(3.0), 130.0 - 25.0);  // half burned
    EXPECT_DOUBLE_EQ(rd.get_mass(10.0), 80.0);
}

TEST(EOM, LegacyInertia) {
    RocketDynamics rd(make_legacy_cfg());
    Matrix3 I = rd.get_inertia_matrix(2.0);
    EXPECT_DOUBLE_EQ(I(0, 0), 5.0);
    EXPECT_DOUBLE_EQ(I(1, 1), 60.0);
    EXPECT_DOUBLE_EQ(I(2, 2), 60.0);
}

TEST(EOM, LegacyMassFlow) {
    RocketDynamics rd(make_legacy_cfg());
    EXPECT_DOUBLE_EQ(rd.get_mass_flow_rate(2.0), 50.0 / 6.0);
    EXPECT_DOUBLE_EQ(rd.get_mass_flow_rate(10.0), 0.0);
}

// ===========================================================================
// İ at mid-burn (mass model)
// ===========================================================================
TEST(EOM, InertiaDerivativeAtMidBurn) {
    auto mp = make_mass_model();
    RocketDynamicsConfig c = make_legacy_cfg();
    RocketDynamics rd(c, &mp);
    Matrix3 I_dot = rd.get_inertia_derivative(2.5);
    auto expected = arr_to_vec(gold::I_DOT_AT_2P5);
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j) {
            EXPECT_NEAR(I_dot(i, j), expected[i * 3 + j], 1e-9)
                << "I_dot(" << i << "," << j << ")";
        }
    }
}

TEST(EOM, UseInertiaDerivativeChangesAngularAcceleration) {
    auto mp = make_mass_model();
    RocketDynamicsConfig enabled_cfg = make_legacy_cfg();
    enabled_cfg.use_inertia_derivative = true;
    RocketDynamicsConfig disabled_cfg = enabled_cfg;
    disabled_cfg.use_inertia_derivative = false;
    RocketDynamics enabled(enabled_cfg, &mp);
    RocketDynamics disabled(disabled_cfg, &mp);

    const Vector3 angular_velocity(0.0, 1.0, 0.0);
    const StateDerivative enabled_derivative = enabled.calculate_derivatives(
        Vector3::Zero(), Vector3::Zero(), Vector4(1.0, 0.0, 0.0, 0.0),
        angular_velocity, Vector3::Zero(), Vector3::Zero(), 100.0, 2.5,
        false, 0.0, 80.0, 0.0);
    const StateDerivative disabled_derivative = disabled.calculate_derivatives(
        Vector3::Zero(), Vector3::Zero(), Vector4(1.0, 0.0, 0.0, 0.0),
        angular_velocity, Vector3::Zero(), Vector3::Zero(), 100.0, 2.5,
        false, 0.0, 80.0, 0.0);

    EXPECT_GT(
        std::abs(
            enabled_derivative(11) - disabled_derivative(11)),
        1e-6);
    EXPECT_DOUBLE_EQ(disabled_derivative(11), 0.0);
}

// ===========================================================================
// Parity with golden master — calculate_derivatives
// ===========================================================================
struct Scn {
    const char* name;
    Vector3 p;
    Vector3 v;
    Vector4 q;
    Vector3 w;
    Vector3 F;
    Vector3 M;
    double t;
};

static const Scn SCN_INIT = {
    "init", {0.0, 0.0, 0.0}, {0.0, 0.0, -1.0}, {1.0, 0.0, 0.0, 0.0},
    {0.0, 0.0, 0.0}, {2000.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, 1.0};

static const Scn SCN_ASCENT = {
    "ascent_5s", {0.0, 0.0, -200.0}, {0.0, 0.0, -100.0},
    {0.9962, 0.0, 0.0872, 0.0}, {0.05, 0.1, -0.05},
    {1800.0, 50.0, 30.0}, {10.0, 5.0, -3.0}, 5.0};

static const Scn SCN_DESCENT = {
    "descent_with_xbc", {500.0, 200.0, -8000.0}, {50.0, 20.0, 100.0},
    {0.965, 0.0, 0.262, 0.0}, {-0.02, 0.05, 0.03},
    {-200.0, 100.0, 50.0}, {2.0, 5.0, -2.0}, 8.0};

template <std::size_t N>
static void check_deriv(const RocketDynamics& rd, const Scn& s,
                         const std::array<uint64_t, N>& gold_arr,
                         double xbc, int max_ulp_pos = 4,
                         int max_ulp_acc = 64) {
    const double mass = rd.get_mass(s.t);
    StateDerivative d = rd.calculate_derivatives(
        s.p, s.v, s.q, s.w, s.F, s.M, mass, s.t,
        /*use_mass_based_inertia=*/false, /*mass_flow=*/0.0,
        /*dry_mass=*/0.0, xbc);
    SCOPED_TRACE(std::string(s.name));
    // d = [pos_dot(3), vel_dot(3), q_dot(4), omega_dot(3)] + mass(1)
    EXPECT_NEAR_ULP(d(0), gold_arr[0], max_ulp_pos);
    EXPECT_NEAR_ULP(d(1), gold_arr[1], max_ulp_pos);
    EXPECT_NEAR_ULP(d(2), gold_arr[2], max_ulp_pos);
    EXPECT_NEAR_ULP(d(3), gold_arr[3], max_ulp_acc);
    EXPECT_NEAR_ULP(d(4), gold_arr[4], max_ulp_acc);
    EXPECT_NEAR_ULP(d(5), gold_arr[5], max_ulp_acc);
    EXPECT_NEAR_ULP(d(6), gold_arr[6], max_ulp_pos);
    EXPECT_NEAR_ULP(d(7), gold_arr[7], max_ulp_pos);
    EXPECT_NEAR_ULP(d(8), gold_arr[8], max_ulp_pos);
    EXPECT_NEAR_ULP(d(9), gold_arr[9], max_ulp_pos);
    EXPECT_NEAR_ULP(d(10), gold_arr[10], max_ulp_acc);
    EXPECT_NEAR_ULP(d(11), gold_arr[11], max_ulp_acc);
    EXPECT_NEAR_ULP(d(12), gold_arr[12], max_ulp_acc);
    EXPECT_NEAR_ULP(mass, gold_arr[13], 4);
}

TEST(EOMParity, Legacy_Init) {
    RocketDynamics rd(make_legacy_cfg());
    check_deriv(rd, SCN_INIT, gold::INIT_LEGACY, 0.0);
}

TEST(EOMParity, Legacy_Ascent) {
    RocketDynamics rd(make_legacy_cfg());
    check_deriv(rd, SCN_ASCENT, gold::ASCENT_5S_LEGACY, 0.0);
}

TEST(EOMParity, Legacy_Descent) {
    RocketDynamics rd(make_legacy_cfg());
    check_deriv(rd, SCN_DESCENT, gold::DESCENT_WITH_XBC_LEGACY, 0.0);
}

TEST(EOMParity, MassModel_Init) {
    auto mp = make_mass_model();
    RocketDynamics rd(make_legacy_cfg(), &mp);
    check_deriv(rd, SCN_INIT, gold::INIT_MASSMODEL, 0.0, 4, 256);
}

TEST(EOMParity, MassModel_Ascent) {
    auto mp = make_mass_model();
    RocketDynamics rd(make_legacy_cfg(), &mp);
    check_deriv(rd, SCN_ASCENT, gold::ASCENT_5S_MASSMODEL, 0.0, 4, 256);
}

TEST(EOMParity, MassModel_Descent) {
    auto mp = make_mass_model();
    RocketDynamics rd(make_legacy_cfg(), &mp);
    check_deriv(rd, SCN_DESCENT, gold::DESCENT_WITH_XBC_MASSMODEL, 0.0, 4, 256);
}

TEST(EOMParity, MassModel_J2_xbc_Init) {
    auto mp = make_mass_model();
    RocketDynamicsConfig c = make_legacy_cfg();
    c.gravity_model = GravityModel::J2;
    RocketDynamics rd(c, &mp);
    check_deriv(rd, SCN_INIT, gold::INIT_J2_XBC, 0.05, 4, 256);
}

TEST(EOMParity, MassModel_J2_xbc_Ascent) {
    auto mp = make_mass_model();
    RocketDynamicsConfig c = make_legacy_cfg();
    c.gravity_model = GravityModel::J2;
    RocketDynamics rd(c, &mp);
    check_deriv(rd, SCN_ASCENT, gold::ASCENT_5S_J2_XBC, 0.05, 4, 256);
}

TEST(EOMParity, MassModel_J2_xbc_Descent) {
    auto mp = make_mass_model();
    RocketDynamicsConfig c = make_legacy_cfg();
    c.gravity_model = GravityModel::J2;
    RocketDynamics rd(c, &mp);
    check_deriv(rd, SCN_DESCENT, gold::DESCENT_WITH_XBC_J2_XBC, 0.05, 4, 256);
}

// ===========================================================================
// Newton's 2nd law sanity check (no mass, gravity only)
// ===========================================================================
TEST(EOM, FreeFallReproducesG) {
    RocketDynamicsConfig c = make_legacy_cfg();
    RocketDynamics rd(c);
    StateDerivative d = rd.calculate_derivatives(
        Vector3::Zero(), Vector3::Zero(), Vector4(1, 0, 0, 0),
        Vector3::Zero(), Vector3::Zero(), Vector3::Zero(),
        rd.get_mass(0.0));
    // No body force → only gravity, so vel_dot = (0, 0, +g).
    EXPECT_NEAR(d(3), 0.0, 1e-12);
    EXPECT_NEAR(d(4), 0.0, 1e-12);
    EXPECT_NEAR(d(5), 9.80665, 1e-12);
}
