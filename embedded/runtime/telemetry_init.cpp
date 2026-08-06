// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/telemetry_init.cpp
// J-R2.6.3 — Boot-stage telemetry emitter implementation.
//
// @req SR-BRIDGE-TELEM-001
// @req SR-BRIDGE-TELEM-005

#include "jihad/runtime/telemetry_init.hpp"

#include <array>
#include <cstring>

namespace jihad::runtime::telemetry {

namespace {

namespace bv1 = jihad::protocols::bridge::v1;

// Fixed lookup of nibble → ASCII hex (uppercase).  Lives in static
// const so the compiler can optimise `format_recovered_crash_text`
// without pulling in <stdio.h>.
constexpr char kHex[] = "0123456789ABCDEF";

// Append "0x" + 8 hex digits of `value` to `buf` starting at `pos`.
// Caller guarantees `pos + 10 <= buf_len`.
std::size_t append_hex32(char* buf, std::size_t pos,
                         uint32_t value) noexcept
{
    buf[pos++] = '0';
    buf[pos++] = 'x';
    for (int i = 7; i >= 0; --i) {
        const uint32_t nib = (value >> (4 * i)) & 0xFu;
        buf[pos++] = kHex[nib];
    }
    return pos;
}

// Append a NUL-terminated literal `s` to `buf` starting at `pos`.
// Caller guarantees the buffer is large enough.
std::size_t append_lit(char* buf, std::size_t pos,
                       const char* s) noexcept
{
    while (*s != '\0') {
        buf[pos++] = *s++;
    }
    return pos;
}

}  // namespace

std::size_t format_recovered_crash_text(const RecoveredCrashSummary& info,
                                         char* buf,
                                         std::size_t buf_len) noexcept
{
    // Worst-case: "watchdog crash recovered pc=0x12345678 cfsr=0x12345678"
    //              012345678901234567890123456789012345678901234567890123
    //                       1111111111222222222233333333334444444444555555
    // = 54 chars (NOT counting the NUL).
    constexpr std::size_t kRequired = 55;   // 54 + NUL
    if (buf == nullptr || buf_len < kRequired) {
        return 0;
    }

    std::size_t pos = 0;
    pos = append_lit(buf, pos, "watchdog crash recovered pc=");
    pos = append_hex32(buf, pos, info.pc);
    pos = append_lit(buf, pos, " cfsr=");
    pos = append_hex32(buf, pos, info.cfsr);
    buf[pos] = '\0';
    return pos;
}

int init_telemetry_emit_recovered_crash(
        const RecoveredCrashSummary& info,
        uint64_t                     wall_time_us,
        TelemetryWriter              writer,
        void*                        writer_user) noexcept
{
    // Clean boot OR transport not yet up → nothing to do.
    if (!info.valid || writer == nullptr) {
        return 0;
    }

    // Build the StatusText payload.
    char text_buf[bv1::kStatusTextBufBytes] = {};
    const std::size_t n = format_recovered_crash_text(
            info, text_buf, sizeof(text_buf));
    if (n == 0) {
        // Formatter rejected the buffer — treat as best-effort failure.
        return -1;
    }

    bv1::StatusTextFrame frame;
    frame.wall_time_us = wall_time_us;
    frame.severity     = bv1::StatusSeverity::Warning;
    frame.source       = bv1::StatusSource::Boot;
    frame.text.assign(text_buf, n);

    // Encode to a stack buffer.
    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    if (!bv1::encode(frame, wire.data(), wire.size())) {
        return -2;
    }

    // Hand off to the transport.  Best-effort: a writer-side failure
    // is logged through its own diagnostic channel; the boot stage
    // continues regardless.
    (void)writer(wire.data(), wire.size(), writer_user);
    return 0;
}

}  // namespace jihad::runtime::telemetry
