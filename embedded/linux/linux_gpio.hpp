// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_gpio.hpp — Linux GPIO via /sys/class/gpio (sysfs).
// @req SR-HAL-001
//
// Sysfs is deprecated in favor of libgpiod / character device, but it is
// the most portable option (works on Jetson Nano, Raspberry Pi, BeagleBone).
// On platforms with libgpiod available, the implementation can be swapped
// later without changing the IGpio interface.
//
// NOTE: Edge interrupts via sysfs are polling-based here; production use
// should switch to the gpiod_line_event_wait() chardev API.

#pragma once

#include <unordered_map>

#include "../hal/i_gpio.hpp"

namespace jihad::hal::linux_impl {

class LinuxGpio : public IGpio {
public:
    LinuxGpio() = default;
    ~LinuxGpio() override;

    HalStatus configure(uint32_t pin, GpioDirection dir, GpioPull pull) override;
    HalStatus set(uint32_t pin, bool level) override;
    HalStatus get(uint32_t pin, bool* out_level) override;
    HalStatus toggle(uint32_t pin) override;

    HalStatus register_interrupt(uint32_t pin, GpioEdge edge,
                                 GpioCallback cb, void* user_data) override;
    HalStatus unregister_interrupt(uint32_t pin) override;

    const char* name() const override { return "linux-gpio-sysfs"; }

private:
    HalStatus export_pin_(uint32_t pin);
    HalStatus unexport_pin_(uint32_t pin);

    struct PinFds { int value_fd {-1}; };
    std::unordered_map<uint32_t, PinFds> pins_;
};

}  // namespace jihad::hal::linux_impl
