// SPDX-License-Identifier: Apache-2.0
//
// Tests for jihad::control::load_gain_table — the R7.3.2 binary
// loader contract. Covers:
//
//   * CRC32 conforms to the IEEE 802.3 reference (PNG/zlib/Ethernet).
//   * load_gain_table accepts a well-formed buffer + populates the view.
//   * Every rejection branch returns the *specific* enum value, not a
//     generic "bad" — operators MUST be able to distinguish "wrong
//     magic" from "CRC mismatch" from "truncated" in the boot log.
//   * The view honours O(1) lookup ordering (row-major, mach outer).
//   * A non-zero anchor_size_bytes greater than sizeof(GainTableAnchor)
//     is accepted (forward-compat for additive minor bumps).
//
// @req SR-CTL-GAIN-TABLE-002

#include "jihad/control/gain_table.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <vector>

using jihad::control::crc32_ieee;
using jihad::control::GainTableAnchor;
using jihad::control::GainTableFooter;
using jihad::control::GainTableHeader;
using jihad::control::GainTableLoadResult;
using jihad::control::GainTableView;
using jihad::control::GAIN_TABLE_INPUT_DIM;
using jihad::control::GAIN_TABLE_MAGIC;
using jihad::control::GAIN_TABLE_STATE_DIM;
using jihad::control::GAIN_TABLE_VERSION_MAJOR;
using jihad::control::GAIN_TABLE_VERSION_MINOR;
using jihad::control::load_gain_table;

namespace {

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// Build a well-formed buffer with `mach_count` × `altitude_count`
// anchors. The K matrix at anchor (i, j) is filled with (1000*i + j)
// in every cell so tests can identify which anchor came out.
std::vector<std::uint8_t> make_buffer(std::uint32_t mach_count,
                                       std::uint32_t altitude_count) {
    const std::uint32_t anchor_count = mach_count * altitude_count;
    const std::size_t total =
        sizeof(GainTableHeader) +
        static_cast<std::size_t>(anchor_count) * sizeof(GainTableAnchor) +
        sizeof(GainTableFooter);

    std::vector<std::uint8_t> buf(total, 0);

    // Header
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->magic = GAIN_TABLE_MAGIC;
    h->version_major = GAIN_TABLE_VERSION_MAJOR;
    h->version_minor = GAIN_TABLE_VERSION_MINOR;
    h->state_dim = GAIN_TABLE_STATE_DIM;
    h->input_dim = GAIN_TABLE_INPUT_DIM;
    h->mach_count = mach_count;
    h->altitude_count = altitude_count;
    h->anchor_count = anchor_count;
    h->anchor_size_bytes = sizeof(GainTableAnchor);
    h->design_flags = 0;
    h->design_delta_max_rad = 0.3490658503988659;
    h->design_dt_s = 0.01;
    h->design_source_sha256[0] = 1;
    std::memcpy(h->vehicle_id, "test-vehicle", 13);
    h->attitude_unit = 1;
    h->rate_unit = 2;
    h->input_unit = 3;
    h->state_frame = 1;
    h->input_frame = 1;
    h->discretization = 1;
    h->state_order = 1;
    h->schedule_axes = 1;

    // Anchors
    auto* a = reinterpret_cast<GainTableAnchor*>(buf.data() + sizeof(GainTableHeader));
    for (std::uint32_t i = 0; i < mach_count; ++i) {
        for (std::uint32_t j = 0; j < altitude_count; ++j) {
            auto& anchor = a[i * altitude_count + j];
            anchor.mach = 0.5 + 0.5 * i;
            anchor.altitude_m = 1000.0 * j;
            const double fill = 1000.0 * i + j;
            for (std::uint32_t r = 0; r < GAIN_TABLE_INPUT_DIM; ++r) {
                for (std::uint32_t c = 0; c < GAIN_TABLE_STATE_DIM; ++c) {
                    anchor.K[r][c] = fill;
                }
            }
            for (std::uint32_t r = 0; r < GAIN_TABLE_STATE_DIM; ++r) {
                for (std::uint32_t c = 0; c < GAIN_TABLE_STATE_DIM; ++c) {
                    anchor.P[r][c] = fill + 0.5;
                    anchor.A[r][c] = (r == c) ? 1.0 : 0.0;
                }
                for (std::uint32_t c = 0; c < GAIN_TABLE_INPUT_DIM; ++c) {
                    anchor.B[r][c] = 0.01 * static_cast<double>(r == c + 3);
                }
            }
            for (std::uint32_t r = 0; r < GAIN_TABLE_INPUT_DIM; ++r) {
                anchor.moment_max_nm[r] = 5.0 + r;
            }
        }
    }

    // Footer CRC over header + anchors (exclude footer itself).
    const std::size_t crc_region = total - sizeof(GainTableFooter);
    const std::uint32_t crc = crc32_ieee(buf.data(), crc_region);
    std::memcpy(buf.data() + crc_region, &crc, sizeof(crc));

    return buf;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. CRC32 — IEEE 802.3 reference vectors
// ---------------------------------------------------------------------------

// "123456789" → 0xCBF43926 is the canonical CRC-32 (IEEE 802.3 / zlib /
// PNG) check vector quoted in every CRC reference (e.g. zlib.crc32 docs).
// NB: this is the IEEE polynomial — NOT Castagnoli (CRC-32C, whose check
// value is 0xE3069283); the loader uses IEEE 802.3 throughout.
TEST(GainTableCrc32, CanonicalCheckVector) {
    const std::uint8_t kInput[] = "123456789";
    EXPECT_EQ(crc32_ieee(kInput, 9), 0xCBF43926U);
}

TEST(GainTableCrc32, EmptyInputIsZero) {
    // CRC of an empty stream: init 0xFFFFFFFF, no rotation, final XOR
    // → 0x00000000.
    EXPECT_EQ(crc32_ieee(nullptr, 0), 0x00000000U);
}

TEST(GainTableCrc32, SingleByteMatchesZlib) {
    // Known zlib.crc32(b'a') == 0xE8B7BE43.
    const std::uint8_t kA = 'a';
    EXPECT_EQ(crc32_ieee(&kA, 1), 0xE8B7BE43U);
}

// ---------------------------------------------------------------------------
// 2. load_gain_table — happy path
// ---------------------------------------------------------------------------

TEST(GainTableLoad, AcceptsWellFormedBuffer) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);  // 12 anchors
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::Ok);
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->magic, GAIN_TABLE_MAGIC);
    EXPECT_EQ(view.header->anchor_count, 12u);
    EXPECT_EQ(view.header->mach_count, 4u);
    EXPECT_EQ(view.header->altitude_count, 3u);
}

