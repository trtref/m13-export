// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/icp201xx/icp201xx_driver.cpp
// @req SR-DRV-004, SR-HAL-001
//
// Adapted from PX4-Autopilot src/drivers/barometer/invensense/icp201xx/ICP201XX.cpp
// (BSD-3 © 2022 PX4 Development Team). See header for full provenance.

#include "icp201xx_driver.hpp"

#include <cstring>

namespace jihad::drivers::icp201xx {

void delay_us_noop(uint32_t /*microseconds*/) noexcept {
    // intentionally empty — used by mock-bus unit tests
}

// ─── Construction ────────────────────────────────────────────────────
Icp201xxDriver::Icp201xxDriver(const Icp201xxConfig& cfg) noexcept
    : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Icp201xxDriver::name() const {
    return "ICP-201xx";
}

// ─── Low-level register I/O ──────────────────────────────────────────
jihad::hal::HalStatus
Icp201xxDriver::register_read(Register reg, uint8_t* buf, std::size_t len) noexcept {
    if (cfg_.i2c == nullptr || buf == nullptr || len == 0) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    rc = cfg_.i2c->read_register(reg_addr(reg), buf, len);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    // PX4 ICP201XX::dummy_reg(): every transaction is followed by a
    // 1-byte read of Register::EMPTY. Failures here are non-fatal:
    // the caller still got the data they asked for.
    (void)dummy_reg();
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Icp201xxDriver::register_write(Register reg, uint8_t value) noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    rc = cfg_.i2c->write_register(reg_addr(reg), &value, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    (void)dummy_reg();
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Icp201xxDriver::dummy_reg() noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    uint8_t scratch = 0;
    return cfg_.i2c->read_register(reg_addr(Register::EMPTY), &scratch, 1);
}

// ─── Probe / Reset / Configure ───────────────────────────────────────
jihad::hal::HalStatus
Icp201xxDriver::probe() noexcept {
    uint8_t device_id = 0;
    auto rc = register_read(Register::DEVICE_ID, &device_id, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    if (device_id != kExpectedDeviceId) {
        ++counters_.bad_device_id;
        return jihad::hal::HalStatus::DEVICE_ABSENT;
    }

    uint8_t version = 0xFF;
    rc = register_read(Register::VERSION, &version, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    if (version != kVersionA1 && version != kVersionB2) {
        ++counters_.bad_version;
        return jihad::hal::HalStatus::DEVICE_ABSENT;
    }
    silicon_ver_ = version;
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Icp201xxDriver::flush_fifo() noexcept {
    uint8_t fifo_fill = 0;
    auto rc = register_read(Register::FIFO_FILL, &fifo_fill, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    fifo_fill |= 0x80;   // flush bit per datasheet
    return register_write(Register::FIFO_FILL, fifo_fill);
}

jihad::hal::HalStatus
Icp201xxDriver::wait_mode_sync_(uint32_t timeout_us) noexcept {
    // Poll DEVICE_STATUS bit 0; PX4 spins forever, JIHAD bounds it so a
    // dead chip cannot wedge the boot path.
    constexpr uint32_t step_us = 500;
    uint32_t elapsed = 0;
    while (elapsed <= timeout_us) {
        uint8_t status = 0;
        auto rc = register_read(Register::DEVICE_STATUS, &status, 1);
        if (rc != jihad::hal::HalStatus::OK) {
            return rc;
        }
        if (status & 0x01) {
            return jihad::hal::HalStatus::OK;
        }
        cfg_.delay_us(step_us);
        elapsed += step_us;
    }
    return jihad::hal::HalStatus::TIMEOUT;
}

jihad::hal::HalStatus
Icp201xxDriver::mode_select(uint8_t mode) noexcept {
    auto rc = wait_mode_sync_();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    return register_write(Register::MODE_SELECT, mode);
}

jihad::hal::HalStatus
Icp201xxDriver::reset() noexcept {
    ++counters_.reset_attempts;

    // PX4 STATE::SOFT_RESET — stop measurement, mask interrupts.
    auto rc = mode_select(0x00);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    cfg_.delay_us(2'000);   // 2 ms

    // Best-effort flush; ignore failure (chip might already be empty).
    (void)flush_fifo();

    rc = register_write(Register::FIFO_CONFIG, 0x00);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    rc = register_write(Register::INTERRUPT_MASK, 0xFF);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    cfg_.delay_us(10'000);   // 10 ms settle before OTP/CONFIG
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Icp201xxDriver::read_otp_data_(uint8_t addr, uint8_t cmd, uint8_t* val) noexcept {
    auto rc = register_write(Register::OTP_MTP_OTP_ADDR, addr);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    rc = register_write(Register::OTP_MTP_OTP_CMD, cmd);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    // Wait OTP_MTP_OTP_STATUS == 0 (bounded; PX4 spins forever).
    constexpr uint32_t timeout_us = 1'000;
    constexpr uint32_t step_us    = 1;
    uint32_t elapsed = 0;
    uint8_t  otp_status = 0xFF;
    while (elapsed < timeout_us) {
        rc = register_read(Register::OTP_MTP_OTP_STATUS, &otp_status, 1);
        if (rc != jihad::hal::HalStatus::OK) return rc;
        if (otp_status == 0) break;
        cfg_.delay_us(step_us);
        elapsed += step_us;
    }
    if (otp_status != 0) {
        return jihad::hal::HalStatus::TIMEOUT;
    }
    return register_read(Register::OTP_MTP_RD_DATA, val, 1);
}

jihad::hal::HalStatus
Icp201xxDriver::otp_bootup() noexcept {
    // B2 silicon: OTP cookbook is hard-wired; nothing to do.
    if (silicon_ver_ == kVersionB2) {
        return jihad::hal::HalStatus::OK;
    }

    // Already-booted check: bit 0 of OTP_STATUS2 is sticky.
    uint8_t boot_status = 0;
    auto rc = register_read(Register::OTP_MTP_OTP_STATUS2, &boot_status, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    if (boot_status & 0x01) {
        return jihad::hal::HalStatus::OK;
    }

    ++counters_.otp_boot_runs;

    // Activate OTP power domain.
    rc = mode_select(0x04);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    cfg_.delay_us(4'000);

    // Unlock + enable OTP.
    rc = register_write(Register::MASTER_LOCK, 0x1F);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    uint8_t reg_value = 0;
    rc = register_read(Register::OTP_MTP_OTP_CFG1, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value |= 0x03;
    rc = register_write(Register::OTP_MTP_OTP_CFG1, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    cfg_.delay_us(10);

    // Toggle OTP reset pin.
    rc = register_read(Register::OTP_DEBUG2, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value |= (1u << 7);
    rc = register_write(Register::OTP_DEBUG2, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    cfg_.delay_us(10);

    rc = register_read(Register::OTP_DEBUG2, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value &= ~(1u << 7);
    rc = register_write(Register::OTP_DEBUG2, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    cfg_.delay_us(10);

    // Program redundant read.
    rc = register_write(Register::OTP_MTP_MRA_LSB, 0x04); if (rc != jihad::hal::HalStatus::OK) return rc;
    rc = register_write(Register::OTP_MTP_MRA_MSB, 0x04); if (rc != jihad::hal::HalStatus::OK) return rc;
    rc = register_write(Register::OTP_MTP_MRB_LSB, 0x21); if (rc != jihad::hal::HalStatus::OK) return rc;
    rc = register_write(Register::OTP_MTP_MRB_MSB, 0x20); if (rc != jihad::hal::HalStatus::OK) return rc;
    rc = register_write(Register::OTP_MTP_MR_LSB,  0x10); if (rc != jihad::hal::HalStatus::OK) return rc;
    rc = register_write(Register::OTP_MTP_MR_MSB,  0x80); if (rc != jihad::hal::HalStatus::OK) return rc;

    // Read offset / gain / Hfosc trims.
    uint8_t offset = 0, gain = 0, hfosc = 0;
    auto rc1 = read_otp_data_(0xF8, 0x10, &offset);
    auto rc2 = read_otp_data_(0xF9, 0x10, &gain);
    auto rc3 = read_otp_data_(0xFA, 0x10, &hfosc);
    cfg_.delay_us(10);
    if (rc1 != jihad::hal::HalStatus::OK || rc2 != jihad::hal::HalStatus::OK ||
        rc3 != jihad::hal::HalStatus::OK) {
        return jihad::hal::HalStatus::BUS_ERROR;
    }

    // Apply trims.
    rc = register_read(Register::TRIM1_MSB, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value = (reg_value & ~0x3F) | (offset & 0x3F);
    rc = register_write(Register::TRIM1_MSB, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    rc = register_read(Register::TRIM2_MSB, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value = (reg_value & ~0x70) | ((gain & 0x07) << 4);
    rc = register_write(Register::TRIM2_MSB, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    rc = register_read(Register::TRIM2_LSB, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value = (reg_value & ~0x7F) | (hfosc & 0x7F);
    rc = register_write(Register::TRIM2_LSB, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    cfg_.delay_us(10);

    // Mark boot-done.
    rc = register_read(Register::OTP_MTP_OTP_STATUS2, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value |= 0x01;
    rc = register_write(Register::OTP_MTP_OTP_STATUS2, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    // Disable OTP, lock master, return to standby.
    rc = register_read(Register::OTP_MTP_OTP_CFG1, &reg_value, 1);
    if (rc != jihad::hal::HalStatus::OK) return rc;
    reg_value &= ~0x03;
    rc = register_write(Register::OTP_MTP_OTP_CFG1, reg_value);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    rc = register_write(Register::MASTER_LOCK, 0x00);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    rc = mode_select(0x00);
    if (rc != jihad::hal::HalStatus::OK) return rc;

    cfg_.delay_us(10'000);
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Icp201xxDriver::configure() noexcept {
    // PX4 STATE::CONFIG layout (single byte to MODE_SELECT):
    //   bits[7:5] = op_mode
    //   bit  4    = forced_meas_trigger    (0 = standby — JIHAD always 0)
    //   bit  3    = meas_mode              (1 = continuous — JIHAD always 1)
    //   bit  2    = power_mode             (0 = NORMAL — JIHAD always 0)
    //   bits[1:0] = fifo_readout_mode      (0 = pres+temp — JIHAD always 0)
    constexpr uint8_t kForcedMeasTrigger = 0;   // STAY_IN_STANDBY
    constexpr uint8_t kMeasModeContinuous = 1;
    constexpr uint8_t kPowerModeNormal = 0;
    constexpr uint8_t kFifoReadoutPresTemp = 0;

    const uint8_t op_mode_bits = static_cast<uint8_t>(cfg_.op_mode);
    const uint8_t reg_value =
          static_cast<uint8_t>((op_mode_bits        & 0x07) << 5)
        | static_cast<uint8_t>((kForcedMeasTrigger  & 0x01) << 4)
        | static_cast<uint8_t>((kMeasModeContinuous & 0x01) << 3)
        | static_cast<uint8_t>((kPowerModeNormal    & 0x01) << 2)
        | static_cast<uint8_t>( kFifoReadoutPresTemp & 0x03);

    auto rc = mode_select(reg_value);
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.configure_failures;
        return rc;
    }
    return jihad::hal::HalStatus::OK;
}

// ─── Synchronous bring-up ─────────────────────────────────────────────
jihad::hal::HalStatus
Icp201xxDriver::init() {
    initialised_ = false;

    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }

    auto rc = probe();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    rc = reset();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    rc = otp_bootup();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    rc = configure();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    cfg_.delay_us(50'000);   // 50 ms — match PX4 STATE::CONFIG schedule

    // FIR settling: discard the first 14 packets then flush. PX4 polls
    // FIFO_FILL until ≥ 14 packets accumulate; JIHAD does the same but
    // bounded by total elapsed time so a hung chip cannot deadlock init().
    constexpr uint32_t kSettlingTotalUs = 500'000;   // 500 ms ceiling
    uint32_t elapsed = 0;
    uint8_t  fifo_fill = 0;
    while (elapsed < kSettlingTotalUs) {
        cfg_.delay_us(10'000);
        elapsed += 10'000;
        rc = register_read(Register::FIFO_FILL, &fifo_fill, 1);
        if (rc != jihad::hal::HalStatus::OK) return rc;
        fifo_fill &= 0x1F;
        if (fifo_fill >= 14) break;
    }
    (void)flush_fifo();

    initialised_ = true;
    return jihad::hal::HalStatus::OK;
}

// ─── FIFO sample read ────────────────────────────────────────────────
Icp201xxDriver::SampleResult
Icp201xxDriver::sample_once() noexcept {
    SampleResult out{};
    if (!initialised_) {
        out.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return out;
    }

    uint8_t fifo_fill = 0;
    auto rc = register_read(Register::FIFO_FILL, &fifo_fill, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        out.status = rc;
        ++counters_.reads_failed;
        return out;
    }
    fifo_fill &= 0x1F;
    if (fifo_fill == 0) {
        ++counters_.fifo_empty_reads;
        out.status = jihad::hal::HalStatus::OK;   // not a hard error
        return out;
    }
    if (fifo_fill > 16) {
        ++counters_.reads_failed;
        out.status = jihad::hal::HalStatus::OVERFLOW_ERR;
        return out;
    }

    uint8_t fifo_data[96] = {0};
    const std::size_t bytes_to_read = static_cast<std::size_t>(fifo_fill) * 2 * 3;
    rc = register_read(Register::FIFO_BASE, fifo_data, bytes_to_read);
    if (rc != jihad::hal::HalStatus::OK) {
        out.status = rc;
        ++counters_.reads_failed;
        return out;
    }

    double pressure_kpa_sum = 0.0;
    double temperature_c_sum = 0.0;

    for (uint8_t i = 0; i < fifo_fill; ++i) {
        const std::size_t base = static_cast<std::size_t>(i) * 6;

        int32_t press_raw = static_cast<int32_t>(
            ((static_cast<int32_t>(fifo_data[base + 2]) & 0x0F) << 16) |
            (static_cast<int32_t>(fifo_data[base + 1]) << 8)           |
             static_cast<int32_t>(fifo_data[base + 0]));
        press_raw = sign_extend_20_(press_raw);

        int32_t temp_raw = static_cast<int32_t>(
            ((static_cast<int32_t>(fifo_data[base + 5]) & 0x0F) << 16) |
            (static_cast<int32_t>(fifo_data[base + 4]) << 8)           |
             static_cast<int32_t>(fifo_data[base + 3]));
        temp_raw = sign_extend_20_(temp_raw);

        // Datasheet conversions:
        //   P_kPa = (POUT / 2^17) * 40 + 70
        //   T_C   = (TOUT / 2^18) * 65 + 25
        pressure_kpa_sum +=
            (static_cast<double>(press_raw) * PRESSURE_FULL_SCALE_KPA / PRESSURE_DENOM)
            + PRESSURE_FIXED_OFFSET_KPA;
        temperature_c_sum +=
            (static_cast<double>(temp_raw) * TEMPERATURE_FULL_SCALE_C / TEMPERATURE_DENOM)
            + TEMPERATURE_FIXED_OFFSET_C;
    }

    const double n = static_cast<double>(fifo_fill);
    out.pressure_pa   = (pressure_kpa_sum / n) * KPA_TO_PA;
    out.temperature_c = temperature_c_sum / n;
    out.packets_read  = fifo_fill;
    out.status        = jihad::hal::HalStatus::OK;
    ++counters_.reads_ok;
    return out;
}

jihad::hal::BaroSample
Icp201xxDriver::read() {
    jihad::hal::BaroSample s{};
    if (!initialised_) {
        s.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return s;
    }
    auto r = sample_once();
    s.pressure_pa   = r.pressure_pa;
    s.temperature_c = r.temperature_c;
    s.altitude_m    = 0.0;          // ISA conversion left to caller / EKF
    s.timestamp_us  = 0;            // populated by the runtime scheduler
    if (r.status == jihad::hal::HalStatus::OK && r.packets_read > 0U) {
        s.sample_count = jihad::hal::next_sample_count(sample_count_);
    } else {
        // Empty FIFO is a cached/no-new-sample observation.  Preserve the
        // identity so the runtime cannot mistake zero-valued fields for a
        // fresh pressure conversion.
        s.sample_count = sample_count_;
    }
    s.status        = r.status;
    return s;
}

}  // namespace jihad::drivers::icp201xx
