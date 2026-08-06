// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-IMU-WIRE-001 SR-DEP-001
//
// Revision-neutral STM32H753 SPI transport factory for Pixhawk 6X.
// The detected FMU module selects the device driver; this factory owns only
// the physical SPI bus and chip-select wiring shared by the revision table.

#include "sensor_buses_init.hpp"

#include <cstdint>

#include "hal/hal_types.hpp"
#include "jihad/platform/stm32/dwt.hpp"
#include "jihad/platform/stm32/fdcan_driver.hpp"
#include "jihad/platform/stm32/gpio_driver.hpp"
#include "jihad/platform/stm32/i2c_driver.hpp"
#include "jihad/platform/stm32/pwm_dshot.hpp"
#include "jihad/platform/stm32/spi_driver.hpp"
#include "jihad/platform/stm32/uart_driver.hpp"
#include "peripheral_bringup.hpp"
#include "pin_map.hpp"

namespace jihad::boards::pixhawk_6x {

void set_sensor_bus_factory(SensorBusFactory* factory) noexcept;

namespace {

constexpr std::uint32_t kSpiKernelHz = 100'000'000U;
constexpr std::uint32_t kI2cKernelHz = 120'000'000U;
constexpr std::uint32_t kUartKernelHz = 120'000'000U;
constexpr std::uint32_t kFdcanKernelHz = 16'000'000U;
constexpr std::uint32_t kSysclkHz = 480'000'000U;
constexpr std::uint32_t kTim5Base = 0x40000C00U;

constexpr std::uint32_t packed_pin(PinDesc pin) noexcept {
    return platform::stm32::gpio::make_pin(
        static_cast<unsigned>(pin.port), static_cast<unsigned>(pin.pin));
}

struct ChipSelectContext {
    platform::stm32::gpio::StmGpioDriver* gpio;
    std::uint32_t pin;
};

void toggle_chip_select(bool asserted, void* user) {
    auto* context = static_cast<ChipSelectContext*>(user);
    if (context != nullptr && context->gpio != nullptr) {
        // Every Pixhawk 6X sensor CS in this table is active-low.
        (void)context->gpio->set(context->pin, !asserted);
    }
}

platform::stm32::spi::DriverConfig spi_config(
    std::uint32_t base, ChipSelectContext* chip_select) noexcept {
    return {base, kSpiKernelHz, &toggle_chip_select, chip_select};
}

constexpr platform::stm32::i2c::DriverConfig kI2c1Config{
    platform::stm32::i2c::kI2c1BaseH7, kI2cKernelHz};
constexpr platform::stm32::i2c::DriverConfig kI2c4Config{
    platform::stm32::i2c::kI2c4BaseH7, kI2cKernelHz};
constexpr platform::stm32::uart::DriverConfig kUsart1Config{
    platform::stm32::uart::kUsart1BaseH7, kUartKernelHz};
constexpr platform::stm32::uart::DriverConfig kUart7Config{
    platform::stm32::uart::kUart7BaseH7, kUartKernelHz};
constexpr platform::stm32::uart::DriverConfig kUart8Config{
    platform::stm32::uart::kUart8BaseH7, kUartKernelHz};
constexpr platform::stm32::fdcan::DriverConfig kFdcan1Config{
    platform::stm32::fdcan::kFdcan1BaseH7, 0U, kFdcanKernelHz, 875U, true};
constexpr platform::stm32::pwm_dshot::Config kPwmConfig{
    240'000'000U,
    {{{kTim5Base, 4U, false}, {kTim5Base, 3U, false},
      {kTim5Base, 2U, false}, {kTim5Base, 1U, false}}},
    {{0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU, 0xFFFFFFFFU}},
};

class Stm32SensorBusFactory final : public SensorBusFactory {
public:
    Stm32SensorBusFactory() noexcept
        : spi1_cs_{&gpio_, packed_pin(SPI1_SENSOR_CS)},
          spi2_cs_{&gpio_, packed_pin(SPI2_SENSOR_CS)},
          spi3_sensor_cs_{&gpio_, packed_pin(SPI3_SENSOR_CS)},
          spi3_bmi088_gyro_cs_{&gpio_, packed_pin(SPI3_BMI088_GYRO_CS)},
          spi1_{spi_config(platform::stm32::spi::kSpi1BaseH7, &spi1_cs_)},
          spi2_{spi_config(platform::stm32::spi::kSpi2BaseH7, &spi2_cs_)},
          spi3_sensor_{spi_config(
              platform::stm32::spi::kSpi3BaseH7, &spi3_sensor_cs_)},
          spi3_bmi088_gyro_{spi_config(
              platform::stm32::spi::kSpi3BaseH7, &spi3_bmi088_gyro_cs_)},
          i2c4_{kI2c4Config}, i2c1_{kI2c1Config},
          usart1_{kUsart1Config}, uart7_{kUart7Config}, uart8_{kUart8Config},
          fdcan1_{kFdcan1Config}, pwm_{kPwmConfig}, dwt_{kSysclkHz} {}

