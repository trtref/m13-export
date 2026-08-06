/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/equations_of_motion.cpp — Newton-Euler derivative core impl.
//
// CATEGORY: flight_essential

#include "jihad/common/assert.hpp"
#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/math/geodesy.hpp"     // ecef_to_lla, rot_ecef_to_ned (J-GEO-ECEF true-integrator)
#include "jihad/math/gravity.hpp"     // coriolis_acceleration, centrifugal_acceleration (F-ENV-1)
#include "jihad/math/quaternion.hpp"

#include <Eigen/Dense>  // .colPivHouseholderQr() — explicit, not via common/types.hpp (Rule #15)
#include <cmath>
#include <stdexcept>

#include "jihad/dynamics/mass_properties.hpp"

namespace jihad::dynamics {

namespace {

bool any_nonfinite(const Vector4& v) {
    return !std::isfinite(v(0)) || !std::isfinite(v(1)) ||
           !std::isfinite(v(2)) || !std::isfinite(v(3));
}
bool any_nonfinite(const Vector3& v) {
    return !std::isfinite(v(0)) || !std::isfinite(v(1)) || !std::isfinite(v(2));
}

// Gravity acceleration in ECEF (m/s²) for the chosen model — the frame-honest
// companion to EarthModel::compute_gravity (which returns LOCAL-NED force).
// constant/j2/j2_j3_j4 route to the baseline-anchored math::gravity_ecef;
// Somigliana (γ_lat, surface) is evaluated in local-NED then rotated to ECEF
// (it already folds in centrifugal, so it is not used on the ecef apparent-force
// path — handled here only for completeness). No new geodesy math (Rule #36).
Vector3 gravity_accel_ecef(const Vector3& r_ecef,
                           jihad::dynamics::GravityModel model) {
    using jihad::dynamics::GravityModel;
    switch (model) {
        case GravityModel::Constant:
            return jihad::math::gravity_ecef(r_ecef, "constant");
        case GravityModel::J2:
            return jihad::math::gravity_ecef(r_ecef, "j2");
        case GravityModel::FiringFrameJ2:
            // This profile needs the authored launch origin and is evaluated
            // by RocketDynamics through EarthModel, never by this origin-free
            // helper.
            JIHAD_ASSERT(false);
            return Vector3::Zero();
        case GravityModel::J2J3J4:
            return jihad::math::gravity_ecef(r_ecef, "j2_j3_j4");
        case GravityModel::Somigliana: {
            const jihad::math::NavLLA lla = jihad::math::ecef_to_lla(r_ecef);
            // mass = 1 ⇒ the returned NED force IS the acceleration vector.
            const Vector3 g_local_ned =
                jihad::math::gravity_somigliana(lla.lat_rad, lla.alt_m, 1.0);
            return jihad::math::rot_ecef_to_ned(lla.lat_rad, lla.lon_rad)
                       .transpose() *
                   g_local_ned;
        }
    }
    return jihad::math::gravity_ecef(r_ecef, "constant");
}
}  // namespace

// ===========================================================================
// Construction
// ===========================================================================
RocketDynamics::RocketDynamics(RocketDynamicsConfig config,
                                const MassPropertiesModel* mass_model)
    : cfg_(std::move(config)),
      mass_model_owned_(nullptr),
      mass_model_(mass_model),
      earth_(cfg_.origin_lla, cfg_.gravity_model) {
    if (!mass_model_) {
        if (cfg_.mass_dry <= 0.0 ||
            (cfg_.Ixx <= 0.0 || cfg_.Iyy <= 0.0 || cfg_.Izz <= 0.0)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "RocketDynamics: mass_dry > 0 and positive diagonal inertia "
                "required when mass_model is null."));
        }
    }
}

RocketDynamics::RocketDynamics(
    RocketDynamicsConfig config,
    std::shared_ptr<const MassPropertiesModel> mass_model)
    : cfg_(std::move(config)),
      mass_model_owned_(std::move(mass_model)),
      mass_model_(mass_model_owned_.get()),
      earth_(cfg_.origin_lla, cfg_.gravity_model) {
    if (!mass_model_) {
        if (cfg_.mass_dry <= 0.0 ||
            (cfg_.Ixx <= 0.0 || cfg_.Iyy <= 0.0 || cfg_.Izz <= 0.0)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "RocketDynamics: mass_dry > 0 and positive diagonal inertia "
                "required when mass_model is null."));
        }
    }
}

