// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-NAVDATA160-001

#include "navdata160_driver.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace jihad::drivers::navdata160 {
namespace {

constexpr double kDegreesToRadians =
    3.141592653589793238462643383279502884 / 180.0;
constexpr double kDopScale = 0.05;

std::uint32_t read_u32_le(const std::uint8_t *bytes) noexcept {
  return static_cast<std::uint32_t>(bytes[0]) |
         (static_cast<std::uint32_t>(bytes[1]) << 8U) |
         (static_cast<std::uint32_t>(bytes[2]) << 16U) |
         (static_cast<std::uint32_t>(bytes[3]) << 24U);
}

float read_f32_le(const std::uint8_t *bytes) noexcept {
  const std::uint32_t bits = read_u32_le(bytes);
  float value = 0.0F;
  static_assert(sizeof(value) == sizeof(bits),
                "NavData160 requires IEEE-754 binary32");
  std::memcpy(&value, &bits, sizeof(value));
  return value;
}

std::uint8_t popcount_intersection(std::uint32_t visible,
                                   std::uint32_t used) noexcept {
  std::uint32_t intersection = visible & used;
  std::uint8_t count = 0U;
  while (intersection != 0U) {
    count = static_cast<std::uint8_t>(count + (intersection & 1U));
    intersection >>= 1U;
  }
  return count;
}

bool finite_and_in_range(double value, double minimum,
                         double maximum) noexcept {
  return std::isfinite(value) && value >= minimum && value <= maximum;
}

} // namespace

NavData160GpsDriver::NavData160GpsDriver(
    const NavData160Config &config) noexcept
    : config_(config) {}

std::uint16_t NavData160GpsDriver::crc16_ccitt(const std::uint8_t *bytes,
                                               std::size_t size) noexcept {
  if (bytes == nullptr && size != 0U) {
    return 0U;
  }
  std::uint16_t crc = 0U;
  for (std::size_t index = 0U; index < size; ++index) {
    crc ^= static_cast<std::uint16_t>(static_cast<std::uint16_t>(bytes[index])
                                      << 8U);
    for (std::uint8_t bit = 0U; bit < 8U; ++bit) {
      crc = (crc & 0x8000U) != 0U
                ? static_cast<std::uint16_t>((crc << 1U) ^ 0x1021U)
                : static_cast<std::uint16_t>(crc << 1U);
    }
  }
  return crc;
}

void NavData160GpsDriver::reset_parser() noexcept {
  parser_state_ = ParserState::Sync1;
  body_index_ = 0U;
}

jihad::hal::HalStatus NavData160GpsDriver::init() {
  initialized_ = false;
  reset_parser();
  latest_fix_ = jihad::hal::GpsFix{};
  if (config_.serial == nullptr || config_.drain_budget_bytes == 0U ||
      !std::isfinite(config_.nominal_rate_hz) ||
      config_.nominal_rate_hz <= 0.0) {
    return jihad::hal::HalStatus::INVALID_PARAM;
  }
  const auto status = config_.serial->open(config_.port, config_.serial_config);
  if (status != jihad::hal::HalStatus::OK) {
    ++counters_.serial_errors;
    return status;
  }
  latest_fix_.status = jihad::hal::HalStatus::TIMEOUT;
  initialized_ = true;
  return jihad::hal::HalStatus::OK;
}

void NavData160GpsDriver::consume_byte(std::uint8_t byte) noexcept {
  switch (parser_state_) {
  case ParserState::Sync1:
    if (byte == kSync1) {
      parser_state_ = ParserState::Sync2;
    }
    break;
  case ParserState::Sync2:
    if (byte == kSync2) {
      body_index_ = 0U;
      parser_state_ = ParserState::Body;
    } else {
      parser_state_ = byte == kSync1 ? ParserState::Sync2 : ParserState::Sync1;
    }
    break;
  case ParserState::Body:
    body_[body_index_] = byte;
    ++body_index_;
    if (body_index_ == body_.size()) {
      consume_complete_body();
      reset_parser();
    }
    break;
  }
}

