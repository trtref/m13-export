// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/icp201xx/icp201xx_driver.hpp
// @req SR-DRV-004, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD ICP-201xx (a.k.a. ICP-20100) barometric pressure driver —
// adapted from the PX4 vendored fork.
//
// Status:    R2.3.6 (DAL B). First I²C-side vendored driver in JIHAD
//            (it forces the new `i_i2c.hpp` HAL surface into existence).
// Sensor:    InvenSense ICP-20100 / ICP-201xx family — capacitive
//            absolute-pressure sensor + on-die temperature.
// Bus:       I²C standard mode (100 kHz) or fast mode (400 kHz),
//            7-bit slave address 0x63, MSb-first.
// Sample:    Pull-on-read; the chip runs continuous Mode-2 (40 Hz, 10 Hz
//            bandwidth) and JIHAD pulls every read() call. The internal
//            FIFO (≤ 16 packets) is decimated by averaging on each read.
//
// PX4 reference (vendored fork base):
//   /home/yoga/m13/<px4-vendor>/PX4-Autopilot/src/drivers/barometer/
//                                   invensense/icp201xx/
//     ICP201XX.{hpp,cpp}                  ← state machine + bring-up
//     Inven_Sense_ICP201XX_registers.hpp  ← register map (vendored as
//                                            registers.hpp under JIHAD ns)
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * 5-state async state machine (SOFT_RESET → OTP_BOOTUP_CFG → CONFIG →
//     WAIT_READ → READ) → synchronous init() that walks the bring-up
//     in one call (~150 ms wall clock incl. settling). The runtime
//     scheduler re-enters via read() at the caller's cadence.
//   * device::I2C base + I2CSPIDriver template → composition with i_i2c HAL.
//   * uORB::PublicationMulti<sensor_baro> → BaroSample emitted via read().
//   * matrix::Vector3f none used → not affected.
//   * ScheduleDelayed → caller-supplied DelayUsCallback (defaults to
//     std::this_thread::sleep_for on host; bare-metal will inject DWT-based
//     spinwait or RTOS sleep).
//   * Param<> → JIHAD MDB lookups (post-R3.15.7-ext; R2.3.6 hard-codes
//     Mode-2 / continuous / 100 kHz I²C).
//   * perf_counter_t → struct Counters (POD).
//   * PX4_DEBUG/INFO/ERR → optional jihad::log:: callbacks.
//   * No FIFO interrupt — caller drives read().
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.6 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_baro.hpp"
#include "../../../hal/i_i2c.hpp"

#include <cstdint>

namespace jihad::drivers::icp201xx {

// Conversion constants from datasheet Rev 1.4, §5.2 (Output Data Format).
//   Pressure :  P  = (POUT / 2^17) * 40 kPa + 70 kPa  (final unit kPa)
//   Temperature: T = (TOUT / 2^18) *  65 °C + 25 °C  (final unit °C)
// PX4's `get_sensor_data()` then multiplies pressure by 1000 to emit Pa;
// JIHAD does the same so BaroSample.pressure_pa is in Pascals.
inline constexpr double PRESSURE_FIXED_OFFSET_KPA   = 70.0;
inline constexpr double PRESSURE_FULL_SCALE_KPA     = 40.0;
inline constexpr double PRESSURE_DENOM              = 131072.0;   // 2^17
inline constexpr double KPA_TO_PA                   = 1000.0;
inline constexpr double TEMPERATURE_FIXED_OFFSET_C  = 25.0;
inline constexpr double TEMPERATURE_FULL_SCALE_C    = 65.0;
inline constexpr double TEMPERATURE_DENOM           = 262144.0;   // 2^18

// ─────────────────────────────────────────────────────────────────────
// Operating mode — datasheet Table "Pressure measurement modes":
//   Mode 0 :  6.25 Hz BW @ 25 Hz ODR — lowest noise / lowest rate
//   Mode 1 :  30 Hz   BW @ 120 Hz ODR — fastest available
//   Mode 2 :  10 Hz   BW @ 40 Hz ODR — PX4 default + JIHAD R2.3.6 default
//   Mode 3 :  0.5 Hz  BW @ 2 Hz ODR — ultra-low-power
// JIHAD only exposes Mode 2 in this revision; the enum lets us add the
// rest later without breaking ABI.
// ─────────────────────────────────────────────────────────────────────
enum class OpMode : uint8_t {
    MODE0 = 0,
    MODE1 = 1,
    MODE2 = 2,   // R2.3.6 default
    MODE3 = 3,
};

inline constexpr double op_mode_rate_hz(OpMode m) noexcept {
    switch (m) {
        case OpMode::MODE0: return  25.0;
        case OpMode::MODE1: return 120.0;
        case OpMode::MODE2: return  40.0;
        case OpMode::MODE3: return   2.0;
    }
    return 40.0;
}

// ─────────────────────────────────────────────────────────────────────
// DelayUsCallback — JIHAD R2.3.6 doesn't have a freestanding scheduler
// yet, so the bring-up sequence (SOFT_RESET → OTP cookbook → CONFIG)
// receives a caller-supplied microsecond delay function. Host tests
// pass a no-op; the eventual flight build wires it to DWT spin or
// FreeRTOS vTaskDelay (whichever wins R2.6).
// ─────────────────────────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds);

// Default = no-op. Safe for unit tests where the mock I²C bus already
// returns instantly. Real hardware MUST inject a real delay or the OTP
// boot-up sequence will race the chip.
void delay_us_noop(uint32_t microseconds) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Operational counters — plain POD, telemetry-friendly, init() resets.
// ─────────────────────────────────────────────────────────────────────
struct Icp201xxCounters {
    uint32_t reads_ok           {0};
    uint32_t reads_failed       {0};
    uint32_t bad_device_id      {0};
    uint32_t bad_version        {0};
    uint32_t reset_attempts     {0};
    uint32_t configure_failures {0};
    uint32_t otp_boot_runs      {0};   // 0 on B2 silicon
    uint32_t fifo_empty_reads   {0};
};

// ─────────────────────────────────────────────────────────────────────
// Configuration. JIHAD flight builds wire `i2c` from
// HalFactory::make_for_board(); host tests inject a mock bus.
// ─────────────────────────────────────────────────────────────────────
struct Icp201xxConfig {
    jihad::hal::II2c* i2c          {nullptr};
    uint8_t           slave_addr   {kI2cAddressDefault};   // 0x63
    OpMode            op_mode      {OpMode::MODE2};
    DelayUsCallback   delay_us     {&delay_us_noop};
};

// ─────────────────────────────────────────────────────────────────────
// Icp201xxDriver — concrete IBaro implementation backed by II2c HAL.
//
// Lifetime contract:
//   * Caller owns the II2c instance and keeps it alive for the lifetime
//     of this driver.
//   * init() probes WHO_AM_I (0x63), runs the OTP boot-up cookbook iff
//     silicon revision is A1 (skipped on B2), configures continuous
//     Mode-2, and waits for FIR settling (14 packets ≈ 350 ms @ 40 Hz).
//   * read() is non-blocking; it issues a FIFO_FILL read followed by a
//     burst FIFO_BASE read, parses up to 16 6-byte packets, averages them,
//     and returns one BaroSample with status OK.
//   * read() returning a sample with status != OK does NOT mark the
//     driver dead; counters are bumped and the caller decides on policy.
// ─────────────────────────────────────────────────────────────────────
class Icp201xxDriver : public jihad::hal::IBaro {
public:
    explicit Icp201xxDriver(const Icp201xxConfig& cfg) noexcept;
    ~Icp201xxDriver() override = default;

    // IBaro contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::BaroSample read() override;
    double               nominal_rate_hz() const override { return op_mode_rate_hz(cfg_.op_mode); }
    const char*          name() const override;

    // Telemetry helpers (not part of the IBaro contract).
    const Icp201xxCounters& counters() const noexcept { return counters_; }
    bool is_initialised() const noexcept { return initialised_; }

    // Register-level access. Public for unit tests; not part of the
    // IBaro contract.
    jihad::hal::HalStatus register_read(Register reg, uint8_t* buf, std::size_t len) noexcept;
    jihad::hal::HalStatus register_write(Register reg, uint8_t value) noexcept;

    // Datasheet "dummy register" trick — every PX4 ICP-201xx transaction
    // ends with a 1-byte read of Register::EMPTY (0x00). The chip uses
    // this to clear an internal pointer state. Public for tests.
    jihad::hal::HalStatus dummy_reg() noexcept;

    // High-level steps. Public for tests; init() composes them.
    jihad::hal::HalStatus probe() noexcept;
    jihad::hal::HalStatus reset() noexcept;
    jihad::hal::HalStatus otp_bootup() noexcept;
    jihad::hal::HalStatus configure() noexcept;
    jihad::hal::HalStatus flush_fifo() noexcept;
    jihad::hal::HalStatus mode_select(uint8_t mode) noexcept;

    // Pull a single averaged (pressure_pa, temperature_c) reading from
    // the FIFO. Returns OK + non-zero packet count on success; on an
    // empty FIFO returns OK with packets_read == 0 (caller may retry).
    struct SampleResult {
        jihad::hal::HalStatus status {jihad::hal::HalStatus::NOT_INITIALIZED};
        double  pressure_pa     {0.0};
        double  temperature_c   {0.0};
        uint8_t packets_read    {0};
    };
    SampleResult sample_once() noexcept;

private:
    Icp201xxConfig    cfg_;
    bool              initialised_ {false};
    uint8_t           silicon_ver_ {0};   // VERSION reg, populated in probe()
    Icp201xxCounters  counters_    {};
    uint32_t          sample_count_ {0U};

    // Wait until DEVICE_STATUS bit0 ('mode-sync done') goes high. Used
    // before every MODE_SELECT write per datasheet §6.2.
    jihad::hal::HalStatus wait_mode_sync_(uint32_t timeout_us = 50'000) noexcept;

    // Read a single OTP word via the (addr, cmd) handshake. Used during
    // OTP boot-up on A1 silicon.
    jihad::hal::HalStatus read_otp_data_(uint8_t addr, uint8_t cmd, uint8_t* val) noexcept;

    // Sign-extend a 20-bit two's-complement value (FIFO encodes pressure
    // and temperature as 20-bit signed in 3 bytes).
    static int32_t sign_extend_20_(int32_t v) noexcept {
        return (v & 0x080000) ? (v | 0xFFF00000) : v;
    }
};

}  // namespace jihad::drivers::icp201xx
