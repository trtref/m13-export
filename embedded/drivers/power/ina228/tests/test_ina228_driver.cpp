// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/power/ina228/tests/test_ina228_driver.cpp
// @req SR-DRV-INA228-001
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for jihad::drivers::ina228::Ina228Driver.
//
// A `FakeIna228` II2c slave models the INA228 register file with mixed
// 16-bit and 24-bit registers (the driver reads each at its datasheet
// width, big-endian). Coverage explicitly guards the six defects fixed
// vs the native firmware:
//   1. probe checks MANUFACTURER_ID(0x3E)==0x5449 AND DEVICE_ID die
//      field ==0x228 (firmware compared DEVICE_ID to 0x5449 → bug).
//   2. POWER read as 24-bit with power_lsb = 3.2×current_lsb.
//   3. register I/O is pure (no globals).
//   4. ADC_CONFIG (0x01) is written + read back.
//   5. every bus fault propagates (fail-loud).
//   6. clean INA228 conversions (VBUS/VSHUNT/CURRENT/DIETEMP LSBs).
// ─────────────────────────────────────────────────────────────────────

#include "drivers/power/ina228/ina228_driver.hpp"
#include "drivers/power/ina228/registers.hpp"

#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <map>

using namespace jihad::drivers::ina228;
using jihad::hal::HalStatus;
using jihad::hal::II2c;
using jihad::hal::PowerSample;

namespace {

// ─────────────────────────────────────────────────────────────────────
// FakeIna228 — stores each register as a uint32 and serves `len` bytes
// (2 or 3) big-endian, matching the INA228 width per register. Writes
// are 16-bit (config registers). RST self-clears like real silicon.
// ─────────────────────────────────────────────────────────────────────
class FakeIna228 final : public II2c {
public:
    HalStatus open(const char*, uint32_t) override { open_ = true; return HalStatus::OK; }
    HalStatus close() override { open_ = false; return HalStatus::OK; }
    HalStatus set_slave(uint8_t addr) override { last_slave_ = addr; return slave_status_; }
    bool is_open() const override { return open_; }
    const char* name() const override { return "fake-ina228"; }

    HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) override {
        ++read_calls_;
        if (fail_read_ != HalStatus::OK) return fail_read_;
        if (buf == nullptr || (len != 2 && len != 3)) return HalStatus::INVALID_PARAM;
        const auto it = regs_.find(reg);
        const uint32_t v = (it != regs_.end()) ? it->second : 0u;
        for (std::size_t i = 0; i < len; ++i) {
            buf[i] = static_cast<uint8_t>((v >> (8 * (len - 1 - i))) & 0xFF);
        }
        return HalStatus::OK;
    }

    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
        ++write_calls_;
        if (fail_write_ != HalStatus::OK) return fail_write_;
        if (len != 2 || buf == nullptr) return HalStatus::INVALID_PARAM;
        uint32_t v = (static_cast<uint32_t>(buf[0]) << 8) | buf[1];
        if (reg == reg_addr(Register::CONFIG) && (v & kCfgRst)) {
            v &= ~static_cast<uint32_t>(kCfgRst);   // RST self-clears
        }
        regs_[reg] = v;
        return HalStatus::OK;
    }

    // Programming hooks.
    void set_register(Register r, uint32_t value) { regs_[reg_addr(r)] = value; }
    uint32_t get_register(Register r) const {
        const auto it = regs_.find(reg_addr(r));
        return (it != regs_.end()) ? it->second : 0u;
    }
    void install_ina228_signature(uint16_t device_id = 0x2281) {
        set_register(Register::MANUFACTURER_ID, kMfgIdTi);
        set_register(Register::DEVICE_ID, device_id);
    }
    void fail_read(HalStatus s)  { fail_read_  = s; }
    void fail_write(HalStatus s) { fail_write_ = s; }
    uint8_t last_slave() const { return last_slave_; }

