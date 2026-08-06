// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001

#include <gtest/gtest.h>

#include <cstdint>
#include <unordered_map>

#include "boards/micoair-h743/peripheral_bringup.hpp"

namespace mic = jihad::boards::micoair_h743;

namespace {

constexpr std::uint32_t kRccBase = 0x58024400U;
constexpr std::uint32_t kRccD2Ccip1r = kRccBase + 0x4CU;
constexpr std::uint32_t kRccAhb4Enr = kRccBase + 0xE0U;
constexpr std::uint32_t kRccApb1lEnr = kRccBase + 0xE8U;
constexpr std::uint32_t kRccApb1hEnr = kRccBase + 0xECU;
constexpr std::uint32_t kRccApb2Enr = kRccBase + 0xF0U;
constexpr std::uint32_t kGpioABase = 0x58020000U;
constexpr std::uint32_t kGpioBBase = kGpioABase + 0x400U;
constexpr std::uint32_t kGpioModer = 0x00U;
constexpr std::uint32_t kGpioAfrHigh = 0x24U;

struct FakeMmio final {
  std::unordered_map<std::uint32_t, std::uint32_t> registers;
  std::uint32_t ignored_write_address{0U};

  static void write(std::uint32_t address, std::uint32_t value,
                    void *user) noexcept {
    auto &self = *static_cast<FakeMmio *>(user);
    if (address != self.ignored_write_address) {
      self.registers[address] = value;
    }
  }

  static std::uint32_t read(std::uint32_t address, void *user) noexcept {
    auto &self = *static_cast<FakeMmio *>(user);
    const auto found = self.registers.find(address);
    return found == self.registers.end() ? 0U : found->second;
  }

  mic::PeripheralMmioAccess access() noexcept { return {&write, &read, this}; }
};

} // namespace

TEST(MicoAirPeripheralBringup, RejectsMissingMmioCallbacks) {
  EXPECT_EQ(mic::configure_board_peripherals({}),
            mic::PeripheralBringupStatus::InvalidAccessors);
}

TEST(MicoAirPeripheralBringup, ConfiguresClocksAndAlternateFunctions) {
  FakeMmio mmio;
  EXPECT_EQ(mic::configure_board_peripherals(mmio.access()),
            mic::PeripheralBringupStatus::Ok);

  EXPECT_EQ(mmio.registers[kRccAhb4Enr] & 0x1FU, 0x1FU);
  EXPECT_EQ(mmio.registers[kRccApb1lEnr] &
                ((1U << 14U) | (1U << 18U) | (1U << 21U) | (1U << 22U)),
            (1U << 14U) | (1U << 18U) | (1U << 21U) | (1U << 22U));
  EXPECT_EQ(mmio.registers[kRccApb1hEnr] & (1U << 8U), 1U << 8U);
  EXPECT_EQ(mmio.registers[kRccApb2Enr] & ((1U << 0U) | (1U << 4U)),
            (1U << 0U) | (1U << 4U));
  // FDCANSEL=00 selects HSE. Any non-zero value would make the driver's
  // 8 MHz nominal bit timing disagree with the real kernel clock.
  EXPECT_EQ(mmio.registers[kRccD2Ccip1r] & (3U << 28U), 0U);

  // PB8/PB9 are FDCAN1 AF9 and both must be in alternate-function mode.
  EXPECT_EQ(mmio.registers[kGpioBBase + kGpioModer] &
                ((3U << 16U) | (3U << 18U)),
            (2U << 16U) | (2U << 18U));
  EXPECT_EQ(mmio.registers[kGpioBBase + kGpioAfrHigh] & 0xFFU, 0x99U);
}

TEST(MicoAirPeripheralBringup, FailsLoudWhenClockEnableDoesNotLatch) {
  FakeMmio mmio;
  mmio.ignored_write_address = kRccAhb4Enr;
  EXPECT_EQ(mic::configure_board_peripherals(mmio.access()),
            mic::PeripheralBringupStatus::RccAhb4ReadbackFailed);
}

TEST(MicoAirPeripheralBringup, ProductionAccessorIsUnavailableOnHost) {
  EXPECT_EQ(mic::board_peripheral_bringup(),
            mic::PeripheralBringupStatus::MmioUnavailable);
}
