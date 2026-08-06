// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_can_bus.hpp — CAN 2.0A/B raw frame transport.
// @req SR-HAL-001

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

class ICanBus {
public:
    virtual ~ICanBus() = default;

    virtual HalStatus init(uint32_t bitrate_bps) = 0;

    // Send a single CAN frame. Non-blocking; returns BUSY if TX queue full.
    virtual HalStatus send_frame(const CanFrame& frame) = 0;

    // Receive a single CAN frame. Non-blocking; returns OK + frame populated,
    // or TIMEOUT if nothing pending.
    virtual HalStatus recv_frame(CanFrame* out_frame) = 0;

    // Acceptance filter: only frames matching (id & mask) == (filter & mask)
    // pass. Driver may have a fixed number of filter slots; returns
    // INVALID_PARAM when out of slots.
    virtual HalStatus set_filter(uint32_t filter, uint32_t mask, bool extended) = 0;

    // Bus statistics.
    virtual uint32_t rx_count() const = 0;
    virtual uint32_t tx_count() const = 0;
    virtual uint32_t error_count() const = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
