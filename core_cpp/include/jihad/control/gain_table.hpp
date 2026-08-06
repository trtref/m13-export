/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/control/gain_table.hpp — packed binary gain-table format (R7.3.2).
//
// The flight binary cannot afford a JSON parser (exceptions banned by
// AGENTS.md Rule #8, heap pressure forbidden by the mcu profile). This
// header defines a POD layout that lets the loader pull the signed
// vehicle/model identity, synthesis contract, and per-anchor
// (Mach, altitude, K, P, A, B, moment limits) from a flat byte blob with
// zero allocation and bounded validation.
//
// Layout (little-endian throughout — STM32H7 + RPi + Linux x86 all
// match, no byte-swapping required):
//
//   ┌──────────────────────────────────────────────────────────┐
//   │ GainTableHeader   (160 bytes, see struct below)          │
//   ├──────────────────────────────────────────────────────────┤
//   │ GainTableAnchor[0]   (904 bytes — point model + gains)     │
//   │ GainTableAnchor[1]                                       │
//   │   ...                                                    │
//   │ GainTableAnchor[N-1]                                     │
//   ├──────────────────────────────────────────────────────────┤
//   │ GainTableFooter   (4 bytes — CRC32 of header + anchors)  │
//   └──────────────────────────────────────────────────────────┘
//
// CRC algorithm: IEEE 802.3 polynomial 0xEDB88320 with init 0xFFFFFFFF
// and final XOR 0xFFFFFFFF (same as zlib.crc32 / Ethernet / PNG).
// Computed over [start of header, end of last anchor) — the footer
// itself is excluded.
//
// Anchor ordering: row-major (mach outer, altitude inner) so
//
//   anchors[i_mach * altitude_count + i_alt]
//
// retrieves a single design point in O(1). This is the same ordering
// the JSON writer (R7.3.1) uses, so the JSON ↔ binary round-trip is a
// straight row-major copy of the matrices.
//
// Version 2 is intentionally breaking.  A v1 table contained only K/P, so it
// could not prove which vehicle/model/units/frames/limits had been signed.
// The v2 loader requires an exact record size and rejects every legacy table.
//
// @req SR-CTL-GAIN-TABLE-002 — R7.3.2 / P1c.2

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/common/assert.hpp"  // JIHAD_ASSERT — bounds fail-stop (Rule #12)

namespace jihad::control {

// ---------------------------------------------------------------------------
// Format constants.
// ---------------------------------------------------------------------------

// Endianness lock (AGENTS.md Rule #21 — wire format). The on-disk layout is
// little-endian throughout (see the file-header comment): STM32H7 Cortex-M7,
// x86-64, ARM64/RPi all match, so the loader never byte-swaps. A port to a
// hypothetical big-endian target must add a swap layer in gain_table.cpp
// BEFORE this compiles — failing loud at build time beats a silent on-disk
// format mismatch caught late by the 4-axis parity gate.
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__)
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
              "JGTB gain-table wire format is endian-locked little-endian; "
              "add a byte-swap layer before targeting a big-endian host.");
#endif

// 'JGTB' = 0x42 'B', 0x54 'T', 0x47 'G', 0x4A 'J' in little-endian.
inline constexpr std::uint32_t GAIN_TABLE_MAGIC = 0x4254474AU;
inline constexpr std::uint16_t GAIN_TABLE_VERSION_MAJOR = 2;
inline constexpr std::uint16_t GAIN_TABLE_VERSION_MINOR = 0;

// State / input dimensions of the attitude regulator. Hard-coded
// because the LqrController itself is hard-coded to 6 state and
// 3 inputs — a different controller would carry its own table type.
inline constexpr std::uint16_t GAIN_TABLE_STATE_DIM = 6;
inline constexpr std::uint16_t GAIN_TABLE_INPUT_DIM = 3;
inline constexpr std::uint32_t GAIN_TABLE_FLAG_INCLUDE_AERO_STIFFNESS = 1U;
inline constexpr std::uint32_t GAIN_TABLE_ALLOWED_DESIGN_FLAGS =
    GAIN_TABLE_FLAG_INCLUDE_AERO_STIFFNESS;

// ---------------------------------------------------------------------------
// File header — written once at offset 0.
// ---------------------------------------------------------------------------
enum class GainTableUnit : std::uint16_t {
    Radian = 1,
    RadianPerSecond = 2,
    NewtonMetre = 3,
};

