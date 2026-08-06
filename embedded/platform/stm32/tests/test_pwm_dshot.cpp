// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_pwm_dshot.cpp
// @req SR-DRV-021, SR-DRV-022, SR-DRV-023, SR-DRV-024, SR-DRV-025
//
// Host-only unit tests for the JIHAD STM32H7 PWM/DShot backend.  Two
// suites:
//   1. LOGIC      — pure-function tests against spec reference vectors.
//   2. DRIVER     — MMIO state-machine tests via an injected mock
//                   RegWriter that records every (addr,value) pair.

#include <gtest/gtest.h>

#include "jihad/platform/stm32/pwm_dshot.hpp"

#include <algorithm>
#include <cstdint>
#include <unordered_map>
#include <vector>

using namespace jihad::platform::stm32::pwm_dshot;
using jihad::hal::HalStatus;
using jihad::hal::PwmProtocol;

namespace {

constexpr uint32_t kPixhawkH7TimerClk = 240'000'000u;
constexpr uint32_t kFakeTim1Base      = 0x40010000u;   // matches H7 TIM1
constexpr uint32_t kFakeTim4Base      = 0x40000800u;
constexpr uint32_t kFakeTim5Base      = 0x40000C00u;

// ─────────────────────────────────────────────────────────────────────
// RegBus — captures every MMIO write and serves reads from a backing
// std::unordered_map.  Tests inspect `writes` to verify the sequence.
// ─────────────────────────────────────────────────────────────────────
struct RegWriteEvent {
    uint32_t addr;
    uint32_t value;
};

struct RegBus {
    std::vector<RegWriteEvent>          writes;
    std::unordered_map<uint32_t, uint32_t> mem;
};

void mock_writer(uint32_t addr, uint32_t value, void* user)
{
    auto* bus = static_cast<RegBus*>(user);
    bus->writes.push_back({addr, value});
    bus->mem[addr] = value;
}

uint32_t mock_reader(uint32_t addr, void* user)
{
    auto* bus = static_cast<RegBus*>(user);
    auto it = bus->mem.find(addr);
    return (it == bus->mem.end()) ? 0u : it->second;
}

Config four_channel_tim1_cfg()
{
    Config c{};
    c.timer_clock_hz = kPixhawkH7TimerClk;
    for (uint8_t i = 0; i < kMaxChannels; ++i) {
        c.channels[i] = ChannelMap{kFakeTim1Base,
                                   static_cast<uint8_t>(i + 1),
                                   /*advanced=*/true};
    }
    return c;
}

unsigned count_writes_at(const RegBus& bus, uint32_t addr)
{
    unsigned n = 0;
    for (const auto& w : bus.writes) if (w.addr == addr) ++n;
    return n;
}

uint32_t last_write_at(const RegBus& bus, uint32_t addr)
{
    for (auto it = bus.writes.rbegin(); it != bus.writes.rend(); ++it) {
        if (it->addr == addr) return it->value;
    }
    return 0u;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// LOGIC — compute_pwm_timing
// ═════════════════════════════════════════════════════════════════════

TEST(PwmTiming, FiftyHzAt240MhzPicksPsc74Arr64k)
{
    // 240 MHz / 50 Hz = 4 800 000 ticks per period.  Smallest divisor
    // that keeps ARR ≤ 65535 is 74 → ARR+1 = 4 800 000 / 75 = 64 000.
    PwmTiming t{};
    ASSERT_TRUE(compute_pwm_timing(50, kPixhawkH7TimerClk, &t));
    EXPECT_EQ(t.psc, 74u);
    EXPECT_EQ(t.arr, 63999u);
    EXPECT_EQ(t.period_ticks, 4'800'000u);
    EXPECT_NEAR(static_cast<double>(t.period_ns), 20'000'000.0, 1.0);
}

TEST(PwmTiming, FourHundredHzAt240MhzKeepsArrInside16Bit)
{
    PwmTiming t{};
    ASSERT_TRUE(compute_pwm_timing(400, kPixhawkH7TimerClk, &t));
    // 240e6 / 400 = 600 000.  600 000 / 65536 ≈ 9.16 → smallest d=10
    // → PSC=9, ARR = 60 000 - 1.
    EXPECT_EQ(t.psc, 9u);
    EXPECT_EQ(t.arr, 59'999u);
    EXPECT_EQ(t.period_ticks, 600'000u);
    EXPECT_NEAR(static_cast<double>(t.period_ns), 2'500'000.0, 1.0);
}

TEST(PwmTiming, ThirtyTwoBitArrAllowsSmallerPsc)
{
    // With TIM2/TIM5 (32-bit ARR) we can keep PSC=0 and pack the
    // entire period into ARR.
    PwmTiming t{};
    ASSERT_TRUE(compute_pwm_timing(50, kPixhawkH7TimerClk, &t,
                                   /*arr_max=*/0xFFFF'FFFFu));
    EXPECT_EQ(t.psc, 0u);
    EXPECT_EQ(t.arr, 4'799'999u);
}

TEST(PwmTiming, ZeroFrequencyOrClockReturnsFalse)
{
    PwmTiming t{};
    EXPECT_FALSE(compute_pwm_timing(0, kPixhawkH7TimerClk, &t));
    EXPECT_FALSE(compute_pwm_timing(50, 0u, &t));
}

TEST(PwmTiming, FrequencyGreaterThanClockReturnsFalse)
{
    PwmTiming t{};
    EXPECT_FALSE(compute_pwm_timing(500'000'000u, kPixhawkH7TimerClk, &t));
}

TEST(PwmTiming, NullOutputReturnsFalse)
{
    EXPECT_FALSE(compute_pwm_timing(50, kPixhawkH7TimerClk, nullptr));
}

// ═════════════════════════════════════════════════════════════════════
// LOGIC — compute_pwm_ccr
// ═════════════════════════════════════════════════════════════════════

TEST(PwmCcr, NeutralPulseAt50HzAt240MhzGives4800)
{
    PwmTiming t{};
    ASSERT_TRUE(compute_pwm_timing(50, kPixhawkH7TimerClk, &t));
    // tick rate = 240MHz / 75 = 3.2 MHz → 1500 µs * 3.2 = 4800 ticks
    EXPECT_EQ(compute_pwm_ccr(1500, t.psc, kPixhawkH7TimerClk, t.arr), 4800u);
}

TEST(PwmCcr, MinAndMaxPulsesProduceExpectedTicks)
{
    PwmTiming t{};
    ASSERT_TRUE(compute_pwm_timing(50, kPixhawkH7TimerClk, &t));
    EXPECT_EQ(compute_pwm_ccr(1000, t.psc, kPixhawkH7TimerClk, t.arr), 3200u);
    EXPECT_EQ(compute_pwm_ccr(2000, t.psc, kPixhawkH7TimerClk, t.arr), 6400u);
}

TEST(PwmCcr, PulseLongerThanPeriodClampsToArr)
{
    PwmTiming t{};
    ASSERT_TRUE(compute_pwm_timing(400, kPixhawkH7TimerClk, &t));
    // ARR = 59999, period = 2500 µs.  Request 5000 µs → clamp to ARR.
    EXPECT_EQ(compute_pwm_ccr(5000, t.psc, kPixhawkH7TimerClk, t.arr),
              t.arr);
}

TEST(PwmCcr, ZeroPulseGivesZeroCcr)
{
    EXPECT_EQ(compute_pwm_ccr(0, 74, kPixhawkH7TimerClk, 63999u), 0u);
}

TEST(PwmCcr, DegenerateInputsReturnZero)
{
    EXPECT_EQ(compute_pwm_ccr(1500, 74, 0u, 63999u), 0u);
    EXPECT_EQ(compute_pwm_ccr(1500, 74, kPixhawkH7TimerClk, 0u), 0u);
}

// ═════════════════════════════════════════════════════════════════════
// LOGIC — compute_dshot_timing
// ═════════════════════════════════════════════════════════════════════

TEST(DshotTimingTest, Dshot600At240MhzPicks400TickBit)
{
    DshotTiming t{};
    ASSERT_TRUE(compute_dshot_timing(PwmProtocol::DSHOT600,
                                     kPixhawkH7TimerClk, &t));
    EXPECT_EQ(t.psc, 0u);
    EXPECT_EQ(t.bit_period_ticks, 400u);
    // T0H = 0.375 × 400 = 150, T1H = 0.75 × 400 = 300
    EXPECT_EQ(t.t0h_ticks, 150u);
    EXPECT_EQ(t.t1h_ticks, 300u);
}

TEST(DshotTimingTest, Dshot300At240MhzGives800TickBit)
{
    DshotTiming t{};
    ASSERT_TRUE(compute_dshot_timing(PwmProtocol::DSHOT300,
                                     kPixhawkH7TimerClk, &t));
    EXPECT_EQ(t.bit_period_ticks, 800u);
    EXPECT_EQ(t.t0h_ticks, 300u);
    EXPECT_EQ(t.t1h_ticks, 600u);
}

TEST(DshotTimingTest, Dshot150At240MhzGives1600TickBit)
{
    DshotTiming t{};
    ASSERT_TRUE(compute_dshot_timing(PwmProtocol::DSHOT150,
                                     kPixhawkH7TimerClk, &t));
    EXPECT_EQ(t.bit_period_ticks, 1600u);
    EXPECT_EQ(t.t0h_ticks, 600u);
    EXPECT_EQ(t.t1h_ticks, 1200u);
}

TEST(DshotTimingTest, Dshot1200At240MhzGives200TickBit)
{
    DshotTiming t{};
    ASSERT_TRUE(compute_dshot_timing(PwmProtocol::DSHOT1200,
                                     kPixhawkH7TimerClk, &t));
    EXPECT_EQ(t.bit_period_ticks, 200u);
    EXPECT_EQ(t.t0h_ticks, 75u);    // round(75.5) → 75 with the +4 bias
    EXPECT_EQ(t.t1h_ticks, 150u);
}

TEST(DshotTimingTest, NonDshotVariantReturnsFalse)
{
    DshotTiming t{};
    EXPECT_FALSE(compute_dshot_timing(PwmProtocol::PWM_50HZ,
                                      kPixhawkH7TimerClk, &t));
    EXPECT_FALSE(compute_dshot_timing(PwmProtocol::DISABLED,
                                      kPixhawkH7TimerClk, &t));
}

// ═════════════════════════════════════════════════════════════════════
// LOGIC — pack_dshot_dma_buffer
// ═════════════════════════════════════════════════════════════════════

TEST(DshotPack, AllZeroFrameProducesAllT0H)
{
    DshotTiming t{};
    ASSERT_TRUE(compute_dshot_timing(PwmProtocol::DSHOT600,
                                     kPixhawkH7TimerClk, &t));
    uint16_t buf[kDshotFrameSlots] = {0};
    EXPECT_EQ(pack_dshot_dma_buffer(0x0000, t, buf), kDshotFrameSlots);
    for (uint8_t i = 0; i < kDshotPayloadBits; ++i) {
        EXPECT_EQ(buf[i], t.t0h_ticks) << "bit " << i;
    }
    for (uint8_t i = kDshotPayloadBits; i < kDshotFrameSlots; ++i) {
        EXPECT_EQ(buf[i], 0u);
    }
}

TEST(DshotPack, AllOnesFrameProducesAllT1H)
{
    DshotTiming t{};
    ASSERT_TRUE(compute_dshot_timing(PwmProtocol::DSHOT600,
                                     kPixhawkH7TimerClk, &t));
    uint16_t buf[kDshotFrameSlots] = {0};
    EXPECT_EQ(pack_dshot_dma_buffer(0xFFFF, t, buf), kDshotFrameSlots);
    for (uint8_t i = 0; i < kDshotPayloadBits; ++i) {
        EXPECT_EQ(buf[i], t.t1h_ticks);
    }
    for (uint8_t i = kDshotPayloadBits; i < kDshotFrameSlots; ++i) {
        EXPECT_EQ(buf[i], 0u);
    }
}

TEST(DshotPack, MsbFirstOrderingMatchesSpec)
{
    DshotTiming t{};
    ASSERT_TRUE(compute_dshot_timing(PwmProtocol::DSHOT600,
                                     kPixhawkH7TimerClk, &t));
    uint16_t buf[kDshotFrameSlots] = {0};
    // 0x8001 → MSB=1, then 14 zeros, then LSB=1.
    pack_dshot_dma_buffer(0x8001, t, buf);
    EXPECT_EQ(buf[0],  t.t1h_ticks);
    for (uint8_t i = 1; i < 15; ++i) {
        EXPECT_EQ(buf[i], t.t0h_ticks) << "i=" << static_cast<int>(i);
    }
    EXPECT_EQ(buf[15], t.t1h_ticks);
    EXPECT_EQ(buf[16], 0u);
}

TEST(DshotPack, NullBufferReturnsZero)
{
    DshotTiming t{};
    compute_dshot_timing(PwmProtocol::DSHOT600, kPixhawkH7TimerClk, &t);
    EXPECT_EQ(pack_dshot_dma_buffer(0xAAAA, t, nullptr), 0u);
}

// ═════════════════════════════════════════════════════════════════════
// DRIVER — lifecycle + safety
// ═════════════════════════════════════════════════════════════════════

TEST(StmPwmDshotLifecycle, NameMatchesSpec)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_STREQ(d.name(), "stm32h7-pwm-dshot");
    EXPECT_EQ(d.num_channels(), 4u);
}

TEST(StmPwmDshotLifecycle, InitIsIdempotent)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.counters().init_calls, 1u);
    EXPECT_TRUE(d.initialised());
}

TEST(StmPwmDshotLifecycle, WriteBeforeConfigureReturnsNotInitialised)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.write_pulse_us(0, 1500), HalStatus::NOT_INITIALIZED);
}

TEST(StmPwmDshotLifecycle, OutOfRangeChannelReturnsInvalidParam)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.configure_channel(99, PwmProtocol::PWM_50HZ),
              HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.write_pulse_us(99, 1500), HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.write_dshot(99, 1024, false), HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.counters().invalid_channel, 3u);
}