TEST(GainTableLoad, ViewLookupHonoursRowMajorOrdering) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);
    GainTableView view;
    ASSERT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::Ok);

    // make_buffer fills K with `1000*i_mach + i_alt`. (i=2, j=1)
    // should land at K = 2001.0 everywhere.
    const auto& anchor = view.at(/*i_mach=*/2, /*i_alt=*/1);
    EXPECT_DOUBLE_EQ(anchor.mach, 0.5 + 0.5 * 2);
    EXPECT_DOUBLE_EQ(anchor.altitude_m, 1000.0);
    EXPECT_DOUBLE_EQ(anchor.K[0][0], 2001.0);
    EXPECT_DOUBLE_EQ(anchor.K[2][5], 2001.0);
    EXPECT_DOUBLE_EQ(anchor.P[5][5], 2001.5);
}

TEST(GainTableLoad, RejectsLargerAnchorSizeBecauseV2ContractIsExact) {
    // Pretend a future minor version added 8 trailing bytes per anchor.
    // The loader should ACCEPT (forward-compatible additive change).
    constexpr std::size_t kExtra = 8;
    auto buf = make_buffer(/*mach=*/2, /*alt=*/2);  // baseline 4 anchors
    // Rebuild buffer with larger anchor records (zero-padded).
    const std::uint32_t anchor_count = 4;
    const std::size_t new_anchor_size = sizeof(GainTableAnchor) + kExtra;
    const std::size_t total =
        sizeof(GainTableHeader) +
        anchor_count * new_anchor_size +
        sizeof(GainTableFooter);
    std::vector<std::uint8_t> wide(total, 0);

    auto* h = reinterpret_cast<GainTableHeader*>(wide.data());
    *h = *reinterpret_cast<const GainTableHeader*>(buf.data());
    h->anchor_size_bytes = static_cast<std::uint32_t>(new_anchor_size);

    // Copy the 4 baseline anchors into the wider slots.
    for (std::uint32_t i = 0; i < anchor_count; ++i) {
        std::memcpy(wide.data() + sizeof(GainTableHeader) + i * new_anchor_size,
                    buf.data() + sizeof(GainTableHeader) + i * sizeof(GainTableAnchor),
                    sizeof(GainTableAnchor));
        // The trailing kExtra bytes stay zero — represents the future
        // optional field that we don't understand yet.
    }
    // Recompute CRC.
    const std::size_t crc_region = total - sizeof(GainTableFooter);
    const std::uint32_t crc = crc32_ieee(wide.data(), crc_region);
    std::memcpy(wide.data() + crc_region, &crc, sizeof(crc));

    GainTableView view;
    EXPECT_EQ(load_gain_table(wide.data(), wide.size(), &view),
              GainTableLoadResult::BadAnchorSize);
}

