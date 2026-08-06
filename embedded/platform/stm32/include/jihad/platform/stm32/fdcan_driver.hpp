// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/fdcan_driver.hpp
//
// @req SR-DRV-FDCAN-001, SR-DRV-FDCAN-002
//
// STM32H7 FDCAN MMIO DRIVER — JIHAD-authored, Layer 2.1 backend that
// satisfies `jihad::hal::ICanBus`.  Wraps the LOGIC in
// `fdcan_logic.hpp` (45 GTests PASS) with the actual peripheral +
// Message-RAM access sequence so the three closed CAN drivers
// (XQPOWER CANopen R2.4.1, L431 PUI R2.4.8, STM32 GPIO Group
// R2.4.9) can run on real STM32H7 silicon — not just the Linux
// SocketCAN backend they ship with today.
//
// Scope (R2.4.X — Backend Trio unblock, extended for DroneCAN GPS2)
//   * Classic CAN 2.0A/2.0B frames: 11-bit and 29-bit IDs are encoded and
//     decoded. CAN-FD remains out of scope. Acceptance filters are still
//     standard-ID only; extended frames use the explicit global-filter policy.
//   * Single RX FIFO (FIFO0) + single TX FIFO.  No dedicated RX
//     buffers, no TX queue / event FIFO (R2.4.X-ext if needed).
//   * Standard ID acceptance filters (up to kMaxStdFilters per
//     instance). Default Global Filter behaviour accepts non-matching
//     standard and extended frames into FIFO0 — same convention as
//     SocketCAN so the drivers behave identically across backends.
//   * Polled RX/TX (no interrupts).  Higher-layer scheduler calls
//     `recv_frame()` from a task — matches the existing XQPOWER
//     driver's `drain_rx()` loop.
//
// Design contract — IWDG/MPU pattern preserved
//
//   1. Pure LOGIC lives in `fdcan_logic.hpp` (already shipped).
//   2. This file adds the MMIO DRIVER class behind injectable
//      `RegWriter` / `RegReader` accessors.  Host tests pass a mock
//      that records every (addr,value) pair; the flight build pulls
//      in the default `*reinterpret_cast<volatile uint32_t*>`
//      accessors (compiled in only when `JIHAD_HAL_STM32 +
//      __ARM_ARCH`).
//
// PROVENANCE — extended from `fdcan_logic.hpp`:
//   * STM32H7 RM0433 §56.4.30 (TX FIFO/Queue Status — TXFQS),
//     §56.4.32 (TX Buffer Add Request — TXBAR), §56.4.33 (TX FIFO
//     element format — T0/T1/data).
//   * RM0433 §56.4.18 (RX FIFO0 Status — RXF0S), §56.4.19 (RX FIFO0
//     Acknowledge — RXF0A), §56.4.40 (RX FIFO element — R0/R1/data).
//   * RM0433 §56.4.6 (Global Filter Configuration — GFC: ANFS bits
//     control non-matching standard-frame disposition).

#pragma once

#include "hal/i_can_bus.hpp"
#include "jihad/platform/stm32/fdcan_logic.hpp"

#include <array>
#include <cstdint>

namespace jihad::platform::stm32::fdcan {

// ──────────────────────────────────────────────────────────────────────
// FDCAN registers we read in addition to the ones already declared in
// fdcan_logic.hpp.  These are runtime-only (not needed by the LOGIC
// pure functions) so they live here.
// ──────────────────────────────────────────────────────────────────────

// TX FIFO / queue status
constexpr unsigned kTxfqsTfqpiShift = 16;          // TX FIFO put index [4:0]
constexpr uint32_t kTxfqsTfqpiMask  = 0x1Fu << kTxfqsTfqpiShift;
constexpr uint32_t kTxfqsTfqf       = (1u << 21); // TX FIFO full

// RX FIFO 0 status
constexpr uint32_t kRxf0sF0flMask   = 0x7Fu;       // fill level [6:0]
constexpr unsigned kRxf0sF0giShift  = 8;           // get index [13:8]
constexpr uint32_t kRxf0sF0giMask   = 0x3Fu << kRxf0sF0giShift;

// Global Filter Configuration (GFC). ANFE and ANFS control disposition
// of non-matching extended and standard frames, respectively:
//   00 = accept into FIFO0   (JIHAD default, matches SocketCAN)
//   01 = accept into FIFO1
//   10/11 = reject
constexpr unsigned kGfcAnfeShift    = 2;
constexpr uint32_t kGfcAnfeAcceptF0 = 0u << kGfcAnfeShift;
constexpr uint32_t kGfcAnfeReject   = 2u << kGfcAnfeShift;
constexpr unsigned kGfcAnfsShift    = 4;
constexpr uint32_t kGfcAnfsAcceptF0 = 0u << kGfcAnfsShift;
constexpr uint32_t kGfcAnfsReject   = 2u << kGfcAnfsShift;

// SIDFC register layout (RM0433 §56.4.10): FLSSA bits [15:2] = start
// address of std-ID filter list in Message RAM (word-aligned, hence the
// stored value is byte offset), LSS bits [23:16] = list size.
constexpr unsigned kSidfcFlssaShift = 2;
constexpr unsigned kSidfcLssShift   = 16;

// RXF0C: F0SA in [15:2], F0S in [22:16], F0WM in [30:24].
constexpr unsigned kRxf0cF0saShift  = 2;
constexpr unsigned kRxf0cF0sShift   = 16;

// TXBC: TBSA in [15:2], NDTB (dedicated buffers) in [21:16], TFQS
// (FIFO/queue size) in [29:24], TFQM bit [30] = 0 → FIFO mode.
constexpr unsigned kTxbcTbsaShift   = 2;
constexpr unsigned kTxbcTfqsShift   = 24;

// Each classic-CAN FIFO element = 4 words (header T0/T1 or R0/R1 +
// 2 data words).  RXESC / TXESC = 0 selects 8-byte data per element.
constexpr unsigned kFifoElemWords   = 4;
constexpr unsigned kFifoElemBytes   = kFifoElemWords * 4u;

// Maximum number of standard-ID acceptance filters the driver tracks.
// Matches `default_message_ram_layout()` allocation.
constexpr unsigned kMaxStdFilters   = 128;

// ──────────────────────────────────────────────────────────────────────
// MMIO accessor type aliases (re-export from the pwm_dshot pattern so
// the two backends share the same signature; mock fixtures can use one
// helper for both).
// ──────────────────────────────────────────────────────────────────────
using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

// ──────────────────────────────────────────────────────────────────────
// Driver configuration
// ──────────────────────────────────────────────────────────────────────
struct DriverConfig {
    // FDCAN instance base (kFdcan1BaseH7 / kFdcan2BaseH7).
    uint32_t instance_base   {kFdcan1BaseH7};

