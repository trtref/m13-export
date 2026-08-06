// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/imu/lins688bf/tests/test_lins688bf_driver.cpp
// @req SR-DRV-001 SR-DRV-002

#include <gtest/gtest.h>

#include "drivers/imu/lins688bf/lins688bf_driver.hpp"

#include <array>
#include <cstddef>
#include <cstdint>

namespace drv = jihad::drivers::lins688bf;
namespace hal = jihad::hal;

namespace {

std::uint16_t unpack_word(const std::uint8_t *bytes) noexcept {
  return static_cast<std::uint16_t>(
      static_cast<std::uint16_t>(bytes[0]) |
      static_cast<std::uint16_t>(static_cast<std::uint16_t>(bytes[1]) << 8U));
}

void pack_word(std::uint16_t word, std::uint8_t *bytes) noexcept {
  bytes[0] = static_cast<std::uint8_t>(word & 0x00FFU);
  bytes[1] = static_cast<std::uint8_t>((word >> 8U) & 0x00FFU);
}

class FakeLinsBus final : public hal::ISpi {
public:
  hal::HalStatus open(const char *, hal::SpiMode mode, std::uint32_t hz,
                      std::uint8_t bits_per_word) override {
    opened_ = open_status == hal::HalStatus::OK;
    opened_mode = mode;
    opened_hz = hz;
    opened_bits = bits_per_word;
    return open_status;
  }

  hal::HalStatus close() override {
    opened_ = false;
    return hal::HalStatus::OK;
  }

  hal::HalStatus transfer(const std::uint8_t *tx, std::uint8_t *rx,
                          std::size_t len) override {
    ++transfer_calls;
    if (transfer_status != hal::HalStatus::OK) {
      return transfer_status;
    }
    if (!cs_asserted_ || tx == nullptr || rx == nullptr) {
      return hal::HalStatus::INVALID_PARAM;
    }

    if (len == drv::kBurstByteCount) {
      saw_burst_little_endian_command = tx[0] == 0x00U && tx[1] == 0x68U;
      if (unpack_word(tx) != drv::kBurstCommand) {
        return hal::HalStatus::INVALID_PARAM;
      }
      for (std::size_t index = 0U; index < burst_words.size(); ++index) {
        pack_word(burst_words[index], &rx[index * sizeof(std::uint16_t)]);
      }
      return hal::HalStatus::OK;
    }

    if (len != sizeof(std::uint16_t)) {
      return hal::HalStatus::INVALID_PARAM;
    }
    const std::uint16_t word = unpack_word(tx);
    if (word != 0U) {
      if (((word >> 8U) & 0x007FU) == drv::kRegisterProdId) {
        saw_prod_id_little_endian_request = tx[0] == 0x00U && tx[1] == 0x72U;
      }
      pending_register_ = static_cast<std::uint16_t>((word >> 8U) & 0x007FU);
      pack_word(0U, rx);
    } else {
      std::uint16_t response = 0U;
      if (pending_register_ == drv::kRegisterProdId) {
        response = product_id;
      } else if (pending_register_ == drv::kRegisterDiagStat) {
        response = register_diag;
      }
      pack_word(response, rx);
    }
    return hal::HalStatus::OK;
  }

  hal::HalStatus assert_cs() override {
    if (assert_status != hal::HalStatus::OK) {
      return assert_status;
    }
    cs_asserted_ = true;
    ++cs_assertions;
    return hal::HalStatus::OK;
  }

  hal::HalStatus release_cs() override {
    cs_asserted_ = false;
    ++cs_releases;
    return release_status;
  }

  bool is_open() const override { return opened_; }
  const char *name() const override { return "fake-lins688bf"; }

