// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/micoair-h743/stm32_sensor_bus_factory.cpp
// @req SR-HW-MICOAIR-SENSOR-BUS-001
// @req SR-DEP-001
//
// Production STM32 transport factory for the MicoAir H743 sensor stack.
// Host tests inject their own factory; ARM builds install this one before
// board_init() so sensor_buses_init() sees real STM32H7 bus drivers.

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
#include "shared_i2c_bus.hpp"
#include "shared_spi_bus.hpp"

namespace jihad::boards::micoair_h743 {

void set_sensor_bus_factory(SensorBusFactory *f) noexcept;

namespace {

constexpr uint32_t kSpiKernelHz = 100'000'000u;
constexpr uint32_t kI2cKernelHz = 64'000'000u;
constexpr uint32_t kUartKernelHz = 120'000'000U;
constexpr uint32_t kFdcanKernelHz = 8'000'000U;
constexpr uint32_t kSysclkHz = 480'000'000U;
constexpr uint32_t kTim1Base = 0x40010000U;

constexpr std::uint32_t packed_pin(PinDesc pin) noexcept {
  return platform::stm32::gpio::make_pin(static_cast<std::uint32_t>(pin.port),
                                         static_cast<std::uint32_t>(pin.pin));
}

struct ChipSelectContext {
  platform::stm32::gpio::StmGpioDriver *gpio;
  std::uint32_t pin;
};

hal::HalStatus toggle_chip_select(bool asserted, void *user) noexcept {
  auto *context = static_cast<ChipSelectContext *>(user);
  return context == nullptr || context->gpio == nullptr
             ? hal::HalStatus::NOT_INITIALIZED
             : context->gpio->set(context->pin, !asserted);
}

constexpr platform::stm32::spi::DriverConfig kSpi2Cfg{
    platform::stm32::spi::kSpi2BaseH7, kSpiKernelHz, nullptr, nullptr};

constexpr platform::stm32::i2c::DriverConfig kI2c1Cfg{
    platform::stm32::i2c::kI2c1BaseH7,
    kI2cKernelHz,
};

constexpr platform::stm32::i2c::DriverConfig kI2c2Cfg{
    platform::stm32::i2c::kI2c2BaseH7,
    kI2cKernelHz,
};
constexpr platform::stm32::uart::DriverConfig kUsart3Cfg{
    platform::stm32::uart::kUsart3BaseH7, kUartKernelHz};
constexpr platform::stm32::uart::DriverConfig kUsart1Cfg{
    platform::stm32::uart::kUsart1BaseH7, kUartKernelHz};
constexpr platform::stm32::fdcan::DriverConfig kFdcan1Cfg{
    platform::stm32::fdcan::kFdcan1BaseH7, 0U, kFdcanKernelHz, 875U, true};
constexpr platform::stm32::pwm_dshot::Config kPwmCfg{
    240'000'000U,
    {{{kTim1Base, 4U, true},
      {kTim1Base, 3U, true},
      {kTim1Base, 2U, true},
      {kTim1Base, 1U, true}}},
    {{0xFFFFU, 0xFFFFU, 0xFFFFU, 0xFFFFU}},
};

class Stm32MicoAirSensorBusFactory final : public SensorBusFactory {
public:
  Stm32MicoAirSensorBusFactory() noexcept
      : bmi270_cs_{&gpio_, packed_pin(SPI2_BMI270_CS)},
        bmi088_gyro_cs_{&gpio_, packed_pin(SPI2_BMI088_GYRO_CS)},
        bmi088_accel_cs_{&gpio_, packed_pin(SPI2_BMI088_ACCEL_CS)},
        spi2_transport_{kSpi2Cfg}, spi2_bus_{&spi2_transport_},
        spi_bmi270_{&spi2_bus_, "micoair-spi2-bmi270", &toggle_chip_select,
                    &bmi270_cs_},
        spi_bmi088_gyro_{&spi2_bus_, "micoair-spi2-bmi088-gyro",
                         &toggle_chip_select, &bmi088_gyro_cs_},
        spi_bmi088_accel_{&spi2_bus_, "micoair-spi2-bmi088-accel",
                          &toggle_chip_select, &bmi088_accel_cs_},
        i2c1_transport_{kI2c1Cfg}, i2c1_bus_{&i2c1_transport_},
        i2c1_power_{&i2c1_bus_, "micoair-i2c1-power"},
        i2c1_bms_{&i2c1_bus_, "micoair-i2c1-bms"}, i2c2_transport_{kI2c2Cfg},
        i2c2_bus_{&i2c2_transport_}, i2c2_dps310_{&i2c2_bus_,
                                                  "micoair-i2c2-dps310"},
        i2c2_ist8310_{&i2c2_bus_, "micoair-i2c2-ist8310"}, usart3_{kUsart3Cfg},
        usart1_{kUsart1Cfg}, fdcan1_{kFdcan1Cfg}, pwm_{kPwmCfg},
        dwt_{kSysclkHz} {}

