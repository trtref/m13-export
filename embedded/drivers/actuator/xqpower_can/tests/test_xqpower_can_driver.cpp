// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/actuator/xqpower_can/tests/test_xqpower_can_driver.cpp
// @req SR-DRV-016, SR-PROT-001
//
// Host-only unit tests for the JIHAD XQPOWER CANopen servo driver.
// Uses a FakeCanBus that simulates 4 servos answering NMT, SDO, and
// PDO traffic so the driver's bring-up + write/read paths can be
// verified without real silicon.

#include <gtest/gtest.h>

#include "drivers/actuator/xqpower_can/xqpower_can_driver.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/hal_types.hpp"

#include <cmath>
#include <deque>
#include <vector>

using namespace jihad::drivers::xqpower_can;
using jihad::hal::CanFrame;
using jihad::hal::HalStatus;
using jihad::hal::ICanBus;
using jihad::hal::ServoCommand;
using jihad::hal::ServoFeedback;

namespace {

constexpr double kRadPerDeg = 0.017453292519943295;

// ─────────────────────────────────────────────────────────────────────
// FakeCanBus — minimal ICanBus that records TX frames and serves
// pre-queued RX frames.  Optionally simulates 4 XQPOWER servo nodes
// auto-emitting PDO 0x180+NodeID after NMT Start.
// ─────────────────────────────────────────────────────────────────────
class FakeCanBus final : public ICanBus {
public:
    HalStatus init(uint32_t /*bitrate_bps*/) override { return HalStatus::OK; }

    HalStatus send_frame(const CanFrame& frame) override
    {
        tx_log_.push_back(frame);
        ++tx_count_;

        if (auto_emit_pdo_) {
            // NMT Start (CAN ID 0x000+NodeID, byte0 = 0x01) → arm PDO
            // emission for that node.  Subsequent SDO position writes
            // (0x600+NodeID with idx 0x6003) cause a synthetic PDO
            // echo so read_feedback() sees the commanded angle.
            if (frame.id < 0x80 && frame.dlc >= 1 && frame.data[0] == 0x01) {
                const uint8_t node_id = static_cast<uint8_t>(frame.id);
                node_started_[node_id] = true;
                // Emit one fresh PDO so drain_rx() sees the servo as online.
                CanFrame pdo{};
                pdo.id        = static_cast<uint32_t>(0x180 + node_id);
                pdo.dlc       = 4;
                pdo.data[0]   = 0;  // position low
                pdo.data[1]   = 0;
                rx_queue_.push_back(pdo);
                return HalStatus::OK;
            }

            // SDO 0x6003 position write (0x600+NodeID).  Echo back a
            // PDO carrying the same position bytes (4 + 5 of TX frame).
            if (frame.id >= 0x600 && frame.id < 0x680 && frame.dlc >= 6 &&
                frame.data[0] == 0x22 && frame.data[1] == 0x03 &&
                frame.data[2] == 0x60) {
                const uint8_t node_id = static_cast<uint8_t>(frame.id - 0x600);
                if (node_started_[node_id]) {
                    CanFrame pdo{};
                    pdo.id      = static_cast<uint32_t>(0x180 + node_id);
                    pdo.dlc     = 4;
                    pdo.data[0] = frame.data[4];
                    pdo.data[1] = frame.data[5];
                    rx_queue_.push_back(pdo);
                }
                return HalStatus::OK;
            }
        }
        return HalStatus::OK;
    }

    HalStatus recv_frame(CanFrame* out) override
    {
        if (out == nullptr) return HalStatus::INVALID_PARAM;
        if (rx_queue_.empty()) return HalStatus::TIMEOUT;
        *out = rx_queue_.front();
        rx_queue_.pop_front();
        ++rx_count_;
        return HalStatus::OK;
    }

    HalStatus set_filter(uint32_t /*f*/, uint32_t /*m*/, bool /*ext*/) override
    {
        return HalStatus::OK;
    }

    uint32_t rx_count() const override { return rx_count_; }
    uint32_t tx_count() const override { return tx_count_; }
    uint32_t error_count() const override { return 0; }
    const char* name() const override { return "fake-can-bus"; }

    // Test helpers
    void enable_auto_pdo()  noexcept { auto_emit_pdo_ = true; }
    void disable_auto_pdo() noexcept { auto_emit_pdo_ = false; }
    void inject_rx(const CanFrame& f) { rx_queue_.push_back(f); }
    const std::vector<CanFrame>& tx_log() const noexcept { return tx_log_; }
    void clear_tx_log() noexcept { tx_log_.clear(); }

