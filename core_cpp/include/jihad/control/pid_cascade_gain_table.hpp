/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/control/pid_cascade_gain_table.hpp — packed binary gain-table
// format for the PID-cascade autopilot (J-R-CTRL-1-WIRE-pid-cascade).
//
// Sibling of jihad/control/three_loop_gain_table.hpp ('JTLS') and
// jihad/control/gain_table.hpp ('JGTB'). This header defines the 'JPID'
// format consumed by PidCascadeScheduler2D:
//
//   * PID-cascade gains are 12 scalars per anchor — the 9 inner rate-loop
//     PID gains (Kp/Ki/Kd for pitch, yaw, roll) + the 3 outer attitude-loop
//     proportional gains (K_att for pitch, yaw, roll) — so each anchor is
//     112 bytes (14 doubles: mach + altitude_m + 12 gains). A 50-anchor
//     schedule is 32 + 50*112 + 4 = 5 636 bytes, comfortably inside any
//     boot-time copy budget.
//   * The header layout is byte-compatible with `GainTableHeader` /
//     `ThreeLoopGainTableHeader` (same 32-byte footprint, same field
//     ordering) on purpose: a single boot loader implementation can read
//     any format by dispatching on the magic word. The two state/input
//     fields are reserved (`reserved0`, `reserved1`) because PID-cascade
//     gains are scalar — they stay zero in v1 so a future variant can
//     repurpose them additively (forward-compat).
//   * CRC32 (IEEE 802.3) reuses `jihad::control::crc32_ieee` from
//     gain_table.cpp (AGENTS.md Rule #23 — single source of truth for
//     the polynomial / init / final-XOR convention).
//
// Anchor field order MATCHES the `PidCascadeGainSet` column layout the
// in-memory `PidCascadeScheduler2D` packs (see
// jihad/gnc/pid_cascade_scheduler_2d.hpp), so a gain table imported from
// `tools/build_gain_schedule.py --controller pid-cascade` round-trips
// byte-for-byte through the wizard + back into the controller:
//
//   col 0:  Kp_rate_pitch   col 6:  Kp_rate_roll
//   col 1:  Ki_rate_pitch   col 7:  Ki_rate_roll
//   col 2:  Kd_rate_pitch   col 8:  Kd_rate_roll
//   col 3:  Kp_rate_yaw     col 9:  K_att_pitch
//   col 4:  Ki_rate_yaw     col 10: K_att_yaw
//   col 5:  Kd_rate_yaw     col 11: K_att_roll
//
// Layout (little-endian throughout — STM32H7 + RPi + Linux x86 are all
// little-endian, no byte-swap path):
//
//   ┌──────────────────────────────────────────────────────────────┐
//   │ PidCascadeGainTableHeader (32 bytes)                          │
//   ├──────────────────────────────────────────────────────────────┤
//   │ PidCascadeGainAnchor[0] (112 bytes — mach + alt + 12 gains)   │
//   │ PidCascadeGainAnchor[1]                                       │
//   │   ...                                                        │
//   │ PidCascadeGainAnchor[N-1]                                     │
//   ├──────────────────────────────────────────────────────────────┤
//   │ PidCascadeGainTableFooter (4 bytes — CRC32 of header+anchors) │
//   └──────────────────────────────────────────────────────────────┘
//
// Anchor ordering: row-major (mach outer, altitude inner) — identical to
// the JTLS / JGTB convention, so `anchors[i_mach * altitude_count + i_alt]`
// is the same offset formula. Bit-exact round-trip is required by R2
// 4-axis parity (AGENTS.md §2) for the PID-cascade pathway too.
//
// Versioning (same policy as JTLS / JGTB):
//   * major bump → breaking change. Loader REJECTS with BadVersion.
//   * minor bump → additive only (e.g. new optional anchor field via
//                  `anchor_size_bytes > sizeof(PidCascadeGainAnchor)`).
//
// @req SR-CTL-PIDGAIN-TABLE-001 — J-R-CTRL-1-WIRE-pid-cascade

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/common/assert.hpp"  // JIHAD_ASSERT — bounds fail-stop (Rule #12)

namespace jihad::control {

// ---------------------------------------------------------------------------
// Endianness lock (AGENTS.md Rule #21 — wire format).
//
// Mirrors the JGTB / JTLS guards: every supported flight target is
// little-endian, so the loader never byte-swaps. A port to a big-endian
// host must add a swap layer in pid_cascade_gain_table.cpp BEFORE this
// header compiles — failing loud at build time beats a silent on-disk
// format mismatch caught late by the 4-axis parity gate.
// ---------------------------------------------------------------------------
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__)
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
              "JPID PID-cascade gain-table format is endian-locked "
              "little-endian; add a byte-swap layer before targeting a "
              "big-endian host.");
