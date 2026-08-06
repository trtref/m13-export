// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/pitot/ms4525do/ms4525do_driver.hpp
// @req SR-HAL-001
// TODO(SRS): J-R2.4.x — add SR-DRV-AIRSPEED-001 once the pitot acceptance metric
//            (e.g., ΔP error ≤ 5 Pa @ 1 atm) is ratified.
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD MS4525DO differential-pressure (pitot) driver — adapted from
// the PX4 vendored fork.
//
// Status:    R2.3.8 (DAL C). Second I²C-side vendored driver (after
//            ICP-201xx); first driver to use the raw `write_raw` +
//            `read_raw` HAL methods (MS4525DO has no register
//            interface — pure command + data-fetch protocol).
// Sensor:    Measurement Specialties / TE Connectivity MS4525DO —
//            piezoresistive bridge differential-pressure sensor with
//            on-die 11-bit temperature.
// Bus:       I²C 100 kHz, 7-bit slave address 0x28 (most common
//            JIHAD pitot has type "DO-A001-DS5AI-D" → ±1 PSI A type).
// Sample:    Caller pulls via `read()`. Each pull issues:
//              1. write Read_MR command (1 byte = 0x00)
//              2. delay 2 ms (callback)
//              3. read 4 bytes (Data Fetch 4-byte = DF4)
//              4. read 4 bytes again (double-read for staleness check)
//
// PX4 reference (vendored fork base):
//   /home/yoga/m13/<px4-vendor>/PX4-Autopilot/src/drivers/
//                                   differential_pressure/ms4525do/
//     MS4525DO.{hpp,cpp}        ← state machine + protocol
//   No `registers.hpp` — the sensor has no register map.
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * 2-state async machine (MEASURE → READ with ScheduleDelayed) →
//     synchronous `read()` that walks the full command+fetch sequence
//     in one call (~5 ms wall-clock incl. 2 ms conversion delay).
//   * `device::I2C` + `I2CSPIDriver<>` base → composition with `i_i2c`
//     HAL using the new `write_raw` + `read_raw` methods.
//   * `uORB::PublicationMulti<differential_pressure>` → `PitotSample`
//     emitted via IPitot::read().
//   * `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`.
//   * `Param<SENS_DPRES_REV>` polarity inversion → JIHAD config flag
//     `reverse_pressure` (boolean, defaults to false).
//   * `perf_counter_t` → POD `Ms4525doCounters`.
//   * Probe sequence (10-attempt 2× DF3 read with Normal→Stale status
//     transition + data match) preserved **verbatim**.
//   * Datasheet conversion preserved verbatim:
//        T_C    = (200 × T_raw / 2047) − 50
//        ΔP_PSI = −((bridge − 0.1·16383) · 2 / (0.8·16383) − 1)
//        ΔP_Pa  = ΔP_PSI × 6894.757
//   * Indicated-airspeed left to the caller (EKF / airdata) — driver
//     returns only the raw differential pressure.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.8 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_i2c.hpp"
#include "../../../hal/i_pitot.hpp"

#include <cstdint>

