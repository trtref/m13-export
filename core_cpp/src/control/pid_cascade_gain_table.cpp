/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of the JPID PID-cascade gain-table binary loader.
// See jihad/control/pid_cascade_gain_table.hpp for the format spec.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Companion to PidCascadeScheduler2D — ships only
// on missions that select the PID-cascade autopilot AND request a 2-D
// gain table. The loader itself is a pure pointer-arithmetic routine
// (no allocation, no exceptions, no STL containers), so it cross-compiles
// identically on host (Linux x86) and on arm-none-eabi-g++ with
// `-fno-exceptions -fno-rtti -ffreestanding`. AGENTS.md Rule #23: the
// CRC32 routine lives once in `jihad::control::crc32_ieee` (gain_table.cpp);
// this TU reuses it rather than duplicating the polynomial.
//
// Design notes (identical discipline to three_loop_gain_table.cpp)
// ================================================================
//
//   * No allocation, no exceptions, no STL — single-pass validation.
//   * `std::memcpy` is the canonical "I know this is unaligned" spell
//     in C++ without invoking UB.
//   * The loader does not byte-swap. The format declares little-endian;
//     every supported target is little-endian natively.
//   * Rejection order matches JGTB / JTLS so operator log messages follow
//     a familiar pattern (TooSmall → BadMagic → BadVersion →
//     BadAnchorCount → BadAnchorSize → LengthMismatch → BadCrc).
//
// @req SR-CTL-PIDGAIN-TABLE-001 — J-R-CTRL-1-WIRE-pid-cascade

#include "jihad/control/pid_cascade_gain_table.hpp"

#include "jihad/control/gain_table.hpp"  // for crc32_ieee — Rule #23

#include <cstring>  // std::memcpy — needed for unaligned reads

namespace jihad::control {

namespace {

// Read a little-endian uint32 from an unaligned byte pointer. `std::memcpy`
// is the portable spelling of an unaligned load that stays defined behaviour
// under -Werror=strict-aliasing.
inline std::uint32_t read_u32_le(const std::uint8_t* p) noexcept {
    std::uint32_t v{};
    std::memcpy(&v, p, sizeof(v));
    return v;
}

}  // namespace

// ---------------------------------------------------------------------------
// load_pid_cascade_gain_table — single-pass validation.
//
// Rejects on the FIRST anomaly so the caller can surface a precise error to
// the operator. The view-out parameter is zero-initialised on every failure
// path so the caller cannot accidentally consume partial data after a
// rejected load.
// ---------------------------------------------------------------------------
PidCascadeGainTableLoadResult load_pid_cascade_gain_table(
    const std::uint8_t* bytes,
    std::size_t len,
    PidCascadeGainTableView* out) noexcept {
    // Reset the view first — any early return guarantees a clean out struct,
    // so the caller can't read stale pointers from a previous successful load.
    if (out != nullptr) {
        *out = PidCascadeGainTableView{};
    }

    constexpr std::size_t kMinSize =
        sizeof(PidCascadeGainTableHeader) + sizeof(PidCascadeGainTableFooter);
    if (bytes == nullptr || len < kMinSize) {
        return PidCascadeGainTableLoadResult::TooSmall;
    }

    // Header validation — read via aligned struct because the byte buffer is
    // guaranteed (by the caller) to be aligned to 8 bytes when it comes from
    // the embedded Flash mapping. Host tests pass aligned heap buffers too.
    const auto* header =
        reinterpret_cast<const PidCascadeGainTableHeader*>(bytes);
    if (header->magic != PID_CASCADE_GAIN_TABLE_MAGIC) {
        return PidCascadeGainTableLoadResult::BadMagic;
    }
    if (header->version_major != PID_CASCADE_GAIN_TABLE_VERSION_MAJOR) {
        return PidCascadeGainTableLoadResult::BadVersion;
    }
    if (header->mach_count == 0 || header->altitude_count == 0) {
        return PidCascadeGainTableLoadResult::BadAnchorCount;
    }
    // Multiplication overflow guard — anchor_count must equal
    // mach_count * altitude_count. Computed in 64-bit so a crafted header
    // whose 32-bit product would wrap cannot smuggle a bogus anchor_count
    // past this check.
    if (static_cast<std::uint64_t>(header->anchor_count) !=
        static_cast<std::uint64_t>(header->mach_count) *
            static_cast<std::uint64_t>(header->altitude_count)) {
        return PidCascadeGainTableLoadResult::BadAnchorCount;
    }
    // Forward-compatibility: anchor_size_bytes < sizeof(...) means an OLDER
    // writer produced a shorter record than we expect — we cannot read it
    // safely. anchor_size_bytes > sizeof(...) is OK; we just skip the
    // trailing bytes per anchor (additive minor bump).
    if (header->anchor_size_bytes < sizeof(PidCascadeGainAnchor)) {
        return PidCascadeGainTableLoadResult::BadAnchorSize;
    }

    // Length check — header + N * anchor_size_bytes + footer must equal len
    // exactly. Any deviation means truncation or trailing garbage.
    const std::size_t expected_len =
        sizeof(PidCascadeGainTableHeader) +
        static_cast<std::size_t>(header->anchor_count) *
            static_cast<std::size_t>(header->anchor_size_bytes) +
        sizeof(PidCascadeGainTableFooter);
    if (len != expected_len) {
        return PidCascadeGainTableLoadResult::LengthMismatch;
    }

    // CRC over [header + anchors] — exclude the footer itself. Rule #23:
    // single source of truth for the IEEE 802.3 polynomial lives in
    // gain_table.cpp::crc32_ieee.
    const std::size_t crc_region_len =
        expected_len - sizeof(PidCascadeGainTableFooter);
    const std::uint32_t computed_crc = crc32_ieee(bytes, crc_region_len);
    const std::uint32_t stored_crc = read_u32_le(bytes + crc_region_len);
    if (computed_crc != stored_crc) {
        return PidCascadeGainTableLoadResult::BadCrc;
    }

    // All checks passed — populate the view.
    if (out != nullptr) {
        out->header = header;
        out->anchors = reinterpret_cast<const PidCascadeGainAnchor*>(
            bytes + sizeof(PidCascadeGainTableHeader));
        out->stored_crc = stored_crc;
    }
    return PidCascadeGainTableLoadResult::Ok;
}

}  // namespace jihad::control
