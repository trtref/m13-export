// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/bmp388/bmp388_driver.hpp
// @req SR-DRV-004, SR-DRV-007, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD BMP388 barometric pressure driver — adapted from the PX4
// vendored fork. Sprint 2 closer (3/3) — first **dual-bus** driver
// in JIHAD's R2.3 lineup; opens the BSP `bus selector` pattern that
// every later dual-transport sensor reuses.
//
// Status:    R2.3.5 (DAL B). Closes Sprint 2 after R2.3.2 ICM-45686
//            + R2.3.3 BMI088 (3/3). Completes the **baro pair**
//            (ICP-201xx + BMP388 = baro voting actionable).
// Sensor:    Bosch BMP388 (and pin-compatible BMP390). 24-bit
//            pressure + 24-bit temperature with on-die calibration
//            and IIR filter. Pixhawk 6X FMU stocks BMP388 as the
//            secondary baro alongside ICP-201xx (primary).
// Bus:       **I²C 400 kHz** (default Pixhawk 6X routing, address
//            0x76 or 0x77) **OR SPI Mode 0, ≤ 10 MHz**. The driver
//            consumes either via the `IBmp388Bus` abstract surface;
//            the BSP picks the concrete bus at HalFactory time.
// Sample:    Caller pulls via `read()`. Default cookbook: normal mode
//            + pressure 16× OSR + temp 2× OSR + IIR disabled →
//            ~44 ms conversion → caller can poll at 20 Hz max.
//            Lower rates (50/25 Hz ODR) configurable via `Bmp388Config`.
//
// Architectural choice for R2.3.5:
//   PX4 ships a single driver class with two interface implementations
//   (`BMP388_I2C` + `BMP388_SPI`) that inherit from `IBMP388`. JIHAD
//   keeps that split but composes with the HAL surface
//   (`hal::II2c`, `hal::ISpi`) instead of inheriting from PX4's
//   `device::I2C` / `device::SPI` bases — so the BSP can wire any
//   board-specific bus implementation.
//
//   PX4's `BMP388_SPI` is documented as "NOTE: untested!" and does
//   not skip the silicon-mandated 1-byte dummy after read commands
//   (datasheet §5.4.1). JIHAD's `Bmp388SpiBus` adds the documented
//   dummy-byte skip. HIL validation on a Pixhawk 6X bench with the
//   SPI-routed BMP388 is deferred to J-R2.3.11.
//
// PX4 reference (vendored fork base):
//   src/drivers/barometer/bmp388/
//     bmp388.{h,cpp}           ← top-level driver + compensation
//     bmp388_i2c.cpp           ← I²C interface
//     bmp388_spi.cpp           ← SPI interface (UNTESTED upstream)
//
// Adaptation summary:
//   * Two `device::I2C` / `device::SPI` base classes → composition
//     with `IBmp388Bus` HAL surface (factory-injected by BSP).
//   * `uORB::PublicationMulti<sensor_baro_s>` → `BaroSample` via
//     `IBaro::read()`.
//   * `ScheduledWorkItem` + 2-state async (measure → collect) machine
//     → synchronous `init()` that walks soft-reset → wait POR → read
//     calibration → verify CRC → set OSR + IIR + power-control. Each
//     `read()` is non-blocking and polls `SENS_STATUS.DRDY` before
//     returning a stale sample.
//   * `perf_counter_t` → POD `Bmp388Counters`.
//   * **Bosch BMP3 SensorAPI compensation polynomials preserved
//     verbatim** (int64-math `compensate_temperature` + `compensate_
//     pressure` — every coefficient and shift exactly matches the
//     Bosch reference at the cost of 64-bit arithmetic on the M7).
//   * **Calibration CRC check preserved**: 21 bytes from
//     `CALIB_DATA` + 1 byte CRC at `CALIB_CRC` (0x30). Driver rejects
//     init if CRC fails.
//   * **Default cookbook = PX4's**: temperature OSR 2×, pressure OSR
//     16×, IIR disabled, normal mode. Configurable via `Bmp388Config`.
//   * Bus-side concretes (`Bmp388I2cBus`, `Bmp388SpiBus`) live in
//     `bmp388_bus.hpp` + `bmp388_buses.cpp`.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.5 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "bmp388_bus.hpp"
#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_baro.hpp"

#include <cstdint>

