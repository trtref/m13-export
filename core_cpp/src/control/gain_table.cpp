// SPDX-License-Identifier: Apache-2.0
//
// Implementation of the gain-table binary loader. See
// jihad/control/gain_table.hpp for the format spec.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): The gain-table loader is how any DARE-derived
// controller (LQR today, future H∞ / LQG) consumes its offline-computed
// gains on the flight target — replaces the runtime Riccati solve that
// can never ship to mcu (no exceptions, no malloc, no Eigen JIT alloc).
//
// Design notes
// ============
//
// * No allocation, no exceptions, no STL containers — pure pointer
//   arithmetic + a couple of compile-time constants. This compiles
//   identically on host (Linux x86) and on arm-none-eabi-g++ with
//   `-fno-exceptions -fno-rtti -ffreestanding`.
// * The CRC32 routine uses the bit-bashing variant (no 256-entry
//   table) to save 1 KB of `.rodata` on the flight binary. A table-
//   driven variant would be ~4× faster but the gain table is loaded
//   ONCE at boot, so the wall-clock win is irrelevant.
// * The loader does not byte-swap. The file format declares little-
//   endian; every supported target (STM32H7 / Cortex-M4 / Linux x86 /
//   RPi aarch64) is little-endian natively. A future big-endian
//   target would need a swap layer here.
//
// @req SR-CTL-GAIN-TABLE-002

#include "jihad/control/gain_table.hpp"

#include <cmath>
#include <cstring>  // std::memcpy — needed for unaligned reads
#include <limits>

namespace jihad::control {

namespace {

// Read a little-endian uint32 from an unaligned byte pointer.
// `std::memcpy` is the canonical way to spell "I know this is unaligned"
// in C++ without invoking UB; the compiler emits a single MOV on
// Cortex-M7 + a single LDR on x86.
inline std::uint32_t read_u32_le(const std::uint8_t* p) noexcept {
    std::uint32_t v{};
    std::memcpy(&v, p, sizeof(v));
    return v;
}

}  // namespace

// ---------------------------------------------------------------------------
// CRC32 — IEEE 802.3 polynomial 0xEDB88320, init/final 0xFFFFFFFF.
//
// This is the same polynomial / convention as:
//   * zlib.crc32 (Python `zlib.crc32` / Java `CRC32`)
//   * PNG / Ethernet / gzip
//   * `crc32` from POSIX `cksum -o3`
//
// The bit-bashing inner loop avoids a 1 KiB lookup table. JGTB v2 is
// validated once during boot and never in the control tick; WCET remains a
// board-measured property rather than an estimate embedded in this source.
// ---------------------------------------------------------------------------
std::uint32_t crc32_ieee(const std::uint8_t* data, std::size_t len) noexcept {
    std::uint32_t crc = 0xFFFFFFFFU;
    for (std::size_t i = 0; i < len; ++i) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; ++bit) {
            // Branchless: subtract 1 from the LSB to get either
            // 0xFFFFFFFF (LSB was 1) or 0 (LSB was 0), then mask
            // the polynomial accordingly.
            std::uint32_t mask = -static_cast<std::int32_t>(crc & 1U);
            crc = (crc >> 1) ^ (0xEDB88320U & mask);
        }
    }
    return ~crc;
}

