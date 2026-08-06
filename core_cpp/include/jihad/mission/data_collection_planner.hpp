// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/data_collection_planner.hpp — Test-flight profile planner.
//
// Phase 3.5.2.

#pragma once

#include "jihad/mission/types.hpp"

#include <vector>

namespace jihad::mission {

struct DataCollectionInput {
    LaunchSite launch_site;
    DataCollectionGoal goal;
    MissionConstraints constraints;
};

// Builds a list of candidate test-flight trajectories. For:
//   * Boost test    : vertical low-altitude run (~ 2-5 km apogee).
//   * FullEnvelope  : pitch-up to 60°, lofted ballistic to operating box.
//   * Endurance     : long-coast cruise profile.
std::vector<TrajectorySolution> plan_data_collection(
    const DataCollectionInput& in);

}  // namespace jihad::mission
