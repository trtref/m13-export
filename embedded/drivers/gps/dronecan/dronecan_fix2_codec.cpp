// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-DRONECAN-GPS-001

#include "dronecan_fix2_codec.hpp"

#include <cmath>
#include <cstring>

namespace jihad::drivers::dronecan_gps {
namespace {

constexpr std::uint16_t kCrcPolynomial = 0x1021U;
constexpr std::uint16_t kCrcInitial = 0xFFFFU;
constexpr double kCoordinateScale = 1.0e-8;
constexpr double kMillimetresToMetres = 1.0e-3;

std::uint16_t crc_add(std::uint16_t crc, std::uint8_t byte) noexcept {
  crc ^= static_cast<std::uint16_t>(
      static_cast<std::uint16_t>(byte) << 8U);
  for (std::uint8_t bit = 0U; bit < 8U; ++bit) {
    crc = (crc & 0x8000U) != 0U
              ? static_cast<std::uint16_t>((crc << 1U) ^ kCrcPolynomial)
              : static_cast<std::uint16_t>(crc << 1U);
  }
  return crc;
}

class BitReader final {
public:
  BitReader(const std::uint8_t *bytes, std::size_t size) noexcept
      : bytes_(bytes), bit_count_(size * 8U) {}

  [[nodiscard]] bool read_unsigned(std::uint8_t width,
                                   std::uint64_t *value) noexcept {
    if (value == nullptr || width == 0U || width > 64U ||
        bit_position_ + width > bit_count_) {
      failed_ = true;
      return false;
    }
    std::array<std::uint8_t, 9U> packed{};
    for (std::uint8_t index = 0U; index < width; ++index) {
      const std::size_t source_bit = bit_position_ + index;
      const std::uint8_t bit = static_cast<std::uint8_t>(
          (bytes_[source_bit >> 3U] >>
           (7U - static_cast<unsigned>(source_bit & 7U))) &
          1U);
      packed[index >> 3U] |= static_cast<std::uint8_t>(
          bit << (7U - static_cast<unsigned>(index & 7U)));
    }
    if ((width & 7U) != 0U) {
      packed[width >> 3U] = static_cast<std::uint8_t>(
          packed[width >> 3U] >> (8U - (width & 7U)));
    }
    std::uint64_t result = 0U;
    const std::uint8_t byte_count =
        static_cast<std::uint8_t>((width + 7U) / 8U);
    for (std::uint8_t index = 0U; index < byte_count; ++index) {
      result |= static_cast<std::uint64_t>(packed[index])
                << (8U * index);
    }
    bit_position_ += width;
    *value = result;
    return true;
  }

  [[nodiscard]] bool read_signed(std::uint8_t width,
                                 std::int64_t *value) noexcept {
    std::uint64_t raw = 0U;
    if (value == nullptr || !read_unsigned(width, &raw)) {
      return false;
    }
    if (width < 64U &&
        (raw & (static_cast<std::uint64_t>(1U) << (width - 1U))) != 0U) {
      raw |= ~(static_cast<std::uint64_t>(
                   (static_cast<std::uint64_t>(1U) << width) - 1U));
    }
    std::memcpy(value, &raw, sizeof(raw));
    return true;
  }

  [[nodiscard]] bool skip(std::size_t width) noexcept {
    if (bit_position_ + width > bit_count_) {
      failed_ = true;
      return false;
    }
    bit_position_ += width;
    return true;
  }

