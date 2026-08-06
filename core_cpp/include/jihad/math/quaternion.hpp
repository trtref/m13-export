// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: flight_essential

// jihad/math/quaternion.hpp — Quaternion utilities (parity with quaternion_utils.py)
//
// All quaternions are stored scalar-first: q = [w, x, y, z] (Vector4).
// Convention matches dynamics/quaternion_utils.py exactly so bit-exact tests pass.
//
// IMPORTANT for bit-exact parity with Python:
//   - We replicate the exact order of floating-point operations from the Python
//     implementation. Compilers must NOT reorder via -ffast-math or -ffp-contract=on.
//     The CMakeLists enforces -fno-fast-math and -ffp-contract=off.
//   - rotation_matrix_to_quaternion intentionally mirrors scipy's algorithm
//     (Shepperd / branch-on-largest-trace) used by quaternion_utils.py via
//     ScipyRotation.from_matrix. Pure NumPy/SciPy equivalent semantics.
//
// Public API mirrors the Python module names where possible.

#pragma once

#include "jihad/common/types.hpp"
#include <stdexcept>
#include <string>

namespace jihad::math {

// ---------------------------------------------------------------------------
// Exceptions
// ---------------------------------------------------------------------------
class DegenerateQuaternionError : public std::runtime_error {
   public:
    explicit DegenerateQuaternionError(const std::string& msg)
        : std::runtime_error(msg) {}
};

// ---------------------------------------------------------------------------
// Conversions: quaternion <-> Euler (radians)
// ---------------------------------------------------------------------------
// Returns (roll, pitch, yaw) in radians from scalar-first quaternion.
// Mirrors Python quaternion_utils.quaternion_to_euler.
struct EulerRPY {
    Scalar roll;
    Scalar pitch;
    Scalar yaw;
};

EulerRPY quaternion_to_euler(const Vector4& q);

// Build quaternion from Euler angles (radians).
// Mirrors Python quaternion_utils.euler_to_quaternion.
Vector4 euler_to_quaternion(Scalar roll, Scalar pitch, Scalar yaw);

// Build quaternion from Euler angles (degrees).
Vector4 degrees_to_quaternion(Scalar roll_deg, Scalar pitch_deg, Scalar yaw_deg);

// ---------------------------------------------------------------------------
// Algebra
// ---------------------------------------------------------------------------
// Hamilton product q1 ⊗ q2, scalar-first.
Vector4 quaternion_multiply(const Vector4& q1, const Vector4& q2);

// Conjugate [w, -x, -y, -z] (= inverse for unit quaternions).
Vector4 quaternion_conjugate(const Vector4& q);

// Exponential map: rotation vector δθ → unit quaternion (scalar-first).
//   q = [cos(θ/2), sin(θ/2)/θ · δθ]  where θ = ‖δθ‖
// Taylor expansion for ‖δθ‖ < 1e-8 avoids division by zero.
// Reference: Markley (2003) Eq. 21a; Diebel (2006) §7.3 Eq. 208.
Vector4 quaternion_exp(const Vector3& dtheta);

// Logarithmic map: unit quaternion → rotation vector δθ (axis-angle).
//   δθ = 2·atan2(‖v‖, |w|) · v/‖v‖  where v = q[1:3]
// Handles antipodal symmetry (q ≡ −q) via sign(w).
// Reference: Markley (2003) §"Attitude Error Representations"; Diebel (2006) §7.4 Eq. 221-223.
Vector3 quaternion_log(const Vector4& q);

// Spherical linear interpolation. t in [0, 1].
Vector4 quaternion_slerp(const Vector4& q1, const Vector4& q2, Scalar t);

// ---------------------------------------------------------------------------
// Sign continuity
// ---------------------------------------------------------------------------
// If dot(q_new, q_previous) < 0, return -q_new; else q_new.
// Pass nullptr when no previous quaternion exists.
Vector4 ensure_quaternion_sign_continuity(const Vector4& q_new,
                                          const Vector4* q_previous);

// ---------------------------------------------------------------------------
// Normalization
// ---------------------------------------------------------------------------
// Normalize to unit length. Throws DegenerateQuaternionError if norm < threshold.
Vector4 normalize_quaternion(
    const Vector4& q,
    Scalar quat_norm_threshold = constants::QUAT_NORM_THRESHOLD);

// ---------------------------------------------------------------------------
// Rotation matrix conversions
// ---------------------------------------------------------------------------
// q -> 3x3 rotation matrix (body -> NED). Matches Python's matrix layout.
// Throws DegenerateQuaternionError on NaN/Inf or near-zero norm.
Matrix3 quaternion_to_rotation_matrix(const Vector4& q);

// q -> 3x3 rotation matrix without first projecting q onto the unit sphere.
// This explicit diagnostic variant consumes raw quaternion coefficients in
// the direction-cosine formula. It is not the general runtime default.
Matrix3 quaternion_to_rotation_matrix_preserve_norm(const Vector4& q);

// 3x3 rotation matrix -> quaternion (scalar-first). No sign continuity applied.
// Returns identity quaternion on non-finite input.
// Algorithm mirrors scipy.spatial.transform.Rotation.from_matrix (Shepperd-style):
//   choose the largest of (1+trace, 1+R00-R11-R22, 1+R11-R00-R22, 1+R22-R00-R11),
//   compute corresponding largest component, derive the others.
Vector4 rotation_matrix_to_quaternion_raw(
    const Matrix3& R,
    Scalar quat_norm_threshold = constants::QUAT_NORM_THRESHOLD);

// Alias (matches Python: rotation_matrix_to_quaternion).
inline Vector4 rotation_matrix_to_quaternion(
    const Matrix3& R,
    Scalar quat_norm_threshold = constants::QUAT_NORM_THRESHOLD) {
    return rotation_matrix_to_quaternion_raw(R, quat_norm_threshold);
}

// ---------------------------------------------------------------------------
// Velocity-aligned quaternion
// ---------------------------------------------------------------------------
// Compute body-X aligned with velocity_ned (NED frame).
// previous_quaternion may be nullptr (no previous state).
// Mirrors compute_velocity_aligned_quaternion in Python (apply_sign_continuity defaults
// true).
Vector4 compute_velocity_aligned_quaternion(
    const Vector3& velocity_ned,
    const Vector4* previous_quaternion = nullptr,
    Scalar min_airspeed_m_s = 50.0,
    Scalar quat_norm_threshold = constants::QUAT_NORM_THRESHOLD,
    Scalar vector_norm_threshold = constants::VECTOR_NORM_THRESHOLD,
    bool apply_sign_continuity = true);

}  // namespace jihad::math
