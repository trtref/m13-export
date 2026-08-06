// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// mPilot H753 sensor-bus RCC and GPIO alternate-function bring-up.
// @req SR-BRD-002 SR-BRD-013 SR-HW-MPILOT-SENSOR-BUS-001

#pragma once

#include <cstdint>

namespace jihad::boards::mpilot_h753 {

using PeripheralRegWriter = void (*)(std::uint32_t address, std::uint32_t value,
                                     void *user);
using PeripheralRegReader = std::uint32_t (*)(std::uint32_t address,
                                              void *user);

struct PeripheralMmioAccess {
  PeripheralRegWriter write;
  PeripheralRegReader read;
  void *user;
};

// Every failure is distinct so the boot/preflight caller can stop loudly and
// preserve the first failed hardware contract. A software PASS from this
// routine is register-programming evidence only; it is not physical HIL
// evidence.
enum class PeripheralBringupStatus : std::uint8_t {
  Ok = 0U,
  InvalidAccessors = 1U,
  MmioUnavailable = 2U,
  RccAhb4ReadbackFailed = 3U,
  RccApb1lReadbackFailed = 4U,
  RccApb2ReadbackFailed = 5U,
  RccApb4ReadbackFailed = 6U,
  InvalidPinConfiguration = 7U,
  GpioOutputTypeReadbackFailed = 8U,
  GpioSpeedReadbackFailed = 9U,
  GpioPullReadbackFailed = 10U,
  GpioAlternateFunctionReadbackFailed = 11U,
  GpioModeReadbackFailed = 12U,
  RccApb1hReadbackFailed = 13U,
  FdcanClockSelectReadbackFailed = 14U,
  RccAhb1ReadbackFailed = 15U,
  SyscfgEthernetModeReadbackFailed = 16U,
  GpioOutputDataReadbackFailed = 17U,
  SensorKernelClockSelectReadbackFailed = 18U,
};

// Injected-MMIO entry point used by host verification and by target wrappers.
// Execution is bounded: four clock-gate writes, three kernel-selector writes,
// and five GPIO writes for each of the twenty fixed bus pins, including the
// primary GPS UART5 pair.
PeripheralBringupStatus
configure_sensor_peripherals(const PeripheralMmioAccess &access) noexcept;

// Optional P6/GPS2 installation route: UART8 PE0 RX / PE1 TX AF8. It is
// configured only after HardwareConfigurationV2 grants the endpoint to a
// compatible external device; it is not part of fixed sensor bring-up.
PeripheralBringupStatus
configure_seeker_peripheral(const PeripheralMmioAccess &access) noexcept;

// AC160 UART fabric: UART4 command+return, USART3 feedback and UART7
// feedback. The physically unconnected USART2 return is deliberately not
// configured or claimed.
PeripheralBringupStatus
configure_actuator_peripherals(const PeripheralMmioAccess &access) noexcept;

// Populated STM32F103 I/O coprocessor link: USART6 PC6/PC7 at 1.5 Mbit/s.
PeripheralBringupStatus
configure_px4io_peripheral(const PeripheralMmioAccess &access) noexcept;

// Shared external CAN fabric: FDCAN1 on PD0/PD1 AF9. Its single authored
// runtime owner selects either DroneCAN GPS at 1 Mbit/s or XQPOWER CANopen at
// 500 kbit/s; the two rates can never be granted concurrently. The
// donor-proven FDCAN kernel source is the 16 MHz HSE.
PeripheralBringupStatus
configure_fdcan1_peripheral(const PeripheralMmioAccess &access) noexcept;

// Dedicated RC06 safety-monitor fabric: FDCAN2 on PB12/PB13 AF9. This only
// enables the sourced CAN physical route used by the non-actuating L431
// presence monitor. It grants no ignition or pyrotechnic actuation authority.
PeripheralBringupStatus
configure_fdcan2_peripheral(const PeripheralMmioAccess &access) noexcept;

// Fixed RC06 LAN8742 fabric: PHY power on PG15 and RMII AF11 on the exact
// donor/bench-proven pins. This configures the physical MCU path only; it does
// not claim that a MAC DMA ring or IP stack has been started.
PeripheralBringupStatus
configure_ethernet_phy_peripheral(const PeripheralMmioAccess &access) noexcept;

// Production-MMIO entry point. It deliberately fails on non-ARM hosts rather
// than pretending that memory-mapped hardware was configured.
PeripheralBringupStatus sensor_peripheral_bringup() noexcept;
PeripheralBringupStatus seeker_peripheral_bringup() noexcept;
PeripheralBringupStatus actuator_peripheral_bringup() noexcept;
PeripheralBringupStatus px4io_peripheral_bringup() noexcept;
PeripheralBringupStatus fdcan1_peripheral_bringup() noexcept;
PeripheralBringupStatus fdcan2_peripheral_bringup() noexcept;
PeripheralBringupStatus ethernet_phy_peripheral_bringup() noexcept;

} // namespace jihad::boards::mpilot_h753
