// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/mag/bmm150/tests/test_bmm150_driver.cpp
// @req SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the BMM150 magnetometer driver (J-R2.3.7a).
//
// The bus is mocked with a register-level slave (`MockI2c`) that
// supports per-register data plus optional scripted-burst overrides
// (used to inject 9-byte sample frames + 2/4/10-byte trim blocks).
// Each test installs the minimum register state for one bring-up
// branch, then asserts driver behaviour without real hardware.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/mag/bmm150/bmm150_driver.hpp"
#include "drivers/mag/bmm150/registers.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <array>
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <utility>
#include <vector>

using jihad::hal::HalStatus;
using jihad::drivers::bmm150::Bmm150Driver;
using jihad::drivers::bmm150::Bmm150Config;
using jihad::drivers::bmm150::Bmm150TrimData;
using jihad::drivers::bmm150::Register;
using jihad::drivers::bmm150::reg_addr;
using jihad::drivers::bmm150::kI2cAddressDefault;
using jihad::drivers::bmm150::kExpectedChipId;
using jihad::drivers::bmm150::kOverflowXYAxes;
using jihad::drivers::bmm150::kOverflowZAxis;
using jihad::drivers::bmm150::kMgaussPerMicroTesla;
using jihad::drivers::bmm150::POWER_CONTROL_BIT;
using jihad::drivers::bmm150::OP_MODE_BIT;
using jihad::drivers::bmm150::REPXY_BIT;
using jihad::drivers::bmm150::REPZ_BIT;
using jihad::drivers::bmm150::STATUS_BIT;

namespace {

// ─────────────────────────────────────────────────────────────────────
// MockI2c — register-level slave with scripted burst-read overrides.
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
        // Scripted burst priority — fires once per (reg, len) match.
        for (auto it = scripted_.begin(); it != scripted_.end(); ++it) {
            if (it->reg == reg && it->len == len) {
                std::memcpy(buf, it->data.data(), len);
                scripted_.erase(it);
                return HalStatus::OK;
            }
        }
        // Default: per-byte register store with auto-increment.
        for (std::size_t i = 0; i < len; ++i) {
            const uint8_t r = static_cast<uint8_t>(reg + i);
            auto it = registers_.find(r);
            buf[i] = (it != registers_.end()) ? it->second : 0u;
        }
        return HalStatus::OK;
    }

    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
        ++write_calls_;
        if (force_bus_error_) {
            return HalStatus::BUS_ERROR;
        }
        const uint8_t v = (len > 0) ? buf[0] : 0u;
        registers_[reg] = v;
        writes_log_.emplace_back(WriteEvent{reg, v});

        // Datasheet behaviour: SOFT_RESET self-clears when the chip
        // emerges from POR. Tests rely on this so wait_for_reset()
        // succeeds without an explicit override.
        if (reg == reg_addr(Register::POWER_CONTROL)
            && (v & POWER_CONTROL_BIT::PWR_SOFT_RESET)) {
            const uint8_t after = static_cast<uint8_t>(v & ~POWER_CONTROL_BIT::PWR_SOFT_RESET);
            registers_[reg] = after;
            // Also after POR, OP_MODE goes to OPMODE_SLEEP (per
            // datasheet §"Power Modes").
            registers_[reg_addr(Register::OP_MODE)] = OP_MODE_BIT::OPMODE_SLEEP;
        }
        // Self-test self-clears when the chip completes its check.
        if (reg == reg_addr(Register::OP_MODE)
            && (v & OP_MODE_BIT::OPMODE_SELF_TEST)
            && self_test_auto_clears_) {
            const uint8_t after = static_cast<uint8_t>(v & ~OP_MODE_BIT::OPMODE_SELF_TEST);
            registers_[reg] = after;
            // Set the per-axis result bits if configured to PASS.
            if (self_test_passes_) {
                registers_[reg_addr(Register::DATAX_LSB)] |= 0x01;
                registers_[reg_addr(Register::DATAY_LSB)] |= 0x01;
                registers_[reg_addr(Register::DATAZ_LSB)] |= 0x01;
            }
        }
        return HalStatus::OK;
    }

    // Test helpers.
    void set_register(Register r, uint8_t value) { registers_[reg_addr(r)] = value; }
    void set_register(uint8_t r, uint8_t value)  { registers_[r] = value; }
    void script_burst(Register r, std::vector<uint8_t> data) {
        scripted_.push_back(Scripted{reg_addr(r), data.size(), std::move(data)});
    }
    void script_burst(uint8_t r, std::vector<uint8_t> data) {
        scripted_.push_back(Scripted{r, data.size(), std::move(data)});
    }
    void force_bus_error(bool v) { force_bus_error_ = v; }
    void set_self_test_auto_clears(bool v) { self_test_auto_clears_ = v; }
    void set_self_test_passes(bool v)      { self_test_passes_ = v; }

    uint8_t  last_slave() const { return last_slave_; }
    uint32_t read_calls()  const { return read_calls_; }
    uint32_t write_calls() const { return write_calls_; }

    struct WriteEvent { uint8_t reg; uint8_t value; };
    const std::vector<WriteEvent>& writes_log() const { return writes_log_; }
    std::unordered_map<uint8_t, uint8_t>& regs() { return registers_; }

