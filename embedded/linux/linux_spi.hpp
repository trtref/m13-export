// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_spi.hpp — Linux spidev-based SPI master.
// @req SR-HAL-001

#pragma once

#include <string>

#include "../hal/i_spi.hpp"

namespace jihad::hal::linux_impl {

class LinuxSpi : public ISpi {
public:
    LinuxSpi() = default;
    ~LinuxSpi() override { close(); }

    HalStatus open(const char* device, SpiMode mode, uint32_t hz, uint8_t bits_per_word) override;
    HalStatus close() override;
    HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override;
    HalStatus assert_cs() override;
    HalStatus release_cs() override;
    bool is_open() const override { return fd_ >= 0; }
    const char* name() const override { return "linux-spi"; }

private:
    int fd_ {-1};
    std::string device_;
    SpiMode mode_ {SpiMode::MODE_0};
    uint32_t hz_ {1000000};
    uint8_t bits_ {8};
};

}  // namespace jihad::hal::linux_impl
