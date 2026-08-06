// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_adc.hpp — Analog-to-digital input (battery voltage, current, etc.).
// @req SR-HAL-001

#pragma once

#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

class IAdc {
public:
    virtual ~IAdc() = default;

    virtual HalStatus init() = 0;

    // Read one channel and return the voltage in volts (Vref-corrected).
    virtual HalStatus read_voltage(uint8_t channel, double* out_volts) = 0;

    // Raw counts (for debugging or custom scaling).
    virtual HalStatus read_raw(uint8_t channel, uint32_t* out_raw) = 0;

    // Configuration / capability queries.
    virtual unsigned num_channels() const = 0;
    virtual double v_ref() const = 0;       // ADC reference voltage in volts
    virtual unsigned resolution_bits() const = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
