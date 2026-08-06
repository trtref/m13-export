// SPDX-License-Identifier: Apache-2.0
// jihad/mission/footprint_envelope.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/footprint_envelope.hpp"

#include "jihad/mission/lambert_ballistic.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

namespace {

constexpr Scalar EARTH_R_M = lambert_constants::EARTH_R_M;

// Forward geodesic: given start (φ1, λ1), bearing θ, range d, return
// destination (φ2, λ2) on a sphere of radius EARTH_R_M.
struct LL { Scalar lat_rad; Scalar lon_rad; };
LL destination(Scalar lat1, Scalar lon1, Scalar bearing, Scalar range_m) {
    const Scalar dr = range_m / EARTH_R_M;
    const Scalar sin_l1 = std::sin(lat1);
    const Scalar cos_l1 = std::cos(lat1);
    const Scalar sin_dr = std::sin(dr);
    const Scalar cos_dr = std::cos(dr);
    const Scalar sin_b = std::sin(bearing);
    const Scalar cos_b = std::cos(bearing);

    LL out;
    out.lat_rad = std::asin(sin_l1 * cos_dr + cos_l1 * sin_dr * cos_b);
    out.lon_rad = lon1 + std::atan2(sin_b * sin_dr * cos_l1,
                                       cos_dr - sin_l1 * std::sin(out.lat_rad));
    return out;
}

// Solve range for given (v_burnout, γ, h_burnout) by binary search on R.
// `burnout_speed_for_range_mps` is monotonically increasing in R (for
// fixed γ < 45° + small) so this is well-defined for the typical
// tactical regime. Returns 0 if not feasible.
Scalar range_for_speed(Scalar v_target, Scalar gamma, Scalar h_burnout) {
    Scalar lo = 1.0e3;     // 1 km
    Scalar hi = 5.0e6;     // 5000 km cap
    if (v_target <= 0.0) return 0.0;
    // Sanity: ensure target lies in [v(lo), v(hi)].
    Scalar v_lo = burnout_speed_for_range_mps(lo, gamma, h_burnout);
    Scalar v_hi = burnout_speed_for_range_mps(hi, gamma, h_burnout);
    if (v_target < v_lo) return 0.0;
    if (v_target > v_hi) return hi;
    for (int i = 0; i < 60; ++i) {
        const Scalar mid = 0.5 * (lo + hi);
        const Scalar v_mid = burnout_speed_for_range_mps(mid, gamma, h_burnout);
        if (v_mid < v_target) {
            lo = mid;
        } else {
            hi = mid;
        }
        if ((hi - lo) < 100.0) break;       // 100 m resolution
    }
    return 0.5 * (lo + hi);
}

}  // namespace

FootprintEnvelope compute_footprint(const FootprintInputs& inp) {
    FootprintEnvelope env;
    if (inp.n_azimuth_samples < 4) {
        env.ok = false;
        env.error_message = "n_azimuth_samples must be >= 4";
        return env;
    }
    if (inp.v_burnout_min_mps <= 0.0
            || inp.v_burnout_max_mps <= inp.v_burnout_min_mps) {
        env.ok = false;
        env.error_message = "invalid burnout speed bounds";
        return env;
    }

    env.inner_ring.reserve(inp.n_azimuth_samples);
    env.outer_ring.reserve(inp.n_azimuth_samples);

    // Inner ring: minimum reachable range — high γ (steep loft) at
    // v_min minimises horizontal range while still putting the warhead
    // back on the ground.
    const Scalar gamma_inner = inp.gamma_burnout_max_rad;
    // Outer ring: maximum reachable range — γ_opt ≈ 45° at v_max.
    const Scalar gamma_outer = std::clamp(Scalar{M_PI / 4.0},
                                            inp.gamma_burnout_min_rad,
                                            inp.gamma_burnout_max_rad);

    const Scalar h_burnout = 0.0;   // simple: burnout at launch altitude
    for (int i = 0; i < inp.n_azimuth_samples; ++i) {
        const Scalar az = (2.0 * M_PI * i) / inp.n_azimuth_samples;

        FootprintSample s_in;
        s_in.azimuth_rad = az;
        s_in.range_m = range_for_speed(inp.v_burnout_min_mps,
                                          gamma_inner, h_burnout);
        if (s_in.range_m > 0.0) {
            const auto dest = destination(inp.site.lat_rad,
                                            inp.site.lon_rad,
                                            az, s_in.range_m);
            s_in.lat_rad = dest.lat_rad;
            s_in.lon_rad = dest.lon_rad;
            s_in.tof_s = coast_tof_s(inp.v_burnout_min_mps, gamma_inner,
                                       h_burnout, s_in.range_m);
            s_in.feasible = true;
        } else {
            s_in.feasible = false;
        }
        env.inner_ring.push_back(s_in);

        FootprintSample s_out;
        s_out.azimuth_rad = az;
        s_out.range_m = range_for_speed(inp.v_burnout_max_mps,
                                           gamma_outer, h_burnout);
        if (s_out.range_m > 0.0) {
            const auto dest = destination(inp.site.lat_rad,
                                            inp.site.lon_rad,
                                            az, s_out.range_m);
            s_out.lat_rad = dest.lat_rad;
            s_out.lon_rad = dest.lon_rad;
            s_out.tof_s = coast_tof_s(inp.v_burnout_max_mps, gamma_outer,
                                        h_burnout, s_out.range_m);
            s_out.feasible = true;
        } else {
            s_out.feasible = false;
        }
        env.outer_ring.push_back(s_out);
    }

    env.area_km2 = footprint_band_area_km2(env);
    env.ok = true;
    return env;
}

Scalar footprint_band_area_km2(const FootprintEnvelope& env) {
    // Approximate band area = π × (r_max² − r_min²) where r_avg ring radii.
    auto avg_range = [](const std::vector<FootprintSample>& ring) -> Scalar {
        if (ring.empty()) return 0.0;
        Scalar sum = 0.0;
        int count = 0;
        for (const auto& s : ring) {
            if (s.feasible) {
                sum += s.range_m;
                ++count;
            }
        }
        return count > 0 ? sum / count : 0.0;
    };
    const Scalar r_in_m  = avg_range(env.inner_ring);
    const Scalar r_out_m = avg_range(env.outer_ring);
    const Scalar area_m2 = M_PI * (r_out_m * r_out_m - r_in_m * r_in_m);
    return area_m2 / 1.0e6;     // m² → km²
}

}  // namespace jihad::mission