    // Count TX frames whose id matches a predicate.
    template<typename Pred>
    unsigned count_tx_if(Pred pred) const
    {
        unsigned n = 0;
        for (const auto& f : tx_log_) if (pred(f)) ++n;
        return n;
    }

private:
    std::vector<CanFrame> tx_log_;
    std::deque<CanFrame>  rx_queue_;
    bool        auto_emit_pdo_ {false};
    uint32_t    rx_count_      {0};
    uint32_t    tx_count_      {0};
    bool        node_started_[256] {false};
};

XqpowerCanConfig default_cfg(FakeCanBus& bus, bool warmup = false)
{
    XqpowerCanConfig cfg{};
    cfg.bus                  = &bus;
    cfg.angle_limit_deg      = 20.0f;
    cfg.pdo_interval_ms      = 10;
    cfg.run_warmup_sequence  = warmup;
    return cfg;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// Tests — Encoders (pure functions)
// ═════════════════════════════════════════════════════════════════════

TEST(XqpowerEncoders, EncodeAngleZero)
{
    EXPECT_EQ(XqpowerCanDriver::encode_angle_raw(0.0f, 100.0f), 0);
}

TEST(XqpowerEncoders, EncodeAngleScalesByEighteen)
{
    // PX4 reference: position = (int16_t)(angle_deg * 18.0f)
    EXPECT_EQ(XqpowerCanDriver::encode_angle_raw(1.0f, 100.0f), 18);
    EXPECT_EQ(XqpowerCanDriver::encode_angle_raw(10.0f, 100.0f), 180);
    EXPECT_EQ(XqpowerCanDriver::encode_angle_raw(-1.0f, 100.0f), -18);
    EXPECT_EQ(XqpowerCanDriver::encode_angle_raw(50.0f, 100.0f), 900);
}

TEST(XqpowerEncoders, EncodeAngleClampsToLimit)
{
    EXPECT_EQ(XqpowerCanDriver::encode_angle_raw(150.0f, 20.0f),
              static_cast<int16_t>(20.0f * 18.0f));
    EXPECT_EQ(XqpowerCanDriver::encode_angle_raw(-150.0f, 20.0f),
              static_cast<int16_t>(-20.0f * 18.0f));
}

TEST(XqpowerEncoders, DecodePositionRoundtrip)
{
    // Encode +5° → bytes → decode → ±0.06° (1 LSB precision = 1/18°).
    const int16_t raw = XqpowerCanDriver::encode_angle_raw(5.0f, 100.0f);
    const uint8_t low  = static_cast<uint8_t>(raw & 0xFF);
    const uint8_t high = static_cast<uint8_t>((raw >> 8) & 0xFF);
    EXPECT_NEAR(XqpowerCanDriver::decode_position_bytes(low, high), 5.0f, 1.0f / 18.0f);
}

// ═════════════════════════════════════════════════════════════════════
// Tests — Frame builders (verify on-the-wire bytes match can-sd-v022)
// ═════════════════════════════════════════════════════════════════════

TEST(XqpowerFrames, PositionFrameHasCorrectIdAndPrefix)
{
    CanFrame f{};
    XqpowerCanDriver::build_position_frame(/*node=*/2, /*angle=*/0.0f, &f);
    EXPECT_EQ(f.id, 0x602u);   // 0x600 + 2
    EXPECT_FALSE(f.extended);
    EXPECT_EQ(f.dlc, 8u);
    EXPECT_EQ(f.data[0], 0x22);
    EXPECT_EQ(f.data[1], 0x03);
    EXPECT_EQ(f.data[2], 0x60);
    EXPECT_EQ(f.data[3], 0x00);
}

TEST(XqpowerFrames, PositionFrameLittleEndianPayload)
{
    CanFrame f{};
    // 5° → raw = 90 = 0x005A → bytes [0x5A, 0x00].
    XqpowerCanDriver::build_position_frame(1, 5.0f, &f);
    EXPECT_EQ(f.data[4], 0x5A);
    EXPECT_EQ(f.data[5], 0x00);
    EXPECT_EQ(f.data[6], 0x00);
    EXPECT_EQ(f.data[7], 0x00);
}

TEST(XqpowerFrames, NmtStartIs2BytesAtBaseId)
{
    const CanFrame f = XqpowerCanDriver::build_nmt_start(3);
    EXPECT_EQ(f.id, 0x003u);
    EXPECT_EQ(f.dlc, 2u);
    EXPECT_EQ(f.data[0], 0x01);
    EXPECT_EQ(f.data[1], 0x00);
}

TEST(XqpowerFrames, PdoIntervalUses1ByteWriteOpcode)
{
    const CanFrame f = XqpowerCanDriver::build_pdo_interval(2, 10);
    EXPECT_EQ(f.id, 0x602u);
    EXPECT_EQ(f.dlc, 8u);
    EXPECT_EQ(f.data[0], 0x2F);   // expedited 1B write
    EXPECT_EQ(f.data[1], 0x00);   // index low  = 0x2200
    EXPECT_EQ(f.data[2], 0x22);   // index high
    EXPECT_EQ(f.data[3], 0x00);
    EXPECT_EQ(f.data[4], 10);
}

TEST(XqpowerFrames, PdoIntervalClampsBelow10ms)
{
    const CanFrame f = XqpowerCanDriver::build_pdo_interval(1, 5);
    EXPECT_EQ(f.data[4], 10);  // floor to MIN_PDO_MS
}

TEST(XqpowerFrames, SaveCommandHasAsciiSavePayload)
{
    const CanFrame f = XqpowerCanDriver::build_save_to_flash(1);
    EXPECT_EQ(f.id, 0x601u);
    EXPECT_EQ(f.data[0], 0x22);
    EXPECT_EQ(f.data[1], 0x10);
    EXPECT_EQ(f.data[2], 0x10);
    EXPECT_EQ(f.data[3], 0x01);
    EXPECT_EQ(f.data[4], 's');
    EXPECT_EQ(f.data[5], 'a');
    EXPECT_EQ(f.data[6], 'v');
    EXPECT_EQ(f.data[7], 'e');
}

TEST(XqpowerFrames, CalibrateCommandHits3009)
{
    const CanFrame f = XqpowerCanDriver::build_calibrate(2);
    EXPECT_EQ(f.id, 0x602u);
    EXPECT_EQ(f.data[0], 0x22);
    EXPECT_EQ(f.data[1], 0x09);
    EXPECT_EQ(f.data[2], 0x30);
    EXPECT_EQ(f.data[3], 0x00);
    EXPECT_EQ(f.data[4], 0x01);
}

// ═════════════════════════════════════════════════════════════════════
// Tests — Driver lifecycle
// ═════════════════════════════════════════════════════════════════════

TEST(XqpowerDriver, NameMatchesProtocol)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    EXPECT_STREQ(d.name(), "xqpower-can");
    EXPECT_EQ(d.num_channels(), 4u);
}

TEST(XqpowerDriver, AngleLimitsTrackConfig)
{
    FakeCanBus bus;
    XqpowerCanConfig cfg = default_cfg(bus);
    cfg.angle_limit_deg = 25.0f;
    XqpowerCanDriver d(cfg);
    EXPECT_NEAR(d.max_angle_rad(),  25.0 * kRadPerDeg, 1e-9);
    EXPECT_NEAR(d.min_angle_rad(), -25.0 * kRadPerDeg, 1e-9);
}

TEST(XqpowerDriver, InitFailsWithoutBus)
{
    XqpowerCanConfig cfg{};
    cfg.bus = nullptr;
    XqpowerCanDriver d(cfg);
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
    EXPECT_FALSE(d.is_initialised());
}

// ═════════════════════════════════════════════════════════════════════
// Tests — Init sequence (the M130-validated 4 steps)
// ═════════════════════════════════════════════════════════════════════

TEST(XqpowerInit, NmtIsSentToAllFourServos)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);

    const auto& tx = bus.tx_log();
    unsigned nmt_count = 0;
    for (const auto& f : tx) {
        if (f.id < 0x80 && f.dlc >= 1 && f.data[0] == 0x01) ++nmt_count;
    }
    EXPECT_EQ(nmt_count, 4u);
}

