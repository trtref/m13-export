// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/icm45686/icm45686_driver.hpp
// @req SR-DRV-001, SR-DRV-002, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD ICM-45686 IMU driver — adapted from the PX4 vendored fork.
//
// Status:    R2.3.2 (DAL B). Sprint 2 opener — first SPI driver
//            after the Sprint 1 I²C foundation (R2.3.6/7a/7b/8).
//            Pixhawk 6X **primary** IMU on the FMU.
// Sensor:    InvenSense ICM-45686 — 6-axis (gyro + accel + temp).
//            ±32 g / ±4000 dps full scale (wider than ICM-42688-P).
// Bus:       SPI Mode 3, ≤ 24 MHz, MSB-first (DIR_READ = 0x80 mask).
//            Same bus / framing as ICM-42688-P — shared `i_spi.hpp`.
// Sample:    Direct register polling at caller's cadence (1 kHz
//            default). The 14-byte data window (0x00..0x0D) covers
//            accel + gyro + temp in one burst read.
//
// Architectural choice for R2.3.2 (matches R2.3.1):
//   PX4's vendored ICM45686 driver uses the FIFO path **exclusively**
//   (FIFO_CONFIG0/1/2/3/4, FIFO::DATA struct, 20-bit packed data,
//   timestamp insertion). JIHAD's R2.3.2 starts with the simpler
//   **register-polling** path (read ACCEL_DATA + GYRO_DATA + TEMP_DATA
//   on every read() call). The same Reset()/Configure() bring-up is
//   shared with the future FIFO upgrade (R2.3.2-ext) once the J-R2.6
//   RT scheduler decision lands and the DRDY interrupt wiring becomes
//   a meaningful optimisation. The bring-up sequence (probe → soft
//   reset → wait for SOFT_RST self-clear → wake gyro+accel → range
//   + ODR) is silicon-mandated and matches PX4 verbatim.
//
// PX4 reference (vendored fork base):
//   src/drivers/imu/invensense/icm45686/
//     ICM45686.{hpp,cpp}                    ← state machine + FIFO logic
//     InvenSense_ICM45686_registers.hpp     ← vendored as registers.hpp
//                                            (+ JIHAD-specific direct
//                                            data register addendum)
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * uORB::PublicationMulti<sensor_accel,sensor_gyro> → ImuSample
//     emitted via IIMU::read()
//   * matrix::Vector3f → std::array<double,3> (ImuSample wire format)
//   * device::SPI base + I2CSPIDriver template → composition with
//     `i_spi` HAL (shared with ICM-42688-P)
//   * 5-state async machine (RESET → WAIT_FOR_RESET → CONFIGURE →
//     FIFO_RESET → FIFO_READ via `ScheduleDelayed`/`ScheduleOnInterval`)
//     → synchronous `init()` that walks bring-up in one call.
//   * `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`.
//   * `Param<>` → JIHAD MDB lookups (R3.15.7+); R2.3.2 hard-codes the
//     PX4 default cookbook (±32 g / ±4000 dps / 6400 Hz; we expose
//     them via `Icm45686Config`).
//   * `perf_counter_t` → POD `Icm45686Counters`.
//   * **Soft-reset register changed**: ICM-45686 puts SOFT_RST in
//     REG_MISC2 (0x7F) bit 1 (not DEVICE_CONFIG[0] as in ICM-42688-P).
//     Preserved verbatim.
//   * **WHOAMI value changed**: 0xE9 (not 0x47 like ICM-42688-P).
//   * **FIFO path skipped** — JIHAD register-polls a 14-byte burst
//     read at addresses 0x00..0x0D (datasheet DS-000577 §9.1). This
//     diverges from PX4's FIFO-only path; the divergence is captured
//     in the PROVENANCE.md row.
//   * **Range widened**: ICM-45686 supports ±32 g + ±4000 dps full
//     scale (vs ICM-42688-P's ±16 g + ±2000 dps). JIHAD uses these
//     wider ranges by default (matches PX4 ICM45686.cpp `Configure()`).
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.2 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_imu.hpp"
#include "../../../hal/i_spi.hpp"

#include <cstdint>

