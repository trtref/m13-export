// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/mag/bmm150/bmm150_driver.cpp
// @req SR-HAL-001
//
// Adapted from PX4-Autopilot src/drivers/magnetometer/bosch/bmm150/BMM150.cpp
// (BSD-3 © 2020-2022 PX4 Development Team). See header for full provenance.

#include "bmm150_driver.hpp"

#include <cstdint>

namespace jihad::drivers::bmm150 {

namespace {

// Register cookbook — vendored from BMM150.hpp's `_register_cfg[]`.
// Order matches PX4 exactly so the verify pass walks the chip in the
// same sequence.
constexpr Bmm150Driver::RegisterCookbookEntry kCookbook[Bmm150Driver::kCookbookSize] = {
    // POWER_CONTROL — PWR_CTRL=1 (out of suspend); SOFT_RESET=0.
    { Register::POWER_CONTROL,
      POWER_CONTROL_BIT::PWR_POWER_CONTROL,
      POWER_CONTROL_BIT::PWR_SOFT_RESET },
    // OP_MODE — 20 Hz ODR + clear sleep + clear self-test.
    { Register::OP_MODE,
      OP_MODE_BIT::OPMODE_ODR_20HZ_SET,
      static_cast<uint8_t>(OP_MODE_BIT::OPMODE_ODR_20HZ_CLEAR |
                           OP_MODE_BIT::OPMODE_SLEEP |
                           OP_MODE_BIT::OPMODE_SELF_TEST) },
    // REPXY — high-accuracy preset (nXY = 47).
    { Register::REPXY,
      REPXY_BIT::REPXY_HA_SET,
      REPXY_BIT::REPXY_HA_CLEAR },
    // REPZ — high-accuracy preset (nZ = 83).
    { Register::REPZ,
      REPZ_BIT::REPZ_HA_SET,
      REPZ_BIT::REPZ_HA_CLEAR },
};

}  // namespace

const Bmm150Driver::RegisterCookbookEntry& Bmm150Driver::cookbook(RegisterIndex i) noexcept {
    return kCookbook[i];
}

void delay_us_noop(uint32_t /*microseconds*/, void * /*user*/) noexcept {
    // intentionally empty — used by mock-bus unit tests
}

// ─── Construction ────────────────────────────────────────────────────
Bmm150Driver::Bmm150Driver(const Bmm150Config& cfg) noexcept
    : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Bmm150Driver::name() const {
    return "BMM150";
}

// ─── Pure conversions (vendored from PX4 BMM150.cpp verbatim) ────────
int16_t Bmm150Driver::combine_xy_int13(uint8_t msb, uint8_t lsb) noexcept {
    // 13-bit signed value packed as: msb<<5 | (lsb & 0xF8) >> 3.
    const int16_t msb_data = static_cast<int16_t>(static_cast<int8_t>(msb)) << 5;
    const int16_t lsb_data = (lsb & 0xF8) >> 3;
    return static_cast<int16_t>(msb_data | lsb_data);
}

int16_t Bmm150Driver::combine_z_int15(uint8_t msb, uint8_t lsb) noexcept {
    // 15-bit signed value packed as: msb<<7 | (lsb & 0xFE) >> 1.
    const int16_t msb_data = static_cast<int16_t>(static_cast<int8_t>(msb)) << 7;
    const int16_t lsb_data = (lsb & 0xFE) >> 1;
    return static_cast<int16_t>(msb_data | lsb_data);
}

uint16_t Bmm150Driver::combine_rhall_uint14(uint8_t msb, uint8_t lsb) noexcept {
    // 14-bit unsigned value packed as: msb<<6 | (lsb & 0xFC) >> 2.
    const uint16_t msb_data = static_cast<uint16_t>(msb) << 6;
    const uint16_t lsb_data = (lsb & 0xFCu) >> 2;
    return static_cast<uint16_t>(msb_data | lsb_data);
}

// ─── Compensation polynomials (vendored verbatim) ────────────────────
// Source: Bosch BMM150 SensorAPI bmm150.c §1624-1633 / §1696-1703.
// Output unit: micro-tesla (µT). Caller multiplies by 10 to get mGauss.
double Bmm150Driver::compensate_x(int16_t mag_x, uint16_t rhall, const Bmm150TrimData& trim) noexcept {
    if (mag_x == kOverflowXYAxes || rhall == 0 || trim.dig_xyz1 == 0) {
        return 0.0;
    }
    const double process_comp_x0 = static_cast<double>(trim.dig_xyz1) * 16384.0 / static_cast<double>(rhall);
    double retval = process_comp_x0 - 16384.0;
    const double process_comp_x1 = static_cast<double>(trim.dig_xy2) * (retval * retval / 268435456.0);
    const double process_comp_x2 = process_comp_x1 + retval * static_cast<double>(trim.dig_xy1) / 16384.0;
    const double process_comp_x3 = static_cast<double>(trim.dig_x2) + 160.0;
    const double process_comp_x4 = static_cast<double>(mag_x) * ((process_comp_x2 + 256.0) * process_comp_x3);
    retval = ((process_comp_x4 / 8192.0) + (static_cast<double>(trim.dig_x1) * 8.0)) / 16.0;
    return retval;
}

double Bmm150Driver::compensate_y(int16_t mag_y, uint16_t rhall, const Bmm150TrimData& trim) noexcept {
    if (mag_y == kOverflowXYAxes || rhall == 0 || trim.dig_xyz1 == 0) {
        return 0.0;
    }
    const double process_comp_y0 = static_cast<double>(trim.dig_xyz1) * 16384.0 / static_cast<double>(rhall);
    double retval = process_comp_y0 - 16384.0;
    const double process_comp_y1 = static_cast<double>(trim.dig_xy2) * (retval * retval / 268435456.0);
    const double process_comp_y2 = process_comp_y1 + retval * static_cast<double>(trim.dig_xy1) / 16384.0;
    const double process_comp_y3 = static_cast<double>(trim.dig_y2) + 160.0;
    const double process_comp_y4 = static_cast<double>(mag_y) * ((process_comp_y2 + 256.0) * process_comp_y3);
    retval = ((process_comp_y4 / 8192.0) + (static_cast<double>(trim.dig_y1) * 8.0)) / 16.0;
    return retval;
}

double Bmm150Driver::compensate_z(int16_t mag_z, uint16_t rhall, const Bmm150TrimData& trim) noexcept {
    if (mag_z == kOverflowZAxis || rhall == 0
        || trim.dig_z2 == 0 || trim.dig_z1 == 0 || trim.dig_xyz1 == 0) {
        return 0.0;
    }
    const double process_comp_z0 = static_cast<double>(mag_z) - static_cast<double>(trim.dig_z4);
    const double process_comp_z1 = static_cast<double>(rhall) - static_cast<double>(trim.dig_xyz1);
    const double process_comp_z2 = static_cast<double>(trim.dig_z3) * process_comp_z1;
    const double process_comp_z3 = static_cast<double>(trim.dig_z1) * static_cast<double>(rhall) / 32768.0;
    const double process_comp_z4 = static_cast<double>(trim.dig_z2) + process_comp_z3;
    const double process_comp_z5 = (process_comp_z0 * 131072.0) - process_comp_z2;
    return (process_comp_z5 / (process_comp_z4 * 4.0)) / 16.0;
}

// ─── Bus helpers ─────────────────────────────────────────────────────
jihad::hal::HalStatus
Bmm150Driver::register_read(Register reg, uint8_t* buf, std::size_t len) noexcept {
    if (cfg_.i2c == nullptr || buf == nullptr || len == 0) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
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
Bmm150Driver::register_write(Register reg, uint8_t value) noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    auto rc = cfg_.i2c->set_slave(cfg_.slave_addr);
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
Bmm150Driver::register_set_and_clear_bits(Register reg, uint8_t set_bits, uint8_t clear_bits) noexcept {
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
Bmm150Driver::check_register_(const RegisterCookbookEntry& e) noexcept {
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

// ─── Probe ───────────────────────────────────────────────────────────
jihad::hal::HalStatus
Bmm150Driver::probe() noexcept {
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }
    // PX4 retries the probe up to 3 times. The chip can be in suspend
    // (CHIP_ID reads 0x00) — that's also acceptable as long as
    // POWER_CONTROL.PWR_CTRL is clear.
    for (uint8_t attempt = 0; attempt < 3; ++attempt) {
        uint8_t pwr = 0;
        uint8_t chip_id = 0;
        auto rc1 = register_read(Register::POWER_CONTROL, &pwr, 1);
        auto rc2 = register_read(Register::CHIP_ID, &chip_id, 1);

        if (rc1 != jihad::hal::HalStatus::OK || rc2 != jihad::hal::HalStatus::OK) {
            cfg_.delay_us(1'000, cfg_.delay_user);
            continue;
        }
        if (chip_id == kExpectedChipId) {
            return jihad::hal::HalStatus::OK;
        }
        if (chip_id == 0 && (pwr & POWER_CONTROL_BIT::PWR_POWER_CONTROL) == 0) {
            // Chip is in suspend — also acceptable, the bring-up
            // sequence will pull it out via soft-reset.
            return jihad::hal::HalStatus::OK;
        }
        cfg_.delay_us(1'000, cfg_.delay_user);
    }
    ++counters_.bad_chip_id;
    return jihad::hal::HalStatus::DEVICE_ABSENT;
}

// ─── Power off + soft reset + POR wait ───────────────────────────────
jihad::hal::HalStatus
Bmm150Driver::wake_from_suspend_() noexcept {
    auto rc = soft_reset();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    cfg_.delay_us(kPowerControlSettleUs, cfg_.delay_user);

    // The reset bit self-clears, but the explicit POWER write is retained
    // from the electrically proven donor sequence. It also makes the final
    // state independent of a slow POR clear.
    rc = register_write(Register::POWER_CONTROL,
                        POWER_CONTROL_BIT::PWR_POWER_CONTROL);
    cfg_.delay_us(kPowerControlSettleUs, cfg_.delay_user);
    return rc;
}

jihad::hal::HalStatus
Bmm150Driver::soft_reset() noexcept {
    ++counters_.reset_attempts;
    return register_write(Register::POWER_CONTROL,
                          static_cast<uint8_t>(POWER_CONTROL_BIT::PWR_SOFT_RESET |
                                               POWER_CONTROL_BIT::PWR_POWER_CONTROL));
}

jihad::hal::HalStatus
Bmm150Driver::wait_for_reset(uint32_t timeout_ms) noexcept {
    // PX4 waits for: CHIP_ID == 0x32 AND PWR_CTRL=1 AND SOFT_RESET=0
    // AND OP_MODE == Opmode_Sleep.
    const uint32_t budget_us = timeout_ms * 1000;
    uint32_t elapsed_us = 0;
    while (elapsed_us < budget_us) {
        uint8_t chip_id = 0;
        uint8_t pwr     = 0;
        uint8_t op_mode = 0;
        auto rc1 = register_read(Register::CHIP_ID, &chip_id, 1);
        auto rc2 = register_read(Register::POWER_CONTROL, &pwr, 1);
        auto rc3 = register_read(Register::OP_MODE, &op_mode, 1);
        if (rc1 == jihad::hal::HalStatus::OK
            && rc2 == jihad::hal::HalStatus::OK
            && rc3 == jihad::hal::HalStatus::OK
            && chip_id == kExpectedChipId
            && (pwr & POWER_CONTROL_BIT::PWR_POWER_CONTROL)
            && (pwr & POWER_CONTROL_BIT::PWR_SOFT_RESET) == 0
            && op_mode == OP_MODE_BIT::OPMODE_SLEEP) {
            return jihad::hal::HalStatus::OK;
        }
        cfg_.delay_us(kResetPollStepUs, cfg_.delay_user);
        elapsed_us += kResetPollStepUs;
    }
    return jihad::hal::HalStatus::TIMEOUT;
}

// ─── Self-test ───────────────────────────────────────────────────────
jihad::hal::HalStatus
Bmm150Driver::run_self_test() noexcept {
    // Per PX4 STATE::SELF_TEST_CHECK: set OP_MODE.Self_Test, wait,
    // then check that OP_MODE.Self_Test cleared AND DATAX_LSB.Bit0 +
    // DATAY_LSB.Bit0 + DATAZ_LSB.Bit0 are all set. Retry up to
    // cfg_.self_test_max_retries.
    for (uint8_t attempt = 0; attempt < cfg_.self_test_max_retries; ++attempt) {
        auto rc = register_set_and_clear_bits(Register::OP_MODE,
                                              OP_MODE_BIT::OPMODE_SELF_TEST,
                                              0);
        if (rc != jihad::hal::HalStatus::OK) {
            ++counters_.self_test_failed;
            continue;
        }

        // PX4 waits 10 ms for self-test to settle, then polls for
        // up to 3 s in 100 ms steps.
        cfg_.delay_us(kSelfTestSettleUs, cfg_.delay_user);

        bool cleared = false;
        uint32_t poll_us = 0;
        const uint32_t poll_budget_us = kSelfTestPollMaxMs * 1000;
        while (poll_us < poll_budget_us) {
            uint8_t op_mode = 0;
            auto rc_op = register_read(Register::OP_MODE, &op_mode, 1);
            if (rc_op == jihad::hal::HalStatus::OK
                && (op_mode & OP_MODE_BIT::OPMODE_SELF_TEST) == 0) {
                cleared = true;
                break;
            }
            cfg_.delay_us(kSelfTestPollStepUs, cfg_.delay_user);
            poll_us += kSelfTestPollStepUs;
        }
        if (!cleared) {
            ++counters_.self_test_failed;
            continue;
        }

        uint8_t dx = 0, dy = 0, dz = 0;
        auto rc_dx = register_read(Register::DATAX_LSB, &dx, 1);
        auto rc_dy = register_read(Register::DATAY_LSB, &dy, 1);
        auto rc_dz = register_read(Register::DATAZ_LSB, &dz, 1);
        if (rc_dx != jihad::hal::HalStatus::OK
            || rc_dy != jihad::hal::HalStatus::OK
            || rc_dz != jihad::hal::HalStatus::OK) {
            ++counters_.self_test_failed;
            continue;
        }
        const bool x_ok = (dx & bits::Bit0) != 0;
        const bool y_ok = (dy & bits::Bit0) != 0;
        const bool z_ok = (dz & bits::Bit0) != 0;
        if (x_ok && y_ok && z_ok) {
            return jihad::hal::HalStatus::OK;
        }
        ++counters_.self_test_failed;
    }
    return jihad::hal::HalStatus::CRC_ERROR;
}

// ─── Trim block (3 bursts) ───────────────────────────────────────────
jihad::hal::HalStatus
Bmm150Driver::read_trim_block() noexcept {
    // Layout per PX4 STATE::READ_TRIM:
    //   DIG_X1     (0x5D) +  2 bytes → x1, y1
    //   DIG_Z4_LSB (0x62) +  4 bytes → z4_lsb, z4_msb, x2, y2
    //   DIG_Z2_LSB (0x68) + 10 bytes → z2_lsb, z2_msb, z1_lsb, z1_msb,
    //                                  xyz1_lsb, xyz1_msb&0x7F,
    //                                  z3_lsb, z3_msb, xy2, xy1
    uint8_t x1y1[2] {};
    auto rc = register_read(Register::DIG_X1, x1y1, sizeof(x1y1));
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.trim_read_failures;
        return rc;
    }

    uint8_t xyz_data[4] {};
    rc = register_read(Register::DIG_Z4_LSB, xyz_data, sizeof(xyz_data));
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.trim_read_failures;
        return rc;
    }

    uint8_t xy1xy2[10] {};
    rc = register_read(Register::DIG_Z2_LSB, xy1xy2, sizeof(xy1xy2));
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.trim_read_failures;
        return rc;
    }

    Bmm150TrimData t{};
    t.dig_x1 = static_cast<int8_t>(x1y1[0]);
    t.dig_y1 = static_cast<int8_t>(x1y1[1]);

    t.dig_x2 = static_cast<int8_t>(xyz_data[2]);
    t.dig_y2 = static_cast<int8_t>(xyz_data[3]);

    auto u16 = [](uint8_t lo, uint8_t hi) -> uint16_t {
        return static_cast<uint16_t>((static_cast<uint16_t>(hi) << 8) | lo);
    };
    auto i16 = [](uint8_t lo, uint8_t hi) -> int16_t {
        return static_cast<int16_t>((static_cast<uint16_t>(hi) << 8) | lo);
    };

    t.dig_z1   = u16(xy1xy2[2], xy1xy2[3]);
    t.dig_z2   = i16(xy1xy2[0], xy1xy2[1]);
    t.dig_z3   = i16(xy1xy2[6], xy1xy2[7]);
    t.dig_z4   = i16(xyz_data[0], xyz_data[1]);
    t.dig_xy1  = xy1xy2[9];
    t.dig_xy2  = static_cast<int8_t>(xy1xy2[8]);
    t.dig_xyz1 = u16(xy1xy2[4], static_cast<uint8_t>(xy1xy2[5] & 0x7F));

    if (t.dig_xyz1 == 0 || t.dig_z2 == 0 || t.dig_z1 == 0) {
        // PX4 treats this as "trim not yet ready" — caller resets.
        ++counters_.trim_read_failures;
        return jihad::hal::HalStatus::CRC_ERROR;
    }
    trim_ = t;
    return jihad::hal::HalStatus::OK;
}

// ─── Apply register cookbook + verify ────────────────────────────────
jihad::hal::HalStatus
Bmm150Driver::configure() noexcept {
    for (uint8_t i = 0; i < kCookbookSize; ++i) {
        const auto& e = kCookbook[i];
        auto rc = register_set_and_clear_bits(e.reg, e.set_bits, e.clear_bits);
        if (rc != jihad::hal::HalStatus::OK) {
            ++counters_.configure_failures;
            return rc;
        }
    }
    for (uint8_t i = 0; i < kCookbookSize; ++i) {
        auto rc = check_register_(kCookbook[i]);
        if (rc != jihad::hal::HalStatus::OK) {
            ++counters_.configure_failures;
            return rc;
        }
    }
    return jihad::hal::HalStatus::OK;
}

// ─── Synchronous bring-up ────────────────────────────────────────────
jihad::hal::HalStatus
Bmm150Driver::init() {
    initialised_ = false;
    trim_ = Bmm150TrimData{};
    if (cfg_.i2c == nullptr) {
        return jihad::hal::HalStatus::INVALID_PARAM;
    }

    // Do not read identity first. BMM150 deliberately returns zeros in
    // suspend; the mPilot reference wakes it with bounded writes before
    // CHIP_ID is used as evidence.
    auto rc = wake_from_suspend_();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    rc = probe();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }
    rc = wait_for_reset(kResetWaitMaxMs);
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    rc = run_self_test();
    if (rc != jihad::hal::HalStatus::OK) {
        if (cfg_.require_self_test_pass) {
            return rc;
        }
        // PX4: "reluctantly proceed" after 5 retries — bump the
        // counter and keep going. Caller still sees the failure via
        // counters().self_test_failed.
    }

    rc = read_trim_block();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    rc = configure();
    if (rc != jihad::hal::HalStatus::OK) {
        return rc;
    }

    initialised_ = true;
    return jihad::hal::HalStatus::OK;
}

// ─── Single sample (9-byte burst → parse → compensate) ───────────────
Bmm150Driver::SampleResult
Bmm150Driver::sample_once() noexcept {
    SampleResult out{};
    if (!initialised_) {
        out.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return out;
    }
    if (cfg_.i2c == nullptr) {
        out.status = jihad::hal::HalStatus::INVALID_PARAM;
        return out;
    }

    uint8_t buf[9] {};
    auto rc = register_read(Register::DATAX_LSB, buf, sizeof(buf));
    if (rc != jihad::hal::HalStatus::OK) {
        ++counters_.reads_failed;
        out.status = rc;
        return out;
    }

    out.x_raw      = combine_xy_int13(buf[1], buf[0]);
    out.y_raw      = combine_xy_int13(buf[3], buf[2]);
    out.z_raw      = combine_z_int15(buf[5], buf[4]);
    out.rhall      = combine_rhall_uint14(buf[7], buf[6]);
    out.status_reg = buf[8];
    out.data_ready = (buf[6] & bits::Bit0) != 0;
    out.overflow   = (out.status_reg & STATUS_BIT::STATUS_OVERFLOW) != 0;

    if (!out.data_ready || out.rhall == 0) {
        ++counters_.no_data_ready;
        out.status = jihad::hal::HalStatus::DEVICE_ABSENT;
        return out;
    }
    if (out.overflow
        || out.x_raw == kOverflowXYAxes
        || out.y_raw == kOverflowXYAxes
        || out.z_raw == kOverflowZAxis) {
        ++counters_.overflow_events;
        out.status = jihad::hal::HalStatus::CRC_ERROR;
        return out;
    }

    const double x_ut = compensate_x(out.x_raw, out.rhall, trim_);
    const double y_ut = compensate_y(out.y_raw, out.rhall, trim_);
    const double z_ut = compensate_z(out.z_raw, out.rhall, trim_);
    out.x_mgauss = x_ut * kMgaussPerMicroTesla;
    out.y_mgauss = y_ut * kMgaussPerMicroTesla;
    out.z_mgauss = z_ut * kMgaussPerMicroTesla;
    out.status   = jihad::hal::HalStatus::OK;
    ++counters_.reads_ok;
    return out;
}

jihad::hal::MagSample
Bmm150Driver::read() {
    jihad::hal::MagSample s{};
    if (!initialised_) {
        s.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return s;
    }
    auto r = sample_once();
    s.field_mgauss[0] = r.x_mgauss;
    s.field_mgauss[1] = r.y_mgauss;
    s.field_mgauss[2] = r.z_mgauss;
    s.temperature_c   = 0.0;
    s.timestamp_us    = 0;
    s.status          = r.status;
    if (r.status == jihad::hal::HalStatus::OK) {
        s.sample_count = jihad::hal::next_sample_count(sample_count_);
    } else {
        s.sample_count = sample_count_;
    }
    return s;
}

}  // namespace jihad::drivers::bmm150
