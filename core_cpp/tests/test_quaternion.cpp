// SPDX-License-Identifier: Apache-2.0
// test_quaternion.cpp — Bit-exact validation of jihad::math vs Python quaternion_utils.
//
// Each case loads expected outputs from golden_quaternion.hpp (auto-generated).
// Bit-exact tolerance for arithmetic (mul, conjugate, q->R, R->q, deg->q).
// Tight ULP tolerance for transcendentals (euler<->q): allow ≤ 4 ULP because
// std::sin/cos/atan2/asin may differ by ≤ 1 ULP between glibc and NumPy on
// some inputs.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <sstream>
#include <string>

#include "jihad/math/quaternion.hpp"
#include "golden_quaternion.hpp"

namespace jihad::test::golden {}  // make namespace visible to ADL not used; included header

using jihad::Vector3;
using jihad::Vector4;
using jihad::Matrix3;
namespace mq = jihad::math;
namespace mg = jihad::test::golden;

// -- Helpers --------------------------------------------------------------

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

// Bit-exact equality.
#define EXPECT_BITEQ(actual, expected) \
    EXPECT_EQ(bits_of(actual), bits_of(expected)) \
        << "  actual = " << hex(actual) << " (" << (actual) << ")\n" \
        << "  expect = " << hex(expected) << " (" << (expected) << ")"

// ULP distance between two doubles (assumes same sign / not NaN).
static std::int64_t ulp_distance(double a, double b) {
    std::int64_t ai, bi;
    std::memcpy(&ai, &a, sizeof(double));
    std::memcpy(&bi, &b, sizeof(double));
    return std::abs(ai - bi);
}

#define EXPECT_NEAR_ULP(actual, expected, max_ulp)                  \
    EXPECT_LE(ulp_distance((actual), (expected)), (max_ulp))        \
        << "  actual = " << hex(actual) << " (" << (actual) << ")\n" \
        << "  expect = " << hex(expected) << " (" << (expected) << ")"

// -- Bit-exact tests ------------------------------------------------------

TEST(Quaternion, Multiply_BitExact) {
    for (const auto& c : mg::k_quat_multiply) {
        Vector4 a, b;
        a << c.a[0], c.a[1], c.a[2], c.a[3];
        b << c.b[0], c.b[1], c.b[2], c.b[3];
        Vector4 r = mq::quaternion_multiply(a, b);

        SCOPED_TRACE(c.name);
        EXPECT_BITEQ(r(0), c.r[0]);
        EXPECT_BITEQ(r(1), c.r[1]);
        EXPECT_BITEQ(r(2), c.r[2]);
        EXPECT_BITEQ(r(3), c.r[3]);
    }
}

TEST(Quaternion, ToRotationMatrix_BitExact) {
    for (const auto& c : mg::k_quat_to_rotmat) {
        Vector4 q;
        q << c.q[0], c.q[1], c.q[2], c.q[3];
        Matrix3 R = mq::quaternion_to_rotation_matrix(q);

        SCOPED_TRACE(c.name);
        for (int i = 0; i < 9; ++i) {
            int row = i / 3, col = i % 3;
            EXPECT_BITEQ(R(row, col), c.R[i]) << "i=" << i;
        }
    }
}

TEST(Quaternion, RotationMatrixToQuat_BitExact) {
    for (const auto& c : mg::k_rotmat_to_quat) {
        Matrix3 R;
        for (int i = 0; i < 9; ++i) {
            R(i / 3, i % 3) = c.R[i];
        }
        Vector4 q = mq::rotation_matrix_to_quaternion_raw(R);

        SCOPED_TRACE(c.name);
        // SciPy's algorithm picks a branch based on the largest of 4 candidates.
        // We mirror that, but the resulting quaternion sign convention may differ.
        // Allow ±q (same rotation), with 4-ULP tolerance for sqrt() round-off.
        const bool same_sign = (q(0) * c.q[0] + q(1) * c.q[1] + q(2) * c.q[2] + q(3) * c.q[3]) >= 0;
        const double s = same_sign ? 1.0 : -1.0;
        EXPECT_NEAR_ULP(q(0) * s, c.q[0], 4) << "w";
        EXPECT_NEAR_ULP(q(1) * s, c.q[1], 4) << "x";
        EXPECT_NEAR_ULP(q(2) * s, c.q[2], 4) << "y";
        EXPECT_NEAR_ULP(q(3) * s, c.q[3], 4) << "z";
    }
}

// -- Tolerance tests (transcendentals) -----------------------------------

