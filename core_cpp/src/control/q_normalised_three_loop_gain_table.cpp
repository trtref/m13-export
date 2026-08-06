/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of the JTLQ q-normalised three-loop gain-table binary
// loader. See jihad/control/q_normalised_three_loop_gain_table.hpp for
// the format spec.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Companion to QNormalisedThreeLoopScheduler
// (J-GS.5.2-CRUISE-FOLLOWUP H2-POC). Ships only on missions that select
// the q-normalised three-loop autopilot. The loader itself is a pure
// pointer-arithmetic routine (no allocation, no exceptions, no STL
// containers), so it cross-compiles identically on host (Linux x86)
// and on arm-none-eabi-g++ with `-fno-exceptions -fno-rtti
// -ffreestanding`. AGENTS.md Rule #23: the CRC32 routine lives once
// in `jihad::control::crc32_ieee` (gain_table.cpp); this TU reuses it
// rather than duplicating the polynomial.
//
// Design notes
// ============
//
// This TU is a deliberate line-for-line mirror of three_loop_gain_table.cpp
// (Rule #23 — same single-pass validator, same rejection order, same
// memcpy unaligned-read spell). The ONLY differences are:
//   * the magic constant we check against (Q_NORMALISED_..._MAGIC vs
//     THREE_LOOP_GAIN_TABLE_MAGIC),
//   * the header / anchor / footer types we cast through,
//   * the result enum we return.
//
// We do NOT factor out a shared template because the public-facing
// types (and therefore the error enum the operator sees in the audit
// log) differ — a template would force the caller to spell out the
// type parameter on every use, defeating the readability gain. The
// resulting code duplication is ~70 LOC of straight-line validation,
// well below the Rule #23 threshold for shared-helper extraction.
//
// Rejection order is the same as JTLS / JGTB so operator log messages
// follow a familiar pattern (TooSmall → BadMagic → BadVersion →
// BadAnchorCount → BadAnchorSize → LengthMismatch → BadCrc).
//
// @req SR-CTL-Q-NORMALISED-TABLE-001 — J-GS.QNORM.C

#include "jihad/control/q_normalised_three_loop_gain_table.hpp"

#include "jihad/control/gain_table.hpp"  // for crc32_ieee — Rule #23

#include <cstring>  // std::memcpy — needed for unaligned reads

namespace jihad::control {

namespace {

// Read a little-endian uint32 from an unaligned byte pointer.
// `std::memcpy` is the portable spelling of an unaligned load that
// stays defined behaviour under -Werror=strict-aliasing.
inline std::uint32_t read_u32_le(const std::uint8_t* p) noexcept {
    std::uint32_t v{};
    std::memcpy(&v, p, sizeof(v));
    return v;
}

}  // namespace

// ---------------------------------------------------------------------------
// load_q_normalised_three_loop_gain_table — single-pass validation.
//
// Rejects on the FIRST anomaly so the caller can surface a precise
// error to the operator. The view-out parameter is zero-initialised
// on every failure path so the caller cannot accidentally consume
// partial data after a rejected load.
// ---------------------------------------------------------------------------
QNormalisedThreeLoopLoadResult load_q_normalised_three_loop_gain_table(
    const std::uint8_t* bytes,
    std::size_t len,
    QNormalisedThreeLoopGainTableView* out) noexcept {
    // Reset the view first — any early return guarantees a clean
    // out struct, so the caller can't read stale pointers from a
    // previous successful load.
    if (out != nullptr) {
        *out = QNormalisedThreeLoopGainTableView{};
    }

    constexpr std::size_t kMinSize =
        sizeof(QNormalisedThreeLoopGainTableHeader) +
        sizeof(QNormalisedThreeLoopGainTableFooter);
    if (bytes == nullptr || len < kMinSize) {
        return QNormalisedThreeLoopLoadResult::TooSmall;
    }

    // Header validation — read via aligned struct because the byte
    // buffer is guaranteed (by the caller) to be aligned to 8 bytes
    // when it comes from the embedded Flash mapping. Host tests pass
    // aligned heap buffers too.
    const auto* header =
        reinterpret_cast<const QNormalisedThreeLoopGainTableHeader*>(bytes);
    if (header->magic != Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC) {
        return QNormalisedThreeLoopLoadResult::BadMagic;
    }
    if (header->version_major != Q_NORMALISED_THREE_LOOP_VERSION_MAJOR) {
        return QNormalisedThreeLoopLoadResult::BadVersion;
    }
    if (header->mach_count == 0 || header->altitude_count == 0) {
        return QNormalisedThreeLoopLoadResult::BadAnchorCount;
    }
    // Multiplication overflow guard — anchor_count must equal
    // mach_count * altitude_count. Computed in 64-bit so a crafted
    // header whose 32-bit product would wrap cannot smuggle a bogus
    // anchor_count past this check (any true product exceeding uint32
    // range simply fails the widened compare).
    if (static_cast<std::uint64_t>(header->anchor_count) !=
        static_cast<std::uint64_t>(header->mach_count) *
            static_cast<std::uint64_t>(header->altitude_count)) {
        return QNormalisedThreeLoopLoadResult::BadAnchorCount;
    }
    // Forward-compatibility: anchor_size_bytes < sizeof(...) means an
    // OLDER writer produced a shorter record than we expect — we cannot
    // read it safely. anchor_size_bytes > sizeof(...) is OK; we just
    // skip the trailing bytes per anchor (additive minor bump).
    if (header->anchor_size_bytes < sizeof(QNormalisedThreeLoopGainAnchor)) {
        return QNormalisedThreeLoopLoadResult::BadAnchorSize;
    }

    // Length check — header + N * anchor_size_bytes + footer must
    // equal len exactly. Any deviation means truncation or trailing
    // garbage.
    const std::size_t expected_len =
        sizeof(QNormalisedThreeLoopGainTableHeader) +
        static_cast<std::size_t>(header->anchor_count) *
            static_cast<std::size_t>(header->anchor_size_bytes) +
        sizeof(QNormalisedThreeLoopGainTableFooter);
    if (len != expected_len) {
        return QNormalisedThreeLoopLoadResult::LengthMismatch;
    }

    // CRC over [header + anchors] — exclude the footer itself.
    // Rule #23: single source of truth for the IEEE 802.3 polynomial
    // lives in gain_table.cpp::crc32_ieee.
    const std::size_t crc_region_len =
        expected_len - sizeof(QNormalisedThreeLoopGainTableFooter);
    const std::uint32_t computed_crc = crc32_ieee(bytes, crc_region_len);
    const std::uint32_t stored_crc = read_u32_le(bytes + crc_region_len);
    if (computed_crc != stored_crc) {
        return QNormalisedThreeLoopLoadResult::BadCrc;
    }

    // All checks passed — populate the view.
    if (out != nullptr) {
        out->header = header;
        out->anchors = reinterpret_cast<const QNormalisedThreeLoopGainAnchor*>(
            bytes + sizeof(QNormalisedThreeLoopGainTableHeader));
        out->stored_crc = stored_crc;
    }
    return QNormalisedThreeLoopLoadResult::Ok;
}

}  // namespace jihad::control