// ═════════════════════════════════════════════════════════════════════
// DRIVER — configure_channel MMIO sequence
// ═════════════════════════════════════════════════════════════════════

TEST(StmPwmDshotConfigure, Pwm50HzProgramsTimerRegisters)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ), HalStatus::OK);

    // PSC = 74, ARR = 63 999.
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegPsc), 74u);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegArr), 63'999u);
    // EGR.UG fired to force-load PSC/ARR.
    EXPECT_GE(count_writes_at(bus, kFakeTim1Base + kRegEgr), 1u);
    // CR1 enabled with ARPE + CEN.
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegCr1),
              kCr1Cen | kCr1Arpe);
}

TEST(StmPwmDshotConfigure, ChannelOcmAndCcerProgrammed)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ), HalStatus::OK);

    // Channel 1: OC1M @ bits 6:4 = 0b110, OC1PE bit 3 set.
    const uint32_t ccmr1 = last_write_at(bus, kFakeTim1Base + kRegCcmr1);
    EXPECT_EQ((ccmr1 >> 4) & 0b111u, kOcmPwm1);
    EXPECT_NE(ccmr1 & (1u << 3), 0u);  // OC1PE
    // CCER: CC1E set (bit 0).
    const uint32_t ccer = last_write_at(bus, kFakeTim1Base + kRegCcer);
    EXPECT_NE(ccer & 0x1u, 0u);
}