    // Index into the shared Message RAM (0 = first half, 1 = second
    // half).  Drives `default_message_ram_layout(instance_index)`.
    unsigned instance_index  {0};

    // FDCAN kernel clock (Hz).  Pixhawk 6X = 100 MHz on PLL1Q.
    uint32_t kernel_clock_hz {100'000'000u};

    // Default sample point (per-mille).  87.5 % matches CANopen DS-301
    // recommended timing for ≤ 500 kbps buses.
    uint16_t sample_point_permil {875};

    // Behaviour when a received frame matches no acceptance filter.
    // ACCEPT_F0 mirrors Linux SocketCAN ("no filter" = receive all).
    bool     accept_unmatched_into_fifo0 {true};
};

struct Counters {
    uint32_t init_calls       {0};
    uint32_t init_failures    {0};
    uint32_t tx_frames        {0};
    uint32_t tx_busy          {0};
    uint32_t rx_frames        {0};
    uint32_t rx_empty         {0};
    uint32_t filter_writes    {0};
    uint32_t filter_overflow  {0};
};

// ──────────────────────────────────────────────────────────────────────
// FdcanDriver — concrete ICanBus backed by STM32H7 FDCAN MMIO.
// ──────────────────────────────────────────────────────────────────────
class FdcanDriver final : public jihad::hal::ICanBus {
public:
    FdcanDriver(const DriverConfig& cfg,
                RegWriter writer = nullptr,
                RegReader reader = nullptr,
                void*     user   = nullptr) noexcept;

    ~FdcanDriver() override = default;

    // ── ICanBus contract ───────────────────────────────────────────
    jihad::hal::HalStatus init(uint32_t bitrate_bps) override;
    jihad::hal::HalStatus send_frame(const jihad::hal::CanFrame& frame) override;
    jihad::hal::HalStatus recv_frame(jihad::hal::CanFrame* out_frame) override;
    jihad::hal::HalStatus set_filter(uint32_t filter,
                                     uint32_t mask,
                                     bool extended) override;

    uint32_t rx_count() const override     { return counters_.rx_frames; }
    uint32_t tx_count() const override     { return counters_.tx_frames; }
    uint32_t error_count() const override  { return error_count_; }
    const char* name() const override      { return "stm32h7-fdcan"; }

    // ── Test + telemetry helpers ───────────────────────────────────
    const Counters& counters() const noexcept { return counters_; }
    bool initialised() const noexcept         { return initialised_; }
    const BitTiming& bit_timing() const noexcept { return bit_timing_; }
    const MessageRamLayout& ram_layout() const noexcept { return ram_; }
    unsigned filter_count() const noexcept    { return filter_count_; }

    // The host test mock can call these to nudge state without faking
    // the entire peripheral.  Production code MUST NOT call them.
    void test_force_rx_empty(bool empty) noexcept { test_force_rx_empty_ = empty; }

private:
    void     write_reg(uint32_t addr, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t addr) noexcept;

    // Helpers — split out so individual MMIO steps are unit-testable
    // via the counter-recording mock writer.
    jihad::hal::HalStatus enter_init_mode() noexcept;
    jihad::hal::HalStatus exit_init_mode() noexcept;
    void apply_message_ram_partition() noexcept;
    void apply_global_filter_config() noexcept;

    uint32_t ram_word_addr(uint16_t word_offset) const noexcept;
    uint32_t txfifo_element_addr(uint8_t put_index) const noexcept;
    uint32_t rxfifo0_element_addr(uint8_t get_index) const noexcept;
    uint32_t std_filter_element_addr(unsigned filter_index) const noexcept;

    DriverConfig     cfg_;
    RegWriter        writer_;
    RegReader        reader_;
    void*            user_;
    bool             initialised_       {false};
    bool             test_force_rx_empty_{false};
    uint32_t         ram_base_          {kCanRamBaseH7};
    BitTiming        bit_timing_{};
    MessageRamLayout ram_{};
    Counters         counters_{};
    uint32_t         error_count_       {0};
    unsigned         filter_count_      {0};
};

}  // namespace jihad::platform::stm32::fdcan
