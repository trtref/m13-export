// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/icm45686/icm45686_driver.cpp
// @req SR-DRV-001, SR-DRV-002
//
// Adapted from PX4-Autopilot src/drivers/imu/invensense/icm45686/ICM45686.cpp
// (BSD-3 © 2023 PX4 Development Team). See header for full provenance.
//
// JIHAD adaptation: register-polling path (no FIFO) for parity with
// R2.3.1 ICM-42688-P. Bring-up sequence (probe → soft reset → wait →
// wake accel+gyro → configure) preserved verbatim against PX4.

#include "icm45686_driver.hpp"

#include <cstring>

namespace jihad::drivers::icm45686 {

using jihad::hal::HalStatus;
using jihad::hal::ImuSample;

namespace {

// SPI transaction helpers — same shape as ICM-42688-P. The chip uses
// MSB-first protocol with DIR_READ (0x80) bit at the high address bit.

inline HalStatus spi_read_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t& out) noexcept {
    uint8_t tx[2] { static_cast<uint8_t>(reg | kDirRead), 0 };
    uint8_t rx[2] { 0, 0 };
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, sizeof(tx));
    }
    HalStatus rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    if (rc2 != HalStatus::OK) return rc2;
    out = rx[1];
    return HalStatus::OK;
}

inline HalStatus spi_write_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t value) noexcept {
    uint8_t tx[2] { static_cast<uint8_t>(reg & 0x7F), value };
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, nullptr, sizeof(tx));
    }
    HalStatus rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

// Burst read N bytes starting at `start_reg` with DIR_READ bit set.
// rx[0] is the command-byte echo (not meaningful); samples start at
// rx[1]. Caller-allocated buffer must be n_bytes_total long.
inline HalStatus spi_read_burst(jihad::hal::ISpi& bus, uint8_t start_reg,
                                uint8_t* rx, std::size_t n_bytes_total) noexcept {
    if (n_bytes_total == 0 || n_bytes_total > 64) {
        return HalStatus::INVALID_PARAM;
    }
    uint8_t tx[64] {};
    tx[0] = static_cast<uint8_t>(start_reg | kDirRead);
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, n_bytes_total);
    }
    HalStatus rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

}  // namespace

void delay_us_noop(uint32_t /*microseconds*/, void * /*user*/) noexcept {
    // intentionally empty — used by host unit tests
}

// ─── Construction ────────────────────────────────────────────────────
Icm45686Driver::Icm45686Driver(const Icm45686Config& cfg) noexcept
    : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Icm45686Driver::name() const {
    return "icm45686";
}

// ─── Low-level register I/O ──────────────────────────────────────────
uint8_t Icm45686Driver::register_read(Register::BANK_0 reg) noexcept {
    if (cfg_.spi == nullptr) return 0;
    uint8_t v = 0;
    (void)spi_read_one(*cfg_.spi, reg_addr(reg), v);
    return v;
}

void Icm45686Driver::register_write(Register::BANK_0 reg, uint8_t value) noexcept {
    if (cfg_.spi == nullptr) return;
    (void)spi_write_one(*cfg_.spi, reg_addr(reg), value);
}

// ─── Probe ───────────────────────────────────────────────────────────
bool Icm45686Driver::probe() noexcept {
    if (cfg_.spi == nullptr) {
        return false;
    }
    // PX4 retries 3× on a freshly-powered chip — same pattern here.
    for (int i = 0; i < 3; ++i) {
        const uint8_t whoami = register_read(Register::BANK_0::WHO_AM_I);
        if (whoami == kExpectedWhoami) {
            return true;
        }
    }
    ++counters_.bad_whoami;
    return false;
}

// ─── Soft reset + POR wait ───────────────────────────────────────────
bool Icm45686Driver::soft_reset() noexcept {
    if (cfg_.spi == nullptr) return false;
    ++counters_.reset_attempts;
    // ICM-45686-specific: SOFT_RST lives in REG_MISC2 (0x7F) bit 1
    // (vs ICM-42688-P's DEVICE_CONFIG bit 0).
    register_write(Register::BANK_0::REG_MISC2, REG_MISC2_BIT::REG_MISC2_SOFT_RST);
    cfg_.delay_us(kSoftResetDelayUs, cfg_.delay_user);
    return true;
}

bool Icm45686Driver::wait_for_reset(uint32_t timeout_ms) noexcept {
    // PX4 STATE::WAIT_FOR_RESET checks: WHOAMI matches AND
    // (REG_MISC2 & SOFT_RST) == 0. JIHAD bounds the poll budget so a
    // wedged chip cannot deadlock the boot path.
    const uint32_t budget_us = timeout_ms * 1000;
    uint32_t elapsed_us = 0;
    while (elapsed_us < budget_us) {
        const uint8_t whoami = register_read(Register::BANK_0::WHO_AM_I);
        const uint8_t misc2  = register_read(Register::BANK_0::REG_MISC2);
        if (whoami == kExpectedWhoami
            && (misc2 & REG_MISC2_BIT::REG_MISC2_SOFT_RST) == 0) {
            return true;
        }
        cfg_.delay_us(kResetPollStepUs, cfg_.delay_user);
        elapsed_us += kResetPollStepUs;
    }
    ++counters_.reset_timeouts;
    return false;
}

