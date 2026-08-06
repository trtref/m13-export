// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/baro/icp201xx/tests/test_icp201xx_driver.cpp
// @req SR-DRV-004
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the ICP-201xx baro driver (J-R2.3.6).
//
// The bus is mocked with `MockI2c` — a register-level slave that responds
// according to a programmable side-effect map. Each test installs the
// minimum register state needed to walk a specific bring-up branch, then
// asserts the driver's externally-observable behaviour (return code,
// counters, BaroSample fields) without touching real hardware.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/baro/icp201xx/icp201xx_driver.hpp"
#include "drivers/baro/icp201xx/registers.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_i2c.hpp"

#include <array>
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <vector>

using jihad::hal::HalStatus;
using jihad::drivers::icp201xx::Icp201xxDriver;
using jihad::drivers::icp201xx::Icp201xxConfig;
using jihad::drivers::icp201xx::OpMode;
using jihad::drivers::icp201xx::Register;
using jihad::drivers::icp201xx::reg_addr;
using jihad::drivers::icp201xx::kI2cAddressDefault;
using jihad::drivers::icp201xx::kExpectedDeviceId;
using jihad::drivers::icp201xx::kVersionA1;
using jihad::drivers::icp201xx::kVersionB2;

namespace {

// ─────────────────────────────────────────────────────────────────────
// MockI2c — programmable register-level slave. Supports overrides for
// individual register reads and a queue of "next FIFO_BASE burst" frames.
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
        if (force_bus_error_on_read_) {
            return HalStatus::BUS_ERROR;
        }
        // Burst read of FIFO_BASE consumes the next queued frame.
        if (reg == reg_addr(Register::FIFO_BASE) && !fifo_frames_.empty()) {
            const auto& frame = fifo_frames_.front();
            const std::size_t n = std::min(len, frame.size());
            std::memcpy(buf, frame.data(), n);
            if (n < len) std::memset(buf + n, 0, len - n);
            fifo_frames_.erase(fifo_frames_.begin());
            return HalStatus::OK;
        }
        // Single-byte register lookups.
        for (std::size_t i = 0; i < len; ++i) {
            const uint8_t r = static_cast<uint8_t>(reg + i);
            auto it = registers_.find(r);
            buf[i] = (it != registers_.end()) ? it->second : 0;
        }
        return HalStatus::OK;
    }

    HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) override {
        ++write_calls_;
        if (force_bus_error_on_write_) {
            return HalStatus::BUS_ERROR;
        }
        // PX4 + JIHAD only ever write 1-byte payloads; tolerate 0 (command-only).
        if (len == 0) {
            // command-only, model as setting register to 0.
            registers_[reg] = 0;
        } else {
            registers_[reg] = buf[0];
        }
        return HalStatus::OK;
    }

    // Test-side helpers.
    void set_register(Register r, uint8_t value) { registers_[reg_addr(r)] = value; }
    void set_register(uint8_t r, uint8_t value)  { registers_[r] = value; }
    void enqueue_fifo_frame(std::vector<uint8_t> frame) { fifo_frames_.push_back(std::move(frame)); }
    void clear_fifo_frames() { fifo_frames_.clear(); }

    void force_bus_error_on_read(bool v)  { force_bus_error_on_read_  = v; }
    void force_bus_error_on_write(bool v) { force_bus_error_on_write_ = v; }

    uint8_t  last_slave() const { return last_slave_; }
    uint32_t read_calls()  const { return read_calls_; }
    uint32_t write_calls() const { return write_calls_; }
    std::unordered_map<uint8_t, uint8_t>& regs() { return registers_; }

private:
    bool                                  open_ {false};
    uint8_t                               last_slave_ {0};
    std::unordered_map<uint8_t, uint8_t>  registers_;
    std::vector<std::vector<uint8_t>>     fifo_frames_;
    bool                                  force_bus_error_on_read_  {false};
    bool                                  force_bus_error_on_write_ {false};
    uint32_t                              read_calls_  {0};
    uint32_t                              write_calls_ {0};
};

// Pre-load a "happy path" register state (B2 silicon, mode-sync ready,
// FIFO non-empty). Tests start from this state and override fields as
// needed.
void install_happy_path(MockI2c& bus) {
    bus.set_register(Register::DEVICE_ID, kExpectedDeviceId);
    bus.set_register(Register::VERSION,    kVersionB2);
    bus.set_register(Register::DEVICE_STATUS, 0x01);  // mode-sync ready
    bus.set_register(Register::FIFO_FILL,  14);       // settling done immediately
    bus.set_register(Register::OTP_MTP_OTP_STATUS, 0);
    bus.set_register(Register::OTP_MTP_OTP_STATUS2, 0x01);  // already booted
}

