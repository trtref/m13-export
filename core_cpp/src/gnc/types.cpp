// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/types.cpp — MissionMode helpers.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): MissionMode enum + name lookup is shared across
// FDIR, guidance, autopilots, and telemetry — ships in every flight binary.

#include "jihad/gnc/types.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <stdexcept>

namespace jihad::gnc {

const char* mission_mode_name(MissionMode m) noexcept {
    switch (m) {
        case MissionMode::Standby: return "standby";
        case MissionMode::Boost: return "boost";
        case MissionMode::Midcourse: return "midcourse";
        case MissionMode::Terminal: return "terminal";
        case MissionMode::Intercept: return "intercept";
        case MissionMode::Coast: return "coast";
        case MissionMode::Recovery: return "recovery";
    }
    return "unknown";
}

MissionMode parse_mission_mode(const std::string& s) {
    if (s == "standby") return MissionMode::Standby;
    if (s == "boost") return MissionMode::Boost;
    if (s == "midcourse") return MissionMode::Midcourse;
    if (s == "terminal") return MissionMode::Terminal;
    if (s == "intercept") return MissionMode::Intercept;
    if (s == "coast") return MissionMode::Coast;
    if (s == "recovery") return MissionMode::Recovery;
    JIHAD_THROW_OR_TRAP(std::invalid_argument("Unknown MissionMode: " + s));
}

}  // namespace jihad::gnc
