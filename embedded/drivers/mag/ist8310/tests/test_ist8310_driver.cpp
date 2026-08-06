// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/mag/ist8310/tests/test_ist8310_driver.cpp
// @req SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the IST8310 magnetometer driver (J-R2.3.7b).
//
// The bus is mocked with a register-level slave (`MockI2c`) that
// responds according to a programmable register store with optional
// per-call overrides. Each test installs the minimum register state
// for a specific bring-up branch, then asserts driver behaviour
// (return code, counters, MagSample fields) without real hardware.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/mag/ist8310/ist8310_driver.hpp"
#include "drivers/mag/ist8310/registers.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <array>
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <utility>
#include <vector>

using jihad::hal::HalStatus;
using jihad::drivers::ist8310::Ist8310Driver;
using jihad::drivers::ist8310::Ist8310Config;
using jihad::drivers::ist8310::Register;
using jihad::drivers::ist8310::reg_addr;
using jihad::drivers::ist8310::kI2cAddressDefault;
using jihad::drivers::ist8310::kExpectedDeviceId;
using jihad::drivers::ist8310::kMilligaussPerLsb;
using jihad::drivers::ist8310::CNTL1_BIT;
using jihad::drivers::ist8310::CNTL2_BIT;
using jihad::drivers::ist8310::CNTL3_BIT;
using jihad::drivers::ist8310::AVGCNTL_BIT;
using jihad::drivers::ist8310::PDCNTL_BIT;
using jihad::drivers::ist8310::STAT1_BIT;

namespace {

// ─────────────────────────────────────────────────────────────────────
// MockI2c — register-level slave with multi-address support.
// ─────────────────────────────────────────────────────────────────────
class MockI2c : public jihad::hal::II2c {
public:
    HalStatus open(const char*, uint32_t) override { open_ = true; return HalStatus::OK; }
    HalStatus close() override { open_ = false; return HalStatus::OK; }
    HalStatus set_slave(uint8_t addr) override { last_slave_ = addr; return HalStatus::OK; }
    bool      is_open() const override { return open_; }
    const char* name() const override { return "MockI2c"; }

    HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) override {
        ++read_calls_;
        if (force_bus_error_) {
            return HalStatus::BUS_ERROR;
        }
        // Optional scripted response (priority over the register store).
        for (auto it = scripted_reads_.begin(); it != scripted_reads_.end(); ++it) {
            if (it->slave == last_slave_ && it->reg == reg && it->len == len) {
                std::memcpy(buf, it->data.data(), len);
                scripted_reads_.erase(it);
                return HalStatus::OK;
            }
        }
        // Fallback: per-slave register-store lookup, auto-incrementing.
        auto& store = registers_[last_slave_];
        for (std::size_t i = 0; i < len; ++i) {
            const uint8_t r = static_cast<uint8_t>(reg + i);
            auto it = store.find(r);
            buf[i] = (it != store.end()) ? it->second : 0u;
        }
        return HalStatus::OK;
    }

    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
        ++write_calls_;
        if (force_bus_error_) {
            return HalStatus::BUS_ERROR;
        }
        const uint8_t v = (len > 0) ? buf[0] : 0u;
        registers_[last_slave_][reg] = v;
        writes_log_.emplace_back(WriteEvent{last_slave_, reg, v});
        // Datasheet behaviour: writing SRST to CNTL2 self-clears after POR.
        // Tests rely on this so the driver's `wait_for_reset()` succeeds
        // without an explicit override.
        if (reg == reg_addr(Register::CNTL2) && (v & CNTL2_BIT::CNTL2_SRST)) {
            registers_[last_slave_][reg] = static_cast<uint8_t>(v & ~CNTL2_BIT::CNTL2_SRST);
        }
        return HalStatus::OK;
    }

    // Test helpers.
    void set_register(uint8_t slave, Register r, uint8_t value) {
        registers_[slave][reg_addr(r)] = value;
    }
    void set_register(uint8_t slave, uint8_t r, uint8_t value) {
        registers_[slave][r] = value;
    }
    void set_register_default(Register r, uint8_t value) {
        set_register(kI2cAddressDefault, r, value);
    }
    void set_register_default(uint8_t r, uint8_t value) {
        set_register(kI2cAddressDefault, r, value);
    }
    void script_read(uint8_t slave, uint8_t reg, std::vector<uint8_t> data) {
        scripted_reads_.push_back(ScriptedRead{slave, reg, data.size(), std::move(data)});
    }
    void force_bus_error(bool v) { force_bus_error_ = v; }

    uint8_t  last_slave() const { return last_slave_; }
    uint32_t read_calls()  const { return read_calls_; }
    uint32_t write_calls() const { return write_calls_; }

    struct WriteEvent { uint8_t slave; uint8_t reg; uint8_t value; };
    const std::vector<WriteEvent>& writes_log() const { return writes_log_; }

    std::unordered_map<uint8_t, uint8_t>& regs_of(uint8_t slave) { return registers_[slave]; }

