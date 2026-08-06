// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-DRONECAN-GPS-001
//
// Bounded DroneCAN v0 uavcan.equipment.gnss.Fix2 reassembly and decode.
// The codec owns no transport and performs no allocation.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "hal/hal_types.hpp"

namespace jihad::drivers::dronecan_gps {

constexpr std::uint16_t kFix2DataTypeId = 1063U;
constexpr std::uint64_t kFix2DataTypeSignature =
    0xCA41E7000F37435FULL;
constexpr std::size_t kFix2MaxPayloadBytes = 128U;
constexpr std::size_t kFix2MaxTrackedNodes = 4U;

struct DecodedFix2 {
  hal::GpsFix fix{};
  std::uint64_t gnss_timestamp_us{0U};
  float pdop{0.0F};
  std::uint8_t source_node_id{0U};
};

struct Fix2CodecCounters {
  std::uint32_t frames_seen{0U};
  std::uint32_t ignored_frames{0U};
  std::uint32_t foreign_node_frames{0U};
  std::uint32_t malformed_frames{0U};
  std::uint32_t toggle_errors{0U};
  std::uint32_t crc_errors{0U};
  std::uint32_t payload_overflows{0U};
  std::uint32_t transfer_timeouts{0U};
  std::uint32_t context_exhausted{0U};
  std::uint32_t completed_transfers{0U};
};

class Fix2Codec final {
public:
  explicit Fix2Codec(std::uint8_t expected_source_node_id = 125U,
                     std::uint64_t transfer_timeout_us = 200'000U) noexcept;

  void reset() noexcept;

  // Returns true only when this frame completes a CRC-valid, physically valid
  // Fix2 transfer. Frames for other DroneCAN subjects are safely ignored.
  [[nodiscard]] bool feed(const hal::CanFrame &frame, std::uint64_t now_us,
                          DecodedFix2 *decoded) noexcept;

  const Fix2CodecCounters &counters() const noexcept { return counters_; }
  std::uint8_t expected_source_node_id() const noexcept {
    return expected_source_node_id_;
  }

  static std::uint16_t signature_seed_crc() noexcept;
  static std::uint16_t transfer_crc(const std::uint8_t *payload,
                                    std::size_t size) noexcept;

private:
  struct TransferContext {
    std::array<std::uint8_t, kFix2MaxPayloadBytes> payload{};
    std::uint64_t last_frame_us{0U};
    std::size_t length{0U};
    std::uint16_t wire_crc{0U};
    std::uint8_t source_node_id{0U};
    std::uint8_t transfer_id{0U};
    std::uint8_t next_toggle{0U};
    bool active{false};
  };

  TransferContext *find_context(std::uint8_t source_node_id) noexcept;
  TransferContext *allocate_context(std::uint8_t source_node_id) noexcept;
  void expire_contexts(std::uint64_t now_us) noexcept;
  static void clear_context(TransferContext *context) noexcept;
  [[nodiscard]] bool decode_payload(const std::uint8_t *payload,
                                    std::size_t size,
                                    std::uint8_t source_node_id,
                                    DecodedFix2 *decoded) noexcept;

  std::array<TransferContext, kFix2MaxTrackedNodes> contexts_{};
  Fix2CodecCounters counters_{};
  std::uint64_t transfer_timeout_us_{200'000U};
  std::uint8_t expected_source_node_id_{125U};
};

} // namespace jihad::drivers::dronecan_gps
