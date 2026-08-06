// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_telemetry_init.cpp
// J-R2.6.3 — GTests for the boot-stage telemetry emitter.
//
// @req SR-BRIDGE-TELEM-001
// @req SR-BRIDGE-TELEM-004
// @req SR-BRIDGE-TELEM-005

#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include "jihad/runtime/telemetry_init.hpp"
#include "protocols/bridge_v1.hpp"

namespace bv1 = jihad::protocols::bridge::v1;
namespace tlm = jihad::runtime::telemetry;

// ─────────────────────────────────────────────────────────────────────
// Test fixture: capture writer
// ─────────────────────────────────────────────────────────────────────

namespace {

struct CaptureBuf {
    std::vector<uint8_t> bytes;
    int                  call_count {0};
};

bool capture_writer(const uint8_t* data, std::size_t len, void* user) noexcept
{
    auto* cap = static_cast<CaptureBuf*>(user);
    cap->bytes.assign(data, data + len);
    cap->call_count += 1;
    return true;
}

bool failing_writer(const uint8_t*, std::size_t, void*) noexcept
{
    return false;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// format_recovered_crash_text
// ─────────────────────────────────────────────────────────────────────

TEST(TelemetryFormat, EmitsExpectedShape)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0x08001234u;
    info.cfsr  = 0x00000400u;

    char buf[64] = {};
    std::size_t n = tlm::format_recovered_crash_text(info, buf, sizeof(buf));

    ASSERT_GT(n, 0u);
    EXPECT_EQ(buf[n], '\0');
    EXPECT_EQ(std::string(buf, n),
              "watchdog crash recovered pc=0x08001234 cfsr=0x00000400");
}

TEST(TelemetryFormat, ZeroPCStillFormats)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0u;
    info.cfsr  = 0u;

    char buf[64] = {};
    std::size_t n = tlm::format_recovered_crash_text(info, buf, sizeof(buf));

    ASSERT_GT(n, 0u);
    EXPECT_EQ(std::string(buf, n),
              "watchdog crash recovered pc=0x00000000 cfsr=0x00000000");
}

TEST(TelemetryFormat, NibblesUppercase)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0xABCDEF01u;
    info.cfsr  = 0xDEADBEEFu;

    char buf[64] = {};
    std::size_t n = tlm::format_recovered_crash_text(info, buf, sizeof(buf));
    ASSERT_GT(n, 0u);
    const std::string s(buf, n);
    // Hex payloads are uppercase even when they contain a..f digits.
    // We assert presence of the exact uppercase substrings; lowercase
    // digit forms must NOT appear anywhere in the message.
    EXPECT_NE(s.find("0xABCDEF01"), std::string::npos);
    EXPECT_NE(s.find("0xDEADBEEF"), std::string::npos);
    EXPECT_EQ(s.find("0xabcdef01"), std::string::npos);
    EXPECT_EQ(s.find("0xdeadbeef"), std::string::npos);
}

TEST(TelemetryFormat, RejectsNullBuffer)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    EXPECT_EQ(0u,
              tlm::format_recovered_crash_text(info, nullptr, 64));
}

TEST(TelemetryFormat, RejectsTooSmallBuffer)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    char buf[10] = {};
    EXPECT_EQ(0u,
              tlm::format_recovered_crash_text(info, buf, sizeof(buf)));
}

TEST(TelemetryFormat, OutputFitsInsideStatusTextLimit)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0xFFFFFFFFu;
    info.cfsr  = 0xFFFFFFFFu;

    char buf[bv1::kStatusTextBufBytes] = {};
    std::size_t n = tlm::format_recovered_crash_text(info, buf, sizeof(buf));
    ASSERT_GT(n, 0u);
    EXPECT_LE(n, bv1::kStatusTextMaxLen);   // ≤ 63 chars
}

// ─────────────────────────────────────────────────────────────────────
// init_telemetry_emit_recovered_crash
// ─────────────────────────────────────────────────────────────────────

TEST(TelemetryEmit, CleanBootEmitsNothing)
{
    tlm::RecoveredCrashSummary info;
    info.valid = false;

    CaptureBuf cap;
    int rc = tlm::init_telemetry_emit_recovered_crash(
            info, /*wall_time_us=*/100,
            &capture_writer, &cap);

    EXPECT_EQ(rc, 0);
    EXPECT_EQ(cap.call_count, 0);
    EXPECT_TRUE(cap.bytes.empty());
}

TEST(TelemetryEmit, NullWriterIsNoOp)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0x08000000u;

    int rc = tlm::init_telemetry_emit_recovered_crash(
            info, /*wall_time_us=*/100,
            /*writer=*/nullptr, /*user=*/nullptr);

    EXPECT_EQ(rc, 0);
}

TEST(TelemetryEmit, ValidCrashEmitsStatusTextFrame)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0x08001234u;
    info.cfsr  = 0x00000400u;
    info.ts_us = 555ULL;

    CaptureBuf cap;
    int rc = tlm::init_telemetry_emit_recovered_crash(
            info, /*wall_time_us=*/777ULL,
            &capture_writer, &cap);

    ASSERT_EQ(rc, 0);
    ASSERT_EQ(cap.call_count, 1);
    ASSERT_EQ(cap.bytes.size(), bv1::kStatusTextBytes);

    // Round-trip the captured bytes through the bridge_v1 decoder.
    auto out = bv1::decode_status_text(cap.bytes.data(), cap.bytes.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->wall_time_us, 777ULL);
    EXPECT_EQ(out->severity,     bv1::StatusSeverity::Warning);
    EXPECT_EQ(out->source,       bv1::StatusSource::Boot);
    EXPECT_NE(out->text.find("0x08001234"), std::string::npos);
    EXPECT_NE(out->text.find("0x00000400"), std::string::npos);
    EXPECT_NE(out->text.find("watchdog"),   std::string::npos);
}

TEST(TelemetryEmit, FailingWriterStillReturnsZero)
{
    // The contract: the boot stage continues even if the writer fails.
    // (Telemetry is best-effort, never blocks boot.)
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0x12345678u;

    int rc = tlm::init_telemetry_emit_recovered_crash(
            info, /*wall_time_us=*/100,
            &failing_writer, /*user=*/nullptr);

    EXPECT_EQ(rc, 0);
}

TEST(TelemetryEmit, FrameMagicIsJHDB)
{
    tlm::RecoveredCrashSummary info;
    info.valid = true;
    info.pc    = 0xDEADBEEFu;
    info.cfsr  = 0x80000000u;

    CaptureBuf cap;
    ASSERT_EQ(0,
              tlm::init_telemetry_emit_recovered_crash(
                  info, /*wall_time_us=*/0, &capture_writer, &cap));

    ASSERT_EQ(cap.bytes.size(), bv1::kStatusTextBytes);
    EXPECT_EQ(cap.bytes[0], 'J');
    EXPECT_EQ(cap.bytes[1], 'H');
    EXPECT_EQ(cap.bytes[2], 'D');
    EXPECT_EQ(cap.bytes[3], 'B');
    EXPECT_EQ(cap.bytes[4], static_cast<uint8_t>(bv1::FrameType::StatusText));
}
