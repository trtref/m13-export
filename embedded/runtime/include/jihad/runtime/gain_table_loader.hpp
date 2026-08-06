// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/gain_table_loader.hpp
// @req SR-CTL-GAIN-TABLE-002
// @req Rule #13 (Fail-Loud) Rule #21 (Portability) Rule #67 (Provenance)
// @req Rule #96 (Payload Delivery Completeness)
//
// J-BPI.3c.1 — FLASH-partition wrapper around the JGTB gain-table format.
//
// The core gain-table format (32 B header + N × 448 B anchors + 4 B
// CRC32 footer) is defined in ``core_cpp/include/jihad/control/gain_table.hpp``
// and the validation logic in ``core_cpp/src/control/gain_table.cpp``.
// This thin runtime wrapper:
//
//   1. Reads from the FLASH ``GAIN_TBL_SEC`` partition (Phase 3a layout
//      — sector 2 bank 2 on STM32H7, starting at 0x08140000, 128 KB
//      capacity). The on-ARM accessors are the linker-defined symbols
//      ``_gain_table_section_start`` + ``_gain_table_section_size``;
//      the host build reads from a static fallback buffer populated
//      by ``inject_gain_table_flash_buffer_for_tests()``.
//
//   2. Returns a populated ``jihad::control::GainTableView`` plus a
//      diagnostic ``GainTableLoadReport`` (mirrors the
//      ``MissionLoadReport`` shape — same operator-facing contract:
//      Rule #13 fail-loud at the boundary, no partially-populated
//      view escapes).
//
//   3. Decouples a future verified package-boot consumer and the LQR
//      controller's gain scheduler) from the on-flash transport.
//      Phase 3c.5 wires the orchestrator; Phase 3c.4 adds the
//      uploader path; this header is the bottom-of-stack shim.
//
// Why not call ``load_gain_table`` directly? Two reasons:
//
//   1. The core ``load_gain_table`` returns a raw enum without a
//      reason buffer — fine for the LQR fast path but inadequate
//      for the boot-time diagnostic the operator sees in MCAP /
//      ground-station audit. We wrap the result with a reason
//      string so failures pinpoint WHICH validation step rejected
//      the on-flash bytes.
//
//   2. The FLASH section symbol resolution must be at file scope
//      (``extern "C"`` linker symbols can't sit inside a namespace
//      without name mangling). Centralising the symbol access here
//      keeps the core gain-table module portable to any byte buffer
//      — host tests, hardware-in-the-loop fixtures, or production
//      flash all share the same validation core.

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/control/gain_table.hpp"
// Phase 5 J-BPI.5.4 — multi-magic dispatch (F105 closure).
// The 2 sibling formats join the JGTB founding loader so the on-board
// runtime can probe the on-flash magic + route to the correct decoder
// (Strategy A in BOARD_PAYLOAD_DELIVERY_PLAN.md — typed sibling
// loaders, no tagged-union, per-magic API stays explicit at the
// Phase 5.3 `flight_bindings` dispatch site).
#include "jihad/control/three_loop_gain_table.hpp"
#include "jihad/control/q_normalised_three_loop_gain_table.hpp"

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Status codes
//
// Mirrors ``control::GainTableLoadResult`` but adds two transport-layer
// states (EmptyInput + IoError) that are meaningful at the runtime
// boundary even when the core validator never sees the bytes.
// ─────────────────────────────────────────────────────────────────────
enum class GainTableLoadStatus : std::uint8_t {
    Ok                = 0,
    EmptyInput        = 1,   // FLASH partition empty / fallback buffer not injected
    TooSmall          = 2,   // buffer < header + footer
    BadMagic          = 3,   // first 4 bytes != 'JGTB'
    BadVersion        = 4,   // major version mismatch
    BadDimensions     = 5,   // state_dim / input_dim mismatch
    BadAnchorCount    = 6,   // anchor_count != mach_count * altitude_count
    BadAnchorSize     = 7,   // anchor_size_bytes != sizeof(GainTableAnchor)
    BadCrc            = 8,   // CRC32 mismatch
    LengthMismatch    = 9,   // buffer length != expected
    IoError           = 10,  // host-only path: file load failure
    BadMetadata       = 11,  // dt/source/vehicle/unit/frame semantics invalid
    BadAnchor         = 12,  // non-finite A/B/K/P or invalid moment limit
};

constexpr const char* to_string(GainTableLoadStatus s) noexcept {
    switch (s) {
        case GainTableLoadStatus::Ok:             return "ok";
        case GainTableLoadStatus::EmptyInput:     return "empty_input";
        case GainTableLoadStatus::TooSmall:       return "too_small";
        case GainTableLoadStatus::BadMagic:       return "bad_magic";
        case GainTableLoadStatus::BadVersion:     return "bad_version";
        case GainTableLoadStatus::BadDimensions:  return "bad_dimensions";
        case GainTableLoadStatus::BadAnchorCount: return "bad_anchor_count";
        case GainTableLoadStatus::BadAnchorSize:  return "bad_anchor_size";
        case GainTableLoadStatus::BadCrc:         return "bad_crc";
        case GainTableLoadStatus::LengthMismatch: return "length_mismatch";
        case GainTableLoadStatus::IoError:        return "io_error";
        case GainTableLoadStatus::BadMetadata:    return "bad_metadata";
        case GainTableLoadStatus::BadAnchor:      return "bad_anchor";
    }
    return "unknown";
}

