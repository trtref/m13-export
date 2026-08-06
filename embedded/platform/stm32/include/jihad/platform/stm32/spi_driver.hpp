// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/spi_driver.hpp
//
// @req SR-DRV-SPI-001
//
// STM32H7 SPI MMIO driver — JIHAD-authored Layer 2.1 backend that
// satisfies `jihad::hal::ISpi`.  Closes the production gap for the
// 4 IMU drivers already software-closed but currently bound to
// `MockSpi` only:
//
//   * ICM-42688P  (R2.3.1, 14/14 GTests, SR-DRV-002)
//   * ICM-45686   (R2.3.2, 21/21 GTests, SR-DRV-003)
//   * BMI088      (R2.3.3, 27/27 GTests, dual-chip CS topology)
//
// Scope (R2.4-Backends — Phase R2.4-Backends, B.4)
//   * Master mode only.  Single-master, software-NSS (sensor CS lines
//     are GPIO controlled by the BSP, not the SPI peripheral's NSS).
//   * 8-bit and 16-bit data sizes (DSIZE = 7 or 15).
//   * Modes 0..3 (CPOL/CPHA combinations) covered.
//   * Polled full-duplex transfer using TXP / RXP packet flags +
//     EOT (end-of-transfer) for the boundary.  No DMA in this cut —
//     R2.4-Backends-ext can layer DMA later for high-throughput IMU
//     FIFO drains.
//   * Bit ordering: MSB-first (LSBFRST = 0) — matches every IMU JIHAD
//     supports.  Configurable in a future cut if needed.
//
// Provenance
//   * STM32H7 RM0433 §51 (SPI/I²S register map): CR1/CR2/CFG1/CFG2,
//     SR (TXP, RXP, EOT, TXC), IFCR (clear flags), TXDR, RXDR.  The
//     H7 SPI block is the v2 architecture (very different from
//     F4/F7's CR1.SPE-driven block); the H7 block uses CR1.SPE +
//     CR1.CSTART to begin a transfer + CR2.TSIZE to set the byte
//     count up-front.
//   * PX4 NuttX `arch/arm/src/stm32h7/stm32_spi.c` — verified the
//     CR1.SPE / CR2.TSIZE / CR1.CSTART start sequence + the trick
//     of writing TXDR before CSTART so the first byte clocks out
//     immediately.
//
// Pattern: identical LOGIC + DRIVER split as iwdg / pwm_dshot /
// fdcan_driver / i2c_driver — injectable RegWriter/RegReader for
// host tests, default `*reinterpret_cast<volatile uint32_t*>` only
// under `JIHAD_HAL_STM32 + __ARM_ARCH`.

#pragma once

#include "hal/i_spi.hpp"

#include <cstddef>
#include <cstdint>

