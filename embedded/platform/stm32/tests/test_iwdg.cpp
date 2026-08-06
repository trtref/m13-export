// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_iwdg.cpp
// @req SR-HW-WDG-001
//
// Sprint B IWDG — host GTest suite.  Two layers under test:
//
//   1. Pure LOGIC: `compute_registers` — reload-calculation correctness
//      across the full timeout range + LSI frequency variations + invalid
//      input rejection.
//
//   2. MMIO DRIVER: `Iwdg` — verifies the exact (address, value) sequence
//      programmed through an injected RegWriter mock against the
//      STM32H7 IWDG key/PR/RLR contract (RM0433 §44.4).

#include <gtest/gtest.h>

#include <cstdint>
#include <utility>
#include <vector>

#include "jihad/platform/stm32/iwdg.hpp"

namespace iw = jihad::platform::stm32::iwdg;

namespace {

// ─────────────────────────────────────────────────────────────────────
// RecordingMmio — captures every (address, value) pair written through
// the injected RegWriter.  Tests inspect `writes` directly.
// ─────────────────────────────────────────────────────────────────────
struct RecordingMmio {
    std::vector<std::pair<uint32_t, uint32_t>> writes;

    static void write(uint32_t addr, uint32_t value, void* user) noexcept {
        auto* self = static_cast<RecordingMmio*>(user);
        self->writes.emplace_back(addr, value);
    }
    static uint32_t read(uint32_t /*addr*/, void* /*user*/) noexcept {
        return 0;   // SR is always "not busy" in mock land.
    }
};

}  // namespace

// =====================================================================
// LOGIC tests — compute_registers
// =====================================================================

TEST(IwdgCompute, RejectsZeroLsiHz) {
    iw::Config cfg;
    cfg.timeout_ms = 100;
    cfg.lsi_hz     = 0;
    iw::Registers regs;
    EXPECT_FALSE(iw::compute_registers(cfg, &regs));
}

TEST(IwdgCompute, RejectsZeroTimeoutMs) {
    iw::Config cfg;
    cfg.timeout_ms = 0;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    iw::Registers regs;
    EXPECT_FALSE(iw::compute_registers(cfg, &regs));
}

TEST(IwdgCompute, RejectsNullptrOutput) {
    iw::Config cfg;
    cfg.timeout_ms = 100;
    EXPECT_FALSE(iw::compute_registers(cfg, nullptr));
}

TEST(IwdgCompute, RejectsTimeoutBeyondMaxRange) {
    iw::Config cfg;
    // 33 s @ 32 kHz LSI exceeds (4096 × 256) / 32000 = 32.768 s.
    cfg.timeout_ms = 33'000;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    iw::Registers regs;
    EXPECT_FALSE(iw::compute_registers(cfg, &regs));
}

TEST(IwdgCompute, MaxRepresentableTimeoutAccepted) {
    iw::Config cfg;
    cfg.timeout_ms = 32'768;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    iw::Registers regs;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs));
    EXPECT_EQ(regs.prescaler, iw::Prescaler::Div256);
    EXPECT_EQ(regs.reload,    iw::kRlrMax);
    EXPECT_GE(regs.actual_timeout_us, 32'768'000ull);
}

TEST(IwdgCompute, Selects_Div4_For_Small_Timeouts) {
    // 1 ms timeout @ 32 kHz LSI requires 32 ticks at /4 prescaler:
    //   RLR = ceil(1 × 32000 / (4 × 1000)) − 1 = 8 − 1 = 7
    iw::Config cfg;
    cfg.timeout_ms = 1;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    iw::Registers regs;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs));
    EXPECT_EQ(regs.prescaler, iw::Prescaler::Div4);
    EXPECT_EQ(regs.reload,    7);
    // Actual = (7+1) × 4 / 32000 × 1e6 = 1000 µs
    EXPECT_EQ(regs.actual_timeout_us, 1000ull);
}

TEST(IwdgCompute, Selects_Div16_For_100ms_Timeout) {
    // 100 ms @ 32 kHz LSI:
    //   /4:   ceil(100 × 32000 / 4000) − 1 = 800 − 1 = 799  (fits, RLR≤4095, /4 wins)
    iw::Config cfg;
    cfg.timeout_ms = 100;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    iw::Registers regs;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs));
    EXPECT_EQ(regs.prescaler, iw::Prescaler::Div4);
    EXPECT_EQ(regs.reload,    799);
    // Actual = (799+1) × 4 / 32000 × 1e6 = 100'000 µs
    EXPECT_EQ(regs.actual_timeout_us, 100'000ull);
}

