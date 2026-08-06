// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/actuator/pwm_dshot/tests/test_pwm_dshot_driver.cpp
// @req SR-DRV-021, SR-DRV-022, SR-DRV-023
//
// Host-only unit tests for the JIHAD PWM/DShot servo driver.  Uses a
// FakePwmOut HAL that records every write so the driver's encoding,
// clamping, and dual-protocol selection paths can be verified without
// touching a real Pixhawk timer.

#include <gtest/gtest.h>

#include "drivers/actuator/pwm_dshot/pwm_dshot_driver.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_pwm_out.hpp"

#include <cmath>
#include <vector>

using namespace jihad::drivers::pwm_dshot;
using jihad::hal::HalStatus;
using jihad::hal::IPwmOut;
using jihad::hal::PwmProtocol;
using jihad::hal::ServoCommand;
using jihad::hal::ServoFeedback;

namespace {

constexpr double kRadPerDeg = 0.017453292519943295;
constexpr double kDegPerRad = 57.29577951308232;

// ─────────────────────────────────────────────────────────────────────
// FakePwmOut — records every TX, optionally injects failures.
// ─────────────────────────────────────────────────────────────────────
struct PwmTxLogEntry {
    bool      is_dshot {false};
    uint8_t   channel  {0};
    uint16_t  pulse_us {0};
    uint16_t  dshot_value {0};
    bool      tlm_request {false};
};

struct ConfigureCall {
    uint8_t     channel {0};
    PwmProtocol proto   {PwmProtocol::DISABLED};
};

class FakePwmOut final : public IPwmOut {
public:
    HalStatus init() override
    {
        ++init_count_;
        return init_rc_;
    }

    HalStatus configure_channel(uint8_t channel, PwmProtocol proto) override
    {
        configure_log_.push_back({channel, proto});
        return configure_rc_;
    }

    HalStatus write_pulse_us(uint8_t channel, uint16_t pulse_us) override
    {
        PwmTxLogEntry e{};
        e.is_dshot = false;
        e.channel  = channel;
        e.pulse_us = pulse_us;
        tx_log_.push_back(e);
        return pulse_rc_;
    }

    HalStatus write_dshot(uint8_t channel, uint16_t value_0_2047,
                          bool telemetry_request) override
    {
        PwmTxLogEntry e{};
        e.is_dshot    = true;
        e.channel     = channel;
        e.dshot_value = value_0_2047;
        e.tlm_request = telemetry_request;
        tx_log_.push_back(e);
        return dshot_rc_;
    }

    uint8_t num_channels() const override { return 16; }
    const char* name() const override { return "fake-pwm-out"; }

    // Test helpers ----------------------------------------------------
    void set_init_rc(HalStatus rc) noexcept     { init_rc_      = rc; }
    void set_configure_rc(HalStatus rc) noexcept{ configure_rc_ = rc; }
    void set_pulse_rc(HalStatus rc) noexcept    { pulse_rc_     = rc; }
    void set_dshot_rc(HalStatus rc) noexcept    { dshot_rc_     = rc; }

    void clear_tx_log() noexcept                { tx_log_.clear(); }
    const std::vector<PwmTxLogEntry>& tx_log() const noexcept { return tx_log_; }
    const std::vector<ConfigureCall>& configure_log() const noexcept { return configure_log_; }
    unsigned init_count() const noexcept { return init_count_; }

private:
    std::vector<PwmTxLogEntry> tx_log_;
    std::vector<ConfigureCall> configure_log_;
    HalStatus init_rc_      {HalStatus::OK};
    HalStatus configure_rc_ {HalStatus::OK};
    HalStatus pulse_rc_     {HalStatus::OK};
    HalStatus dshot_rc_     {HalStatus::OK};
    unsigned  init_count_   {0};
};

PwmDshotConfig pwm_only_cfg(FakePwmOut& pwm)
{
    PwmDshotConfig cfg{};
    cfg.pwm                = &pwm;
    cfg.angle_limit_deg    = 20.0f;
    // protocols default to all-PWM_50HZ.
    return cfg;
}

PwmDshotConfig dshot_only_cfg(FakePwmOut& pwm)
{
    PwmDshotConfig cfg{};
    cfg.pwm             = &pwm;
    cfg.angle_limit_deg = 20.0f;
    for (auto& p : cfg.protocols) p = PwmProtocol::DSHOT600;
    return cfg;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// Pure encoders — exercised against the spec tables.
// ═════════════════════════════════════════════════════════════════════

TEST(PwmDshotEncoders, NeutralAngleEmitsNeutralPulse)
{
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(0.0f, 20.0f, 1000, 2000, 1500),
              1500);
}

TEST(PwmDshotEncoders, PositiveLimitHitsMaxPulse)
{
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us( 20.0f, 20.0f, 1000, 2000, 1500),
              2000);
}

