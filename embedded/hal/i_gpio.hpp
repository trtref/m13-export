// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_gpio.hpp — Digital I/O + edge interrupts.
// @req SR-HAL-001

#pragma once

#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

using GpioCallback = void (*)(uint32_t pin, void* user_data);

class IGpio {
public:
    virtual ~IGpio() = default;

    virtual HalStatus configure(uint32_t pin, GpioDirection dir, GpioPull pull) = 0;

    virtual HalStatus set(uint32_t pin, bool level) = 0;
    virtual HalStatus get(uint32_t pin, bool* out_level) = 0;
    virtual HalStatus toggle(uint32_t pin) = 0;

    // Optional: hardware edge interrupt registration.
    virtual HalStatus register_interrupt(uint32_t pin, GpioEdge edge,
                                         GpioCallback cb, void* user_data) = 0;
    virtual HalStatus unregister_interrupt(uint32_t pin) = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
