// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/bmp388/bmp388_driver.cpp
// @req SR-DRV-004, SR-DRV-007
//
// Adapted from PX4-Autopilot src/drivers/barometer/bmp388/bmp388.cpp
// (BSD-3 © 2019 PX4 Development Team). See header for full provenance.
//
// JIHAD adaptation: synchronous bring-up + bus-agnostic body. Bosch
// BMP3 SensorAPI compensation polynomials preserved verbatim.

#include "bmp388_driver.hpp"

#include <cmath>
#include <cstring>

namespace jihad::drivers::bmp388 {

using jihad::hal::HalStatus;
using jihad::hal::BaroSample;

void delay_us_noop(uint32_t /*microseconds*/, void * /*user*/) noexcept {}

// ─── Calibration CRC (Bosch BMP3 self-test reference) ───────────────
//
// Polynomial 0x1D, initial seed 0xFF, byte-by-byte mixing per
// `cal_crc` in `bmp3_selftest.c`. Output is XOR-inverted.
namespace {
inline int8_t cal_crc_byte(int8_t seed, uint8_t byte) noexcept {
    constexpr int8_t kPoly = 0x1D;
    int8_t var2;
    int8_t data_signed = static_cast<int8_t>(byte);
    for (int i = 0; i < 8; ++i) {
        var2 = ((seed & 0x80) ^ (data_signed & 0x80)) ? 1 : 0;
        seed         = static_cast<int8_t>((seed         & 0x7F) << 1);
        data_signed  = static_cast<int8_t>((data_signed  & 0x7F) << 1);
        seed         = static_cast<int8_t>(seed ^ (kPoly * var2));
    }
    return seed;
}
}  // namespace

uint8_t recompute_calibration_crc(const uint8_t* trim21, std::size_t len) noexcept {
    int8_t crc = static_cast<int8_t>(0xFF);
    for (std::size_t i = 0; i < len; ++i) {
        crc = cal_crc_byte(crc, trim21[i]);
    }
    crc = static_cast<int8_t>(crc ^ 0xFF);
    return static_cast<uint8_t>(crc);
}

// ─── Compensation — Bosch BMP3 SensorAPI verbatim (int64) ───────────
int64_t compensate_temperature(const UncompensatedSample& u,
                                const CalibrationRaw& cal,
                                int64_t& t_lin_out) noexcept {
    const int64_t partial_data1 = static_cast<int64_t>(u.temperature_raw)
                                  - (256 * static_cast<int64_t>(cal.par_t1));
    const int64_t partial_data2 = static_cast<int64_t>(cal.par_t2) * partial_data1;
    const int64_t partial_data3 = partial_data1 * partial_data1;
    const int64_t partial_data4 = partial_data3 * static_cast<int64_t>(cal.par_t3);
    const int64_t partial_data5 = (partial_data2 * 262144) + partial_data4;
    const int64_t partial_data6 = partial_data5 / 4294967296LL;

    t_lin_out = partial_data6;
    return (partial_data6 * 25) / 16384;
}

uint64_t compensate_pressure(const UncompensatedSample& u,
                              const CalibrationRaw& cal,
                              int64_t t_lin) noexcept {
    int64_t partial_data1 = t_lin * t_lin;
    const int64_t partial_data2 = partial_data1 / 64;
    const int64_t partial_data3 = (partial_data2 * t_lin) / 256;
    const int64_t partial_data4 = (static_cast<int64_t>(cal.par_p8) * partial_data3) / 32;
    const int64_t partial_data5 = (static_cast<int64_t>(cal.par_p7) * partial_data1) * 16;
    const int64_t partial_data6 = (static_cast<int64_t>(cal.par_p6) * t_lin) * 4194304LL;
    const int64_t offset = (static_cast<int64_t>(cal.par_p5) * 140737488355328LL)
                           + partial_data4 + partial_data5 + partial_data6;

    const int64_t partial_data2b = (static_cast<int64_t>(cal.par_p4) * partial_data3) / 32;
    const int64_t partial_data4b = (static_cast<int64_t>(cal.par_p3) * partial_data1) * 4;
    const int64_t partial_data5b = (static_cast<int64_t>(cal.par_p2) - 16384) * t_lin * 2097152LL;
    const int64_t sensitivity = ((static_cast<int64_t>(cal.par_p1) - 16384) * 70368744177664LL)
                                + partial_data2b + partial_data4b + partial_data5b;

    partial_data1 = (sensitivity / 16777216LL) * static_cast<int64_t>(u.pressure_raw);
    const int64_t partial_data2c = static_cast<int64_t>(cal.par_p10) * t_lin;
    const int64_t partial_data3c = partial_data2c + (65536 * static_cast<int64_t>(cal.par_p9));
    const int64_t partial_data4c = (partial_data3c * static_cast<int64_t>(u.pressure_raw)) / 8192;

    // Two-stage to avoid 64-bit overflow on the M7 (matches Bosch ref).
    int64_t partial_data5c = (static_cast<int64_t>(u.pressure_raw) * (partial_data4c / 10)) / 512;
    partial_data5c = partial_data5c * 10;

    const int64_t partial_data6c = static_cast<int64_t>(u.pressure_raw)
                                    * static_cast<int64_t>(u.pressure_raw);
    const int64_t partial_data2d = (static_cast<int64_t>(cal.par_p11) * partial_data6c) / 65536;
    const int64_t partial_data3d = (partial_data2d * static_cast<int64_t>(u.pressure_raw)) / 128;
    const int64_t partial_data4d = (offset / 4) + partial_data1 + partial_data5c + partial_data3d;

    return static_cast<uint64_t>((partial_data4d * 25) / 1099511627776LL);
}

// ─── Construction ───────────────────────────────────────────────────
Bmp388Driver::Bmp388Driver(const Bmp388Config& cfg) noexcept
    : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Bmp388Driver::name() const {
    return "bmp388";
}

// ─── Probe ──────────────────────────────────────────────────────────
HalStatus Bmp388Driver::probe() noexcept {
    if (cfg_.bus == nullptr) return HalStatus::INVALID_PARAM;
    uint8_t id = 0;
    auto rc = cfg_.bus->read_register(reg_addr(Register::CHIP_ID), &id, 1);
    if (rc != HalStatus::OK) return rc;
    chip_id_ = id;
    if (id == kChipIdBmp388) return HalStatus::OK;
    if (cfg_.accept_bmp390 && id == kChipIdBmp390) return HalStatus::OK;
    ++counters_.bad_chip_id;
    return HalStatus::DEVICE_ABSENT;
}

// ─── Soft reset (write 0xB6 to CMD register) ────────────────────────
HalStatus Bmp388Driver::soft_reset() noexcept {
    if (cfg_.bus == nullptr) return HalStatus::INVALID_PARAM;
    ++counters_.reset_attempts;
    auto rc = cfg_.bus->write_register(reg_addr(Register::CMD), kCmdSoftReset);
    if (rc != HalStatus::OK) return rc;
    cfg_.delay_us(kPostResetWaitUs, cfg_.delay_user);
    return HalStatus::OK;
}

// ─── Calibration: read 21 bytes + verify CRC ────────────────────────
HalStatus Bmp388Driver::load_calibration() noexcept {
    if (cfg_.bus == nullptr) return HalStatus::INVALID_PARAM;
    uint8_t buf[kCalibrationBytes] {};
    auto rc = cfg_.bus->read_register(reg_addr(Register::CALIB_DATA),
                                       buf, kCalibrationBytes);
    if (rc != HalStatus::OK) return rc;

    if (cfg_.require_calib_crc) {
        uint8_t stored_crc = 0;
        rc = cfg_.bus->read_register(reg_addr(Register::CALIB_CRC),
                                      &stored_crc, 1);
        if (rc != HalStatus::OK) return rc;
        const uint8_t computed = recompute_calibration_crc(buf, kCalibrationBytes);
        if (computed != stored_crc) {
            ++counters_.calib_crc_failures;
            return HalStatus::CRC_ERROR;
        }
    }

    std::memcpy(&cal_, buf, kCalibrationBytes);
    return HalStatus::OK;
}

// ─── Configure: OSR + ODR + IIR + power-control ─────────────────────
HalStatus Bmp388Driver::configure() noexcept {
    if (cfg_.bus == nullptr) return HalStatus::INVALID_PARAM;
    // OSR register layout: [5:3] = osr_t, [2:0] = osr_p.
    const uint8_t osr_byte = static_cast<uint8_t>(
        ((cfg_.osr_temp & 0x07) << 3) | (cfg_.osr_pressure & 0x07));
    // IIR register layout: [3:1] = iir_coeff; bit0 reserved.
    const uint8_t iir_byte = static_cast<uint8_t>((cfg_.iir_coeff & 0x07) << 1);
    // PWR_CTRL: press_en + temp_en + normal-mode.
    const uint8_t pwr_byte = static_cast<uint8_t>(kPwrPressEn | kPwrTempEn | kPwrModeNormal);

    auto rc = cfg_.bus->write_register(reg_addr(Register::OSR), osr_byte);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    rc = cfg_.bus->write_register(reg_addr(Register::ODR), cfg_.odr);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    rc = cfg_.bus->write_register(reg_addr(Register::IIR), iir_byte);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    rc = cfg_.bus->write_register(reg_addr(Register::PWR_CTRL), pwr_byte);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }

