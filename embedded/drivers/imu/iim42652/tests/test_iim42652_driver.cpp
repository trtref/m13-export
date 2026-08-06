// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DRV-001 SR-DRV-002 SR-HAL-001 SR-BRD-MPILOT-H753-001

#include <gtest/gtest.h>

#include "drivers/imu/iim42652/iim42652_driver.hpp"
#include "drivers/imu/iim42652/registers.hpp"
#include "hal/i_spi.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>

namespace {

using jihad::drivers::iim42652::AxisMap;
using jihad::drivers::iim42652::Iim42652Config;
using jihad::drivers::iim42652::Iim42652Driver;
using jihad::drivers::iim42652::Odr;
using jihad::drivers::iim42652::Register;
using jihad::drivers::iim42652::SensorAxis;
using jihad::drivers::iim42652::kAccelLsbToG;
using jihad::drivers::iim42652::kDegreesToRadians;
using jihad::drivers::iim42652::kExpectedWhoAmI;
using jihad::drivers::iim42652::kGyroLsbToDps;
using jihad::drivers::iim42652::kIntStatusResetDone;
using jihad::drivers::iim42652::kMpilotIimToBody;
using jihad::drivers::iim42652::kPwrMgmtGyroAccelLowNoise;
using jihad::drivers::iim42652::kReadMask;
using jihad::drivers::iim42652::kStandardGravityMps2;
using jihad::drivers::iim42652::kTemperatureOffsetC;
using jihad::drivers::iim42652::kTemperatureSensitivityLsbPerC;
using jihad::drivers::iim42652::odr_register_bits;
using jihad::drivers::iim42652::register_address;
using jihad::hal::HalStatus;
using jihad::hal::ISpi;
using jihad::hal::SpiMode;

struct DelayEvidence {
  std::uint64_t elapsed_us{0U};
  std::uint32_t calls{0U};
};

void record_delay(std::uint32_t microseconds, void *user) noexcept {
  auto *const evidence = static_cast<DelayEvidence *>(user);
  if (evidence != nullptr) {
    evidence->elapsed_us += microseconds;
    ++evidence->calls;
  }
}

class FakeIim42652Bus final : public ISpi {
public:
  FakeIim42652Bus() {
    registers_[register_address(Register::WhoAmI)] = kExpectedWhoAmI;
    registers_[register_address(Register::IntStatus)] =
        kIntStatusResetDone;
  }

  HalStatus open(const char *, SpiMode, std::uint32_t,
                 std::uint8_t) override {
    open_ = true;
    return HalStatus::OK;
  }
  HalStatus close() override {
    open_ = false;
    return HalStatus::OK;
  }
  HalStatus assert_cs() override {
    ++assertions_;
    return assert_status_;
  }
  HalStatus release_cs() override {
    ++releases_;
    return release_status_;
  }

  HalStatus transfer(const std::uint8_t *tx, std::uint8_t *rx,
                     std::size_t length) override {
    if (transfer_status_ != HalStatus::OK) {
      return transfer_status_;
    }
    if (tx == nullptr || length < 2U) {
      return HalStatus::INVALID_PARAM;
    }

    const bool read = (tx[0U] & kReadMask) != 0U;
    std::uint8_t address =
        static_cast<std::uint8_t>(tx[0U] & static_cast<std::uint8_t>(~kReadMask));
    if (read) {
      if (rx == nullptr) {
        return HalStatus::INVALID_PARAM;
      }
      rx[0U] = 0U;
      for (std::size_t index = 1U; index < length; ++index) {
        rx[index] = registers_[address];
        ++address;
      }
      if (tx[0U] ==
              static_cast<std::uint8_t>(
                  register_address(Register::TempData1) | kReadMask) &&
          length == 15U) {
        ++sample_bursts_;
      }
      return HalStatus::OK;
    }

    if (rx != nullptr || length != 2U) {
      return HalStatus::INVALID_PARAM;
    }
    if (swallow_writes_) {
      return HalStatus::OK;
    }

    registers_[address] = tx[1U];
    if (address == register_address(Register::DeviceConfig) &&
        (tx[1U] & 0x01U) != 0U && reset_auto_completes_) {
      registers_[register_address(Register::DeviceConfig)] = 0U;
      registers_[register_address(Register::IntStatus)] =
          kIntStatusResetDone;
      registers_[register_address(Register::WhoAmI)] = kExpectedWhoAmI;
      registers_[register_address(Register::RegisterBankSelect)] = 0U;
    }
    return HalStatus::OK;
  }

  bool is_open() const override { return open_; }
  const char *name() const override { return "fake-iim42652"; }

