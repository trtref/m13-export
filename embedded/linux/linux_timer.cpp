// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_timer.cpp
// @req SR-HAL-001

#include "linux_timer.hpp"

#include <cerrno>
#include <ctime>

namespace jihad::hal::linux_impl {

HalStatus LinuxTimer::init() { return HalStatus::OK; }

Timestamp LinuxTimer::now_us()
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return static_cast<Timestamp>(static_cast<uint64_t>(ts.tv_sec) * 1000000ULL +
                                  static_cast<uint64_t>(ts.tv_nsec) / 1000ULL);
}

HalStatus LinuxTimer::sleep_us(uint64_t duration_us)
{
    struct timespec ts;
    ts.tv_sec  = static_cast<time_t>(duration_us / 1000000ULL);
    ts.tv_nsec = static_cast<long>((duration_us % 1000000ULL) * 1000ULL);
    while (clock_nanosleep(CLOCK_MONOTONIC, 0, &ts, &ts) == EINTR) {
        // resume on remaining time
    }
    return HalStatus::OK;
}

HalStatus LinuxTimer::set_periodic(uint64_t, PeriodicCallback, void*)
{
    // For now, periodic timers are managed by the scheduler in Phase 7,
    // not by the HAL itself.
    return HalStatus::NOT_SUPPORTED;
}

HalStatus LinuxTimer::cancel_periodic() { return HalStatus::NOT_SUPPORTED; }

}  // namespace jihad::hal::linux_impl