enum class GainTableFrame : std::uint16_t {
    BodyFrd = 1,
};

enum class GainTableDiscretization : std::uint16_t {
    ForwardEuler = 1,
};

enum class GainTableStateOrder : std::uint16_t {
    AttitudeErrorThenBodyRate = 1,
};

enum class GainTableScheduleAxes : std::uint16_t {
    MachThenAltitudeM = 1,
};

struct GainTableHeader {
    std::uint32_t magic;              // GAIN_TABLE_MAGIC ('JGTB')
    std::uint16_t version_major;      // GAIN_TABLE_VERSION_MAJOR
    std::uint16_t version_minor;      // GAIN_TABLE_VERSION_MINOR
    std::uint16_t state_dim;          // GAIN_TABLE_STATE_DIM (6)
    std::uint16_t input_dim;          // GAIN_TABLE_INPUT_DIM (3)
    std::uint32_t mach_count;         // length of the Mach axis (≥ 1)
    std::uint32_t altitude_count;     // length of the altitude axis (≥ 1)
    std::uint32_t anchor_count;       // mach_count * altitude_count
    std::uint32_t anchor_size_bytes;  // must equal sizeof(GainTableAnchor)
    std::uint32_t design_flags;       // GAIN_TABLE_FLAG_* synthesis choices
    double design_dt_s;               // discrete model/control period
    std::uint8_t design_source_sha256[32]; // canonical source-set digest
    char vehicle_id[64];              // NUL-terminated catalog/preset id
    std::uint16_t attitude_unit;       // GainTableUnit::Radian
    std::uint16_t rate_unit;           // GainTableUnit::RadianPerSecond
    std::uint16_t input_unit;          // GainTableUnit::NewtonMetre
    std::uint16_t state_frame;         // GainTableFrame::BodyFrd
    std::uint16_t input_frame;         // GainTableFrame::BodyFrd
    std::uint16_t discretization;      // GainTableDiscretization::ForwardEuler
    std::uint16_t state_order;         // GainTableStateOrder
    std::uint16_t schedule_axes;       // GainTableScheduleAxes
    double design_delta_max_rad;       // fin deflection used for moment limits
};
static_assert(sizeof(GainTableHeader) == 160,
              "GainTableHeader must be exactly 160 bytes — on-disk format");
static_assert(alignof(GainTableHeader) <= 8,
              "GainTableHeader must respect 8-byte alignment on Cortex-M7");

// ---------------------------------------------------------------------------
// Per-anchor record — one entry per (mach, altitude) design point.
//
// Storage order is row-major and matches the JSON writer (R7.3.1) so the
// JSON <-> binary round-trip preserves every matrix value exactly:
//   mach        8 bytes   (double)
//   altitude_m  8 bytes   (double)
//   K/P         144 + 288 bytes
//   A/B         288 + 144 bytes (the exact per-point discrete plant)
//   moment_max  3 * 8 = 24 bytes (runtime saturation contract)
//   total       904 bytes  (locked by the static_assert below)
//
// Size rationale: a 50-anchor table is 45 364 bytes including header/CRC,
// materially smaller than its self-describing JSON counterpart — the reason the
// flight binary ships the packed form instead of parsing JSON at boot.
// ---------------------------------------------------------------------------
struct GainTableAnchor {
    double mach;
    double altitude_m;
    double K[GAIN_TABLE_INPUT_DIM][GAIN_TABLE_STATE_DIM];  // 3 × 6
    double P[GAIN_TABLE_STATE_DIM][GAIN_TABLE_STATE_DIM];  // 6 × 6
    double A[GAIN_TABLE_STATE_DIM][GAIN_TABLE_STATE_DIM];  // 6 × 6
    double B[GAIN_TABLE_STATE_DIM][GAIN_TABLE_INPUT_DIM];  // 6 × 3
    double moment_max_nm[GAIN_TABLE_INPUT_DIM];            // roll/pitch/yaw
};
static_assert(sizeof(GainTableAnchor) == 8 + 8 + 144 + 288 + 288 + 144 + 24,
              "GainTableAnchor on-disk size locked");
static_assert(sizeof(GainTableAnchor) == 904, "expected 904 bytes / anchor");
static_assert(alignof(GainTableAnchor) <= 8,
              "GainTableAnchor must respect 8-byte alignment on Cortex-M7");

