// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
#pragma once

#include <cstdint>

namespace jihad::boards::pixhawk_6x {

using PeripheralWrite = void (*)(std::uint32_t, std::uint32_t, void*);
using PeripheralRead = std::uint32_t (*)(std::uint32_t, void*);

struct PeripheralMmioAccess {
    PeripheralWrite write{nullptr};
    PeripheralRead read{nullptr};
    void* user{nullptr};
};

enum class PeripheralBringupStatus : std::uint8_t {
    Ok = 0,
    InvalidAccessors,
    InvalidPinConfiguration,
    RccAhb4ReadbackFailed,
    RccApb1lReadbackFailed,
    RccApb1hReadbackFailed,
    RccApb2ReadbackFailed,
    RccApb4ReadbackFailed,
    AdcClockSelectReadbackFailed,
    FdcanClockSelectReadbackFailed,
    GpioOutputTypeReadbackFailed,
    GpioSpeedReadbackFailed,
    GpioPullReadbackFailed,
    GpioAlternateFunctionReadbackFailed,
    GpioModeReadbackFailed,
    MmioUnavailable,
};

PeripheralBringupStatus configure_sensor_peripherals(
    const PeripheralMmioAccess& access) noexcept;
PeripheralBringupStatus sensor_peripheral_bringup() noexcept;
PeripheralBringupStatus configure_revision_peripherals(
    const PeripheralMmioAccess& access) noexcept;
PeripheralBringupStatus revision_peripheral_bringup() noexcept;
PeripheralBringupStatus configure_external_peripherals(
    const PeripheralMmioAccess& access) noexcept;
PeripheralBringupStatus external_peripheral_bringup() noexcept;
PeripheralBringupStatus production_sensor_peripheral_status() noexcept;

}  // namespace jihad::boards::pixhawk_6x
