// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/fdcan_logic.cpp
// @req SR-DRV-FDCAN-001
//
// STM32H7 FDCAN — JIHAD-authored LOGIC layer.  See fdcan_logic.hpp
// for the contract and provenance trail.

#include "jihad/platform/stm32/fdcan_logic.hpp"

namespace jihad::platform::stm32::fdcan {

namespace {

// Maximum useful TQ-per-bit count.  ≥ 1 Mbps → at most 10 quanta per
// bit; below 1 Mbps → up to 17.  This bound keeps the propagation
// segment short enough that the bus stays inside the ISO 11898-1
// nominal-bit-time budget (cable + transceiver round-trip).
constexpr unsigned max_quanta_per_bit_for(uint32_t bitrate_bps) noexcept {
    return (bitrate_bps >= 1'000'000u) ? 10u : 17u;
}

// Pick the (bs1, bs2) split for a given total `bs1 + bs2` so the
// resulting sample point is closest to `target_permil`. Both
// candidates produced by integer rounding are evaluated; the one
// closer to target wins (with a tie-break preferring the lower
// sample point — matches CAN-in-Automation guidance for industrial
// buses where late SP > early SP for noise tolerance).
//
// `total_bs` is `bs1 + bs2`. Returns (bs1, bs2) such that
//   bs1 + bs2 == total_bs,
//   bs1 ∈ [1 .. kBs1Max],
//   bs2 ∈ [1 .. kBs2Max].
// On infeasibility (total_bs too small or too large for the bounds),
// returns (0, 0).
struct SplitResult {
    uint16_t bs1 = 0;
    uint8_t  bs2 = 0;
    uint16_t actual_permil = 0;
};

constexpr SplitResult split_bs1_bs2(uint16_t total_bs,
                                    uint16_t target_permil) noexcept
{
    SplitResult r{};
    if (total_bs < 2u) return r;   // need at least 1 TQ in each segment

    // Solve sample_point ≈ target_permil:
    //   sp = (1 + bs1) / (1 + total_bs)
    //   bs1 = round(target * (1 + total_bs) / 1000) − 1
    const uint32_t base   = 1u + total_bs;     // total TQ per bit
    // Use ceiling-style rounding to land on the higher candidate
    // when the exact arithmetic falls between two integers.
    const uint32_t prod   = static_cast<uint32_t>(target_permil) * base;
    const uint32_t cand_a = (prod + 500u) / 1000u;   // round to nearest
    const uint32_t cand_b = prod / 1000u;            // round toward zero

    auto try_split = [&](uint32_t sp_target) -> SplitResult {
        SplitResult s{};
        if (sp_target == 0u) return s;
        const uint32_t bs1 = sp_target - 1u;
        const uint32_t bs2 = total_bs - bs1;
        if (bs1 < kBs1Min || bs1 > kBs1Max) return s;
        if (bs2 < kBs2Min || bs2 > kBs2Max) return s;
        s.bs1 = static_cast<uint16_t>(bs1);
        s.bs2 = static_cast<uint8_t>(bs2);
        s.actual_permil = sample_point_permil(s.bs1, s.bs2);
        return s;
    };

    SplitResult a = try_split(cand_a);
    SplitResult b = try_split(cand_b);

    auto err = [&](const SplitResult& s) -> uint32_t {
        if (s.bs1 == 0u) return 0xFFFFFFFFu;
        const int32_t diff = static_cast<int32_t>(s.actual_permil) -
                             static_cast<int32_t>(target_permil);
        return static_cast<uint32_t>(diff < 0 ? -diff : diff);
    };

    if (err(a) <= err(b) && a.bs1 != 0u) return a;
    if (b.bs1 != 0u) return b;
    return r;
}

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// compute_bit_timing
// ──────────────────────────────────────────────────────────────────────

BitTimingError compute_bit_timing(const BitTimingConfig& cfg,
                                  BitTiming* out) noexcept
{
    if (out == nullptr) return BitTimingError::InvalidConfig;
    if (cfg.clk_hz == 0u || cfg.bitrate_bps == 0u) {
        return BitTimingError::InvalidConfig;
    }
    if (cfg.sample_point_permil == 0u || cfg.sample_point_permil > 999u) {
        return BitTimingError::InvalidConfig;
    }
    if (cfg.sjw_quanta < kSjwMin || cfg.sjw_quanta > kSjwMax) {
        return BitTimingError::InvalidConfig;
    }

    // Step 1: total TQ across the bit must be exact (clk / bitrate).
    if (cfg.clk_hz % cfg.bitrate_bps != 0u) {
        return BitTimingError::BitrateNotRepresentable;
    }
    const uint32_t total_quanta = cfg.clk_hz / cfg.bitrate_bps;
    if (total_quanta < 4u) {
        // ISO 11898-1 requires ≥ 4 TQ/bit (sync + prop + ph1 + ph2).
        return BitTimingError::BitrateTooHighForClock;
    }

    // Step 2: find the largest divisor of total_quanta that is ≤
    // `max_quanta_per_bit`. That divisor becomes `quanta_per_bit`,
    // and prescaler = total_quanta / quanta_per_bit.
    const unsigned max_qpb = max_quanta_per_bit_for(cfg.bitrate_bps);
    unsigned qpb = 0u;
    for (unsigned cand = max_qpb; cand >= 4u; --cand) {
        if (total_quanta % cand == 0u) {
            const uint32_t prescaler = total_quanta / cand;
            if (prescaler >= kPrescalerMin && prescaler <= kPrescalerMax) {
                qpb = cand;
                break;
            }
        }
    }

    if (qpb == 0u) {
        // Try the wider fallback range — some clock/bitrate combos
        // (e.g. 100 MHz / 125 kbps = 800 TQ) need a TQ count > 17,
        // which is allowed by silicon. Walk up in larger steps so
        // the prescaler stays within 1..512.
        for (unsigned cand = (max_qpb < 25u) ? 25u : max_qpb;
             cand <= kBs1Max + kBs2Max + 1u; ++cand) {
            if (total_quanta % cand == 0u) {
                const uint32_t prescaler = total_quanta / cand;
                if (prescaler >= kPrescalerMin && prescaler <= kPrescalerMax) {
                    qpb = cand;
                    break;
                }
            }
        }
    }

    if (qpb == 0u) {
        return BitTimingError::BitrateNotRepresentable;
    }

    const uint32_t prescaler = total_quanta / qpb;

    // Step 3: split bs1 + bs2 = (qpb - 1) so sample point ≈ target.
    SplitResult s = split_bs1_bs2(static_cast<uint16_t>(qpb - 1u),
                                  cfg.sample_point_permil);
    if (s.bs1 == 0u) {
        return BitTimingError::SegmentOutOfRange;
    }

    // Final sanity: prescaler within 9-bit range, segments within
    // their respective bit-fields.
    if (prescaler < kPrescalerMin || prescaler > kPrescalerMax) {
        return BitTimingError::PrescalerOutOfRange;
    }
    if (s.bs1 < kBs1Min || s.bs1 > kBs1Max ||
        s.bs2 < kBs2Min || s.bs2 > kBs2Max) {
        return BitTimingError::SegmentOutOfRange;
    }

    // SJW is clamped to ≤ bs2 by the CAN spec (the resync window
    // cannot exceed the second segment).
    uint32_t sjw = cfg.sjw_quanta;
    if (sjw > static_cast<uint32_t>(s.bs2)) {
        sjw = static_cast<uint32_t>(s.bs2);
    }

    out->prescaler = static_cast<uint16_t>(prescaler);
    out->bs1       = s.bs1;
    out->bs2       = s.bs2;
    out->sjw       = static_cast<uint8_t>(sjw);
    out->actual_sample_point_permil = s.actual_permil;
    out->actual_bitrate_bps = effective_bitrate(out->prescaler, out->bs1,
                                                out->bs2, cfg.clk_hz);

    // Closing invariant: the realised bitrate must be exactly the
    // requested one. If not, our integer math has a bug.
    if (out->actual_bitrate_bps != cfg.bitrate_bps) {
        return BitTimingError::BitrateNotRepresentable;
    }

    return BitTimingError::Ok;
}

// ──────────────────────────────────────────────────────────────────────
// default_message_ram_layout — fixed JIHAD partition (3 kiB / instance)
// ──────────────────────────────────────────────────────────────────────

MessageRamLayout default_message_ram_layout(unsigned instance_index) noexcept
{
    MessageRamLayout l{};
    if (instance_index >= 2u) return l;

    // Each FDCAN instance gets 1280 words (5 kiB) in Message RAM.
    const uint16_t base = static_cast<uint16_t>(instance_index *
                                                kRamWordsPerInstance);

    // 128 standard-ID filters @ 1 word each = 128 words.
    l.std_filter_word_offset = base;
    l.std_filter_count       = 128;

    // 64 extended-ID filters @ 2 words each = 128 words.
    // (We allocate room but don't program any by default.)
    l.ext_filter_word_offset = static_cast<uint16_t>(base + 128u);
    l.ext_filter_count       = 64;

    // 64 RX FIFO0 elements @ 4 words (header 2 words + 8 B data) =
    // 256 words.
    l.rxfifo0_word_offset = static_cast<uint16_t>(base + 128u + 128u);
    l.rxfifo0_count       = 64;

    // 32 TX FIFO elements @ 4 words = 128 words.
    l.txfifo_word_offset = static_cast<uint16_t>(base + 128u + 128u + 256u);
    l.txfifo_count       = 32;

    l.total_words = static_cast<uint16_t>(128u + 128u + 256u + 128u);
    return l;
}

}  // namespace jihad::platform::stm32::fdcan
