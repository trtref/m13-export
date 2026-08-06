// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/dps310/dps310_driver.hpp
// @req SR-DRV-004, SR-DRV-007, SR-HAL-001, SR-DRV-BARO-DPS310-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD DPS310 barometric pressure driver — adapted from the PX4
// vendored fork. Primary baro on micoair-h743 board (I²C addr 0x76).
//
// Status:    R2.3.X-dps310 (DAL B). Vendored fork from PX4-Autopilot
//            src/drivers/barometer/dps310/. First Infineon baro in
//            JIHAD's R2.3 lineup (Bosch BMP388 + InvenSense ICP-201xx
//            are the previous picks).
// Sensor:    Infineon DPS310 — 24-bit pressure + 24-bit temperature
//            with 9 on-die calibration coefficients (c0..c30) plus
//            the temperature-coefficient source flag. Production ID
//            = 0x10 packed in REV_AND_PROD_ID.
// Bus:       **I²C 400 kHz**, 7-bit slave addr 0x76 (SDO low; MicoAir
//            H743 default per `default.px4board -a 118`) or 0x77 (SDO
//            high). The driver consumes a `hal::II2c` instance and
//            sets the slave address via `set_slave()` at init.
//            (The PX4 fork also supports SPI but MicoAir H743 wires
//            the part on I²C2 internal bus.)
// Sample:    Continuous P+T measurement mode (MEAS_CTRL_CONT) at
//            32 Hz / 16x OSR. Caller polls `read()` whenever it wants
//            a fresh sample; the driver checks PRS_RDY/TMP_RDY and
//            returns the last cached value with status=OK if not yet
//            updated.
//
// Architectural choice for R2.3.X-dps310:
//   PX4 ships `DPS310` as a single class with `DPS310_I2C` /
//   `DPS310_SPI` interface adapters. JIHAD targets only the I²C path
//   on MicoAir H743; the SPI path is left as a follow-up vendoring
//   session if a future board needs it.
//
//   PX4's compensation polynomial is preserved verbatim (datasheet §8.11
//   "Compensation Scale Factors"):
//     Praw_sc = Praw / kP                             (kP = 253952 for 16x)
//     Traw_sc = Traw / kT                             (kT = 253952 for 16x)
//     Pcomp   = c00 + Praw_sc · (c10 + Praw_sc · (c20 + Praw_sc · c30))
//             + Traw_sc · c01
//             + Traw_sc · Praw_sc · (c11 + Praw_sc · c21)
//     Tcomp   = c0 · 0.5 + c1 · Traw_sc
//
// PX4 reference (vendored fork base):
//   src/drivers/barometer/dps310/
//     DPS310.{hpp,cpp}              ← driver core
//     Infineon_DPS310_Registers.hpp ← vendored
//     DPS310_I2C.cpp                ← I²C interface (this is what JIHAD
//                                     reproduces inline)
//
// Adaptation summary:
//   * `device::I2C` base class → composition with `hal::II2c` instance.
//   * `ScheduledWorkItem` async machine → synchronous `init()` walking
//     soft-reset → wait COEF_RDY + SENSOR_RDY → read 18-byte COEF block
//     → unpack with sign extension → configure PRS_CFG + TMP_CFG +
//     CFG_REG → set MEAS_CFG=MEAS_CTRL_CONT.
//   * `getTwosComplement(v, width)` PX4 helper → JIHAD `sign_extend()`
//     pure function (public for tests).
//   * `perf_counter_t` → POD `Dps310Counters`.
//   * **Compensation polynomial preserved verbatim** — every term and
//     order matches the datasheet §8.11 formula.
//   * **kP = kT = 253952** for 16x OSR (Standard precision). Higher OSR
//     would scale these; JIHAD's R2.3.X-dps310 hard-codes 16x.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.X-dps310 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_baro.hpp"
#include "../../../hal/i_i2c.hpp"

#include <cstdint>
#include <cstddef>

namespace jihad::drivers::dps310 {

// Device timing — datasheet §"Power modes" + §8.2 startup sequence.
inline constexpr uint32_t kSoftResetDelayUs    = 40'000;    // 40 ms after RESET write
inline constexpr uint32_t kCoefReadyTimeoutUs  = 100'000;   // 100 ms upper bound for COEF_RDY
inline constexpr uint32_t kCoefPollIntervalUs  =   2'000;   // 2 ms poll period
inline constexpr double   kNominalRateHz       = 32.0;      // configured ODR
inline constexpr double   kSeaLevelPressurePa  = 101'325.0;

// ─────────────────────────────────────────────────────────────────────
// DelayUsCallback — same convention as the IMU drivers.
// ─────────────────────────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds);
void delay_us_noop(uint32_t microseconds) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Operational counters — POD, telemetry-friendly. init() resets.
// ─────────────────────────────────────────────────────────────────────
struct Dps310Counters {
    uint32_t reads_ok            {0};
    uint32_t reads_failed        {0};
    uint32_t reads_not_ready     {0};     // PRS_RDY|TMP_RDY clear when polled
    uint32_t bad_chip_id         {0};
    uint32_t reset_attempts      {0};
    uint32_t coef_ready_timeout  {0};
    uint32_t configure_failures  {0};
};

// ─────────────────────────────────────────────────────────────────────
// Configuration. The caller wires one II2c instance + the chosen slave
// address at HalFactory time. Tests inject a FakeDps310 bus.
// ─────────────────────────────────────────────────────────────────────
struct Dps310Config {
    jihad::hal::II2c* i2c       {nullptr};
    uint8_t           slave_addr{kI2cAddr_SDO_LOW};  // MicoAir H743 default
    DelayUsCallback   delay_us  {&delay_us_noop};

