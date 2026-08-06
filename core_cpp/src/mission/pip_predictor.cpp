// SPDX-License-Identifier: Apache-2.0
// jihad/mission/pip_predictor.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/pip_predictor.hpp"

#include "jihad/mission/lambert_ballistic.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

namespace {

constexpr Scalar EARTH_R_M = lambert_constants::EARTH_R_M;
constexpr Scalar G0 = lambert_constants::G0;

// Vacuum ballistic time-of-flight (seconds) from current altitude h with
// initial vertical speed v_up to ground intersection.
//   z(t) = h + v_up·t − ½ g₀ t²  =  0
//   t = (v_up + √(v_up² + 2 g h)) / g
Scalar coast_to_ground_s(Scalar h, Scalar v_up) {
    const Scalar disc = v_up * v_up + 2.0 * G0 * std::max(h, Scalar{0.0});
    return (v_up + std::sqrt(std::max(disc, Scalar{0.0}))) / G0;
}

}  // namespace

PIPState predict_pip(const PIPInputs& in) {
    PIPState pip;

    // 1) Time-to-impact via vertical kinematics (vacuum + flat-Earth
    //    approximation; good to ~2 % for tactical regimes < 100 km apogee).
    const Scalar tti = coast_to_ground_s(in.alt_m, in.v_up_mps);

    // 2) Ground displacement = horizontal velocity × tti. Convert ENU → LL
    //    via local equirectangular tangent-plane (good within ~100 km).
    const Scalar dx_e = in.v_east_mps * tti;
    const Scalar dx_n = in.v_north_mps * tti;
    const Scalar dlat = dx_n / EARTH_R_M;
    const Scalar dlon = dx_e / (EARTH_R_M * std::max(std::cos(in.lat_rad),
                                                          Scalar{1e-9}));
    const Scalar pip_lat = in.lat_rad + dlat;
    const Scalar pip_lon = in.lon_rad + dlon;

    // 3) Range remaining (great-circle from now-position to PIP).
    const Scalar range = great_circle_range_m(in.lat_rad, in.lon_rad,
                                                  pip_lat, pip_lon);

    // 4) PIP position stored as NED tangent-frame offsets from now-position
    //    (north, east, down). Down is negative-altitude → 0 (we hit ground).
    pip.pip_ned[0] = dx_n;
    pip.pip_ned[1] = dx_e;
    pip.pip_ned[2] = in.alt_m;        // current altitude collapsed to 0
    pip.time_to_impact_s = tti;
    pip.range_remaining_m = range;
    pip.t_s = 0.0;     // caller fills with current sim time if needed

    // 5) 1-σ covariance ellipse (NED). Wind acts on horizontal channels
    //    proportionally to tti. Mass uncertainty acts along ground-range
    //    direction (already projected via d_range/d_mass).
    const Scalar wind_sigma_horiz = in.wind_sigma_mps * tti;
    const Scalar mass_sigma_horiz = in.d_range_d_mass_m_per_kg * in.mass_sigma_kg;
    const Scalar sigma_n = std::hypot(wind_sigma_horiz, mass_sigma_horiz);
    const Scalar sigma_e = wind_sigma_horiz;
    const Scalar sigma_d = 0.0;       // ground intersection has zero down σ

    pip.covariance_ned.setZero();
    pip.covariance_ned(0, 0) = sigma_n * sigma_n;
    pip.covariance_ned(1, 1) = sigma_e * sigma_e;
    pip.covariance_ned(2, 2) = sigma_d * sigma_d;

    // 6) PIP error vs. nominal — caller supplies it via a separate channel.
    pip.pip_error_to_nominal_m = 0.0;
    return pip;
}

Scalar tti_seconds(const PIPInputs& in) {
    return coast_to_ground_s(in.alt_m, in.v_up_mps);
}

}  // namespace jihad::mission
