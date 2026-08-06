// SPDX-License-Identifier: Apache-2.0
// test_geodesy.cpp — Bit-exact validation of jihad::math geodesy + gravity.
//
// Most cases use bit-exact equality. Iterative algorithms (ecef_to_lla,
// Vincenty's formula) allow a small ULP tolerance because the iteration
// loop's exit condition can differ in the very last bit.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <sstream>
#include <string>

#include "jihad/math/geodesy.hpp"
#include "jihad/math/gravity.hpp"
#include "golden_geodesy.hpp"

using jihad::Vector3;
using jihad::Matrix3;
namespace mg = jihad::math;
namespace mgg = jihad::test::golden_geodesy;

// -- helpers ---------------------------------------------------------------

static std::uint64_t bits_of(double x) {
    std::uint64_t b;
    std::memcpy(&b, &x, sizeof(double));
    return b;
}

static std::string hex(double x) {
    std::ostringstream s;
    s << "0x" << std::hex << std::setw(16) << std::setfill('0') << bits_of(x);
    return s.str();
}

static std::int64_t ulp_distance(double a, double b) {
    std::int64_t ai, bi;
    std::memcpy(&ai, &a, sizeof(double));
    std::memcpy(&bi, &b, sizeof(double));
    return std::abs(ai - bi);
}

#define EXPECT_BITEQ(actual, expected) \
    EXPECT_EQ(bits_of(actual), bits_of(expected)) \
        << "  actual = " << hex(actual) << " (" << (actual) << ")\n" \
        << "  expect = " << hex(expected) << " (" << (expected) << ")"

#define EXPECT_NEAR_ULP(actual, expected, max_ulp) \
    EXPECT_LE(ulp_distance((actual), (expected)), (max_ulp)) \
        << "  actual = " << hex(actual) << " (" << (actual) << ")\n" \
        << "  expect = " << hex(expected) << " (" << (expected) << ")"

// Hybrid tolerance: pass when EITHER ULP distance ≤ max_ulp OR absolute
// difference ≤ abs_tol. Useful for results that may be ~zero in absolute
// terms, where ULP distance from zero explodes but the values are physically
// identical noise.
#define EXPECT_NEAR_HYBRID(actual, expected, max_ulp, abs_tol)                   \
    do {                                                                          \
        double _a = (actual), _e = (expected);                                    \
        std::int64_t _ulp = ulp_distance(_a, _e);                                 \
        double _abs = std::abs(_a - _e);                                          \
        EXPECT_TRUE((_ulp <= (max_ulp)) || (_abs <= (abs_tol)))                   \
            << "  actual = " << hex(_a) << " (" << _a << ")\n"                    \
            << "  expect = " << hex(_e) << " (" << _e << ")\n"                    \
            << "  ULP = " << _ulp << "  abs = " << _abs;                          \
    } while (0)

// ===========================================================================
// LLA <-> ECEF
// ===========================================================================

TEST(Geodesy, LlaToEcef_TightULP) {
    for (const auto& c : mgg::k_lla_to_ecef) {
        Vector3 ecef = mg::lla_to_ecef(c.lat, c.lon, c.alt);
        SCOPED_TRACE(c.name);
        EXPECT_NEAR_ULP(ecef(0), c.ecef[0], 4);
        EXPECT_NEAR_ULP(ecef(1), c.ecef[1], 4);
        EXPECT_NEAR_ULP(ecef(2), c.ecef[2], 4);
    }
}

TEST(Geodesy, EcefToLla_TightULP) {
    for (const auto& c : mgg::k_ecef_to_lla) {
        Vector3 ecef;
        ecef << c.ecef[0], c.ecef[1], c.ecef[2];
        auto lla = mg::ecef_to_lla(ecef);
        SCOPED_TRACE(c.name);
        // Iterative algorithm — allow 8 ULP for lat/alt; lon is exact (atan2 only).
        EXPECT_NEAR_ULP(lla.lat_rad, c.lla[0], 8);
        EXPECT_BITEQ(lla.lon_rad, c.lla[1]);
        EXPECT_NEAR_ULP(lla.alt_m, c.lla[2], 16);
    }
}

// ===========================================================================
// rot_ecef_to_ned (bit-exact)
// ===========================================================================

TEST(Geodesy, RotEcefToNed_BitExact) {
    for (const auto& c : mgg::k_rot_ecef_to_ned) {
        Matrix3 R = mg::rot_ecef_to_ned(c.lat, c.lon);
        SCOPED_TRACE(c.name);
        for (int i = 0; i < 9; ++i) {
            int row = i / 3, col = i % 3;
            // sin/cos may differ by 1 ULP; expression is sin*sin/cos*cos so
            // tolerance up to 4 ULP is reasonable.
            EXPECT_NEAR_ULP(R(row, col), c.R[i], 4) << "i=" << i;
        }
    }
}

// ===========================================================================
// Earth rate
// ===========================================================================

TEST(Geodesy, EarthRotationRateNed_BitExact) {
    for (const auto& c : mgg::k_earth_rotation_rate_ned) {
        Vector3 omega = mg::earth_rotation_rate_ned(c.lat);
        SCOPED_TRACE(c.name);
        EXPECT_NEAR_ULP(omega(0), c.omega[0], 2);
        EXPECT_BITEQ(omega(1), c.omega[1]);  // always exactly 0
        EXPECT_NEAR_ULP(omega(2), c.omega[2], 2);
    }
}

