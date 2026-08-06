// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/pwm_dshot.hpp
//
// @req SR-DRV-021, SR-DRV-022, SR-DRV-023, SR-DRV-024, SR-DRV-025
//
// STM32H7 PWM / DShot — JIHAD-authored backend for the `IPwmOut` HAL
// surface defined in `embedded/hal/i_pwm_out.hpp`.  This is Layer 2.1
// (hardware reference) per `docs/system/PX4_LEVERAGE.md` v2 §2.1 and
// `docs/system/PROVENANCE.md` §3 (no source code copied; PX4/Betaflight
// read as silicon + protocol reference only).
//
// PROVENANCE — reference material consulted:
//   * STM32H7 Reference Manual RM0433 §40 (TIM1 advanced timer) and
//     §41 (TIM2/3/4/5 general-purpose timers) — register map for
//     CR1 / PSC / ARR / CCMR1 / CCMR2 / CCER / CCRn / EGR / BDTR.
//   * `/home/yoga/<px4-vendor>/PX4-Autopilot/
//      src/drivers/pwm_out/PWMOut.cpp` — confirms the per-timer
//      shared-frequency rule (all channels on one TIM run at one rate).
//   * `/home/yoga/PX4-Autopilot/src/lib/dshot/dshot.cpp` — DShot 16-bit
//      frame layout and the 0/1-bit duty-cycle convention (T0H = 37.5 %,
//      T1H = 75 % of the bit period).  JIHAD's bit-pack + buffer fill
//      are hand-authored against the public DShot spec.
//   * Betaflight `src/main/drivers/dshot.c` — used as a second source
//      to corroborate the CRC and duty-cycle constants.
//
// Why JIHAD owns this layer: per User Rule #2 (Hardware-First) every
// driver needs a real backend before it counts as flight-ready.  The
// upper-layer `PwmDshotDriver` (R2.4.2, `embedded/drivers/actuator/
// pwm_dshot/`) shipped 38/38 GTests + ARM cross-clean but its only
// production transport so far is the BSP stub.  This file closes the
// stub by exposing the LOGIC + a `StmPwmDshotH7` MMIO driver that
// satisfies `IPwmOut`.
//
// ──────────────────────────────────────────────────────────────────────
// Design contract — mirrors the IWDG / MPU / FaultDump pattern
// ──────────────────────────────────────────────────────────────────────
//
//   1. Pure LOGIC: `compute_pwm_timing()`, `compute_pwm_ccr()`,
//      `compute_dshot_timing()`, `pack_dshot_dma_buffer()`.  No MMIO.
//      Pure functions.  Exhaustively GTest-covered on host.
//
//   2. MMIO DRIVER: `class StmPwmDshotH7 : public IPwmOut` — wraps the
//      LOGIC plus the timer enable + channel-config sequence behind an
//      injectable `RegWriter`/`RegReader`.  Host tests inject a mock
//      that records the (addr,value) pairs; the flight build supplies
//      the default `*reinterpret_cast<volatile uint32_t*>` accessors
//      (compiled in only when `JIHAD_HAL_STM32 + __ARM_ARCH`).
//
// ──────────────────────────────────────────────────────────────────────
// STM32H7 TIM hardware facts (RM0433 §40 / §41)
// ──────────────────────────────────────────────────────────────────────
//
//   * Register offsets are uniform across TIM1 / TIM2..5 / TIM8 for
//     the fields we touch:
//       CR1     = 0x00     (CEN, ARPE bits)
//       EGR     = 0x14     (UG = 1 → re-load PSC + ARR shadow regs)
//       CCMR1   = 0x18     (OC1M[2:0], OC2M[2:0], OC1PE, OC2PE)
//       CCMR2   = 0x1C     (OC3M[2:0], OC4M[2:0], OC3PE, OC4PE)
//       CCER    = 0x20     (CCnE per channel)
//       PSC     = 0x28     (16-bit prescaler)
//       ARR     = 0x2C     (16-bit on TIM3/4, 32-bit on TIM2/5)
//       CCR1    = 0x34
//       CCR2    = 0x38
//       CCR3    = 0x3C
//       CCR4    = 0x40
//       BDTR    = 0x44     (advanced timers only — MOE bit)
//
//   * OCxM = 0b110 → PWM mode 1 (active while CNT < CCRn).
//   * OCxPE = 1   → preload CCRn shadowed on update event.
//   * BDTR.MOE = 1 → required for TIM1 / TIM8 (advanced) to drive the
//     output pin; general-purpose timers ignore the bit.
//   * EGR.UG  = 1  → software-triggered update event so the freshly
//     written PSC + ARR latch immediately (otherwise they latch on
//     the next overflow which can be 20 ms away at 50 Hz).
//
// Typical Pixhawk 6X mapping (informational):
//   MAIN bank: TIM1 + TIM4   (240 MHz kernel clock on PLL1Q)
//   AUX bank : TIM5 + TIM12  (240 MHz)

