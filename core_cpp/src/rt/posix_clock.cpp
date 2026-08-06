// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/rt/posix_clock.cpp — CLOCK_MONOTONIC_RAW-backed clock.
// @req SR-TIM-001
// @req SR-TIM-002
//
// CATEGORY: flight_essential

#include "jihad/rt/clock.hpp"

#include <cerrno>
#include <cstdio>
#include <ctime>

namespace jihad::rt {

namespace {

// We use CLOCK_MONOTONIC for both reads and clock_nanosleep.  Linux's
// clock_nanosleep rejects CLOCK_MONOTONIC_RAW with EINVAL, which would
// silently turn the scheduler tick into a busy spin.  CLOCK_MONOTONIC
// is sufficient for jitter measurements at our budget — NTP slew is
// bounded to a few hundred ppm, well under the µs scale we care about.
int detect_clock_id()
{
    return CLOCK_MONOTONIC;
}

class PosixSteadyClock final : public ISteadyClock {
public:
    PosixSteadyClock()
        : clk_id_(detect_clock_id())
    {
        struct timespec res;
        if (clock_getres(clk_id_, &res) == 0) {
            res_ns_ = static_cast<uint32_t>(res.tv_nsec);
        }
    }

    Timestamp_us now_us() const noexcept override
    {
        struct timespec ts;
        clock_gettime(clk_id_, &ts);
        return static_cast<uint64_t>(ts.tv_sec) * 1000000ULL +
               static_cast<uint64_t>(ts.tv_nsec) / 1000ULL;
    }

    uint32_t resolution_ns() const noexcept override { return res_ns_; }

    bool sleep_until(Timestamp_us deadline_us) noexcept override
    {
        struct timespec target;
        target.tv_sec  = static_cast<time_t>(deadline_us / 1000000ULL);
        target.tv_nsec = static_cast<long>((deadline_us % 1000000ULL) * 1000ULL);

        // TIMER_ABSTIME → wakes at the absolute clock value, no drift.
        // Loops on EINTR (signals) so the caller observes a clean
        // boolean.  Returns false only on hard errors (which would
        // indicate a clock implementation bug).
        while (true) {
            int rc = clock_nanosleep(clk_id_, TIMER_ABSTIME, &target, nullptr);
            if (rc == 0)      return true;
            if (rc == EINTR)  continue;
            return false;
        }
    }

    const char* name() const noexcept override
    {
        return "CLOCK_MONOTONIC";
    }

private:
    int      clk_id_;
    uint32_t res_ns_ {1};
};

}  // namespace

ISteadyClock& steady_clock()
{
    // Meyers singleton — initialized on first call, thread-safe in C++11.
    static PosixSteadyClock instance;
    return instance;
}

}  // namespace jihad::rt
