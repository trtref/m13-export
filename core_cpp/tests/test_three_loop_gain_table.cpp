/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Tests for jihad::control::load_three_loop_gain_table — the JTLS
// binary loader contract (J-GS.1.2). Mirrors test_gain_table.cpp:
//
//   * Round-trip (write 9 doubles per anchor + footer CRC, then load
//     and verify every field).
//   * Every rejection branch returns the SPECIFIC enum value, not a
//     generic "bad" — operators must distinguish wrong-magic from
//     bad-CRC from truncated in the boot log (Rule #13 fail-loud).
//   * O(1) row-major lookup via ThreeLoopGainTableView::at.
//   * Forward-compat: larger anchor_size_bytes is accepted.
//   * Size budget locked by static_assert + explicit test.
//
// CRC32 is shared with gain_table.cpp (Rule #23) and is covered
// extensively by test_gain_table.cpp; here we only assert the round-
// trip still produces a matching value — no need to retest the
// polynomial itself.
//
// @req SR-CTL-TLGAIN-TABLE-001

#include "jihad/control/three_loop_gain_table.hpp"

#include "jihad/control/gain_table.hpp"  // crc32_ieee — shared (Rule #23)

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <vector>

using jihad::control::crc32_ieee;
using jihad::control::ThreeLoopGainAnchor;
using jihad::control::ThreeLoopGainTableFooter;
using jihad::control::ThreeLoopGainTableHeader;
using jihad::control::ThreeLoopGainTableLoadResult;
using jihad::control::ThreeLoopGainTableView;
using jihad::control::THREE_LOOP_GAIN_TABLE_MAGIC;
using jihad::control::THREE_LOOP_GAIN_TABLE_VERSION_MAJOR;
using jihad::control::THREE_LOOP_GAIN_TABLE_VERSION_MINOR;
using jihad::control::load_three_loop_gain_table;

