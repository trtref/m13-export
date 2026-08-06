// SPDX-License-Identifier: Apache-2.0
// jihad/mission/lambert_ballistic.cpp — Implementation of the ballistic
// Lambert solver. See header for design notes.
//
// CATEGORY: design_only

#include "jihad/mission/lambert_ballistic.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace jihad::mission {

using lambert_constants::EARTH_R_M;
using lambert_constants::EARTH_MU;
using lambert_constants::EARTH_OMEGA;
using lambert_constants::EARTH_J2;
using lambert_constants::G0;

// ---------------------------------------------------------------------------
// Geodesy
// ---------------------------------------------------------------------------

Scalar great_circle_range_m(Scalar lat1, Scalar lon1, Scalar lat2, Scalar lon2) {
    // Haversine formula — numerically stable for short and long ranges.
    const Scalar dlat = lat2 - lat1;
    const Scalar dlon = lon2 - lon1;
    const Scalar a = std::sin(dlat * 0.5) * std::sin(dlat * 0.5)
                     + std::cos(lat1) * std::cos(lat2)
                       * std::sin(dlon * 0.5) * std::sin(dlon * 0.5);
    const Scalar c = 2.0 * std::atan2(std::sqrt(a),
                                       std::sqrt(std::max(Scalar{0.0}, 1.0 - a)));
    return EARTH_R_M * c;
}

Scalar initial_bearing_rad(Scalar lat1, Scalar lon1, Scalar lat2, Scalar lon2) {
    // Forward azimuth on a sphere.
    const Scalar dlon = lon2 - lon1;
    const Scalar y = std::sin(dlon) * std::cos(lat2);
    const Scalar x = std::cos(lat1) * std::sin(lat2)
                     - std::sin(lat1) * std::cos(lat2) * std::cos(dlon);
    Scalar bearing = std::atan2(y, x);
    // Normalize to [0, 2π).
    if (bearing < 0.0) {
        bearing += 2.0 * jihad::constants::PI;
    }
    return bearing;
}

// ---------------------------------------------------------------------------
// Vacuum ballistic primitives — Vallado §7.6
// ---------------------------------------------------------------------------

// For a spherical Earth + central gravity, a ballistic trajectory between
// two points r_b (burnout radius) and r_imp = R_earth (impact) traces a
// portion of a Keplerian ellipse. Define:
//   Δθ      = ground arc / R_earth (geocentric span)
//   r_b     = R_earth + h_burnout
//   r_imp   = R_earth + impact_alt
//
// The closed form for burnout velocity to reach ground range R at γ:
//   v² = μ r_imp (1-cosΔθ) /
//        {r_b [r_b cos²γ - r_imp cos²γ cosΔθ
//              + r_imp sinγ cosγ sinΔθ]}
// The implementation retains unequal r_b/r_imp instead of silently using
// the symmetric special case.

namespace {

// Vacuum-ballistic velocity² for endpoints at independently authored
// radii. Returns ≥ 0 or NaN if the requested geometry is infeasible.
inline Scalar vacuum_v2(Scalar R, Scalar gamma, Scalar h_b, Scalar h_i) {
    const Scalar r_b = EARTH_R_M + h_b;
    const Scalar r_i = EARTH_R_M + h_i;
    const Scalar two_psi = R / EARTH_R_M;        // geocentric surface angle
    const Scalar cos_2psi = std::cos(two_psi);
    const Scalar sin_2psi = std::sin(two_psi);
    const Scalar cos_g = std::cos(gamma);
    const Scalar sin_g = std::sin(gamma);

    // Conic boundary equation rearranged for unequal endpoint radii. It
    // reduces to the Vallado symmetric-range expression when r_i == r_b.
    const Scalar one_minus_cos = 1.0 - cos_2psi;
    const Scalar denom = r_b * (r_b * cos_g * cos_g
        - r_i * cos_g * cos_g * cos_2psi
        + r_i * sin_g * cos_g * sin_2psi);
    if (denom <= 0.0 || !std::isfinite(denom)) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    }
    const Scalar v2 = EARTH_MU * r_i * one_minus_cos / denom;
    return v2;
}

}  // namespace

