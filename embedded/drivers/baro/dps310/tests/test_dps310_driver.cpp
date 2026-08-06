// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/baro/dps310/tests/test_dps310_driver.cpp
// @req SR-DRV-004, SR-DRV-007, SR-DRV-BARO-DPS310-001
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the DPS310 I²C baro driver (J-R2.3.X-dps310).
//
// A mock I²C bus (`Dps310Mock`) simulates the chip's behaviour:
//   * ID register pre-loaded to 0x10 (kRevAndProdId).
//   * MEAS_CFG initially clear; tests set COEF_RDY/SENSOR_RDY before
//     `wait_for_coef_ready()` to simulate the ~50 ms calibration ready
//     wait.
//   * Calibration block at register 0x10..0x21 (18 bytes) is fixed to
//     a known fixture so the compensation polynomial is deterministic.
//   * P/T raw bytes at 0x00..0x05 are settable for compensation tests.
//   * RESET register write of 0x09 (SOFT_RST) clears MEAS_CFG.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/baro/dps310/dps310_driver.hpp"
#include "drivers/baro/dps310/registers.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <array>
#include <cstdint>
#include <cstring>

using namespace jihad::drivers::dps310;
using jihad::hal::HalStatus;
using jihad::hal::II2c;
using jihad::hal::BaroSample;

namespace {

// ─────────────────────────────────────────────────────────────────────
// Dps310Mock — I²C slave that simulates DPS310.
// ─────────────────────────────────────────────────────────────────────
class Dps310Mock final : public II2c {
public:
    Dps310Mock() {
        std::memset(regs_.data(), 0, regs_.size());
        regs_[static_cast<size_t>(Register::ID)] = kRevAndProdId;
        // Default COEF_SRCE = 0 (low temperature source).
        regs_[static_cast<size_t>(Register::COEF_SRCE)] = 0;
    }

    HalStatus open(const char*, uint32_t) override { is_open_ = true; return HalStatus::OK; }
    HalStatus close() override { is_open_ = false; return HalStatus::OK; }
    bool      is_open() const override { return is_open_; }
    const char* name() const override { return "dps310-mock"; }

    HalStatus set_slave(uint8_t addr) override {
        slave_addr_ = addr;
        ++slave_set_calls_;
        return HalStatus::OK;
    }

    HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) override {
        if (force_bus_error_) return HalStatus::BUS_ERROR;
        if (buf == nullptr) return HalStatus::INVALID_PARAM;
        for (std::size_t i = 0; i < len; ++i) {
            buf[i] = regs_[(reg + i) & 0xFF];
        }
        ++reads_;
        return HalStatus::OK;
    }

    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
        if (force_bus_error_) return HalStatus::BUS_ERROR;
        if (buf == nullptr || len == 0) return HalStatus::INVALID_PARAM;
        for (std::size_t i = 0; i < len; ++i) {
            const uint8_t addr = static_cast<uint8_t>(reg + i);
            regs_[addr] = buf[i];
            on_write_(addr, buf[i]);
        }
        ++writes_;
        return HalStatus::OK;
    }

    void    set_reg(Register r, uint8_t v) noexcept { regs_[static_cast<size_t>(r)] = v; }
    uint8_t get_reg(Register r) const noexcept      { return regs_[static_cast<size_t>(r)]; }
    void    set_reg_byte(uint8_t addr, uint8_t v) noexcept { regs_[addr] = v; }
    uint8_t slave_addr() const noexcept { return slave_addr_; }
    uint32_t reads() const noexcept     { return reads_; }
    uint32_t writes() const noexcept    { return writes_; }
    uint32_t slave_set_calls() const noexcept { return slave_set_calls_; }
    void    force_bus_error(bool v) { force_bus_error_ = v; }

    // Load an 18-byte calibration block into 0x10..0x21.
    void set_calibration_bytes(const uint8_t coef[18]) {
        for (int i = 0; i < 18; ++i) {
            regs_[(static_cast<uint8_t>(Register::COEF) + i) & 0xFF] = coef[i];
        }
    }

    // Test helper: mark the device as "calibration + sensor ready".
    void mark_ready() {
        regs_[static_cast<size_t>(Register::MEAS_CFG)] |= (COEF_RDY | SENSOR_RDY);
    }

    void mark_p_t_ready() {
        regs_[static_cast<size_t>(Register::MEAS_CFG)] |= (PRS_RDY | TMP_RDY);
    }

    // Set a 24-bit signed value at PSR_B2..PSR_B0 (big-endian).
    void set_p_raw_24(int32_t v) {
        regs_[static_cast<size_t>(Register::PSR_B2)] = static_cast<uint8_t>((v >> 16) & 0xFF);
        regs_[static_cast<size_t>(Register::PSR_B1)] = static_cast<uint8_t>((v >> 8) & 0xFF);
        regs_[static_cast<size_t>(Register::PSR_B0)] = static_cast<uint8_t>(v & 0xFF);
    }

    // Set a 24-bit signed value at TMP_B2..TMP_B0 (big-endian).
    void set_t_raw_24(int32_t v) {
        regs_[static_cast<size_t>(Register::TMP_B2)] = static_cast<uint8_t>((v >> 16) & 0xFF);
        regs_[static_cast<size_t>(Register::TMP_B1)] = static_cast<uint8_t>((v >> 8) & 0xFF);
        regs_[static_cast<size_t>(Register::TMP_B0)] = static_cast<uint8_t>(v & 0xFF);
    }