// ===========================================================================
// Time-driven evaluators
// ===========================================================================
Scalar RocketDynamics::get_mass(Scalar t) const {
    if (mass_model_) return mass_model_->get_mass(t);
    if (t < cfg_.burn_time) {
        const Scalar mass_total = cfg_.mass_dry + cfg_.mass_propellant;
        const Scalar consumed = (cfg_.mass_propellant / cfg_.burn_time) * t;
        return mass_total - consumed;
    }
    return cfg_.mass_dry;
}

Matrix3 RocketDynamics::get_inertia_matrix(Scalar t) const {
    if (mass_model_) return mass_model_->get_inertia_matrix(t);
    Matrix3 I = Matrix3::Zero();
    I(0, 0) = cfg_.Ixx;
    I(1, 1) = cfg_.Iyy;
    I(2, 2) = cfg_.Izz;
    return I;
}

Matrix3 RocketDynamics::get_inertia_matrix_from_mass(Scalar current_mass) const {
    if (mass_model_) return mass_model_->get_inertia_matrix_from_mass(current_mass);
    Matrix3 I = Matrix3::Zero();
    I(0, 0) = cfg_.Ixx;
    I(1, 1) = cfg_.Iyy;
    I(2, 2) = cfg_.Izz;
    return I;
}

Scalar RocketDynamics::get_cg_location(Scalar t) const {
    if (mass_model_) return mass_model_->get_cg_location(t);
    return 0.0;
}

Vector3 RocketDynamics::gravity_force_ned(const Vector3& position_ned,
                                          Scalar mass) const {
    JIHAD_ASSERT(position_ned.allFinite());
    JIHAD_ASSERT(std::isfinite(mass));
    JIHAD_ASSERT(mass > 0.0);
    return cfg_.gravity_model == GravityModel::FiringFrameJ2
               ? earth_.compute_gravity(position_ned, mass,
                                        cfg_.gravity_model)
           : cfg_.frame_honest_gravity
               ? Vector3(mass * (earth_.C_ecef_to_ned() *
                                 gravity_accel_ecef(
                                     earth_.ned_to_ecef(position_ned),
                                     cfg_.gravity_model)))
               : earth_.compute_gravity(position_ned, mass,
                                        cfg_.gravity_model);
}

Scalar RocketDynamics::get_mass_flow_rate(Scalar t) const {
    if (mass_model_) return mass_model_->get_mass_flow_rate(t);
    if (t < cfg_.burn_time && cfg_.burn_time > 0.0) {
        return cfg_.mass_propellant / cfg_.burn_time;
    }
    return 0.0;
}

Matrix3 RocketDynamics::get_inertia_derivative(
    Scalar t, std::optional<Scalar> dt_opt) const {
    if (!mass_model_) return Matrix3::Zero();

    const Scalar dt = dt_opt.value_or(cfg_.inertia_derivative_dt);
    const Scalar transition_eps = 2.0 * dt;

    // Suppress İ near separation events.
    for (Scalar sep_t : mass_model_->separation_times()) {
        if (std::abs(t - sep_t) < transition_eps) return Matrix3::Zero();
    }
    // Suppress İ near per-stage burnout.
    for (int i = mass_model_->current_stage_idx(); i < mass_model_->num_stages();
         ++i) {
        const auto& stage_cfg = mass_model_->stage(i).config();
        const Scalar burn_t =
            mass_model_->stage_start_time(i) + mass_model_->stage(i).burn_time();
        if (std::abs(t - burn_t) < transition_eps) return Matrix3::Zero();
        // Depletion = end of thrust curve = stage_start + burn_time().
        // We treat burnout and depletion as the same instant for our pure-C++
        // model (no separate depletion_time in MassPropertiesModel).
        (void)stage_cfg;
    }

    const Matrix3 I_plus = mass_model_->get_inertia_matrix(t + dt);
    const Matrix3 I_minus = mass_model_->get_inertia_matrix(t - dt);
    Matrix3 I_dot = (I_plus - I_minus) / (2.0 * dt);

    const Scalar max_norm_cfg = cfg_.inertia_derivative_max_norm;
    if (max_norm_cfg < 0.0) {
        return I_dot;  // capping disabled
    }

    Scalar max_norm = max_norm_cfg;
    if (max_norm == 0.0) {
        // Auto: 10 * ||I|| / max(stage burn_time, 0.1)
        const Matrix3 I_now = mass_model_->get_inertia_matrix(t);
        const Scalar I_scale = I_now.norm();
        Scalar tau = 0.1;
        const auto& stage = mass_model_->stage(mass_model_->current_stage_idx());
        if (stage.burn_time() > 0.0) {
            tau = std::max(stage.burn_time(), 0.1);
        }
        max_norm = 10.0 * I_scale / tau;
    }

    const Scalar I_dot_mag = I_dot.norm();
    if (I_dot_mag > max_norm && I_dot_mag > 0.0) {
        I_dot *= (max_norm / I_dot_mag);
    }
    return I_dot;
}

