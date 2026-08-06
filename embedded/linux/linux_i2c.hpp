// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_i2c.hpp — Lightweight Linux i2c-dev helper.
// @req SR-HAL-001
//
// I²C is exposed as a free-standing helper (no IInterface yet) since the
// HAL surface uses ISpi/ISerial/ICanBus directly.  Sensors that prefer I²C
// (e.g., BMP390, IST8310) can use this helper internally.

#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

#include "../hal/hal_types.hpp"

namespace jihad::hal::linux_impl {

class LinuxI2c {
public:
    LinuxI2c() = default;
    ~LinuxI2c();

    HalStatus open(const char* device);
    HalStatus close();

    // Set the 7-bit slave address for subsequent transfers.
    HalStatus set_slave(uint8_t addr);

    // Simple register read/write helpers.
    HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len);
    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len);

    bool is_open() const { return fd_ >= 0; }

private:
    int fd_ {-1};
    std::string device_;
    uint8_t slave_ {0};
};

}  // namespace jihad::hal::linux_impl
