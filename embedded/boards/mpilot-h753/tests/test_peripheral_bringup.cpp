// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-BRD-002 SR-BRD-013 SR-HW-MPILOT-SENSOR-BUS-001

#include <array>
#include <cstddef>
#include <cstdint>

#include <gtest/gtest.h>

#include "../peripheral_bringup.hpp"

namespace {

namespace brd = jihad::boards::mpilot_h753;

struct RegisterValue {
  std::uint32_t address{0U};
  std::uint32_t value{0U};
  bool occupied{false};

  bool operator==(const RegisterValue &other) const noexcept {
    return address == other.address && value == other.value &&
           occupied == other.occupied;
  }
};

struct MockMmio {
  std::array<RegisterValue, 96U> registers{};
  std::uint32_t write_count{0U};
  std::uint32_t stuck_address{0U};
  std::uint32_t stuck_zero_mask{0U};

  std::uint32_t get(std::uint32_t address) const noexcept {
    for (const auto &entry : registers) {
      if (entry.occupied && entry.address == address) {
        return entry.value;
      }
    }
    return 0U;
  }

  void set(std::uint32_t address, std::uint32_t value) noexcept {
    for (auto &entry : registers) {
      if (entry.occupied && entry.address == address) {
        entry.value = value;
        return;
      }
    }
    for (auto &entry : registers) {
      if (!entry.occupied) {
        entry = RegisterValue{address, value, true};
        return;
      }
    }
  }
};

void write_register(std::uint32_t address, std::uint32_t value, void *user) {
  auto *mmio = static_cast<MockMmio *>(user);
  ++mmio->write_count;
  mmio->set(address, value);
}

std::uint32_t read_register(std::uint32_t address, void *user) {
  const auto *mmio = static_cast<const MockMmio *>(user);
  const std::uint32_t value = mmio->get(address);
  return address == mmio->stuck_address ? (value & ~mmio->stuck_zero_mask)
                                        : value;
}

brd::PeripheralMmioAccess access_for(MockMmio &mmio) noexcept {
  return {&write_register, &read_register, &mmio};
}

constexpr std::uint32_t gpio_base(unsigned port) noexcept {
  return 0x58020000U + (static_cast<std::uint32_t>(port) * 0x400U);
}

std::uint32_t two_bit_field(const MockMmio &mmio, unsigned port, unsigned pin,
                            std::uint32_t offset) noexcept {
  return (mmio.get(gpio_base(port) + offset) >> (pin * 2U)) & 0x3U;
}

std::uint32_t one_bit_field(const MockMmio &mmio, unsigned port, unsigned pin,
                            std::uint32_t offset) noexcept {
  return (mmio.get(gpio_base(port) + offset) >> pin) & 0x1U;
}

std::uint32_t alternate_function(const MockMmio &mmio, unsigned port,
                                 unsigned pin) noexcept {
  const std::uint32_t offset = pin < 8U ? 0x20U : 0x24U;
  return (mmio.get(gpio_base(port) + offset) >> ((pin & 7U) * 4U)) & 0xFU;
}

void expect_pin(const MockMmio &mmio, unsigned port, unsigned pin,
                std::uint32_t af, std::uint32_t output_type,
                std::uint32_t speed, std::uint32_t pull) {
  EXPECT_EQ(two_bit_field(mmio, port, pin, 0x00U), 2U);
  EXPECT_EQ(one_bit_field(mmio, port, pin, 0x04U), output_type);
  EXPECT_EQ(two_bit_field(mmio, port, pin, 0x08U), speed);
  EXPECT_EQ(two_bit_field(mmio, port, pin, 0x0CU), pull);
  EXPECT_EQ(alternate_function(mmio, port, pin), af);
}

void expect_high_output(const MockMmio &mmio, unsigned port, unsigned pin) {
  EXPECT_EQ(two_bit_field(mmio, port, pin, 0x00U), 1U);
  EXPECT_EQ(one_bit_field(mmio, port, pin, 0x04U), 0U);
  EXPECT_EQ(two_bit_field(mmio, port, pin, 0x08U), 0U);
  EXPECT_EQ(two_bit_field(mmio, port, pin, 0x0CU), 0U);
  EXPECT_EQ(one_bit_field(mmio, port, pin, 0x14U), 1U);
}

TEST(MpilotPeripheralBringup, ProgramsExactRccClockMasks) {
  MockMmio mmio{};
  mmio.set(0x580244E0U, 0x80000000U);
  mmio.set(0x580244E8U, 0x80000000U);
  mmio.set(0x580244F0U, 0x80000000U);
  mmio.set(0x580244F4U, 0x80000000U);

  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.get(0x580244E0U), 0x800001FFU);
  EXPECT_EQ(mmio.get(0x580244E8U), 0x8070C000U);
  EXPECT_EQ(mmio.get(0x580244F0U), 0x80101000U);
  EXPECT_EQ(mmio.get(0x580244F4U), 0x80000080U);
  EXPECT_EQ(mmio.get(0x58024450U) & 0x00077000U, 0U);
  EXPECT_EQ(mmio.get(0x58024454U) & 0x00003000U, 0U);
  EXPECT_EQ(mmio.get(0x58024458U) & 0x00000300U, 0x00000200U);
}