TEST(PwmDshotEncoders, NegativeLimitHitsMinPulse)
{
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(-20.0f, 20.0f, 1000, 2000, 1500),
              1000);
}

TEST(PwmDshotEncoders, MidpointMapsLinearly)
{
    // +10° on a ±20° fin should sit half-way between 1500 and 2000 µs.
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(10.0f, 20.0f, 1000, 2000, 1500),
              1750);
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(-10.0f, 20.0f, 1000, 2000, 1500),
              1250);
}

TEST(PwmDshotEncoders, OutOfRangeAngleClampsToRail)
{
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us( 999.0f, 20.0f, 1000, 2000, 1500),
              2000);
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(-999.0f, 20.0f, 1000, 2000, 1500),
              1000);
}

TEST(PwmDshotEncoders, AsymmetricNeutralIsHonoured)
{
    // Surface-mount servo with neutral at 1530 µs instead of 1500.  +20°
    // = 2000 µs, -20° = 1000 µs, but 0° = 1530 µs.
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(  0.0f, 20.0f, 1000, 2000, 1530),
              1530);
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us( 20.0f, 20.0f, 1000, 2000, 1530),
              2000);
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(-20.0f, 20.0f, 1000, 2000, 1530),
              1000);
}

TEST(PwmDshotEncoders, ZeroLimitReturnsNeutral)
{
    EXPECT_EQ(PwmDshotDriver::encode_pulse_us(5.0f, 0.0f, 1000, 2000, 1500),
              1500);
}

TEST(PwmDshotEncoders, DshotNeutralIsMidValue)
{
    EXPECT_EQ(PwmDshotDriver::encode_dshot(0.0f, 20.0f), DSHOT_NEUTRAL);
}

TEST(PwmDshotEncoders, DshotMapsLimitToMaxValue)
{
    EXPECT_EQ(PwmDshotDriver::encode_dshot( 20.0f, 20.0f), DSHOT_MAX_VALUE);
    EXPECT_EQ(PwmDshotDriver::encode_dshot(-20.0f, 20.0f), DSHOT_MIN_VALUE);
}

TEST(PwmDshotEncoders, DshotClampsOutOfRange)
{
    EXPECT_EQ(PwmDshotDriver::encode_dshot( 9999.0f, 20.0f), DSHOT_MAX_VALUE);
    EXPECT_EQ(PwmDshotDriver::encode_dshot(-9999.0f, 20.0f), DSHOT_MIN_VALUE);
}

// ═════════════════════════════════════════════════════════════════════
// DShot framing (CRC + 16-bit packing).  Reference vectors from
// AM32 / Betaflight `dshot.c::dshot_pkt_calculate_crc`.
// ═════════════════════════════════════════════════════════════════════

TEST(PwmDshotFraming, Crc4OfZeroIsZero)
{
    EXPECT_EQ(PwmDshotDriver::dshot_crc4(0), 0);
}

TEST(PwmDshotFraming, Crc4MatchesReferenceVectors)
{
    // Calculator: crc = (v ^ (v >> 4) ^ (v >> 8)) & 0x0F where v is the
    // 12-bit (throttle << 1 | tlm) word.  Re-derive expected values
    // from the formula so the test documents the spec, not an opaque
    // golden value.
    auto expected = [](uint16_t v) -> uint8_t {
        const uint16_t m = v & 0x0FFFu;
        return static_cast<uint8_t>((m ^ (m >> 4) ^ (m >> 8)) & 0x0Fu);
    };
    for (uint16_t v : {0x001u, 0x040u, 0x0FFu, 0x3C2u, 0x7FFu, 0xFFFu}) {
        EXPECT_EQ(PwmDshotDriver::dshot_crc4(v), expected(v))
            << "v=" << std::hex << v;
    }
}

