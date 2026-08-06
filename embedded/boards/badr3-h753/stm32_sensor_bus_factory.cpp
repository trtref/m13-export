// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/badr3-h753/stm32_sensor_bus_factory.cpp
// @req SR-HW-BADR3-SENSOR-BUS-001
// @req SR-DEP-001
//
// Production STM32 transport factory for the confirmed Badr3 H753
// peripheral stack. Host tests inject their own factory; ARM builds
// install this one before board_init() so no-arg board_init() sees
// real STM32H7 bus drivers.

#include "sensor_buses_init.hpp"

#include "jihad/platform/stm32/i2c_driver.hpp"
#include "jihad/platform/stm32/spi_driver.hpp"

namespace jihad::boards::badr3_h753 {

void set_sensor_bus_factory(SensorBusFactory* f) noexcept;

namespace {

constexpr uint32_t kSpiKernelHz = 100'000'000u;
constexpr uint32_t kI2cKernelHz = 100'000'000u;

constexpr platform::stm32::spi::DriverConfig kSpi5Cfg{
    platform::stm32::spi::kSpi5BaseH7,
    kSpiKernelHz,
    nullptr,
    nullptr,
};

constexpr platform::stm32::i2c::DriverConfig kI2c1Cfg{
    platform::stm32::i2c::kI2c1BaseH7,
    kI2cKernelHz,
};

constexpr platform::stm32::i2c::DriverConfig kI2c2Cfg{
    platform::stm32::i2c::kI2c2BaseH7,
    kI2cKernelHz,
};

class Stm32Badr3SensorBusFactory final : public SensorBusFactory {
public:
    jihad::hal::ISpi* open_spi(SpiBus bus) noexcept override {
        switch (bus) {
        case SpiBus::Spi5_ConfigFram: {
            static platform::stm32::spi::StmSpiDriver d{kSpi5Cfg};  // allow-nondeterminism: magic-static HW bus driver — one physical SPI5 peripheral, init-once pre-scheduler, no numerical run-state
            return &d;
        }
        }
        return nullptr;
    }

    jihad::hal::II2c* open_i2c(I2cBus bus) noexcept override {
        switch (bus) {
        case I2cBus::I2c1_PowerMonitor: {
            static platform::stm32::i2c::StmI2cDriver d{kI2c1Cfg};  // allow-nondeterminism: magic-static HW bus driver — one physical I2C1 peripheral, init-once pre-scheduler, no numerical run-state
            return &d;
        }
        case I2cBus::I2c2_Baro: {
            static platform::stm32::i2c::StmI2cDriver d{kI2c2Cfg};  // allow-nondeterminism: magic-static HW bus driver — one physical I2C2 peripheral, init-once pre-scheduler, no numerical run-state
            return &d;
        }
        }
        return nullptr;
    }
};

[[maybe_unused]] Stm32Badr3SensorBusFactory& factory_singleton() noexcept {
    static Stm32Badr3SensorBusFactory f;  // allow-nondeterminism: board BSP factory singleton — stateless dispatch over the magic-static bus drivers, init-once pre-scheduler
    return f;
}

#if defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__)
__attribute__((constructor(1000)))
void install_production_sensor_bus_factory() {
    set_sensor_bus_factory(&factory_singleton());
}
#endif

}  // namespace

}  // namespace jihad::boards::badr3_h753
