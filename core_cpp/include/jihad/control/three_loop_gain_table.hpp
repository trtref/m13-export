/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/control/three_loop_gain_table.hpp — packed binary gain-table
// format for the Garnell three-loop autopilot (J-GS.1.2).
//
// Sibling of jihad/control/gain_table.hpp ('JGTB' — LQR 6×6/3×6 matrices).
// This header defines the 'JTLS' format used by ThreeLoopScheduler:
//
//   * Three-loop gains are scalar (k_a, k_q, k_d, k_roll) — no Eigen
//     matrices to pack — so each anchor is 72 bytes vs. 448 bytes in
//     the LQR variant. A 50-anchor schedule is therefore ~3.6 KB,
//     comfortably inside any boot-time copy budget.
//   * The header layout is byte-compatible with `GainTableHeader`
//     (same 32-byte footprint, same field ordering) on purpose: a
//     single boot loader implementation can read either format by
//     dispatching on the magic word. The two state/input fields are
//     reserved (`reserved0`, `reserved1`) because three-loop is
//     scalar — they stay zero in v1 so a future variant can repurpose
//     them additively (forward-compat).
//   * CRC32 (IEEE 802.3) reuses `jihad::control::crc32_ieee` from
//     gain_table.cpp (AGENTS.md Rule #23 — single source of truth for
//     the polynomial / init / final-XOR convention).
//
// Layout (little-endian throughout — STM32H7 + RPi + Linux x86 are
// all little-endian, no byte-swap path):
//
//   ┌──────────────────────────────────────────────────────────────┐
//   │ ThreeLoopGainTableHeader (32 bytes)                          │
//   ├──────────────────────────────────────────────────────────────┤
//   │ ThreeLoopGainAnchor[0]   (72 bytes — mach + alt + 4 gains +  │
//   │                           3-axis moment_max)                 │
//   │ ThreeLoopGainAnchor[1]                                       │
//   │   ...                                                        │
//   │ ThreeLoopGainAnchor[N-1]                                     │
//   ├──────────────────────────────────────────────────────────────┤
//   │ ThreeLoopGainTableFooter (4 bytes — CRC32 of header+anchors) │
//   └──────────────────────────────────────────────────────────────┘
//
// Anchor ordering: row-major (mach outer, altitude inner) — identical
// to the JGTB convention, so `anchors[i_mach * altitude_count + i_alt]`
// is the same offset formula. ThreeLoopScheduler consumes either the
// in-memory `std::vector<ThreeLoopSchedulePoint>` form OR (via a thin
// adapter the firmware loader will add in J-GS.1.9) a view over the
// flash-resident bytes — bit-exact round-trip is required by R2
// 4-axis parity (AGENTS.md §2).
//
// Versioning (same policy as JGTB):
//   * major bump → breaking change. Loader REJECTS with BadVersion.
//   * minor bump → additive only (e.g. new optional anchor field via
//                  `anchor_size_bytes > sizeof(ThreeLoopGainAnchor)`).
//
// @req SR-CTL-TLGAIN-TABLE-001 — J-GS.1.2 / GAIN_SCHEDULING_PLAN §3

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/common/assert.hpp"  // JIHAD_ASSERT — bounds fail-stop (Rule #12)

namespace jihad::control {

// ---------------------------------------------------------------------------
// Endianness lock (AGENTS.md Rule #21 — wire format).
//
// Mirrors the JGTB guard in gain_table.hpp: every supported flight
// target is little-endian, so the loader never byte-swaps. A port to
// a big-endian host must add a swap layer in three_loop_gain_table.cpp
// BEFORE this header compiles — failing loud at build time beats a
// silent on-disk format mismatch caught late by the 4-axis parity
// gate.
// ---------------------------------------------------------------------------
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__)
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
              "JTLS three-loop gain-table format is endian-locked "
              "little-endian; add a byte-swap layer before targeting a "
              "big-endian host.");
#endif