private:
    struct Scripted {
        uint8_t  reg;
        std::size_t len;
        std::vector<uint8_t> data;
    };

    bool       open_ {false};
    uint8_t    last_slave_ {0};
    bool       force_bus_error_ {false};
    bool       self_test_auto_clears_ {true};
    bool       self_test_passes_      {true};
    uint32_t   read_calls_  {0};
    uint32_t   write_calls_ {0};
    std::unordered_map<uint8_t, uint8_t>  registers_;
    std::vector<Scripted>      scripted_;
    std::vector<WriteEvent>    writes_log_;
};

// PX4 documents the BMM150 reference trim values used in their unit
// tests. We use a self-consistent realistic set so the polynomials
// stay in their nominal regime.
constexpr Bmm150TrimData kRefTrim = {
    /*dig_x1*/   0,
    /*dig_y1*/   0,
    /*dig_x2*/   0,
    /*dig_y2*/   0,
    /*dig_z1*/   24'306,
    /*dig_z2*/   763,
    /*dig_z3*/   0,
    /*dig_z4*/   0,
    /*dig_xy1*/  29,
    /*dig_xy2*/  -3,
    /*dig_xyz1*/ 7'053,
};

// Pre-load a happy-path register state.
void install_happy_path(MockI2c& bus) {
    bus.set_register(Register::CHIP_ID, kExpectedChipId);
    bus.set_register(Register::POWER_CONTROL, POWER_CONTROL_BIT::PWR_POWER_CONTROL);
    bus.set_register(Register::OP_MODE, OP_MODE_BIT::OPMODE_SLEEP);
    bus.set_register(Register::REPXY, 0);
    bus.set_register(Register::REPZ, 0);
    bus.set_register(Register::STATUS, 0);
}