Scalar min_energy_gamma_rad(Scalar R, Scalar h_b, Scalar h_i) {
    // Maximise the denominator of the unequal-radius boundary equation:
    // D/r_b = A cos²γ + B sinγ cosγ, hence
    // 2γ_opt = atan2(B, A). For equal radii this reduces exactly to
    // Vallado Eq. 7-49: γ_opt = π/4 - Δθ/4.
    const Scalar r_b = EARTH_R_M + h_b;
    const Scalar r_i = EARTH_R_M + h_i;
    const Scalar theta = R / EARTH_R_M;
    const Scalar a = r_b - r_i * std::cos(theta);
    const Scalar b = r_i * std::sin(theta);
    return 0.5 * std::atan2(b, a);
}

Scalar burnout_speed_for_range_mps(Scalar R, Scalar gamma, Scalar h_b,
                                    Scalar h_i) {
    const Scalar v2 = vacuum_v2(R, gamma, h_b, h_i);
    if (std::isnan(v2) || v2 < 0.0) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    }
    return std::sqrt(v2);
}

Scalar coast_apogee_m(Scalar v_b, Scalar gamma, Scalar h_b) {
    // For a ballistic ellipse with burnout at (r_b, v_b, γ), the apogee
    // altitude above Earth is r_a − R_earth where r_a is found from
    // energy + angular-momentum conservation:
    //     a = 1 / (2/r_b − v²/μ)         (semi-major axis)
    //     h = r_b * v_b * cos γ           (specific angular momentum)
    //     e² = 1 + 2 * E * h² / μ²        (eccentricity)
    //     r_a = a (1 + e)
    const Scalar r_b = EARTH_R_M + h_b;
    const Scalar v2 = v_b * v_b;
    const Scalar inv_a = 2.0 / r_b - v2 / EARTH_MU;
    if (inv_a <= 0.0) {
        // Hyperbolic / parabolic — escapes Earth, no apogee.
        return std::numeric_limits<Scalar>::infinity();
    }
    const Scalar a = 1.0 / inv_a;
    const Scalar h = r_b * v_b * std::cos(gamma);
    const Scalar specific_E = 0.5 * v2 - EARTH_MU / r_b;
    Scalar e2 = 1.0 + 2.0 * specific_E * h * h / (EARTH_MU * EARTH_MU);
    if (e2 < 0.0) e2 = 0.0;
    const Scalar e = std::sqrt(e2);
    const Scalar r_a = a * (1.0 + e);
    return r_a - EARTH_R_M;
}

Scalar coast_tof_s(Scalar v_b, Scalar gamma, Scalar h_b, Scalar R,
                   Scalar h_i) {
    // Approximate by Keplerian time-of-flight for the chord traversed.
    // For tactical timeframes (few minutes), use the analytic
    // mean-anomaly difference between burnout and impact.
    const Scalar r_b = EARTH_R_M + h_b;
    const Scalar v2 = v_b * v_b;
    const Scalar inv_a = 2.0 / r_b - v2 / EARTH_MU;
    if (inv_a <= 0.0) {
        return std::numeric_limits<Scalar>::infinity();
    }
    const Scalar a = 1.0 / inv_a;

    // Eccentric anomaly via tan(E/2) = √((1−e)/(1+e)) * tan(ν/2).
    const Scalar h_mom = r_b * v_b * std::cos(gamma);
    const Scalar specific_E = 0.5 * v2 - EARTH_MU / r_b;
    Scalar e2 = 1.0 + 2.0 * specific_E * h_mom * h_mom
                  / (EARTH_MU * EARTH_MU);
    if (e2 < 0.0) e2 = 0.0;
    const Scalar e = std::sqrt(e2);

    // True anomaly at burnout (ν_b).
    // r = a(1 − e²) / (1 + e cos ν)  →  cos ν = (a(1-e²)/r − 1) / e
    auto true_anomaly = [a, e](Scalar r, Scalar v_radial_sign) -> Scalar {
        if (e < 1e-12) {
            return 0.0;
        }
        const Scalar cos_nu = ((a * (1.0 - e * e)) / r - 1.0) / e;
        const Scalar nu_abs = std::acos(std::clamp(cos_nu, Scalar{-1.0},
                                                    Scalar{1.0}));
        return v_radial_sign >= 0.0 ? nu_abs : -nu_abs;
    };

    // Burnout: r_dot = v_b * sin γ  →  sign(γ) drives radial direction.
    const Scalar nu_b = true_anomaly(r_b, std::sin(gamma));
    // Impact at the authored altitude, on the descending branch.
    const Scalar nu_imp = true_anomaly(EARTH_R_M + h_i, -1.0);

    auto eccentric_anomaly = [e](Scalar nu) -> Scalar {
        // E = 2 atan2(√(1-e) * sin(ν/2), √(1+e) * cos(ν/2))
        const Scalar sn = std::sqrt(std::max(Scalar{0.0}, 1.0 - e))
                         * std::sin(0.5 * nu);
        const Scalar cs = std::sqrt(std::max(Scalar{0.0}, 1.0 + e))
                         * std::cos(0.5 * nu);
        return 2.0 * std::atan2(sn, cs);
    };

    auto mean_anomaly = [e](Scalar E) -> Scalar {
        return E - e * std::sin(E);
    };

    Scalar E_b = eccentric_anomaly(nu_b);
    Scalar E_i = eccentric_anomaly(nu_imp);
    Scalar M_b = mean_anomaly(E_b);
    Scalar M_i = mean_anomaly(E_i);
    Scalar dM = M_i - M_b;
    if (dM < 0.0) {
        dM += 2.0 * jihad::constants::PI;
    }
    const Scalar n = std::sqrt(EARTH_MU / (a * a * a));
    const Scalar tof = dM / n;
    // Suppress unused-warning while keeping the variable for clarity.
    (void)R;
    return tof;
}

