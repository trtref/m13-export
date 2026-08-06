/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/control/q_normalised_three_loop_gain_table.hpp — packed binary
// gain-table format for the **q-normalised** Garnell three-loop autopilot
// (Phase C of the q-normalised rollout — GAIN_SCHEDULING_PLAN §10 +
// docs/Q_NORMALISED_SCHEDULER_DESIGN.md).
//
// Sibling of jihad/control/three_loop_gain_table.hpp ('JTLS') — same
// per-anchor footprint (72 bytes), same header layout (32 bytes), same
// row-major ordering, same little-endian discipline. The ONLY differences
// are SEMANTIC, not BINARY:
//
//   * Magic word is 'JTLQ' (0x514C544AU) instead of 'JTLS', so the
//     embedded loader can fail-loud when the wrong table type is fed
//     into the wrong scheduler (Rule #13 — `Q_NormalisedThreeLoopScheduler`
//     consumes JTLQ; the classical `ThreeLoopScheduler` consumes JTLS;
//     a mix-up is detected at the magic check, never reaches the gains).
//   * Per-anchor fields hold q-INVARIANT factors:
//
//       k_a_star    = K_a    * q_design (units: physical gain · Pa)
//       k_q_star    = K_q    * q_design
//       k_d_star    = K_d    * q_design
//       k_roll_star = K_roll * q_design
//       moment_max_star = moment_max * q_design (per-axis: roll, pitch, yaw)
//
//     The runtime recovers the physical gain by a single divide:
//
//       K_* = k_*_star / max(q_dynamic_pa, q_floor)
//
//     See `jihad::gnc::QNormalisedThreeLoopScheduler::params_at` for
//     the consumer side. Storing the q-invariant factor flattens the
//     schedule by ~50× across cruise / SAM / SRBM / HGV envelopes so
//     adjacent-anchor differences stop tripping the Lipschitz CI gate
//     (the root cause that motivated H2-POC's q-normalised refactor).
//
// **Why mirror the JTLS layout byte-for-byte?** A future combined boot
// loader can probe the magic word and route to the appropriate decoder
// — no duplicated framing logic, no separate length-arithmetic path.
// The single-pass validator in `q_normalised_three_loop_gain_table.cpp`
// is a copy of the JTLS loader with the magic / version constants
// substituted; the CRC32 routine is `jihad::control::crc32_ieee` reused
// from `gain_table.cpp` (Rule #23 — single source of truth for the
// IEEE 802.3 polynomial, init/final XOR, and per-byte reflection).
//
// **Versioning** (same policy as JTLS / JGTB):
//   * major bump → breaking change. Loader REJECTS with BadVersion.
//   * minor bump → additive only (e.g. new optional anchor field via
//                  `anchor_size_bytes > sizeof(QNormalisedThreeLoopGainAnchor)`).
//
// **Layout** (little-endian throughout — STM32H7 + RPi + Linux x86 are
// all little-endian, no byte-swap path):
//
//   ┌──────────────────────────────────────────────────────────────┐
//   │ QNormalisedThreeLoopGainTableHeader (32 bytes)               │
//   ├──────────────────────────────────────────────────────────────┤
//   │ QNormalisedThreeLoopGainAnchor[0] (72 bytes — mach + alt +   │
//   │                                    4 q-invariant gains +     │
//   │                                    3-axis moment_max_star)   │
//   │   ...                                                        │
//   │ QNormalisedThreeLoopGainAnchor[N-1]                          │
//   ├──────────────────────────────────────────────────────────────┤
//   │ QNormalisedThreeLoopGainTableFooter (4 bytes — CRC32 of      │
//   │                                       header+anchors)        │
//   └──────────────────────────────────────────────────────────────┘
//
// Anchor ordering: row-major (mach outer, altitude inner) — identical
// to the JTLS / JGTB convention, so `anchors[i_mach * altitude_count
// + i_alt]` is the same offset formula. Bit-exact round-trip is required
// by R2 4-axis parity (AGENTS.md §2) for the q-normalised pathway too.
//
// @req SR-CTL-Q-NORMALISED-TABLE-001 — J-GS.QNORM.C
//   (placeholder SR; formal registration in `docs/system/SRS.yaml`
//   happens with the Phase D controller wire-up, tracked in
//   `MOCK_DEBT::gain-schedule-q-normalised-scheduler`).

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/common/assert.hpp"  // JIHAD_ASSERT — bounds fail-stop (Rule #12)
#include "jihad/control/gain_table.hpp"  // crc32_ieee — shared (Rule #23)