    cfg_.delay_us(kPostInitWaitUs, cfg_.delay_user);

    // Verify the writes landed.
    uint8_t read_osr = 0, read_odr = 0, read_iir = 0, read_pwr = 0;
    rc = cfg_.bus->read_register(reg_addr(Register::OSR), &read_osr, 1);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    rc = cfg_.bus->read_register(reg_addr(Register::ODR), &read_odr, 1);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    rc = cfg_.bus->read_register(reg_addr(Register::IIR), &read_iir, 1);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    rc = cfg_.bus->read_register(reg_addr(Register::PWR_CTRL), &read_pwr, 1);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    if (read_osr != osr_byte || read_odr != cfg_.odr ||
        read_iir != iir_byte || read_pwr != pwr_byte) {
        ++counters_.configure_failures;
        return HalStatus::CRC_ERROR;
    }
    uint8_t error = 0;
    rc = cfg_.bus->read_register(reg_addr(Register::ERR_REG), &error, 1);
    if (rc != HalStatus::OK) { ++counters_.configure_failures; return rc; }
    if ((error & (kErrorFatal | kErrorCommand | kErrorConfiguration)) != 0u) {
        ++counters_.configure_failures;
        return HalStatus::CRC_ERROR;
    }
    return HalStatus::OK;
}