private:
    void on_write_(uint8_t addr, uint8_t value) {
        if (addr == static_cast<uint8_t>(Register::RESET) && value == SOFT_RST) {
            // Clear MEAS_CFG; the real chip re-asserts COEF_RDY/SENSOR_RDY
            // after ~40 ms internal calibration. Tests that want the
            // happy path set `auto_ready_after_reset_` so the mock mimics
            // that automatically without having to mark_ready() again.
            regs_[static_cast<size_t>(Register::MEAS_CFG)] = 0;
            if (auto_ready_after_reset_) {
                regs_[static_cast<size_t>(Register::MEAS_CFG)] |=
                    static_cast<uint8_t>(COEF_RDY | SENSOR_RDY);
            }
        }
    }

public:
    bool     auto_ready_after_reset_ {false};

    std::array<uint8_t, 256> regs_;
    uint32_t reads_           {0};
    uint32_t writes_          {0};
    uint32_t slave_set_calls_ {0};
    uint8_t  slave_addr_      {0};
    bool     is_open_         {false};
    bool     force_bus_error_ {false};
};

// Spy delay callback.
uint64_t g_delay_total_us = 0;
void spy_delay(uint32_t us) { g_delay_total_us += us; }

Dps310Config make_cfg(Dps310Mock& mock) {
    Dps310Config cfg{};
    cfg.i2c = &mock;
    cfg.slave_addr = kI2cAddr_SDO_LOW;
    cfg.delay_us = &spy_delay;
    return cfg;
}

// Fixture calibration bytes — chosen so the compensation polynomial
// produces non-zero coefficients of every sign. These are not
// device-realistic, but they exercise sign extension across all field
// widths (12/16/20-bit).
const uint8_t kFixtureCoef[18] = {
    // c0 [11:4]=0x10, c0 [3:0]=0x2 → c0 = 0x102 = 258 → sign_extend(258,12)=258
    // c1 [11:8]=0x5, c1 [7:0]=0x55 → c1 = 0x555 = 1365 → sign_extend(1365,12)=1365
    0x10, 0x25, 0x55,
    // c00 [19:12]=0x12, [11:4]=0x34, [3:0]=0x5 → c00 = 0x12345
    // c10 [19:16]=0x6, [15:8]=0x78, [7:0]=0x9A → c10 = 0x6789A
    0x12, 0x34, 0x56, 0x78, 0x9A,
    // c01 = 0x0011 = 17
    0x00, 0x11,
    // c11 = 0xFFFF = -1
    0xFF, 0xFF,
    // c20 = 0x0100 = 256
    0x01, 0x00,
    // c21 = 0x0001 = 1
    0x00, 0x01,
    // c30 = 0x0010 = 16
    0x00, 0x10,
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction + identity
// ─────────────────────────────────────────────────────────────────────
TEST(Dps310Driver, NameIsDps310) {
    Dps310Mock m;
    Dps310Driver drv(make_cfg(m));
    EXPECT_STREQ(drv.name(), "dps310");
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 32.0);
}

TEST(Dps310Driver, InitFailsOnNullI2c) {
    Dps310Config cfg{};
    Dps310Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Dps310Driver, ReadBeforeInitReturnsNotInitialized) {
    Dps310Mock m;
    Dps310Driver drv(make_cfg(m));
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
}

// ─────────────────────────────────────────────────────────────────────
// Probe + reset
// ─────────────────────────────────────────────────────────────────────
TEST(Dps310Driver, ProbeAcceptsCorrectChipId) {
    Dps310Mock m;
    Dps310Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.probe());
}

