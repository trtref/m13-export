// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-AC160-001 SR-PROT-AC160-001

#include "ac160_uart_driver.hpp"

namespace jihad::drivers::ac160_uart {

using jihad::hal::HalStatus;
using jihad::hal::Parity;
using jihad::hal::SerialConfig;
using jihad::hal::ServoCommand;
using jihad::hal::ServoFeedback;
using jihad::hal::StopBits;

namespace {

constexpr std::uint8_t kPositionOpcode = 0x88U;
constexpr std::uint8_t kReadIdOpcode = 0x84U;
constexpr std::uint8_t kCurrentOpcode = 0x8CU;
constexpr std::uint8_t kTemperatureOpcode = 0x90U;
constexpr std::uint8_t kSetIdOpcode = 0xA0U;
constexpr std::uint8_t kLinkStatusOpcode = 0xC0U;
constexpr double kCurrentAmpPerCount = 0.05;
constexpr double kTemperatureCPerCount = 0.1;

bool is_finite(double value) noexcept {
  return value == value && value <= 1.0e300 && value >= -1.0e300;
}

std::uint8_t opcode_of(std::uint8_t header) noexcept {
  return static_cast<std::uint8_t>(header & 0xFCU);
}

bool is_response_header(std::uint8_t header) noexcept {
  switch (opcode_of(header)) {
  case kReadIdOpcode:
  case kPositionOpcode:
  case kCurrentOpcode:
  case kTemperatureOpcode:
  case kSetIdOpcode:
  case kLinkStatusOpcode:
    return true;
  default:
    return false;
  }
}

std::uint16_t id_of(
    const std::array<std::uint8_t, kResponseFrameBytes> &frame) noexcept {
  return static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(frame[0] & 0x03U) << 7U) |
      static_cast<std::uint16_t>(frame[1] & 0x7FU));
}

std::int32_t rounded_count(double value) noexcept {
  return value >= 0.0 ? static_cast<std::int32_t>(value + 0.5)
                      : static_cast<std::int32_t>(value - 0.5);
}

} // namespace

Ac160UartDriver::Ac160UartDriver(const Ac160Config &config) noexcept
    : config_{config} {}

std::uint8_t Ac160UartDriver::request_crc(const std::uint8_t *bytes,
                                          std::size_t size) noexcept {
  return jihad::drivers::framed_servo_protocol::xor7(bytes, size);
}

std::uint8_t Ac160UartDriver::response_crc(
    const std::uint8_t *bytes) noexcept {
  return static_cast<std::uint8_t>(request_crc(bytes, 6U) | 0x40U);
}

std::uint8_t Ac160UartDriver::header_for(std::uint8_t opcode,
                                        std::uint16_t servo_id) noexcept {
  return jihad::drivers::framed_servo_protocol::header_for(opcode, servo_id);
}

bool Ac160UartDriver::build_position_frame(
    std::uint16_t servo_id, double angle_rad,
    std::array<std::uint8_t, kRequestFrameBytes> *out,
    bool *clamped) noexcept {
  if (out == nullptr || servo_id == 0U || servo_id > 511U ||
      !is_finite(angle_rad)) {
    return false;
  }
  double angle_deg = angle_rad * kDegreePerRad;
  bool was_clamped = false;
  if (angle_deg < kMinimumAngleDeg) {
    angle_deg = kMinimumAngleDeg;
    was_clamped = true;
  } else if (angle_deg > kMaximumAngleDeg) {
    angle_deg = kMaximumAngleDeg;
    was_clamped = true;
  }
  std::int32_t counts =
      kCenterCount + rounded_count(angle_deg * kCountsPerDegree);
  if (counts < kMinimumCount) {
    counts = kMinimumCount;
    was_clamped = true;
  } else if (counts > kMaximumCount) {
    counts = kMaximumCount;
    was_clamped = true;
  }
  if (!jihad::drivers::framed_servo_protocol::build_request(
          kPositionOpcode, servo_id, static_cast<std::uint16_t>(counts), out)) {
    return false;
  }
  if (clamped != nullptr) {
    *clamped = was_clamped;
  }
  return true;
}

