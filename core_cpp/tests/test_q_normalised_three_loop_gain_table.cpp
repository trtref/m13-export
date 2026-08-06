/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Tests for jihad::control::load_q_normalised_three_loop_gain_table — the
// JTLQ binary loader contract (J-GS.QNORM.C / Phase C of the q-normalised
// rollout). Mirrors test_three_loop_gain_table.cpp:
//
//   * Round-trip (write 9 doubles per anchor + footer CRC, then load
//     and verify every field — including that the k_a_star / k_q_star /
//     k_d_star / k_roll_star semantics are preserved).
//   * Every rejection branch returns the SPECIFIC enum value, not a
//     generic "bad" — operators must distinguish wrong-magic from
//     bad-CRC from truncated in the boot log (Rule #13 fail-loud).
//   * Defends against JTLS / JGTB magic confusion — a JTLS or JGTB
//     buffer fed into the JTLQ loader must be rejected with BadMagic.
//   * O(1) row-major lookup via QNormalisedThreeLoopGainTableView::at.
//   * Forward-compat: larger anchor_size_bytes is accepted.
//   * Size budget locked by static_assert + explicit test.
//   * 5×4 large-schedule smoke test (20 anchors).
//
// CRC32 is shared with gain_table.cpp / three_loop_gain_table.cpp
// (Rule #23) and is covered extensively by test_gain_table.cpp; here we
// only assert the round-trip still produces a matching value — no need
// to retest the polynomial itself.
//
// @req SR-CTL-Q-NORMALISED-TABLE-001

#include "jihad/control/q_normalised_three_loop_gain_table.hpp"

#include "jihad/control/gain_table.hpp"            // crc32_ieee + GAIN_TABLE_MAGIC
#include "jihad/control/three_loop_gain_table.hpp" // THREE_LOOP_GAIN_TABLE_MAGIC

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <vector>

using jihad::control::crc32_ieee;
using jihad::control::QNormalisedThreeLoopGainAnchor;
using jihad::control::QNormalisedThreeLoopGainTableFooter;
using jihad::control::QNormalisedThreeLoopGainTableHeader;
using jihad::control::QNormalisedThreeLoopGainTableView;
using jihad::control::QNormalisedThreeLoopLoadResult;
using jihad::control::Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC;
using jihad::control::Q_NORMALISED_THREE_LOOP_VERSION_MAJOR;
using jihad::control::Q_NORMALISED_THREE_LOOP_VERSION_MINOR;
using jihad::control::load_q_normalised_three_loop_gain_table;