private:
    struct ScriptedRead {
        uint8_t slave;
        uint8_t reg;
        std::size_t len;
        std::vector<uint8_t> data;
    };

    bool       open_ {false};
    uint8_t    last_slave_ {0};
    bool       force_bus_error_ {false};
    uint32_t   read_calls_  {0};
    uint32_t   write_calls_ {0};
    std::unordered_map<uint8_t, std::unordered_map<uint8_t, uint8_t>> registers_;
    std::vector<ScriptedRead>     scripted_reads_;
    std::vector<WriteEvent>       writes_log_;
};

// Pre-load a "happy path" register state on the default slave.
void install_happy_path(MockI2c& bus, uint8_t slave = kI2cAddressDefault) {
    bus.set_register(slave, Register::WAI, kExpectedDeviceId);
    bus.set_register(slave, Register::CNTL2, 0);
    bus.set_register(slave, Register::CNTL3,
                     CNTL3_BIT::CNTL3_Z_16BIT |
                     CNTL3_BIT::CNTL3_Y_16BIT |
                     CNTL3_BIT::CNTL3_X_16BIT);
    bus.set_register(slave, Register::AVGCNTL,
                     AVGCNTL_BIT::AVGCNTL_Y_16TIMES_SET |
                     AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_SET);
    bus.set_register(slave, Register::PDCNTL, PDCNTL_BIT::PDCNTL_PULSE_NORMAL);
    bus.set_register(slave, Register::STAT1, STAT1_BIT::STAT1_DRDY);
}

// Helper: pack (x, y, z) raw counts into the 7-byte burst layout the
// driver reads from STAT1.
std::vector<uint8_t> pack_burst(uint8_t stat1, int16_t x, int16_t y, int16_t z) {
    return {
        stat1,
        static_cast<uint8_t>(x & 0xFF), static_cast<uint8_t>((x >> 8) & 0xFF),
        static_cast<uint8_t>(y & 0xFF), static_cast<uint8_t>((y >> 8) & 0xFF),
        static_cast<uint8_t>(z & 0xFF), static_cast<uint8_t>((z >> 8) & 0xFF),
    };
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction / name / nominal rate.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, NameAndNominalRate) {
    MockI2c bus;
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    EXPECT_STREQ(drv.name(), "IST8310");
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 100.0);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Ist8310Driver, InitRejectsNullBus) {
    Ist8310Config cfg{};   // i2c == nullptr
    Ist8310Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(drv.is_initialised());
}

// ─────────────────────────────────────────────────────────────────────
// Probe — happy path (WAI=0x10 on configured address).
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, ProbeHappyPath) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::OK);
    EXPECT_EQ(bus.last_slave(), kI2cAddressDefault);
    EXPECT_EQ(drv.counters().bad_who_am_i, 0u);
    EXPECT_EQ(drv.counters().address_changes, 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Probe — sensor never responds → DEVICE_ABSENT after the budget.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, ProbeDeviceAbsent) {
    MockI2c bus;
    // WAI register reads 0 everywhere (no IST8310 attached).
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(drv.counters().bad_who_am_i, 1u);
    // PX4-style sweep: 4 alt addresses × at least one iteration.
    EXPECT_GE(drv.counters().address_changes, 4u);
}

// ─────────────────────────────────────────────────────────────────────
// Probe — sensor reachable only after multi-address sweep.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, ProbeRecoversAfterSrstSweep) {
    MockI2c bus;
    // Initial WAI on default address returns 0xFF (bus-bombed).
    bus.set_register_default(Register::WAI, 0xFF);
    // After the first SRST sweep we patch the register back to 0x10.
    // The scripted-read mechanism only fires once, so after that the
    // store (still 0xFF) would fail; instead we just update the store.
    // Simulate via per-iteration callback: we cheat by using a custom
    // bus subclass.
    class RecoveringBus : public MockI2c {
    public:
        HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
            auto rc = MockI2c::write_register(reg, buf, len);
            // After the first SRST write on address 0x0E, "fix" the WAI.
            if (reg == reg_addr(Register::CNTL2) && len > 0
                && (buf[0] & CNTL2_BIT::CNTL2_SRST)
                && !patched_) {
                set_register(kI2cAddressDefault, Register::WAI, kExpectedDeviceId);
                patched_ = true;
            }
            return rc;
        }
    private:
        bool patched_ {false};
    };

    RecoveringBus rbus;
    rbus.set_register_default(Register::WAI, 0xFF);
    Ist8310Config cfg{};
    cfg.i2c = &rbus;
    Ist8310Driver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::OK);
    EXPECT_GE(drv.counters().address_changes, 4u);
}