HalStatus Ac160UartDriver::init() {
  if (config_.command_bus == nullptr) {
    return HalStatus::INVALID_PARAM;
  }
  for (std::size_t index = 0U; index < kServoCount; ++index) {
    const auto id = config_.servo_ids[index];
    if (id == 0U || id > 511U) {
      return HalStatus::INVALID_PARAM;
    }
    for (std::size_t prior = 0U; prior < index; ++prior) {
      if (config_.servo_ids[prior] == id) {
        return HalStatus::INVALID_PARAM;
      }
    }
  }

  SerialConfig serial{};
  serial.baud_rate = kBaudRate;
  serial.data_bits = 8U;
  serial.parity = Parity::NONE;
  serial.stop_bits = StopBits::ONE;
  serial.hw_flow_control = false;

  std::array<jihad::hal::ISerial *, kFeedbackPortCount + 1U> opened{};
  std::size_t opened_count = 0U;
  const auto open_once = [&](jihad::hal::ISerial *bus,
                             const char *name) -> HalStatus {
    if (bus == nullptr) {
      return HalStatus::OK;
    }
    for (std::size_t index = 0U; index < opened_count; ++index) {
      if (opened[index] == bus) {
        return HalStatus::OK;
      }
    }
    const auto status = bus->open(name, serial);
    if (status == HalStatus::OK) {
      opened[opened_count] = bus;
      ++opened_count;
    }
    return status;
  };

  HalStatus status = open_once(config_.command_bus, "UART4:AC160");
  for (std::size_t port = 0U;
       status == HalStatus::OK && port < kFeedbackPortCount; ++port) {
    status = open_once(config_.feedback_buses[port], "AC160:feedback");
  }
  if (status != HalStatus::OK) {
    for (std::size_t index = 0U; index < opened_count; ++index) {
      (void)opened[index]->close();
    }
    return status;
  }

  parsers_ = {};
  last_feedback_us_ = {};
  feedback_ = {};
  feedback_.status = HalStatus::TIMEOUT;
  counters_ = {};
  initialised_ = true;
  return HalStatus::OK;
}

std::uint64_t Ac160UartDriver::now_us() const noexcept {
  return config_.timestamp_us == nullptr
             ? 0U
             : config_.timestamp_us(config_.timestamp_user);
}

int Ac160UartDriver::index_for_id(std::uint16_t servo_id) const noexcept {
  for (std::size_t index = 0U; index < kServoCount; ++index) {
    if (config_.servo_ids[index] == servo_id) {
      return static_cast<int>(index);
    }
  }
  return -1;
}

HalStatus Ac160UartDriver::send_angle_round(
    const std::array<double, kServoCount> &angles_rad,
    bool count_round) noexcept {
  if (!initialised_) {
    return HalStatus::NOT_INITIALIZED;
  }
  if (count_round) {
    ++counters_.command_rounds;
  }
  std::array<std::array<std::uint8_t, kRequestFrameBytes>, kServoCount>
      frames{};
  std::array<bool, kServoCount> clamped{};
  for (std::size_t index = 0U; index < kServoCount; ++index) {
    if (!build_position_frame(config_.servo_ids[index], angles_rad[index],
                              &frames[index], &clamped[index])) {
      return HalStatus::INVALID_PARAM;
    }
  }
  // All four commands are validated before the first UART mutation. This
  // prevents a non-finite later channel from leaving an unintended partial
  // fin round on the wire.
  for (std::size_t index = 0U; index < kServoCount; ++index) {
    if (clamped[index]) {
      ++counters_.clamped_commands;
    }
    std::size_t written = 0U;
    const auto status = config_.command_bus->write(
        frames[index].data(), frames[index].size(), &written);
    if (status != HalStatus::OK || written != frames[index].size()) {
      ++counters_.tx_failures;
      return status == HalStatus::OK ? HalStatus::BUS_ERROR : status;
    }
    ++counters_.position_frames;
  }
  return HalStatus::OK;
}

HalStatus Ac160UartDriver::write(const ServoCommand &command) {
  const auto status = send_angle_round(command.angle_rad, true);
  if (status != HalStatus::OK && initialised_ &&
      config_.center_on_write_failure) {
    ++counters_.center_attempts;
    const std::array<double, kServoCount> centered{0.0, 0.0, 0.0, 0.0};
    (void)send_angle_round(centered, false);
  }
  return status;
}