// ---------------------------------------------------------------------------
// File footer — written after the last anchor.
// ---------------------------------------------------------------------------
struct GainTableFooter {
    std::uint32_t crc32;
};
static_assert(sizeof(GainTableFooter) == 4,
              "GainTableFooter must be exactly 4 bytes — on-disk format");

// ---------------------------------------------------------------------------
// Loader result codes.
//
// noexcept loader — bad inputs surface as enum values, never thrown.
// AGENTS.md Rule #8 (mcu = no exceptions) is the gating constraint;
// the host-side wrapper in py_glue may upgrade these to exceptions
// for ergonomic test code.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding GainTableLoadResult requires:
//   - gain_table.cpp load() switch branch + diagnostic name table
//   - py_glue host-side wrapper exception mapping
//   - test_gain_table.cpp + downstream LQR scheduler tests
//   - DAL B reviewer pass (audit-log stable values; renumber = breaking)
// Rationale: these values exhaust the binary gain-table loader failure
// taxonomy (size / magic / version / dimensions / anchor count / anchor
// size / CRC / length / Ok). Numeric values are stable for audit logs.
// A new value = new validation failure mode with its own contract.
enum class GainTableLoadResult : std::uint8_t {
    Ok = 0,
    TooSmall = 1,         // byte buffer < header + footer
    BadMagic = 2,         // first 4 bytes != 'JGTB'
    BadVersion = 3,       // version_major != expected
    BadDimensions = 4,    // state_dim / input_dim mismatch
    BadAnchorCount = 5,   // anchor_count != mach_count * altitude_count
    BadAnchorSize = 6,    // anchor_size_bytes != sizeof(GainTableAnchor)
    BadCrc = 7,           // CRC32 mismatch
    LengthMismatch = 8,   // buffer length != expected (header + N*anchor + footer)
    BadMetadata = 9,      // identity / source / unit / frame / dt contract invalid
    BadAnchor = 10,       // non-finite model/gain or non-positive moment limit
};

// ---------------------------------------------------------------------------
// View struct returned by load_gain_table on success.
//
// All pointers alias INTO the caller's byte buffer — the caller MUST
// keep the buffer alive as long as the view is in use. No allocation,
// no copy. The buffer is expected to be in Flash on STM32H7 (read-
// only mapping), so the view's pointers stay valid forever after
// boot.
// ---------------------------------------------------------------------------
struct GainTableView {
    const GainTableHeader* header = nullptr;
    const GainTableAnchor* anchors = nullptr;      // header->anchor_count entries
    std::uint32_t stored_crc = 0;                  // for diagnostics

    // O(1) anchor lookup by grid index. The grid bounds are enforced as a
    // fail-stop (AGENTS.md Rule #12 / #28): an out-of-range index is a caller
    // logic bug, not a recoverable runtime condition, so it halts — host build
    // throws via JIHAD_ASSERT (caught at the test/factory boundary), ARM STRICT
    // traps → watchdog. NOT noexcept: the host fail-stop leg throws, and a
    // throw inside a noexcept function would trip -Wterminate under -Werror.
    const GainTableAnchor& at(std::uint32_t i_mach, std::uint32_t i_alt) const {
        JIHAD_ASSERT(header != nullptr);
        JIHAD_ASSERT(i_mach < header->mach_count);
        JIHAD_ASSERT(i_alt < header->altitude_count);
        return anchors[i_mach * header->altitude_count + i_alt];
    }
};

// ---------------------------------------------------------------------------
// CRC32 — IEEE 802.3 polynomial 0xEDB88320, init/final 0xFFFFFFFF.
// noexcept, no allocation, no dependency. Suitable for both host
// tests and on-device boot self-test.
// ---------------------------------------------------------------------------
std::uint32_t crc32_ieee(const std::uint8_t* data, std::size_t len) noexcept;

// ---------------------------------------------------------------------------
// load_gain_table — validate header + CRC, populate the view.
//
// On failure the view is left zero-initialised. The function NEVER
// throws and NEVER allocates; on the mcu profile it compiles to a
// tight straight-line routine that the linker can place anywhere.
// ---------------------------------------------------------------------------
[[nodiscard]] GainTableLoadResult load_gain_table(const std::uint8_t* bytes,
                                    std::size_t len,
                                    GainTableView* out) noexcept;

}  // namespace jihad::control