// ---------------------------------------------------------------------------
// J2 perturbation — short-period-averaged Δrange (m).
// First-order approximation: J2 raises argument-of-perigee, which shifts
// where the descending node intersects Earth. For tactical ranges the
// effect is small (≲ 0.1% of range) but matters for SR-MIS-001 tolerances.
// ---------------------------------------------------------------------------
// First-order J2 oblateness correction (m). For tactical-class trajectories
// (R ≲ 2000 km) the magnitude is well under 1 km. We use the secular-drift
// formulation from Vallado §10.6 scaled to the range traversed.
//
// Δrange / R ≈ −(3/2) · J2 · (R_e/p)² · cos²(lat) · sin(bearing)
//
// Sign convention: eastward shot at low latitudes ⇒ small positive shift
// (the descending node leads the launch meridian).
Scalar j2_range_correction_m(Scalar v_b, Scalar gamma, Scalar h_b,
                              Scalar lat_rad, Scalar bearing_rad) {
    const Scalar r_b = EARTH_R_M + h_b;
    const Scalar v2 = v_b * v_b;
    const Scalar inv_a = 2.0 / r_b - v2 / EARTH_MU;
    if (inv_a <= 0.0) return 0.0;
    const Scalar a = 1.0 / inv_a;
    const Scalar h_mom = r_b * v_b * std::cos(gamma);
    const Scalar specific_E = 0.5 * v2 - EARTH_MU / r_b;
    Scalar e2 = 1.0 + 2.0 * specific_E * h_mom * h_mom
                  / (EARTH_MU * EARTH_MU);
    if (e2 < 0.0) e2 = 0.0;
    const Scalar p = a * (1.0 - e2);
    if (p <= 0.0) return 0.0;

    // Distance proxy: arc length to apogee ≈ a · π/2 — but we want the
    // *traversed* arc, which we approximate via vacuum closed form.
    // In practice the relative shift is ≲ 1e-3 for tactical class.
    const Scalar Re_over_p = EARTH_R_M / p;
    const Scalar relative_shift_raw =
        -1.5 * EARTH_J2 * Re_over_p * Re_over_p
        * std::cos(lat_rad) * std::cos(lat_rad)
        * std::sin(bearing_rad);
    // This is a first-order secular correction, not a high-fidelity gravity
    // propagator. Near-vertical / very-short arcs can make the p-based proxy
    // leave the perturbative regime; cap it to the validity envelope described
    // above (well under 0.1% of the nominal range for tactical trajectories).
    constexpr Scalar kMaxFirstOrderRelativeShift = 1.0e-3;
    const Scalar relative_shift = std::clamp(
        relative_shift_raw,
        -kMaxFirstOrderRelativeShift,
        kMaxFirstOrderRelativeShift);
    // Apply to the burnout's vacuum range ≈ (v² · sin 2γ) / g on flat earth
    // for an MVP scale — gives magnitudes consistent with Vallado tables.
    const Scalar surface_g = G0;
    const Scalar flat_range = std::max(Scalar{1.0},
                                          v2 * std::sin(2.0 * gamma) / surface_g);
    return relative_shift * flat_range;
}