  void prepare_burst(std::int16_t gx, std::int16_t gy, std::int16_t gz,
                     std::int16_t ax, std::int16_t ay, std::int16_t az,
                     std::int16_t temperature,
                     std::uint16_t data_counter) noexcept {
    burst_words.fill(0U);
    burst_words[static_cast<std::size_t>(drv::BurstWord::GyroX)] =
        static_cast<std::uint16_t>(gx);
    burst_words[static_cast<std::size_t>(drv::BurstWord::GyroY)] =
        static_cast<std::uint16_t>(gy);
    burst_words[static_cast<std::size_t>(drv::BurstWord::GyroZ)] =
        static_cast<std::uint16_t>(gz);
    burst_words[static_cast<std::size_t>(drv::BurstWord::AccelX)] =
        static_cast<std::uint16_t>(ax);
    burst_words[static_cast<std::size_t>(drv::BurstWord::AccelY)] =
        static_cast<std::uint16_t>(ay);
    burst_words[static_cast<std::size_t>(drv::BurstWord::AccelZ)] =
        static_cast<std::uint16_t>(az);
    burst_words[static_cast<std::size_t>(drv::BurstWord::Temperature)] =
        static_cast<std::uint16_t>(temperature);
    burst_words[static_cast<std::size_t>(drv::BurstWord::DataCounter)] =
        data_counter;
    burst_words[static_cast<std::size_t>(drv::BurstWord::Checksum)] =
        drv::burst_checksum(burst_words);
  }

  bool opened_{false};
  bool cs_asserted_{false};
  std::uint16_t pending_register_{0U};
  hal::HalStatus open_status{hal::HalStatus::OK};
  hal::HalStatus transfer_status{hal::HalStatus::OK};
  hal::HalStatus assert_status{hal::HalStatus::OK};
  hal::HalStatus release_status{hal::HalStatus::OK};
  hal::SpiMode opened_mode{hal::SpiMode::MODE_0};
  std::uint32_t opened_hz{0U};
  std::uint8_t opened_bits{0U};
  std::uint16_t product_id{drv::kExpectedProdId};
  std::uint16_t register_diag{0U};
  std::uint32_t transfer_calls{0U};
  std::uint32_t cs_assertions{0U};
  std::uint32_t cs_releases{0U};
  bool saw_prod_id_little_endian_request{false};
  bool saw_burst_little_endian_command{false};
  std::array<std::uint16_t, drv::kBurstWordCount> burst_words{};
};

struct DelayRecorder {
  static void delay(std::uint32_t duration_us, void *user) noexcept {
    auto *self = static_cast<DelayRecorder *>(user);
    ++self->calls;
    self->total_us += duration_us;
    self->last_us = duration_us;
  }
  std::uint32_t calls{0U};
  std::uint64_t total_us{0U};
  std::uint32_t last_us{0U};
};

drv::Lins688bfDriver make_driver(FakeLinsBus &bus,
                                 DelayRecorder &delay,
                                 drv::AxisMap map = drv::AxisMap{}) noexcept {
  drv::Lins688bfConfig config{};
  config.spi = &bus;
  config.delay_us = &DelayRecorder::delay;
  config.delay_user = &delay;
  config.sensor_to_body = map;
  return drv::Lins688bfDriver{config};
}

void open_bus(FakeLinsBus &bus) {
  ASSERT_EQ(bus.open("SPI3:LINS688BF", hal::SpiMode::MODE_3,
                     drv::kBurstClockHzMax, 16U),
            hal::HalStatus::OK);
}

} // namespace

TEST(Lins688bfDriver, IdentityAndNominalRateAreStable) {
  FakeLinsBus bus;
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);
  EXPECT_STREQ(driver.name(), "lins688bf");
  EXPECT_DOUBLE_EQ(driver.nominal_rate_hz(), 2000.0);
  EXPECT_FALSE(driver.is_initialised());
}

TEST(Lins688bfDriver, InitRejectsMissingTransportOrTimingAuthority) {
  drv::Lins688bfConfig no_transport{};
  drv::Lins688bfDriver missing_transport{no_transport};
  EXPECT_EQ(missing_transport.init(), hal::HalStatus::INVALID_PARAM);

  FakeLinsBus bus;
  open_bus(bus);
  drv::Lins688bfConfig no_delay{};
  no_delay.spi = &bus;
  drv::Lins688bfDriver missing_delay{no_delay};
  EXPECT_EQ(missing_delay.init(), hal::HalStatus::INVALID_PARAM);
}

