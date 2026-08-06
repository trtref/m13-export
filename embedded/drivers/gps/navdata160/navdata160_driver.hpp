// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-NAVDATA160-001

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "hal/i_gps.hpp"
#include "hal/i_serial.hpp"

namespace jihad::drivers::navdata160 {

constexpr std::uint8_t kSync1 = 0x81U;
constexpr std::uint8_t kSync2 = 0x7EU;
constexpr std::size_t kPayloadBytes = 160U;
constexpr std::size_t kCrcBytes = 2U;
constexpr std::size_t kFrameBytes = 2U + kPayloadBytes + kCrcBytes;

using TimestampCallback = std::uint64_t (*)(void *user);

struct NavData160Config {
  jihad::hal::ISerial *serial{nullptr};
  const char *port{""};
  jihad::hal::SerialConfig serial_config{
      115200U, 8U, jihad::hal::Parity::NONE, jihad::hal::StopBits::ONE, false,
  };
  TimestampCallback timestamp_us{nullptr};
  void *timestamp_user{nullptr};
  std::uint16_t drain_budget_bytes{512U};
  double nominal_rate_hz{5.0};
};

struct NavData160Counters {
  std::uint64_t bytes_read{0U};
  std::uint32_t valid_frames{0U};
  std::uint32_t crc_errors{0U};
  std::uint32_t invalid_payloads{0U};
  std::uint32_t serial_errors{0U};
};

class NavData160GpsDriver final : public jihad::hal::IGPS {
public:
  explicit NavData160GpsDriver(const NavData160Config &config) noexcept;

  jihad::hal::HalStatus init() override;
  jihad::hal::GpsFix read() override;
  double nominal_rate_hz() const override { return config_.nominal_rate_hz; }
  const char *name() const override { return "gps-navdata160"; }

  const NavData160Counters &counters() const noexcept { return counters_; }
  bool is_initialized() const noexcept { return initialized_; }

  static std::uint16_t crc16_ccitt(const std::uint8_t *bytes,
                                   std::size_t size) noexcept;

private:
  enum class ParserState : std::uint8_t {
    Sync1 = 0U,
    Sync2 = 1U,
    Body = 2U,
  };

  void reset_parser() noexcept;
  void consume_byte(std::uint8_t byte) noexcept;
  void consume_complete_body() noexcept;
  std::uint16_t pump_serial(std::uint16_t budget) noexcept;

  NavData160Config config_{};
  NavData160Counters counters_{};
  jihad::hal::GpsFix latest_fix_{};
  ParserState parser_state_{ParserState::Sync1};
  std::array<std::uint8_t, kPayloadBytes + kCrcBytes> body_{};
  std::size_t body_index_{0U};
  bool initialized_{false};
};

} // namespace jihad::drivers::navdata160