// Map the core's GainTableLoadResult to this transport-layer enum.
// Centralises the "no transport states" → "with transport states"
// promotion (Rule #23 single-source helper).
constexpr GainTableLoadStatus from_core(
    jihad::control::GainTableLoadResult r) noexcept {
    using R = jihad::control::GainTableLoadResult;
    using S = GainTableLoadStatus;
    switch (r) {
        case R::Ok:             return S::Ok;
        case R::TooSmall:       return S::TooSmall;
        case R::BadMagic:       return S::BadMagic;
        case R::BadVersion:     return S::BadVersion;
        case R::BadDimensions:  return S::BadDimensions;
        case R::BadAnchorCount: return S::BadAnchorCount;
        case R::BadAnchorSize:  return S::BadAnchorSize;
        case R::BadCrc:         return S::BadCrc;
        case R::LengthMismatch: return S::LengthMismatch;
        case R::BadMetadata:    return S::BadMetadata;
        case R::BadAnchor:      return S::BadAnchor;
    }
    return S::EmptyInput;
}

// ─────────────────────────────────────────────────────────────────────
// Diagnostic report — mirrors MissionLoadReport's shape so the
// orchestrator's `set_reason` formatter can hand-off identically.
// ─────────────────────────────────────────────────────────────────────
struct GainTableLoadReport {
    static constexpr std::size_t kReasonCap = 128;

    GainTableLoadStatus status = GainTableLoadStatus::Ok;
    char                reason[kReasonCap] = {};
    // For diagnostics: the core view in the loader's last call. Filled
    // on Ok; left zero-initialised on any non-Ok status.
    std::uint32_t       anchor_count = 0;
    std::uint32_t       mach_count   = 0;
    std::uint32_t       altitude_count = 0;
    std::uint32_t       artifact_byte_length = 0;
    std::uint8_t        artifact_sha256[32] = {};
};

// ─────────────────────────────────────────────────────────────────────
// Public API
// ─────────────────────────────────────────────────────────────────────

// Validate a JGTB byte buffer + populate ``out_view``. Wraps
// ``control::load_gain_table`` with a reason-string formatter.
// ``out_view`` is set to a populated view on success or zeroed on any
// failure (Rule #13 — no partially-populated view escapes).
[[nodiscard]] GainTableLoadStatus parse_gain_table(
    const std::uint8_t*           buffer,
    std::size_t                   length,
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*          out_report) noexcept;

// Production path — reads from the on-FLASH ``GAIN_TBL_SEC`` partition.
// On ARM uses the linker-defined symbols; on host uses the static
// fallback buffer (populated by ``inject_gain_table_flash_buffer_for_tests``).
[[nodiscard]] GainTableLoadStatus load_gain_table_from_flash(
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*          out_report) noexcept;

// Signed FlightGncPackage path. Only the exact number of bytes bound by the
// package is hashed and parsed; the remainder of the 128 KiB partition can
// never influence the mounted schedule.
[[nodiscard]] GainTableLoadStatus load_gain_table_from_flash_exact(
    std::size_t                    artifact_length,
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*           out_report) noexcept;

// Host-only convenience wrapper — reads ``path`` (binary) into a
// temporary buffer then dispatches to ``parse_gain_table``. The
// caller MUST keep the loaded buffer alive (via the static cache
// here) for as long as the view is used.
[[nodiscard]] GainTableLoadStatus load_gain_table_file(
    const char*                   path,
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*          out_report);

// ─────────────────────────────────────────────────────────────────────
// Phase 5 J-BPI.5.4 — multi-magic dispatch (F105 closure).
//
// The on-board boot path historically loaded JGTB only (the LQR full-
// matrix format). The 10+ catalog rockets that ship JTLQ schedules
// (asmp / iskander / lrasm / patriot / sm2 / sm6 / spice / storm_shadow
// / tomahawk / x43) and any rocket using JTLS (classical three-loop)
// could never reach `register_flight_tasks` because the wrapper
// rejected at the magic check. Strategy A (sibling typed loaders):
//
//   * Add `peek_gain_table_format(buffer, length)` — returns the
//     format enum so Phase 5.3 `flight_bindings` can dispatch based
//     on the on-flash bytes (matches the mission's
//     `control_backend_id`).
//   * Add `parse_three_loop_gain_table` — wraps
//     `control::load_three_loop_gain_table` (JTLS).
//   * Add `parse_q_normalised_three_loop_gain_table` — wraps
//     `control::load_q_normalised_three_loop_gain_table` (JTLQ).
//   * Add `load_three_loop_gain_table_from_flash` +
//     `load_q_normalised_three_loop_gain_table_from_flash` — read
//     from the same `_gain_table_section_*` symbols on ARM (the
//     FLASH partition layout doesn't change; only the consumer of
//     the bytes does, based on the magic word).
//
// The 3 formats are mutually exclusive per build (the mission's
// chosen controller dictates the format), so `flight_bindings`
// always knows which loader to call. Magic check at the boundary
// is defense in depth — peeking before parsing catches a build-time
// mismatch (e.g. operator picked LQR but the gain_table.bin in the
// catalog is JTLQ) earlier than the controller's
// `set_schedule(BadAnchorCount)` path.
// ─────────────────────────────────────────────────────────────────────

