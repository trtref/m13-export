// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/rt/task.cpp — Trivia for Task (priority name).
//
// CATEGORY: flight_essential

#include "jihad/rt/task.hpp"

namespace jihad::rt {

const char* priority_name(Priority p) noexcept
{
    switch (p) {
        case Priority::HARD_RT:     return "HARD_RT";
        case Priority::SOFT_RT:     return "SOFT_RT";
        case Priority::BEST_EFFORT: return "BEST_EFFORT";
    }
    return "UNKNOWN";
}

}  // namespace jihad::rt
