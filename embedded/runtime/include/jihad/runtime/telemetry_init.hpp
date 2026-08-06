// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/telemetry_init.hpp
// J-R2.6.3 — Boot-stage telemetry emitter.
//
// @req SR-BRIDGE-TELEM-001
// @req SR-BRIDGE-TELEM-005
//
// What this module does:
//
//   * On boot, after `recovered_crash_info()` has been populated (or not)
//     by the FaultDumpDriver hook, the board's `uart_telemetry_init()`
//     stage calls `init_telemetry_emit_recovered_crash(...)` below.
//
//   * If the recovered-crash info is valid, this builds a
//     `bridge_v1::StatusTextFrame` describing the prior crash
//     (severity = WARNING, source = BOOT, text formatted by
//     `format_recovered_crash_text`) and hands the encoded 96 bytes
//     to a caller-supplied writer callback.
//
//   * If the writer is null OR the recovered info is not valid, the
//     function returns 0 immediately.  This is the correct behaviour
//     during a clean boot or before the UART driver has been brought
//     up (host build, R2.6.3 standalone landing).
//
// Why a callback instead of a direct UART write?
//
//   * Host build has no UART → callback is null → function exits 0.
//   * HIL bench / flight build → callback is the DMA-write thunk
//     installed by the board's UART driver.
//   * Test harness installs a capture callback to inspect the bytes.
//
// All paths are heap-free.  The encoded buffer is a stack-allocated
// `std::array<uint8_t, kStatusTextBytes>` (96 B).

#pragma once

#include <array>
#include <cstdint>
#include <cstddef>

#include "../../../protocols/bridge_v1.hpp"

namespace jihad::runtime::telemetry {

// Mirror of the singleton struct in board_init.cpp.  Re-declared here
// (instead of pulled in via header) so this module stays board-agnostic
// — every board-init can populate its own local copy and call us.
struct RecoveredCrashSummary {
    bool        valid {false};
    uint32_t    pc    {0};
    uint32_t    cfsr  {0};
    uint64_t    ts_us {0};
};

// Writer callback signature.
//   * data, len: encoded wire frame.
//   * Returns true on success, false on transport-side failure.
//   * Implementations MUST be allocation-free and ISR-safe (DMA write,
//     log buffer push, etc.).  This is called from boot stage 8 of
//     board_init() before any RTOS task is running.
using TelemetryWriter = bool (*)(const uint8_t* data,
                                  std::size_t   len,
                                  void*         user) noexcept;

// Format the recovered-crash text into a fixed-size char buffer.
// Returns the number of characters written (excluding NUL).
//
// The format is documented + intentionally compact:
//
//     "watchdog crash recovered pc=0xXXXXXXXX cfsr=0xXXXXXXXX"
//
// Which is 53 chars max — fits inside `kStatusTextMaxLen` (63).
//
// Static buffer ownership is the caller's. `kBufBytes` MUST be at
// least `kStatusTextBufBytes` (64) so the encoded result is round-
// trippable through the bridge_v1 codec.
std::size_t format_recovered_crash_text(const RecoveredCrashSummary& info,
                                         char* buf,
                                         std::size_t buf_len) noexcept;

// Build + emit the StatusTextFrame on a boot recovery, if any.
//
// Returns:
//   *  0 — success (whether or not a frame was actually emitted).
//   * <0 — formatter or encoder failure.  The boot stage should treat
//          this as informational; downlink is best-effort and a
//          formatting bug must NOT prevent the board from booting.
//
// `wall_time_us` is stamped into the frame's `wall_time_us` field —
// the caller is the only entity that knows the boot wall clock at the
// moment of the call.
int init_telemetry_emit_recovered_crash(
        const RecoveredCrashSummary& info,
        uint64_t                     wall_time_us,
        TelemetryWriter              writer,
        void*                        writer_user) noexcept;

}  // namespace jihad::runtime::telemetry
