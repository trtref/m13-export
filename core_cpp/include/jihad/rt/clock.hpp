/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/clock.hpp — Monotonic time primitives for the RT scheduler.
// @req SR-TIM-001
// @req SR-TIM-002
//
// Phase 7's time abstraction. Sits one level above the embedded HAL's
// `ITimer` so that core-side code (scheduler, WCET monitor, watchdog
// poller) does not need to depend on `embedded/`.  The Linux/Jetson
// implementation uses CLOCK_MONOTONIC_RAW directly to dodge NTP slew;
// STM32/FreeRTOS uses the FreeRTOS tick + DWT cycle counter.
//
// Hard-RT contract:
//   * No allocations, no syscalls beyond `clock_gettime`.
//   * `now_us()` worst-case ~30 ns on x86_64; ~70 ns on Cortex-M7.
//   * Strictly monotonic per-thread (CLOCK_MONOTONIC_RAW guarantee).

#pragma once

#include <cstdint>
#include <ratio>

namespace jihad::rt {

// Microsecond-resolution timestamp since an arbitrary epoch (boot or
// process start).  64 bits wraps after ~584,000 years — safe for all
// flight regimes.
using Timestamp_us = uint64_t;
using Duration_us  = uint64_t;

// Helpers — constexpr so they can sit in `constexpr` contexts without
// pulling in <chrono> headers (which inflate compile time everywhere
// they are included transitively).
constexpr Duration_us microseconds(uint64_t v) noexcept { return v; }
constexpr Duration_us milliseconds(uint64_t v) noexcept { return v * 1000ULL; }
constexpr Duration_us seconds     (uint64_t v) noexcept { return v * 1000000ULL; }
constexpr Duration_us minutes     (uint64_t v) noexcept { return seconds(v * 60ULL); }
constexpr Duration_us hours       (uint64_t v) noexcept { return minutes(v * 60ULL); }

// Convert a rate in hertz to a period in microseconds.
// `from_hz(1000) == 1000` (i.e. 1 kHz → 1 ms).
constexpr Duration_us from_hz(uint32_t hz) noexcept
{
    return hz == 0 ? 0ULL : 1000000ULL / hz;
}

// Abstract steady (monotonic) clock.  Implementations live in
// `core_cpp/src/rt/posix_clock.cpp` (Linux/Jetson) and
// `core_cpp/src/rt/freertos_clock.cpp` (STM32 — added in Phase 13).
class ISteadyClock {
public:
    virtual ~ISteadyClock() = default;

    // Microseconds since the clock's epoch.  Strictly non-decreasing
    // across calls on the same thread.
    virtual Timestamp_us now_us() const noexcept = 0;

    // Best-known resolution of `now_us()`, in nanoseconds.  Returned by
    // `clock_getres(CLOCK_MONOTONIC_RAW)` on Linux.
    virtual uint32_t resolution_ns() const noexcept = 0;

    // Sleep until at least `deadline_us` is reached using the most
    // accurate available primitive (clock_nanosleep ABSTIME on POSIX,
    // vTaskDelayUntil on FreeRTOS).  Returns true if the wake-up
    // happened within ±resolution of the deadline; false on signal or
    // shutdown.
    virtual bool sleep_until(Timestamp_us deadline_us) noexcept = 0;

    virtual const char* name() const noexcept = 0;
};

// Concrete factory returning a process-wide singleton.  The first call
// performs `clock_gettime` capability probing and prints a diagnostic
// if CLOCK_MONOTONIC_RAW is unavailable (rare; falls back to
// CLOCK_MONOTONIC with a logged warning).
ISteadyClock& steady_clock();

// Convenience free function — equivalent to `steady_clock().now_us()`.
inline Timestamp_us now_us() noexcept { return steady_clock().now_us(); }

}  // namespace jihad::rt
