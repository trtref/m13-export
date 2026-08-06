// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/i2c_driver.cpp
// @req SR-DRV-I2C-001
//
// STM32H7 I²C MMIO driver implementation — see i2c_driver.hpp for the
// contract.  All MMIO sequences are split into small helpers so the
// host tests can verify each (addr, value) pair via the recording
// mock writer.

#include "jihad/platform/stm32/i2c_driver.hpp"

namespace jihad::platform::stm32::i2c {

using jihad::hal::HalStatus;

namespace {

// Default MMIO accessors — only compiled in on a real STM32 cross
// build.  Host tests MUST inject a mock; calling these on host is a
// no-op so the missing-mock condition surfaces as a counter mismatch
// rather than a SIGSEGV.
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

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// LOGIC — TIMINGR cookbook
// ──────────────────────────────────────────────────────────────────────
//
// RM0433 §52.4.10 Table 369 lists reference values for I²C_CK = 8 / 16
// / 48 / 54 MHz at the three standard SCL frequencies.  JIHAD targets
// I²C_CK = 64 MHz on Pixhawk 6X (PLL3R) and 100 MHz on bench setups
// using PLL1Q; both are inside the cookbook's interpolation window.
//
// Algorithm (matches NuttX `stm32_i2c_init_timingr`):
//   1. Pick a target tPRESC = period after prescaler (≤ 250 ns for
//      Standard / Fast, ≤ 100 ns for FM+).  Compute PRESC = ceil(
//      (1/i2c_clk) / tPRESC) − 1, clamped to [0, 15].
//   2. tSCLL + tSCLH = 1/scl_hz − tSU − tHD − tFALL.  For the JIHAD
//      cookbook we use (tSCLL : tSCLH) ratio = 2:1 for Std/Fast and
//      1:1 for FM+ — same convention as PX4 NuttX.
//   3. SDADEL + SCLDEL chosen from the cookbook (typical values for
//      0..400 kHz: SDADEL=0x2, SCLDEL=0x4; FM+: SDADEL=0x0, SCLDEL=0x6).

TimingError compute_timing(const TimingConfig& cfg, Timing* out) noexcept
{
    if (out == nullptr) return TimingError::InvalidConfig;
    if (cfg.i2c_clk_hz == 0u || cfg.scl_hz == 0u) {
        return TimingError::InvalidConfig;
    }

    // We support exactly the three standard frequencies; arbitrary
    // SCL rates can be added in R2.4.X-ext.  Three rows × four
    // columns of (presc_lookup, scll_ratio_num, scll_ratio_den,
    // sda_del, scl_del) seed the closed-form derivation.
    bool standard = false;
    bool fast     = false;
    bool fm_plus  = false;
    uint8_t sda_del = 0;
    uint8_t scl_del = 0;
    if (cfg.scl_hz <= 100'000u) {
        standard = true;
        sda_del  = 0x2;
        scl_del  = 0x4;
    } else if (cfg.scl_hz <= 400'000u) {
        fast     = true;
        sda_del  = 0x2;
        scl_del  = 0x4;
    } else if (cfg.scl_hz <= 1'000'000u) {
        fm_plus  = true;
        sda_del  = 0x0;
        scl_del  = 0x6;
    } else {
        return TimingError::UnsupportedFreq;
    }

    // Pick PRESC so that the prescaled clock yields workable SCLL/SCLH
    // counts in the 8-bit window (≤ 256 ticks per half period).  Walk
    // PRESC upward starting at 0 — the smallest divisor that fits is
    // also the one with the finest timing granularity.
    uint8_t  best_presc = 0;
    uint32_t best_scl_l = 0;
    uint32_t best_scl_h = 0;
    bool     found      = false;

    for (uint32_t presc_p1 = 1u; presc_p1 <= 16u; ++presc_p1) {
        const uint32_t prescaled_hz = cfg.i2c_clk_hz / presc_p1;
        if (prescaled_hz == 0u) continue;
        // Total SCL period = SCL_LOW + SCL_HIGH cycles of prescaled clock.
        // We solve: prescaled_hz / total = scl_hz  →  total = prescaled / scl
        const uint32_t total = prescaled_hz / cfg.scl_hz;
        if (total < 4u) {
            // Need at least 2 ticks in each half so the slave sees a
            // well-shaped clock; PRESC too small.
            continue;
        }
        // (SCL_LOW : SCL_HIGH) = 2:1 for Std/Fast (longer low segment
        // gives the slave time to drive ACK), 1:1 for FM+.
        uint32_t scl_l;
        uint32_t scl_h;
        if (fm_plus) {
            scl_h = total / 2u;
            scl_l = total - scl_h;
        } else {
            scl_h = total / 3u;
            scl_l = total - scl_h;
        }
        // SCLL / SCLH register fields are stored as (count − 1).
        if (scl_l == 0u || scl_h == 0u) continue;
        const uint32_t scl_l_reg = scl_l - 1u;
        const uint32_t scl_h_reg = scl_h - 1u;
        if (scl_l_reg > 0xFFu || scl_h_reg > 0xFFu) {
            // Counts too large — push PRESC up to shrink them.
            continue;
        }
        best_presc = static_cast<uint8_t>(presc_p1 - 1u);
        best_scl_l = scl_l_reg;
        best_scl_h = scl_h_reg;
        found      = true;
        break;
    }

    if (!found) {
        return TimingError::PrescalerOutOfRange;
    }

    out->presc   = best_presc;
    out->scl_l   = static_cast<uint8_t>(best_scl_l);
    out->scl_h   = static_cast<uint8_t>(best_scl_h);
    out->sda_del = sda_del;
    out->scl_del = scl_del;

    const uint32_t total_ticks =
        (static_cast<uint32_t>(out->scl_l) + 1u) +
        (static_cast<uint32_t>(out->scl_h) + 1u);
    const uint32_t prescaled_hz =
        cfg.i2c_clk_hz / (static_cast<uint32_t>(out->presc) + 1u);
    out->actual_scl_hz = (total_ticks == 0u)
        ? 0u
        : prescaled_hz / total_ticks;

    (void)standard;
    (void)fast;
    return TimingError::Ok;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

StmI2cDriver::StmI2cDriver(const DriverConfig& cfg,
                           RegWriter writer,
                           RegReader reader,
                           void* user) noexcept
    : cfg_{cfg},
      writer_{writer != nullptr ? writer : &default_writer},
      reader_{reader != nullptr ? reader : &default_reader},
      user_{user}
{
    if (cfg_.i2c_clk_hz == 0u) {
        cfg_.i2c_clk_hz = 64'000'000u;
    }
}

void StmI2cDriver::write_reg(uint32_t offset, uint32_t value) noexcept
{
    writer_(cfg_.peripheral_base + offset, value, user_);
}

uint32_t StmI2cDriver::read_reg(uint32_t offset) noexcept
{
    return reader_(cfg_.peripheral_base + offset, user_);
}

HalStatus StmI2cDriver::open(const char* /*device*/, uint32_t hz)
{
    counters_.opens++;

    // 1. Disable and clear the complete transfer state before programming
    // timing.  This is required on STM32H7 after a debugger reset or a prior
    // address NACK: ISR.BUSY can otherwise survive in the peripheral state
    // machine even while both pins are configured correctly.
    write_reg(kRegCr1, 0u);
    write_reg(kRegCr2, 0u);
    write_reg(kRegIcr, kIcrStopcf | kIcrNackcf | kIcrBerrcf |
                       kIcrArlocf | kIcrOvrcf);

    // 2. Compute + program TIMINGR.
    TimingConfig tc{};
    tc.i2c_clk_hz = cfg_.i2c_clk_hz;
    tc.scl_hz     = (hz != 0u) ? hz : 400'000u;
    Timing t{};
    if (compute_timing(tc, &t) != TimingError::Ok) {
        return HalStatus::INVALID_PARAM;
    }
    timing_ = t;
    write_reg(kRegTimingr, timingr_register_value(t));

    // 3. Enable peripheral.  CR1.PE goes last so the slave sees a clean
    //    SCL line ready for the first START.
    write_reg(kRegCr1, kCr1Pe);

    opened_ = true;
    return HalStatus::OK;
}

HalStatus StmI2cDriver::close()
{
    counters_.closes++;
    write_reg(kRegCr1, 0u);   // disable PE and release SCL/SDA
    write_reg(kRegCr2, 0u);
    write_reg(kRegIcr, kIcrStopcf | kIcrNackcf | kIcrBerrcf |
                       kIcrArlocf | kIcrOvrcf);
    opened_ = false;
    slave_  = 0;
    return HalStatus::OK;
}

HalStatus StmI2cDriver::set_slave(uint8_t addr)
{
    if (addr == 0u || addr > 0x7Fu) {
        return HalStatus::INVALID_PARAM;
    }
    slave_ = addr;
    return HalStatus::OK;
}

void StmI2cDriver::start_transfer(uint8_t slave_addr, std::size_t nbytes,
                                  bool is_read, bool autoend,
                                  bool reload) noexcept
{
    uint32_t cr2 = (static_cast<uint32_t>(slave_addr) & 0x7Fu)
                   << kCr2Sadd1Shift;
    cr2 |= (static_cast<uint32_t>(nbytes) & 0xFFu) << kCr2NbytesShift;
    if (is_read) cr2 |= kCr2RdWrn;
    if (autoend) cr2 |= kCr2Autoend;
    if (reload)  cr2 |= kCr2Reload;
    cr2 |= kCr2Start;
    write_reg(kRegCr2, cr2);
}

void StmI2cDriver::recover_transfer() noexcept
{
    // First request a STOP, then reset only the peripheral state machine.
    // The STM32H7 donor board has a proven failure mode where BUSY remains
    // latched after NACK/BERR.  A bounded PE toggle releases the alternate-
    // function drivers without changing GPIO ownership or clock selection.
    write_reg(kRegCr2, kCr2Stop);
    write_reg(kRegCr1, 0u);
    write_reg(kRegIcr, kIcrStopcf | kIcrNackcf | kIcrBerrcf |
                       kIcrArlocf | kIcrOvrcf);
    write_reg(kRegCr2, 0u);
    write_reg(kRegTimingr, timingr_register_value(timing_));
    write_reg(kRegCr1, kCr1Pe);
    ++counters_.recoveries;
}

HalStatus StmI2cDriver::wait_isr(uint32_t flag_mask,
                                 uint32_t* matched) noexcept
{
    for (unsigned i = 0; i < kPollIterationLimit; ++i) {
        const uint32_t isr = read_reg(kRegIsr);
        if (isr & kIsrNackf) {
            counters_.nacks++;
            write_reg(kRegIcr, kIcrNackcf);
            return HalStatus::DEVICE_ABSENT;
        }
        if (isr & kIsrBerr) {
            counters_.bus_errors++;
            write_reg(kRegIcr, kIcrBerrcf);
            return HalStatus::BUS_ERROR;
        }
        if (isr & kIsrArlo) {
            counters_.arbitration_lost++;
            write_reg(kRegIcr, kIcrArlocf);
            return HalStatus::BUSY;
        }
        if (isr & flag_mask) {
            if (matched != nullptr) *matched = isr & flag_mask;
            return HalStatus::OK;
        }
    }
    counters_.timeouts++;
    return HalStatus::TIMEOUT;
}

HalStatus StmI2cDriver::read_register(uint8_t reg, uint8_t* buf,
                                      std::size_t len)
{
    if (!opened_) return HalStatus::NOT_INITIALIZED;
    if (buf == nullptr || len == 0u) return HalStatus::INVALID_PARAM;
    if (slave_ == 0u) return HalStatus::NOT_INITIALIZED;
    if (len > kMaxTransferBytes) return HalStatus::INVALID_PARAM;

    counters_.reads++;

    // Phase 1: write the register pointer (1 byte, no AUTOEND so the
    // controller holds SCL low after TC and we can issue a RESTART).
    start_transfer(slave_, /*nbytes=*/1u, /*is_read=*/false,
                   /*autoend=*/false, /*reload=*/false);

    uint32_t matched = 0;
    HalStatus rc = wait_isr(kIsrTxis, &matched);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }
    write_reg(kRegTxdr, static_cast<uint32_t>(reg));

    rc = wait_isr(kIsrTc, &matched);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }

    // Phase 2: restart in read direction with NBYTES = len, AUTOEND so
    // the controller emits STOP after the last byte.
    start_transfer(slave_, len, /*is_read=*/true,
                   /*autoend=*/true, /*reload=*/false);

    for (std::size_t i = 0; i < len; ++i) {
        rc = wait_isr(kIsrRxne, &matched);
        if (rc != HalStatus::OK) {
            recover_transfer();
            return rc;
        }
        buf[i] = static_cast<uint8_t>(read_reg(kRegRxdr) & 0xFFu);
    }

    rc = wait_isr(kIsrStopf, &matched);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }
    write_reg(kRegIcr, kIcrStopcf);
    return HalStatus::OK;
}

HalStatus StmI2cDriver::write_register(uint8_t reg, const uint8_t* buf,
                                       std::size_t len)
{
    if (!opened_) return HalStatus::NOT_INITIALIZED;
    if (slave_ == 0u) return HalStatus::NOT_INITIALIZED;
    if (len > 0u && buf == nullptr) return HalStatus::INVALID_PARAM;
    if (len > kMaxTransferBytes) return HalStatus::INVALID_PARAM;

    counters_.writes++;

    // Single phase: write [reg, buf...] with AUTOEND so the controller
    // releases the bus on completion.
    const std::size_t nbytes = 1u + len;
    start_transfer(slave_, nbytes, /*is_read=*/false,
                   /*autoend=*/true, /*reload=*/false);

    uint32_t matched = 0;
    HalStatus rc = wait_isr(kIsrTxis, &matched);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }
    write_reg(kRegTxdr, static_cast<uint32_t>(reg));

    for (std::size_t i = 0; i < len; ++i) {
        rc = wait_isr(kIsrTxis, &matched);
        if (rc != HalStatus::OK) {
            recover_transfer();
            return rc;
        }
        write_reg(kRegTxdr, static_cast<uint32_t>(buf[i]));
    }

    rc = wait_isr(kIsrStopf, &matched);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }
    write_reg(kRegIcr, kIcrStopcf);
    return HalStatus::OK;
}