  void set_register(Register reg, std::uint8_t value) {
    registers_[register_address(reg)] = value;
  }
  std::uint8_t get_register(Register reg) const {
    return registers_[register_address(reg)];
  }
  void set_reset_auto_completes(bool value) {
    reset_auto_completes_ = value;
    if (!value) {
      registers_[register_address(Register::IntStatus)] = 0U;
    }
  }
  void set_swallow_writes(bool value) { swallow_writes_ = value; }
  void set_transfer_status(HalStatus value) { transfer_status_ = value; }
  void set_assert_status(HalStatus value) { assert_status_ = value; }
  void set_release_status(HalStatus value) { release_status_ = value; }

  void inject_raw(std::int16_t temperature, std::int16_t accel_x,
                  std::int16_t accel_y, std::int16_t accel_z,
                  std::int16_t gyro_x, std::int16_t gyro_y,
                  std::int16_t gyro_z) {
    write_be(register_address(Register::TempData1), temperature);
    write_be(register_address(Register::AccelDataX1), accel_x);
    write_be(static_cast<std::uint8_t>(
                 register_address(Register::AccelDataX1) + 2U),
             accel_y);
    write_be(static_cast<std::uint8_t>(
                 register_address(Register::AccelDataX1) + 4U),
             accel_z);
    write_be(register_address(Register::GyroDataX1), gyro_x);
    write_be(static_cast<std::uint8_t>(
                 register_address(Register::GyroDataX1) + 2U),
             gyro_y);
    write_be(static_cast<std::uint8_t>(
                 register_address(Register::GyroDataX1) + 4U),
             gyro_z);
  }

  std::uint32_t sample_bursts() const { return sample_bursts_; }
  std::uint32_t assertions() const { return assertions_; }
  std::uint32_t releases() const { return releases_; }

private:
  void write_be(std::uint8_t address, std::int16_t value) {
    const std::uint16_t raw = static_cast<std::uint16_t>(value);
    registers_[address] =
        static_cast<std::uint8_t>((raw >> 8U) & 0xFFU);
    registers_[static_cast<std::uint8_t>(address + 1U)] =
        static_cast<std::uint8_t>(raw & 0xFFU);
  }

  std::array<std::uint8_t, 256U> registers_{};
  bool open_{false};
  bool reset_auto_completes_{true};
  bool swallow_writes_{false};
  HalStatus transfer_status_{HalStatus::OK};
  HalStatus assert_status_{HalStatus::OK};
  HalStatus release_status_{HalStatus::OK};
  std::uint32_t sample_bursts_{0U};
  std::uint32_t assertions_{0U};
  std::uint32_t releases_{0U};
};

Iim42652Driver make_driver(FakeIim42652Bus &bus,
                           AxisMap map = AxisMap{},
                           DelayEvidence *delay = nullptr) {
  Iim42652Config config{};
  config.spi = &bus;
  config.sensor_to_body = map;
  config.delay_us = &record_delay;
  config.delay_user = delay;
  return Iim42652Driver{config};
}

TEST(Iim42652Driver, RejectsNullBus) {
  const Iim42652Config config{};
  Iim42652Driver driver{config};
  EXPECT_EQ(driver.init(), HalStatus::NOT_INITIALIZED);
  EXPECT_FALSE(driver.is_initialised());
}

TEST(Iim42652Driver, RejectsInvalidAxisMapBeforeBusMutation) {
  FakeIim42652Bus bus;
  DelayEvidence delay{};
  Iim42652Config config{};
  config.spi = &bus;
  config.delay_us = &record_delay;
  config.delay_user = &delay;
  config.sensor_to_body.source_for_body = {
      SensorAxis::X, SensorAxis::X, SensorAxis::Z};
  Iim42652Driver driver{config};
  EXPECT_EQ(driver.init(), HalStatus::INVALID_PARAM);
  EXPECT_EQ(bus.assertions(), 0U);
}

TEST(Iim42652Driver, RejectsResetTimeoutThatWouldOverflowMicroseconds) {
  FakeIim42652Bus bus;
  DelayEvidence delay{};
  Iim42652Config config{};
  config.spi = &bus;
  config.delay_us = &record_delay;
  config.delay_user = &delay;
  config.reset_timeout_ms =
      std::numeric_limits<std::uint32_t>::max() / 1'000U + 1U;
  Iim42652Driver driver{config};

  EXPECT_EQ(driver.init(), HalStatus::INVALID_PARAM);
  EXPECT_EQ(bus.assertions(), 0U);
}

TEST(Iim42652Driver, RejectsMissingDelayCallbackBeforeBusMutation) {
  FakeIim42652Bus bus;
  Iim42652Config config{};
  config.spi = &bus;
  Iim42652Driver driver{config};

  EXPECT_EQ(driver.init(), HalStatus::INVALID_PARAM);
  EXPECT_FALSE(driver.is_initialised());
  EXPECT_EQ(bus.assertions(), 0U);
}

TEST(Iim42652Driver, InitialisesAndVerifiesEightKhzConfiguration) {
  FakeIim42652Bus bus;
  DelayEvidence delay{};
  auto driver = make_driver(bus, AxisMap{}, &delay);

  ASSERT_EQ(driver.init(), HalStatus::OK);
  EXPECT_TRUE(driver.is_initialised());
  EXPECT_EQ(bus.get_register(Register::PwrMgmt0),
            kPwrMgmtGyroAccelLowNoise);
  EXPECT_EQ(
      bus.get_register(Register::GyroConfig0) & 0x0FU,
      odr_register_bits(Odr::Rate8Khz));
  EXPECT_EQ(
      bus.get_register(Register::AccelConfig0) & 0x0FU,
      odr_register_bits(Odr::Rate8Khz));
  EXPECT_EQ(driver.counters().reset_attempts, 1U);
  EXPECT_EQ(driver.counters().configuration_failures, 0U);
  EXPECT_EQ(delay.elapsed_us, 31'000U);
  EXPECT_EQ(delay.calls, 2U);
}

TEST(Iim42652Driver, RepeatedInitIsIdempotent) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus);
  ASSERT_EQ(driver.init(), HalStatus::OK);
  const std::uint32_t assertions_after_first_init = bus.assertions();

