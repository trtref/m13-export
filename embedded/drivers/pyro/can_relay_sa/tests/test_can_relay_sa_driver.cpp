// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/pyro/can_relay_sa/tests/test_can_relay_sa_driver.cpp
// @req SR-DRV-PYRO-001
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the CAN-relay safe-and-arm pyro driver.
//
// FakeCanBus records the relay command bytes (order preserved, for the
// two-key interlock check); FakeGpio models the feedback + continuity
// lines with a controllable level + fault injection; a controllable
// monotonic clock drives the arm-window. Coverage:
//   * init drives every channel SAFE (Safe_Off + Cmd_Off).
//   * two-key interlock: fire requires a prior arm; Safe precedes Cmd.
//   * continuity gate on both arm and fire; arm-window expiry auto-disarm.
//   * fire confirmed by feedback (fail-loud BUS_ERROR if unconfirmed).
//   * double-fire / not-armed / out-of-range / not-initialised rejects.
//   * CAN + GPIO transport faults propagate (Rule #13).
//
// NOTE (Rule #2): this verifies the SOFTWARE S&A logic only. The real
// DAL-A hardware interlock lives in the relay box; a flight claim needs
// HIL + an independent reviewer (PENDING_PLAN J-R2.1-BADR3.5).
// ─────────────────────────────────────────────────────────────────────

#include "drivers/pyro/can_relay_sa/can_relay_sa_driver.hpp"
#include "drivers/pyro/can_relay_sa/registers.hpp"

#include "hal/hal_types.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/i_gpio.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <map>
#include <vector>

using namespace jihad::drivers::can_relay_sa;
using jihad::hal::CanFrame;
using jihad::hal::GpioDirection;
using jihad::hal::GpioEdge;
using jihad::hal::GpioPull;
using jihad::hal::GpioCallback;
using jihad::hal::HalStatus;
using jihad::hal::ICanBus;
using jihad::hal::IGpio;
using jihad::hal::PyroChannelStatus;

namespace {

constexpr uint32_t kFeedbackPin   = 10;
constexpr uint32_t kContinuityPin = 11;

uint64_t g_now_us = 0;
uint64_t fake_clock() noexcept { return g_now_us; }

// ─── FakeCanBus ──────────────────────────────────────────────────────
class FakeCanBus final : public ICanBus {
public:
    HalStatus init(uint32_t) override { return HalStatus::OK; }
    HalStatus send_frame(const CanFrame& f) override {
        ++tx_;
        if (fail_send_ != HalStatus::OK) { ++err_; return fail_send_; }
        sent_cmds_.push_back(f.data[0]);
        sent_ids_.push_back(f.id);
        return HalStatus::OK;
    }
    HalStatus recv_frame(CanFrame*) override { return HalStatus::TIMEOUT; }
    HalStatus set_filter(uint32_t, uint32_t, bool) override { return HalStatus::OK; }
    uint32_t rx_count() const override { return 0; }
    uint32_t tx_count() const override { return tx_; }
    uint32_t error_count() const override { return err_; }
    const char* name() const override { return "fake-can"; }

    void fail_send(HalStatus s) { fail_send_ = s; }
    const std::vector<uint8_t>& sent_cmds() const { return sent_cmds_; }
    const std::vector<uint32_t>& sent_ids() const { return sent_ids_; }
    int index_of(RelayCmd c) const {
        for (std::size_t i = 0; i < sent_cmds_.size(); ++i) {
            if (sent_cmds_[i] == cmd_byte(c)) return static_cast<int>(i);
        }
        return -1;
    }
    bool sent(RelayCmd c) const { return index_of(c) >= 0; }

private:
    std::vector<uint8_t>  sent_cmds_;
    std::vector<uint32_t> sent_ids_;
    HalStatus fail_send_{HalStatus::OK};
    uint32_t  tx_{0};
    uint32_t  err_{0};
};

// ─── FakeGpio ────────────────────────────────────────────────────────
class FakeGpio final : public IGpio {
public:
    HalStatus configure(uint32_t pin, GpioDirection dir, GpioPull) override {
        configured_[pin] = dir; return HalStatus::OK;
    }
    HalStatus set(uint32_t pin, bool level) override { level_[pin] = level; return HalStatus::OK; }
    HalStatus get(uint32_t pin, bool* out) override {
        if (fail_get_ != HalStatus::OK) return fail_get_;
        if (out == nullptr) return HalStatus::INVALID_PARAM;
        const auto it = level_.find(pin);
        *out = (it != level_.end()) ? it->second : false;
        return HalStatus::OK;
    }
    HalStatus toggle(uint32_t pin) override { level_[pin] = !level_[pin]; return HalStatus::OK; }
    HalStatus register_interrupt(uint32_t, GpioEdge, GpioCallback, void*) override {
        return HalStatus::NOT_SUPPORTED;
    }
    HalStatus unregister_interrupt(uint32_t) override { return HalStatus::NOT_SUPPORTED; }
    const char* name() const override { return "fake-gpio"; }