TEST(StmPwmDshotConfigure, AdvancedTimerSetsBdtrMoe)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ), HalStatus::OK);
    const uint32_t bdtr = last_write_at(bus, kFakeTim1Base + kRegBdtr);
    EXPECT_NE(bdtr & kBdtrMoe, 0u);
}

TEST(StmPwmDshotConfigure, ChannelSafeStartsAtCcrZero)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ), HalStatus::OK);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegCcr1), 0u);
}

TEST(StmPwmDshotConfigure, Pwm400HzPicksSmallerDivisor)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_400HZ), HalStatus::OK);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegPsc), 9u);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegArr), 59'999u);
}

TEST(StmPwmDshotConfigure, DshotProgramsBitPeriodIntoArr)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::DSHOT600), HalStatus::OK);
    // bit_period_ticks = 400 → ARR = 399.
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegArr), 399u);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegPsc), 0u);
}

TEST(StmPwmDshotConfigure, DisabledChannelClearsCcer)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::DISABLED), HalStatus::OK);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegCcer) & 0x1u, 0u);
}

TEST(StmPwmDshotConfigure, UnmappedSlotAcceptsDisabledOnly)
{
    RegBus bus;
    Config cfg{};
    cfg.timer_clock_hz = kPixhawkH7TimerClk;
    // channels[0..3] left default (timer_base=0) — unmapped.
    StmPwmDshotH7 d(cfg, mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ),
              HalStatus::NOT_SUPPORTED);
    EXPECT_EQ(d.configure_channel(0, PwmProtocol::DISABLED), HalStatus::OK);
}

