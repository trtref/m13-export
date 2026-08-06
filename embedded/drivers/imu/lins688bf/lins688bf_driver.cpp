// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/drivers/imu/lins688bf/lins688bf_driver.cpp
// @req SR-DRV-001 SR-DRV-002

#include "lins688bf_driver.hpp"

namespace jihad::drivers::lins688bf {

using jihad::hal::HalStatus;
using jihad::hal::ImuSample;

namespace {

constexpr std::size_t word_index(BurstWord word) noexcept {
  return static_cast<std::size_t>(word);
}

constexpr std::size_t axis_index(SensorAxis axis) noexcept {
  return static_cast<std::size_t>(axis);
}

void pack_word(std::uint16_t word, std::uint8_t *bytes) noexcept {
  // ISpi's 16-bit contract stores the controller word in little-endian byte
  // order inside the caller buffer. The controller itself remains MSB-first.
  bytes[0] = static_cast<std::uint8_t>(word & 0x00FFU);
  bytes[1] = static_cast<std::uint8_t>((word >> 8U) & 0x00FFU);
}

std::uint16_t unpack_word(const std::uint8_t *bytes) noexcept {
  return static_cast<std::uint16_t>(
      static_cast<std::uint16_t>(bytes[0]) |
      static_cast<std::uint16_t>(static_cast<std::uint16_t>(bytes[1]) << 8U));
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

Lins688bfDriver::Lins688bfDriver(const Lins688bfConfig &config) noexcept
    : config_{config} {}

void Lins688bfDriver::apply_axis_map(
    const AxisMap &map, const std::array<double, 3U> &sensor,
    std::array<double, 3U> &body) noexcept {
  for (std::size_t body_axis = 0U; body_axis < body.size(); ++body_axis) {
    const std::size_t source_axis =
        axis_index(map.source_for_body[body_axis]);
    body[body_axis] =
        static_cast<double>(map.sign[body_axis]) * sensor[source_axis];
  }
}

HalStatus Lins688bfDriver::transfer_word(std::uint16_t tx_word,
                                         std::uint16_t *rx_word) noexcept {
  if (config_.spi == nullptr || config_.delay_us == nullptr ||
      rx_word == nullptr) {
    return HalStatus::INVALID_PARAM;
  }

  std::uint8_t tx[sizeof(std::uint16_t)]{};
  std::uint8_t rx[sizeof(std::uint16_t)]{};
  pack_word(tx_word, tx);

  HalStatus status = config_.spi->assert_cs();
  if (status == HalStatus::OK) {
    status = config_.spi->transfer(tx, rx, sizeof(tx));
  }
  const HalStatus release_status = config_.spi->release_cs();
  config_.delay_us(kRegisterStallUs, config_.delay_user);

  if (status != HalStatus::OK) {
    return status;
  }
  if (release_status != HalStatus::OK) {
    return release_status;
  }
  *rx_word = unpack_word(rx);
  return HalStatus::OK;
}

HalStatus Lins688bfDriver::read_register(std::uint16_t address,
                                         std::uint16_t *value) noexcept {
  if (value == nullptr || address > 0x7FU) {
    return HalStatus::INVALID_PARAM;
  }

  const std::uint16_t request =
      static_cast<std::uint16_t>((address & 0x007FU) << 8U);
  std::uint16_t discarded = 0U;
  HalStatus status = transfer_word(request, &discarded);
  if (status != HalStatus::OK) {
    return status;
  }
  return transfer_word(0U, value);
}

HalStatus Lins688bfDriver::read_burst(
    std::array<std::uint16_t, kBurstWordCount> *words) noexcept {
  if (config_.spi == nullptr || config_.delay_us == nullptr ||
      words == nullptr) {
    return HalStatus::INVALID_PARAM;
  }

  std::uint8_t tx[kBurstByteCount]{};
  std::uint8_t rx[kBurstByteCount]{};
  pack_word(kBurstCommand, tx);

  HalStatus status = config_.spi->assert_cs();
  if (status == HalStatus::OK) {
    status = config_.spi->transfer(tx, rx, sizeof(tx));
  }
  const HalStatus release_status = config_.spi->release_cs();
  config_.delay_us(kRegisterStallUs, config_.delay_user);

  if (status != HalStatus::OK) {
    return status;
  }
  if (release_status != HalStatus::OK) {
    return release_status;
  }

  for (std::size_t index = 0U; index < words->size(); ++index) {
    (*words)[index] = unpack_word(&rx[index * sizeof(std::uint16_t)]);
  }
  return HalStatus::OK;
}

HalStatus Lins688bfDriver::probe() noexcept {
  for (std::uint8_t attempt = 0U; attempt < kProbeAttempts; ++attempt) {
    ++counters_.probes;
    std::uint16_t observed = 0U;
    const HalStatus status = read_register(kRegisterProdId, &observed);
    if (status != HalStatus::OK) {
      return status;
    }
    product_id_ = observed;
    if (observed == kExpectedProdId) {
      return HalStatus::OK;
    }
    if (attempt + 1U < kProbeAttempts) {
      config_.delay_us(kProbeRetryDelayUs, config_.delay_user);
    }
  }
  ++counters_.bad_product_id;
  return HalStatus::DEVICE_ABSENT;
}

HalStatus Lins688bfDriver::init() {
  if (initialised_) {
    return HalStatus::OK;
  }
  if (config_.spi == nullptr || config_.delay_us == nullptr ||
      !config_.sensor_to_body.is_valid()) {
    return HalStatus::INVALID_PARAM;
  }
  if (!config_.spi->is_open()) {
    return HalStatus::NOT_INITIALIZED;
  }

  config_.delay_us(kPowerSettleUs, config_.delay_user);
  const HalStatus probe_status = probe();
  if (probe_status != HalStatus::OK) {
    return probe_status;
  }

  std::uint16_t diag = 0U;
  const HalStatus diag_status = read_register(kRegisterDiagStat, &diag);
  if (diag_status != HalStatus::OK) {
    return diag_status;
  }
  if (diag != 0U) {
    ++counters_.diagnostic_faults;
    return HalStatus::BUS_ERROR;
  }

  has_data_counter_ = false;
  last_data_counter_ = 0U;
  sample_count_ = 0U;
  latest_ = ImuSample{};
  initialised_ = true;
  return HalStatus::OK;
}

ImuSample Lins688bfDriver::read() {
  if (!initialised_) {
    ImuSample sample{};
    sample.status = HalStatus::NOT_INITIALIZED;
    return sample;
  }

  std::array<std::uint16_t, kBurstWordCount> words{};
  const HalStatus transfer_status = read_burst(&words);
  if (transfer_status != HalStatus::OK) {
    ++counters_.reads_failed;
    ImuSample sample = latest_;
    sample.status = transfer_status;
    return sample;
  }

  const std::uint16_t expected_checksum = burst_checksum(words);
  if (words[word_index(BurstWord::Checksum)] != expected_checksum) {
    ++counters_.reads_failed;
    ++counters_.checksum_failures;
    ImuSample sample = latest_;
    sample.status = HalStatus::CRC_ERROR;
    return sample;
  }

  const std::uint16_t diag = words[word_index(BurstWord::DiagStat)];
  if (diag != 0U) {
    ++counters_.reads_failed;
    ++counters_.diagnostic_faults;
    ImuSample sample = latest_;
    sample.status = HalStatus::BUS_ERROR;
    return sample;
  }

  const std::uint16_t data_counter = words[word_index(BurstWord::DataCounter)];
  if (has_data_counter_ && data_counter == last_data_counter_) {
    ++counters_.repeated_samples;
    return latest_;
  }

  ImuSample sample{};
  const double gyro_scale = kGyroDegreesPerSecondPerLsb * kDegreesToRadians;
  const double accel_scale = kAccelMilliGPerLsb * 0.001 * kStandardGravityMps2;

  std::array<double, 3U> sensor_gyro{};
  std::array<double, 3U> sensor_accel{};
  sensor_gyro[0] =
      static_cast<double>(signed_word(words[word_index(BurstWord::GyroX)])) *
      gyro_scale;
  sensor_gyro[1] =
      static_cast<double>(signed_word(words[word_index(BurstWord::GyroY)])) *
      gyro_scale;
  sensor_gyro[2] =
      static_cast<double>(signed_word(words[word_index(BurstWord::GyroZ)])) *
      gyro_scale;
  sensor_accel[0] =
      static_cast<double>(signed_word(words[word_index(BurstWord::AccelX)])) *
      accel_scale;
  sensor_accel[1] =
      static_cast<double>(signed_word(words[word_index(BurstWord::AccelY)])) *
      accel_scale;
  sensor_accel[2] =
      static_cast<double>(signed_word(words[word_index(BurstWord::AccelZ)])) *
      accel_scale;
  apply_axis_map(config_.sensor_to_body, sensor_gyro, sample.gyro_rad_s);
  apply_axis_map(config_.sensor_to_body, sensor_accel, sample.accel_m_s2);
  sample.temperature_c = static_cast<double>(signed_word(
                             words[word_index(BurstWord::Temperature)])) *
                         kTemperatureCPerLsb;
  sample.timestamp_us = 0U;
  sample.sample_count = jihad::hal::next_sample_count(sample_count_);
  sample.status = HalStatus::OK;

  has_data_counter_ = true;
  last_data_counter_ = data_counter;
  latest_ = sample;
  ++counters_.reads_ok;
  return sample;
}

} // namespace jihad::drivers::lins688bf
