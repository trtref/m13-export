// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-007 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/glide_solver.hpp — Boost-glide trajectory designer.
//
// Phase 3.5.2.

#pragma once

#include "jihad/mission/types.hpp"

#include <vector>

namespace jihad::mission {

struct GlideInput {
    LaunchSite launch_site;
    StationaryTarget target;
    MissionConstraints constraints;

    // Aerodynamic L/D ratio at cruise/glide phase. Tactical hypersonic
    // glide vehicles target ≈ 2.5–4. Default 3 for MVP.
    Scalar lift_drag_ratio = 3.0;
    // Boost-out altitude (m) — energy starting point for the glide.
    Scalar boost_out_altitude_m = 60000.0;
    // Boost-out velocity (m/s) — pre-set by caller; defaults to Mach 6.
    Scalar boost_out_speed_mps = 1800.0;
    // Legacy direct-call seam; zero means cutoff mass unavailable.  The
    // top-level mission dispatcher derives the physical value from the rocket.
    Scalar payload_mass_kg = 0.0;
};

struct GlideRangeBreakdown {
    Scalar boost_range_m = 0.0;       // ground covered during powered ascent
    Scalar glide_range_m = 0.0;       // ground covered while gliding
    Scalar total_range_m = 0.0;
    Scalar boost_time_s = 0.0;
    Scalar glide_time_s = 0.0;
};

// Estimate analytical range of a boost-glide trajectory using Sänger's
// equilibrium-glide approximation:  R_glide ≈ (L/D) · h_boost.
// For 60 km @ L/D = 3, glide range ≈ 180 km. Total range adds the boost-
// phase ground projection.
GlideRangeBreakdown estimate_glide_range(const GlideInput& in);

TrajectorySolution solve_glide(const GlideInput& in);

}  // namespace jihad::mission
