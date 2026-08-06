// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_fault_dump.cpp
// @req SR-FAULT-001

#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <cstring>
#include <string>

#include "jihad/platform/stm32/fault_dump.hpp"

namespace fd = jihad::platform::stm32::fault;

// =====================================================================
// classify_fault — ARMv7-M ARM §B3.2.15 escalation rules
// =====================================================================

TEST(FaultClassify, ZeroRegistersAreUnknown) {
    EXPECT_EQ(fd::classify_fault(0u, 0u), fd::FaultType::Unknown);
}

TEST(FaultClassify, DebugEventTakesPriorityOverForced) {
    // Both DEBUGEVT + FORCED set: DEBUGEVT wins.
    EXPECT_EQ(fd::classify_fault(fd::kHfsrDebugevt | fd::kHfsrForced, fd::kCfsrMmfsrMask),
              fd::FaultType::DebugEvent);
}

TEST(FaultClassify, ForcedDecomposesMemManageBeforeBusBeforeUsage) {
    // Only MMFSR set → MemManage.
    EXPECT_EQ(fd::classify_fault(fd::kHfsrForced, fd::kMmfsrDaccviol),
              fd::FaultType::MemManage);
    // Only BFSR set → BusFault.
    EXPECT_EQ(fd::classify_fault(fd::kHfsrForced, fd::kBfsrPreciserr),
              fd::FaultType::BusFault);
    // Only UFSR set → UsageFault.
    EXPECT_EQ(fd::classify_fault(fd::kHfsrForced, fd::kUfsrDivbyzero),
              fd::FaultType::UsageFault);
}

TEST(FaultClassify, EscalationPriorityIsMmThenBfThenUf) {
    // When multiple sub-faults are concurrent the lowest exception
    // number wins (MemManage = 4, BusFault = 5, UsageFault = 6 per
    // ARMv7-M ARM §B3.2.15).
    const uint32_t cfsr_all = fd::kMmfsrDaccviol
                            | fd::kBfsrPreciserr
                            | fd::kUfsrDivbyzero;
    EXPECT_EQ(fd::classify_fault(fd::kHfsrForced, cfsr_all),
              fd::FaultType::MemManage);

    const uint32_t cfsr_bf_uf = fd::kBfsrPreciserr | fd::kUfsrDivbyzero;
    EXPECT_EQ(fd::classify_fault(fd::kHfsrForced, cfsr_bf_uf),
              fd::FaultType::BusFault);
}

TEST(FaultClassify, RawHardFaultWhenForcedZero) {
    EXPECT_EQ(fd::classify_fault(fd::kHfsrVecttbl, 0u), fd::FaultType::HardFault);
}

TEST(FaultClassify, ForcedNoSubFaultDegradesToHardFault) {
    // FORCED set but CFSR == 0 — degenerate.  Treat as a raw hardfault.
    EXPECT_EQ(fd::classify_fault(fd::kHfsrForced, 0u), fd::FaultType::HardFault);
}

// =====================================================================
// capture / validate / CRC round trip
// =====================================================================

namespace {

fd::StackedFrame make_frame() {
    fd::StackedFrame f;
    f.r0   = 0x11111111;
    f.r1   = 0x22222222;
    f.r2   = 0x33333333;
    f.r3   = 0x44444444;
    f.r12  = 0xCCCCCCCC;
    f.lr   = 0x08001234;
    f.pc   = 0x080045AB;
    f.xpsr = 0x01000000;
    return f;
}

fd::FaultStatusRegs make_status(uint32_t hfsr, uint32_t cfsr,
                                uint32_t mmfar = 0, uint32_t bfar = 0) {
    fd::FaultStatusRegs s;
    s.hfsr  = hfsr;
    s.cfsr  = cfsr;
    s.mmfar = mmfar;
    s.bfar  = bfar;
    return s;
}

}  // namespace

TEST(FaultCapture, FillsHeaderAndComputesCrc) {
    fd::CrashDump d;
    fd::capture(d,
                make_frame(),
                make_status(fd::kHfsrForced, fd::kMmfsrDaccviol, 0xDEADBEEF, 0),
                /*msp=*/0x24080000, /*psp=*/0x24070000,
                /*ts_us=*/0x0000000123456789ull,
                /*build_sha=*/0xABCDEF01,
                /*irq=*/3);

    EXPECT_EQ(d.magic,        fd::kCrashDumpMagic);
    EXPECT_EQ(d.version,      fd::kCrashDumpVersion);
    EXPECT_EQ(d.build_sha,    0xABCDEF01u);
    EXPECT_EQ(d.timestamp_us, 0x0000000123456789ull);
    EXPECT_EQ(d.fault_type,   fd::FaultType::MemManage);
    EXPECT_EQ(d.exception_irq, 3u);
    EXPECT_EQ(d.msp,          0x24080000u);
    EXPECT_EQ(d.psp,          0x24070000u);

    EXPECT_EQ(d.frame.r0,  0x11111111u);
    EXPECT_EQ(d.frame.pc,  0x080045ABu);

    EXPECT_EQ(d.status.hfsr,  fd::kHfsrForced);
    EXPECT_EQ(d.status.cfsr,  fd::kMmfsrDaccviol);
    EXPECT_EQ(d.status.mmfar, 0xDEADBEEFu);

    EXPECT_TRUE(fd::is_dump_valid(d));
}

