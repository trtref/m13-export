// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina228/ina228_driver.cpp
// @req SR-DRV-INA228-001
//
// Re-authored from the native badr3-h753 firmware (Core/Src/INA226.cpp —
// misnamed; INA228 silicon). See header for the six defects this fixes.

#include "ina228_driver.hpp"

#include <cstddef>
#include <cstdint>

namespace jihad::drivers::ina228 {

using jihad::hal::HalStatus;
using jihad::hal::PowerSample;

namespace {

// Big-endian combine — explicit (no loop) so the width is obvious and
// the build never needs to reason about a loop bound (Rule #26).
inline uint32_t combine_be2(const uint8_t* b) noexcept {
    return (static_cast<uint32_t>(b[0]) << 8) | static_cast<uint32_t>(b[1]);
}
inline uint32_t combine_be3(const uint8_t* b) noexcept {
    return (static_cast<uint32_t>(b[0]) << 16) |
           (static_cast<uint32_t>(b[1]) << 8)  |
            static_cast<uint32_t>(b[2]);
}

// Sign-extend a 20-bit two's-complement value (VSHUNT / CURRENT data).
inline int32_t sext20(uint32_t v) noexcept {
    v &= 0xFFFFFu;
    return (v & 0x80000u) ? static_cast<int32_t>(v | 0xFFF00000u)
                          : static_cast<int32_t>(v);
}

}  // namespace

Ina228Driver::Ina228Driver(jihad::hal::II2c* bus, Ina228Config cfg) noexcept
    : bus_(bus), cfg_(cfg) {
    if (cfg_.rail_name == nullptr) cfg_.rail_name = "ina228";
}

// ─── Register I/O (pure — no hidden state, fixes firmware defect #3) ──
HalStatus Ina228Driver::read_register(Register reg, uint32_t& out_value) noexcept {
    if (bus_ == nullptr) return HalStatus::NOT_INITIALIZED;
    const std::size_t width = reg_width_bytes(reg);
    uint8_t buf[3] = {0, 0, 0};
    const auto st = bus_->read_register(reg_addr(reg), buf, width);
    if (st != HalStatus::OK) {
        counters_.bus_errors += 1;
        return st;
    }
    out_value = (width == 3) ? combine_be3(buf) : combine_be2(buf);
    return HalStatus::OK;
}

HalStatus Ina228Driver::write_register16(Register reg, uint16_t value) noexcept {
    if (bus_ == nullptr) return HalStatus::NOT_INITIALIZED;
    uint8_t buf[2] = {static_cast<uint8_t>(value >> 8),
                      static_cast<uint8_t>(value & 0xFF)};
    const auto st = bus_->write_register(reg_addr(reg), buf, sizeof(buf));
    if (st != HalStatus::OK) counters_.bus_errors += 1;
    return st;
}

// ─── Probe (fixes firmware defect #1: checks the RIGHT registers) ────
HalStatus Ina228Driver::probe_() {
    uint32_t mfg = 0;
    auto st = read_register(Register::MANUFACTURER_ID, mfg);
    if (st != HalStatus::OK) return st;
    if ((mfg & 0xFFFF) != kMfgIdTi) {
        counters_.mfg_mismatch += 1;
        return HalStatus::DEVICE_ABSENT;
    }

    uint32_t dev = 0;
    st = read_register(Register::DEVICE_ID, dev);
    if (st != HalStatus::OK) return st;
    const uint16_t dieid = static_cast<uint16_t>((dev >> 4) & 0xFFFu);
    if (dieid != kDieIdIna228) {
        counters_.die_mismatch += 1;
        return HalStatus::DEVICE_ABSENT;
    }
    device_rev_ = static_cast<uint16_t>(dev & 0xFu);   // revision (any accepted)
    return HalStatus::OK;
}

// ─── Configure (fixes firmware defect #4: writes ADC_CONFIG too) ─────
HalStatus Ina228Driver::configure_() {
    auto st = write_register16(Register::CONFIG, cfg_.config);
    if (st != HalStatus::OK) { counters_.configure_failures += 1; return st; }

    st = write_register16(Register::ADC_CONFIG, cfg_.adc_config);
    if (st != HalStatus::OK) { counters_.configure_failures += 1; return st; }

    uint32_t adc_rb = 0;
    st = read_register(Register::ADC_CONFIG, adc_rb);
    if (st != HalStatus::OK) return st;
    if ((adc_rb & 0xFFFF) != cfg_.adc_config) {
        counters_.configure_failures += 1;
        return HalStatus::INVALID_PARAM;
    }
    return HalStatus::OK;
}

HalStatus Ina228Driver::write_calibration_() {
    current_lsb_ = ::jihad::drivers::ina228::current_lsb_amps(cfg_.max_current_a);
    power_lsb_   = kPowerLsbFactor * current_lsb_;
    cal_value_   = ::jihad::drivers::ina228::shunt_cal_reg(current_lsb_, cfg_.r_shunt_ohms);
    if (cal_value_ == 0) {
        counters_.calibration_failures += 1;
        return HalStatus::INVALID_PARAM;
    }
    const auto st = write_register16(Register::SHUNT_CAL, cal_value_);
    if (st != HalStatus::OK) counters_.calibration_failures += 1;
    return st;
}

HalStatus Ina228Driver::init() {
    if (bus_ == nullptr)  return HalStatus::NOT_INITIALIZED;
    if (!bus_->is_open()) return HalStatus::NOT_INITIALIZED;

    auto st = bus_->set_slave(cfg_.i2c_address);
    if (st != HalStatus::OK) return st;

    st = probe_();
    if (st != HalStatus::OK) return st;

    // Soft reset (CONFIG.RST self-clears), then let the I²C state machine
    // settle before reconfiguring.
    st = write_register16(Register::CONFIG, kCfgRst);
    if (st != HalStatus::OK) return st;
    if (cfg_.delay_us != nullptr) cfg_.delay_us(2'000);   // 2 ms

    st = configure_();
    if (st != HalStatus::OK) return st;

    st = write_calibration_();
    if (st != HalStatus::OK) return st;

    ready_ = true;
    return HalStatus::OK;
}

// ─── Sample read ─────────────────────────────────────────────────────
PowerSample Ina228Driver::latest_sample_(HalStatus status) const {
    auto s = last_sample_;
    s.status = status;
    return s;
}

PowerSample Ina228Driver::read() {
    if (!ready_ || bus_ == nullptr) {
        counters_.reads_failed += 1;
        return latest_sample_(HalStatus::NOT_INITIALIZED);
    }

    auto st = bus_->set_slave(cfg_.i2c_address);
    if (st != HalStatus::OK) { counters_.reads_failed += 1; return latest_sample_(st); }

    uint32_t vbus = 0, current = 0, power = 0, vshunt = 0, dietemp = 0;
    st = read_register(Register::VBUS, vbus);
    if (st != HalStatus::OK) { counters_.reads_failed += 1; return latest_sample_(st); }
    st = read_register(Register::CURRENT, current);
    if (st != HalStatus::OK) { counters_.reads_failed += 1; return latest_sample_(st); }
    st = read_register(Register::POWER, power);
    if (st != HalStatus::OK) { counters_.reads_failed += 1; return latest_sample_(st); }
    st = read_register(Register::VSHUNT, vshunt);
    if (st != HalStatus::OK) { counters_.reads_failed += 1; return latest_sample_(st); }
    st = read_register(Register::DIETEMP, dietemp);
    if (st != HalStatus::OK) { counters_.reads_failed += 1; return latest_sample_(st); }

    // DIAG_ALRT math-overflow flag — counted for telemetry, not gated
    // (mirrors the INA226 driver's OVF handling).
    uint32_t diag = 0;
    if (read_register(Register::DIAG_ALRT, diag) == HalStatus::OK) {
        if ((diag & kDiagMathOverflow) != 0) counters_.math_overflow_flags += 1;
    }

    // Convert raw → physical units (datasheet §7.5).
    //   VBUS    : 20-bit unsigned in [23:4], 195.3125 µV/bit.
    //   VSHUNT  : 20-bit signed   in [23:4], 312.5 nV/bit.
    //   CURRENT : 20-bit signed   in [23:4], current_lsb A/bit.
    //   POWER   : 24-bit unsigned (all bits), power_lsb W/bit.
    //   DIETEMP : 16-bit signed, 7.8125 m°C/bit.
    const double v_bus     = static_cast<double>((vbus >> 4) & 0xFFFFFu) * kBusVoltageLsbV;
    const double v_shunt   = static_cast<double>(sext20(vshunt >> 4)) * kShuntVoltageLsbV;
    const double current_a = static_cast<double>(sext20(current >> 4)) * current_lsb_;
    const double power_w   = static_cast<double>(power) * power_lsb_;
    const double temp_c    = static_cast<double>(static_cast<int16_t>(dietemp & 0xFFFF)) * kDieTempLsbC;

    last_die_temp_c_ = temp_c;
    last_sample_.voltage_v       = v_bus;
    last_sample_.current_a       = current_a;
    last_sample_.power_w         = power_w;
    last_sample_.shunt_voltage_v = v_shunt;
    last_sample_.status          = HalStatus::OK;
    last_sample_.timestamp_us    = (cfg_.clock_us != nullptr) ? cfg_.clock_us() : 0u;

    counters_.reads_ok += 1;
    return last_sample_;
}

}  // namespace jihad::drivers::ina228
