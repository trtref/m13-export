// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// AC160 rotary fin-actuator driver over the mPilot RS-232 UART fabric.
// @req SR-DRV-AC160-001 SR-PROT-AC160-001 SR-HAL-001

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "drivers/actuator/framed_servo_protocol.hpp"
#include "hal/i_serial.hpp"
#include "hal/i_servo.hpp"

namespace jihad::drivers::ac160_uart {

inline constexpr std::size_t kServoCount = 4U;
inline constexpr std::size_t kFeedbackPortCount = 3U;
inline constexpr std::size_t kRequestFrameBytes =
    jihad::drivers::framed_servo_protocol::kRequestFrameBytes;
inline constexpr std::size_t kResponseFrameBytes = 7U;
inline constexpr std::uint32_t kBaudRate = 115'200U;
inline constexpr std::int32_t kCenterCount = 8191;
inline constexpr std::int32_t kMinimumCount = 7192;
inline constexpr std::int32_t kMaximumCount = 9192;
inline constexpr double kCountsPerDegree = 40.0;
inline constexpr double kMinimumAngleDeg = -25.0;
inline constexpr double kMaximumAngleDeg = 25.0;
inline constexpr double kRadPerDegree = 0.017453292519943295;
inline constexpr double kDegreePerRad = 57.29577951308232;
inline constexpr std::uint64_t kDefaultFeedbackTimeoutUs = 500'000U;

using TimestampSource = std::uint64_t (*)(void *user);

struct Ac160Config {
  // UART4 is both the command path and one observed return path.
  jihad::hal::ISerial *command_bus{nullptr};
  std::array<jihad::hal::ISerial *, kFeedbackPortCount> feedback_buses{
      nullptr, nullptr, nullptr};
  std::array<std::uint16_t, kServoCount> servo_ids{1U, 2U, 3U, 4U};
  TimestampSource timestamp_us{nullptr};
  void *timestamp_user{nullptr};
  std::uint64_t feedback_timeout_us{kDefaultFeedbackTimeoutUs};
  bool center_on_write_failure{true};
};

struct Ac160Counters {
  std::uint32_t command_rounds{0U};
  std::uint32_t position_frames{0U};
  std::uint32_t clamped_commands{0U};
  std::uint32_t tx_failures{0U};
  std::uint32_t center_attempts{0U};
  std::uint32_t rx_bytes{0U};
  std::uint32_t valid_responses{0U};
  std::uint32_t crc_errors{0U};
  std::uint32_t desync_events{0U};
  std::uint32_t invalid_headers{0U};
  std::uint32_t unknown_ids{0U};
  std::uint32_t rx_failures{0U};
};

class Ac160UartDriver final : public jihad::hal::IServo {
public:
  explicit Ac160UartDriver(const Ac160Config &config) noexcept;
  ~Ac160UartDriver() override = default;

  jihad::hal::HalStatus init() override;
  jihad::hal::HalStatus
  write(const jihad::hal::ServoCommand &command) override;
  jihad::hal::ServoFeedback read_feedback() override;
  jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override {
    return jihad::hal::ServoFeedbackKind::Measured;
  }
  double min_angle_rad() const override {
    return kMinimumAngleDeg * kRadPerDegree;
  }
  double max_angle_rad() const override {
    return kMaximumAngleDeg * kRadPerDegree;
  }
  unsigned num_channels() const override {
    return static_cast<unsigned>(kServoCount);
  }
  const char *name() const override { return "ac160-uart"; }

  jihad::hal::HalStatus center() noexcept;
  bool is_initialised() const noexcept { return initialised_; }
  const Ac160Counters &counters() const noexcept { return counters_; }

  // Pure protocol helpers used by the live path and wire-format tests.
  static std::uint8_t request_crc(const std::uint8_t *bytes,
                                  std::size_t size) noexcept;
  static std::uint8_t response_crc(const std::uint8_t *bytes) noexcept;
  static std::uint8_t header_for(std::uint8_t opcode,
                                 std::uint16_t servo_id) noexcept;
  static bool build_position_frame(
      std::uint16_t servo_id, double angle_rad,
      std::array<std::uint8_t, kRequestFrameBytes> *out,
      bool *clamped = nullptr) noexcept;

  // Bounded streaming parser seam. A header always restarts framing, allowing
  // the next frame to recover immediately after a dropped byte.
  void feed_byte(std::size_t port, std::uint8_t byte,
                 std::uint64_t timestamp_us) noexcept;

private:
  struct ParserState {
    std::array<std::uint8_t, kResponseFrameBytes> bytes{};
    std::uint8_t size{0U};
  };

  Ac160Config config_{};
  bool initialised_{false};
  std::array<ParserState, kFeedbackPortCount> parsers_{};
  std::array<std::uint64_t, kServoCount> last_feedback_us_{};
  jihad::hal::ServoFeedback feedback_{};
  Ac160Counters counters_{};

  std::uint64_t now_us() const noexcept;
  int index_for_id(std::uint16_t servo_id) const noexcept;
  jihad::hal::HalStatus send_angle_round(
      const std::array<double, kServoCount> &angles_rad,
      bool count_round) noexcept;
  void process_frame(const std::array<std::uint8_t, kResponseFrameBytes> &frame,
                     std::uint64_t timestamp_us) noexcept;
};

} // namespace jihad::drivers::ac160_uart