// Pre-load the trim block reads. Lays out three burst frames matching
// PX4's READ_TRIM sequence so the trim parser walks them verbatim.
void install_trim_block(MockI2c& bus, const Bmm150TrimData& t = kRefTrim) {
    // DIG_X1 → 2 bytes: x1, y1
    bus.script_burst(Register::DIG_X1,
                     { static_cast<uint8_t>(t.dig_x1),
                       static_cast<uint8_t>(t.dig_y1) });
    // DIG_Z4_LSB → 4 bytes: z4_lsb, z4_msb, x2, y2
    bus.script_burst(Register::DIG_Z4_LSB,
                     { static_cast<uint8_t>(t.dig_z4 & 0xFF),
                       static_cast<uint8_t>((t.dig_z4 >> 8) & 0xFF),
                       static_cast<uint8_t>(t.dig_x2),
                       static_cast<uint8_t>(t.dig_y2) });
    // DIG_Z2_LSB → 10 bytes:
    //   z2_lsb, z2_msb, z1_lsb, z1_msb,
    //   xyz1_lsb, xyz1_msb (≤ 0x7F),
    //   z3_lsb, z3_msb, xy2, xy1
    bus.script_burst(Register::DIG_Z2_LSB,
                     {
                         static_cast<uint8_t>(t.dig_z2 & 0xFF),
                         static_cast<uint8_t>((t.dig_z2 >> 8) & 0xFF),
                         static_cast<uint8_t>(t.dig_z1 & 0xFF),
                         static_cast<uint8_t>((t.dig_z1 >> 8) & 0xFF),
                         static_cast<uint8_t>(t.dig_xyz1 & 0xFF),
                         static_cast<uint8_t>((t.dig_xyz1 >> 8) & 0x7F),
                         static_cast<uint8_t>(t.dig_z3 & 0xFF),
                         static_cast<uint8_t>((t.dig_z3 >> 8) & 0xFF),
                         static_cast<uint8_t>(t.dig_xy2),
                         t.dig_xy1
                     });
}

// Pack a 9-byte BMM150 sample frame:
//   [0..1] DATAX_LSB / DATAX_MSB (13-bit signed in MSB<<5 | (LSB>>3))
//   [2..3] DATAY_LSB / DATAY_MSB
//   [4..5] DATAZ_LSB / DATAZ_MSB (15-bit signed in MSB<<7 | (LSB>>1))
//   [6..7] RHALL_LSB / RHALL_MSB (14-bit unsigned in MSB<<6 | (LSB>>2))
//   [8]    STATUS
// `data_ready` toggles RHALL_LSB.Bit0.
std::vector<uint8_t> pack_sample(int16_t x13, int16_t y13, int16_t z15,
                                  uint16_t rhall14, uint8_t status,
                                  bool data_ready) {
    auto pack_xy = [](int16_t v) -> std::pair<uint8_t, uint8_t> {
        // Inverse of combine_xy_int13: top 8 bits → MSB, bottom 5 bits
        // → LSB[7:3].
        uint8_t msb = static_cast<uint8_t>((v >> 5) & 0xFF);
        uint8_t lsb = static_cast<uint8_t>((v & 0x1F) << 3);
        return {lsb, msb};
    };
    auto pack_z = [](int16_t v) -> std::pair<uint8_t, uint8_t> {
        // Inverse of combine_z_int15: top 8 bits → MSB, bottom 7 bits
        // → LSB[7:1].
        uint8_t msb = static_cast<uint8_t>((v >> 7) & 0xFF);
        uint8_t lsb = static_cast<uint8_t>((v & 0x7F) << 1);
        return {lsb, msb};
    };
    auto pack_rhall = [data_ready](uint16_t v) -> std::pair<uint8_t, uint8_t> {
        // Inverse of combine_rhall_uint14: top 8 bits → MSB, bottom 6
        // bits → LSB[7:2]. Bit 0 of LSB encodes data-ready.
        uint8_t msb = static_cast<uint8_t>((v >> 6) & 0xFF);
        uint8_t lsb = static_cast<uint8_t>((v & 0x3F) << 2);
        if (data_ready) lsb |= 0x01;
        return {lsb, msb};
    };
    auto [xl, xm] = pack_xy(x13);
    auto [yl, ym] = pack_xy(y13);
    auto [zl, zm] = pack_z(z15);
    auto [rl, rm] = pack_rhall(rhall14);
    return { xl, xm, yl, ym, zl, zm, rl, rm, status };
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction / name / nominal rate.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, NameAndNominalRate) {
    MockI2c bus;
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_STREQ(drv.name(), "BMM150");
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 20.0);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Bmm150Driver, InitRejectsNullBus) {
    Bmm150Config cfg{};
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(drv.is_initialised());
}

