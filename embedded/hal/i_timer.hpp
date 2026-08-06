// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_timer.hpp — High-resolution monotonic time source (microseconds).
// @req SR-HAL-001
// @req SR-TIM-002
//
// All HAL implementations must provide a monotonic, non-decreasing time
// source.  The reference epoch is implementation-defined (boot time on
// NuttX, CLOCK_MONOTONIC on Linux).

#pragma once

#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

using PeriodicCallback = void (*)(void* user_data);

class ITimer {
public:
    virtual ~ITimer() = default;

    virtual HalStatus init() = 0;

    // Monotonic timestamp in microseconds.  Never decreases.
    virtual Timestamp now_us() = 0;

    // Busy-wait or blocking sleep.  Implementations are encouraged to use
    // the most efficient primitive available (clock_nanosleep on Linux,
    // vTaskDelayUntil on FreeRTOS, DWT loop on bare-metal).
    virtual HalStatus sleep_us(uint64_t duration_us) = 0;

    // Optional periodic callback driven by an underlying hardware timer or
    // OS timer.  Returns NOT_SUPPORTED on platforms that lack this.
    virtual HalStatus set_periodic(uint64_t period_us, PeriodicCallback cb,
                                   void* user_data) = 0;
    virtual HalStatus cancel_periodic() = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
