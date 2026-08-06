// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/nav/lever_arm.hpp — Sensor lever-arm compensation.
//
// Sensors are not co-located with the IMU center (the body-frame origin).
// When the body rotates, a sensor at offset r from the IMU sees:
//
//   v_sensor_ned = v_imu_ned + R_body_to_ned · (omega × r)
//   p_sensor_ned = p_imu_ned + R_body_to_ned · r
//   a_sensor_body = a_imu_body + omega × (omega × r) + alpha × r
//
// where:
//   omega   = body-frame angular rate (rad/s)
//   alpha   = body-frame angular acceleration (rad/s²)
//   r       = sensor position relative to IMU, body frame (m)
//   R       = body→NED rotation matrix
//
// All operations are stateless, allocation-free, and bit-exact.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::nav {

// ---------------------------------------------------------------------------
// Position lever-arm: shift sensor position to IMU position (or vice-versa).
// ---------------------------------------------------------------------------
//   pos_sensor_ned = pos_imu_ned + R_body_to_ned · lever_body
// Inverse:
//   pos_imu_ned    = pos_sensor_ned - R_body_to_ned · lever_body
//
// Use compensate_position() to convert from sensor measurement to IMU center
// (e.g., GPS antenna at the nose — back-project to IMU origin).
Vector3 compensate_position(const Vector3& pos_sensor_ned,
                            const Matrix3& R_body_to_ned,
                            const Vector3& lever_body);

// Forward (project IMU to sensor location):
//   pos_sensor_ned = pos_imu_ned + R · lever_body
Vector3 project_position(const Vector3& pos_imu_ned,
                         const Matrix3& R_body_to_ned,
                         const Vector3& lever_body);

// ---------------------------------------------------------------------------
// Velocity lever-arm: GPS antenna sees IMU vel + ω × r rotated to NED.
// ---------------------------------------------------------------------------
//   v_sensor_ned = v_imu_ned + R · (omega × lever_body)
// To recover IMU velocity from a sensor reading:
//   v_imu_ned = v_sensor_ned - R · (omega × lever_body)
Vector3 compensate_velocity(const Vector3& vel_sensor_ned,
                            const Matrix3& R_body_to_ned,
                            const Vector3& omega_body,
                            const Vector3& lever_body);

Vector3 project_velocity(const Vector3& vel_imu_ned,
                         const Matrix3& R_body_to_ned,
                         const Vector3& omega_body,
                         const Vector3& lever_body);

// ---------------------------------------------------------------------------
// Specific-force (accelerometer) lever-arm.
// ---------------------------------------------------------------------------
// An accelerometer mounted at body offset r from the rotation center
// experiences additional centripetal + tangential terms:
//
//   a_sensor_body = a_imu_body + omega × (omega × r) + alpha × r
//
// Use compensate_specific_force() to recover the IMU-center sensed
// specific force from a remotely-mounted accel reading. alpha (angular
// accel) may be zero if not available — gives a bounded-error result.
Vector3 compensate_specific_force(const Vector3& accel_sensor_body,
                                  const Vector3& omega_body,
                                  const Vector3& alpha_body,
                                  const Vector3& lever_body);

Vector3 project_specific_force(const Vector3& accel_imu_body,
                               const Vector3& omega_body,
                               const Vector3& alpha_body,
                               const Vector3& lever_body);

// ---------------------------------------------------------------------------
// SensorMounting — full mounting description (offset + alignment).
// ---------------------------------------------------------------------------
// Some sensors (mag, pitot) are mounted with a small misalignment relative
// to the body frame. This struct bundles the position offset (lever) and
// a 3x3 rotation R_sensor_to_body that converts a vector measured in the
// sensor frame to the body frame.
//
//   v_body = R_sensor_to_body * v_sensor
struct SensorMounting {
    Vector3 lever_body{Vector3::Zero()};               // offset, body frame, m
    Matrix3 R_sensor_to_body{Matrix3::Identity()};     // alignment rotation
};

// Apply sensor-to-body rotation only (vector quantities like mag field).
inline Vector3 rotate_to_body(const SensorMounting& mount,
                              const Vector3& v_sensor) {
    return mount.R_sensor_to_body * v_sensor;
}

}  // namespace jihad::nav