// ─────────────────────────────────────────────────────────────────────
// Pure conversions — packed-bit helpers exactly invert pack_sample().
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, CombineXyMatchesPx4) {
    // Mid-scale positive: pack_xy(2048) → (lsb=0x00, msb=0x40); back.
    const auto packed = []() {
        uint8_t msb = (2048 >> 5) & 0xFF;
        uint8_t lsb = (2048 & 0x1F) << 3;
        return std::pair<uint8_t, uint8_t>{lsb, msb};
    }();
    EXPECT_EQ(Bmm150Driver::combine_xy_int13(packed.second, packed.first), 2048);
    // Negative round-trip.
    {
        int16_t v = -1000;
        uint8_t msb = (v >> 5) & 0xFF;
        uint8_t lsb = (v & 0x1F) << 3;
        EXPECT_EQ(Bmm150Driver::combine_xy_int13(msb, lsb), -1000);
    }
}

TEST(Bmm150Driver, CombineZMatchesPx4) {
    int16_t v = -8000;
    uint8_t msb = (v >> 7) & 0xFF;
    uint8_t lsb = (v & 0x7F) << 1;
    EXPECT_EQ(Bmm150Driver::combine_z_int15(msb, lsb), -8000);
}

TEST(Bmm150Driver, CombineRhallMatchesPx4) {
    uint16_t v = 7053;
    uint8_t msb = (v >> 6) & 0xFF;
    uint8_t lsb = (v & 0x3F) << 2;
    EXPECT_EQ(Bmm150Driver::combine_rhall_uint14(msb, lsb), 7053u);
    // Data-ready bit must be ignored by combine_rhall.
    EXPECT_EQ(Bmm150Driver::combine_rhall_uint14(msb, lsb | 0x01), 7053u);
}

// ─────────────────────────────────────────────────────────────────────
// Compensation polynomials — overflow + zero-trim short-circuits.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, CompensateOverflowReturnsZero) {
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_x(kOverflowXYAxes, 100, kRefTrim), 0.0);
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_y(kOverflowXYAxes, 100, kRefTrim), 0.0);
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_z(kOverflowZAxis,  100, kRefTrim), 0.0);
}

TEST(Bmm150Driver, CompensateZeroRhallReturnsZero) {
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_x(100, 0, kRefTrim), 0.0);
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_y(100, 0, kRefTrim), 0.0);
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_z(100, 0, kRefTrim), 0.0);
}

TEST(Bmm150Driver, CompensateZeroTrimReturnsZero) {
    Bmm150TrimData zero_trim{};   // dig_xyz1 = 0
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_x(100, 7000, zero_trim), 0.0);
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_y(100, 7000, zero_trim), 0.0);
    EXPECT_DOUBLE_EQ(Bmm150Driver::compensate_z(100, 7000, zero_trim), 0.0);
}

// ─────────────────────────────────────────────────────────────────────
// Probe paths — happy + suspend-mode + absent.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, ProbeHappyPath) {
    MockI2c bus;
    install_happy_path(bus);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::OK);
    EXPECT_EQ(bus.last_slave(), kI2cAddressDefault);
}

TEST(Bmm150Driver, ProbeAcceptsSuspendMode) {
    // CHIP_ID = 0 + PWR_CTRL = 0 → chip in suspend; PX4 accepts.
    MockI2c bus;
    bus.set_register(Register::CHIP_ID, 0);
    bus.set_register(Register::POWER_CONTROL, 0);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::OK);
}