TEST(XqpowerInit, PdoIntervalIsSetForAllFourServos)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    const unsigned ints = bus.count_tx_if([](const CanFrame& f) {
        return f.id >= 0x600 && f.id < 0x680 && f.dlc >= 5 &&
               f.data[0] == 0x2F && f.data[1] == 0x00 && f.data[2] == 0x22;
    });
    EXPECT_EQ(ints, 4u);
}

TEST(XqpowerInit, PositionWarmupHits12FramesAfterNmt)
{
    // Step 4 sends ±1° × 2 + 0° × 1 to all 4 servos = 12 position writes.
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    const unsigned positions = bus.count_tx_if([](const CanFrame& f) {
        return f.id >= 0x600 && f.id < 0x680 && f.dlc >= 6 &&
               f.data[0] == 0x22 && f.data[1] == 0x03 && f.data[2] == 0x60;
    });
    EXPECT_EQ(positions, 12u);  // 4 servos × 3 frames
}

TEST(XqpowerInit, WarmupGhostFramesEmittedWhenEnabled)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus, /*warmup=*/true));
    ASSERT_EQ(d.init(), HalStatus::OK);
    const unsigned ghosts = bus.count_tx_if([](const CanFrame& f) {
        return f.id == (0x600 + INIT_WARMUP_NODE);
    });
    EXPECT_EQ(ghosts, INIT_WARMUP_FRAMES);
}

