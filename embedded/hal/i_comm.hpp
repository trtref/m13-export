// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_comm.hpp — Generic radio / IP / inter-FC communication link.
// @req SR-HAL-001
//
// Frame-agnostic byte stream. Higher layers (Phase 10 telemetry / MAVLink)
// build framing on top.

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

class IComm {
public:
    virtual ~IComm() = default;

    virtual HalStatus init() = 0;

    // Non-blocking send. Returns BUSY if internal queue full.
    virtual HalStatus send(const uint8_t* data, std::size_t len) = 0;

    // Non-blocking receive. *bytes_read is set to number of bytes copied
    // (may be 0 when nothing pending). Caller-owned buffer.
    virtual HalStatus recv(uint8_t* buf, std::size_t cap, std::size_t* bytes_read) = 0;

    virtual LinkStatus link_status() = 0;

    virtual LinkRole role() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
