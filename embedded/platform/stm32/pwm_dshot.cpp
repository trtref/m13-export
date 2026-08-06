// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/pwm_dshot.cpp
// @req SR-DRV-021, SR-DRV-022, SR-DRV-023, SR-DRV-024, SR-DRV-025
//
// STM32H7 PWM/DShot driver implementation — see pwm_dshot.hpp for the
// contract.  All MMIO sequences are split into small helpers so the
// host tests can verify each (addr,value) pair via the injected
// RegWriter mock.

#include "jihad/platform/stm32/pwm_dshot.hpp"

#include <algorithm>

namespace jihad::platform::stm32::pwm_dshot {

using jihad::hal::HalStatus;
using jihad::hal::PwmProtocol;

namespace {

// Default MMIO accessors — only compiled in on a real STM32 cross
// build.  Host tests MUST inject a mock; calling these on host is a
// no-op so the test catches the missing-mock condition by checking
// counters / state instead of crashing.
#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
#else
void default_writer(uint32_t, uint32_t, void*) noexcept { /* host no-op */ }
uint32_t default_reader(uint32_t, void*) noexcept { return 0u; }
#endif

constexpr uint32_t ceil_div_u32(uint32_t num, uint32_t den) noexcept
{
    return (num + den - 1u) / den;
}

constexpr uint64_t ceil_div_u64(uint64_t num, uint64_t den) noexcept
{
    return (num + den - 1ull) / den;
}

inline bool is_pwm_proto(PwmProtocol p) noexcept
{
    return p == PwmProtocol::PWM_50HZ || p == PwmProtocol::PWM_400HZ;
}

inline bool is_dshot_proto(PwmProtocol p) noexcept
{
    return p == PwmProtocol::DSHOT150  || p == PwmProtocol::DSHOT300 ||
           p == PwmProtocol::DSHOT600  || p == PwmProtocol::DSHOT1200;
}

constexpr uint32_t pwm_freq_hz_for(PwmProtocol p) noexcept
{
    switch (p) {
        case PwmProtocol::PWM_50HZ:  return 50u;
        case PwmProtocol::PWM_400HZ: return 400u;
        default:                     return 0u;
    }
}

constexpr uint32_t dshot_rate_bps_for(PwmProtocol p) noexcept
{
    switch (p) {
        case PwmProtocol::DSHOT150:  return  150'000u;
        case PwmProtocol::DSHOT300:  return  300'000u;
        case PwmProtocol::DSHOT600:  return  600'000u;
        case PwmProtocol::DSHOT1200: return 1'200'000u;
        default:                     return 0u;
    }
}

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// LOGIC — pure functions
// ──────────────────────────────────────────────────────────────────────

bool compute_pwm_timing(uint32_t target_freq_hz,
                        uint32_t timer_clock_hz,
                        PwmTiming* out,
                        uint32_t arr_max) noexcept
{
    if (out == nullptr || target_freq_hz == 0u || timer_clock_hz == 0u ||
        arr_max == 0u) {
        return false;
    }

    // total_ticks = timer_clock_hz / target_freq_hz.  This is the count
    // of base-clock ticks in one PWM period.  We must factor it into
    // (PSC+1) * (ARR+1) such that (ARR+1) ≤ arr_max+1 and (PSC+1) fits
    // in 16 bits.  Smallest PSC that satisfies ARR≤arr_max wins.
    const uint64_t total_ticks = static_cast<uint64_t>(timer_clock_hz)
                               / static_cast<uint64_t>(target_freq_hz);
    if (total_ticks == 0ull) {
        // target_freq_hz > timer_clock_hz — impossible to represent.
        return false;
    }

    // Two-pass divisor search.  Aerospace convention is to prefer EXACT
    // timing (no period aliasing) when the math permits, falling back to
    // the ceil-rounded approximation only if no exact divisor satisfies
    // the 16-bit ARR window.
    //
    //   Pass 1: smallest divisor d such that (total_ticks % d == 0)
    //           AND (total_ticks/d) ≤ arr_capacity.  This produces a
    //           period that lands on the requested frequency to the
    //           single timer-tick.
    //
    //   Pass 2: smallest divisor d such that ceil(total_ticks/d) ≤
    //           arr_capacity.  Used only when no exact divisor exists
    //           in the [ceil(total/arr_capacity), kMaxDivisor] window.
    //
    // Either way we keep the divisor as small as possible so the CCR
    // granularity (one timer-tick) is as fine as the hardware permits.
    constexpr uint32_t kMaxDivisor = 0x10000u;   // PSC is 16-bit
    const uint64_t arr_capacity = static_cast<uint64_t>(arr_max) + 1ull;

    auto commit = [&](uint32_t d, uint64_t arr_plus_one) {
        out->psc            = static_cast<uint16_t>(d - 1u);
        out->arr            = static_cast<uint32_t>(arr_plus_one - 1ull);
        out->period_ticks   = d * static_cast<uint32_t>(arr_plus_one);
        out->period_ns      = static_cast<uint64_t>(out->period_ticks)
                            * 1'000'000'000ull
                            / static_cast<uint64_t>(timer_clock_hz);
    };

    // Pass 1: exact divisors only.
    for (uint32_t d = 1; d <= kMaxDivisor; ++d) {
        if (total_ticks % d != 0ull) {
            continue;
        }
        const uint64_t arr_plus_one = total_ticks / d;
        if (arr_plus_one == 0ull) {
            continue;
        }
        if (arr_plus_one <= arr_capacity) {
            commit(d, arr_plus_one);
            return true;
        }
    }

    // Pass 2: fall back to ceil-rounded (period will alias by < 1 tick).
    for (uint32_t d = 1; d <= kMaxDivisor; ++d) {
        const uint64_t arr_plus_one = ceil_div_u64(total_ticks, d);
        if (arr_plus_one == 0ull) {
            continue;
        }
        if (arr_plus_one <= arr_capacity) {
            commit(d, arr_plus_one);
            return true;
        }
    }
    return false;
}

uint32_t compute_pwm_ccr(uint16_t pulse_us,
                         uint16_t psc,
                         uint32_t timer_clock_hz,
                         uint32_t arr) noexcept
{
    if (timer_clock_hz == 0u || arr == 0u) {
        return 0u;
    }
    // tick_clock_hz = timer_clock_hz / (PSC + 1)
    // CCR = pulse_us * tick_clock_hz / 1e6
    //     = pulse_us * timer_clock_hz / ((PSC + 1) * 1e6)
    const uint64_t numer = static_cast<uint64_t>(pulse_us)
                         * static_cast<uint64_t>(timer_clock_hz);
    const uint64_t denom = static_cast<uint64_t>(psc + 1u) * 1'000'000ull;
    if (denom == 0ull) {
        return 0u;
    }
    const uint64_t ccr = numer / denom;
    if (ccr > static_cast<uint64_t>(arr)) {
        return arr;
    }
    return static_cast<uint32_t>(ccr);
}

bool compute_dshot_timing(PwmProtocol variant,
                          uint32_t timer_clock_hz,
                          DshotTiming* out,
                          uint32_t arr_max) noexcept
{
    if (out == nullptr || timer_clock_hz == 0u || arr_max == 0u) {
        return false;
    }
    const uint32_t bps = dshot_rate_bps_for(variant);
    if (bps == 0u) {
        return false;
    }

    // bit_period_ticks = timer_clock_hz / bps  (no PSC for DShot — we
    // need full timer resolution for the 37.5 / 75 % duty cycles).  If
    // the resulting bit period exceeds arr_max+1 we step PSC upward.
    constexpr uint32_t kMaxDivisor = 0x10000u;
    const uint64_t arr_capacity = static_cast<uint64_t>(arr_max) + 1ull;
    const uint64_t total_ticks  = static_cast<uint64_t>(timer_clock_hz)
                                / static_cast<uint64_t>(bps);
    if (total_ticks == 0ull) {
        return false;
    }

    for (uint32_t d = 1; d <= kMaxDivisor; ++d) {
        const uint64_t bit_period = ceil_div_u64(total_ticks, d);
        if (bit_period == 0ull) {
            continue;
        }
        if (bit_period <= arr_capacity) {
            // T0H = 0.375 × bit_period, T1H = 0.75 × bit_period.
            // Rounded to nearest integer (half-up).
            const uint64_t t0h = (bit_period * 3ull + 4ull) / 8ull;    // ×3/8 with round
            const uint64_t t1h = (bit_period * 6ull + 4ull) / 8ull;    // ×6/8 with round
            out->psc              = static_cast<uint16_t>(d - 1u);
            out->bit_period_ticks = static_cast<uint32_t>(bit_period);
            out->t0h_ticks        = static_cast<uint32_t>(t0h);
            out->t1h_ticks        = static_cast<uint32_t>(t1h);
            out->bit_rate_bps     = static_cast<uint32_t>(timer_clock_hz / (d * bit_period));
            return true;
        }
    }
    return false;
}

uint8_t pack_dshot_dma_buffer(uint16_t frame16,
                              const DshotTiming& timing,
                              uint16_t* out) noexcept
{
    if (out == nullptr) {
        return 0;
    }
    // 16 payload bits, MSB first.  Bit==1 → load T1H_ticks into CCRn;
    // bit==0 → load T0H_ticks.  The trailing 4 entries are zero so the
    // line idles low between frames.
    for (uint8_t i = 0; i < kDshotPayloadBits; ++i) {
        const bool one_bit = ((frame16 >> (15u - i)) & 0x1u) != 0u;
        out[i] = static_cast<uint16_t>(one_bit ? timing.t1h_ticks
                                               : timing.t0h_ticks);
    }
    for (uint8_t i = kDshotPayloadBits; i < kDshotFrameSlots; ++i) {
        out[i] = 0u;
    }
    return kDshotFrameSlots;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

StmPwmDshotH7::StmPwmDshotH7(const Config& cfg,
                             RegWriter writer,
                             RegReader reader,
                             void* user) noexcept
    : cfg_{cfg},
      writer_{writer != nullptr ? writer : &default_writer},
      reader_{reader != nullptr ? reader : &default_reader},
      user_{user}
{
    // Defensive defaults: 240 MHz is the Pixhawk 6X PLL1Q frequency.
    if (cfg_.timer_clock_hz == 0u) {
        cfg_.timer_clock_hz = 240'000'000u;
    }
}

void StmPwmDshotH7::write_reg(uint32_t addr, uint32_t value) noexcept
{
    writer_(addr, value, user_);
}

uint32_t StmPwmDshotH7::read_reg(uint32_t addr) noexcept
{
    return reader_(addr, user_);
}

const ChannelState& StmPwmDshotH7::state(uint8_t channel) const noexcept
{
    static const ChannelState empty{};
    if (channel >= kMaxChannels) return empty;
    return states_[channel];
}

void StmPwmDshotH7::apply_timer_base_config(uint32_t timer_base,
                                            const PwmTiming& timing) noexcept
{
    // PSC, ARR, then EGR.UG to force-load both shadow registers.  CR1
    // enable + ARPE bit happen here too so a single timer_base config
    // call leaves the timer ready to run as soon as a channel is wired.
    write_reg(timer_base + kRegPsc, static_cast<uint32_t>(timing.psc));
    write_reg(timer_base + kRegArr, timing.arr);
    write_reg(timer_base + kRegEgr, kEgrUg);
    write_reg(timer_base + kRegCr1, kCr1Cen | kCr1Arpe);
}

void StmPwmDshotH7::apply_channel_pwm_mode(const ChannelMap& map) noexcept
{
    if (map.ch_1based < 1 || map.ch_1based > 4) return;
    const CcmrFieldLayout f = ccmr_field(map.ch_1based);
    const uint32_t ccmr_addr = map.timer_base + f.ccmr_offset;
    const uint32_t cur = read_reg(ccmr_addr);
    // Clear the 3-bit OCxM field + the OCxPE bit, then re-set.
    const uint32_t ocm_mask  = 0b111u << f.ocm_shift;
    const uint32_t ocpe_mask = 1u    << f.ocpe_bit;
    uint32_t nxt = cur & ~(ocm_mask | ocpe_mask);
    nxt |= (kOcmPwm1 << f.ocm_shift);
    nxt |= ocpe_mask;     // preload CCR shadow
    write_reg(ccmr_addr, nxt);

    // Enable the output (CCnE bit in CCER).
    const uint32_t ccer_addr = map.timer_base + kRegCcer;
    const uint32_t ccer_cur  = read_reg(ccer_addr);
    write_reg(ccer_addr, ccer_cur | ccer_enable_bit(map.ch_1based));

    if (map.advanced) {
        const uint32_t bdtr_addr = map.timer_base + kRegBdtr;
        const uint32_t bdtr_cur  = read_reg(bdtr_addr);
        write_reg(bdtr_addr, bdtr_cur | kBdtrMoe);
    }
}

void StmPwmDshotH7::apply_dshot_timer_config(uint32_t timer_base,
                                             const DshotTiming& timing) noexcept
{
    // Same shape as PWM but ARR = bit_period_ticks - 1 so the timer
    // overflows once per bit.  The DMA copies one half-word into CCRn
    // on each update event; on host we only program the timer
    // registers so the (addr,value) sequence is testable.
    write_reg(timer_base + kRegPsc, static_cast<uint32_t>(timing.psc));
    write_reg(timer_base + kRegArr, timing.bit_period_ticks - 1u);
    write_reg(timer_base + kRegEgr, kEgrUg);
    write_reg(timer_base + kRegCr1, kCr1Cen | kCr1Arpe);
}

HalStatus StmPwmDshotH7::init()
{
    if (initialised_) return HalStatus::OK;
    counters_.init_calls++;

    // Reset per-channel state — caller-supplied protocols (default
    // DISABLED) take effect once configure_channel() is called.
    for (auto& s : states_) {
        s = ChannelState{};
    }
    initialised_ = true;
    return HalStatus::OK;
}

HalStatus StmPwmDshotH7::configure_channel(uint8_t channel, PwmProtocol proto)
{
    if (channel >= kMaxChannels) {
        counters_.invalid_channel++;
        return HalStatus::INVALID_PARAM;
    }
    if (!initialised_) {
        return HalStatus::NOT_INITIALIZED;
    }
    counters_.configure_calls++;

    const ChannelMap& map = cfg_.channels[channel];
    if (map.timer_base == 0u || map.ch_1based < 1 || map.ch_1based > 4) {
        // Channel slot is unmapped (BSP didn't provide a backing timer).
        // DISABLED still succeeds — no MMIO writes — so the upper layer
        // can transparently ignore an unmapped slot.
        states_[channel].protocol   = proto;
        states_[channel].configured = (proto == PwmProtocol::DISABLED);
        return (proto == PwmProtocol::DISABLED) ? HalStatus::OK
                                                : HalStatus::NOT_SUPPORTED;
    }

    if (proto == PwmProtocol::DISABLED) {
        states_[channel].protocol   = proto;
        states_[channel].configured = true;
        // Clear CCnE so the pin idles low.
        const uint32_t ccer_addr = map.timer_base + kRegCcer;
        const uint32_t ccer_cur  = read_reg(ccer_addr);
        write_reg(ccer_addr, ccer_cur & ~ccer_enable_bit(map.ch_1based));
        return HalStatus::OK;
    }

    if (is_pwm_proto(proto)) {
        PwmTiming timing{};
        if (!compute_pwm_timing(pwm_freq_hz_for(proto),
                                cfg_.timer_clock_hz,
                                &timing,
                                cfg_.arr_max[channel])) {
            return HalStatus::INVALID_PARAM;
        }
        states_[channel].protocol    = proto;
        states_[channel].pwm_timing  = timing;
        states_[channel].configured  = true;
        apply_timer_base_config(map.timer_base, timing);
        apply_channel_pwm_mode(map);
        // Park output at 0 µs so we don't drive a fresh-up servo to a
        // garbage angle before the first real write_pulse_us().
        write_reg(map.timer_base + ccr_offset(map.ch_1based), 0u);
        states_[channel].last_ccr = 0u;
        return HalStatus::OK;
    }

    if (is_dshot_proto(proto)) {
        DshotTiming timing{};
        if (!compute_dshot_timing(proto, cfg_.timer_clock_hz, &timing,
                                  cfg_.arr_max[channel])) {
            return HalStatus::INVALID_PARAM;
        }
        states_[channel].protocol     = proto;
        states_[channel].dshot_timing = timing;
        states_[channel].configured   = true;
        apply_dshot_timer_config(map.timer_base, timing);
        apply_channel_pwm_mode(map);
        write_reg(map.timer_base + ccr_offset(map.ch_1based), 0u);
        states_[channel].last_ccr = 0u;
        return HalStatus::OK;
    }

    return HalStatus::NOT_SUPPORTED;
}

HalStatus StmPwmDshotH7::write_pulse_us(uint8_t channel, uint16_t pulse_us)
{
    if (channel >= kMaxChannels) {
        counters_.invalid_channel++;
        return HalStatus::INVALID_PARAM;
    }
    auto& st = states_[channel];
    if (!initialised_ || !st.configured) {
        return HalStatus::NOT_INITIALIZED;
    }
    if (!is_pwm_proto(st.protocol)) {
        counters_.protocol_mismatch++;
        return HalStatus::INVALID_PARAM;
    }
    const ChannelMap& map = cfg_.channels[channel];
    if (map.timer_base == 0u) {
        return HalStatus::NOT_INITIALIZED;
    }
    // `compute_pwm_ccr` clamps internally so `ccr` is always ≤ arr by
    // construction; recompute the raw (unclamped) tick count here so we
    // can record the clamp event in the driver's counters.  Keeping the
    // clamp behaviour inside compute_pwm_ccr is what its public-LOGIC
    // contract promises (PwmCcr.PulseLongerThanPeriodClampsToArr test),
    // so the duplication lives at the driver layer, not the LOGIC.
    const uint64_t numer       = static_cast<uint64_t>(pulse_us)
                               * static_cast<uint64_t>(cfg_.timer_clock_hz);
    const uint64_t denom       = static_cast<uint64_t>(st.pwm_timing.psc + 1u)
                               * 1'000'000ull;
    const uint64_t raw_ticks   = (denom == 0ull) ? 0ull : numer / denom;
    if (raw_ticks > static_cast<uint64_t>(st.pwm_timing.arr)) {
        counters_.pulse_clamped++;
    }
    const uint32_t ccr = compute_pwm_ccr(pulse_us, st.pwm_timing.psc,
                                         cfg_.timer_clock_hz,
                                         st.pwm_timing.arr);
    write_reg(map.timer_base + ccr_offset(map.ch_1based), ccr);
    st.last_ccr = ccr;
    counters_.pulse_writes++;
    return HalStatus::OK;
}

HalStatus StmPwmDshotH7::write_dshot(uint8_t channel,
                                     uint16_t value_0_2047,
                                     bool telemetry_request)
{
    if (channel >= kMaxChannels) {
        counters_.invalid_channel++;
        return HalStatus::INVALID_PARAM;
    }
    auto& st = states_[channel];
    if (!initialised_ || !st.configured) {
        return HalStatus::NOT_INITIALIZED;
    }
    if (!is_dshot_proto(st.protocol)) {
        counters_.protocol_mismatch++;
        return HalStatus::INVALID_PARAM;
    }
    const ChannelMap& map = cfg_.channels[channel];
    if (map.timer_base == 0u) {
        return HalStatus::NOT_INITIALIZED;
    }

    // Build the 16-bit DShot frame: 11-bit value + 1-bit telemetry +
    // 4-bit CRC.  Same algorithm as the upper-layer driver but the
    // STM32 backend must own the packing because the on-the-wire
    // representation lives here (in DMA buffer half-words).
    const uint16_t v11 = static_cast<uint16_t>(value_0_2047 & 0x07FFu);
    const uint16_t v12 = static_cast<uint16_t>((v11 << 1)
                                               | (telemetry_request ? 1u : 0u));
    const uint16_t crc = static_cast<uint16_t>(
        (v12 ^ (v12 >> 4) ^ (v12 >> 8)) & 0x0Fu);
    const uint16_t frame16 = static_cast<uint16_t>((v12 << 4) | crc);

    pack_dshot_dma_buffer(frame16, st.dshot_timing,
                          st.dshot_dma_buf.data());

    // Trigger the first half-word out so the DMA controller has data
    // staged before the next timer update.  Real-flight DMA wiring
    // lives in the BSP's DMA helper (out of scope for this driver);
    // here we just stage the first ccr and surface the buffer for
    // tests.
    write_reg(map.timer_base + ccr_offset(map.ch_1based),
              static_cast<uint32_t>(st.dshot_dma_buf[0]));
    st.last_ccr = st.dshot_dma_buf[0];
    counters_.dshot_frames++;
    return HalStatus::OK;
}

}  // namespace jihad::platform::stm32::pwm_dshot
