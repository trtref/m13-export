// SPDX-License-Identifier: Apache-2.0
// jihad/mission/intercept_solver.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/intercept_solver.hpp"
#include "jihad/mission/lambert_ballistic.hpp"
#include "jihad/mission/targeting_solver.hpp"
#include "jihad/mission/trajectory_designer.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

// ---------------------------------------------------------------------------
// Constant-velocity propagation on a sphere.
// dt may be 0 → returns initial position.
// ---------------------------------------------------------------------------
Vector3 propagate_target_lla(const MovingTarget& tgt, Scalar dt) {
    Vector3 out;
    out(0) = tgt.init_lat_rad;
    out(1) = tgt.init_lon_rad;
    out(2) = tgt.init_alt_m;
    if (dt <= 0.0) return out;

    const Scalar dist = tgt.speed_mps * dt;
    const Scalar Re = lambert_constants::EARTH_R_M + tgt.init_alt_m;
    const Scalar ang = dist / Re;          // arc length / radius
    const Scalar lat0 = tgt.init_lat_rad;
    const Scalar lon0 = tgt.init_lon_rad;
    const Scalar hdg = tgt.heading_rad;

    // Forward-azimuth great-circle propagation (Bowditch).
    const Scalar lat = std::asin(std::sin(lat0) * std::cos(ang)
                                    + std::cos(lat0) * std::sin(ang)
                                      * std::cos(hdg));
    const Scalar dlon = std::atan2(std::sin(hdg) * std::sin(ang)
                                       * std::cos(lat0),
                                     std::cos(ang)
                                       - std::sin(lat0) * std::sin(lat));
    const Scalar lon = lon0 + dlon;
    out(0) = lat;
    out(1) = lon;
    return out;
}

// ---------------------------------------------------------------------------
// Estimate intercept time via collision-cone geometry.
// Solves:  ||P_target(t) − P_launch||  ==  V_m_avg · t
// for t > 0. We discretize-and-bisect — closed-form is messy on a sphere.
// ---------------------------------------------------------------------------
Scalar estimate_intercept_time_s(const LaunchSite& launch,
                                  const MovingTarget& tgt,
                                  Scalar v_m) {
    if (v_m <= 0.0) return 0.0;
    auto residual = [&](Scalar t) {
        const Vector3 p = propagate_target_lla(tgt, t);
        const Scalar gc = great_circle_range_m(launch.lat_rad,
                                                  launch.lon_rad,
                                                  p(0), p(1));
        return gc - v_m * t;
    };

    // Bracket: find a t_hi where residual goes negative (target reachable
    // because missile distance grows faster than range).
    Scalar t_hi = 1.0;
    Scalar r_hi = residual(t_hi);
    for (int i = 0; i < 30 && r_hi > 0.0; ++i) {
        t_hi *= 2.0;
        r_hi = residual(t_hi);
        if (t_hi > 1.0e5) break;             // > 27 hours — give up
    }
    if (r_hi > 0.0) {
        return 0.0;                           // unreachable
    }

    Scalar t_lo = 0.0;
    Scalar r_lo = residual(0.0);
    if (r_lo <= 0.0) return 0.0;             // already at the target

    for (int i = 0; i < 60; ++i) {
        const Scalar t_mid = 0.5 * (t_lo + t_hi);
        const Scalar r_mid = residual(t_mid);
        if (r_mid > 0.0) t_lo = t_mid;
        else             t_hi = t_mid;
        if (t_hi - t_lo < 1e-3) break;
    }
    return 0.5 * (t_lo + t_hi);
}

// ---------------------------------------------------------------------------
// Top-level intercept solve.
// ---------------------------------------------------------------------------
InterceptSolution solve_intercept(const InterceptInput& in) {
    InterceptSolution out;
    out.aim_point_lla = Vector3::Zero();

    if (in.target.speed_mps < 0.0 ||
        in.missile_avg_speed_mps <= 0.0) {
        out.reason = "non-physical input speeds";
        return out;
    }

    const Scalar t_i = estimate_intercept_time_s(in.launch_site, in.target,
                                                   in.missile_avg_speed_mps);
    if (t_i <= 0.0 || !std::isfinite(t_i)) {
        out.reason = "target not reachable with current avg-speed estimate";
        return out;
    }

    const Vector3 aim = propagate_target_lla(in.target, t_i);
    out.aim_point_lla = aim;
    out.t_intercept_s = t_i;

    DesignerInput d;
    d.launch_lat_rad = in.launch_site.lat_rad;
    d.launch_lon_rad = in.launch_site.lon_rad;
    d.launch_alt_m   = in.launch_site.alt_m;
    d.impact_lat_rad = aim(0);
    d.impact_lon_rad = aim(1);
    d.impact_alt_m   = aim(2);
    d.payload_mass_kg = in.payload_mass_kg;
    d.constraints = in.constraints;

    auto triplet = design_ballistic_triplet(d);
    // Pick min-energy by default for intercept (standard practice — keeps
    // structural margins comfortable).
    out.traj = triplet.size() > 1 ? triplet[1] : triplet.front();

    // Handoff scheduling: 85 % of range, scaled down to 70 % for
    // high-maneuverability targets.
    const Scalar maneuver_factor = std::clamp(
        Scalar{1.0} - 0.05 * in.target.maneuverability_g,
        Scalar{0.5}, Scalar{0.95});
    out.handoff_range_m = out.traj.kpis.range_m * 0.85 * maneuver_factor;
    out.handoff_time_s  = out.traj.kpis.tof_s   * 0.85 * maneuver_factor;
    out.feasible = out.traj.feasible;
    if (!out.feasible) out.reason = out.traj.infeasibility_reason;
    return out;
}

}  // namespace jihad::mission
