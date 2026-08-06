// SPDX-License-Identifier: Apache-2.0
// jihad/nav/alignment.cpp — Initial INS alignment routines.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): Initial attitude alignment is a pre-flight
// requirement for any inertial-aided estimator regardless of the EKF/UKF
// flavour selected for cruise.

#include "jihad/nav/alignment.hpp"

#include "jihad/math/geodesy.hpp"      // wgs84::OMEGA_E
#include "jihad/math/quaternion.hpp"   // euler_to_quaternion

#include <cmath>

namespace jihad::nav {

namespace {

// Build attitude from roll, pitch, yaw via existing math::euler_to_quaternion.
inline InitialAlignment make_result(Scalar roll, Scalar pitch, Scalar yaw,
                                    Scalar uncertainty,
                                    bool ok, bool yaw_observable) {
    InitialAlignment a;
    a.roll_rad = roll;
    a.pitch_rad = pitch;
    a.yaw_rad = yaw;
    a.attitude_uncertainty_rad = uncertainty;
    a.ok = ok;
    a.heading_observable = yaw_observable;
    a.quaternion_body_to_ned = math::euler_to_quaternion(roll, pitch, yaw);
    return a;
}

}  // namespace

// ---------------------------------------------------------------------------
// Coarse leveling
// ---------------------------------------------------------------------------
InitialAlignment coarse_level(const Vector3& accel_body_m_s2, Scalar yaw_rad) {
    // accel = R^T · [0, 0, +g]_NED  (body-Z-down convention; at rest accel
    // reads +g along body-down direction).
    // Decompose: roll ≈ atan2(a_y, a_z), pitch ≈ atan2(-a_x, sqrt(a_y² + a_z²))
    const Scalar ax = accel_body_m_s2(0);
    const Scalar ay = accel_body_m_s2(1);
    const Scalar az = accel_body_m_s2(2);

    const Scalar norm = std::sqrt(ax * ax + ay * ay + az * az);
    if (norm < 1e-3) {
        return make_result(0, 0, yaw_rad, 0.5 * constants::PI, false, false);
    }

    const Scalar pitch = std::atan2(-ax, std::sqrt(ay * ay + az * az));
    const Scalar roll  = std::atan2(ay, az);

    // Uncertainty estimate: tilt error ~ accel_noise / |g|.
    // Caller can override with their measured σ_a.
    Scalar uncertainty = 0.0;   // 0 means "use caller's accel_noise estimate"
    return make_result(roll, pitch, yaw_rad, uncertainty, true, false);
}

// ---------------------------------------------------------------------------
// Gyrocompassing
// ---------------------------------------------------------------------------
InitialAlignment gyrocompass(const Vector3& accel_body_m_s2,
                             const Vector3& gyro_body_rad_s,
                             Scalar latitude_rad) {
    // Step 1: level using accel.
    InitialAlignment leveled = coarse_level(accel_body_m_s2, 0.0);
    if (!leveled.ok) return leveled;

    // Heading observability check — at high latitudes, ω_E·cos(φ) → 0.
    if (std::fabs(latitude_rad) > 80.0 * constants::PI / 180.0) {
        leveled.heading_observable = false;
        leveled.ok = false;
        leveled.attitude_uncertainty_rad = 0.5 * constants::PI;
        return leveled;
    }

    // Step 2: rotate gyro into level (NE-tangent) frame using roll, pitch.
    //   gyro_level = R_level_from_body · gyro_body
    // R_level_from_body = R_y(pitch) · R_x(roll) -- inverse of the body
    // attitude with yaw=0.
    const Scalar cr = std::cos(leveled.roll_rad);
    const Scalar sr = std::sin(leveled.roll_rad);
    const Scalar cp = std::cos(leveled.pitch_rad);
    const Scalar sp = std::sin(leveled.pitch_rad);

    Matrix3 R_level_from_body;
    // rotation matrix R_NE_to_body (with yaw=0) is:
    //   [cp,  sr*sp,   cr*sp ]
    //   [0 ,  cr   ,  -sr    ]
    //   [-sp, sr*cp,   cr*cp ]
    // Its transpose is R_body_to_NE-with-yaw-0 = R_level_from_body.
    R_level_from_body <<  cp, 0, -sp,
                          sr*sp, cr, sr*cp,
                          cr*sp, -sr, cr*cp;

    Vector3 gyro_level = R_level_from_body * gyro_body_rad_s;

    // Step 3: in NE-frame (with yaw=0 placeholder), Earth-rate measured by a
    // perfectly aligned gyro is:
    //   ω_NE = ω_E · [cos(φ), 0, -sin(φ)]  (N component, E=0, D component)
    // After rotating by yaw ψ about D axis, the gyro level reading is:
    //   gyro_level = R_z(ψ) · [ω_E·cos(φ), 0, -ω_E·sin(φ)]
    //              = [ω_E·cos(φ)·cos(ψ), -ω_E·cos(φ)·sin(ψ), -ω_E·sin(φ)]
    //
    // From the (x, y) components of gyro_level we solve:
    //   ψ = atan2(-y, x)        (where x=ω_E·cos(φ)·cos(ψ), y=-ω_E·cos(φ)·sin(ψ))
    const Scalar yaw = std::atan2(-gyro_level(1), gyro_level(0));

    // Uncertainty:  σ_yaw ≈ σ_gyro / (ω_E · cos(φ))
    // We don't know σ_gyro here; caller can compute or interpret as soft hint.
    const Scalar omega_h = math::wgs84::OMEGA_E * std::cos(latitude_rad);
    const Scalar uncertainty = (omega_h > 0.0)
        ? std::fabs(gyro_level(0) - omega_h) / (omega_h + 1e-12)
        : 0.0;

    return make_result(leveled.roll_rad, leveled.pitch_rad, yaw,
                       uncertainty, true, true);
}

// ---------------------------------------------------------------------------
// Magnetic heading
// ---------------------------------------------------------------------------
InitialAlignment magnetic_heading(const Vector3& accel_body_m_s2,
                                  const Vector3& mag_body_nt,
                                  Scalar declination_rad) {
    InitialAlignment leveled = coarse_level(accel_body_m_s2, 0.0);
    if (!leveled.ok) return leveled;

    const Scalar cr = std::cos(leveled.roll_rad);
    const Scalar sr = std::sin(leveled.roll_rad);
    const Scalar cp = std::cos(leveled.pitch_rad);
    const Scalar sp = std::sin(leveled.pitch_rad);

    // Tilt-compensated horizontal mag components.
    //   X_h =  Mx · cos(p) + My · sin(r)·sin(p) + Mz · cos(r)·sin(p)
    //   Y_h =                    My · cos(r)    - Mz · sin(r)
    const Scalar Xh = mag_body_nt(0) * cp
                    + mag_body_nt(1) * sr * sp
                    + mag_body_nt(2) * cr * sp;
    const Scalar Yh = mag_body_nt(1) * cr - mag_body_nt(2) * sr;

    Scalar yaw_mag = std::atan2(-Yh, Xh);
    Scalar yaw_true = yaw_mag + declination_rad;

    // Wrap yaw to [-π, π]
    while (yaw_true >  constants::PI) yaw_true -= 2.0 * constants::PI;
    while (yaw_true < -constants::PI) yaw_true += 2.0 * constants::PI;

    return make_result(leveled.roll_rad, leveled.pitch_rad, yaw_true,
                       0.5 * constants::PI / 180.0, true, true);  // ~0.5° default
}

// ---------------------------------------------------------------------------
// Transfer alignment
// ---------------------------------------------------------------------------
InitialAlignment transfer_alignment(const Vector4& master_quat_body_to_ned,
                                    const Vector3& misalignment_rad) {
    // Build small-rotation quaternion from roll/pitch/yaw misalignment
    // (assumed small, < 0.1 rad ≈ 6°).
    Vector4 q_misalign = math::euler_to_quaternion(
        misalignment_rad(0), misalignment_rad(1), misalignment_rad(2));

    // Slave quaternion = master ⊗ q_misalign  (apply small offset in body frame)
    Vector4 q_slave = math::quaternion_multiply(master_quat_body_to_ned, q_misalign);

    auto e = math::quaternion_to_euler(q_slave);
    InitialAlignment a;
    a.quaternion_body_to_ned = q_slave;
    a.roll_rad  = e.roll;
    a.pitch_rad = e.pitch;
    a.yaw_rad   = e.yaw;
    a.attitude_uncertainty_rad = misalignment_rad.norm();
    a.ok = true;
    a.heading_observable = true;
    return a;
}

}  // namespace jihad::nav