  EXPECT_EQ(driver.init(), HalStatus::OK);
  EXPECT_EQ(bus.assertions(), assertions_after_first_init);
  EXPECT_EQ(driver.counters().reset_attempts, 1U);
}

TEST(Iim42652Driver, WrongWhoAmIFailsClosed) {
  FakeIim42652Bus bus;
  bus.set_register(Register::WhoAmI, 0x00U);
  auto driver = make_driver(bus);

  EXPECT_EQ(driver.init(), HalStatus::DEVICE_ABSENT);
  EXPECT_FALSE(driver.is_initialised());
  EXPECT_EQ(driver.counters().bad_whoami, 1U);
}

TEST(Iim42652Driver, TransportFailurePropagates) {
  FakeIim42652Bus bus;
  bus.set_transfer_status(HalStatus::TIMEOUT);
  auto driver = make_driver(bus);

  EXPECT_EQ(driver.init(), HalStatus::TIMEOUT);
  EXPECT_FALSE(driver.is_initialised());
  EXPECT_GE(driver.counters().bus_errors, 1U);
}

TEST(Iim42652Driver, ResetTimeoutIsBoundedAndVisible) {
  FakeIim42652Bus bus;
  bus.set_reset_auto_completes(false);
  DelayEvidence delay{};
  Iim42652Config config{};
  config.spi = &bus;
  config.delay_us = &record_delay;
  config.delay_user = &delay;
  config.reset_timeout_ms = 2U;
  Iim42652Driver driver{config};

  EXPECT_EQ(driver.init(), HalStatus::TIMEOUT);
  EXPECT_EQ(driver.counters().reset_timeouts, 1U);
  EXPECT_FALSE(driver.is_initialised());
  EXPECT_EQ(delay.elapsed_us, 2'000U);
  EXPECT_EQ(delay.calls, 2U);
}

TEST(Iim42652Driver, ConfigurationReadbackFailureIsVisible) {
  FakeIim42652Bus bus;
  bus.set_swallow_writes(true);
  auto driver = make_driver(bus);

  EXPECT_EQ(driver.init(), HalStatus::BUS_ERROR);
  EXPECT_EQ(driver.counters().configuration_failures, 1U);
  EXPECT_FALSE(driver.is_initialised());
}

TEST(Iim42652Driver, ReadBeforeInitFailsClosed) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus);

  const auto sample = driver.read();
  EXPECT_EQ(sample.status, HalStatus::NOT_INITIALIZED);
  EXPECT_EQ(sample.sample_count, 0U);
}

