// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-FRAMED-SERVO-CAN-001, SR-PROT-FRAMED-SERVO-001

#include "framed_servo_can_driver.hpp"

namespace jihad::drivers::framed_servo_can {

using jihad::hal::CanFrame;
using jihad::hal::HalStatus;
using jihad::hal::ServoCommand;
using jihad::hal::ServoFeedback;

namespace {

bool is_finite(double value) noexcept {
  return value == value && value <= 1.0e300 && value >= -1.0e300;
}

std::int32_t rounded_nonnegative(double value) noexcept {
  return static_cast<std::int32_t>(value + 0.5);
}

} // namespace

FramedServoCanDriver::FramedServoCanDriver(
    const FramedServoCanConfig &config) noexcept
    : config_{config} {}

bool FramedServoCanDriver::build_position_frame(std::uint16_t servo_id,
                                                std::uint16_t can_id,
                                                std::uint16_t position,
                                                CanFrame *out) noexcept {
  if (out == nullptr || servo_id == 0U ||
      servo_id > framed_servo_protocol::kMaximumServoId || can_id > 0x07FFU) {
    return false;
  }
  std::array<std::uint8_t, framed_servo_protocol::kRequestFrameBytes> payload{};
  if (!framed_servo_protocol::build_request(kPositionOpcode, servo_id, position,
                                            &payload)) {
    return false;
  }

  *out = CanFrame{};
  out->id = can_id;
  out->extended = false;
  out->remote = false;
  out->dlc = static_cast<std::uint8_t>(payload.size());
  for (std::size_t index = 0U; index < payload.size(); ++index) {
    out->data[index] = payload[index];
  }
  return true;
}

bool FramedServoCanDriver::angle_to_position(double angle_rad,
                                             const FramedServoCanConfig &config,
                                             std::uint16_t *out_position,
                                             bool *clamped) noexcept {
  if (out_position == nullptr || !is_finite(angle_rad) ||
      !is_finite(config.counts_per_degree) ||
      !is_finite(config.minimum_angle_deg) ||
      !is_finite(config.maximum_angle_deg) || config.counts_per_degree <= 0.0 ||
      config.minimum_angle_deg >= config.maximum_angle_deg) {
    return false;
  }

  double angle_deg = angle_rad * kDegreePerRad;
  bool was_clamped = false;
  if (angle_deg < config.minimum_angle_deg) {
    angle_deg = config.minimum_angle_deg;
    was_clamped = true;
  } else if (angle_deg > config.maximum_angle_deg) {
    angle_deg = config.maximum_angle_deg;
    was_clamped = true;
  }

  const double scaled = static_cast<double>(config.center_count) +
                        angle_deg * config.counts_per_degree;
  if (!is_finite(scaled) || scaled < 0.0 ||
      scaled > static_cast<double>(framed_servo_protocol::kMaximumPosition)) {
    return false;
  }
  const std::int32_t rounded = rounded_nonnegative(scaled);
  if (rounded < 0 || rounded > static_cast<std::int32_t>(
                                   framed_servo_protocol::kMaximumPosition)) {
    return false;
  }
  *out_position = static_cast<std::uint16_t>(rounded);
  if (clamped != nullptr) {
    *clamped = was_clamped;
  }
  return true;
}

bool FramedServoCanDriver::valid_config() const noexcept {
  if ((config_.initialise_bus && config_.bitrate_bps == 0U) ||
      !is_finite(config_.counts_per_degree) ||
      !is_finite(config_.minimum_angle_deg) ||
      !is_finite(config_.maximum_angle_deg) ||
      config_.counts_per_degree <= 0.0 ||
      config_.minimum_angle_deg >= config_.maximum_angle_deg) {
    return false;
  }
  for (std::size_t index = 0U; index < kServoCount; ++index) {
    if (config_.servo_ids[index] == 0U ||
        config_.servo_ids[index] > framed_servo_protocol::kMaximumServoId ||
        config_.can_ids[index] > 0x07FFU) {
      return false;
    }
    for (std::size_t prior = 0U; prior < index; ++prior) {
      if (config_.servo_ids[index] == config_.servo_ids[prior] ||
          config_.can_ids[index] == config_.can_ids[prior]) {
        return false;
      }
    }
  }
  std::uint16_t minimum_position = 0U;
  std::uint16_t maximum_position = 0U;
  return angle_to_position(config_.minimum_angle_deg * kRadPerDegree, config_,
                           &minimum_position) &&
         angle_to_position(config_.maximum_angle_deg * kRadPerDegree, config_,
                           &maximum_position) &&
         minimum_position < maximum_position;
}

HalStatus FramedServoCanDriver::init() {
  ++counters_.init_attempts;
  if (initialised_) {
    return HalStatus::OK;
  }
  if (config_.bus == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }
  if (!valid_config()) {
    return HalStatus::INVALID_PARAM;
  }
  if (config_.initialise_bus) {
    const HalStatus status = config_.bus->init(config_.bitrate_bps);
    if (status != HalStatus::OK) {
      ++counters_.bus_init_failures;
      return status;
    }
  }
  initialised_ = true;
  return HalStatus::OK;
}

HalStatus FramedServoCanDriver::write(const ServoCommand &command) {
  if (!initialised_ || config_.bus == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }

  std::array<CanFrame, kServoCount> frames{};
  std::array<bool, kServoCount> clamped{};
  for (std::size_t index = 0U; index < kServoCount; ++index) {
    std::uint16_t position = 0U;
    if (!angle_to_position(command.angle_rad[index], config_, &position,
                           &clamped[index]) ||
        !build_position_frame(config_.servo_ids[index], config_.can_ids[index],
                              position, &frames[index])) {
      ++counters_.invalid_commands;
      return HalStatus::INVALID_PARAM;
    }
  }

  // Validate and construct the complete round before the first bus mutation.
  ++counters_.command_rounds;
  for (std::size_t index = 0U; index < kServoCount; ++index) {
    if (clamped[index]) {
      ++counters_.clamped_commands;
    }
    const HalStatus status = config_.bus->send_frame(frames[index]);
    if (status != HalStatus::OK) {
      ++counters_.tx_failures;
      return status;
    }
    ++counters_.position_frames;
  }
  return HalStatus::OK;
}

ServoFeedback FramedServoCanDriver::read_feedback() {
  ServoFeedback feedback{};
  feedback.status =
      initialised_ ? HalStatus::NOT_SUPPORTED : HalStatus::NOT_INITIALIZED;
  return feedback;
}

} // namespace jihad::drivers::framed_servo_can
