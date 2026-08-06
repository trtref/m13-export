// SPDX-License-Identifier: Apache-2.0
// jihad/nav/lever_arm.cpp — Sensor lever-arm compensation.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): Lever-arm compensation is a sensor-geometry
// primitive needed by every navigation stack — IMU / GPS / pitot offsets
// from the CG are baked into every rocket regardless of mission.

#include "jihad/nav/lever_arm.hpp"

namespace jihad::nav {

Vector3 compensate_position(const Vector3& pos_sensor_ned,
                            const Matrix3& R_body_to_ned,
                            const Vector3& lever_body) {
    return pos_sensor_ned - R_body_to_ned * lever_body;
}

Vector3 project_position(const Vector3& pos_imu_ned,
                         const Matrix3& R_body_to_ned,
                         const Vector3& lever_body) {
    return pos_imu_ned + R_body_to_ned * lever_body;
}

Vector3 compensate_velocity(const Vector3& vel_sensor_ned,
                            const Matrix3& R_body_to_ned,
                            const Vector3& omega_body,
                            const Vector3& lever_body) {
    return vel_sensor_ned - R_body_to_ned * omega_body.cross(lever_body);
}

Vector3 project_velocity(const Vector3& vel_imu_ned,
                         const Matrix3& R_body_to_ned,
                         const Vector3& omega_body,
                         const Vector3& lever_body) {
    return vel_imu_ned + R_body_to_ned * omega_body.cross(lever_body);
}

Vector3 compensate_specific_force(const Vector3& accel_sensor_body,
                                  const Vector3& omega_body,
                                  const Vector3& alpha_body,
                                  const Vector3& lever_body) {
    // Centripetal: ω × (ω × r)
    const Vector3 centripetal = omega_body.cross(omega_body.cross(lever_body));
    // Tangential: α × r
    const Vector3 tangential  = alpha_body.cross(lever_body);
    return accel_sensor_body - centripetal - tangential;
}

Vector3 project_specific_force(const Vector3& accel_imu_body,
                               const Vector3& omega_body,
                               const Vector3& alpha_body,
                               const Vector3& lever_body) {
    const Vector3 centripetal = omega_body.cross(omega_body.cross(lever_body));
    const Vector3 tangential  = alpha_body.cross(lever_body);
    return accel_imu_body + centripetal + tangential;
}

}  // namespace jihad::nav
