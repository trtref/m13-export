/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Tests for jihad::control::load_pid_cascade_gain_table — the JPID
// binary loader contract (J-R-CTRL-1-WIRE-pid-cascade). Mirrors
// test_three_loop_gain_table.cpp:
//
//   * Round-trip (write 14 doubles per anchor + footer CRC, then load
//     and verify every field).
//   * Every rejection branch returns the SPECIFIC enum value, not a
//     generic "bad" — operators must distinguish wrong-magic from
//     bad-CRC from truncated in the boot log (Rule #13 fail-loud).
//   * Cross-format magic guards: a JGTB / JTLS buffer must be rejected,
//     never silently interpreted as a JPID buffer (the whole point of a
//     distinct magic word — Rule #13).
//   * O(1) row-major lookup via PidCascadeGainTableView::at.
//   * Forward-compat: larger anchor_size_bytes is accepted.
//   * Size budget locked by static_assert + explicit test.
//
// CRC32 is shared with gain_table.cpp (Rule #23) and is covered
// extensively by test_gain_table.cpp; here we only assert the round-trip
// still produces a matching value — no need to retest the polynomial.
//
// @req SR-CTL-PIDGAIN-TABLE-001

#include "jihad/control/pid_cascade_gain_table.hpp"

#include "jihad/control/gain_table.hpp"             // crc32_ieee — shared (Rule #23)
#include "jihad/control/three_loop_gain_table.hpp"  // JTLS magic — cross-format guard

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <vector>

using jihad::control::crc32_ieee;
using jihad::control::load_pid_cascade_gain_table;
using jihad::control::PID_CASCADE_GAIN_TABLE_MAGIC;
using jihad::control::PID_CASCADE_GAIN_TABLE_VERSION_MAJOR;
using jihad::control::PID_CASCADE_GAIN_TABLE_VERSION_MINOR;
using jihad::control::PidCascadeGainAnchor;
using jihad::control::PidCascadeGainTableFooter;
using jihad::control::PidCascadeGainTableHeader;
using jihad::control::PidCascadeGainTableLoadResult;
using jihad::control::PidCascadeGainTableView;

