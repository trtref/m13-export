// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/power/l431_pui/tests/test_l431_pui_driver.cpp
// @req SR-DRV-017, SR-PROT-001
//
// Host-only unit tests for the JIHAD L431 PUI driver.

#include <gtest/gtest.h>

#include "drivers/power/l431_pui/l431_pui_driver.hpp"
#include "hal/i_can_bus.hpp"

#include <deque>
#include <vector>

using namespace jihad::drivers::l431_pui;
using jihad::hal::CanFrame;
using jihad::hal::HalStatus;
using jihad::hal::ICanBus;

namespace {

// Minimal CAN bus mock — we only care about TX recording for these tests.
class FakeCanBus final : public ICanBus {
public:
    HalStatus init(uint32_t /*bps*/) override { return HalStatus::OK; }

    HalStatus send_frame(const CanFrame& f) override
    {
        if (force_busy_) return HalStatus::BUSY;
        tx_log_.push_back(f);
        ++tx_count_;
        return HalStatus::OK;
    }

    HalStatus recv_frame(CanFrame*) override { return HalStatus::TIMEOUT; }
    HalStatus set_filter(uint32_t, uint32_t, bool) override { return HalStatus::OK; }
    uint32_t  rx_count() const override { return 0; }
    uint32_t  tx_count() const override { return tx_count_; }
    uint32_t  error_count() const override { return 0; }
    const char* name() const override { return "fake-bus-l431"; }

    void set_force_busy(bool b) noexcept { force_busy_ = b; }
    const std::vector<CanFrame>& tx_log() const noexcept { return tx_log_; }
    void clear_tx_log() noexcept { tx_log_.clear(); }

private:
    std::vector<CanFrame> tx_log_;
    uint32_t              tx_count_   {0};
    bool                  force_busy_ {false};
};

L431PuiConfig default_cfg(FakeCanBus& bus, uint32_t wd_ms = 5000)
{
    L431PuiConfig cfg{};
    cfg.bus = &bus;
    cfg.watchdog_period_ms = wd_ms;
    return cfg;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// Pure helpers
// ═════════════════════════════════════════════════════════════════════

TEST(L431PuiFrame, BuildOnFrameMatchesProtocol)
{
    const CanFrame f = L431PuiDriver::build_command_frame(CMD_POWER_ON);
    EXPECT_EQ(f.id, 0x010u);
    EXPECT_FALSE(f.extended);
    EXPECT_FALSE(f.remote);
    EXPECT_EQ(f.dlc, 1u);
    EXPECT_EQ(f.data[0], 0x01);
}

TEST(L431PuiFrame, BuildOffFrameMatchesProtocol)
{
    const CanFrame f = L431PuiDriver::build_command_frame(CMD_POWER_OFF);
    EXPECT_EQ(f.id, 0x010u);
    EXPECT_EQ(f.dlc, 1u);
    EXPECT_EQ(f.data[0], 0x03);
}

// ═════════════════════════════════════════════════════════════════════
// Lifecycle
// ═════════════════════════════════════════════════════════════════════

TEST(L431PuiDriver, InitFailsWithoutBus)
{
    L431PuiConfig cfg{};
    cfg.bus = nullptr;
    L431PuiDriver d(cfg);
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
}

TEST(L431PuiDriver, InitIsIdempotent)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus));
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_TRUE(d.is_initialised());
}

TEST(L431PuiDriver, PowerOnBeforeInitFails)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus));
    EXPECT_EQ(d.power_on(0), HalStatus::NOT_INITIALIZED);
}

// ═════════════════════════════════════════════════════════════════════
// Power on/off
// ═════════════════════════════════════════════════════════════════════

TEST(L431PuiDriver, PowerOnSendsExactly1Byte)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);

    EXPECT_EQ(d.power_on(100), HalStatus::OK);
    ASSERT_EQ(bus.tx_log().size(), 1u);
    EXPECT_EQ(bus.tx_log()[0].id,    0x010u);
    EXPECT_EQ(bus.tx_log()[0].dlc,   1u);
    EXPECT_EQ(bus.tx_log()[0].data[0], 0x01);
    EXPECT_TRUE(d.is_power_on());
    EXPECT_EQ(d.counters().commands_sent, 1u);
}

TEST(L431PuiDriver, PowerOffMirrorsLocalState)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.power_on(0),  HalStatus::OK);
    EXPECT_TRUE(d.is_power_on());
    ASSERT_EQ(d.power_off(10), HalStatus::OK);
    EXPECT_FALSE(d.is_power_on());
    EXPECT_EQ(bus.tx_log().back().data[0], 0x03);
}

TEST(L431PuiDriver, BusBusyIncrementsTxFailures)
{
    FakeCanBus bus;
    bus.set_force_busy(true);
    L431PuiDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.power_on(0), HalStatus::BUSY);
    EXPECT_EQ(d.counters().commands_sent, 0u);
    EXPECT_EQ(d.counters().tx_failures,   1u);
}

// ═════════════════════════════════════════════════════════════════════
// Watchdog re-emit (R2.4.8 enhancement vs M130 reference)
// ═════════════════════════════════════════════════════════════════════

TEST(L431PuiWatchdog, NoReemitBeforeWatchdogPeriod)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus, /*wd=*/5000));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.power_on(0), HalStatus::OK);
    bus.clear_tx_log();

    d.update(1000);  // 1 s after — still within watchdog
    d.update(4999);  // just under 5 s
    EXPECT_TRUE(bus.tx_log().empty());
    EXPECT_EQ(d.counters().watchdog_reemit, 0u);
}

TEST(L431PuiWatchdog, ReemitFiresAfterPeriod)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus, /*wd=*/5000));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.power_on(0), HalStatus::OK);
    bus.clear_tx_log();

    d.update(5000);  // exactly at the boundary — must re-emit
    ASSERT_EQ(bus.tx_log().size(), 1u);
    EXPECT_EQ(bus.tx_log()[0].data[0], 0x01);  // same as last
    EXPECT_EQ(d.counters().watchdog_reemit, 1u);
}

TEST(L431PuiWatchdog, ReemitPreservesLastState)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus, /*wd=*/1000));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.power_off(0), HalStatus::OK);  // last cmd = OFF
    bus.clear_tx_log();

    d.update(1000);
    ASSERT_EQ(bus.tx_log().size(), 1u);
    EXPECT_EQ(bus.tx_log()[0].data[0], 0x03);  // re-sent OFF
}

TEST(L431PuiWatchdog, NoReemitIfNeverCommanded)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    d.update(10'000'000);  // huge elapsed, but no prior command
    EXPECT_TRUE(bus.tx_log().empty());
    EXPECT_EQ(d.counters().watchdog_reemit, 0u);
}

TEST(L431PuiWatchdog, MultipleReemitsIfCallerKeepsTicking)
{
    FakeCanBus bus;
    L431PuiDriver d(default_cfg(bus, /*wd=*/100));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.power_on(0), HalStatus::OK);
    bus.clear_tx_log();

    // After each successful re-emit, the watchdog window resets, so
    // the caller must wait another `wd_ms` before the next re-emit.
    d.update(100);   // re-emit #1
    d.update(150);   // within the new window — no re-emit
    d.update(200);   // exactly at the new boundary → re-emit #2
    EXPECT_EQ(bus.tx_log().size(), 2u);
    EXPECT_EQ(d.counters().watchdog_reemit, 2u);
}
