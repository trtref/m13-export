// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/bmi088/bmi088_driver.cpp
// @req SR-DRV-001, SR-DRV-002
//
// Adapted from PX4-Autopilot src/drivers/imu/bosch/bmi088/
// {BMI088_Accelerometer.cpp, BMI088_Gyroscope.cpp}
// (BSD-3 © 2020-2021 PX4 Development Team). See header for full
// provenance.

#include "bmi088_driver.hpp"

#include <cstring>

namespace jihad::drivers::bmi088 {

using jihad::hal::HalStatus;
using jihad::hal::ImuSample;

namespace {

// ─────────────────────────────────────────────────────────────────────
// SPI primitives — single-byte and burst variants for **gyro** chip.
// The gyro chip follows the standard "address byte then data byte(s)"
// protocol; no dummy byte.
// ─────────────────────────────────────────────────────────────────────
HalStatus gyro_spi_read_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t& out) noexcept {
    uint8_t tx[2] { static_cast<uint8_t>(reg | kDirRead), 0 };
    uint8_t rx[2] { 0, 0 };
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, sizeof(tx));
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    if (rc2 != HalStatus::OK) return rc2;
    out = rx[1];
    return HalStatus::OK;
}

HalStatus gyro_spi_write_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t value) noexcept {
    uint8_t tx[2] { static_cast<uint8_t>(reg & 0x7F), value };
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, nullptr, sizeof(tx));
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

HalStatus gyro_spi_read_burst(jihad::hal::ISpi& bus, uint8_t start_reg,
                              uint8_t* rx, std::size_t total_len) noexcept {
    if (total_len == 0 || total_len > 64) {
        return HalStatus::INVALID_PARAM;
    }
    uint8_t tx[64] {};
    tx[0] = static_cast<uint8_t>(start_reg | kDirRead);
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, total_len);
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

// ─────────────────────────────────────────────────────────────────────
// SPI primitives — **accel** chip. Datasheet §"SPI Interface" §6.1.2:
// "On read requests, the host receives a dummy byte after the address
//  byte. The actual data follows the dummy byte." JIHAD preserves the
// quirk by issuing one extra clock cycle (1 dummy byte) between the
// address echo and the first data byte.
//
// Layout for a 1-byte read:    tx[3] = {addr|DIR_READ, 0, 0}, rx[2] valid.
// Layout for an N-byte burst:  tx[2+N] = {addr|DIR_READ, 0, 0, ..., 0},
//                              rx[0]=cmd echo, rx[1]=dummy, rx[2..1+N]=data.
// ─────────────────────────────────────────────────────────────────────
HalStatus accel_spi_read_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t& out) noexcept {
    uint8_t tx[3] { static_cast<uint8_t>(reg | kDirRead), 0, 0 };
    uint8_t rx[3] { 0, 0, 0 };
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, sizeof(tx));
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    if (rc2 != HalStatus::OK) return rc2;
    out = rx[2];   // rx[0] = cmd echo, rx[1] = dummy, rx[2] = data
    return HalStatus::OK;
}

HalStatus accel_spi_write_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t value) noexcept {
    // Writes have no dummy byte — just address + payload.
    uint8_t tx[2] { static_cast<uint8_t>(reg & 0x7F), value };
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, nullptr, sizeof(tx));
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

HalStatus accel_spi_read_burst(jihad::hal::ISpi& bus, uint8_t start_reg,
                               uint8_t* rx, std::size_t total_len) noexcept {
    // total_len = 2 + n_data_bytes (cmd echo + dummy + data).
    if (total_len < 3 || total_len > 64) {
        return HalStatus::INVALID_PARAM;
    }
    uint8_t tx[64] {};
    tx[0] = static_cast<uint8_t>(start_reg | kDirRead);
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, total_len);
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

}  // namespace

void delay_us_noop(uint32_t /*microseconds*/) noexcept {}

// ─── Construction ────────────────────────────────────────────────────
Bmi088Driver::Bmi088Driver(const Bmi088Config& cfg) noexcept
    : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Bmi088Driver::name() const {
    return "bmi088";
}