TEST(Dps310Driver, ProbeRejectsWrongChipId) {
    Dps310Mock m;
    m.set_reg(Register::ID, 0xAB);
    Dps310Driver drv(make_cfg(m));
    EXPECT_FALSE(drv.probe());
    EXPECT_EQ(drv.counters().bad_chip_id, 1u);
}

TEST(Dps310Driver, SoftResetWritesCommandAndDelays) {
    Dps310Mock m;
    Dps310Driver drv(make_cfg(m));
    g_delay_total_us = 0;
    EXPECT_TRUE(drv.soft_reset());
    EXPECT_EQ(drv.counters().reset_attempts, 1u);
    EXPECT_EQ(m.get_reg(Register::RESET), static_cast<uint8_t>(SOFT_RST));
    EXPECT_GE(g_delay_total_us, kSoftResetDelayUs);
}

// ─────────────────────────────────────────────────────────────────────
// Calibration ready + read
// ─────────────────────────────────────────────────────────────────────
TEST(Dps310Driver, WaitForCoefReadyReturnsTrueWhenBothBitsSet) {
    Dps310Mock m;
    m.mark_ready();
    Dps310Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.wait_for_coef_ready());
    EXPECT_EQ(drv.counters().coef_ready_timeout, 0u);
}

TEST(Dps310Driver, WaitForCoefReadyTimesOutWhenBitsNeverSet) {
    Dps310Mock m;
    Dps310Driver drv(make_cfg(m));
    g_delay_total_us = 0;
    EXPECT_FALSE(drv.wait_for_coef_ready());
    EXPECT_EQ(drv.counters().coef_ready_timeout, 1u);
    EXPECT_GE(g_delay_total_us, kCoefReadyTimeoutUs);
}

TEST(Dps310Driver, ReadCalibrationUnpacksFixtureFromMock) {
    Dps310Mock m;
    m.set_calibration_bytes(kFixtureCoef);
    Dps310Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.read_calibration());
    const auto& c = drv.calibration();
    EXPECT_EQ(c.c0,  258);
    EXPECT_EQ(c.c1,  1365);
    EXPECT_EQ(c.c00, 0x12345);
    EXPECT_EQ(c.c10, 0x6789A);
    EXPECT_EQ(c.c01, 17);
    EXPECT_EQ(c.c11, -1);
    EXPECT_EQ(c.c20, 256);
    EXPECT_EQ(c.c21, 1);
    EXPECT_EQ(c.c30, 16);
}

