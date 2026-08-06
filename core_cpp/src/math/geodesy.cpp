// SPDX-License-Identifier: Apache-2.0
// jihad/math/geodesy.cpp — WGS-84 geodesy implementations.
//
// Bit-exact parity strategy (validated by tests):
//   - Same order of arithmetic operations as Python EarthModel.
//   - Same iterative algorithms (Bowring-style for ECEF→LLA, Vincenty for
//     geodesic distance).
//   - Compile flags -fno-fast-math -ffp-contract=off enforced via CMake.
//
// CATEGORY: flight_essential

#include "jihad/math/geodesy.hpp"

#include <cmath>

namespace jihad::math {

using wgs84::A;
using wgs84::B;
using wgs84::E2;
using wgs84::F;
using wgs84::OMEGA_E;

// ---------------------------------------------------------------------------
// LLA -> ECEF
// ---------------------------------------------------------------------------
Vector3 lla_to_ecef(Scalar lat, Scalar lon, Scalar alt) {
    const Scalar sin_lat = std::sin(lat);
    const Scalar cos_lat = std::cos(lat);
    const Scalar sin_lon = std::sin(lon);
    const Scalar cos_lon = std::cos(lon);

    const Scalar N = A / std::sqrt(1.0 - E2 * sin_lat * sin_lat);

    Vector3 r;
    r(0) = (N + alt) * cos_lat * cos_lon;
    r(1) = (N + alt) * cos_lat * sin_lon;
    r(2) = (N * (1.0 - E2) + alt) * sin_lat;
    return r;
}

// ---------------------------------------------------------------------------
// ECEF -> LLA (Bowring iterative)
// ---------------------------------------------------------------------------
NavLLA ecef_to_lla(const Vector3& pos_ecef, Scalar tol, int max_iter) {
    const Scalar x = pos_ecef(0);
    const Scalar y = pos_ecef(1);
    const Scalar z = pos_ecef(2);

    const Scalar lon = std::atan2(y, x);

    const Scalar p = std::sqrt(x * x + y * y);
    Scalar lat = std::atan2(z, p * (1.0 - E2));

    for (int i = 0; i < max_iter; ++i) {
        const Scalar sin_lat = std::sin(lat);
        const Scalar N = A / std::sqrt(1.0 - E2 * sin_lat * sin_lat);
        const Scalar lat_new = std::atan2(z + E2 * N * sin_lat, p);

        if (std::abs(lat_new - lat) < tol) {
            lat = lat_new;
            break;
        }
        lat = lat_new;
    }

    const Scalar sin_lat = std::sin(lat);
    const Scalar cos_lat = std::cos(lat);
    const Scalar N = A / std::sqrt(1.0 - E2 * sin_lat * sin_lat);

    Scalar alt{};
    if (std::abs(cos_lat) > 1e-10) {
        alt = p / cos_lat - N;
    } else {
        alt = std::abs(z) / std::abs(sin_lat) - N * (1.0 - E2);
    }

    return {lat, lon, alt};
}

// ---------------------------------------------------------------------------
// rot_ecef_to_ned
// ---------------------------------------------------------------------------
Matrix3 rot_ecef_to_ned(Scalar lat, Scalar lon) {
    const Scalar sin_lat = std::sin(lat);
    const Scalar cos_lat = std::cos(lat);
    const Scalar sin_lon = std::sin(lon);
    const Scalar cos_lon = std::cos(lon);

    Matrix3 C;
    C(0, 0) = -sin_lat * cos_lon;
    C(0, 1) = -sin_lat * sin_lon;
    C(0, 2) =  cos_lat;
    C(1, 0) = -sin_lon;
    C(1, 1) =  cos_lon;
    C(1, 2) =  0.0;
    C(2, 0) = -cos_lat * cos_lon;
    C(2, 1) = -cos_lat * sin_lon;
    C(2, 2) = -sin_lat;
    return C;
}

// ---------------------------------------------------------------------------
// Earth rotation rate in NED
// ---------------------------------------------------------------------------
Vector3 earth_rotation_rate_ned(Scalar lat) {
    const Scalar sin_lat = std::sin(lat);
    const Scalar cos_lat = std::cos(lat);

    Vector3 omega;
    omega(0) =  OMEGA_E * cos_lat;
    omega(1) =  0.0;
    omega(2) = -OMEGA_E * sin_lat;
    return omega;
}

// ---------------------------------------------------------------------------
// NED frame rotation rate = Earth + transport
// ---------------------------------------------------------------------------
Vector3 ned_frame_rotation_rate(Scalar lat, Scalar /*lon*/, Scalar alt,
                                const Vector3& vel_ned) {
    const Scalar sin_lat = std::sin(lat);
    const Scalar cos_lat = std::cos(lat);

    const Scalar N = A / std::sqrt(1.0 - E2 * sin_lat * sin_lat);
    const Scalar R_E = N + alt;
    const Scalar R_M = N * (1.0 - E2) / (1.0 - E2 * sin_lat * sin_lat) + alt;

    const Scalar V_N = vel_ned(0);
    const Scalar V_E = vel_ned(1);
    // V_D unused (NED frame rotation rate has no Down component from transport)

    Vector3 omega_earth_ned;
    omega_earth_ned(0) =  OMEGA_E * cos_lat;
    omega_earth_ned(1) =  0.0;
    omega_earth_ned(2) = -OMEGA_E * sin_lat;

    Vector3 omega_transport;
    if (std::abs(cos_lat) < 1e-10) {
        omega_transport.setZero();
    } else {
        omega_transport(0) =  V_E / R_E;
        omega_transport(1) = -V_N / R_M;
        omega_transport(2) = -V_E * std::tan(lat) / R_E;
    }

    return omega_earth_ned + omega_transport;
}

// ---------------------------------------------------------------------------
// Transport rate (matches FrameConsistencyManager.get_transport_rate_ned)
// ---------------------------------------------------------------------------
Vector3 transport_rate_ned(Scalar lat, const Vector3& vel_ned, Scalar altitude,
                           bool for_launch_fixed_ned) {
    if (for_launch_fixed_ned) {
        return Vector3::Zero();
    }

    const Scalar R_plus_h = wgs84::A + altitude;
    if (R_plus_h < 1000.0) {
        return Vector3::Zero();
    }

    const Scalar v_n = vel_ned(0);
    const Scalar v_e = vel_ned(1);
    const Scalar tan_lat = std::tan(lat);

    Vector3 r;
    r(0) =  v_e / R_plus_h;
    r(1) = -v_n / R_plus_h;
    r(2) = -v_e * tan_lat / R_plus_h;
    return r;
}

// ---------------------------------------------------------------------------
// Haversine distance
// ---------------------------------------------------------------------------
Scalar haversine_distance(Scalar lat1, Scalar lon1, Scalar lat2, Scalar lon2) {
    constexpr Scalar R = 6371008.8;  // mean Earth radius (m)

    const Scalar dlat = lat2 - lat1;
    const Scalar dlon = lon2 - lon1;

    const Scalar s_dlat_2 = std::sin(dlat / 2.0);
    const Scalar s_dlon_2 = std::sin(dlon / 2.0);
    const Scalar a = s_dlat_2 * s_dlat_2 +
                     std::cos(lat1) * std::cos(lat2) * s_dlon_2 * s_dlon_2;
    const Scalar c = 2.0 * std::atan2(std::sqrt(a), std::sqrt(1.0 - a));

    return R * c;
}

// ---------------------------------------------------------------------------
// Vincenty's formula (with haversine fallback)
// ---------------------------------------------------------------------------
Scalar geodesic_distance(Scalar lat1, Scalar lon1, Scalar lat2, Scalar lon2) {
    const Scalar f = F;
    const Scalar a = A;
    const Scalar b = B;

    const Scalar U1 = std::atan((1.0 - f) * std::tan(lat1));
    const Scalar U2 = std::atan((1.0 - f) * std::tan(lat2));
    const Scalar L = lon2 - lon1;

    const Scalar sin_U1 = std::sin(U1);
    const Scalar cos_U1 = std::cos(U1);
    const Scalar sin_U2 = std::sin(U2);
    const Scalar cos_U2 = std::cos(U2);

    Scalar lam = L;
    bool converged = false;

    Scalar sin_sigma = 0.0, cos_sigma = 0.0, sigma = 0.0;
    Scalar cos2_alpha = 0.0, cos_2sigma_m = 0.0;
    Scalar sin_alpha = 0.0;
    Scalar C_coeff = 0.0;

    for (int iter = 0; iter < 100; ++iter) {
        const Scalar sin_lam = std::sin(lam);
        const Scalar cos_lam = std::cos(lam);

        const Scalar tmp1 = cos_U2 * sin_lam;
        const Scalar tmp2 = cos_U1 * sin_U2 - sin_U1 * cos_U2 * cos_lam;
        sin_sigma = std::sqrt(tmp1 * tmp1 + tmp2 * tmp2);

        if (sin_sigma < 1e-12) {
            cos_sigma = sin_U1 * sin_U2 + cos_U1 * cos_U2 * cos_lam;
            if (cos_sigma > 0.0) {
                return 0.0;
            }
            return haversine_distance(lat1, lon1, lat2, lon2);
        }

        cos_sigma = sin_U1 * sin_U2 + cos_U1 * cos_U2 * cos_lam;
        sigma = std::atan2(sin_sigma, cos_sigma);

        sin_alpha = cos_U1 * cos_U2 * sin_lam / sin_sigma;
        cos2_alpha = 1.0 - sin_alpha * sin_alpha;

        if (cos2_alpha < 1e-12) {
            cos_2sigma_m = 0.0;
        } else {
            cos_2sigma_m = cos_sigma - 2.0 * sin_U1 * sin_U2 / cos2_alpha;
        }

        C_coeff = f / 16.0 * cos2_alpha * (4.0 + f * (4.0 - 3.0 * cos2_alpha));

        const Scalar lam_prev = lam;
        lam = L + (1.0 - C_coeff) * f * sin_alpha *
              (sigma + C_coeff * sin_sigma *
               (cos_2sigma_m + C_coeff * cos_sigma *
                (-1.0 + 2.0 * cos_2sigma_m * cos_2sigma_m)));

        if (std::abs(lam - lam_prev) < 1e-12) {
            converged = true;
            break;
        }
    }

    if (!converged) {
        return haversine_distance(lat1, lon1, lat2, lon2);
    }

    const Scalar u2 = cos2_alpha * (a * a - b * b) / (b * b);
    const Scalar A_coef = 1.0 + u2 / 16384.0 *
                          (4096.0 + u2 * (-768.0 + u2 * (320.0 - 175.0 * u2)));
    const Scalar B_coef = u2 / 1024.0 *
                          (256.0 + u2 * (-128.0 + u2 * (74.0 - 47.0 * u2)));

    const Scalar delta_sigma = B_coef * sin_sigma *
        (cos_2sigma_m + B_coef / 4.0 *
         (cos_sigma * (-1.0 + 2.0 * cos_2sigma_m * cos_2sigma_m) -
          B_coef / 6.0 * cos_2sigma_m * (-3.0 + 4.0 * sin_sigma * sin_sigma) *
          (-3.0 + 4.0 * cos_2sigma_m * cos_2sigma_m)));

    return b * A_coef * (sigma - delta_sigma);
}

}  // namespace jihad::math