namespace jihad::drivers::icm45686 {

// Sensor sensitivity — datasheet DS-000577 §9.1.
//
// The wider full-scale ranges (±32 g, ±4000 dps) match PX4's
// `Configure()` choice: `ACCEL_FS_32G_SET` + `GYRO_FS_4000_SET`.
inline constexpr double kGyroRangeDps  = 4000.0;
inline constexpr double kAccelRangeG   = 32.0;
inline constexpr double kGyroLsbToDps  = kGyroRangeDps  / 32768.0;
inline constexpr double kAccelLsbToG   = kAccelRangeG   / 32768.0;
inline constexpr double kDpsToRad      = 0.017453292519943295;
inline constexpr double kGToMs2        = 9.80665;

// Device timing.
inline constexpr uint32_t kSoftResetDelayUs = 1'000;       // 1 ms after writing SOFT_RST
inline constexpr uint32_t kPowerUpDelayUs   = 30'000;      // 30 ms gyro start-up
inline constexpr double   kNominalRateHz    = 1'000.0;     // default register-polling cadence

// ─────────────────────────────────────────────────────────────────────
// Output Data Rate (ODR) — values from datasheet DS-000577 §"ACCEL_CONFIG0
// / GYRO_CONFIG0".  ODR bits are bits[2:0] of those registers; the field
// is shared between accel and gyro.
// ─────────────────────────────────────────────────────────────────────
enum class Odr : uint8_t {
    RATE_6400_HZ = 0x03,
    RATE_3200_HZ = 0x04,
    RATE_1600_HZ = 0x05,
    RATE_800_HZ  = 0x06,
    RATE_400_HZ  = 0x07,
    RATE_200_HZ  = 0x08,
    RATE_100_HZ  = 0x09,
    RATE_50_HZ   = 0x0A,
    RATE_25_HZ   = 0x0B,
};

inline constexpr uint8_t odr_to_bits(Odr r) noexcept {
    return static_cast<uint8_t>(r);
}

inline constexpr double odr_to_hz(Odr r) noexcept {
    switch (r) {
        case Odr::RATE_6400_HZ: return 6400.0;
        case Odr::RATE_3200_HZ: return 3200.0;
        case Odr::RATE_1600_HZ: return 1600.0;
        case Odr::RATE_800_HZ:  return  800.0;
        case Odr::RATE_400_HZ:  return  400.0;
        case Odr::RATE_200_HZ:  return  200.0;
        case Odr::RATE_100_HZ:  return  100.0;
        case Odr::RATE_50_HZ:   return   50.0;
        case Odr::RATE_25_HZ:   return   25.0;
    }
    return kNominalRateHz;
}

// ─────────────────────────────────────────────────────────────────────
// Operational counters — POD, telemetry-friendly. init() resets.
// ─────────────────────────────────────────────────────────────────────
struct Icm45686Counters {
    uint32_t reads_ok           {0};
    uint32_t reads_failed       {0};
    uint32_t bad_whoami         {0};
    uint32_t reset_attempts     {0};
    uint32_t configure_failures {0};
    uint32_t reset_timeouts     {0};
};

// ─────────────────────────────────────────────────────────────────────
// DelayUsCallback — host tests pass a no-op; flight build wires it
// to FreeRTOS / DWT spinwait when R2.6 lands.
// ─────────────────────────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds, void *user) noexcept;
void delay_us_noop(uint32_t microseconds, void *user) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Configuration. Flight builds wire `spi` from HalFactory; host tests
// inject a fake bus.
// ─────────────────────────────────────────────────────────────────────
struct Icm45686Config {
    jihad::hal::ISpi* spi      {nullptr};
    Odr               odr      {Odr::RATE_6400_HZ};   // PX4 default
    DelayUsCallback   delay_us {&delay_us_noop};
    void*             delay_user {nullptr};

    // PX4's WAIT_FOR_RESET budget is 100 ms; JIHAD bounds the entire
    // bring-up at this many milliseconds (probe → reset → wakeup →
    // configure). Caller may shorten for fast-fail integration tests.
    uint32_t          init_budget_ms {500};
};

// ─────────────────────────────────────────────────────────────────────
// Icm45686Driver — concrete IIMU implementation backed by SPI HAL.
//
// Lifetime contract:
//   * Caller owns the ISpi instance and keeps it alive for the
//     lifetime of this driver.
//   * `init()` walks: probe (3× WHOAMI=0xE9) → soft-reset (REG_MISC2
//     bit 1) → wait for SOFT_RST self-clear AND WHOAMI matches →
//     wake accel + gyro (PWR_MGMT0) → 30 ms power-up → configure
//     ranges + ODR. Returns DEVICE_ABSENT if probe fails; TIMEOUT
//     if reset doesn't self-clear within budget; BUS_ERROR if
//     configure verification fails.
//   * `read()` issues a single 14-byte burst from `kDataWindowStart`
//     (0x00). Returns ImuSample with engineering-unit accel + gyro +
//     temperature.
//   * `read()` with status != OK does NOT mark the driver dead;
//     counters are bumped and the caller decides on policy.
// ─────────────────────────────────────────────────────────────────────
class Icm45686Driver : public jihad::hal::IIMU {
public:
    explicit Icm45686Driver(const Icm45686Config& cfg) noexcept;
    ~Icm45686Driver() override = default;

    // IIMU contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::ImuSample read() override;
    double                nominal_rate_hz() const override { return odr_to_hz(cfg_.odr); }
    const char*           name() const override;

    // Telemetry helpers (not part of the IIMU contract).
    const Icm45686Counters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }

    // Register-level access. Public for tests; not part of the IIMU
    // contract.
    uint8_t register_read(Register::BANK_0 reg) noexcept;
    void    register_write(Register::BANK_0 reg, uint8_t value) noexcept;

    // High-level steps. Public for tests; init() composes them.
    bool probe() noexcept;
    bool soft_reset() noexcept;
    bool wait_for_reset(uint32_t timeout_ms) noexcept;
    bool wake_accel_gyro() noexcept;
    bool configure() noexcept;

    // Pure conversions — public so unit tests + bench tools can
    // re-derive the math against datasheet examples.
    static int16_t combine_be(uint8_t hi, uint8_t lo) noexcept {
        return static_cast<int16_t>((static_cast<uint16_t>(hi) << 8) |
                                    static_cast<uint16_t>(lo));
    }

private:
    Icm45686Config    cfg_;
    bool              initialised_  {false};
    uint32_t          sample_count_ {0};
    Icm45686Counters  counters_     {};

    static constexpr uint32_t kResetPollStepUs = 10'000;
};

}  // namespace jihad::drivers::icm45686