TEST(Dps310Driver, ReadCalibrationFailsOnBusError) {
    Dps310Mock m;
    m.force_bus_error(true);
    Dps310Driver drv(make_cfg(m));
    EXPECT_FALSE(drv.read_calibration());
    EXPECT_EQ(drv.counters().configure_failures, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Measurement configuration
// ─────────────────────────────────────────────────────────────────────
TEST(Dps310Driver, ConfigureMeasurementSetsExpectedRegisters) {
    Dps310Mock m;
    Dps310Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.configure_measurement());
    EXPECT_EQ(m.get_reg(Register::PRS_CFG),
              static_cast<uint8_t>(PM_RATE_32HZ | PM_PRC_16));
    EXPECT_EQ(m.get_reg(Register::TMP_CFG) & (TMP_RATE_32HZ | TMP_PRC_16),
              static_cast<uint8_t>(TMP_RATE_32HZ | TMP_PRC_16));
    EXPECT_EQ(m.get_reg(Register::CFG_REG),
              static_cast<uint8_t>(T_SHIFT | P_SHIFT));
    EXPECT_EQ(m.get_reg(Register::MEAS_CFG) & MEAS_CTRL_CONT,
              static_cast<uint8_t>(MEAS_CTRL_CONT));
}

// ─────────────────────────────────────────────────────────────────────
// End-to-end init() + slave addr handling
// ─────────────────────────────────────────────────────────────────────
TEST(Dps310Driver, InitHappyPathReturnsOk) {
    Dps310Mock m;
    m.set_calibration_bytes(kFixtureCoef);
    m.auto_ready_after_reset_ = true;   // chip raises COEF/SENSOR ready post-reset
    Dps310Driver drv(make_cfg(m));
    EXPECT_EQ(drv.init(), HalStatus::OK);
    EXPECT_TRUE(drv.is_initialised());
    EXPECT_EQ(m.slave_addr(), kI2cAddr_SDO_LOW);
    EXPECT_EQ(m.slave_set_calls(), 1u);
}

TEST(Dps310Driver, InitFailsDeviceAbsentOnBadChipId) {
    Dps310Mock m;
    m.set_reg(Register::ID, 0x99);
    m.auto_ready_after_reset_ = true;
    Dps310Driver drv(make_cfg(m));
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
}

TEST(Dps310Driver, InitTimesOutIfCoefReadyNeverSet) {
    Dps310Mock m;
    m.set_calibration_bytes(kFixtureCoef);
    Dps310Driver drv(make_cfg(m));
    EXPECT_EQ(drv.init(), HalStatus::TIMEOUT);
}

TEST(Dps310Driver, InitFailsDeviceAbsentOnBusErrorBeforeProbe) {
    Dps310Mock m;
    m.set_calibration_bytes(kFixtureCoef);
    m.auto_ready_after_reset_ = true;
    m.force_bus_error(true);
    Dps310Driver drv(make_cfg(m));
    // probe() reads the ID register → transport fails → register_read_()
    // returns 0 → probe() sees bad_chip_id → init() returns DEVICE_ABSENT
    // (this is the documented failure mode for a bus that is dead before
    // any other step can run).
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
}

// ─────────────────────────────────────────────────────────────────────
// Sample reads + compensation
// ─────────────────────────────────────────────────────────────────────
TEST(Dps310Driver, ReadReturnsCachedSampleWhenNoNewDataReady) {
    Dps310Mock m;
    m.set_calibration_bytes(kFixtureCoef);
    m.auto_ready_after_reset_ = true;
    Dps310Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // configure_measurement() sets MEAS_CFG to MEAS_CTRL_CONT (no PRS_RDY/
    // TMP_RDY); driver therefore sees "not ready" and returns the cached
    // (just-initialised) sample with status=OK.
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(s.sample_count, 0U)
        << "no conversion has completed, so no physical identity exists";
    EXPECT_GE(drv.counters().reads_not_ready, 1u);
}

TEST(Dps310Driver, ReadComputesCompensatedPressureAndTemp) {
    Dps310Mock m;
    m.set_calibration_bytes(kFixtureCoef);
    m.auto_ready_after_reset_ = true;
    Dps310Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // Inject deterministic raw values; mark the P/T ready bits so the
    // driver does the read this time.
    m.set_p_raw_24(123456);
    m.set_t_raw_24(-65536);
    m.mark_p_t_ready();

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(s.sample_count, 1U);

    // Compare against pure-helper recomputation.
    const auto& c = drv.calibration();
    const double expected_p = Dps310Driver::compensate_pressure_pa(
        123456, -65536, c);
    const double expected_t = Dps310Driver::compensate_temperature_c(
        -65536, c);
    EXPECT_NEAR(s.pressure_pa,   expected_p, 1e-6);
    EXPECT_NEAR(s.temperature_c, expected_t, 1e-6);
    EXPECT_GE(drv.counters().reads_ok, 1u);

    m.set_reg(Register::MEAS_CFG, 0U);
    const auto cached = drv.read();
    EXPECT_EQ(cached.status, HalStatus::OK);
    EXPECT_EQ(cached.sample_count, s.sample_count)
        << "a cached conversion must preserve physical identity";
}

TEST(Dps310Driver, ReadReturnsBusErrorOnTransportFailure) {
    Dps310Mock m;
    m.set_calibration_bytes(kFixtureCoef);
    m.auto_ready_after_reset_ = true;
    Dps310Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    m.mark_p_t_ready();
    m.force_bus_error(true);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_EQ(s.sample_count, 0U);
}

// ─────────────────────────────────────────────────────────────────────
// Pure helpers — exhaustively exercised since they encode datasheet
// math and protect against drift if the polynomial is ever touched.
// ─────────────────────────────────────────────────────────────────────
TEST(Dps310Helpers, SignExtend12Bit) {
    EXPECT_EQ(Dps310Driver::sign_extend(0, 12), 0);
    EXPECT_EQ(Dps310Driver::sign_extend(2047, 12), 2047);   // max positive
    EXPECT_EQ(Dps310Driver::sign_extend(2048, 12), -2048);  // sign bit set
    EXPECT_EQ(Dps310Driver::sign_extend(0xFFF, 12), -1);    // all ones
}

TEST(Dps310Helpers, SignExtend16Bit) {
    EXPECT_EQ(Dps310Driver::sign_extend(0x7FFF, 16),  32767);
    EXPECT_EQ(Dps310Driver::sign_extend(0x8000, 16), -32768);
    EXPECT_EQ(Dps310Driver::sign_extend(0xFFFF, 16), -1);
}

TEST(Dps310Helpers, SignExtend20Bit) {
    EXPECT_EQ(Dps310Driver::sign_extend(0x7FFFF, 20),  524287);
    EXPECT_EQ(Dps310Driver::sign_extend(0x80000, 20), -524288);
}

TEST(Dps310Helpers, SignExtend24BitForPRaw) {
    EXPECT_EQ(Dps310Driver::sign_extend(0x7FFFFF, 24),  8388607);
    EXPECT_EQ(Dps310Driver::sign_extend(0x800000, 24), -8388608);
}

TEST(Dps310Helpers, UnpackPOrT24IsBigEndianAndSignAware) {
    EXPECT_EQ(Dps310Driver::unpack_p_or_t_24(0x00, 0x00, 0x00), 0);
    EXPECT_EQ(Dps310Driver::unpack_p_or_t_24(0x7F, 0xFF, 0xFF), 8388607);
    EXPECT_EQ(Dps310Driver::unpack_p_or_t_24(0x80, 0x00, 0x00), -8388608);
    EXPECT_EQ(Dps310Driver::unpack_p_or_t_24(0xFF, 0xFF, 0xFF), -1);
}

TEST(Dps310Helpers, AltitudeIsaIsZeroAtSeaLevel) {
    EXPECT_NEAR(Dps310Driver::altitude_isa_m(101325.0, 101325.0), 0.0, 1e-6);
}

TEST(Dps310Helpers, AltitudeIsaPositiveAtLowerPressure) {
    // ~890 hPa ≈ 1000 m altitude. Allow ±5 m for ISA fit.
    const double h = Dps310Driver::altitude_isa_m(89000.0, 101325.0);
    EXPECT_NEAR(h, 1085.0, 5.0);
}

TEST(Dps310Helpers, AltitudeIsaHandlesInvalidInputs) {
    EXPECT_DOUBLE_EQ(Dps310Driver::altitude_isa_m(0.0,    101325.0), 0.0);
    EXPECT_DOUBLE_EQ(Dps310Driver::altitude_isa_m(101325.0,      0.0), 0.0);
}

TEST(Dps310Helpers, UnpackCalibrationCoefficientsMatchesByteLayout) {
    const auto c = Dps310Driver::unpack_calibration_coefficients(kFixtureCoef);
    EXPECT_EQ(c.c0,  258);
    EXPECT_EQ(c.c1,  1365);
    EXPECT_EQ(c.c00, 0x12345);
    EXPECT_EQ(c.c10, 0x6789A);
    EXPECT_EQ(c.c01, 17);
    EXPECT_EQ(c.c11, -1);
    EXPECT_EQ(c.c20, 256);
    EXPECT_EQ(c.c21, 1);
    EXPECT_EQ(c.c30, 16);
}

TEST(Dps310Helpers, CompensateTemperatureMatchesPx4Formula) {
    CalibrationCoefficients c{};
    c.c0 = 1024;
    c.c1 = 2048;
    // Traw = +kScaleFactor_16x → Traw_sc = +1.0 → Tcomp = 1024·0.5 + 2048·1 = 2560
    const int32_t Traw = static_cast<int32_t>(kScaleFactor_16x);
    EXPECT_NEAR(Dps310Driver::compensate_temperature_c(Traw, c), 2560.0, 1e-6);
}

TEST(Dps310Helpers, CompensatePressureMatchesPx4Formula) {
    CalibrationCoefficients c{};
    c.c00 = 1'000'000;       // int32 (20-bit signed datasheet field)
    c.c10 = 200'000;         // int32 (20-bit signed datasheet field)
    c.c20 = 20'000;          // int16 — keep within ±32767 (16-bit datasheet field)
    c.c30 = 1'000;           // int16
    c.c01 = 100;             // int16
    c.c11 = 10;              // int16
    c.c21 = 2;               // int16
    // Praw_sc = 0, Traw_sc = 0 → Pcomp = c00.
    EXPECT_NEAR(Dps310Driver::compensate_pressure_pa(0, 0, c), 1'000'000.0, 1e-6);
    // Praw_sc = 1, Traw_sc = 0:
    //   Pcomp = c00 + 1·(c10 + 1·(c20 + 1·c30)) = c00 + c10 + c20 + c30
    //         = 1_000_000 + 200_000 + 20_000 + 1_000 = 1_221_000.
    const int32_t Praw = static_cast<int32_t>(kScaleFactor_16x);
    EXPECT_NEAR(Dps310Driver::compensate_pressure_pa(Praw, 0, c),
                 1'221'000.0, 1e-6);
}
