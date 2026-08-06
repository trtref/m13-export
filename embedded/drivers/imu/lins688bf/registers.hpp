// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/drivers/imu/lins688bf/registers.hpp
// @req SR-DRV-001 SR-DRV-002
//
// LINS688BF register and burst protocol constants. The device exposes an
// ADIS16470-compatible SPI surface, but its vendor manual does not define a
// software-reset register. Consequently the driver probes PROD_ID and never
// issues the ADIS GLOB_CMD reset/self-test sequence.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::drivers::lins688bf {

inline constexpr std::uint16_t kRegisterDiagStat = 0x02U;
inline constexpr std::uint16_t kRegisterMscCtrl = 0x60U;
inline constexpr std::uint16_t kRegisterDecRate = 0x64U;
inline constexpr std::uint16_t kRegisterProdId = 0x72U;

inline constexpr std::uint16_t kBurstCommand = 0x6800U;
inline constexpr std::uint16_t kExpectedProdId = 0x4056U;

inline constexpr std::size_t kBurstWordCount = 11U;
inline constexpr std::size_t kBurstByteCount =
    kBurstWordCount * sizeof(std::uint16_t);

enum class BurstWord : std::size_t {
  CommandEcho = 0U,
  DiagStat = 1U,
  GyroX = 2U,
  GyroY = 3U,
  GyroZ = 4U,
  AccelX = 5U,
  AccelY = 6U,
  AccelZ = 7U,
  Temperature = 8U,
  DataCounter = 9U,
  Checksum = 10U,
};

} // namespace jihad::drivers::lins688bf
