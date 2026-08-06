// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/common/types.hpp — Core type aliases for the JIHAD GNC engine.
//
// @req: none — this header declares pure type aliases (Scalar, Vector3, …) with
//       no behaviour to require; it is foundational to every flight TU. Rule #22
//       @req exemption documented here (no SR-bearing logic lives in this file).
//
// Conventions:
//   - All angles in radians unless explicitly named *_deg.
//   - Quaternion = scalar-first [w, x, y, z] (matches Python quaternion_utils.py).
//   - Frames: NED (North-East-Down launch tangent), Body, ECEF, ECI.
//   - Floating point: double everywhere (matches Python float64).
//   - No dynamic allocation in hot paths — all vectors/matrices fixed-size.
//
// Include policy (Rule #15 — minimise transitive includes):
//   This header pulls <Eigen/Core> (Matrix, used directly here) plus
//   <Eigen/Geometry> (Vector3::cross() and Quaternion/AngleAxis are pervasive
//   vector-math ops across the whole GNC engine, so they belong to the shared
//   vocabulary). It deliberately does NOT pull the heavy linear-algebra solver
//   modules — a TU that needs a matrix decomposition (.inverse / .ldlt / .llt /
//   QR / SVD / eigenvalues) must include the relevant <Eigen/...> header (e.g.
//   <Eigen/Dense>) itself, not lean on this foundational header for it.
//
// Eigen alignment note (consumer awareness):
//   Vector4 (32 B), Matrix4 (128 B) and Vector6 (48 B) are 16-byte-aligned,
//   fixed-size vectorizable types. A heap-allocated class that stores one of
//   them by value — or an STL container of them — needs
//   EIGEN_MAKE_ALIGNED_OPERATOR_NEW (as a member) or Eigen::aligned_allocator
//   (as a container allocator). Vector3 (24 B) and Matrix3 (72 B) are not
//   over-aligned (Eigen does not vectorize them), so they need no special care.
//
// Reference parity with Python: dynamics/quaternion_utils.py, gnc/types.py.

#pragma once

#include <Eigen/Core>
#include <Eigen/Geometry>  // Vector3::cross(), Quaternion, AngleAxis (pervasive in GNC)

namespace jihad {

// ---------------------------------------------------------------------------
// Numeric type aliases — everything double for Python parity
// ---------------------------------------------------------------------------
using Scalar = double;

using Vector3 = Eigen::Matrix<Scalar, 3, 1>;
// Vector4 also serves as quaternion storage [w, x, y, z]. The engine has no
// distinct compile-time Quaternion type on purpose: every quaternion is a
// Vector4 so the wire/ABI stays bit-exact with Python float64[4]. Treat a
// Vector4 as a quaternion only through jihad/math/quaternion.hpp (multiply,
// normalize, conjugate, R↔q) — those functions own quaternion semantics.
using Vector4 = Eigen::Matrix<Scalar, 4, 1>;  // also quaternion storage [w,x,y,z]
using Vector6 = Eigen::Matrix<Scalar, 6, 1>;
using Matrix3 = Eigen::Matrix<Scalar, 3, 3>;
using Matrix4 = Eigen::Matrix<Scalar, 4, 4>;

// ---------------------------------------------------------------------------
// Numerical thresholds — single source of truth (parity with Python)
// ---------------------------------------------------------------------------
namespace constants {

// Quaternion normalization checks (from Python: DEFAULT_QUAT_NORM_THRESHOLD)
constexpr Scalar QUAT_NORM_THRESHOLD = 1e-10;

// Vector normalization (degenerate cases)
constexpr Scalar VECTOR_NORM_THRESHOLD = 1e-9;

// Cross product checks (near-parallel vectors)
constexpr Scalar CROSS_PRODUCT_THRESHOLD = 1e-6;

// Standard gravity (m/s^2)
constexpr Scalar G0 = 9.80665;

// Pi (matches Python's math.pi to last bit on IEEE 754 double)
constexpr Scalar PI = 3.14159265358979323846;

}  // namespace constants

// ---------------------------------------------------------------------------
// Identity values
// ---------------------------------------------------------------------------
inline Vector4 IdentityQuat() {
    return Vector4(1.0, 0.0, 0.0, 0.0);
}

}  // namespace jihad
