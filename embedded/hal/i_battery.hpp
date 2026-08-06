// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_battery.hpp — Battery management system (BMS).
// @req SR-HAL-001 @req SR-PWR-BMS-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

// IBattery — abstract reader for a "smart battery" peripheral that
// exposes Smart Battery System (SBS) standard commands over SMBus.
// Concrete implementation: `embedded/drivers/power/bq40z80/`.
//
// Lifetime / hot-path discipline mirrors `IPower`:
//   * `init()` may take multiple ms (probe, optionally read static
//     identity strings).
//   * `read()` is non-blocking, allocation-free, and re-asserts the
//     SMBus slave address on each call so multiple BMS units can
//     share a bus.
//   * `nominal_rate_hz()` returns the recommended polling cadence.
//     1 Hz is plenty for SOC; the upper layer can downshift if it
//     wants per-cell or fault-flag updates more often.
class IBattery {
public:
    virtual ~IBattery() = default;

    virtual HalStatus     init() = 0;
    virtual BatterySample read() = 0;
    virtual double        nominal_rate_hz() const = 0;
    virtual const char*   name() const = 0;
};

}  // namespace jihad::hal
