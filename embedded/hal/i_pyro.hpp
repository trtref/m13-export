// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_pyro.hpp — Pyrotechnic channels (igniters, separation charges).
// @req SR-HAL-001
//
// Phase 6 provides the *interface* only; arming sequences, time-locks,
// pre-launch arming authority, and dual-redundant safety
// measures are implemented in Phase 11 (Pyrotechnics + Staging) on top
// of this interface.
//
// SCOPE NOTE: this interface supports pre-launch arming and mission pyro
// actuation only. It exposes no in-flight termination command or authority.

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

class IPyro {
public:
    virtual ~IPyro() = default;

    virtual HalStatus init() = 0;

    // Number of pyro channels managed by this driver.
    virtual unsigned num_channels() const = 0;

    // Arm a single channel. Implementation may require a hardware key,
    // continuity check, or external interlock to succeed.
    virtual HalStatus arm(uint8_t channel) = 0;

    // Disarm (idempotent).
    virtual HalStatus disarm(uint8_t channel) = 0;

    // Fire a previously-armed channel. Driver shall return INVALID_PARAM
    // if the channel is not armed or not yet rearmed since previous fire.
    virtual HalStatus fire(uint8_t channel) = 0;

    // Per-channel status (armed / fired / continuity).
    virtual PyroChannelStatus status(uint8_t channel) = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
