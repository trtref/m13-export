// SPDX-License-Identifier: Apache-2.0
// test_cpa_bracket.cpp — sub-step closest-point-of-approach helper (MAJOR-C,
// Zarchan Ch.3). The cubic-Hermite bracket recovers the terminal CPA accuracy
// between two fixed-dt samples without sub-stepping the RK4 integrator.
//
//   1. Straight-line crossing (no relative accel) ⇒ exact linear CPA.
//   2. Constant-relative-accel crossing ⇒ exact (Hermite reproduces a quadratic);
//      matches a brute-force fine-sampled truth to µm.
//   3. CPA never exceeds either bracketing sample's range (≤ coarse min).
//   4. Non-bracketing endpoints ⇒ valid == false (no fabricated CPA).
//   5. Adversarial (Rule #12) — non-finite inputs ⇒ valid == false.
//   6. Determinism (Rule #20).
//
// @req SR-CTL-TB-MISS-001 Rule #12 Rule #20

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

#include "jihad/common/types.hpp"
#include "jihad/sim/cpa_bracket.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::sim::closest_approach_offset;
using jihad::sim::cubic_hermite_relative_state;
using jihad::sim::CpaBracket;
using jihad::sim::first_sphere_entry;
using jihad::sim::SphereEntry;

namespace {

// Brute-force minimum-range offset over [0,h] for a constant-relative-accel
// trajectory R(t) = R0 + V0 t + ½ a t² — the independent truth.
Vector3 truth_offset_const_accel(const Vector3& R0, const Vector3& V0,
                                 const Vector3& a, Scalar h, int n = 2000000) {
    Vector3 best = R0;
    Scalar best_sq = R0.squaredNorm();
    for (int i = 0; i <= n; ++i) {
        const Scalar t = h * static_cast<Scalar>(i) / static_cast<Scalar>(n);
        const Vector3 r = R0 + V0 * t + Scalar{0.5} * a * (t * t);
        const Scalar sq = r.squaredNorm();
        if (sq < best_sq) {
            best_sq = sq;
            best = r;
        }
    }
    return best;
}

SphereEntry hermite_sphere_entry(const Vector3& R0, const Vector3& V0,
                                 const Vector3& R1, const Vector3& V1,
                                 Scalar h, Scalar radius_m) {
    const auto evaluator = [&](Scalar u) {
        return cubic_hermite_relative_state(R0, V0, R1, V1, h, u);
    };
    return first_sphere_entry(evaluator, radius_m, h);
}

}  // namespace

// =====================================================================
// 1. Straight-line crossing — exact linear CPA.
// =====================================================================
TEST(CpaBracket, StraightLineCrossingMatchesLinear) {
    const Vector3 R0(5.0, 3.0, 0.0);
    const Vector3 V0(-10.0, 0.0, 0.0);  // closing along X, 3 m lateral offset
    const Scalar h = 1.0;
    const Vector3 V1 = V0;              // no relative accel
    const Vector3 R1 = R0 + V0 * h;     // = (-5, 3, 0) ⇒ receding at end

    const CpaBracket b = closest_approach_offset(R0, V0, R1, V1, h);
    ASSERT_TRUE(b.valid);

    // Linear analytic: t* = -R0·V0/|V0|² = 50/100 = 0.5 ⇒ offset (0, 3, 0).
    EXPECT_NEAR(b.t_cpa, 0.5, 1e-9);
    EXPECT_NEAR(b.offset.x(), 0.0, 1e-9);
    EXPECT_NEAR(b.offset.y(), 3.0, 1e-9);
    EXPECT_NEAR(b.offset.norm(), 3.0, 1e-9);  // miss = lateral offset
}

