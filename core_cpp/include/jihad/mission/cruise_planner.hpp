// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/cruise_planner.hpp — Cruise-mission waypoint chain planner.
//
// Phase 3.5.2.

#pragma once

#include "jihad/mission/types.hpp"

#include <vector>

namespace jihad::mission {

struct CruiseInput {
    LaunchSite launch_site;
    CruiseWaypoints waypoints;
    MissionConstraints constraints;
};

struct CruiseLeg {
    Vector3 from_lla;
    Vector3 to_lla;
    Scalar leg_distance_m = 0.0;
    Scalar leg_heading_rad = 0.0;
    Scalar leg_time_s = 0.0;

    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
};

struct CruisePlan {
    std::vector<CruiseLeg> legs;
    Scalar total_distance_m = 0.0;
    Scalar total_time_s = 0.0;
    TrajectorySolution traj;          // packaged for the UI fan-of-solutions
};

// Plans a great-circle waypoint chain. Computes per-leg distances/headings
// and aggregates into a `TrajectorySolution` with shape=Cruise.
CruisePlan plan_cruise(const CruiseInput& in);

}  // namespace jihad::mission
