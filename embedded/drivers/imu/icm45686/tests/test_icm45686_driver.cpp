// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/imu/icm45686/tests/test_icm45686_driver.cpp
// @req SR-DRV-001, SR-DRV-002
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the ICM-45686 IMU driver (J-R2.3.2, Sprint 2
// opener). The bus is mocked with `FakeIcm45686Bus` — a 256-byte
// register-file SPI slave that mimics the chip's behaviour around
// WHOAMI, REG_MISC2 (soft reset self-clear), PWR_MGMT0, and the
// 14-byte data window (0x00..0x0D).
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/imu/icm45686/icm45686_driver.hpp"
#include "drivers/imu/icm45686/registers.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_spi.hpp"

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>

using namespace jihad::drivers::icm45686;
using jihad::hal::HalStatus;
using jihad::hal::ISpi;
using jihad::hal::SpiMode;

namespace {

// ─────────────────────────────────────────────────────────────────────
// FakeIcm45686Bus — 256-byte register-file SPI slave.
//
// Pre-loads WHOAMI=0xE9 at 0x72. On any write to REG_MISC2 with the
// SOFT_RST bit set, the bit auto-clears (simulates POR completion).
// Tests can inject samples into the data window via inject_sample().
// ─────────────────────────────────────────────────────────────────────
class FakeIcm45686Bus final : public ISpi {
public:
    FakeIcm45686Bus() {
        std::memset(regs_.data(), 0, regs_.size());
        regs_[reg_addr(Register::BANK_0::WHO_AM_I)] = kExpectedWhoami;
    }

    HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override {
        is_open_ = true;
        return HalStatus::OK;
    }
    HalStatus close() override { is_open_ = false; return HalStatus::OK; }
    bool      is_open() const override { return is_open_; }
    const char* name() const override { return "fake-icm45686-bus"; }

    HalStatus assert_cs()  override { ++cs_assertions_; return HalStatus::OK; }
    HalStatus release_cs() override { return HalStatus::OK; }

    HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override {
        if (force_bus_error_) return HalStatus::BUS_ERROR;
        if (len < 2 || tx == nullptr) return HalStatus::INVALID_PARAM;
        const uint8_t cmd     = tx[0];
        const bool    is_read = (cmd & kDirRead) != 0;
        uint8_t       addr    = cmd & 0x7F;

        if (is_read) {
            if (rx == nullptr) return HalStatus::INVALID_PARAM;
            rx[0] = 0;
            for (std::size_t i = 1; i < len; ++i, ++addr) {
                rx[i] = regs_[addr & 0xFF];
            }
            ++reads_;
        } else {
            if (len < 2) return HalStatus::INVALID_PARAM;
            const uint8_t value = tx[1];
            regs_[addr & 0xFF] = value;
            on_write_(addr, value);
            ++writes_;
        }
        return HalStatus::OK;
    }

    // Test-side helpers.
    void    set_reg(uint8_t addr, uint8_t value) noexcept { regs_[addr & 0xFF] = value; }
    uint8_t get_reg(uint8_t addr) const noexcept          { return regs_[addr & 0xFF]; }
    void    force_bus_error(bool v)                       { force_bus_error_ = v; }
    void    disable_soft_reset_autoclear()                { soft_reset_autoclears_ = false; }

    uint32_t reads()  const noexcept { return reads_; }
    uint32_t writes() const noexcept { return writes_; }
    uint32_t cs_assertions() const noexcept { return cs_assertions_; }

    // Inject a synthetic IMU sample into the data window. Caller passes
    // engineering units; this back-converts to raw int16 ticks per the
    // datasheet and stores in big-endian (high byte first).
    void inject_sample(double temp_c,
                       double ax_m_s2, double ay_m_s2, double az_m_s2,
                       double gx_dps,  double gy_dps,  double gz_dps) noexcept {
        const auto raw_temp = static_cast<int16_t>(
            (temp_c - kTempOffsetC) * kTempSensitivityLsbPerC);
        const auto raw_ax = static_cast<int16_t>(ax_m_s2 / (kAccelLsbToG * kGToMs2));
        const auto raw_ay = static_cast<int16_t>(ay_m_s2 / (kAccelLsbToG * kGToMs2));
        const auto raw_az = static_cast<int16_t>(az_m_s2 / (kAccelLsbToG * kGToMs2));
        const auto raw_gx = static_cast<int16_t>(gx_dps / kGyroLsbToDps);
        const auto raw_gy = static_cast<int16_t>(gy_dps / kGyroLsbToDps);
        const auto raw_gz = static_cast<int16_t>(gz_dps / kGyroLsbToDps);

        const auto store_be16 = [&](uint8_t addr, int16_t v) {
            regs_[addr]     = static_cast<uint8_t>((static_cast<uint16_t>(v) >> 8) & 0xFF);
            regs_[addr + 1] = static_cast<uint8_t>(static_cast<uint16_t>(v) & 0xFF);
        };
        store_be16(reg_addr(DataRegister::ACCEL_DATA_X1), raw_ax);
        store_be16(reg_addr(DataRegister::ACCEL_DATA_Y1), raw_ay);
        store_be16(reg_addr(DataRegister::ACCEL_DATA_Z1), raw_az);
        store_be16(reg_addr(DataRegister::GYRO_DATA_X1),  raw_gx);
        store_be16(reg_addr(DataRegister::GYRO_DATA_Y1),  raw_gy);
        store_be16(reg_addr(DataRegister::GYRO_DATA_Z1),  raw_gz);
        store_be16(reg_addr(DataRegister::TEMP_DATA1),    raw_temp);
    }

private:
    void on_write_(uint8_t addr, uint8_t value) {
        // Datasheet behaviour: REG_MISC2.SOFT_RST self-clears after the
        // chip completes its POR cycle. Tests rely on this so
        // wait_for_reset() succeeds without an explicit override.
        if (addr == reg_addr(Register::BANK_0::REG_MISC2)
            && (value & REG_MISC2_BIT::REG_MISC2_SOFT_RST)
            && soft_reset_autoclears_) {
            regs_[addr] = static_cast<uint8_t>(value & ~REG_MISC2_BIT::REG_MISC2_SOFT_RST);
        }
    }

    std::array<uint8_t, 256> regs_{};
    bool     is_open_              {false};
    bool     force_bus_error_      {false};
    bool     soft_reset_autoclears_{true};
    uint32_t reads_                {0};
    uint32_t writes_               {0};
    uint32_t cs_assertions_        {0};
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction + identity.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, NameAndNominalRate) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_STREQ(drv.name(), "icm45686");
    // Default ODR = 6400 Hz.
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 6400.0);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Icm45686Driver, OdrEnumToHzMatchesDatasheet) {
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_6400_HZ), 6400.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_3200_HZ), 3200.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_1600_HZ), 1600.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_800_HZ),   800.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_400_HZ),   400.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_200_HZ),   200.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_100_HZ),   100.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_50_HZ),     50.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_25_HZ),     25.0);
}