    void set_level(uint32_t pin, bool level) { level_[pin] = level; }
    void fail_get(HalStatus s) { fail_get_ = s; }
    bool was_configured_input(uint32_t pin) const {
        const auto it = configured_.find(pin);
        return it != configured_.end() && it->second == GpioDirection::INPUT;
    }

private:
    std::map<uint32_t, bool>          level_;
    std::map<uint32_t, GpioDirection> configured_;
    HalStatus fail_get_{HalStatus::OK};
};

CanRelaySaConfig make_cfg() {
    CanRelaySaConfig cfg;
    cfg.relay_can_id  = 0x100;
    cfg.arm_window_us = 3'000'000;   // 3 s
    cfg.num_channels  = 1;
    cfg.clock_us      = &fake_clock;
    cfg.channels[0] = PyroChannelConfig{
        "separation",
        RelayCmd::SEP_SAFE_ON, RelayCmd::SEP_SAFE_OFF,
        RelayCmd::SEP_CMD_ON,  RelayCmd::SEP_CMD_OFF,
        kFeedbackPin, kContinuityPin, true, true};
    return cfg;
}

struct Rig {
    FakeCanBus can;
    FakeGpio   gpio;
    CanRelaySaDriver drv{&can, &gpio, make_cfg()};
    Rig() { g_now_us = 0; }
    void continuity(bool ok) { gpio.set_level(kContinuityPin, ok); }
    void feedback(bool closed) { gpio.set_level(kFeedbackPin, closed); }
};

}  // namespace

// ─── Init ────────────────────────────────────────────────────────────
TEST(CanRelaySa, InitDrivesEveryChannelSafe) {
    Rig r;
    ASSERT_EQ(r.drv.init(), HalStatus::OK);
    EXPECT_TRUE(r.can.sent(RelayCmd::SEP_SAFE_OFF));
    EXPECT_TRUE(r.can.sent(RelayCmd::SEP_CMD_OFF));
    EXPECT_TRUE(r.gpio.was_configured_input(kFeedbackPin));
    EXPECT_TRUE(r.gpio.was_configured_input(kContinuityPin));
    EXPECT_EQ(r.drv.num_channels(), 1u);
    EXPECT_STREQ(r.drv.name(), "can_relay_sa");
}

TEST(CanRelaySa, NotInitialisedRejectsArmAndFire) {
    Rig r;
    EXPECT_EQ(r.drv.arm(0), HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(r.drv.fire(0), HalStatus::NOT_INITIALIZED);
}

// ─── Two-key interlock ───────────────────────────────────────────────
TEST(CanRelaySa, ArmThenFireHappyPath) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true);
    EXPECT_EQ(r.drv.arm(0), HalStatus::OK);
    EXPECT_TRUE(r.drv.is_armed(0));
    EXPECT_TRUE(r.can.sent(RelayCmd::SEP_SAFE_ON));

    r.feedback(true);   // relay confirms the Cmd line closed
    EXPECT_EQ(r.drv.fire(0), HalStatus::OK);
    EXPECT_TRUE(r.drv.is_fired(0));
    EXPECT_TRUE(r.can.sent(RelayCmd::SEP_CMD_ON));
    EXPECT_EQ(r.drv.counters().fires, 1u);
}

TEST(CanRelaySa, FireWithoutArmRejected) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true); r.feedback(true);
    EXPECT_EQ(r.drv.fire(0), HalStatus::INVALID_PARAM);
    EXPECT_EQ(r.drv.counters().fire_not_armed, 1u);
    EXPECT_FALSE(r.drv.is_fired(0));
}

TEST(CanRelaySa, SafeLinePrecedesCmdLine) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true); r.feedback(true);
    ASSERT_EQ(r.drv.arm(0), HalStatus::OK);
    ASSERT_EQ(r.drv.fire(0), HalStatus::OK);
    const int i_safe = r.can.index_of(RelayCmd::SEP_SAFE_ON);
    const int i_cmd  = r.can.index_of(RelayCmd::SEP_CMD_ON);
    ASSERT_GE(i_safe, 0);
    ASSERT_GE(i_cmd, 0);
    EXPECT_LT(i_safe, i_cmd);   // Safe key set before Cmd key
}

TEST(CanRelaySa, DoubleFireRejected) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true); r.feedback(true);
    ASSERT_EQ(r.drv.arm(0), HalStatus::OK);
    ASSERT_EQ(r.drv.fire(0), HalStatus::OK);
    EXPECT_EQ(r.drv.fire(0), HalStatus::INVALID_PARAM);
    EXPECT_EQ(r.drv.counters().double_fire, 1u);
}

