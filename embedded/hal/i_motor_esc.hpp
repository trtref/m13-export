// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_motor_esc.hpp — Motor / ESC throttle interface.
// @req SR-HAL-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

class IMotorESC {
public:
    virtual ~IMotorESC() = default;

    virtual HalStatus init() = 0;

    // Throttle command 0..100 percent.
    virtual HalStatus set_throttle(const MotorCommand& cmd) = 0;

    // Latest motor feedback (RPM, current, voltage, temperature).
    virtual MotorFeedback read_feedback() = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