TEST(MpilotPeripheralBringup, EnablesAllFourRc06SensorRailsBeforeUse) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  expect_high_output(mmio, 8U, 11U); // PI11 SENSORS1_EN
  expect_high_output(mmio, 5U, 4U);  // PF4  SENSORS2_EN
  expect_high_output(mmio, 4U, 7U);  // PE7  SENSORS3_EN
  expect_high_output(mmio, 6U, 8U);  // PG8  SENSORS4_EN
  expect_high_output(mmio, 8U, 8U);  // PI8  LINS CS2 inactive
  expect_high_output(mmio, 7U, 15U); // PH15 BMM150 I2C mode (CSB high)
}

TEST(MpilotPeripheralBringup, FailsLoudlyWhenI2c4HsiSelectIsStuck) {
  MockMmio mmio{};
  mmio.stuck_address = 0x58024458U;
  mmio.stuck_zero_mask = 0x00000200U;
  EXPECT_EQ(
      brd::configure_sensor_peripherals(access_for(mmio)),
      brd::PeripheralBringupStatus::SensorKernelClockSelectReadbackFailed);
  EXPECT_EQ(mmio.write_count, 34U);
}

TEST(MpilotPeripheralBringup, ProgramsEveryDonorSpiPinExactly) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  // SPI1: PA5/PG9/PB5 AF5.
  expect_pin(mmio, 0U, 5U, 5U, 0U, 3U, 0U);
  expect_pin(mmio, 6U, 9U, 5U, 0U, 3U, 0U);
  expect_pin(mmio, 1U, 5U, 5U, 0U, 3U, 0U);
  // SPI2: PI1/PI2/PI3 AF5.
  expect_pin(mmio, 8U, 1U, 5U, 0U, 3U, 0U);
  expect_pin(mmio, 8U, 2U, 5U, 0U, 3U, 0U);
  expect_pin(mmio, 8U, 3U, 5U, 0U, 3U, 0U);
  // SPI3: PC10/PC11 AF6, PB2 AF7.
  expect_pin(mmio, 2U, 10U, 6U, 0U, 3U, 0U);
  expect_pin(mmio, 2U, 11U, 6U, 0U, 3U, 0U);
  expect_pin(mmio, 1U, 2U, 7U, 0U, 3U, 0U);
  // SPI5: PF7/PH7/PF11 AF5.
  expect_pin(mmio, 5U, 7U, 5U, 0U, 3U, 0U);
  expect_pin(mmio, 7U, 7U, 5U, 0U, 3U, 0U);
  expect_pin(mmio, 5U, 11U, 5U, 0U, 3U, 0U);
}