TEST(Iim42652Driver, SingleBurstProducesEngineeringUnits) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus);
  ASSERT_EQ(driver.init(), HalStatus::OK);

  bus.inject_raw(1'324, 2'048, -4'096, 8'192, 1'638, -3'277, 6'554);
  const auto sample = driver.read();

  EXPECT_EQ(sample.status, HalStatus::OK);
  EXPECT_EQ(sample.sample_count, 1U);
  EXPECT_EQ(bus.sample_bursts(), 1U);
  EXPECT_NEAR(
      sample.temperature_c,
      static_cast<double>(1'324) / kTemperatureSensitivityLsbPerC +
          kTemperatureOffsetC,
      1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[0],
              static_cast<double>(2'048) * kAccelLsbToG *
                  kStandardGravityMps2,
              1.0e-12);
  EXPECT_NEAR(sample.accel_m_s2[1],
              static_cast<double>(-4'096) * kAccelLsbToG *
                  kStandardGravityMps2,
              1.0e-12);
  EXPECT_NEAR(sample.gyro_rad_s[2],
              static_cast<double>(6'554) * kGyroLsbToDps *
                  kDegreesToRadians,
              1.0e-12);
  EXPECT_EQ(driver.counters().reads_ok, 1U);
}

TEST(Iim42652Driver, MpilotAxisMapProducesBodyFrdOrder) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus, kMpilotIimToBody);
  ASSERT_EQ(driver.init(), HalStatus::OK);

  bus.inject_raw(0, 100, 200, 300, 400, 500, 600);
  const auto sample = driver.read();
  ASSERT_EQ(sample.status, HalStatus::OK);

  const double accel_scale = kAccelLsbToG * kStandardGravityMps2;
  const double gyro_scale = kGyroLsbToDps * kDegreesToRadians;
  EXPECT_DOUBLE_EQ(sample.accel_m_s2[0], -200.0 * accel_scale);
  EXPECT_DOUBLE_EQ(sample.accel_m_s2[1], 300.0 * accel_scale);
  EXPECT_DOUBLE_EQ(sample.accel_m_s2[2], -100.0 * accel_scale);
  EXPECT_DOUBLE_EQ(sample.gyro_rad_s[0], -500.0 * gyro_scale);
  EXPECT_DOUBLE_EQ(sample.gyro_rad_s[1], 600.0 * gyro_scale);
  EXPECT_DOUBLE_EQ(sample.gyro_rad_s[2], -400.0 * gyro_scale);
}

TEST(Iim42652Driver, InvalidSentinelDoesNotPublishSample) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus);
  ASSERT_EQ(driver.init(), HalStatus::OK);

  bus.inject_raw(std::numeric_limits<std::int16_t>::min(), 0, 0, 0, 0, 0,
                 0);
  const auto sample = driver.read();
  EXPECT_EQ(sample.status, HalStatus::BUS_ERROR);
  EXPECT_EQ(sample.sample_count, 0U);
  EXPECT_EQ(driver.counters().invalid_samples, 1U);
  EXPECT_EQ(driver.counters().reads_failed, 1U);
}

TEST(Iim42652Driver, NegativeFullScaleMotionIsNotAnInvalidSentinel) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus);
  ASSERT_EQ(driver.init(), HalStatus::OK);

  constexpr std::int16_t kNegativeFullScale =
      std::numeric_limits<std::int16_t>::min();
  bus.inject_raw(0, kNegativeFullScale, 0, 0, kNegativeFullScale, 0, 0);
  const auto sample = driver.read();

  EXPECT_EQ(sample.status, HalStatus::OK);
  EXPECT_DOUBLE_EQ(
      sample.accel_m_s2[0],
      static_cast<double>(kNegativeFullScale) * kAccelLsbToG *
          kStandardGravityMps2);
  EXPECT_DOUBLE_EQ(
      sample.gyro_rad_s[0],
      static_cast<double>(kNegativeFullScale) * kGyroLsbToDps *
          kDegreesToRadians);
  EXPECT_EQ(driver.counters().invalid_samples, 0U);
}

TEST(Iim42652Driver, ReadTransferFailureDoesNotAdvanceSampleCounter) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus);
  ASSERT_EQ(driver.init(), HalStatus::OK);
  bus.set_transfer_status(HalStatus::TIMEOUT);

  const auto sample = driver.read();
  EXPECT_EQ(sample.status, HalStatus::TIMEOUT);
  EXPECT_EQ(sample.sample_count, 0U);
  EXPECT_EQ(driver.counters().reads_failed, 1U);
}

TEST(Iim42652Driver, ChipSelectReleaseFailurePropagates) {
  FakeIim42652Bus bus;
  bus.set_release_status(HalStatus::BUS_ERROR);
  auto driver = make_driver(bus);

  EXPECT_EQ(driver.init(), HalStatus::BUS_ERROR);
  EXPECT_EQ(bus.assertions(), bus.releases());
  EXPECT_GE(driver.counters().bus_errors, 1U);
}

TEST(Iim42652Driver, ReportsConfiguredRateAndStableIdentity) {
  FakeIim42652Bus bus;
  auto driver = make_driver(bus);
  EXPECT_DOUBLE_EQ(driver.nominal_rate_hz(), 8'000.0);
  EXPECT_STREQ(driver.name(), "iim42652");
}

} // namespace
