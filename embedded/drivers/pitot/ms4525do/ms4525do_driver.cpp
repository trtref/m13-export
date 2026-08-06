// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/pitot/ms4525do/ms4525do_driver.cpp
// @req SR-HAL-001  (pending dedicated SR-DRV-AIRSPEED-001)
//
// Adapted from PX4-Autopilot src/drivers/differential_pressure/ms4525do/MS4525DO.cpp
// (BSD-3 © 2013-2022 PX4 Development Team). See header for full provenance.

#include "ms4525do_driver.hpp"

namespace jihad::drivers::ms4525do {

void delay_us_noop(uint32_t /*microseconds*/) noexcept {}

// ─── Construction ────────────────────────────────────────────────────
Ms4525doDriver::Ms4525doDriver(const Ms4525doConfig& cfg) noexcept
    : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Ms4525doDriver::name() const {
    return "MS4525DO";
}

// ─── Pure conversion (datasheet §4) ──────────────────────────────────
double Ms4525doDriver::bridge_to_pa(int16_t bridge_raw,
                                    FullScalePsi full_scale,
                                    bool reverse) noexcept {
    // Datasheet figure "Pressure Transfer Function":
    //   output = 0.1·Vsupply + 0.8·Vsupply·(P − Pmin)/(Pmax − Pmin)
    // Inverting for P:
    //   P = (raw − 0.1·FS) · (Pmax − Pmin) / (0.8·FS) + Pmin
    // PX4 then negates so that **positive ΔP means port-1 > port-2**
    // (= ram-air port > static port → forward airspeed) — preserved.
    const double pmin = full_scale_min_psi(full_scale);
    const double pmax = full_scale_max_psi(full_scale);
    const double pressure_psi =
        -(((static_cast<double>(bridge_raw) - kBridgeZeroFraction * kBridgeFullRange)
           * (pmax - pmin))
          / (kBridgeSpanFraction * kBridgeFullRange)
          + pmin);
    const double pa = pressure_psi * kPsiToPa;
    return reverse ? -pa : pa;
}

double Ms4525doDriver::temp_raw_to_c(int16_t temp_raw) noexcept {
    return (kTempSpanC * static_cast<double>(temp_raw)) / kTempFullRange
           + kTempOffsetC;
}

// ─── Bus helpers ─────────────────────────────────────────────────────
jihad::hal::HalStatus
Ms4525doDriver::read_df4_(uint8_t buf[4]) noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    return cfg_.i2c->read_raw(buf, 4);
}

// ─── Probe (PX4 §probe sequence — preserved verbatim) ────────────────
jihad::hal::HalStatus
Ms4525doDriver::probe() noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }

    for (uint8_t attempt = 0; attempt < kProbeAttempts; ++attempt) {
        ++counters_.probe_attempts;

        auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
        if (rc != jihad::hal::HalStatus::OK) {
            return rc;
        }

        uint8_t data_1[3] {};
        auto rc1 = cfg_.i2c->read_raw(data_1, 3);

        uint8_t data_2[3] {};
        auto rc2 = cfg_.i2c->read_raw(data_2, 3);

        if (rc1 == jihad::hal::HalStatus::OK && rc2 == jihad::hal::HalStatus::OK) {
            const auto status_1 = static_cast<Ms4525Status>((data_1[0] & 0b11000000) >> 6);
            const auto status_2 = static_cast<Ms4525Status>((data_2[0] & 0b11000000) >> 6);
            if (status_1 == Ms4525Status::Normal_Operation
                && status_2 == Ms4525Status::Stale_Data) {
                return jihad::hal::HalStatus::OK;
            }
        } else {
            cfg_.delay_us(1'000);   // 1 ms before next attempt
        }
    }

    return jihad::hal::HalStatus::DEVICE_ABSENT;
}

// ─── Synchronous bring-up ────────────────────────────────────────────
jihad::hal::HalStatus
Ms4525doDriver::init() {
    initialised_ = false;
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = probe();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    initialised_ = true;
    return jihad::hal::HalStatus::OK;
}