TEST(MpilotPeripheralBringup, ProgramsEveryDonorI2cPinExactly) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  // I2C1 PB8/PB9 and I2C2 PF1/PF0: AF4, OD, no pull, very high.
  expect_pin(mmio, 1U, 8U, 4U, 1U, 3U, 0U);
  expect_pin(mmio, 1U, 9U, 4U, 1U, 3U, 0U);
  expect_pin(mmio, 5U, 1U, 4U, 1U, 3U, 0U);
  expect_pin(mmio, 5U, 0U, 4U, 1U, 3U, 0U);
  // I2C4 PF14/PF15: donor-proven pull-up and low-speed exception.
  expect_pin(mmio, 5U, 14U, 4U, 1U, 0U, 1U);
  expect_pin(mmio, 5U, 15U, 4U, 1U, 0U, 1U);
}

TEST(MpilotPeripheralBringup, ProgramsPrimaryGpsUart5PinsExactly) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  // UART5 RX PD2 and TX PC12 are AF8, push-pull, no-pull, very-high.
  expect_pin(mmio, 3U, 2U, 8U, 0U, 3U, 0U);
  expect_pin(mmio, 2U, 12U, 8U, 0U, 3U, 0U);
}

TEST(MpilotPeripheralBringup, ProgramsOptionalSeekerUart8PinsExactly) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_seeker_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.get(0x580244E0U), 1U << 4U);  // GPIOE
  EXPECT_EQ(mmio.get(0x580244E8U), 1U << 31U); // UART8
  expect_pin(mmio, 4U, 0U, 8U, 0U, 3U, 0U);   // PE0 RX
  expect_pin(mmio, 4U, 1U, 8U, 0U, 3U, 0U);   // PE1 TX
  EXPECT_EQ(mmio.write_count, 12U);
}

TEST(MpilotPeripheralBringup, SeekerUart8FailsLoudlyOnClockReadback) {
  MockMmio mmio{};
  mmio.stuck_address = 0x580244E8U;
  mmio.stuck_zero_mask = 1U << 31U;
  EXPECT_EQ(brd::configure_seeker_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::RccApb1lReadbackFailed);
  EXPECT_EQ(mmio.write_count, 2U);
}

TEST(MpilotPeripheralBringup, ProgramsAc160UartFabricExactly) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_actuator_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.get(0x580244E0U), 0x000000B8U); // GPIOD/E/F/H
  EXPECT_EQ(mmio.get(0x580244E8U), 0x400C0000U); // USART3/UART4/UART7
  expect_pin(mmio, 7U, 13U, 8U, 0U, 3U, 0U);
  expect_pin(mmio, 7U, 14U, 8U, 0U, 3U, 0U);
  expect_pin(mmio, 3U, 8U, 7U, 0U, 3U, 0U);
  expect_pin(mmio, 3U, 9U, 7U, 0U, 3U, 0U);
  expect_pin(mmio, 4U, 8U, 7U, 0U, 3U, 0U);
  expect_pin(mmio, 5U, 6U, 7U, 0U, 3U, 0U);
  EXPECT_EQ(mmio.write_count, 32U);
}

TEST(MpilotPeripheralBringup, ProgramsFdcan1GpsFabricExactly) {
  MockMmio mmio{};
  mmio.set(0x58024450U, 0xAFFFFFFFU);
  ASSERT_EQ(brd::configure_fdcan1_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.get(0x580244E0U), 1U << 3U);
  EXPECT_EQ(mmio.get(0x580244ECU), 1U << 8U);
  EXPECT_EQ(mmio.get(0x58024450U) & (3U << 28U), 0U);
  EXPECT_EQ(mmio.get(0x58024450U) & ~(3U << 28U), 0xAFFFFFFFU & ~(3U << 28U));
  expect_pin(mmio, 3U, 0U, 9U, 0U, 3U, 0U);
  expect_pin(mmio, 3U, 1U, 9U, 0U, 3U, 0U);
  EXPECT_EQ(mmio.write_count, 13U);
}