namespace {

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// Build a well-formed JTLQ buffer with `mach_count` × `altitude_count`
// anchors. Each anchor at grid index (i_m, i_h) gets identifying values
// in the q-INVARIANT domain (`*_star` factors):
//
//   anchor.mach              = 0.5 + 0.5 * i_m
//   anchor.altitude_m        = 1000.0 * i_h
//   anchor.k_a_star          = 100.0 + 10.0 * i_m + 1.0 * i_h
//   anchor.k_q_star          = 200.0 + 10.0 * i_m + 1.0 * i_h
//   anchor.k_d_star          = 300.0 + 10.0 * i_m + 1.0 * i_h
//   anchor.k_roll_star       = 400.0 + 10.0 * i_m + 1.0 * i_h
//   anchor.moment_max_star   = {50 + i_m, 500 + i_m, 500 + i_m + 5 * i_h}
//
// The magnitudes (100s vs the JTLS test's 1s) reflect that q-invariant
// factors are `K · q_design` — typical `q_design` ≈ 100 Pa puts the
// star values 2 orders of magnitude above the physical gains. The
// unique fingerprint per cell still lets the row-major access test
// detect any off-by-one in offset arithmetic.
std::vector<std::uint8_t> make_buffer(std::uint32_t mach_count,
                                       std::uint32_t altitude_count) {
    const std::uint32_t anchor_count = mach_count * altitude_count;
    const std::size_t total =
        sizeof(QNormalisedThreeLoopGainTableHeader) +
        static_cast<std::size_t>(anchor_count) *
            sizeof(QNormalisedThreeLoopGainAnchor) +
        sizeof(QNormalisedThreeLoopGainTableFooter);

    std::vector<std::uint8_t> buf(total, 0);

    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->magic = Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC;
    h->version_major = Q_NORMALISED_THREE_LOOP_VERSION_MAJOR;
    h->version_minor = Q_NORMALISED_THREE_LOOP_VERSION_MINOR;
    h->reserved0 = 0;
    h->reserved1 = 0;
    h->mach_count = mach_count;
    h->altitude_count = altitude_count;
    h->anchor_count = anchor_count;
    h->anchor_size_bytes = sizeof(QNormalisedThreeLoopGainAnchor);
    h->reserved2 = 0;

    auto* a = reinterpret_cast<QNormalisedThreeLoopGainAnchor*>(
        buf.data() + sizeof(QNormalisedThreeLoopGainTableHeader));
    for (std::uint32_t i = 0; i < mach_count; ++i) {
        for (std::uint32_t j = 0; j < altitude_count; ++j) {
            auto& anchor = a[i * altitude_count + j];
            anchor.mach = 0.5 + 0.5 * static_cast<double>(i);
            anchor.altitude_m = 1000.0 * static_cast<double>(j);
            const double base =
                10.0 * static_cast<double>(i) + 1.0 * static_cast<double>(j);
            anchor.k_a_star = 100.0 + base;
            anchor.k_q_star = 200.0 + base;
            anchor.k_d_star = 300.0 + base;
            anchor.k_roll_star = 400.0 + base;
            anchor.moment_max_star[0] = 50.0 + static_cast<double>(i);
            anchor.moment_max_star[1] = 500.0 + static_cast<double>(i);
            anchor.moment_max_star[2] =
                500.0 + static_cast<double>(i) + 5.0 * static_cast<double>(j);
        }
    }

    const std::size_t crc_region =
        total - sizeof(QNormalisedThreeLoopGainTableFooter);
    const std::uint32_t crc = crc32_ieee(buf.data(), crc_region);
    std::memcpy(buf.data() + crc_region, &crc, sizeof(crc));
    return buf;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Size budget (compile-time + runtime)
// ---------------------------------------------------------------------------

TEST(QNormalisedThreeLoopGainTableSizes, HeaderIs32Bytes) {
    EXPECT_EQ(sizeof(QNormalisedThreeLoopGainTableHeader), 32u);
}

TEST(QNormalisedThreeLoopGainTableSizes, AnchorIs72Bytes) {
    EXPECT_EQ(sizeof(QNormalisedThreeLoopGainAnchor), 72u);
}

TEST(QNormalisedThreeLoopGainTableSizes, FooterIs4Bytes) {
    EXPECT_EQ(sizeof(QNormalisedThreeLoopGainTableFooter), 4u);
}

// 50-anchor schedule sanity: header + 50*72 + 4 = 3 636 bytes,
// identical to the JTLS budget. Guarantees the flight binary can
// carry a q-normalised schedule in the same partition reserved for
// the classical three-loop table.
TEST(QNormalisedThreeLoopGainTableSizes, FiftyAnchorTableUnder4Kb) {
    constexpr std::size_t k50 =
        sizeof(QNormalisedThreeLoopGainTableHeader) +
        50 * sizeof(QNormalisedThreeLoopGainAnchor) +
        sizeof(QNormalisedThreeLoopGainTableFooter);
    EXPECT_LT(k50, 4 * 1024u);
}

// ---------------------------------------------------------------------------
// 2. Magic value lock — protects against accidental drift if someone
//    "fixes" the spelling. JTLQ ≠ JTLS ≠ JGTB.
// ---------------------------------------------------------------------------

TEST(QNormalisedThreeLoopGainTableMagic, IsJTLQLittleEndian) {
    // 'J' = 0x4A, 'T' = 0x54, 'L' = 0x4C, 'Q' = 0x51.
    // Little-endian as uint32: 0x514C544A.
    EXPECT_EQ(Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC, 0x514C544AU);

    // Round-trip through memcpy to confirm the bytes-on-disk match
    // 'JTLQ' in hex-dump order.
    std::uint8_t bytes[4]{};
    std::memcpy(bytes, &Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC, 4);
    EXPECT_EQ(bytes[0], 'J');
    EXPECT_EQ(bytes[1], 'T');
    EXPECT_EQ(bytes[2], 'L');
    EXPECT_EQ(bytes[3], 'Q');
}

TEST(QNormalisedThreeLoopGainTableMagic, DiffersFromJTLSAndJGTB) {
    // The three sibling formats MUST have distinct magics so a misrouted
    // buffer fails fast at the magic check (Rule #13 fail-loud), never
    // bleeds into the wrong scheduler.
    EXPECT_NE(Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC,
              jihad::control::THREE_LOOP_GAIN_TABLE_MAGIC);
    EXPECT_NE(Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC,
              jihad::control::GAIN_TABLE_MAGIC);
}

// ---------------------------------------------------------------------------
// 3. load_q_normalised_three_loop_gain_table — happy path round-trip
// ---------------------------------------------------------------------------

TEST(QNormalisedThreeLoopGainTableLoad, AcceptsWellFormedBuffer) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);  // 12 anchors
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::Ok);
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->magic, Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC);
    EXPECT_EQ(view.header->anchor_count, 12u);
    EXPECT_EQ(view.header->mach_count, 4u);
    EXPECT_EQ(view.header->altitude_count, 3u);
    EXPECT_EQ(view.header->anchor_size_bytes,
              sizeof(QNormalisedThreeLoopGainAnchor));
    EXPECT_EQ(view.header->version_major,
              Q_NORMALISED_THREE_LOOP_VERSION_MAJOR);
}