TEST(PwmDshotFraming, PackFrameLayoutIsThrottleTlmCrc)
{
    // throttle = 1024 (mid), tlm = false.
    const uint16_t frame = PwmDshotDriver::dshot_pack_frame(1024, false);
    // Frame layout (MSB-first): [11-bit throttle | 1-bit tlm | 4-bit crc].
    const uint16_t throttle = static_cast<uint16_t>((frame >> 5) & 0x07FFu);
    const bool     tlm      = (frame >> 4) & 0x1u;
    const uint8_t  crc      = static_cast<uint8_t>(frame & 0x0Fu);
    EXPECT_EQ(throttle, 1024u);
    EXPECT_FALSE(tlm);
    EXPECT_EQ(crc, PwmDshotDriver::dshot_crc4(
                static_cast<uint16_t>((1024u << 1) | 0u)));
}

TEST(PwmDshotFraming, PackFrameTelemetryBitFlipsCrc)
{
    const uint16_t no_tlm  = PwmDshotDriver::dshot_pack_frame(1500, false);
    const uint16_t yes_tlm = PwmDshotDriver::dshot_pack_frame(1500, true);
    // Different telemetry bit → different 12-bit input → typically
    // different CRC.  Always different frame (telemetry bit alone).
    EXPECT_NE(no_tlm, yes_tlm);
    EXPECT_EQ((yes_tlm >> 4) & 0x1u, 1u);
}

TEST(PwmDshotFraming, PackFrameThrottleMaskedTo11Bits)
{
    // 0x0FFFF passed in → only the low 11 bits should land in the
    // throttle field.
    const uint16_t frame    = PwmDshotDriver::dshot_pack_frame(0xFFFF, false);
    const uint16_t throttle = static_cast<uint16_t>((frame >> 5) & 0x07FFu);
    EXPECT_EQ(throttle, 0x07FFu);
}

// ═════════════════════════════════════════════════════════════════════
// Driver lifecycle
// ═════════════════════════════════════════════════════════════════════

TEST(PwmDshotDriverLifecycle, NameAndChannelCount)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    EXPECT_STREQ(d.name(), "pwm-dshot");
    EXPECT_EQ(d.num_channels(), 4u);
}

TEST(PwmDshotDriverLifecycle, AngleLimitsTrackConfig)
{
    FakePwmOut pwm;
    PwmDshotConfig cfg = pwm_only_cfg(pwm);
    cfg.angle_limit_deg = 25.0f;
    PwmDshotDriver d(cfg);
    EXPECT_NEAR(d.max_angle_rad(),  25.0 * kRadPerDeg, 1e-9);
    EXPECT_NEAR(d.min_angle_rad(), -25.0 * kRadPerDeg, 1e-9);
}

TEST(PwmDshotDriverLifecycle, InitFailsWithoutBackend)
{
    PwmDshotConfig cfg{};
    cfg.pwm = nullptr;
    PwmDshotDriver d(cfg);
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
    EXPECT_FALSE(d.is_initialised());
}

TEST(PwmDshotDriverLifecycle, InitConfiguresEveryChannel)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(pwm.configure_log().size(), MAX_SERVOS);
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        EXPECT_EQ(pwm.configure_log()[i].channel, i);
        EXPECT_EQ(pwm.configure_log()[i].proto,   PwmProtocol::PWM_50HZ);
    }
}

TEST(PwmDshotDriverLifecycle, InitTolerateNotSupportedFromConfigure)
{
    // Backends that auto-detect from the first write may return
    // NOT_SUPPORTED for configure_channel — driver must still come up.
    FakePwmOut pwm;
    pwm.set_configure_rc(HalStatus::NOT_SUPPORTED);
    PwmDshotDriver d(pwm_only_cfg(pwm));
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_TRUE(d.is_initialised());
}

TEST(PwmDshotDriverLifecycle, InitWritesNeutralPulseOnPwmChannels)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(pwm.tx_log().size(), MAX_SERVOS);
    for (const auto& e : pwm.tx_log()) {
        EXPECT_FALSE(e.is_dshot);
        EXPECT_EQ(e.pulse_us, PWM_NEUTRAL_US);
    }
}

TEST(PwmDshotDriverLifecycle, InitWritesDisarmValueOnDshotChannels)
{
    FakePwmOut pwm;
    PwmDshotDriver d(dshot_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(pwm.tx_log().size(), MAX_SERVOS);
    for (const auto& e : pwm.tx_log()) {
        EXPECT_TRUE(e.is_dshot);
        EXPECT_EQ(e.dshot_value, DSHOT_DISARM_VALUE);
        EXPECT_FALSE(e.tlm_request);
    }
}

TEST(PwmDshotDriverLifecycle, InitIsIdempotent)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.counters().init_attempts,  1u);  // 2nd call is a no-op
    EXPECT_EQ(d.counters().init_completed, 1u);
}

