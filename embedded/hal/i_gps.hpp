// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_gps.hpp — GPS receiver interface.
// @req SR-HAL-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

class IGPS {
public:
    virtual ~IGPS() = default;

    virtual HalStatus init() = 0;

    // Latest GPS fix. Returns last cached fix when no new data yet.
    virtual GpsFix read() = 0;

    virtual double nominal_rate_hz() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