    jihad::hal::ISpi* open_bus(SpiBus bus) noexcept override {
        if (!ensure_peripherals()) {
            return nullptr;
        }
        switch (bus) {
            case SpiBus::Spi1Sensor:
                return prepare(spi1_cs_) ? &spi1_ : nullptr;
            case SpiBus::Spi2Sensor:
                return prepare(spi2_cs_) ? &spi2_ : nullptr;
            case SpiBus::Spi3Sensor:
                return prepare(spi3_sensor_cs_) ? &spi3_sensor_ : nullptr;
            case SpiBus::Spi3Bmi088Gyro:
                return prepare(spi3_bmi088_gyro_cs_)
                    ? &spi3_bmi088_gyro_ : nullptr;
        }
        return nullptr;
    }

    jihad::hal::II2c* open_i2c(I2cBus bus) noexcept override {
        switch (bus) {
            case I2cBus::I2c4InternalSensors:
                return ensure_revision_peripherals() ? &i2c4_ : nullptr;
            case I2cBus::I2c1ExternalPower:
                return ensure_external_peripherals() ? &i2c1_ : nullptr;
        }
        return nullptr;
    }

    jihad::hal::ISerial* open_uart(UartBus bus) noexcept override {
        if (!ensure_external_peripherals()) return nullptr;
        switch (bus) {
            case UartBus::Usart1Gps: return &usart1_;
            case UartBus::Uart7Telemetry: return &uart7_;
            case UartBus::Uart8Seeker: return &uart8_;
        }
        return nullptr;
    }

    jihad::hal::ICanBus* open_can(CanBus bus) noexcept override {
        return bus == CanBus::Fdcan1Servo && ensure_external_peripherals()
            ? &fdcan1_ : nullptr;
    }

    jihad::hal::IPwmOut* open_pwm() noexcept override {
        return ensure_external_peripherals() ? &pwm_ : nullptr;
    }

    void delay_us(std::uint32_t duration_us) noexcept override {
        if (!ensure_timing()) return;
        const std::uint64_t required =
            (static_cast<std::uint64_t>(duration_us) * kSysclkHz) / 1'000'000ULL;
        std::uint64_t remaining = required;
        while (remaining != 0U) {
            const auto chunk = remaining > 0x7FFFFFFFULL
                ? 0x7FFFFFFFU : static_cast<std::uint32_t>(remaining);
            const auto start = dwt_.cycles();
            while (static_cast<std::uint32_t>(dwt_.cycles() - start) < chunk) {}
            remaining -= chunk;
        }
    }

