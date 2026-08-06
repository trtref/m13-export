// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/power/stm32_gpio_group/tests/test_stm32_gpio_group_driver.cpp
// @req SR-DRV-018, SR-PROT-001
//
// Host-only unit tests for the JIHAD STM32 GPIO Group driver.

#include <gtest/gtest.h>

#include "drivers/power/stm32_gpio_group/stm32_gpio_group_driver.hpp"
#include "hal/i_can_bus.hpp"

#include <vector>

using namespace jihad::drivers::stm32_gpio_group;
using jihad::hal::CanFrame;
using jihad::hal::HalStatus;
using jihad::hal::ICanBus;

namespace {

// Minimal CAN bus mock — tracks TX, ignores RX (driver consumes RX
// via process_rx_frame() directly).
class FakeCanBus final : public ICanBus {
public:
    HalStatus init(uint32_t) override { return HalStatus::OK; }
    HalStatus send_frame(const CanFrame& f) override
    {
        tx_log_.push_back(f);
        ++tx_count_;
        return HalStatus::OK;
    }
    HalStatus recv_frame(CanFrame*) override { return HalStatus::TIMEOUT; }
    HalStatus set_filter(uint32_t, uint32_t, bool) override { return HalStatus::OK; }
    uint32_t  rx_count() const override { return 0; }
    uint32_t  tx_count() const override { return tx_count_; }
    uint32_t  error_count() const override { return 0; }
    const char* name() const override { return "fake-bus-stm32-gpio"; }

    const std::vector<CanFrame>& tx_log() const noexcept { return tx_log_; }
    void clear_tx_log() noexcept { tx_log_.clear(); }

private:
    std::vector<CanFrame> tx_log_;
    uint32_t              tx_count_ {0};
};

Stm32GpioConfig default_cfg(FakeCanBus& bus, uint32_t timeout_ms = 10000)
{
    Stm32GpioConfig cfg{};
    cfg.bus = &bus;
    cfg.response_timeout_ms = timeout_ms;
    return cfg;
}

CanFrame banner_frame()
{
    CanFrame f{};
    f.id = 0x100;
    f.dlc = 1;
    f.data[0] = 0xFF;
    return f;
}

CanFrame response_frame(uint8_t code)
{
    CanFrame f{};
    f.id = 0x100;
    f.dlc = 1;
    f.data[0] = code;
    return f;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// Frame builder
// ═════════════════════════════════════════════════════════════════════

TEST(Stm32GpioFrame, BuildCommandFrameUsesTxId)
{
    const CanFrame f = Stm32GpioGroupDriver::build_command_frame(CMD_ALL_ON);
    EXPECT_EQ(f.id,    0x405u);
    EXPECT_EQ(f.dlc,   1u);
    EXPECT_EQ(f.data[0], 0x03);
}

// ═════════════════════════════════════════════════════════════════════
// Lifecycle + banner gate (PROTOCOLS.md §3.5)
// ═════════════════════════════════════════════════════════════════════

TEST(Stm32GpioDriver, InitFailsWithoutBus)
{
    Stm32GpioConfig cfg{};
    cfg.bus = nullptr;
    Stm32GpioGroupDriver d(cfg);
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
}

TEST(Stm32GpioDriver, StartsInBootingState)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.state(), ConnState::BOOTING_WAIT_BANNER);
    EXPECT_FALSE(d.is_ready());
}

TEST(Stm32GpioDriver, CommandsBeforeBannerReturnBusy)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.all_on(0), HalStatus::BUSY);   // banner not seen
    EXPECT_TRUE(bus.tx_log().empty());
    EXPECT_EQ(d.counters().commands_sent, 0u);
}

TEST(Stm32GpioDriver, BannerTransitionsToReady)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_TRUE(d.process_rx_frame(banner_frame(), 0));
    EXPECT_EQ(d.state(), ConnState::READY);
    EXPECT_TRUE(d.is_ready());
    EXPECT_EQ(d.counters().banners_seen, 1u);
}

// ═════════════════════════════════════════════════════════════════════
// Command/ACK round-trip
// ═════════════════════════════════════════════════════════════════════

TEST(Stm32GpioDriver, GroupAOnSends0x01OnTxId)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    bus.clear_tx_log();

    EXPECT_EQ(d.group_a_on(100), HalStatus::OK);
    ASSERT_EQ(bus.tx_log().size(), 1u);
    EXPECT_EQ(bus.tx_log()[0].id,    0x405u);
    EXPECT_EQ(bus.tx_log()[0].data[0], 0x01);
    EXPECT_EQ(d.state(), ConnState::COMMAND_PENDING);
}

TEST(Stm32GpioDriver, GroupAOnAckTransitionsBackToReady)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    ASSERT_EQ(d.group_a_on(100), HalStatus::OK);
    ASSERT_EQ(d.state(), ConnState::COMMAND_PENDING);

    EXPECT_TRUE(d.process_rx_frame(response_frame(RESP_GROUP_A_FB), 200));
    EXPECT_EQ(d.state(), ConnState::READY);
    EXPECT_TRUE(d.groups().group_a_on);
    EXPECT_FALSE(d.groups().group_b_on);
}

TEST(Stm32GpioDriver, AllOffAckClearsBothGroups)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));

    ASSERT_EQ(d.all_on(100), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(response_frame(RESP_ALL_ON_ACK), 200));
    EXPECT_TRUE(d.groups().group_a_on);
    EXPECT_TRUE(d.groups().group_b_on);

    ASSERT_EQ(d.all_off(300), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(response_frame(RESP_ALL_OFF_ACK), 400));
    EXPECT_FALSE(d.groups().group_a_on);
    EXPECT_FALSE(d.groups().group_b_on);
}

