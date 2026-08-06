// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/mag/ist8310/ist8310_driver.cpp
// @req SR-HAL-001
//
// Adapted from PX4-Autopilot src/drivers/magnetometer/isentek/ist8310/IST8310.cpp
// (BSD-3 © 2020 PX4 Development Team). See header for full provenance.

#include "ist8310_driver.hpp"

#include <cstdint>

namespace jihad::drivers::ist8310 {

namespace {

// Helper: re-assemble little-endian (lsb, msb) into a signed 16-bit
// reading. PX4 implements this as `combine(msb, lsb)` inside the
// driver; JIHAD pulls it out so unit tests can call it directly.
constexpr int16_t combine(uint8_t msb, uint8_t lsb) noexcept {
    return static_cast<int16_t>((static_cast<uint16_t>(msb) << 8) |
                                static_cast<uint16_t>(lsb));
}

// Register cookbook — vendored verbatim from IST8310.hpp constructor
// initialiser list. PX4 calls this `_register_cfg[]`.
constexpr Ist8310Driver::RegisterCookbookEntry kCookbook[Ist8310Driver::kCookbookSize] = {
    // CNTL2 — soft-reset bit must be clear after POR.
    { Register::CNTL2,   0u,
                         CNTL2_BIT::CNTL2_SRST },
    // CNTL3 — all three axes in 16-bit mode (1320 LSB/Gauss).
    { Register::CNTL3,   CNTL3_BIT::CNTL3_Z_16BIT |
                         CNTL3_BIT::CNTL3_Y_16BIT |
                         CNTL3_BIT::CNTL3_X_16BIT,
                         0u },
    // AVGCNTL — 16× average on Y, 16× average on X/Z.
    { Register::AVGCNTL, AVGCNTL_BIT::AVGCNTL_Y_16TIMES_SET |
                         AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_SET,
                         AVGCNTL_BIT::AVGCNTL_Y_16TIMES_CLEAR |
                         AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_CLEAR },
    // PDCNTL — normal pulse duration (datasheet "please use this setting").
    { Register::PDCNTL,  PDCNTL_BIT::PDCNTL_PULSE_NORMAL,
                         0u },
};

}  // namespace

const Ist8310Driver::RegisterCookbookEntry& Ist8310Driver::cookbook(RegisterIndex i) noexcept {
    return kCookbook[i];
}

void delay_us_noop(uint32_t /*microseconds*/) noexcept {
    // Intentionally empty — used by mock-bus unit tests where the
    // bus already responds instantly.
}

// ─── Construction ────────────────────────────────────────────────────
Ist8310Driver::Ist8310Driver(const Ist8310Config& cfg) noexcept
    : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Ist8310Driver::name() const {
    return "IST8310";
}

// ─── Bus helpers ─────────────────────────────────────────────────────
jihad::hal::HalStatus
Ist8310Driver::set_bus_slave_(uint8_t addr) noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    return cfg_.i2c->set_slave(addr);
}

jihad::hal::HalStatus
Ist8310Driver::register_read(Register reg, uint8_t* buf, std::size_t len) noexcept {
    if (buf == nullptr || len == 0) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = set_bus_slave_(cfg_.slave_addr);
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.bad_transfer;
        return rc;
    }
    rc = cfg_.i2c->read_register(reg_addr(reg), buf, len);
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.bad_transfer;
    }
    return rc;
}

jihad::hal::HalStatus
Ist8310Driver::register_write(Register reg, uint8_t value) noexcept {
    auto rc = set_bus_slave_(cfg_.slave_addr);
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.bad_transfer;
        return rc;
    }
    rc = cfg_.i2c->write_register(reg_addr(reg), &value, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.bad_transfer;
    }
    return rc;
}