TEST(QNormalisedThreeLoopGainTableLoad, RoundTripFieldsAreBitExact) {
    auto buf = make_buffer(/*mach=*/3, /*alt=*/2);
    QNormalisedThreeLoopGainTableView view;
    ASSERT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::Ok);

    // Spot-check anchor (1, 1) — generated by make_buffer as:
    //   mach = 1.0, alt = 1000, base = 10 + 1 = 11
    //   k_a_star    = 111, k_q_star    = 211
    //   k_d_star    = 311, k_roll_star = 411
    //   moment_max_star = {51, 501, 506}
    const auto& anchor = view.at(1, 1);
    EXPECT_DOUBLE_EQ(anchor.mach, 1.0);
    EXPECT_DOUBLE_EQ(anchor.altitude_m, 1000.0);
    EXPECT_DOUBLE_EQ(anchor.k_a_star, 111.0);
    EXPECT_DOUBLE_EQ(anchor.k_q_star, 211.0);
    EXPECT_DOUBLE_EQ(anchor.k_d_star, 311.0);
    EXPECT_DOUBLE_EQ(anchor.k_roll_star, 411.0);
    EXPECT_DOUBLE_EQ(anchor.moment_max_star[0], 51.0);
    EXPECT_DOUBLE_EQ(anchor.moment_max_star[1], 501.0);
    EXPECT_DOUBLE_EQ(anchor.moment_max_star[2], 506.0);
}

TEST(QNormalisedThreeLoopGainTableLoad, ViewLookupHonoursRowMajorOrdering) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);
    QNormalisedThreeLoopGainTableView view;
    ASSERT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::Ok);

    // Anchor (2, 1) → mach=1.5, alt=1000, base=21, k_a_star=121
    const auto& a21 = view.at(2, 1);
    EXPECT_DOUBLE_EQ(a21.mach, 1.5);
    EXPECT_DOUBLE_EQ(a21.altitude_m, 1000.0);
    EXPECT_DOUBLE_EQ(a21.k_a_star, 121.0);

    // Anchor (3, 2) → mach=2.0, alt=2000, base=32, k_q_star=232
    const auto& a32 = view.at(3, 2);
    EXPECT_DOUBLE_EQ(a32.mach, 2.0);
    EXPECT_DOUBLE_EQ(a32.altitude_m, 2000.0);
    EXPECT_DOUBLE_EQ(a32.k_q_star, 232.0);
}

