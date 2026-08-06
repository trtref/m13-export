// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/dps310/dps310_driver.cpp
// @req SR-DRV-004, SR-DRV-007, SR-DRV-BARO-DPS310-001
//
// Adapted from PX4-Autopilot src/drivers/barometer/dps310/DPS310.cpp
// (BSD-3 © 2019 PX4 Development Team). See header for full provenance.

#include "dps310_driver.hpp"

#include <cmath>
#include <cstring>

namespace jihad::drivers::dps310 {

using jihad::hal::HalStatus;
using jihad::hal::BaroSample;

void delay_us_noop(uint32_t /*microseconds*/) noexcept {}

// ─────────────────────────────────────────────────────────────────────
Dps310Driver::Dps310Driver(const Dps310Config& cfg) noexcept : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
    if (cfg_.sea_level_pa <= 0.0) {
        cfg_.sea_level_pa = kSeaLevelPressurePa;
    }
}

const char* Dps310Driver::name() const {
    return "dps310";
}

// ─────────────────────────────────────────────────────────────────────
// Register helpers.
// ─────────────────────────────────────────────────────────────────────
uint8_t Dps310Driver::register_read_(Register reg) noexcept {
    if (cfg_.i2c == nullptr) {
        last_status_ = HalStatus::NOT_INITIALIZED;
        return 0;
    }
    uint8_t v = 0;
    auto rc = cfg_.i2c->read_register(static_cast<uint8_t>(reg), &v, 1);
    last_status_ = rc;
    return (rc == HalStatus::OK) ? v : 0;
}

void Dps310Driver::register_write_(Register reg, uint8_t value) noexcept {
    if (cfg_.i2c == nullptr) return;
    (void)cfg_.i2c->write_register(static_cast<uint8_t>(reg), &value, 1);
}

HalStatus Dps310Driver::burst_read_(Register start, uint8_t* dst,
                                     std::size_t n) noexcept {
    if (cfg_.i2c == nullptr) return HalStatus::NOT_INITIALIZED;
    auto rc = cfg_.i2c->read_register(static_cast<uint8_t>(start), dst, n);
    if (rc != HalStatus::OK) {
        ++counters_.reads_failed;
    }
    return rc;
}

// ─────────────────────────────────────────────────────────────────────
// High-level steps.
// ─────────────────────────────────────────────────────────────────────
bool Dps310Driver::probe() noexcept {
    if (cfg_.i2c == nullptr) return false;
    const uint8_t id = register_read_(Register::ID);
    if (id != kRevAndProdId) {
        ++counters_.bad_chip_id;
        return false;
    }
    return true;
}

bool Dps310Driver::soft_reset() noexcept {
    ++counters_.reset_attempts;
    register_write_(Register::RESET, SOFT_RST);
    cfg_.delay_us(kSoftResetDelayUs);
    return true;
}

bool Dps310Driver::wait_for_coef_ready() noexcept {
    uint32_t elapsed = 0;
    while (elapsed < kCoefReadyTimeoutUs) {
        const uint8_t meas = register_read_(Register::MEAS_CFG);
        if ((meas & COEF_RDY) != 0 && (meas & SENSOR_RDY) != 0) {
            return true;
        }
        cfg_.delay_us(kCoefPollIntervalUs);
        elapsed += kCoefPollIntervalUs;
    }
    ++counters_.coef_ready_timeout;
    return false;
}

bool Dps310Driver::read_calibration() noexcept {
    uint8_t coef[18] {};
    auto rc = burst_read_(Register::COEF, coef, sizeof(coef));
    if (rc != HalStatus::OK) {
        ++counters_.configure_failures;
        return false;
    }
    calibration_ = unpack_calibration_coefficients(coef);
    return true;
}

bool Dps310Driver::configure_measurement() noexcept {
    // PRS_CFG: 32 Hz + 16x oversample (Standard).
    register_write_(Register::PRS_CFG,
                    static_cast<uint8_t>(PM_RATE_32HZ | PM_PRC_16));

    // TMP_CFG: 32 Hz + 16x oversample, with TMP_COEF_SRCE flag mirrored
    // from COEF_SRCE (PX4 convention — chooses between internal MEMS or
    // ASIC temperature reference for the calibration source).
    const uint8_t coef_src = register_read_(Register::COEF_SRCE) & TMP_COEF_SRCE;
    register_write_(Register::TMP_CFG,
                    static_cast<uint8_t>(TMP_RATE_32HZ | TMP_PRC_16 | coef_src));

    // CFG_REG: set bit-shift flags for both P and T (required when
    // oversampling > 8 — datasheet §"CFG_REG.P_SHIFT, T_SHIFT").
    register_write_(Register::CFG_REG,
                    static_cast<uint8_t>(T_SHIFT | P_SHIFT));

    // MEAS_CFG: continuous P + T measurement.
    register_write_(Register::MEAS_CFG,
                    static_cast<uint8_t>(MEAS_CTRL_CONT));

    // Read back MEAS_CFG to verify our continuous bits stuck.
    const uint8_t verify = register_read_(Register::MEAS_CFG);
    if ((verify & MEAS_CTRL_CONT) != MEAS_CTRL_CONT) {
        ++counters_.configure_failures;
        return false;
    }
    return true;
}