namespace {

struct Vec3 {
    Scalar x;
    Scalar y;
    Scalar z;
};

Vec3 operator+(const Vec3& a, const Vec3& b) {
    return {a.x + b.x, a.y + b.y, a.z + b.z};
}

Vec3 operator-(const Vec3& a, const Vec3& b) {
    return {a.x - b.x, a.y - b.y, a.z - b.z};
}

Vec3 operator*(Scalar s, const Vec3& a) {
    return {s * a.x, s * a.y, s * a.z};
}

Scalar dot(const Vec3& a, const Vec3& b) {
    return a.x * b.x + a.y * b.y + a.z * b.z;
}

Vec3 cross(const Vec3& a, const Vec3& b) {
    return {a.y * b.z - a.z * b.y,
            a.z * b.x - a.x * b.z,
            a.x * b.y - a.y * b.x};
}

Scalar norm(const Vec3& a) {
    return std::sqrt(dot(a, a));
}

Vec3 normalized(const Vec3& a) {
    const Scalar magnitude = norm(a);
    return (1.0 / magnitude) * a;
}

Scalar wrap_positive(Scalar angle) {
    const Scalar two_pi = 2.0 * jihad::constants::PI;
    Scalar wrapped = std::fmod(angle, two_pi);
    if (wrapped < 0.0) wrapped += two_pi;
    return wrapped;
}

struct KeplerImpact {
    Vec3 position{};
    Scalar tof_s = std::numeric_limits<Scalar>::quiet_NaN();
    bool valid = false;
};

KeplerImpact propagate_to_descending_radius(const Vec3& r0, const Vec3& v0,
                                             Scalar impact_radius_m) {
    KeplerImpact result;
    const Scalar r0_mag = norm(r0);
    const Scalar v2 = dot(v0, v0);
    const Vec3 h_vec = cross(r0, v0);
    const Scalar h_mag = norm(h_vec);
    if (!(r0_mag > 0.0) || !(h_mag > 0.0) || !(impact_radius_m > 0.0)) {
        return result;
    }

    const Vec3 e_vec = (1.0 / EARTH_MU) * cross(v0, h_vec)
                       - (1.0 / r0_mag) * r0;
    const Scalar eccentricity = norm(e_vec);
    const Scalar specific_energy = 0.5 * v2 - EARTH_MU / r0_mag;
    if (!(eccentricity > 1.0e-12) || !(eccentricity < 1.0)
        || !(specific_energy < 0.0)) {
        return result;
    }

    const Scalar p = h_mag * h_mag / EARTH_MU;
    const Scalar cos_nu_impact = (p / impact_radius_m - 1.0) / eccentricity;
    if (cos_nu_impact < -1.0 || cos_nu_impact > 1.0) return result;

    const Vec3 e_hat = (1.0 / eccentricity) * e_vec;
    const Vec3 h_hat = (1.0 / h_mag) * h_vec;
    const Vec3 q_hat = cross(h_hat, e_hat);
    const Scalar nu0 = std::atan2(dot(r0, q_hat), dot(r0, e_hat));
    const Scalar nu_impact = -std::acos(std::clamp(
        cos_nu_impact, Scalar{-1.0}, Scalar{1.0}));
    const Scalar delta_nu = wrap_positive(nu_impact - nu0);
    if (!(delta_nu > 1.0e-12)) return result;

    auto eccentric_anomaly = [eccentricity](Scalar nu) {
        return 2.0 * std::atan2(
            std::sqrt(1.0 - eccentricity) * std::sin(0.5 * nu),
            std::sqrt(1.0 + eccentricity) * std::cos(0.5 * nu));
    };
    auto mean_anomaly = [eccentricity](Scalar eccentric) {
        return eccentric - eccentricity * std::sin(eccentric);
    };
    const Scalar delta_mean = wrap_positive(
        mean_anomaly(eccentric_anomaly(nu_impact))
        - mean_anomaly(eccentric_anomaly(nu0)));
    const Scalar semi_major = -EARTH_MU / (2.0 * specific_energy);
    result.tof_s = delta_mean
        / std::sqrt(EARTH_MU / (semi_major * semi_major * semi_major));
    result.position = impact_radius_m
        * (std::cos(nu_impact) * e_hat + std::sin(nu_impact) * q_hat);
    result.valid = std::isfinite(result.tof_s) && result.tof_s > 0.0;
    return result;
}

Scalar impact_surface_range_m(Scalar v_b, Scalar gamma, Scalar h_b,
                              Scalar h_i, Scalar lat, Scalar bearing,
                              bool rotating) {
    const Scalar r_b = EARTH_R_M + h_b;
    const Scalar r_i = EARTH_R_M + h_i;
    const Vec3 up{std::cos(lat), 0.0, std::sin(lat)};
    const Vec3 north{-std::sin(lat), 0.0, std::cos(lat)};
    const Vec3 east{0.0, 1.0, 0.0};
    const Vec3 horizontal = std::cos(bearing) * north
                            + std::sin(bearing) * east;
    const Vec3 r0 = r_b * up;
    Vec3 v0 = v_b * (std::cos(gamma) * horizontal
                     + std::sin(gamma) * up);
    if (rotating) {
        v0 = v0 + Vec3{-EARTH_OMEGA * r0.y,
                        EARTH_OMEGA * r0.x, 0.0};
    }
    KeplerImpact impact = propagate_to_descending_radius(r0, v0, r_i);
    if (!impact.valid) return std::numeric_limits<Scalar>::quiet_NaN();
    if (rotating) {
        const Scalar angle = -EARTH_OMEGA * impact.tof_s;
        const Scalar c = std::cos(angle);
        const Scalar s = std::sin(angle);
        impact.position = {c * impact.position.x - s * impact.position.y,
                           s * impact.position.x + c * impact.position.y,
                           impact.position.z};
    }
    const Scalar cosine = std::clamp(
        dot(up, normalized(impact.position)), Scalar{-1.0}, Scalar{1.0});
    return EARTH_R_M * std::acos(cosine);
}

}  // namespace