// Format discriminator — the magic word the on-flash bytes carry.
enum class GainTableFormat : std::uint8_t {
    Unknown = 0,   // empty buffer OR first 4 bytes match none of the 3
    Jgtb    = 1,   // JGTB — LQR full-matrix schedule
    Jtls    = 2,   // JTLS — classical three-loop
    Jtlq    = 3,   // JTLQ — q-normalised three-loop
};

constexpr const char* to_string(GainTableFormat fmt) noexcept {
    switch (fmt) {
        case GainTableFormat::Unknown: return "unknown";
        case GainTableFormat::Jgtb:    return "JGTB";
        case GainTableFormat::Jtls:    return "JTLS";
        case GainTableFormat::Jtlq:    return "JTLQ";
    }
    return "unknown";
}

// Peek the first 4 bytes of a candidate buffer and identify the
// JIHAD gain-table format. Returns `Unknown` for an empty or too-
// small buffer; the caller treats `Unknown` as «no schedule today»
// (Phase 3c benign case — equivalent to the burn pipeline returning
// b"" when the catalog doesn't ship a gain_table.bin).
//
// Never throws, never allocates; safe to call from any thread / IRQ
// (only reads the first 4 bytes of the buffer).
[[nodiscard]] GainTableFormat peek_gain_table_format(
    const std::uint8_t* buffer,
    std::size_t         length) noexcept;

// JTLS — classical three-loop sibling of parse_gain_table.
// Same reason-string ergonomics as the JGTB wrapper above.
[[nodiscard]] GainTableLoadStatus parse_three_loop_gain_table(
    const std::uint8_t*                       buffer,
    std::size_t                               length,
    jihad::control::ThreeLoopGainTableView*   out_view,
    GainTableLoadReport*                      out_report) noexcept;

// JTLQ — q-normalised three-loop sibling of parse_gain_table.
[[nodiscard]] GainTableLoadStatus parse_q_normalised_three_loop_gain_table(
    const std::uint8_t*                                  buffer,
    std::size_t                                          length,
    jihad::control::QNormalisedThreeLoopGainTableView*   out_view,
    GainTableLoadReport*                                 out_report) noexcept;

// Production path — reads from the same on-FLASH partition as the
// JGTB sibling. The bytes are format-agnostic; the magic at offset
// 0 disambiguates the format.
[[nodiscard]] GainTableLoadStatus load_three_loop_gain_table_from_flash(
    jihad::control::ThreeLoopGainTableView* out_view,
    GainTableLoadReport*                    out_report) noexcept;

[[nodiscard]] GainTableLoadStatus load_three_loop_gain_table_from_flash_exact(
    std::size_t                              artifact_length,
    jihad::control::ThreeLoopGainTableView* out_view,
    GainTableLoadReport*                    out_report) noexcept;

[[nodiscard]] GainTableLoadStatus load_q_normalised_three_loop_gain_table_from_flash(
    jihad::control::QNormalisedThreeLoopGainTableView* out_view,
    GainTableLoadReport*                               out_report) noexcept;

[[nodiscard]] GainTableLoadStatus
load_q_normalised_three_loop_gain_table_from_flash_exact(
    std::size_t                                         artifact_length,
    jihad::control::QNormalisedThreeLoopGainTableView* out_view,
    GainTableLoadReport*                               out_report) noexcept;

#if !defined(__arm__) && !defined(__aarch64__)
// Host-only sibling injectors — mirror inject_gain_table_flash_buffer_for_tests.
// The JTLS / JTLQ tests pre-populate the same fallback buffer that
// `load_*_from_flash` reads from; the format dispatch happens at the
// magic check. Phase 5.4 keeps a SINGLE fallback buffer (the on-flash
// partition is 128 KB shared across formats — a future combined boot
// loader picks the right decoder based on the magic, not the buffer).
//
// In practice tests call `inject_gain_table_flash_buffer_for_tests`
// with the JTLS or JTLQ bytes; the format-specific `parse_*` then
// reads through the format's own validator. No new injector needed.
#endif

}  // namespace jihad::runtime