TEST(Bmm150Driver, ProbeRejectsBogusChipId) {
    MockI2c bus;
    bus.set_register(Register::CHIP_ID, 0xAB);
    bus.set_register(Register::POWER_CONTROL, POWER_CONTROL_BIT::PWR_POWER_CONTROL);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(drv.counters().bad_chip_id, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Register cookbook — verbatim against PX4 _register_cfg[].
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, RegisterCookbookMatchesPx4) {
    using E = Bmm150Driver::RegisterCookbookEntry;
    const E& pwr  = Bmm150Driver::cookbook(Bmm150Driver::kPowerControl);
    const E& op   = Bmm150Driver::cookbook(Bmm150Driver::kOpMode);
    const E& xy   = Bmm150Driver::cookbook(Bmm150Driver::kRepXY);
    const E& z    = Bmm150Driver::cookbook(Bmm150Driver::kRepZ);

    EXPECT_EQ(pwr.reg, Register::POWER_CONTROL);
    EXPECT_EQ(pwr.set_bits,   static_cast<uint8_t>(POWER_CONTROL_BIT::PWR_POWER_CONTROL));
    EXPECT_EQ(pwr.clear_bits, static_cast<uint8_t>(POWER_CONTROL_BIT::PWR_SOFT_RESET));

    EXPECT_EQ(op.reg, Register::OP_MODE);
    EXPECT_EQ(op.set_bits,
              static_cast<uint8_t>(OP_MODE_BIT::OPMODE_ODR_20HZ_SET));
    EXPECT_EQ(op.clear_bits,
              static_cast<uint8_t>(OP_MODE_BIT::OPMODE_ODR_20HZ_CLEAR |
                                   OP_MODE_BIT::OPMODE_SLEEP |
                                   OP_MODE_BIT::OPMODE_SELF_TEST));

    EXPECT_EQ(xy.reg, Register::REPXY);
    EXPECT_EQ(xy.set_bits,   static_cast<uint8_t>(REPXY_BIT::REPXY_HA_SET));
    EXPECT_EQ(xy.clear_bits, static_cast<uint8_t>(REPXY_BIT::REPXY_HA_CLEAR));

    EXPECT_EQ(z.reg, Register::REPZ);
    EXPECT_EQ(z.set_bits,   static_cast<uint8_t>(REPZ_BIT::REPZ_HA_SET));
    EXPECT_EQ(z.clear_bits, static_cast<uint8_t>(REPZ_BIT::REPZ_HA_CLEAR));
}

// ─────────────────────────────────────────────────────────────────────
// Configure — applies + verifies.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, ConfigureApplyAndVerify) {
    MockI2c bus;
    install_happy_path(bus);
    // Wipe the cookbook regs so writes are observable.
    bus.set_register(Register::POWER_CONTROL, 0);
    bus.set_register(Register::OP_MODE, 0);
    bus.set_register(Register::REPXY, 0);
    bus.set_register(Register::REPZ, 0);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.configure(), HalStatus::OK);
    EXPECT_EQ(drv.counters().configure_failures, 0u);
    auto& regs = bus.regs();
    EXPECT_NE(regs[reg_addr(Register::POWER_CONTROL)] & POWER_CONTROL_BIT::PWR_POWER_CONTROL, 0u);
    EXPECT_EQ(regs[reg_addr(Register::POWER_CONTROL)] & POWER_CONTROL_BIT::PWR_SOFT_RESET, 0u);
    EXPECT_EQ(regs[reg_addr(Register::OP_MODE)] & OP_MODE_BIT::OPMODE_SLEEP, 0u);
    EXPECT_NE(regs[reg_addr(Register::OP_MODE)] & OP_MODE_BIT::OPMODE_ODR_20HZ_SET, 0u);
    EXPECT_NE(regs[reg_addr(Register::REPXY)]  & REPXY_BIT::REPXY_HA_SET, 0u);
    EXPECT_NE(regs[reg_addr(Register::REPZ)]   & REPZ_BIT::REPZ_HA_SET, 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Self-test — happy + persistent-fail "reluctantly proceed".
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, SelfTestPasses) {
    MockI2c bus;
    install_happy_path(bus);
    bus.set_self_test_auto_clears(true);
    bus.set_self_test_passes(true);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.run_self_test(), HalStatus::OK);
    EXPECT_EQ(drv.counters().self_test_failed, 0u);
}