#pragma once

#include "hal/i_pwm_out.hpp"

#include <array>
#include <cstdint>

namespace jihad::platform::stm32::pwm_dshot {

// ──────────────────────────────────────────────────────────────────────
// Register offsets (RM0433 §40.4 / §41.4 — common subset)
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kRegCr1   = 0x00u;
constexpr uint32_t kRegEgr   = 0x14u;
constexpr uint32_t kRegCcmr1 = 0x18u;
constexpr uint32_t kRegCcmr2 = 0x1Cu;
constexpr uint32_t kRegCcer  = 0x20u;
constexpr uint32_t kRegPsc   = 0x28u;
constexpr uint32_t kRegArr   = 0x2Cu;
constexpr uint32_t kRegCcr1  = 0x34u;
constexpr uint32_t kRegCcr2  = 0x38u;
constexpr uint32_t kRegCcr3  = 0x3Cu;
constexpr uint32_t kRegCcr4  = 0x40u;
constexpr uint32_t kRegBdtr  = 0x44u;

// CR1
constexpr uint32_t kCr1Cen   = (1u << 0);   // counter enable
constexpr uint32_t kCr1Arpe  = (1u << 7);   // ARR preload

// EGR
constexpr uint32_t kEgrUg    = (1u << 0);

// BDTR (advanced timers TIM1/TIM8)
constexpr uint32_t kBdtrMoe  = (1u << 15);

// PWM mode 1 = 0b110 in OCxM field.  Each channel's OCxM lives in a
// different bit slice of CCMR1/CCMR2.
constexpr uint32_t kOcmPwm1  = 0b110u;

// Per-channel CCMR bit layout (PWM mode + preload).
//   CCMR1 ch1: OC1M @ bits 6:4, OC1PE @ bit 3
//   CCMR1 ch2: OC2M @ bits 14:12, OC2PE @ bit 11
//   CCMR2 ch3: OC3M @ bits 6:4, OC3PE @ bit 3
//   CCMR2 ch4: OC4M @ bits 14:12, OC4PE @ bit 11
struct CcmrFieldLayout {
    uint8_t  ccmr_offset;   // 0x18 for ch1/ch2, 0x1C for ch3/ch4
    uint8_t  ocm_shift;     // 4 or 12
    uint8_t  ocpe_bit;      // 3 or 11
};

constexpr CcmrFieldLayout ccmr_field(uint8_t channel_1based) noexcept
{
    switch (channel_1based) {
        case 1: return {0x18, 4,  3};
        case 2: return {0x18, 12, 11};
        case 3: return {0x1C, 4,  3};
        case 4: return {0x1C, 12, 11};
        default: return {0xFF, 0xFF, 0xFF};
    }
}

// Per-channel CCER bit layout (just "enable" — polarity stays at 0 =
// active high for both PWM and DShot).  CCnE lives at bits 0, 4, 8, 12.
constexpr uint32_t ccer_enable_bit(uint8_t channel_1based) noexcept
{
    return 1u << ((channel_1based - 1) * 4);
}

// CCRn offset for a 1-based channel id.
constexpr uint32_t ccr_offset(uint8_t channel_1based) noexcept
{
    switch (channel_1based) {
        case 1: return kRegCcr1;
        case 2: return kRegCcr2;
        case 3: return kRegCcr3;
        case 4: return kRegCcr4;
        default: return 0xFFFFFFFFu;
    }
}

// ──────────────────────────────────────────────────────────────────────
// PWM frequency table — JIHAD-supported rates only.  The chosen rate
// determines (PSC, ARR) together with the timer kernel clock.
// ──────────────────────────────────────────────────────────────────────
struct PwmTiming {
    uint16_t psc;            // value to load into TIMx_PSC (16-bit)
    uint32_t arr;            // value to load into TIMx_ARR (16- or 32-bit)
    uint32_t period_ticks;   // (PSC+1) * (ARR+1) — for cross-checks
    uint64_t period_ns;      // realised period in nanoseconds
};

// Compute (PSC, ARR) for a target PWM frequency on a timer running at
// `timer_clock_hz`.  Returns false if the request is unachievable
// (period > 32-bit) or if any input is zero.  On success *out is
// fully populated.
//
// Selection rule: smallest PSC that fits ARR into 16 bits.  Smaller
// PSC = finer CCR granularity = better servo position resolution.
// For TIM2 / TIM5 (32-bit ARR) the caller can pass `arr_max=0xFFFFFFFF`;
// for the 16-bit timers pass `arr_max=0xFFFF` (default).
bool compute_pwm_timing(uint32_t target_freq_hz,
                        uint32_t timer_clock_hz,
                        PwmTiming* out,
                        uint32_t arr_max = 0xFFFFu) noexcept;

// Encode a high-pulse width (microseconds) into the CCR value that
// produces that high time given the chosen (PSC, ARR, timer_clock_hz).
// Clamps to [0, ARR] so the output never overshoots the period.
// Returns 0 if any input is degenerate (zero clock, zero ARR).
uint32_t compute_pwm_ccr(uint16_t pulse_us,
                         uint16_t psc,
                         uint32_t timer_clock_hz,
                         uint32_t arr) noexcept;

// ──────────────────────────────────────────────────────────────────────
// DShot timing — bit-period + T0H/T1H in timer ticks
// ──────────────────────────────────────────────────────────────────────
struct DshotTiming {
    uint32_t bit_period_ticks;   // ARR = bit_period_ticks - 1
    uint32_t t0h_ticks;          // CCR when transmitting a "0" bit
    uint32_t t1h_ticks;          // CCR when transmitting a "1" bit
    uint16_t psc;                // PSC for the bit-period timer
    uint32_t bit_rate_bps;       // realised bit rate (Hz)
};

// Compute DShot bit timing.  The DShot spec fixes the duty cycles at
// T0H = 37.5 % and T1H = 75 % of the bit period — same constants used
// by Betaflight, AM32, BLHeli_32.  Returns false on degenerate input
// or if the resulting bit period doesn't fit in `arr_max`.
bool compute_dshot_timing(jihad::hal::PwmProtocol variant,
                          uint32_t timer_clock_hz,
                          DshotTiming* out,
                          uint32_t arr_max = 0xFFFFu) noexcept;

// ──────────────────────────────────────────────────────────────────────
// DShot DMA buffer pack
// ──────────────────────────────────────────────────────────────────────
//
// One DShot frame = 16 bits MSB-first + 4 trailing zero bits so the
// line idles before the next frame.  The DMA copies one half-word per
// timer update event into TIMx_CCRn; each half-word is either T0H_ticks
// or T1H_ticks (the timer's PWM-mode 1 OC unit converts that compare
// value into the line transition).  The final 4 entries are 0 so the
// pin stays low between frames.
//
// `out` MUST point to at least kDshotFrameSlots half-words.
constexpr uint8_t kDshotPayloadBits = 16;        // 11 throttle + 1 tlm + 4 crc
constexpr uint8_t kDshotIdleBits    = 4;
constexpr uint8_t kDshotFrameSlots  = kDshotPayloadBits + kDshotIdleBits;

// Returns the number of half-words actually written (always == kDshotFrameSlots).
uint8_t pack_dshot_dma_buffer(uint16_t frame16,
                              const DshotTiming& timing,
                              uint16_t* out) noexcept;

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER layer
// ──────────────────────────────────────────────────────────────────────

using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

// Per logical channel: which timer instance + which channel of that
// timer (1..4) backs this output.  The BSP fills this array.
struct ChannelMap {
    uint32_t timer_base   = 0;   // 0 == disabled / not mapped
    uint8_t  ch_1based    = 0;   // 1..4
    bool     advanced     = false;  // TIM1 / TIM8 need BDTR.MOE
};

inline constexpr unsigned kMaxChannels = 4;

struct Config {
    uint32_t                                timer_clock_hz {240'000'000u};
    std::array<ChannelMap, kMaxChannels>    channels{};

