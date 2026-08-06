// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/bmi088/bmi088_driver.hpp
// @req SR-DRV-001, SR-DRV-002, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD BMI088 dual-chip IMU driver — adapted from the PX4 vendored
// fork.
//
// Status:    R2.3.3 (DAL B). Sprint 2 closer — third Sprint-2 IMU
//            after R2.3.2 ICM-45686 (Pixhawk primary). Completes the
//            **3-vendor IMU triplet** (InvenSense ×2 + Bosch ×1) that
//            R2.3.9 triple-IMU voter consumes for majority voting.
// Sensor:    Bosch BMI088 — dual-chip 6-axis IMU. The **accelerometer**
//            die (WHO_AM_I = 0x1E) and **gyroscope** die (WHO_AM_I =
//            0x0F) are physically separate chips inside one package,
//            each with its own SPI CS line and disjoint register
//            address space. Optional pin-compatible BMI090L
//            (ACC_CHIP_ID = 0x1A) is recognised by the probe.
// Bus:       SPI Mode 3, ≤ 10 MHz, MSB-first (DIR_READ = 0x80 mask).
//            Two `ISpi` instances — one per chip — are configured by
//            the BSP at HalFactory time. The driver does not mux CS
//            lines internally; it routes each transaction to the
//            correct `ISpi` based on which chip is being addressed.
// Sample:    Direct register polling at caller's cadence (1 kHz
//            default). Accel reads a 6-byte burst from ACC_X_LSB
//            (0x12); gyro reads a 6-byte burst from RATE_X_LSB
//            (0x02). Each read also pulls the temperature from the
//            accelerometer chip (TEMP_MSB at 0x22, on-demand).
//
// Architectural choice for R2.3.3 (matches R2.3.1 + R2.3.2):
//   PX4 implements BMI088 with **two separate driver classes** that
//   inherit from a shared `BMI088` base and run two `ScheduledWorkItem`
//   loops. JIHAD merges them under one `Bmi088Driver` that owns two
//   `ISpi` instances. The bring-up sequences (probe → soft-reset →
//   wake → configure) are preserved verbatim per chip and the data
//   reads are issued sequentially in `read()`. The FIFO path is
//   skipped (PX4 R2.3.3-ext follow-up) — same trade-off as the
//   ICM-42688P / ICM-45686 paths.
//
// PX4 reference (vendored fork base):
//   src/drivers/imu/bosch/bmi088/
//     BMI088_Accelerometer.{hpp,cpp}            ← accel half
//     BMI088_Gyroscope.{hpp,cpp}                ← gyro half
//     Bosch_BMI088_Accelerometer_Registers.hpp  ← vendored
//     Bosch_BMI088_Gyroscope_Registers.hpp      ← vendored
//
// Adaptation summary:
//   * Two `device::SPI` base classes → composition with two `ISpi`
//     HAL instances. Caller owns both buses.
//   * Two `ScheduledWorkItem` async machines → synchronous `init()`
//     that walks the bring-up for both chips in sequence.
//   * `PX4Accelerometer::update()` + `PX4Gyroscope::update()` → one
//     `ImuSample` returned by `read()` (accel + gyro + temp combined).
//   * `Param<>` → JIHAD MDB lookups (R3.15.7+); R2.3.3 hard-codes
//     PX4 defaults (acc_range_24g, gyro_range_2000_dps, 1600 Hz accel
//     ODR, 532 Hz gyro BW).
//   * `perf_counter_t` → POD `Bmi088Counters` (per-chip subfields).
//   * **Accelerometer SPI dummy-byte quirk preserved verbatim**: every
//     accel read returns a 1-byte dummy before the actual data. The
//     read path skips the first response byte. Gyro chip does not
//     have this quirk.
//   * **Per-chip soft-reset preserved**: write 0xB6 to ACC_SOFTRESET
//     (accel) or GYRO_SOFTRESET (gyro). After accel soft-reset, the
//     SPI bus reverts to I²C-mode interpretation — PX4 mitigates by
//     reading ACC_CHIP_ID as a dummy SPI transaction to re-arm SPI.
//   * **Accelerometer wake**: write ACC_PWR_CONF ← 0x00 (active) then
//     ACC_PWR_CTRL ← 0x04 (accelerometer enabled). Wait 50 ms.
//   * **Range/ODR cookbook**: ACC_RANGE ← acc_range_24g; ACC_CONF ←
//     acc_bwp_Normal | acc_odr_1600; GYRO_RANGE ← gyro_range_2000_dps;
//     GYRO_BANDWIDTH ← gyro_bw_2000_532_Hz.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.3 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_imu.hpp"
#include "../../../hal/i_spi.hpp"

