// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_pwm_out.hpp — Multi-channel pulse / DShot output port.
// @req SR-HAL-001
//
// Purpose
// ───────
// Hardware abstraction for the FMU's high-speed timer outputs (Pixhawk
// 6X MAIN + AUX PWM banks, STM32H7 TIM1/TIM3/TIM4/TIM5 OC pins).  The
// surface intentionally exposes BOTH:
//
//   * write_pulse_us(channel, pulse_us)  — classical servo PWM
//                                          (1000–2000 µs at 50 / 400 Hz).
//   * write_dshot(channel, value, tlm)   — Betaflight / AM32 DShot 0…600
//                                          digital framing (11-bit
//                                          throttle + telemetry + CRC).
//
// because the J-R2.4.2 driver vendored from PX4's `pwm_out` module
// services both protocols out of the same logical port, and the test
// harness needs to verify both paths without forking the HAL.
//
// Lifetime & threading
// ────────────────────
//   * `init()` is called once at boot by the BSP factory.
//   * `configure_channel()` may be called per channel before init() to
//     pre-stage protocol / period; backends that auto-detect from the
//     first write may ignore it.
//   * `write_pulse_us` / `write_dshot` are non-blocking; backends MUST
//     buffer the value into the timer compare register and let the DMA
//     emit the bit pattern at the next refresh tick.  They MAY return
//     BUSY if the previous frame is still in the air.
//
// All values are POD-compatible; no allocations on the hot path.

#pragma once

#include "hal_types.hpp"

#include <cstdint>

namespace jihad::hal {

// ─────────────────────────────────────────────────────────────────────
// Per-channel output protocol.  Mirrors PX4's PWM_OUT_*_HZ / DSHOT_*
// enumeration so vendored encoders translate 1:1.
// ─────────────────────────────────────────────────────────────────────
enum class PwmProtocol : uint8_t {
    DISABLED   = 0,
    PWM_50HZ   = 1,    // 20 ms period, classical RC servo (default)
    PWM_400HZ  = 2,    // 2.5 ms period, fast digital servo
    DSHOT150   = 3,    // 150 kbit/s digital
    DSHOT300   = 4,    // 300 kbit/s digital
    DSHOT600   = 5,    // 600 kbit/s digital
    DSHOT1200  = 6,    // 1.2 Mbit/s digital (rare; supported for completeness)
};

class IPwmOut {
public:
    virtual ~IPwmOut() = default;

    // Bring the underlying timer(s) up.  Returns OK once channels are
    // ready to accept writes.  Subsequent calls MUST be idempotent.
    virtual HalStatus init() = 0;

    // Pre-stage the protocol for a single channel.  Backends are free
    // to defer the actual timer reconfiguration until the next write.
    virtual HalStatus configure_channel(uint8_t channel, PwmProtocol proto) = 0;

    // Emit a single classical PWM pulse on the given channel.
    //   * `pulse_us` is the high-time of the next pulse in microseconds.
    //   * Backends MUST clamp to the channel's protocol min/max and MAY
    //     return INVALID_PARAM if the channel was configured for DShot.
    virtual HalStatus write_pulse_us(uint8_t channel, uint16_t pulse_us) = 0;

    // Emit a single DShot frame on the given channel.
    //   * `value_0_2047` is the 11-bit payload (0..47 = commands,
    //     48..2047 = throttle / position).
    //   * `telemetry_request` sets the dedicated telemetry bit.
    //   * Backends own the CRC packing + bit-bang DMA; the driver only
    //     supplies the throttle word.
    virtual HalStatus write_dshot(uint8_t channel,
                                  uint16_t value_0_2047,
                                  bool telemetry_request) = 0;

    // Number of physical timer-OC channels exposed.  Typical Pixhawk
    // backends report 8 (MAIN bank) or 16 (MAIN + AUX).
    virtual uint8_t num_channels() const = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