// ---------------------------------------------------------------------------
// load_gain_table — single-pass validation.
//
// The implementation rejects on the FIRST anomaly so the caller can
// surface a precise error to the operator. The view-out parameter is
// left zero-initialised on every failure path so the caller cannot
// accidentally consume partial data after a rejected load.
// ---------------------------------------------------------------------------
GainTableLoadResult load_gain_table(const std::uint8_t* bytes,
                                    std::size_t len,
                                    GainTableView* out) noexcept {
    // Reset the view first — any early return guarantees a clean
    // out struct, so the caller can't read stale pointers from a
    // previous successful load.
    if (out != nullptr) {
        *out = GainTableView{};
    }

    constexpr std::size_t kMinSize = sizeof(GainTableHeader) + sizeof(GainTableFooter);
    if (bytes == nullptr || len < kMinSize) {
        return GainTableLoadResult::TooSmall;
    }

    // Header validation — read via aligned struct because the byte
    // buffer is guaranteed (by the caller) to be aligned to 8 bytes
    // when it comes from the embedded Flash mapping. The host tests
    // pass aligned heap buffers too.
    const auto* header = reinterpret_cast<const GainTableHeader*>(bytes);
    if (header->magic != GAIN_TABLE_MAGIC) {
        return GainTableLoadResult::BadMagic;
    }
    if (header->version_major != GAIN_TABLE_VERSION_MAJOR) {
        return GainTableLoadResult::BadVersion;
    }
    if (header->version_minor != GAIN_TABLE_VERSION_MINOR) {
        return GainTableLoadResult::BadVersion;
    }
    if (header->state_dim != GAIN_TABLE_STATE_DIM ||
        header->input_dim != GAIN_TABLE_INPUT_DIM) {
        return GainTableLoadResult::BadDimensions;
    }
    if (header->mach_count == 0 || header->altitude_count == 0) {
        return GainTableLoadResult::BadAnchorCount;
    }
    // Multiplication overflow guard — anchor_count must equal
    // mach_count * altitude_count. The product is computed in 64-bit so a
    // crafted header whose 32-bit product would wrap cannot smuggle a bogus
    // anchor_count past this check: anchor_count is uint32, so any true
    // product exceeding its range simply fails the widened compare.
    if (static_cast<std::uint64_t>(header->anchor_count) !=
        static_cast<std::uint64_t>(header->mach_count) *
            static_cast<std::uint64_t>(header->altitude_count)) {
        return GainTableLoadResult::BadAnchorCount;
    }
    // v2 is a sealed execution contract. Accepting a wider or shorter record
    // would make pointer stride and field semantics ambiguous.
    if (header->anchor_size_bytes != sizeof(GainTableAnchor)) {
        return GainTableLoadResult::BadAnchorSize;
    }

    const auto source_digest_is_zero = [&]() noexcept {
        std::uint8_t acc = 0;
        for (std::uint8_t byte : header->design_source_sha256) acc |= byte;
        return acc == 0;
    };
    const bool vehicle_has_nul =
        std::memchr(header->vehicle_id, '\0', sizeof(header->vehicle_id)) != nullptr;
    if (!std::isfinite(header->design_dt_s) || header->design_dt_s <= 0.0 ||
        header->design_dt_s > 1.0 || source_digest_is_zero() ||
        (header->design_flags & ~GAIN_TABLE_ALLOWED_DESIGN_FLAGS) != 0U ||
        !std::isfinite(header->design_delta_max_rad) ||
        header->design_delta_max_rad <= 0.0 ||
        header->design_delta_max_rad > 1.5707963267948966 ||
        header->vehicle_id[0] == '\0' || !vehicle_has_nul ||
        header->attitude_unit != static_cast<std::uint16_t>(GainTableUnit::Radian) ||
        header->rate_unit != static_cast<std::uint16_t>(GainTableUnit::RadianPerSecond) ||
        header->input_unit != static_cast<std::uint16_t>(GainTableUnit::NewtonMetre) ||
        header->state_frame != static_cast<std::uint16_t>(GainTableFrame::BodyFrd) ||
        header->input_frame != static_cast<std::uint16_t>(GainTableFrame::BodyFrd) ||
        header->discretization !=
            static_cast<std::uint16_t>(GainTableDiscretization::ForwardEuler) ||
        header->state_order !=
            static_cast<std::uint16_t>(GainTableStateOrder::AttitudeErrorThenBodyRate) ||
        header->schedule_axes !=
            static_cast<std::uint16_t>(GainTableScheduleAxes::MachThenAltitudeM)) {
        return GainTableLoadResult::BadMetadata;
    }

    // Length check — header + N * anchor_size_bytes + footer must
    // equal len exactly. Any deviation means truncation or trailing
    // garbage.
    const std::uint64_t expected_len_u64 =
        static_cast<std::uint64_t>(sizeof(GainTableHeader)) +
        static_cast<std::uint64_t>(header->anchor_count) *
            static_cast<std::uint64_t>(header->anchor_size_bytes) +
        static_cast<std::uint64_t>(sizeof(GainTableFooter));
    if (expected_len_u64 > std::numeric_limits<std::size_t>::max()) {
        return GainTableLoadResult::LengthMismatch;
    }
    const std::size_t expected_len = static_cast<std::size_t>(expected_len_u64);
    if (len != expected_len) {
        return GainTableLoadResult::LengthMismatch;
    }

    // CRC over [header + anchors] — exclude the footer itself.
    const std::size_t crc_region_len = expected_len - sizeof(GainTableFooter);
    const std::uint32_t computed_crc = crc32_ieee(bytes, crc_region_len);
    const std::uint32_t stored_crc = read_u32_le(bytes + crc_region_len);
    if (computed_crc != stored_crc) {
        return GainTableLoadResult::BadCrc;
    }

    const auto* anchors = reinterpret_cast<const GainTableAnchor*>(
        bytes + sizeof(GainTableHeader));
    for (std::uint32_t i = 0; i < header->anchor_count; ++i) {
        const GainTableAnchor& a = anchors[i];
        if (!std::isfinite(a.mach) || !std::isfinite(a.altitude_m)) {
            return GainTableLoadResult::BadAnchor;
        }
        for (std::uint32_t r = 0; r < GAIN_TABLE_INPUT_DIM; ++r) {
            if (!std::isfinite(a.moment_max_nm[r]) || a.moment_max_nm[r] <= 0.0) {
                return GainTableLoadResult::BadAnchor;
            }
            for (std::uint32_t c = 0; c < GAIN_TABLE_STATE_DIM; ++c) {
                if (!std::isfinite(a.K[r][c])) return GainTableLoadResult::BadAnchor;
            }
        }
        for (std::uint32_t r = 0; r < GAIN_TABLE_STATE_DIM; ++r) {
            for (std::uint32_t c = 0; c < GAIN_TABLE_STATE_DIM; ++c) {
                if (!std::isfinite(a.P[r][c]) || !std::isfinite(a.A[r][c])) {
                    return GainTableLoadResult::BadAnchor;
                }
            }
            for (std::uint32_t c = 0; c < GAIN_TABLE_INPUT_DIM; ++c) {
                if (!std::isfinite(a.B[r][c])) return GainTableLoadResult::BadAnchor;
            }
        }
    }

    // All checks passed — populate the view.
    if (out != nullptr) {
        out->header = header;
        out->anchors = anchors;
        out->stored_crc = stored_crc;
    }
    return GainTableLoadResult::Ok;
}

}  // namespace jihad::control