// ─── Wake accel + gyro ───────────────────────────────────────────────
bool Icm45686Driver::wake_accel_gyro() noexcept {
    if (cfg_.spi == nullptr) return false;
    // PX4: PWR_MGMT0 ← GYRO_MODE_LOW_NOISE | ACCEL_MODE_LOW_NOISE.
    const uint8_t wake = PWR_MGMT0_BIT::PWR_GYRO_MODE_LOW_NOISE |
                         PWR_MGMT0_BIT::PWR_ACCEL_MODE_LOW_NOISE;
    register_write(Register::BANK_0::PWR_MGMT0, wake);
    cfg_.delay_us(kPowerUpDelayUs, cfg_.delay_user); // 30 ms gyro start-up
    // Verify the write landed.
    const uint8_t read_back = register_read(Register::BANK_0::PWR_MGMT0);
    return (read_back & wake) == wake;
}

// ─── Apply range + ODR ───────────────────────────────────────────────
bool Icm45686Driver::configure() noexcept {
    if (cfg_.spi == nullptr) return false;
    const uint8_t odr_bits = odr_to_bits(cfg_.odr);

    // GYRO_CONFIG0 ← ±4000 dps (FS=0) | configured ODR.
    // ACCEL_CONFIG0 ← ±32 g (FS=0) | configured ODR.
    // FS=0 means "set bits = 0" (the wider ranges use the all-zero
    // pattern in the upper nibble per datasheet). The lower 3 bits
    // hold ODR.
    const uint8_t gyro_cfg  = static_cast<uint8_t>(odr_bits & 0x0F);
    const uint8_t accel_cfg = static_cast<uint8_t>(odr_bits & 0x0F);

    register_write(Register::BANK_0::GYRO_CONFIG0,  gyro_cfg);
    register_write(Register::BANK_0::ACCEL_CONFIG0, accel_cfg);

    // Verify both registers.
    const uint8_t read_gyro  = register_read(Register::BANK_0::GYRO_CONFIG0);
    const uint8_t read_accel = register_read(Register::BANK_0::ACCEL_CONFIG0);
    const bool ok = (read_gyro  == gyro_cfg) && (read_accel == accel_cfg);
    if (!ok) {
        ++counters_.configure_failures;
    }
    return ok;
}

// ─── Synchronous bring-up ────────────────────────────────────────────
HalStatus Icm45686Driver::init() {
    initialised_  = false;
    sample_count_ = 0;
    if (cfg_.spi == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }

    if (!probe()) {
        return HalStatus::DEVICE_ABSENT;
    }
    if (!soft_reset()) {
        return HalStatus::BUS_ERROR;
    }
    // PX4 budgets ~100 ms for the reset; JIHAD allows the caller to
    // override but defaults to a slice of the init budget.
    const uint32_t reset_budget_ms = (cfg_.init_budget_ms > 100) ? 100 : cfg_.init_budget_ms;
    if (!wait_for_reset(reset_budget_ms)) {
        return HalStatus::TIMEOUT;
    }
    if (!wake_accel_gyro()) {
        return HalStatus::BUS_ERROR;
    }
    if (!configure()) {
        return HalStatus::BUS_ERROR;
    }

    initialised_ = true;
    return HalStatus::OK;
}

// ─── Sample (14-byte burst → parse → engineering units) ─────────────
ImuSample Icm45686Driver::read() {
    ImuSample sample{};
    if (!initialised_ || cfg_.spi == nullptr) {
        sample.status = HalStatus::NOT_INITIALIZED;
        return sample;
    }

    uint8_t rx[1 + kDataWindowBytes] {};   // [cmd echo] + 14 data bytes
    auto rc = spi_read_burst(*cfg_.spi, kDataWindowStart, rx, sizeof(rx));
    if (rc != HalStatus::OK) {
        ++counters_.reads_failed;
        sample.status = rc;
        return sample;
    }

    // Layout in rx[1..14]:
    //   [1..2]   ACCEL X (hi, lo)
    //   [3..4]   ACCEL Y
    //   [5..6]   ACCEL Z
    //   [7..8]   GYRO  X
    //   [9..10]  GYRO  Y
    //   [11..12] GYRO  Z
    //   [13..14] TEMP
    const int16_t raw_ax   = combine_be(rx[1],  rx[2]);
    const int16_t raw_ay   = combine_be(rx[3],  rx[4]);
    const int16_t raw_az   = combine_be(rx[5],  rx[6]);
    const int16_t raw_gx   = combine_be(rx[7],  rx[8]);
    const int16_t raw_gy   = combine_be(rx[9],  rx[10]);
    const int16_t raw_gz   = combine_be(rx[11], rx[12]);
    const int16_t raw_temp = combine_be(rx[13], rx[14]);

    sample.accel_m_s2[0] = static_cast<double>(raw_ax) * kAccelLsbToG * kGToMs2;
    sample.accel_m_s2[1] = static_cast<double>(raw_ay) * kAccelLsbToG * kGToMs2;
    sample.accel_m_s2[2] = static_cast<double>(raw_az) * kAccelLsbToG * kGToMs2;
    sample.gyro_rad_s[0] = static_cast<double>(raw_gx) * kGyroLsbToDps * kDpsToRad;
    sample.gyro_rad_s[1] = static_cast<double>(raw_gy) * kGyroLsbToDps * kDpsToRad;
    sample.gyro_rad_s[2] = static_cast<double>(raw_gz) * kGyroLsbToDps * kDpsToRad;
    sample.temperature_c = static_cast<double>(raw_temp) / kTempSensitivityLsbPerC + kTempOffsetC;
    sample.timestamp_us  = 0;
    sample.sample_count  = jihad::hal::next_sample_count(sample_count_);
    sample.status        = HalStatus::OK;
    ++counters_.reads_ok;
    return sample;
}

}  // namespace jihad::drivers::icm45686
