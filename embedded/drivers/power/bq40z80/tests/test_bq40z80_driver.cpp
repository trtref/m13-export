// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/power/bq40z80/tests/test_bq40z80_driver.cpp
// @req SR-DRV-BMS-001

#include "bq40z80_driver.hpp"
#include "registers.hpp"

#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <gtest/gtest.h>

#include <cstring>
#include <map>
#include <vector>

using jihad::drivers::bq40z80::Bq40z80Config;
using jihad::drivers::bq40z80::Bq40z80Counters;
using jihad::drivers::bq40z80::Bq40z80Driver;
using jihad::drivers::bq40z80::SbsCmd;
using jihad::drivers::bq40z80::cmd;
using jihad::drivers::bq40z80::host_to_le16;
using jihad::drivers::bq40z80::kAddrDefault;
using jihad::drivers::bq40z80::kBsDischarging;
using jihad::drivers::bq40z80::kBsFullyCharged;
using jihad::drivers::bq40z80::kBsOverChargedAlarm;
using jihad::drivers::bq40z80::kBsOverTempAlarm;
using jihad::drivers::bq40z80::kCellVoltLsbV;
using jihad::drivers::bq40z80::kCurrentLsbA;
using jihad::drivers::bq40z80::kDeviceTypeBq40z80;
using jihad::drivers::bq40z80::kKelvinOffsetC;
using jihad::drivers::bq40z80::kMfgAccDeviceType;
using jihad::drivers::bq40z80::kTempLsbK;
using jihad::drivers::bq40z80::kVoltLsbV;
using jihad::drivers::bq40z80::le16_to_host;
using jihad::drivers::bq40z80::temperature_to_c;

using jihad::hal::BatterySample;
using jihad::hal::HalStatus;
using jihad::hal::II2c;

namespace {

// ─────────────────────────────────────────────────────────────────────
// MockI2c — SBS little-endian wire format. Each register backs to a
// host-native uint16_t. Block reads are not exercised by this driver.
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
        if (len != 2 || buf == nullptr) return HalStatus::INVALID_PARAM;

        // ManufacturerAccess() readback path: caller writes a subcmd
        // to MAC, then reads MAC back. We honour the latched subcmd
        // by returning the value the test programmed for that subcmd.
        if (reg == cmd(SbsCmd::MANUFACTURER_ACCESS)) {
            const auto it = mfg_acc_responses_.find(latched_mfg_subcmd_);
            const uint16_t v = (it != mfg_acc_responses_.end()) ? it->second : 0;
            buf[0] = static_cast<uint8_t>(v & 0xFF);
            buf[1] = static_cast<uint8_t>(v >> 8);
            return HalStatus::OK;
        }

        // Standard SBS word command.
        const auto it = regs16_.find(reg);
        const uint16_t v = (it != regs16_.end()) ? it->second : 0;
        buf[0] = static_cast<uint8_t>(v & 0xFF);
        buf[1] = static_cast<uint8_t>(v >> 8);
        return HalStatus::OK;
    }

    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
        ++write_calls_;
        if (fail_write_status_ != HalStatus::OK) return fail_write_status_;
        if (len != 2 || buf == nullptr) return HalStatus::INVALID_PARAM;
        const uint16_t v = le16_to_host(buf[0], buf[1]);
        if (reg == cmd(SbsCmd::MANUFACTURER_ACCESS)) {
            latched_mfg_subcmd_ = v;
        } else {
            regs16_[reg] = v;
        }
        last_writes_.push_back({reg, v});
        return HalStatus::OK;
    }

    // Programming hooks.
    void set_word(SbsCmd c, uint16_t value) { regs16_[cmd(c)] = value; }
    void set_signed(SbsCmd c, int16_t value) {
        regs16_[cmd(c)] = static_cast<uint16_t>(value);
    }
    void set_mfg_response(uint16_t subcmd, uint16_t response) {
        mfg_acc_responses_[subcmd] = response;
    }

    void fail_read(HalStatus s)  { fail_read_status_  = s; }
    void fail_write(HalStatus s) { fail_write_status_ = s; }
    void fail_set_slave(HalStatus s) { slave_status_ = s; }

    int  read_calls()  const { return read_calls_; }
    int  write_calls() const { return write_calls_; }
    uint8_t last_slave() const { return last_slave_; }
    uint16_t latched_mfg_subcmd() const { return latched_mfg_subcmd_; }

    struct WriteLog { uint8_t reg; uint16_t value; };
    const std::vector<WriteLog>& writes() const { return last_writes_; }