TEST(MpilotPeripheralBringup, ProgramsFdcan2PresenceFabricExactly) {
  MockMmio mmio{};
  mmio.set(0x58024450U, 0xAFFFFFFFU);
  ASSERT_EQ(brd::configure_fdcan2_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.get(0x580244E0U), 1U << 1U); // GPIOB
  EXPECT_EQ(mmio.get(0x580244ECU), 1U << 8U); // shared FDCAN clock gate
  EXPECT_EQ(mmio.get(0x58024450U) & (3U << 28U), 0U); // 16 MHz HSE
  expect_pin(mmio, 1U, 12U, 9U, 0U, 3U, 0U);
  expect_pin(mmio, 1U, 13U, 9U, 0U, 3U, 0U);
  EXPECT_EQ(mmio.write_count, 13U);
}

TEST(MpilotPeripheralBringup, ProgramsPx4IoUsart6FabricExactly) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_px4io_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.get(0x580244E0U), 1U << 2U); // GPIOC
  EXPECT_EQ(mmio.get(0x580244F0U), 1U << 5U); // USART6
  expect_pin(mmio, 2U, 6U, 7U, 0U, 3U, 0U);
  expect_pin(mmio, 2U, 7U, 7U, 0U, 3U, 0U);
  EXPECT_EQ(mmio.write_count, 12U);
}

TEST(MpilotPeripheralBringup, ProgramsFixedLan8742RmiiFabricExactly) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_ethernet_phy_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.get(0x580244E0U), 0x00000047U);               // GPIO A/B/C/G
  EXPECT_EQ(mmio.get(0x580244F4U), 0x00000002U);               // SYSCFG
  EXPECT_EQ(mmio.get(0x58000404U) & 0x00E00000U, 0x00800000U); // RMII
  EXPECT_EQ(mmio.get(0x580244D8U), 0x00038000U); // MAC/TX/RX clocks

  expect_high_output(mmio, 6U, 15U);          // PG15 active-high PHY power
  expect_pin(mmio, 0U, 1U, 11U, 0U, 3U, 0U);  // REF_CLK
  expect_pin(mmio, 0U, 2U, 11U, 0U, 3U, 0U);  // MDIO
  expect_pin(mmio, 0U, 7U, 11U, 0U, 3U, 0U);  // CRS_DV
  expect_pin(mmio, 2U, 1U, 11U, 0U, 3U, 0U);  // MDC
  expect_pin(mmio, 2U, 4U, 11U, 0U, 3U, 0U);  // RXD0
  expect_pin(mmio, 2U, 5U, 11U, 0U, 3U, 0U);  // RXD1
  expect_pin(mmio, 1U, 11U, 11U, 0U, 3U, 0U); // TX_EN
  expect_pin(mmio, 6U, 13U, 11U, 0U, 3U, 0U); // TXD0
  expect_pin(mmio, 6U, 12U, 11U, 0U, 3U, 0U); // corrected TXD1
  EXPECT_EQ(mmio.write_count, 54U);
}

TEST(MpilotPeripheralBringup, Lan8742FailsLoudlyOnRmiiMuxReadback) {
  MockMmio mmio{};
  mmio.stuck_address = 0x58000404U;
  mmio.stuck_zero_mask = 0x00E00000U;
  EXPECT_EQ(brd::configure_ethernet_phy_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::SyscfgEthernetModeReadbackFailed);
}

TEST(MpilotPeripheralBringup, Fdcan1FailsLoudlyOnApb1hReadback) {
  MockMmio mmio{};
  mmio.stuck_address = 0x580244ECU;
  mmio.stuck_zero_mask = 1U << 8U;
  EXPECT_EQ(brd::configure_fdcan1_peripheral(access_for(mmio)),
            brd::PeripheralBringupStatus::RccApb1hReadbackFailed);
}

TEST(MpilotPeripheralBringup, Ac160UartFabricFailsOnClockReadback) {
  MockMmio mmio{};
  mmio.stuck_address = 0x580244E8U;
  mmio.stuck_zero_mask = 1U << 18U;
  EXPECT_EQ(brd::configure_actuator_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::RccApb1lReadbackFailed);
  EXPECT_EQ(mmio.write_count, 2U);
}