namespace jihad::control {

// ---------------------------------------------------------------------------
// Endianness lock (AGENTS.md Rule #21 — wire format).
//
// Mirrors the JTLS / JGTB guard: every supported flight target is
// little-endian, so the loader never byte-swaps. A port to a big-endian
// host must add a swap layer in q_normalised_three_loop_gain_table.cpp
// BEFORE this header compiles — failing loud at build time beats a
// silent on-disk format mismatch caught late by the 4-axis parity
// gate.
// ---------------------------------------------------------------------------
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__)
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
              "JTLQ q-normalised three-loop gain-table format is endian-locked "
              "little-endian; add a byte-swap layer before targeting a "
              "big-endian host.");
#endif

// ---------------------------------------------------------------------------
// Format constants — version + magic.
//
// 'JTLQ' little-endian byte order ⇒ 0x4A 'J', 0x54 'T', 0x4C 'L', 0x51 'Q'
// → uint32 = 0x514C544AU. Reads as "JTLQ" in a hex dump because the
// LSB is written first on a little-endian disk.
// ---------------------------------------------------------------------------
inline constexpr std::uint32_t Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC = 0x514C544AU;
inline constexpr std::uint16_t Q_NORMALISED_THREE_LOOP_VERSION_MAJOR = 1;
inline constexpr std::uint16_t Q_NORMALISED_THREE_LOOP_VERSION_MINOR = 0;

// ---------------------------------------------------------------------------
// File header — written once at offset 0.
//
// Layout matches GainTableHeader / ThreeLoopGainTableHeader (32 bytes)
// so a future combined boot loader can probe the magic, then route to
// the appropriate decoder. The two `reserved*` fields stand in for the
// JGTB state_dim/input_dim — three-loop (classical OR q-normalised)
// has no matrix dims, so they MUST be zero in v1.
// ---------------------------------------------------------------------------
struct QNormalisedThreeLoopGainTableHeader {
    std::uint32_t magic;              // Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC ('JTLQ')
    std::uint16_t version_major;      // Q_NORMALISED_THREE_LOOP_VERSION_MAJOR
    std::uint16_t version_minor;      // Q_NORMALISED_THREE_LOOP_VERSION_MINOR
    std::uint16_t reserved0;          // 0 in v1 (was JGTB state_dim — N/A here)
    std::uint16_t reserved1;          // 0 in v1 (was JGTB input_dim — N/A here)
    std::uint32_t mach_count;         // length of the Mach axis (≥ 1)
    std::uint32_t altitude_count;     // length of the altitude axis (≥ 1)
    std::uint32_t anchor_count;       // mach_count * altitude_count
    std::uint32_t anchor_size_bytes;  // sizeof(QNormalisedThreeLoopGainAnchor) — fwd-compat
    std::uint32_t reserved2;          // 0 (padding to 32 bytes)
};
static_assert(sizeof(QNormalisedThreeLoopGainTableHeader) == 32,
              "QNormalisedThreeLoopGainTableHeader must be exactly 32 bytes — "
              "on-disk format. Mirrors GainTableHeader + ThreeLoopGainTableHeader.");
static_assert(alignof(QNormalisedThreeLoopGainTableHeader) <= 8,
              "QNormalisedThreeLoopGainTableHeader must respect 8-byte alignment "
              "on Cortex-M7");

// ---------------------------------------------------------------------------
// Per-anchor record — one entry per (mach, altitude) design point.
//
// Field order matches `ThreeLoopGainAnchor` byte-for-byte (so a future
// combined parser can share offset arithmetic), but SEMANTICALLY each
// scalar carries the q-invariant factor `K_* * q_design` rather than
// the physical gain. Units in the comment are physical gain · Pa.
//
//   mach              8 bytes
//   altitude_m        8 bytes
//   k_a_star          8 bytes  ── q-invariant outer (acceleration) loop
//   k_q_star          8 bytes  ── q-invariant middle (rate) loop
//   k_d_star          8 bytes  ── q-invariant inner (damping) loop
//   k_roll_star       8 bytes  ── q-invariant roll-axis damper
//   moment_max_star   24 bytes ── q-invariant per-axis saturation (roll/pitch/yaw)
//   total             72 bytes  (locked by static_assert below)
//
// Size rationale: identical to JTLS — a 50-anchor schedule is 32 + 50*72 + 4
// = 3 636 bytes (~3.6 KB), comfortably inside any boot-time copy budget.
// ---------------------------------------------------------------------------
struct QNormalisedThreeLoopGainAnchor {
    double mach;
    double altitude_m;
    double k_a_star;           // = K_a    * q_design (rad·s·Pa / (m·s²))
    double k_q_star;           // = K_q    * q_design (N·m·Pa / (rad/s))
    double k_d_star;           // = K_d    * q_design (N·m·Pa / (rad/s))
    double k_roll_star;        // = K_roll * q_design (N·m·Pa / (rad/s))
    double moment_max_star[3]; // = moment_max * q_design (roll, pitch, yaw)
                                // — recovered at query time by / q_dynamic_pa.
};
static_assert(sizeof(QNormalisedThreeLoopGainAnchor) == 8 + 8 + 8 + 8 + 8 + 8 + 24,
              "QNormalisedThreeLoopGainAnchor on-disk size locked");
