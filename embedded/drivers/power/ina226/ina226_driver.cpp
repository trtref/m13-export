// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina226/ina226_driver.cpp
// @req SR-DRV-PWR-001 @req SR-HAL-001
// J-R2.4.3 — see header for design notes + PX4 provenance.

#include "ina226_driver.hpp"

#include <cmath>
#include <cstdint>

namespace jihad::drivers::ina226 {

namespace {

// All INA226 16-bit registers are big-endian on the wire (datasheet
// Table 7-1 + §7.5 "Programming"). PX4 uses `__builtin_bswap16()` for
// the same purpose.
inline uint16_t be16_to_host(uint8_t hi, uint8_t lo) noexcept {
    return static_cast<uint16_t>((static_cast<uint16_t>(hi) << 8) | lo);
}

inline void host_to_be16(uint16_t v, uint8_t out[2]) noexcept {
    out[0] = static_cast<uint8_t>(v >> 8);
    out[1] = static_cast<uint8_t>(v & 0xFF);
}

// Sign-extend a 16-bit register that the silicon already encodes as
// two's-complement (CURRENT, SHUNTVOLTAGE).
inline int16_t as_signed16(uint16_t v) noexcept {
    return static_cast<int16_t>(v);
}

}  // namespace

Ina226Driver::Ina226Driver(jihad::hal::II2c* bus, Ina226Config cfg) noexcept
    : bus_(bus), cfg_(cfg) {
    if (cfg_.rail_name == nullptr) {
        cfg_.rail_name = "ina226";
    }
}

// ─────────────────────────────────────────────────────────────────────
// Register-level I/O.
// ─────────────────────────────────────────────────────────────────────
jihad::hal::HalStatus Ina226Driver::read_register(Register reg,
                                                  uint16_t& out_value) noexcept {
    if (bus_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
    uint8_t buf[2] = {0, 0};
    const auto st = bus_->read_register(reg_addr(reg), buf, sizeof(buf));
    if (st != jihad::hal::HalStatus::OK) {
        counters_.bus_errors += 1;
        return st;
    }
    out_value = be16_to_host(buf[0], buf[1]);
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus Ina226Driver::write_register(Register reg,
                                                   uint16_t value) noexcept {
    if (bus_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
    uint8_t buf[2] = {0, 0};
    host_to_be16(value, buf);
    const auto st = bus_->write_register(reg_addr(reg), buf, sizeof(buf));
    if (st != jihad::hal::HalStatus::OK) {
        counters_.bus_errors += 1;
    }
    return st;
}

// ─────────────────────────────────────────────────────────────────────
// Bring-up sequence.
// ─────────────────────────────────────────────────────────────────────
jihad::hal::HalStatus Ina226Driver::probe_() {
    uint16_t mfg = 0, die = 0;
    auto st = read_register(Register::MFG_ID, mfg);
    if (st != jihad::hal::HalStatus::OK) return st;
    if (mfg != kMfgIdTi) {
        counters_.mfg_mismatch += 1;
        return jihad::hal::HalStatus::DEVICE_ABSENT;
    }
    st = read_register(Register::MFG_DIEID, die);
    if (st != jihad::hal::HalStatus::OK) return st;
    if (die != kMfgDieIna) {
        counters_.die_mismatch += 1;
        return jihad::hal::HalStatus::DEVICE_ABSENT;
    }
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus Ina226Driver::soft_reset_() {
    // Datasheet §7.5.1: writing RST=1 to the CONFIGURATION register
    // performs a system reset. The bit self-clears.
    auto st = write_register(Register::CONFIGURATION, kCfgRst);
    if (st != jihad::hal::HalStatus::OK) return st;
    // Allow the silicon to come back. The reset is essentially
    // instantaneous (≪ 1 ms per the datasheet) but we still wait a
    // few ms for the I²C state machine to settle.
    if (cfg_.delay_us != nullptr) {
        cfg_.delay_us(2'000);   // 2 ms
    }
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus Ina226Driver::configure_() {
    auto st = write_register(Register::CONFIGURATION, cfg_.config);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.configure_failures += 1;
        return st;
    }
    // Read back to confirm — INA226 silently rejects bad combinations
    // on some board versions; the read-back is cheap insurance.
    uint16_t cfg_rb = 0;
    st = read_register(Register::CONFIGURATION, cfg_rb);
    if (st != jihad::hal::HalStatus::OK) return st;
    if (cfg_rb != cfg_.config) {
        counters_.configure_failures += 1;
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus Ina226Driver::write_calibration_() {
    current_lsb_ = ::jihad::drivers::ina226::current_lsb_amps(cfg_.max_current_a);
    power_lsb_   = 25.0 * current_lsb_;
    cal_value_   = ::jihad::drivers::ina226::calibration_reg(current_lsb_, cfg_.r_shunt_ohms);
    if (cal_value_ == 0) {
        counters_.calibration_failures += 1;
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto st = write_register(Register::CALIBRATION, cal_value_);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.calibration_failures += 1;
    }
    return st;
}

jihad::hal::HalStatus Ina226Driver::init() {
    if (bus_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
    if (!bus_->is_open())  return jihad::hal::HalStatus::NOT_INITIALIZED;

    // Lock the bus to this slave address for the rest of the bring-up.
    auto st = bus_->set_slave(cfg_.i2c_address);
    if (st != jihad::hal::HalStatus::OK) return st;

    st = probe_();
    if (st != jihad::hal::HalStatus::OK) return st;

    st = soft_reset_();
    if (st != jihad::hal::HalStatus::OK) return st;

    st = configure_();
    if (st != jihad::hal::HalStatus::OK) return st;

    st = write_calibration_();
    if (st != jihad::hal::HalStatus::OK) return st;

    ready_ = true;
    return jihad::hal::HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// Sample read.
// ─────────────────────────────────────────────────────────────────────
jihad::hal::PowerSample Ina226Driver::latest_sample_(jihad::hal::HalStatus status) const {
    auto s = last_sample_;
    s.status = status;
    return s;
}

jihad::hal::PowerSample Ina226Driver::read() {
    if (!ready_ || bus_ == nullptr) {
        counters_.reads_failed += 1;
        return latest_sample_(jihad::hal::HalStatus::NOT_INITIALIZED);
    }

    auto st = bus_->set_slave(cfg_.i2c_address);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.reads_failed += 1;
        return latest_sample_(st);
    }

    // Read all four data registers. Order follows the PX4 collect()
    // function: BUS → CURRENT → POWER → SHUNT.
    uint16_t bus_raw = 0, cur_raw = 0, pow_raw = 0, shunt_raw = 0;
    st = read_register(Register::BUSVOLTAGE, bus_raw);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.reads_failed += 1;
        return latest_sample_(st);
    }
    st = read_register(Register::CURRENT, cur_raw);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.reads_failed += 1;
        return latest_sample_(st);
    }
    st = read_register(Register::POWER, pow_raw);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.reads_failed += 1;
        return latest_sample_(st);
    }
    st = read_register(Register::SHUNTVOLTAGE, shunt_raw);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.reads_failed += 1;
        return latest_sample_(st);
    }

    // Optionally check the math-overflow flag — datasheet §7.6.4
    // ("MASK/ENABLE Register") bit 2 = OVF. We don't gate the sample
    // on this (PX4 also doesn't), but we count it for telemetry.
    uint16_t mask = 0;
    if (read_register(Register::MASKENABLE, mask) == jihad::hal::HalStatus::OK) {
        if (mask & kMaskOverflow) {
            counters_.overflow_flags += 1;
        }
    }

    // Convert raw -> physical units.
    //   * BUSVOLTAGE is unsigned 16-bit (always ≥ 0), 1.25 mV/bit.
    //   * SHUNTVOLTAGE is signed 16-bit, 2.5 µV/bit.
    //   * CURRENT is signed 16-bit; physical = raw * current_lsb.
    //   * POWER is unsigned 16-bit; physical = raw * power_lsb.
    const double v_bus       = static_cast<double>(bus_raw) * kBusVoltageLsbV;
    const double v_shunt     = static_cast<double>(as_signed16(shunt_raw))
                                * kShuntVoltageLsbV;
    const double current_a   = static_cast<double>(as_signed16(cur_raw))
                                * current_lsb_;
    const double power_w     = static_cast<double>(pow_raw) * power_lsb_;

    last_sample_.voltage_v       = v_bus;
    last_sample_.current_a       = current_a;
    last_sample_.power_w         = power_w;
    last_sample_.shunt_voltage_v = v_shunt;
    last_sample_.status          = jihad::hal::HalStatus::OK;
    last_sample_.timestamp_us    = (cfg_.clock_us != nullptr) ? cfg_.clock_us() : 0u;

    counters_.reads_ok += 1;
    return last_sample_;
}

}  // namespace jihad::drivers::ina226
