// SPDX-License-Identifier: Apache-2.0
// jihad/math/quaternion.cpp — Implementation parity with quaternion_utils.py.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): Quaternion math primitives are linked into every
// flight binary regardless of which controller / estimator / guidance the
// operator selects. Used by EKF15/22, alignment, three-loop autopilot, etc.
//
// Bit-exact strategy (validated by tests):
//   - Use the SAME order of arithmetic operations as the Python source.
//   - Use std::sqrt / std::sin / std::cos / std::atan2 / std::asin which are
//     IEEE-754 compliant on glibc and match NumPy on Linux x86-64.
//   - Disable FMA / fast-math via CMake compile flags (-ffp-contract=off).
//
// References:
//   - Original: 6DOF_v4_pure/dynamics/quaternion_utils.py (414 lines)
//   - Plan: /home/yoga/.windsurf/plans/cpp-conversion-plan-c6f66b.md (Phase 0)
//   - Sign convention: scalar-first [w, x, y, z]

#include "jihad/math/quaternion.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::math {

using jihad::constants::CROSS_PRODUCT_THRESHOLD;
using jihad::constants::QUAT_NORM_THRESHOLD;
using jihad::constants::VECTOR_NORM_THRESHOLD;

// ---------------------------------------------------------------------------
// Helper: copysign matching Python np.copysign
// ---------------------------------------------------------------------------
namespace {

inline Scalar copysign_py(Scalar magnitude, Scalar sign) {
    // np.copysign(x, y) returns |x| with sign of y (same as IEEE 754 copysign).
    return std::copysign(magnitude, sign);
}

}  // namespace

// ---------------------------------------------------------------------------
// Conversions: quaternion -> Euler
// ---------------------------------------------------------------------------
EulerRPY quaternion_to_euler(const Vector4& q) {
    const Scalar q0 = q(0);
    const Scalar q1 = q(1);
    const Scalar q2 = q(2);
    const Scalar q3 = q(3);

    // Roll (x-axis rotation)
    const Scalar sinr_cosp = 2.0 * (q0 * q1 + q2 * q3);
    const Scalar cosr_cosp = 1.0 - 2.0 * (q1 * q1 + q2 * q2);
    const Scalar roll = std::atan2(sinr_cosp, cosr_cosp);

    // Pitch (y-axis rotation)
    const Scalar sinp = 2.0 * (q0 * q2 - q3 * q1);
    Scalar pitch{};
    if (std::abs(sinp) >= 1.0) {
        pitch = copysign_py(constants::PI / 2.0, sinp);
    } else {
        pitch = std::asin(sinp);
    }

    // Yaw (z-axis rotation)
    const Scalar siny_cosp = 2.0 * (q0 * q3 + q1 * q2);
    const Scalar cosy_cosp = 1.0 - 2.0 * (q2 * q2 + q3 * q3);
    const Scalar yaw = std::atan2(siny_cosp, cosy_cosp);

    return {roll, pitch, yaw};
}

// ---------------------------------------------------------------------------
// Conversions: Euler -> quaternion
// ---------------------------------------------------------------------------
Vector4 euler_to_quaternion(Scalar roll, Scalar pitch, Scalar yaw) {
    const Scalar cy = std::cos(yaw * 0.5);
    const Scalar sy = std::sin(yaw * 0.5);
    const Scalar cp = std::cos(pitch * 0.5);
    const Scalar sp = std::sin(pitch * 0.5);
    const Scalar cr = std::cos(roll * 0.5);
    const Scalar sr = std::sin(roll * 0.5);

    Vector4 q;
    q(0) = cr * cp * cy + sr * sp * sy;
    q(1) = sr * cp * cy - cr * sp * sy;
    q(2) = cr * sp * cy + sr * cp * sy;
    q(3) = cr * cp * sy - sr * sp * cy;
    return q;
}

Vector4 degrees_to_quaternion(Scalar roll_deg, Scalar pitch_deg, Scalar yaw_deg) {
    // Use the same multiplier numpy uses: x * pi / 180 (no special pre-divided constant).
    const Scalar deg2rad = constants::PI / 180.0;
    return euler_to_quaternion(roll_deg * deg2rad,
                               pitch_deg * deg2rad,
                               yaw_deg * deg2rad);
}