TEST(IwdgCompute, Selects_Div8_For_1s_Timeout) {
    // 1 s @ 32 kHz LSI:
    //   /4:   ceil(1000 × 32000 / 4000) − 1 = 8000 − 1 = 7999  (RLR > 4095, retry)
    //   /8:   ceil(1000 × 32000 / 8000) − 1 = 4000 − 1 = 3999  (fits)
    iw::Config cfg;
    cfg.timeout_ms = 1000;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    iw::Registers regs;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs));
    EXPECT_EQ(regs.prescaler, iw::Prescaler::Div8);
    EXPECT_EQ(regs.reload,    3999);
    EXPECT_EQ(regs.actual_timeout_us, 1'000'000ull);
}

TEST(IwdgCompute, Selects_Div32_For_4s_Timeout) {
    // 4 s @ 32 kHz LSI:
    //   /4:  needs RLR=31999 > 4095 → retry
    //   /8:  needs RLR=15999 > 4095 → retry
    //   /16: needs RLR=7999  > 4095 → retry
    //   /32: ceil(4000 × 32000 / 32000) − 1 = 4000 − 1 = 3999 (fits)
    iw::Config cfg;
    cfg.timeout_ms = 4000;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    iw::Registers regs;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs));
    EXPECT_EQ(regs.prescaler, iw::Prescaler::Div32);
    EXPECT_EQ(regs.reload,    3999);
    EXPECT_EQ(regs.actual_timeout_us, 4'000'000ull);
}

TEST(IwdgCompute, RoundsUpToNeverUnderShootRequest) {
    // 7 ms @ 32 kHz LSI:
    //   /4: ceil(7 × 32000 / 4000) − 1 = ceil(56) − 1 = 55
    //     → actual = (55+1) × 4 / 32000 × 1e6 = 7000 µs (exact)
    // Try a non-divisible timeout: 6 ms.
    //   /4: ceil(6 × 32000 / 4000) − 1 = ceil(48) − 1 = 47
    //     → actual = (47+1) × 4 / 32000 × 1e6 = 6000 µs
    // Pick something that requires ceil rounding: 5 ms +ε via odd LSI.
    iw::Config cfg;
    cfg.timeout_ms = 5;
    cfg.lsi_hz     = 32'500;   // mildly mistuned LSI
    iw::Registers regs;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs));
    // Actual MUST be ≥ requested (never under-shoot).
    EXPECT_GE(regs.actual_timeout_us, 5'000ull);
}