#endif

// ---------------------------------------------------------------------------
// Format constants — version + magic.
//
// 'JPID' little-endian byte order ⇒ 0x44 'D', 0x49 'I', 0x50 'P', 0x4A 'J'
// → uint32 = 0x4449504AU. Reads as "JPID" in a hex dump because the LSB is
// written first on a little-endian disk.
// ---------------------------------------------------------------------------
inline constexpr std::uint32_t PID_CASCADE_GAIN_TABLE_MAGIC = 0x4449504AU;
inline constexpr std::uint16_t PID_CASCADE_GAIN_TABLE_VERSION_MAJOR = 1;
inline constexpr std::uint16_t PID_CASCADE_GAIN_TABLE_VERSION_MINOR = 0;

// Number of scheduled scalar gains per anchor (matches PidCascadeGainSet).
inline constexpr std::uint32_t PID_CASCADE_GAIN_COUNT = 12;

// ---------------------------------------------------------------------------
// File header — written once at offset 0.
//
// Layout matches GainTableHeader / ThreeLoopGainTableHeader (32 bytes) so a
// future combined boot loader can probe the magic, then route to the
// appropriate decoder. The two `reserved*` fields stand in for the JGTB
// state_dim/input_dim — PID-cascade gains are scalar, so they MUST be zero
// in v1.
// ---------------------------------------------------------------------------
struct PidCascadeGainTableHeader {
    std::uint32_t magic;              // PID_CASCADE_GAIN_TABLE_MAGIC ('JPID')
    std::uint16_t version_major;      // PID_CASCADE_GAIN_TABLE_VERSION_MAJOR
    std::uint16_t version_minor;      // PID_CASCADE_GAIN_TABLE_VERSION_MINOR
    std::uint16_t reserved0;          // 0 in v1 (was JGTB state_dim — N/A here)
    std::uint16_t reserved1;          // 0 in v1 (was JGTB input_dim — N/A here)
    std::uint32_t mach_count;         // length of the Mach axis (≥ 1)
    std::uint32_t altitude_count;     // length of the altitude axis (≥ 1)
    std::uint32_t anchor_count;       // mach_count * altitude_count
    std::uint32_t anchor_size_bytes;  // sizeof(PidCascadeGainAnchor) — fwd-compat
    std::uint32_t reserved2;          // 0 (padding to 32 bytes)
};
static_assert(sizeof(PidCascadeGainTableHeader) == 32,
              "PidCascadeGainTableHeader must be exactly 32 bytes — on-disk "
              "format. Mirrors GainTableHeader layout.");
static_assert(alignof(PidCascadeGainTableHeader) <= 8,
              "PidCascadeGainTableHeader must respect 8-byte alignment on "
              "Cortex-M7");

// ---------------------------------------------------------------------------
// Per-anchor record — one entry per (mach, altitude) design point.
//
// Field order is deliberate so the on-disk layout matches the natural
// double-aligned record without padding holes, AND matches the
// PidCascadeGainSet column order the in-memory scheduler packs:
//   mach            8 bytes
//   altitude_m      8 bytes
//   kp_rate_pitch   8 bytes  ─┐
//   ki_rate_pitch   8 bytes   │  inner rate-loop PID, pitch
//   kd_rate_pitch   8 bytes  ─┘
//   kp_rate_yaw     8 bytes  ─┐
//   ki_rate_yaw     8 bytes   │  inner rate-loop PID, yaw
//   kd_rate_yaw     8 bytes  ─┘
//   kp_rate_roll    8 bytes  ─┐
//   ki_rate_roll    8 bytes   │  inner rate-loop PID, roll
//   kd_rate_roll    8 bytes  ─┘
//   k_att_pitch     8 bytes  ─┐
//   k_att_yaw       8 bytes   │  outer attitude-loop P, per axis
//   k_att_roll      8 bytes  ─┘
//   total           112 bytes (locked by static_assert below)
// ---------------------------------------------------------------------------
struct PidCascadeGainAnchor {
    double mach;
    double altitude_m;
    double kp_rate_pitch;
    double ki_rate_pitch;
    double kd_rate_pitch;
    double kp_rate_yaw;
    double ki_rate_yaw;
    double kd_rate_yaw;
    double kp_rate_roll;
    double ki_rate_roll;
    double kd_rate_roll;
    double k_att_pitch;
    double k_att_yaw;
    double k_att_roll;
};
static_assert(sizeof(PidCascadeGainAnchor) ==
                  8 + 8 + static_cast<std::size_t>(PID_CASCADE_GAIN_COUNT) * 8,
              "PidCascadeGainAnchor on-disk size locked");