HalStatus StmI2cDriver::write_raw(const uint8_t* tx, std::size_t len)
{
    if (!opened_) return HalStatus::NOT_INITIALIZED;
    if (slave_ == 0u) return HalStatus::NOT_INITIALIZED;
    if (tx == nullptr || len == 0u) return HalStatus::INVALID_PARAM;
    if (len > kMaxTransferBytes) return HalStatus::INVALID_PARAM;

    counters_.writes++;

    start_transfer(slave_, len, /*is_read=*/false,
                   /*autoend=*/true, /*reload=*/false);

    uint32_t matched = 0;
    for (std::size_t i = 0; i < len; ++i) {
        HalStatus rc = wait_isr(kIsrTxis, &matched);
        if (rc != HalStatus::OK) {
            recover_transfer();
            return rc;
        }
        write_reg(kRegTxdr, static_cast<uint32_t>(tx[i]));
    }
    HalStatus rc = wait_isr(kIsrStopf, &matched);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }
    write_reg(kRegIcr, kIcrStopcf);
    return HalStatus::OK;
}

HalStatus StmI2cDriver::read_raw(uint8_t* rx, std::size_t len)
{
    if (!opened_) return HalStatus::NOT_INITIALIZED;
    if (slave_ == 0u) return HalStatus::NOT_INITIALIZED;
    if (rx == nullptr || len == 0u) return HalStatus::INVALID_PARAM;
    if (len > kMaxTransferBytes) return HalStatus::INVALID_PARAM;

    counters_.reads++;

    start_transfer(slave_, len, /*is_read=*/true,
                   /*autoend=*/true, /*reload=*/false);

    uint32_t matched = 0;
    for (std::size_t i = 0; i < len; ++i) {
        HalStatus rc = wait_isr(kIsrRxne, &matched);
        if (rc != HalStatus::OK) {
            recover_transfer();
            return rc;
        }
        rx[i] = static_cast<uint8_t>(read_reg(kRegRxdr) & 0xFFu);
    }
    HalStatus rc = wait_isr(kIsrStopf, &matched);
    if (rc != HalStatus::OK) {
        recover_transfer();
        return rc;
    }
    write_reg(kRegIcr, kIcrStopcf);
    return HalStatus::OK;
}

}  // namespace jihad::platform::stm32::i2c