// ─────────────────────────────────────────────────────────────────────
// Register cookbook — set/clear masks match PX4 verbatim.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, RegisterCookbookMatchesPx4) {
    using Entry = Ist8310Driver::RegisterCookbookEntry;
    const Entry& cntl2  = Ist8310Driver::cookbook(Ist8310Driver::kCntl2);
    const Entry& cntl3  = Ist8310Driver::cookbook(Ist8310Driver::kCntl3);
    const Entry& avg    = Ist8310Driver::cookbook(Ist8310Driver::kAvgCntl);
    const Entry& pulse  = Ist8310Driver::cookbook(Ist8310Driver::kPdCntl);

    EXPECT_EQ(cntl2.reg, Register::CNTL2);
    EXPECT_EQ(cntl2.set_bits, 0u);
    EXPECT_EQ(cntl2.clear_bits, static_cast<uint8_t>(CNTL2_BIT::CNTL2_SRST));

    EXPECT_EQ(cntl3.reg, Register::CNTL3);
    EXPECT_EQ(cntl3.set_bits,
              static_cast<uint8_t>(CNTL3_BIT::CNTL3_Z_16BIT |
                                   CNTL3_BIT::CNTL3_Y_16BIT |
                                   CNTL3_BIT::CNTL3_X_16BIT));
    EXPECT_EQ(cntl3.clear_bits, 0u);

    EXPECT_EQ(avg.reg, Register::AVGCNTL);
    EXPECT_EQ(avg.set_bits,
              static_cast<uint8_t>(AVGCNTL_BIT::AVGCNTL_Y_16TIMES_SET |
                                   AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_SET));
    EXPECT_EQ(avg.clear_bits,
              static_cast<uint8_t>(AVGCNTL_BIT::AVGCNTL_Y_16TIMES_CLEAR |
                                   AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_CLEAR));

    EXPECT_EQ(pulse.reg, Register::PDCNTL);
    EXPECT_EQ(pulse.set_bits,
              static_cast<uint8_t>(PDCNTL_BIT::PDCNTL_PULSE_NORMAL));
    EXPECT_EQ(pulse.clear_bits, 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Configure — writes the cookbook and verifies. With the mock bus the
// writes go through verbatim so the verify pass succeeds.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, ConfigureApplyAndVerify) {
    MockI2c bus;
    install_happy_path(bus);
    // Wipe the cookbook registers so the driver has to actually write
    // them; otherwise the set_and_clear_bits optimisation skips the
    // writes.
    bus.set_register_default(Register::CNTL2, 0xFF);
    bus.set_register_default(Register::CNTL3, 0);
    bus.set_register_default(Register::AVGCNTL, 0);
    bus.set_register_default(Register::PDCNTL, 0);

    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);

    EXPECT_EQ(drv.configure(), HalStatus::OK);
    EXPECT_EQ(drv.counters().configure_failures, 0u);

    auto& regs = bus.regs_of(kI2cAddressDefault);
    // CNTL2.SRST cleared.
    EXPECT_EQ(regs[reg_addr(Register::CNTL2)] & CNTL2_BIT::CNTL2_SRST, 0u);
    // CNTL3 — three 16-bit bits set.
    EXPECT_EQ(regs[reg_addr(Register::CNTL3)] &
              (CNTL3_BIT::CNTL3_Z_16BIT | CNTL3_BIT::CNTL3_Y_16BIT | CNTL3_BIT::CNTL3_X_16BIT),
              static_cast<uint8_t>(CNTL3_BIT::CNTL3_Z_16BIT |
                                   CNTL3_BIT::CNTL3_Y_16BIT |
                                   CNTL3_BIT::CNTL3_X_16BIT));
    // AVGCNTL — set bits in, clear bits out.
    const uint8_t avg_val = regs[reg_addr(Register::AVGCNTL)];
    EXPECT_EQ(avg_val & (AVGCNTL_BIT::AVGCNTL_Y_16TIMES_SET | AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_SET),
              static_cast<uint8_t>(AVGCNTL_BIT::AVGCNTL_Y_16TIMES_SET |
                                   AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_SET));
    EXPECT_EQ(avg_val & (AVGCNTL_BIT::AVGCNTL_Y_16TIMES_CLEAR | AVGCNTL_BIT::AVGCNTL_XZ_16TIMES_CLEAR), 0u);
    // PDCNTL — normal pulse.
    EXPECT_EQ(regs[reg_addr(Register::PDCNTL)] & PDCNTL_BIT::PDCNTL_PULSE_NORMAL,
              static_cast<uint8_t>(PDCNTL_BIT::PDCNTL_PULSE_NORMAL));
}