TEST(Stm32GpioDriver, MismatchedAckDoesNotReleasePending)
{
    // If we sent GROUP_A_ON but receive RESP_GROUP_B_FB, the pending
    // command remains because the ACK does not match.
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    ASSERT_EQ(d.group_a_on(100), HalStatus::OK);

    EXPECT_TRUE(d.process_rx_frame(response_frame(RESP_GROUP_B_FB), 200));
    EXPECT_EQ(d.state(), ConnState::COMMAND_PENDING);
    EXPECT_TRUE(d.groups().group_b_on);   // mirror still updates
}

TEST(Stm32GpioDriver, AllSixCommandsRoundTrip)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));

    struct CmdAck { HalStatus (Stm32GpioGroupDriver::*fn)(uint32_t); uint8_t cmd_byte; uint8_t ack; };
    const CmdAck table[] = {
        {&Stm32GpioGroupDriver::group_a_on,  CMD_GROUP_A_ON,  RESP_GROUP_A_FB},
        {&Stm32GpioGroupDriver::group_b_on,  CMD_GROUP_B_ON,  RESP_GROUP_B_FB},
        {&Stm32GpioGroupDriver::all_on,      CMD_ALL_ON,      RESP_ALL_ON_ACK},
        {&Stm32GpioGroupDriver::group_a_off, CMD_GROUP_A_OFF, RESP_GROUP_A_OFF_ACK},
        {&Stm32GpioGroupDriver::group_b_off, CMD_GROUP_B_OFF, RESP_GROUP_B_OFF_ACK},
        {&Stm32GpioGroupDriver::all_off,     CMD_ALL_OFF,     RESP_ALL_OFF_ACK},
    };
    uint32_t t = 100;
    for (const auto& row : table) {
        bus.clear_tx_log();
        ASSERT_EQ((d.*row.fn)(t), HalStatus::OK) << "cmd 0x" << std::hex << +row.cmd_byte;
        ASSERT_EQ(bus.tx_log().size(), 1u);
        EXPECT_EQ(bus.tx_log()[0].data[0], row.cmd_byte);
        ASSERT_TRUE(d.process_rx_frame(response_frame(row.ack), t + 100));
        EXPECT_EQ(d.state(), ConnState::READY);
        t += 200;
    }
}

// ═════════════════════════════════════════════════════════════════════
// 10 s timeout (PROTOCOLS.md §3.5)
// ═════════════════════════════════════════════════════════════════════

TEST(Stm32GpioTimeout, NoTimeoutBefore10s)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    ASSERT_EQ(d.all_on(0), HalStatus::OK);

    d.update(9'999);  // just under 10 s
    EXPECT_EQ(d.state(), ConnState::COMMAND_PENDING);
    EXPECT_EQ(d.counters().timeouts, 0u);
}

TEST(Stm32GpioTimeout, TimeoutTransitionsToDisconnected)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus, /*timeout=*/10'000));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    ASSERT_EQ(d.all_on(0), HalStatus::OK);

    d.update(10'000);  // exactly at boundary
    EXPECT_EQ(d.state(), ConnState::DISCONNECTED);
    EXPECT_TRUE(d.is_disconnected());
    EXPECT_EQ(d.counters().timeouts, 1u);
}

TEST(Stm32GpioTimeout, BannerReconnectsAfterDisconnected)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus, /*timeout=*/100));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    ASSERT_EQ(d.all_on(0), HalStatus::OK);
    d.update(100);
    ASSERT_EQ(d.state(), ConnState::DISCONNECTED);

    // Simulate L431 reboot — sends a fresh 0xFF banner.
    EXPECT_TRUE(d.process_rx_frame(banner_frame(), 200));
    EXPECT_EQ(d.state(), ConnState::READY);
    EXPECT_EQ(d.counters().banners_seen, 2u);
}

// ═════════════════════════════════════════════════════════════════════
// Error responses + foreign IDs
// ═════════════════════════════════════════════════════════════════════

TEST(Stm32GpioErrors, InvalidResponseIsCounted)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    EXPECT_TRUE(d.process_rx_frame(response_frame(RESP_ERROR_INVALID), 100));
    EXPECT_EQ(d.counters().errors_invalid, 1u);
}

TEST(Stm32GpioErrors, TimeoutResponseIsCounted)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    EXPECT_TRUE(d.process_rx_frame(response_frame(RESP_ERROR_TIMEOUT), 100));
    EXPECT_EQ(d.counters().errors_timeout, 1u);
}

TEST(Stm32GpioErrors, ForeignIdsAreNotConsumed)
{
    // XQPOWER PDO 0x180+1, L431 PUI 0x010, etc.  The driver must
    // return false (not consumed) so other consumers can have their
    // turn on the shared bus.
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));

    for (uint32_t id : {0x010u, 0x181u, 0x582u}) {
        CanFrame f{};
        f.id = id;
        f.dlc = 1;
        f.data[0] = 0x42;
        EXPECT_FALSE(d.process_rx_frame(f, 100));
    }
    EXPECT_EQ(d.counters().responses_received, 1u);  // banner only
}

TEST(Stm32GpioErrors, UnknownResponseCodeIsCountedAsIgnored)
{
    FakeCanBus bus;
    Stm32GpioGroupDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_TRUE(d.process_rx_frame(banner_frame(), 0));
    EXPECT_TRUE(d.process_rx_frame(response_frame(0x77), 100));
    EXPECT_EQ(d.counters().frames_ignored, 1u);
}
