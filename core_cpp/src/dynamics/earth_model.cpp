// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/earth_model.cpp — Stateful Earth-frame helper impl.
//
// CATEGORY: flight_essential

#include "jihad/dynamics/earth_model.hpp"

#include <cmath>
#include <cstring>

#include "jihad/common/assert.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/gravity.hpp"

namespace jihad::dynamics {

namespace {

// Recovered axisymmetric firing-frame Earth field. The source deck names its
// figure "Krassowski", but the executed constants are preserved here rather
// than silently substituting a textbook ellipsoid with different axes.
constexpr Scalar kFiringFrameEquatorialRadiusM = 6378140.0;
constexpr Scalar kFiringFrameFlattening = 3.352813178e-3;
constexpr Scalar kFiringFrameJ2Scale = 1.623945e-3;
constexpr Scalar kFiringFrameMuM3S2 = 3.98600513257472e14;
constexpr Scalar kFiringFrameRotationRateRadS = 7.29211533e-5;
constexpr Scalar kRecoveredGeodeticFlattening = 0.0033528106647812;
constexpr Scalar kRecoveredGeodeticEccentricity = 0.081819190842622;
constexpr Scalar kMaximumHeadingMagnitudeRad =
    6.283185307179586476925286766559005768;

Vector3 firing_frame_launch_radius_ned(const Vector3& origin_lla) {
    JIHAD_ASSERT(origin_lla.allFinite());
    const Scalar latitude_rad = origin_lla(0);
    const Scalar launch_altitude_m = origin_lla(2);
    const Scalar radial_deflection_rad =
        kFiringFrameFlattening * std::sin(Scalar{2} * latitude_rad);
    const Scalar eccentricity_sq =
        Scalar{2} * kFiringFrameFlattening -
        kFiringFrameFlattening * kFiringFrameFlattening;
    const Scalar cosine = std::cos(latitude_rad - radial_deflection_rad);
    const Scalar local_radius_m =
        kFiringFrameEquatorialRadiusM * (Scalar{1} - kFiringFrameFlattening) /
        std::sqrt(Scalar{1} - eccentricity_sq * cosine * cosine);
    return Vector3(
        -local_radius_m * std::sin(radial_deflection_rad), Scalar{0},
        -(local_radius_m * std::cos(radial_deflection_rad) +
          launch_altitude_m));
}

Vector3 firing_frame_j2_gravity(const Vector3& origin_lla,
                                const Vector3& pos_ned, Scalar mass_kg) {
    JIHAD_ASSERT(origin_lla.allFinite());
    JIHAD_ASSERT(pos_ned.allFinite());
    JIHAD_ASSERT(std::isfinite(mass_kg));
    JIHAD_ASSERT(mass_kg > Scalar{0});

    const Scalar latitude_rad = origin_lla(0);

    // Launch-NED components of the geocentric launch vector. The recovered
    // source uses [downrange, up, right]; after the general heading rotation
    // its horizontal radial component is always true north, so no vehicle or
    // firing-azimuth constant is required here.
    const Vector3 launch_radius_ned_m =
        firing_frame_launch_radius_ned(origin_lla);
    const Vector3 radius_ned_m = launch_radius_ned_m + pos_ned;
    const Scalar radius_m = radius_ned_m.norm();
    JIHAD_ASSERT(std::isfinite(radius_m));
    JIHAD_ASSERT(radius_m > Scalar{1e6});

    const Vector3 radial_unit_ned = radius_ned_m / radius_m;
    const Vector3 earth_axis_ned(std::cos(latitude_rad), Scalar{0},
                                 -std::sin(latitude_rad));
    const Scalar geocentric_sine = radial_unit_ned.dot(earth_axis_ned);
    const Scalar central_accel_m_s2 = kFiringFrameMuM3S2 / (radius_m * radius_m);
    const Scalar radius_ratio = kFiringFrameEquatorialRadiusM / radius_m;
    const Scalar zonal_accel_m_s2 =
        kFiringFrameJ2Scale * central_accel_m_s2 * radius_ratio * radius_ratio;
    const Scalar radial_accel_m_s2 =
        -central_accel_m_s2 -
        zonal_accel_m_s2 *
            (Scalar{1} - Scalar{5} * geocentric_sine * geocentric_sine);
    const Scalar axial_accel_m_s2 =
        -Scalar{2} * zonal_accel_m_s2 * geocentric_sine;
    const Vector3 gravity_ned_m_s2 =
        radial_accel_m_s2 * radial_unit_ned + axial_accel_m_s2 * earth_axis_ned;
    JIHAD_ASSERT(gravity_ned_m_s2.allFinite());
    return mass_kg * gravity_ned_m_s2;
}

}  // namespace

EarthModel::EarthModel()
    : EarthModel(Vector3::Zero(), GravityModel::Constant) {}

EarthModel::EarthModel(const Vector3& origin_lla)
    : EarthModel(origin_lla, GravityModel::Constant) {}

EarthModel::EarthModel(const Vector3& origin_lla, GravityModel frame_profile)
    : origin_lla_(origin_lla),
      origin_ecef_(jihad::math::lla_to_ecef(origin_lla(0), origin_lla(1),
                                             origin_lla(2))),
      C_ecef_to_ned_(jihad::math::rot_ecef_to_ned(origin_lla(0), origin_lla(1))),
      rotating_frame_origin_ecef_(
          frame_profile == GravityModel::FiringFrameJ2
              ? C_ecef_to_ned_.transpose() *
                    firing_frame_launch_radius_ned(origin_lla)
              : origin_ecef_),
      rotation_rate_rad_s_(
          frame_profile == GravityModel::FiringFrameJ2
              ? kFiringFrameRotationRateRadS
              : jihad::math::wgs84::OMEGA_E),
      frame_profile_(frame_profile) {
    JIHAD_ASSERT(origin_lla_.allFinite());
    JIHAD_ASSERT(origin_ecef_.allFinite());
    JIHAD_ASSERT(C_ecef_to_ned_.allFinite());
    JIHAD_ASSERT(rotating_frame_origin_ecef_.allFinite());
    JIHAD_ASSERT(std::isfinite(rotation_rate_rad_s_));
    JIHAD_ASSERT(rotation_rate_rad_s_ > Scalar{0});
}

Vector3 EarthModel::ned_to_ecef(const Vector3& pos_ned) const {
    return origin_ecef_ + C_ecef_to_ned_.transpose() * pos_ned;
}

Vector3 EarthModel::rotating_frame_position_ecef(
    const Vector3& pos_ned) const {
    JIHAD_ASSERT(pos_ned.allFinite());
    return rotating_frame_origin_ecef_ +
           C_ecef_to_ned_.transpose() * pos_ned;
}

Vector3 EarthModel::coriolis_acceleration_ecef(
    const Vector3& vel_ecef) const {
    JIHAD_ASSERT(vel_ecef.allFinite());
    const Vector3 omega_ecef(
        Scalar{0}, Scalar{0}, rotation_rate_rad_s_);
    return -Scalar{2} * omega_ecef.cross(vel_ecef);
}

Vector3 EarthModel::centrifugal_acceleration_ecef(
    const Vector3& pos_ecef) const {
    JIHAD_ASSERT(pos_ecef.allFinite());
    const Vector3 omega_ecef(
        Scalar{0}, Scalar{0}, rotation_rate_rad_s_);
    return -omega_ecef.cross(omega_ecef.cross(pos_ecef));
}

Vector3 EarthModel::inertial_held_vector_ned_at_offset(
    const Vector3& boundary_vector_ned, Scalar time_offset_s) const {
    JIHAD_ASSERT(boundary_vector_ned.allFinite());
    JIHAD_ASSERT(std::isfinite(time_offset_s));
    const Vector3 boundary_vector_ecef =
        C_ecef_to_ned_.transpose() * boundary_vector_ned;
    const Scalar rotation_rad = rotation_rate_rad_s_ * time_offset_s;
    const Scalar cosine = std::cos(rotation_rad);
    const Scalar sine = std::sin(rotation_rad);
    // An inertially fixed vector appears to rotate by -omega*dt in the
    // Earth-fixed coordinates.
    const Vector3 offset_vector_ecef(
        cosine * boundary_vector_ecef(0) +
            sine * boundary_vector_ecef(1),
        -sine * boundary_vector_ecef(0) +
            cosine * boundary_vector_ecef(1),
        boundary_vector_ecef(2));
    return C_ecef_to_ned_ * offset_vector_ecef;
}

Scalar EarthModel::recovered_firing_frame_geodetic_altitude_m(
    const Vector3& pos_ned, Scalar firing_heading_rad) const {
    JIHAD_ASSERT(frame_profile_ == GravityModel::FiringFrameJ2);
    JIHAD_ASSERT(pos_ned.allFinite());
    JIHAD_ASSERT(std::isfinite(firing_heading_rad));
    JIHAD_ASSERT(std::abs(firing_heading_rad) <=
                 kMaximumHeadingMagnitudeRad);

    const Scalar latitude_rad = origin_lla_(0);
    const Scalar longitude_rad = origin_lla_(1);
    const Scalar launch_altitude_m = origin_lla_(2);
    const Scalar sin_latitude = std::sin(latitude_rad);
    const Scalar cos_latitude = std::cos(latitude_rad);
    const Scalar sin_longitude = std::sin(longitude_rad);
    const Scalar cos_longitude = std::cos(longitude_rad);
    const Scalar sin_heading = std::sin(firing_heading_rad);
    const Scalar cos_heading = std::cos(firing_heading_rad);

    // Exact recovered source-deck launch radius and F-frame origin.
    const Scalar radial_deflection_rad =
        kFiringFrameFlattening * std::sin(Scalar{2} * latitude_rad);
    const Scalar eccentricity_sq =
        Scalar{2} * kFiringFrameFlattening -
        kFiringFrameFlattening * kFiringFrameFlattening;
    const Scalar local_radius_cosine =
        std::cos(latitude_rad - radial_deflection_rad);
    const Scalar local_radius_m =
        kFiringFrameEquatorialRadiusM * (Scalar{1} - kFiringFrameFlattening) /
        std::sqrt(Scalar{1} -
                  eccentricity_sq * local_radius_cosine *
                      local_radius_cosine);
    const Vector3 launch_radius_f_m(
        -local_radius_m * std::sin(radial_deflection_rad) * cos_heading,
        local_radius_m * std::cos(radial_deflection_rad) +
            launch_altitude_m,
        local_radius_m * std::sin(radial_deflection_rad) * sin_heading);

    // Launch NED → source F coordinates: downrange, up, right.
    const Vector3 position_f_m(
        pos_ned(0) * cos_heading + pos_ned(1) * sin_heading,
        -pos_ned(2),
        -pos_ned(0) * sin_heading + pos_ned(1) * cos_heading);
    const Vector3 radius_f_m = launch_radius_f_m + position_f_m;

    // SUBNAV.CPP::MATRIXf2e, preserved in its executed coefficient order.
    Matrix3 firing_to_ecef;
    firing_to_ecef(0, 0) =
        -cos_heading * sin_latitude * cos_longitude -
        sin_heading * sin_longitude;
    firing_to_ecef(1, 0) =
        -cos_heading * sin_latitude * sin_longitude +
        sin_heading * cos_longitude;
    firing_to_ecef(2, 0) = cos_heading * cos_latitude;
    firing_to_ecef(0, 1) = cos_latitude * cos_longitude;
    firing_to_ecef(1, 1) = cos_latitude * sin_longitude;
    firing_to_ecef(2, 1) = sin_latitude;
    firing_to_ecef(0, 2) =
        sin_heading * sin_latitude * cos_longitude -
        cos_heading * sin_longitude;
    firing_to_ecef(1, 2) =
        sin_heading * sin_latitude * sin_longitude +
        cos_heading * cos_longitude;
    firing_to_ecef(2, 2) = -sin_heading * cos_latitude;
    const Vector3 radius_ecef_m = firing_to_ecef * radius_f_m;
    JIHAD_ASSERT(radius_ecef_m.allFinite());

    // SUBSYS.CPP::NED_function. The executed source always exits after the
    // second iteration because its i==1 convergence assignment precedes the
    // comparison. Reproduce that operation count instead of silently fixing
    // the historical algorithm.
    const Scalar horizontal_radius_m =
        std::sqrt(radius_ecef_m(1) * radius_ecef_m(1) +
                  radius_ecef_m(0) * radius_ecef_m(0));
    Scalar reduced_latitude_rad =
        std::atan2(radius_ecef_m(2),
                   (Scalar{1} - kRecoveredGeodeticFlattening) *
                       horizontal_radius_m);
    Scalar geodetic_latitude_rad = Scalar{0};
    const Scalar recovered_eccentricity_sq =
        kRecoveredGeodeticEccentricity *
        kRecoveredGeodeticEccentricity;
    for (int iteration = 0; iteration < 2; ++iteration) {
        const Scalar sin_reduced = std::sin(reduced_latitude_rad);
        const Scalar cos_reduced = std::cos(reduced_latitude_rad);
        geodetic_latitude_rad = std::atan2(
            radius_ecef_m(2) +
                (recovered_eccentricity_sq *
                 (Scalar{1} - kRecoveredGeodeticFlattening) *
                 kFiringFrameEquatorialRadiusM * sin_reduced * sin_reduced *
                 sin_reduced) /
                    (Scalar{1} - recovered_eccentricity_sq),
            horizontal_radius_m -
                recovered_eccentricity_sq *
                    kFiringFrameEquatorialRadiusM * cos_reduced *
                    cos_reduced * cos_reduced);
        reduced_latitude_rad = std::atan2(
            (Scalar{1} - kRecoveredGeodeticFlattening) *
                std::tan(geodetic_latitude_rad),
            Scalar{1});
    }
    const Scalar sin_geodetic = std::sin(geodetic_latitude_rad);
    const Scalar prime_vertical_radius_m =
        kFiringFrameEquatorialRadiusM /
        std::sqrt(Scalar{1} -
                  recovered_eccentricity_sq * sin_geodetic * sin_geodetic);
    const Scalar altitude_m =
        horizontal_radius_m * std::cos(geodetic_latitude_rad) +
        (radius_ecef_m(2) +
         recovered_eccentricity_sq * prime_vertical_radius_m *
             sin_geodetic) *
            sin_geodetic -
        prime_vertical_radius_m;
    JIHAD_ASSERT(std::isfinite(altitude_m));
    return altitude_m;
}

Vector3 EarthModel::compute_gravity(const Vector3& pos_ned, Scalar mass,
                                     GravityModel model) const {
    switch (model) {
        case GravityModel::Constant:
            return jihad::math::gravity_constant(mass);
        case GravityModel::Somigliana: {
            const Vector3 pos_ecef = ned_to_ecef(pos_ned);
            const auto lla = jihad::math::ecef_to_lla(pos_ecef);
            return jihad::math::gravity_somigliana(lla.lat_rad, lla.alt_m, mass);
        }
        case GravityModel::J2:
            return jihad::math::gravity_j2(ned_to_ecef(pos_ned), mass);
        case GravityModel::FiringFrameJ2:
            return firing_frame_j2_gravity(origin_lla_, pos_ned, mass);
        case GravityModel::J2J3J4:
            return jihad::math::gravity_j2_j3_j4(ned_to_ecef(pos_ned), mass);
    }
    return jihad::math::gravity_constant(mass);
}

GravityModel EarthModel::parse_model(const char* name) {
    if (std::strcmp(name, "constant") == 0) return GravityModel::Constant;
    if (std::strcmp(name, "somigliana") == 0) return GravityModel::Somigliana;
    if (std::strcmp(name, "j2") == 0) return GravityModel::J2;
    if (std::strcmp(name, "firing_frame_j2") == 0) {
        return GravityModel::FiringFrameJ2;
    }
    if (std::strcmp(name, "j2_j3_j4") == 0) return GravityModel::J2J3J4;
    return GravityModel::Constant;
}

}  // namespace jihad::dynamics
