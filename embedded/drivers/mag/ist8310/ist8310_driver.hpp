// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/mag/ist8310/ist8310_driver.hpp
// @req SR-HAL-001
// TODO(SRS): J-R2.4.x — add SR-DRV-MAG-001 once the magnetometer acceptance metric
//            (e.g., ‖B‖ error ≤ 5 mGauss vs. NOAA WMM @ launch site) is
//            ratified.
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD IST8310 magnetometer driver — adapted from the PX4 vendored
// fork.
//
// Status:    R2.3.7b (DAL B). Third I²C-side vendored driver after
//            ICP-201xx (R2.3.6) and MS4525DO (R2.3.8). Uses the
//            register-style branch of `i_i2c.hpp` (same as ICP-201xx).
// Sensor:    iSentek IST8310 — 3-axis magnetic-field sensor, ±1600 µT
//            full-scale, 16-bit per axis, 1320 LSB/Gauss sensitivity.
//            Mounted as the **external** Pixhawk 6X mag (DroneCAN-bus
//            adapter board ships IST8310 over I²C). The chip pairs
//            with the internal BMM150 (R2.3.7a) under the triple-mag
//            voter (R2.3.9).
// Bus:       I²C 400 kHz, 7-bit slave address 0x0E (occasionally
//            boots at 0x0C / 0x0D / 0x0F — probe sweeps the range).
// Sample:    Single-measurement: each `read()` issues
//              1. write CNTL1 ← MODE_SINGLE_MEASUREMENT
//              2. delay 20 ms (≥ 6 ms per datasheet, PX4 picks 20 ms
//                 to clear the 16-times average)
//              3. burst read STAT1 + DATAXL..DATAZH (7 bytes)
//
// PX4 reference (vendored fork base):
//   /home/yoga/m13/<px4-vendor>/PX4-Autopilot/src/drivers/
//                                   magnetometer/isentek/ist8310/
//     IST8310.{hpp,cpp}                    ← state machine + bring-up
//     iSentek_IST8310_registers.hpp        ← register map (vendored
//                                            as registers.hpp under
//                                            JIHAD namespace)
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * 5-state async machine (RESET → WAIT_FOR_RESET → CONFIGURE →
//     MEASURE → READ) → synchronous `init()` that walks the bring-up
//     in one call (~70 ms wall-clock incl. POR + CONFIG + first
//     trigger). `read()` is non-blocking and pulls one sample.
//   * `device::I2C` + `I2CSPIDriver<>` base → composition with the
//     existing `i_i2c.hpp` register helpers (same path as ICP-201xx).
//   * `PX4Magnetometer::update()` → `MagSample` emitted via IMag::read().
//   * `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`.
//   * `Param<>` → JIHAD MDB lookups (R3.15.7+); R2.3.7b hard-codes the
//     PX4 default register cookbook (16× avg, all three axes 16-bit,
//     PULSE_NORMAL).
//   * `perf_counter_t` → POD `Ist8310Counters`.
//   * **Sensor → body frame** (PX4 documents the chip as +x forward,
//     +y right, +z up):
//         x_body =  +x_raw
//         y_body =  +y_raw
//         z_body =  -z_raw       (flipped; INT16_MIN → INT16_MAX)
//     This is preserved verbatim so the EKF-parity tests in R2.3.11
//     don't have to re-derive the frame.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.7b fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_i2c.hpp"
#include "../../../hal/i_mag.hpp"

#include <cstdint>

namespace jihad::drivers::ist8310 {

// Datasheet conversion constants.
inline constexpr double kInternalRateHz = 100.0;   // 16× avg, single-measurement cadence
inline constexpr double kSelftestRateHz =  50.0;   // PX4 picks 20 ms wait between samples

// ─────────────────────────────────────────────────────────────────────
// DelayUsCallback — same convention as ICP-201xx (R2.3.6) / MS4525DO
// (R2.3.8). Host tests pass a no-op; flight build wires it to the
// FreeRTOS / DWT spinwait when R2.6 lands.
// ─────────────────────────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds);
void delay_us_noop(uint32_t microseconds) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Operational counters — plain POD, telemetry-friendly. init() resets.
// ─────────────────────────────────────────────────────────────────────
struct Ist8310Counters {
    uint32_t reads_ok          {0};
    uint32_t reads_failed      {0};
    uint32_t bad_who_am_i      {0};
    uint32_t bad_register      {0};   // RegisterCheck mismatch
    uint32_t bad_transfer      {0};   // I²C bus error
    uint32_t reset_attempts    {0};
    uint32_t configure_failures{0};
    uint32_t fifo_not_ready    {0};   // STAT1.DRDY clear on read
    uint32_t address_changes   {0};   // probe-time multi-address sweep
};

// ─────────────────────────────────────────────────────────────────────
// Configuration.  JIHAD flight builds wire `i2c` from
// HalFactory::make_for_board(); host tests inject a mock bus.
// ─────────────────────────────────────────────────────────────────────
struct Ist8310Config {
    jihad::hal::II2c* i2c               {nullptr};
    uint8_t           slave_addr        {kI2cAddressDefault};   // 0x0E
    DelayUsCallback   delay_us          {&delay_us_noop};

    // Sensor → body frame flip. PX4 preserves the "+z up" raw frame
    // and negates Z to get "+z down" body frame. JIHAD makes the
    // policy explicit so a future board with a 180°-yawed mag can
    // override it without recompiling the driver.
    bool              flip_z_axis       {true};
};

// ─────────────────────────────────────────────────────────────────────
// Ist8310Driver — concrete IMag implementation backed by II2c HAL.
//
// Lifetime contract:
//   * Caller owns the II2c instance and keeps it alive for the lifetime
//     of this driver.
//   * `init()` walks: probe (sweep 0x0C..0x0F) → soft-reset → wait POR
//     (≤ 50 ms) → configure register cookbook → first single-measurement
//     trigger. Returns DEVICE_ABSENT if the WAI register never reads
//     back 0x10 across the address sweep.
//   * `read()` issues one single-measurement (CNTL1 ← MODE_SINGLE) →
//     20 ms delay → burst read 7 bytes from STAT1. Returns MagSample
//     with `field_mgauss` in body frame and the configured DRDY bit
//     status. If DRDY=0 returns sample with status=DEVICE_ABSENT (no
//     new data) — caller may retry.
//   * `read()` with status != OK does NOT mark the driver dead;
//     counters are bumped and the caller decides on policy.
//
// Threading: NOT safe for concurrent use across threads — wrap with a
// mutex if multiple tasks pull. This matches every other JIHAD driver.
// ─────────────────────────────────────────────────────────────────────
class Ist8310Driver : public jihad::hal::IMag {
public:
    explicit Ist8310Driver(const Ist8310Config& cfg) noexcept;
    ~Ist8310Driver() override = default;

    // IMag contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::MagSample read() override;
    double               nominal_rate_hz() const override { return kInternalRateHz; }
    const char*          name() const override;

    // Telemetry helpers (not part of the IMag contract).
    const Ist8310Counters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }
    uint8_t active_slave_addr() const noexcept { return cfg_.slave_addr; }

    // Register-level access. Public for tests; not part of the IMag
    // contract.
    jihad::hal::HalStatus register_read(Register reg, uint8_t* buf, std::size_t len = 1) noexcept;
    jihad::hal::HalStatus register_write(Register reg, uint8_t value) noexcept;
    jihad::hal::HalStatus register_set_and_clear_bits(Register reg,
                                                      uint8_t set_bits,
                                                      uint8_t clear_bits) noexcept;

    // High-level steps. Public for tests; init() composes them.
    jihad::hal::HalStatus probe() noexcept;
    jihad::hal::HalStatus soft_reset() noexcept;
    jihad::hal::HalStatus wait_for_reset(uint32_t timeout_ms = 1000) noexcept;
    jihad::hal::HalStatus configure() noexcept;
    jihad::hal::HalStatus trigger_measurement() noexcept;

    // Pure conversion — public so unit tests and bench tools can
    // re-derive the math against datasheet examples without I/O.
    static double raw_to_mgauss(int16_t raw) noexcept {
        return static_cast<double>(raw) * kMilligaussPerLsb;
    }

    // Sensor's register cookbook — PX4 picks four entries (CNTL2,
    // CNTL3, AVGCNTL, PDCNTL) with explicit set + clear masks. Exposed
    // so tests can re-derive the expected post-configure register
    // state. Indexed by `RegisterIndex`.
    struct RegisterCookbookEntry {
        Register reg;
        uint8_t  set_bits;
        uint8_t  clear_bits;
    };
    enum RegisterIndex : uint8_t {
        kCntl2 = 0,
        kCntl3 = 1,
        kAvgCntl = 2,
        kPdCntl = 3,
        kCookbookSize = 4,
    };
    static const RegisterCookbookEntry& cookbook(RegisterIndex i) noexcept;

    // Single read pass (issue single-measurement → delay → burst read).
    // Public for tests; read() composes it.
    struct SampleResult {
        jihad::hal::HalStatus status        {jihad::hal::HalStatus::NOT_INITIALIZED};
        int16_t x_raw                       {0};
        int16_t y_raw                       {0};
        int16_t z_raw                       {0};
        double  x_mgauss                    {0.0};   // body-frame
        double  y_mgauss                    {0.0};
        double  z_mgauss                    {0.0};
        uint8_t stat1                       {0};
        bool    drdy                        {false};
    };
    SampleResult sample_once() noexcept;

private:
    Ist8310Config    cfg_;
    bool             initialised_ {false};
    Ist8310Counters  counters_    {};
    uint32_t         sample_count_ {0U};

    // Datasheet POR: max 50 ms after CNTL2.SRST. PX4 polls every 10 ms.
    static constexpr uint32_t kResetPollStepUs = 10'000;
    static constexpr uint32_t kResetWaitMaxMs  = 50;
    static constexpr uint32_t kProbeWaitMaxMs  = 50;
    static constexpr uint32_t kSingleMeasureDelayUs = 20'000;

    jihad::hal::HalStatus set_bus_slave_(uint8_t addr) noexcept;
    jihad::hal::HalStatus check_register_(const RegisterCookbookEntry& e) noexcept;
};

}  // namespace jihad::drivers::ist8310