HalStatus Ac160UartDriver::center() noexcept {
  ++counters_.center_attempts;
  const std::array<double, kServoCount> centered{0.0, 0.0, 0.0, 0.0};
  return send_angle_round(centered, true);
}

void Ac160UartDriver::feed_byte(std::size_t port, std::uint8_t byte,
                                std::uint64_t timestamp_us) noexcept {
  if (port >= kFeedbackPortCount) {
    return;
  }
  ++counters_.rx_bytes;
  auto &state = parsers_[port];
  if ((byte & 0x80U) != 0U) {
    if (state.size != 0U) {
      ++counters_.desync_events;
    }
    if (!is_response_header(byte)) {
      state.size = 0U;
      ++counters_.invalid_headers;
      return;
    }
    state.bytes[0] = byte;
    state.size = 1U;
    return;
  }
  if (state.size == 0U) {
    return;
  }
  state.bytes[state.size] = byte;
  ++state.size;
  if (state.size == kResponseFrameBytes) {
    const auto frame = state.bytes;
    state.size = 0U;
    process_frame(frame, timestamp_us);
  }
}

void Ac160UartDriver::process_frame(
    const std::array<std::uint8_t, kResponseFrameBytes> &frame,
    std::uint64_t timestamp_us) noexcept {
  if (frame[6] != response_crc(frame.data())) {
    ++counters_.crc_errors;
    return;
  }
  ++counters_.valid_responses;
  const int servo_index = index_for_id(id_of(frame));
  if (servo_index < 0) {
    ++counters_.unknown_ids;
    return;
  }
  const auto index = static_cast<std::size_t>(servo_index);
  const auto raw = static_cast<std::uint16_t>(
      (static_cast<std::uint16_t>(frame[4] & 0x7FU) << 7U) |
      static_cast<std::uint16_t>(frame[5] & 0x7FU));
  const double centered =
      static_cast<double>(static_cast<std::int32_t>(raw) - kCenterCount);
  switch (opcode_of(frame[0])) {
  case kPositionOpcode:
    feedback_.angle_rad[index] =
        (centered / kCountsPerDegree) * kRadPerDegree;
    break;
  case kCurrentOpcode:
    feedback_.current_a[index] = centered * kCurrentAmpPerCount;
    break;
  case kTemperatureOpcode:
    feedback_.temperature_c[index] = centered * kTemperatureCPerCount;
    break;
  default:
    // ID/link/status replies are valid framing evidence but not a measurement.
    return;
  }
  feedback_.reachable[index] = true;
  last_feedback_us_[index] = timestamp_us;
  feedback_.timestamp_us = timestamp_us;
  feedback_.status = HalStatus::OK;
}

ServoFeedback Ac160UartDriver::read_feedback() {
  if (!initialised_) {
    ServoFeedback result{};
    result.status = HalStatus::NOT_INITIALIZED;
    return result;
  }
  std::array<std::uint8_t, 64U> buffer{};
  for (std::size_t port = 0U; port < kFeedbackPortCount; ++port) {
    auto *bus = config_.feedback_buses[port];
    if (bus == nullptr) {
      continue;
    }
    std::size_t count = 0U;
    const auto status = bus->read(buffer.data(), buffer.size(), &count);
    if (status != HalStatus::OK && status != HalStatus::TIMEOUT) {
      ++counters_.rx_failures;
      feedback_.status = status;
      continue;
    }
    const auto timestamp = now_us();
    for (std::size_t index = 0U; index < count; ++index) {
      feed_byte(port, buffer[index], timestamp);
    }
  }
  if (config_.timestamp_us != nullptr && config_.feedback_timeout_us != 0U) {
    const auto timestamp = now_us();
    bool any_reachable = false;
    for (std::size_t index = 0U; index < kServoCount; ++index) {
      if (feedback_.reachable[index] &&
          timestamp - last_feedback_us_[index] >
              config_.feedback_timeout_us) {
        feedback_.reachable[index] = false;
      }
      any_reachable = any_reachable || feedback_.reachable[index];
    }
    if (!any_reachable && feedback_.status == HalStatus::OK) {
      feedback_.status = HalStatus::TIMEOUT;
    }
  }
  return feedback_;
}

} // namespace jihad::drivers::ac160_uart