// Build one 6-byte FIFO packet with the given (pressure_raw_20, temp_raw_20).
// Layout per datasheet: pres[2:0] then temp[2:0], each 20-bit signed in 3
// little-endian bytes (high nibble of byte[2] holds the most-significant
// 4 bits, sign-extended by the driver).
std::array<uint8_t, 6> build_packet(int32_t press_20, int32_t temp_20) {
    auto pack20 = [](int32_t v, std::array<uint8_t, 3>& out) {
        out[0] = static_cast<uint8_t>(v & 0xFF);
        out[1] = static_cast<uint8_t>((v >> 8) & 0xFF);
        out[2] = static_cast<uint8_t>((v >> 16) & 0x0F);
    };
    std::array<uint8_t, 3> p{}, t{};
    pack20(press_20, p);
    pack20(temp_20,  t);
    return {p[0], p[1], p[2], t[0], t[1], t[2]};
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction + naming
// ─────────────────────────────────────────────────────────────────────
TEST(Icp201xx, DefaultConfigYieldsMode2_40Hz) {
    MockI2c bus;
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 40.0);
    EXPECT_STREQ(drv.name(), "ICP-201xx");
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Icp201xx, NullI2cMakesInitFail) {
    Icp201xxConfig cfg{};
    cfg.i2c = nullptr;
    Icp201xxDriver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(drv.is_initialised());
}

// ─────────────────────────────────────────────────────────────────────
// Probe path
// ─────────────────────────────────────────────────────────────────────
TEST(Icp201xx, ProbeRejectsBadDeviceId) {
    MockI2c bus;
    install_happy_path(bus);
    bus.set_register(Register::DEVICE_ID, 0xAA);  // wrong
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::DEVICE_ABSENT);
    EXPECT_GE(drv.counters().bad_device_id, 1u);
}

TEST(Icp201xx, ProbeRejectsBadVersion) {
    MockI2c bus;
    install_happy_path(bus);
    bus.set_register(Register::VERSION, 0xAB);  // not 0x00 nor 0xB2
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    EXPECT_EQ(drv.probe(), HalStatus::DEVICE_ABSENT);
    EXPECT_GE(drv.counters().bad_version, 1u);
}

TEST(Icp201xx, ProbeAcceptsA1AndB2) {
    {
        MockI2c bus; install_happy_path(bus);
        bus.set_register(Register::VERSION, kVersionA1);
        Icp201xxConfig cfg{}; cfg.i2c = &bus;
        Icp201xxDriver drv(cfg);
        EXPECT_EQ(drv.probe(), HalStatus::OK);
    }
    {
        MockI2c bus; install_happy_path(bus);
        bus.set_register(Register::VERSION, kVersionB2);
        Icp201xxConfig cfg{}; cfg.i2c = &bus;
        Icp201xxDriver drv(cfg);
        EXPECT_EQ(drv.probe(), HalStatus::OK);
    }
}

// ─────────────────────────────────────────────────────────────────────
// Bus error propagation
// ─────────────────────────────────────────────────────────────────────
TEST(Icp201xx, BusErrorOnReadReturnsBusError) {
    MockI2c bus; install_happy_path(bus);
    bus.force_bus_error_on_read(true);
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::BUS_ERROR);
    EXPECT_FALSE(drv.is_initialised());
}

// ─────────────────────────────────────────────────────────────────────
// Slave-address discipline: every transaction MUST set the slave to the
// configured address. This is the bug that tends to bite multi-sensor
// I²C buses (ICP shares SDA/SCL with mags/pitot on Pixhawk 6X).
// ─────────────────────────────────────────────────────────────────────
TEST(Icp201xx, EveryTransactionSetsSlaveAddress) {
    MockI2c bus; install_happy_path(bus);
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    cfg.slave_addr = 0x63;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_EQ(bus.last_slave(), 0x63);

    // Custom slave addr (chip's other strap option).
    MockI2c bus2; install_happy_path(bus2);
    Icp201xxConfig cfg2{}; cfg2.i2c = &bus2; cfg2.slave_addr = 0x64;
    Icp201xxDriver drv2(cfg2);
    ASSERT_EQ(drv2.init(), HalStatus::OK);
    EXPECT_EQ(bus2.last_slave(), 0x64);
}

// ─────────────────────────────────────────────────────────────────────
// Configure: the byte written to MODE_SELECT must encode op_mode in bits
// [7:5] and meas_mode_continuous in bit 3. This is the regression that
// would break every reading (PX4's bit layout is non-obvious).
// ─────────────────────────────────────────────────────────────────────
TEST(Icp201xx, ConfigureWritesExpectedModeSelectByte) {
    MockI2c bus; install_happy_path(bus);
    Icp201xxConfig cfg{}; cfg.i2c = &bus; cfg.op_mode = OpMode::MODE2;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    const uint8_t mode_select_byte = bus.regs()[reg_addr(Register::MODE_SELECT)];
    // Mode 2 → bits[7:5]=010, meas_mode_continuous → bit 3 = 1
    // Forced trigger=0, power_mode=0 NORMAL, fifo_readout=0 PRES_TEMP
    constexpr uint8_t kExpected = (0b010 << 5) | (1 << 3);
    EXPECT_EQ(mode_select_byte, kExpected);
}

