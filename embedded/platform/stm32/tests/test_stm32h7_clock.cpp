// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_stm32h7_clock.cpp
// @req SR-BRD-005, SR-BRD-013
//
// Host GTest suite for the STM32H7 clock-tree configurator. Two layers:
//
//   1. Pure LOGIC: `compute_registers` — verifies the RCC/PWR/FLASH
//      register encodings for the real pixhawk-6x (HSE 16 MHz, N=60) and
//      micoair-h743 (HSE 8 MHz, N=120) configs against hand-computed
//      RM0433 values, plus malformed-config rejection (Rule #13).
//
//   2. MMIO DRIVER: `ClockTree::configure` — drives the sequence through a
//      mock that simulates the silicon reaching each ready state, and
//      asserts (a) the values written, (b) the ordering invariants (FLASH
//      latency BEFORE the SYSCLK switch; PLL programmed BEFORE PLL1ON),
//      and (c) fail-loud timeouts when a ready bit never asserts (Rule
//      #13 + Rule #26 bounded polls).

#include <gtest/gtest.h>

#include <cstdint>
#include <map>
#include <utility>
#include <vector>

#include "jihad/platform/stm32/clock.hpp"

namespace ck = jihad::platform::stm32::clock;

namespace {

// ─────────────────────────────────────────────────────────────────────
// Real board configs (mirrors the constants in the board clock_init.cpp).
// ─────────────────────────────────────────────────────────────────────
ck::ClockConfig pixhawk_config() {
    ck::ClockConfig c;
    c.hse_hz           = 16'000'000u;
    c.pll_m            = 1;
    c.pll_n            = 60;     // VCO = 16/1*60 = 960 MHz
    c.pll_p            = 2;      // SYSCLK = 480 MHz
    c.pll_q            = 4;      // 240 MHz
    c.pll_r            = 8;      // 120 MHz
    c.pll_input_range  = ck::PllInputRange::Range8to16;  // 16 MHz PLL input
    c.pll_vco          = ck::PllVco::Wide;
    c.ahb_div          = ck::AhbDiv::Div2;
    c.apb1_div         = ck::ApbDiv::Div2;
    c.apb2_div         = ck::ApbDiv::Div2;
    c.apb3_div         = ck::ApbDiv::Div2;
    c.apb4_div         = ck::ApbDiv::Div2;
    c.voltage_scale    = ck::VoltageScale::Scale0;
    c.overdrive        = true;
    c.flash_latency_ws = 4;
    c.flash_wrhighfreq = 2;
    return c;
}

ck::ClockConfig micoair_config() {
    ck::ClockConfig c = pixhawk_config();
    c.hse_hz          = 8'000'000u;
    c.pll_n           = 120;                         // VCO = 8/1*120 = 960 MHz
    c.pll_input_range = ck::PllInputRange::Range4to8;  // 8 MHz PLL input
    return c;
}

// ─────────────────────────────────────────────────────────────────────
// SimMmio — a register file that simulates the H7 RCC/PWR/FLASH reaching
// each ready state, so configure()'s bounded polls terminate. Records the
// raw (addr, value) write log for ordering assertions.
//
// `suppress_*` flags let timeout tests starve a specific ready bit.
// ─────────────────────────────────────────────────────────────────────
struct SimMmio {
    std::map<std::uint32_t, std::uint32_t> reg;
    std::vector<std::pair<std::uint32_t, std::uint32_t>> writes;

    bool suppress_vosrdy   = false;
    bool suppress_actvos   = false;
    bool suppress_hserdy   = false;
    bool suppress_pll1rdy  = false;
    bool suppress_sws      = false;

    void on_write(std::uint32_t addr, std::uint32_t value) {
        writes.emplace_back(addr, value);
        reg[addr] = value;

        // Simulate the silicon reacting to the write.
        if (addr == ck::kPwrD3crAddr && !suppress_vosrdy) {
            reg[addr] |= ck::kD3crVosRdy;
        }
        if (addr == ck::kSyscfgPwrcrAddr && (value & ck::kPwrcrOden) &&
            !suppress_actvos) {
            reg[ck::kPwrCsr1Addr] |= ck::kCsr1ActVosRdy;
        }
        if (addr == ck::kRccCrAddr) {
            if ((value & ck::kCrHseOn) && !suppress_hserdy) {
                reg[addr] |= ck::kCrHseRdy;
            }
            if ((value & ck::kCrPll1On) && !suppress_pll1rdy) {
                reg[addr] |= ck::kCrPll1Rdy;
            }
        }
        if (addr == ck::kRccCfgrAddr && !suppress_sws) {
            const std::uint32_t sw = (value & ck::kCfgrSwMask);
            reg[addr] = (value & ~ck::kCfgrSwsMask) | (sw << 3);
        }
    }