TEST(Bmm150Driver, SelfTestFailsThenSucceeds) {
    // Result bits don't toggle → self_test_failed counter increments.
    MockI2c bus;
    install_happy_path(bus);
    bus.set_self_test_auto_clears(true);
    bus.set_self_test_passes(false);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    cfg.self_test_max_retries = 3;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.run_self_test(), HalStatus::CRC_ERROR);
    EXPECT_EQ(drv.counters().self_test_failed, 3u);
}

// ─────────────────────────────────────────────────────────────────────
// Trim block — happy + zero-xyz1 rejection.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, TrimBlockHappyPath) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.read_trim_block(), HalStatus::OK);
    const auto& t = drv.trim_data();
    EXPECT_EQ(t.dig_z1,   kRefTrim.dig_z1);
    EXPECT_EQ(t.dig_z2,   kRefTrim.dig_z2);
    EXPECT_EQ(t.dig_xyz1, kRefTrim.dig_xyz1);
    EXPECT_EQ(t.dig_xy1,  kRefTrim.dig_xy1);
    EXPECT_EQ(t.dig_xy2,  kRefTrim.dig_xy2);
}

TEST(Bmm150Driver, TrimBlockRejectsZeroXyz1) {
    Bmm150TrimData zero_xyz1 = kRefTrim;
    zero_xyz1.dig_xyz1 = 0;
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, zero_xyz1);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.read_trim_block(), HalStatus::CRC_ERROR);
    EXPECT_GE(drv.counters().trim_read_failures, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Init — full happy path closes through to is_initialised().
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, InitHappyPath) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_TRUE(drv.is_initialised());
    // Trim data must be populated after init.
    EXPECT_NE(drv.trim_data().dig_xyz1, 0);
    // POWER_CONTROL must end up with PWR_CTRL=1 + SOFT_RESET=0.
    auto& regs = bus.regs();
    EXPECT_NE(regs[reg_addr(Register::POWER_CONTROL)] & POWER_CONTROL_BIT::PWR_POWER_CONTROL, 0u);
    EXPECT_EQ(regs[reg_addr(Register::POWER_CONTROL)] & POWER_CONTROL_BIT::PWR_SOFT_RESET, 0u);

    // Electrically proven mPilot sequence: 0x82 then 0x01 before the
    // suspended device is relied upon for identity.
    ASSERT_GE(bus.writes_log().size(), 2u);
    EXPECT_EQ(bus.writes_log()[0].reg, reg_addr(Register::POWER_CONTROL));
    EXPECT_EQ(bus.writes_log()[0].value,
              static_cast<uint8_t>(POWER_CONTROL_BIT::PWR_SOFT_RESET |
                                   POWER_CONTROL_BIT::PWR_POWER_CONTROL));
    EXPECT_EQ(bus.writes_log()[1].reg, reg_addr(Register::POWER_CONTROL));
    EXPECT_EQ(bus.writes_log()[1].value,
              static_cast<uint8_t>(POWER_CONTROL_BIT::PWR_POWER_CONTROL));
}

// ─────────────────────────────────────────────────────────────────────
// Init — trim-read failure aborts.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, InitFailsWhenTrimReadFails) {
    MockI2c bus;
    install_happy_path(bus);
    // Don't install trim block → register store returns 0s →
    // dig_xyz1 = 0 → read_trim_block returns CRC_ERROR.
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::CRC_ERROR);
    EXPECT_FALSE(drv.is_initialised());
}

