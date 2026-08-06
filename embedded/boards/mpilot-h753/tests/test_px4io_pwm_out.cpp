// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MPILOT-PX4IO-PWM-001

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

#include "hal/hal_types.hpp"
#include "px4io_pwm_out.hpp"

namespace {

using jihad::boards::mpilot_h753::Px4IoPwmOut;
using jihad::hal::HalStatus;
using jihad::hal::PwmProtocol;

std::uint8_t crc8(const std::uint8_t *bytes, std::size_t size) {
  std::uint8_t crc = 0U;
  for (std::size_t index = 0U; index < size; ++index) {
    crc ^= bytes[index];
    for (unsigned bit = 0U; bit < 8U; ++bit) {
      crc = static_cast<std::uint8_t>(
          (crc & 0x80U) != 0U ? (crc << 1U) ^ 0x07U : crc << 1U);
    }
  }
  return crc;
}

struct Transaction {
  std::uint8_t code{0U};
  std::uint8_t count{0U};
  std::uint8_t page{0U};
  std::uint8_t offset{0U};
  std::vector<std::uint16_t> registers{};
};

class FakeIoSerial final : public jihad::hal::ISerial {
public:
  HalStatus open(const char *, const jihad::hal::SerialConfig &config) override {
    config_ = config;
    open_ = true;
    return open_status_;
  }
  HalStatus close() override {
    open_ = false;
    return HalStatus::OK;
  }
  HalStatus write(const std::uint8_t *data, std::size_t size,
                  std::size_t *written) override {
    if (written != nullptr) {
      *written = 0U;
    }
    if (!open_ || data == nullptr || size < 4U) {
      return HalStatus::NOT_INITIALIZED;
    }
    packets.emplace_back(data, data + size);
    Transaction transaction{};
    transaction.code = data[0] & 0xC0U;
    transaction.count = data[0] & 0x3FU;
    transaction.page = data[2];
    transaction.offset = data[3];
    for (std::uint8_t index = 0U; index < transaction.count; ++index) {
      transaction.registers.push_back(static_cast<std::uint16_t>(
          static_cast<std::uint16_t>(data[4U + (2U * index)]) |
          (static_cast<std::uint16_t>(data[5U + (2U * index)]) << 8U)));
    }
    transactions.push_back(transaction);
    if (written != nullptr) {
      *written = size;
    }
    enqueue_response(transaction);
    return HalStatus::OK;
  }
  HalStatus read(std::uint8_t *buffer, std::size_t capacity,
                 std::size_t *read_count) override {
    if (read_count != nullptr) {
      *read_count = 0U;
    }
    if (rx_offset_ >= rx_.size()) {
      return HalStatus::TIMEOUT;
    }
    const std::size_t count = std::min(capacity, rx_.size() - rx_offset_);
    std::memcpy(buffer, rx_.data() + rx_offset_, count);
    rx_offset_ += count;
    if (read_count != nullptr) {
      *read_count = count;
    }
    return HalStatus::OK;
  }
  std::size_t bytes_available() override {
    return rx_offset_ < rx_.size() ? rx_.size() - rx_offset_ : 0U;
  }
  bool is_open() const override { return open_; }
  const char *name() const override { return "fake-px4io"; }

  void set_protocol_version(std::uint16_t version) { protocol_version_ = version; }
  void corrupt_next_responses(unsigned count) { corrupt_response_count_ = count; }
  const jihad::hal::SerialConfig &config() const { return config_; }

  std::vector<Transaction> transactions{};
  std::vector<std::vector<std::uint8_t>> packets{};

private:
  void enqueue_response(const Transaction &transaction) {
    rx_.clear();
    rx_offset_ = 0U;
    if (transaction.code == 0U) {
      rx_.resize(4U + (2U * transaction.count), 0U);
      rx_[0] = transaction.count;
      const std::array<std::uint16_t, 6U> config{
          protocol_version_, 2U, 0U, 64U, 8U, 6U};
      for (std::uint8_t index = 0U; index < transaction.count; ++index) {
        const auto value = config[index];
        rx_[4U + (2U * index)] = static_cast<std::uint8_t>(value & 0xFFU);
        rx_[5U + (2U * index)] = static_cast<std::uint8_t>(value >> 8U);
      }
    } else {
      rx_.resize(4U, 0U);
    }
    rx_[1] = crc8(rx_.data(), rx_.size());
    if (corrupt_response_count_ > 0U) {
      rx_[1] ^= 0xFFU;
      --corrupt_response_count_;
    }
  }