// Larger schedule smoke test — 5×4 = 20 anchors. Catches any
// arithmetic regression in the multi-row offset computation that
// a 4×3 grid would miss (rare row-stride bug class).
TEST(QNormalisedThreeLoopGainTableLoad, LargeScheduleFiveByFourRoundTrips) {
    auto buf = make_buffer(/*mach=*/5, /*alt=*/4);  // 20 anchors
    QNormalisedThreeLoopGainTableView view;
    ASSERT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::Ok);
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->anchor_count, 20u);
    EXPECT_EQ(view.header->mach_count, 5u);
    EXPECT_EQ(view.header->altitude_count, 4u);

    // Sweep every anchor + verify the generator formula round-trips.
    for (std::uint32_t i = 0; i < 5; ++i) {
        for (std::uint32_t j = 0; j < 4; ++j) {
            const auto& a = view.at(i, j);
            const double base = 10.0 * i + 1.0 * j;
            EXPECT_DOUBLE_EQ(a.mach, 0.5 + 0.5 * i)
                << "mach mismatch at (" << i << "," << j << ")";
            EXPECT_DOUBLE_EQ(a.altitude_m, 1000.0 * j)
                << "alt mismatch at (" << i << "," << j << ")";
            EXPECT_DOUBLE_EQ(a.k_a_star, 100.0 + base)
                << "k_a_star mismatch at (" << i << "," << j << ")";
            EXPECT_DOUBLE_EQ(a.k_q_star, 200.0 + base)
                << "k_q_star mismatch at (" << i << "," << j << ")";
            EXPECT_DOUBLE_EQ(a.k_d_star, 300.0 + base)
                << "k_d_star mismatch at (" << i << "," << j << ")";
            EXPECT_DOUBLE_EQ(a.k_roll_star, 400.0 + base)
                << "k_roll_star mismatch at (" << i << "," << j << ")";
        }
    }
}

TEST(QNormalisedThreeLoopGainTableLoad,
     AcceptsLargerAnchorSizeForwardCompat) {
    constexpr std::size_t kExtra = 8;
    auto base = make_buffer(/*mach=*/2, /*alt=*/2);  // 4 anchors

    const std::uint32_t anchor_count = 4;
    const std::size_t new_anchor_size =
        sizeof(QNormalisedThreeLoopGainAnchor) + kExtra;
    const std::size_t total =
        sizeof(QNormalisedThreeLoopGainTableHeader) +
        anchor_count * new_anchor_size +
        sizeof(QNormalisedThreeLoopGainTableFooter);
    std::vector<std::uint8_t> wide(total, 0);

    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(wide.data());
    *h = *reinterpret_cast<const QNormalisedThreeLoopGainTableHeader*>(
        base.data());
    h->anchor_size_bytes = static_cast<std::uint32_t>(new_anchor_size);

    for (std::uint32_t i = 0; i < anchor_count; ++i) {
        std::memcpy(
            wide.data() + sizeof(QNormalisedThreeLoopGainTableHeader) +
                i * new_anchor_size,
            base.data() + sizeof(QNormalisedThreeLoopGainTableHeader) +
                i * sizeof(QNormalisedThreeLoopGainAnchor),
            sizeof(QNormalisedThreeLoopGainAnchor));
        // Trailing kExtra bytes stay zero — represents a future
        // additive field we don't understand yet.
    }
    const std::size_t crc_region =
        total - sizeof(QNormalisedThreeLoopGainTableFooter);
    const std::uint32_t crc = crc32_ieee(wide.data(), crc_region);
    std::memcpy(wide.data() + crc_region, &crc, sizeof(crc));

    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(wide.data(), wide.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::Ok);
    // NOTE: anchor lookup with anchor_size_bytes > sizeof(anchor) is
    // undefined in this loader — same deliberate simplification as
    // GainTableView / ThreeLoopGainTableView. The forward-compat
    // contract is "accept and ignore"; a strided variant lands when
    // the need arises.
}

// ---------------------------------------------------------------------------
// 4. load_q_normalised_three_loop_gain_table — rejection branches
// ---------------------------------------------------------------------------

