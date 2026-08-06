// SPDX-License-Identifier: Apache-2.0
// test_quaternion_state.cpp — Tests for QuaternionStateManager.
//
// Validates parity with quaternion_state_manager.py for the
// behaviors that matter (sign continuity, recovery, reset). State management
// has no Python golden values per se — we test invariants that match Python
// behaviour.

#include <gtest/gtest.h>

#include "jihad/math/quaternion.hpp"
#include "jihad/math/quaternion_state.hpp"

using jihad::Vector4;
using jihad::IdentityQuat;
namespace mq = jihad::math;

// ===========================================================================
// Validity checks
// ===========================================================================

TEST(QuaternionState, IsValid_AcceptsUnitQuat) {
    mq::QuaternionStateManager m;
    EXPECT_TRUE(m.is_quaternion_valid(IdentityQuat()));
    EXPECT_TRUE(m.is_quaternion_valid(Vector4(0.5, 0.5, 0.5, 0.5)));
}

TEST(QuaternionState, IsValid_RejectsNaNAndZero) {
    mq::QuaternionStateManager m;
    Vector4 nan_q;
    nan_q << std::numeric_limits<double>::quiet_NaN(), 0, 0, 0;
    EXPECT_FALSE(m.is_quaternion_valid(nan_q));

    Vector4 zero_q(1e-15, 0, 0, 0);
    EXPECT_FALSE(m.is_quaternion_valid(zero_q));
}

// ===========================================================================
// update_valid_quaternion + recovery
// ===========================================================================

TEST(QuaternionState, UpdateValid_NormalizesAndStores) {
    mq::QuaternionStateManager m;
    Vector4 q(2.0, 0.0, 0.0, 0.0);  // norm = 2 → normalize to identity
    EXPECT_TRUE(m.update_valid_quaternion(q));
    auto rec = m.get_recovery_quaternion();
    ASSERT_TRUE(rec.has_value());
    EXPECT_NEAR(rec->norm(), 1.0, 1e-15);
    EXPECT_NEAR((*rec)(0), 1.0, 1e-15);
}

TEST(QuaternionState, UpdateValid_RejectsBadInput) {
    mq::QuaternionStateManager m;
    Vector4 bad(1e-15, 0, 0, 0);
    EXPECT_FALSE(m.update_valid_quaternion(bad));
    EXPECT_FALSE(m.get_recovery_quaternion().has_value());
}

// ===========================================================================
// Sign continuity behaviour
// ===========================================================================

TEST(QuaternionState, SignContinuity_FirstQuaternionBecomesReference) {
    mq::QuaternionStateManager m;
    Vector4 q(0.5, 0.5, 0.5, 0.5);
    Vector4 r = m.apply_sign_continuity(q);
    // First call: q returned unchanged, ref is set.
    EXPECT_EQ(r(0), q(0));
    auto ref = m.get_sign_continuity_reference();
    ASSERT_TRUE(ref.has_value());
    EXPECT_NEAR((*ref)(0), q(0), 1e-15);
}

TEST(QuaternionState, SignContinuity_FlipsWhenOpposite) {
    mq::QuaternionStateManager m;
    Vector4 prev(0.99, 0.01, 0.01, 0.01);
    m.apply_sign_continuity(prev);
    Vector4 q = -prev * 0.999;  // approximately -prev
    Vector4 r = m.apply_sign_continuity(q);
    // Result should have positive w (flipped to align with prev).
    EXPECT_GT(r(0), 0.0);
}

TEST(QuaternionState, SignContinuity_ResetClearsReference) {
    mq::QuaternionStateManager m;
    m.apply_sign_continuity(IdentityQuat());
    EXPECT_TRUE(m.get_sign_continuity_reference().has_value());
    m.reset_sign_continuity_reference();
    EXPECT_FALSE(m.get_sign_continuity_reference().has_value());
}

// ===========================================================================
// Intermediate sign continuity
// ===========================================================================

