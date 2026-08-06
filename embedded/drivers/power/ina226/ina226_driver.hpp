// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina226/ina226_driver.hpp
// @req SR-DRV-PWR-001 @req SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD INA226 high-side current/voltage power-monitor driver — adapted
// from the M130 PX4 fork.
//
// Sensor: Texas Instruments INA226 (36-V high-side bus + shunt monitor,
//         16-bit ADC, internal calibration register, configurable
//         averaging and conversion-time fields).
//
// Bus:    I²C standard (100 kHz) or fast (400 kHz) mode, 7-bit slave
//         address (16 possible per A0/A1 strapping). Big-endian on
//         the wire.
//
// PX4 reference (vendored fork base):
//   /home/yoga/m13/<px4-vendor>/PX4-Autopilot/src/drivers/
//                                power_monitor/ina226/ina226.{h,cpp,_main.cpp}
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * Drop `device::I2C` + `I2CSPIDriver<INA226>` template → composition
//     with the JIHAD `i_i2c.hpp` HAL interface (one `II2c*` per
//     instance — Pixhawk 6X has two INA226s on separate buses).
//   * Drop `Battery` helper class → emit raw `PowerSample` (V/A/W +
//     shunt-V) via `IPower::read()`. Battery state-of-charge / SOH
//     belongs to a higher-level orchestrator (R2.4.4 BMS lands that).
//   * Drop `ScheduledWorkItem` async measure→collect → synchronous
//     `init()` (probe + soft-reset + configure + cal-write) and
//     non-blocking `read()` that returns the latest converted sample.
//   * Drop `ModuleParams` + `parameter_update_sub` → hard-coded
//     `Ina226Config` struct (R3.15.7-ext will add MDB-driven config).
//   * Drop `perf_counter_t` → POD `Ina226Counters`.
//   * Drop `force_init` retry loop → caller decides whether to retry
//     `init()` on returned `HalStatus::DEVICE_ABSENT`.
//   * Drop `print_status()` shell command → host tests inspect the
//     counters POD directly.
//   * Preserve **verbatim**:
//     - manufacturer-ID / die-ID probe sequence (read MFG_ID then
//       MFG_DIEID, compare against TI / INA226 magic numbers).
//     - calibration formula (`cal = 0.00512 / (LSB × R_shunt)`).
//     - default cookbook (continuous shunt+bus, 588µs conversions, 64
//       averages — chosen by PX4 to land near 10 Hz effective rate).
//     - bus-voltage LSB 1.25 mV and shunt-voltage LSB 2.5 µV.
//     - 16-bit big-endian wire format with `__builtin_bswap16`.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.4.3 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_i2c.hpp"
#include "../../../hal/i_power.hpp"

#include <cstdint>

namespace jihad::drivers::ina226 {

// ─────────────────────────────────────────────────────────────────────
// Per-instance configuration. The orchestrator hands one of these
// to each driver instance (servo rail vs main bus get distinct shunts
// and addresses on Pixhawk 6X).
// ─────────────────────────────────────────────────────────────────────
struct Ina226Config {
    // 7-bit slave address on the I²C bus.
    uint8_t  i2c_address     = kAddrServoRail;

    // Sense resistor in ohms. Pixhawk 6X stuffs 500 µΩ on both rails;
    // some tactical fleet PCBs use 1 mΩ. Value MUST match the BSP
    // metadata or the reported current is silently wrong.
    double   r_shunt_ohms    = kShuntOhmsDefault;

    // Full-scale (max-expected) current in amps. Determines the
    // current LSB and therefore the calibration register. PX4 default
    // is 164 A which keeps the 16-bit signed dynamic range usable
    // down to ~5 mA resolution.
    double   max_current_a   = kMaxExpectedAmps;

    // Configuration register cookbook. Defaults to PX4's 588µs/64-avg
    // continuous-mode setup.
    uint16_t config          = kCfgDefault;

    // Friendly rail name. Survives across `read()` calls; surfaces in
    // logs and SR traceability ("servo_rail", "main_bus", ...).
    const char* rail_name    = "ina226";

    // Optional per-driver clock callback for PowerSample.timestamp_us.
    // Returns monotonic microseconds.
    uint64_t (*clock_us)() noexcept = nullptr;

    // Optional micro-second sleep callback used during `init()` for
    // the post-reset wait. Host tests pass a no-op; flight builds
    // wire it to a DWT spinwait or RTOS sleep.
    void (*delay_us)(uint32_t us) noexcept = nullptr;
};

// ─────────────────────────────────────────────────────────────────────
// Counters POD — exposed for tests and telemetry. Replaces
// PX4's perf_counter_t mechanism with allocation-free integers.
// ─────────────────────────────────────────────────────────────────────
struct Ina226Counters {
    uint32_t reads_ok             = 0;
    uint32_t reads_failed         = 0;
    uint32_t bus_errors           = 0;
    uint32_t mfg_mismatch         = 0;
    uint32_t die_mismatch         = 0;
    uint32_t configure_failures   = 0;
    uint32_t calibration_failures = 0;
    uint32_t overflow_flags       = 0;   // CONFIG_OVF asserted
};

// ─────────────────────────────────────────────────────────────────────
// Ina226Driver — concrete `hal::IPower` implementation.
//
// Lifetime: caller owns the I²C bus; driver does NOT.
// ─────────────────────────────────────────────────────────────────────
class Ina226Driver final : public jihad::hal::IPower {
public:
    Ina226Driver(jihad::hal::II2c* bus, Ina226Config cfg) noexcept;
    ~Ina226Driver() override = default;

    Ina226Driver(const Ina226Driver&)            = delete;
    Ina226Driver& operator=(const Ina226Driver&) = delete;

    // ── hal::IPower ───────────────────────────────────────────────
    jihad::hal::HalStatus init()              override;
    jihad::hal::PowerSample read()            override;
    double                  nominal_rate_hz() const override { return kNominalRateHz; }
    const char*             name()            const override { return cfg_.rail_name; }

    // ── Inspection (tests + telemetry) ────────────────────────────
    const Ina226Counters& counters() const noexcept { return counters_; }
    const Ina226Config&   config()   const noexcept { return cfg_; }

    // Computed scaling — read-only, populated by `init()`.
    double current_lsb_amps()  const noexcept { return current_lsb_; }
    double power_lsb_watts()   const noexcept { return power_lsb_; }
    uint16_t calibration_value() const noexcept { return cal_value_; }

    // ── Manual register access (host tests + diagnostics) ─────────
    // Both return `HalStatus::OK` on success, an appropriate error
    // otherwise. The 16-bit value is host-endian on I/O.
    jihad::hal::HalStatus read_register(Register reg, uint16_t& out_value) noexcept;
    jihad::hal::HalStatus write_register(Register reg, uint16_t value) noexcept;

private:
    jihad::hal::HalStatus probe_();
    jihad::hal::HalStatus soft_reset_();
    jihad::hal::HalStatus configure_();
    jihad::hal::HalStatus write_calibration_();

    // Compose a PowerSample from the latest read.
    jihad::hal::PowerSample latest_sample_(jihad::hal::HalStatus status) const;

    jihad::hal::II2c*     bus_     {nullptr};
    Ina226Config          cfg_     {};
    Ina226Counters        counters_{};
    bool                  ready_   {false};

    double                current_lsb_ {0.0};
    double                power_lsb_   {0.0};
    uint16_t              cal_value_   {0};

    // Cached last-good sample (returned with TIMEOUT status if a
    // subsequent read fails).
    jihad::hal::PowerSample last_sample_{};
};

}  // namespace jihad::drivers::ina226