// ---------------------------------------------------------------------------
// Algebra
// ---------------------------------------------------------------------------
Vector4 quaternion_multiply(const Vector4& q1, const Vector4& q2) {
    const Scalar w1 = q1(0), x1 = q1(1), y1 = q1(2), z1 = q1(3);
    const Scalar w2 = q2(0), x2 = q2(1), y2 = q2(2), z2 = q2(3);

    Vector4 r;
    r(0) = w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2;
    r(1) = w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2;
    r(2) = w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2;
    r(3) = w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2;
    return r;
}

Vector4 quaternion_conjugate(const Vector4& q) {
    return Vector4(q(0), -q(1), -q(2), -q(3));
}

Vector4 quaternion_exp(const Vector3& dtheta) {
    const Scalar theta = dtheta.norm();
    if (theta < 1e-8) {
        return Vector4(1.0,
                       0.5 * dtheta(0),
                       0.5 * dtheta(1),
                       0.5 * dtheta(2));
    }
    const Scalar half = 0.5 * theta;
    const Scalar c = std::cos(half);
    const Scalar s = std::sin(half) / theta;
    return Vector4(c, s * dtheta(0), s * dtheta(1), s * dtheta(2));
}

Vector3 quaternion_log(const Vector4& q) {
    const Scalar w = q(0);
    const Vector3 v(q(1), q(2), q(3));
    const Scalar vn = v.norm();
    if (vn < 1e-12) return Vector3::Zero();

    const Scalar abs_w = std::abs(w);
    if (abs_w >= 1.0 - 1e-12) {
        return 2.0 * v;
    }
    const Scalar theta = 2.0 * std::atan2(vn, abs_w);
    const Scalar sign  = (w >= 0.0) ? 1.0 : -1.0;
    return (sign * theta / vn) * v;
}

Vector4 quaternion_slerp(const Vector4& q1_in, const Vector4& q2_in, Scalar t) {
    Vector4 q1 = q1_in;
    Vector4 q2 = q2_in;

    Scalar dot = q1.dot(q2);
    if (dot < 0.0) {
        q2 = -q2;
        dot = -dot;
    }

    if (dot > 0.9995) {
        Vector4 result = q1 + t * (q2 - q1);
        return result / result.norm();
    }

    const Scalar dot_clamped = std::max<Scalar>(-1.0, std::min<Scalar>(1.0, dot));
    const Scalar theta_0 = std::acos(dot_clamped);
    const Scalar theta = theta_0 * t;

    const Scalar sin_theta = std::sin(theta);
    const Scalar sin_theta_0 = std::sin(theta_0);

    const Scalar s1 = std::cos(theta) - dot * sin_theta / sin_theta_0;
    const Scalar s2 = sin_theta / sin_theta_0;

    Vector4 result = s1 * q1 + s2 * q2;
    return result / result.norm();
}

// ---------------------------------------------------------------------------
// Sign continuity
// ---------------------------------------------------------------------------
Vector4 ensure_quaternion_sign_continuity(const Vector4& q_new,
                                          const Vector4* q_previous) {
    if (q_previous != nullptr && q_new.dot(*q_previous) < 0.0) {
        return -q_new;
    }
    return q_new;
}

// ---------------------------------------------------------------------------
// Normalization
// ---------------------------------------------------------------------------
Vector4 normalize_quaternion(const Vector4& q, Scalar quat_norm_threshold) {
    const Scalar n = q.norm();
    if (n < quat_norm_threshold) {
        JIHAD_THROW_OR_TRAP(DegenerateQuaternionError(
            "Quaternion norm " + std::to_string(n) + " below threshold " +
            std::to_string(quat_norm_threshold)));
    }
    return q / n;
}

// ---------------------------------------------------------------------------
// q -> rotation matrix (body -> NED)
// ---------------------------------------------------------------------------
Matrix3 quaternion_to_rotation_matrix(const Vector4& q_in) {
    if (!q_in.allFinite()) {
        JIHAD_THROW_OR_TRAP(DegenerateQuaternionError(
            "Quaternion contains NaN or Inf values."));
    }
    const Scalar q_norm = q_in.norm();
    if (q_norm < QUAT_NORM_THRESHOLD) {
        JIHAD_THROW_OR_TRAP(DegenerateQuaternionError(
            "Quaternion norm " + std::to_string(q_norm) +
            " below threshold " + std::to_string(QUAT_NORM_THRESHOLD)));
    }

    // Normalize for numerical stability — same operation order as Python.
    const Scalar q0 = q_in(0) / q_norm;
    const Scalar q1 = q_in(1) / q_norm;
    const Scalar q2 = q_in(2) / q_norm;
    const Scalar q3 = q_in(3) / q_norm;

    Matrix3 R;
    // Row 0
    R(0, 0) = 1.0 - 2.0 * (q2 * q2 + q3 * q3);
    R(0, 1) = 2.0 * (q1 * q2 - q0 * q3);
    R(0, 2) = 2.0 * (q1 * q3 + q0 * q2);
    // Row 1
    R(1, 0) = 2.0 * (q1 * q2 + q0 * q3);
    R(1, 1) = 1.0 - 2.0 * (q1 * q1 + q3 * q3);
    R(1, 2) = 2.0 * (q2 * q3 - q0 * q1);
    // Row 2
    R(2, 0) = 2.0 * (q1 * q3 - q0 * q2);
    R(2, 1) = 2.0 * (q2 * q3 + q0 * q1);
    R(2, 2) = 1.0 - 2.0 * (q1 * q1 + q2 * q2);
    return R;
}

