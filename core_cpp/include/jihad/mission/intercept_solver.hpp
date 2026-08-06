// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/intercept_solver.hpp — Moving-target intercept geometry
// + PN handoff scheduling.
//
// Phase 3.5.2 — Per-mission-type solvers.
//
// Computes a launch solution that puts the missile on a collision course
// with a moving target (constant-velocity for now) and schedules the
// handoff time when terminal Proportional Navigation should take over
// from mid-course guidance. The answer leans on lead-pursuit geometry:
//
//   1. Estimate intercept time t_i by solving the geometric collision
//      equation:
//             |P_t(t_i) - P_m(t_i)| = 0
//      with constant-velocity target and ballistic/cruise approximation
//      of missile trajectory.
//   2. Compute aim point = target position at t_i.
//   3. Run `targeting_solver`-equivalent ballistic on aim point to get
//      launch params (γ, v, azimuth, t_cutoff).
//   4. Choose handoff point at ground-range = 0.85 · range_to_aim
//      (so seeker has time to settle before terminal phase).
//
// The solver is *deterministic and seed-free* — does not invoke the
// simulator or random dispersions.

#pragma once

#include "jihad/mission/types.hpp"

#include <vector>

namespace jihad::mission {

struct InterceptInput {
    LaunchSite launch_site;
    MovingTarget target;
    MissionConstraints constraints;
    // Legacy direct-call seam; zero means cutoff mass unavailable.  The
    // top-level mission dispatcher derives the physical value from the rocket.
    Scalar payload_mass_kg = 0.0;
    // Average missile speed during mid-course phase used for the
    // collision-time estimate. Sensible default = 1500 m/s for tactical.
    Scalar missile_avg_speed_mps = 1500.0;
};

struct InterceptSolution {
    TrajectorySolution traj;            // ballistic-equivalent solution
    Scalar t_intercept_s = 0.0;         // predicted impact time after launch
    Scalar handoff_range_m = 0.0;       // ground range when PN takes over
    Scalar handoff_time_s = 0.0;        // time from launch to PN handoff
    Vector3 aim_point_lla;              // (lat, lon, alt) target @ t_i
    bool feasible = false;
    std::string reason;

    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
};

// Lead-pursuit collision time estimate.
// Solves quadratic for t such that target travels speed*t and missile
// travels avg_speed*t to a common point.
Scalar estimate_intercept_time_s(const LaunchSite& launch,
                                  const MovingTarget& tgt,
                                  Scalar missile_avg_speed_mps);

// Project moving-target initial position forward by `dt` seconds along
// (heading, speed) on a sphere — simple constant-velocity model.
Vector3 propagate_target_lla(const MovingTarget& tgt, Scalar dt);

InterceptSolution solve_intercept(const InterceptInput& in);

}  // namespace jihad::mission
