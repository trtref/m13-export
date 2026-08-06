// SPDX-License-Identifier: Apache-2.0
// jihad/mission/glide_solver.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/glide_solver.hpp"
#include "jihad/mission/design_estimate.hpp"
#include "jihad/mission/lambert_ballistic.hpp"
#include "jihad/mission/targeting_solver.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

GlideRangeBreakdown estimate_glide_range(const GlideInput& in) {
    GlideRangeBreakdown b;
    if (in.boost_out_altitude_m <= 0.0 || in.lift_drag_ratio <= 0.0) {
        return b;
    }
    // Sänger equilibrium-glide range = (L/D) · h
    b.glide_range_m = in.lift_drag_ratio * in.boost_out_altitude_m;
    // Boost phase covers ~ 15 % of glide range as a rule-of-thumb for
    // tactical hypersonic boosters.
    b.boost_range_m = 0.15 * b.glide_range_m;
    b.total_range_m = b.boost_range_m + b.glide_range_m;
    // Boost time from kinematics (Rule #37 — derived, not a flat 60 s): the
    // booster climbs the boost path (horizontal boost_range + vertical
    // boost_out_altitude) accelerating from rest to boost_out_speed, so the
    // average speed ≈ v/2 ⇒ t_boost ≈ 2·path / boost_out_speed. Now varies with
    // the vehicle's boost-out altitude + speed + L/D.
    const Scalar boost_path_m = std::sqrt(
        b.boost_range_m * b.boost_range_m +
        in.boost_out_altitude_m * in.boost_out_altitude_m);
    b.boost_time_s = (in.boost_out_speed_mps > 0.0)
                         ? 2.0 * boost_path_m / in.boost_out_speed_mps
                         : 0.0;
    const Scalar glide_v = std::max(Scalar{200.0}, in.boost_out_speed_mps * 0.85);
    b.glide_time_s = b.glide_range_m / glide_v;
    return b;
}

TrajectorySolution solve_glide(const GlideInput& in) {
    TrajectorySolution sol;
    sol.shape = TrajectoryShape::Glide;

    if (in.lift_drag_ratio <= 0.0) {
        sol.feasible = false;
        sol.infeasibility_reason = "lift/drag ratio non-physical";
        return sol;
    }

    const auto br = estimate_glide_range(in);

    const Scalar required_range = great_circle_range_m(in.launch_site.lat_rad,
                                                          in.launch_site.lon_rad,
                                                          in.target.lat_rad,
                                                          in.target.lon_rad);

    if (required_range > br.total_range_m * 1.10) {
        sol.feasible = false;
        sol.infeasibility_reason =
            "target out of glide reach for given L/D and boost altitude";
        return sol;
    }

    sol.kpis.range_m = required_range;
    sol.kpis.tof_s   = br.boost_time_s + br.glide_time_s
                          * (required_range / std::max(br.total_range_m,
                                                         Scalar{1.0}));
    sol.kpis.apogee_m = in.boost_out_altitude_m;
    // KPIs derived from the vehicle's glide-entry (boost-out) state, not flat
    // constants (Rule #37). These are the GLIDE-phase estimates (the boost-phase
    // max-Q + the skip/pull-up transient peaks are the Stage-4 6-DOF's domain —
    // Rule #34; Page 2.6 labels them "estimate").
    const Scalar rho_entry = estimate::air_density_kg_m3(in.boost_out_altitude_m);
    const Scalar v = in.boost_out_speed_mps;
    // Max-Q ≈ dynamic pressure at glide entry: 0.5·ρ·v².
    sol.kpis.max_q_pa = 0.5 * rho_entry * v * v;
    // Sänger equilibrium-glide load factor: lift balances the weight component
    // along the glide slope γ = atan(1/(L/D)), so n = 1/cos γ = sqrt(1+(D/L)²).
    // Derived from L/D (no flat 8 g).
    const Scalar inv_ld = 1.0 / in.lift_drag_ratio;
    sol.kpis.max_g = std::sqrt(1.0 + inv_ld * inv_ld);
    // Stagnation-point convective heating (Sutton-Graves) at glide entry:
    // q̇ = k·sqrt(ρ/R_n)·v³. Derived from ρ(boost_out_altitude) + v³.
    sol.kpis.max_heating_w_m2 = estimate::sutton_graves_heating_w_m2(rho_entry, v);

    LaunchParams lp;
    lp.pitch_rad = 25.0 * jihad::constants::PI / 180.0;     // shallow loft
    lp.azimuth_rad = initial_bearing_rad(in.launch_site.lat_rad,
                                            in.launch_site.lon_rad,
                                            in.target.lat_rad,
                                            in.target.lon_rad);
    lp.initial_speed_mps = 0.0;
    lp.t_cutoff_s = br.boost_time_s;
    lp.v_cutoff_mps = in.boost_out_speed_mps;
    lp.gamma_cutoff_rad = 5.0 * jihad::constants::PI / 180.0;
    lp.mass_at_cutoff_kg = in.payload_mass_kg;
    sol.launch = lp;

    const std::string viol = check_constraints(sol.kpis, in.constraints);
    if (!viol.empty()) {
        sol.feasible = false;
        sol.infeasibility_reason = viol;
    } else {
        sol.feasible = true;
    }
    return sol;
}

}  // namespace jihad::mission
