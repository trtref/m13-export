// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina228/ina228_driver.hpp
// @req SR-DRV-INA228-001, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD INA228 high-side power monitor driver — IPower implementation.
//
// Sensor:  Texas Instruments INA228 — 85-V, 20-bit ΔΣ current/voltage/
//          power/energy monitor with on-die temperature. On badr3-h753
//          it sits on I²C1 (native firmware Core/Src/INA226.cpp — the
//          file is misnamed; the class + math are INA228).
// Bus:     I²C 100/400 kHz, 7-bit address, big-endian. 16-bit config
//          registers; 24-bit conversion-data registers (VSHUNT/VBUS/
//          CURRENT with the 20-bit result in [23:4], POWER full 24-bit).
//
// Re-authored from the native firmware (NOT copied) — it fixes six
// latent defects found in that source (Rule #15 root-cause, each guarded
// by a test below):
//   1. Presence check read DEVICE_ID (0x3F) but compared it to the
//      MANUFACTURER value 0x5449 → would fail on real silicon. Here:
//      MANUFACTURER_ID(0x3E)==0x5449 AND DEVICE_ID(0x3F)[15:4]==0x228.
//   2. GetPower_W read POWER as 16-bit (it is 24-bit) and used the
//      INA226 power LSB (25×) → here POWER is read 24-bit with the
//      INA228 power LSB (3.2 × CURRENT_LSB).
//   3. ReadRegister24 wrote module-level globals + computed voltage
//      inside a "read register" call → here register I/O is pure and
//      stateless (Rule #20 / #22).
//   4. ADC_CONFIG (0x01) was never written (config=0 to 0x00 only) →
//      here an explicit continuous cookbook is programmed + read back.
//   5. Blocking HAL_I2C_*(…, HAL_MAX_DELAY) with ignored return codes →
//      checked II2c transport, every status propagated (Rule #13).
//   6. Mixed 226/228 naming → clean INA228 naming throughout (Rule #35).
//
// PowerSample carries V/A/W + shunt-V. The INA228-only die temperature
// is exposed via die_temperature_c() (diagnostic; IPower has no temp
// field). Lifetime: the caller owns the II2c bus, the driver does not.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_i2c.hpp"
#include "../../../hal/i_power.hpp"

#include <cstdint>

namespace jihad::drivers::ina228 {

// ─── Per-instance configuration ─────────────────────────────────────
struct Ina228Config {
    uint8_t  i2c_address   = kAddrDefault;       // 7-bit
    double   r_shunt_ohms  = kShuntOhmsDefault;  // sense resistor (Ω)
    double   max_current_a = kMaxExpectedAmps;   // full-scale current (A)
    uint16_t config        = kCfgDefault;        // CONFIG (0x00) — ADCRANGE etc.
    uint16_t adc_config    = kAdcCfgDefault;     // ADC_CONFIG (0x01) cookbook
    const char* rail_name  = "ina228";

    uint64_t (*clock_us)() noexcept = nullptr;   // PowerSample.timestamp_us
    void (*delay_us)(uint32_t us) noexcept = nullptr;  // post-reset wait
};

// ─── Counters POD (tests + telemetry) ───────────────────────────────
struct Ina228Counters {
    uint32_t reads_ok             = 0;
    uint32_t reads_failed         = 0;
    uint32_t bus_errors           = 0;
    uint32_t mfg_mismatch         = 0;
    uint32_t die_mismatch         = 0;
    uint32_t configure_failures   = 0;
    uint32_t calibration_failures = 0;
    uint32_t math_overflow_flags  = 0;   // DIAG_ALRT.MATHOF asserted
};

// ─────────────────────────────────────────────────────────────────────
// Ina228Driver — concrete hal::IPower.
// ─────────────────────────────────────────────────────────────────────
class Ina228Driver final : public jihad::hal::IPower {
public:
    Ina228Driver(jihad::hal::II2c* bus, Ina228Config cfg) noexcept;
    ~Ina228Driver() override = default;

    Ina228Driver(const Ina228Driver&)            = delete;
    Ina228Driver& operator=(const Ina228Driver&) = delete;

    // ── hal::IPower ───────────────────────────────────────────────
    jihad::hal::HalStatus   init()              override;
    jihad::hal::PowerSample read()              override;
    double                  nominal_rate_hz() const override { return kNominalRateHz; }
    const char*             name()            const override { return cfg_.rail_name; }

    // ── Inspection (tests + telemetry) ────────────────────────────
    const Ina228Counters& counters() const noexcept { return counters_; }
    const Ina228Config&   config()   const noexcept { return cfg_; }
    double  current_lsb_amps() const noexcept { return current_lsb_; }
    double  power_lsb_watts()  const noexcept { return power_lsb_; }
    uint16_t calibration_value() const noexcept { return cal_value_; }
    uint16_t device_revision()   const noexcept { return device_rev_; }
    double  die_temperature_c()  const noexcept { return last_die_temp_c_; }

    // ── Manual register access (host tests + diagnostics) ─────────
    // Width (16/24-bit) is inferred from the register. The value is
    // returned host-endian, right-aligned (24-bit data in the low bits).
    jihad::hal::HalStatus read_register(Register reg, uint32_t& out_value) noexcept;
    jihad::hal::HalStatus write_register16(Register reg, uint16_t value) noexcept;

private:
    jihad::hal::HalStatus probe_();
    jihad::hal::HalStatus configure_();
    jihad::hal::HalStatus write_calibration_();
    jihad::hal::PowerSample latest_sample_(jihad::hal::HalStatus status) const;

    jihad::hal::II2c* bus_      {nullptr};
    Ina228Config      cfg_      {};
    Ina228Counters    counters_ {};
    bool              ready_    {false};

    double   current_lsb_    {0.0};
    double   power_lsb_      {0.0};
    uint16_t cal_value_      {0};
    uint16_t device_rev_     {0};
    double   last_die_temp_c_{0.0};

    jihad::hal::PowerSample last_sample_{};
};

}  // namespace jihad::drivers::ina228
