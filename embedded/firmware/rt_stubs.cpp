// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/firmware/rt_stubs.cpp — ARM bare-metal stubs for rt:: utilities.
//
// Provides the ISteadyClock singleton (DWT->CYCCNT based) and
// priority_name() lookup that the POSIX scheduler normally supplies
// from core_cpp/src/rt/scheduler.cpp.

#include "jihad/rt/clock.hpp"
#include "jihad/rt/scheduler.hpp"
#include <cstdint>

namespace jihad::rt {

namespace {

class DwtClock final : public ISteadyClock {
public:
    Timestamp_us now_us() const noexcept override
    {
        volatile auto* cyccnt = reinterpret_cast<volatile std::uint32_t*>(0xE0001004U);
        return static_cast<Timestamp_us>(*cyccnt) / 480U;
    }

    uint32_t resolution_ns() const noexcept override { return 2; }

    bool sleep_until(Timestamp_us deadline_us) noexcept override
    {
        while (now_us() < deadline_us) {
            __asm__ volatile("nop");
        }
        return true;
    }

    const char* name() const noexcept override { return "dwt-cyccnt"; }
};

DwtClock g_dwt_clock;

}  // namespace

ISteadyClock& steady_clock() { return g_dwt_clock; }

const char* priority_name(Priority p) noexcept
{
    switch (p) {
        case Priority::HARD_RT:     return "HARD_RT";
        case Priority::SOFT_RT:     return "SOFT_RT";
        case Priority::BEST_EFFORT: return "BEST_EFFORT";
        default:                    return "UNKNOWN";
    }
}

}  // namespace jihad::rt
