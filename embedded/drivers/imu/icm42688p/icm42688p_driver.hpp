// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/icm42688p/icm42688p_driver.hpp
// @req SR-DRV-001, SR-DRV-002, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD ICM-42688-P IMU driver — adapted from PX4 vendored fork.
//
// Status:    R2.3.1 (DAL B). First vendored-fork driver in JIHAD.
// Sensor:    InvenSense ICM-42688-P (6-axis, gyro + accel + temp).
// Bus:       SPI Mode 3, ≤ 24 MHz, MSB-first (DIR_READ = 0x80 mask).
// Sample:    Direct register polling at caller's cadence (1 kHz default).
//
// Architectural choice for R2.3.1:
//   The PX4 reference implementation uses a hardware FIFO read (8 kHz
//   ODR + DRDY interrupt + DMA into a FIFO::DATA[] buffer + decimation).
//   JIHAD's R2.3.1 starts with the simpler **register-polling** path
//   (read ACCEL_DATA + GYRO_DATA + TEMP_DATA on every read() call).
//   This matches the existing `i_imu` HAL contract (pull-on-read) and
//   leaves the FIFO + DRDY upgrade to a follow-up session (R2.3.1-ext)
//   once the J-R2.6 RT scheduler decision lands and the DRDY interrupt
//   wiring becomes a meaningful optimisation.  Both paths share the
//   same Reset()/Configure() bring-up, so the upgrade is non-breaking.
//
// PX4 reference (vendored fork base):
//   /home/yoga/PX4-Autopilot/src/drivers/imu/invensense/icm42688p/
//     ICM42688P.{hpp,cpp}              ← state machine + FIFO logic
//     InvenSense_ICM42688P_registers.hpp  ← copied verbatim to registers.hpp
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * uORB::PublicationMulti<sensor_accel,sensor_gyro> → ImuSample emitted via read()
//   * matrix::Vector3f → std::array<double,3> (ImuSample wire format) +
//                         Eigen::Vector3d at boundary (downstream EKF15)
//   * device::SPI base + I2CSPIDriver template → composition with i_spi HAL
//   * ScheduledWorkItem → JIHAD caller drives the read cadence (R2.6 scheduler)
//   * Param<> → JIHAD MDB lookups (post-R3.15.7-ext; R2.3.1 hard-codes ranges)
//   * perf_counter_t → struct Counters (POD, no PX4 perf system needed)
//   * PX4_DEBUG/INFO/ERR → optional jihad::log:: callbacks (set externally)
//   * No FIFO transfer — register polling instead (see "Architectural choice").
//   * No DRDY interrupt — caller drives read() at its own cadence.
//   * No module.cpp orchestration — the algorithm registry handles lifecycle.
//
// Provenance row: docs/system/PROVENANCE.md §4.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "../../../hal/i_imu.hpp"
#include "../../../hal/i_spi.hpp"
#include "../../../hal/hal_types.hpp"
#include "registers.hpp"

#include <cstdint>

