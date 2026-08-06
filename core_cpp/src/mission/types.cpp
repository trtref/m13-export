// SPDX-License-Identifier: Apache-2.0
// jihad/mission/types.cpp — String<->enum helpers for Mission types.
//
// CATEGORY: design_only

#include "jihad/mission/types.hpp"

namespace jihad::mission {

const char* mission_type_name(MissionType m) noexcept {
    switch (m) {
        case MissionType::Ballistic:      return "ballistic";
        case MissionType::Glide:          return "glide";
        case MissionType::Cruise:         return "cruise";
        case MissionType::Intercept:      return "intercept";
        case MissionType::DataCollection: return "data_collection";
    }
    return "unknown";
}

const char* trajectory_shape_name(TrajectoryShape s) noexcept {
    switch (s) {
        case TrajectoryShape::Lofted:    return "lofted";
        case TrajectoryShape::MinEnergy: return "min_energy";
        case TrajectoryShape::Depressed: return "depressed";
        case TrajectoryShape::Cruise:    return "cruise";
        case TrajectoryShape::Glide:     return "glide";
        case TrajectoryShape::Vertical:  return "vertical";
        case TrajectoryShape::Custom:    return "custom";
    }
    return "unknown";
}

}  // namespace jihad::mission