    std::uint32_t on_read(std::uint32_t addr) {
        auto it = reg.find(addr);
        return it == reg.end() ? 0u : it->second;
    }

    static void write(std::uint32_t addr, std::uint32_t value, void* user) noexcept {
        static_cast<SimMmio*>(user)->on_write(addr, value);
    }
    static std::uint32_t read(std::uint32_t addr, void* user) noexcept {
        return static_cast<SimMmio*>(user)->on_read(addr);
    }

    // Index of the first write to `addr` in the write log, or -1.
    int first_write_index(std::uint32_t addr) const {
        for (std::size_t i = 0; i < writes.size(); ++i) {
            if (writes[i].first == addr) {
                return static_cast<int>(i);
            }
        }
        return -1;
    }

    // Index of the first write to RCC_CR whose value sets `bit`.
    int first_cr_write_with_bit(std::uint32_t bit) const {
        for (std::size_t i = 0; i < writes.size(); ++i) {
            if (writes[i].first == ck::kRccCrAddr && (writes[i].second & bit)) {
                return static_cast<int>(i);
            }
        }
        return -1;
    }
};

}  // namespace

// =====================================================================
// LOGIC — compute_registers
// =====================================================================

TEST(ClockCompute, PixhawkEncodings) {
    ck::ClockRegisters r;
    ASSERT_TRUE(ck::compute_registers(pixhawk_config(), &r));

    // PLLCKSELR: PLLSRC=HSE(0b10) | DIVM1(1)<<4.
    EXPECT_EQ(r.pllckselr, 0x00000012u);
    // PLLCFGR: RGE(Range8to16=3)<<2 | VCOSEL(Wide=0) | DIVP/Q/R1EN.
    EXPECT_EQ(r.pllcfgr, 0x0007000Cu);
    // PLL1DIVR: N1=59 | P1=1<<9 | Q1=3<<16 | R1=7<<24.
    EXPECT_EQ(r.pll1divr, 0x0703023Bu);
    // D1CFGR: HPRE=/2(0x8) | D1PPRE=/2(0x4)<<4.
    EXPECT_EQ(r.d1cfgr, 0x00000048u);
    // D2CFGR: D2PPRE1=/2(0x4)<<4 | D2PPRE2=/2(0x4)<<8.
    EXPECT_EQ(r.d2cfgr, 0x00000440u);
    // D3CFGR: D3PPRE=/2(0x4)<<4.
    EXPECT_EQ(r.d3cfgr, 0x00000040u);
    // FLASH_ACR: LATENCY=4 | WRHIGHFREQ=2<<4.
    EXPECT_EQ(r.flash_acr, 0x00000024u);
    // PWR_D3CR VOS = 0b11 << 14.
    EXPECT_EQ(r.d3cr_vos, 0x0000C000u);
}

TEST(ClockCompute, MicoairEncodings) {
    ck::ClockRegisters r;
    ASSERT_TRUE(ck::compute_registers(micoair_config(), &r));

    // Only N (120 → N1=119) and the input range differ from pixhawk.
    EXPECT_EQ(r.pll1divr, 0x07030277u);            // N1 = 119 = 0x77
    EXPECT_EQ(r.pllcfgr, 0x00070008u);             // RGE = Range4to8(2)<<2
    EXPECT_EQ(r.pllckselr, 0x00000012u);           // same M=1, HSE
}

TEST(ClockCompute, RejectsNullptr) {
    EXPECT_FALSE(ck::compute_registers(pixhawk_config(), nullptr));
}

TEST(ClockCompute, RejectsZeroM) {
    ck::ClockConfig c = pixhawk_config();
    c.pll_m = 0;
    ck::ClockRegisters r;
    EXPECT_FALSE(ck::compute_registers(c, &r));
}

TEST(ClockCompute, RejectsOutOfRangeN) {
    ck::ClockConfig c = pixhawk_config();
    c.pll_n = 3;   // below the 4..512 PLL multiplier range
    ck::ClockRegisters r;
    EXPECT_FALSE(ck::compute_registers(c, &r));
    c.pll_n = 513;
    EXPECT_FALSE(ck::compute_registers(c, &r));
}