namespace {

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// Build a well-formed JTLS buffer with `mach_count` × `altitude_count`
// anchors. Each anchor at grid index (i_m, i_h) gets identifying
// values:
//   anchor.mach        = 0.5 + 0.5 * i_m
//   anchor.altitude_m  = 1000.0 * i_h
//   anchor.k_a         = 1.0 + i_m + 0.1 * i_h
//   anchor.k_q         = 2.0 + i_m + 0.1 * i_h
//   anchor.k_d         = 3.0 + i_m + 0.1 * i_h
//   anchor.k_roll      = 4.0 + i_m + 0.1 * i_h
//   anchor.moment_max  = {0.5 + i_m, 5.0 + i_m, 5.0 + i_m + 0.5 * i_h}
//
// The unique fingerprint per cell lets the row-major access test
// detect any off-by-one in offset arithmetic.
std::vector<std::uint8_t> make_buffer(std::uint32_t mach_count,
                                       std::uint32_t altitude_count) {
    const std::uint32_t anchor_count = mach_count * altitude_count;
    const std::size_t total =
        sizeof(ThreeLoopGainTableHeader) +
        static_cast<std::size_t>(anchor_count) * sizeof(ThreeLoopGainAnchor) +
        sizeof(ThreeLoopGainTableFooter);

    std::vector<std::uint8_t> buf(total, 0);

    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->magic = THREE_LOOP_GAIN_TABLE_MAGIC;
    h->version_major = THREE_LOOP_GAIN_TABLE_VERSION_MAJOR;
    h->version_minor = THREE_LOOP_GAIN_TABLE_VERSION_MINOR;
    h->reserved0 = 0;
    h->reserved1 = 0;
    h->mach_count = mach_count;
    h->altitude_count = altitude_count;
    h->anchor_count = anchor_count;
    h->anchor_size_bytes = sizeof(ThreeLoopGainAnchor);
    h->reserved2 = 0;

    auto* a = reinterpret_cast<ThreeLoopGainAnchor*>(
        buf.data() + sizeof(ThreeLoopGainTableHeader));
    for (std::uint32_t i = 0; i < mach_count; ++i) {
        for (std::uint32_t j = 0; j < altitude_count; ++j) {
            auto& anchor = a[i * altitude_count + j];
            anchor.mach = 0.5 + 0.5 * static_cast<double>(i);
            anchor.altitude_m = 1000.0 * static_cast<double>(j);
            const double base = static_cast<double>(i) + 0.1 * static_cast<double>(j);
            anchor.k_a = 1.0 + base;
            anchor.k_q = 2.0 + base;
            anchor.k_d = 3.0 + base;
            anchor.k_roll = 4.0 + base;
            anchor.moment_max[0] = 0.5 + static_cast<double>(i);
            anchor.moment_max[1] = 5.0 + static_cast<double>(i);
            anchor.moment_max[2] = 5.0 + static_cast<double>(i) +
                                    0.5 * static_cast<double>(j);
        }
    }

    const std::size_t crc_region = total - sizeof(ThreeLoopGainTableFooter);
    const std::uint32_t crc = crc32_ieee(buf.data(), crc_region);
    std::memcpy(buf.data() + crc_region, &crc, sizeof(crc));
    return buf;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Size budget (compile-time + runtime)
// ---------------------------------------------------------------------------

TEST(ThreeLoopGainTableSizes, HeaderIs32Bytes) {
    EXPECT_EQ(sizeof(ThreeLoopGainTableHeader), 32u);
}

TEST(ThreeLoopGainTableSizes, AnchorIs72Bytes) {
    EXPECT_EQ(sizeof(ThreeLoopGainAnchor), 72u);
}

TEST(ThreeLoopGainTableSizes, FooterIs4Bytes) {
    EXPECT_EQ(sizeof(ThreeLoopGainTableFooter), 4u);
}

// 50-anchor schedule sanity: header + 50*72 + 4 = 3 636 bytes,
// roughly an order of magnitude smaller than the JGTB equivalent.
// Guarantees the flight binary can carry it inside a few KB partition.
TEST(ThreeLoopGainTableSizes, FiftyAnchorTableUnder4Kb) {
    constexpr std::size_t k50 = sizeof(ThreeLoopGainTableHeader) +
                                 50 * sizeof(ThreeLoopGainAnchor) +
                                 sizeof(ThreeLoopGainTableFooter);
    EXPECT_LT(k50, 4 * 1024u);
}

// ---------------------------------------------------------------------------
// 2. Magic value lock — protects against accidental polynomial drift
//    if someone "fixes" the spelling.
// ---------------------------------------------------------------------------

TEST(ThreeLoopGainTableMagic, IsJTLSLittleEndian) {
    // 'J' = 0x4A, 'T' = 0x54, 'L' = 0x4C, 'S' = 0x53.
    // Little-endian as uint32: 0x534C544A.
    EXPECT_EQ(THREE_LOOP_GAIN_TABLE_MAGIC, 0x534C544AU);

    // Round-trip through memcpy to confirm the bytes-on-disk match
    // 'JTLS' in hex-dump order.
    std::uint8_t bytes[4]{};
    std::memcpy(bytes, &THREE_LOOP_GAIN_TABLE_MAGIC, 4);
    EXPECT_EQ(bytes[0], 'J');
    EXPECT_EQ(bytes[1], 'T');
    EXPECT_EQ(bytes[2], 'L');
    EXPECT_EQ(bytes[3], 'S');
}

// ---------------------------------------------------------------------------
// 3. load_three_loop_gain_table — happy path round-trip
// ---------------------------------------------------------------------------

TEST(ThreeLoopGainTableLoad, AcceptsWellFormedBuffer) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);  // 12 anchors
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::Ok);
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->magic, THREE_LOOP_GAIN_TABLE_MAGIC);
    EXPECT_EQ(view.header->anchor_count, 12u);
    EXPECT_EQ(view.header->mach_count, 4u);
    EXPECT_EQ(view.header->altitude_count, 3u);
    EXPECT_EQ(view.header->anchor_size_bytes, sizeof(ThreeLoopGainAnchor));
    EXPECT_EQ(view.header->version_major, THREE_LOOP_GAIN_TABLE_VERSION_MAJOR);
}