TEST(PwmDshotDriverLifecycle, InitOwnsBackendLifecycleByDefault)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(pwm.init_count(), 1u);
}

TEST(PwmDshotDriverLifecycle, OwnPwmLifecycleFalseSkipsBackendInit)
{
    FakePwmOut pwm;
    PwmDshotConfig cfg = pwm_only_cfg(pwm);
    cfg.own_pwm_lifecycle = false;
    PwmDshotDriver d(cfg);
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(pwm.init_count(), 0u);
}

TEST(PwmDshotDriverLifecycle, InitBubblesUpBackendFailure)
{
    FakePwmOut pwm;
    pwm.set_init_rc(HalStatus::BUS_ERROR);
    PwmDshotDriver d(pwm_only_cfg(pwm));
    EXPECT_EQ(d.init(), HalStatus::BUS_ERROR);
    EXPECT_FALSE(d.is_initialised());
}

// ═════════════════════════════════════════════════════════════════════
// Hot path — write() and read_feedback()
// ═════════════════════════════════════════════════════════════════════

TEST(PwmDshotWrite, WriteEmitsOnePulsePerChannel)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    pwm.clear_tx_log();

    ServoCommand cmd{};
    cmd.angle_rad = {{0.0, 0.10, -0.10, 0.05}};
    EXPECT_EQ(d.write(cmd), HalStatus::OK);

    ASSERT_EQ(pwm.tx_log().size(), MAX_SERVOS);
    EXPECT_FALSE(pwm.tx_log()[0].is_dshot);
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        EXPECT_EQ(pwm.tx_log()[i].channel, i);
    }
    EXPECT_EQ(pwm.tx_log()[0].pulse_us, 1500u);            // 0° → neutral
}

TEST(PwmDshotWrite, WriteEncodesAngleLinearly)
{
    FakePwmOut pwm;
    PwmDshotConfig cfg = pwm_only_cfg(pwm);
    cfg.angle_limit_deg = 20.0f;
    PwmDshotDriver d(cfg);
    ASSERT_EQ(d.init(), HalStatus::OK);
    pwm.clear_tx_log();

    // +10° on ±20° fin → 1750 µs (halfway from neutral to max).
    ServoCommand cmd{};
    cmd.angle_rad = {{10.0 * kRadPerDeg, 0, 0, 0}};
    ASSERT_EQ(d.write(cmd), HalStatus::OK);
    EXPECT_EQ(pwm.tx_log()[0].pulse_us, 1750u);
}

TEST(PwmDshotWrite, OutOfRangeAngleClampsAndCountsClamps)
{
    FakePwmOut pwm;
    PwmDshotConfig cfg = pwm_only_cfg(pwm);
    cfg.angle_limit_deg = 10.0f;
    PwmDshotDriver d(cfg);
    ASSERT_EQ(d.init(), HalStatus::OK);
    pwm.clear_tx_log();

    ServoCommand cmd{};
    cmd.angle_rad = {{50.0 * kRadPerDeg, 0, 0, 0}};   // 50° → clamps to +10°
    ASSERT_EQ(d.write(cmd), HalStatus::OK);

    EXPECT_EQ(pwm.tx_log()[0].pulse_us, 2000u);  // +limit hits max rail
    EXPECT_GE(d.counters().cmd_clamped, 1u);
}

