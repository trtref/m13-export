// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/area_aim.hpp — Aim-point selection inside an `AreaTarget`.
//
// Phase 3.5.2.

#pragma once

#include "jihad/mission/types.hpp"

namespace jihad::mission {

// Resolve an aim point inside `target.geometry` according to its shape.
// Returns the (lat, lon, alt) of the chosen aim and a feasibility flag.
struct AreaAimResult {
    Scalar lat_rad = 0.0;
    Scalar lon_rad = 0.0;
    Scalar alt_m = 0.0;
    bool valid = false;
    std::string reason;
};

[[nodiscard]] AreaAimResult resolve_area_aim(const AreaTarget& target);

// Compute a CEP-equivalent dispersion for an area target — the radius
// inside which a hit is considered successful. Caller can compare against
// the predicted MC CEP_90 to decide feasibility.
Scalar area_acceptance_radius_m(const AreaTarget& target);

}  // namespace jihad::mission
