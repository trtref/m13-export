// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_pitot.hpp — Pitot tube / differential pressure airspeed sensor.
// @req SR-HAL-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

class IPitot {
public:
    virtual ~IPitot() = default;

    virtual HalStatus init() = 0;
    virtual PitotSample read() = 0;
    virtual double nominal_rate_hz() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
