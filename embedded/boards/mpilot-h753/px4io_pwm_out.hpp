// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-PX4IO-PWM-001

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "hal/i_pwm_out.hpp"
#include "hal/i_serial.hpp"

namespace jihad::boards::mpilot_h753 {

// PWM backend for the populated STM32F103 I/O coprocessor on the RC06
// carrier. The FMU talks IOPacket v5 over USART6; the coprocessor owns the
// six IO_CH outputs that are physically routed to the P9 servo header.
//
// The backend intentionally rejects DShot. The populated F103 image and P9
// path are evidenced as classical PWM only; DShot must never be inferred from
// the generic actuator driver's wider capabilities.
class Px4IoPwmOut final : public jihad::hal::IPwmOut {
public:
  explicit Px4IoPwmOut(jihad::hal::ISerial *serial) noexcept;

  jihad::hal::HalStatus init() override;
  jihad::hal::HalStatus
  configure_channel(std::uint8_t channel,
                    jihad::hal::PwmProtocol protocol) override;
  jihad::hal::HalStatus write_pulse_us(std::uint8_t channel,
                                       std::uint16_t pulse_us) override;
  jihad::hal::HalStatus write_dshot(std::uint8_t channel,
                                    std::uint16_t value_0_2047,
                                    bool telemetry_request) override;
  std::uint8_t num_channels() const override { return kChannelCount; }
  const char *name() const override { return "mpilot-px4io-pwm"; }

  static constexpr std::uint8_t kChannelCount = 6U;
  static constexpr std::uint8_t kProtocolVersion = 5U;

private:
  static constexpr std::size_t kPacketHeaderBytes = 4U;
  static constexpr std::size_t kMaxRegisters = 32U;
  static constexpr std::size_t kMaxPacketBytes =
      kPacketHeaderBytes + (2U * kMaxRegisters);

  jihad::hal::HalStatus read_registers(std::uint8_t page,
                                       std::uint8_t offset,
                                       std::uint16_t *values,
                                       std::uint8_t count) noexcept;
  jihad::hal::HalStatus write_registers(std::uint8_t page,
                                        std::uint8_t offset,
                                        const std::uint16_t *values,
                                        std::uint8_t count) noexcept;
  jihad::hal::HalStatus exchange(std::uint8_t request_code,
                                 std::uint8_t page, std::uint8_t offset,
                                 std::uint16_t *values,
                                 std::uint8_t count) noexcept;
  jihad::hal::HalStatus receive_packet(std::uint8_t *packet,
                                       std::size_t capacity,
                                       std::size_t *received) noexcept;
  void drain_rx() noexcept;
  static std::uint8_t crc8(const std::uint8_t *bytes,
                           std::size_t size) noexcept;

  jihad::hal::ISerial *serial_{nullptr};
  std::array<jihad::hal::PwmProtocol, kChannelCount> protocols_{};
  std::array<std::uint16_t, kChannelCount> pulses_{};
  bool initialized_{false};
};

} // namespace jihad::boards::mpilot_h753