TEST(XqpowerInit, CountersReflectInitCompletion)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.counters().init_attempts,  1u);
    EXPECT_EQ(d.counters().init_completed, 1u);
}

TEST(XqpowerInit, IsIdempotent)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.counters().init_attempts, 1u);  // second call is a no-op
}

// ═════════════════════════════════════════════════════════════════════
// Tests — Hot path write() + feedback
// ═════════════════════════════════════════════════════════════════════

TEST(XqpowerWrite, WriteEmitsOneFrameForEachServo)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    bus.clear_tx_log();

    ServoCommand cmd{};
    cmd.angle_rad = {{0.05, 0.10, -0.05, -0.10}};   // ~2.86°, 5.73°, ...
    EXPECT_EQ(d.write(cmd), HalStatus::OK);

    EXPECT_EQ(bus.tx_log().size(), 4u);
    for (unsigned i = 0; i < 4; ++i) {
        EXPECT_EQ(bus.tx_log()[i].id, 0x600u + (i + 1));
        EXPECT_EQ(bus.tx_log()[i].data[0], 0x22);
        EXPECT_EQ(bus.tx_log()[i].data[1], 0x03);
        EXPECT_EQ(bus.tx_log()[i].data[2], 0x60);
    }
}

TEST(XqpowerWrite, OutOfRangeAngleClampsAndCountsClamps)
{
    FakeCanBus bus;
    XqpowerCanConfig cfg = default_cfg(bus);
    cfg.angle_limit_deg = 10.0f;
    XqpowerCanDriver d(cfg);
    ASSERT_EQ(d.init(), HalStatus::OK);
    bus.clear_tx_log();

    ServoCommand cmd{};
    cmd.angle_rad = {{50.0 * kRadPerDeg, 0, 0, 0}};   // 50° → clamps to 10°
    EXPECT_EQ(d.write(cmd), HalStatus::OK);

    // The first frame's payload should match raw = 10 * 18 = 180 = 0x00B4.
    EXPECT_EQ(bus.tx_log()[0].data[4], 0xB4);
    EXPECT_EQ(bus.tx_log()[0].data[5], 0x00);
    EXPECT_GE(d.counters().cmd_pos_clamped, 1u);
}

TEST(XqpowerWrite, ReadFeedbackOnlineAfterPdoEcho)
{
    FakeCanBus bus;
    bus.enable_auto_pdo();
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);

    // The init() sent NMT Start + position warm-up; the FakeCanBus
    // auto-emitted PDO 0x180+ID for each NMT and each position write.
    auto fb = d.read_feedback();
    EXPECT_EQ(fb.status, HalStatus::OK);
    for (unsigned i = 0; i < 4; ++i) {
        EXPECT_TRUE(fb.reachable[i]) << "servo " << i;
    }
}

TEST(XqpowerWrite, FeedbackPositionMatchesLastCommand)
{
    FakeCanBus bus;
    bus.enable_auto_pdo();
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);

    ServoCommand cmd{};
    const double seven_deg = 7.0 * kRadPerDeg;
    cmd.angle_rad = {{seven_deg, seven_deg, seven_deg, seven_deg}};
    ASSERT_EQ(d.write(cmd), HalStatus::OK);

    auto fb = d.read_feedback();
    for (unsigned i = 0; i < 4; ++i) {
        EXPECT_NEAR(fb.angle_rad[i], seven_deg, kRadPerDeg / 18.0)
            << "servo " << i;
    }
}

