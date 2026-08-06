/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// core_cpp/include/jihad/bridge/i_servo_hal.hpp — Servo HAL interface
// consumed by the bridge daemon (J-R4.8.2).
//
// (Pure ARM-safe HAL boundary — abstract interface + POD feedback struct.
//  The real flight backends target the flight image, including the mcu
//  profile (StmFdcanHal → STM32H7 FDCAN/EPOS4). MockServoHal is the only
//  design_only implementation. Rule #6.)
//
// @req SR-BRIDGE-DAEMON-002
//
// This is the **single boundary** between the bridge daemon's tick loop
// and any servo backend. R4.8.2 ships `MockServoHal` (software-only).
// R4.7.x adds:
//   * `RpiPwmHal`     — Raspberry Pi PWM through pigpio (HS-422 hobby).
//   * `StmFdcanHal`   — STM32H7 FDCAN1 → CANopen EPOS4 (DAL-B tactical).
//
// All implementations conform to the same write/read contract defined
// here. Swapping backends is a one-line change in the daemon factory:
//
//     auto hal = std::make_unique<MockServoHal>();   // R4.8.2 today
//     // auto hal = std::make_unique<RpiPwmHal>();    // R4.7.2 future
//     // auto hal = std::make_unique<StmFdcanHal>();  // R4.7.1 future

#pragma once

#include <array>
#include <cstdint>
#include <string>

#include "protocols/bridge_v1.hpp"   // -I<repo>/embedded (CMake + canary)

namespace jihad::bridge {

constexpr std::size_t kFinChannels =
    jihad::protocols::bridge::v1::kFinChannels;

// Subset of feedback fields the HAL is responsible for populating per
// command. The daemon stamps `seq` and `recv_time_us` from its tick
// clock; the HAL fills physical measurements.
struct HalFeedback {
    std::array<bool,   kFinChannels> reachable    {};
    std::array<double, kFinChannels> fin_meas_rad {};
    std::array<double, kFinChannels> current_a    {};
    std::array<double, kFinChannels> temp_c       {};
    uint8_t                          status       {0};   // hal::HalStatus encoded
};

// ─────────────────────────────────────────────────────────────────────
// IServoHal — abstract interface every servo backend must implement.
//
//   * Pure interface, no state. Concrete backends own their drivers,
//     buses, threads, etc.
//   * Methods are called from the daemon's tick thread only — no
//     concurrent calls to `write_command` from multiple threads. The
//     daemon serialises all access.
//   * Implementations must NOT throw. Failures are reported via the
//     `status` byte in the feedback (HalStatus enum on the wire).
//   * `platform_name()` is reported in BridgeStatusFrame::hal_platform
//     so an operator can verify which backend is wired without looking
//     at logs.
// ─────────────────────────────────────────────────────────────────────
class IServoHal {
public:
    virtual ~IServoHal() = default;

    // Push the four fin commands toward the backing actuators. `seq` is
    // the producer's monotonic command sequence — the HAL is free to
    // record it for echo / round-trip parity. `wall_time_us` is the
    // daemon's wall clock at command consumption time, in µs since
    // process start.
    virtual void write_command(uint64_t                                seq,
                               const std::array<double, kFinChannels>& fin_rad,
                               uint64_t                                wall_time_us) noexcept = 0;

    // Read back the latest physical state (or synthesised state, in the
    // mock case). The daemon calls this immediately after
    // `write_command` to populate the feedback frame for `seq`.
    virtual void read_feedback(uint64_t      seq,
                               HalFeedback&  out) noexcept = 0;

    // Identifier emitted to BridgeStatusFrame::hal_platform. Up to 31
    // bytes UTF-8. Examples:
    //   "mock_servo_hal"
    //   "rpi_pwm_hs422_v1"
    //   "stm32h7_fdcan_epos4_v1"
    virtual std::string platform_name() const = 0;
};

}  // namespace jihad::bridge
