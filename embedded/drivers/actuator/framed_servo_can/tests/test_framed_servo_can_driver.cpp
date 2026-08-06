// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DRV-FRAMED-SERVO-CAN-001, SR-PROT-FRAMED-SERVO-001

#include <gtest/gtest.h>

#include <cstdint>
#include <vector>

#include "drivers/actuator/framed_servo_can/framed_servo_can_driver.hpp"

namespace drv = jihad::drivers::framed_servo_can;
namespace hal = jihad::hal;

namespace {

class FakeCanBus final : public hal::ICanBus {
public:
  hal::HalStatus init(std::uint32_t bitrate_bps) override {
    ++init_calls;
    last_bitrate_bps = bitrate_bps;
    return init_status;
  }

  hal::HalStatus send_frame(const hal::CanFrame &frame) override {
    ++send_calls;
    if (send_calls == fail_on_send_call) {
      return send_status;
    }
    frames.push_back(frame);
    return hal::HalStatus::OK;
  }

  hal::HalStatus recv_frame(hal::CanFrame *) override {
    return hal::HalStatus::TIMEOUT;
  }

  hal::HalStatus set_filter(std::uint32_t, std::uint32_t, bool) override {
    return hal::HalStatus::OK;
  }

  std::uint32_t rx_count() const override { return 0U; }
  std::uint32_t tx_count() const override {
    return static_cast<std::uint32_t>(frames.size());
  }
  std::uint32_t error_count() const override { return 0U; }
  const char *name() const override { return "fake-can"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::HalStatus send_status{hal::HalStatus::BUS_ERROR};
  std::uint32_t last_bitrate_bps{0U};
  int init_calls{0};
  int send_calls{0};
  int fail_on_send_call{-1};
  std::vector<hal::CanFrame> frames{};
};

drv::FramedServoCanDriver driver(FakeCanBus &bus) {
  drv::FramedServoCanConfig config{};
  config.bus = &bus;
  config.bitrate_bps = 500'000U;
  return drv::FramedServoCanDriver{config};
}

} // namespace

TEST(FramedServoCanProtocol, CenterFrameMatchesSuppliedRajBytes) {
  hal::CanFrame frame{};
  ASSERT_TRUE(drv::FramedServoCanDriver::build_position_frame(1U, 0x101U, 8191U,
                                                              &frame));
  EXPECT_EQ(frame.id, 0x101U);
  EXPECT_FALSE(frame.extended);
  EXPECT_FALSE(frame.remote);
  EXPECT_EQ(frame.dlc, 5U);
  EXPECT_EQ(frame.data[0], 0x88U);
  EXPECT_EQ(frame.data[1], 0x01U);
  EXPECT_EQ(frame.data[2], 0x3FU);
  EXPECT_EQ(frame.data[3], 0x7FU);
  EXPECT_EQ(frame.data[4], 0x49U);
}

TEST(FramedServoCanProtocol, HighIdentifierBitsOccupyHeaderLowBits) {
  hal::CanFrame frame{};
  ASSERT_TRUE(drv::FramedServoCanDriver::build_position_frame(0x181U, 0x321U,
                                                              0x0123U, &frame));
  EXPECT_EQ(frame.data[0], 0x8BU);
  EXPECT_EQ(frame.data[1], 0x01U);
  EXPECT_EQ(frame.data[2], 0x02U);
  EXPECT_EQ(frame.data[3], 0x23U);
  EXPECT_EQ(frame.data[4],
            static_cast<std::uint8_t>((0x8BU ^ 0x01U ^ 0x02U ^ 0x23U) & 0x7FU));
}

TEST(FramedServoCanProtocol, RejectsValuesOutsideWireDomains) {
  hal::CanFrame frame{};
  EXPECT_FALSE(drv::FramedServoCanDriver::build_position_frame(0U, 0x101U,
                                                               8191U, &frame));
  EXPECT_FALSE(drv::FramedServoCanDriver::build_position_frame(1U, 0x800U,
                                                               8191U, &frame));
  EXPECT_FALSE(drv::FramedServoCanDriver::build_position_frame(
      1U, 0x101U, 0x4000U, &frame));
}

TEST(FramedServoCanDriver, ConfiguredBitrateInitialisesOwnedBus) {
  FakeCanBus bus;
  auto subject = driver(bus);
  EXPECT_EQ(subject.init(), hal::HalStatus::OK);
  EXPECT_EQ(bus.init_calls, 1);
  EXPECT_EQ(bus.last_bitrate_bps, 500000U);
  EXPECT_TRUE(subject.is_initialised());
}

TEST(FramedServoCanDriver, SharedBusCanRetainBoardLevelInitialisation) {
  FakeCanBus bus;
  drv::FramedServoCanConfig config{};
  config.bus = &bus;
  config.initialise_bus = false;
  drv::FramedServoCanDriver subject{config};
  EXPECT_EQ(subject.init(), hal::HalStatus::OK);
  EXPECT_EQ(bus.init_calls, 0);
}

TEST(FramedServoCanDriver, MissingBusFailsLoudlyAsNotInitialised) {
  drv::FramedServoCanConfig config{};
  drv::FramedServoCanDriver subject{config};
  EXPECT_EQ(subject.init(), hal::HalStatus::NOT_INITIALIZED);
  EXPECT_FALSE(subject.is_initialised());
}

TEST(FramedServoCanDriver, InvalidConfigurationFailsBeforeBusMutation) {
  FakeCanBus bus;
  drv::FramedServoCanConfig config{};
  config.bus = &bus;
  config.bitrate_bps = 500'000U;
  config.servo_ids = {1U, 1U, 3U, 4U};
  drv::FramedServoCanDriver duplicate_ids{config};
  EXPECT_EQ(duplicate_ids.init(), hal::HalStatus::INVALID_PARAM);
  EXPECT_EQ(bus.init_calls, 0);

  config.servo_ids = {1U, 2U, 3U, 4U};
  config.can_ids[3] = 0x800U;
  drv::FramedServoCanDriver extended_id{config};
  EXPECT_EQ(extended_id.init(), hal::HalStatus::INVALID_PARAM);
  EXPECT_EQ(bus.init_calls, 0);
}

TEST(FramedServoCanDriver, BusInitFailurePropagatesAndIsCounted) {
  FakeCanBus bus;
  bus.init_status = hal::HalStatus::BUS_ERROR;
  auto subject = driver(bus);
  EXPECT_EQ(subject.init(), hal::HalStatus::BUS_ERROR);
  EXPECT_FALSE(subject.is_initialised());
  EXPECT_EQ(subject.counters().bus_init_failures, 1U);
}

TEST(FramedServoCanDriver, WriteSendsFourStandardFiveByteFramesInOrder) {
  FakeCanBus bus;
  auto subject = driver(bus);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  hal::ServoCommand command{};
  command.angle_rad = {0.0, drv::kRadPerDegree, -drv::kRadPerDegree,
                       25.0 * drv::kRadPerDegree};
  ASSERT_EQ(subject.write(command), hal::HalStatus::OK);
  ASSERT_EQ(bus.frames.size(), 4U);
  for (std::size_t index = 0U; index < bus.frames.size(); ++index) {
    EXPECT_EQ(bus.frames[index].id, 0x101U + index);
    EXPECT_FALSE(bus.frames[index].extended);
    EXPECT_FALSE(bus.frames[index].remote);
    EXPECT_EQ(bus.frames[index].dlc, 5U);
    EXPECT_EQ(bus.frames[index].data[1], index + 1U);
  }
  EXPECT_EQ(bus.frames[0].data[2], 0x3FU);
  EXPECT_EQ(bus.frames[0].data[3], 0x7FU);
  EXPECT_EQ(bus.frames[1].data[3], 0x27U); // 8191 + 40 = 8231
  EXPECT_EQ(bus.frames[2].data[3], 0x57U); // 8191 - 40 = 8151
  EXPECT_EQ(bus.frames[3].data[2], 0x47U); // 8191 + 1000 = 9191
  EXPECT_EQ(bus.frames[3].data[3], 0x67U);
}

TEST(FramedServoCanDriver, MechanicalEnvelopeClampsBeforeEncoding) {
  FakeCanBus bus;
  auto subject = driver(bus);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  hal::ServoCommand command{};
  command.angle_rad = {100.0, -100.0, 0.0, 0.0};
  ASSERT_EQ(subject.write(command), hal::HalStatus::OK);
  ASSERT_EQ(bus.frames.size(), 4U);
  EXPECT_EQ(bus.frames[0].data[2], 0x47U);
  EXPECT_EQ(bus.frames[0].data[3], 0x67U); // +25 deg -> 9191
  EXPECT_EQ(bus.frames[1].data[2], 0x38U);
  EXPECT_EQ(bus.frames[1].data[3], 0x17U); // -25 deg -> 7191
  EXPECT_EQ(subject.counters().clamped_commands, 2U);
}

TEST(FramedServoCanDriver, NonFiniteLaterChannelCannotEmitPartialRound) {
  FakeCanBus bus;
  auto subject = driver(bus);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  hal::ServoCommand command{};
  command.angle_rad[3] = __builtin_nan("");
  EXPECT_EQ(subject.write(command), hal::HalStatus::INVALID_PARAM);
  EXPECT_TRUE(bus.frames.empty());
  EXPECT_EQ(subject.counters().invalid_commands, 1U);
}

TEST(FramedServoCanDriver, FirstTransmitFailureReturnsExactBusStatus) {
  FakeCanBus bus;
  auto subject = driver(bus);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  bus.fail_on_send_call = 2;
  bus.send_status = hal::HalStatus::BUSY;
  hal::ServoCommand command{};
  EXPECT_EQ(subject.write(command), hal::HalStatus::BUSY);
  EXPECT_EQ(bus.frames.size(), 1U);
  EXPECT_EQ(subject.counters().position_frames, 1U);
  EXPECT_EQ(subject.counters().tx_failures, 1U);
}

TEST(FramedServoCanDriver, PerBoardCanIdentifiersAreConstructorData) {
  FakeCanBus bus;
  drv::FramedServoCanConfig config{};
  config.bus = &bus;
  config.can_ids = {0x201U, 0x211U, 0x221U, 0x231U};
  config.servo_ids = {11U, 12U, 13U, 14U};
  config.initialise_bus = false;
  drv::FramedServoCanDriver subject{config};
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  hal::ServoCommand command{};
  ASSERT_EQ(subject.write(command), hal::HalStatus::OK);
  ASSERT_EQ(bus.frames.size(), 4U);
  EXPECT_EQ(bus.frames[0].id, 0x201U);
  EXPECT_EQ(bus.frames[3].id, 0x231U);
  EXPECT_EQ(bus.frames[0].data[1], 11U);
  EXPECT_EQ(bus.frames[3].data[1], 14U);
}

TEST(FramedServoCanDriver, FeedbackRemainsExplicitlyUnsupported) {
  FakeCanBus bus;
  auto subject = driver(bus);
  EXPECT_EQ(subject.read_feedback().status, hal::HalStatus::NOT_INITIALIZED);
  ASSERT_EQ(subject.init(), hal::HalStatus::OK);
  const auto feedback = subject.read_feedback();
  EXPECT_EQ(feedback.status, hal::HalStatus::NOT_SUPPORTED);
  for (bool reachable : feedback.reachable) {
    EXPECT_FALSE(reachable);
  }
}
