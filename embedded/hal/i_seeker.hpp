// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_seeker.hpp — Seeker (IR / RF / camera, fixed or gimballed).
// @req SR-HAL-001
//
// All seeker types share this interface; concrete implementation differentiates
// via SeekerType in the returned SeekerFrame.
//
// For gimballed seekers, set_gimbal_command() drives the gimbal angles
// (e.g., for search patterns or designation hand-off).
// For strap-down (fixed) seekers, set_gimbal_command() returns NOT_SUPPORTED.

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

struct GimbalCommand {
    double az_rad {0.0};
    double el_rad {0.0};
    double az_rate_rad_s {0.0};
    double el_rate_rad_s {0.0};
    bool   slew_to_position {true};   // false = rate-only command
};

class ISeeker {
public:
    virtual ~ISeeker() = default;

    virtual HalStatus init() = 0;

    // Latest seeker measurement (LOS angles + lock).
    virtual SeekerFrame read() = 0;

    // Gimbal control. Returns NOT_SUPPORTED for fixed/strap-down seekers.
    virtual HalStatus set_gimbal_command(const GimbalCommand& cmd) = 0;

    // Seeker mode (search / acquire / track / coast / off).
    virtual HalStatus set_mode(SeekerMode mode) = 0;

    // Capability queries.
    virtual SeekerType type() const = 0;
    virtual bool       is_gimballed() const = 0;

    virtual double nominal_rate_hz() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