TEST(QNormalisedThreeLoopGainTableLoadRejection, NullBuffer) {
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(nullptr, 100, &view),
              QNormalisedThreeLoopLoadResult::TooSmall);
    EXPECT_EQ(view.header, nullptr);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, EmptyBuffer) {
    std::vector<std::uint8_t> empty;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(empty.data(), empty.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::TooSmall);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection,
     BufferShorterThanHeaderPlusFooter) {
    std::vector<std::uint8_t> tiny(8, 0);  // < 32 + 4
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(tiny.data(), tiny.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::TooSmall);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, BadMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->magic = 0xDEADBEEF;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadMagic);
}

// Defends against confusion with the classical JTLS three-loop format:
// a JTLS buffer must be rejected — never silently interpreted as JTLQ.
TEST(QNormalisedThreeLoopGainTableLoadRejection, RejectsJTLSMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->magic = jihad::control::THREE_LOOP_GAIN_TABLE_MAGIC;  // 'JTLS'
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadMagic);
}

// Defends against confusion with the JGTB LQR format too.
TEST(QNormalisedThreeLoopGainTableLoadRejection, RejectsJGTBMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->magic = jihad::control::GAIN_TABLE_MAGIC;  // 'JGTB'
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadMagic);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, BadVersionMajor) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->version_major = 99;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadVersion);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, ZeroMachCount) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->mach_count = 0;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadAnchorCount);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, ZeroAltitudeCount) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->altitude_count = 0;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadAnchorCount);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, AnchorCountMismatch) {
    auto buf = make_buffer(2, 3);  // 6 anchors
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->anchor_count = 5;  // claim 5 despite 2×3 = 6
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadAnchorCount);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, AnchorSizeTooSmall) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->anchor_size_bytes = sizeof(QNormalisedThreeLoopGainAnchor) - 8;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadAnchorSize);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, LengthMismatchTruncated) {
    auto buf = make_buffer(2, 2);  // 4 anchors
    buf.pop_back();  // drop last byte of footer
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::LengthMismatch);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection,
     LengthMismatchTrailingGarbage) {
    auto buf = make_buffer(2, 2);
    buf.push_back(0xAB);
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::LengthMismatch);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, CrcCorruptionMidAnchor) {
    auto buf = make_buffer(3, 3);  // 9 anchors
    // Flip a bit in the middle of one anchor's gains.
    const std::size_t target =
        sizeof(QNormalisedThreeLoopGainTableHeader) +
        4 * sizeof(QNormalisedThreeLoopGainAnchor) + 16;
    buf[target] ^= 0x01;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadCrc);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, CrcCorruptionInFooter) {
    auto buf = make_buffer(2, 2);
    // Flip a bit in the stored CRC itself.
    buf[buf.size() - 2] ^= 0xFF;
    QNormalisedThreeLoopGainTableView view;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadCrc);
}

// ---------------------------------------------------------------------------
// 5. View zeroing — failure paths must NEVER leave stale pointers.
// ---------------------------------------------------------------------------

TEST(QNormalisedThreeLoopGainTableLoadRejection, FailedLoadZeroesView) {
    auto buf = make_buffer(2, 2);
    QNormalisedThreeLoopGainTableView view;
    // Pre-populate the view with sentinels.
    view.header =
        reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(0xDEAD);
    view.anchors =
        reinterpret_cast<QNormalisedThreeLoopGainAnchor*>(0xBEEF);
    view.stored_crc = 0xCAFEBABE;

    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->magic = 0;  // force BadMagic

    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       &view),
              QNormalisedThreeLoopLoadResult::BadMagic);
    EXPECT_EQ(view.header, nullptr);
    EXPECT_EQ(view.anchors, nullptr);
    EXPECT_EQ(view.stored_crc, 0u);
}

TEST(QNormalisedThreeLoopGainTableLoadRejection, NullViewIsAccepted) {
    // The loader documents that `out == nullptr` is OK — the function
    // becomes pure validation. Confirm we don't crash + still return
    // the correct rejection code.
    auto buf = make_buffer(2, 2);
    auto* h = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(buf.data());
    h->magic = 0xBADCAFE;
    EXPECT_EQ(load_q_normalised_three_loop_gain_table(buf.data(), buf.size(),
                                                       nullptr),
              QNormalisedThreeLoopLoadResult::BadMagic);
}