TEST(ThreeLoopGainTableLoad, RoundTripFieldsAreBitExact) {
    auto buf = make_buffer(/*mach=*/3, /*alt=*/2);
    ThreeLoopGainTableView view;
    ASSERT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::Ok);

    // Spot-check anchor (1, 1) — generated by make_buffer as:
    //   mach = 1.0, alt = 1000, base = 1 + 0.1 = 1.1
    //   k_a = 2.1, k_q = 3.1, k_d = 4.1, k_roll = 5.1
    //   moment_max = {1.5, 6.0, 6.5}
    const auto& anchor = view.at(1, 1);
    EXPECT_DOUBLE_EQ(anchor.mach, 1.0);
    EXPECT_DOUBLE_EQ(anchor.altitude_m, 1000.0);
    EXPECT_DOUBLE_EQ(anchor.k_a, 2.1);
    EXPECT_DOUBLE_EQ(anchor.k_q, 3.1);
    EXPECT_DOUBLE_EQ(anchor.k_d, 4.1);
    EXPECT_DOUBLE_EQ(anchor.k_roll, 5.1);
    EXPECT_DOUBLE_EQ(anchor.moment_max[0], 1.5);
    EXPECT_DOUBLE_EQ(anchor.moment_max[1], 6.0);
    EXPECT_DOUBLE_EQ(anchor.moment_max[2], 6.5);
}

TEST(ThreeLoopGainTableLoad, ViewLookupHonoursRowMajorOrdering) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);
    ThreeLoopGainTableView view;
    ASSERT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::Ok);

    // Anchor (2, 1) → mach=1.5, alt=1000, base=2.1, k_a=3.1
    const auto& a21 = view.at(2, 1);
    EXPECT_DOUBLE_EQ(a21.mach, 1.5);
    EXPECT_DOUBLE_EQ(a21.altitude_m, 1000.0);
    EXPECT_DOUBLE_EQ(a21.k_a, 3.1);

    // Anchor (3, 2) → mach=2.0, alt=2000, base=3.2, k_q=5.2
    const auto& a32 = view.at(3, 2);
    EXPECT_DOUBLE_EQ(a32.mach, 2.0);
    EXPECT_DOUBLE_EQ(a32.altitude_m, 2000.0);
    EXPECT_DOUBLE_EQ(a32.k_q, 5.2);
}

TEST(ThreeLoopGainTableLoad, AcceptsLargerAnchorSizeForwardCompat) {
    constexpr std::size_t kExtra = 8;
    auto base = make_buffer(/*mach=*/2, /*alt=*/2);  // 4 anchors

    const std::uint32_t anchor_count = 4;
    const std::size_t new_anchor_size = sizeof(ThreeLoopGainAnchor) + kExtra;
    const std::size_t total =
        sizeof(ThreeLoopGainTableHeader) +
        anchor_count * new_anchor_size +
        sizeof(ThreeLoopGainTableFooter);
    std::vector<std::uint8_t> wide(total, 0);

    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(wide.data());
    *h = *reinterpret_cast<const ThreeLoopGainTableHeader*>(base.data());
    h->anchor_size_bytes = static_cast<std::uint32_t>(new_anchor_size);

    for (std::uint32_t i = 0; i < anchor_count; ++i) {
        std::memcpy(
            wide.data() + sizeof(ThreeLoopGainTableHeader) + i * new_anchor_size,
            base.data() + sizeof(ThreeLoopGainTableHeader) + i * sizeof(ThreeLoopGainAnchor),
            sizeof(ThreeLoopGainAnchor));
        // Trailing kExtra bytes stay zero — represents a future
        // additive field we don't understand yet.
    }
    const std::size_t crc_region = total - sizeof(ThreeLoopGainTableFooter);
    const std::uint32_t crc = crc32_ieee(wide.data(), crc_region);
    std::memcpy(wide.data() + crc_region, &crc, sizeof(crc));

    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(wide.data(), wide.size(), &view),
              ThreeLoopGainTableLoadResult::Ok);
    // NOTE: anchor lookup with anchor_size_bytes > sizeof(ThreeLoopGainAnchor)
    // is undefined in this loader — same deliberate simplification as
    // GainTableView. The forward-compat contract is "accept and
    // ignore"; a strided variant lands when the need arises.
}

// ---------------------------------------------------------------------------
// 4. load_three_loop_gain_table — rejection branches
// ---------------------------------------------------------------------------

TEST(ThreeLoopGainTableLoadRejection, NullBuffer) {
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(nullptr, 100, &view),
              ThreeLoopGainTableLoadResult::TooSmall);
    EXPECT_EQ(view.header, nullptr);
}

TEST(ThreeLoopGainTableLoadRejection, EmptyBuffer) {
    std::vector<std::uint8_t> empty;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(empty.data(), empty.size(), &view),
              ThreeLoopGainTableLoadResult::TooSmall);
}