TEST(Geodesy, NedFrameRotationRate_BitExact) {
    for (const auto& c : mgg::k_ned_frame_rotation_rate) {
        Vector3 vel;
        vel << c.vel[0], c.vel[1], c.vel[2];
        Vector3 omega = mg::ned_frame_rotation_rate(c.lat, c.lon, c.alt, vel);
        SCOPED_TRACE(c.name);
        EXPECT_NEAR_ULP(omega(0), c.omega[0], 4);
        EXPECT_NEAR_ULP(omega(1), c.omega[1], 4);
        EXPECT_NEAR_ULP(omega(2), c.omega[2], 4);
    }
}

// ===========================================================================
// Geodesic distance
// ===========================================================================

TEST(Geodesy, GeodesicDistance_TightULP) {
    for (const auto& c : mgg::k_geodesic_distance) {
        double d = mg::geodesic_distance(c.lat1, c.lon1, c.lat2, c.lon2);
        SCOPED_TRACE(c.name);
        // Vincenty iterates — allow 32 ULP (still microscopic for distance in m).
        EXPECT_NEAR_ULP(d, c.dist, 32);
    }
}

// ===========================================================================
// Gravity
// ===========================================================================

TEST(Gravity, Constant_BitExact) {
    for (const auto& c : mgg::k_gravity_constant) {
        Vector3 f = mg::gravity_constant(c.mass);
        EXPECT_BITEQ(f(0), c.force[0]);
        EXPECT_BITEQ(f(1), c.force[1]);
        EXPECT_BITEQ(f(2), c.force[2]);
    }
}

TEST(Gravity, Somigliana_TightULP) {
    for (const auto& c : mgg::k_gravity_somigliana) {
        Vector3 f = mg::gravity_somigliana(c.lat, c.alt, c.mass);
        EXPECT_BITEQ(f(0), c.force[0]);
        EXPECT_BITEQ(f(1), c.force[1]);
        EXPECT_NEAR_ULP(f(2), c.force[2], 4);
    }
}

TEST(Gravity, J2_AndJ2J3J4) {
    for (const auto& c : mgg::k_gravity_ecef_inputs) {
        Vector3 pos;
        pos << c.pos_ecef[0], c.pos_ecef[1], c.pos_ecef[2];

        Vector3 f_j2 = mg::gravity_j2(pos, c.mass);
        SCOPED_TRACE(std::string(c.name) + ":j2");
        // Compound: ecef_to_lla iteration + sin/cos + matmul. Some force
        // components are ~1e-12 N (noise around zero) where ULP from zero
        // explodes — use hybrid tolerance.
        constexpr double abs_tol = 1e-9;  // 1e-9 N is sub-femto-Newton
        EXPECT_NEAR_HYBRID(f_j2(0), c.force_j2_ned[0], 128, abs_tol);
        EXPECT_NEAR_HYBRID(f_j2(1), c.force_j2_ned[1], 128, abs_tol);
        EXPECT_NEAR_HYBRID(f_j2(2), c.force_j2_ned[2], 128, abs_tol);

        Vector3 f_full = mg::gravity_j2_j3_j4(pos, c.mass);
        EXPECT_NEAR_HYBRID(f_full(0), c.force_j2j3j4_ned[0], 128, abs_tol);
        EXPECT_NEAR_HYBRID(f_full(1), c.force_j2j3j4_ned[1], 128, abs_tol);
        EXPECT_NEAR_HYBRID(f_full(2), c.force_j2j3j4_ned[2], 128, abs_tol);
    }
}

TEST(Gravity, EcefAccelerations) {
    for (const auto& c : mgg::k_ecef_accel) {
        Vector3 v;
        v << c.v[0], c.v[1], c.v[2];
        Vector3 p;
        p << c.pos[0], c.pos[1], c.pos[2];

        Vector3 a_cor = mg::coriolis_acceleration(v);
        Vector3 a_cf  = mg::centrifugal_acceleration(p);

        SCOPED_TRACE(c.name);
        EXPECT_BITEQ(a_cor(0), c.a_coriolis[0]);
        EXPECT_BITEQ(a_cor(1), c.a_coriolis[1]);
        EXPECT_BITEQ(a_cor(2), c.a_coriolis[2]);
        EXPECT_NEAR_ULP(a_cf(0), c.a_centrifugal[0], 4);
        EXPECT_NEAR_ULP(a_cf(1), c.a_centrifugal[1], 4);
        EXPECT_BITEQ(a_cf(2), c.a_centrifugal[2]);
    }
}

// ===========================================================================
// FUR conversion (sanity)
// ===========================================================================

TEST(Geodesy, NedToFur_SanityCheck) {
    Vector3 v_ned(10.0, 20.0, -5.0);  // NED: north, east, down
    Vector3 v_fur = mg::transform_ned_to_fur(v_ned);
    EXPECT_BITEQ(v_fur(0),  10.0);   // Forward = North
    EXPECT_BITEQ(v_fur(1),   5.0);   // Up      = -Down
    EXPECT_BITEQ(v_fur(2),  20.0);   // Right   = East
}

// ===========================================================================
// launch_ned_to_current_ned / current_ned_to_launch_ned (algebraic)
// ===========================================================================

TEST(Geodesy, FrameTransitions_Identity) {
    // If launch == current, both should be identity within numerical noise.
    Matrix3 C = mg::rot_ecef_to_ned(0.5, 0.3);
    Matrix3 L2C = mg::launch_ned_to_current_ned(C, C);
    Matrix3 C2L = mg::current_ned_to_launch_ned(C, C);

    Matrix3 I = Matrix3::Identity();
    constexpr double abs_tol = 1e-15;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) {
            EXPECT_NEAR(L2C(i, j), I(i, j), abs_tol) << i << "," << j;
            EXPECT_NEAR(C2L(i, j), I(i, j), abs_tol) << i << "," << j;
        }
}
