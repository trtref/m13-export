// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// Configurable framed-servo driver over Classic CAN.
// @req SR-DRV-FRAMED-SERVO-CAN-001, SR-PROT-FRAMED-SERVO-001, SR-HAL-001

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "drivers/actuator/framed_servo_protocol.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/i_servo.hpp"

namespace jihad::drivers::framed_servo_can {

inline constexpr std::size_t kServoCount = 4U;
inline constexpr std::uint8_t kPositionOpcode = 0x88U;
inline constexpr std::uint32_t kUnspecifiedBitrateBps = 0U;
inline constexpr double kDefaultMinimumAngleDeg = -25.0;
inline constexpr double kDefaultMaximumAngleDeg = 25.0;
inline constexpr std::uint16_t kDefaultCenterCount = 8191U;
inline constexpr double kDefaultCountsPerDegree = 40.0;
inline constexpr double kRadPerDegree = 0.017453292519943295;
inline constexpr double kDegreePerRad = 57.29577951308232;

struct FramedServoCanConfig {
  jihad::hal::ICanBus *bus{nullptr};
  std::array<std::uint16_t, kServoCount> servo_ids{1U, 2U, 3U, 4U};
  std::array<std::uint16_t, kServoCount> can_ids{0x101U, 0x102U, 0x103U,
                                                 0x104U};
  // Required when initialise_bus is true. RAJ.txt does not declare a bitrate.
  std::uint32_t bitrate_bps{kUnspecifiedBitrateBps};
  std::uint16_t center_count{kDefaultCenterCount};
  double counts_per_degree{kDefaultCountsPerDegree};
  double minimum_angle_deg{kDefaultMinimumAngleDeg};
  double maximum_angle_deg{kDefaultMaximumAngleDeg};

  // Set false when a board-level CAN fabric owns bus initialisation.
  bool initialise_bus{true};
};

struct FramedServoCanCounters {
  std::uint32_t init_attempts{0U};
  std::uint32_t bus_init_failures{0U};
  std::uint32_t command_rounds{0U};
  std::uint32_t position_frames{0U};
  std::uint32_t clamped_commands{0U};
  std::uint32_t invalid_commands{0U};
  std::uint32_t tx_failures{0U};
};

class FramedServoCanDriver final : public jihad::hal::IServo {
public:
  explicit FramedServoCanDriver(const FramedServoCanConfig &config) noexcept;
  ~FramedServoCanDriver() override = default;

  jihad::hal::HalStatus init() override;
  jihad::hal::HalStatus write(const jihad::hal::ServoCommand &command) override;
  jihad::hal::ServoFeedback read_feedback() override;

  double min_angle_rad() const override {
    return config_.minimum_angle_deg * kRadPerDegree;
  }
  double max_angle_rad() const override {
    return config_.maximum_angle_deg * kRadPerDegree;
  }
  unsigned num_channels() const override {
    return static_cast<unsigned>(kServoCount);
  }
  const char *name() const override { return "framed-servo-can"; }

  bool is_initialised() const noexcept { return initialised_; }
  const FramedServoCanCounters &counters() const noexcept { return counters_; }

  // Pure wire helper: reproduces the RAJ.txt five-byte payload exactly.
  static bool build_position_frame(std::uint16_t servo_id, std::uint16_t can_id,
                                   std::uint16_t position,
                                   jihad::hal::CanFrame *out) noexcept;

  // Engineering-unit adapter used by write(). The output is always a
  // 14-bit position count when this function succeeds.
  static bool angle_to_position(double angle_rad,
                                const FramedServoCanConfig &config,
                                std::uint16_t *out_position,
                                bool *clamped = nullptr) noexcept;

private:
  bool valid_config() const noexcept;

  FramedServoCanConfig config_{};
  bool initialised_{false};
  FramedServoCanCounters counters_{};
};

} // namespace jihad::drivers::framed_servo_can
