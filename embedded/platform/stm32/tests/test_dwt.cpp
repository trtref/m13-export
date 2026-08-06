// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_dwt.cpp
// @req SR-RT-WCET-DWT-001
//
// Sprint A.4 DWT — host GTest suite.  Two layers under test:
//
//   1. Pure LOGIC: cycle ↔ µs/ns conversion, CycleSpan wraparound math.
//   2. MMIO DRIVER: Dwt::enable() / disable() / cycles() / reset_cycles()
//      — verifies the exact (address, value) sequence programmed
//      through an injected mock against the ARMv7-M DWT contract
//      (DEMCR.TRCENA → DWT_LAR=0xC5ACCE55 → DWT_CYCCNT=0 → DWT_CTRL.CYCCNTENA).

#include <gtest/gtest.h>

#include <cstdint>
#include <unordered_map>
#include <utility>
#include <vector>

#include "jihad/platform/stm32/dwt.hpp"

namespace dwt = jihad::platform::stm32::dwt;

namespace {

// ─────────────────────────────────────────────────────────────────────
// RegisterBank — a smart mock that backs read-modify-write semantics.
// Records every write in `writes` (for ordering assertions) and serves
// reads from the in-memory map (for RMW correctness).
// ─────────────────────────────────────────────────────────────────────
struct RegisterBank {
    std::vector<std::pair<uint32_t, uint32_t>> writes;
    std::unordered_map<uint32_t, uint32_t>     regs;

    static void write(uint32_t addr, uint32_t value, void* user) noexcept {
        auto* self = static_cast<RegisterBank*>(user);
        self->writes.emplace_back(addr, value);
        self->regs[addr] = value;
    }
    static uint32_t read(uint32_t addr, void* user) noexcept {
        auto* self = static_cast<RegisterBank*>(user);
        auto it = self->regs.find(addr);
        return (it == self->regs.end()) ? 0u : it->second;
    }
};

}  // namespace

// =====================================================================
// LOGIC tests — compute_us_from_cycles / compute_cycles_from_us
// =====================================================================

TEST(DwtCompute, UsFromCyclesZeroCpuHzReturnsZero) {
    EXPECT_EQ(dwt::compute_us_from_cycles(1'000'000u, 0u), 0u);
}

