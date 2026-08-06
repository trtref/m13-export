// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-SENSOR-BUS-001 SR-DEP-001
//
// STM32H753 MMIO transport factory for the production-wired mPilot devices.
// Board RCC/GPIO alternate-function setup is performed and read back
// before a transport is returned; physical electrical verification remains
// an m13 HIL obligation.

#include "sensor_buses_init.hpp"

#include <cstdint>

#include "drivers/ethernet/lan8742/lan8742_driver.hpp"
#include "clock_init.hpp"
#include "hal/hal_types.hpp"
#include "jihad/platform/stm32/dwt.hpp"
#include "jihad/platform/stm32/fdcan_driver.hpp"
#include "jihad/platform/stm32/gpio_driver.hpp"
#include "jihad/platform/stm32/i2c_driver.hpp"
#include "jihad/platform/stm32/mdio_driver.hpp"
#include "jihad/platform/stm32/spi_driver.hpp"
#include "jihad/platform/stm32/uart_driver.hpp"
#include "peripheral_bringup.hpp"
#include "pin_map.hpp"
#include "px4io_pwm_out.hpp"

namespace jihad::boards::mpilot_h753 {

namespace {

constexpr std::uint32_t kFdcanKernelHz = 16'000'000U;

constexpr std::uint32_t packed_pin(PinDesc pin) noexcept {
  return platform::stm32::gpio::make_pin(static_cast<unsigned>(pin.port),
                                         static_cast<unsigned>(pin.pin));
}

struct ChipSelectContext {
  platform::stm32::gpio::StmGpioDriver *gpio;
  std::uint32_t pin;
};

void toggle_chip_select(bool asserted, void *user) {
  auto *context = static_cast<ChipSelectContext *>(user);
  if (context != nullptr && context->gpio != nullptr) {
    (void)context->gpio->set(context->pin, !asserted);
  }
}

platform::stm32::spi::DriverConfig
spi_config(std::uint32_t base, ChipSelectContext *chip_select) noexcept {
  return {
      base,
      SPI123_KERNEL_HZ,
      &toggle_chip_select,
      chip_select,
  };
}

platform::stm32::spi::DriverConfig
spi5_config(ChipSelectContext *chip_select) noexcept {
  return {
      platform::stm32::spi::kSpi5BaseH7,
      SPI5_KERNEL_HZ,
      &toggle_chip_select,
      chip_select,
  };
}

constexpr platform::stm32::i2c::DriverConfig kI2c1Config{
    platform::stm32::i2c::kI2c1BaseH7,
    I2C12_KERNEL_HZ,
};
constexpr platform::stm32::i2c::DriverConfig kI2c2Config{
    platform::stm32::i2c::kI2c2BaseH7,
    I2C12_KERNEL_HZ,
};
constexpr platform::stm32::i2c::DriverConfig kI2c4Config{
    platform::stm32::i2c::kI2c4BaseH7,
    I2C4_KERNEL_HZ,
};
constexpr platform::stm32::uart::DriverConfig kUart4Config{
    platform::stm32::uart::kUart4BaseH7,
    UART_KERNEL_HZ,
};
constexpr platform::stm32::uart::DriverConfig kUart5Config{
    platform::stm32::uart::kUart5BaseH7,
    UART_KERNEL_HZ,
};
constexpr platform::stm32::uart::DriverConfig kUsart3Config{
    platform::stm32::uart::kUsart3BaseH7,
    UART_KERNEL_HZ,
};
constexpr platform::stm32::uart::DriverConfig kUart7Config{
    platform::stm32::uart::kUart7BaseH7,
    UART_KERNEL_HZ,
};
constexpr platform::stm32::uart::DriverConfig kUsart6Config{
    platform::stm32::uart::kUsart6BaseH7,
    UART_KERNEL_HZ,
};
constexpr platform::stm32::uart::DriverConfig kUart8Config{
    platform::stm32::uart::kUart8BaseH7,
    UART_KERNEL_HZ,
};
constexpr platform::stm32::fdcan::DriverConfig kFdcan1Config{
    platform::stm32::fdcan::kFdcan1BaseH7, 0U, kFdcanKernelHz, 875U, true,
};
constexpr platform::stm32::fdcan::DriverConfig kFdcan2Config{
    platform::stm32::fdcan::kFdcan2BaseH7, 1U, kFdcanKernelHz, 688U, false,
};
constexpr platform::stm32::mdio::DriverConfig kMdioConfig{
    platform::stm32::mdio::kEthBaseH7,
    platform::stm32::mdio::kAddressClockDiv124,
    100'000U,
};

class Stm32MpilotSensorBusFactory final : public SensorBusFactory {
public:
  Stm32MpilotSensorBusFactory() noexcept
      : spi1_cs_{&gpio_, packed_pin(SPI1_ICM45686_CS)},
        spi2_cs_{&gpio_, packed_pin(SPI2_IIM42652_CS)},
        spi3_cs_{&gpio_, packed_pin(SPI3_LINS_CS)}, spi5_cs_{&gpio_,
                                                             packed_pin(
                                                                 SPI5_FRAM_CS)},
        spi1_{spi_config(platform::stm32::spi::kSpi1BaseH7, &spi1_cs_)},
        spi2_{spi_config(platform::stm32::spi::kSpi2BaseH7, &spi2_cs_)},
        spi3_{spi_config(platform::stm32::spi::kSpi3BaseH7, &spi3_cs_)},
        spi5_{spi5_config(&spi5_cs_)},
        dwt_{SYSCLK_HZ}, i2c1_{kI2c1Config}, i2c2_{kI2c2Config},
        i2c4_{kI2c4Config}, uart5_{kUart5Config}, uart4_{kUart4Config},
        usart3_{kUsart3Config}, uart7_{kUart7Config}, uart6_{kUsart6Config},
        uart8_{kUart8Config}, fdcan1_{kFdcan1Config},
        fdcan2_{kFdcan2Config}, mdio_{kMdioConfig},
        px4io_pwm_{&uart6_} {}