TEST(XqpowerWrite, ReadFeedbackBeforeInitReturnsNotInitialised)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    auto fb = d.read_feedback();
    EXPECT_EQ(fb.status, HalStatus::NOT_INITIALIZED);
}

TEST(XqpowerWrite, WriteBeforeInitReturnsNotInitialised)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ServoCommand cmd{};
    EXPECT_EQ(d.write(cmd), HalStatus::NOT_INITIALIZED);
}

// ═════════════════════════════════════════════════════════════════════
// Tests — RX dispatching (PDO / SDO / LV alarm)
// ═════════════════════════════════════════════════════════════════════

TEST(XqpowerRx, LowVoltageAlarmBumpsCounter)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    CanFrame alarm{};
    alarm.id   = 0x381;        // 0x380 + node 1
    alarm.dlc  = 4;
    alarm.data = {{0x0A, 0x02, 0, 0, 0, 0, 0, 0}};
    bus.inject_rx(alarm);
    d.read_feedback();
    EXPECT_EQ(d.counters().lv_alarm_total, 1u);
}

TEST(XqpowerRx, SdoReadPositionReplyUpdatesState)
{
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);

    // SDO 0x6002 reply: 0x4B 0x02 0x60 0x00 Low High 0 0
    // Inject Low=0x5A High=0x00 → raw=90 → 5°.
    CanFrame reply{};
    reply.id   = 0x582;        // node 2
    reply.dlc  = 8;
    reply.data = {{0x4B, 0x02, 0x60, 0x00, 0x5A, 0x00, 0, 0}};
    bus.inject_rx(reply);

    auto fb = d.read_feedback();
    EXPECT_TRUE(fb.reachable[1]);
    EXPECT_NEAR(fb.angle_rad[1], 5.0 * kRadPerDeg, kRadPerDeg / 18.0);
    EXPECT_EQ(d.counters().sdo_reply_total, 1u);
}

TEST(XqpowerRx, FeedbackPreservesFullWidthMonotonicTimestamp) {
  FakeCanBus bus;
  XqpowerCanDriver d(default_cfg(bus));
  ASSERT_EQ(d.init(), HalStatus::OK);

  CanFrame pdo{};
  pdo.id = 0x181;
  pdo.dlc = 4;
  pdo.timestamp_us = 5'000'000'123ULL;
  bus.inject_rx(pdo);

  const auto fb = d.read_feedback();
  EXPECT_EQ(fb.timestamp_us, pdo.timestamp_us);
  EXPECT_TRUE(fb.reachable[0]);
  EXPECT_EQ(d.feedback_kind(), jihad::hal::ServoFeedbackKind::Measured);
}

TEST(XqpowerRx, UnknownIdsAreIgnored) {
  // L431 PUI / STM32 GPIO frames travel on the same bus.  XQPOWER
  // driver must not consume them or crash.
  FakeCanBus bus;
  XqpowerCanDriver d(default_cfg(bus));
  ASSERT_EQ(d.init(), HalStatus::OK);

  // 0x010 (L431 PUI), 0x100 (STM32 GPIO RX), 0x405 (STM32 GPIO TX).
  for (uint32_t id : {0x010u, 0x100u, 0x405u}) {
    CanFrame f{};
    f.id = id;
    f.dlc = 1;
    f.data[0] = 0x01;
    bus.inject_rx(f);
  }
  auto fb = d.read_feedback();
  EXPECT_EQ(fb.status, HalStatus::OK);
  EXPECT_EQ(d.counters().pdo_total, 0u);
  EXPECT_EQ(d.counters().sdo_reply_total, 0u);
  EXPECT_EQ(d.counters().lv_alarm_total, 0u);
}

TEST(XqpowerRx, DrainStopsAtBoundedFrameCount)
{
    // Inject 200 PDO frames; drain_rx() should consume at most 64
    // (MAX_FRAMES_PER_DRAIN bound) so a single read_feedback() does
    // not starve other tasks.
    FakeCanBus bus;
    XqpowerCanDriver d(default_cfg(bus));
    ASSERT_EQ(d.init(), HalStatus::OK);
    for (int i = 0; i < 200; ++i) {
        CanFrame pdo{};
        pdo.id   = 0x181;
        pdo.dlc  = 4;
        pdo.data = {{0, 0, 0, 0, 0, 0, 0, 0}};
        bus.inject_rx(pdo);
    }
    const unsigned consumed = d.drain_rx();
    EXPECT_GT(consumed, 0u);
    EXPECT_LE(consumed, 64u);
}
