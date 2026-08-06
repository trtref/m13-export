// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/micoair-h743/sensor_buses_init.hpp
//
// SR-HW-MICOAIR-SENSOR-BUS-001 — MicoAir H743 sensor-bus bring-up.
//
// Contract:
//   1. Open the board's real sensor transports:
//        * SPI2 for BMI270 + BMI088 gyro/accel chip-selects
//        * I2C2 for DPS310 + IST8310
//        * I2C1 for external INA226/INA228 and BQ40Z80 installations
//        * USART3/USART1 for GPS and RFD900x telemetry installations
//        * TIM1 or FDCAN1 for the mutually-exclusive primary servo path
//   2. Construct the matching HAL drivers and run init().
//   3. Late-bind live drivers into board_init.cpp accessors so the
//      runtime voter, GPS/servo consumers and brown-out monitor stop
//      seeing inert boot defaults.
//   4. Return a per-slot report. The caller owns boot-abort policy.
//
// Honest scope:
//   * The pinned Bosch BMI270 config blob is generated into the board target.
//     If a custom build omits it, the primary IMU fails loud instead of
//     pretending to be initialised.
//   * Production CS GPIO, peripheral clocks and alternate-function pins are
//     configured by stm32_sensor_bus_factory.cpp + peripheral_bringup.cpp.
//
// @req SR-HW-MICOAIR-SENSOR-BUS-001
// @req SR-HW-IMU-VOTE-001 (downstream consumer)
#pragma once

#include <cstdint>

#include "firmware/hardware_configuration_runtime.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_pwm_out.hpp"
#include "hal/i_serial.hpp"
#include "hal/i_spi.hpp"

namespace jihad::boards::micoair_h743 {

enum class SpiBus : uint8_t {
  Spi2_Bmi270 = 0,
  Spi2_Bmi088Gyro = 1,
  Spi2_Bmi088Accel = 2,
};

enum class I2cBus : uint8_t {
  I2c1_PowerMonitor = 0,
  I2c1_BatteryBms = 1,
  I2c2_Dps310 = 2,
  I2c2_Ist8310 = 3,
};

enum class UartBus : uint8_t {
  Usart3_Gps = 0,
  Usart1_Telemetry = 1,
};

enum class CanBus : uint8_t {
  Fdcan1_Servo = 0,
};

class SensorBusFactory {
public:
  virtual ~SensorBusFactory() = default;

  virtual jihad::hal::ISpi *open_spi(SpiBus bus) noexcept = 0;
  virtual jihad::hal::II2c *open_i2c(I2cBus bus) noexcept = 0;
  virtual jihad::hal::ISerial *open_uart(UartBus) noexcept { return nullptr; }
  virtual jihad::hal::ICanBus *open_can(CanBus) noexcept { return nullptr; }
  virtual jihad::hal::IPwmOut *open_pwm() noexcept { return nullptr; }
  virtual void delay_us(std::uint32_t) noexcept {}
  virtual std::uint64_t timestamp_us() noexcept { return 0U; }
};

struct SensorSlotStatus {
  bool selected{false};
  bool configuration_error{false};
  char component_instance_id
      [jihad::firmware::kHardwareConfigurationMaxInstanceIdBytes + 1U]{};
  bool bus_open{false};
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
  SensorSlotStatus imu_primary{};   // BMI270 on SPI2, CS PA15
  SensorSlotStatus imu_redundant{}; // BMI088 on SPI2, CS PD5/PD4
  SensorSlotStatus baro_primary{};  // DPS310 on I2C2, addr 0x76
  SensorSlotStatus mag_internal{};  // IST8310 on I2C2, addr 0x0E
  SensorSlotStatus gps{};           // external UBX/NavData160 on USART3
  SensorSlotStatus power_monitor{}; // external INA226/INA228 on I2C1
  SensorSlotStatus battery_bms{};   // external BQ40Z80 on SMBus/I2C1
  SensorSlotStatus servo_pwm{};     // first four TIM1 PWM/DShot outputs
  SensorSlotStatus servo_can{};     // XQPOWER CANopen on FDCAN1
  SensorSlotStatus telemetry{};     // RFD900x on USART1

  uint8_t alive_imu_count() const noexcept {
    return static_cast<uint8_t>(imu_primary.attached) +
           static_cast<uint8_t>(imu_redundant.attached);
  }

  uint8_t selected_imu_count() const noexcept {
    return static_cast<uint8_t>(imu_primary.selected) +
           static_cast<uint8_t>(imu_redundant.selected);
  }

  uint8_t attached_sensor_count() const noexcept {
    const std::uint32_t count =
        static_cast<std::uint32_t>(imu_primary.attached) +
        static_cast<std::uint32_t>(imu_redundant.attached) +
        static_cast<std::uint32_t>(baro_primary.attached) +
        static_cast<std::uint32_t>(mag_internal.attached) +
        static_cast<std::uint32_t>(gps.attached) +
        static_cast<std::uint32_t>(power_monitor.attached) +
        static_cast<std::uint32_t>(battery_bms.attached) +
        static_cast<std::uint32_t>(servo_pwm.attached) +
        static_cast<std::uint32_t>(servo_can.attached) +
        static_cast<std::uint32_t>(telemetry.attached);
    return static_cast<uint8_t>(count);
  }

  uint8_t selected_sensor_count() const noexcept {
    const std::uint32_t count =
        static_cast<std::uint32_t>(imu_primary.selected) +
        static_cast<std::uint32_t>(imu_redundant.selected) +
        static_cast<std::uint32_t>(baro_primary.selected) +
        static_cast<std::uint32_t>(mag_internal.selected) +
        static_cast<std::uint32_t>(gps.selected) +
        static_cast<std::uint32_t>(power_monitor.selected) +
        static_cast<std::uint32_t>(battery_bms.selected) +
        static_cast<std::uint32_t>(servo_pwm.selected) +
        static_cast<std::uint32_t>(servo_can.selected) +
        static_cast<std::uint32_t>(telemetry.selected);
    return static_cast<uint8_t>(count);
  }

  bool has_configuration_error() const noexcept {
    return !configuration.is_usable() || !all_assignments_consumed ||
           imu_primary.configuration_error ||
           imu_redundant.configuration_error ||
           baro_primary.configuration_error ||
           mag_internal.configuration_error || gps.configuration_error ||
           power_monitor.configuration_error ||
           battery_bms.configuration_error || servo_pwm.configuration_error ||
           servo_can.configuration_error || telemetry.configuration_error ||
           (servo_pwm.selected && servo_can.selected);
  }

  // MicoAir is a dual-IMU board. With a production factory installed,
  // both IMUs are required at boot; one IMU is not enough redundancy
  // for this DAL-B flight target.
  bool is_critical() const noexcept {
    if (has_configuration_error()) {
      return true;
    }
    const uint8_t requested = selected_imu_count();
    if (requested == 0U) {
      return true;
    }
    if (alive_imu_count() < requested) {
      return true;
    }
    const SensorSlotStatus *operational[] = {
        &baro_primary, &mag_internal, &gps,       &power_monitor,
        &battery_bms,  &servo_pwm,    &servo_can, &telemetry,
    };
    for (const auto *slot : operational) {
      if (slot->selected && !slot->attached)
        return true;
    }
    return false;
  }

  bool is_degraded() const noexcept {
    return !is_critical() && attached_sensor_count() < selected_sensor_count();
  }
};

SensorBusInitReport
sensor_buses_init_impl(SensorBusFactory *factory,
                       const jihad::firmware::HardwareConfigurationManifestView
                           *configuration_override = nullptr) noexcept;

} // namespace jihad::boards::micoair_h743