namespace {

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// Build a well-formed JPID buffer with `mach_count` × `altitude_count`
// anchors. Each anchor at grid index (i_m, i_h) gets identifying values:
//   anchor.mach       = 0.5 + 0.5 * i_m
//   anchor.altitude_m = 1000.0 * i_h
//   the 12 gains      = {1..12}.0 + base,  base = i_m + 0.1 * i_h
//
// The unique fingerprint per cell + per gain lets the row-major access
// test detect any off-by-one in offset arithmetic.
std::vector<std::uint8_t> make_buffer(std::uint32_t mach_count,
                                       std::uint32_t altitude_count) {
    const std::uint32_t anchor_count = mach_count * altitude_count;
    const std::size_t total =
        sizeof(PidCascadeGainTableHeader) +
        static_cast<std::size_t>(anchor_count) * sizeof(PidCascadeGainAnchor) +
        sizeof(PidCascadeGainTableFooter);

    std::vector<std::uint8_t> buf(total, 0);

    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->magic = PID_CASCADE_GAIN_TABLE_MAGIC;
    h->version_major = PID_CASCADE_GAIN_TABLE_VERSION_MAJOR;
    h->version_minor = PID_CASCADE_GAIN_TABLE_VERSION_MINOR;
    h->reserved0 = 0;
    h->reserved1 = 0;
    h->mach_count = mach_count;
    h->altitude_count = altitude_count;
    h->anchor_count = anchor_count;
    h->anchor_size_bytes = sizeof(PidCascadeGainAnchor);
    h->reserved2 = 0;

    auto* a = reinterpret_cast<PidCascadeGainAnchor*>(
        buf.data() + sizeof(PidCascadeGainTableHeader));
    for (std::uint32_t i = 0; i < mach_count; ++i) {
        for (std::uint32_t j = 0; j < altitude_count; ++j) {
            auto& anchor = a[i * altitude_count + j];
            anchor.mach = 0.5 + 0.5 * static_cast<double>(i);
            anchor.altitude_m = 1000.0 * static_cast<double>(j);
            const double base =
                static_cast<double>(i) + 0.1 * static_cast<double>(j);
            anchor.kp_rate_pitch = 1.0 + base;
            anchor.ki_rate_pitch = 2.0 + base;
            anchor.kd_rate_pitch = 3.0 + base;
            anchor.kp_rate_yaw = 4.0 + base;
            anchor.ki_rate_yaw = 5.0 + base;
            anchor.kd_rate_yaw = 6.0 + base;
            anchor.kp_rate_roll = 7.0 + base;
            anchor.ki_rate_roll = 8.0 + base;
            anchor.kd_rate_roll = 9.0 + base;
            anchor.k_att_pitch = 10.0 + base;
            anchor.k_att_yaw = 11.0 + base;
            anchor.k_att_roll = 12.0 + base;
        }
    }

    const std::size_t crc_region = total - sizeof(PidCascadeGainTableFooter);
    const std::uint32_t crc = crc32_ieee(buf.data(), crc_region);
    std::memcpy(buf.data() + crc_region, &crc, sizeof(crc));
    return buf;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Size budget (compile-time + runtime)
// ---------------------------------------------------------------------------

TEST(PidCascadeGainTableSizes, HeaderIs32Bytes) {
    EXPECT_EQ(sizeof(PidCascadeGainTableHeader), 32u);
}

TEST(PidCascadeGainTableSizes, AnchorIs112Bytes) {
    EXPECT_EQ(sizeof(PidCascadeGainAnchor), 112u);
}

TEST(PidCascadeGainTableSizes, FooterIs4Bytes) {
    EXPECT_EQ(sizeof(PidCascadeGainTableFooter), 4u);
}

// 50-anchor schedule sanity: header + 50*112 + 4 = 5 636 bytes — still
// comfortably inside a few-KB flash partition.
TEST(PidCascadeGainTableSizes, FiftyAnchorTableUnder8Kb) {
    constexpr std::size_t k50 = sizeof(PidCascadeGainTableHeader) +
                                 50 * sizeof(PidCascadeGainAnchor) +
                                 sizeof(PidCascadeGainTableFooter);
    EXPECT_LT(k50, 8 * 1024u);
}

// ---------------------------------------------------------------------------
// 2. Magic value lock — protects against accidental drift if someone
//    "fixes" the spelling.
// ---------------------------------------------------------------------------

TEST(PidCascadeGainTableMagic, IsJPIDLittleEndian) {
    // 'J' = 0x4A, 'P' = 0x50, 'I' = 0x49, 'D' = 0x44.
    // Little-endian as uint32: 0x4449504A.
    EXPECT_EQ(PID_CASCADE_GAIN_TABLE_MAGIC, 0x4449504AU);

    std::uint8_t bytes[4]{};
    std::memcpy(bytes, &PID_CASCADE_GAIN_TABLE_MAGIC, 4);
    EXPECT_EQ(bytes[0], 'J');
    EXPECT_EQ(bytes[1], 'P');
    EXPECT_EQ(bytes[2], 'I');
    EXPECT_EQ(bytes[3], 'D');
}

// ---------------------------------------------------------------------------
// 3. load_pid_cascade_gain_table — happy path round-trip
// ---------------------------------------------------------------------------

TEST(PidCascadeGainTableLoad, AcceptsWellFormedBuffer) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);  // 12 anchors
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::Ok);
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->magic, PID_CASCADE_GAIN_TABLE_MAGIC);
    EXPECT_EQ(view.header->anchor_count, 12u);
    EXPECT_EQ(view.header->mach_count, 4u);
    EXPECT_EQ(view.header->altitude_count, 3u);
    EXPECT_EQ(view.header->anchor_size_bytes, sizeof(PidCascadeGainAnchor));
    EXPECT_EQ(view.header->version_major, PID_CASCADE_GAIN_TABLE_VERSION_MAJOR);
}

