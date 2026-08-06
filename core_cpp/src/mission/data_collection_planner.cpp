// SPDX-License-Identifier: Apache-2.0
// jihad/mission/data_collection_planner.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/data_collection_planner.hpp"
#include "jihad/mission/design_estimate.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

namespace {

TrajectorySolution make_solution(TrajectoryShape shape, Scalar pitch_deg,
                                  Scalar v_target_mps, Scalar t_burn_s,
                                  Scalar apogee_m, const std::string& reason,
                                  bool feasible = true) {
    TrajectorySolution s;
    s.shape = shape;
    s.feasible = feasible;
    if (!feasible) s.infeasibility_reason = reason;
    // tof = burn + ballistic descent from apogee (drag-free estimate, Rule #37 —
    // scales with the profile's apogee instead of a flat +30 s coast).
    const Scalar t_descent_s =
        std::sqrt(2.0 * std::max(Scalar{0.0}, apogee_m) / jihad::constants::G0);
    s.kpis.tof_s = t_burn_s + t_descent_s;
    s.kpis.apogee_m = apogee_m;
    s.kpis.range_m = 0.0;

    // KPIs derived from the test profile's boost kinematics (Rule #37 — no flat
    // 30 kPa / 5 g / 100 kW). The vehicle accelerates from rest to v_target over
    // the burn, so the average boost accel a = v_target/t_burn and the burnout
    // altitude h_bo ≈ ½·v_target·t_burn·sin(γ_cutoff). Max-Q + Sutton-Graves
    // heating are taken at that burnout state; the load factor is the boost
    // longitudinal accel in g. (The Stage-4 6-DOF is authoritative — Rule #34.)
    const Scalar gamma_cutoff_rad =
        (90.0 - pitch_deg) * jihad::constants::PI / 180.0;
    const Scalar h_burnout_m = std::max(
        Scalar{0.0}, 0.5 * v_target_mps * t_burn_s * std::sin(gamma_cutoff_rad));
    const Scalar rho_bo = estimate::air_density_kg_m3(h_burnout_m);
    const Scalar a_boost = (t_burn_s > 0.0) ? v_target_mps / t_burn_s : 0.0;
    s.kpis.max_q_pa = 0.5 * rho_bo * v_target_mps * v_target_mps;
    s.kpis.max_g = a_boost / jihad::constants::G0;  // boost longitudinal load factor
    s.kpis.max_heating_w_m2 =
        estimate::sutton_graves_heating_w_m2(rho_bo, v_target_mps);

    LaunchParams lp;
    lp.pitch_rad = pitch_deg * jihad::constants::PI / 180.0;
    lp.azimuth_rad = 0.0;
    lp.initial_speed_mps = 0.0;
    lp.t_cutoff_s = t_burn_s;
    lp.v_cutoff_mps = v_target_mps;
    lp.gamma_cutoff_rad = gamma_cutoff_rad;
    lp.mass_at_cutoff_kg = 0.0;
    s.launch = lp;
    return s;
}

}  // namespace

std::vector<TrajectorySolution> plan_data_collection(
    const DataCollectionInput& in) {
    std::vector<TrajectorySolution> out;
    switch (in.goal.test_kind) {
        case DataCollectionKind::Boost: {
            // Vertical, short burn — boost characterization run.
            out.push_back(make_solution(TrajectoryShape::Vertical,
                                          /*pitch_deg=*/0.0,
                                          /*v=*/300.0, /*t_burn=*/4.0,
                                          /*apogee=*/3000.0, ""));
            break;
        }
        case DataCollectionKind::FullEnvelope: {
            // Three-shape ladder for envelope mapping.
            out.push_back(make_solution(TrajectoryShape::Lofted,
                                          70.0, 800.0, 6.0, 25000.0, ""));
            out.push_back(make_solution(TrajectoryShape::MinEnergy,
                                          45.0, 800.0, 6.0, 12000.0, ""));
            out.push_back(make_solution(TrajectoryShape::Depressed,
                                          25.0, 800.0, 6.0, 5000.0, ""));
            break;
        }
        case DataCollectionKind::Endurance: {
            // Long shallow cruise.
            out.push_back(make_solution(TrajectoryShape::Cruise,
                                          5.0, 350.0, 6.0, 8000.0, ""));
            break;
        }
    }
    // Suppress unused-variable warnings if `in` not otherwise read.
    (void)in.launch_site;
    (void)in.constraints;
    return out;
}

}  // namespace jihad::mission