private:
    bool      open_        {false};
    uint8_t   last_slave_  {0};
    HalStatus slave_status_{HalStatus::OK};
    HalStatus fail_read_   {HalStatus::OK};
    HalStatus fail_write_  {HalStatus::OK};
    int       read_calls_  {0};
    int       write_calls_ {0};
    std::map<uint8_t, uint32_t> regs_;
};

Ina228Config default_cfg() {
    Ina228Config cfg;
    cfg.i2c_address  = kAddrDefault;
    cfg.r_shunt_ohms = 0.002;   // 2 mΩ (native firmware)
    cfg.max_current_a = 30.0;   // → current_lsb = 30/2^19, cal = 1500
    return cfg;
}

}  // namespace

// ─── Init / probe / calibration ──────────────────────────────────────
TEST(Ina228, InitProbesConfiguresCalibrates) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    EXPECT_EQ(drv.device_revision(), 0x1u);                       // 0x2281 → rev 1
    EXPECT_NEAR(drv.current_lsb_amps(), 30.0 / 524288.0, 1e-12);
    EXPECT_NEAR(drv.power_lsb_watts(), 3.2 * (30.0 / 524288.0), 1e-12);
    EXPECT_EQ(drv.calibration_value(), 1500u);                    // 13107.2e6·LSB·R
    EXPECT_EQ(bus.get_register(Register::SHUNT_CAL), 1500u);
    EXPECT_EQ(bus.get_register(Register::ADC_CONFIG), kAdcCfgDefault);  // defect #4 fixed
}

TEST(Ina228, ProbeRejectsWrongManufacturer) {
    FakeIna228 bus; bus.open("i2c", 100000);
    bus.set_register(Register::MANUFACTURER_ID, 0xBEEF);
    Ina228Driver drv(&bus, default_cfg());
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(drv.counters().mfg_mismatch, 1u);
}

// The native firmware compared DEVICE_ID(0x3F) to 0x5449 — exactly the
// manufacturer value. This proves we reject what that bug would accept.
TEST(Ina228, ProbeRejectsWrongDie) {
    FakeIna228 bus; bus.open("i2c", 100000);
    bus.set_register(Register::MANUFACTURER_ID, kMfgIdTi);
    bus.set_register(Register::DEVICE_ID, 0x5449);   // die field 0x544 != 0x228
    Ina228Driver drv(&bus, default_cfg());
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(drv.counters().die_mismatch, 1u);
}

TEST(Ina228, ProbeAcceptsAnyRevision) {
    FakeIna228 bus; bus.open("i2c", 100000);
    bus.install_ina228_signature(0x228F);   // die 0x228, rev 0xF
    Ina228Driver drv(&bus, default_cfg());
    EXPECT_EQ(drv.init(), HalStatus::OK);
    EXPECT_EQ(drv.device_revision(), 0xFu);
}

TEST(Ina228, InitFailsLoudOnBusErrorDuringProbe) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    bus.fail_read(HalStatus::BUS_ERROR);
    Ina228Driver drv(&bus, default_cfg());
    EXPECT_EQ(drv.init(), HalStatus::BUS_ERROR);
    EXPECT_GT(drv.counters().bus_errors, 0u);
}

TEST(Ina228, CalibrationInvalidRejected) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    auto cfg = default_cfg();
    cfg.max_current_a = 1e-9;   // current_lsb so tiny SHUNT_CAL underflows to 0
    cfg.r_shunt_ohms  = 1e-9;
    Ina228Driver drv(&bus, cfg);
    EXPECT_EQ(drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_EQ(drv.counters().calibration_failures, 1u);
}

// ─── Conversions ─────────────────────────────────────────────────────
TEST(Ina228, ReadConvertsBusVoltage) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // 12.0 V → value20 = 61440 (0xF000); raw24 = value20 << 4.
    bus.set_register(Register::VBUS, 0xF000u << 4);
    const PowerSample s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_NEAR(s.voltage_v, 12.0, 1e-4);
}

