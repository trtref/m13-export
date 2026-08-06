// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-001 SR-DRV-002 SR-HAL-001 SR-BRD-MPILOT-H753-001

#include "iim42652_driver.hpp"

#include <limits>

namespace jihad::drivers::iim42652 {

using jihad::hal::HalStatus;
using jihad::hal::ImuSample;

namespace {

[[nodiscard]] HalStatus transfer_read(jihad::hal::ISpi &bus,
                                      const std::uint8_t *tx,
                                      std::uint8_t *rx,
                                      std::size_t length) noexcept {
  const HalStatus assert_status = bus.assert_cs();
  if (assert_status != HalStatus::OK) {
    return assert_status;
  }

  const HalStatus transfer_status = bus.transfer(tx, rx, length);
  const HalStatus release_status = bus.release_cs();
  return transfer_status != HalStatus::OK ? transfer_status : release_status;
}

[[nodiscard]] HalStatus transfer_write(jihad::hal::ISpi &bus,
                                       const std::uint8_t *tx,
                                       std::size_t length) noexcept {
  const HalStatus assert_status = bus.assert_cs();
  if (assert_status != HalStatus::OK) {
    return assert_status;
  }

  const HalStatus transfer_status = bus.transfer(tx, nullptr, length);
  const HalStatus release_status = bus.release_cs();
  return transfer_status != HalStatus::OK ? transfer_status : release_status;
}

[[nodiscard]] constexpr std::size_t axis_index(SensorAxis axis) noexcept {
  return static_cast<std::size_t>(axis);
}

} // namespace

bool AxisMap::is_valid() const noexcept {
  std::array<bool, 3U> seen{false, false, false};
  for (std::size_t body_axis = 0U; body_axis < source_for_body.size();
       ++body_axis) {
    const std::size_t source_axis = axis_index(source_for_body[body_axis]);
    if (source_axis >= seen.size() || seen[source_axis]) {
      return false;
    }
    if (sign[body_axis] != -1 && sign[body_axis] != 1) {
      return false;
    }
    seen[source_axis] = true;
  }
  return seen[0U] && seen[1U] && seen[2U];
}

Iim42652Driver::Iim42652Driver(const Iim42652Config &config) noexcept
    : config_{config} {}

const char *Iim42652Driver::name() const { return "iim42652"; }

HalStatus Iim42652Driver::read_register(Register reg,
                                        std::uint8_t &value) noexcept {
  if (config_.spi == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }
  const std::uint8_t tx[2U]{
      static_cast<std::uint8_t>(register_address(reg) | kReadMask), 0U};
  std::uint8_t rx[2U]{0U, 0U};
  const HalStatus status =
      transfer_read(*config_.spi, tx, rx, sizeof(tx));
  if (status != HalStatus::OK) {
    ++counters_.bus_errors;
    return status;
  }
  value = rx[1U];
  return HalStatus::OK;
}

HalStatus Iim42652Driver::write_register(Register reg,
                                         std::uint8_t value) noexcept {
  if (config_.spi == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }
  const std::uint8_t tx[2U]{register_address(reg), value};
  const HalStatus status = transfer_write(*config_.spi, tx, sizeof(tx));
  if (status != HalStatus::OK) {
    ++counters_.bus_errors;
  }
  return status;
}

HalStatus Iim42652Driver::update_register(Register reg,
                                          std::uint8_t set_bits,
                                          std::uint8_t clear_bits) noexcept {
  std::uint8_t original{0U};
  HalStatus status = read_register(reg, original);
  if (status != HalStatus::OK) {
    return status;
  }
  const std::uint8_t updated = static_cast<std::uint8_t>(
      (original & static_cast<std::uint8_t>(~clear_bits)) | set_bits);
  if (updated == original) {
    return HalStatus::OK;
  }
  return write_register(reg, updated);
}

HalStatus Iim42652Driver::verify_register(Register reg,
                                          std::uint8_t set_bits,
                                          std::uint8_t clear_bits) noexcept {
  std::uint8_t value{0U};
  const HalStatus status = read_register(reg, value);
  if (status != HalStatus::OK) {
    return status;
  }
  if ((value & set_bits) != set_bits || (value & clear_bits) != 0U) {
    return HalStatus::BUS_ERROR;
  }
  return HalStatus::OK;
}

HalStatus Iim42652Driver::select_bank_zero() noexcept {
  return write_register(Register::RegisterBankSelect, 0U);
}

HalStatus Iim42652Driver::probe() noexcept {
  if (config_.spi == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }

  HalStatus status = select_bank_zero();
  if (status != HalStatus::OK) {
    return status;
  }
  for (std::uint8_t attempt = 0U; attempt < 3U; ++attempt) {
    std::uint8_t who_am_i{0U};
    status = read_register(Register::WhoAmI, who_am_i);
    if (status != HalStatus::OK) {
      return status;
    }
    if (who_am_i == kExpectedWhoAmI) {
      return HalStatus::OK;
    }
  }
  ++counters_.bad_whoami;
  return HalStatus::DEVICE_ABSENT;
}

HalStatus Iim42652Driver::reset() noexcept {
  if (config_.spi == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }
  if (config_.delay_us == nullptr) {
    return HalStatus::INVALID_PARAM;
  }
  constexpr std::uint32_t kMicrosecondsPerMillisecond = 1'000U;
  if (config_.reset_timeout_ms == 0U ||
      config_.reset_timeout_ms >
          std::numeric_limits<std::uint32_t>::max() /
              kMicrosecondsPerMillisecond) {
    return HalStatus::INVALID_PARAM;
  }

  ++counters_.reset_attempts;
  HalStatus status =
      write_register(Register::DeviceConfig, kDeviceConfigSoftReset);
  if (status != HalStatus::OK) {
    return status;
  }
  config_.delay_us(kSoftResetSettleUs, config_.delay_user);

  const std::uint32_t timeout_us =
      config_.reset_timeout_ms * kMicrosecondsPerMillisecond;
  std::uint32_t elapsed_us = kSoftResetSettleUs;
  while (elapsed_us <= timeout_us) {
    status = select_bank_zero();
    if (status != HalStatus::OK) {
      return status;
    }

    std::uint8_t who_am_i{0U};
    std::uint8_t device_config{0U};
    std::uint8_t int_status{0U};
    status = read_register(Register::WhoAmI, who_am_i);
    if (status != HalStatus::OK) {
      return status;
    }
    status = read_register(Register::DeviceConfig, device_config);
    if (status != HalStatus::OK) {
      return status;
    }
    status = read_register(Register::IntStatus, int_status);
    if (status != HalStatus::OK) {
      return status;
    }
    if (who_am_i == kExpectedWhoAmI && device_config == 0U &&
        (int_status & kIntStatusResetDone) != 0U) {
      return HalStatus::OK;
    }
    if (elapsed_us >= timeout_us) {
      break;
    }
    const std::uint32_t remaining_us = timeout_us - elapsed_us;
    const std::uint32_t wait_us =
        remaining_us < kResetPollIntervalUs ? remaining_us
                                            : kResetPollIntervalUs;
    config_.delay_us(wait_us, config_.delay_user);
    elapsed_us += wait_us;
  }

  ++counters_.reset_timeouts;
  return HalStatus::TIMEOUT;
}

HalStatus Iim42652Driver::configure() noexcept {
  if (config_.spi == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }
  if (config_.delay_us == nullptr) {
    return HalStatus::INVALID_PARAM;
  }

  HalStatus status = select_bank_zero();
  if (status != HalStatus::OK) {
    return status;
  }
  status =
      write_register(Register::PwrMgmt0, kPwrMgmtGyroAccelLowNoise);
  if (status != HalStatus::OK) {
    return status;
  }
  config_.delay_us(kGyroStartupUs, config_.delay_user);

  const std::uint8_t odr_bits = odr_register_bits(config_.odr);
  status = update_register(
      Register::GyroConfig0,
      static_cast<std::uint8_t>(kGyroFullScale2000Dps | odr_bits),
      static_cast<std::uint8_t>(
          kFullScaleFieldMask |
          (kOdrFieldMask & static_cast<std::uint8_t>(~odr_bits))));
  if (status != HalStatus::OK) {
    return status;
  }
  status = update_register(
      Register::AccelConfig0,
      static_cast<std::uint8_t>(kAccelFullScale16G | odr_bits),
      static_cast<std::uint8_t>(
          kFullScaleFieldMask |
          (kOdrFieldMask & static_cast<std::uint8_t>(~odr_bits))));
  if (status != HalStatus::OK) {
    return status;
  }

  // Match the PX4 IIM-42652 direct/FIFO foundation: first-order UI filters
  // and UI-filter bandwidth ODR/2. Bank-1/2 anti-alias values remain at
  // silicon defaults because this pull driver does not consume FIFO data.
  status =
      update_register(Register::GyroConfig1, 0U, kGyroUiFilterOrderMask);
  if (status != HalStatus::OK) {
    return status;
  }
  status = update_register(Register::GyroAccelConfig0, 0U,
                           kGyroAccelFilterBandwidthMask);
  if (status != HalStatus::OK) {
    return status;
  }
  status =
      update_register(Register::AccelConfig1, 0U, kAccelUiFilterOrderMask);
  if (status != HalStatus::OK) {
    return status;
  }

  status = verify_register(Register::PwrMgmt0,
                           kPwrMgmtGyroAccelLowNoise, 0U);
  if (status == HalStatus::OK) {
    status = verify_register(
        Register::GyroConfig0, odr_bits,
        static_cast<std::uint8_t>(
            kFullScaleFieldMask |
            (kOdrFieldMask & static_cast<std::uint8_t>(~odr_bits))));
  }
  if (status == HalStatus::OK) {
    status = verify_register(
        Register::AccelConfig0, odr_bits,
        static_cast<std::uint8_t>(
            kFullScaleFieldMask |
            (kOdrFieldMask & static_cast<std::uint8_t>(~odr_bits))));
  }
  if (status == HalStatus::OK) {
    status = verify_register(Register::GyroConfig1, 0U,
                             kGyroUiFilterOrderMask);
  }
  if (status == HalStatus::OK) {
    status = verify_register(Register::GyroAccelConfig0, 0U,
                             kGyroAccelFilterBandwidthMask);
  }
  if (status == HalStatus::OK) {
    status = verify_register(Register::AccelConfig1, 0U,
                             kAccelUiFilterOrderMask);
  }
  if (status != HalStatus::OK) {
    ++counters_.configuration_failures;
  }
  return status;
}

HalStatus Iim42652Driver::init() {
  if (initialised_) {
    return HalStatus::OK;
  }
  if (config_.spi == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }
  if (config_.delay_us == nullptr ||
      !config_.sensor_to_body.is_valid() ||
      config_.reset_timeout_ms == 0U ||
      config_.reset_timeout_ms >
          std::numeric_limits<std::uint32_t>::max() / 1'000U ||
      odr_hz(config_.odr) <= 0.0) {
    return HalStatus::INVALID_PARAM;
  }

  counters_ = Iim42652Counters{};
  HalStatus status = probe();
  if (status != HalStatus::OK) {
    return status;
  }
  status = reset();
  if (status != HalStatus::OK) {
    return status;
  }
  status = configure();
  if (status != HalStatus::OK) {
    return status;
  }

  sample_count_ = 0U;
  initialised_ = true;
  return HalStatus::OK;
}

HalStatus Iim42652Driver::read_sample_window(
    std::array<std::uint8_t, kSampleWindowBytes + 1U> &rx) noexcept {
  if (config_.spi == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }
  std::array<std::uint8_t, kSampleWindowBytes + 1U> tx{};
  tx[0U] =
      static_cast<std::uint8_t>(register_address(Register::TempData1) |
                                kReadMask);
  const HalStatus status =
      transfer_read(*config_.spi, tx.data(), rx.data(), tx.size());
  if (status != HalStatus::OK) {
    ++counters_.bus_errors;
  }
  return status;
}

std::int16_t Iim42652Driver::decode_be16(std::uint8_t high,
                                        std::uint8_t low) noexcept {
  const std::uint16_t combined =
      static_cast<std::uint16_t>(
          (static_cast<std::uint16_t>(high) << 8U) |
          static_cast<std::uint16_t>(low));
  if (combined <=
      static_cast<std::uint16_t>(
          std::numeric_limits<std::int16_t>::max())) {
    return static_cast<std::int16_t>(combined);
  }
  const std::int32_t signed_value =
      static_cast<std::int32_t>(combined) - 65'536;
  return static_cast<std::int16_t>(signed_value);
}

void Iim42652Driver::apply_axis_map(
    const AxisMap &map, const std::array<double, 3U> &sensor,
    std::array<double, 3U> &body) noexcept {
  for (std::size_t body_axis = 0U; body_axis < body.size(); ++body_axis) {
    const std::size_t source_axis =
        axis_index(map.source_for_body[body_axis]);
    body[body_axis] =
        sensor[source_axis] * static_cast<double>(map.sign[body_axis]);
  }
}

ImuSample Iim42652Driver::read() {
  ImuSample sample{};
  if (!initialised_ || config_.spi == nullptr) {
    sample.status = HalStatus::NOT_INITIALIZED;
    return sample;
  }

  std::array<std::uint8_t, kSampleWindowBytes + 1U> rx{};
  const HalStatus status = read_sample_window(rx);
  if (status != HalStatus::OK) {
    ++counters_.reads_failed;
    sample.status = status;
    return sample;
  }

  const std::int16_t raw_temp = decode_be16(rx[1U], rx[2U]);
  const std::array<std::int16_t, 3U> raw_accel{
      decode_be16(rx[3U], rx[4U]), decode_be16(rx[5U], rx[6U]),
      decode_be16(rx[7U], rx[8U])};
  const std::array<std::int16_t, 3U> raw_gyro{
      decode_be16(rx[9U], rx[10U]), decode_be16(rx[11U], rx[12U]),
      decode_be16(rx[13U], rx[14U])};

  // Per the IIM-42652 data contract, -32768 is the invalid sentinel for
  // temperature. It remains a legitimate negative full-scale accel/gyro
  // value and must not be discarded.
  if (raw_temp == std::numeric_limits<std::int16_t>::min()) {
    ++counters_.invalid_samples;
    ++counters_.reads_failed;
    sample.status = HalStatus::BUS_ERROR;
    return sample;
  }

  std::array<double, 3U> sensor_accel{};
  std::array<double, 3U> sensor_gyro{};
  for (std::size_t axis = 0U; axis < sensor_accel.size(); ++axis) {
    sensor_accel[axis] =
        static_cast<double>(raw_accel[axis]) * kAccelLsbToG *
        kStandardGravityMps2;
    sensor_gyro[axis] =
        static_cast<double>(raw_gyro[axis]) * kGyroLsbToDps *
        kDegreesToRadians;
  }

  apply_axis_map(config_.sensor_to_body, sensor_accel,
                 sample.accel_m_s2);
  apply_axis_map(config_.sensor_to_body, sensor_gyro,
                 sample.gyro_rad_s);
  sample.temperature_c =
      static_cast<double>(raw_temp) / kTemperatureSensitivityLsbPerC +
      kTemperatureOffsetC;
  sample.timestamp_us = 0U;
  sample.sample_count = jihad::hal::next_sample_count(sample_count_);
  sample.status = HalStatus::OK;
  ++counters_.reads_ok;
  return sample;
}

} // namespace jihad::drivers::iim42652