// =====================================================================
// 2. Constant-relative-accel crossing — Hermite is exact for a quadratic.
// =====================================================================
TEST(CpaBracket, ConstantAccelCrossingMatchesTruth) {
    const Vector3 R0(5.0, 3.0, 0.0);
    const Vector3 V0(-10.0, 1.0, 0.0);
    const Vector3 a(0.0, -2.0, 0.0);   // curved relative motion
    const Scalar h = 1.0;
    const Vector3 R1 = R0 + V0 * h + Scalar{0.5} * a * (h * h);  // (-5, 3, 0)
    const Vector3 V1 = V0 + a * h;                                // (-10, -1, 0)

    const CpaBracket b = closest_approach_offset(R0, V0, R1, V1, h);
    ASSERT_TRUE(b.valid);

    const Vector3 truth = truth_offset_const_accel(R0, V0, a, h);
    // Hermite reproduces the quadratic exactly ⇒ agreement to µm (the residual
    // is the brute-force grid resolution, not the helper).
    EXPECT_LT((b.offset - truth).norm(), 1e-4);
    EXPECT_NEAR(b.offset.norm(), truth.norm(), 1e-4);
}

// =====================================================================
// 3. The CPA never exceeds either bracketing sample's range.
// =====================================================================
TEST(CpaBracket, NeverWorseThanEndpoints) {
    const Vector3 R0(8.0, 6.0, 2.0);
    const Vector3 V0(-30.0, 4.0, -1.0);
    const Scalar h = 0.5;
    const Vector3 a(2.0, -3.0, 0.5);
    const Vector3 R1 = R0 + V0 * h + Scalar{0.5} * a * (h * h);
    const Vector3 V1 = V0 + a * h;

    const CpaBracket b = closest_approach_offset(R0, V0, R1, V1, h);
    if (b.valid) {
        const Scalar endpoint_min = std::min(R0.norm(), R1.norm());
        EXPECT_LE(b.offset.norm(), endpoint_min + 1e-9);
    }
}

// =====================================================================
// 4. Non-bracketing endpoints ⇒ invalid (no fabricated CPA).
// =====================================================================
TEST(CpaBracket, StillClosingIsInvalid) {
    const Vector3 R0(20.0, 5.0, 0.0);
    const Vector3 V0(-10.0, 0.0, 0.0);
    const Scalar h = 0.1;
    const Vector3 V1 = V0;
    const Vector3 R1 = R0 + V0 * h;  // (19, 5, 0) — still closing (R1·V1 < 0)
    EXPECT_FALSE(closest_approach_offset(R0, V0, R1, V1, h).valid);
}

TEST(CpaBracket, AlreadyRecedingIsInvalid) {
    const Vector3 R0(-1.0, 5.0, 0.0);
    const Vector3 V0(-10.0, 0.0, 0.0);  // R0·V0 = 10 > 0 ⇒ receding at start
    const Scalar h = 0.1;
    const Vector3 V1 = V0;
    const Vector3 R1 = R0 + V0 * h;
    EXPECT_FALSE(closest_approach_offset(R0, V0, R1, V1, h).valid);
}

// =====================================================================
// 5. Adversarial (Rule #12) — non-finite inputs ⇒ invalid.
// =====================================================================
TEST(CpaBracket, NonFiniteInputsAreInvalid) {
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    const Vector3 R0(5.0, 3.0, 0.0), V0(-10.0, 1.0, 0.0);
    const Vector3 R1(-5.0, 3.0, 0.0), V1(-10.0, -1.0, 0.0);
    EXPECT_FALSE(closest_approach_offset(Vector3(nan, 0, 0), V0, R1, V1, 1.0).valid);
    EXPECT_FALSE(closest_approach_offset(R0, Vector3(inf, 0, 0), R1, V1, 1.0).valid);
    EXPECT_FALSE(closest_approach_offset(R0, V0, R1, V1, nan).valid);
    EXPECT_FALSE(closest_approach_offset(R0, V0, R1, V1, 0.0).valid);   // h<=0
    EXPECT_FALSE(closest_approach_offset(R0, V0, R1, V1, -1.0).valid);
}

// =====================================================================
// 6. Determinism (Rule #20).
// =====================================================================
TEST(CpaBracket, Deterministic) {
    const Vector3 R0(5.0, 3.0, 1.0), V0(-10.0, 1.0, 0.5);
    const Vector3 R1(-5.0, 3.0, 0.5), V1(-10.0, -1.0, 0.5);
    const CpaBracket a = closest_approach_offset(R0, V0, R1, V1, 1.0);
    const CpaBracket b = closest_approach_offset(R0, V0, R1, V1, 1.0);
    EXPECT_EQ(a.offset.x(), b.offset.x());
    EXPECT_EQ(a.offset.y(), b.offset.y());
    EXPECT_EQ(a.offset.z(), b.offset.z());
    EXPECT_EQ(a.t_cpa, b.t_cpa);
}