// ---------------------------------------------------------------------------
// Format constants — version + magic.
//
// 'JTLS' little-endian byte order ⇒ 0x53 'S', 0x4C 'L', 0x54 'T', 0x4A 'J'
// → uint32 = 0x534C544AU. Reads as "JTLS" in a hex dump because the
// LSB is written first on a little-endian disk.
// ---------------------------------------------------------------------------
inline constexpr std::uint32_t THREE_LOOP_GAIN_TABLE_MAGIC = 0x534C544AU;
inline constexpr std::uint16_t THREE_LOOP_GAIN_TABLE_VERSION_MAJOR = 1;
inline constexpr std::uint16_t THREE_LOOP_GAIN_TABLE_VERSION_MINOR = 0;

// ---------------------------------------------------------------------------
// File header — written once at offset 0.
//
// Layout matches GainTableHeader (32 bytes) so a future combined boot
// loader can probe the magic, then route to the appropriate decoder.
// The two `reserved*` fields stand in for the JGTB state_dim/input_dim
// — three-loop has no matrix dims, so they MUST be zero in v1.
// ---------------------------------------------------------------------------
struct ThreeLoopGainTableHeader {
    std::uint32_t magic;              // THREE_LOOP_GAIN_TABLE_MAGIC ('JTLS')
    std::uint16_t version_major;      // THREE_LOOP_GAIN_TABLE_VERSION_MAJOR
    std::uint16_t version_minor;      // THREE_LOOP_GAIN_TABLE_VERSION_MINOR
    std::uint16_t reserved0;          // 0 in v1 (was JGTB state_dim — N/A here)
    std::uint16_t reserved1;          // 0 in v1 (was JGTB input_dim — N/A here)
    std::uint32_t mach_count;         // length of the Mach axis (≥ 1)
    std::uint32_t altitude_count;     // length of the altitude axis (≥ 1)
    std::uint32_t anchor_count;       // mach_count * altitude_count
    std::uint32_t anchor_size_bytes;  // sizeof(ThreeLoopGainAnchor) — fwd-compat
    std::uint32_t reserved2;          // 0 (padding to 32 bytes)
};
static_assert(sizeof(ThreeLoopGainTableHeader) == 32,
              "ThreeLoopGainTableHeader must be exactly 32 bytes — on-disk "
              "format. Mirrors GainTableHeader layout.");
static_assert(alignof(ThreeLoopGainTableHeader) <= 8,
              "ThreeLoopGainTableHeader must respect 8-byte alignment on "
              "Cortex-M7");

// ---------------------------------------------------------------------------
// Per-anchor record — one entry per (mach, altitude) design point.
//
// Field order is deliberate so the on-disk layout matches the natural
// double-aligned record without padding holes:
//   mach          8 bytes
//   altitude_m    8 bytes
//   k_a           8 bytes  ── outer (acceleration) loop proportional gain
//   k_q           8 bytes  ── middle (rate) loop proportional gain
//   k_d           8 bytes  ── inner (damping) loop gain
//   k_roll        8 bytes  ── roll-axis rate damper gain
//   moment_max    24 bytes ── per-axis saturation (roll, pitch, yaw)
//   total         72 bytes  (locked by static_assert below)
//
// Size rationale: a 50-anchor schedule is 32 + 50*72 + 4 = 3 636 bytes,
// roughly an order of magnitude smaller than the LQR equivalent
// (22 KB). Three-loop is the cheap-and-cheerful tactical option.
// ---------------------------------------------------------------------------
struct ThreeLoopGainAnchor {
    double mach;
    double altitude_m;
    double k_a;
    double k_q;
    double k_d;
    double k_roll;
    double moment_max[3];  // roll, pitch, yaw — matches
                            // ThreeLoopAutopilotParams::moment_max
};
static_assert(sizeof(ThreeLoopGainAnchor) == 8 + 8 + 8 + 8 + 8 + 8 + 24,
              "ThreeLoopGainAnchor on-disk size locked");
static_assert(sizeof(ThreeLoopGainAnchor) == 72, "expected 72 bytes / anchor");
static_assert(alignof(ThreeLoopGainAnchor) <= 8,
              "ThreeLoopGainAnchor must respect 8-byte alignment on Cortex-M7");

