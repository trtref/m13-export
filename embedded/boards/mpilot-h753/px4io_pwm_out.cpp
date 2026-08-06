// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-PX4IO-PWM-001
//
// IOPacket wire contract provenance:
//   PX4-Autopilot src/modules/px4iofirmware/protocol.h
//   PX4-Autopilot platforms/nuttx/src/px4/stm/stm32h7/px4io_serial
//
// This is a bounded JIHAD implementation over ISerial. It does not import
// PX4 scheduling, DMA, uORB, mixer, or arming policy.

#include "px4io_pwm_out.hpp"

#include <algorithm>

#include "hal/hal_types.hpp"

namespace jihad::boards::mpilot_h753 {
namespace {

constexpr std::uint8_t kPacketCodeRead = 0x00U;
constexpr std::uint8_t kPacketCodeWrite = 0x40U;
constexpr std::uint8_t kPacketCodeCorrupt = 0x40U;
constexpr std::uint8_t kPacketCodeError = 0x80U;
constexpr std::uint8_t kPacketCodeMask = 0xC0U;
constexpr std::uint8_t kPacketCountMask = 0x3FU;

constexpr std::uint8_t kPageConfig = 0U;
constexpr std::uint8_t kConfigProtocolVersion = 0U;
constexpr std::uint8_t kConfigMaxTransfer = 3U;
constexpr std::uint8_t kConfigActuatorCount = 5U;

constexpr std::uint8_t kPageSetup = 50U;
constexpr std::uint8_t kSetupArming = 1U;
constexpr std::uint8_t kSetupPwmDefaultRate = 3U;
constexpr std::uint16_t kArmingIoArmOk = 1U << 0U;
constexpr std::uint16_t kArmingFmuArmed = 1U << 1U;

constexpr std::uint8_t kPageDirectPwm = 54U;
constexpr std::uint8_t kPageFailsafePwm = 55U;
constexpr std::uint8_t kPageDisarmedPwm = 109U;

constexpr std::uint16_t kNeutralPulseUs = 1500U;
constexpr std::uint16_t kMinimumPulseUs = 800U;
constexpr std::uint16_t kMaximumPulseUs = 2200U;
constexpr std::uint16_t kPwmRateHz = 400U;
constexpr std::uint32_t kIoBaud = 1'500'000U;
constexpr unsigned kTransactionAttempts = 3U;
constexpr unsigned kReceivePollLimit = 300'000U;

constexpr std::size_t packet_size(std::uint8_t count_code) noexcept {
  return 4U + (2U * static_cast<std::size_t>(count_code & kPacketCountMask));
}

} // namespace

Px4IoPwmOut::Px4IoPwmOut(jihad::hal::ISerial *serial) noexcept
    : serial_{serial} {
  protocols_.fill(jihad::hal::PwmProtocol::DISABLED);
  pulses_.fill(kNeutralPulseUs);
}

std::uint8_t Px4IoPwmOut::crc8(const std::uint8_t *bytes,
                               std::size_t size) noexcept {
  std::uint8_t crc = 0U;
  if (bytes == nullptr) {
    return crc;
  }
  for (std::size_t index = 0U; index < size; ++index) {
    crc ^= bytes[index];
    for (unsigned bit = 0U; bit < 8U; ++bit) {
      crc = static_cast<std::uint8_t>(
          (crc & 0x80U) != 0U ? (crc << 1U) ^ 0x07U : crc << 1U);
    }
  }
  return crc;
}

void Px4IoPwmOut::drain_rx() noexcept {
  if (serial_ == nullptr || !serial_->is_open()) {
    return;
  }
  std::array<std::uint8_t, kMaxPacketBytes> discarded{};
  for (unsigned attempt = 0U; attempt < 4U && serial_->bytes_available() != 0U;
       ++attempt) {
    std::size_t count = 0U;
    (void)serial_->read(discarded.data(), discarded.size(), &count);
    if (count == 0U) {
      break;
    }
  }
}

jihad::hal::HalStatus
Px4IoPwmOut::receive_packet(std::uint8_t *packet, std::size_t capacity,
                            std::size_t *received) noexcept {
  if (packet == nullptr || received == nullptr || capacity < kPacketHeaderBytes) {
    return jihad::hal::HalStatus::INVALID_PARAM;
  }
  *received = 0U;
  std::size_t required = kPacketHeaderBytes;
  for (unsigned poll = 0U; poll < kReceivePollLimit; ++poll) {
    if (*received >= required) {
      return jihad::hal::HalStatus::OK;
    }
    std::size_t chunk = 0U;
    const auto status = serial_->read(packet + *received, capacity - *received,
                                      &chunk);
    if (status != jihad::hal::HalStatus::OK &&
        status != jihad::hal::HalStatus::TIMEOUT) {
      return status;
    }
    *received += chunk;
    if (*received >= kPacketHeaderBytes) {
      required = packet_size(packet[0]);
      if (required > capacity) {
        return jihad::hal::HalStatus::OVERFLOW_ERR;
      }
    }
  }
  return jihad::hal::HalStatus::TIMEOUT;
}

jihad::hal::HalStatus
Px4IoPwmOut::exchange(std::uint8_t request_code, std::uint8_t page,
                      std::uint8_t offset, std::uint16_t *values,
                      std::uint8_t count) noexcept {
  if (serial_ == nullptr || !serial_->is_open() || values == nullptr ||
      count == 0U || count > kMaxRegisters ||
      (request_code != kPacketCodeRead && request_code != kPacketCodeWrite)) {
    return jihad::hal::HalStatus::INVALID_PARAM;
  }

  std::array<std::uint8_t, kMaxPacketBytes> request{};
  request[0] = static_cast<std::uint8_t>(request_code | count);
  request[2] = page;
  request[3] = offset;
  if (request_code == kPacketCodeWrite) {
    for (std::uint8_t index = 0U; index < count; ++index) {
      request[4U + (2U * index)] =
          static_cast<std::uint8_t>(values[index] & 0xFFU);
      request[5U + (2U * index)] =
          static_cast<std::uint8_t>(values[index] >> 8U);
    }
  }
  const std::size_t request_size = packet_size(request[0]);
  request[1] = crc8(request.data(), request_size);

  jihad::hal::HalStatus last_status = jihad::hal::HalStatus::TIMEOUT;
  for (unsigned attempt = 0U; attempt < kTransactionAttempts; ++attempt) {
    drain_rx();
    std::size_t written = 0U;
    last_status = serial_->write(request.data(), request_size, &written);
    if (last_status != jihad::hal::HalStatus::OK || written != request_size) {
      last_status = last_status == jihad::hal::HalStatus::OK
                        ? jihad::hal::HalStatus::BUS_ERROR
                        : last_status;
      continue;
    }

    std::array<std::uint8_t, kMaxPacketBytes> response{};
    std::size_t response_size = 0U;
    last_status =
        receive_packet(response.data(), response.size(), &response_size);
    if (last_status != jihad::hal::HalStatus::OK) {
      continue;
    }
    const std::uint8_t response_code = response[0] & kPacketCodeMask;
    if (response_code == kPacketCodeCorrupt) {
      last_status = jihad::hal::HalStatus::CRC_ERROR;
      continue;
    }
    if (response_code == kPacketCodeError) {
      return jihad::hal::HalStatus::BUS_ERROR;
    }
    const std::uint8_t response_crc = response[1];
    response[1] = 0U;
    if (response_crc != crc8(response.data(), response_size)) {
      last_status = jihad::hal::HalStatus::CRC_ERROR;
      continue;
    }
    const auto response_count = response[0] & kPacketCountMask;
    if (request_code == kPacketCodeRead) {
      if (response_count != count) {
        return jihad::hal::HalStatus::BUS_ERROR;
      }
      for (std::uint8_t index = 0U; index < count; ++index) {
        values[index] = static_cast<std::uint16_t>(
            static_cast<std::uint16_t>(response[4U + (2U * index)]) |
            (static_cast<std::uint16_t>(response[5U + (2U * index)]) <<
             8U));
      }
    } else if (response_count != 0U) {
      return jihad::hal::HalStatus::BUS_ERROR;
    }
    return jihad::hal::HalStatus::OK;
  }
  return last_status;
}

jihad::hal::HalStatus
Px4IoPwmOut::read_registers(std::uint8_t page, std::uint8_t offset,
                            std::uint16_t *values,
                            std::uint8_t count) noexcept {
  return exchange(kPacketCodeRead, page, offset, values, count);
}

jihad::hal::HalStatus
Px4IoPwmOut::write_registers(std::uint8_t page, std::uint8_t offset,
                             const std::uint16_t *values,
                             std::uint8_t count) noexcept {
  if (values == nullptr || count == 0U || count > kMaxRegisters) {
    return jihad::hal::HalStatus::INVALID_PARAM;
  }
  std::array<std::uint16_t, kMaxRegisters> writable_values{};
  std::copy_n(values, count, writable_values.begin());
  return exchange(kPacketCodeWrite, page, offset, writable_values.data(),
                  count);
}

jihad::hal::HalStatus Px4IoPwmOut::init() {
  if (initialized_) {
    return jihad::hal::HalStatus::OK;
  }
  if (serial_ == nullptr) {
    return jihad::hal::HalStatus::NOT_INITIALIZED;
  }
  if (!serial_->is_open()) {
    const jihad::hal::SerialConfig config{
        kIoBaud, 8U, jihad::hal::Parity::NONE, jihad::hal::StopBits::ONE,
        false};
    const auto status = serial_->open("USART6:PX4IO", config);
    if (status != jihad::hal::HalStatus::OK) {
      return status;
    }
  }

  std::array<std::uint16_t, 6U> config{};
  auto status = read_registers(kPageConfig, kConfigProtocolVersion,
                               config.data(), config.size());
  if (status != jihad::hal::HalStatus::OK) {
    return status;
  }
  if (config[kConfigProtocolVersion] != kProtocolVersion ||
      config[kConfigActuatorCount] < kChannelCount ||
      config[kConfigMaxTransfer] < (2U * kChannelCount)) {
    return jihad::hal::HalStatus::NOT_SUPPORTED;
  }

  status = write_registers(kPageFailsafePwm, 0U, pulses_.data(),
                           kChannelCount);
  if (status != jihad::hal::HalStatus::OK) {
    return status;
  }
  status = write_registers(kPageDisarmedPwm, 0U, pulses_.data(),
                           kChannelCount);
  if (status != jihad::hal::HalStatus::OK) {
    return status;
  }
  status = write_registers(kPageDirectPwm, 0U, pulses_.data(), kChannelCount);
  if (status != jihad::hal::HalStatus::OK) {
    return status;
  }
  std::uint16_t rate = kPwmRateHz;
  status = write_registers(kPageSetup, kSetupPwmDefaultRate, &rate, 1U);
  if (status != jihad::hal::HalStatus::OK) {
    return status;
  }

  // Grant the I/O side and FMU output path, but preserve the independent
  // hardware safety switch. The board must never bypass PX4IO safety merely
  // because an installation was selected in Stage 6.
  std::uint16_t arming = kArmingIoArmOk | kArmingFmuArmed;
  status = write_registers(kPageSetup, kSetupArming, &arming, 1U);
  if (status != jihad::hal::HalStatus::OK) {
    return status;
  }
  initialized_ = true;
  return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus Px4IoPwmOut::configure_channel(
    std::uint8_t channel, jihad::hal::PwmProtocol protocol) {
  if (channel >= kChannelCount) {
    return jihad::hal::HalStatus::INVALID_PARAM;
  }
  if (protocol != jihad::hal::PwmProtocol::PWM_400HZ &&
      protocol != jihad::hal::PwmProtocol::DISABLED) {
    return jihad::hal::HalStatus::NOT_SUPPORTED;
  }
  protocols_[channel] = protocol;
  return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Px4IoPwmOut::write_pulse_us(std::uint8_t channel, std::uint16_t pulse_us) {
  if (!initialized_) {
    return jihad::hal::HalStatus::NOT_INITIALIZED;
  }
  if (channel >= kChannelCount ||
      protocols_[channel] != jihad::hal::PwmProtocol::PWM_400HZ) {
    return jihad::hal::HalStatus::INVALID_PARAM;
  }
  pulses_[channel] =
      std::clamp(pulse_us, kMinimumPulseUs, kMaximumPulseUs);
  return write_registers(kPageDirectPwm, channel, &pulses_[channel], 1U);
}

jihad::hal::HalStatus Px4IoPwmOut::write_dshot(std::uint8_t,
                                               std::uint16_t, bool) {
  return jihad::hal::HalStatus::NOT_SUPPORTED;
}

} // namespace jihad::boards::mpilot_h753
