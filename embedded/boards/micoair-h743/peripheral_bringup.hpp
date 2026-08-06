// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
#pragma once

#include <cstdint>

namespace jihad::boards::micoair_h743 {

using PeripheralWrite = void (*)(std::uint32_t, std::uint32_t, void *);
using PeripheralRead = std::uint32_t (*)(std::uint32_t, void *);

struct PeripheralMmioAccess {
  PeripheralWrite write{nullptr};
  PeripheralRead read{nullptr};
  void *user{nullptr};
};

enum class PeripheralBringupStatus : std::uint8_t {
  Ok = 0,
  InvalidAccessors,
  InvalidPinConfiguration,
  RccAhb4ReadbackFailed,
  RccApb1lReadbackFailed,
  RccApb1hReadbackFailed,
  RccApb2ReadbackFailed,
  FdcanClockSelectReadbackFailed,
  GpioOutputTypeReadbackFailed,
  GpioSpeedReadbackFailed,
  GpioPullReadbackFailed,
  GpioAlternateFunctionReadbackFailed,
  GpioModeReadbackFailed,
  MmioUnavailable,
};

PeripheralBringupStatus
configure_board_peripherals(const PeripheralMmioAccess &access) noexcept;
PeripheralBringupStatus board_peripheral_bringup() noexcept;
PeripheralBringupStatus production_peripheral_status() noexcept;

} // namespace jihad::boards::micoair_h743
