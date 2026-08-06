// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/uart_driver.hpp
//
// @req SR-DRV-UART-001
//
// STM32H7 UART/USART MMIO driver — JIHAD-authored Layer 2.1 backend
// that satisfies `jihad::hal::ISerial`.  Closes the production gap
// for the byte-stream consumers:
//
//   * UBX GPS  (R2.3.4, 28/28 GTests, default 38400 baud)
//   * Telemetry downlink (R2.6.3 future, default 57600 baud)
//
// Scope (R2.4-Backends — Phase R2.4-Backends, B.5)
//   * Asynchronous mode (UART), not synchronous USART.  No flow
//     control (HW RTS/CTS), no modem signals, no LIN, no IrDA.
//   * 8-N-1 default.  Configurable via `SerialConfig` parity / stop-
//     bit fields.
//   * Polled `write` (TXE poll) + `read` (RXNE poll) + `bytes_available`
//     returns 0/1 based on RXNE state (no FIFO model in v1).
//   * Errors: ORE → OVERFLOW_ERR, FE → BUS_ERROR, PE → BUS_ERROR.
//     Each error clears its ICR flag; `bytes_read` reports actual
//     transfer count even on partial completion.
//
// Provenance
//   * STM32H7 RM0433 §53 (USART/UART register map): CR1 (UE, TE, RE,
//     M0, PCE, PS), CR2 (STOP), CR3 (RTSE/CTSE/DMA), BRR (baud-rate),
//     ISR (TXE, RXNE, ORE, FE, PE, IDLE, TC), ICR (write-1-to-clear),
//     RDR / TDR (data registers).
//   * PX4 NuttX `arch/arm/src/stm32h7/stm32_serial.c` — verified the
//     BRR programming under oversampling-by-16 (default) +
//     oversampling-by-8 (for high-baud cases).  JIHAD targets only
//     OVER8=0 (oversample by 16) so the BRR formula is the simple
//     BRR = kernel_clk / baud (no half-bit fraction).

#pragma once

#include "hal/i_serial.hpp"

#include <cstddef>
#include <cstdint>