  hal::ISpi *open_spi(SpiBus bus) noexcept override {
    if (!ensure_sensor_power()) {
      return nullptr;
    }
    switch (bus) {
    case SpiBus::Spi1_Icm45686:
      return prepare_spi(spi1_, spi1_cs_) ? &spi1_ : nullptr;
    case SpiBus::Spi2_Iim42652:
      return prepare_spi(spi2_, spi2_cs_) ? &spi2_ : nullptr;
    case SpiBus::Spi3_Lins688bf:
      return prepare_spi(spi3_, spi3_cs_) ? &spi3_ : nullptr;
    case SpiBus::Spi5_ConfigFram:
      return prepare_spi(spi5_, spi5_cs_) ? &spi5_ : nullptr;
    }
    return nullptr;
  }

  hal::II2c *open_i2c(I2cBus bus) noexcept override {
    if (!ensure_sensor_power()) {
      return nullptr;
    }
    switch (bus) {
    case I2cBus::I2c1_PowerPm1:
      return &i2c1_;
    case I2cBus::I2c2_BaroAndPowerPm2:
      return &i2c2_;
    case I2cBus::I2c4_Mag:
      return prepare_i2c4_bus() ? &i2c4_ : nullptr;
    }
    return nullptr;
  }

  hal::ISerial *open_uart(UartBus bus) noexcept override {
    if (bus == UartBus::Uart5_GpsPrimary || bus == UartBus::Uart5_Telemetry) {
      return ensure_peripherals() ? &uart5_ : nullptr;
    }
    if (bus == UartBus::Usart6_Px4Io) {
      return ensure_px4io_peripheral() ? &uart6_ : nullptr;
    }
    if (bus == UartBus::Uart8_Seeker) {
      return ensure_seeker_peripheral() ? &uart8_ : nullptr;
    }
    if (!ensure_actuator_peripherals()) {
      return nullptr;
    }
    switch (bus) {
    case UartBus::Uart5_GpsPrimary:
    case UartBus::Uart5_Telemetry:
      return nullptr;
    case UartBus::Uart4_Ac160CommandAndReturn:
      return &uart4_;
    case UartBus::Usart3_Ac160Feedback:
      return &usart3_;
    case UartBus::Uart7_Ac160Feedback:
      return &uart7_;
    case UartBus::Usart6_Px4Io:
    case UartBus::Uart8_Seeker:
      return nullptr;
    }
    return nullptr;
  }

