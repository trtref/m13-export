// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/power/ina226/tests/test_ina226_driver.cpp
// @req SR-DRV-PWR-001
// Host-side unit tests for jihad::drivers::ina226::Ina226Driver.

#include "ina226_driver.hpp"
#include "registers.hpp"

#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <gtest/gtest.h>

#include <cstring>
#include <map>
#include <vector>

using jihad::drivers::ina226::Avg;
using jihad::drivers::ina226::ConvTime;
using jihad::drivers::ina226::Ina226Config;
using jihad::drivers::ina226::Ina226Counters;
using jihad::drivers::ina226::Ina226Driver;
using jihad::drivers::ina226::Mode;
using jihad::drivers::ina226::Register;
using jihad::drivers::ina226::calibration_reg;
using jihad::drivers::ina226::current_lsb_amps;
using jihad::drivers::ina226::make_config;
using jihad::drivers::ina226::reg_addr;
using jihad::drivers::ina226::kAddrServoRail;
using jihad::drivers::ina226::kBusVoltageLsbV;
using jihad::drivers::ina226::kCfgDefault;
using jihad::drivers::ina226::kCfgRst;
using jihad::drivers::ina226::kInternalConst;
using jihad::drivers::ina226::kMfgDieIna;
using jihad::drivers::ina226::kMfgIdTi;
using jihad::drivers::ina226::kShuntOhmsDefault;
using jihad::drivers::ina226::kShuntVoltageLsbV;

using jihad::hal::HalStatus;
using jihad::hal::II2c;
using jihad::hal::PowerSample;

namespace {

// ─────────────────────────────────────────────────────────────────────
// MockI2c — backs every INA226 register with a 16-bit value stored in
// host-endian, but serves it on `read_register()` in big-endian over
// the wire (matching the real INA226). Writes accept the register byte
// + 2 bytes big-endian and are committed back into the model.
// Includes failure-injection knobs for exhaustive negative tests.
// ─────────────────────────────────────────────────────────────────────
class MockI2c : public II2c {
public:
    HalStatus open(const char*, uint32_t) override { open_ = true; return HalStatus::OK; }
    HalStatus close() override { open_ = false; return HalStatus::OK; }
    HalStatus set_slave(uint8_t addr) override {
        last_slave_ = addr;
        return slave_status_;
    }
    bool is_open() const override { return open_; }
    const char* name() const override { return "MockI2c"; }

    HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) override {
        ++read_calls_;
        if (fail_read_status_ != HalStatus::OK) return fail_read_status_;
        if (len != 2) return HalStatus::INVALID_PARAM;
        const auto it = regs16_.find(reg);
        const uint16_t v = (it != regs16_.end()) ? it->second : 0;
        buf[0] = static_cast<uint8_t>(v >> 8);
        buf[1] = static_cast<uint8_t>(v & 0xFF);
        return HalStatus::OK;
    }

    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
        ++write_calls_;
        if (fail_write_status_ != HalStatus::OK) return fail_write_status_;
        if (len != 2 || buf == nullptr) return HalStatus::INVALID_PARAM;
        const uint16_t v = static_cast<uint16_t>(
            (static_cast<uint16_t>(buf[0]) << 8) | buf[1]);
        regs16_[reg] = v;
        last_writes_.push_back({reg, v});
        // Self-clear RST bit on the configuration register so that
        // soft-reset semantics behave like the real silicon.
        if (reg == reg_addr(Register::CONFIGURATION) && (v & kCfgRst)) {
            regs16_[reg] &= static_cast<uint16_t>(~kCfgRst);
        }
        return HalStatus::OK;
    }

    // ── Programming hooks ─────────────────────────────────────────
    void set_register(Register r, uint16_t value) {
        regs16_[reg_addr(r)] = value;
    }
    uint16_t get_register(Register r) const {
        const auto it = regs16_.find(reg_addr(r));
        return (it != regs16_.end()) ? it->second : 0;
    }
    void install_ina226_signature() {
        set_register(Register::MFG_ID,    kMfgIdTi);
        set_register(Register::MFG_DIEID, kMfgDieIna);
    }

    // Failure injection.
    void fail_read(HalStatus s)  { fail_read_status_  = s; }
    void fail_write(HalStatus s) { fail_write_status_ = s; }
    void fail_set_slave(HalStatus s) { slave_status_ = s; }

    // Telemetry.
    int  read_calls()  const { return read_calls_;  }
    int  write_calls() const { return write_calls_; }
    uint8_t last_slave() const { return last_slave_; }

    struct WriteLog { uint8_t reg; uint16_t value; };
    const std::vector<WriteLog>& writes() const { return last_writes_; }