TEST(Icm45686Driver, InitRejectsNullSpi) {
    Icm45686Config cfg{};
    cfg.spi = nullptr;
    Icm45686Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::NOT_INITIALIZED);
    EXPECT_FALSE(drv.is_initialised());
}

// ─────────────────────────────────────────────────────────────────────
// Probe paths.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, ProbeAcceptsCorrectWhoami) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_TRUE(drv.probe());
    EXPECT_EQ(drv.counters().bad_whoami, 0u);
}

TEST(Icm45686Driver, ProbeRejectsWrongWhoami) {
    FakeIcm45686Bus bus;
    bus.set_reg(reg_addr(Register::BANK_0::WHO_AM_I), 0x47);   // ICM-42688P value, not 0xE9
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_FALSE(drv.probe());
    EXPECT_EQ(drv.counters().bad_whoami, 1u);
}

TEST(Icm45686Driver, ProbeRejectsZeroWhoami) {
    FakeIcm45686Bus bus;
    bus.set_reg(reg_addr(Register::BANK_0::WHO_AM_I), 0x00);
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_FALSE(drv.probe());
    EXPECT_EQ(drv.counters().bad_whoami, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Soft reset path — write triggers SOFT_RST; fake bus auto-clears it.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, SoftResetWritesMisc2Bit1) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_TRUE(drv.soft_reset());
    EXPECT_EQ(drv.counters().reset_attempts, 1u);
    // After our fake bus's auto-clear, SOFT_RST should be 0.
    EXPECT_EQ(bus.get_reg(reg_addr(Register::BANK_0::REG_MISC2))
              & REG_MISC2_BIT::REG_MISC2_SOFT_RST, 0u);
}