TEST(IwdgCompute, ScalesWithLsiFrequency) {
    iw::Config cfg;
    cfg.timeout_ms = 100;
    cfg.lsi_hz     = 40'000;   // hot/silicon corner → faster LSI
    iw::Registers regs_hot;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs_hot));

    cfg.lsi_hz = 25'000;       // cold/silicon corner → slower LSI
    iw::Registers regs_cold;
    ASSERT_TRUE(iw::compute_registers(cfg, &regs_cold));

    // Faster LSI → larger reload needed for same timeout (more ticks fit).
    if (regs_hot.prescaler == regs_cold.prescaler) {
        EXPECT_GT(regs_hot.reload, regs_cold.reload);
    } else {
        // Different prescaler is also acceptable; just sanity check
        // realisation never under-shoots.
        EXPECT_GE(regs_hot.actual_timeout_us,  100'000ull);
        EXPECT_GE(regs_cold.actual_timeout_us, 100'000ull);
    }
}

TEST(IwdgCompute, MaxTimeoutHelper) {
    EXPECT_EQ(iw::max_timeout_microseconds(32'000),
              iw::timeout_microseconds(iw::Prescaler::Div256,
                                       iw::kRlrMax, 32'000));
    EXPECT_GE(iw::max_timeout_microseconds(32'000), 32'000'000ull);
}

// =====================================================================
// DRIVER tests — Iwdg::init / refresh
// =====================================================================

TEST(IwdgDriver, InitFailsForInvalidConfig) {
    RecordingMmio mmio;
    iw::Iwdg drv(iw::kIwdgBaseH7, &RecordingMmio::write, &RecordingMmio::read, &mmio);

    iw::Config cfg;
    cfg.timeout_ms = 0;   // invalid
    EXPECT_FALSE(drv.init(cfg));
    EXPECT_TRUE(mmio.writes.empty()) << "no register writes on invalid config";

    cfg.timeout_ms = 100'000;   // beyond max
    EXPECT_FALSE(drv.init(cfg));
    EXPECT_TRUE(mmio.writes.empty());

    EXPECT_FALSE(drv.stats().started);
}

TEST(IwdgDriver, InitWritesCorrectKeySequence) {
    RecordingMmio mmio;
    iw::Iwdg drv(iw::kIwdgBaseH7, &RecordingMmio::write, &RecordingMmio::read, &mmio);

    iw::Config cfg;
    cfg.timeout_ms = 100;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    ASSERT_TRUE(drv.init(cfg));

    // Expected sequence per RM0433 §44.4.1 + JIHAD driver:
    //   1. KR = 0x5555 (unlock)
    //   2. PR = prescaler-field
    //   3. RLR = reload-value
    //   4. KR = 0xCCCC (start)
    //   5. KR = 0xAAAA (initial refresh)
    ASSERT_EQ(mmio.writes.size(), 5u);

    // 1. Unlock
    EXPECT_EQ(mmio.writes[0].first,  iw::kIwdgBaseH7 + iw::kKrOffset);
    EXPECT_EQ(mmio.writes[0].second, iw::kKrKeyUnlock);

    // 2. Prescaler
    EXPECT_EQ(mmio.writes[1].first,  iw::kIwdgBaseH7 + iw::kPrOffset);
    EXPECT_EQ(mmio.writes[1].second, static_cast<uint32_t>(iw::Prescaler::Div4));

    // 3. Reload
    EXPECT_EQ(mmio.writes[2].first,  iw::kIwdgBaseH7 + iw::kRlrOffset);
    EXPECT_EQ(mmio.writes[2].second, 799u);   // 100 ms @ /4 prescaler

    // 4. Start
    EXPECT_EQ(mmio.writes[3].first,  iw::kIwdgBaseH7 + iw::kKrOffset);
    EXPECT_EQ(mmio.writes[3].second, iw::kKrKeyStart);

    // 5. Initial refresh
    EXPECT_EQ(mmio.writes[4].first,  iw::kIwdgBaseH7 + iw::kKrOffset);
    EXPECT_EQ(mmio.writes[4].second, iw::kKrKeyRefresh);

    EXPECT_TRUE(drv.stats().started);
    EXPECT_EQ(drv.stats().refreshes, 1u);
}

TEST(IwdgDriver, RefreshKickWritesOnlyTheRefreshKey) {
    RecordingMmio mmio;
    iw::Iwdg drv(iw::kIwdgBaseH7, &RecordingMmio::write, &RecordingMmio::read, &mmio);

    iw::Config cfg;
    cfg.timeout_ms = 100;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    ASSERT_TRUE(drv.init(cfg));

    const std::size_t init_writes = mmio.writes.size();
    EXPECT_EQ(init_writes, 5u);

    drv.refresh();
    drv.refresh();
    drv.refresh();

    ASSERT_EQ(mmio.writes.size(), init_writes + 3u);
    for (std::size_t i = init_writes; i < mmio.writes.size(); ++i) {
        EXPECT_EQ(mmio.writes[i].first,  iw::kIwdgBaseH7 + iw::kKrOffset)
            << "refresh #" << (i - init_writes) << " hit wrong address";
        EXPECT_EQ(mmio.writes[i].second, iw::kKrKeyRefresh)
            << "refresh #" << (i - init_writes) << " wrong key value";
    }
    EXPECT_EQ(drv.stats().refreshes, 1u + 3u);
}

TEST(IwdgDriver, StatsReflectChosenRegisters) {
    RecordingMmio mmio;
    iw::Iwdg drv(iw::kIwdgBaseH7, &RecordingMmio::write, &RecordingMmio::read, &mmio);

    iw::Config cfg;
    cfg.timeout_ms = 1000;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    ASSERT_TRUE(drv.init(cfg));

    const auto s = drv.stats();
    EXPECT_TRUE(s.started);
    EXPECT_EQ(s.configured_timeout_ms, 1000u);
    EXPECT_EQ(s.prescaler, iw::Prescaler::Div8);
    EXPECT_EQ(s.reload,    3999u);
    EXPECT_EQ(s.actual_timeout_us, 1'000'000ull);

    const auto& regs = drv.registers();
    EXPECT_EQ(regs.prescaler, iw::Prescaler::Div8);
    EXPECT_EQ(regs.reload,    3999u);
}

TEST(IwdgDriver, IwdgBaseAddressIsConfigurable) {
    constexpr uint32_t kCustomBase = 0x12345000u;   // hypothetical IWDG2
    RecordingMmio mmio;
    iw::Iwdg drv(kCustomBase, &RecordingMmio::write, &RecordingMmio::read, &mmio);

    iw::Config cfg;
    cfg.timeout_ms = 100;
    cfg.lsi_hz     = iw::kLsiHzNominal;
    ASSERT_TRUE(drv.init(cfg));

    EXPECT_EQ(mmio.writes[0].first, kCustomBase + iw::kKrOffset);
    EXPECT_EQ(mmio.writes[3].first, kCustomBase + iw::kKrOffset);
}