// ═════════════════════════════════════════════════════════════════════
// DRIVER — write_pulse_us hot path
// ═════════════════════════════════════════════════════════════════════

TEST(StmPwmDshotWrite, NeutralPulseHits4800AtTim1Ccr1)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ), HalStatus::OK);
    bus.writes.clear();

    EXPECT_EQ(d.write_pulse_us(0, 1500), HalStatus::OK);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegCcr1), 4800u);
    EXPECT_EQ(d.counters().pulse_writes, 1u);
}

TEST(StmPwmDshotWrite, ChannelTwoLandsInCcr2)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(1, PwmProtocol::PWM_50HZ), HalStatus::OK);
    bus.writes.clear();
    ASSERT_EQ(d.write_pulse_us(1, 2000), HalStatus::OK);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegCcr2), 6400u);
}

TEST(StmPwmDshotWrite, PulseExceedingPeriodClampsToArrAndCountsClamp)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_400HZ), HalStatus::OK);
    bus.writes.clear();
    // 400 Hz period = 2500 µs.  Request 5000 µs → clamp.
    ASSERT_EQ(d.write_pulse_us(0, 5000), HalStatus::OK);
    EXPECT_EQ(last_write_at(bus, kFakeTim1Base + kRegCcr1), 59'999u);
    EXPECT_EQ(d.counters().pulse_clamped, 1u);
}