TEST(Icm45686Driver, WaitForResetSucceedsWhenSrstClears) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    // SOFT_RST already clear, WHOAMI correct → first poll succeeds.
    EXPECT_TRUE(drv.wait_for_reset(50));
    EXPECT_EQ(drv.counters().reset_timeouts, 0u);
}

TEST(Icm45686Driver, WaitForResetTimesOutWhenSrstStuck) {
    FakeIcm45686Bus bus;
    bus.disable_soft_reset_autoclear();
    bus.set_reg(reg_addr(Register::BANK_0::REG_MISC2), REG_MISC2_BIT::REG_MISC2_SOFT_RST);
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_FALSE(drv.wait_for_reset(/*timeout_ms=*/2));
    EXPECT_EQ(drv.counters().reset_timeouts, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Wake accel + gyro — PWR_MGMT0 must end up with both modes set.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, WakeAccelGyroWritesPwrMgmt0) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_TRUE(drv.wake_accel_gyro());
    const uint8_t expected =
        PWR_MGMT0_BIT::PWR_GYRO_MODE_LOW_NOISE |
        PWR_MGMT0_BIT::PWR_ACCEL_MODE_LOW_NOISE;
    EXPECT_EQ(bus.get_reg(reg_addr(Register::BANK_0::PWR_MGMT0)) & expected, expected);
}

// ─────────────────────────────────────────────────────────────────────
// Configure — writes ODR + verifies. Different ODRs land in registers.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, ConfigureWritesOdr) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    cfg.odr = Odr::RATE_1600_HZ;
    Icm45686Driver drv(cfg);
    EXPECT_TRUE(drv.configure());
    const uint8_t expected_bits = static_cast<uint8_t>(Odr::RATE_1600_HZ);
    EXPECT_EQ(bus.get_reg(reg_addr(Register::BANK_0::GYRO_CONFIG0))  & 0x0F, expected_bits & 0x0F);
    EXPECT_EQ(bus.get_reg(reg_addr(Register::BANK_0::ACCEL_CONFIG0)) & 0x0F, expected_bits & 0x0F);
    EXPECT_EQ(drv.counters().configure_failures, 0u);
}

TEST(Icm45686Driver, ConfigureVerifyFailsOnWedgedBus) {
    class WedgedBus : public ISpi {
    public:
        HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override { return HalStatus::OK; }
        HalStatus close() override { return HalStatus::OK; }
        bool      is_open() const override { return true; }
        const char* name() const override { return "wedged-bus"; }
        HalStatus assert_cs() override { return HalStatus::OK; }
        HalStatus release_cs() override { return HalStatus::OK; }
        HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override {
            if (len < 2 || tx == nullptr) return HalStatus::INVALID_PARAM;
            const uint8_t cmd     = tx[0];
            const bool    is_read = (cmd & kDirRead) != 0;
            if (!is_read) {
                // Swallow writes — store stays at 0 for the affected regs.
                return HalStatus::OK;
            }
            // Reads: always return 0 except for WHOAMI.
            if (rx == nullptr) return HalStatus::INVALID_PARAM;
            uint8_t addr = cmd & 0x7F;
            rx[0] = 0;
            for (std::size_t i = 1; i < len; ++i, ++addr) {
                rx[i] = (addr == reg_addr(Register::BANK_0::WHO_AM_I)) ? kExpectedWhoami : 0u;
            }
            return HalStatus::OK;
        }
    };
    WedgedBus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    cfg.odr = Odr::RATE_1600_HZ;
    Icm45686Driver drv(cfg);
    EXPECT_FALSE(drv.configure());
    EXPECT_GE(drv.counters().configure_failures, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Init — full happy path closes through to is_initialised().
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, InitHappyPath) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_TRUE(drv.is_initialised());
    // PWR_MGMT0 must end up with both gyro+accel in low-noise mode.
    const uint8_t expected =
        PWR_MGMT0_BIT::PWR_GYRO_MODE_LOW_NOISE |
        PWR_MGMT0_BIT::PWR_ACCEL_MODE_LOW_NOISE;
    EXPECT_EQ(bus.get_reg(reg_addr(Register::BANK_0::PWR_MGMT0)) & expected, expected);
}