HalStatus Bmp388Driver::read_status_(uint8_t& status) noexcept {
    if (cfg_.bus == nullptr) return HalStatus::INVALID_PARAM;
    return cfg_.bus->read_register(reg_addr(Register::SENS_STATUS), &status, 1);
}

// ─── Synchronous bring-up ───────────────────────────────────────────
HalStatus Bmp388Driver::init() {
    initialised_ = false;
    if (cfg_.bus == nullptr) return HalStatus::NOT_INITIALIZED;

    auto rc = soft_reset();
    if (rc != HalStatus::OK) return rc;

    rc = probe();
    if (rc != HalStatus::OK) return rc;

    rc = load_calibration();
    if (rc != HalStatus::OK) return rc;

    rc = configure();
    if (rc != HalStatus::OK) return rc;

    initialised_ = true;
    return HalStatus::OK;
}

// ─── Sample once (6-byte burst from DATA_0 → compensate) ────────────
Bmp388Driver::SampleResult Bmp388Driver::sample_once() noexcept {
    SampleResult out{};
    if (!initialised_) {
        out.status = HalStatus::NOT_INITIALIZED;
        return out;
    }
    if (cfg_.bus == nullptr) {
        out.status = HalStatus::INVALID_PARAM;
        return out;
    }

    // Check that both temp + pressure data are ready.
    uint8_t status = 0;
    auto rc = read_status_(status);
    if (rc != HalStatus::OK) {
        ++counters_.reads_failed;
        out.status = rc;
        return out;
    }
    if ((status & (kStatusPressDrdy | kStatusTempDrdy))
        != (kStatusPressDrdy | kStatusTempDrdy)) {
        ++counters_.no_data_ready;
        out.status = HalStatus::DEVICE_ABSENT;
        return out;
    }

    // Burst-read 6 bytes from DATA_0.
    uint8_t raw[6] {};
    rc = cfg_.bus->read_register(reg_addr(Register::DATA_0), raw, sizeof(raw));
    if (rc != HalStatus::OK) {
        ++counters_.reads_failed;
        out.status = rc;
        return out;
    }

    // Little-endian on the wire — pressure first (3 bytes XLSB→MSB),
    // then temperature (3 bytes XLSB→MSB).
    out.raw.pressure_raw = (static_cast<uint32_t>(raw[0])      )
                          | (static_cast<uint32_t>(raw[1]) <<  8)
                          | (static_cast<uint32_t>(raw[2]) << 16);
    out.raw.temperature_raw = (static_cast<uint32_t>(raw[3])      )
                             | (static_cast<uint32_t>(raw[4]) <<  8)
                             | (static_cast<uint32_t>(raw[5]) << 16);

    int64_t t_lin = 0;
    out.compensated.temperature_q001_c =
        compensate_temperature(out.raw, cal_, t_lin);
    out.compensated.pressure_q01_pa =
        compensate_pressure(out.raw, cal_, t_lin);

    out.status = HalStatus::OK;
    ++counters_.reads_ok;
    return out;
}

// ─── IBaro::read() wrapper ──────────────────────────────────────────
BaroSample Bmp388Driver::read() {
    BaroSample s{};
    if (!initialised_) {
        s.status = HalStatus::NOT_INITIALIZED;
        return s;
    }
    auto r = sample_once();
    s.status = r.status;
    if (r.status != HalStatus::OK) {
        return s;
    }
    s.pressure_pa     = static_cast<double>(r.compensated.pressure_q01_pa) / 100.0;
    s.temperature_c   = static_cast<double>(r.compensated.temperature_q001_c) / 100.0;
    // ISA altitude — same convention as ICP-201xx.
    const double ratio = s.pressure_pa / kSeaLevelPa;
    if (ratio > 0.0) {
        s.altitude_m = (kIsaT0K / -kIsaLapseRate)
                       * (1.0 - std::pow(ratio, kIsaGoR));
    }
    s.sample_count = jihad::hal::next_sample_count(sample_count_);
    return s;
}

}  // namespace jihad::drivers::bmp388
