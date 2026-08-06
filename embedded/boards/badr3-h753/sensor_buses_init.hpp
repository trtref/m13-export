// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/badr3-h753/sensor_buses_init.hpp
//
// SR-HW-BADR3-SENSOR-BUS-001 — Badr3 H753 confirmed peripheral bring-up.
//
// Contract:
//   1. Open only the board peripherals confirmed by board.yaml/default.bsp:
//        * SPI5 for FM25V05 config FRAM
//        * I2C1 for INA228 power monitor
//        * I2C2 for BMP388 barometer
//   2. Construct the matching production drivers and hand them to
//      board_init.cpp as BoardPeripherals.
//   3. Leave unconfirmed IMU/GPS/seeker/servo/FDCAN slots out of this
//      layer; those remain explicit DRIVER-COVERAGE-AUDIT follow-ups.
//
// Honest scope:
//   * This layer is structural and ARM-buildable. It does not claim HIL
//     success on an unfabricated/draft board.
//   * Pyro is deliberately not auto-constructed here: arm-chain pins and
//     double-vote feedback are still schematic-blocked, so board_init only
//     accepts a supplied IPyro instance from a HIL/DAL-A reviewed path.
//
// @req SR-HW-BADR3-SENSOR-BUS-001
#pragma once

#include <cstdint>

#include "board_init.hpp"
#include "firmware/hardware_configuration_runtime.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_spi.hpp"

namespace jihad::boards::badr3_h753 {

enum class SpiBus : uint8_t {
    Spi5_ConfigFram = 0,
};

enum class I2cBus : uint8_t {
    I2c1_PowerMonitor = 0,
    I2c2_Baro         = 1,
};

class SensorBusFactory {
public:
    virtual ~SensorBusFactory() = default;

    virtual jihad::hal::ISpi* open_spi(SpiBus bus) noexcept = 0;
    virtual jihad::hal::II2c* open_i2c(I2cBus bus) noexcept = 0;
};

struct SensorSlotStatus {
    bool        selected       {false};
    bool        configuration_error {false};
    char component_instance_id[
        jihad::firmware::kHardwareConfigurationMaxInstanceIdBytes + 1U] {};
    bool        bus_open       {false};
    bool        driver_present {false};
    bool        driver_init_ok {false};
    bool        attached       {false};
    const char* fail_reason    {""};
};

struct SensorBusInitReport {
    jihad::firmware::HardwareConfigurationValidationResult configuration {
        jihad::firmware::HardwareConfigurationValidationCode::NoGeneratedConfiguration,
        jihad::firmware::HardwareConfigurationTable::None,
        0U,
    };
    bool all_assignments_consumed {true};
    SensorSlotStatus config_store  {};  // FM25V05 on SPI5, CS PG7
    SensorSlotStatus power_monitor {};  // INA228 on I2C1
    SensorSlotStatus baro          {};  // BMP388 on I2C2 @ 0x76

    uint8_t constructed_driver_count() const noexcept {
        return static_cast<uint8_t>(config_store.driver_present)
             + static_cast<uint8_t>(power_monitor.driver_present)
             + static_cast<uint8_t>(baro.driver_present);
    }

    uint8_t selected_driver_count() const noexcept {
        return static_cast<uint8_t>(config_store.selected)
             + static_cast<uint8_t>(power_monitor.selected)
             + static_cast<uint8_t>(baro.selected);
    }

    uint8_t attached_driver_count() const noexcept {
        return static_cast<uint8_t>(config_store.attached)
             + static_cast<uint8_t>(power_monitor.attached)
             + static_cast<uint8_t>(baro.attached);
    }

    bool has_configuration_error() const noexcept {
        return !configuration.is_usable() || !all_assignments_consumed
            || config_store.configuration_error
            || power_monitor.configuration_error
            || baro.configuration_error;
    }

    // These peripherals are non-fatal on the draft board: missing FRAM
    // degrades to defaults, missing power monitor leaves brown-out on the
    // boot default, and missing baro leaves altitude aiding degraded.
    bool is_degraded() const noexcept {
        return !has_configuration_error()
            && attached_driver_count() < selected_driver_count();
    }

    bool is_critical() const noexcept {
        return has_configuration_error();
    }
};

SensorBusInitReport sensor_buses_init_impl(
    SensorBusFactory* factory,
    BoardPeripherals* out_peripherals,
    const jihad::firmware::HardwareConfigurationManifestView*
        configuration_override = nullptr) noexcept;

}  // namespace jihad::boards::badr3_h753