TEST(Lins688bfDriver, InitRejectsClosedBus) {
  FakeLinsBus bus;
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);
  EXPECT_EQ(driver.init(), hal::HalStatus::NOT_INITIALIZED);
}

TEST(Lins688bfDriver, InitRejectsInvalidAxisMapBeforeProbe) {
  FakeLinsBus bus;
  open_bus(bus);
  DelayRecorder delay;
  drv::AxisMap invalid{};
  invalid.source_for_body = {
      drv::SensorAxis::X, drv::SensorAxis::X, drv::SensorAxis::Z};
  auto driver = make_driver(bus, delay, invalid);

  EXPECT_EQ(driver.init(), hal::HalStatus::INVALID_PARAM);
  EXPECT_EQ(bus.transfer_calls, 0U);
}

TEST(Lins688bfDriver, InitProbesProductAndHonoursCsStall) {
  FakeLinsBus bus;
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);

  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  EXPECT_TRUE(driver.is_initialised());
  EXPECT_EQ(driver.product_id(), drv::kExpectedProdId);
  EXPECT_EQ(driver.counters().probes, 1U);
  EXPECT_TRUE(bus.saw_prod_id_little_endian_request);
  EXPECT_EQ(bus.cs_assertions, 4U);
  EXPECT_EQ(bus.cs_releases, 4U);
  EXPECT_GE(delay.total_us, static_cast<std::uint64_t>(drv::kPowerSettleUs) +
                                4U * drv::kRegisterStallUs);
}

TEST(Lins688bfDriver, SixteenBitBuffersFollowStmSpiLittleEndianContract) {
  FakeLinsBus bus;
  bus.prepare_burst(1, 2, 3, 4, 5, 6, 7, 1U);
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);

  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  ASSERT_EQ(driver.read().status, hal::HalStatus::OK);
  EXPECT_TRUE(bus.saw_prod_id_little_endian_request);
  EXPECT_TRUE(bus.saw_burst_little_endian_command);
}

TEST(Lins688bfDriver, InitRejectsWrongProductAfterBoundedRetries) {
  FakeLinsBus bus;
  bus.product_id = 0U;
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);

  EXPECT_EQ(driver.init(), hal::HalStatus::DEVICE_ABSENT);
  EXPECT_FALSE(driver.is_initialised());
  EXPECT_EQ(driver.product_id(), 0U);
  EXPECT_EQ(driver.counters().probes, drv::kProbeAttempts);
  EXPECT_EQ(driver.counters().bad_product_id, 1U);
}

TEST(Lins688bfDriver, InitRejectsDiagnosticFault) {
  FakeLinsBus bus;
  bus.register_diag = 0x0004U;
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);

  EXPECT_EQ(driver.init(), hal::HalStatus::BUS_ERROR);
  EXPECT_FALSE(driver.is_initialised());
  EXPECT_EQ(driver.counters().diagnostic_faults, 1U);
}

TEST(Lins688bfDriver, ReadConvertsBurstToSiUnits) {
  FakeLinsBus bus;
  bus.prepare_burst(10, -20, 30, 800, -800, 400, 421, 7U);
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);

  const auto sample = driver.read();
  ASSERT_EQ(sample.status, hal::HalStatus::OK);
  EXPECT_NEAR(sample.gyro_rad_s[0], 1.0 * drv::kDegreesToRadians, 1.0e-12);
  EXPECT_NEAR(sample.gyro_rad_s[1], -2.0 * drv::kDegreesToRadians, 1.0e-12);
  EXPECT_NEAR(sample.gyro_rad_s[2], 3.0 * drv::kDegreesToRadians, 1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[0], drv::kStandardGravityMps2, 1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[1], -drv::kStandardGravityMps2, 1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[2], 0.5 * drv::kStandardGravityMps2, 1.0e-12);
  EXPECT_DOUBLE_EQ(sample.temperature_c, 42.1);
  EXPECT_EQ(sample.sample_count, 1U);
  EXPECT_EQ(driver.counters().reads_ok, 1U);
}

