// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/math/gravity.hpp — Gravity models (constant, Somigliana, J2, J2-J3-J4).
//
// Pure stateless functions. Parity with EarthModel.gravity_* methods in
// 6DOF_v4_pure/dynamics/equations_of_motion.py.
//
// All "force" variants return Newtons in NED frame (positive Down) given mass.
// All "acceleration" variants return m/s^2 in the frame indicated by the name.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::math {

// ---------------------------------------------------------------------------
// Force in NED (Newtons) — gravity = (0, 0, +g_eff*mass) for "down-positive"
// ---------------------------------------------------------------------------

// g = G0 (constant 9.80665 m/s^2). Force in NED = (0, 0, G0 * mass).
Vector3 gravity_constant(Scalar mass);

// Somigliana surface gravity model (lat-dependent) with inverse-square altitude
// correction. Force in NED.
Vector3 gravity_somigliana(Scalar lat, Scalar alt, Scalar mass);

// J2 perturbation gravity. Input position in ECEF (m). Output force in NED.
Vector3 gravity_j2(const Vector3& pos_ecef, Scalar mass);

// J2-J3-J4 zonal harmonics gravity. ECEF input, NED output.
Vector3 gravity_j2_j3_j4(const Vector3& pos_ecef, Scalar mass);

// ---------------------------------------------------------------------------
// Acceleration in ECEF (m/s^2)
// ---------------------------------------------------------------------------

// Compute gravity acceleration in ECEF for the chosen model.
// `model` is one of "constant", "j2", "j2_j3_j4".
Vector3 gravity_ecef(const Vector3& pos_ecef, const char* model);

// ---------------------------------------------------------------------------
// Coriolis / centrifugal (ECEF)
// ---------------------------------------------------------------------------

// Coriolis acceleration in ECEF: a = -2 ω × v.
Vector3 coriolis_acceleration(const Vector3& vel_ecef);

// Centrifugal acceleration in ECEF: a = -ω × (ω × r).
Vector3 centrifugal_acceleration(const Vector3& pos_ecef);

}  // namespace jihad::math