#include <cstdint>

namespace jihad::drivers::bmi088 {

// Datasheet sensitivity — derived from the PX4 `set_scale` formulas.
// Accel:  scale = G_SI · (2^(ACC_RANGE+1) · 1.5) / 32768 m/s² per LSB.
//         For acc_range_24g (= 3): scale = G · 24 / 32768.
// Gyro:   scale = (range_dps / 32768) · π/180 rad/s per LSB.
//         For gyro_range_2000_dps: scale = 2000 / 32768 dps/LSB.
// Temp:   T_C  = (raw / 8) · 0.125 + 23   (datasheet §"Temperature").
//               Equivalent to: raw / 64 + 23.
inline constexpr double kGToMs2     = 9.80665;
inline constexpr double kDpsToRad   = 0.017453292519943295;
inline constexpr double kAccelRange24G_GPerLsb = 24.0 / 32768.0;
inline constexpr double kGyroRange2000Dps_DpsPerLsb = 2000.0 / 32768.0;
inline constexpr double kTempSensitivity = 1.0 / 64.0;
inline constexpr double kTempOffsetC     = 23.0;

// Device timing — datasheet §"Power modes".
inline constexpr uint32_t kAccelSoftResetDelayUs = 50'000;   // 50 ms accel soft-reset
inline constexpr uint32_t kAccelWakeDelayUs      = 50'000;   // 50 ms suspend → active
inline constexpr uint32_t kGyroSoftResetDelayUs  = 30'000;   // 30 ms gyro soft-reset
inline constexpr double   kNominalRateHz         = 1'000.0;

// ─────────────────────────────────────────────────────────────────────
// DelayUsCallback — same convention as the other IMU drivers.
// ─────────────────────────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds);
void delay_us_noop(uint32_t microseconds) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Operational counters — POD, telemetry-friendly. init() resets.
// Per-chip sub-counters so the caller can isolate which die failed.
// ─────────────────────────────────────────────────────────────────────
struct Bmi088Counters {
    // Accelerometer chip.
    uint32_t accel_reads_ok           {0};
    uint32_t accel_reads_failed       {0};
    uint32_t accel_bad_chip_id        {0};
    uint32_t accel_reset_attempts     {0};
    uint32_t accel_configure_failures {0};

    // Gyroscope chip.
    uint32_t gyro_reads_ok            {0};
    uint32_t gyro_reads_failed        {0};
    uint32_t gyro_bad_chip_id         {0};
    uint32_t gyro_reset_attempts      {0};
    uint32_t gyro_configure_failures  {0};
};

// ─────────────────────────────────────────────────────────────────────
// Configuration. The caller wires two ISpi instances at HalFactory
// time — one per chip-select. Tests inject two FakeBmi088 buses.
// ─────────────────────────────────────────────────────────────────────
struct Bmi088Config {
    jihad::hal::ISpi* accel_spi {nullptr};   // ACC chip (WHOAMI 0x1E)
    jihad::hal::ISpi* gyro_spi  {nullptr};   // GYRO chip (WHOAMI 0x0F)
    DelayUsCallback   delay_us  {&delay_us_noop};