// ─── Continuity gate ─────────────────────────────────────────────────
TEST(CanRelaySa, ArmRequiresContinuity) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(false);
    EXPECT_EQ(r.drv.arm(0), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(r.drv.counters().continuity_fail, 1u);
    EXPECT_FALSE(r.drv.is_armed(0));
}

TEST(CanRelaySa, FireContinuityLostAutoDisarms) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true);
    ASSERT_EQ(r.drv.arm(0), HalStatus::OK);
    r.continuity(false);   // bridgewire opens after arming
    r.feedback(true);
    EXPECT_EQ(r.drv.fire(0), HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(r.drv.is_armed(0));   // auto-disarmed
    EXPECT_FALSE(r.drv.is_fired(0));
}

// ─── Arm window ──────────────────────────────────────────────────────
TEST(CanRelaySa, ArmWindowExpiryAutoDisarms) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true); r.feedback(true);
    g_now_us = 1'000'000;
    ASSERT_EQ(r.drv.arm(0), HalStatus::OK);
    g_now_us = 1'000'000 + 3'000'001;   // 1 µs past the 3 s window
    EXPECT_EQ(r.drv.fire(0), HalStatus::TIMEOUT);
    EXPECT_EQ(r.drv.counters().arm_window_expired, 1u);
    EXPECT_FALSE(r.drv.is_armed(0));
    EXPECT_FALSE(r.drv.is_fired(0));
}

// ─── Feedback confirm (fail-loud) ────────────────────────────────────
TEST(CanRelaySa, FireUnconfirmedFailsLoud) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true);
    ASSERT_EQ(r.drv.arm(0), HalStatus::OK);
    r.feedback(false);   // relay never confirms
    EXPECT_EQ(r.drv.fire(0), HalStatus::BUS_ERROR);
    EXPECT_EQ(r.drv.counters().fire_unconfirmed, 1u);
    EXPECT_TRUE(r.drv.is_fired(0));   // Cmd was issued — charge may have fired
}

// ─── Disarm ──────────────────────────────────────────────────────────
TEST(CanRelaySa, DisarmIsIdempotent) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true);
    ASSERT_EQ(r.drv.arm(0), HalStatus::OK);
    EXPECT_EQ(r.drv.disarm(0), HalStatus::OK);
    EXPECT_FALSE(r.drv.is_armed(0));
    EXPECT_EQ(r.drv.disarm(0), HalStatus::OK);   // again — still OK
    EXPECT_TRUE(r.can.sent(RelayCmd::SEP_CMD_OFF));
    EXPECT_TRUE(r.can.sent(RelayCmd::SEP_SAFE_OFF));
}

// ─── Transport faults ────────────────────────────────────────────────
TEST(CanRelaySa, CanSendErrorPropagates) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true);
    r.can.fail_send(HalStatus::BUS_ERROR);
    EXPECT_EQ(r.drv.arm(0), HalStatus::BUS_ERROR);
    EXPECT_GT(r.drv.counters().bus_errors, 0u);
}

TEST(CanRelaySa, GpioReadFaultPropagates) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.gpio.fail_get(HalStatus::BUS_ERROR);
    EXPECT_EQ(r.drv.arm(0), HalStatus::BUS_ERROR);   // continuity read faulted
}

// ─── Bounds + status ─────────────────────────────────────────────────
TEST(CanRelaySa, ChannelOutOfRangeRejected) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    EXPECT_EQ(r.drv.arm(5), HalStatus::INVALID_PARAM);
    EXPECT_EQ(r.drv.fire(5), HalStatus::INVALID_PARAM);
}

TEST(CanRelaySa, StatusReportsLiveState) {
    Rig r; ASSERT_EQ(r.drv.init(), HalStatus::OK);
    r.continuity(true); r.feedback(true);
    ASSERT_EQ(r.drv.arm(0), HalStatus::OK);
    ASSERT_EQ(r.drv.fire(0), HalStatus::OK);
    const PyroChannelStatus s = r.drv.status(0);
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_TRUE(s.armed);
    EXPECT_TRUE(s.fired);
    EXPECT_TRUE(s.continuity_ok);
    r.continuity(false);
    EXPECT_FALSE(r.drv.status(0).continuity_ok);   // live read
}

// ─── Transcription anchor ────────────────────────────────────────────
TEST(CanRelaySa, CommandCodesMatchNativeFirmware) {
    EXPECT_EQ(cmd_byte(RelayCmd::SEP_SAFE_ON),  1);
    EXPECT_EQ(cmd_byte(RelayCmd::SEP_CMD_ON),   3);
    EXPECT_EQ(cmd_byte(RelayCmd::PAYM_SAFE_ON), 5);
    EXPECT_EQ(cmd_byte(RelayCmd::IGNI_CMD_ON),  11);
    EXPECT_EQ(cmd_byte(RelayCmd::BATT_ON),      16);
}