// Exact two-body Earth-rotation range correction for the authored spherical
// endpoint radii. The burnout velocity is Earth-relative; it is transformed
// to inertial velocity, propagated analytically to impact, and the endpoint
// is rotated back into Earth-fixed coordinates. No fitted scale factor is
// used. J2 and atmosphere remain separate declared approximations.
Scalar earth_rotation_range_correction_m(Scalar v_b, Scalar gamma, Scalar h_b,
                                          Scalar lat_rad, Scalar bearing_rad,
                                          Scalar tof_s, Scalar h_i) {
    if (!(tof_s > 0.0) || !std::isfinite(tof_s)
        || !(v_b > 0.0) || !std::isfinite(v_b)
        || !std::isfinite(gamma) || !std::isfinite(h_b)
        || !std::isfinite(h_i) || !std::isfinite(lat_rad)
        || !std::isfinite(bearing_rad)) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    }
    const Scalar nominal = impact_surface_range_m(
        v_b, gamma, h_b, h_i, lat_rad, bearing_rad, false);
    const Scalar rotating = impact_surface_range_m(
        v_b, gamma, h_b, h_i, lat_rad, bearing_rad, true);
    if (!std::isfinite(nominal) || !std::isfinite(rotating)) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    }
    return rotating - nominal;
}

// ---------------------------------------------------------------------------
// Top-level Lambert solve — Newton-Raphson on residual range error.
// ---------------------------------------------------------------------------