TEST(PidCascadeGainTableLoad, RoundTripFieldsAreBitExact) {
    auto buf = make_buffer(/*mach=*/3, /*alt=*/2);
    PidCascadeGainTableView view;
    ASSERT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::Ok);

    // Anchor (1, 1) — generated by make_buffer as:
    //   mach = 1.0, alt = 1000, base = 1 + 0.1 = 1.1
    //   gains = {1..12}.0 + 1.1
    const auto& anchor = view.at(1, 1);
    EXPECT_DOUBLE_EQ(anchor.mach, 1.0);
    EXPECT_DOUBLE_EQ(anchor.altitude_m, 1000.0);
    EXPECT_DOUBLE_EQ(anchor.kp_rate_pitch, 2.1);
    EXPECT_DOUBLE_EQ(anchor.ki_rate_pitch, 3.1);
    EXPECT_DOUBLE_EQ(anchor.kd_rate_pitch, 4.1);
    EXPECT_DOUBLE_EQ(anchor.kp_rate_yaw, 5.1);
    EXPECT_DOUBLE_EQ(anchor.ki_rate_yaw, 6.1);
    EXPECT_DOUBLE_EQ(anchor.kd_rate_yaw, 7.1);
    EXPECT_DOUBLE_EQ(anchor.kp_rate_roll, 8.1);
    EXPECT_DOUBLE_EQ(anchor.ki_rate_roll, 9.1);
    EXPECT_DOUBLE_EQ(anchor.kd_rate_roll, 10.1);
    EXPECT_DOUBLE_EQ(anchor.k_att_pitch, 11.1);
    EXPECT_DOUBLE_EQ(anchor.k_att_yaw, 12.1);
    EXPECT_DOUBLE_EQ(anchor.k_att_roll, 13.1);
}

TEST(PidCascadeGainTableLoad, ViewLookupHonoursRowMajorOrdering) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);
    PidCascadeGainTableView view;
    ASSERT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::Ok);

    // Anchor (2, 1) → mach=1.5, alt=1000, base=2.1, kp_rate_pitch=3.1
    const auto& a21 = view.at(2, 1);
    EXPECT_DOUBLE_EQ(a21.mach, 1.5);
    EXPECT_DOUBLE_EQ(a21.altitude_m, 1000.0);
    EXPECT_DOUBLE_EQ(a21.kp_rate_pitch, 3.1);

    // Anchor (3, 2) → mach=2.0, alt=2000, base=3.2, k_att_roll=15.2
    const auto& a32 = view.at(3, 2);
    EXPECT_DOUBLE_EQ(a32.mach, 2.0);
    EXPECT_DOUBLE_EQ(a32.altitude_m, 2000.0);
    EXPECT_DOUBLE_EQ(a32.k_att_roll, 15.2);
}

TEST(PidCascadeGainTableLoad, AcceptsLargerAnchorSizeForwardCompat) {
    constexpr std::size_t kExtra = 8;
    auto base = make_buffer(/*mach=*/2, /*alt=*/2);  // 4 anchors

    const std::uint32_t anchor_count = 4;
    const std::size_t new_anchor_size = sizeof(PidCascadeGainAnchor) + kExtra;
    const std::size_t total =
        sizeof(PidCascadeGainTableHeader) +
        anchor_count * new_anchor_size +
        sizeof(PidCascadeGainTableFooter);
    std::vector<std::uint8_t> wide(total, 0);

    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(wide.data());
    *h = *reinterpret_cast<const PidCascadeGainTableHeader*>(base.data());
    h->anchor_size_bytes = static_cast<std::uint32_t>(new_anchor_size);

    for (std::uint32_t i = 0; i < anchor_count; ++i) {
        std::memcpy(
            wide.data() + sizeof(PidCascadeGainTableHeader) + i * new_anchor_size,
            base.data() + sizeof(PidCascadeGainTableHeader) +
                i * sizeof(PidCascadeGainAnchor),
            sizeof(PidCascadeGainAnchor));
        // Trailing kExtra bytes stay zero — a future additive field we
        // don't understand yet.
    }
    const std::size_t crc_region = total - sizeof(PidCascadeGainTableFooter);
    const std::uint32_t crc = crc32_ieee(wide.data(), crc_region);
    std::memcpy(wide.data() + crc_region, &crc, sizeof(crc));

    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(wide.data(), wide.size(), &view),
              PidCascadeGainTableLoadResult::Ok);
}

// ---------------------------------------------------------------------------
// 4. load_pid_cascade_gain_table — rejection branches
// ---------------------------------------------------------------------------

TEST(PidCascadeGainTableLoadRejection, NullBuffer) {
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(nullptr, 100, &view),
              PidCascadeGainTableLoadResult::TooSmall);
    EXPECT_EQ(view.header, nullptr);
}