// ─── Register I/O — accel ────────────────────────────────────────────
uint8_t Bmi088Driver::register_read_accel(accel::Register reg) noexcept {
    if (cfg_.accel_spi == nullptr) return 0;
    uint8_t v = 0;
    (void)accel_spi_read_one(*cfg_.accel_spi, reg_addr(reg), v);
    return v;
}

void Bmi088Driver::register_write_accel(accel::Register reg, uint8_t value) noexcept {
    if (cfg_.accel_spi == nullptr) return;
    (void)accel_spi_write_one(*cfg_.accel_spi, reg_addr(reg), value);
}

// ─── Register I/O — gyro ─────────────────────────────────────────────
uint8_t Bmi088Driver::register_read_gyro(gyro::Register reg) noexcept {
    if (cfg_.gyro_spi == nullptr) return 0;
    uint8_t v = 0;
    (void)gyro_spi_read_one(*cfg_.gyro_spi, reg_addr(reg), v);
    return v;
}

void Bmi088Driver::register_write_gyro(gyro::Register reg, uint8_t value) noexcept {
    if (cfg_.gyro_spi == nullptr) return;
    (void)gyro_spi_write_one(*cfg_.gyro_spi, reg_addr(reg), value);
}

// ─── Probe ───────────────────────────────────────────────────────────
bool Bmi088Driver::probe_accel() noexcept {
    if (cfg_.accel_spi == nullptr) return false;
    // PX4: accel SPI requires a "dummy read" of CHIP_ID first to switch
    // the chip out of I²C-protocol interpretation into SPI mode. Then
    // the real read returns the actual ID.
    (void)register_read_accel(accel::Register::ACC_CHIP_ID);
    const uint8_t id = register_read_accel(accel::Register::ACC_CHIP_ID);
    if (id == accel::kId088) return true;
    if (cfg_.accept_bmi090l && id == accel::kId090L) return true;
    ++counters_.accel_bad_chip_id;
    return false;
}

bool Bmi088Driver::probe_gyro() noexcept {
    if (cfg_.gyro_spi == nullptr) return false;
    const uint8_t id = register_read_gyro(gyro::Register::GYRO_CHIP_ID);
    if (id == gyro::kId) return true;
    ++counters_.gyro_bad_chip_id;
    return false;
}

// ─── Soft reset ──────────────────────────────────────────────────────
bool Bmi088Driver::soft_reset_accel() noexcept {
    if (cfg_.accel_spi == nullptr) return false;
    ++counters_.accel_reset_attempts;
    register_write_accel(accel::Register::ACC_SOFTRESET, accel::kSoftResetMagic);
    cfg_.delay_us(kAccelSoftResetDelayUs);
    // PX4: after accel soft-reset the chip falls back to I²C-mode
    // interpretation. A dummy SPI read of ACC_CHIP_ID re-arms SPI.
    (void)register_read_accel(accel::Register::ACC_CHIP_ID);
    return true;
}

bool Bmi088Driver::soft_reset_gyro() noexcept {
    if (cfg_.gyro_spi == nullptr) return false;
    ++counters_.gyro_reset_attempts;
    register_write_gyro(gyro::Register::GYRO_SOFTRESET, gyro::kSoftResetMagic);
    cfg_.delay_us(kGyroSoftResetDelayUs);
    return true;
}

// ─── Accel wake (suspend → active) ───────────────────────────────────
bool Bmi088Driver::wake_accel() noexcept {
    if (cfg_.accel_spi == nullptr) return false;
    register_write_accel(accel::Register::ACC_PWR_CONF, accel::acc_pwr_active);
    cfg_.delay_us(kAccelWakeDelayUs);
    register_write_accel(accel::Register::ACC_PWR_CTRL, accel::acc_enable);
    cfg_.delay_us(kAccelWakeDelayUs);

    const uint8_t pwr_conf = register_read_accel(accel::Register::ACC_PWR_CONF);
    const uint8_t pwr_ctrl = register_read_accel(accel::Register::ACC_PWR_CTRL);
    return (pwr_conf == accel::acc_pwr_active) && (pwr_ctrl == accel::acc_enable);
}