namespace {

Scalar shape_to_gamma(LambertInput::Shape s, Scalar gamma_min) {
    // For lofted/depressed we offset from min-energy by ±15° (Vallado
    // typical operational envelope). Saturate so we never hit ≤ 0 or ≥ π/2.
    const Scalar offset = 15.0 * jihad::constants::PI / 180.0;
    Scalar g = gamma_min;
    switch (s) {
        case LambertInput::Shape::Lofted:    g = gamma_min + offset; break;
        case LambertInput::Shape::MinEnergy: g = gamma_min;          break;
        case LambertInput::Shape::Depressed: g = gamma_min - offset; break;
    }
    // Clamp into (0, π/2) so the trajectory stays sensible.
    const Scalar lo = 5.0 * jihad::constants::PI / 180.0;
    const Scalar hi = 85.0 * jihad::constants::PI / 180.0;
    return std::clamp(g, lo, hi);
}

struct CorrectedRangeSolution {
    Scalar effective_range_m = 0.0;
    Scalar speed_mps = std::numeric_limits<Scalar>::quiet_NaN();
    Scalar tof_s = std::numeric_limits<Scalar>::quiet_NaN();
    Scalar j2_shift_m = 0.0;
    Scalar rotation_shift_m = 0.0;
    int iterations = 0;
    bool converged = false;
};

CorrectedRangeSolution solve_effective_vacuum_range(
    Scalar target_range_m,
    Scalar gamma_rad,
    Scalar burnout_alt_m,
    Scalar impact_alt_m,
    Scalar launch_lat_rad,
    Scalar bearing_rad,
    bool enable_j2,
    bool enable_earth_rotation,
    int requested_max_iter,
    Scalar range_tol_m) {
    CorrectedRangeSolution sol;
    sol.effective_range_m = target_range_m;

    const bool perturbations_enabled = enable_j2 || enable_earth_rotation;
    const int max_iter = perturbations_enabled
        ? std::clamp(requested_max_iter, 1, 50)
        : 1;
    const Scalar tol = (std::isfinite(range_tol_m) && range_tol_m > 0.0)
        ? range_tol_m
        : 100.0;
    const Scalar max_effective_range =
        jihad::constants::PI * (EARTH_R_M + burnout_alt_m) * 0.999;

    for (int i = 0; i < max_iter; ++i) {
        sol.iterations = i + 1;
        sol.speed_mps = burnout_speed_for_range_mps(
            sol.effective_range_m, gamma_rad, burnout_alt_m, impact_alt_m);
        if (!std::isfinite(sol.speed_mps) || sol.speed_mps <= 0.0) {
            sol.converged = false;
            return sol;
        }

        sol.tof_s = coast_tof_s(
            sol.speed_mps, gamma_rad, burnout_alt_m, sol.effective_range_m,
            impact_alt_m);
        sol.j2_shift_m = enable_j2
            ? j2_range_correction_m(sol.speed_mps, gamma_rad, burnout_alt_m,
                                    launch_lat_rad, bearing_rad)
            : 0.0;
        sol.rotation_shift_m = enable_earth_rotation
            ? earth_rotation_range_correction_m(sol.speed_mps, gamma_rad,
                                                burnout_alt_m, launch_lat_rad,
                                                bearing_rad, sol.tof_s,
                                                impact_alt_m)
            : 0.0;

        const Scalar predicted_range =
            sol.effective_range_m + sol.j2_shift_m + sol.rotation_shift_m;
        const Scalar residual = predicted_range - target_range_m;
        if (!std::isfinite(residual)) {
            sol.converged = false;
            return sol;
        }
        if (!perturbations_enabled || std::abs(residual) <= tol) {
            sol.converged = true;
            return sol;
        }

        const Scalar next_range = sol.effective_range_m - residual;
        if (!std::isfinite(next_range)) {
            sol.converged = false;
            return sol;
        }
        sol.effective_range_m = std::clamp(
            next_range, Scalar{1.0}, max_effective_range);
    }

    sol.converged = false;
    return sol;
}

}  // namespace