Matrix3 RocketDynamics::get_inertia_derivative_from_mass(
    Scalar current_mass, Scalar mass_flow, Scalar dry_mass) const {
    if (!std::isfinite(current_mass) || !std::isfinite(mass_flow) ||
        !std::isfinite(dry_mass) || current_mass <= Scalar{0} ||
        mass_flow < Scalar{0} || dry_mass < Scalar{0}) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "RocketDynamics: mass-based inertia derivative inputs must be "
            "finite and physically non-negative."));
    }
    const Scalar dm = Scalar{0.01} * current_mass;
    if (mass_flow <= Scalar{0} || current_mass <= dry_mass + dm) {
        return Matrix3::Zero();
    }
    const Matrix3 inertia_lighter =
        get_inertia_matrix_from_mass(current_mass - dm);
    const Matrix3 inertia_heavier =
        get_inertia_matrix_from_mass(current_mass + dm);
    const Matrix3 inertia_derivative_per_kg =
        (inertia_heavier - inertia_lighter) / (Scalar{2} * dm);
    return inertia_derivative_per_kg * (-mass_flow);
}

// ===========================================================================
// Quaternion helpers
// ===========================================================================
Matrix3 RocketDynamics::quaternion_to_rotation_matrix(const Vector4& q) {
    return math::quaternion_to_rotation_matrix(q);
}

Vector4 RocketDynamics::quaternion_derivative(const Vector4& q,
        const Vector3& omega_body_relative_launch_ned) {
    if (any_nonfinite(q)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "RocketDynamics: quaternion contains NaN/Inf in derivative."));
    }
    if (any_nonfinite(omega_body_relative_launch_ned)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "RocketDynamics: omega contains NaN/Inf in derivative."));
    }
    // q is body→launch-fixed-NED and the stored rate is body relative to that
    // same frame.  Do not subtract Earth or transport rate here.  Doing so
    // would mix an inertial-rate formula into a relative-rate state and make a
    // zero-rate body rotate with respect to its Earth-fixed launcher.
    const Scalar wx = omega_body_relative_launch_ned(0);
    const Scalar wy = omega_body_relative_launch_ned(1);
    const Scalar wz = omega_body_relative_launch_ned(2);
    const Scalar q0 = q(0), q1 = q(1), q2 = q(2), q3 = q(3);
    Vector4 q_dot;
    q_dot(0) = 0.5 * (-wx * q1 - wy * q2 - wz * q3);
    q_dot(1) = 0.5 * (wx * q0 + wz * q2 - wy * q3);
    q_dot(2) = 0.5 * (wy * q0 - wz * q1 + wx * q3);
    q_dot(3) = 0.5 * (wz * q0 + wy * q1 - wx * q2);
    return q_dot;
}

Vector3 RocketDynamics::relative_angular_acceleration_body(
    const Matrix3& inertia_body_kg_m2,
    const Matrix3& inertia_derivative_body_kg_m2_s,
    const Vector3& omega_relative_body_rad_s,
    const Vector3& frame_omega_body_rad_s,
    const Vector3& total_moment_body_Nm,
    bool use_inertia_derivative) {
    if (!inertia_body_kg_m2.allFinite() ||
        !inertia_derivative_body_kg_m2_s.allFinite() ||
        !omega_relative_body_rad_s.allFinite() ||
        !frame_omega_body_rad_s.allFinite() ||
        !total_moment_body_Nm.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "RocketDynamics: rotating-frame angular RHS contains NaN/Inf."));
    }

    const Vector3 omega_inertial_body_rad_s =
        omega_relative_body_rad_s + frame_omega_body_rad_s;
    const Vector3 inertia_omega =
        inertia_body_kg_m2 * omega_inertial_body_rad_s;
    const Vector3 inertia_derivative_omega =
        use_inertia_derivative
            ? Vector3(
                  inertia_derivative_body_kg_m2_s *
                  omega_inertial_body_rad_s)
            : Vector3::Zero();
    const Vector3 rotating_basis_correction =
        inertia_body_kg_m2 *
        omega_relative_body_rad_s.cross(frame_omega_body_rad_s);
    const Vector3 rhs =
        total_moment_body_Nm -
        omega_inertial_body_rad_s.cross(inertia_omega) -
        inertia_derivative_omega +
        rotating_basis_correction;
    Vector3 relative_angular_acceleration =
        inertia_body_kg_m2.colPivHouseholderQr().solve(rhs);
    if (!relative_angular_acceleration.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "RocketDynamics: rotating-frame inertia solve became non-finite."));
    }
    return relative_angular_acceleration;
}

