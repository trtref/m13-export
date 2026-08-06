// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/bmi270/bmi270_driver.hpp
// @req SR-DRV-001, SR-DRV-002, SR-HAL-001, SR-DRV-IMU-BMI270-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD BMI270 single-chip 6-axis IMU driver — adapted from the PX4
// vendored fork. Primary IMU on micoair-h743 board (SPI2, CS=PA15).
// Reused on any future MicoAir or community-PX4 board that ships
// BMI270 instead of the InvenSense ICM family.
//
// Status:    R2.3.X-bmi270 (DAL B). Vendored fork from PX4-Autopilot
//            src/drivers/imu/bosch/bmi270/. First Bosch single-chip
//            IMU in JIHAD's lineup (BMI088 is dual-chip).
// Sensor:    Bosch BMI270 — 6-axis IMU (3-axis accel + 3-axis gyro)
//            in a single die. WHO_AM_I = 0x24. Datasheet AP-22001
//            rev. 1.7.
// Bus:       SPI Mode 0/3, ≤ 10 MHz, MSB-first (DIR_READ = 0x80 mask).
//            Single ISpi instance — unlike BMI088 which needed two.
// Sample:    Direct register polling at caller's cadence (1 kHz
//            default). 12-byte burst from ACC_X_LSB returns
//            6 bytes accel + 6 bytes gyro (interleaved in the device).
//            Temperature is a separate 2-byte read at TEMP_LSB.
//
// Architectural choice for R2.3.X-bmi270:
//   PX4's `BMI270.cpp` runs an async state machine driven by
//   `ScheduledWorkItem`; JIHAD merges it into a synchronous `init()`
//   that walks soft-reset → enable SPI → disable adv_pwr_save →
//   load config blob → wait init_ok → enable accel + gyro + temp →
//   set ranges and ODRs → enable INT1 + map drdy.
//
// Caller-injected config blob:
//   PX4 ships the ~8 KB initialization blob inline as
//   `maximum_fifo_config_file[]`. JIHAD treats the blob as caller-
//   owned (Bmi270Config::config_blob + config_blob_size) so the LOGIC
//   layer is testable on hosts without shipping the binary in the
//   JIHAD tree. Production firmware passes the verbatim PX4 blob;
//   tests pass a 16-byte fixture.
//
// PX4 reference (vendored fork base):
//   src/drivers/imu/bosch/bmi270/
//     BMI270.{hpp,cpp}                      ← main driver
//     Bosch_BMI270_registers.hpp            ← vendored
//
// Adaptation summary:
//   * `device::SPI` base class → composition with `ISpi` HAL instance.
//   * `ScheduledWorkItem` async state machine → synchronous `init()`.
//   * `PX4Accelerometer` + `PX4Gyroscope` → one `ImuSample` returned
//     by `read()`.
//   * `Param<>` → JIHAD MDB lookups (R3.15.7+); R2.3.X-bmi270
//     hard-codes PX4 defaults (acc_range_8g, gyr_range_2000_dps,
//     1.6 kHz odr).
//   * `perf_counter_t` → POD `Bmi270Counters`.
//   * **Soft-reset preserved verbatim**: write 0xB6 to CMD (0x7E),
//     wait 50 ms.
//   * **Adv_pwr_save off during config**: write PWR_CONF ← 0x00.
//   * **Config-blob window**: INIT_CTRL = 0x00 (open window),
//     stream blob through INIT_DATA via burst write, INIT_CTRL = 0x01
//     (close window), poll INTERNAL_STATUS.init_ok bit ≤ 200 ms.
//   * **Range/ODR cookbook**: ACC_RANGE ← acc_range_8g, ACC_CONF ←
//     acc_bwp_Normal | acc_odr_1600; GYR_RANGE ← gyr_range_2000_dps,
//     GYR_CONF ← gyr_odr_1k6 | gyr_flt_mode_normal | gyr_noise_hp |
//     gyr_flt_hp.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.X-bmi270 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_imu.hpp"
#include "../../../hal/i_spi.hpp"

#include <cstdint>
#include <cstddef>