    // Optional sea-level reference; the driver subtracts ISA-derived
    // altitude when this differs from the ISA constant. Default keeps
    // PX4 behaviour (caller computes altitude downstream).
    double            sea_level_pa {kSeaLevelPressurePa};
};

// ─────────────────────────────────────────────────────────────────────
// Dps310Driver — concrete IBaro implementation backed by an I²C bus.
//
// Lifetime contract:
//   * Caller owns the II2c instance and keeps it alive for the
//     lifetime of this driver.
//   * `init()` walks soft-reset → wait COEF_RDY/SENSOR_RDY → read +
//     unpack calibration → configure CFG/MEAS. Returns DEVICE_ABSENT
//     if the ID register is wrong; BUS_ERROR if any transaction
//     fails; TIMEOUT if COEF_RDY never sets.
//   * `read()` polls MEAS_CFG, reads 6 raw bytes (PSR_B2..TMP_B0),
//     converts to int32 with two's-complement sign extension, runs
//     the datasheet compensation polynomial, and returns a BaroSample
//     in Pa + °C. The `altitude_m` field is populated via the ISA
//     barometric formula.
// ─────────────────────────────────────────────────────────────────────
class Dps310Driver : public jihad::hal::IBaro {
public:
    explicit Dps310Driver(const Dps310Config& cfg) noexcept;
    ~Dps310Driver() override = default;

    // IBaro contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::BaroSample read() override;
    double                 nominal_rate_hz() const override { return kNominalRateHz; }
    const char*            name() const override;

    // Telemetry helpers.
    const Dps310Counters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }
    const CalibrationCoefficients& calibration() const noexcept { return calibration_; }

    // High-level steps — public for tests so each can be exercised
    // independently.
    bool probe() noexcept;
    bool soft_reset() noexcept;
    bool wait_for_coef_ready() noexcept;
    bool read_calibration() noexcept;
    bool configure_measurement() noexcept;

    // Pure helpers — public for tests + bench tools.

    // Sign-extend an unsigned value carrying `bits` meaningful bits
    // (signed two's-complement representation in the low `bits`).
    // Datasheet §8.11: c0/c1 are 12-bit, c00/c10 are 20-bit, c01..c30
    // are 16-bit. raw P/T are 24-bit.
    static int32_t sign_extend(int32_t value, uint8_t bits) noexcept {
        const int32_t mask = (1 << bits) - 1;
        value &= mask;
        const int32_t sign_bit = 1 << (bits - 1);
        if (value & sign_bit) {
            value -= (1 << bits);
        }
        return value;
    }

    // 24-bit packed P/T raw value from three big-endian bytes.
    static int32_t unpack_p_or_t_24(uint8_t b2, uint8_t b1, uint8_t b0) noexcept {
        const int32_t raw = (static_cast<int32_t>(b2) << 16) |
                            (static_cast<int32_t>(b1) << 8)  |
                             static_cast<int32_t>(b0);
        return sign_extend(raw, 24);
    }

    // Datasheet §8.11 compensation polynomial — verbatim from PX4 fork.
    static double compensate_pressure_pa(int32_t Praw, int32_t Traw,
                                          const CalibrationCoefficients& c) noexcept {
        const double Praw_sc = static_cast<double>(Praw) / kScaleFactor_16x;
        const double Traw_sc = static_cast<double>(Traw) / kScaleFactor_16x;
        const double Pcomp =
            c.c00 +
            Praw_sc * (c.c10 + Praw_sc * (c.c20 + Praw_sc * c.c30)) +
            Traw_sc * c.c01 +
            Traw_sc * Praw_sc * (c.c11 + Praw_sc * c.c21);
        return Pcomp;
    }

    // Datasheet §8.11 temperature compensation — verbatim.
    static double compensate_temperature_c(int32_t Traw,
                                            const CalibrationCoefficients& c) noexcept {
        const double Traw_sc = static_cast<double>(Traw) / kScaleFactor_16x;
        return c.c0 * 0.5 + c.c1 * Traw_sc;
    }

    // ISA-derived altitude (m AMSL) from pressure (Pa) — PX4 formula.
    static double altitude_isa_m(double pressure_pa, double sea_level_pa) noexcept;

    // Calibration unpacker — verbatim from PX4 fork. Public for tests.
    static CalibrationCoefficients unpack_calibration_coefficients(
        const uint8_t coef[18]) noexcept;

private:
    Dps310Config            cfg_;
    bool                    initialised_ {false};
    CalibrationCoefficients calibration_ {};
    jihad::hal::BaroSample  cached_sample_ {};
    Dps310Counters          counters_     {};
    uint32_t                sample_count_ {0U};
    jihad::hal::HalStatus   last_status_  {jihad::hal::HalStatus::OK};

    // Register-level helpers used by the high-level steps.
    uint8_t register_read_(Register reg) noexcept;
    void    register_write_(Register reg, uint8_t value) noexcept;
    jihad::hal::HalStatus burst_read_(Register start,
                                       uint8_t* dst,
                                       std::size_t n) noexcept;
};

}  // namespace jihad::drivers::dps310
