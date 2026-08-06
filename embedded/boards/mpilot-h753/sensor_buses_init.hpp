// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-SENSOR-BUS-001

#pragma once

#include <cstdint>

#include "board_init.hpp"
#include "firmware/hardware_configuration_runtime.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/i_ethernet_phy.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_mdio.hpp"
#include "hal/i_pwm_out.hpp"
#include "hal/i_serial.hpp"
#include "hal/i_spi.hpp"
#include "peripheral_bringup.hpp"

namespace jihad::boards::mpilot_h753 {

enum class SpiBus : std::uint8_t {
  Spi1_Icm45686 = 0,
  Spi2_Iim42652 = 1,
  Spi3_Lins688bf = 2,
  Spi5_ConfigFram = 3,
};

enum class I2cBus : std::uint8_t {
  I2c1_PowerPm1 = 0,
  I2c2_BaroAndPowerPm2 = 1,
  I2c4_Mag = 2,
};

enum class UartBus : std::uint8_t {
  Uart5_GpsPrimary = 0,
  Uart5_Telemetry = 1,
  Uart4_Ac160CommandAndReturn = 2,
  Usart3_Ac160Feedback = 3,
  Uart7_Ac160Feedback = 4,
  Usart6_Px4Io = 5,
  Uart8_Seeker = 6,
};

enum class CanBus : std::uint8_t {
  Fdcan1_DronecanGps = 0,
  Fdcan1_Servo = 1,
  Fdcan2_FuzePresence = 2,
};

class SensorBusFactory {
public:
  virtual ~SensorBusFactory() = default;
  virtual jihad::hal::ISpi *open_spi(SpiBus bus) noexcept = 0;
  virtual jihad::hal::II2c *open_i2c(I2cBus bus) noexcept = 0;
  virtual jihad::hal::ISerial *open_uart(UartBus bus) noexcept = 0;
  virtual jihad::hal::ICanBus *open_can(CanBus bus) noexcept = 0;
  virtual jihad::hal::IMdio *open_mdio() noexcept { return nullptr; }
  virtual jihad::hal::IPwmOut *open_pwm() noexcept { return nullptr; }
  virtual void delay_us(std::uint32_t duration_us) noexcept = 0;
  // Monotonic board time used for actuator-feedback freshness. A factory
  // without a qualified clock may return zero; production mPilot uses DWT.
  virtual std::uint64_t timestamp_us() noexcept { return 0U; }
};

struct SensorSlotStatus {
  bool selected{false};
  bool configuration_error{false};
  char component_instance_id
      [jihad::firmware::kHardwareConfigurationMaxInstanceIdBytes + 1U]{};
  bool bus_open{false};
  bool driver_present{false};
  bool driver_init_ok{false};
  bool attached{false};
  const char *fail_reason{""};
};

struct SensorBusInitReport {
  jihad::firmware::HardwareConfigurationValidationResult configuration{
      jihad::firmware::HardwareConfigurationValidationCode::
          NoGeneratedConfiguration,
      jihad::firmware::HardwareConfigurationTable::None,
      0U,
  };
  bool all_assignments_consumed{true};
  SensorSlotStatus imu_primary{};
  SensorSlotStatus imu_redundant_0{};
  SensorSlotStatus imu_redundant_1{};
  SensorSlotStatus mag{};
  SensorSlotStatus baro{};
  SensorSlotStatus power_pm1{};
  SensorSlotStatus power_pm2{};
  SensorSlotStatus config_fram{};
  SensorSlotStatus gps_primary{};
  SensorSlotStatus gps_redundant{};
  SensorSlotStatus servo_command{};
  SensorSlotStatus telemetry{};
  SensorSlotStatus fuze_presence{};
  SensorSlotStatus seeker{};

  std::uint8_t selected_driver_count() const noexcept;
  std::uint8_t constructed_driver_count() const noexcept;
  std::uint8_t attached_driver_count() const noexcept;
  bool has_configuration_error() const noexcept;
  bool is_degraded() const noexcept;
};

SensorBusInitReport
sensor_buses_init_impl(SensorBusFactory *factory,
                       BoardPeripherals *out_peripherals,
                       const jihad::firmware::HardwareConfigurationManifestView
                           *configuration_override = nullptr,
                       const char *expected_configuration_purpose =
                           "flight") noexcept;

void set_sensor_bus_factory(SensorBusFactory *factory) noexcept;
// Returns the board's real STM32 MMIO-backed transport factory. Host callers
// receive the same object, but every open fails closed because peripheral
// bring-up reports MmioUnavailable outside the ARM target.
SensorBusFactory *production_sensor_bus_factory() noexcept;
PeripheralBringupStatus production_sensor_peripheral_status() noexcept;
PeripheralBringupStatus production_seeker_peripheral_status() noexcept;
// Fixed onboard PHY, independent of the operator-authored external-device
// manifest. Returns null when the target RMII/MDIO path cannot be configured.
jihad::hal::IEthernetPhy *production_ethernet_phy() noexcept;
PeripheralBringupStatus production_ethernet_peripheral_status() noexcept;
const SensorBusInitReport &last_sensor_bus_report() noexcept;

// Preflight-only boot consumer. It initializes the board clock, validates the
// generated hardware-preflight identity, and proves that every authored tuple
// is implemented by this BSP. It does not claim sensor health or HIL.
int hardware_configuration_preflight() noexcept;
int hardware_configuration_preflight_refresh() noexcept;

} // namespace jihad::boards::mpilot_h753