jihad::hal::HalStatus
Ist8310Driver::register_set_and_clear_bits(Register reg,
                                          uint8_t set_bits,
                                          uint8_t clear_bits) noexcept {
    uint8_t orig = 0;
    auto rc = register_read(reg, &orig, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    const uint8_t target = static_cast<uint8_t>((orig & ~clear_bits) | set_bits);
    if (target != orig) {
        return register_write(reg, target);
    }
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Ist8310Driver::check_register_(const RegisterCookbookEntry& e) noexcept {
    uint8_t value = 0;
    auto rc = register_read(e.reg, &value, 1);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    if (e.set_bits != 0 && (value & e.set_bits) != e.set_bits) {
        ++counters_.bad_register;
        return jihad::hal::HalStatus::CRC_ERROR;
    }
    if (e.clear_bits != 0 && (value & e.clear_bits) != 0) {
        ++counters_.bad_register;
        return jihad::hal::HalStatus::CRC_ERROR;
    }
    return jihad::hal::HalStatus::OK;
}

// ─── Probe (multi-address sweep) ─────────────────────────────────────
jihad::hal::HalStatus
Ist8310Driver::probe() noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }

    // First try the configured address straight up.
    uint8_t wai = 0;
    if (register_read(Register::WAI, &wai, 1) == jihad::hal::HalStatus::OK
        && wai == kExpectedDeviceId) {
        return jihad::hal::HalStatus::OK;
    }

    // PX4 path: send SRST to all four candidate addresses, then retry
    // the WAI read on the configured address. JIHAD bounds this at
    // `kProbeWaitMaxMs` (~50 ms) like the upstream.
    uint32_t elapsed_us = 0;
    const uint32_t budget_us = kProbeWaitMaxMs * 1000;
    while (elapsed_us < budget_us) {
        for (uint8_t a = kAltAddrLo; a <= kAltAddrHi; ++a) {
            ++counters_.address_changes;
            auto rc = set_bus_slave_(a);
            if (rc != jihad::hal::HalStatus::OK) {
                continue;
            }
            const uint8_t srst = CNTL2_BIT::CNTL2_SRST;
            (void)cfg_.i2c->write_register(reg_addr(Register::CNTL2), &srst, 1);
        }

        // Sleep 10 ms then re-check on the configured slave.
        cfg_.delay_us(10'000);
        elapsed_us += 10'000;

        wai = 0;
        if (register_read(Register::WAI, &wai, 1) == jihad::hal::HalStatus::OK
            && wai == kExpectedDeviceId) {
            return jihad::hal::HalStatus::OK;
        }
    }

    ++counters_.bad_who_am_i;
    return jihad::hal::HalStatus::DEVICE_ABSENT;
}

// ─── Soft reset + POR wait ───────────────────────────────────────────
jihad::hal::HalStatus
Ist8310Driver::soft_reset() noexcept {
    ++counters_.reset_attempts;
    return register_write(Register::CNTL2, CNTL2_BIT::CNTL2_SRST);
}

jihad::hal::HalStatus
Ist8310Driver::wait_for_reset(uint32_t timeout_ms) noexcept {
    // Datasheet POR is ≤ 50 ms. PX4 spins forever; JIHAD bounds it.
    const uint32_t budget_us = timeout_ms * 1000;
    uint32_t elapsed_us = 0;
    while (elapsed_us < budget_us) {
        uint8_t wai = 0;
        uint8_t cntl2 = 0xFF;
        if (register_read(Register::WAI, &wai, 1) == jihad::hal::HalStatus::OK
            && register_read(Register::CNTL2, &cntl2, 1) == jihad::hal::HalStatus::OK
            && wai == kExpectedDeviceId
            && (cntl2 & CNTL2_BIT::CNTL2_SRST) == 0) {
            return jihad::hal::HalStatus::OK;
        }
        cfg_.delay_us(kResetPollStepUs);
        elapsed_us += kResetPollStepUs;
    }
    return jihad::hal::HalStatus::TIMEOUT;
}

// ─── Apply register cookbook + verify ────────────────────────────────
jihad::hal::HalStatus
Ist8310Driver::configure() noexcept {
    // Apply the four-entry cookbook.
    for (uint8_t i = 0; i < kCookbookSize; ++i) {
        const auto& e = kCookbook[i];
        auto rc = register_set_and_clear_bits(e.reg, e.set_bits, e.clear_bits);
        if (rc != jihad::hal::HalStatus::OK) {
            ++counters_.configure_failures;
            return rc;
        }
    }
    // Verify.
    for (uint8_t i = 0; i < kCookbookSize; ++i) {
        auto rc = check_register_(kCookbook[i]);
        if (rc != jihad::hal::HalStatus::OK) {
            ++counters_.configure_failures;
            return rc;
        }
    }
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus
Ist8310Driver::trigger_measurement() noexcept {
    return register_write(Register::CNTL1, CNTL1_BIT::CNTL1_MODE_SINGLE_MEASUREMENT);
}

// ─── Synchronous bring-up ────────────────────────────────────────────
jihad::hal::HalStatus
Ist8310Driver::init() {
    initialised_ = false;
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }

    auto rc = probe();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    rc = soft_reset();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    rc = wait_for_reset(kResetWaitMaxMs * 20);   // budget 1 s like PX4
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    rc = configure();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    // Kick the first single-measurement so the next `read()` returns
    // data; PX4 does the same transition from STATE::CONFIGURE.
    rc = trigger_measurement();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    initialised_ = true;
    return jihad::hal::HalStatus::OK;
}

// ─── Single sample (trigger → delay → burst read → parse) ────────────
Ist8310Driver::SampleResult
Ist8310Driver::sample_once() noexcept {
    SampleResult out{};

    if (!initialised_) {
        out.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return out;
    }
    if (cfg_.i2c == nullptr) {
        out.status = jihad::hal::HalStatus::INVALID_PARAM;
        return out;
    }

    // 1) Trigger a single-measurement.
    auto rc = trigger_measurement();
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.reads_failed;
        out.status = rc;
        return out;
    }

    // 2) Wait at least 6 ms; PX4 picks 20 ms for the 16× average.
    cfg_.delay_us(kSingleMeasureDelayUs);

    // 3) Burst read STAT1 + DATAXL..DATAZH (7 bytes).
    uint8_t buf[7] {};
    rc = register_read(Register::STAT1, buf, sizeof(buf));
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.reads_failed;
        out.status = rc;
        return out;
    }

    out.stat1 = buf[0];
    out.drdy  = (buf[0] & STAT1_BIT::STAT1_DRDY) != 0;
    if (!out.drdy) {
        ++counters_.fifo_not_ready;
        out.status = jihad::hal::HalStatus::DEVICE_ABSENT;   // "no new data"
        return out;
    }

    out.x_raw = combine(buf[2], buf[1]);   // DATAXH, DATAXL
    out.y_raw = combine(buf[4], buf[3]);
    out.z_raw = combine(buf[6], buf[5]);

    // Sensor frame → body frame: PX4 documents +x forward, +y right,
    // +z up; flip Z so +z points down to match body-frame convention.
    int16_t z_body = out.z_raw;
    if (cfg_.flip_z_axis) {
        z_body = (out.z_raw == INT16_MIN) ? INT16_MAX
                                          : static_cast<int16_t>(-out.z_raw);
    }

    out.x_mgauss = raw_to_mgauss(out.x_raw);
    out.y_mgauss = raw_to_mgauss(out.y_raw);
    out.z_mgauss = raw_to_mgauss(z_body);
    out.status   = jihad::hal::HalStatus::OK;
    ++counters_.reads_ok;
    return out;
}

jihad::hal::MagSample
Ist8310Driver::read() {
    jihad::hal::MagSample s{};
    if (!initialised_) {
        s.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return s;
    }
    auto r = sample_once();
    s.field_mgauss[0] = r.x_mgauss;
    s.field_mgauss[1] = r.y_mgauss;
    s.field_mgauss[2] = r.z_mgauss;
    s.temperature_c   = 0.0;     // IST8310 temp output not consumed by EKF
    s.timestamp_us    = 0;       // populated by runtime scheduler
    s.status          = r.status;
    if (r.status == jihad::hal::HalStatus::OK) {
        s.sample_count = jihad::hal::next_sample_count(sample_count_);
    } else {
        s.sample_count = sample_count_;
    }
    return s;
}

}  // namespace jihad::drivers::ist8310
