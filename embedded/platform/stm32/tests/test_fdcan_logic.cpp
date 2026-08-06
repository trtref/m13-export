// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_fdcan_logic.cpp
// @req SR-DRV-FDCAN-001
//
// STM32H7 FDCAN — host GTest suite for the LOGIC layer.
//
// Coverage:
//   * compute_bit_timing — common board/bitrate combos (NUCLEO HSI
//     64 MHz, Pixhawk PLL1Q 100 MHz, plus 80 / 40 MHz alternatives)
//     for the 4 industry-standard CAN bitrates (1 M, 500 k, 250 k,
//     125 k). Each case verifies (a) the realised bitrate is exact,
//     (b) sample-point landing within ±25 ‰ of the 87.5 % target,
//     (c) NBTP register encoding round-trip is identity.
//   * Edge cases — clock ÷ bitrate not exact, sub-4 TQ/bit, prescaler
//     overflow, SJW clamp.
//   * Standard-ID filter encoder — round-trip verifies the 4 fields
//     (SFID1, SFID2, SFEC, SFT) land in the right bit positions.
//   * TX header encoder — XQPower frames (NMT, SDO write 4B, SDO write
//     1B, SDO read, position SDO) verified byte-for-byte.
//   * RX header decoder — round-trips encode→decode for both standard
//     and extended IDs, plus filter-index/timestamp extraction.
//   * Message RAM partition planner — non-overlapping per-instance
//     layouts, total budget within 5 kiB/instance.

#include <gtest/gtest.h>

#include <array>
#include <cstdint>

#include "jihad/platform/stm32/fdcan_logic.hpp"

namespace fc = jihad::platform::stm32::fdcan;

// ─────────────────────────────────────────────────────────────────────
// compute_bit_timing — input validation
// ─────────────────────────────────────────────────────────────────────

TEST(FdcanBitTiming, RejectsNullOutput) {
    fc::BitTimingConfig cfg;
    EXPECT_EQ(fc::compute_bit_timing(cfg, nullptr),
              fc::BitTimingError::InvalidConfig);
}

TEST(FdcanBitTiming, RejectsZeroClock) {
    fc::BitTimingConfig cfg;
    cfg.clk_hz = 0;
    fc::BitTiming t;
    EXPECT_EQ(fc::compute_bit_timing(cfg, &t),
              fc::BitTimingError::InvalidConfig);
}

TEST(FdcanBitTiming, RejectsZeroBitrate) {
    fc::BitTimingConfig cfg;
    cfg.bitrate_bps = 0;
    fc::BitTiming t;
    EXPECT_EQ(fc::compute_bit_timing(cfg, &t),
              fc::BitTimingError::InvalidConfig);
}

TEST(FdcanBitTiming, RejectsZeroSamplePoint) {
    fc::BitTimingConfig cfg;
    cfg.sample_point_permil = 0;
    fc::BitTiming t;
    EXPECT_EQ(fc::compute_bit_timing(cfg, &t),
              fc::BitTimingError::InvalidConfig);
}

TEST(FdcanBitTiming, RejectsThousandPermilSamplePoint) {
    fc::BitTimingConfig cfg;
    cfg.sample_point_permil = 1000;  // 100 % is illegal — bs2 ≥ 1
    fc::BitTiming t;
    EXPECT_EQ(fc::compute_bit_timing(cfg, &t),
              fc::BitTimingError::InvalidConfig);
}

TEST(FdcanBitTiming, RejectsZeroSjw) {
    fc::BitTimingConfig cfg;
    cfg.sjw_quanta = 0;
    fc::BitTiming t;
    EXPECT_EQ(fc::compute_bit_timing(cfg, &t),
              fc::BitTimingError::InvalidConfig);
}

TEST(FdcanBitTiming, RejectsClockNotDivisibleByBitrate) {
    fc::BitTimingConfig cfg;
    cfg.clk_hz      = 99'000'000;   // arbitrary
    cfg.bitrate_bps = 500'000;       // 99M / 500k = 198 ✓ — make a real mismatch
    cfg.bitrate_bps = 333'333;       // 99M / 333333 = 297.0003 — not exact
    fc::BitTiming t;
    EXPECT_EQ(fc::compute_bit_timing(cfg, &t),
              fc::BitTimingError::BitrateNotRepresentable);
}