namespace jihad::platform::stm32::spi {

// ──────────────────────────────────────────────────────────────────────
// Peripheral base addresses (STM32H7, RM0433 §1.4.2 memory map).
// Pixhawk 6X uses SPI1 (IMU bus 1), SPI2 (IMU bus 2), SPI4 (FRAM/SD),
// SPI5 (external connector), SPI6 (sensor expansion).
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kSpi1BaseH7 = 0x40013000u;
constexpr uint32_t kSpi2BaseH7 = 0x40003800u;
constexpr uint32_t kSpi3BaseH7 = 0x40003C00u;
constexpr uint32_t kSpi4BaseH7 = 0x40013400u;
constexpr uint32_t kSpi5BaseH7 = 0x40015000u;
constexpr uint32_t kSpi6BaseH7 = 0x58001400u;

// ──────────────────────────────────────────────────────────────────────
// Register offsets (RM0433 §51.4 — H7 SPI v2 block).
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kRegCr1   = 0x00u;
constexpr uint32_t kRegCr2   = 0x04u;
constexpr uint32_t kRegCfg1  = 0x08u;
constexpr uint32_t kRegCfg2  = 0x0Cu;
constexpr uint32_t kRegIer   = 0x10u;
constexpr uint32_t kRegSr    = 0x14u;
constexpr uint32_t kRegIfcr  = 0x18u;
constexpr uint32_t kRegTxdr  = 0x20u;
constexpr uint32_t kRegRxdr  = 0x30u;

// CR1 bits (RM0433 §51.4.1).
constexpr uint32_t kCr1Spe    = (1u << 0);    // SPI enable
constexpr uint32_t kCr1Cstart = (1u << 9);    // Master transfer start
constexpr uint32_t kCr1Csusp  = (1u << 10);   // Master suspend
constexpr uint32_t kCr1Ssi    = (1u << 12);   // Internal SS level (used with SSM=1)

// CR2 (RM0433 §51.4.2): TSIZE [15:0] = number of data frames.
constexpr unsigned kCr2TsizeShift = 0;
constexpr uint32_t kCr2TsizeMask  = 0xFFFFu;

// CFG1 fields (RM0433 §51.4.3).
constexpr unsigned kCfg1DsizeShift = 0;       // DSIZE [4:0]: data size − 1
constexpr uint32_t kCfg1DsizeMask  = 0x1Fu;
constexpr unsigned kCfg1MbrShift   = 28;      // MBR [30:28]: master baud divisor 2^(MBR+1)
constexpr uint32_t kCfg1MbrMask    = 0x7u << kCfg1MbrShift;

// CFG2 (RM0433 §51.4.4): MASTER (22), CPHA (24), CPOL (25), SSM (26),
// SSOE (29).
constexpr uint32_t kCfg2Master   = (1u << 22);
constexpr uint32_t kCfg2Cpha     = (1u << 24);
constexpr uint32_t kCfg2Cpol     = (1u << 25);
constexpr uint32_t kCfg2Ssm      = (1u << 26);
constexpr uint32_t kCfg2Ssoe     = (1u << 29);
constexpr uint32_t kCfg2Ssom     = (1u << 30);  // NSS pulse between data frames
constexpr uint32_t kCfg2Afcntr   = (1u << 31);  // Alternate-function GPIO control

// SR bits (RM0433 §51.4.5).
constexpr uint32_t kSrTxp        = (1u << 1);
constexpr uint32_t kSrRxp        = (1u << 0);
constexpr uint32_t kSrEot        = (1u << 3);
constexpr uint32_t kSrTxc        = (1u << 12);
constexpr uint32_t kSrModf       = (1u << 9);
constexpr uint32_t kSrOvr        = (1u << 6);
constexpr uint32_t kSrUdr        = (1u << 5);

// IFCR write-1-to-clear bits.
constexpr uint32_t kIfcrEotc     = (1u << 3);
constexpr uint32_t kIfcrTxtfc    = (1u << 4);
constexpr uint32_t kIfcrModfc    = (1u << 9);
constexpr uint32_t kIfcrOvrc     = (1u << 6);
constexpr uint32_t kIfcrUdrc     = (1u << 5);

// MBR encoding: divisor = 2^(MBR + 1), where MBR ∈ [0, 7].
//   MBR=0 → ÷2,    MBR=1 → ÷4,   MBR=2 → ÷8,   MBR=3 → ÷16,
//   MBR=4 → ÷32,   MBR=5 → ÷64,  MBR=6 → ÷128, MBR=7 → ÷256.
constexpr unsigned kMbrMin = 0;
constexpr unsigned kMbrMax = 7;

// Bound on poll loops — same convention as i2c_driver.
constexpr unsigned kPollIterationLimit = 100'000u;

// Maximum bytes per `transfer()` call.  IMU FIFO drains stay under 1
// kB; raising the cap requires DMA (R2.4-Backends-ext).
constexpr std::size_t kMaxTransferBytes = 1024u;

// ──────────────────────────────────────────────────────────────────────
// LOGIC — baud-rate divisor selection
// ──────────────────────────────────────────────────────────────────────

struct BaudResult {
    uint8_t  mbr {0};
    uint32_t actual_hz {0};
    uint32_t divisor {2};
};

// Pick the smallest divisor (smallest MBR) such that the realised SCK
// rate ≤ `target_hz`.  Returns false on degenerate input (zero clock /
// zero target).  Aerospace convention: undershoot is safe (the slave
// always tolerates a slower clock); overshoot can violate timing
// budgets, hence the inequality direction.
bool compute_baudrate(uint32_t kernel_clk_hz, uint32_t target_hz,
                      BaudResult* out) noexcept;

// ──────────────────────────────────────────────────────────────────────
// Software-NSS callback — the SPI driver doesn't own a GPIO instance
// directly (that would create a circular dependency between SPI and
// GPIO backends).  The BSP hands in a tiny callback that toggles the
// device's CS line; the host test injects a recorder.
// ──────────────────────────────────────────────────────────────────────
using CsToggler = void (*)(bool asserted, void* user);

// ──────────────────────────────────────────────────────────────────────
// MMIO accessors
// ──────────────────────────────────────────────────────────────────────
using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);
// TXDR/RXDR access width is part of the STM32H7 SPI protocol.  A 32-bit
// store while DSIZE=8 queues four frames, not one.  Keep frame-data access
// separate from ordinary 32-bit control-register MMIO so production and
// host tests can both prove the selected width.
using FrameWriter = void (*)(uint32_t addr, uint32_t value,
                             uint8_t width_bits, void* user);
