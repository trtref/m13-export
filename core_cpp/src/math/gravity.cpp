// SPDX-License-Identifier: Apache-2.0
// jihad/math/gravity.cpp — Bit-exact ports of EarthModel.gravity_* methods.
//
// CATEGORY: flight_essential

#include "jihad/math/gravity.hpp"

#include <cmath>
#include <cstring>

#include "jihad/math/geodesy.hpp"

namespace jihad::math {

using wgs84::A;
using wgs84::E2;
using wgs84::J2;
using wgs84::J3;
using wgs84::J4;
using wgs84::MU;
using wgs84::OMEGA_E;

namespace {

constexpr Scalar G0_SURFACE = 9.80665;

inline Scalar sign_of(Scalar x) {
    return (x > 0.0) - (x < 0.0);
}

}  // namespace

// ---------------------------------------------------------------------------
// Constant gravity
// ---------------------------------------------------------------------------
Vector3 gravity_constant(Scalar mass) {
    return Vector3(0.0, 0.0, G0_SURFACE * mass);
}

// ---------------------------------------------------------------------------
// Somigliana
// ---------------------------------------------------------------------------
Vector3 gravity_somigliana(Scalar lat, Scalar alt, Scalar mass) {
    const Scalar sin_lat = std::sin(lat);
    const Scalar sin_lat2 = sin_lat * sin_lat;

    constexpr Scalar g_equator = 9.7803253359;
    constexpr Scalar k = 0.00193185265241;
    constexpr Scalar e2 = 0.00669437999014;

    const Scalar g_surface = g_equator * (1.0 + k * sin_lat2) /
                             std::sqrt(1.0 - e2 * sin_lat2);

    // Inverse-square altitude correction (matches Python: g_eff = g_surface * (R/(R+h))^2)
    const Scalar R = A;
    const Scalar ratio = R / (R + alt);
    const Scalar g = g_surface * ratio * ratio;

    return Vector3(0.0, 0.0, g * mass);
}

// ---------------------------------------------------------------------------
// J2 (NED output)
// ---------------------------------------------------------------------------
Vector3 gravity_j2(const Vector3& pos_ecef, Scalar mass) {
    const Scalar x = pos_ecef(0);
    const Scalar y = pos_ecef(1);
    const Scalar z = pos_ecef(2);
    const Scalar r = std::sqrt(x * x + y * y + z * z);

    if (r < 1e6) {
        return gravity_constant(mass);
    }

    const Scalar r2 = r * r;
    const Scalar re_r = A / r;
    const Scalar re_r2 = re_r * re_r;
    const Scalar z_r = z / r;
    const Scalar z_r2 = z_r * z_r;
    const Scalar mu_r2 = MU / r2;
    const Scalar j2_term = 1.5 * J2 * re_r2;

    Vector3 g_ecef;
    g_ecef(0) = -mu_r2 * (x / r) * (1.0 + j2_term * (1.0 - 5.0 * z_r2));
    g_ecef(1) = -mu_r2 * (y / r) * (1.0 + j2_term * (1.0 - 5.0 * z_r2));
    g_ecef(2) = -mu_r2 * (z / r) * (1.0 + j2_term * (3.0 - 5.0 * z_r2));

    NavLLA lla = ecef_to_lla(pos_ecef);
    Matrix3 C = rot_ecef_to_ned(lla.lat_rad, lla.lon_rad);

    return (C * g_ecef) * mass;
}

// ---------------------------------------------------------------------------
// J2-J3-J4 (NED output)
// ---------------------------------------------------------------------------
Vector3 gravity_j2_j3_j4(const Vector3& pos_ecef, Scalar mass) {
    const Scalar x = pos_ecef(0);
    const Scalar y = pos_ecef(1);
    const Scalar z = pos_ecef(2);
    const Scalar r = std::sqrt(x * x + y * y + z * z);

    if (r < 1e6) {
        return gravity_constant(mass);
    }

    const Scalar r2 = r * r;
    const Scalar r3 = r2 * r;
    const Scalar r4 = r2 * r2;

    const Scalar Re = A;
    const Scalar Re2 = Re * Re;
    const Scalar Re3 = Re2 * Re;
    const Scalar Re4 = Re2 * Re2;

    const Scalar sin_phi = z / r;
    const Scalar sin_phi2 = sin_phi * sin_phi;
    const Scalar sin_phi3 = sin_phi2 * sin_phi;
    const Scalar sin_phi4 = sin_phi2 * sin_phi2;

    const Scalar mu_r2 = MU / r2;

    const Scalar j2_radial = 1.5 * J2 * (Re2 / r2) * (1.0 - 3.0 * sin_phi2);
    const Scalar j3_radial = 2.0 * J3 * (Re3 / r3) * (5.0 * sin_phi3 - 3.0 * sin_phi);
    const Scalar j4_radial = (5.0 / 8.0) * J4 * (Re4 / r4) *
                             (35.0 * sin_phi4 - 30.0 * sin_phi2 + 3.0);

    const Scalar g_r = -mu_r2 * (1.0 + j2_radial + j3_radial + j4_radial);

    const Scalar one_minus_sin2 = 1.0 - sin_phi2;
    const Scalar sqrt_1mssin2 = std::sqrt(one_minus_sin2);

    const Scalar j2_phi = 3.0 * J2 * (Re2 / r2) * sin_phi * sqrt_1mssin2;
    const Scalar j3_phi = 1.5 * J3 * (Re3 / r3) * (5.0 * sin_phi2 - 1.0) * sqrt_1mssin2;
    const Scalar j4_phi = (5.0 / 2.0) * J4 * (Re4 / r4) * sin_phi *
                          (7.0 * sin_phi2 - 3.0) * sqrt_1mssin2;

    const Scalar g_phi = -mu_r2 * (j2_phi + j3_phi + j4_phi);

    Scalar cos_phi = sqrt_1mssin2;
    if (cos_phi < 1e-10) cos_phi = 1e-10;

    const Scalar p = std::sqrt(x * x + y * y);
    Vector3 g_ecef;
    if (p < 1e-10) {
        g_ecef << 0.0, 0.0, g_r * sign_of(z);
    } else {
        const Scalar cos_lon = x / p;
        const Scalar sin_lon = y / p;

        g_ecef(0) = g_r * (x / r) - g_phi * (z * cos_lon / r);
        g_ecef(1) = g_r * (y / r) - g_phi * (z * sin_lon / r);
        g_ecef(2) = g_r * (z / r) + g_phi * (p / r);
    }

    NavLLA lla = ecef_to_lla(pos_ecef);
    Matrix3 C = rot_ecef_to_ned(lla.lat_rad, lla.lon_rad);

    return (C * g_ecef) * mass;
}

// ---------------------------------------------------------------------------
// gravity_ecef (chooses model)
// ---------------------------------------------------------------------------
Vector3 gravity_ecef(const Vector3& pos_ecef, const char* model) {
    const Scalar x = pos_ecef(0);
    const Scalar y = pos_ecef(1);
    const Scalar z = pos_ecef(2);
    const Scalar r = std::sqrt(x * x + y * y + z * z);

    auto constant_in_ecef = [&]() -> Vector3 {
        NavLLA lla = ecef_to_lla(pos_ecef);
        Matrix3 C_ned_to_ecef = rot_ecef_to_ned(lla.lat_rad, lla.lon_rad).transpose();
        return C_ned_to_ecef * Vector3(0.0, 0.0, G0_SURFACE);
    };

    if (r < 1e6) {
        return constant_in_ecef();
    }

    if (std::strcmp(model, "constant") == 0) {
        return constant_in_ecef();
    }

    const Scalar r2 = r * r;
    const Scalar Re = A;
    const Scalar Re2 = Re * Re;

    const Scalar sin_phi = z / r;
    const Scalar sin_phi2 = sin_phi * sin_phi;

    const Scalar mu_r2 = MU / r2;

    Scalar j2_radial = 1.5 * J2 * (Re2 / r2) * (1.0 - 3.0 * sin_phi2);
    Scalar g_r = -mu_r2 * (1.0 + j2_radial);

    const Scalar one_minus_sin2 = 1.0 - sin_phi2;
    const Scalar sqrt_1mssin2 = std::sqrt(one_minus_sin2);
    Scalar j2_phi = 3.0 * J2 * (Re2 / r2) * sin_phi * sqrt_1mssin2;
    Scalar g_phi = -mu_r2 * j2_phi;

    if (std::strcmp(model, "j2_j3_j4") == 0) {
        const Scalar r3 = r2 * r;
        const Scalar r4 = r2 * r2;
        const Scalar Re3 = Re2 * Re;
        const Scalar Re4 = Re2 * Re2;
        const Scalar sin_phi3 = sin_phi2 * sin_phi;
        const Scalar sin_phi4 = sin_phi2 * sin_phi2;

        const Scalar j3_radial = 2.0 * J3 * (Re3 / r3) * (5.0 * sin_phi3 - 3.0 * sin_phi);
        const Scalar j4_radial = (5.0 / 8.0) * J4 * (Re4 / r4) *
                                 (35.0 * sin_phi4 - 30.0 * sin_phi2 + 3.0);
        g_r = -mu_r2 * (1.0 + j2_radial + j3_radial + j4_radial);

        const Scalar j3_phi = 1.5 * J3 * (Re3 / r3) * (5.0 * sin_phi2 - 1.0) * sqrt_1mssin2;
        const Scalar j4_phi = (5.0 / 2.0) * J4 * (Re4 / r4) * sin_phi *
                              (7.0 * sin_phi2 - 3.0) * sqrt_1mssin2;
        g_phi = -mu_r2 * (j2_phi + j3_phi + j4_phi);
    }

    const Scalar p = std::sqrt(x * x + y * y);
    if (p < 1e-10) {
        return Vector3(0.0, 0.0, g_r * sign_of(z));
    }

    const Scalar cos_lon = x / p;
    const Scalar sin_lon = y / p;

    Vector3 g;
    g(0) = g_r * (x / r) - g_phi * (z * cos_lon / r);
    g(1) = g_r * (y / r) - g_phi * (z * sin_lon / r);
    g(2) = g_r * (z / r) + g_phi * (p / r);
    return g;
}

// ---------------------------------------------------------------------------
// Coriolis / centrifugal
// ---------------------------------------------------------------------------
Vector3 coriolis_acceleration(const Vector3& vel_ecef) {
    const Vector3 omega(0.0, 0.0, OMEGA_E);
    return -2.0 * omega.cross(vel_ecef);
}

Vector3 centrifugal_acceleration(const Vector3& pos_ecef) {
    const Vector3 omega(0.0, 0.0, OMEGA_E);
    return -omega.cross(omega.cross(pos_ecef));
}

}  // namespace jihad::math