static_assert(sizeof(PidCascadeGainAnchor) == 112,
              "expected 112 bytes / anchor");
static_assert(alignof(PidCascadeGainAnchor) <= 8,
              "PidCascadeGainAnchor must respect 8-byte alignment on Cortex-M7");

// ---------------------------------------------------------------------------
// File footer — written after the last anchor.
// ---------------------------------------------------------------------------
struct PidCascadeGainTableFooter {
    std::uint32_t crc32;
};
static_assert(sizeof(PidCascadeGainTableFooter) == 4,
              "PidCascadeGainTableFooter must be exactly 4 bytes — on-disk "
              "format");

// ---------------------------------------------------------------------------
// Loader result codes.
//
// noexcept loader — bad inputs surface as enum values, never thrown.
// AGENTS.md Rule #8 (mcu = no exceptions) is the gating constraint.
//
// CLOSED-ENUM (Rule #24): adding PidCascadeGainTableLoadResult requires:
//   - pid_cascade_gain_table.cpp load() switch + names
//   - py_glue host-side wrapper exception mapping
//   - test_pid_cascade_gain_table.cpp + scheduler tests
//   - DAL B reviewer pass (audit-log stable values; renumber = breaking)
// Rationale: mirrors ThreeLoopGainTableLoadResult taxonomy for the PID-
// cascade gains. Same loader failure taxonomy reused intentionally for
// operator consistency. A new value = new validation failure mode.
// ---------------------------------------------------------------------------
enum class PidCascadeGainTableLoadResult : std::uint8_t {
    Ok = 0,
    TooSmall = 1,         // byte buffer < header + footer
    BadMagic = 2,         // first 4 bytes != 'JPID'
    BadVersion = 3,       // version_major != expected
    BadAnchorCount = 4,   // anchor_count != mach_count * altitude_count, OR
                          // either axis count is zero
    BadAnchorSize = 5,    // anchor_size_bytes < sizeof(PidCascadeGainAnchor)
    BadCrc = 6,           // CRC32 mismatch
    LengthMismatch = 7,   // buffer length != header + N*anchor_size + footer
};

// ---------------------------------------------------------------------------
// View struct returned by load_pid_cascade_gain_table on success.
//
// All pointers alias INTO the caller's byte buffer — the caller MUST keep
// the buffer alive as long as the view is in use. No allocation, no copy.
// On STM32H7 the buffer is a read-only Flash mapping; the view's pointers
// stay valid forever after boot.
// ---------------------------------------------------------------------------
struct PidCascadeGainTableView {
    const PidCascadeGainTableHeader* header = nullptr;
    const PidCascadeGainAnchor* anchors = nullptr;  // header->anchor_count entries
    std::uint32_t stored_crc = 0;                   // for diagnostics

    // O(1) anchor lookup by grid index. Grid bounds are a fail-stop
    // (Rule #12 / #28) — an out-of-range index is a caller logic bug,
    // not a recoverable runtime condition: host build throws via
    // JIHAD_ASSERT (caught at the test/factory boundary), ARM STRICT
    // traps → watchdog. NOT noexcept: the host fail-stop leg throws, and
    // a throw inside a noexcept function would trip -Wterminate under
    // -Werror (same shape as GainTableView::at / ThreeLoopGainTableView::at).
    const PidCascadeGainAnchor& at(std::uint32_t i_mach,
                                    std::uint32_t i_alt) const {
        JIHAD_ASSERT(header != nullptr);
        JIHAD_ASSERT(i_mach < header->mach_count);
        JIHAD_ASSERT(i_alt < header->altitude_count);
        return anchors[i_mach * header->altitude_count + i_alt];
    }
};

// ---------------------------------------------------------------------------
// load_pid_cascade_gain_table — validate header + CRC, populate the view.
//
// On failure the view is left zero-initialised. The function NEVER throws
// and NEVER allocates; on the mcu profile it compiles to a tight straight-
// line routine the linker can place anywhere.
//
// CRC algorithm: IEEE 802.3 polynomial 0xEDB88320, init/final 0xFFFFFFFF —
// reuses `jihad::control::crc32_ieee` declared in jihad/control/gain_table.hpp
// (single source of truth, Rule #23).
// ---------------------------------------------------------------------------
[[nodiscard]] PidCascadeGainTableLoadResult load_pid_cascade_gain_table(
    const std::uint8_t* bytes,
    std::size_t len,
    PidCascadeGainTableView* out) noexcept;

}  // namespace jihad::control