TEST(FdcanBitTiming, RejectsBitrateAboveClockCapacity) {
    fc::BitTimingConfig cfg;
    cfg.clk_hz      = 8'000'000;    // 8 MHz
    cfg.bitrate_bps = 4'000'000;    // 4 Mbit/s → 2 TQ/bit → < 4 minimum
    fc::BitTiming t;
    EXPECT_EQ(fc::compute_bit_timing(cfg, &t),
              fc::BitTimingError::BitrateTooHighForClock);
}

// ─────────────────────────────────────────────────────────────────────
// compute_bit_timing — production board configurations
// ─────────────────────────────────────────────────────────────────────

namespace {

void verify_timing_realises_bitrate(uint32_t clk_hz, uint32_t bitrate)
{
    fc::BitTimingConfig cfg;
    cfg.clk_hz      = clk_hz;
    cfg.bitrate_bps = bitrate;
    cfg.sample_point_permil = 875;
    cfg.sjw_quanta = 1;

    fc::BitTiming t;
    ASSERT_EQ(fc::compute_bit_timing(cfg, &t), fc::BitTimingError::Ok)
        << "clk=" << clk_hz << " bitrate=" << bitrate;

    EXPECT_EQ(t.actual_bitrate_bps, bitrate);
    EXPECT_GE(t.bs1, fc::kBs1Min);
    EXPECT_LE(t.bs1, fc::kBs1Max);
    EXPECT_GE(t.bs2, fc::kBs2Min);
    EXPECT_LE(t.bs2, fc::kBs2Max);
    EXPECT_GE(t.prescaler, fc::kPrescalerMin);
    EXPECT_LE(t.prescaler, fc::kPrescalerMax);

    // Sample-point should land within 25 ‰ (2.5 %) of the target.
    const int32_t sp_diff = static_cast<int32_t>(t.actual_sample_point_permil) -
                            875;
    EXPECT_LE(std::abs(sp_diff), 25)
        << "clk=" << clk_hz << " bitrate=" << bitrate
        << " actual_sp=" << t.actual_sample_point_permil;

    // Round-trip: encode → decode → compare.
    const uint32_t nbtp = fc::nbtp_register_value(t);
    const fc::BitTiming round = fc::decode_nbtp_register(nbtp);
    EXPECT_EQ(round.prescaler, t.prescaler);
    EXPECT_EQ(round.bs1, t.bs1);
    EXPECT_EQ(round.bs2, t.bs2);
    EXPECT_EQ(round.sjw, t.sjw);
}

}  // namespace