TEST(Ina228, ReadConvertsSignedCurrent) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // value20 = -100 → 20-bit two's complement 0xFFF9C; raw24 = <<4.
    bus.set_register(Register::CURRENT, 0xFFF9Cu << 4);
    const PowerSample s = drv.read();
    EXPECT_NEAR(s.current_a, -100.0 * (30.0 / 524288.0), 1e-9);
    EXPECT_LT(s.current_a, 0.0);   // sign preserved (defect-free)
}

TEST(Ina228, ReadConvertsPower24Bit) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // POWER is full 24-bit unsigned; power_lsb = 3.2 × current_lsb (defect #2).
    bus.set_register(Register::POWER, 10000u);
    const PowerSample s = drv.read();
    EXPECT_NEAR(s.power_w, 10000.0 * 3.2 * (30.0 / 524288.0), 1e-9);
}

TEST(Ina228, ReadConvertsShuntVoltage) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    bus.set_register(Register::VSHUNT, 5000u << 4);   // value20 = 5000
    const PowerSample s = drv.read();
    EXPECT_NEAR(s.shunt_voltage_v, 5000.0 * 312.5e-9, 1e-12);
}

TEST(Ina228, ReadConvertsDieTemperature) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    bus.set_register(Register::DIETEMP, 0x0C80u);   // 3200 × 7.8125 m°C = 25.0 °C
    drv.read();
    EXPECT_NEAR(drv.die_temperature_c(), 25.0, 1e-3);

    bus.set_register(Register::DIETEMP, 0xFB00u);   // int16 -1280 → -10.0 °C
    drv.read();
    EXPECT_NEAR(drv.die_temperature_c(), -10.0, 1e-3);
}

TEST(Ina228, MathOverflowFlagCounted) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.set_register(Register::DIAG_ALRT, kDiagMathOverflow);
    drv.read();
    EXPECT_GE(drv.counters().math_overflow_flags, 1u);
}

// ─── Fail-loud + lifecycle ───────────────────────────────────────────
TEST(Ina228, NotInitializedReadRejected) {
    FakeIna228 bus; bus.open("i2c", 100000);
    Ina228Driver drv(&bus, default_cfg());
    const PowerSample s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
    EXPECT_GT(drv.counters().reads_failed, 0u);
}

TEST(Ina228, ReadBusErrorPropagates) {
    FakeIna228 bus; bus.open("i2c", 100000); bus.install_ina228_signature();
    Ina228Driver drv(&bus, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.fail_read(HalStatus::BUS_ERROR);
    const PowerSample s = drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_GT(drv.counters().reads_failed, 0u);
}

// ─── Static scaling sanity ───────────────────────────────────────────
TEST(Ina228, PowerLsbIsThreePointTwoTimesCurrentLsb) {
    const double lsb = current_lsb_amps(30.0);
    EXPECT_NEAR(kPowerLsbFactor * lsb, 3.2 * lsb, 1e-15);
    EXPECT_NEAR(lsb, 30.0 / 524288.0, 1e-15);
}

TEST(Ina228, ShuntCalKnownValue) {
    EXPECT_EQ(shunt_cal_reg(30.0 / 524288.0, 0.002), 1500u);
    EXPECT_EQ(shunt_cal_reg(0.0, 0.002), 0u);     // invalid → 0 (fail-loud caller)
    EXPECT_EQ(shunt_cal_reg(1.0, 1.0), 0u);       // overflows 15-bit → 0
}

TEST(Ina228, AdcConfigCookbookEncodesContinuousMode) {
    // MODE[15:12] must be 0xF (continuous bus+shunt+temp).
    EXPECT_EQ((kAdcCfgDefault >> 12) & 0xF, 0xF);
    // AVG[2:0] = 2 (16-sample average).
    EXPECT_EQ(kAdcCfgDefault & 0x7, static_cast<uint16_t>(Avg::A_16));
}
