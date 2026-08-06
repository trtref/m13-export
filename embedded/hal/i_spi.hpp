// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_spi.hpp — SPI master abstraction.
// @req SR-HAL-001
//
// Used by the flight IMU and storage drivers (ICM-42688P, ICM-45686,
// BMI088, BMI270, and FM25V05).

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

class ISpi {
public:
    virtual ~ISpi() = default;

    // Open the bus with given mode + clock + word size (8 or 16 bits).
    virtual HalStatus open(const char* device, SpiMode mode, uint32_t hz, uint8_t bits_per_word) = 0;
    virtual HalStatus close() = 0;

    // Full-duplex transfer.  Either tx or rx may be nullptr (one-way).
    // Buffer length is in bytes (so for 16-bit words, len is even and the
    // implementation handles endianness as configured by the controller).
    virtual HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) = 0;

    // Manual chip-select for devices whose BSP owns a soft-NSS GPIO.
    virtual HalStatus assert_cs() = 0;
    virtual HalStatus release_cs() = 0;

    virtual bool is_open() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