  jihad::hal::ISpi *open_spi(SpiBus bus) noexcept override {
    if (!ensure_peripherals())
      return nullptr;
    switch (bus) {
    case SpiBus::Spi2_Bmi270:
      return prepare(bmi270_cs_) ? &spi_bmi270_ : nullptr;
    case SpiBus::Spi2_Bmi088Gyro:
      return prepare(bmi088_gyro_cs_) ? &spi_bmi088_gyro_ : nullptr;
    case SpiBus::Spi2_Bmi088Accel:
      return prepare(bmi088_accel_cs_) ? &spi_bmi088_accel_ : nullptr;
    }
    return nullptr;
  }

  jihad::hal::II2c *open_i2c(I2cBus bus) noexcept override {
    if (!ensure_peripherals())
      return nullptr;
    switch (bus) {
    case I2cBus::I2c1_PowerMonitor:
      return &i2c1_power_;
    case I2cBus::I2c1_BatteryBms:
      return &i2c1_bms_;
    case I2cBus::I2c2_Dps310:
      return &i2c2_dps310_;
    case I2cBus::I2c2_Ist8310:
      return &i2c2_ist8310_;
    }
    return nullptr;
  }

  jihad::hal::ISerial *open_uart(UartBus bus) noexcept override {
    if (!ensure_peripherals())
      return nullptr;
    switch (bus) {
    case UartBus::Usart3_Gps:
      return &usart3_;
    case UartBus::Usart1_Telemetry:
      return &usart1_;
    }
    return nullptr;
  }

  jihad::hal::ICanBus *open_can(CanBus bus) noexcept override {
    return bus == CanBus::Fdcan1_Servo && ensure_peripherals() ? &fdcan1_
                                                               : nullptr;
  }

  jihad::hal::IPwmOut *open_pwm() noexcept override {
    return ensure_peripherals() ? &pwm_ : nullptr;
  }

  void delay_us(std::uint32_t duration_us) noexcept override {
    if (!ensure_timing())
      return;
    const std::uint64_t required =
        (static_cast<std::uint64_t>(duration_us) * kSysclkHz) / 1'000'000ULL;
    std::uint64_t remaining = required;
    while (remaining != 0U) {
      const auto chunk = remaining > 0x7FFFFFFFULL
                             ? 0x7FFFFFFFU
                             : static_cast<std::uint32_t>(remaining);
      const auto start = dwt_.cycles();
      while (static_cast<std::uint32_t>(dwt_.cycles() - start) < chunk) {
      }
      remaining -= chunk;
    }
  }

  std::uint64_t timestamp_us() noexcept override {
    if (!ensure_timing())
      return 0U;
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
      peripheral_status_ = board_peripheral_bringup();
    }
    return peripheral_status_ == PeripheralBringupStatus::Ok;
  }

  bool ensure_timing() noexcept { return dwt_.is_enabled() || dwt_.enable(); }

  bool prepare(ChipSelectContext &chip_select) noexcept {
    const auto configured =
        gpio_.configure(chip_select.pin, jihad::hal::GpioDirection::OUTPUT,
                        jihad::hal::GpioPull::NONE);
    if (configured != jihad::hal::HalStatus::OK)
      return false;
    return gpio_.set(chip_select.pin, true) == jihad::hal::HalStatus::OK;
  }

  platform::stm32::gpio::StmGpioDriver gpio_;
  ChipSelectContext bmi270_cs_;
  ChipSelectContext bmi088_gyro_cs_;
  ChipSelectContext bmi088_accel_cs_;
  platform::stm32::spi::StmSpiDriver spi2_transport_;
  SharedSpiBus spi2_bus_;
  SharedSpiEndpoint spi_bmi270_;
  SharedSpiEndpoint spi_bmi088_gyro_;
  SharedSpiEndpoint spi_bmi088_accel_;
  platform::stm32::i2c::StmI2cDriver i2c1_transport_;
  SharedI2cBus i2c1_bus_;
  SharedI2cEndpoint i2c1_power_;
  SharedI2cEndpoint i2c1_bms_;
  platform::stm32::i2c::StmI2cDriver i2c2_transport_;
  SharedI2cBus i2c2_bus_;
  SharedI2cEndpoint i2c2_dps310_;
  SharedI2cEndpoint i2c2_ist8310_;
  platform::stm32::uart::StmUartDriver usart3_;
  platform::stm32::uart::StmUartDriver usart1_;
  platform::stm32::fdcan::FdcanDriver fdcan1_;
  platform::stm32::pwm_dshot::StmPwmDshotH7 pwm_;
  platform::stm32::dwt::Dwt dwt_;
  bool peripheral_attempted_{false};
  PeripheralBringupStatus peripheral_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool timestamp_started_{false};
  std::uint32_t timestamp_last_cycles_{0U};
  std::uint64_t timestamp_total_cycles_{0U};
};

[[maybe_unused]] Stm32MicoAirSensorBusFactory &factory_singleton() noexcept {
  static Stm32MicoAirSensorBusFactory
      f; // allow-nondeterminism: board BSP factory singleton — stateless
         // dispatch over the magic-static bus drivers, init-once pre-scheduler
  return f;
}

#if defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__)
__attribute__((constructor(1000))) void
install_production_sensor_bus_factory() {
  set_sensor_bus_factory(&factory_singleton());
}
#endif

} // namespace

PeripheralBringupStatus production_peripheral_status() noexcept {
  return factory_singleton().peripheral_status();
}

} // namespace jihad::boards::micoair_h743
