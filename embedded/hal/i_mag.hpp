// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_mag.hpp — Magnetometer (3-axis compass) interface.
// @req SR-HAL-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

class IMag {
public:
    virtual ~IMag() = default;

    virtual HalStatus init() = 0;
    // Cached OK reads retain sample_count/timestamp_us; only a fresh physical
    // conversion advances sample_count (zero is reserved).
    virtual MagSample read() = 0;
    virtual double nominal_rate_hz() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