using FrameReader = uint32_t (*)(uint32_t addr, uint8_t width_bits,
                                 void* user);

struct DriverConfig {
    uint32_t  peripheral_base {kSpi1BaseH7};
    uint32_t  kernel_clk_hz   {100'000'000u};
    // Mandatory for software-NSS operation. assert_cs()/release_cs() fail
    // with NOT_SUPPORTED when it is absent; silently clocking a device
    // without selecting it is never a valid hardware path.
    CsToggler cs_toggle       {nullptr};
    void*     cs_user         {nullptr};
};

struct Counters {
    uint32_t opens          {0};
    uint32_t closes         {0};
    uint32_t transfers      {0};
    uint32_t cs_asserts     {0};
    uint32_t cs_releases    {0};
    uint32_t overruns       {0};
    uint32_t underruns      {0};
    uint32_t mode_faults    {0};
    uint32_t timeouts       {0};
    uint32_t recoveries     {0};
    uint32_t rearm_failures {0};
};

class StmSpiDriver final : public jihad::hal::ISpi {
public:
    StmSpiDriver(const DriverConfig& cfg,
                 RegWriter writer = nullptr,
                 RegReader reader = nullptr,
                 void*     user   = nullptr,
                 FrameWriter frame_writer = nullptr,
                 FrameReader frame_reader = nullptr) noexcept;

    ~StmSpiDriver() override = default;

    // ── ISpi contract ─────────────────────────────────────────────
    jihad::hal::HalStatus open(const char* device, jihad::hal::SpiMode mode,
                               uint32_t hz, uint8_t bits_per_word) override;
    jihad::hal::HalStatus close() override;
    jihad::hal::HalStatus transfer(const uint8_t* tx, uint8_t* rx,
                                   std::size_t len) override;
    jihad::hal::HalStatus assert_cs() override;
    jihad::hal::HalStatus release_cs() override;
    bool        is_open() const override { return opened_; }
    const char* name() const override    { return "stm32h7-spi"; }

    // ── Telemetry / test helpers ──────────────────────────────────
    const Counters&     counters()       const noexcept { return counters_; }
    BaudResult          baud()           const noexcept { return baud_; }
    uint8_t             bits_per_word()  const noexcept { return bpw_; }
    jihad::hal::SpiMode mode()           const noexcept { return mode_; }

private:
    void     write_reg(uint32_t offset, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t offset) noexcept;
    void     write_frame(uint32_t value) noexcept;
    uint32_t read_frame() noexcept;

    jihad::hal::HalStatus wait_flag(uint32_t flag_mask) noexcept;
    jihad::hal::HalStatus arm_transfer(uint32_t frame_count) noexcept;
    void                  recover_transfer() noexcept;
    void                  clear_flags() noexcept;

    DriverConfig         cfg_;
    RegWriter            writer_;
    RegReader            reader_;
    FrameWriter          frame_writer_;
    FrameReader          frame_reader_;
    void*                user_;
    bool                 opened_ {false};
    BaudResult           baud_{};
    uint8_t              bpw_ {8};
    jihad::hal::SpiMode  mode_ {jihad::hal::SpiMode::MODE_0};
    Counters             counters_{};
};

}  // namespace jihad::platform::stm32::spi
