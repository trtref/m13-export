// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-007
// CATEGORY: design_only

//
// jihad/mission/footprint_envelope.hpp — Reachability footprint sampler.
//
// Phase 3.5.3.
//
// SR-MIS-007: "Reachability footprint must be computed before mission
// commit and rendered as a closed polygon on the operator map."
//
// Given a launch site and rocket performance bounds, the footprint
// envelope is the set of ground points the rocket can reach. We
// approximate it as a polygon by sampling the launch azimuth ∈ [0,2π]
// at N steps, and for each azimuth running a min-range and max-range
// vacuum Lambert solve. The resulting (min,max) ring pair is rendered
// as a band on the map.
//
// This module does NOT enforce constraints (max-Q, no-fly zones, etc.)
// — that's the callers job. It returns a *raw* reachability polygon.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/mission/types.hpp"

#include <vector>

namespace jihad::mission {

// One ground sample on the footprint ring.
struct FootprintSample {
    Scalar azimuth_rad = 0.0;
    Scalar lat_rad = 0.0;
    Scalar lon_rad = 0.0;
    Scalar range_m = 0.0;
    Scalar tof_s = 0.0;
    bool feasible = true;
};

// Min/max footprint envelope.
struct FootprintEnvelope {
    std::vector<FootprintSample> inner_ring;   // min-range samples
    std::vector<FootprintSample> outer_ring;   // max-range samples
    Scalar area_km2 = 0.0;                       // polygon area between rings
    bool ok = true;
    std::string error_message;
};

struct FootprintInputs {
    LaunchSite site;
    // Rocket performance bounds. min/max burnout speed; min γ allowed
    // governs lofted-vs-flat trade.
    Scalar v_burnout_min_mps = 800.0;
    Scalar v_burnout_max_mps = 2500.0;
    Scalar gamma_burnout_min_rad = 0.30;   // ~17°
    Scalar gamma_burnout_max_rad = 0.95;   // ~54°
    int n_azimuth_samples = 36;             // 10° resolution by default
};

// Compute the reachability footprint by sampling launch azimuth.
//
// Returns a footprint with an inner ring (using v_min, γ_max) and
// outer ring (using v_max, γ optimal at 45°). For each azimuth the
// great-circle endpoint is computed from vacuum Lambert range.
FootprintEnvelope compute_footprint(const FootprintInputs& inputs);

// Auxiliary: compute polygon area on a sphere (km²) from the outer−inner
// ring band. Uses the shoelace formula projected onto a tangent plane
// (good enough for footprints up to ~1000 km — beyond that we should
// switch to spherical triangle accumulation).
Scalar footprint_band_area_km2(const FootprintEnvelope& env);

}  // namespace jihad::mission