TEST(Lins688bfDriver, MpilotMountMapProducesBodyFrameSample) {
  FakeLinsBus bus;
  bus.prepare_burst(10, -20, 30, 800, -800, 400, 421, 7U);
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay, drv::kMpilotLinsToBody);
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);

  const auto sample = driver.read();
  ASSERT_EQ(sample.status, hal::HalStatus::OK);
  EXPECT_NEAR(sample.gyro_rad_s[0], 1.0 * drv::kDegreesToRadians, 1.0e-12);
  EXPECT_NEAR(sample.gyro_rad_s[1], 3.0 * drv::kDegreesToRadians, 1.0e-12);
  EXPECT_NEAR(sample.gyro_rad_s[2], 2.0 * drv::kDegreesToRadians, 1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[0], drv::kStandardGravityMps2, 1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[1], 0.5 * drv::kStandardGravityMps2, 1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[2], drv::kStandardGravityMps2, 1.0e-12);
}

TEST(Lins688bfDriver, ChecksumUsesFullSixteenBitByteSum) {
  std::array<std::uint16_t, drv::kBurstWordCount> words{};
  for (std::size_t index = static_cast<std::size_t>(drv::BurstWord::DiagStat);
       index <= static_cast<std::size_t>(drv::BurstWord::DataCounter);
       ++index) {
    words[index] = 0xFFFFU;
  }
  EXPECT_EQ(drv::burst_checksum(words), 4590U);
  EXPECT_GT(drv::burst_checksum(words), 0x00FFU);
}

TEST(Lins688bfDriver, CorruptChecksumFailsLoudAndPreservesCount) {
  FakeLinsBus bus;
  bus.prepare_burst(1, 2, 3, 4, 5, 6, 7, 1U);
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  ASSERT_EQ(driver.read().status, hal::HalStatus::OK);

  bus.prepare_burst(8, 9, 10, 11, 12, 13, 14, 2U);
  bus.burst_words[static_cast<std::size_t>(drv::BurstWord::Checksum)] ^= 1U;
  const auto sample = driver.read();
  EXPECT_EQ(sample.status, hal::HalStatus::CRC_ERROR);
  EXPECT_EQ(sample.sample_count, 1U);
  EXPECT_EQ(driver.counters().checksum_failures, 1U);
  EXPECT_EQ(driver.counters().reads_failed, 1U);
}

TEST(Lins688bfDriver, DiagnosticBurstFailsClosed) {
  FakeLinsBus bus;
  bus.prepare_burst(1, 2, 3, 4, 5, 6, 7, 1U);
  bus.burst_words[static_cast<std::size_t>(drv::BurstWord::DiagStat)] = 0x0001U;
  bus.burst_words[static_cast<std::size_t>(drv::BurstWord::Checksum)] =
      drv::burst_checksum(bus.burst_words);
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);

  const auto sample = driver.read();
  EXPECT_EQ(sample.status, hal::HalStatus::BUS_ERROR);
  EXPECT_EQ(sample.sample_count, 0U);
  EXPECT_EQ(driver.counters().diagnostic_faults, 1U);
}

TEST(Lins688bfDriver, RepeatedDataCounterReturnsCachedSample) {
  FakeLinsBus bus;
  bus.prepare_burst(1, 2, 3, 4, 5, 6, 7, 44U);
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  const auto first = driver.read();

  bus.prepare_burst(100, 200, 300, 400, 500, 600, 700, 44U);
  const auto repeated = driver.read();
  EXPECT_EQ(repeated.status, hal::HalStatus::OK);
  EXPECT_EQ(repeated.sample_count, first.sample_count);
  EXPECT_EQ(repeated.gyro_rad_s, first.gyro_rad_s);
  EXPECT_EQ(driver.counters().repeated_samples, 1U);
}

TEST(Lins688bfDriver, SpiTransferFailurePropagates) {
  FakeLinsBus bus;
  bus.prepare_burst(1, 2, 3, 4, 5, 6, 7, 1U);
  open_bus(bus);
  DelayRecorder delay;
  auto driver = make_driver(bus, delay);
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);

  bus.transfer_status = hal::HalStatus::TIMEOUT;
  const auto sample = driver.read();
  EXPECT_EQ(sample.status, hal::HalStatus::TIMEOUT);
  EXPECT_EQ(driver.counters().reads_failed, 1U);
}
