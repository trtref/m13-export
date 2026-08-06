// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/spi_driver.cpp
// @req SR-DRV-SPI-001
//
// STM32H7 SPI MMIO driver implementation — see spi_driver.hpp for the
// full contract + provenance trail.

#include "jihad/platform/stm32/spi_driver.hpp"

namespace jihad::platform::stm32::spi {

using jihad::hal::HalStatus;
using jihad::hal::SpiMode;

namespace {

#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
void default_frame_writer(uint32_t addr, uint32_t value,
                          uint8_t width_bits, void* /*user*/) noexcept {
    if (width_bits == 8u) {
        *reinterpret_cast<volatile uint8_t*>(addr) =
            static_cast<uint8_t>(value);
    } else {
        *reinterpret_cast<volatile uint16_t*>(addr) =
            static_cast<uint16_t>(value);
    }
}
uint32_t default_frame_reader(uint32_t addr, uint8_t width_bits,
                              void* /*user*/) noexcept {
    if (width_bits == 8u) {
        return *reinterpret_cast<volatile uint8_t*>(addr);
    }
    return *reinterpret_cast<volatile uint16_t*>(addr);
}
#else
void default_writer(uint32_t, uint32_t, void*) noexcept {}
uint32_t default_reader(uint32_t, void*) noexcept { return 0u; }
void default_frame_writer(uint32_t, uint32_t, uint8_t, void*) noexcept {}
uint32_t default_frame_reader(uint32_t, uint8_t, void*) noexcept { return 0u; }
#endif

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// LOGIC — compute_baudrate
// ──────────────────────────────────────────────────────────────────────
//
// MBR encoding: divisor = 2 ^ (MBR + 1), MBR ∈ [0, 7].
// We want the smallest MBR such that kernel/divisor ≤ target — i.e.,
// divisor ≥ ceil(kernel/target).  Walk MBR from 0 upward; the first
// match wins (smallest divisor that still meets-or-undershoots target).
//
// If even MBR=7 (÷256) still exceeds target, we still pick MBR=7 and
// return the actual rate (callers can decide whether the drift is
// acceptable — but the IMU drivers JIHAD targets all tolerate ÷256
// happily).

bool compute_baudrate(uint32_t kernel_clk_hz, uint32_t target_hz,
                      BaudResult* out) noexcept
{
    if (out == nullptr || kernel_clk_hz == 0u || target_hz == 0u) {
        return false;
    }
    for (unsigned mbr = kMbrMin; mbr <= kMbrMax; ++mbr) {
        const uint32_t divisor    = 2u << mbr;            // 2,4,8,...,256
        const uint32_t actual_hz  = kernel_clk_hz / divisor;
        if (actual_hz <= target_hz) {
            out->mbr        = static_cast<uint8_t>(mbr);
            out->divisor    = divisor;
            out->actual_hz  = actual_hz;
            return true;
        }
    }
    // Even ÷256 is too fast — fall back to MBR=7 anyway and report.
    out->mbr        = static_cast<uint8_t>(kMbrMax);
    out->divisor    = 2u << kMbrMax;
    out->actual_hz  = kernel_clk_hz / out->divisor;
    return true;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

StmSpiDriver::StmSpiDriver(const DriverConfig& cfg,
                           RegWriter writer,
                           RegReader reader,
                           void* user,
                           FrameWriter frame_writer,
                           FrameReader frame_reader) noexcept
    : cfg_{cfg},
      writer_{writer != nullptr ? writer : &default_writer},
      reader_{reader != nullptr ? reader : &default_reader},
      frame_writer_{frame_writer != nullptr
                        ? frame_writer
                        : (writer == nullptr ? &default_frame_writer : nullptr)},
      frame_reader_{frame_reader != nullptr
                        ? frame_reader
                        : (reader == nullptr ? &default_frame_reader : nullptr)},
      user_{user}
{
    if (cfg_.kernel_clk_hz == 0u) {
        cfg_.kernel_clk_hz = 100'000'000u;
    }
}

void StmSpiDriver::write_reg(uint32_t offset, uint32_t value) noexcept
{
    writer_(cfg_.peripheral_base + offset, value, user_);
}

uint32_t StmSpiDriver::read_reg(uint32_t offset) noexcept
{
    return reader_(cfg_.peripheral_base + offset, user_);
}

void StmSpiDriver::write_frame(uint32_t value) noexcept
{
    if (frame_writer_ != nullptr) {
        frame_writer_(cfg_.peripheral_base + kRegTxdr, value, bpw_, user_);
        return;
    }
    // Backward-compatible host-injection path. Production always installs
    // default_frame_writer above and therefore performs a narrow MMIO store.
    writer_(cfg_.peripheral_base + kRegTxdr, value, user_);
}

uint32_t StmSpiDriver::read_frame() noexcept
{
    if (frame_reader_ != nullptr) {
        return frame_reader_(cfg_.peripheral_base + kRegRxdr, bpw_, user_);
    }
    return reader_(cfg_.peripheral_base + kRegRxdr, user_);
}

void StmSpiDriver::clear_flags() noexcept
{
    write_reg(kRegIfcr, kIfcrEotc | kIfcrTxtfc | kIfcrModfc |
                           kIfcrOvrc | kIfcrUdrc);
}

HalStatus StmSpiDriver::arm_transfer(uint32_t frame_count) noexcept
{
    // STM32H7 latches TSIZE for a master transaction while SPE is disabled.
    // The order is therefore strict: disable -> clear terminal state -> TSIZE
    // -> enable.  Programming TSIZE after SPE was already high left SPI3 with
    // CTSIZE=1 and TXP=1 forever; a physical mPilot probe then returned no RXP.
    // Repeating this exact sequence on that board returned the installed
    // LINS688BF PROD_ID 0x4056.  It also matches HAL_SPI_TransmitReceive().
    write_reg(kRegCr1, kCr1Ssi);
    if ((read_reg(kRegCr1) & kCr1Spe) != 0u) {
        counters_.rearm_failures++;
        return HalStatus::BUS_ERROR;
    }
    clear_flags();
    write_reg(kRegCr2, frame_count & kCr2TsizeMask);
    write_reg(kRegCr1, kCr1Ssi | kCr1Spe);
    if ((read_reg(kRegCr1) & kCr1Spe) == 0u) {
        counters_.rearm_failures++;
        return HalStatus::BUS_ERROR;
    }
    return HalStatus::OK;
}

void StmSpiDriver::recover_transfer() noexcept
{
    // Return to the same disabled/SSI-high state produced by STM32 HAL's
    // close-transfer path.  opened_ is the software lifecycle; SPE is enabled
    // only around a transaction so the next TSIZE is latched deterministically.
    write_reg(kRegCr1, kCr1Ssi);
    clear_flags();
    counters_.recoveries++;
}

HalStatus StmSpiDriver::wait_flag(uint32_t flag_mask) noexcept
{
    for (unsigned i = 0; i < kPollIterationLimit; ++i) {
        const uint32_t sr = read_reg(kRegSr);
        if (sr & kSrOvr) {
            counters_.overruns++;
            write_reg(kRegIfcr, kIfcrOvrc);
            return HalStatus::OVERFLOW_ERR;
        }
        if (sr & kSrUdr) {
            counters_.underruns++;
            write_reg(kRegIfcr, kIfcrUdrc);
            return HalStatus::BUS_ERROR;
        }
        if (sr & kSrModf) {
            counters_.mode_faults++;
            write_reg(kRegIfcr, kIfcrModfc);
            return HalStatus::BUS_ERROR;
        }
        if (sr & flag_mask) {
            return HalStatus::OK;
        }
    }
    counters_.timeouts++;
    return HalStatus::TIMEOUT;
}

HalStatus StmSpiDriver::open(const char* /*device*/, SpiMode mode,
                             uint32_t hz, uint8_t bits_per_word)
{
    counters_.opens++;
    if (bits_per_word != 8u && bits_per_word != 16u) {
        return HalStatus::INVALID_PARAM;
    }
    BaudResult b{};
    if (!compute_baudrate(cfg_.kernel_clk_hz, hz, &b)) {
        return HalStatus::INVALID_PARAM;
    }

    // 1. Disable peripheral so CFG1/CFG2 are writable.
    write_reg(kRegCr1, 0u);

    // 2. Raise the internal software NSS before selecting master mode.
    // STM32H7 evaluates SSI while CFG2.MASTER is being asserted.  Leaving SSI
    // low until after the CFG2 write raises SR.MODF immediately, clears MASTER
    // in hardware, and makes every subsequent transfer wait forever for RXP.
    // This ordering is also used by STM32H7 HAL_SPI_Init().
    write_reg(kRegCr1, kCr1Ssi);

    // 3. CFG1 — DSIZE = bits_per_word − 1, MBR = chosen baud divisor.
    const uint32_t dsize_minus_1 = static_cast<uint32_t>(bits_per_word - 1u);
    const uint32_t cfg1 = ((dsize_minus_1 & kCfg1DsizeMask) << kCfg1DsizeShift)
                        | ((static_cast<uint32_t>(b.mbr) & 0x7u) << kCfg1MbrShift);
    write_reg(kRegCfg1, cfg1);

    // 4. CFG2 — MASTER + SSM (software NSS via BSP CS callback) and keep
    //    the alternate-function outputs driven while the master is idle.
    //    The latter is required by the mPilot LINS688BF: allowing SCK/MOSI
    //    to float between its CS-separated 16-bit frames desynchronises the
    //    device. CPOL/CPHA comes from mode; LSBFRST stays 0 (MSB-first).
    uint32_t cfg2 = kCfg2Master | kCfg2Ssm | kCfg2Afcntr;
    switch (mode) {
        case SpiMode::MODE_0:                              break;
        case SpiMode::MODE_1: cfg2 |= kCfg2Cpha;           break;
        case SpiMode::MODE_2: cfg2 |= kCfg2Cpol;           break;
        case SpiMode::MODE_3: cfg2 |= kCfg2Cpol | kCfg2Cpha; break;
    }
    write_reg(kRegCfg2, cfg2);

    // 5. Clear stale state and leave the configured peripheral disabled.
    // transfer() programs TSIZE before enabling SPE, exactly like STM32 HAL.
    clear_flags();
    write_reg(kRegCr1, kCr1Ssi);

    baud_   = b;
    bpw_    = bits_per_word;
    mode_   = mode;
    opened_ = true;
    return HalStatus::OK;
}

HalStatus StmSpiDriver::close()
{
    counters_.closes++;
    write_reg(kRegCr1, 0u);   // clear SPE
    opened_ = false;
    return HalStatus::OK;
}

HalStatus StmSpiDriver::assert_cs()
{
    if (cfg_.cs_toggle == nullptr) {
        return HalStatus::NOT_SUPPORTED;
    }
    cfg_.cs_toggle(true, cfg_.cs_user);
    counters_.cs_asserts++;
    return HalStatus::OK;
}

HalStatus StmSpiDriver::release_cs()
{
    if (cfg_.cs_toggle == nullptr) {
        return HalStatus::NOT_SUPPORTED;
    }
    cfg_.cs_toggle(false, cfg_.cs_user);
    counters_.cs_releases++;
    return HalStatus::OK;
}

HalStatus StmSpiDriver::transfer(const uint8_t* tx, uint8_t* rx,
                                 std::size_t len)
{
    if (!opened_) return HalStatus::NOT_INITIALIZED;
    if (len == 0u) return HalStatus::INVALID_PARAM;
    if (len > kMaxTransferBytes) return HalStatus::INVALID_PARAM;
    if (tx == nullptr && rx == nullptr) return HalStatus::INVALID_PARAM;

    counters_.transfers++;

    // 1. Set TSIZE in CR2 — number of data frames (= bytes for DSIZE=8,
    //    half the byte count for DSIZE=16).
    const std::size_t frame_bytes = bpw_ / 8u;          // 1 or 2
    if (len % frame_bytes != 0u) {
        return HalStatus::INVALID_PARAM;
    }
    const std::size_t nframes = len / frame_bytes;
    if (nframes > 0xFFFFu) return HalStatus::INVALID_PARAM;

    // Latch TSIZE while SPE is disabled, then enable the transaction.  This is
    // deliberately not inferred from opened_: opened_ records only the
    // software lifecycle while CR1 is volatile hardware state.
    HalStatus rc = arm_transfer(static_cast<uint32_t>(nframes));
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }

    // Frame packing follows the selected DSIZE.  The peripheral MMIO access
    // width must match it: byte for DSIZE=8, halfword for DSIZE=16.
    const auto frame_at = [tx, frame_bytes](std::size_t offset) noexcept {
        if (frame_bytes == 1u) {
            return (tx != nullptr) ? static_cast<uint32_t>(tx[offset]) : 0u;
        }
        const uint8_t lo = (tx != nullptr) ? tx[offset + 0u] : 0u;
        const uint8_t hi = (tx != nullptr) ? tx[offset + 1u] : 0u;
        return static_cast<uint32_t>(lo) |
               (static_cast<uint32_t>(hi) << 8);
    };
    // 2. Start the master transaction after TSIZE has been latched.
    const uint32_t cr1_armed = kCr1Ssi | kCr1Spe | kCr1Cstart;
    write_reg(kRegCr1, cr1_armed);

    // 3. Follow the vendor HAL's bounded full-duplex loop for every frame:
    // TXP -> narrow TXDR write -> RXP -> narrow RXDR read.
    std::size_t i = 0;
    while (i < len) {
        rc = wait_flag(kSrTxp);
        if (rc != HalStatus::OK) {
            recover_transfer();
            return rc;
        }
        write_frame(frame_at(i));

        rc = wait_flag(kSrRxp);
        if (rc != HalStatus::OK) {
            recover_transfer();
            return rc;
        }
        const uint32_t in_word = read_frame();
        if (rx != nullptr) {
            if (frame_bytes == 1u) {
                rx[i] = static_cast<uint8_t>(in_word & 0xFFu);
            } else {
                rx[i + 0u] = static_cast<uint8_t>(in_word & 0xFFu);
                rx[i + 1u] = static_cast<uint8_t>((in_word >> 8) & 0xFFu);
            }
        }
        i += frame_bytes;
    }

    // 4. Wait for end-of-transfer, clear the terminal flags, then disable SPE
    //    so the next transaction can program TSIZE in the required state.
    rc = wait_flag(kSrEot);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }
    write_reg(kRegIfcr, kIfcrEotc | kIfcrTxtfc);
    write_reg(kRegCr1, kCr1Ssi);

    return HalStatus::OK;
}

}  // namespace jihad::platform::stm32::spi