// ─────────────────────────────────────────────────────────────────────
// FIFO parsing: a known (press_raw, temp_raw) pair must produce the
// datasheet-derived (Pa, °C) outputs.
// ─────────────────────────────────────────────────────────────────────
TEST(Icp201xx, SampleConvertsPressureAndTemperaturePerDatasheet) {
    MockI2c bus; install_happy_path(bus);
    bus.set_register(Register::FIFO_FILL, 1);  // exactly one packet
    // Choose press_raw such that the converted pressure is exactly 100 kPa:
    //   100 = (POUT/2^17)*40 + 70 → POUT = (30 / 40) * 2^17 = 98304
    // And temp_raw such that the converted temperature is exactly 25 °C:
    //   25 = (TOUT/2^18)*65 + 25 → TOUT = 0
    bus.enqueue_fifo_frame(std::vector<uint8_t>(build_packet(98304, 0).begin(),
                                                 build_packet(98304, 0).end()));
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_EQ(s.sample_count, 1U);
    EXPECT_NEAR(s.pressure_pa,   100'000.0, 1.0);    // 100 kPa
    EXPECT_NEAR(s.temperature_c,    25.0,   0.01);

    bus.set_register(Register::FIFO_FILL, 0);
    const auto empty = drv.read();
    EXPECT_EQ(empty.status, HalStatus::OK);
    EXPECT_EQ(empty.sample_count, s.sample_count)
        << "an empty FIFO must preserve the last physical identity";
}

TEST(Icp201xx, SampleAveragesMultiplePackets) {
    MockI2c bus; install_happy_path(bus);
    bus.set_register(Register::FIFO_FILL, 2);  // two packets
    // Two pressures whose ARITHMETIC MEAN is 101.325 kPa (= 1 atm):
    //   p1 = 100 kPa  (press_raw1 = 98304)
    //   p2 = 102.65 kPa (press_raw2 = (102.65 - 70) * 2^17 / 40 = 106823.68)
    auto p1 = build_packet(98304, 0);
    auto p2 = build_packet(106824, 0);
    std::vector<uint8_t> burst;
    burst.insert(burst.end(), p1.begin(), p1.end());
    burst.insert(burst.end(), p2.begin(), p2.end());
    bus.enqueue_fifo_frame(burst);

    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_NEAR(s.pressure_pa, 101'325.0, 100.0);  // ±100 Pa due to int rounding
    EXPECT_NEAR(s.temperature_c,    25.0, 0.01);
}

TEST(Icp201xx, SampleHandlesEmptyFifoGracefully) {
    MockI2c bus; install_happy_path(bus);
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // After init() the driver flushed the FIFO, so set FIFO_FILL=0.
    bus.set_register(Register::FIFO_FILL, 0);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);   // empty FIFO is not a hard error
    EXPECT_EQ(s.sample_count, 0U);
    EXPECT_GE(drv.counters().fifo_empty_reads, 1u);
}

TEST(Icp201xx, SampleRejectsOverflow) {
    MockI2c bus; install_happy_path(bus);
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.set_register(Register::FIFO_FILL, 17);   // > 16 packets is impossible
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OVERFLOW_ERR);
    EXPECT_EQ(s.sample_count, 0U);
}

TEST(Icp201xx, ReadBeforeInitReturnsNotInitialized) {
    MockI2c bus; install_happy_path(bus);
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(s.sample_count, 0U);
}

// ─────────────────────────────────────────────────────────────────────
// OTP boot-up only runs on A1 silicon. On B2 the OTP state machine is
// hard-wired and the driver MUST skip it (otp_boot_runs == 0).
// ─────────────────────────────────────────────────────────────────────
TEST(Icp201xx, OtpBootupSkippedOnB2Silicon) {
    MockI2c bus; install_happy_path(bus);
    bus.set_register(Register::VERSION, kVersionB2);
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_EQ(drv.counters().otp_boot_runs, 0u);
}

TEST(Icp201xx, OtpBootupSkippedWhenAlreadyDoneOnA1) {
    MockI2c bus; install_happy_path(bus);
    bus.set_register(Register::VERSION, kVersionA1);
    bus.set_register(Register::OTP_MTP_OTP_STATUS2, 0x01);  // sticky bit set
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_EQ(drv.counters().otp_boot_runs, 0u);
}

TEST(Icp201xx, OtpBootupRunsOnFreshA1Silicon) {
    MockI2c bus; install_happy_path(bus);
    bus.set_register(Register::VERSION, kVersionA1);
    bus.set_register(Register::OTP_MTP_OTP_STATUS2, 0x00);  // not yet booted
    Icp201xxConfig cfg{}; cfg.i2c = &bus;
    Icp201xxDriver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_EQ(drv.counters().otp_boot_runs, 1u);
    // After boot, status2 bit 0 must be flipped to 1 by the driver.
    EXPECT_EQ(bus.regs()[reg_addr(Register::OTP_MTP_OTP_STATUS2)] & 0x01, 0x01);
}
