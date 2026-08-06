// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/math/quaternion_state.hpp — Stateful quaternion sign-continuity & recovery.
//
// Parity with 6DOF_v4_pure/dynamics/quaternion_state_manager.py.
//
// Manages two distinct states:
//   1. Recovery (last_valid_quaternion): fallback when norm→0 or NaN.
//   2. Sign continuity (sign_continuity_reference): keeps q/-q consistent
//      across frame transformations.
//   Plus a separate intermediate sign-continuity reference for frame-to-frame
//   quaternions (frame transforms produce a different rotation than body→frame).

#pragma once

#include "jihad/common/types.hpp"

#include <optional>
#include <stdexcept>

namespace jihad::math {

// ---------------------------------------------------------------------------
// Snapshot for debugging
// ---------------------------------------------------------------------------
struct QuaternionStateInfo {
    std::optional<Vector4> last_valid_quaternion;
    std::optional<Vector4> sign_continuity_reference;
    std::optional<Vector4> intermediate_quaternion_reference;
    int recovery_count = 0;
    int max_recoveries = 0;
    bool is_synchronized = false;
};

// ---------------------------------------------------------------------------
// QuaternionStateManager — single point of stateful sign continuity.
// ---------------------------------------------------------------------------
//
// IMPORTANT: This is the ONLY stateful sign-continuity application point.
// Stateless functions in quaternion.hpp must NOT internally apply sign
// continuity — that would cause double application.
class QuaternionStateManager {
   public:
    explicit QuaternionStateManager(
        int max_recoveries = 3,
        Scalar quat_norm_threshold = constants::QUAT_NORM_THRESHOLD);

    // Read-only accessors -----------------------------------------------------
    int max_recoveries() const noexcept { return max_recoveries_; }
    int recovery_count() const noexcept { return recovery_count_; }
    Scalar quat_norm_threshold() const noexcept { return quat_norm_threshold_; }

    // Validity checks ---------------------------------------------------------
    bool is_quaternion_valid(const Vector4& q) const;

    // Update the manager with a known-good quaternion. Returns true if accepted.
    bool update_valid_quaternion(const Vector4& q);

    // Recovery state ----------------------------------------------------------
    std::optional<Vector4> get_recovery_quaternion() const;

    // Sign continuity ---------------------------------------------------------
    std::optional<Vector4> get_sign_continuity_reference() const;
    void set_sign_continuity_reference(const Vector4& q);
    void reset_sign_continuity_reference();

    // Apply sign continuity using the stored reference; if no ref exists,
    // q becomes the new reference (q is returned unchanged in that case).
    Vector4 apply_sign_continuity(const Vector4& q);

    // Intermediate sign continuity (separate ref for frame-to-frame quats).
    std::optional<Vector4> get_intermediate_quaternion_reference() const;
    void set_intermediate_quaternion_reference(const Vector4& q);
    void reset_intermediate_quaternion_reference();
    Vector4 apply_intermediate_sign_continuity(const Vector4& q);

    // Recovery ---------------------------------------------------------------
    struct RecoveryResult {
        bool is_allowed;          // false → exceeded max_recoveries
        int recovery_count;       // updated counter
        Vector4 recovery_quat;    // the quaternion to apply
    };

    // Atomic recovery: increments count, returns recovery quaternion, syncs refs.
    // If no history available and identity_fallback=true, returns identity.
    // If identity_fallback=false and no history, throws std::runtime_error.
    [[nodiscard]] RecoveryResult perform_recovery(bool identity_fallback = true);

    void reset_recovery_count() noexcept { recovery_count_ = 0; }

    // Sync all refs (sign continuity + last valid + intermediate) after recovery.
    void synchronize_from_recovery(const Vector4& recovery_q);

    // Reset all state to initial values.
    void reset();

    // Snapshot for debugging.
    QuaternionStateInfo get_state_info() const;

   private:
    int max_recoveries_;
    Scalar quat_norm_threshold_;

    std::optional<Vector4> last_valid_quaternion_;
    std::optional<Vector4> sign_continuity_reference_;
    std::optional<Vector4> intermediate_quaternion_reference_;
    int recovery_count_ = 0;
};

}  // namespace jihad::math
