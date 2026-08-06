// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_power.hpp — High-side current / voltage power monitor.
// @req SR-HAL-001 @req SR-PWR-MON-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

// IPower — per-rail power monitor (e.g. INA226 on a Pixhawk 6X servo rail
// or main bus). Implementations must follow the same hot-path discipline
// as the rest of the HAL surface:
//
//   * `init()` is allowed to be multi-ms (probe + soft-reset + configure
//     + cal-register write). It runs once at boot.
//   * `read()` is non-blocking and allocation-free. It returns the
//     latest converted `PowerSample`. If the bus is busy or no
//     conversion-ready bit was set since the last call, it shall
//     return the previous sample with status = TIMEOUT (not stale OK).
//   * `nominal_rate_hz()` returns the configured measurement rate so
//     downstream schedulers can space their reads correctly.
class IPower {
public:
    virtual ~IPower() = default;

    virtual HalStatus init() = 0;
    virtual PowerSample read() = 0;
    virtual double nominal_rate_hz() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