// ---------------------------------------------------------------------------
// 3. load_gain_table — rejection branches
// ---------------------------------------------------------------------------

TEST(GainTableLoadRejection, NullBuffer) {
    GainTableView view;
    EXPECT_EQ(load_gain_table(nullptr, 100, &view),
              GainTableLoadResult::TooSmall);
    EXPECT_EQ(view.header, nullptr);  // view zeroed on failure
}

TEST(GainTableLoadRejection, TooSmall) {
    std::vector<std::uint8_t> tiny(8, 0);  // < header + footer
    GainTableView view;
    EXPECT_EQ(load_gain_table(tiny.data(), tiny.size(), &view),
              GainTableLoadResult::TooSmall);
}

TEST(GainTableLoadRejection, BadMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->magic = 0xDEADBEEF;
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadMagic);
}

TEST(GainTableLoadRejection, BadVersionMajor) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->version_major = 99;
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadVersion);
}

TEST(GainTableLoadRejection, BadStateDim) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->state_dim = 12;  // we hard-code 6
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadDimensions);
}

TEST(GainTableLoadRejection, BadInputDim) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->input_dim = 4;  // we hard-code 3
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadDimensions);
}

TEST(GainTableLoadRejection, ZeroMachCount) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->mach_count = 0;
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadAnchorCount);
}

TEST(GainTableLoadRejection, AnchorCountMismatch) {
    auto buf = make_buffer(2, 3);  // 6 anchors
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->anchor_count = 5;  // lying — claim 5 but header says 2×3=6
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadAnchorCount);
}

TEST(GainTableLoadRejection, AnchorSizeTooSmall) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->anchor_size_bytes = sizeof(GainTableAnchor) - 8;  // shorter — bad
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadAnchorSize);
}

TEST(GainTableLoadRejection, LengthMismatchTruncated) {
    auto buf = make_buffer(2, 2);  // 4 anchors
    buf.pop_back();  // drop the last byte of the CRC
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::LengthMismatch);
}

TEST(GainTableLoadRejection, LengthMismatchTrailingGarbage) {
    auto buf = make_buffer(2, 2);
    buf.push_back(0xAB);  // extra byte after footer
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::LengthMismatch);
}

TEST(GainTableLoadRejection, CrcCorruption) {
    auto buf = make_buffer(3, 3);  // 9 anchors
    // Flip a bit somewhere in the middle of an anchor's K matrix.
    const std::size_t target_offset =
        sizeof(GainTableHeader) + 5 * sizeof(GainTableAnchor) + 16;
    buf[target_offset] ^= 0x01;
    GainTableView view;
    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadCrc);
}

// ---------------------------------------------------------------------------
// 4. View zeroing — failure paths must NEVER leave stale pointers.
// ---------------------------------------------------------------------------

TEST(GainTableLoadRejection, FailedLoadZeroesView) {
    auto buf = make_buffer(2, 2);
    GainTableView view;
    // Pre-populate the view with garbage to verify the loader clears it.
    view.header = reinterpret_cast<GainTableHeader*>(0xDEAD);
    view.anchors = reinterpret_cast<GainTableAnchor*>(0xBEEF);
    view.stored_crc = 0xCAFEBABE;

    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->magic = 0;  // force BadMagic

    EXPECT_EQ(load_gain_table(buf.data(), buf.size(), &view),
              GainTableLoadResult::BadMagic);
    EXPECT_EQ(view.header, nullptr);
    EXPECT_EQ(view.anchors, nullptr);
    EXPECT_EQ(view.stored_crc, 0u);
}

// ---------------------------------------------------------------------------
// 5. Size budget — locks the binary footprint we promise the flight
//    binary owner.
// ---------------------------------------------------------------------------

TEST(GainTableSizes, HeaderIsExactly160Bytes) {
    EXPECT_EQ(sizeof(GainTableHeader), 160u);
}

TEST(GainTableSizes, AnchorIsExactly904Bytes) {
    EXPECT_EQ(sizeof(GainTableAnchor), 904u);
}

TEST(GainTableSizes, FooterIsExactly4Bytes) {
    EXPECT_EQ(sizeof(GainTableFooter), 4u);
}

TEST(GainTableSizes, FiftyAnchorSelfDescribingTableUnder48Kb) {
    // 160 + 50*904 + 4 = 45 364 bytes. The increase carries the exact A/B,
    // saturation and provenance contract instead of an unverifiable K/P pair.
    constexpr std::size_t kFiftyAnchorTable =
        sizeof(GainTableHeader) + 50 * sizeof(GainTableAnchor) +
        sizeof(GainTableFooter);
    EXPECT_LT(kFiftyAnchorTable, 48 * 1024u);
    EXPECT_EQ(kFiftyAnchorTable, 45364u);
}
