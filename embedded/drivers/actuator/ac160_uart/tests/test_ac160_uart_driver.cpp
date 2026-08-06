// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DRV-AC160-001 SR-PROT-AC160-001

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

#include <gtest/gtest.h>

#include "ac160_uart_driver.hpp"

namespace ac = jihad::drivers::ac160_uart;
namespace hal = jihad::hal;

namespace {

class FakeSerial final : public hal::ISerial {
public:
  hal::HalStatus open(const char *, const hal::SerialConfig &config) override {
    last_config = config;
    opened = open_status == hal::HalStatus::OK;
    ++open_calls;
    return open_status;
  }
  hal::HalStatus close() override {
    opened = false;
    ++close_calls;
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(const std::uint8_t *data, std::size_t len,
                       std::size_t *written) override {
    if (written != nullptr) {
      *written = write_status == hal::HalStatus::OK ? len : 0U;
    }
    if (write_status == hal::HalStatus::OK) {
      tx.insert(tx.end(), data, data + len);
    }
    ++write_calls;
    return write_status;
  }
  hal::HalStatus read(std::uint8_t *buffer, std::size_t capacity,
                      std::size_t *count) override {
    const std::size_t available =
        rx.size() < capacity ? rx.size() : capacity;
    for (std::size_t index = 0U; index < available; ++index) {
      buffer[index] = rx[index];
    }
    rx.erase(rx.begin(), rx.begin() + static_cast<std::ptrdiff_t>(available));
    if (count != nullptr) {
      *count = available;
    }
    return available == 0U ? hal::HalStatus::TIMEOUT : hal::HalStatus::OK;
  }
  std::size_t bytes_available() override { return rx.size(); }
  bool is_open() const override { return opened; }
  const char *name() const override { return "fake-serial"; }

  hal::SerialConfig last_config{};
  hal::HalStatus open_status{hal::HalStatus::OK};
  hal::HalStatus write_status{hal::HalStatus::OK};
  bool opened{false};
  int open_calls{0};
  int close_calls{0};
  int write_calls{0};
  std::vector<std::uint8_t> tx{};
  std::vector<std::uint8_t> rx{};
};

std::array<std::uint8_t, ac::kResponseFrameBytes>
response(std::uint8_t opcode, std::uint16_t id, std::uint16_t value) {
  std::array<std::uint8_t, ac::kResponseFrameBytes> frame{};
  frame[0] = ac::Ac160UartDriver::header_for(opcode, id);
  frame[1] = static_cast<std::uint8_t>(id & 0x7FU);
  frame[2] = 0U;
  frame[3] = 0U;
  frame[4] = static_cast<std::uint8_t>((value >> 7U) & 0x7FU);
  frame[5] = static_cast<std::uint8_t>(value & 0x7FU);
  frame[6] = ac::Ac160UartDriver::response_crc(frame.data());
  return frame;
}

ac::Ac160UartDriver driver(FakeSerial &command, FakeSerial &extra0,
                           FakeSerial &extra1) {
  ac::Ac160Config config{};
  config.command_bus = &command;
  config.feedback_buses = {&command, &extra0, &extra1};
  return ac::Ac160UartDriver{config};
}

std::uint64_t fake_timestamp(void *user) {
  return *static_cast<std::uint64_t *>(user);
}

} // namespace

TEST(Ac160Protocol, CenterFrameMatchesRetainedWireExample) {
  std::array<std::uint8_t, ac::kRequestFrameBytes> frame{};
  ASSERT_TRUE(ac::Ac160UartDriver::build_position_frame(1U, 0.0, &frame));
  const std::array<std::uint8_t, ac::kRequestFrameBytes> expected{
      0x88U, 0x01U, 0x3FU, 0x7FU, 0x49U};
  EXPECT_EQ(frame, expected);
}

TEST(Ac160Protocol, AngleConversionClampsAtRotaryMechanicalEnvelope) {
  std::array<std::uint8_t, ac::kRequestFrameBytes> positive{};
  std::array<std::uint8_t, ac::kRequestFrameBytes> negative{};
  bool clamped = false;
  ASSERT_TRUE(ac::Ac160UartDriver::build_position_frame(
      2U, 100.0 * ac::kRadPerDegree, &positive, &clamped));
  EXPECT_TRUE(clamped);
  // Retained evidence is one-count asymmetric: center 8191 + 25*40 = 9191,
  // while the recorded positive hardware bound is 9192. Do not silently
  // rewrite either source fact.
  constexpr std::int32_t kPositiveCommandCount = 9191;
  EXPECT_EQ(positive[2],
            static_cast<std::uint8_t>(kPositiveCommandCount >> 7U));
  EXPECT_EQ(positive[3],
            static_cast<std::uint8_t>(kPositiveCommandCount & 0x7FU));
  ASSERT_TRUE(ac::Ac160UartDriver::build_position_frame(
      2U, -100.0 * ac::kRadPerDegree, &negative, &clamped));
  EXPECT_EQ(negative[2], static_cast<std::uint8_t>(ac::kMinimumCount >> 7U));
  EXPECT_EQ(negative[3], static_cast<std::uint8_t>(ac::kMinimumCount & 0x7FU));
}

TEST(Ac160Driver, InitOpensEachDistinctBusOnceAs115200EightNOne) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  EXPECT_EQ(command.open_calls, 1);
  EXPECT_EQ(extra0.open_calls, 1);
  EXPECT_EQ(extra1.open_calls, 1);
  EXPECT_EQ(command.last_config.baud_rate, 115200U);
  EXPECT_EQ(command.last_config.data_bits, 8U);
  EXPECT_EQ(command.last_config.parity, hal::Parity::NONE);
  EXPECT_EQ(command.last_config.stop_bits, hal::StopBits::ONE);
}