TEST(PidCascadeGainTableLoadRejection, EmptyBuffer) {
    std::vector<std::uint8_t> empty;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(empty.data(), empty.size(), &view),
              PidCascadeGainTableLoadResult::TooSmall);
}

TEST(PidCascadeGainTableLoadRejection, BufferShorterThanHeaderPlusFooter) {
    std::vector<std::uint8_t> tiny(8, 0);  // < 32 + 4
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(tiny.data(), tiny.size(), &view),
              PidCascadeGainTableLoadResult::TooSmall);
}

TEST(PidCascadeGainTableLoadRejection, BadMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->magic = 0xDEADBEEF;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadMagic);
}

// Defends against confusion with the JGTB (LQR) format.
TEST(PidCascadeGainTableLoadRejection, RejectsJGTBMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->magic = jihad::control::GAIN_TABLE_MAGIC;  // 'JGTB'
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadMagic);
}

// Defends against confusion with the JTLS (three-loop) format — same
// 32-byte header shape, so the magic word is the ONLY discriminator.
TEST(PidCascadeGainTableLoadRejection, RejectsJTLSMagic) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->magic = jihad::control::THREE_LOOP_GAIN_TABLE_MAGIC;  // 'JTLS'
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadMagic);
}

TEST(PidCascadeGainTableLoadRejection, BadVersionMajor) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->version_major = 99;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadVersion);
}

TEST(PidCascadeGainTableLoadRejection, ZeroMachCount) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->mach_count = 0;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadAnchorCount);
}

TEST(PidCascadeGainTableLoadRejection, ZeroAltitudeCount) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->altitude_count = 0;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadAnchorCount);
}

TEST(PidCascadeGainTableLoadRejection, AnchorCountMismatch) {
    auto buf = make_buffer(2, 3);  // 6 anchors
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->anchor_count = 5;  // claim 5 despite 2×3 = 6
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadAnchorCount);
}

TEST(PidCascadeGainTableLoadRejection, AnchorSizeTooSmall) {
    auto buf = make_buffer(1, 1);
    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->anchor_size_bytes = sizeof(PidCascadeGainAnchor) - 8;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadAnchorSize);
}

TEST(PidCascadeGainTableLoadRejection, LengthMismatchTruncated) {
    auto buf = make_buffer(2, 2);  // 4 anchors
    buf.pop_back();                // drop last byte of footer
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::LengthMismatch);
}

TEST(PidCascadeGainTableLoadRejection, LengthMismatchTrailingGarbage) {
    auto buf = make_buffer(2, 2);
    buf.push_back(0xAB);
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::LengthMismatch);
}

TEST(PidCascadeGainTableLoadRejection, CrcCorruptionMidAnchor) {
    auto buf = make_buffer(3, 3);  // 9 anchors
    const std::size_t target =
        sizeof(PidCascadeGainTableHeader) + 4 * sizeof(PidCascadeGainAnchor) + 16;
    buf[target] ^= 0x01;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadCrc);
}

TEST(PidCascadeGainTableLoadRejection, CrcCorruptionInFooter) {
    auto buf = make_buffer(2, 2);
    buf[buf.size() - 2] ^= 0xFF;
    PidCascadeGainTableView view;
    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadCrc);
}

// ---------------------------------------------------------------------------
// 5. View zeroing — failure paths must NEVER leave stale pointers.
// ---------------------------------------------------------------------------

TEST(PidCascadeGainTableLoadRejection, FailedLoadZeroesView) {
    auto buf = make_buffer(2, 2);
    PidCascadeGainTableView view;
    view.header = reinterpret_cast<PidCascadeGainTableHeader*>(0xDEAD);
    view.anchors = reinterpret_cast<PidCascadeGainAnchor*>(0xBEEF);
    view.stored_crc = 0xCAFEBABE;

    auto* h = reinterpret_cast<PidCascadeGainTableHeader*>(buf.data());
    h->magic = 0;  // force BadMagic

    EXPECT_EQ(load_pid_cascade_gain_table(buf.data(), buf.size(), &view),
              PidCascadeGainTableLoadResult::BadMagic);
    EXPECT_EQ(view.header, nullptr);
    EXPECT_EQ(view.anchors, nullptr);
    EXPECT_EQ(view.stored_crc, 0u);
}
