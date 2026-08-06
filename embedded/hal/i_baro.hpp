// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_baro.hpp — Barometer / pressure altimeter interface.
// @req SR-HAL-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

class IBaro {
public:
    virtual ~IBaro() = default;

    virtual HalStatus init() = 0;
    // If no new conversion is available, an implementation may return its
    // cached OK sample, but it MUST preserve sample_count and timestamp_us.
    // A fresh conversion advances sample_count (zero is reserved).
    virtual BaroSample read() = 0;
    virtual double nominal_rate_hz() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
