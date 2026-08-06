// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/i2c_driver.hpp
//
// @req SR-DRV-I2C-001
//
// STM32H7 I²C MMIO DRIVER — JIHAD-authored Layer 2.1 backend that
// satisfies `jihad::hal::II2c`.  Closes the production gap for the
// three I²C drivers already software-closed but currently bound to
// `MockI2c` only:
//
//   * INA226 power monitor   (R2.4.3, 23/23 GTests, SR-DRV-PWR-001)
//   * BQ40Z80 SBS battery    (R2.4.4, 23/23 GTests, SR-DRV-BMS-001)
//   * BMP388 baro            (R2.3.5)
//
// The Linux side `LinuxI2c` helper deliberately doesn't satisfy `II2c`
// (it pre-dates the interface); the Linux production backend lives at
// `embedded/linux/linux_i2c_adapter.cpp` (separate session).
//
// Scope (R2.4.X — Backend Trio unblock continued)
//   * 7-bit slave addressing only.  Single-master operation.
//   * Standard mode (100 kHz), Fast mode (400 kHz), Fast-mode Plus
//     (1 MHz).  All three computed via `compute_timing()` from the
//     STM32H7 RM0433 §52.4.10 cookbook.
//   * Polled `read_register` / `write_register` — same hot-path shape
//     as every PX4 I²C driver we vendored, so the swap from MockI2c
//     to StmI2cDriver is a drop-in replacement.
//   * NACK + bus-error + arbitration-loss surfaced as HalStatus values
//     (`BUS_ERROR`, `BUSY`, `TIMEOUT`).  No interrupts in this cut —
//     R2.4.X-ext can layer DMA on top later.
//
// Design contract — IWDG/MPU/PWM-DShot/FDCAN pattern preserved
//
//   1. Pure LOGIC: `compute_timing()` derives TIMINGR fields (PRESC,
//      SCLDEL, SDADEL, SCLH, SCLL) from (i2c_clk_hz, target_scl_hz)
//      via the RM0433 Table 369 algorithm.  No MMIO.  Pure function.
//
//   2. MMIO DRIVER: `class StmI2cDriver : public II2c` — wraps LOGIC
//      plus the peripheral enable + transfer state machine behind an
//      injectable `RegWriter`/`RegReader`.  Host tests inject a mock
//      that records every (addr, value); flight build pulls in the
//      default `*reinterpret_cast<volatile uint32_t*>` accessors
//      (compiled in only when `JIHAD_HAL_STM32 + __ARM_ARCH`).
//
// PROVENANCE — RM0433 + PX4 / NuttX consulted as silicon reference:
//   * RM0433 §52.4 (I²C register map), §52.4.10 (TIMINGR), §52.4.5
//     (CR2 — start/stop generation, NBYTES, RD_WRN), §52.4.13 (ISR —
//     TXIS, RXNE, NACKF, BERR, ARLO, STOPF, TC, TCR).
//   * PX4 NuttX `arch/arm/src/stm32h7/stm32_i2c.c` — verified the
//     "register read" sequence: write reg byte (NBYTES=1, AUTOEND=0,
//     START), wait TC, restart with RD_WRN=1 (NBYTES=N, AUTOEND=1,
//     START), drain RXDR, wait STOPF, clear.  JIHAD's state machine
//     is hand-authored against the same primitives.

#pragma once

#include "hal/i_i2c.hpp"

#include <cstdint>

