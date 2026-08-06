// SPDX-License-Identifier: Apache-2.0
// jihad/mission/cruise_planner.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/cruise_planner.hpp"
#include "jihad/mission/design_estimate.hpp"
#include "jihad/mission/lambert_ballistic.hpp"

#include <cmath>

namespace jihad::mission {

namespace {

// Speed of sound at cruise altitude (very rough — phase 3.5.2 stand-in).
Scalar sound_speed_for_altitude(Scalar alt_m) {
    if (alt_m < 11000.0) return 340.0 - 0.004 * alt_m;
    if (alt_m < 20000.0) return 295.0;
    return 295.0 + 0.001 * (alt_m - 20000.0);
}

}  // namespace

CruisePlan plan_cruise(const CruiseInput& in) {
    CruisePlan out;
    out.traj.shape = TrajectoryShape::Cruise;

    if (in.waypoints.waypoints_lla.empty()) {
        out.traj.feasible = false;
        out.traj.infeasibility_reason = "cruise mission has no waypoints";
        return out;
    }

    const Scalar speed_mps = std::max(Scalar{1.0},
        in.waypoints.cruise_mach
        * sound_speed_for_altitude(in.waypoints.cruise_alt_m));

    Vector3 prev;
    prev(0) = in.launch_site.lat_rad;
    prev(1) = in.launch_site.lon_rad;
    prev(2) = in.launch_site.alt_m;

    for (const auto& wp : in.waypoints.waypoints_lla) {
        CruiseLeg leg;
        leg.from_lla = prev;
        leg.to_lla   = wp;
        leg.leg_distance_m = great_circle_range_m(prev(0), prev(1),
                                                    wp(0), wp(1));
        leg.leg_heading_rad = initial_bearing_rad(prev(0), prev(1),
                                                    wp(0), wp(1));
        leg.leg_time_s = leg.leg_distance_m / speed_mps;
        out.total_distance_m += leg.leg_distance_m;
        out.total_time_s     += leg.leg_time_s;
        out.legs.push_back(leg);
        prev = wp;
    }

    // Package into a TrajectorySolution.
    out.traj.kpis.range_m = out.total_distance_m;
    out.traj.kpis.tof_s   = out.total_time_s;
    out.traj.kpis.apogee_m = in.waypoints.cruise_alt_m;
    // Cruise KPIs derived from speed + altitude (Rule #37; Rule #23 shares the
    // ρ + Sutton-Graves helpers with glide / data-collection).
    const Scalar rho_at_alt = estimate::air_density_kg_m3(in.waypoints.cruise_alt_m);
    out.traj.kpis.max_q_pa = 0.5 * rho_at_alt * speed_mps * speed_mps;
    // allow-hardcoded-physics: straight-and-level cruise ⇒ lift balances weight,
    // n ≈ 1 g (documented model fact — Rule #37 taxonomy, not a per-vehicle output).
    out.traj.kpis.max_g = 1.0;
    // Sutton-Graves heating at cruise speed/altitude (derived; tiny at subsonic,
    // but now varies with the vehicle's Mach + altitude instead of a flat 1e4).
    out.traj.kpis.max_heating_w_m2 =
        estimate::sutton_graves_heating_w_m2(rho_at_alt, speed_mps);

    LaunchParams lp;
    lp.azimuth_rad = !out.legs.empty() ? out.legs.front().leg_heading_rad
                                          : 0.0;
    lp.pitch_rad = 0.05;  // allow-hardcoded-physics: nominal shallow climb-out seed (Rule #25 numeric, not a derived output)
    lp.initial_speed_mps = 0.0;
    lp.t_cutoff_s = 0.0;
    lp.v_cutoff_mps = speed_mps;
    lp.gamma_cutoff_rad = 0.05;   // allow-hardcoded-physics: nominal climb-out seed
    lp.mass_at_cutoff_kg = 0.0;
    out.traj.launch = lp;

    if (out.traj.kpis.max_q_pa > in.constraints.max_q_pa) {
        out.traj.feasible = false;
        out.traj.infeasibility_reason = "cruise max-Q exceeds limit";
    } else {
        out.traj.feasible = true;
    }
    return out;
}

}  // namespace jihad::mission