  hal::ICanBus *open_can(CanBus bus) noexcept override {
    switch (bus) {
    case CanBus::Fdcan1_DronecanGps:
    case CanBus::Fdcan1_Servo:
      return ensure_fdcan1_peripheral() ? &fdcan1_ : nullptr;
    case CanBus::Fdcan2_FuzePresence:
      return ensure_fdcan2_peripheral() ? &fdcan2_ : nullptr;
    }
    return nullptr;
  }

  hal::IMdio *open_mdio() noexcept override {
    return ensure_ethernet_peripheral() ? &mdio_ : nullptr;
  }

  hal::IPwmOut *open_pwm() noexcept override {
    return ensure_px4io_peripheral() ? &px4io_pwm_ : nullptr;
  }

  void delay_us(std::uint32_t duration_us) noexcept override {
    if (!dwt_.is_enabled() && !ensure_timing()) {
      return;
    }
    std::uint64_t remaining_cycles = (static_cast<std::uint64_t>(duration_us) *
                                      static_cast<std::uint64_t>(SYSCLK_HZ)) /
                                     1'000'000ULL;
    while (remaining_cycles != 0U) {
      const std::uint32_t chunk =
          remaining_cycles > 0x7FFFFFFFULL
              ? 0x7FFFFFFFU
              : static_cast<std::uint32_t>(remaining_cycles);
      const std::uint32_t start = dwt_.cycles();
      while (static_cast<std::uint32_t>(dwt_.cycles() - start) < chunk) {
      }
      remaining_cycles -= chunk;
    }
  }

  std::uint64_t timestamp_us() noexcept override {
    if (!ensure_timing()) {
      return 0U;
    }
    const std::uint32_t current = dwt_.cycles();
    if (!timestamp_started_) {
      timestamp_started_ = true;
      timestamp_last_cycles_ = current;
      return 0U;
    }
    timestamp_total_cycles_ +=
        static_cast<std::uint32_t>(current - timestamp_last_cycles_);
    timestamp_last_cycles_ = current;
    return (timestamp_total_cycles_ * 1'000'000ULL) /
           static_cast<std::uint64_t>(SYSCLK_HZ);
  }

  PeripheralBringupStatus peripheral_status() const noexcept {
    return peripheral_bringup_status_;
  }

  PeripheralBringupStatus ethernet_peripheral_status() const noexcept {
    return ethernet_bringup_status_;
  }

  PeripheralBringupStatus seeker_peripheral_status() const noexcept {
    return seeker_bringup_status_;
  }

private:
  bool ensure_peripherals() noexcept {
    if (!peripheral_bringup_attempted_) {
      peripheral_bringup_attempted_ = true;
      peripheral_bringup_status_ = sensor_peripheral_bringup();
    }
    return peripheral_bringup_status_ == PeripheralBringupStatus::Ok;
  }

  bool ensure_timing() noexcept { return dwt_.is_enabled() || dwt_.enable(); }