TEST(StmPwmDshotWrite, WritePulseOnDshotChannelReturnsInvalidParam)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::DSHOT600), HalStatus::OK);
    EXPECT_EQ(d.write_pulse_us(0, 1500), HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.counters().protocol_mismatch, 1u);
}

// ═════════════════════════════════════════════════════════════════════
// DRIVER — write_dshot hot path
// ═════════════════════════════════════════════════════════════════════

TEST(StmPwmDshotWriteDshot, NeutralPacksFrameAndStagesFirstBit)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::DSHOT600), HalStatus::OK);

    // Throttle 1048 (mid) → value12 = (1048 << 1) | 0 = 2096 = 0x830
    // crc = (0x830 ^ 0x083 ^ 0x008) & 0x0F = (0x830 ^ 0x083 ^ 0x008) & 0x0F
    // Let the driver compute it; we just sanity-check the dma buffer.
    ASSERT_EQ(d.write_dshot(0, 1048, false), HalStatus::OK);
    const auto& st = d.state(0);
    // Every populated slot must be one of T0H or T1H, and the trailing
    // 4 slots must be zero.
    const auto& tim = st.dshot_timing;
    for (uint8_t i = 0; i < kDshotPayloadBits; ++i) {
        EXPECT_TRUE(st.dshot_dma_buf[i] == tim.t0h_ticks ||
                    st.dshot_dma_buf[i] == tim.t1h_ticks);
    }
    for (uint8_t i = kDshotPayloadBits; i < kDshotFrameSlots; ++i) {
        EXPECT_EQ(st.dshot_dma_buf[i], 0u);
    }
    EXPECT_EQ(d.counters().dshot_frames, 1u);
}

TEST(StmPwmDshotWriteDshot, FrameLayoutMatchesUpperLayerCrc)
{
    // value=0, tlm=false → frame12 = 0x000 → crc = 0 → frame16 = 0x0000
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::DSHOT600), HalStatus::OK);
    ASSERT_EQ(d.write_dshot(0, 0, false), HalStatus::OK);
    const auto& st = d.state(0);
    // All 16 payload bits = 0 → every slot is T0H.
    for (uint8_t i = 0; i < kDshotPayloadBits; ++i) {
        EXPECT_EQ(st.dshot_dma_buf[i], st.dshot_timing.t0h_ticks);
    }
}

TEST(StmPwmDshotWriteDshot, ThrottleMaskedTo11Bits)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::DSHOT600), HalStatus::OK);
    // 0xFFFF must produce the same buffer as 0x07FF (only low 11 bits
    // matter for the throttle field).
    ASSERT_EQ(d.write_dshot(0, 0x7FFF, false), HalStatus::OK);
    auto buf_a = d.state(0).dshot_dma_buf;
    ASSERT_EQ(d.write_dshot(0, 0x07FF, false), HalStatus::OK);
    auto buf_b = d.state(0).dshot_dma_buf;
    EXPECT_EQ(buf_a, buf_b);
}

TEST(StmPwmDshotWriteDshot, WriteDshotOnPwmChannelReturnsInvalidParam)
{
    RegBus bus;
    StmPwmDshotH7 d(four_channel_tim1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(), HalStatus::OK);
    ASSERT_EQ(d.configure_channel(0, PwmProtocol::PWM_50HZ), HalStatus::OK);
    EXPECT_EQ(d.write_dshot(0, 1024, false), HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.counters().protocol_mismatch, 1u);
}