private:
    bool                          open_ {false};
    uint8_t                       last_slave_ {0};
    HalStatus                     slave_status_      {HalStatus::OK};
    HalStatus                     fail_read_status_  {HalStatus::OK};
    HalStatus                     fail_write_status_ {HalStatus::OK};
    int                           read_calls_  {0};
    int                           write_calls_ {0};
    std::map<uint8_t, uint16_t>   regs16_;
    std::vector<WriteLog>         last_writes_;
};

// Convenience: count delay calls.
static int g_delay_calls = 0;
void no_op_delay(uint32_t /*us*/) noexcept { ++g_delay_calls; }
uint64_t fake_clock_us() noexcept { return 12345u; }

// Build a freshly-configured driver with a primed signature.
struct DriverFixture {
    MockI2c       bus;
    Ina226Config  cfg;
    Ina226Driver  drv;

    DriverFixture()
        : bus(),
          cfg(),
          drv(&bus, [&]() {
              Ina226Config c;
              c.delay_us = &no_op_delay;
              c.clock_us = &fake_clock_us;
              return c;
          }()) {
        bus.open("mock", 100'000);
        bus.install_ina226_signature();
        cfg = drv.config();
    }
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Pure helpers (registers.hpp — no driver state).
// ─────────────────────────────────────────────────────────────────────
TEST(Ina226Helpers, CurrentLsbScalesWithMaxCurrent) {
    EXPECT_NEAR(current_lsb_amps(164.0), 164.0 / 32768.0, 1e-12);
    EXPECT_NEAR(current_lsb_amps(  16.0),   16.0 / 32768.0, 1e-12);
    EXPECT_DOUBLE_EQ(current_lsb_amps(  0.0), 0.0);
}

TEST(Ina226Helpers, CalibrationFollowsDatasheetFormula) {
    const double lsb = current_lsb_amps(164.0);            // ≈ 0.005005 A/bit
    const uint16_t cal = calibration_reg(lsb, kShuntOhmsDefault);
    // 0.00512 / (0.005005 * 0.0005) ≈ 2046  (PX4 default)
    EXPECT_NEAR(static_cast<double>(cal),
                kInternalConst / (lsb * kShuntOhmsDefault),
                2.0);
}

TEST(Ina226Helpers, CalibrationRejectsZeroOrNegativeInputs) {
    EXPECT_EQ(calibration_reg(0.0, 0.001), 0u);
    EXPECT_EQ(calibration_reg(0.001, 0.0), 0u);
    EXPECT_EQ(calibration_reg(-1.0, 0.001), 0u);
    EXPECT_EQ(calibration_reg(0.001, -1.0), 0u);
}

TEST(Ina226Helpers, MakeConfigPacksFieldsCorrectly) {
    const uint16_t v = make_config(Mode::SHUNT_BUS_CONT,
                                   ConvTime::T_588US,
                                   ConvTime::T_588US,
                                   Avg::A_64);
    // Mode  (bits 2:0)  = 0b111         =     7
    // VSHCT (bits 5:3)  = 3 << 3        =    24 (0x018)
    // VBUSCT(bits 8:6)  = 3 << 6        =   192 (0x0C0)
    // AVG   (bits 11:9) = 3 << 9        =  1536 (0x600)
    // → 7 | 24 | 192 | 1536 = 1759 = 0x06DF
    // Matches PX4's `INA226_CONFIG` = 0x600 | 0xC0 | 0x18 | 0x7 = 0x6DF.
    EXPECT_EQ(v, 0x06DFu);
}

TEST(Ina226Helpers, DefaultConfigMatchesPx4Cookbook) {
    EXPECT_EQ(kCfgDefault, 0x06DFu);
}

// ─────────────────────────────────────────────────────────────────────
// Register I/O — verifies wire-format big-endian conversion.
// ─────────────────────────────────────────────────────────────────────
TEST(Ina226RegIo, ReadRegisterAssemblesBigEndian) {
    DriverFixture f;
    f.bus.set_register(Register::MFG_ID, 0xABCD);
    uint16_t v = 0;
    EXPECT_EQ(f.drv.read_register(Register::MFG_ID, v), HalStatus::OK);
    EXPECT_EQ(v, 0xABCD);
}

TEST(Ina226RegIo, WriteRegisterEmitsBigEndian) {
    DriverFixture f;
    EXPECT_EQ(f.drv.write_register(Register::CONFIGURATION, 0x1234), HalStatus::OK);
    EXPECT_EQ(f.bus.get_register(Register::CONFIGURATION), 0x1234u);
    ASSERT_FALSE(f.bus.writes().empty());
    EXPECT_EQ(f.bus.writes().back().reg,   reg_addr(Register::CONFIGURATION));
    EXPECT_EQ(f.bus.writes().back().value, 0x1234u);
}

TEST(Ina226RegIo, BusErrorOnReadIncrementsCounter) {
    DriverFixture f;
    f.bus.fail_read(HalStatus::BUS_ERROR);
    uint16_t v = 0;
    EXPECT_EQ(f.drv.read_register(Register::MFG_ID, v), HalStatus::BUS_ERROR);
    EXPECT_EQ(f.drv.counters().bus_errors, 1u);
}

TEST(Ina226RegIo, BusErrorOnWriteIncrementsCounter) {
    DriverFixture f;
    f.bus.fail_write(HalStatus::BUS_ERROR);
    EXPECT_EQ(f.drv.write_register(Register::CONFIGURATION, 0x1234),
              HalStatus::BUS_ERROR);
    EXPECT_EQ(f.drv.counters().bus_errors, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// init() — full bring-up sequence.
// ─────────────────────────────────────────────────────────────────────
TEST(Ina226Init, HappyPathInitializesAndConfigures) {
    DriverFixture f;
    g_delay_calls = 0;
    EXPECT_EQ(f.drv.init(), HalStatus::OK);

    // Slave latched.
    EXPECT_EQ(f.bus.last_slave(), kAddrServoRail);
    // Soft-reset path issued at least one delay.
    EXPECT_GE(g_delay_calls, 1);

    // Configuration register holds the cookbook AFTER the post-reset
    // RST bit was self-cleared by the mock.
    EXPECT_EQ(f.bus.get_register(Register::CONFIGURATION), kCfgDefault);

    // Calibration register populated with the formula result.
    const double lsb = current_lsb_amps(f.cfg.max_current_a);
    const uint16_t expected_cal = calibration_reg(lsb, f.cfg.r_shunt_ohms);
    EXPECT_EQ(f.bus.get_register(Register::CALIBRATION), expected_cal);
    EXPECT_EQ(f.drv.calibration_value(), expected_cal);
    EXPECT_NEAR(f.drv.current_lsb_amps(), lsb, 1e-12);
    EXPECT_NEAR(f.drv.power_lsb_watts(),  25.0 * lsb, 1e-12);
}

TEST(Ina226Init, FailsWhenBusUnopened) {
    Ina226Driver d(nullptr, Ina226Config{});
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
}

TEST(Ina226Init, FailsOnMfgMismatch) {
    DriverFixture f;
    f.bus.set_register(Register::MFG_ID, 0xDEAD);   // not TI
    EXPECT_EQ(f.drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(f.drv.counters().mfg_mismatch, 1u);
}

TEST(Ina226Init, FailsOnDieMismatch) {
    DriverFixture f;
    f.bus.install_ina226_signature();
    f.bus.set_register(Register::MFG_DIEID, 0xBEEF);
    EXPECT_EQ(f.drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(f.drv.counters().die_mismatch, 1u);
}

TEST(Ina226Init, FailsOnConfigureWriteError) {
    DriverFixture f;
    // Allow probe/reset, then start failing writes (configure + cal).
    f.bus.fail_write(HalStatus::BUS_ERROR);
    EXPECT_EQ(f.drv.init(), HalStatus::BUS_ERROR);
}

TEST(Ina226Init, FailsOnInvalidShunt) {
    DriverFixture f;
    Ina226Config bad = f.cfg;
    bad.r_shunt_ohms = 0.0;   // forces calibration_reg() == 0
    Ina226Driver bad_drv(&f.bus, bad);
    EXPECT_EQ(bad_drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_EQ(bad_drv.counters().calibration_failures, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// read() — verify conversions and counters.
// ─────────────────────────────────────────────────────────────────────
TEST(Ina226Read, ProducesCorrectPhysicalUnits) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);

    // Program known raw values into the silicon-backing mock map.
    //   bus_raw   = 8000  → 8000 × 1.25 mV = 10.000 V
    //   shunt_raw = -1000 → -1000 × 2.5 µV = -2.5 mV
    //   cur_raw   = 200   → 200 × current_lsb (≈ 5 mA) ≈ 1.001 A
    //   pow_raw   = 50    → 50 × power_lsb (= 25 × current_lsb) ≈ 6.255 W
    f.bus.set_register(Register::BUSVOLTAGE,   8000);
    f.bus.set_register(Register::SHUNTVOLTAGE,
                       static_cast<uint16_t>(static_cast<int16_t>(-1000)));
    f.bus.set_register(Register::CURRENT, static_cast<uint16_t>(200));
    f.bus.set_register(Register::POWER,   static_cast<uint16_t>(50));

    const PowerSample s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_NEAR(s.voltage_v,        10.0,    1e-6);
    EXPECT_NEAR(s.shunt_voltage_v, -2.5e-3, 1e-9);
    EXPECT_NEAR(s.current_a, 200.0 * f.drv.current_lsb_amps(), 1e-9);
    EXPECT_NEAR(s.power_w,    50.0 * f.drv.power_lsb_watts(), 1e-9);
    EXPECT_EQ(s.timestamp_us, 12345u);
    EXPECT_EQ(f.drv.counters().reads_ok, 1u);
}

TEST(Ina226Read, NegativeCurrentSignExtended) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);

    // Two's complement -100 in 16-bit → 0xFF9C.
    const uint16_t cur_neg = static_cast<uint16_t>(static_cast<int16_t>(-100));
    f.bus.set_register(Register::CURRENT, cur_neg);
    f.bus.set_register(Register::BUSVOLTAGE, 0);
    f.bus.set_register(Register::SHUNTVOLTAGE, 0);
    f.bus.set_register(Register::POWER, 0);

    const PowerSample s = f.drv.read();
    EXPECT_LT(s.current_a, 0.0);
    EXPECT_NEAR(s.current_a, -100.0 * f.drv.current_lsb_amps(), 1e-9);
}

TEST(Ina226Read, BusErrorReturnsCachedSampleWithErrorStatus) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    f.bus.set_register(Register::BUSVOLTAGE, 4000);   // = 5 V
    auto good = f.drv.read();
    ASSERT_EQ(good.status, HalStatus::OK);

    // Now force a bus error on the next read.
    f.bus.fail_read(HalStatus::BUS_ERROR);
    auto bad = f.drv.read();
    EXPECT_EQ(bad.status, HalStatus::BUS_ERROR);
    // Cached numerical fields preserved.
    EXPECT_NEAR(bad.voltage_v, good.voltage_v, 1e-12);
    EXPECT_GE(f.drv.counters().reads_failed, 1u);
}

TEST(Ina226Read, BeforeInitReturnsNotInitialized) {
    DriverFixture f;
    auto s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
}

TEST(Ina226Read, OverflowFlagIncrementsCounter) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    // Set MASK/ENABLE.OVF.
    f.bus.set_register(Register::MASKENABLE,
                       jihad::drivers::ina226::kMaskOverflow);
    auto s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(f.drv.counters().overflow_flags, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Identity / metadata.
// ─────────────────────────────────────────────────────────────────────
TEST(Ina226Identity, NameAndNominalRate) {
    DriverFixture f;
    EXPECT_DOUBLE_EQ(f.drv.nominal_rate_hz(),
                      jihad::drivers::ina226::kNominalRateHz);
    EXPECT_STREQ(f.drv.name(), "ina226");
}

TEST(Ina226Identity, ConfigOverrideSurfacesInName) {
    MockI2c bus;
    bus.open("mock", 100'000);
    bus.install_ina226_signature();
    Ina226Config cfg;
    cfg.rail_name = "servo_rail";
    cfg.delay_us  = &no_op_delay;
    Ina226Driver d(&bus, cfg);
    EXPECT_STREQ(d.name(), "servo_rail");
}

// ─────────────────────────────────────────────────────────────────────
// Slave-address contract: each read() re-asserts the slave so that
// two INA226s sharing a bus don't cross-talk.
// ─────────────────────────────────────────────────────────────────────
TEST(Ina226Bus, ReadResetsSlaveAddressEachCall) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    // Simulate a second device hijacking the bus.
    f.bus.set_slave(0x77);
    f.drv.read();
    EXPECT_EQ(f.bus.last_slave(), kAddrServoRail);
}
