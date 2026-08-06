// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001

#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <vector>

#include "boards/micoair-h743/shared_i2c_bus.hpp"

namespace mic = jihad::boards::micoair_h743;

namespace {

class RecordingI2c final : public jihad::hal::II2c {
public:
  jihad::hal::HalStatus open(const char *, std::uint32_t hz) override {
    rates.push_back(hz);
    open_ = true;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus close() override {
    open_ = false;
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus set_slave(std::uint8_t address) override {
    addresses.push_back(address);
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus read_register(std::uint8_t, std::uint8_t *,
                                      std::size_t) override {
    ++reads;
    if (nested_endpoint != nullptr && !nested_attempted) {
      nested_attempted = true;
      std::uint8_t byte = 0U;
      nested_status = nested_endpoint->read_register(0U, &byte, 1U);
    }
    return jihad::hal::HalStatus::OK;
  }
  jihad::hal::HalStatus write_register(std::uint8_t, const std::uint8_t *,
                                       std::size_t) override {
    ++writes;
    return jihad::hal::HalStatus::OK;
  }
  bool is_open() const override { return open_; }
  const char *name() const override { return "recording-i2c"; }

  std::vector<std::uint32_t> rates;
  std::vector<std::uint8_t> addresses;
  mic::SharedI2cEndpoint *nested_endpoint{nullptr};
  jihad::hal::HalStatus nested_status{jihad::hal::HalStatus::OK};
  std::uint32_t reads{0U};
  std::uint32_t writes{0U};
  bool nested_attempted{false};

private:
  bool open_{false};
};

} // namespace

TEST(MicoAirSharedI2cBus, ReappliesAddressBeforeEveryTransfer) {
  RecordingI2c transport;
  mic::SharedI2cBus bus{&transport};
  mic::SharedI2cEndpoint dps310{&bus, "dps310"};
  mic::SharedI2cEndpoint ist8310{&bus, "ist8310"};

  ASSERT_EQ(dps310.open("I2C2:DPS310", 400'000U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(ist8310.open("I2C2:IST8310", 400'000U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(dps310.set_slave(0x76U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(ist8310.set_slave(0x0EU), jihad::hal::HalStatus::OK);

  std::uint8_t byte = 0U;
  EXPECT_EQ(dps310.read_register(0U, &byte, 1U), jihad::hal::HalStatus::OK);
  EXPECT_EQ(ist8310.write_register(0U, &byte, 1U), jihad::hal::HalStatus::OK);
  EXPECT_EQ(dps310.read_register(0U, &byte, 1U), jihad::hal::HalStatus::OK);

  EXPECT_EQ(transport.addresses,
            (std::vector<std::uint8_t>{0x76U, 0x0EU, 0x76U}));
  EXPECT_EQ(transport.reads, 2U);
  EXPECT_EQ(transport.writes, 1U);
}

TEST(MicoAirSharedI2cBus, BoundsConcurrentEndpointContention) {
  RecordingI2c transport;
  mic::SharedI2cBus bus{&transport};
  mic::SharedI2cEndpoint power{&bus, "power"};
  mic::SharedI2cEndpoint bms{&bus, "bms"};
  ASSERT_EQ(power.open("I2C1:POWER", 100'000U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(bms.open("I2C1:BMS", 100'000U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(power.set_slave(0x40U), jihad::hal::HalStatus::OK);
  ASSERT_EQ(bms.set_slave(0x0BU), jihad::hal::HalStatus::OK);
  transport.nested_endpoint = &bms;

  std::uint8_t byte = 0U;
  EXPECT_EQ(power.read_register(0U, &byte, 1U), jihad::hal::HalStatus::OK);
  EXPECT_TRUE(transport.nested_attempted);
  EXPECT_EQ(transport.nested_status, jihad::hal::HalStatus::TIMEOUT);
  EXPECT_EQ(transport.reads, 1U);
}

TEST(MicoAirSharedI2cBus, RejectsTransferUntilAddressIsConfigured) {
  RecordingI2c transport;
  mic::SharedI2cBus bus{&transport};
  mic::SharedI2cEndpoint endpoint{&bus, "unconfigured"};
  std::uint8_t byte = 0U;

  EXPECT_EQ(endpoint.read_register(0U, &byte, 1U),
            jihad::hal::HalStatus::NOT_INITIALIZED);
  ASSERT_EQ(endpoint.open("I2C2", 400'000U), jihad::hal::HalStatus::OK);
  EXPECT_EQ(endpoint.read_register(0U, &byte, 1U),
            jihad::hal::HalStatus::NOT_INITIALIZED);
  EXPECT_EQ(endpoint.set_slave(0U), jihad::hal::HalStatus::INVALID_PARAM);
  EXPECT_EQ(endpoint.set_slave(0x80U), jihad::hal::HalStatus::INVALID_PARAM);
}