Vector3 RocketDynamics::moment_from_relative_angular_acceleration_body(
    const Matrix3& inertia_body_kg_m2,
    const Matrix3& inertia_derivative_body_kg_m2_s,
    const Vector3& omega_relative_body_rad_s,
    const Vector3& frame_omega_body_rad_s,
    const Vector3& relative_angular_acceleration_body_rad_s2,
    bool use_inertia_derivative) {
    if (!inertia_body_kg_m2.allFinite() ||
        !inertia_derivative_body_kg_m2_s.allFinite() ||
        !omega_relative_body_rad_s.allFinite() ||
        !frame_omega_body_rad_s.allFinite() ||
        !relative_angular_acceleration_body_rad_s2.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "RocketDynamics: rotating-frame angular inverse contains "
            "NaN/Inf."));
    }

    const Vector3 omega_inertial_body_rad_s =
        omega_relative_body_rad_s + frame_omega_body_rad_s;
    const Vector3 inertia_derivative_omega =
        use_inertia_derivative
            ? Vector3(
                  inertia_derivative_body_kg_m2_s *
                  omega_inertial_body_rad_s)
            : Vector3::Zero();
    return inertia_body_kg_m2 *
               relative_angular_acceleration_body_rad_s2 +
           omega_inertial_body_rad_s.cross(
               inertia_body_kg_m2 * omega_inertial_body_rad_s) +
           inertia_derivative_omega -
           inertia_body_kg_m2 *
               omega_relative_body_rad_s.cross(frame_omega_body_rad_s);
}

// ===========================================================================
// Heart of the engine — calculate_derivatives
// ===========================================================================
StateDerivative RocketDynamics::calculate_derivatives(
    const Vector3& position, const Vector3& velocity, const Vector4& quaternion,
    const Vector3& angular_velocity, const Vector3& forces_body,
    const Vector3& moments_body, Scalar mass, Scalar t,
    bool use_mass_based_inertia, Scalar mass_flow, Scalar dry_mass,
    Scalar xbc, bool preserve_quaternion_norm) const {
    const Matrix3 R =
        preserve_quaternion_norm
            ? math::quaternion_to_rotation_matrix_preserve_norm(quaternion)
            : quaternion_to_rotation_matrix(quaternion);

    // Gravity force in the launch-fixed NED frame the EOM integrates in.
    // Default: the legacy dispatch (LOCAL-NED at the sub-point — exact at the
    // pad). frame_honest_gravity: evaluate in ECEF at the true position and
    // rotate by the constant launch rotation, matching the apparent-force frame
    // below so gravity stays consistent at long range (J-GEO-ECEF slice 1b-A).
    // Gated ⇒ flat_ned byte-exact (Rule #20).
    const Vector3 gravity_ned = gravity_force_ned(position, mass);
    const Vector3 forces_ned = R * forces_body;
    const Vector3 total_forces_ned = forces_ned + gravity_ned;
    Vector3 acceleration_ned = total_forces_ned / mass;

    // F-ENV-1 (J-R-ENV-3): Earth-rotation apparent accelerations.
    // Helpers are exact (math::coriolis_acceleration / centrifugal_acceleration
    // in `jihad/math/gravity.cpp`, baseline-anchored in `BASELINE_REGISTRY`
    // `earth-rotation-coriolis-centrifugal-stengel`, tested in
    // `test_eom_coriolis_centrifugal.cpp`). Both flags default to false so
    // existing tactical golden tests remain bit-exact (Rule #20). Frame:
    //   pos_ECEF = origin_ECEF + C_ECEF→NED^T · pos_NED
    //   vel_ECEF = C_ECEF→NED^T · vel_NED  (launch-fixed NED, exact at
    //                                       origin; small approximation for
    //                                       long-range as NED basis rotates
    //                                       with displacement — mirrors the
    //                                       existing J2 gravity dispatch).
    //   a_NED   = C_ECEF→NED · a_ECEF.
    if (cfg_.enable_coriolis_force || cfg_.enable_centrifugal_force) {
        const Matrix3& C_e2n = earth_.C_ecef_to_ned();
        const Vector3 vel_ecef = C_e2n.transpose() * velocity;
        if (cfg_.enable_coriolis_force) {
            const Vector3 a_cor_ecef =
                earth_.coriolis_acceleration_ecef(vel_ecef);
            acceleration_ned += C_e2n * a_cor_ecef;
        }
        if (cfg_.enable_centrifugal_force) {
            const Vector3 pos_ecef =
                earth_.rotating_frame_position_ecef(position);
            const Vector3 a_cf_ecef =
                earth_.centrifugal_acceleration_ecef(pos_ecef);
            acceleration_ned += C_e2n * a_cf_ecef;
        }
    }

    const Vector3 position_dot = velocity;
    const Vector3 velocity_dot = acceleration_ned;
    const Vector4 quaternion_dot = quaternion_derivative(quaternion, angular_velocity);

    Matrix3 I, I_dot;
    if (use_mass_based_inertia) {
        I = get_inertia_matrix_from_mass(mass);
        I_dot = get_inertia_derivative_from_mass(
            mass, mass_flow, dry_mass);
    } else {
        I = get_inertia_matrix(t);
        I_dot = get_inertia_derivative(t);
    }

    // CG offset moment correction.
    const Vector3 M_cg_offset(0.0,
                               xbc * forces_body(2),
                               -xbc * forces_body(1));
    const Vector3 total_moments = moments_body + M_cg_offset;

    Vector3 frame_omega_body_rad_s = Vector3::Zero();
    if (cfg_.enable_coriolis_force || cfg_.enable_centrifugal_force) {
        const Vector3 frame_omega_ned_rad_s =
            earth_.C_ecef_to_ned() *
            Vector3(0.0, 0.0, earth_.rotation_rate_rad_s());
        frame_omega_body_rad_s = R.transpose() * frame_omega_ned_rad_s;
    }
    const Vector3 angular_acceleration =
        relative_angular_acceleration_body(
            I, I_dot, angular_velocity, frame_omega_body_rad_s,
            total_moments, cfg_.use_inertia_derivative);

    StateDerivative d;
    d.segment<3>(0) = position_dot;
    d.segment<3>(3) = velocity_dot;
    d.segment<4>(6) = quaternion_dot;
    d.segment<3>(10) = angular_acceleration;
    return d;
}