TEST(MpilotPeripheralBringup, PreservesUnrelatedRegisterFields) {
  MockMmio mmio{};
  // PA0 is unrelated to all configured sensor-bus pins.
  mmio.set(gpio_base(0U) + 0x00U, 0x00000003U);
  mmio.set(gpio_base(0U) + 0x04U, 0x00000001U);
  mmio.set(gpio_base(0U) + 0x08U, 0x00000002U);
  mmio.set(gpio_base(0U) + 0x0CU, 0x00000001U);
  mmio.set(gpio_base(0U) + 0x20U, 0x0000000AU);

  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);
  EXPECT_EQ(two_bit_field(mmio, 0U, 0U, 0x00U), 3U);
  EXPECT_EQ(one_bit_field(mmio, 0U, 0U, 0x04U), 1U);
  EXPECT_EQ(two_bit_field(mmio, 0U, 0U, 0x08U), 2U);
  EXPECT_EQ(two_bit_field(mmio, 0U, 0U, 0x0CU), 1U);
  EXPECT_EQ(alternate_function(mmio, 0U, 0U), 10U);
}

TEST(MpilotPeripheralBringup, IsBoundedAndIdempotent) {
  MockMmio mmio{};
  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);
  EXPECT_EQ(mmio.write_count, 137U);

  const auto first_registers = mmio.registers;
  ASSERT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::Ok);
  EXPECT_EQ(mmio.write_count, 274U);
  EXPECT_EQ(mmio.registers, first_registers);
}

TEST(MpilotPeripheralBringup, FailsLoudlyForMissingAccessors) {
  const brd::PeripheralMmioAccess no_writer{nullptr, &read_register, nullptr};
  const brd::PeripheralMmioAccess no_reader{&write_register, nullptr, nullptr};
  EXPECT_EQ(brd::configure_sensor_peripherals(no_writer),
            brd::PeripheralBringupStatus::InvalidAccessors);
  EXPECT_EQ(brd::configure_sensor_peripherals(no_reader),
            brd::PeripheralBringupStatus::InvalidAccessors);
}

TEST(MpilotPeripheralBringup, FailsLoudlyWhenRccReadbackIsStuck) {
  MockMmio mmio{};
  mmio.stuck_address = 0x580244E0U;
  mmio.stuck_zero_mask = 0x00000001U;
  EXPECT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::RccAhb4ReadbackFailed);
  EXPECT_EQ(mmio.write_count, 1U);
}

TEST(MpilotPeripheralBringup, FailsLoudlyWhenGpioReadbackIsStuck) {
  MockMmio mmio{};
  // First configured pin is PA5; force its MODER field to remain input.
  mmio.stuck_address = 0x58020000U;
  mmio.stuck_zero_mask = 0x00000C00U;
  EXPECT_EQ(brd::configure_sensor_peripherals(access_for(mmio)),
            brd::PeripheralBringupStatus::GpioModeReadbackFailed);
  EXPECT_EQ(mmio.write_count, 42U);
}

#if !defined(__ARM_ARCH) && !defined(__ARM_ARCH_7EM__)
TEST(MpilotPeripheralBringup, ProductionEntryPointFailsOnHost) {
  EXPECT_EQ(brd::sensor_peripheral_bringup(),
            brd::PeripheralBringupStatus::MmioUnavailable);
  EXPECT_EQ(brd::seeker_peripheral_bringup(),
            brd::PeripheralBringupStatus::MmioUnavailable);
  EXPECT_EQ(brd::actuator_peripheral_bringup(),
            brd::PeripheralBringupStatus::MmioUnavailable);
  EXPECT_EQ(brd::px4io_peripheral_bringup(),
            brd::PeripheralBringupStatus::MmioUnavailable);
  EXPECT_EQ(brd::fdcan2_peripheral_bringup(),
            brd::PeripheralBringupStatus::MmioUnavailable);
  EXPECT_EQ(brd::ethernet_phy_peripheral_bringup(),
            brd::PeripheralBringupStatus::MmioUnavailable);
}
#endif

} // namespace