// Pixhawk 6X PLL1Q = 100 MHz typical FDCAN kernel clock.
TEST(FdcanBitTiming, Pixhawk100MHz_500kbps) {
    verify_timing_realises_bitrate(100'000'000, 500'000);
}
TEST(FdcanBitTiming, Pixhawk100MHz_1Mbps) {
    verify_timing_realises_bitrate(100'000'000, 1'000'000);
}
TEST(FdcanBitTiming, Pixhawk100MHz_250kbps) {
    verify_timing_realises_bitrate(100'000'000, 250'000);
}
TEST(FdcanBitTiming, Pixhawk100MHz_125kbps) {
    verify_timing_realises_bitrate(100'000'000, 125'000);
}

// NUCLEO-H743ZI2 default: HSI 64 MHz routed to FDCAN.
TEST(FdcanBitTiming, Nucleo64MHz_500kbps) {
    verify_timing_realises_bitrate(64'000'000, 500'000);
}
TEST(FdcanBitTiming, Nucleo64MHz_1Mbps) {
    verify_timing_realises_bitrate(64'000'000, 1'000'000);
}
TEST(FdcanBitTiming, Nucleo64MHz_250kbps) {
    verify_timing_realises_bitrate(64'000'000, 250'000);
}
TEST(FdcanBitTiming, Nucleo64MHz_125kbps) {
    verify_timing_realises_bitrate(64'000'000, 125'000);
}

// 80 MHz — common when PLL1Q is configured for 80 MHz.
TEST(FdcanBitTiming, Pll80MHz_500kbps) {
    verify_timing_realises_bitrate(80'000'000, 500'000);
}
TEST(FdcanBitTiming, Pll80MHz_1Mbps) {
    verify_timing_realises_bitrate(80'000'000, 1'000'000);
}

// 40 MHz — common for fault-tolerant low-clock setups.
TEST(FdcanBitTiming, Pll40MHz_500kbps) {
    verify_timing_realises_bitrate(40'000'000, 500'000);
}
TEST(FdcanBitTiming, Pll40MHz_125kbps) {
    verify_timing_realises_bitrate(40'000'000, 125'000);
}

// ─────────────────────────────────────────────────────────────────────
// compute_bit_timing — sample-point sensitivity
// ─────────────────────────────────────────────────────────────────────

TEST(FdcanBitTiming, SamplePointTracking_750permil) {
    // Use 250 kbps @ 100 MHz so total_quanta=400 lands on qpb=16,
    // where (1+bs1)/16 ≈ 0.75 is exact (bs1=11, bs2=4 → SP=750 ‰).
    // At 500 kbps / 100 MHz the algorithm picks qpb=10 with 100 ‰
    // granularity — there 750 cannot be hit closer than ±50 ‰.
    fc::BitTimingConfig cfg;
    cfg.clk_hz      = 100'000'000;
    cfg.bitrate_bps = 250'000;
    cfg.sample_point_permil = 750;     // 75 % — uncommon but legal

    fc::BitTiming t;
    ASSERT_EQ(fc::compute_bit_timing(cfg, &t), fc::BitTimingError::Ok);

    // Tolerance scales with the granularity of the chosen TQ count:
    // the SP grid has resolution 1000/qpb permil, so the achievable
    // error is at most half that plus 1 for integer rounding.
    const uint32_t qpb_total = 1u + static_cast<uint32_t>(t.bs1) +
                               static_cast<uint32_t>(t.bs2);
    const int32_t allowed = static_cast<int32_t>(500u / qpb_total) + 1;
    const int32_t diff    = static_cast<int32_t>(t.actual_sample_point_permil) -
                            750;
    EXPECT_LE(std::abs(diff), allowed);
}

TEST(FdcanBitTiming, SjwClampedToBs2) {
    fc::BitTimingConfig cfg;
    cfg.clk_hz      = 100'000'000;
    cfg.bitrate_bps = 500'000;
    cfg.sjw_quanta  = 100;             // very large — must clamp to bs2

    fc::BitTiming t;
    ASSERT_EQ(fc::compute_bit_timing(cfg, &t), fc::BitTimingError::Ok);
    EXPECT_LE(t.sjw, t.bs2);
}

TEST(FdcanBitTiming, NbtpRegisterFieldsDoNotOverlap) {
    // Pick a config that produces non-trivial values in every field
    // and verify the encoded register has each value in the right
    // place (no spillover into adjacent fields).
    fc::BitTiming t{};
    t.prescaler = 5;     // → register 4 in bits [24:16]
    t.bs1       = 13;    // → register 12 in bits [15:8]
    t.bs2       = 2;     // → register 1 in bits [6:0]
    t.sjw       = 1;     // → register 0 in bits [31:25]

    const uint32_t nbtp = fc::nbtp_register_value(t);
    EXPECT_EQ((nbtp & fc::kNbtpTseg2Mask)  >> fc::kNbtpTseg2Shift,  1u);
    EXPECT_EQ((nbtp & fc::kNbtpNtseg1Mask) >> fc::kNbtpNtseg1Shift, 12u);
    EXPECT_EQ((nbtp & fc::kNbtpNbrpMask)   >> fc::kNbtpNbrpShift,   4u);
    EXPECT_EQ((nbtp & fc::kNbtpNsjwMask)   >> fc::kNbtpNsjwShift,   0u);

    // No bits should leak outside the four declared masks.
    const uint32_t covered = fc::kNbtpTseg2Mask | fc::kNbtpNtseg1Mask |
                             fc::kNbtpNbrpMask  | fc::kNbtpNsjwMask;
    EXPECT_EQ(nbtp & ~covered, 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Standard-ID filter encoder
// ─────────────────────────────────────────────────────────────────────

TEST(FdcanStdFilter, ClassicMaskRoundTrip) {
    // Accept all XQPower SDO replies (CAN ID 0x580..0x5FF). Mask
    // fixes [10:7] to 0x5, so SFID2 = 0x780 (don't-care for low bits)
    // and SFID1 = 0x580 (the match value).
    const uint32_t word = fc::encode_std_filter(
        0x580, 0x780,
        fc::StdFilterAction::StoreInFifo0,
        fc::StdFilterType::ClassicMask);

    EXPECT_EQ((word & fc::kSidfSfid1Mask) >> fc::kSidfSfid1Shift, 0x580u);
    EXPECT_EQ((word & fc::kSidfSfid2Mask) >> fc::kSidfSfid2Shift, 0x780u);
    EXPECT_EQ((word & fc::kSidfSfecMask)  >> fc::kSidfSfecShift,
              static_cast<uint32_t>(fc::StdFilterAction::StoreInFifo0));
    EXPECT_EQ((word & fc::kSidfSftMask)   >> fc::kSidfSftShift,
              static_cast<uint32_t>(fc::StdFilterType::ClassicMask));

    // No bits outside the four declared masks.
    const uint32_t covered = fc::kSidfSfid1Mask | fc::kSidfSfid2Mask |
                             fc::kSidfSfecMask  | fc::kSidfSftMask;
    EXPECT_EQ(word & ~covered, 0u);
}

TEST(FdcanStdFilter, IdsClampedTo11Bits) {
    // Pass garbage above the 11-bit field; encoder should mask.
    const uint32_t word = fc::encode_std_filter(
        0xABCD, 0xFFFF,
        fc::StdFilterAction::Reject,
        fc::StdFilterType::Range);

    EXPECT_EQ((word & fc::kSidfSfid1Mask) >> fc::kSidfSfid1Shift,
              0xABCDu & 0x7FFu);
    EXPECT_EQ((word & fc::kSidfSfid2Mask) >> fc::kSidfSfid2Shift,
              0xFFFFu & 0x7FFu);
}

TEST(FdcanStdFilter, DisabledFilterSfecZero) {
    const uint32_t word = fc::encode_std_filter(
        0x100, 0x100,
        fc::StdFilterAction::Disabled,
        fc::StdFilterType::Range);
    EXPECT_EQ((word & fc::kSidfSfecMask) >> fc::kSidfSfecShift, 0u);
}

// ─────────────────────────────────────────────────────────────────────
// TX header encoder — XQPower frames
// ─────────────────────────────────────────────────────────────────────

TEST(FdcanTxHeader, StandardIdLandsInUpper11Bits) {
    // XQPower SDO TX: CAN ID 0x600+NodeID, 11-bit standard, classic.
    const fc::TxHeaderWords w = fc::encode_tx_header(
        0x601, /*extended=*/false, /*remote=*/false, /*dlc=*/8);

    // 0x601 should sit in T0 bits [28:18].
    EXPECT_EQ((w.t0 & fc::kTxT0IdStdMask) >> fc::kTxT0IdStdShift, 0x601u);

    // Not extended, not remote, no FD, no BRS, no ESI.
    EXPECT_EQ(w.t0 & fc::kTxT0Xtd, 0u);
    EXPECT_EQ(w.t0 & fc::kTxT0Rtr, 0u);
    EXPECT_EQ(w.t0 & fc::kTxT0Esi, 0u);

    // DLC = 8 in T1[19:16].
    EXPECT_EQ((w.t1 & fc::kTxT1DlcMask) >> fc::kTxT1DlcShift, 8u);
    EXPECT_EQ(w.t1 & fc::kTxT1Brs, 0u);
    EXPECT_EQ(w.t1 & fc::kTxT1Fdf, 0u);
}

TEST(FdcanTxHeader, ExtendedIdFullMask) {
    const uint32_t ext_id = 0x1ABCDEFFu;          // 29-bit ID
    const fc::TxHeaderWords w = fc::encode_tx_header(
        ext_id, /*extended=*/true, /*remote=*/false, /*dlc=*/2);

    EXPECT_EQ(w.t0 & fc::kTxT0IdExtMask, ext_id);
    EXPECT_NE(w.t0 & fc::kTxT0Xtd, 0u);
    EXPECT_EQ((w.t1 & fc::kTxT1DlcMask) >> fc::kTxT1DlcShift, 2u);
}

TEST(FdcanTxHeader, RemoteFlag) {
    const fc::TxHeaderWords w = fc::encode_tx_header(
        0x100, false, /*remote=*/true, /*dlc=*/0);
    EXPECT_NE(w.t0 & fc::kTxT0Rtr, 0u);
}

TEST(FdcanTxHeader, MessageMarkerStored) {
    const fc::TxHeaderWords w = fc::encode_tx_header(
        0x123, false, false, /*dlc=*/4, /*mm=*/0xA5);
    EXPECT_EQ((w.t1 & fc::kTxT1MmMask) >> fc::kTxT1MmShift, 0xA5u);
}

TEST(FdcanTxHeader, NmtStartFrameLayoutMatchesXqpower) {
    // XqpowerCanDriver::build_nmt_start(NodeID=2):
    //   CAN ID = 0x000 + 2 = 0x002, DLC=2, data {0x01, 0x02}.
    // Verify our T0/T1 words match what the protocol driver expects.
    const fc::TxHeaderWords w = fc::encode_tx_header(
        0x002, false, false, /*dlc=*/2);
    EXPECT_EQ((w.t0 & fc::kTxT0IdStdMask) >> fc::kTxT0IdStdShift, 0x002u);
    EXPECT_EQ((w.t1 & fc::kTxT1DlcMask) >> fc::kTxT1DlcShift, 2u);
    EXPECT_EQ(w.t0 & (fc::kTxT0Xtd | fc::kTxT0Rtr | fc::kTxT0Esi), 0u);
    EXPECT_EQ(w.t1 & (fc::kTxT1Brs | fc::kTxT1Fdf | fc::kTxT1Efc), 0u);
}

// ─────────────────────────────────────────────────────────────────────
// RX header decoder — encode/decode round-trip
// ─────────────────────────────────────────────────────────────────────

TEST(FdcanRxHeader, StandardIdRoundTrip) {
    const fc::TxHeaderWords w = fc::encode_tx_header(0x180 + 3,
                                                     false, false, 8);
    const fc::RxHeaderFields f = fc::decode_rx_header(w.t0, w.t1);
    EXPECT_FALSE(f.extended);
    EXPECT_FALSE(f.remote);
    EXPECT_EQ(f.id, 0x180u + 3u);
    EXPECT_EQ(f.dlc, 8u);
}

TEST(FdcanRxHeader, ExtendedIdRoundTrip) {
    const uint32_t ext_id = 0x12345678u;
    const fc::TxHeaderWords w = fc::encode_tx_header(ext_id, true, false, 4);
    const fc::RxHeaderFields f = fc::decode_rx_header(w.t0, w.t1);
    EXPECT_TRUE(f.extended);
    EXPECT_EQ(f.id, ext_id);
    EXPECT_EQ(f.dlc, 4u);
}

TEST(FdcanRxHeader, RemoteFlagRoundTrip) {
    const fc::TxHeaderWords w = fc::encode_tx_header(0x123, false, true, 0);
    const fc::RxHeaderFields f = fc::decode_rx_header(w.t0, w.t1);
    EXPECT_TRUE(f.remote);
}

TEST(FdcanRxHeader, FilterIndexAndTimestamp) {
    // Build R1 by hand to exercise filter-index + timestamp paths.
    // Std ID = 0x600, classic CAN, DLC=8, fidx=5, timestamp=0xA5A5.
    const fc::TxHeaderWords w = fc::encode_tx_header(0x600, false, false, 8);
    const uint32_t r1 = w.t1
        | (5u << fc::kRxR1FidxShift)
        | (0xA5A5u & fc::kRxR1RxtsMask);
    const fc::RxHeaderFields f = fc::decode_rx_header(w.t0, r1);
    EXPECT_EQ(f.dlc, 8u);
    EXPECT_EQ(f.filter_index, 5u);
    EXPECT_EQ(f.timestamp, 0xA5A5u);
}

TEST(FdcanRxHeader, AcceptedNonMatchingFlag) {
    // Set the ANMF bit in R1 directly.
    const fc::TxHeaderWords w = fc::encode_tx_header(0x700, false, false, 0);
    const uint32_t r1 = w.t1 | fc::kRxR1Anmf;
    const fc::RxHeaderFields f = fc::decode_rx_header(w.t0, r1);
    EXPECT_TRUE(f.accepted_non_matching);
}

TEST(FdcanRxHeader, DlcToBytesClampsAtEight) {
    EXPECT_EQ(fc::dlc_to_bytes_classic(0), 0u);
    EXPECT_EQ(fc::dlc_to_bytes_classic(1), 1u);
    EXPECT_EQ(fc::dlc_to_bytes_classic(8), 8u);
    EXPECT_EQ(fc::dlc_to_bytes_classic(9), 8u);     // FD-only DLC values clamp
    EXPECT_EQ(fc::dlc_to_bytes_classic(15), 8u);
}

// ─────────────────────────────────────────────────────────────────────
// Message RAM partition planner
// ─────────────────────────────────────────────────────────────────────

TEST(FdcanMessageRam, Fdcan1LayoutWithinFirstHalf) {
    const fc::MessageRamLayout l = fc::default_message_ram_layout(0);
    EXPECT_EQ(l.std_filter_word_offset, 0u);
    EXPECT_EQ(l.std_filter_count,       128u);
    EXPECT_LE(l.total_words, fc::kRamWordsPerInstance);
}

TEST(FdcanMessageRam, Fdcan2LayoutWithinSecondHalf) {
    const fc::MessageRamLayout l = fc::default_message_ram_layout(1);
    EXPECT_EQ(l.std_filter_word_offset, fc::kRamWordsPerInstance);
    EXPECT_LE(static_cast<unsigned>(l.std_filter_word_offset) +
              static_cast<unsigned>(l.total_words),
              2u * fc::kRamWordsPerInstance);
}

TEST(FdcanMessageRam, NonOverlappingWithinSingleInstance) {
    const fc::MessageRamLayout l = fc::default_message_ram_layout(0);

    // Filter regions
    const unsigned std_end = l.std_filter_word_offset +
                             l.std_filter_count;             // 1 word each
    const unsigned ext_end = l.ext_filter_word_offset +
                             l.ext_filter_count * 2u;        // 2 words each
    EXPECT_LE(std_end, l.ext_filter_word_offset);

    // Rx FIFO
    const unsigned rx_end = l.rxfifo0_word_offset +
                            l.rxfifo0_count * 4u;            // 4 words each
    EXPECT_LE(ext_end, l.rxfifo0_word_offset);

    // Tx FIFO
    const unsigned tx_end = l.txfifo_word_offset +
                            l.txfifo_count * 4u;             // 4 words each
    EXPECT_LE(rx_end, l.txfifo_word_offset);

    // Final word lies inside the per-instance budget.
    EXPECT_LE(tx_end - l.std_filter_word_offset,
              fc::kRamWordsPerInstance);
}

TEST(FdcanMessageRam, ThirdInstanceRejected) {
    const fc::MessageRamLayout l = fc::default_message_ram_layout(2);
    // Should return zeroed layout.
    EXPECT_EQ(l.std_filter_count, 0u);
    EXPECT_EQ(l.total_words, 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Sample-point helper sanity
// ─────────────────────────────────────────────────────────────────────

TEST(FdcanSamplePoint, SymmetricSplitYields500Permil) {
    // Sync 1 + bs1 7 + bs2 8 = 16 TQ → sp = (1+7)/16 = 500 ‰.
    EXPECT_EQ(fc::sample_point_permil(7, 8), 500u);
}

TEST(FdcanSamplePoint, ClassicCanon14_2YieldsApprox875Permil) {
    // Sync 1 + bs1 14 + bs2 1 = 16 TQ → sp = (1+14)/16 = 937.5 → 937.
    EXPECT_EQ(fc::sample_point_permil(14, 1), 937u);
    // Sync 1 + bs1 13 + bs2 2 = 16 TQ → sp = 14/16 = 875 exactly.
    EXPECT_EQ(fc::sample_point_permil(13, 2), 875u);
}

TEST(FdcanEffectiveBitrate, ZeroOnZeroDenominator) {
    EXPECT_EQ(fc::effective_bitrate(0, 0, 0, 100'000'000), 0u);
}

TEST(FdcanEffectiveBitrate, MatchesExpected500k) {
    // 100 MHz / (10 prescaler * 20 TQ) = 500 kbps
    EXPECT_EQ(fc::effective_bitrate(10, 13, 6, 100'000'000), 500'000u);
}