private:
    bool open_ {false};
    uint8_t last_slave_ {0};
    HalStatus slave_status_      {HalStatus::OK};
    HalStatus fail_read_status_  {HalStatus::OK};
    HalStatus fail_write_status_ {HalStatus::OK};
    int read_calls_  {0};
    int write_calls_ {0};
    std::map<uint8_t, uint16_t>   regs16_;
    std::map<uint16_t, uint16_t>  mfg_acc_responses_;
    uint16_t latched_mfg_subcmd_ {0};
    std::vector<WriteLog> last_writes_;
};

// Helper: a fully-populated mock with a "healthy" 4-S Li-ion pack.
void install_healthy_pack(MockI2c& bus) {
    bus.set_mfg_response(kMfgAccDeviceType, kDeviceTypeBq40z80);
    bus.set_word(SbsCmd::VOLTAGE,                  16'800);   // 16.8 V
    bus.set_signed(SbsCmd::CURRENT,                  2'500);   // +2.5 A discharge
    bus.set_word(SbsCmd::TEMPERATURE,                3'031);   // 30.0 °C → 303.1 K
    bus.set_word(SbsCmd::RELATIVE_STATE_OF_CHARGE,      85);
    bus.set_word(SbsCmd::STATE_OF_HEALTH,                95);
    bus.set_word(SbsCmd::REMAINING_CAPACITY,         2'550);
    bus.set_word(SbsCmd::FULL_CHARGE_CAPACITY,       3'000);
    bus.set_word(SbsCmd::CYCLE_COUNT,                   42);
    bus.set_word(SbsCmd::CELL_VOLTAGE_1,             4'200);   // 4.20 V each
    bus.set_word(SbsCmd::CELL_VOLTAGE_2,             4'200);
    bus.set_word(SbsCmd::CELL_VOLTAGE_3,             4'200);
    bus.set_word(SbsCmd::CELL_VOLTAGE_4,             4'200);
    bus.set_word(SbsCmd::BATTERY_STATUS, kBsDischarging);
}

uint64_t fake_clock_us() noexcept { return 999'888; }

struct DriverFixture {
    MockI2c       bus;
    Bq40z80Config cfg;
    Bq40z80Driver drv;

    DriverFixture()
        : bus(),
          cfg([] {
              Bq40z80Config c;
              c.clock_us = &fake_clock_us;
              return c;
          }()),
          drv(&bus, cfg) {
        bus.open("mock", 100'000);
        install_healthy_pack(bus);
    }
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Pure helpers (registers.hpp).
// ─────────────────────────────────────────────────────────────────────
TEST(Bq40z80Helpers, TemperatureKtoC) {
    // Register is in 0.1 K, so raw=2731 → 273.1 K → 273.1 - 273.15 = -0.05 °C
    EXPECT_NEAR(temperature_to_c(2731), -0.05, 1e-6);
    EXPECT_NEAR(temperature_to_c(2982), 25.05, 1e-6);
    EXPECT_NEAR(temperature_to_c(3232), 50.05, 1e-6);
    EXPECT_NEAR(temperature_to_c(3531), 79.95, 1e-6);
}

TEST(Bq40z80Helpers, Le16RoundTrip) {
    EXPECT_EQ(le16_to_host(0x34, 0x12), 0x1234u);
    EXPECT_EQ(le16_to_host(0x00, 0x00), 0x0000u);
    EXPECT_EQ(le16_to_host(0xFF, 0xFF), 0xFFFFu);

    uint8_t buf[2] = {0, 0};
    host_to_le16(0xCAFE, buf);
    EXPECT_EQ(buf[0], 0xFE);
    EXPECT_EQ(buf[1], 0xCA);
}

// ─────────────────────────────────────────────────────────────────────
// Word reads.
// ─────────────────────────────────────────────────────────────────────
TEST(Bq40z80RegIo, ReadWordIsLittleEndian) {
    DriverFixture f;
    uint16_t v = 0;
    f.bus.set_word(SbsCmd::VOLTAGE, 0xABCD);
    EXPECT_EQ(f.drv.read_word(SbsCmd::VOLTAGE, v), HalStatus::OK);
    EXPECT_EQ(v, 0xABCD);
}

TEST(Bq40z80RegIo, ReadWordBusErrorIncrementsCounter) {
    DriverFixture f;
    f.bus.fail_read(HalStatus::BUS_ERROR);
    uint16_t v = 0;
    EXPECT_EQ(f.drv.read_word(SbsCmd::VOLTAGE, v), HalStatus::BUS_ERROR);
    EXPECT_EQ(f.drv.counters().bus_errors, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// ManufacturerAccess() round-trip.
// ─────────────────────────────────────────────────────────────────────
TEST(Bq40z80MfgAccess, DeviceTypeRoundTrip) {
    DriverFixture f;
    uint16_t dev = 0;
    EXPECT_EQ(f.drv.mfg_access(kMfgAccDeviceType, dev), HalStatus::OK);
    EXPECT_EQ(dev, kDeviceTypeBq40z80);
    EXPECT_EQ(f.bus.latched_mfg_subcmd(), kMfgAccDeviceType);
}

TEST(Bq40z80MfgAccess, BusErrorOnSubcmdWrite) {
    DriverFixture f;
    f.bus.fail_write(HalStatus::BUS_ERROR);
    uint16_t dev = 0;
    EXPECT_EQ(f.drv.mfg_access(kMfgAccDeviceType, dev), HalStatus::BUS_ERROR);
    EXPECT_GE(f.drv.counters().bus_errors, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// init() — full bring-up.
// ─────────────────────────────────────────────────────────────────────
TEST(Bq40z80Init, HappyPathLatchesDeviceType) {
    DriverFixture f;
    EXPECT_EQ(f.drv.init(), HalStatus::OK);
    EXPECT_EQ(f.bus.last_slave(), kAddrDefault);
    EXPECT_EQ(f.drv.device_type(), kDeviceTypeBq40z80);
}

TEST(Bq40z80Init, FailsOnDeviceTypeMismatch) {
    DriverFixture f;
    f.bus.set_mfg_response(kMfgAccDeviceType, 0x4060);   // BQ40Z60
    EXPECT_EQ(f.drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(f.drv.counters().device_mismatch, 1u);
    EXPECT_EQ(f.drv.device_type(), 0x4060);
}

TEST(Bq40z80Init, SkipDeviceTypeAcceptsForeignChip) {
    MockI2c bus;
    bus.open("mock", 100'000);
    Bq40z80Config cfg;
    cfg.skip_device_type_check = true;
    Bq40z80Driver d(&bus, cfg);
    bus.set_word(SbsCmd::VOLTAGE, 12'800);   // 12.8 V
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_EQ(d.device_type(), 0u);
}

TEST(Bq40z80Init, FailsWithoutBus) {
    Bq40z80Driver d(nullptr, Bq40z80Config{});
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
}

TEST(Bq40z80Init, FailsWhenBusUnopened) {
    MockI2c bus;
    Bq40z80Driver d(&bus, Bq40z80Config{});
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
}

// ─────────────────────────────────────────────────────────────────────
// read() — full sample with healthy pack.
// ─────────────────────────────────────────────────────────────────────
TEST(Bq40z80Read, ProducesHealthySnapshot) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    const BatterySample s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_NEAR(s.voltage_pack_v, 16.8,  1e-6);
    EXPECT_NEAR(s.current_a,       2.5,  1e-6);   // +discharge
    EXPECT_NEAR(s.temperature_c,  30.0,  0.1);
    EXPECT_NEAR(s.soc_percent,    85.0,  1e-6);
    EXPECT_NEAR(s.soh_percent,    95.0,  1e-6);
    EXPECT_NEAR(s.remaining_mah,   2'550.0, 1e-6);
    EXPECT_NEAR(s.full_capacity_mah, 3'000.0, 1e-6);
    EXPECT_EQ(s.cycle_count, 42u);
    EXPECT_EQ(s.cells, 4u);
    for (int i = 0; i < 4; ++i) {
        EXPECT_NEAR(s.cell_voltage_v[i], 4.20, 1e-6) << "cell " << i;
    }
    EXPECT_TRUE(s.battery_status & kBsDischarging);
    EXPECT_EQ(s.timestamp_us, 999'888u);
    EXPECT_EQ(f.drv.counters().reads_ok, 1u);
}

TEST(Bq40z80Read, NegativeCurrentSignExtended) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    f.bus.set_signed(SbsCmd::CURRENT, -1'500);   // 1.5 A charging
    const BatterySample s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_NEAR(s.current_a, -1.5, 1e-6);
}

TEST(Bq40z80Read, BeforeInitReturnsNotInitialized) {
    DriverFixture f;
    const BatterySample s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
}

TEST(Bq40z80Read, BusErrorOnSetSlavePropagates) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    f.bus.fail_set_slave(HalStatus::BUS_ERROR);
    const BatterySample s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_GE(f.drv.counters().reads_failed, 1u);
}

TEST(Bq40z80Read, PartialFailureMarksWorstStatus) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);

    // Take a healthy snapshot first to populate the cache.
    auto good = f.drv.read();
    ASSERT_EQ(good.status, HalStatus::OK);

    // Now break a SINGLE register on the next read by failing all
    // bus reads — the driver propagates a non-OK status and counts
    // the partial reads.
    f.bus.fail_read(HalStatus::TIMEOUT);
    auto bad = f.drv.read();
    EXPECT_NE(bad.status, HalStatus::OK);
    EXPECT_GT(f.drv.counters().partial_reads, 0u);
}

TEST(Bq40z80Read, FewerCellsZerosUnusedSlots) {
    MockI2c bus;
    bus.open("mock", 100'000);
    install_healthy_pack(bus);
    Bq40z80Config cfg;
    cfg.cells = 2;
    Bq40z80Driver d(&bus, cfg);
    ASSERT_EQ(d.init(), HalStatus::OK);
    auto s = d.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(s.cells, 2u);
    EXPECT_NEAR(s.cell_voltage_v[0], 4.20, 1e-6);
    EXPECT_NEAR(s.cell_voltage_v[1], 4.20, 1e-6);
    EXPECT_DOUBLE_EQ(s.cell_voltage_v[2], 0.0);
    EXPECT_DOUBLE_EQ(s.cell_voltage_v[3], 0.0);
}

TEST(Bq40z80Read, FaultFlagsSurfaceUnchanged) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    f.bus.set_word(SbsCmd::BATTERY_STATUS,
                    kBsOverTempAlarm | kBsOverChargedAlarm);
    auto s = f.drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_TRUE(s.battery_status & kBsOverTempAlarm);
    EXPECT_TRUE(s.battery_status & kBsOverChargedAlarm);
    EXPECT_FALSE(s.battery_status & kBsFullyCharged);
}

// ─────────────────────────────────────────────────────────────────────
// Identity.
// ─────────────────────────────────────────────────────────────────────
TEST(Bq40z80Identity, NameAndNominalRate) {
    DriverFixture f;
    EXPECT_DOUBLE_EQ(f.drv.nominal_rate_hz(),
                      jihad::drivers::bq40z80::kNominalRateHz);
    EXPECT_STREQ(f.drv.name(), "bq40z80");
}

TEST(Bq40z80Identity, ConfigOverrideSurfacesInName) {
    MockI2c bus;
    bus.open("mock", 100'000);
    install_healthy_pack(bus);
    Bq40z80Config cfg;
    cfg.pack_name = "main_pack";
    Bq40z80Driver d(&bus, cfg);
    EXPECT_STREQ(d.name(), "main_pack");
}

TEST(Bq40z80Identity, CellsClampedTo4) {
    MockI2c bus;
    bus.open("mock", 100'000);
    install_healthy_pack(bus);
    Bq40z80Config cfg;
    cfg.cells = 99;
    Bq40z80Driver d(&bus, cfg);
    EXPECT_EQ(d.config().cells, 4u);
}

TEST(Bq40z80Identity, CellsAtLeastOne) {
    MockI2c bus;
    bus.open("mock", 100'000);
    install_healthy_pack(bus);
    Bq40z80Config cfg;
    cfg.cells = 0;
    Bq40z80Driver d(&bus, cfg);
    EXPECT_EQ(d.config().cells, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Slave re-assertion on every read (multi-pack bus discipline).
// ─────────────────────────────────────────────────────────────────────
TEST(Bq40z80Bus, ReadResetsSlaveAddressEachCall) {
    DriverFixture f;
    ASSERT_EQ(f.drv.init(), HalStatus::OK);
    f.bus.set_slave(0x77);
    f.drv.read();
    EXPECT_EQ(f.bus.last_slave(), kAddrDefault);
}
