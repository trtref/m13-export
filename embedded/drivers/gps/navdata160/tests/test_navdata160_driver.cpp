// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DRV-NAVDATA160-001

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

#include <gtest/gtest.h>

#include "drivers/gps/navdata160/navdata160_driver.hpp"

namespace {

namespace drv = jihad::drivers::navdata160;
namespace hal = jihad::hal;

class MockSerial final : public hal::ISerial {
public:
  hal::HalStatus open(const char *, const hal::SerialConfig &) override {
    ++open_calls;
    is_open_ = open_status == hal::HalStatus::OK;
    return open_status;
  }
  hal::HalStatus close() override {
    is_open_ = false;
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(const std::uint8_t *, std::size_t,
                       std::size_t *) override {
    return hal::HalStatus::NOT_SUPPORTED;
  }
  hal::HalStatus read(std::uint8_t *bytes, std::size_t capacity,
                      std::size_t *read_count) override {
    const std::size_t count = std::min(capacity, rx.size());
    std::copy_n(rx.begin(), count, bytes);
    rx.erase(rx.begin(), rx.begin() + static_cast<std::ptrdiff_t>(count));
    *read_count = count;
    return hal::HalStatus::OK;
  }
  std::size_t bytes_available() override { return rx.size(); }
  bool is_open() const override { return is_open_; }
  const char *name() const override { return "navdata160-mock"; }

  void inject(const std::vector<std::uint8_t> &bytes) {
    rx.insert(rx.end(), bytes.begin(), bytes.end());
  }

  std::vector<std::uint8_t> rx{};
  hal::HalStatus open_status{hal::HalStatus::OK};
  int open_calls{0};

private:
  bool is_open_{false};
};

void write_u32_le(std::array<std::uint8_t, drv::kPayloadBytes> &payload,
                  std::size_t offset, std::uint32_t value) {
  for (std::size_t index = 0U; index < 4U; ++index) {
    payload[offset + index] =
        static_cast<std::uint8_t>((value >> (index * 8U)) & 0xFFU);
  }
}

void write_f32_le(std::array<std::uint8_t, drv::kPayloadBytes> &payload,
                  std::size_t offset, float value) {
  std::uint32_t bits = 0U;
  std::memcpy(&bits, &value, sizeof(bits));
  write_u32_le(payload, offset, bits);
}

std::vector<std::uint8_t> make_frame(float latitude = 0.0F,
                                     float longitude = 0.0F,
                                     float altitude = 100.0F) {
  std::array<std::uint8_t, drv::kPayloadBytes> payload{};
  payload[1U] = 1U;
  write_u32_le(payload, 7U, 0b1111U);
  write_u32_le(payload, 11U, 0b1011U);
  write_u32_le(payload, 15U, 0b111U);
  write_u32_le(payload, 19U, 0b101U);
  write_f32_le(payload, 47U, latitude);
  write_f32_le(payload, 55U, longitude);
  write_f32_le(payload, 63U, altitude);
  write_f32_le(payload, 71U, 3.0F);
  write_f32_le(payload, 79U, 4.0F);
  write_f32_le(payload, 87U, 5.0F);
  payload[145U] = 20U;
  payload[146U] = 30U;

  std::vector<std::uint8_t> frame;
  frame.reserve(drv::kFrameBytes);
  frame.push_back(drv::kSync1);
  frame.push_back(drv::kSync2);
  frame.insert(frame.end(), payload.begin(), payload.end());
  const std::uint16_t crc =
      drv::NavData160GpsDriver::crc16_ccitt(payload.data(), payload.size());
  frame.push_back(static_cast<std::uint8_t>(crc & 0xFFU));
  frame.push_back(static_cast<std::uint8_t>((crc >> 8U) & 0xFFU));
  return frame;
}

std::uint64_t fixed_timestamp(void *user) {
  return *static_cast<std::uint64_t *>(user);
}

drv::NavData160Config config_for(MockSerial &serial,
                                 std::uint64_t *timestamp = nullptr) {
  drv::NavData160Config config{};
  config.serial = &serial;
  config.port = "UART5";
  config.timestamp_us = timestamp == nullptr ? nullptr : &fixed_timestamp;
  config.timestamp_user = timestamp;
  return config;
}

} // namespace

TEST(NavData160Gps, CrcMatchesStandardCheckVector) {
  constexpr std::uint8_t kCheck[] = {'1', '2', '3', '4', '5',
                                     '6', '7', '8', '9'};
  EXPECT_EQ(drv::NavData160GpsDriver::crc16_ccitt(kCheck, sizeof(kCheck)),
            0x31C3U);
}

TEST(NavData160Gps, RejectsMissingSerial) {
  drv::NavData160Config config{};
  drv::NavData160GpsDriver driver{config};
  EXPECT_EQ(driver.init(), hal::HalStatus::INVALID_PARAM);
}

TEST(NavData160Gps, Opens115200AndReturnsTimeoutBeforeFirstFrame) {
  MockSerial serial;
  drv::NavData160GpsDriver driver{config_for(serial)};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  EXPECT_EQ(serial.open_calls, 1);
  EXPECT_EQ(driver.read().status, hal::HalStatus::TIMEOUT);
}

TEST(NavData160Gps, DecodesFixAndConvertsEcefVelocityToNed) {
  MockSerial serial;
  std::uint64_t timestamp = 123456U;
  drv::NavData160GpsDriver driver{config_for(serial, &timestamp)};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  serial.inject(make_frame());

  const auto fix = driver.read();
  EXPECT_EQ(fix.status, hal::HalStatus::OK);
  EXPECT_EQ(fix.fix_type, hal::GpsFixType::FIX_3D);
  EXPECT_DOUBLE_EQ(fix.lat_deg, 0.0);
  EXPECT_DOUBLE_EQ(fix.lon_deg, 0.0);
  EXPECT_DOUBLE_EQ(fix.alt_msl_m, 100.0);
  EXPECT_NEAR(fix.vel_ned_m_s[0], 5.0, 1.0e-12);
  EXPECT_NEAR(fix.vel_ned_m_s[1], 4.0, 1.0e-12);
  EXPECT_NEAR(fix.vel_ned_m_s[2], -3.0, 1.0e-12);
  EXPECT_DOUBLE_EQ(fix.hdop, 1.0);
  EXPECT_DOUBLE_EQ(fix.vdop, 1.5);
  EXPECT_EQ(fix.sats_used, 5U);
  EXPECT_EQ(fix.timestamp_us, timestamp);
  EXPECT_EQ(driver.counters().valid_frames, 1U);
}

TEST(NavData160Gps, RejectsCorruptCrcWithoutReplacingLatestFix) {
  MockSerial serial;
  drv::NavData160GpsDriver driver{config_for(serial)};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  auto frame = make_frame();
  frame.back() ^= 0xFFU;
  serial.inject(frame);

  EXPECT_EQ(driver.read().status, hal::HalStatus::TIMEOUT);
  EXPECT_EQ(driver.counters().crc_errors, 1U);
  EXPECT_EQ(driver.counters().valid_frames, 0U);
}

TEST(NavData160Gps, ResynchronizesAfterGarbageAndRepeatedSync1) {
  MockSerial serial;
  drv::NavData160GpsDriver driver{config_for(serial)};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  serial.inject({0x00U, 0x55U, drv::kSync1});
  auto frame = make_frame(12.5F, 42.0F, 200.0F);
  serial.inject(frame);

  const auto fix = driver.read();
  EXPECT_EQ(fix.status, hal::HalStatus::OK);
  EXPECT_DOUBLE_EQ(fix.lat_deg, 12.5);
  EXPECT_DOUBLE_EQ(fix.lon_deg, 42.0);
}

TEST(NavData160Gps, DrainBudgetPreservesPartialFrameAcrossCalls) {
  MockSerial serial;
  auto config = config_for(serial);
  config.drain_budget_bytes = 100U;
  drv::NavData160GpsDriver driver{config};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  serial.inject(make_frame());

  EXPECT_EQ(driver.read().status, hal::HalStatus::TIMEOUT);
  EXPECT_EQ(driver.read().status, hal::HalStatus::OK);
  EXPECT_EQ(driver.counters().bytes_read, drv::kFrameBytes);
}

TEST(NavData160Gps, RejectsNonPhysicalLatitude) {
  MockSerial serial;
  drv::NavData160GpsDriver driver{config_for(serial)};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  serial.inject(make_frame(120.0F, 0.0F, 100.0F));

  EXPECT_EQ(driver.read().status, hal::HalStatus::TIMEOUT);
  EXPECT_EQ(driver.counters().invalid_payloads, 1U);
}