TEST(FaultCapture, CrcDetectsAnyByteFlip) {
    fd::CrashDump d;
    fd::capture(d, make_frame(),
                make_status(fd::kHfsrForced, fd::kBfsrPreciserr, 0, 0xCAFEBABE),
                0x24080000, 0x24070000,
                1'000'000ull, 0xC0FFEE00u, 5);

    ASSERT_TRUE(fd::is_dump_valid(d));

    // Flip one byte inside the body.
    auto* raw = reinterpret_cast<uint8_t*>(&d);
    raw[offsetof(fd::CrashDump, frame) + 7] ^= 0x40;
    EXPECT_FALSE(fd::is_dump_valid(d));
}

TEST(FaultCapture, RejectsWrongMagic) {
    fd::CrashDump d;
    fd::capture(d, make_frame(), make_status(fd::kHfsrForced, fd::kMmfsrDaccviol),
                0, 0, 0, 0, 0);
    ASSERT_TRUE(fd::is_dump_valid(d));
    d.magic = 0xCAFECAFE;
    EXPECT_FALSE(fd::is_dump_valid(d));
}

TEST(FaultCapture, RejectsWrongVersion) {
    fd::CrashDump d;
    fd::capture(d, make_frame(), make_status(fd::kHfsrForced, fd::kMmfsrDaccviol),
                0, 0, 0, 0, 0);
    ASSERT_TRUE(fd::is_dump_valid(d));
    d.version = 99u;
    EXPECT_FALSE(fd::is_dump_valid(d));
}

TEST(FaultCapture, MemcpyRoundTripPreservesValidation) {
    fd::CrashDump original;
    fd::capture(original, make_frame(),
                make_status(fd::kHfsrForced, fd::kUfsrUnaligned),
                0x24080000, 0, 42ull, 0xDEADC0DEu, 7);
    ASSERT_TRUE(fd::is_dump_valid(original));

    std::array<uint8_t, sizeof(fd::CrashDump)> bytes{};
    std::memcpy(bytes.data(), &original, sizeof(original));

    fd::CrashDump restored;
    std::memcpy(&restored, bytes.data(), sizeof(restored));
    EXPECT_TRUE(fd::is_dump_valid(restored));
    EXPECT_EQ(restored.fault_type, fd::FaultType::UsageFault);
}

TEST(FaultCapture, PaddingBytesAreScrubbed) {
    fd::CrashDump d;
    // Pre-fill with garbage to ensure capture() resets padding.
    std::memset(&d, 0xAB, sizeof(d));
    fd::capture(d, make_frame(), make_status(fd::kHfsrForced, fd::kMmfsrDaccviol),
                0x24080000, 0, 1ull, 0, 0);
    EXPECT_TRUE(fd::is_dump_valid(d));
    EXPECT_EQ(d.reserved0,     0u);
    EXPECT_EQ(d.reserved1[0],  0u);
    EXPECT_EQ(d.reserved1[1],  0u);
}

// =====================================================================
// format_dump — fixed-width, snprintf-like contract
// =====================================================================

TEST(FaultFormat, HeaderAndFaultNameAppear) {
    fd::CrashDump d;
    fd::capture(d, make_frame(), make_status(fd::kHfsrForced, fd::kBfsrPreciserr),
                0x24080000, 0x24070000, 0ull, 0u, 0u);
    std::array<char, 1024> buf{};
    const std::size_t n = fd::format_dump(d, buf.data(), buf.size());
    EXPECT_GT(n, 0u);
    const std::string s(buf.data());
    EXPECT_NE(s.find("CrashDump v"), std::string::npos);
    EXPECT_NE(s.find("BusFault"),    std::string::npos);
    EXPECT_NE(s.find("HFSR "),       std::string::npos);
    EXPECT_NE(s.find("CFSR "),       std::string::npos);
    EXPECT_NE(s.find("PC "),         std::string::npos);
}

TEST(FaultFormat, RespectsBufferLimitAndNullTerminates) {
    fd::CrashDump d;
    fd::capture(d, make_frame(), make_status(fd::kHfsrForced, fd::kMmfsrDaccviol),
                0, 0, 0, 0, 0);

    std::array<char, 32> small{};
    std::memset(small.data(), 'X', small.size());
    const std::size_t n = fd::format_dump(d, small.data(), small.size());
    EXPECT_GT(n, small.size())
        << "Full message must be longer than the truncated buffer";
    // Last byte MUST be NUL.
    EXPECT_EQ(small[small.size() - 1], '\0');
}

TEST(FaultFormat, ZeroLengthBufferIsAccepted) {
    fd::CrashDump d;
    fd::capture(d, make_frame(), make_status(0u, 0u), 0, 0, 0, 0, 0);
    const std::size_t n = fd::format_dump(d, nullptr, 0);
    // Returned length is "what would have been written" — must be positive.
    EXPECT_GT(n, 0u);
}

TEST(FaultCrc, CrcOfEmptyBufferIsCanonicalZero) {
    // crc32 of zero-length input is 0 (per the init=0xFFFFFFFF, xor-out
    // 0xFFFFFFFF convention used in JIHAD elsewhere).
    EXPECT_EQ(fd::crc32(nullptr, 0u), 0u);
}

TEST(FaultCrc, CrcOf123IsKnown) {
    const char data[] = "123456789";   // canonical CRC-32 test vector
    EXPECT_EQ(fd::crc32(data, 9u), 0xCBF43926u);
}