namespace jihad::drivers::bmp388 {

// ─── DelayUsCallback (same convention as other R2.3 drivers) ────────
using DelayUsCallback = void (*)(uint32_t microseconds, void *user) noexcept;
void delay_us_noop(uint32_t microseconds, void *user) noexcept;

// ─── Operational counters ──────────────────────────────────────────
struct Bmp388Counters {
    uint32_t reads_ok           {0};
    uint32_t reads_failed       {0};
    uint32_t bad_chip_id        {0};
    uint32_t calib_crc_failures {0};
    uint32_t configure_failures {0};
    uint32_t reset_attempts     {0};
    uint32_t no_data_ready      {0};
};

// ─── Configuration ──────────────────────────────────────────────────
struct Bmp388Config {
    IBmp388Bus*     bus      {nullptr};   // caller-owned, factory-injected
    DelayUsCallback delay_us {&delay_us_noop};
    void*           delay_user {nullptr};

    // 50 Hz normal-mode cookbook. Bosch table 21 gives P×4/T×1 a
    // 13.3 ms maximum conversion time, safely below the 20 ms ODR period.
    // PX4's P×16/T×2 pair is valid only in its forced-mode 43.3 ms cadence.
    uint8_t osr_temp     {kOsrNone};
    uint8_t osr_pressure {kOsr4x};
    uint8_t odr          {kOdr50Hz};
    uint8_t iir_coeff    {kIirDisable};

    // When true, the driver requires the calibration CRC byte at 0x30
    // to match the computed Bosch-reference CRC over the 21-byte
    // CALIB_DATA block. Default = true; disable only for synthetic
    // test fixtures that cannot compute a matching CRC.
    bool require_calib_crc {true};

    // Whether to recognise the BMP390 variant (CHIP_ID = 0x60)
    // alongside the BMP388 default (0x50). PX4's probe accepts both.
    bool accept_bmp390 {true};
};

// ─── Pure helpers — exposed so tests can re-derive Bosch math ──────
//
// Bosch BMP3 SensorAPI calibration CRC (poly = 0x1D, init = 0xFF,
// reflected output). Defined in `compensate_data` reference and
// `Bmp388Driver::recompute_calibration_crc()` so tests can build
// matching fixtures.
uint8_t recompute_calibration_crc(const uint8_t* trim21,
                                  std::size_t len = kCalibrationBytes) noexcept;

// Two-stage Bosch BMP3 compensation. `t_lin` is stored back into
// the calib struct so `compensate_pressure` can read it (matches the
// reference exactly). Returns 1/100 °C and 1/100 Pa respectively.
int64_t  compensate_temperature(const UncompensatedSample& u,
                                 const CalibrationRaw& cal,
                                 int64_t& t_lin_out) noexcept;
uint64_t compensate_pressure(const UncompensatedSample& u,
                              const CalibrationRaw& cal,
                              int64_t t_lin) noexcept;

// ─── Driver class ───────────────────────────────────────────────────
class Bmp388Driver : public jihad::hal::IBaro {
public:
    explicit Bmp388Driver(const Bmp388Config& cfg) noexcept;
    ~Bmp388Driver() override = default;

    // IBaro contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::BaroSample read() override;
    double                 nominal_rate_hz() const override { return 50.0; }   // 50 Hz forced cookbook
    const char*            name() const override;

    // Telemetry helpers.
    const Bmp388Counters&  counters()    const noexcept { return counters_; }
    const CalibrationRaw&  calibration() const noexcept { return cal_; }
    bool                   is_initialised() const noexcept { return initialised_; }
    uint8_t                chip_id() const noexcept { return chip_id_; }

    // High-level steps — public for tests; init() composes them.
    jihad::hal::HalStatus soft_reset() noexcept;
    jihad::hal::HalStatus probe() noexcept;
    jihad::hal::HalStatus load_calibration() noexcept;
    jihad::hal::HalStatus configure() noexcept;

    // Single sample fetch (status check + 6-byte burst + compensation).
    // Returns the raw byte status; caller's read() wraps + emits.
    struct SampleResult {
        jihad::hal::HalStatus status        {jihad::hal::HalStatus::NOT_INITIALIZED};
        UncompensatedSample   raw           {};
        CompensatedSample     compensated   {};
    };
    SampleResult sample_once() noexcept;

private:
    Bmp388Config     cfg_;
    bool             initialised_ {false};
    uint8_t          chip_id_     {0};
    CalibrationRaw   cal_         {};
    Bmp388Counters   counters_    {};
    uint32_t         sample_count_ {0U};

    jihad::hal::HalStatus read_status_(uint8_t& status) noexcept;
};

}  // namespace jihad::drivers::bmp388
