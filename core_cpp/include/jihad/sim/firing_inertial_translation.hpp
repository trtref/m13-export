// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
//
// Recovered launch-epoch inertial translation frame.
//
// The ordinary runtime remains launch-fixed NED.  A typed recovered source
// profile may keep its fixed-step integrator memory in the launch-epoch
// inertial chart and project it to the public NED chart only at outer-step
// boundaries.  Keeping this transform in one bounded, allocation-free helper
// prevents the launcher and free-flight handoff from implementing different
// Earth/frame arithmetic.

#pragma once

#include <cmath>
#include <stdexcept>

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim {

struct FiringInertialTranslationState {
    Vector3 position_relative_inertial_m = Vector3::Zero();
    Vector3 velocity_inertial_m_s = Vector3::Zero();

    [[nodiscard]] bool all_finite() const noexcept {
        return position_relative_inertial_m.allFinite() &&
               velocity_inertial_m_s.allFinite();
    }
};

struct FiringInertialAngularState {
    // The recovered source stores q(I->B_old).  The coefficient equations are
    // identical to the project's body->frame quaternion derivative, so the
    // same four coefficients are carried here and interpreted as B_old->I.
    Vector4 attitude_body_old_to_inertial_quat = IdentityQuat();
    Vector3 angular_velocity_inertial_old_body_rad_s = Vector3::Zero();

    [[nodiscard]] bool all_finite() const noexcept {
        return attitude_body_old_to_inertial_quat.allFinite() &&
               angular_velocity_inertial_old_body_rad_s.allFinite();
    }
};

class FiringInertialTranslationFrame {
   public:
    static constexpr Scalar kEquatorialRadiusM = Scalar{6378140.0};
    static constexpr Scalar kFlattening = Scalar{3.352813178e-3};
    static constexpr Scalar kRotationRateRadS = Scalar{7.29211533e-5};

    FiringInertialTranslationFrame(Scalar launch_latitude_rad,
                                   Scalar launch_altitude_m,
                                   Scalar firing_azimuth_rad)
        : launch_latitude_rad_(launch_latitude_rad),
          launch_altitude_m_(launch_altitude_m),
          firing_azimuth_rad_(firing_azimuth_rad) {
        if (!std::isfinite(launch_latitude_rad_) ||
            !std::isfinite(launch_altitude_m_) ||
            !std::isfinite(firing_azimuth_rad_) ||
            std::abs(launch_latitude_rad_) > Scalar{0.5} * kPi ||
            std::abs(launch_altitude_m_) > Scalar{1.0e6} ||
            std::abs(firing_azimuth_rad_) > Scalar{2} * kPi) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: invalid launch geometry"));
        }

        const Scalar cos_azimuth = std::cos(firing_azimuth_rad_);
        const Scalar sin_azimuth = std::sin(firing_azimuth_rad_);
        ned_to_firing_ <<
            cos_azimuth, sin_azimuth, Scalar{0},
            Scalar{0}, Scalar{0}, Scalar{-1},
            -sin_azimuth, cos_azimuth, Scalar{0};

        const Scalar radial_deflection_rad =
            kFlattening * std::sin(Scalar{2} * launch_latitude_rad_);
        const Scalar eccentricity_sq =
            Scalar{2} * kFlattening - kFlattening * kFlattening;
        const Scalar cosine =
            std::cos(launch_latitude_rad_ - radial_deflection_rad);
        const Scalar local_radius_m =
            kEquatorialRadiusM * (Scalar{1} - kFlattening) /
            std::sqrt(Scalar{1} - eccentricity_sq * cosine * cosine);
        launch_radius_firing_m_ = Vector3(
            -local_radius_m * std::sin(radial_deflection_rad) * cos_azimuth,
            local_radius_m * std::cos(radial_deflection_rad) +
                launch_altitude_m_,
            local_radius_m * std::sin(radial_deflection_rad) * sin_azimuth);

        earth_axis_firing_ = Vector3(
            std::cos(launch_latitude_rad_) * cos_azimuth,
            std::sin(launch_latitude_rad_),
            -std::cos(launch_latitude_rad_) * sin_azimuth);
        earth_omega_firing_rad_s_ =
            kRotationRateRadS * earth_axis_firing_;

        JIHAD_ASSERT(ned_to_firing_.allFinite());
        JIHAD_ASSERT(launch_radius_firing_m_.allFinite());
        JIHAD_ASSERT(earth_axis_firing_.allFinite());
        JIHAD_ASSERT(
            std::abs(earth_axis_firing_.squaredNorm() - Scalar{1}) <
            Scalar{1e-12});
    }

    [[nodiscard]] const Matrix3& ned_to_firing() const noexcept {
        return ned_to_firing_;
    }
    [[nodiscard]] Scalar launch_latitude_rad() const noexcept {
        return launch_latitude_rad_;
    }
    [[nodiscard]] Scalar launch_altitude_m() const noexcept {
        return launch_altitude_m_;
    }
    [[nodiscard]] Scalar firing_azimuth_rad() const noexcept {
        return firing_azimuth_rad_;
    }
    [[nodiscard]] const Vector3& launch_radius_firing_m() const noexcept {
        return launch_radius_firing_m_;
    }
    [[nodiscard]] const Vector3& earth_omega_firing_rad_s() const noexcept {
        return earth_omega_firing_rad_s_;
    }

    // Recovered Raj body coordinates are [axial, -modern-yaw, modern-pitch].
    // Multiplication by this signed permutation maps an old-body component
    // vector to the project's [roll, pitch, yaw] body coordinates.  The same
    // permutation maps firing [downrange, up, crossrange] to launch-local
    // [downrange, crossrange, down].
    [[nodiscard]] static Matrix3 recovered_to_modern_axis_mapping() noexcept {
        Matrix3 result;
        result <<
            Scalar{1}, Scalar{0}, Scalar{0},
            Scalar{0}, Scalar{0}, Scalar{1},
            Scalar{0}, Scalar{-1}, Scalar{0};
        return result;
    }

    // Literal SUBNAV.CPP::q2m arithmetic for q_if =
    // [cos(wt/2), d1*sin(wt/2), d2*sin(wt/2), d3*sin(wt/2)].
    [[nodiscard]] Matrix3 inertial_to_firing(Scalar time_s) const {
        if (!std::isfinite(time_s) || time_s < Scalar{0}) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: invalid time"));
        }
        const Scalar half_angle =
            Scalar{0.5} * kRotationRateRadS * time_s;
        const Scalar q0 = std::cos(half_angle);
        const Scalar sine = std::sin(half_angle);
        const Scalar q1 = earth_axis_firing_(0) * sine;
        const Scalar q2 = earth_axis_firing_(1) * sine;
        const Scalar q3 = earth_axis_firing_(2) * sine;

        const Scalar q00 = q0 * q0;
        const Scalar q01 = q0 * q1;
        const Scalar q02 = q0 * q2;
        const Scalar q03 = q0 * q3;
        const Scalar q11 = q1 * q1;
        const Scalar q12 = q1 * q2;
        const Scalar q13 = q1 * q3;
        const Scalar q22 = q2 * q2;
        const Scalar q23 = q2 * q3;
        const Scalar q33 = q3 * q3;

        Matrix3 result;
        result <<
            q00 + q11 - q22 - q33, Scalar{2} * (q12 + q03),
            Scalar{2} * (q13 - q02),
            Scalar{2} * (q12 - q03), q00 - q11 + q22 - q33,
            Scalar{2} * (q01 + q23),
            Scalar{2} * (q13 + q02), Scalar{2} * (q23 - q01),
            q00 - q11 - q22 + q33;
        JIHAD_ASSERT(result.allFinite());
        return result;
    }

    [[nodiscard]] FiringInertialTranslationState from_ned(
        const Vector3& position_ned_m, const Vector3& velocity_ned_m_s,
        Scalar time_s) const {
        if (!position_ned_m.allFinite() || !velocity_ned_m_s.allFinite()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: non-finite NED state"));
        }
        const Matrix3 c_if = inertial_to_firing(time_s);
        const Vector3 position_firing_m =
            ned_to_firing_ * position_ned_m;
        const Vector3 absolute_position_firing_m =
            launch_radius_firing_m_ + position_firing_m;

        FiringInertialTranslationState result;
        result.position_relative_inertial_m =
            c_if.transpose() * absolute_position_firing_m -
            launch_radius_firing_m_;
        result.velocity_inertial_m_s =
            c_if.transpose() *
            (ned_to_firing_ * velocity_ned_m_s +
             earth_omega_firing_rad_s_.cross(
                 absolute_position_firing_m));
        JIHAD_ASSERT(result.all_finite());
        return result;
    }

    void to_ned(const FiringInertialTranslationState& state, Scalar time_s,
                Vector3& position_ned_m, Vector3& velocity_ned_m_s) const {
        if (!state.all_finite()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: non-finite inertial state"));
        }
        const Matrix3 c_if = inertial_to_firing(time_s);
        const Vector3 absolute_position_firing_m =
            c_if *
            (launch_radius_firing_m_ +
             state.position_relative_inertial_m);
        const Vector3 position_firing_m =
            absolute_position_firing_m - launch_radius_firing_m_;
        const Vector3 velocity_firing_m_s =
            c_if * state.velocity_inertial_m_s -
            earth_omega_firing_rad_s_.cross(
                absolute_position_firing_m);
        position_ned_m = ned_to_firing_.transpose() * position_firing_m;
        velocity_ned_m_s =
            ned_to_firing_.transpose() * velocity_firing_m_s;
        JIHAD_ASSERT(position_ned_m.allFinite());
        JIHAD_ASSERT(velocity_ned_m_s.allFinite());
    }

    [[nodiscard]] Vector3 physical_acceleration_ned_to_inertial(
        const Vector3& physical_acceleration_ned_m_s2,
        Scalar time_s) const {
        if (!physical_acceleration_ned_m_s2.allFinite()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: non-finite acceleration"));
        }
        return inertial_to_firing(time_s).transpose() *
               ned_to_firing_ * physical_acceleration_ned_m_s2;
    }

    [[nodiscard]] Vector3 vector_ned_to_inertial(
        const Vector3& vector_ned, Scalar time_s) const {
        if (!vector_ned.allFinite()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: non-finite vector"));
        }
        return inertial_to_firing(time_s).transpose() *
               ned_to_firing_ * vector_ned;
    }

    [[nodiscard]] FiringInertialAngularState angular_from_ned(
        const Vector4& attitude_body_to_ned_quat,
        const Vector3& angular_velocity_body_relative_ned_rad_s,
        Scalar time_s) const {
        if (!attitude_body_to_ned_quat.allFinite() ||
            !angular_velocity_body_relative_ned_rad_s.allFinite()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: non-finite NED angular "
                "state"));
        }
        const Matrix3 body_modern_to_ned =
            ::jihad::math::quaternion_to_rotation_matrix(
                attitude_body_to_ned_quat);
        const Matrix3 old_to_modern = recovered_to_modern_axis_mapping();
        const Matrix3 body_old_to_inertial =
            inertial_to_firing(time_s).transpose() *
            ned_to_firing_ * body_modern_to_ned * old_to_modern;

        FiringInertialAngularState result;
        result.attitude_body_old_to_inertial_quat =
            ::jihad::math::rotation_matrix_to_quaternion(
                body_old_to_inertial);
        const Vector3 earth_omega_ned_rad_s =
            ned_to_firing_.transpose() * earth_omega_firing_rad_s_;
        const Vector3 angular_velocity_inertial_modern_body_rad_s =
            angular_velocity_body_relative_ned_rad_s +
            body_modern_to_ned.transpose() * earth_omega_ned_rad_s;
        result.angular_velocity_inertial_old_body_rad_s =
            old_to_modern.transpose() *
            angular_velocity_inertial_modern_body_rad_s;
        JIHAD_ASSERT(result.all_finite());
        return result;
    }

    void angular_to_ned(
        const FiringInertialAngularState& state, Scalar time_s,
        Vector4& attitude_body_to_ned_quat,
        Vector3& angular_velocity_body_relative_ned_rad_s,
        const Vector4* previous_attitude_body_to_ned_quat = nullptr) const {
        if (!state.all_finite()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "FiringInertialTranslationFrame: non-finite inertial "
                "angular state"));
        }
        const Matrix3 old_to_modern = recovered_to_modern_axis_mapping();
        const Matrix3 body_old_to_inertial =
            ::jihad::math::quaternion_to_rotation_matrix_preserve_norm(
                state.attitude_body_old_to_inertial_quat);
        const Matrix3 body_modern_to_ned =
            ned_to_firing_.transpose() * inertial_to_firing(time_s) *
            body_old_to_inertial * old_to_modern.transpose();
        const Vector4 projected =
            ::jihad::math::normalize_quaternion(
                ::jihad::math::rotation_matrix_to_quaternion(
                    body_modern_to_ned));
        attitude_body_to_ned_quat =
            ::jihad::math::ensure_quaternion_sign_continuity(
                projected, previous_attitude_body_to_ned_quat);

        const Vector3 angular_velocity_inertial_modern_body_rad_s =
            old_to_modern *
            state.angular_velocity_inertial_old_body_rad_s;
        const Vector3 earth_omega_ned_rad_s =
            ned_to_firing_.transpose() * earth_omega_firing_rad_s_;
        angular_velocity_body_relative_ned_rad_s =
            angular_velocity_inertial_modern_body_rad_s -
            body_modern_to_ned.transpose() * earth_omega_ned_rad_s;
        JIHAD_ASSERT(attitude_body_to_ned_quat.allFinite());
        JIHAD_ASSERT(
            angular_velocity_body_relative_ned_rad_s.allFinite());
    }

   private:
    static constexpr Scalar kPi =
        Scalar{3.141592653589793238462643383279502884};

    Scalar launch_latitude_rad_ = 0.0;
    Scalar launch_altitude_m_ = 0.0;
    Scalar firing_azimuth_rad_ = 0.0;
    Matrix3 ned_to_firing_ = Matrix3::Identity();
    Vector3 launch_radius_firing_m_ = Vector3::Zero();
    Vector3 earth_axis_firing_ = Vector3::Zero();
    Vector3 earth_omega_firing_rad_s_ = Vector3::Zero();
};

}  // namespace jihad::sim