namespace jihad::drivers::ms4525do {

// I²C protocol constants — vendored verbatim from the datasheet.
inline constexpr uint32_t kI2cTypicalHz      = 100'000;
inline constexpr uint8_t  kI2cAddressDefault = 0x28;
inline constexpr uint8_t  kCmdReadMr         = 0x00;   // Read_MR (Memory Read)
inline constexpr uint32_t kConversionDelayUs = 2'000;  // 2 ms per datasheet
inline constexpr uint8_t  kProbeAttempts     = 10;

// Pressure full-scale options. Datasheet defines several variants;
// JIHAD ships ±1 PSI A-type by default. Add to the enum when a board
// needs a different sensor variant.
enum class FullScalePsi : uint8_t {
    PSI_1 = 0,   // ±1 PSI (default) — Pixhawk 6X airspeed module
    PSI_5 = 1,   // ±5 PSI
};

inline constexpr double full_scale_min_psi(FullScalePsi fs) noexcept {
    switch (fs) {
        case FullScalePsi::PSI_1: return -1.0;
        case FullScalePsi::PSI_5: return -5.0;
    }
    return -1.0;
}
inline constexpr double full_scale_max_psi(FullScalePsi fs) noexcept {
    switch (fs) {
        case FullScalePsi::PSI_1: return 1.0;
        case FullScalePsi::PSI_5: return 5.0;
    }
    return 1.0;
}

// Datasheet conversion constants.
inline constexpr double kPsiToPa            = 6894.757;
inline constexpr double kBridgeFullRange    = 16383.0;   // 14-bit full scale
inline constexpr double kBridgeZeroFraction = 0.1;       // datasheet "10% of full scale at zero"
inline constexpr double kBridgeSpanFraction = 0.8;       // datasheet "80% span"
inline constexpr double kTempFullRange      = 2047.0;    // 11-bit
inline constexpr double kTempSpanC          = 200.0;
inline constexpr double kTempOffsetC        = -50.0;

using DelayUsCallback = void (*)(uint32_t microseconds);
void delay_us_noop(uint32_t microseconds) noexcept;

// Status bits (top two bits of DF4 byte[0]) — datasheet §5.
enum class Ms4525Status : uint8_t {
    Normal_Operation = 0b00,
    Reserved         = 0b01,
    Stale_Data       = 0b10,
    Fault_Detected   = 0b11,
};

struct Ms4525doCounters {
    uint32_t reads_ok          {0};
    uint32_t reads_failed      {0};
    uint32_t comms_errors      {0};
    uint32_t fault_detected    {0};
    uint32_t stale_mismatch    {0};   // status1!=Normal or status2!=Stale or data mismatch
    uint32_t probe_attempts    {0};
};

struct Ms4525doConfig {
    jihad::hal::II2c* i2c               {nullptr};
    uint8_t           slave_addr        {kI2cAddressDefault};
    FullScalePsi      full_scale        {FullScalePsi::PSI_1};
    bool              reverse_pressure  {false};   // SENS_DPRES_REV equivalent
    DelayUsCallback   delay_us          {&delay_us_noop};
};

// ─────────────────────────────────────────────────────────────────────
// Ms4525doDriver — concrete IPitot implementation backed by II2c HAL.
//
// Lifetime contract:
//   * Caller owns the II2c instance and keeps it alive for the lifetime
//     of this driver.
//   * init() runs the PX4 probe pattern (10-attempt double-read with
//     Normal→Stale status transition). Returns DEVICE_ABSENT if the
//     pattern fails on all attempts.
//   * read() is non-blocking-with-2ms-delay: sends Read_MR, sleeps
//     2 ms via the configured DelayUsCallback, then reads two DF4
//     frames. Returns PitotSample with differential pressure in Pa
//     and temperature in °C.
//   * read() returning status != OK does NOT mark the driver dead;
//     counters are bumped and the caller decides on policy.
// ─────────────────────────────────────────────────────────────────────
class Ms4525doDriver : public jihad::hal::IPitot {
public:
    explicit Ms4525doDriver(const Ms4525doConfig& cfg) noexcept;
    ~Ms4525doDriver() override = default;

    // IPitot contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::PitotSample read() override;
    double               nominal_rate_hz() const override { return 100.0; }   // PX4 schedules at 10 ms cadence
    const char*          name() const override;

    // Telemetry helpers (not part of the IPitot contract).
    const Ms4525doCounters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }

    // PX4 probe sequence (10-attempt 2× DF3 read). Public for tests.
    jihad::hal::HalStatus probe() noexcept;

    // Single read pass (command → delay → double-fetch → parse).
    // Public for tests; read() composes it.
    struct SampleResult {
        jihad::hal::HalStatus status              {jihad::hal::HalStatus::NOT_INITIALIZED};
        double                diff_pressure_pa    {0.0};
        double                temperature_c       {0.0};
        Ms4525Status          status_bits_1       {Ms4525Status::Fault_Detected};
        Ms4525Status          status_bits_2       {Ms4525Status::Fault_Detected};
    };
    SampleResult sample_once() noexcept;

    // Pure conversion (no I/O). Public so tests + bench tools can
    // verify the math against datasheet examples.
    static double bridge_to_pa(int16_t bridge_raw,
                               FullScalePsi full_scale,
                               bool reverse) noexcept;
    static double temp_raw_to_c(int16_t temp_raw) noexcept;

private:
    Ms4525doConfig    cfg_;
    bool              initialised_ {false};
    Ms4525doCounters  counters_    {};

    // Issue a 4-byte DF4 read into `buf` (caller-allocated). Sets the
    // slave address and forwards bus errors verbatim.
    jihad::hal::HalStatus read_df4_(uint8_t buf[4]) noexcept;
};

}  // namespace jihad::drivers::ms4525do