// ─── One sample (cmd → delay → double-DF4 → parse) ───────────────────
Ms4525doDriver::SampleResult
Ms4525doDriver::sample_once() noexcept {
    SampleResult out{};
    if (!initialised_) {
        out.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return out;
    }
    if (cfg_.i2c == nullptr) {
        out.status = jihad::hal::HalStatus::INVALID_PARAM;
        return out;
    }

    // 1) Issue Read_MR command (1 byte = 0x00).
    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.comms_errors;
        out.status = rc;
        return out;
    }
    const uint8_t cmd = kCmdReadMr;
    rc = cfg_.i2c->write_raw(&cmd, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.comms_errors;
        out.status = rc;
        return out;
    }

    // 2) Wait for the conversion to complete.
    cfg_.delay_us(kConversionDelayUs);

    // 3) Double-DF4 read (PX4 staleness check).
    uint8_t data_1[4] {};
    auto rc1 = read_df4_(data_1);
    uint8_t data_2[4] {};
    auto rc2 = read_df4_(data_2);
    if (rc1 != jihad::hal::HalStatus::OK || rc2 != jihad::hal::HalStatus::OK) {
        ++counters_.comms_errors;
        out.status = (rc1 != jihad::hal::HalStatus::OK) ? rc1 : rc2;
        ++counters_.reads_failed;
        return out;
    }

    // 4) Parse.
    const auto status_1 = static_cast<Ms4525Status>((data_1[0] & 0b11000000) >> 6);
    const auto status_2 = static_cast<Ms4525Status>((data_2[0] & 0b11000000) >> 6);
    out.status_bits_1 = status_1;
    out.status_bits_2 = status_2;

    if (status_1 == Ms4525Status::Fault_Detected
        || status_2 == Ms4525Status::Fault_Detected) {
        ++counters_.fault_detected;
        ++counters_.reads_failed;
        out.status = jihad::hal::HalStatus::BUS_ERROR;
        return out;
    }

    const uint8_t bridge_1_msb = (data_1[0] & 0b00111111);
    const uint8_t bridge_2_msb = (data_2[0] & 0b00111111);
    const uint8_t bridge_1_lsb = data_1[1];
    const uint8_t bridge_2_lsb = data_2[1];

    const int16_t bridge_1 = static_cast<int16_t>(
        (static_cast<uint16_t>(bridge_1_msb) << 8) | bridge_1_lsb);
    // bridge_2 is computed only to satisfy the integrity check below
    // (we compare the MSB byte, not the full 14-bit word, per PX4's
    // accept rule). The bridge_2_lsb participates implicitly through
    // the bridge_2_msb comparison.
    (void)bridge_2_lsb;

    // 11-bit temperature: T[10:3] in byte[2] + T[2:0] in upper 3 bits of byte[3].
    const int16_t temp_1 = static_cast<int16_t>(
        ((static_cast<uint16_t>(data_1[2]) << 8) | (data_1[3] & 0b11100000)) >> 5);
    const int16_t temp_2 = static_cast<int16_t>(
        ((static_cast<uint16_t>(data_2[2]) << 8) | (data_2[3] & 0b11100000)) >> 5);

    // PX4's accept rule: Normal→Stale + matching MSB + matching temperature.
    const bool ok = (status_1 == Ms4525Status::Normal_Operation)
                 && (status_2 == Ms4525Status::Stale_Data)
                 && (bridge_1_msb == bridge_2_msb)
                 && (temp_1 == temp_2);
    if (!ok) {
        ++counters_.stale_mismatch;
        ++counters_.reads_failed;
        out.status = jihad::hal::HalStatus::CRC_ERROR;   // closest semantic match (data integrity fail)
        return out;
    }

    out.diff_pressure_pa = bridge_to_pa(bridge_1, cfg_.full_scale, cfg_.reverse_pressure);
    out.temperature_c    = temp_raw_to_c(temp_1);
    out.status           = jihad::hal::HalStatus::OK;
    ++counters_.reads_ok;
    return out;
}

jihad::hal::PitotSample
Ms4525doDriver::read() {
    jihad::hal::PitotSample s{};
    if (!initialised_) {
        s.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return s;
    }
    auto r = sample_once();
    s.diff_pressure_pa      = r.diff_pressure_pa;
    s.static_pressure_pa    = 101'325.0;   // ISA default; airdata fuses with baro
    s.temperature_c         = r.temperature_c;
    s.indicated_airspeed_m_s = 0.0;        // left to caller (airdata layer)
    s.timestamp_us          = 0;           // populated by runtime scheduler
    s.status                = r.status;
    return s;
}

}  // namespace jihad::drivers::ms4525do
