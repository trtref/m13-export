// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MPILOT-L431-PRESENCE-001

#include <gtest/gtest.h>

#include "drivers/pyro/l431_fuze_presence/l431_fuze_presence_driver.hpp"

#include <array>
#include <cstddef>

namespace {

using jihad::drivers::l431_fuze_presence::L431FuzePresenceDriver;
using jihad::hal::CanFrame;
using jihad::hal::HalStatus;
using jihad::hal::ICanBus;
using jihad::hal::PresenceState;

class FakeCan final : public ICanBus {
public:
  HalStatus init(std::uint32_t bitrate_bps) override {
    init_bitrate = bitrate_bps;
    return init_result;
  }
  HalStatus send_frame(const CanFrame &frame) override {
    tx = frame;
    tx_valid = true;
    return send_result;
  }
  HalStatus recv_frame(CanFrame *out) override {
    if (recv_result == HalStatus::OK && out != nullptr) {
      *out = rx;
    }
    return recv_result;
  }
  HalStatus set_filter(std::uint32_t filter, std::uint32_t mask,
                       bool extended) override {
    filter_id = filter;
    filter_mask = mask;
    filter_extended = extended;
    return filter_result;
  }
  std::uint32_t rx_count() const override { return 0U; }
  std::uint32_t tx_count() const override { return tx_valid ? 1U : 0U; }
  std::uint32_t error_count() const override { return 0U; }
  const char *name() const override { return "fake-can"; }

  HalStatus init_result{HalStatus::OK};
  HalStatus filter_result{HalStatus::OK};
  HalStatus send_result{HalStatus::OK};
  HalStatus recv_result{HalStatus::TIMEOUT};
  std::uint32_t init_bitrate{0U};
  std::uint32_t filter_id{0U};
  std::uint32_t filter_mask{0U};
  bool filter_extended{true};
  bool tx_valid{false};
  CanFrame tx{};
  CanFrame rx{};
};

TEST(L431FuzePresence, InitializesExactFdcAn2Contract) {
  FakeCan bus;
  L431FuzePresenceDriver driver{&bus};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  EXPECT_EQ(bus.init_bitrate, 250000U);
  EXPECT_EQ(bus.filter_id, 0x101U);
  EXPECT_EQ(bus.filter_mask, 0x7FFU);
  EXPECT_FALSE(bus.filter_extended);
  EXPECT_EQ(driver.status().state, PresenceState::Unknown);
}

TEST(L431FuzePresence, EmitsOnlyNonActuatingPresenceQuery) {
  FakeCan bus;
  L431FuzePresenceDriver driver{&bus};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  ASSERT_EQ(driver.request_check(123U), HalStatus::OK);
  ASSERT_TRUE(bus.tx_valid);
  EXPECT_EQ(bus.tx.id, 0x100U);
  EXPECT_EQ(bus.tx.dlc, 1U);
  EXPECT_EQ(bus.tx.data[0], 0x07U);
  EXPECT_EQ(driver.status().state, PresenceState::AwaitingReply);
}

TEST(L431FuzePresence, AcceptsExactPresentLatch) {
  FakeCan bus;
  L431FuzePresenceDriver driver{&bus};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  ASSERT_EQ(driver.request_check(10U), HalStatus::OK);
  bus.rx.id = 0x101U;
  bus.rx.dlc = 1U;
  bus.rx.data[0] = 0x03U;
  bus.recv_result = HalStatus::OK;
  EXPECT_EQ(driver.poll(20U), HalStatus::OK);
  EXPECT_EQ(driver.status().state, PresenceState::Present);
  EXPECT_EQ(driver.status().device_status, 0x03U);
  EXPECT_EQ(driver.counters().present_replies, 1U);
}

TEST(L431FuzePresence, IgnoresStaleReplyWithoutOutstandingRequest) {
  FakeCan bus;
  L431FuzePresenceDriver driver{&bus};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  bus.rx.id = 0x101U;
  bus.rx.dlc = 1U;
  bus.rx.data[0] = 0x03U;
  bus.recv_result = HalStatus::OK;

  EXPECT_EQ(driver.poll(20U), HalStatus::OK);
  EXPECT_EQ(driver.status().state, PresenceState::Unknown);
  EXPECT_EQ(driver.counters().present_replies, 0U);
  EXPECT_EQ(driver.counters().ignored_frames, 1U);
}

TEST(L431FuzePresence, FailsLoudOnUnexpectedLatch) {
  FakeCan bus;
  L431FuzePresenceDriver driver{&bus};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  ASSERT_EQ(driver.request_check(10U), HalStatus::OK);
  bus.rx.id = 0x101U;
  bus.rx.dlc = 1U;
  bus.rx.data[0] = 0x02U;
  bus.recv_result = HalStatus::OK;
  EXPECT_EQ(driver.poll(20U), HalStatus::BUS_ERROR);
  EXPECT_EQ(driver.status().state, PresenceState::ProtocolError);
}

TEST(L431FuzePresence, TimeoutIsWrapSafeAndExplicit) {
  FakeCan bus;
  L431FuzePresenceDriver driver{&bus};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  ASSERT_EQ(driver.request_check(0xFFFFFF9BU), HalStatus::OK);
  EXPECT_EQ(driver.poll(99U), HalStatus::TIMEOUT);
  EXPECT_EQ(driver.status().state, PresenceState::Absent);
  EXPECT_EQ(driver.counters().timeouts, 1U);
}

TEST(L431FuzePresence, TransportFailureNeverLooksPresent) {
  FakeCan bus;
  L431FuzePresenceDriver driver{&bus};
  ASSERT_EQ(driver.init(), HalStatus::OK);
  bus.send_result = HalStatus::BUSY;
  EXPECT_EQ(driver.request_check(1U), HalStatus::BUSY);
  EXPECT_EQ(driver.status().state, PresenceState::TransportError);
  EXPECT_EQ(driver.counters().transport_errors, 1U);
}

} // namespace
