// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/uart_driver.cpp
// @req SR-DRV-UART-001

#include "jihad/platform/stm32/uart_driver.hpp"

namespace jihad::platform::stm32::uart {

using jihad::hal::HalStatus;
using jihad::hal::SerialConfig;
using jihad::hal::Parity;
using jihad::hal::StopBits;

namespace {

#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
#else
void default_writer(uint32_t, uint32_t, void*) noexcept {}
uint32_t default_reader(uint32_t, void*) noexcept { return 0u; }
#endif

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// LOGIC — compute_brr
// ──────────────────────────────────────────────────────────────────────

bool compute_brr(uint32_t kernel_clk_hz, uint32_t target_baud,
                 BaudResult* out) noexcept
{
    if (out == nullptr || kernel_clk_hz == 0u || target_baud == 0u) {
        return false;
    }
    // OVER8=0 → BRR = kernel/baud (rounded half-up).
    const uint32_t brr = (kernel_clk_hz + target_baud / 2u) / target_baud;
    // RM0433 §53.5.1: in OVER8=0 mode the USARTDIV must satisfy
    // USARTDIV >= 16. A BRR < 16 implies target_baud > kernel_clk_hz/16,
    // which the peripheral cannot synthesize and must be rejected up
    // front (otherwise the driver would silently configure an
    // out-of-spec divider and produce a corrupted bit stream).
    if (brr < 16u || brr > 0xFFFFu) {
        return false;
    }
    out->brr         = static_cast<uint16_t>(brr);
    out->actual_baud = kernel_clk_hz / brr;
    const int64_t diff = static_cast<int64_t>(out->actual_baud) -
                         static_cast<int64_t>(target_baud);
    out->drift_permil = static_cast<int32_t>(
        diff * 1000 / static_cast<int64_t>(target_baud));
    return true;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

StmUartDriver::StmUartDriver(const DriverConfig& cfg,
                             RegWriter writer,
                             RegReader reader,
                             void* user) noexcept
    : cfg_{cfg},
      writer_{writer != nullptr ? writer : &default_writer},
      reader_{reader != nullptr ? reader : &default_reader},
      user_{user}
{
    if (cfg_.kernel_clk_hz == 0u) {
        cfg_.kernel_clk_hz = 64'000'000u;
    }
}

void StmUartDriver::write_reg(uint32_t offset, uint32_t value) noexcept
{
    writer_(cfg_.peripheral_base + offset, value, user_);
}

uint32_t StmUartDriver::read_reg(uint32_t offset) noexcept
{
    return reader_(cfg_.peripheral_base + offset, user_);
}

HalStatus StmUartDriver::open(const char* /*port*/, const SerialConfig& cfg)
{
    counters_.opens++;
    if (cfg.data_bits != 8u) {
        // 9-bit framing exists (M0=1) but no JIHAD consumer needs it.
        return HalStatus::INVALID_PARAM;
    }
    if (cfg.hw_flow_control) {
        return HalStatus::NOT_SUPPORTED;
    }
    BaudResult b{};
    if (!compute_brr(cfg_.kernel_clk_hz, cfg.baud_rate, &b)) {
        return HalStatus::INVALID_PARAM;
    }

    // 1. Disable peripheral so CR1/2/3 + BRR are writable.
    write_reg(kRegCr1, 0u);

    // 2. CR2 — STOP bits.
    uint32_t cr2 = 0u;
    if (cfg.stop_bits == StopBits::TWO) {
        cr2 |= (0x2u << kCr2StopShift);
    }
    write_reg(kRegCr2, cr2);

    // 3. CR3 — leave at 0 (no DMA, no flow control in this cut).
    write_reg(kRegCr3, 0u);

    // 4. BRR.
    write_reg(kRegBrr, static_cast<uint32_t>(b.brr));

    // 5. CR1 — TE + RE + PCE/PS as per parity, leave OVER8 = 0.
    uint32_t cr1 = kCr1Te | kCr1Re;
    if (cfg.parity == Parity::EVEN) {
        cr1 |= kCr1Pce;                          // even (PS=0)
    } else if (cfg.parity == Parity::ODD) {
        cr1 |= kCr1Pce | kCr1Ps;
    }
    // 6. UE last so the line idles high and is sampled cleanly.
    write_reg(kRegCr1, cr1);
    write_reg(kRegCr1, cr1 | kCr1Ue);

    baud_       = b;
    cfg_serial_ = cfg;
    opened_     = true;
    return HalStatus::OK;
}

HalStatus StmUartDriver::close()
{
    counters_.closes++;
    write_reg(kRegCr1, 0u);
    opened_ = false;
    return HalStatus::OK;
}

HalStatus StmUartDriver::write(const uint8_t* data, std::size_t len,
                               std::size_t* written)
{
    if (written != nullptr) *written = 0;
    if (!opened_)                       return HalStatus::NOT_INITIALIZED;
    if (data == nullptr || len == 0u)   return HalStatus::INVALID_PARAM;
    if (len > kMaxTransferBytes)        return HalStatus::INVALID_PARAM;

    counters_.writes++;

    std::size_t i = 0;
    while (i < len) {
        bool txe_seen = false;
        for (unsigned k = 0; k < kPollIterationLimit; ++k) {
            const uint32_t isr = read_reg(kRegIsr);
            if (isr & kIsrTxe) { txe_seen = true; break; }
        }
        if (!txe_seen) {
            counters_.timeouts++;
            return HalStatus::TIMEOUT;
        }
        write_reg(kRegTdr, static_cast<uint32_t>(data[i]));
        ++i;
        if (written != nullptr) ++(*written);
        ++counters_.bytes_tx;
    }
    return HalStatus::OK;
}

HalStatus StmUartDriver::read(uint8_t* buf, std::size_t cap,
                              std::size_t* bytes_read)
{
    if (bytes_read != nullptr) *bytes_read = 0;
    if (!opened_)                  return HalStatus::NOT_INITIALIZED;
    if (buf == nullptr || cap == 0u) return HalStatus::INVALID_PARAM;
    if (cap > kMaxTransferBytes)   return HalStatus::INVALID_PARAM;

    counters_.reads++;

    // Non-blocking: drain whatever is currently available.  Stop on the
    // first empty poll so we honour the ISerial non-blocking contract.
    std::size_t i = 0;
    while (i < cap) {
        const uint32_t isr = read_reg(kRegIsr);
        if (isr & kIsrOre) {
            counters_.overruns++;
            write_reg(kRegIcr, kIcrOrecf);
            // On overrun, the data byte is still in RDR — drop it on
            // the floor (RDR read clears RXNE).  Caller can resync.
            (void)read_reg(kRegRdr);
            return HalStatus::OVERFLOW_ERR;
        }
        if (isr & kIsrFe) {
            counters_.frame_errors++;
            write_reg(kRegIcr, kIcrFecf);
            (void)read_reg(kRegRdr);
            return HalStatus::BUS_ERROR;
        }
        if (isr & kIsrPe) {
            counters_.parity_errors++;
            write_reg(kRegIcr, kIcrPecf);
            (void)read_reg(kRegRdr);
            return HalStatus::BUS_ERROR;
        }
        if ((isr & kIsrRxne) == 0u) {
            break;   // nothing more to drain
        }
        buf[i] = static_cast<uint8_t>(read_reg(kRegRdr) & 0xFFu);
        ++i;
        if (bytes_read != nullptr) ++(*bytes_read);
        ++counters_.bytes_rx;
    }
    return (i > 0u) ? HalStatus::OK : HalStatus::TIMEOUT;
}

std::size_t StmUartDriver::bytes_available()
{
    if (!opened_) return 0;
    const uint32_t isr = read_reg(kRegIsr);
    return (isr & kIsrRxne) ? 1u : 0u;
}

}  // namespace jihad::platform::stm32::uart