// ─────────────────────────────────────────────────────────────────────
// Configure — verify pass fails when a register reads back wrong.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, ConfigureVerifyFailsOnWedgedRegister) {
    // Wedge: a bus that swallows writes but reports an arbitrary value
    // on reads (simulating an open-circuit SDA line on bring-up).
    class WedgedBus : public MockI2c {
    public:
        HalStatus write_register(uint8_t /*reg*/, const uint8_t* /*buf*/, std::size_t /*len*/) override {
            return HalStatus::OK;   // pretend success but don't update store
        }
        HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) override {
            for (std::size_t i = 0; i < len; ++i) buf[i] = 0u;   // always reads as 0
            // WAI register has to read OK for probe() to succeed; the
            // test sets that explicitly before init.
            if (reg == reg_addr(Register::WAI) && len > 0) buf[0] = kExpectedDeviceId;
            return HalStatus::OK;
        }
    };

    WedgedBus bus;
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    // CNTL3 expects 16-bit bits set; they will read back as 0 → CRC_ERROR.
    EXPECT_EQ(drv.configure(), HalStatus::CRC_ERROR);
    EXPECT_GE(drv.counters().configure_failures, 1u);
    EXPECT_GE(drv.counters().bad_register, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Init — full happy path closes through to is_initialised().
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, InitHappyPath) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_TRUE(drv.is_initialised());
    // Init triggers one measurement so the next read() yields data.
    bool found_trigger = false;
    for (const auto& w : bus.writes_log()) {
        if (w.reg == reg_addr(Register::CNTL1)
            && w.value == CNTL1_BIT::CNTL1_MODE_SINGLE_MEASUREMENT) {
            found_trigger = true;
            break;
        }
    }
    EXPECT_TRUE(found_trigger);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — parse + body-frame flip (Z negation).
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, SampleParseAndZFlip) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // Script the 7-byte burst response for STAT1.
    constexpr int16_t kX =  1320;   // exactly 1 Gauss in the +X axis
    constexpr int16_t kY = -2640;   // -2 Gauss
    constexpr int16_t kZ =   660;   // +0.5 Gauss raw (sensor frame)
    bus.script_read(kI2cAddressDefault, reg_addr(Register::STAT1),
                    pack_burst(STAT1_BIT::STAT1_DRDY, kX, kY, kZ));

    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::OK);
    EXPECT_EQ(r.x_raw, kX);
    EXPECT_EQ(r.y_raw, kY);
    EXPECT_EQ(r.z_raw, kZ);
    EXPECT_TRUE(r.drdy);
    // 1320 LSB / Gauss → 1000 mG / 1320 LSB = ~0.7576 mG/LSB.
    EXPECT_NEAR(r.x_mgauss, kX * kMilligaussPerLsb, 1e-6);
    EXPECT_NEAR(r.y_mgauss, kY * kMilligaussPerLsb, 1e-6);
    // Z is flipped: body-frame Z = -raw_Z.
    EXPECT_NEAR(r.z_mgauss, -kZ * kMilligaussPerLsb, 1e-6);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — INT16_MIN edge case for Z flip (no overflow).
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, SampleZFlipInt16MinSaturates) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    bus.script_read(kI2cAddressDefault, reg_addr(Register::STAT1),
                    pack_burst(STAT1_BIT::STAT1_DRDY, 100, 200, INT16_MIN));

    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::OK);
    EXPECT_EQ(r.z_raw, INT16_MIN);
    // Negating INT16_MIN would overflow → driver substitutes INT16_MAX.
    EXPECT_NEAR(r.z_mgauss, INT16_MAX * kMilligaussPerLsb, 1e-6);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — DRDY=0 path: driver returns DEVICE_ABSENT, bumps counter.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, SampleNoDataReady) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    bus.script_read(kI2cAddressDefault, reg_addr(Register::STAT1),
                    pack_burst(0 /* DRDY clear */, 1, 2, 3));

    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(r.drdy);
    EXPECT_GE(drv.counters().fifo_not_ready, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — bus error during burst read propagates.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, SampleBusErrorDuringBurst) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.force_bus_error(true);

    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::BUS_ERROR);
    EXPECT_GE(drv.counters().reads_failed, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// read() — populates MagSample.field_mgauss in body frame.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, ReadProducesMagSample) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    bus.script_read(kI2cAddressDefault, reg_addr(Register::STAT1),
                    pack_burst(STAT1_BIT::STAT1_DRDY, 1320, 660, 1320));

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(s.sample_count, 1U);
    EXPECT_NEAR(s.field_mgauss[0], 1000.0,  1.0);   // 1 G   = 1000 mG
    EXPECT_NEAR(s.field_mgauss[1],  500.0,  1.0);   // 0.5 G =  500 mG
    EXPECT_NEAR(s.field_mgauss[2], -1000.0, 1.0);   // Z flipped
    const auto next = drv.read();
    EXPECT_EQ(next.status, HalStatus::OK);
    EXPECT_EQ(next.sample_count, 2U);
}