TEST(ClockCompute, RejectsExcessiveFlashLatency) {
    ck::ClockConfig c = pixhawk_config();
    c.flash_latency_ws = 16;   // FLASH_ACR.LATENCY is only 4 bits (0..15)
    ck::ClockRegisters r;
    EXPECT_FALSE(ck::compute_registers(c, &r));
}

// =====================================================================
// DRIVER — ClockTree::configure
// =====================================================================

TEST(ClockTree, ConfigureSucceedsPixhawk) {
    SimMmio mmio;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    EXPECT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::Ok);

    // Key full-write registers landed with the encoded values.
    EXPECT_EQ(mmio.reg[ck::kRccPllckselrAddr], 0x00000012u);
    EXPECT_EQ(mmio.reg[ck::kRccPll1divrAddr],  0x0703023Bu);
    EXPECT_EQ(mmio.reg[ck::kFlashAcrAddr],     0x00000024u);

    // registers() mirrors the encoded values after success.
    EXPECT_EQ(clk.registers().pll1divr, 0x0703023Bu);
}

TEST(ClockTree, ConfigureSucceedsMicoair) {
    SimMmio mmio;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    EXPECT_EQ(clk.configure(micoair_config()), ck::ClockStatus::Ok);
    EXPECT_EQ(mmio.reg[ck::kRccPll1divrAddr], 0x07030277u);
}

TEST(ClockTree, FlashLatencySetBeforeSysclkSwitch) {
    SimMmio mmio;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    ASSERT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::Ok);

    const int flash_idx = mmio.first_write_index(ck::kFlashAcrAddr);
    const int cfgr_idx  = mmio.first_write_index(ck::kRccCfgrAddr);
    ASSERT_GE(flash_idx, 0);
    ASSERT_GE(cfgr_idx, 0);
    EXPECT_LT(flash_idx, cfgr_idx)
        << "FLASH wait states MUST be raised before the SYSCLK switch";
}

TEST(ClockTree, PllProgrammedBeforePll1On) {
    SimMmio mmio;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    ASSERT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::Ok);

    const int divr_idx   = mmio.first_write_index(ck::kRccPll1divrAddr);
    const int pll1on_idx = mmio.first_cr_write_with_bit(ck::kCrPll1On);
    ASSERT_GE(divr_idx, 0);
    ASSERT_GE(pll1on_idx, 0);
    EXPECT_LT(divr_idx, pll1on_idx)
        << "PLL dividers MUST be programmed before PLL1 is enabled";
}

TEST(ClockTree, BadConfigReturnsBadConfig) {
    SimMmio mmio;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    ck::ClockConfig c = pixhawk_config();
    c.pll_m = 0;
    EXPECT_EQ(clk.configure(c), ck::ClockStatus::BadConfig);
    // Nothing should have been written for a rejected config.
    EXPECT_TRUE(mmio.writes.empty());
}

TEST(ClockTree, VosTimeoutFailsLoud) {
    SimMmio mmio;
    mmio.suppress_vosrdy = true;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    EXPECT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::VosTimeout);
}

TEST(ClockTree, OverdriveTimeoutFailsLoud) {
    SimMmio mmio;
    mmio.suppress_actvos = true;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    EXPECT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::OverdriveTimeout);
}

TEST(ClockTree, HseTimeoutFailsLoud) {
    SimMmio mmio;
    mmio.suppress_hserdy = true;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    EXPECT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::HseTimeout);
}

TEST(ClockTree, Pll1TimeoutFailsLoud) {
    SimMmio mmio;
    mmio.suppress_pll1rdy = true;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    EXPECT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::Pll1Timeout);
}

TEST(ClockTree, SwsTimeoutFailsLoud) {
    SimMmio mmio;
    mmio.suppress_sws = true;
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    EXPECT_EQ(clk.configure(pixhawk_config()), ck::ClockStatus::SwsTimeout);
}

// Non-overdrive path (VOS1/400 MHz fallback — the operating point the
// flight-proven H753 reference uses) skips the ACTVOSRDY wait entirely.
TEST(ClockTree, NonOverdrivePathSkipsActvosWait) {
    SimMmio mmio;
    mmio.suppress_actvos = true;   // would trip OverdriveTimeout if waited
    ck::ClockTree clk(&SimMmio::write, &SimMmio::read, &mmio);
    ck::ClockConfig c = pixhawk_config();
    c.voltage_scale = ck::VoltageScale::Scale1;
    c.overdrive     = false;
    EXPECT_EQ(clk.configure(c), ck::ClockStatus::Ok);
    // ODEN must NOT have been written when overdrive is off.
    EXPECT_EQ(mmio.first_write_index(ck::kSyscfgPwrcrAddr), -1);
}