  bool ensure_sensor_power() noexcept {
    if (!ensure_peripherals() || !ensure_timing()) {
      return false;
    }
    if (!sensor_power_settled_) {
      // The electrically verified donor firmware waits 300 ms after enabling
      // the mPilot sensor rails before issuing the first SPI/I2C transaction.
      // Keep that board-level POR contract here: the physical BMM150 NACKed
      // its very first power-control write when the shorter 10 ms substitute
      // was used.  The delay is paid once during boot only.
      delay_us(300'000U);
      sensor_power_settled_ = true;
    }
    return true;
  }

  bool ensure_actuator_peripherals() noexcept {
    if (!actuator_bringup_attempted_) {
      actuator_bringup_attempted_ = true;
      actuator_bringup_status_ = actuator_peripheral_bringup();
    }
    return actuator_bringup_status_ == PeripheralBringupStatus::Ok;
  }

  bool ensure_fdcan1_peripheral() noexcept {
    if (!fdcan1_bringup_attempted_) {
      fdcan1_bringup_attempted_ = true;
      fdcan1_bringup_status_ = fdcan1_peripheral_bringup();
    }
    return fdcan1_bringup_status_ == PeripheralBringupStatus::Ok;
  }

  bool ensure_fdcan2_peripheral() noexcept {
    if (!fdcan2_bringup_attempted_) {
      fdcan2_bringup_attempted_ = true;
      fdcan2_bringup_status_ = fdcan2_peripheral_bringup();
    }
    return fdcan2_bringup_status_ == PeripheralBringupStatus::Ok;
  }

  bool ensure_px4io_peripheral() noexcept {
    if (!px4io_bringup_attempted_) {
      px4io_bringup_attempted_ = true;
      px4io_bringup_status_ = px4io_peripheral_bringup();
    }
    return px4io_bringup_status_ == PeripheralBringupStatus::Ok;
  }

  bool ensure_ethernet_peripheral() noexcept {
    if (!ethernet_bringup_attempted_) {
      ethernet_bringup_attempted_ = true;
      ethernet_bringup_status_ = ethernet_phy_peripheral_bringup();
    }
    return ethernet_bringup_status_ == PeripheralBringupStatus::Ok;
  }

  bool ensure_seeker_peripheral() noexcept {
    if (!seeker_bringup_attempted_) {
      seeker_bringup_attempted_ = true;
      seeker_bringup_status_ = seeker_peripheral_bringup();
    }
    return seeker_bringup_status_ == PeripheralBringupStatus::Ok;
  }

  bool prepare_spi(platform::stm32::spi::StmSpiDriver &,
                   ChipSelectContext &chip_select) noexcept {
    const auto configured = gpio_.configure(
        chip_select.pin, hal::GpioDirection::OUTPUT, hal::GpioPull::NONE);
    if (configured != hal::HalStatus::OK) {
      return false;
    }
    return gpio_.set(chip_select.pin, true) == hal::HalStatus::OK;
  }

  bool prepare_i2c4_bus() noexcept {
    if (i2c4_recovery_attempted_) {
      return i2c4_recovery_ok_;
    }
    i2c4_recovery_attempted_ = true;
    if (!ensure_timing()) {
      return false;
    }

    const std::uint32_t scl = packed_pin(I2C4_SCL);
    const std::uint32_t sda = packed_pin(I2C4_SDA);
    bool scl_high = false;
    bool sda_high = false;
    const bool lines_readable =
        gpio_.get(scl, &scl_high) == hal::HalStatus::OK &&
        gpio_.get(sda, &sda_high) == hal::HalStatus::OK;
    if (lines_readable && scl_high && sda_high) {
      // Healthy idle bus: preserve the donor-proven AF4/open-drain setup.
      // The reference only escalates to a bus clear after an actual failure;
      // clearing a healthy bus here caused the first BMM150 START to NACK.
      i2c4_recovery_ok_ = true;
      return true;
    }

    // A reset can leave BMM150 mid-byte with SDA held low. Only in that
    // measured condition, disable the I2C state machine, issue the bounded
    // nine clocks and an explicit STOP, then restore AF4.
    (void)i2c4_.close();
    if (gpio_.set(scl, true) != hal::HalStatus::OK ||
        gpio_.set(sda, true) != hal::HalStatus::OK ||
        gpio_.configure(scl, hal::GpioDirection::OUTPUT,
                        hal::GpioPull::UP) != hal::HalStatus::OK ||
        gpio_.configure(sda, hal::GpioDirection::OUTPUT,
                        hal::GpioPull::UP) != hal::HalStatus::OK) {
      return false;
    }

    delay_us(5U);
    for (std::uint8_t pulse = 0U; pulse < 9U; ++pulse) {
      if (gpio_.set(scl, false) != hal::HalStatus::OK) {
        return false;
      }
      delay_us(5U);
      if (gpio_.set(scl, true) != hal::HalStatus::OK) {
        return false;
      }
      delay_us(5U);
    }
    if (gpio_.set(sda, false) != hal::HalStatus::OK) {
      return false;
    }
    delay_us(5U);
    if (gpio_.set(scl, true) != hal::HalStatus::OK) {
      return false;
    }
    delay_us(5U);
    if (gpio_.set(sda, true) != hal::HalStatus::OK) {
      return false;
    }
    delay_us(5U);

    peripheral_bringup_status_ = sensor_peripheral_bringup();
    if (peripheral_bringup_status_ != PeripheralBringupStatus::Ok) {
      return false;
    }
    // Let the external pull-ups settle after switching back to AF4 before
    // the first START condition.
    delay_us(100U);
    scl_high = false;
    sda_high = false;
    i2c4_recovery_ok_ =
        gpio_.get(scl, &scl_high) == hal::HalStatus::OK &&
        gpio_.get(sda, &sda_high) == hal::HalStatus::OK && scl_high &&
        sda_high;
    return i2c4_recovery_ok_;
  }

  platform::stm32::gpio::StmGpioDriver gpio_;
  ChipSelectContext spi1_cs_;
  ChipSelectContext spi2_cs_;
  ChipSelectContext spi3_cs_;
  ChipSelectContext spi5_cs_;
  platform::stm32::spi::StmSpiDriver spi1_;
  platform::stm32::spi::StmSpiDriver spi2_;
  platform::stm32::spi::StmSpiDriver spi3_;
  platform::stm32::spi::StmSpiDriver spi5_;
  platform::stm32::dwt::Dwt dwt_;
  platform::stm32::i2c::StmI2cDriver i2c1_;
  platform::stm32::i2c::StmI2cDriver i2c2_;
  platform::stm32::i2c::StmI2cDriver i2c4_;
  platform::stm32::uart::StmUartDriver uart5_;
  platform::stm32::uart::StmUartDriver uart4_;
  platform::stm32::uart::StmUartDriver usart3_;
  platform::stm32::uart::StmUartDriver uart7_;
  platform::stm32::uart::StmUartDriver uart6_;
  platform::stm32::uart::StmUartDriver uart8_;
  platform::stm32::fdcan::FdcanDriver fdcan1_;
  platform::stm32::fdcan::FdcanDriver fdcan2_;
  platform::stm32::mdio::Stm32H7Mdio mdio_;
  Px4IoPwmOut px4io_pwm_;
  bool peripheral_bringup_attempted_{false};
  PeripheralBringupStatus peripheral_bringup_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool actuator_bringup_attempted_{false};
  PeripheralBringupStatus actuator_bringup_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool fdcan1_bringup_attempted_{false};
  PeripheralBringupStatus fdcan1_bringup_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool fdcan2_bringup_attempted_{false};
  PeripheralBringupStatus fdcan2_bringup_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool px4io_bringup_attempted_{false};
  PeripheralBringupStatus px4io_bringup_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool ethernet_bringup_attempted_{false};
  PeripheralBringupStatus ethernet_bringup_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool seeker_bringup_attempted_{false};
  PeripheralBringupStatus seeker_bringup_status_{
      PeripheralBringupStatus::MmioUnavailable};
  bool i2c4_recovery_attempted_{false};
  bool i2c4_recovery_ok_{false};
  bool sensor_power_settled_{false};
  bool timestamp_started_{false};
  std::uint32_t timestamp_last_cycles_{0U};
  std::uint64_t timestamp_total_cycles_{0U};
};

[[maybe_unused]] Stm32MpilotSensorBusFactory &factory_singleton() noexcept {
  static Stm32MpilotSensorBusFactory
      factory; // allow-nondeterminism: stateless BSP singleton, pre-scheduler
  return factory;
}

} // namespace

SensorBusFactory *production_sensor_bus_factory() noexcept {
  return &factory_singleton();
}

PeripheralBringupStatus production_sensor_peripheral_status() noexcept {
  return factory_singleton().peripheral_status();
}

PeripheralBringupStatus production_seeker_peripheral_status() noexcept {
  return factory_singleton().seeker_peripheral_status();
}

void ethernet_delay_us(std::uint32_t duration_us, void *user) {
  auto *factory = static_cast<SensorBusFactory *>(user);
  if (factory != nullptr) {
    factory->delay_us(duration_us);
  }
}

hal::IEthernetPhy *production_ethernet_phy() noexcept {
  auto &factory = factory_singleton();
  hal::IMdio *mdio = factory.open_mdio();
  if (mdio == nullptr) {
    return nullptr;
  }
  static const drivers::ethernet::lan8742::Config config{
      0U, 10'000U, 1'000U, 1'000U, &ethernet_delay_us, &factory};
  static drivers::ethernet::lan8742::Driver driver{
      mdio, config}; // allow-nondeterminism: one populated onboard PHY
  return &driver;
}

PeripheralBringupStatus production_ethernet_peripheral_status() noexcept {
  return factory_singleton().ethernet_peripheral_status();
}

} // namespace jihad::boards::mpilot_h753