namespace jihad::platform::stm32::i2c {

// ──────────────────────────────────────────────────────────────────────
// Peripheral base addresses (STM32H7, RM0433 §1.4.2 memory map).
// Pixhawk 6X uses I2C1 (POWER1 INA226), I2C2 (POWER2 INA226 + BQ40Z80),
// I2C3 (compass external), I2C4 (FDCAN1 standby line, optional baro).
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kI2c1BaseH7 = 0x40005400u;
constexpr uint32_t kI2c2BaseH7 = 0x40005800u;
constexpr uint32_t kI2c3BaseH7 = 0x40005C00u;
constexpr uint32_t kI2c4BaseH7 = 0x58001C00u;

// ──────────────────────────────────────────────────────────────────────
// Register offsets (RM0433 §52.4 — common across all instances).
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kRegCr1     = 0x00u;
constexpr uint32_t kRegCr2     = 0x04u;
constexpr uint32_t kRegOar1    = 0x08u;
constexpr uint32_t kRegOar2    = 0x0Cu;
constexpr uint32_t kRegTimingr = 0x10u;
constexpr uint32_t kRegTimeoutr= 0x14u;
constexpr uint32_t kRegIsr     = 0x18u;
constexpr uint32_t kRegIcr     = 0x1Cu;
constexpr uint32_t kRegPecr    = 0x20u;
constexpr uint32_t kRegRxdr    = 0x24u;
constexpr uint32_t kRegTxdr    = 0x28u;

// CR1 bits we touch (RM0433 §52.4.1).
constexpr uint32_t kCr1Pe      = (1u << 0);   // peripheral enable

// CR2 fields (RM0433 §52.4.5).
constexpr unsigned kCr2Sadd1Shift  = 1;       // bits [7:1] = 7-bit addr << 1
constexpr uint32_t kCr2Sadd1Mask   = 0x7Fu << kCr2Sadd1Shift;
constexpr uint32_t kCr2RdWrn       = (1u << 10);
constexpr uint32_t kCr2Add10       = (1u << 11);  // 10-bit addressing — left at 0
constexpr unsigned kCr2NbytesShift = 16;
constexpr uint32_t kCr2NbytesMask  = 0xFFu << kCr2NbytesShift;
constexpr uint32_t kCr2Reload      = (1u << 24);
constexpr uint32_t kCr2Autoend     = (1u << 25);
constexpr uint32_t kCr2Start       = (1u << 13);
constexpr uint32_t kCr2Stop        = (1u << 14);
constexpr uint32_t kCr2Nack        = (1u << 15);

// ISR bits (RM0433 §52.4.13).
constexpr uint32_t kIsrTxe   = (1u << 0);
constexpr uint32_t kIsrTxis  = (1u << 1);
constexpr uint32_t kIsrRxne  = (1u << 2);
constexpr uint32_t kIsrAddr  = (1u << 3);
constexpr uint32_t kIsrNackf = (1u << 4);
constexpr uint32_t kIsrStopf = (1u << 5);
constexpr uint32_t kIsrTc    = (1u << 6);
constexpr uint32_t kIsrTcr   = (1u << 7);
constexpr uint32_t kIsrBerr  = (1u << 8);
constexpr uint32_t kIsrArlo  = (1u << 9);
constexpr uint32_t kIsrOvr   = (1u << 10);
constexpr uint32_t kIsrBusy  = (1u << 15);

// ICR bits — write 1 to clear the matching ISR flag.
constexpr uint32_t kIcrStopcf  = (1u << 5);
constexpr uint32_t kIcrNackcf  = (1u << 4);
constexpr uint32_t kIcrBerrcf  = (1u << 8);
constexpr uint32_t kIcrArlocf  = (1u << 9);
constexpr uint32_t kIcrOvrcf   = (1u << 10);

// TIMINGR field shifts (RM0433 §52.4.10).
constexpr unsigned kTimingrSclLShift  = 0;     // bits [7:0]
constexpr unsigned kTimingrSclHShift  = 8;     // bits [15:8]
constexpr unsigned kTimingrSdaDelShift= 16;    // bits [19:16]
constexpr unsigned kTimingrSclDelShift= 20;    // bits [23:20]
constexpr unsigned kTimingrPrescShift = 28;    // bits [31:28]

// Bound on TX/RX poll loops so a misbehaving mock or a stuck slave
// can't wedge the host test.  In flight, the slave's electrical
// timeout is far smaller than this iteration cap.
constexpr unsigned kPollIterationLimit = 100'000u;

// Maximum bytes per register read/write.  Matches the largest single
// transaction any of the three target drivers issues (BQ40Z80 SBS
// block read of 32 bytes is supported with kReload=1 chunking).
constexpr std::size_t kMaxTransferBytes = 256u;

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC — TIMINGR cookbook
// ──────────────────────────────────────────────────────────────────────

// Caller-side request.  `i2c_clk_hz` is the I²C kernel clock fed into
// the peripheral (Pixhawk 6X = 64 MHz from PLL3R; Nucleo-H743 = HSI
// 64 MHz; bench with PLL1Q = 100 MHz).
struct TimingConfig {
    uint32_t i2c_clk_hz {64'000'000u};
    uint32_t scl_hz     {400'000u};   // 100k / 400k / 1M
};

// Pre-computed register fields.  Encode via `timingr_register_value()`.
struct Timing {
    uint8_t  presc    {0};   // 4-bit (0..15)
    uint8_t  scl_l    {0};   // 8-bit (0..255)
    uint8_t  scl_h    {0};   // 8-bit (0..255)
    uint8_t  sda_del  {0};   // 4-bit (0..15)
    uint8_t  scl_del  {0};   // 4-bit (0..15)
    uint32_t actual_scl_hz {0};
};

enum class TimingError : uint8_t {
    Ok                 = 0,
    InvalidConfig      = 1,
    PrescalerOutOfRange= 2,   // > 15 even at the largest tabulated value
    ScllSchOutOfRange  = 3,   // SCLL or SCLH > 255
    UnsupportedFreq    = 4,   // only 100k / 400k / 1M are tabulated
};

// Compute (PRESC, SCLL, SCLH, SDADEL, SCLDEL) from (i2c_clk_hz, scl_hz).
// Implementation uses the RM0433 §52.4.10 reference cookbook for the
// three standard SCL frequencies and falls back to a closed-form
// derivation for arbitrary inputs.  Returns `TimingError::Ok` on
// success and writes through `out`.
TimingError compute_timing(const TimingConfig& cfg, Timing* out) noexcept;

// Encode a `Timing` into the TIMINGR register word (RM0433 §52.4.10).
constexpr uint32_t timingr_register_value(const Timing& t) noexcept {
    return ((static_cast<uint32_t>(t.scl_l)   & 0xFFu) << kTimingrSclLShift)
         | ((static_cast<uint32_t>(t.scl_h)   & 0xFFu) << kTimingrSclHShift)
         | ((static_cast<uint32_t>(t.sda_del) & 0x0Fu) << kTimingrSdaDelShift)
         | ((static_cast<uint32_t>(t.scl_del) & 0x0Fu) << kTimingrSclDelShift)
         | ((static_cast<uint32_t>(t.presc)   & 0x0Fu) << kTimingrPrescShift);
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER layer — same pattern as iwdg / pwm_dshot / fdcan_driver
// ──────────────────────────────────────────────────────────────────────

using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

struct DriverConfig {
    uint32_t peripheral_base {kI2c1BaseH7};
    uint32_t i2c_clk_hz      {64'000'000u};
};

struct Counters {
    uint32_t opens          {0};
    uint32_t closes         {0};
    uint32_t reads          {0};
    uint32_t writes         {0};
    uint32_t nacks          {0};   // device didn't ACK its address
    uint32_t bus_errors     {0};   // BERR
    uint32_t arbitration_lost {0}; // ARLO
    uint32_t recoveries     {0};   // bounded PE state-machine resets
    uint32_t timeouts       {0};
};

class StmI2cDriver final : public jihad::hal::II2c {
public:
    StmI2cDriver(const DriverConfig& cfg,
                 RegWriter writer = nullptr,
                 RegReader reader = nullptr,
                 void*     user   = nullptr) noexcept;

    ~StmI2cDriver() override = default;

    // ── II2c contract ───────────────────────────────────────────────
    jihad::hal::HalStatus open(const char* device, uint32_t hz) override;
    jihad::hal::HalStatus close() override;
    jihad::hal::HalStatus set_slave(uint8_t addr) override;
    jihad::hal::HalStatus read_register(uint8_t reg, uint8_t* buf,
                                        std::size_t len) override;
    jihad::hal::HalStatus write_register(uint8_t reg, const uint8_t* buf,
                                         std::size_t len) override;
    jihad::hal::HalStatus write_raw(const uint8_t* tx, std::size_t len) override;
    jihad::hal::HalStatus read_raw(uint8_t* rx, std::size_t len) override;

    bool        is_open() const override { return opened_; }
    const char* name() const override    { return "stm32h7-i2c"; }

    // ── Telemetry / test helpers ────────────────────────────────────
    const Counters& counters()   const noexcept { return counters_; }
    const Timing&   timing()     const noexcept { return timing_; }
    uint8_t         slave_addr() const noexcept { return slave_; }

private:
    void     write_reg(uint32_t offset, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t offset) noexcept;

    // Generation primitives — split out so MMIO sequences are
    // unit-testable through the recording mock writer.
    void start_transfer(uint8_t slave_addr, std::size_t nbytes,
                        bool is_read, bool autoend, bool reload) noexcept;
    void recover_transfer() noexcept;

    // Spin until any of `flag_mask` ISR bits is set, or until BERR /
    // ARLO / NACKF surface, or until the iteration cap is hit.
    // Returns OK + which mask matched in `*matched`.
    jihad::hal::HalStatus wait_isr(uint32_t flag_mask,
                                   uint32_t* matched) noexcept;

    DriverConfig cfg_;
    RegWriter    writer_;
    RegReader    reader_;
    void*        user_;
    bool         opened_  {false};
    uint8_t      slave_   {0};
    Timing       timing_{};
    Counters     counters_{};
};

}  // namespace jihad::platform::stm32::i2c