  HalStatus open_status_{HalStatus::OK};
  jihad::hal::SerialConfig config_{};
  std::vector<std::uint8_t> rx_{};
  std::size_t rx_offset_{0U};
  std::uint16_t protocol_version_{Px4IoPwmOut::kProtocolVersion};
  unsigned corrupt_response_count_{0U};
  bool open_{false};
};

TEST(MpilotPx4IoPwm, InitVerifiesIoAndProgramsSafeP9State) {
  FakeIoSerial serial;
  Px4IoPwmOut pwm{&serial};

  ASSERT_EQ(pwm.init(), HalStatus::OK);
  EXPECT_EQ(serial.config().baud_rate, 1'500'000U);
  EXPECT_EQ(pwm.num_channels(), 6U);
  ASSERT_EQ(serial.transactions.size(), 6U);
  EXPECT_EQ(serial.transactions[0].page, 0U);
  EXPECT_EQ(serial.transactions[0].offset, 0U);
  EXPECT_EQ(serial.transactions[0].count, 6U);
  ASSERT_EQ(serial.packets[0].size(), 16U);
  EXPECT_EQ(serial.packets[0][0], 0x06U);
  EXPECT_EQ(serial.packets[0][1], 0x0CU); // PX4 protocol.h CRC-8 vector.
  EXPECT_EQ(serial.transactions[1].page, 55U);
  EXPECT_EQ(serial.transactions[2].page, 109U);
  EXPECT_EQ(serial.transactions[3].page, 54U);
  EXPECT_EQ(serial.transactions[4].page, 50U);
  EXPECT_EQ(serial.transactions[4].offset, 3U);
  EXPECT_EQ(serial.transactions[4].registers, std::vector<std::uint16_t>{400U});
  EXPECT_EQ(serial.transactions[5].page, 50U);
  EXPECT_EQ(serial.transactions[5].offset, 1U);
  EXPECT_EQ(serial.transactions[5].registers, std::vector<std::uint16_t>{3U});
  for (std::size_t index = 1U; index <= 3U; ++index) {
    EXPECT_EQ(serial.transactions[index].registers,
              std::vector<std::uint16_t>(6U, 1500U));
  }
}

TEST(MpilotPx4IoPwm, Pwm400WriteReachesRequestedP9ChannelAndClamps) {
  FakeIoSerial serial;
  Px4IoPwmOut pwm{&serial};
  ASSERT_EQ(pwm.init(), HalStatus::OK);
  ASSERT_EQ(pwm.configure_channel(2U, PwmProtocol::PWM_400HZ), HalStatus::OK);
  ASSERT_EQ(pwm.write_pulse_us(2U, 2500U), HalStatus::OK);

  const auto &write = serial.transactions.back();
  EXPECT_EQ(write.page, 54U);
  EXPECT_EQ(write.offset, 2U);
  EXPECT_EQ(write.registers, std::vector<std::uint16_t>{2200U});
}

TEST(MpilotPx4IoPwm, UnsupportedDshotAndInvalidChannelFailLoud) {
  FakeIoSerial serial;
  Px4IoPwmOut pwm{&serial};
  ASSERT_EQ(pwm.init(), HalStatus::OK);
  EXPECT_EQ(pwm.configure_channel(0U, PwmProtocol::DSHOT600),
            HalStatus::NOT_SUPPORTED);
  EXPECT_EQ(pwm.configure_channel(6U, PwmProtocol::PWM_400HZ),
            HalStatus::INVALID_PARAM);
  EXPECT_EQ(pwm.write_dshot(0U, 100U, false), HalStatus::NOT_SUPPORTED);
}

TEST(MpilotPx4IoPwm, ProtocolMismatchRefusesRuntimeAuthority) {
  FakeIoSerial serial;
  serial.set_protocol_version(4U);
  Px4IoPwmOut pwm{&serial};
  EXPECT_EQ(pwm.init(), HalStatus::NOT_SUPPORTED);
  ASSERT_EQ(serial.transactions.size(), 1U);
}

TEST(MpilotPx4IoPwm, CorruptReplyIsRetriedBeforeAuthorityIsGranted) {
  FakeIoSerial serial;
  serial.corrupt_next_responses(1U);
  Px4IoPwmOut pwm{&serial};

  EXPECT_EQ(pwm.init(), HalStatus::OK);
  ASSERT_GE(serial.transactions.size(), 2U);
  EXPECT_EQ(serial.transactions[0].page, 0U);
  EXPECT_EQ(serial.transactions[1].page, 0U);
}

TEST(MpilotPx4IoPwm, ThreeCorruptRepliesFailClosedWithCrcError) {
  FakeIoSerial serial;
  serial.corrupt_next_responses(3U);
  Px4IoPwmOut pwm{&serial};

  EXPECT_EQ(pwm.init(), HalStatus::CRC_ERROR);
  EXPECT_EQ(serial.transactions.size(), 3U);
}

TEST(MpilotPx4IoPwm, CommandBeforeInitializationCannotReachP9) {
  FakeIoSerial serial;
  Px4IoPwmOut pwm{&serial};

  EXPECT_EQ(pwm.configure_channel(0U, PwmProtocol::PWM_400HZ), HalStatus::OK);
  EXPECT_EQ(pwm.write_pulse_us(0U, 1500U), HalStatus::NOT_INITIALIZED);
  EXPECT_TRUE(serial.transactions.empty());
}

} // namespace
