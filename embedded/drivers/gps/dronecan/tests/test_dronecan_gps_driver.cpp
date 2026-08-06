// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DRV-DRONECAN-GPS-001

#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

#include "dronecan_fix2_codec.hpp"
#include "dronecan_gps_driver.hpp"

namespace {

using jihad::drivers::dronecan_gps::DecodedFix2;
using jihad::drivers::dronecan_gps::DronecanGpsConfig;
using jihad::drivers::dronecan_gps::DronecanGpsDriver;
using jihad::drivers::dronecan_gps::Fix2Codec;
using jihad::drivers::dronecan_gps::kFix2DataTypeId;
using jihad::hal::CanFrame;
using jihad::hal::HalStatus;

class BitWriter {
public:
  void write_unsigned(std::uint64_t value, std::uint8_t width) {
    std::array<std::uint8_t, 9U> packed{};
    const std::uint8_t byte_count =
        static_cast<std::uint8_t>((width + 7U) / 8U);
    for (std::uint8_t index = 0U; index < byte_count; ++index) {
      packed[index] = static_cast<std::uint8_t>(value >> (8U * index));
    }
    if ((width & 7U) != 0U) {
      packed[width >> 3U] =
          static_cast<std::uint8_t>(packed[width >> 3U]
                                    << (8U - (width & 7U)));
    }
    for (std::uint8_t index = 0U; index < width; ++index) {
      const std::uint8_t bit = static_cast<std::uint8_t>(
          (packed[index >> 3U] >>
           (7U - static_cast<unsigned>(index & 7U))) &
          1U);
      const std::size_t target = bit_position_ + index;
      bytes_[target >> 3U] |= static_cast<std::uint8_t>(
          bit << (7U - static_cast<unsigned>(target & 7U)));
    }
    bit_position_ += width;
  }

  void write_signed(std::int64_t value, std::uint8_t width) {
    std::uint64_t raw = 0U;
    std::memcpy(&raw, &value, sizeof(value));
    if (width < 64U) {
      raw &= (static_cast<std::uint64_t>(1U) << width) - 1U;
    }
    write_unsigned(raw, width);
  }

  void skip(std::uint8_t width) { bit_position_ += width; }

  std::vector<std::uint8_t> finish() const {
    return std::vector<std::uint8_t>(
        bytes_.begin(), bytes_.begin() +
                            static_cast<std::ptrdiff_t>((bit_position_ + 7U) /
                                                       8U));
  }

private:
  std::array<std::uint8_t, 128U> bytes_{};
  std::size_t bit_position_{0U};
};

std::vector<std::uint8_t> make_fix2_payload() {
  BitWriter writer;
  writer.write_unsigned(42U, 56U);
  writer.write_unsigned(123456789U, 56U);
  writer.write_unsigned(1U, 3U);
  writer.skip(13U);
  writer.write_unsigned(18U, 8U);
  writer.write_signed(4434567890LL, 37U);
  writer.write_signed(1512345678LL, 37U);
  writer.write_signed(2234567, 27U);
  writer.write_signed(2210000, 27U);
  for (const float velocity : {12.5F, -3.25F, 0.5F}) {
    std::uint32_t bits = 0U;
    std::memcpy(&bits, &velocity, sizeof(bits));
    writer.write_unsigned(bits, 32U);
  }
  writer.write_unsigned(14U, 6U);
  writer.write_unsigned(3U, 2U);
  writer.write_unsigned(0U, 4U);
  writer.write_unsigned(0U, 6U);
  writer.write_unsigned(0U, 6U);
  writer.write_unsigned(0x3E00U, 16U); // float16 1.5
  return writer.finish();
}

std::vector<CanFrame> transfer_frames(const std::vector<std::uint8_t> &payload,
                                      std::uint8_t node = 125U,
                                      std::uint8_t transfer_id = 7U) {
  std::vector<CanFrame> frames;
  const std::uint16_t crc =
      Fix2Codec::transfer_crc(payload.data(), payload.size());
  std::size_t offset = 0U;
  std::uint8_t toggle = 0U;
  bool first = true;
  while (offset < payload.size()) {
    CanFrame frame{};
    frame.id = (static_cast<std::uint32_t>(kFix2DataTypeId) << 8U) | node;
    frame.extended = true;
    std::size_t data_index = 0U;
    if (first) {
      frame.data[data_index++] = static_cast<std::uint8_t>(crc & 0xFFU);
      frame.data[data_index++] = static_cast<std::uint8_t>(crc >> 8U);
    }
    const std::size_t capacity = 7U - data_index;
    const std::size_t remaining = payload.size() - offset;
    const std::size_t chunk = remaining < capacity ? remaining : capacity;
    for (std::size_t index = 0U; index < chunk; ++index) {
      frame.data[data_index++] = payload[offset + index];
    }
    offset += chunk;
    std::uint8_t tail =
        static_cast<std::uint8_t>((toggle << 5U) | transfer_id);
    if (first) {
      tail |= 0x80U;
    }
    if (offset == payload.size()) {
      tail |= 0x40U;
    }
    frame.data[data_index++] = tail;
    frame.dlc = static_cast<std::uint8_t>(data_index);
    frames.push_back(frame);
    first = false;
    toggle ^= 1U;
  }
  return frames;
}

class FakeCan final : public jihad::hal::ICanBus {
public:
  HalStatus init(std::uint32_t bitrate) override {
    init_bitrate = bitrate;
    return init_status;
  }
  HalStatus send_frame(const CanFrame &) override {
    return HalStatus::NOT_SUPPORTED;
  }
  HalStatus recv_frame(CanFrame *frame) override {
    if (frame == nullptr) {
      return HalStatus::INVALID_PARAM;
    }
    if (next >= frames.size()) {
      return HalStatus::TIMEOUT;
    }
    *frame = frames[next++];
    return HalStatus::OK;
  }
  HalStatus set_filter(std::uint32_t, std::uint32_t, bool) override {
    return HalStatus::NOT_SUPPORTED;
  }
  std::uint32_t rx_count() const override {
    return static_cast<std::uint32_t>(next);
  }
  std::uint32_t tx_count() const override { return 0U; }
  std::uint32_t error_count() const override { return 0U; }
  const char *name() const override { return "fake-can"; }