TEST(Icm45686Driver, InitFailsWhenWhoamiWrong) {
    FakeIcm45686Bus bus;
    bus.set_reg(reg_addr(Register::BANK_0::WHO_AM_I), 0x12);
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Icm45686Driver, InitTimesOutWhenResetStuck) {
    FakeIcm45686Bus bus;
    bus.disable_soft_reset_autoclear();
    Icm45686Config cfg{};
    cfg.spi = &bus;
    cfg.init_budget_ms = 2;
    Icm45686Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::TIMEOUT);
    EXPECT_GE(drv.counters().reset_timeouts, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — engineering-unit conversion + sample_count + temperature.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, ReadProducesEngineeringUnits) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    const double kTemp = 35.0;
    const double kAx   =  9.80665;     // 1 g
    const double kAy   = -4.90332;     // -0.5 g
    const double kAz   = 19.6133;      // 2 g
    const double kGx   = 100.0;        // dps
    const double kGy   = -200.0;
    const double kGz   = 350.0;
    bus.inject_sample(kTemp, kAx, kAy, kAz, kGx, kGy, kGz);

    const auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    // Quantisation: ±32 g over 32768 LSBs → ≈ 9.6 mg per LSB. Allow
    // ±2 LSB worth of error.
    constexpr double kAccelLsb = kGToMs2 * kAccelLsbToG;     // m/s² per LSB
    EXPECT_NEAR(s.accel_m_s2[0], kAx, 2.0 * kAccelLsb);
    EXPECT_NEAR(s.accel_m_s2[1], kAy, 2.0 * kAccelLsb);
    EXPECT_NEAR(s.accel_m_s2[2], kAz, 2.0 * kAccelLsb);

    constexpr double kGyroLsb = kDpsToRad * kGyroLsbToDps;   // rad/s per LSB
    EXPECT_NEAR(s.gyro_rad_s[0], kGx * kDpsToRad, 2.0 * kGyroLsb);
    EXPECT_NEAR(s.gyro_rad_s[1], kGy * kDpsToRad, 2.0 * kGyroLsb);
    EXPECT_NEAR(s.gyro_rad_s[2], kGz * kDpsToRad, 2.0 * kGyroLsb);

    EXPECT_NEAR(s.temperature_c, kTemp, 0.01);
    EXPECT_EQ(s.sample_count, 1u);
}

TEST(Icm45686Driver, ReadIncrementsSampleCount) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.inject_sample(25.0, 0, 0, 9.8, 0, 0, 0);
    EXPECT_EQ(drv.read().sample_count, 1u);
    EXPECT_EQ(drv.read().sample_count, 2u);
    EXPECT_EQ(drv.read().sample_count, 3u);
}

TEST(Icm45686Driver, ReadBusErrorPropagates) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    bus.force_bus_error(true);
    const auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_GE(drv.counters().reads_failed, 1u);
}

TEST(Icm45686Driver, ReadBeforeInitReturnsNotInitialized) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    const auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
}

// ─────────────────────────────────────────────────────────────────────
// Pure helper — combine_be matches datasheet big-endian layout.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, CombineBeMatchesBigEndian) {
    EXPECT_EQ(Icm45686Driver::combine_be(0x12, 0x34), 0x1234);
    EXPECT_EQ(Icm45686Driver::combine_be(0xFF, 0xFF), -1);
    EXPECT_EQ(Icm45686Driver::combine_be(0x80, 0x00), INT16_MIN);
    EXPECT_EQ(Icm45686Driver::combine_be(0x7F, 0xFF), INT16_MAX);
}

// ─────────────────────────────────────────────────────────────────────
// Bus discipline — driver always asserts CS around each transaction.
// ─────────────────────────────────────────────────────────────────────
TEST(Icm45686Driver, EveryTransactionAssertsCs) {
    FakeIcm45686Bus bus;
    Icm45686Config cfg{};
    cfg.spi = &bus;
    Icm45686Driver drv(cfg);
    const uint32_t before = bus.cs_assertions();
    ASSERT_EQ(drv.init(), HalStatus::OK);
    const uint32_t after = bus.cs_assertions();
    EXPECT_GT(after, before);   // multiple CS toggles during init
}