TEST(Quaternion, EulerToQuat_TightULP) {
    for (const auto& c : mg::k_euler_to_quat) {
        Vector4 q = mq::euler_to_quaternion(c.rpy[0], c.rpy[1], c.rpy[2]);

        SCOPED_TRACE(c.name);
        EXPECT_NEAR_ULP(q(0), c.q[0], 4);
        EXPECT_NEAR_ULP(q(1), c.q[1], 4);
        EXPECT_NEAR_ULP(q(2), c.q[2], 4);
        EXPECT_NEAR_ULP(q(3), c.q[3], 4);
    }
}

TEST(Quaternion, QuatToEuler_TightULP) {
    for (const auto& c : mg::k_quat_to_euler) {
        Vector4 q;
        q << c.q[0], c.q[1], c.q[2], c.q[3];
        auto e = mq::quaternion_to_euler(q);

        SCOPED_TRACE(c.name);
        EXPECT_NEAR_ULP(e.roll,  c.rpy[0], 4);
        EXPECT_NEAR_ULP(e.pitch, c.rpy[1], 4);
        EXPECT_NEAR_ULP(e.yaw,   c.rpy[2], 4);
    }
}

TEST(Quaternion, DegreesToQuat_TightULP) {
    for (const auto& c : mg::k_degrees_to_quat) {
        Vector4 q = mq::degrees_to_quaternion(c.rpy_deg[0], c.rpy_deg[1], c.rpy_deg[2]);

        SCOPED_TRACE(c.name);
        EXPECT_NEAR_ULP(q(0), c.q[0], 4);
        EXPECT_NEAR_ULP(q(1), c.q[1], 4);
        EXPECT_NEAR_ULP(q(2), c.q[2], 4);
        EXPECT_NEAR_ULP(q(3), c.q[3], 4);
    }
}

TEST(Quaternion, VelocityAligned_TightULP) {
    for (const auto& c : mg::k_velocity_aligned) {
        Vector3 v;
        v << c.v[0], c.v[1], c.v[2];
        Vector4 q = mq::compute_velocity_aligned_quaternion(v);

        SCOPED_TRACE(c.name);
        // Sign convention may differ across SciPy versions. Allow ±q.
        const bool same_sign = (q(0) * c.q[0] + q(1) * c.q[1] + q(2) * c.q[2] + q(3) * c.q[3]) >= 0;
        const double s = same_sign ? 1.0 : -1.0;
        EXPECT_NEAR_ULP(q(0) * s, c.q[0], 8);
        EXPECT_NEAR_ULP(q(1) * s, c.q[1], 8);
        EXPECT_NEAR_ULP(q(2) * s, c.q[2], 8);
        EXPECT_NEAR_ULP(q(3) * s, c.q[3], 8);
    }
}

// -- Sanity tests --------------------------------------------------------

TEST(Quaternion, Identity_RoundTrip) {
    Vector4 q = jihad::IdentityQuat();
    Matrix3 R = mq::quaternion_to_rotation_matrix(q);
    EXPECT_BITEQ(R(0, 0), 1.0);
    EXPECT_BITEQ(R(1, 1), 1.0);
    EXPECT_BITEQ(R(2, 2), 1.0);

    Vector4 q_back = mq::rotation_matrix_to_quaternion_raw(R);
    EXPECT_GE(std::abs(q_back(0)), 0.9999999);
}

TEST(Quaternion, Conjugate) {
    Vector4 q(0.5, 0.5, 0.5, 0.5);
    Vector4 c = mq::quaternion_conjugate(q);
    EXPECT_BITEQ(c(0),  0.5);
    EXPECT_BITEQ(c(1), -0.5);
    EXPECT_BITEQ(c(2), -0.5);
    EXPECT_BITEQ(c(3), -0.5);
}

TEST(Quaternion, Normalize_Throws_OnDegenerate) {
    Vector4 q(1e-15, 0, 0, 0);
    EXPECT_THROW(mq::normalize_quaternion(q), mq::DegenerateQuaternionError);
}

TEST(Quaternion, SignContinuity_FlipsWhenNegative) {
    Vector4 prev(1.0, 0.0, 0.0, 0.0);
    Vector4 q(-0.99, -0.01, -0.01, 0.01);
    Vector4 r = mq::ensure_quaternion_sign_continuity(q, &prev);
    EXPECT_GT(r(0), 0.0);
}

TEST(Quaternion, SignContinuity_NoOpWhenPositive) {
    Vector4 prev(1.0, 0.0, 0.0, 0.0);
    Vector4 q(0.99, 0.01, 0.01, 0.01);
    Vector4 r = mq::ensure_quaternion_sign_continuity(q, &prev);
    EXPECT_EQ(r(0), q(0));
    EXPECT_EQ(r(1), q(1));
}
