// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/nav/alignment.hpp — Initial INS alignment (leveling + gyrocompassing
// + transfer alignment).
//
// Three modes:
//
// 1) **Coarse leveling** — from a stationary accelerometer reading, recover
//    roll & pitch by aligning measured gravity with NED-down. Heading is
//    NOT observable from gravity alone.
//
// 2) **Gyrocompassing** — from stationary accel + gyro, recover heading
//    by detecting Earth's rotation rate component projected onto the body
//    frame. Requires fine gyros (< 5 deg/hr drift) and ~ 2-5 minutes soak.
//
// 3) **Transfer alignment** — copy a master INS attitude/position into a
//    slave INS and add a small misalignment estimate. Used for missile
//    eject-from-aircraft scenarios; here we provide a clean API.
//
// 4) **Magnetic heading** — fast heading reference using compass + WMM
//    declination. Lower accuracy than gyrocompassing but works in seconds.
//
// All functions stateless.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::nav {

// Result of an alignment attempt.
struct InitialAlignment {
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    Vector4 quaternion_body_to_ned{1.0, 0.0, 0.0, 0.0};   // scalar-first
    Scalar roll_rad = 0.0;
    Scalar pitch_rad = 0.0;
    Scalar yaw_rad = 0.0;
    Scalar attitude_uncertainty_rad = 0.0;   // 1-sigma estimate
    bool   ok = false;
    bool   heading_observable = false;       // true if yaw was estimated
};

// ---------------------------------------------------------------------------
// Coarse leveling (roll, pitch from accel only)
// ---------------------------------------------------------------------------
// Inputs:
//   accel_body_m_s2 : averaged accelerometer reading while stationary (m/s²)
//   yaw_rad         : known/assumed yaw (e.g. from compass, or 0 placeholder)
// Returns roll, pitch, with yaw = yaw_rad (heading not observable from gravity).
//
// Convention: body-Z down, gravity NED = [0,0,+g]. accel reads g_body when
// at rest (i.e. accel = R^T · [0, 0, +g]).
InitialAlignment coarse_level(const Vector3& accel_body_m_s2,
                              Scalar yaw_rad = 0.0);

// ---------------------------------------------------------------------------
// Gyrocompassing — heading from Earth-rotation observation.
// ---------------------------------------------------------------------------
// Inputs:
//   accel_body_m_s2 : averaged accel during static soak (m/s²)
//   gyro_body_rad_s : averaged gyro during same soak (rad/s)
//                     This must be the *true* angular rate signal — i.e.
//                     bias-compensated. The bias is subtracted by caller via
//                     calibration::GyroBiasModel::evaluate().
//   latitude_rad    : geodetic latitude (rad)
//
// Theory:
//   gyro reads ω_body = R^T · (ω_earth_ned)  (vehicle stationary)
//   ω_earth_ned at latitude φ = ω_E · [cos(φ), 0, -sin(φ)] (NED)
//   So heading = atan2(-ω_y_body, ω_x_body) - φ-induced terms.
//   We use the standard solution with both accel + gyro to disambiguate.
//
// Returns the full attitude (roll, pitch, yaw) with heading_observable=true.
// If the latitude is too close to ±90° (|φ| > 80°) heading becomes weakly
// observable; we return ok=false in that case.
InitialAlignment gyrocompass(const Vector3& accel_body_m_s2,
                             const Vector3& gyro_body_rad_s,
                             Scalar latitude_rad);

// ---------------------------------------------------------------------------
// Magnetic heading from compass + WMM declination.
// ---------------------------------------------------------------------------
// Inputs:
//   accel_body_m_s2  : for leveling
//   mag_body_nt      : magnetometer reading (any consistent units; only
//                      direction matters)
//   declination_rad  : WMM declination at current location (rad, east of north
//                      positive)
//
// Computes roll, pitch by leveling, then yaw by horizontal-plane tilt-
// compensated heading and corrects with declination:
//   yaw_true = yaw_magnetic + declination
//
// heading_observable = true on success.
InitialAlignment magnetic_heading(const Vector3& accel_body_m_s2,
                                  const Vector3& mag_body_nt,
                                  Scalar declination_rad);

// ---------------------------------------------------------------------------
// Transfer alignment — slave gets master's nominal attitude + small offset.
// ---------------------------------------------------------------------------
// Use case: rocket on launcher rail. Master INS = rail-mounted reference,
// slave INS = onboard rocket. Pre-launch the rocket's attitude is the
// rail's attitude.
//
// Inputs:
//   master_quat_body_to_ned  : master attitude (scalar-first)
//   misalignment_rad         : small Euler offset (roll, pitch, yaw) of
//                              slave w.r.t. master (rad)
//
// Output: slave attitude = master · (small_rotation_from_misalignment).
// attitude_uncertainty_rad set to ‖misalignment‖ as a soft bound.
InitialAlignment transfer_alignment(const Vector4& master_quat_body_to_ned,
                                    const Vector3& misalignment_rad);

}  // namespace jihad::nav