static_assert(sizeof(QNormalisedThreeLoopGainAnchor) == 72,
              "expected 72 bytes / anchor (mirrors ThreeLoopGainAnchor)");
static_assert(alignof(QNormalisedThreeLoopGainAnchor) <= 8,
              "QNormalisedThreeLoopGainAnchor must respect 8-byte alignment "
              "on Cortex-M7");

// ---------------------------------------------------------------------------
// File footer — written after the last anchor.
// ---------------------------------------------------------------------------
struct QNormalisedThreeLoopGainTableFooter {
    std::uint32_t crc32;
};
static_assert(sizeof(QNormalisedThreeLoopGainTableFooter) == 4,
              "QNormalisedThreeLoopGainTableFooter must be exactly 4 bytes "
              "— on-disk format");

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
// CLOSED-ENUM (Rule #24): adding QNormalisedThreeLoopLoadResult requires:
//   - q_normalised_three_loop_gain_table.cpp load() switch + names
//   - py_glue host-side wrapper exception mapping
//   - test_q_normalised_three_loop_gain_table.cpp + scheduler tests
//   - DAL B reviewer pass (audit-log stable values; renumber = breaking)
// Rationale: mirrors GainTableLoadResult taxonomy for q-normalised
// three-loop gains. Same loader failure taxonomy reused intentionally
// for operator consistency. A new value = new validation failure mode.
enum class QNormalisedThreeLoopLoadResult : std::uint8_t {
    Ok = 0,
    TooSmall = 1,         // byte buffer < header + footer
    BadMagic = 2,         // first 4 bytes != 'JTLQ'
    BadVersion = 3,       // version_major != expected
    BadAnchorCount = 4,   // anchor_count != mach_count * altitude_count, OR
                          // either axis count is zero
    BadAnchorSize = 5,    // anchor_size_bytes < sizeof(QNormalisedThreeLoopGainAnchor)
    BadCrc = 6,           // CRC32 mismatch
    LengthMismatch = 7,   // buffer length != header + N*anchor_size + footer
};

// ---------------------------------------------------------------------------
// View struct returned by load_q_normalised_three_loop_gain_table on success.
//
// All pointers alias INTO the caller's byte buffer — the caller MUST
// keep the buffer alive as long as the view is in use. No allocation,
// no copy. On STM32H7 the buffer is a read-only Flash mapping; the
// view's pointers stay valid forever after boot.
// ---------------------------------------------------------------------------
struct QNormalisedThreeLoopGainTableView {
    const QNormalisedThreeLoopGainTableHeader* header = nullptr;
    const QNormalisedThreeLoopGainAnchor* anchors = nullptr;  // header->anchor_count entries
    std::uint32_t stored_crc = 0;                              // for diagnostics

    // O(1) anchor lookup by grid index. Grid bounds are a fail-stop
    // (Rule #12 / #28) — an out-of-range index is a caller logic bug,
    // not a recoverable runtime condition: host build throws via
    // JIHAD_ASSERT (caught at the test/factory boundary), ARM STRICT
    // traps → watchdog. NOT noexcept: the host fail-stop leg throws,
    // and a throw inside a noexcept function would trip -Wterminate
    // under -Werror (same shape as ThreeLoopGainTableView::at).
    const QNormalisedThreeLoopGainAnchor& at(std::uint32_t i_mach,
                                              std::uint32_t i_alt) const {
        JIHAD_ASSERT(header != nullptr);
        JIHAD_ASSERT(i_mach < header->mach_count);
        JIHAD_ASSERT(i_alt < header->altitude_count);
        return anchors[i_mach * header->altitude_count + i_alt];
    }
};

// ---------------------------------------------------------------------------
// load_q_normalised_three_loop_gain_table — validate header + CRC,
// populate the view.
//
// On failure the view is left zero-initialised. The function NEVER
// throws and NEVER allocates; on the mcu profile it compiles to a
// tight straight-line routine the linker can place anywhere.
//
// CRC algorithm: IEEE 802.3 polynomial 0xEDB88320, init/final
// 0xFFFFFFFF — reuses `jihad::control::crc32_ieee` declared in
// jihad/control/gain_table.hpp (single source of truth, Rule #23).
// ---------------------------------------------------------------------------
[[nodiscard]] QNormalisedThreeLoopLoadResult load_q_normalised_three_loop_gain_table(
    const std::uint8_t* bytes,
    std::size_t len,
    QNormalisedThreeLoopGainTableView* out) noexcept;

}  // namespace jihad::control