// ─────────────────────────────────────────────────────────────────────
// Pure helpers.
// ─────────────────────────────────────────────────────────────────────
CalibrationCoefficients
Dps310Driver::unpack_calibration_coefficients(const uint8_t coef[18]) noexcept {
    CalibrationCoefficients c{};
    // 0x10 c0[11:4] + 0x11 c0[3:0] (high nibble of coef[1])
    c.c0  = sign_extend(
        (static_cast<int32_t>(coef[0]) << 4) |
        ((static_cast<int32_t>(coef[1]) >> 4) & 0x0F), 12);
    // 0x11 c1[11:8] (low nibble) + 0x12 c1[7:0]
    c.c1  = sign_extend(
        ((static_cast<int32_t>(coef[1]) & 0x0F) << 8) |
         static_cast<int32_t>(coef[2]), 12);
    // 0x13 c00[19:12] + 0x14 c00[11:4] + 0x15 c00[3:0] (high nibble of coef[5])
    c.c00 = sign_extend(
        (static_cast<int32_t>(coef[3]) << 12) |
        (static_cast<int32_t>(coef[4]) << 4)  |
        ((static_cast<int32_t>(coef[5]) >> 4) & 0x0F), 20);
    // 0x15 c10[19:16] (low nibble) + 0x16 c10[15:8] + 0x17 c10[7:0]
    c.c10 = sign_extend(
        ((static_cast<int32_t>(coef[5]) & 0x0F) << 16) |
        (static_cast<int32_t>(coef[6]) << 8)            |
         static_cast<int32_t>(coef[7]), 20);
    // 16-bit coefficients pack big-endian, MSB first.
    auto pack_int16 = [](uint8_t hi, uint8_t lo) -> int16_t {
        return static_cast<int16_t>((static_cast<uint16_t>(hi) << 8) |
                                     static_cast<uint16_t>(lo));
    };
    c.c01 = pack_int16(coef[8],  coef[9]);
    c.c11 = pack_int16(coef[10], coef[11]);
    c.c20 = pack_int16(coef[12], coef[13]);
    c.c21 = pack_int16(coef[14], coef[15]);
    c.c30 = pack_int16(coef[16], coef[17]);
    return c;
}

double Dps310Driver::altitude_isa_m(double pressure_pa, double sea_level_pa) noexcept {
    // ISA barometric formula (troposphere): h = (T₀/L)·(1 - (P/P₀)^(L·R/g))
    // Standard atmosphere constants: L = 0.0065 K/m, T₀ = 288.15 K,
    //   g = 9.80665 m/s², R/M = 287.05287 J/(kg·K) (dry-air gas const).
    // Composite exponent L·R/g = 0.19026... For ISA the conventional
    // form simplifies to h = 44330.77 · (1 - (P/P₀)^0.190284).
    if (pressure_pa <= 0.0 || sea_level_pa <= 0.0) return 0.0;
    constexpr double kIsaScale     = 44330.77;
    constexpr double kIsaExponent  = 0.190284;
    return kIsaScale * (1.0 - std::pow(pressure_pa / sea_level_pa, kIsaExponent));
}

// ─────────────────────────────────────────────────────────────────────
// IBaro contract — init().
// ─────────────────────────────────────────────────────────────────────
HalStatus Dps310Driver::init() {
    if (cfg_.i2c == nullptr) return HalStatus::INVALID_PARAM;
    initialised_ = false;
    counters_ = Dps310Counters{};

    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
    if (rc != HalStatus::OK) return HalStatus::BUS_ERROR;

    if (!soft_reset())              return HalStatus::DEVICE_ABSENT;
    if (!probe())                   return HalStatus::DEVICE_ABSENT;
    if (!wait_for_coef_ready())     return HalStatus::TIMEOUT;
    if (!read_calibration())        return HalStatus::BUS_ERROR;
    if (!configure_measurement())   return HalStatus::BUS_ERROR;

    cached_sample_ = BaroSample{};
    cached_sample_.status = HalStatus::OK;
    initialised_ = true;
    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// IBaro contract — read().
// ─────────────────────────────────────────────────────────────────────
BaroSample Dps310Driver::read() {
    if (!initialised_) {
        BaroSample s{};
        s.status = HalStatus::NOT_INITIALIZED;
        return s;
    }

    // Poll readiness. If the bus transaction itself fails, surface the
    // error rather than silently returning a cached sample (otherwise a
    // dead bus would look like "no new data" forever).
    const uint8_t meas = register_read_(Register::MEAS_CFG);
    if (last_status_ != HalStatus::OK) {
        BaroSample s{};
        s.status = last_status_;
        return s;
    }
    // If the bus is healthy but neither P nor T is fresh, hand back the
    // cached value with status=OK (datasheet allows this — the device is
    // in continuous mode, the next poll will catch the new sample).
    if ((meas & PRS_RDY) == 0 || (meas & TMP_RDY) == 0) {
        ++counters_.reads_not_ready;
        return cached_sample_;
    }

    uint8_t buf[6] {};
    auto rc = burst_read_(Register::PSR_B2, buf, sizeof(buf));
    if (rc != HalStatus::OK) {
        BaroSample s{};
        s.status = rc;
        return s;
    }

    const int32_t Praw = unpack_p_or_t_24(buf[0], buf[1], buf[2]);
    const int32_t Traw = unpack_p_or_t_24(buf[3], buf[4], buf[5]);

    const double Pcomp_pa = compensate_pressure_pa(Praw, Traw, calibration_);
    const double Tcomp_c  = compensate_temperature_c(Traw, calibration_);

    BaroSample s{};
    s.pressure_pa   = Pcomp_pa;
    s.temperature_c = Tcomp_c;
    s.altitude_m    = altitude_isa_m(Pcomp_pa, cfg_.sea_level_pa);
    s.timestamp_us  = 0;             // caller-injected when wired into runtime
    s.sample_count  = jihad::hal::next_sample_count(sample_count_);
    s.status        = HalStatus::OK;

    ++counters_.reads_ok;
    cached_sample_ = s;
    return s;
}

}  // namespace jihad::drivers::dps310
