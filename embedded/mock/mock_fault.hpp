// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_fault.hpp — Fault-injection primitives shared by all mocks.
// @req SR-HAL-002

#pragma once

#include <cstdint>

namespace jihad::hal::mock {

// Bit-flag-friendly fault modes.  A mock can have multiple active simultaneously
// (e.g., STUCK + CRC_ERROR) by OR-ing.
enum class FaultMode : uint32_t {
    NONE        = 0,
    STUCK       = 1u << 0,   // returns last good value forever
    NAN_OUT     = 1u << 1,   // returns NaN in floating fields
    TIMEOUT     = 1u << 2,   // returns status=TIMEOUT
    CRC_ERROR   = 1u << 3,   // returns status=CRC_ERROR
    BUS_ERROR   = 1u << 4,   // returns status=BUS_ERROR
    DROP        = 1u << 5,   // drops every other sample (no update)
    OVERFLOW    = 1u << 6,   // returns OVERFLOW status (queue full)
    LATENCY     = 1u << 7,   // adds simulated delay (timestamp advance)
    OFFSET_BIAS = 1u << 8,   // adds constant offset to readings
    SLOW_DRIFT  = 1u << 9,   // adds slowly-growing drift
    HIGH_NOISE  = 1u << 10,  // injects random noise
    SHORT_FRAME = 1u << 11,  // serial / CAN: returns truncated buffers
    NEVER_INIT  = 1u << 12,  // init() returns NOT_INITIALIZED
    CONNECT_LOSS= 1u << 13,  // status=DEVICE_ABSENT
};

constexpr uint32_t to_u32(FaultMode m) { return static_cast<uint32_t>(m); }

inline bool has_fault(uint32_t flags, FaultMode m)
{
    return (flags & to_u32(m)) != 0u;
}

inline uint32_t add_fault_bits(uint32_t flags, FaultMode m)
{
    return flags | to_u32(m);
}

inline uint32_t clear_fault_bits(uint32_t flags, FaultMode m)
{
    return flags & ~to_u32(m);
}

}  // namespace jihad::hal::mock