// ─────────────────────────────────────────────────────────────────────
// read() — gated by initialised flag.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, ReadBeforeInitReturnsNotInitialized) {
    MockI2c bus;
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(s.sample_count, 0U);
}

// ─────────────────────────────────────────────────────────────────────
// flip_z_axis=false → driver leaves Z untouched.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, FlipZAxisDisabledKeepsRawZ) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    cfg.flip_z_axis = false;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    bus.script_read(kI2cAddressDefault, reg_addr(Register::STAT1),
                    pack_burst(STAT1_BIT::STAT1_DRDY, 0, 0, 1320));

    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::OK);
    EXPECT_NEAR(r.z_mgauss, 1000.0, 1.0);   // unflipped
}

// ─────────────────────────────────────────────────────────────────────
// Pure conversion — raw_to_mgauss matches datasheet 1320 LSB/Gauss.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, RawToMgaussMatchesDatasheet) {
    // 1320 LSB exactly = 1 Gauss = 1000 mGauss.
    EXPECT_NEAR(Ist8310Driver::raw_to_mgauss(1320),  1000.0, 1e-9);
    EXPECT_NEAR(Ist8310Driver::raw_to_mgauss(-1320), -1000.0, 1e-9);
    EXPECT_NEAR(Ist8310Driver::raw_to_mgauss(0), 0.0, 1e-9);
}

// ─────────────────────────────────────────────────────────────────────
// Slave address discipline — driver always sets the configured slave
// before every transaction, even after the probe sweep.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, SlaveAddressDiscipline) {
    MockI2c bus;
    install_happy_path(bus);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    cfg.slave_addr = kI2cAddressDefault;
    Ist8310Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // After init the active slave must be the configured one.
    EXPECT_EQ(bus.last_slave(), kI2cAddressDefault);
    EXPECT_EQ(drv.active_slave_addr(), kI2cAddressDefault);

    // After a read, still the configured slave.
    bus.script_read(kI2cAddressDefault, reg_addr(Register::STAT1),
                    pack_burst(STAT1_BIT::STAT1_DRDY, 0, 0, 0));
    (void)drv.sample_once();
    EXPECT_EQ(bus.last_slave(), kI2cAddressDefault);
}

// ─────────────────────────────────────────────────────────────────────
// wait_for_reset — POR self-clears the SRST bit within timeout.
// ─────────────────────────────────────────────────────────────────────
TEST(Ist8310Driver, WaitForResetSucceedsWhenSrstClears) {
    MockI2c bus;
    install_happy_path(bus);
    // Pre-load CNTL2 with SRST set — MockI2c::write_register auto-
    // clears, but here we want to confirm wait_for_reset() sees the
    // cleared bit on the very first poll.
    bus.set_register_default(Register::CNTL2, 0);
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    EXPECT_EQ(drv.wait_for_reset(50), HalStatus::OK);
}

TEST(Ist8310Driver, WaitForResetTimesOut) {
    // Bus that keeps SRST set forever.
    class StuckBus : public MockI2c {
    public:
        HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) override {
            for (std::size_t i = 0; i < len; ++i) buf[i] = 0u;
            if (reg == reg_addr(Register::WAI) && len > 0) buf[0] = kExpectedDeviceId;
            if (reg == reg_addr(Register::CNTL2) && len > 0) {
                buf[0] = CNTL2_BIT::CNTL2_SRST;   // never clears
            }
            return HalStatus::OK;
        }
    };
    StuckBus bus;
    Ist8310Config cfg{};
    cfg.i2c = &bus;
    Ist8310Driver drv(cfg);
    EXPECT_EQ(drv.wait_for_reset(/*timeout_ms=*/2), HalStatus::TIMEOUT);
}
