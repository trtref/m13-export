/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_serial.hpp — Serial / UART abstraction (incl. USB-CDC and USB-UART bridges).
// @req SR-HAL-001

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

class ISerial {
public:
    virtual ~ISerial() = default;

    // Open and configure the underlying device (TTY path on Linux,
    // USART instance on STM32, USB-CDC device on Linux/RPi hosts).
    virtual HalStatus open(const char* port, const SerialConfig& cfg) = 0;
    virtual HalStatus close() = 0;

    // Non-blocking I/O. Both return number of bytes actually transferred
    // via the out-parameter; the HalStatus reports any error condition.
    virtual HalStatus write(const uint8_t* data, std::size_t len, std::size_t* written) = 0;
    virtual HalStatus read(uint8_t* buf, std::size_t cap, std::size_t* bytes_read) = 0;

    virtual std::size_t bytes_available() = 0;
    virtual bool is_open() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