TEST(QuaternionState, IntermediateSignContinuity_IndependentOfMain) {
    mq::QuaternionStateManager m;
    m.apply_sign_continuity(IdentityQuat());
    EXPECT_FALSE(m.get_intermediate_quaternion_reference().has_value());

    Vector4 q(0.7, 0.7, 0.0, 0.1);
    m.apply_intermediate_sign_continuity(q);
    EXPECT_TRUE(m.get_intermediate_quaternion_reference().has_value());
    // Main reference should remain at identity.
    auto main_ref = m.get_sign_continuity_reference();
    ASSERT_TRUE(main_ref.has_value());
    EXPECT_NEAR((*main_ref)(0), 1.0, 1e-15);
}

// ===========================================================================
// Recovery behaviour
// ===========================================================================

TEST(QuaternionState, Recovery_FallsBackToLastValid) {
    mq::QuaternionStateManager m;
    Vector4 q(0.6, 0.4, 0.4, 0.4);
    m.update_valid_quaternion(q);
    auto rec = m.perform_recovery();
    EXPECT_TRUE(rec.is_allowed);
    EXPECT_EQ(rec.recovery_count, 1);
    EXPECT_NEAR(rec.recovery_quat.norm(), 1.0, 1e-15);
}

TEST(QuaternionState, Recovery_IdentityFallback_WhenNoHistory) {
    mq::QuaternionStateManager m;
    auto rec = m.perform_recovery(/*identity_fallback=*/true);
    EXPECT_TRUE(rec.is_allowed);
    EXPECT_EQ(rec.recovery_quat, IdentityQuat());
}

TEST(QuaternionState, Recovery_NoFallback_Throws) {
    mq::QuaternionStateManager m;
    EXPECT_THROW(m.perform_recovery(false), std::runtime_error);
}

TEST(QuaternionState, Recovery_ExceedsMax_ReturnsNotAllowed) {
    mq::QuaternionStateManager m(/*max_recoveries=*/2);
    m.update_valid_quaternion(Vector4(1.0, 0.0, 0.0, 0.0));
    auto r1 = m.perform_recovery();
    auto r2 = m.perform_recovery();
    auto r3 = m.perform_recovery();
    EXPECT_TRUE(r1.is_allowed);
    EXPECT_TRUE(r2.is_allowed);
    EXPECT_FALSE(r3.is_allowed);
    EXPECT_EQ(r3.recovery_count, 3);
}

TEST(QuaternionState, Recovery_SyncsAllReferences) {
    mq::QuaternionStateManager m;
    Vector4 q1(0.5, 0.5, 0.5, 0.5);
    m.apply_sign_continuity(q1);
    m.apply_intermediate_sign_continuity(q1);
    m.update_valid_quaternion(q1);

    Vector4 recovery_q(1.0, 0.0, 0.0, 0.0);
    m.synchronize_from_recovery(recovery_q);

    auto info = m.get_state_info();
    ASSERT_TRUE(info.last_valid_quaternion.has_value());
    ASSERT_TRUE(info.sign_continuity_reference.has_value());
    ASSERT_TRUE(info.intermediate_quaternion_reference.has_value());
    EXPECT_NEAR((*info.last_valid_quaternion)(0), 1.0, 1e-15);
    EXPECT_NEAR((*info.sign_continuity_reference)(0), 1.0, 1e-15);
    EXPECT_NEAR((*info.intermediate_quaternion_reference)(0), 1.0, 1e-15);
    EXPECT_TRUE(info.is_synchronized);
}

// ===========================================================================
// reset()
// ===========================================================================

TEST(QuaternionState, Reset_ClearsAllState) {
    mq::QuaternionStateManager m;
    m.update_valid_quaternion(Vector4(0.5, 0.5, 0.5, 0.5));
    m.perform_recovery();
    m.reset();

    auto info = m.get_state_info();
    EXPECT_FALSE(info.last_valid_quaternion.has_value());
    EXPECT_FALSE(info.sign_continuity_reference.has_value());
    EXPECT_FALSE(info.intermediate_quaternion_reference.has_value());
    EXPECT_EQ(info.recovery_count, 0);
}