namespace jihad::drivers::bmi270 {

// Datasheet sensitivity — derived from the PX4 `set_scale` formulas.
// Accel:  scale = G_SI · (2^(ACC_RANGE+1) · 1.5) / 32768 m/s² per LSB.
//         For acc_range_8g (= 2): scale = G · 8 / 32768.
//         (PX4 BMI270 default is 8g, vs BMI088's 24g.)
// Gyro:   scale = (range_dps / 32768) · π/180 rad/s per LSB.
//         For gyr_range_2000_dps: scale = 2000 / 32768 dps/LSB.
// Temp:   T_C = (raw / 512) · 1 + 23   (datasheet §"Temperature").
//         Sensitivity is 1/512 °C/LSB.
inline constexpr double kGToMs2     = 9.80665;
inline constexpr double kDpsToRad   = 0.017453292519943295;
inline constexpr double kAccelRange8G_GPerLsb     = 8.0 / 32768.0;
inline constexpr double kGyroRange2000Dps_DpsPerLsb = 2000.0 / 32768.0;
inline constexpr double kTempSensitivity = 1.0 / 512.0;
inline constexpr double kTempOffsetC     = 23.0;

// Device timing — datasheet §"Power modes" + datasheet §"Self test".
inline constexpr uint32_t kSoftResetDelayUs    = 50'000;    // 50 ms after CMD=0xB6
inline constexpr uint32_t kSpiEnableDelayUs    =    500;    // 500 µs dummy read for SPI mode latch
inline constexpr uint32_t kPwrConfDelayUs      =    500;    // 500 µs after PWR_CONF
inline constexpr uint32_t kInitDoneTimeoutUs   = 200'000;   // 200 ms upper bound for init_ok
inline constexpr uint32_t kInitPollIntervalUs  =   1'000;   // 1 ms poll period
inline constexpr double   kNominalRateHz       = 1'000.0;

// ─────────────────────────────────────────────────────────────────────
// DelayUsCallback — same convention as the other IMU drivers.
// ─────────────────────────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds);
void delay_us_noop(uint32_t microseconds) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Operational counters — POD, telemetry-friendly. init() resets.
// ─────────────────────────────────────────────────────────────────────
struct Bmi270Counters {
    uint32_t reads_ok            {0};
    uint32_t reads_failed        {0};
    uint32_t bad_chip_id         {0};
    uint32_t reset_attempts      {0};
    uint32_t configure_failures  {0};
    uint32_t config_blob_loads   {0};
    uint32_t init_timeout        {0};   // bumped if INTERNAL_STATUS.init_ok never set
    uint32_t blob_write_chunks   {0};
};

// ─────────────────────────────────────────────────────────────────────
// Configuration. The caller wires one ISpi instance + the config blob
// at HalFactory time. Tests inject a FakeBmi270 bus + 16-byte fixture
// blob.
// ─────────────────────────────────────────────────────────────────────
struct Bmi270Config {
    jihad::hal::ISpi* spi {nullptr};

    // Caller-owned config blob — verbatim PX4 `maximum_fifo_config_file`
    // bytes. JIHAD does not ship the blob in tree; production firmware
    // links against a translation unit that exposes the PX4 array via
    // `extern const uint8_t kBmi270ConfigBlob[]`.
    const uint8_t* config_blob       {nullptr};
    std::size_t    config_blob_size  {0};

    DelayUsCallback delay_us         {&delay_us_noop};

    // Chunk size used when streaming the blob through INIT_DATA. PX4
    // uses 32-byte chunks. JIHAD exposes it for tests that want to
    // verify chunked-write behaviour with a 16-byte fixture blob.
    std::size_t    blob_chunk_size   {32};

    // Optional override: skip blob load if the device is already
    // initialised (INTERNAL_STATUS.init_ok already set). Useful for
    // warm-boot scenarios where the device retained its blob across
    // a CPU reset (datasheet allows this on STM32H7 silicon since the
    // sensor never lost power).
    bool           skip_blob_if_already_initialised {false};
};

// ─────────────────────────────────────────────────────────────────────
// Bmi270Driver — concrete IIMU implementation.
//
// Lifetime contract:
//   * Caller owns the ISpi instance and the config blob; both stay
//     alive for the lifetime of this driver.
//   * `init()` walks soft-reset → SPI mode latch → disable adv_pwr_save
//     → load blob → wait init_ok → enable acc/gyr/temp → set range/odr.
//     Returns DEVICE_ABSENT if probe fails; BUS_ERROR if any verify
//     fails; TIMEOUT if init_ok never sets.
//   * `read()` issues a 12-byte burst from ACC_X_LSB plus a 2-byte
//     temperature read at TEMP_LSB. Counters bumped on bus errors.
// ─────────────────────────────────────────────────────────────────────
class Bmi270Driver : public jihad::hal::IIMU {
public:
    explicit Bmi270Driver(const Bmi270Config& cfg) noexcept;
    ~Bmi270Driver() override = default;

    // IIMU contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::ImuSample read() override;
    double                nominal_rate_hz() const override { return kNominalRateHz; }
    const char*           name() const override;

    // Telemetry helpers.
    const Bmi270Counters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }

    // Register-level access — public for tests.
    uint8_t register_read(Register reg) noexcept;
    void    register_write(Register reg, uint8_t value) noexcept;

    // High-level steps — public for tests so each can be exercised
    // independently.
    bool probe() noexcept;
    bool soft_reset() noexcept;
    bool enable_spi_mode() noexcept;
    bool load_config_blob() noexcept;
    bool wait_for_init_ok() noexcept;
    bool configure_pwr_and_ranges() noexcept;
    bool configure_interrupts() noexcept;

    // Pure helpers — datasheet little-endian convention. Public for
    // tests + bench tools.
    static int16_t combine_le(uint8_t lsb, uint8_t msb) noexcept {
        return static_cast<int16_t>((static_cast<uint16_t>(msb) << 8) |
                                    static_cast<uint16_t>(lsb));
    }
    static double accel_raw_to_ms2(int16_t raw) noexcept {
        return static_cast<double>(raw) * kAccelRange8G_GPerLsb * kGToMs2;
    }
    static double gyro_raw_to_rad_s(int16_t raw) noexcept {
        return static_cast<double>(raw) * kGyroRange2000Dps_DpsPerLsb * kDpsToRad;
    }
    static double temp_raw_to_c(int16_t raw) noexcept {
        return static_cast<double>(raw) * kTempSensitivity + kTempOffsetC;
    }

private:
    Bmi270Config    cfg_;
    bool            initialised_ {false};
    uint32_t        sample_count_{0};
    Bmi270Counters  counters_    {};

    // Burst read of `n_data_bytes` starting from `start_reg` into `dst`.
    // Counters bumped on failure.
    jihad::hal::HalStatus burst_read_(Register start,
                                       uint8_t* dst,
                                       std::size_t n_data_bytes) noexcept;
};

}  // namespace jihad::drivers::bmi270