    std::uint64_t timestamp_us() noexcept override {
        if (!ensure_timing()) return 0U;
        const auto current = dwt_.cycles();
        if (!timestamp_started_) {
            timestamp_started_ = true;
            timestamp_last_cycles_ = current;
            return 0U;
        }
        timestamp_total_cycles_ +=
            static_cast<std::uint32_t>(current - timestamp_last_cycles_);
        timestamp_last_cycles_ = current;
        return (timestamp_total_cycles_ * 1'000'000ULL) / kSysclkHz;
    }

    PeripheralBringupStatus peripheral_status() const noexcept {
        return peripheral_status_;
    }

private:
    bool ensure_peripherals() noexcept {
        if (!peripheral_attempted_) {
            peripheral_attempted_ = true;
            peripheral_status_ = sensor_peripheral_bringup();
        }
        return peripheral_status_ == PeripheralBringupStatus::Ok;
    }

    bool ensure_revision_peripherals() noexcept {
        if (!revision_attempted_) {
            revision_attempted_ = true;
            revision_status_ = revision_peripheral_bringup();
        }
        return revision_status_ == PeripheralBringupStatus::Ok;
    }

    bool ensure_external_peripherals() noexcept {
        if (!external_attempted_) {
            external_attempted_ = true;
            external_status_ = external_peripheral_bringup();
        }
        return external_status_ == PeripheralBringupStatus::Ok;
    }

    bool ensure_timing() noexcept {
        return dwt_.is_enabled() || dwt_.enable();
    }

    bool prepare(ChipSelectContext& chip_select) noexcept {
        const auto configured = gpio_.configure(
            chip_select.pin, hal::GpioDirection::OUTPUT,
            hal::GpioPull::NONE);
        if (configured != hal::HalStatus::OK) {
            return false;
        }
        return gpio_.set(chip_select.pin, true) == hal::HalStatus::OK;
    }

    platform::stm32::gpio::StmGpioDriver gpio_;
    ChipSelectContext spi1_cs_;
    ChipSelectContext spi2_cs_;
    ChipSelectContext spi3_sensor_cs_;
    ChipSelectContext spi3_bmi088_gyro_cs_;
    platform::stm32::spi::StmSpiDriver spi1_;
    platform::stm32::spi::StmSpiDriver spi2_;
    platform::stm32::spi::StmSpiDriver spi3_sensor_;
    platform::stm32::spi::StmSpiDriver spi3_bmi088_gyro_;
    platform::stm32::i2c::StmI2cDriver i2c4_;
    platform::stm32::i2c::StmI2cDriver i2c1_;
    platform::stm32::uart::StmUartDriver usart1_;
    platform::stm32::uart::StmUartDriver uart7_;
    platform::stm32::uart::StmUartDriver uart8_;
    platform::stm32::fdcan::FdcanDriver fdcan1_;
    platform::stm32::pwm_dshot::StmPwmDshotH7 pwm_;
    platform::stm32::dwt::Dwt dwt_;
    bool peripheral_attempted_{false};
    PeripheralBringupStatus peripheral_status_{
        PeripheralBringupStatus::MmioUnavailable};
    bool revision_attempted_{false};
    PeripheralBringupStatus revision_status_{
        PeripheralBringupStatus::MmioUnavailable};
    bool external_attempted_{false};
    PeripheralBringupStatus external_status_{
        PeripheralBringupStatus::MmioUnavailable};
    bool timestamp_started_{false};
    std::uint32_t timestamp_last_cycles_{0U};
    std::uint64_t timestamp_total_cycles_{0U};
};

Stm32SensorBusFactory& factory_singleton() noexcept {
    static Stm32SensorBusFactory factory; // allow-nondeterminism: pre-scheduler BSP singleton
    return factory;
}

__attribute__((constructor(1000)))
void install_production_sensor_bus_factory() {
    set_sensor_bus_factory(&factory_singleton());
}

}  // namespace

PeripheralBringupStatus production_sensor_peripheral_status() noexcept {
    return factory_singleton().peripheral_status();
}

}  // namespace jihad::boards::pixhawk_6x
