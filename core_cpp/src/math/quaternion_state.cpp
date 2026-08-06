// SPDX-License-Identifier: Apache-2.0
// jihad/math/quaternion_state.cpp — Implementation of QuaternionStateManager.
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/math/quaternion_state.hpp"

#include "jihad/math/quaternion.hpp"

namespace jihad::math {

QuaternionStateManager::QuaternionStateManager(int max_recoveries,
                                               Scalar quat_norm_threshold)
    : max_recoveries_(max_recoveries),
      quat_norm_threshold_(quat_norm_threshold) {}

// ---------------------------------------------------------------------------
// Validity
// ---------------------------------------------------------------------------
bool QuaternionStateManager::is_quaternion_valid(const Vector4& q) const {
    if (!q.allFinite()) return false;
    return q.norm() > quat_norm_threshold_;
}

// ---------------------------------------------------------------------------
// Update with a known-good quaternion
// ---------------------------------------------------------------------------
bool QuaternionStateManager::update_valid_quaternion(const Vector4& q) {
    if (!is_quaternion_valid(q)) return false;
    const Vector4 normalized = q / q.norm();
    last_valid_quaternion_ = normalized;
    sign_continuity_reference_ = normalized;
    return true;
}

// ---------------------------------------------------------------------------
// Recovery accessor
// ---------------------------------------------------------------------------
std::optional<Vector4> QuaternionStateManager::get_recovery_quaternion() const {
    return last_valid_quaternion_;
}

// ---------------------------------------------------------------------------
// Sign continuity API
// ---------------------------------------------------------------------------
std::optional<Vector4> QuaternionStateManager::get_sign_continuity_reference() const {
    return sign_continuity_reference_;
}

void QuaternionStateManager::set_sign_continuity_reference(const Vector4& q) {
    if (is_quaternion_valid(q)) {
        sign_continuity_reference_ = q / q.norm();
    }
}

void QuaternionStateManager::reset_sign_continuity_reference() {
    sign_continuity_reference_.reset();
}

Vector4 QuaternionStateManager::apply_sign_continuity(const Vector4& q) {
    if (!sign_continuity_reference_.has_value()) {
        // No reference yet — first valid quaternion becomes the reference.
        if (is_quaternion_valid(q)) {
            sign_continuity_reference_ = q / q.norm();
        }
        return q;
    }

    const Vector4 ref = *sign_continuity_reference_;
    Vector4 result = ensure_quaternion_sign_continuity(q, &ref);

    if (is_quaternion_valid(result)) {
        sign_continuity_reference_ = result / result.norm();
    }
    return result;
}

// ---------------------------------------------------------------------------
// Intermediate sign continuity API
// ---------------------------------------------------------------------------
std::optional<Vector4>
QuaternionStateManager::get_intermediate_quaternion_reference() const {
    return intermediate_quaternion_reference_;
}

void QuaternionStateManager::set_intermediate_quaternion_reference(
    const Vector4& q) {
    if (is_quaternion_valid(q)) {
        intermediate_quaternion_reference_ = q / q.norm();
    }
}

void QuaternionStateManager::reset_intermediate_quaternion_reference() {
    intermediate_quaternion_reference_.reset();
}

Vector4 QuaternionStateManager::apply_intermediate_sign_continuity(
    const Vector4& q) {
    if (!intermediate_quaternion_reference_.has_value()) {
        if (is_quaternion_valid(q)) {
            intermediate_quaternion_reference_ = q / q.norm();
        }
        return q;
    }

    const Vector4 ref = *intermediate_quaternion_reference_;
    Vector4 result = ensure_quaternion_sign_continuity(q, &ref);

    if (is_quaternion_valid(result)) {
        intermediate_quaternion_reference_ = result / result.norm();
    }
    return result;
}

// ---------------------------------------------------------------------------
// Recovery
// ---------------------------------------------------------------------------
QuaternionStateManager::RecoveryResult QuaternionStateManager::perform_recovery(
    bool identity_fallback) {
    ++recovery_count_;
    const bool is_allowed = recovery_count_ <= max_recoveries_;

    Vector4 recovery_q;
    if (last_valid_quaternion_.has_value()) {
        recovery_q = *last_valid_quaternion_;
    } else if (identity_fallback) {
        recovery_q = IdentityQuat();
    } else {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "QuaternionStateManager: no valid quaternion history available "
            "and identity_fallback=false."));
    }

    synchronize_from_recovery(recovery_q);
    return {is_allowed, recovery_count_, recovery_q};
}

void QuaternionStateManager::synchronize_from_recovery(const Vector4& recovery_q) {
    if (is_quaternion_valid(recovery_q)) {
        const Vector4 normalized = recovery_q / recovery_q.norm();
        sign_continuity_reference_ = normalized;
        last_valid_quaternion_ = normalized;
        intermediate_quaternion_reference_ = normalized;
    }
}

void QuaternionStateManager::reset() {
    last_valid_quaternion_.reset();
    sign_continuity_reference_.reset();
    intermediate_quaternion_reference_.reset();
    recovery_count_ = 0;
}

// ---------------------------------------------------------------------------
// State info snapshot
// ---------------------------------------------------------------------------
QuaternionStateInfo QuaternionStateManager::get_state_info() const {
    bool is_synchronized = false;
    if (!last_valid_quaternion_.has_value() &&
        !sign_continuity_reference_.has_value()) {
        is_synchronized = true;
    } else if (!last_valid_quaternion_.has_value() ||
               !sign_continuity_reference_.has_value()) {
        is_synchronized = false;
    } else {
        is_synchronized = (last_valid_quaternion_->isApprox(
            *sign_continuity_reference_, quat_norm_threshold_));
    }

    return {last_valid_quaternion_,
            sign_continuity_reference_,
            intermediate_quaternion_reference_,
            recovery_count_,
            max_recoveries_,
            is_synchronized};
}

}  // namespace jihad::math