namespace jihad::drivers::icm42688p {

// ─────────────────────────────────────────────────────────────────────
// Sensor sensitivity constants — taken from the InvenSense datasheet
// (DS-000347 §3.1).  ICM-42688-P defaults to ±2000 dps and ±16 g full
// scale; the LSB→engineering-unit conversions below match Configure().
// ─────────────────────────────────────────────────────────────────────
inline constexpr double GYRO_RANGE_DPS    = 2000.0;             // ±2000 dps
inline constexpr double ACCEL_RANGE_G     = 16.0;               // ±16 g
inline constexpr double GYRO_LSB_TO_DPS   = GYRO_RANGE_DPS  / 32768.0;
inline constexpr double ACCEL_LSB_TO_G    = ACCEL_RANGE_G   / 32768.0;
inline constexpr double DPS_TO_RAD        = 0.017453292519943295;  // π/180
inline constexpr double G_TO_M_S2         = 9.80665;

// Device timing
inline constexpr uint32_t SOFT_RESET_DELAY_US  = 1000;          // 1 ms
inline constexpr uint32_t POWER_UP_DELAY_US    = 30'000;        // 30 ms gyro startup
inline constexpr uint32_t SPI_CLOCK_HZ_MAX     = 24'000'000;    // 24 MHz per datasheet
inline constexpr double   NOMINAL_RATE_HZ      = 1000.0;        // R2.3.1 register-polling default

// ─────────────────────────────────────────────────────────────────────
// Output Data Rate (ODR) — values from InvenSense DS-000347 Table 12
// (GYRO_ODR / ACCEL_ODR fields, GYRO_CONFIG0[3:0] / ACCEL_CONFIG0[3:0]).
// The 4-bit field is shared between gyro & accel; we expose a single
// enum so the driver writes both rates consistently.
//
// Note: Low-noise mode (the default we use) supports 12.5 Hz upward.
// Low-power mode is required for 6.25/3.125/1.5625 Hz; we don't expose
// those rates because JIHAD always runs the IMU in low-noise mode.
// ─────────────────────────────────────────────────────────────────────
enum class Odr : uint8_t {
    RATE_32_KHZ   = 0x01,    // 32 kHz (only useful with FIFO + DMA)
    RATE_16_KHZ   = 0x02,
    RATE_8_KHZ    = 0x03,
    RATE_4_KHZ    = 0x04,
    RATE_2_KHZ    = 0x05,
    RATE_1_KHZ    = 0x06,    // default — register-polling sweet spot
    RATE_200_HZ   = 0x07,
    RATE_100_HZ   = 0x08,
    RATE_50_HZ    = 0x09,
    RATE_25_HZ    = 0x0A,
    RATE_12_5_HZ  = 0x0B,
    RATE_500_HZ   = 0x0F,
};

// Convert an Odr enum into its register-bit pattern (low nibble of
// GYRO_CONFIG0 / ACCEL_CONFIG0).  Pure helper, exposed for tests.
inline constexpr uint8_t odr_to_bits(Odr r) noexcept {
    return static_cast<uint8_t>(r);
}

// Convert an Odr enum into its real Hz rate (matches DS-000347 Table 12).
// Used to populate `nominal_rate_hz()` so the value the caller observes
// matches the value the chip actually produces.
inline constexpr double odr_to_hz(Odr r) noexcept {
    switch (r) {
        case Odr::RATE_32_KHZ:  return 32'000.0;
        case Odr::RATE_16_KHZ:  return 16'000.0;
        case Odr::RATE_8_KHZ:   return  8'000.0;
        case Odr::RATE_4_KHZ:   return  4'000.0;
        case Odr::RATE_2_KHZ:   return  2'000.0;
        case Odr::RATE_1_KHZ:   return  1'000.0;
        case Odr::RATE_500_HZ:  return    500.0;
        case Odr::RATE_200_HZ:  return    200.0;
        case Odr::RATE_100_HZ:  return    100.0;
        case Odr::RATE_50_HZ:   return     50.0;
        case Odr::RATE_25_HZ:   return     25.0;
        case Odr::RATE_12_5_HZ: return     12.5;
    }
    return NOMINAL_RATE_HZ;  // unreachable
}

// ─────────────────────────────────────────────────────────────────────
// Operational counters.  Plain POD (no PX4 perf_counter dependency).
// Caller may copy them out for telemetry; they are reset by init().
// ─────────────────────────────────────────────────────────────────────
struct Icm42688pCounters {
    uint32_t reads_ok       {0};
    uint32_t reads_failed   {0};
    uint32_t bad_whoami     {0};
    uint32_t reset_attempts {0};
    uint32_t configure_failures {0};
};

// ─────────────────────────────────────────────────────────────────────
// Variant flag.  ICM-42688-P (older silicon, WHOAMI=0x47) and
// ICM-42686-P (the "686" variant, WHOAMI=0x44) share the register
// map; the only difference visible at the driver layer is WHOAMI.
// Pixhawk 6X stocks the 0x47 variant; the BMI088 + ICM-45686 mix
// covers the redundant slots.  We expose the variant as a config
// flag so a future board (e.g., Pixhawk 6X V6X-RC11) can wire a
// 0x44-variant chip to the same driver.
// ─────────────────────────────────────────────────────────────────────
struct Icm42688pConfig {
    jihad::hal::ISpi* spi {nullptr};   // caller-owned bus
    bool is_icm686       {false};       // true → expect WHOAMI=0x44
    Odr  odr             {Odr::RATE_1_KHZ};   // 1 kHz default (matches NOMINAL_RATE_HZ)
};

// ─────────────────────────────────────────────────────────────────────
// Icm42688pDriver — concrete IIMU implementation backed by SPI HAL.
//
// Lifetime contract:
//   * Caller owns the ISpi instance and keeps it alive for the
//     lifetime of this driver.
//   * init() opens the bus + Resets + Configures.  Repeat calls are
//     idempotent.
//   * read() is non-blocking; it issues a single SPI burst transfer
//     to read the 14-byte sample register window (TEMP + ACCEL + GYRO).
// ─────────────────────────────────────────────────────────────────────
class Icm42688pDriver : public jihad::hal::IIMU {
public:
    explicit Icm42688pDriver(const Icm42688pConfig& cfg) noexcept;
    ~Icm42688pDriver() override = default;

    // IIMU contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::ImuSample read() override;
    // Effective sample rate the chip is actually producing — derived from
    // the configured Odr enum, not a meta value.  This was a silent bug in
    // R2.3.1 (cfg.sample_rate_hz had no effect on register writes); fixed
    // in R2.3.1-fix (2026-05-10) to read from the active Odr.
    double      nominal_rate_hz() const override { return odr_to_hz(cfg_.odr); }
    const char* name() const override;

    // Non-IIMU helpers (test + telemetry).
    const Icm42688pCounters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }

    // Register-level access for Configure() and unit tests.  Public so
    // bench tests can verify the bring-up sequence; not part of the
    // IIMU contract.
    uint8_t register_read(InvenSense_ICM42688P::Register::BANK_0 reg) noexcept;
    void    register_write(InvenSense_ICM42688P::Register::BANK_0 reg,
                           uint8_t value) noexcept;

    // Check that WHO_AM_I returns the expected ID.  Public for tests.
    bool probe() noexcept;

    // Reset + Configure.  Public for tests; called by init() on hardware.
    bool reset() noexcept;
    bool configure() noexcept;

private:
    Icm42688pConfig          cfg_;
    bool                     initialised_  {false};
    uint32_t                 sample_count_ {0};
    Icm42688pCounters        counters_     {};

    // Helper: select register bank N (0..2) before accessing bank-N regs.
    void select_bank_(uint8_t bank) noexcept;

    // Helper: convert two raw bytes (big-endian on the wire) to int16.
    static int16_t be16_(uint8_t hi, uint8_t lo) noexcept {
        return static_cast<int16_t>((static_cast<uint16_t>(hi) << 8) | lo);
    }
};

}  // namespace jihad::drivers::icm42688p