TEST(ThreeLoopGainTableLoadRejection, BufferShorterThanHeaderPlusFooter) {
    std::vector<std::uint8_t> tiny(8, 0);  // < 32 + 4
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(tiny.data(), tiny.size(), &view),
              ThreeLoopGainTableLoadResult::TooSmall);
}

TEST(ThreeLoopGainTableLoadRejection, BadMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->magic = 0xDEADBEEF;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadMagic);
}

// Defends against confusion with the JGTB format: a JGTB buffer must
// be rejected — not silently interpreted as a JTLS buffer.
TEST(ThreeLoopGainTableLoadRejection, RejectsJGTBMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->magic = jihad::control::GAIN_TABLE_MAGIC;  // 'JGTB'
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadMagic);
}

TEST(ThreeLoopGainTableLoadRejection, BadVersionMajor) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->version_major = 99;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadVersion);
}

TEST(ThreeLoopGainTableLoadRejection, ZeroMachCount) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->mach_count = 0;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadAnchorCount);
}

TEST(ThreeLoopGainTableLoadRejection, ZeroAltitudeCount) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->altitude_count = 0;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadAnchorCount);
}

TEST(ThreeLoopGainTableLoadRejection, AnchorCountMismatch) {
    auto buf = make_buffer(2, 3);  // 6 anchors
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->anchor_count = 5;  // claim 5 despite 2×3 = 6
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadAnchorCount);
}

TEST(ThreeLoopGainTableLoadRejection, AnchorSizeTooSmall) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->anchor_size_bytes = sizeof(ThreeLoopGainAnchor) - 8;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadAnchorSize);
}

TEST(ThreeLoopGainTableLoadRejection, LengthMismatchTruncated) {
    auto buf = make_buffer(2, 2);  // 4 anchors
    buf.pop_back();  // drop last byte of footer
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::LengthMismatch);
}

TEST(ThreeLoopGainTableLoadRejection, LengthMismatchTrailingGarbage) {
    auto buf = make_buffer(2, 2);
    buf.push_back(0xAB);
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::LengthMismatch);
}

TEST(ThreeLoopGainTableLoadRejection, CrcCorruptionMidAnchor) {
    auto buf = make_buffer(3, 3);  // 9 anchors
    // Flip a bit in the middle of one anchor's gains.
    const std::size_t target =
        sizeof(ThreeLoopGainTableHeader) + 4 * sizeof(ThreeLoopGainAnchor) + 16;
    buf[target] ^= 0x01;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadCrc);
}

TEST(ThreeLoopGainTableLoadRejection, CrcCorruptionInFooter) {
    auto buf = make_buffer(2, 2);
    // Flip a bit in the stored CRC itself.
    buf[buf.size() - 2] ^= 0xFF;
    ThreeLoopGainTableView view;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadCrc);
}

// ---------------------------------------------------------------------------
// 5. View zeroing — failure paths must NEVER leave stale pointers.
// ---------------------------------------------------------------------------

TEST(ThreeLoopGainTableLoadRejection, FailedLoadZeroesView) {
    auto buf = make_buffer(2, 2);
    ThreeLoopGainTableView view;
    // Pre-populate the view with sentinels.
    view.header = reinterpret_cast<ThreeLoopGainTableHeader*>(0xDEAD);
    view.anchors = reinterpret_cast<ThreeLoopGainAnchor*>(0xBEEF);
    view.stored_crc = 0xCAFEBABE;

    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->magic = 0;  // force BadMagic

    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), &view),
              ThreeLoopGainTableLoadResult::BadMagic);
    EXPECT_EQ(view.header, nullptr);
    EXPECT_EQ(view.anchors, nullptr);
    EXPECT_EQ(view.stored_crc, 0u);
}

TEST(ThreeLoopGainTableLoadRejection, NullViewIsAccepted) {
    // The loader documents that `out == nullptr` is OK — the function
    // becomes pure validation. Confirm we don't crash + still return
    // the correct rejection code.
    auto buf = make_buffer(2, 2);
    auto* h = reinterpret_cast<ThreeLoopGainTableHeader*>(buf.data());
    h->magic = 0xBADCAFE;
    EXPECT_EQ(load_three_loop_gain_table(buf.data(), buf.size(), nullptr),
              ThreeLoopGainTableLoadResult::BadMagic);
}
