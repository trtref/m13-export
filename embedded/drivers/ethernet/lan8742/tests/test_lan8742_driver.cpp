// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MPILOT-ETH-PHY-001

#include <array>
#include <cstdint>

#include <gtest/gtest.h>

#include "drivers/ethernet/lan8742/lan8742_driver.hpp"

namespace {

namespace lan = jihad::drivers::ethernet::lan8742;
namespace hal = jihad::hal;

class FakeMdio final : public hal::IMdio {
public:
  hal::HalStatus init() noexcept override {
    ++init_calls;
    return init_status;
  }
  hal::HalStatus read(std::uint8_t phy, std::uint8_t reg,
                      std::uint16_t *value) noexcept override {
    if (phy != 0U || value == nullptr) {
      return hal::HalStatus::INVALID_PARAM;
    }
    ++read_calls;
    if (read_status != hal::HalStatus::OK) {
      return read_status;
    }
    if (reg == 0U && reset_reads_remaining > 0U) {
      --reset_reads_remaining;
      *value = 0x8000U;
    } else {
      *value = registers[reg];
    }
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(std::uint8_t phy, std::uint8_t reg,
                       std::uint16_t value) noexcept override {
    if (phy != 0U) {
      return hal::HalStatus::INVALID_PARAM;
    }
    ++write_calls;
    last_write_reg = reg;
    last_write_value = value;
    if (write_status != hal::HalStatus::OK) {
      return write_status;
    }
    registers[reg] = reg == 0U && value == 0x8000U ? 0U : value;
    return hal::HalStatus::OK;
  }
  const char *name() const noexcept override { return "fake-mdio"; }

  std::array<std::uint16_t, 32U> registers{};
  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::HalStatus read_status{hal::HalStatus::OK};
  hal::HalStatus write_status{hal::HalStatus::OK};
  std::uint32_t reset_reads_remaining{0U};
  std::uint32_t init_calls{0U};
  std::uint32_t read_calls{0U};
  std::uint32_t write_calls{0U};
  std::uint8_t last_write_reg{0U};
  std::uint16_t last_write_value{0U};
};

void no_delay(std::uint32_t, void *) {}

FakeMdio valid_phy() {
  FakeMdio mdio{};
  mdio.registers[2] = 0x0007U;
  mdio.registers[3] = 0xC135U;
  return mdio;
}

TEST(Lan8742Driver, ProbesIdentityResetsAndStartsAutonegotiation) {
  auto mdio = valid_phy();
  lan::Config config{};
  config.delay_us = &no_delay;
  lan::Driver driver{&mdio, config};

  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  EXPECT_EQ(mdio.init_calls, 1U);
  EXPECT_EQ(mdio.write_calls, 3U);
  EXPECT_EQ(mdio.registers[4], 0x01E1U);
  EXPECT_EQ(mdio.registers[0], 0x1200U);
}

TEST(Lan8742Driver, RejectsADeviceWithDifferentPhyIdentity) {
  auto mdio = valid_phy();
  mdio.registers[2] = 0xFFFFU;
  lan::Driver driver{&mdio};
  EXPECT_EQ(driver.init(), hal::HalStatus::DEVICE_ABSENT);
  EXPECT_EQ(mdio.write_calls, 0U);
}

TEST(Lan8742Driver, ResetPollingIsBoundedAndFailsLoudly) {
  auto mdio = valid_phy();
  mdio.reset_reads_remaining = 4U;
  lan::Config config{};
  config.reset_poll_limit = 3U;
  config.delay_us = &no_delay;
  lan::Driver driver{&mdio, config};
  EXPECT_EQ(driver.init(), hal::HalStatus::TIMEOUT);
}

TEST(Lan8742Driver, DecodesLiveHundredMegabitFullDuplexLink) {
  auto mdio = valid_phy();
  lan::Config config{};
  config.delay_us = &no_delay;
  lan::Driver driver{&mdio, config};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  mdio.registers[1] = 0x0024U;
  mdio.registers[31] = 0x0018U;

  const auto link = driver.read_link();
  EXPECT_EQ(link.status, hal::HalStatus::OK);
  EXPECT_TRUE(link.link_up);
  EXPECT_TRUE(link.autonegotiation_complete);
  EXPECT_EQ(link.speed, hal::EthernetPhySpeed::Mbps100);
  EXPECT_EQ(link.duplex, hal::EthernetPhyDuplex::Full);
  EXPECT_EQ(link.phy_id1, 0x0007U);
  EXPECT_EQ(link.phy_id2, 0xC135U);
}

TEST(Lan8742Driver, LinkDownDoesNotMasqueradeAsMissingOnboardSilicon) {
  auto mdio = valid_phy();
  lan::Config config{};
  config.delay_us = &no_delay;
  lan::Driver driver{&mdio, config};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  const auto link = driver.read_link();
  EXPECT_EQ(link.status, hal::HalStatus::OK);
  EXPECT_FALSE(link.link_up);
}

} // namespace