TEST(DwtCompute, UsFromCyclesAt480MHz) {
    // 480 cycles @ 480 MHz = 1 µs.
    EXPECT_EQ(dwt::compute_us_from_cycles(480u,         480'000'000u),  1u);
    EXPECT_EQ(dwt::compute_us_from_cycles(480'000u,     480'000'000u),  1'000u);
    EXPECT_EQ(dwt::compute_us_from_cycles(480'000'000u, 480'000'000u),  1'000'000u);
}

TEST(DwtCompute, UsFromCyclesAt216MHz_ImxRT) {
    // 216 cycles @ 216 MHz (i.MX RT1170 host clock) = 1 µs.
    EXPECT_EQ(dwt::compute_us_from_cycles(216u,         216'000'000u),  1u);
    EXPECT_EQ(dwt::compute_us_from_cycles(216'000u,     216'000'000u),  1'000u);
}

TEST(DwtCompute, UsFromCyclesNoOverflowOnMaxInput) {
    // 2^32 − 1 cycles @ 480 MHz ≈ 8.95 s.  Must NOT overflow the
    // 32-bit operand × 10^6 multiplication.  Expected: 8'947'848 µs.
    const uint64_t got = dwt::compute_us_from_cycles(0xFFFFFFFFu, 480'000'000u);
    EXPECT_GE(got, 8'947'000u);   // ≈ 8.947 s lower bound
    EXPECT_LE(got, 8'948'000u);   // upper bound
}

TEST(DwtCompute, NsFromCyclesAt480MHz_FineGrainResolution) {
    // 1 cycle @ 480 MHz = 2.083... ns → truncates to 2.
    EXPECT_EQ(dwt::compute_ns_from_cycles(1u,   480'000'000u), 2u);
    // 480 cycles = 1000 ns = 1 µs.
    EXPECT_EQ(dwt::compute_ns_from_cycles(480u, 480'000'000u), 1'000u);
}

TEST(DwtCompute, NsFromCyclesZeroCpuHzReturnsZero) {
    EXPECT_EQ(dwt::compute_ns_from_cycles(123'456u, 0u), 0u);
}

TEST(DwtCompute, CyclesFromUsRoundTrip) {
    constexpr uint32_t kCpuHz = 480'000'000u;
    EXPECT_EQ(dwt::compute_cycles_from_us(1u,     kCpuHz), 480u);
    EXPECT_EQ(dwt::compute_cycles_from_us(1'000u, kCpuHz), 480'000u);
    EXPECT_EQ(dwt::compute_cycles_from_us(10'000u, kCpuHz), 4'800'000u);
}

TEST(DwtCompute, CyclesFromUsSaturatesOnOverflow) {
    // 1 hour @ 480 MHz = 1.728e12 cycles — way past 2^32 (4.29e9).
    EXPECT_EQ(dwt::compute_cycles_from_us(3'600'000'000ull, 480'000'000u),
              0xFFFFFFFFu);
}

TEST(DwtCompute, CyclesFromUsZeroInputsReturnZero) {
    EXPECT_EQ(dwt::compute_cycles_from_us(0u,     480'000'000u), 0u);
    EXPECT_EQ(dwt::compute_cycles_from_us(1'000u, 0u),           0u);
}

// =====================================================================
// LOGIC tests — CycleSpan wraparound math
// =====================================================================

TEST(CycleSpan, ForwardDeltaNoWrap) {
    dwt::CycleSpan span{100u, 500u};
    EXPECT_EQ(span.delta_cycles(),  400u);
    EXPECT_FALSE(span.wrapped_once());
    EXPECT_EQ(span.delta_us(480'000'000u), 0u);   // 400 / 480e6 * 1e6 ≈ 0.83 µs → truncates to 0
    EXPECT_EQ(span.delta_ns(480'000'000u), 833u); // 400 × 1e9 / 480e6 = 833.33 ns
}

TEST(CycleSpan, WrappedDeltaUsesUnsignedArithmetic) {
    // Counter wrapped: end < begin in integer sense.  Unsigned subtraction
    // gives the correct positive delta.
    dwt::CycleSpan span{0xFFFFFFF0u, 0x00000010u};
    // delta = 0x10 - 0xFFFFFFF0 = (mod 2^32) 0x20 = 32
    EXPECT_EQ(span.delta_cycles(), 32u);
    EXPECT_TRUE(span.wrapped_once());
}

TEST(CycleSpan, ZeroSpan) {
    dwt::CycleSpan span{12345u, 12345u};
    EXPECT_EQ(span.delta_cycles(), 0u);
    EXPECT_FALSE(span.wrapped_once());
}

TEST(CycleSpan, FullPeriodWrapPattern) {
    // End == begin after a full 2^32 cycle wrap.  delta == 0 (we cannot
    // distinguish "zero motion" from "one full wrap"; documented in
    // header — callers MUST poll often enough).
    dwt::CycleSpan span{1000u, 1000u};
    EXPECT_EQ(span.delta_cycles(), 0u);
}

TEST(CycleSpan, DeltaUsConsistentWithStandalone) {
    dwt::CycleSpan span{0u, 480'000u};
    EXPECT_EQ(span.delta_us(480'000'000u),
              dwt::compute_us_from_cycles(480'000u, 480'000'000u));
}

// =====================================================================
// DRIVER tests — enable() / disable() / cycles() / reset_cycles()
// =====================================================================

TEST(DwtDriver, EnableFailsWhenCpuHzZero) {
    RegisterBank bank;
    dwt::Dwt drv(/*cpu_hz=*/0u,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);
    EXPECT_FALSE(drv.enable());
    EXPECT_FALSE(drv.is_enabled());
    EXPECT_TRUE(bank.writes.empty());
    EXPECT_EQ(drv.stats().enables, 0u);
}

TEST(DwtDriver, EnableWritesCorrectSequence) {
    RegisterBank bank;
    // Pre-populate DEMCR and CTRL with bits the driver MUST preserve
    // (e.g. MON_EN on DEMCR, comparator config on CTRL).
    bank.regs[dwt::kDemcrAddr]                   = 0x00010000u;  // MON_EN
    bank.regs[dwt::kDwtBase + dwt::kCtrlOffset]  = 0x40000000u;  // pre-existing comparator config

    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);
    ASSERT_TRUE(drv.enable());

    // Expected sequence per ARMv7-M ARM §C1.10:
    //   1. DEMCR  |= TRCENA              (preserve other DEMCR bits)
    //   2. DWT_LAR := 0xC5ACCE55
    //   3. DWT_CYCCNT := 0
    //   4. DWT_CTRL |= CYCCNTENA         (preserve other CTRL bits)
    ASSERT_EQ(bank.writes.size(), 4u);

    // 1. DEMCR write preserves MON_EN and sets TRCENA.
    EXPECT_EQ(bank.writes[0].first,  dwt::kDemcrAddr);
    EXPECT_EQ(bank.writes[0].second, 0x00010000u | dwt::kDemcrTrcena);

    // 2. LAR magic.
    EXPECT_EQ(bank.writes[1].first,  dwt::kDwtBase + dwt::kLarOffset);
    EXPECT_EQ(bank.writes[1].second, dwt::kLarAccessMagic);

    // 3. CYCCNT zero.
    EXPECT_EQ(bank.writes[2].first,  dwt::kDwtBase + dwt::kCyccntOffset);
    EXPECT_EQ(bank.writes[2].second, 0u);

    // 4. CTRL preserves comparator config and sets CYCCNTENA.
    EXPECT_EQ(bank.writes[3].first,  dwt::kDwtBase + dwt::kCtrlOffset);
    EXPECT_EQ(bank.writes[3].second, 0x40000000u | dwt::kCtrlCyccntena);

    EXPECT_TRUE(drv.is_enabled());
    EXPECT_EQ(drv.stats().enables,  1u);
    EXPECT_EQ(drv.stats().disables, 0u);
}

TEST(DwtDriver, EnableIsIdempotent) {
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    ASSERT_TRUE(drv.enable());
    ASSERT_TRUE(drv.enable());
    ASSERT_TRUE(drv.enable());
    EXPECT_EQ(drv.stats().enables, 3u);
    EXPECT_TRUE(drv.is_enabled());
}

TEST(DwtDriver, DisableClearsCyccntenaOnly) {
    RegisterBank bank;
    bank.regs[dwt::kDwtBase + dwt::kCtrlOffset] = dwt::kCtrlCyccntena | 0x40000000u;
    bank.regs[dwt::kDemcrAddr]                  = dwt::kDemcrTrcena;

    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    drv.disable();
    ASSERT_EQ(bank.writes.size(), 1u);
    EXPECT_EQ(bank.writes[0].first,  dwt::kDwtBase + dwt::kCtrlOffset);
    EXPECT_EQ(bank.writes[0].second, 0x40000000u);   // CYCCNTENA cleared, comparator preserved

    // DEMCR NOT touched — other trace consumers may still need TRCENA.
    EXPECT_EQ(bank.regs[dwt::kDemcrAddr], dwt::kDemcrTrcena);
    EXPECT_FALSE(drv.is_enabled());
    EXPECT_EQ(drv.stats().disables, 1u);
}

TEST(DwtDriver, CyclesReturnsCyccntValue) {
    RegisterBank bank;
    bank.regs[dwt::kDwtBase + dwt::kCyccntOffset] = 12'345'678u;

    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);
    EXPECT_EQ(drv.cycles(), 12'345'678u);
    EXPECT_EQ(drv.stats().reads, 1u);

    // Simulate counter advancing.
    bank.regs[dwt::kDwtBase + dwt::kCyccntOffset] = 12'346'000u;
    EXPECT_EQ(drv.cycles(), 12'346'000u);
    EXPECT_EQ(drv.stats().reads, 2u);
}

TEST(DwtDriver, ResetCyclesZeroesCyccnt) {
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    drv.reset_cycles();
    ASSERT_EQ(bank.writes.size(), 1u);
    EXPECT_EQ(bank.writes[0].first,  dwt::kDwtBase + dwt::kCyccntOffset);
    EXPECT_EQ(bank.writes[0].second, 0u);
    EXPECT_EQ(drv.stats().resets, 1u);
}

TEST(DwtDriver, SetCpuHzUpdatesStats) {
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);
    EXPECT_EQ(drv.cpu_hz(),       dwt::kCpuHzH743Nominal);
    EXPECT_EQ(drv.stats().cpu_hz, dwt::kCpuHzH743Nominal);

    drv.set_cpu_hz(240'000'000u);
    EXPECT_EQ(drv.cpu_hz(),       240'000'000u);
    EXPECT_EQ(drv.stats().cpu_hz, 240'000'000u);
}

TEST(DwtDriver, CustomDwtBaseAndDemcrAddrUsed) {
    constexpr uint32_t kCustomDwt   = 0x12340000u;
    constexpr uint32_t kCustomDemcr = 0x56780000u;
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 kCustomDwt, kCustomDemcr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    ASSERT_TRUE(drv.enable());
    EXPECT_EQ(bank.writes[0].first, kCustomDemcr);                       // DEMCR
    EXPECT_EQ(bank.writes[1].first, kCustomDwt + dwt::kLarOffset);       // LAR
    EXPECT_EQ(bank.writes[2].first, kCustomDwt + dwt::kCyccntOffset);    // CYCCNT
    EXPECT_EQ(bank.writes[3].first, kCustomDwt + dwt::kCtrlOffset);      // CTRL
}

TEST(DwtDriver, StatsZeroBeforeEnable) {
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    const auto s = drv.stats();
    EXPECT_EQ(s.enables,  0u);
    EXPECT_EQ(s.disables, 0u);
    EXPECT_EQ(s.resets,   0u);
    EXPECT_EQ(s.reads,    0u);
    EXPECT_EQ(s.cpu_hz,   dwt::kCpuHzH743Nominal);
    EXPECT_FALSE(s.enabled);
}

TEST(DwtDriver, EnableDisableLifecycleCounters) {
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    ASSERT_TRUE(drv.enable());
    drv.disable();
    ASSERT_TRUE(drv.enable());
    drv.disable();

    EXPECT_EQ(drv.stats().enables,  2u);
    EXPECT_EQ(drv.stats().disables, 2u);
    EXPECT_FALSE(drv.is_enabled());
}

TEST(DwtDriver, ReadCountTracksEveryCyclesCall) {
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    for (int i = 0; i < 100; ++i) {
        bank.regs[dwt::kDwtBase + dwt::kCyccntOffset] = static_cast<uint32_t>(i * 1000);
        EXPECT_EQ(drv.cycles(), static_cast<uint32_t>(i * 1000));
    }
    EXPECT_EQ(drv.stats().reads, 100u);
}

TEST(DwtDriver, EndToEndCycleMeasurementUsingSpan) {
    // Simulate a 1 ms measurement window @ 480 MHz: 480'000 cycles.
    RegisterBank bank;
    dwt::Dwt drv(dwt::kCpuHzH743Nominal,
                 dwt::kDwtBase, dwt::kDemcrAddr,
                 &RegisterBank::write, &RegisterBank::read, &bank);

    bank.regs[dwt::kDwtBase + dwt::kCyccntOffset] = 1'000'000u;
    const uint32_t t0 = drv.cycles();

    // Advance counter externally.
    bank.regs[dwt::kDwtBase + dwt::kCyccntOffset] = 1'480'000u;
    const uint32_t t1 = drv.cycles();

    const dwt::CycleSpan span{t0, t1};
    EXPECT_EQ(span.delta_cycles(),                       480'000u);
    EXPECT_EQ(span.delta_us(drv.cpu_hz()),               1'000u);
    EXPECT_EQ(span.delta_ns(drv.cpu_hz()),               1'000'000u);
}
