// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// @req SR-DRV-001 SR-DRV-002 SR-HAL-001
//
// Minimal IIM-42652 register contract adapted from the PX4 driver vendored in
// `goz/‏‏GNC_STM - نسخة/PX4_DRIVERS/iim42652/`.
// Donor register-header SHA-256:
// 6ca07d76cc33467314c8cf1754b0af4d985bd4c772a9558e6042de0aea239ee3
//
// Copyright (c) 2023 PX4 Development Team.
// Redistribution and use are permitted under the BSD-3-Clause license.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::drivers::iim42652 {

inline constexpr std::uint8_t kReadMask = 0x80U;
inline constexpr std::uint8_t kExpectedWhoAmI = 0x6FU;
inline constexpr std::uint32_t kSpiClockHzMax = 24'000'000U;

enum class Register : std::uint8_t {
  DeviceConfig = 0x11U,
  TempData1 = 0x1DU,
  AccelDataX1 = 0x1FU,
  GyroDataX1 = 0x25U,
  IntStatus = 0x2DU,
  PwrMgmt0 = 0x4EU,
  GyroConfig0 = 0x4FU,
  AccelConfig0 = 0x50U,
  GyroConfig1 = 0x51U,
  GyroAccelConfig0 = 0x52U,
  AccelConfig1 = 0x53U,
  WhoAmI = 0x75U,
  RegisterBankSelect = 0x76U,
};

inline constexpr std::uint8_t register_address(Register reg) noexcept {
  return static_cast<std::uint8_t>(reg);
}

inline constexpr std::uint8_t kDeviceConfigSoftReset = 0x01U;
inline constexpr std::uint8_t kIntStatusResetDone = 0x10U;
inline constexpr std::uint8_t kPwrMgmtGyroAccelLowNoise = 0x0FU;

inline constexpr std::uint8_t kFullScaleFieldMask = 0xE0U;
inline constexpr std::uint8_t kOdrFieldMask = 0x0FU;
inline constexpr std::uint8_t kGyroFullScale2000Dps = 0x00U;
inline constexpr std::uint8_t kAccelFullScale16G = 0x00U;

inline constexpr std::uint8_t kGyroUiFilterOrderMask = 0x0CU;
inline constexpr std::uint8_t kAccelUiFilterOrderMask = 0x18U;
inline constexpr std::uint8_t kGyroAccelFilterBandwidthMask = 0xFFU;

inline constexpr std::size_t kSampleWindowBytes = 14U;
inline constexpr double kTemperatureSensitivityLsbPerC = 132.48;
inline constexpr double kTemperatureOffsetC = 25.0;

} // namespace jihad::drivers::iim42652