TEST(PwmDshotWrite, DshotChannelEmitsDshotFrame)
{
    FakePwmOut pwm;
    PwmDshotDriver d(dshot_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    pwm.clear_tx_log();

    ServoCommand cmd{};
    cmd.angle_rad = {{0.0, 0.0, 0.0, 0.0}};
    ASSERT_EQ(d.write(cmd), HalStatus::OK);
    for (const auto& e : pwm.tx_log()) {
        EXPECT_TRUE(e.is_dshot);
        EXPECT_EQ(e.dshot_value, DSHOT_NEUTRAL);
        EXPECT_FALSE(e.tlm_request);
    }
}

TEST(PwmDshotWrite, MixedProtocolDispatchesPerChannel)
{
    // Channel 0,1 = PWM; channel 2,3 = DShot.  write() must dispatch
    // to the matching backend method per channel.
    FakePwmOut pwm;
    PwmDshotConfig cfg = pwm_only_cfg(pwm);
    cfg.protocols[0] = PwmProtocol::PWM_50HZ;
    cfg.protocols[1] = PwmProtocol::PWM_400HZ;
    cfg.protocols[2] = PwmProtocol::DSHOT600;
    cfg.protocols[3] = PwmProtocol::DSHOT300;
    PwmDshotDriver d(cfg);
    ASSERT_EQ(d.init(), HalStatus::OK);
    pwm.clear_tx_log();

    ServoCommand cmd{};
    cmd.angle_rad = {{0, 0, 0, 0}};
    ASSERT_EQ(d.write(cmd), HalStatus::OK);
    ASSERT_EQ(pwm.tx_log().size(), MAX_SERVOS);
    EXPECT_FALSE(pwm.tx_log()[0].is_dshot);
    EXPECT_FALSE(pwm.tx_log()[1].is_dshot);
    EXPECT_TRUE (pwm.tx_log()[2].is_dshot);
    EXPECT_TRUE (pwm.tx_log()[3].is_dshot);
}

TEST(PwmDshotWrite, DisabledChannelIsSilent)
{
    FakePwmOut pwm;
    PwmDshotConfig cfg = pwm_only_cfg(pwm);
    cfg.protocols[1] = PwmProtocol::DISABLED;
    cfg.protocols[3] = PwmProtocol::DISABLED;
    PwmDshotDriver d(cfg);
    ASSERT_EQ(d.init(), HalStatus::OK);
    pwm.clear_tx_log();

    ServoCommand cmd{};
    cmd.angle_rad = {{0, 0.1, 0, 0.2}};
    ASSERT_EQ(d.write(cmd), HalStatus::OK);
    // Only channels 0 and 2 should produce a TX entry.
    ASSERT_EQ(pwm.tx_log().size(), 2u);
    EXPECT_EQ(pwm.tx_log()[0].channel, 0u);
    EXPECT_EQ(pwm.tx_log()[1].channel, 2u);
}

TEST(PwmDshotWrite, BackendFailureSurfacedToCaller)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    pwm.clear_tx_log();

    pwm.set_pulse_rc(HalStatus::BUSY);
    ServoCommand cmd{};
    cmd.angle_rad = {{0, 0, 0, 0}};
    EXPECT_EQ(d.write(cmd), HalStatus::BUSY);
    EXPECT_GE(d.counters().tx_failures, 1u);
}

TEST(PwmDshotWrite, WriteBeforeInitReturnsNotInitialised)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ServoCommand cmd{};
    EXPECT_EQ(d.write(cmd), HalStatus::NOT_INITIALIZED);
}

TEST(PwmDshotWrite, ReadFeedbackBeforeInitReturnsNotInitialised)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    auto fb = d.read_feedback();
    EXPECT_EQ(fb.status, HalStatus::NOT_INITIALIZED);
}

TEST(PwmDshotWrite, ReadFeedbackEchoesLastCommandedAngle)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);

    ServoCommand cmd{};
    const double five_deg = 5.0 * kRadPerDeg;
    cmd.angle_rad = {{five_deg, five_deg, five_deg, five_deg}};
    ASSERT_EQ(d.write(cmd), HalStatus::OK);

    auto fb = d.read_feedback();
    EXPECT_EQ(fb.status, HalStatus::OK);
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        EXPECT_TRUE(fb.reachable[i]) << "servo " << i;
        // PWM pulse quantises to 1 µs ≈ 0.04° on a ±20° fin.  Accept
        // up to 0.1° of round-trip drift.
        EXPECT_NEAR(fb.angle_rad[i] * kDegPerRad, 5.0, 0.1);
    }
}

TEST(PwmDshotWrite, SendChannelRejectsOutOfRangeIndex)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.send_channel(MAX_SERVOS, 0.0), HalStatus::INVALID_PARAM);
}

// ═════════════════════════════════════════════════════════════════════
// Counter accounting
// ═════════════════════════════════════════════════════════════════════

TEST(PwmDshotCountersTest, CmdAndTxCountsTrackWrites)
{
    FakePwmOut pwm;
    PwmDshotDriver d(pwm_only_cfg(pwm));
    ASSERT_EQ(d.init(), HalStatus::OK);
    const uint32_t init_tx = d.counters().tx_total;

    ServoCommand cmd{};
    cmd.angle_rad = {{0.05, 0.05, 0.05, 0.05}};
    ASSERT_EQ(d.write(cmd), HalStatus::OK);
    ASSERT_EQ(d.write(cmd), HalStatus::OK);

    EXPECT_EQ(d.counters().cmd_total, 8u);            // 4 channels × 2 writes
    EXPECT_EQ(d.counters().tx_total, init_tx + 8u);   // init wrote MAX_SERVOS safe-state
    EXPECT_EQ(d.counters().tx_failures, 0u);
}