TEST(CpaSphereEntry, CurvedHermiteEntersWhenEndpointChordMisses) {
    const Vector3 R0(-10.0, 5.0, 0.0);
    const Vector3 R1(10.0, 5.0, 0.0);
    const Vector3 V0(200.0, -200.0, 0.0);
    const Vector3 V1(200.0, 200.0, 0.0);
    const SphereEntry entry =
        hermite_sphere_entry(R0, V0, R1, V1, 0.1, 1.0);
    ASSERT_TRUE(entry.input_valid);
    ASSERT_TRUE(entry.entered);
    EXPECT_NEAR(entry.offset.norm(), 1.0, 1e-9);
    EXPECT_GT(entry.fraction, 0.0);
    EXPECT_LT(entry.fraction, 0.5);
}

TEST(CpaSphereEntry, CurvedHermiteRejectsChordFalsePositive) {
    const Vector3 R0(-10.0, 0.0, 0.0);
    const Vector3 R1(10.0, 0.0, 0.0);
    const Vector3 V0(200.0, 400.0, 0.0);
    const Vector3 V1(200.0, -400.0, 0.0);
    const SphereEntry entry =
        hermite_sphere_entry(R0, V0, R1, V1, 0.1, 1.0);
    EXPECT_TRUE(entry.input_valid);
    EXPECT_FALSE(entry.entered);
}

TEST(CpaSphereEntry, TangentContactCountsButNearMissDoesNot) {
    const Vector3 V(200.0, 0.0, 0.0);
    const SphereEntry tangent = hermite_sphere_entry(
        Vector3(-10.0, 1.0, 0.0), V,
        Vector3(10.0, 1.0, 0.0), V, 0.1, 1.0);
    ASSERT_TRUE(tangent.input_valid);
    ASSERT_TRUE(tangent.entered);
    EXPECT_NEAR(tangent.fraction, 0.5, 1e-9);
    EXPECT_NEAR(tangent.offset.norm(), 1.0, 1e-9);

    const SphereEntry near_miss = hermite_sphere_entry(
        Vector3(-10.0, 1.0 + 1e-8, 0.0), V,
        Vector3(10.0, 1.0 + 1e-8, 0.0), V, 0.1, 1.0);
    EXPECT_TRUE(near_miss.input_valid);
    EXPECT_FALSE(near_miss.entered);
}

TEST(CpaSphereEntry, AlreadyInsideAndInvalidInputsAreExplicit) {
    const SphereEntry inside = hermite_sphere_entry(
        Vector3(0.5, 0.0, 0.0), Vector3::Zero(),
        Vector3(2.0, 0.0, 0.0), Vector3::Zero(), 0.1, 1.0);
    EXPECT_TRUE(inside.input_valid);
    EXPECT_TRUE(inside.entered);
    EXPECT_DOUBLE_EQ(inside.fraction, 0.0);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const SphereEntry invalid = hermite_sphere_entry(
        Vector3(nan, 0.0, 0.0), Vector3::Zero(),
        Vector3::Zero(), Vector3::Zero(), 0.1, 1.0);
    EXPECT_FALSE(invalid.input_valid);
    EXPECT_FALSE(invalid.entered);
}

TEST(CpaSphereEntry, DeterministicBitForBit) {
    const Vector3 R0(-10.0, 5.0, 0.0), R1(10.0, 5.0, 0.0);
    const Vector3 V0(200.0, -200.0, 0.0), V1(200.0, 200.0, 0.0);
    const SphereEntry a = hermite_sphere_entry(R0, V0, R1, V1, 0.1, 1.0);
    const SphereEntry b = hermite_sphere_entry(R0, V0, R1, V1, 0.1, 1.0);
    EXPECT_EQ(a.input_valid, b.input_valid);
    EXPECT_EQ(a.entered, b.entered);
    EXPECT_EQ(a.fraction, b.fraction);
    EXPECT_EQ(a.t_entry, b.t_entry);
    EXPECT_EQ(a.offset, b.offset);
}