// ─── Configure — accel range + ODR ───────────────────────────────────
bool Bmi088Driver::configure_accel() noexcept {
    if (cfg_.accel_spi == nullptr) return false;
    const uint8_t range_val = accel::acc_range_24g;
    const uint8_t conf_val  = static_cast<uint8_t>(accel::acc_bwp_Normal |
                                                   accel::acc_odr_1600);
    register_write_accel(accel::Register::ACC_RANGE, range_val);
    register_write_accel(accel::Register::ACC_CONF,  conf_val);

    const bool ok = (register_read_accel(accel::Register::ACC_RANGE) == range_val)
                 && (register_read_accel(accel::Register::ACC_CONF)  == conf_val);
    if (!ok) {
        ++counters_.accel_configure_failures;
    }
    return ok;
}

// ─── Configure — gyro range + bandwidth ──────────────────────────────
bool Bmi088Driver::configure_gyro() noexcept {
    if (cfg_.gyro_spi == nullptr) return false;
    const uint8_t range_val = gyro::gyro_range_2000_dps;
    const uint8_t bw_val    = gyro::gyro_bw_2000_532_Hz;
    register_write_gyro(gyro::Register::GYRO_RANGE,     range_val);
    register_write_gyro(gyro::Register::GYRO_BANDWIDTH, bw_val);

    const bool ok = (register_read_gyro(gyro::Register::GYRO_RANGE)     == range_val)
                 && (register_read_gyro(gyro::Register::GYRO_BANDWIDTH) == bw_val);
    if (!ok) {
        ++counters_.gyro_configure_failures;
    }
    return ok;
}

// ─── Synchronous bring-up ────────────────────────────────────────────
HalStatus Bmi088Driver::init() {
    initialised_  = false;
    sample_count_ = 0;
    if (cfg_.accel_spi == nullptr || cfg_.gyro_spi == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }

    // Accel side: probe → reset → wake → configure.
    if (!probe_accel()) {
        return HalStatus::DEVICE_ABSENT;
    }
    if (!soft_reset_accel()) {
        return HalStatus::BUS_ERROR;
    }
    if (!wake_accel()) {
        return HalStatus::BUS_ERROR;
    }
    if (!configure_accel()) {
        return HalStatus::BUS_ERROR;
    }

    // Gyro side: probe → reset → configure (gyro powers up in normal
    // mode by default; no wake step needed).
    if (!probe_gyro()) {
        return HalStatus::DEVICE_ABSENT;
    }
    if (!soft_reset_gyro()) {
        return HalStatus::BUS_ERROR;
    }
    if (!configure_gyro()) {
        return HalStatus::BUS_ERROR;
    }

    initialised_ = true;
    return HalStatus::OK;
}

// ─── Burst read helpers ──────────────────────────────────────────────
HalStatus Bmi088Driver::accel_burst_read_(accel::Register start,
                                         uint8_t* dst,
                                         std::size_t n_data_bytes) noexcept {
    // PX4 accel burst: total_len = 2 (cmd echo + dummy) + n_data_bytes.
    if (cfg_.accel_spi == nullptr) return HalStatus::INVALID_PARAM;
    uint8_t rx[16] {};
    const std::size_t total = 2 + n_data_bytes;
    if (total > sizeof(rx)) return HalStatus::INVALID_PARAM;
    auto rc = accel_spi_read_burst(*cfg_.accel_spi, reg_addr(start), rx, total);
    if (rc != HalStatus::OK) return rc;
    std::memcpy(dst, rx + 2, n_data_bytes);
    return HalStatus::OK;
}