Matrix3 quaternion_to_rotation_matrix_preserve_norm(const Vector4& q_in) {
    if (!q_in.allFinite()) {
        JIHAD_THROW_OR_TRAP(DegenerateQuaternionError(
            "Quaternion contains NaN or Inf values."));
    }
    const Scalar q_norm = q_in.norm();
    if (q_norm < QUAT_NORM_THRESHOLD) {
        JIHAD_THROW_OR_TRAP(DegenerateQuaternionError(
            "Quaternion norm " + std::to_string(q_norm) +
            " below threshold " + std::to_string(QUAT_NORM_THRESHOLD)));
    }

    const Scalar q0 = q_in(0);
    const Scalar q1 = q_in(1);
    const Scalar q2 = q_in(2);
    const Scalar q3 = q_in(3);
    const Scalar q00 = q0 * q0;
    const Scalar q11 = q1 * q1;
    const Scalar q22 = q2 * q2;
    const Scalar q33 = q3 * q3;

    Matrix3 R;
    R(0, 0) = q00 + q11 - q22 - q33;
    R(0, 1) = 2.0 * (q1 * q2 - q0 * q3);
    R(0, 2) = 2.0 * (q1 * q3 + q0 * q2);
    R(1, 0) = 2.0 * (q1 * q2 + q0 * q3);
    R(1, 1) = q00 - q11 + q22 - q33;
    R(1, 2) = 2.0 * (q2 * q3 - q0 * q1);
    R(2, 0) = 2.0 * (q1 * q3 - q0 * q2);
    R(2, 1) = 2.0 * (q2 * q3 + q0 * q1);
    R(2, 2) = q00 - q11 - q22 + q33;
    return R;
}

// ---------------------------------------------------------------------------
// Rotation matrix -> quaternion (Shepperd algorithm — scipy parity)
// ---------------------------------------------------------------------------
//
// scipy.spatial.transform.Rotation.from_matrix uses the algorithm of
// "Markley, F. L. (2008). Quaternion from rotation matrix" (essentially Shepperd):
// choose the index of the largest of:
//   {1 + Rxx + Ryy + Rzz, 1 + Rxx - Ryy - Rzz,
//    1 + Ryy - Rxx - Rzz, 1 + Rzz - Rxx - Ryy}
// then compute the corresponding component, then the others by symmetry.
// We replicate that here for parity.
Vector4 rotation_matrix_to_quaternion_raw(const Matrix3& R,
                                          Scalar quat_norm_threshold) {
    if (!R.allFinite()) {
        return IdentityQuat();
    }

    // SciPy returns [x, y, z, w]. We compute in xyzw then reorder to wxyz.
    const Scalar trace = R(0, 0) + R(1, 1) + R(2, 2);
    const Scalar d0 = 1.0 + trace;
    const Scalar d1 = 1.0 + R(0, 0) - R(1, 1) - R(2, 2);
    const Scalar d2 = 1.0 - R(0, 0) + R(1, 1) - R(2, 2);
    const Scalar d3 = 1.0 - R(0, 0) - R(1, 1) + R(2, 2);

    int idx = 0;
    Scalar dmax = d0;
    if (d1 > dmax) { idx = 1; dmax = d1; }
    if (d2 > dmax) { idx = 2; dmax = d2; }
    if (d3 > dmax) { idx = 3; dmax = d3; }

    Scalar qx{};
    Scalar qy{};
    Scalar qz{};
    Scalar qw{};
    if (idx == 0) {
        // Largest is the scalar (w-like) component
        qw = std::sqrt(dmax) * 0.5;
        const Scalar s = 0.25 / qw;
        qx = (R(2, 1) - R(1, 2)) * s;
        qy = (R(0, 2) - R(2, 0)) * s;
        qz = (R(1, 0) - R(0, 1)) * s;
    } else if (idx == 1) {
        qx = std::sqrt(dmax) * 0.5;
        const Scalar s = 0.25 / qx;
        qw = (R(2, 1) - R(1, 2)) * s;
        qy = (R(0, 1) + R(1, 0)) * s;
        qz = (R(0, 2) + R(2, 0)) * s;
    } else if (idx == 2) {
        qy = std::sqrt(dmax) * 0.5;
        const Scalar s = 0.25 / qy;
        qw = (R(0, 2) - R(2, 0)) * s;
        qx = (R(0, 1) + R(1, 0)) * s;
        qz = (R(1, 2) + R(2, 1)) * s;
    } else {
        qz = std::sqrt(dmax) * 0.5;
        const Scalar s = 0.25 / qz;
        qw = (R(1, 0) - R(0, 1)) * s;
        qx = (R(0, 2) + R(2, 0)) * s;
        qy = (R(1, 2) + R(2, 1)) * s;
    }

    // SciPy normalizes/canonicalizes to keep w >= 0 by convention; our Python uses
    // ScipyRotation.from_matrix(R).as_quat() with default canonical=False (older API),
    // so we mirror that: NO sign flip here. Sign continuity is applied externally.
    Vector4 q(qw, qx, qy, qz);

    const Scalar n = q.norm();
    if (n > quat_norm_threshold) {
        q = q / n;
    }
    return q;
}