// ─────────────────────────────────────────────────────────────────────
// Sample — happy path; mGauss output.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, SampleProducesCompensatedReading) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // Inject a 9-byte sample. Pick small magnitudes and a realistic
    // RHall so the polynomial stays well-conditioned.
    bus.script_burst(Register::DATAX_LSB,
                     pack_sample(/*x=*/100, /*y=*/200, /*z=*/300,
                                 /*rhall=*/7053, /*status=*/0,
                                 /*data_ready=*/true));

    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::OK);
    EXPECT_EQ(r.x_raw, 100);
    EXPECT_EQ(r.y_raw, 200);
    EXPECT_EQ(r.z_raw, 300);
    EXPECT_EQ(r.rhall, 7053u);
    EXPECT_TRUE(r.data_ready);
    EXPECT_FALSE(r.overflow);

    // Sanity: each axis output should be within a sensible µT-derived
    // mGauss range. With these inputs and trim, magnitudes are O(100s)
    // mGauss — assert non-zero and finite.
    EXPECT_NE(r.x_mgauss, 0.0);
    EXPECT_NE(r.y_mgauss, 0.0);
    EXPECT_NE(r.z_mgauss, 0.0);
    // Pure-helper round-trip must equal the driver's per-axis result.
    const double expect_x_ut = Bmm150Driver::compensate_x(100, 7053, drv.trim_data());
    EXPECT_NEAR(r.x_mgauss, expect_x_ut * kMgaussPerMicroTesla, 1e-9);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — data_ready=0 → DEVICE_ABSENT, counter bumped.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, SampleNoDataReady) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.script_burst(Register::DATAX_LSB,
                     pack_sample(1, 2, 3, 7053, 0, /*data_ready=*/false));
    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(r.data_ready);
    EXPECT_GE(drv.counters().no_data_ready, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — STATUS.Overflow → CRC_ERROR + overflow_events.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, SampleStatusOverflowIsRejected) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.script_burst(Register::DATAX_LSB,
                     pack_sample(1, 2, 3, 7053,
                                 /*status=*/STATUS_BIT::STATUS_OVERFLOW,
                                 /*data_ready=*/true));
    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::CRC_ERROR);
    EXPECT_TRUE(r.overflow);
    EXPECT_GE(drv.counters().overflow_events, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — sentinel overflow X-axis triggers same path.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, SampleXAxisOverflowSentinel) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.script_burst(Register::DATAX_LSB,
                     pack_sample(kOverflowXYAxes, 2, 3, 7053, 0, true));
    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::CRC_ERROR);
    EXPECT_GE(drv.counters().overflow_events, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — bus error on burst propagates.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, SampleBusErrorPropagates) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.force_bus_error(true);
    auto r = drv.sample_once();
    EXPECT_EQ(r.status, HalStatus::BUS_ERROR);
    EXPECT_GE(drv.counters().reads_failed, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// read() — populates MagSample.field_mgauss.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, ReadProducesMagSample) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.script_burst(Register::DATAX_LSB,
                     pack_sample(50, -75, 120, 7053, 0, true));
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(s.sample_count, 1U);
    // Just sanity-bound — exact values verified in pure-helper test.
    EXPECT_NE(s.field_mgauss[0], 0.0);
    EXPECT_NE(s.field_mgauss[1], 0.0);
    EXPECT_NE(s.field_mgauss[2], 0.0);
    bus.script_burst(Register::DATAX_LSB,
                     pack_sample(51, -74, 121, 7053, 0, true));
    const auto next = drv.read();
    EXPECT_EQ(next.status, HalStatus::OK);
    EXPECT_EQ(next.sample_count, 2U);
}

TEST(Bmm150Driver, ReadBeforeInitReturnsNotInitialized) {
    MockI2c bus;
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    Bmm150Driver drv(cfg);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(s.sample_count, 0U);
}

// ─────────────────────────────────────────────────────────────────────
// require_self_test_pass=true blocks init when the chip never passes.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmm150Driver, InitFailsWhenSelfTestRequiredAndDoesntPass) {
    MockI2c bus;
    install_happy_path(bus);
    install_trim_block(bus, kRefTrim);
    bus.set_self_test_passes(false);   // result bits never set
    Bmm150Config cfg{};
    cfg.i2c = &bus;
    cfg.require_self_test_pass = true;
    cfg.self_test_max_retries  = 2;
    Bmm150Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::CRC_ERROR);
    EXPECT_FALSE(drv.is_initialised());
    EXPECT_GE(drv.counters().self_test_failed, 2u);
}