HalStatus Bmi088Driver::gyro_burst_read_(gyro::Register start,
                                        uint8_t* dst,
                                        std::size_t n_data_bytes) noexcept {
    if (cfg_.gyro_spi == nullptr) return HalStatus::INVALID_PARAM;
    uint8_t rx[16] {};
    const std::size_t total = 1 + n_data_bytes;
    if (total > sizeof(rx)) return HalStatus::INVALID_PARAM;
    auto rc = gyro_spi_read_burst(*cfg_.gyro_spi, reg_addr(start), rx, total);
    if (rc != HalStatus::OK) return rc;
    std::memcpy(dst, rx + 1, n_data_bytes);
    return HalStatus::OK;
}

// ─── Sample ──────────────────────────────────────────────────────────
ImuSample Bmi088Driver::read() {
    ImuSample sample{};
    if (!initialised_) {
        sample.status = HalStatus::NOT_INITIALIZED;
        return sample;
    }
    if (cfg_.accel_spi == nullptr || cfg_.gyro_spi == nullptr) {
        sample.status = HalStatus::INVALID_PARAM;
        return sample;
    }

    // Read 6-byte accel data window (ACC_X_LSB..ACC_Z_MSB).
    uint8_t accel_buf[6] {};
    auto rc_a = accel_burst_read_(accel::Register::ACC_X_LSB, accel_buf, sizeof(accel_buf));
    if (rc_a != HalStatus::OK) {
        ++counters_.accel_reads_failed;
        sample.status = rc_a;
        return sample;
    }

    // Read 6-byte gyro data window (RATE_X_LSB..RATE_Z_MSB).
    uint8_t gyro_buf[6] {};
    auto rc_g = gyro_burst_read_(gyro::Register::RATE_X_LSB, gyro_buf, sizeof(gyro_buf));
    if (rc_g != HalStatus::OK) {
        ++counters_.gyro_reads_failed;
        sample.status = rc_g;
        return sample;
    }

    // Read temperature from accel chip (2 bytes).
    uint8_t temp_buf[2] {};
    auto rc_t = accel_burst_read_(accel::Register::TEMP_MSB, temp_buf, sizeof(temp_buf));
    if (rc_t != HalStatus::OK) {
        // Temperature failure is non-fatal — leave temp at 0.
        ++counters_.accel_reads_failed;
    }

    // Parse.
    const int16_t ax = combine_le(accel_buf[0], accel_buf[1]);
    const int16_t ay = combine_le(accel_buf[2], accel_buf[3]);
    const int16_t az = combine_le(accel_buf[4], accel_buf[5]);
    const int16_t gx = combine_le(gyro_buf[0],  gyro_buf[1]);
    const int16_t gy = combine_le(gyro_buf[2],  gyro_buf[3]);
    const int16_t gz = combine_le(gyro_buf[4],  gyro_buf[5]);
    // Datasheet temp: 11-bit signed value = (TEMP_MSB << 3) | (TEMP_LSB >> 5).
    int16_t raw_temp = static_cast<int16_t>(
        (static_cast<int16_t>(static_cast<int8_t>(temp_buf[0])) << 3) |
        (temp_buf[1] >> 5));
    // Sign-extend the 11-bit value if needed.
    if (raw_temp & 0x0400) {
        raw_temp |= static_cast<int16_t>(0xF800);
    }

    sample.accel_m_s2[0] = accel_raw_to_ms2(ax);
    sample.accel_m_s2[1] = accel_raw_to_ms2(ay);
    sample.accel_m_s2[2] = accel_raw_to_ms2(az);
    sample.gyro_rad_s[0] = gyro_raw_to_rad_s(gx);
    sample.gyro_rad_s[1] = gyro_raw_to_rad_s(gy);
    sample.gyro_rad_s[2] = gyro_raw_to_rad_s(gz);
    sample.temperature_c = temp_raw_to_c(raw_temp);
    sample.timestamp_us  = 0;
    sample.sample_count  = jihad::hal::next_sample_count(sample_count_);
    sample.status        = HalStatus::OK;
    ++counters_.accel_reads_ok;
    ++counters_.gyro_reads_ok;
    return sample;
}

}  // namespace jihad::drivers::bmi088