void NavData160GpsDriver::consume_complete_body() noexcept {
  const std::uint16_t expected_crc =
      static_cast<std::uint16_t>(body_[kPayloadBytes]) |
      static_cast<std::uint16_t>(
          static_cast<std::uint16_t>(body_[kPayloadBytes + 1U]) << 8U);
  if (crc16_ccitt(body_.data(), kPayloadBytes) != expected_crc) {
    ++counters_.crc_errors;
    return;
  }

  const std::uint8_t state = body_[1U];
  const std::uint32_t visible_gps = read_u32_le(&body_[7U]);
  const std::uint32_t used_gps = read_u32_le(&body_[11U]);
  const std::uint32_t visible_glonass = read_u32_le(&body_[15U]);
  const std::uint32_t used_glonass = read_u32_le(&body_[19U]);
  const double latitude_deg = static_cast<double>(read_f32_le(&body_[47U]));
  const double longitude_deg = static_cast<double>(read_f32_le(&body_[55U]));
  const double altitude_m = static_cast<double>(read_f32_le(&body_[63U]));
  const double velocity_x = static_cast<double>(read_f32_le(&body_[71U]));
  const double velocity_y = static_cast<double>(read_f32_le(&body_[79U]));
  const double velocity_z = static_cast<double>(read_f32_le(&body_[87U]));

  if (!finite_and_in_range(latitude_deg, -90.0, 90.0) ||
      !finite_and_in_range(longitude_deg, -180.0, 180.0) ||
      !finite_and_in_range(altitude_m, -1000.0, 100000.0) ||
      !finite_and_in_range(velocity_x, -20000.0, 20000.0) ||
      !finite_and_in_range(velocity_y, -20000.0, 20000.0) ||
      !finite_and_in_range(velocity_z, -20000.0, 20000.0)) {
    ++counters_.invalid_payloads;
    return;
  }

  const double latitude_rad = latitude_deg * kDegreesToRadians;
  const double longitude_rad = longitude_deg * kDegreesToRadians;
  const double sin_latitude = std::sin(latitude_rad);
  const double cos_latitude = std::cos(latitude_rad);
  const double sin_longitude = std::sin(longitude_rad);
  const double cos_longitude = std::cos(longitude_rad);

  jihad::hal::GpsFix fix{};
  fix.lat_deg = latitude_deg;
  fix.lon_deg = longitude_deg;
  fix.alt_msl_m = altitude_m;
  fix.vel_ned_m_s[0] = (-sin_latitude * cos_longitude * velocity_x) -
                       (sin_latitude * sin_longitude * velocity_y) +
                       (cos_latitude * velocity_z);
  fix.vel_ned_m_s[1] =
      (-sin_longitude * velocity_x) + (cos_longitude * velocity_y);
  fix.vel_ned_m_s[2] = (-cos_latitude * cos_longitude * velocity_x) -
                       (cos_latitude * sin_longitude * velocity_y) -
                       (sin_latitude * velocity_z);
  fix.hdop = static_cast<double>(body_[145U]) * kDopScale;
  fix.vdop = static_cast<double>(body_[146U]) * kDopScale;
  const unsigned satellites =
      static_cast<unsigned>(popcount_intersection(visible_gps, used_gps)) +
      static_cast<unsigned>(
          popcount_intersection(visible_glonass, used_glonass));
  fix.sats_used =
      static_cast<std::uint8_t>(satellites > 255U ? 255U : satellites);
  fix.fix_type = state == 0U ? jihad::hal::GpsFixType::NONE
                             : jihad::hal::GpsFixType::FIX_3D;
  fix.timestamp_us = config_.timestamp_us == nullptr
                         ? 0U
                         : config_.timestamp_us(config_.timestamp_user);
  fix.status = jihad::hal::HalStatus::OK;
  latest_fix_ = fix;
  ++counters_.valid_frames;
}

std::uint16_t NavData160GpsDriver::pump_serial(std::uint16_t budget) noexcept {
  std::uint16_t drained = 0U;
  while (drained < budget && config_.serial->bytes_available() != 0U) {
    std::uint8_t buffer[64]{};
    const std::size_t capacity = std::min<std::size_t>(
        sizeof(buffer), static_cast<std::size_t>(budget - drained));
    std::size_t received = 0U;
    const auto status = config_.serial->read(buffer, capacity, &received);
    if (status != jihad::hal::HalStatus::OK) {
      ++counters_.serial_errors;
      break;
    }
    if (received == 0U || received > capacity) {
      if (received > capacity) {
        ++counters_.serial_errors;
      }
      break;
    }
    counters_.bytes_read += received;
    for (std::size_t index = 0U; index < received; ++index) {
      consume_byte(buffer[index]);
    }
    drained = static_cast<std::uint16_t>(drained + received);
  }
  return drained;
}

jihad::hal::GpsFix NavData160GpsDriver::read() {
  if (!initialized_) {
    return latest_fix_;
  }
  (void)pump_serial(config_.drain_budget_bytes);
  return latest_fix_;
}

} // namespace jihad::drivers::navdata160