    // Whether to recognise the BMI090L variant (ACC_CHIP_ID = 0x1A)
    // alongside the BMI088 default (0x1E). PX4's probe accepts both;
    // JIHAD makes the policy explicit.
    bool              accept_bmi090l {true};
};

// ─────────────────────────────────────────────────────────────────────
// Bmi088Driver — concrete IIMU implementation backed by **two**
// SPI HAL instances.
//
// Lifetime contract:
//   * Caller owns both ISpi instances and keeps them alive for the
//     lifetime of this driver.
//   * `init()` walks (in this order): accel probe → accel soft-reset
//     → accel wake → accel configure → gyro probe → gyro soft-reset
//     → gyro configure. Returns DEVICE_ABSENT if either probe fails;
//     BUS_ERROR if either configure verification fails.
//   * `read()` issues two SPI bursts (accel 6 bytes + gyro 6 bytes)
//     plus a 2-byte accel temperature read, parses + converts, and
//     returns one ImuSample. The accel SPI quirk (1-byte dummy) is
//     handled transparently.
//   * `read()` with status != OK does NOT mark the driver dead;
//     per-chip counters are bumped and the caller decides on policy.
// ─────────────────────────────────────────────────────────────────────
class Bmi088Driver : public jihad::hal::IIMU {
public:
    explicit Bmi088Driver(const Bmi088Config& cfg) noexcept;
    ~Bmi088Driver() override = default;

    // IIMU contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::ImuSample read() override;
    double                nominal_rate_hz() const override { return kNominalRateHz; }
    const char*           name() const override;

    // Telemetry helpers.
    const Bmi088Counters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }

    // Register-level access — public for tests. The accel-side path
    // applies the silicon-mandated 1-byte SPI dummy skip; the gyro
    // path does not.
    uint8_t register_read_accel(accel::Register reg) noexcept;
    void    register_write_accel(accel::Register reg, uint8_t value) noexcept;
    uint8_t register_read_gyro(gyro::Register reg) noexcept;
    void    register_write_gyro(gyro::Register reg, uint8_t value) noexcept;

    // High-level steps — public for tests.
    bool probe_accel() noexcept;
    bool soft_reset_accel() noexcept;
    bool wake_accel() noexcept;
    bool configure_accel() noexcept;

    bool probe_gyro() noexcept;
    bool soft_reset_gyro() noexcept;
    bool configure_gyro() noexcept;

    // Pure helpers — datasheet little-endian convention. Public for
    // tests + bench tools.
    static int16_t combine_le(uint8_t lsb, uint8_t msb) noexcept {
        return static_cast<int16_t>((static_cast<uint16_t>(msb) << 8) |
                                    static_cast<uint16_t>(lsb));
    }
    static double accel_raw_to_ms2(int16_t raw) noexcept {
        return static_cast<double>(raw) * kAccelRange24G_GPerLsb * kGToMs2;
    }
    static double gyro_raw_to_rad_s(int16_t raw) noexcept {
        return static_cast<double>(raw) * kGyroRange2000Dps_DpsPerLsb * kDpsToRad;
    }
    static double temp_raw_to_c(int16_t raw) noexcept {
        // PX4 uses 11-bit signed temp: combine MSB << 3 | LSB >> 5.
        // The conversion factor 1/64 °C/LSB on the 11-bit value
        // matches datasheet §"Temperature data".
        return static_cast<double>(raw) * kTempSensitivity + kTempOffsetC;
    }

private:
    Bmi088Config    cfg_;
    bool            initialised_ {false};
    uint32_t        sample_count_{0};
    Bmi088Counters  counters_    {};

    // Buffer-sized helpers that hide the per-chip SPI quirk.
    jihad::hal::HalStatus accel_burst_read_(accel::Register start,
                                             uint8_t* dst,
                                             std::size_t n_data_bytes) noexcept;
    jihad::hal::HalStatus gyro_burst_read_(gyro::Register start,
                                            uint8_t* dst,
                                            std::size_t n_data_bytes) noexcept;
};

}  // namespace jihad::drivers::bmi088
