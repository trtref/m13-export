// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_timer.hpp — Linux CLOCK_MONOTONIC timer.
// @req SR-HAL-001

#pragma once

#include "../hal/i_timer.hpp"

namespace jihad::hal::linux_impl {

class LinuxTimer : public ITimer {
public:
    HalStatus init() override;
    Timestamp now_us() override;
    HalStatus sleep_us(uint64_t duration_us) override;
    HalStatus set_periodic(uint64_t, PeriodicCallback, void*) override;
    HalStatus cancel_periodic() override;
    const char* name() const override { return "linux-timer"; }
};

}  // namespace jihad::hal::linux_impl