// ---------------------------------------------------------------------------
// Velocity-aligned quaternion
// ---------------------------------------------------------------------------
Vector4 compute_velocity_aligned_quaternion(const Vector3& velocity_ned,
                                            const Vector4* previous_quaternion,
                                            Scalar min_airspeed_m_s,
                                            Scalar quat_norm_threshold,
                                            Scalar vector_norm_threshold,
                                            bool apply_sign_continuity) {
    auto fallback = [&]() -> Vector4 {
        if (previous_quaternion != nullptr) return *previous_quaternion;
        return IdentityQuat();
    };

    if (!velocity_ned.allFinite()) {
        return fallback();
    }

    const Scalar V = velocity_ned.norm();
    if (V < min_airspeed_m_s) {
        return fallback();
    }

    Vector3 x_hat = velocity_ned / V;
    Vector3 d_hat(0.0, 0.0, 1.0);

    Vector3 cross_dx = d_hat.cross(x_hat);
    Scalar cross_norm = cross_dx.norm();

    if (cross_norm < CROSS_PRODUCT_THRESHOLD) {
        Vector3 n_hat(1.0, 0.0, 0.0);
        cross_dx = n_hat.cross(x_hat);
        cross_norm = cross_dx.norm();

        if (cross_norm < CROSS_PRODUCT_THRESHOLD) {
            Vector3 e_hat(0.0, 1.0, 0.0);
            cross_dx = e_hat.cross(x_hat);
            cross_norm = cross_dx.norm();
        }
    }

    if (cross_norm < vector_norm_threshold) {
        return fallback();
    }

    Vector3 y_hat = cross_dx / cross_norm;
    Vector3 z_hat = x_hat.cross(y_hat);  // unused initial value, recomputed below

    // Gram-Schmidt re-orthonormalization
    y_hat = y_hat - x_hat * x_hat.dot(y_hat);
    const Scalar y_norm = y_hat.norm();
    if (y_norm > quat_norm_threshold) {
        y_hat = y_hat / y_norm;
    }
    z_hat = x_hat.cross(y_hat);
    const Scalar z_norm = z_hat.norm();
    if (z_norm > quat_norm_threshold) {
        z_hat = z_hat / z_norm;
    }

    Matrix3 R;
    R.col(0) = x_hat;
    R.col(1) = y_hat;
    R.col(2) = z_hat;

    if (!R.allFinite()) {
        return fallback();
    }

    Vector4 q = rotation_matrix_to_quaternion_raw(R, quat_norm_threshold);
    if (!q.allFinite()) {
        return fallback();
    }

    const Scalar q_norm = q.norm();
    if (q_norm > quat_norm_threshold) {
        q = q / q_norm;
    } else {
        return fallback();
    }

    if (apply_sign_continuity && previous_quaternion != nullptr) {
        if (q.dot(*previous_quaternion) < 0.0) {
            q = -q;
        }
    }

    return q;
}

}  // namespace jihad::math