TEST(Ac160Driver, InvalidOrDuplicateIdsFailClosedBeforeOpeningBus) {
  FakeSerial command;
  ac::Ac160Config config{};
  config.command_bus = &command;
  config.servo_ids = {1U, 1U, 3U, 4U};
  ac::Ac160UartDriver subject{config};
  EXPECT_EQ(subject.init(), hal::HalStatus::INVALID_PARAM);
  EXPECT_EQ(command.open_calls, 0);
}

TEST(Ac160Driver, WriteSendsExactlyFourBoundedFrames) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  hal::ServoCommand command_value{};
  command_value.angle_rad = {0.0, 1.0 * ac::kRadPerDegree,
                             -1.0 * ac::kRadPerDegree,
                             30.0 * ac::kRadPerDegree};
  EXPECT_EQ(subject.write(command_value), hal::HalStatus::OK);
  EXPECT_EQ(command.write_calls, 4);
  EXPECT_EQ(command.tx.size(), 4U * ac::kRequestFrameBytes);
  EXPECT_EQ(subject.counters().command_rounds, 1U);
  EXPECT_EQ(subject.counters().clamped_commands, 1U);
}

TEST(Ac160Driver, WriteFailureAttemptsCenterAndRemainsFailLoud) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  command.write_status = hal::HalStatus::BUS_ERROR;
  hal::ServoCommand value{};
  EXPECT_EQ(subject.write(value), hal::HalStatus::BUS_ERROR);
  EXPECT_EQ(subject.counters().tx_failures, 2U);
  EXPECT_EQ(subject.counters().center_attempts, 1U);
}

TEST(Ac160Driver, InvalidLaterChannelCannotEmitPartialCommandRound) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  hal::ServoCommand value{};
  value.angle_rad[2] = __builtin_nan("");
  EXPECT_EQ(subject.write(value), hal::HalStatus::INVALID_PARAM);
  // The rejected application round emits no application frame. The four
  // frames below are the configured safety-centering attempt.
  EXPECT_EQ(command.write_calls, 4);
  EXPECT_EQ(subject.counters().position_frames, 4U);
  EXPECT_EQ(subject.counters().center_attempts, 1U);
}

TEST(Ac160Parser, ValidFeedbackIsRoutedByIdentifierAcrossPorts) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  const auto fin3 = response(0x88U, 3U, 8231U);
  extra1.rx.assign(fin3.begin(), fin3.end());
  const auto feedback = subject.read_feedback();
  EXPECT_TRUE(feedback.reachable[2]);
  EXPECT_NEAR(feedback.angle_rad[2], ac::kRadPerDegree, 1.0e-12);
  EXPECT_FALSE(feedback.reachable[0]);
  EXPECT_EQ(subject.counters().valid_responses, 1U);
}

TEST(Ac160Parser, BadCrcDoesNotPublishReachability) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  auto bad = response(0x88U, 1U, 8191U);
  bad[6] ^= 1U;
  command.rx.assign(bad.begin(), bad.end());
  const auto feedback = subject.read_feedback();
  EXPECT_FALSE(feedback.reachable[0]);
  EXPECT_EQ(subject.counters().crc_errors, 1U);
}

TEST(Ac160Parser, NewHeaderRecoversImmediatelyAfterDroppedByte) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  auto complete = response(0x88U, 4U, 8151U);
  command.rx = {0x88U, 0x01U, 0x00U};
  command.rx.insert(command.rx.end(), complete.begin(), complete.end());
  const auto feedback = subject.read_feedback();
  EXPECT_EQ(subject.counters().desync_events, 1U);
  EXPECT_TRUE(feedback.reachable[3]);
  EXPECT_NEAR(feedback.angle_rad[3], -ac::kRadPerDegree, 1.0e-12);
}

TEST(Ac160Parser, UnknownIdentifierIsCountedButNeverMisrouted) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  auto subject = driver(command, extra0, extra1);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  const auto unknown = response(0x88U, 8U, 8191U);
  command.rx.assign(unknown.begin(), unknown.end());
  const auto feedback = subject.read_feedback();
  EXPECT_EQ(subject.counters().unknown_ids, 1U);
  for (bool reachable : feedback.reachable) {
    EXPECT_FALSE(reachable);
  }
}

TEST(Ac160Parser, ReachabilityExpiresAfterConfiguredSilence) {
  FakeSerial command;
  FakeSerial extra0;
  FakeSerial extra1;
  std::uint64_t now_us = 100U;
  ac::Ac160Config config{};
  config.command_bus = &command;
  config.feedback_buses = {&command, &extra0, &extra1};
  config.timestamp_us = &fake_timestamp;
  config.timestamp_user = &now_us;
  config.feedback_timeout_us = 50U;
  ac::Ac160UartDriver subject{config};
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);

  const auto first = response(0x88U, 1U, 8191U);
  command.rx.assign(first.begin(), first.end());
  EXPECT_TRUE(subject.read_feedback().reachable[0]);

  now_us = 151U;
  const auto expired = subject.read_feedback();
  EXPECT_FALSE(expired.reachable[0]);
  EXPECT_EQ(expired.status, hal::HalStatus::TIMEOUT);
}