    // 32-bit ARR is available on TIM2/TIM5.  When a channel uses one of
    // those timers, set the matching entry here so the LOGIC can pick a
    // smaller PSC.  Default: 16-bit (safe for TIM1/3/4/8/12).
    std::array<uint32_t, kMaxChannels>      arr_max{
        0xFFFFu, 0xFFFFu, 0xFFFFu, 0xFFFFu};
};

struct Counters {
    uint32_t init_calls            {0};
    uint32_t configure_calls       {0};
    uint32_t pulse_writes          {0};
    uint32_t pulse_clamped         {0};
    uint32_t dshot_frames          {0};
    uint32_t invalid_channel       {0};
    uint32_t protocol_mismatch     {0};
};

// Per-channel runtime state.  Captured separately so a configure_channel
// call can re-program timing without re-running the full init sequence.
struct ChannelState {
    jihad::hal::PwmProtocol  protocol {jihad::hal::PwmProtocol::DISABLED};
    PwmTiming                pwm_timing{};
    DshotTiming              dshot_timing{};
    bool                     configured {false};
    uint32_t                 last_ccr   {0};
    // Pre-packed DShot DMA buffer.  In a freestanding flight build this
    // is what the DMA controller streams to CCRn on each timer update
    // event; in host tests we just inspect the array.
    std::array<uint16_t, kDshotFrameSlots> dshot_dma_buf{};
};

class StmPwmDshotH7 final : public jihad::hal::IPwmOut {
public:
    StmPwmDshotH7(const Config& cfg,
                  RegWriter writer = nullptr,
                  RegReader reader = nullptr,
                  void* user = nullptr) noexcept;