// ---------------------------------------------------------------------------
// File footer — written after the last anchor.
// ---------------------------------------------------------------------------
struct ThreeLoopGainTableFooter {
    std::uint32_t crc32;
};
static_assert(sizeof(ThreeLoopGainTableFooter) == 4,
              "ThreeLoopGainTableFooter must be exactly 4 bytes — on-disk "
              "format");

// ---------------------------------------------------------------------------
// Loader result codes.
//
// noexcept loader — bad inputs surface as enum values, never thrown.
// AGENTS.md Rule #8 (mcu = no exceptions) is the gating constraint.
//
// Numerically stable: callers may pin to integer values in audit logs.
// Adding a new value is fine; renumbering or removing existing ones is
// a breaking change.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding ThreeLoopGainTableLoadResult requires:
//   - three_loop_gain_table.cpp load() switch + names
//   - py_glue host-side wrapper exception mapping
//   - test_three_loop_gain_table.cpp + scheduler tests
//   - DAL B reviewer pass (audit-log stable values; renumber = breaking)
// Rationale: mirrors GainTableLoadResult taxonomy for classical three-
// loop gains. Same loader failure taxonomy reused intentionally for
// operator consistency. A new value = new validation failure mode.
enum class ThreeLoopGainTableLoadResult : std::uint8_t {
    Ok = 0,
    TooSmall = 1,         // byte buffer < header + footer
    BadMagic = 2,         // first 4 bytes != 'JTLS'
    BadVersion = 3,       // version_major != expected
    BadAnchorCount = 4,   // anchor_count != mach_count * altitude_count, OR
                          // either axis count is zero
    BadAnchorSize = 5,    // anchor_size_bytes < sizeof(ThreeLoopGainAnchor)
    BadCrc = 6,           // CRC32 mismatch
    LengthMismatch = 7,   // buffer length != header + N*anchor_size + footer
};

// ---------------------------------------------------------------------------
// View struct returned by load_three_loop_gain_table on success.
//
// All pointers alias INTO the caller's byte buffer — the caller MUST
// keep the buffer alive as long as the view is in use. No allocation,
// no copy. On STM32H7 the buffer is a read-only Flash mapping; the
// view's pointers stay valid forever after boot.
// ---------------------------------------------------------------------------
struct ThreeLoopGainTableView {
    const ThreeLoopGainTableHeader* header = nullptr;
    const ThreeLoopGainAnchor* anchors = nullptr;  // header->anchor_count entries
    std::uint32_t stored_crc = 0;                  // for diagnostics

    // O(1) anchor lookup by grid index. Grid bounds are a fail-stop
    // (Rule #12 / #28) — an out-of-range index is a caller logic bug,
    // not a recoverable runtime condition: host build throws via
    // JIHAD_ASSERT (caught at the test/factory boundary), ARM STRICT
    // traps → watchdog. NOT noexcept: the host fail-stop leg throws,
    // and a throw inside a noexcept function would trip -Wterminate
    // under -Werror (same shape as GainTableView::at).
    const ThreeLoopGainAnchor& at(std::uint32_t i_mach,
                                   std::uint32_t i_alt) const {
        JIHAD_ASSERT(header != nullptr);
        JIHAD_ASSERT(i_mach < header->mach_count);
        JIHAD_ASSERT(i_alt < header->altitude_count);
        return anchors[i_mach * header->altitude_count + i_alt];
    }
};

// ---------------------------------------------------------------------------
// load_three_loop_gain_table — validate header + CRC, populate the view.
//
// On failure the view is left zero-initialised. The function NEVER
// throws and NEVER allocates; on the mcu profile it compiles to a
// tight straight-line routine the linker can place anywhere.
//
// CRC algorithm: IEEE 802.3 polynomial 0xEDB88320, init/final
// 0xFFFFFFFF — reuses `jihad::control::crc32_ieee` declared in
// jihad/control/gain_table.hpp (single source of truth, Rule #23).
// ---------------------------------------------------------------------------
[[nodiscard]] ThreeLoopGainTableLoadResult load_three_loop_gain_table(
    const std::uint8_t* bytes,
    std::size_t len,
    ThreeLoopGainTableView* out) noexcept;

}  // namespace jihad::control
