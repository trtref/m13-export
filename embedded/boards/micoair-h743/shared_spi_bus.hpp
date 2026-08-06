// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

#include "hal/i_spi.hpp"

namespace jihad::boards::micoair_h743 {

using SharedSpiChipSelect = jihad::hal::HalStatus (*)(bool, void*) noexcept;

class SharedSpiEndpoint;

// Serializes all SPI2 devices and re-applies the endpoint's mode/rate before
// asserting its chip select. MicoAir places BMI270 (mode 0) and BMI088
// (mode 3) on one controller, so one static peripheral configuration is not
// electrically valid for both devices.
class SharedSpiBus final {
public:
    explicit SharedSpiBus(jihad::hal::ISpi* transport) noexcept;

    jihad::hal::HalStatus begin(SharedSpiEndpoint& endpoint) noexcept;
    jihad::hal::HalStatus transfer(
        SharedSpiEndpoint& endpoint, const std::uint8_t* tx,
        std::uint8_t* rx, std::size_t size) noexcept;
    jihad::hal::HalStatus end(SharedSpiEndpoint& endpoint) noexcept;

private:
    static constexpr std::uint32_t kAcquireAttempts = 1024U;

    jihad::hal::ISpi* transport_{nullptr};
    std::atomic_flag owned_ = ATOMIC_FLAG_INIT;
    SharedSpiEndpoint* active_{nullptr};
};

class SharedSpiEndpoint final : public jihad::hal::ISpi {
public:
    SharedSpiEndpoint(
        SharedSpiBus* bus, const char* endpoint_name,
        SharedSpiChipSelect chip_select, void* chip_select_user) noexcept;

    jihad::hal::HalStatus open(
        const char* device, jihad::hal::SpiMode mode,
        std::uint32_t hz, std::uint8_t bits_per_word) override;
    jihad::hal::HalStatus close() override;
    jihad::hal::HalStatus transfer(
        const std::uint8_t* tx, std::uint8_t* rx, std::size_t size) override;
    jihad::hal::HalStatus assert_cs() override;
    jihad::hal::HalStatus release_cs() override;
    bool is_open() const override { return configured_; }
    const char* name() const override { return endpoint_name_; }

private:
    friend class SharedSpiBus;

    SharedSpiBus* bus_{nullptr};
    const char* endpoint_name_{nullptr};
    const char* device_{nullptr};
    SharedSpiChipSelect chip_select_{nullptr};
    void* chip_select_user_{nullptr};
    jihad::hal::SpiMode mode_{jihad::hal::SpiMode::MODE_0};
    std::uint32_t hz_{0U};
    std::uint8_t bits_per_word_{0U};
    bool configured_{false};
};

}  // namespace jihad::boards::micoair_h743