  std::vector<CanFrame> frames;
  std::size_t next{0U};
  std::uint32_t init_bitrate{0U};
  HalStatus init_status{HalStatus::OK};
};

std::uint64_t now(void *user) {
  return *static_cast<std::uint64_t *>(user);
}

TEST(DronecanFix2Codec, SignatureSeedMatchesDonorBenchState) {
  EXPECT_EQ(Fix2Codec::signature_seed_crc(), 0xC798U);
}

TEST(DronecanFix2Codec, ReassemblesAndDecodesFix2) {
  Fix2Codec codec;
  DecodedFix2 decoded{};
  bool complete = false;
  std::uint64_t time = 100U;
  for (const auto &frame : transfer_frames(make_fix2_payload())) {
    complete = codec.feed(frame, time++, &decoded);
  }
  ASSERT_TRUE(complete);
  EXPECT_NEAR(decoded.fix.lat_deg, 15.12345678, 1.0e-8);
  EXPECT_NEAR(decoded.fix.lon_deg, 44.34567890, 1.0e-8);
  EXPECT_NEAR(decoded.fix.alt_msl_m, 2210.0, 1.0e-9);
  EXPECT_NEAR(decoded.fix.vel_ned_m_s[0], 12.5, 1.0e-9);
  EXPECT_NEAR(decoded.pdop, 1.5F, 1.0e-6F);
  EXPECT_EQ(decoded.source_node_id, 125U);
  EXPECT_EQ(codec.counters().completed_transfers, 1U);
}

TEST(DronecanFix2Codec, RejectsWrongNodeAndBadCrc) {
  Fix2Codec codec;
  DecodedFix2 decoded{};
  auto foreign = transfer_frames(make_fix2_payload(), 124U);
  for (const auto &frame : foreign) {
    EXPECT_FALSE(codec.feed(frame, 100U, &decoded));
  }
  EXPECT_EQ(codec.counters().foreign_node_frames, foreign.size());

  auto damaged = transfer_frames(make_fix2_payload());
  damaged[1].data[0] ^= 0x01U;
  for (const auto &frame : damaged) {
    EXPECT_FALSE(codec.feed(frame, 200U, &decoded));
  }
  EXPECT_EQ(codec.counters().crc_errors, 1U);
}

TEST(DronecanFix2Codec, RejectsToggleBreakAndExpiresTransfer) {
  Fix2Codec codec{125U, 10U};
  DecodedFix2 decoded{};
  auto frames = transfer_frames(make_fix2_payload());
  ASSERT_GT(frames.size(), 2U);
  EXPECT_FALSE(codec.feed(frames[0], 1U, &decoded));
  frames[1].data[frames[1].dlc - 1U] ^= 0x20U;
  EXPECT_FALSE(codec.feed(frames[1], 2U, &decoded));
  EXPECT_EQ(codec.counters().toggle_errors, 1U);

  EXPECT_FALSE(codec.feed(frames[0], 10U, &decoded));
  CanFrame ignored{};
  ignored.extended = true;
  ignored.dlc = 1U;
  ignored.data[0] = 0xC0U;
  EXPECT_FALSE(codec.feed(ignored, 21U, &decoded));
  EXPECT_EQ(codec.counters().transfer_timeouts, 1U);
}

TEST(DronecanGpsDriver, PublishesFreshFixAndFailsStale) {
  FakeCan bus;
  bus.frames = transfer_frames(make_fix2_payload());
  std::uint64_t clock = 1000U;
  DronecanGpsConfig config{};
  config.bus = &bus;
  config.timestamp_us = &now;
  config.timestamp_user = &clock;
  DronecanGpsDriver driver{config};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  EXPECT_EQ(bus.init_bitrate, 1'000'000U);

  const auto fix = driver.read();
  EXPECT_EQ(fix.status, HalStatus::OK);
  EXPECT_EQ(fix.timestamp_us, 1000U);
  EXPECT_EQ(driver.latest_source_node_id(), 125U);
  EXPECT_EQ(driver.counters().fixes_published, 1U);

  clock += 500'001U;
  EXPECT_EQ(driver.read().status, HalStatus::TIMEOUT);
  EXPECT_EQ(driver.counters().stale_reads, 1U);
}

TEST(DronecanGpsDriver, InvalidConfigAndBusFailureAreLoud) {
  std::uint64_t clock = 1U;
  DronecanGpsConfig config{};
  config.timestamp_us = &now;
  config.timestamp_user = &clock;
  DronecanGpsDriver missing_bus{config};
  EXPECT_EQ(missing_bus.init(), HalStatus::INVALID_PARAM);

  FakeCan bus;
  bus.init_status = HalStatus::BUS_ERROR;
  config.bus = &bus;
  DronecanGpsDriver failed_bus{config};
  EXPECT_EQ(failed_bus.init(), HalStatus::BUS_ERROR);
}

} // namespace