    // ── IPwmOut contract ───────────────────────────────────────────
    jihad::hal::HalStatus init() override;
    jihad::hal::HalStatus configure_channel(uint8_t channel,
                                            jihad::hal::PwmProtocol proto) override;
    jihad::hal::HalStatus write_pulse_us(uint8_t channel,
                                         uint16_t pulse_us) override;
    jihad::hal::HalStatus write_dshot(uint8_t channel,
                                      uint16_t value_0_2047,
                                      bool telemetry_request) override;

    uint8_t num_channels() const override { return kMaxChannels; }
    const char* name() const override { return "stm32h7-pwm-dshot"; }

    // ── Telemetry + test helpers ───────────────────────────────────
    const Counters& counters() const noexcept { return counters_; }
    const ChannelState& state(uint8_t channel) const noexcept;
    bool initialised() const noexcept { return initialised_; }

private:
    void     write_reg(uint32_t addr, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t addr) noexcept;

    // Pure MMIO sequences split out for testability.
    void apply_timer_base_config(uint32_t timer_base,
                                 const PwmTiming& timing) noexcept;
    void apply_channel_pwm_mode(const ChannelMap& map) noexcept;
    void apply_dshot_timer_config(uint32_t timer_base,
                                  const DshotTiming& timing) noexcept;

    Config                                  cfg_;
    RegWriter                               writer_;
    RegReader                               reader_;
    void*                                   user_;
    bool                                    initialised_ {false};
    Counters                                counters_{};
    std::array<ChannelState, kMaxChannels>  states_{};
};

}  // namespace jihad::platform::stm32::pwm_dshot