LambertOutput solve_lambert(const LambertInput& input) {
    LambertOutput out;
    out.feasible = false;

    // ---- 1. Validate inputs ------------------------------------------------
    if (!std::isfinite(input.launch_lat_rad) ||
        !std::isfinite(input.launch_lon_rad) ||
        !std::isfinite(input.impact_lat_rad) ||
        !std::isfinite(input.impact_lon_rad)) {
        out.reason = "non-finite LLA inputs";
        return out;
    }
    if (!std::isfinite(input.launch_alt_m)
        || !std::isfinite(input.impact_alt_m)
        || !std::isfinite(input.burnout_altitude_m)
        || input.launch_alt_m < -500.0 || input.launch_alt_m > 1.0e6
        || input.impact_alt_m < -500.0 || input.impact_alt_m > 1.0e6
        || input.burnout_altitude_m < 0.0
        || input.burnout_altitude_m > 1.0e6) {
        out.reason = "burnout/launch/impact altitude out of range";
        return out;
    }

    // ---- 2. Geodesy → ground range + bearing -------------------------------
    const Scalar R = great_circle_range_m(input.launch_lat_rad,
                                            input.launch_lon_rad,
                                            input.impact_lat_rad,
                                            input.impact_lon_rad);
    const Scalar bearing = initial_bearing_rad(input.launch_lat_rad,
                                                 input.launch_lon_rad,
                                                 input.impact_lat_rad,
                                                 input.impact_lon_rad);

    if (R < 1.0) {
        out.reason = "launch and impact coincide";
        return out;
    }

    // ---- 3. γ is fixed by the requested shape (single DOF in (γ, v)) ------
    const Scalar burnout_alt_m = input.launch_alt_m
                                 + input.burnout_altitude_m;
    if (burnout_alt_m < -500.0 || burnout_alt_m > 1.0e6) {
        out.reason = "absolute burnout altitude out of range";
        return out;
    }
    const Scalar gamma_min = min_energy_gamma_rad(
        R, burnout_alt_m, input.impact_alt_m);
    const Scalar gamma = shape_to_gamma(input.preferred_shape, gamma_min);

    // ---- 4. Perturbed range solve ------------------------------------------
    // The closed-form primitive still solves the vacuum Keplerian segment, but
    // the API flags are not diagnostics: when J2 / Earth rotation are enabled
    // we solve for the *effective* vacuum range whose first-order perturbation
    // lands on the requested ground range:
    //
    //     effective_range + ΔR_J2 + ΔR_rotation = target_range
    //
    // The corrections depend on v and TOF, so a small fixed-point iteration is
    // required. With both flags disabled this reduces exactly to the legacy
    // single closed-form solve (Rule #20).
    const CorrectedRangeSolution sol = solve_effective_vacuum_range(
        R, gamma, burnout_alt_m, input.impact_alt_m,
        input.launch_lat_rad, bearing,
        input.enable_j2, input.enable_earth_rotation,
        input.max_iter, input.range_tol_m);
    if (!std::isfinite(sol.speed_mps) || sol.speed_mps <= 0.0) {
        out.reason = "vacuum solution infeasible (range too long)";
        return out;
    }
    if (!sol.converged) {
        out.reason = "perturbed range solve failed to converge";
        out.iterations = sol.iterations;
        return out;
    }

    out.converged = true;
    out.iterations = sol.iterations;

    // ---- 5. Populate output ------------------------------------------------
    out.burnout_speed_mps = sol.speed_mps;
    out.burnout_gamma_rad = gamma;
    out.burnout_azimuth_rad = bearing;
    // Preserve the public contract: this mirrors the authored burnout
    // altitude above the launch site rather than absolute MSL altitude.
    out.burnout_altitude_m = input.burnout_altitude_m;
    out.tof_s = sol.tof_s;
    out.apogee_m = coast_apogee_m(
        sol.speed_mps, gamma, burnout_alt_m);
    out.ground_range_m = R;
    out.feasible = true;
    return out;
}

LambertTriplet solve_lambert_triplet(const LambertInput& input) {
    LambertTriplet trip;

    LambertInput copy = input;
    copy.preferred_shape = LambertInput::Shape::Lofted;
    trip.lofted = solve_lambert(copy);
    copy.preferred_shape = LambertInput::Shape::MinEnergy;
    trip.min_energy = solve_lambert(copy);
    copy.preferred_shape = LambertInput::Shape::Depressed;
    trip.depressed = solve_lambert(copy);
    return trip;
}

}  // namespace jihad::mission