// ===========================================================================
// True-ECEF translational acceleration (J-GEO-ECEF.TRUE-INTEGRATOR slice 1a)
// ===========================================================================
Vector3 RocketDynamics::translational_accel_ecef(
    const Vector3& r_ecef, const Vector3& v_ecef,
    const Vector4& quaternion_body_to_local_ned, const Vector3& forces_body,
    Scalar mass) const {
    if (any_nonfinite(r_ecef) || any_nonfinite(quaternion_body_to_local_ned)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "translational_accel_ecef: r_ecef / quaternion contains NaN/Inf."));
    }
    if (!(mass > Scalar{0}) || !std::isfinite(mass)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "translational_accel_ecef: mass must be finite and > 0."));
    }

    // Local-NED basis at the TRUE sub-point of r_ecef (NOT the launch site) —
    // this is what removes the launch-fixed-NED basis-rotation error.
    const jihad::math::NavLLA lla = jihad::math::ecef_to_lla(r_ecef);
    const Matrix3 C_ecef_to_localned =
        jihad::math::rot_ecef_to_ned(lla.lat_rad, lla.lon_rad);
    const Matrix3 R_body_to_localned =
        quaternion_to_rotation_matrix(quaternion_body_to_local_ned);

    // Body force → local-NED → ECEF. forces_body finite-guarded (Rule #12): a
    // non-finite body force contributes nothing rather than poisoning v̇.
    const Vector3 forces_body_safe =
        any_nonfinite(forces_body) ? Vector3::Zero() : forces_body;
    const Vector3 forces_ecef =
        C_ecef_to_localned.transpose() * (R_body_to_localned * forces_body_safe);

    const Vector3 gravity_ecef_m_s2 =
        cfg_.gravity_model == GravityModel::FiringFrameJ2
            ? earth_.C_ecef_to_ned().transpose() *
                  earth_.compute_gravity(
                      earth_.C_ecef_to_ned() *
                          (r_ecef - earth_.origin_ecef()),
                      Scalar{1}, cfg_.gravity_model)
            : gravity_accel_ecef(r_ecef, cfg_.gravity_model);
    Vector3 accel_ecef = forces_ecef / mass + gravity_ecef_m_s2;

    // Earth-rotation apparent accelerations, evaluated EXACTLY at the true ECEF
    // state (no launch-anchored approximation — that was the whole point).
    if (cfg_.enable_coriolis_force && !any_nonfinite(v_ecef)) {
        accel_ecef += earth_.coriolis_acceleration_ecef(v_ecef);
    }
    if (cfg_.enable_centrifugal_force) {
        accel_ecef += earth_.centrifugal_acceleration_ecef(r_ecef);
    }
    return accel_ecef;
}

}  // namespace jihad::dynamics