  bool failed() const noexcept { return failed_; }

private:
  const std::uint8_t *bytes_{nullptr};
  std::size_t bit_count_{0U};
  std::size_t bit_position_{0U};
  bool failed_{false};
};

float half_to_float(std::uint16_t half) noexcept {
  const std::uint32_t sign =
      static_cast<std::uint32_t>(half & 0x8000U) << 16U;
  std::uint32_t exponent =
      (static_cast<std::uint32_t>(half) >> 10U) & 0x1FU;
  std::uint32_t mantissa = static_cast<std::uint32_t>(half) & 0x03FFU;
  std::uint32_t bits = 0U;
  if (exponent == 0U) {
    if (mantissa == 0U) {
      bits = sign;
    } else {
      exponent = 113U;
      while ((mantissa & 0x0400U) == 0U) {
        mantissa <<= 1U;
        --exponent;
      }
      mantissa &= 0x03FFU;
      bits = sign | (exponent << 23U) | (mantissa << 13U);
    }
  } else if (exponent == 0x1FU) {
    bits = sign | 0x7F800000U | (mantissa << 13U);
  } else {
    bits = sign | ((exponent + 112U) << 23U) | (mantissa << 13U);
  }
  float value = 0.0F;
  std::memcpy(&value, &bits, sizeof(value));
  return value;
}

hal::GpsFixType fix_type_from_status(std::uint8_t status) noexcept {
  if (status == 2U) {
    return hal::GpsFixType::FIX_2D;
  }
  if (status == 3U) {
    return hal::GpsFixType::FIX_3D;
  }
  return hal::GpsFixType::NONE;
}

} // namespace

Fix2Codec::Fix2Codec(std::uint8_t expected_source_node_id,
                     std::uint64_t transfer_timeout_us) noexcept
    : transfer_timeout_us_(transfer_timeout_us),
      expected_source_node_id_(expected_source_node_id) {}

void Fix2Codec::reset() noexcept {
  contexts_ = {};
  counters_ = {};
}

std::uint16_t Fix2Codec::signature_seed_crc() noexcept {
  std::uint16_t crc = kCrcInitial;
  for (std::uint8_t index = 0U; index < 8U; ++index) {
    const auto signature_byte = static_cast<std::uint8_t>(
        kFix2DataTypeSignature >> (8U * index));
    crc = crc_add(crc, signature_byte);
  }
  return crc;
}

std::uint16_t Fix2Codec::transfer_crc(const std::uint8_t *payload,
                                      std::size_t size) noexcept {
  std::uint16_t crc = signature_seed_crc();
  if (payload == nullptr && size != 0U) {
    return 0U;
  }
  for (std::size_t index = 0U; index < size; ++index) {
    crc = crc_add(crc, payload[index]);
  }
  return crc;
}

void Fix2Codec::clear_context(TransferContext *context) noexcept {
  if (context == nullptr) {
    return;
  }
  context->last_frame_us = 0U;
  context->length = 0U;
  context->wire_crc = 0U;
  context->transfer_id = 0U;
  context->next_toggle = 0U;
  context->active = false;
}

Fix2Codec::TransferContext *
Fix2Codec::find_context(std::uint8_t source_node_id) noexcept {
  for (auto &context : contexts_) {
    if (context.source_node_id == source_node_id) {
      return &context;
    }
  }
  return nullptr;
}

Fix2Codec::TransferContext *
Fix2Codec::allocate_context(std::uint8_t source_node_id) noexcept {
  if (auto *existing = find_context(source_node_id); existing != nullptr) {
    return existing;
  }
  for (auto &context : contexts_) {
    if (context.source_node_id == 0U) {
      context.source_node_id = source_node_id;
      return &context;
    }
  }
  ++counters_.context_exhausted;
  return nullptr;
}

void Fix2Codec::expire_contexts(std::uint64_t now_us) noexcept {
  for (auto &context : contexts_) {
    if (context.active && now_us >= context.last_frame_us &&
        (now_us - context.last_frame_us) > transfer_timeout_us_) {
      clear_context(&context);
      ++counters_.transfer_timeouts;
    }
  }
}

bool Fix2Codec::decode_payload(const std::uint8_t *payload, std::size_t size,
                               std::uint8_t source_node_id,
                               DecodedFix2 *decoded) noexcept {
  if (payload == nullptr || decoded == nullptr) {
    return false;
  }

  BitReader reader{payload, size};
  std::uint64_t discarded = 0U;
  std::uint64_t gnss_timestamp_us = 0U;
  std::int64_t longitude_1e8 = 0;
  std::int64_t latitude_1e8 = 0;
  std::int64_t height_ellipsoid_mm = 0;
  std::int64_t height_msl_mm = 0;
  if (!reader.read_unsigned(56U, &discarded) ||
      !reader.read_unsigned(56U, &gnss_timestamp_us) ||
      !reader.read_unsigned(3U, &discarded) || !reader.skip(13U) ||
      !reader.read_unsigned(8U, &discarded) ||
      !reader.read_signed(37U, &longitude_1e8) ||
      !reader.read_signed(37U, &latitude_1e8) ||
      !reader.read_signed(27U, &height_ellipsoid_mm) ||
      !reader.read_signed(27U, &height_msl_mm)) {
    return false;
  }
  (void)height_ellipsoid_mm;

  std::array<double, 3U> velocity{};
  for (std::size_t index = 0U; index < velocity.size(); ++index) {
    std::uint64_t raw = 0U;
    if (!reader.read_unsigned(32U, &raw)) {
      return false;
    }
    const std::uint32_t bits = static_cast<std::uint32_t>(raw);
    float value = 0.0F;
    std::memcpy(&value, &bits, sizeof(value));
    velocity[index] = static_cast<double>(value);
  }

  std::uint64_t satellites = 0U;
  std::uint64_t status = 0U;
  std::uint64_t covariance_length = 0U;
  std::uint64_t pdop_bits = 0U;
  if (!reader.read_unsigned(6U, &satellites) ||
      !reader.read_unsigned(2U, &status) ||
      !reader.read_unsigned(4U, &discarded) ||
      !reader.read_unsigned(6U, &discarded) ||
      !reader.read_unsigned(6U, &covariance_length) ||
      !reader.skip(static_cast<std::size_t>(covariance_length) * 16U) ||
      !reader.read_unsigned(16U, &pdop_bits) || reader.failed()) {
    return false;
  }

  const double latitude = static_cast<double>(latitude_1e8) * kCoordinateScale;
  const double longitude =
      static_cast<double>(longitude_1e8) * kCoordinateScale;
  const double altitude =
      static_cast<double>(height_msl_mm) * kMillimetresToMetres;
  const float pdop = half_to_float(static_cast<std::uint16_t>(pdop_bits));
  if (!std::isfinite(latitude) || !std::isfinite(longitude) ||
      !std::isfinite(altitude) || latitude < -90.0 || latitude > 90.0 ||
      longitude < -180.0 || longitude > 180.0 || !std::isfinite(pdop) ||
      pdop < 0.0F || !std::isfinite(velocity[0]) ||
      !std::isfinite(velocity[1]) || !std::isfinite(velocity[2])) {
    return false;
  }

  DecodedFix2 result{};
  result.fix.lat_deg = latitude;
  result.fix.lon_deg = longitude;
  result.fix.alt_msl_m = altitude;
  result.fix.vel_ned_m_s = velocity;
  result.fix.hdop = static_cast<double>(pdop);
  result.fix.vdop = static_cast<double>(pdop);
  result.fix.sats_used = static_cast<std::uint8_t>(satellites);
  result.fix.fix_type =
      fix_type_from_status(static_cast<std::uint8_t>(status));
  result.fix.status = hal::HalStatus::OK;
  result.gnss_timestamp_us = gnss_timestamp_us;
  result.pdop = pdop;
  result.source_node_id = source_node_id;
  *decoded = result;
  return true;
}

bool Fix2Codec::feed(const hal::CanFrame &frame, std::uint64_t now_us,
                     DecodedFix2 *decoded) noexcept {
  ++counters_.frames_seen;
  expire_contexts(now_us);

  if (!frame.extended || frame.remote || frame.dlc == 0U || frame.dlc > 8U) {
    ++counters_.ignored_frames;
    return false;
  }
  const auto data_type_id =
      static_cast<std::uint16_t>((frame.id >> 8U) & 0xFFFFU);
  const bool service_not_message = ((frame.id >> 7U) & 1U) != 0U;
  if (service_not_message || data_type_id != kFix2DataTypeId) {
    ++counters_.ignored_frames;
    return false;
  }

  const auto source_node_id = static_cast<std::uint8_t>(frame.id & 0x7FU);
  if (source_node_id == 0U ||
      (expected_source_node_id_ != 0U &&
       source_node_id != expected_source_node_id_)) {
    ++counters_.foreign_node_frames;
    return false;
  }

  const std::uint8_t tail = frame.data[frame.dlc - 1U];
  const bool start_of_transfer = (tail & 0x80U) != 0U;
  const bool end_of_transfer = (tail & 0x40U) != 0U;
  const std::uint8_t toggle = static_cast<std::uint8_t>((tail >> 5U) & 1U);
  const std::uint8_t transfer_id = static_cast<std::uint8_t>(tail & 0x1FU);
  const std::size_t payload_size = static_cast<std::size_t>(frame.dlc - 1U);

  if (start_of_transfer && end_of_transfer) {
    if (toggle != 0U ||
        !decode_payload(frame.data.data(), payload_size, source_node_id,
                        decoded)) {
      ++counters_.malformed_frames;
      return false;
    }
    ++counters_.completed_transfers;
    return true;
  }

  TransferContext *context = allocate_context(source_node_id);
  if (context == nullptr) {
    return false;
  }

  if (start_of_transfer) {
    clear_context(context);
    if (toggle != 0U || payload_size < 2U) {
      ++counters_.malformed_frames;
      return false;
    }
    context->wire_crc = static_cast<std::uint16_t>(
        static_cast<std::uint16_t>(frame.data[0]) |
        (static_cast<std::uint16_t>(frame.data[1]) << 8U));
    const std::size_t first_payload_size = payload_size - 2U;
    if (first_payload_size > context->payload.size()) {
      ++counters_.payload_overflows;
      return false;
    }
    for (std::size_t index = 0U; index < first_payload_size; ++index) {
      context->payload[index] = frame.data[index + 2U];
    }
    context->length = first_payload_size;
    context->last_frame_us = now_us;
    context->transfer_id = transfer_id;
    context->next_toggle = 1U;
    context->active = true;
    return false;
  }

  if (!context->active || context->transfer_id != transfer_id ||
      context->next_toggle != toggle) {
    clear_context(context);
    ++counters_.toggle_errors;
    return false;
  }
  if (context->length + payload_size > context->payload.size()) {
    clear_context(context);
    ++counters_.payload_overflows;
    return false;
  }
  for (std::size_t index = 0U; index < payload_size; ++index) {
    context->payload[context->length + index] = frame.data[index];
  }
  context->length += payload_size;
  context->last_frame_us = now_us;
  context->next_toggle ^= 1U;

  if (!end_of_transfer) {
    return false;
  }

  const std::uint16_t calculated_crc =
      transfer_crc(context->payload.data(), context->length);
  if (calculated_crc != context->wire_crc) {
    clear_context(context);
    ++counters_.crc_errors;
    return false;
  }
  const bool decoded_ok =
      decode_payload(context->payload.data(), context->length, source_node_id,
                     decoded);
  clear_context(context);
  if (!decoded_ok) {
    ++counters_.malformed_frames;
    return false;
  }
  ++counters_.completed_transfers;
  return true;
}

} // namespace jihad::drivers::dronecan_gps