namespace jihad::platform::stm32::uart {

// ──────────────────────────────────────────────────────────────────────
// Peripheral base addresses (STM32H7 RM0433 §1.4.2).
// Pixhawk 6X mapping: USART2 = GPS (TELEM2), USART3 = TELEM1, UART4 =
// TELEM3, UART5 = debug, UART7 = FrSky, UART8 = receiver.
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kUsart1BaseH7 = 0x40011000u;
constexpr uint32_t kUsart2BaseH7 = 0x40004400u;
constexpr uint32_t kUsart3BaseH7 = 0x40004800u;
constexpr uint32_t kUart4BaseH7  = 0x40004C00u;
constexpr uint32_t kUart5BaseH7  = 0x40005000u;
constexpr uint32_t kUsart6BaseH7 = 0x40011400u;
constexpr uint32_t kUart7BaseH7  = 0x40007800u;
constexpr uint32_t kUart8BaseH7  = 0x40007C00u;

// ──────────────────────────────────────────────────────────────────────
// Register offsets (RM0433 §53.4 — common to USART + UART blocks).
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kRegCr1   = 0x00u;
constexpr uint32_t kRegCr2   = 0x04u;
constexpr uint32_t kRegCr3   = 0x08u;
constexpr uint32_t kRegBrr   = 0x0Cu;
constexpr uint32_t kRegRqr   = 0x18u;
constexpr uint32_t kRegIsr   = 0x1Cu;
constexpr uint32_t kRegIcr   = 0x20u;
constexpr uint32_t kRegRdr   = 0x24u;
constexpr uint32_t kRegTdr   = 0x28u;

// CR1 bits (RM0433 §53.4.1).
constexpr uint32_t kCr1Ue    = (1u << 0);    // USART enable
constexpr uint32_t kCr1Re    = (1u << 2);    // RX enable
constexpr uint32_t kCr1Te    = (1u << 3);    // TX enable
constexpr uint32_t kCr1Pce   = (1u << 10);   // Parity control enable
constexpr uint32_t kCr1Ps    = (1u << 9);    // Parity selection (0=even, 1=odd)
constexpr uint32_t kCr1M0    = (1u << 12);   // 9-bit data when set
constexpr uint32_t kCr1Over8 = (1u << 15);   // Oversampling by 8 (we keep at 0)

// CR2 STOP[13:12] field.
constexpr unsigned kCr2StopShift = 12;
constexpr uint32_t kCr2StopMask  = 0x3u << kCr2StopShift;
//   00 = 1 stop bit, 10 = 2 stop bits.

// ISR bits (RM0433 §53.4.7).
constexpr uint32_t kIsrPe    = (1u << 0);
constexpr uint32_t kIsrFe    = (1u << 1);
constexpr uint32_t kIsrNe    = (1u << 2);    // Noise error
constexpr uint32_t kIsrOre   = (1u << 3);
constexpr uint32_t kIsrIdle  = (1u << 4);
constexpr uint32_t kIsrRxne  = (1u << 5);
constexpr uint32_t kIsrTc    = (1u << 6);
constexpr uint32_t kIsrTxe   = (1u << 7);

// ICR write-1-to-clear bits.
constexpr uint32_t kIcrPecf  = (1u << 0);
constexpr uint32_t kIcrFecf  = (1u << 1);
constexpr uint32_t kIcrNcf   = (1u << 2);
constexpr uint32_t kIcrOrecf = (1u << 3);
constexpr uint32_t kIcrIdlecf= (1u << 4);
constexpr uint32_t kIcrTccf  = (1u << 6);

// Bound on poll loops — same convention as i2c / spi drivers.
constexpr unsigned kPollIterationLimit = 100'000u;

// Maximum bytes per transfer call (caller can chunk if needed).
constexpr std::size_t kMaxTransferBytes = 1024u;

// ──────────────────────────────────────────────────────────────────────
// LOGIC — BRR computation
// ──────────────────────────────────────────────────────────────────────
//
// Oversample-by-16 path (default): BRR = kernel_clk_hz / baud_rate.
// We use rounded-half-up division so the resulting baud lands closest
// to the request.  Returns false on degenerate input (zero clock /
// zero baud / BRR overflow > 0xFFFF).
struct BaudResult {
    uint16_t brr {0};
    uint32_t actual_baud {0};
    int32_t  drift_permil {0};   // (actual − target) / target × 1000
};

bool compute_brr(uint32_t kernel_clk_hz, uint32_t target_baud,
                 BaudResult* out) noexcept;

// ──────────────────────────────────────────────────────────────────────
// MMIO accessors
// ──────────────────────────────────────────────────────────────────────
using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

struct DriverConfig {
    uint32_t peripheral_base {kUsart2BaseH7};   // GPS by default
    uint32_t kernel_clk_hz   {64'000'000u};     // PCLK1 default on Pixhawk
};

struct Counters {
    uint32_t opens       {0};
    uint32_t closes      {0};
    uint32_t writes      {0};
    uint32_t reads       {0};
    uint32_t bytes_tx    {0};
    uint32_t bytes_rx    {0};
    uint32_t overruns    {0};
    uint32_t frame_errors{0};
    uint32_t parity_errors{0};
    uint32_t timeouts    {0};
};

class StmUartDriver final : public jihad::hal::ISerial {
public:
    StmUartDriver(const DriverConfig& cfg,
                  RegWriter writer = nullptr,
                  RegReader reader = nullptr,
                  void*     user   = nullptr) noexcept;

    ~StmUartDriver() override = default;

    // ── ISerial contract ──────────────────────────────────────────
    jihad::hal::HalStatus open(const char* port,
                               const jihad::hal::SerialConfig& cfg) override;
    jihad::hal::HalStatus close() override;
    jihad::hal::HalStatus write(const uint8_t* data, std::size_t len,
                                std::size_t* written) override;
    jihad::hal::HalStatus read(uint8_t* buf, std::size_t cap,
                               std::size_t* bytes_read) override;
    std::size_t bytes_available() override;
    bool        is_open() const override { return opened_; }
    const char* name() const override    { return "stm32h7-uart"; }

    // ── Telemetry / test helpers ──────────────────────────────────
    const Counters&             counters() const noexcept { return counters_; }
    BaudResult                  baud()     const noexcept { return baud_; }
    jihad::hal::SerialConfig    config()   const noexcept { return cfg_serial_; }

private:
    void     write_reg(uint32_t offset, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t offset) noexcept;

    DriverConfig             cfg_;
    RegWriter                writer_;
    RegReader                reader_;
    void*                    user_;
    bool                     opened_ {false};
    BaudResult               baud_{};
    jihad::hal::SerialConfig cfg_serial_{};
    Counters                 counters_{};
};

}  // namespace jihad::platform::stm32::uart
