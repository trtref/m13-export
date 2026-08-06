// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// Shared 7-bit framed-servo protocol helpers.
// @req SR-PROT-FRAMED-SERVO-001

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace jihad::drivers::framed_servo_protocol {

inline constexpr std::size_t kRequestFrameBytes = 5U;
inline constexpr std::uint16_t kMaximumServoId = 0x01FFU;
inline constexpr std::uint16_t kMaximumPosition = 0x3FFFU;

inline std::uint8_t xor7(const std::uint8_t *bytes, std::size_t size) noexcept {
  if (bytes == nullptr) {
    return 0U;
  }
  std::uint8_t checksum = 0U;
  for (std::size_t index = 0U; index < size; ++index) {
    checksum = static_cast<std::uint8_t>(checksum ^ bytes[index]);
  }
  return static_cast<std::uint8_t>(checksum & 0x7FU);
}

inline std::uint8_t header_for(std::uint8_t opcode,
                               std::uint16_t servo_id) noexcept {
  return static_cast<std::uint8_t>(
      (opcode & 0xFCU) | static_cast<std::uint8_t>((servo_id >> 7U) & 0x03U));
}

inline bool
build_request(std::uint8_t opcode, std::uint16_t servo_id,
              std::uint16_t position,
              std::array<std::uint8_t, kRequestFrameBytes> *out) noexcept {
  if (out == nullptr || servo_id > kMaximumServoId ||
      position > kMaximumPosition) {
    return false;
  }
  (*out)[0] = header_for(opcode, servo_id);
  (*out)[1] = static_cast<std::uint8_t>(servo_id & 0x7FU);
  (*out)[2] = static_cast<std::uint8_t>((position >> 7U) & 0x7FU);
  (*out)[3] = static_cast<std::uint8_t>(position & 0x7FU);
  (*out)[4] = xor7(out->data(), 4U);
  return true;
}

} // namespace jihad::drivers::framed_servo_protocol
