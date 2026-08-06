// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/imu/bmi088/tests/test_bmi088_driver.cpp
// @req SR-DRV-001, SR-DRV-002
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the BMI088 dual-chip IMU driver (J-R2.3.3).
//
// Two mock SPI buses (`AccelMock` + `GyroMock`) are injected — one per
// chip — to exercise the per-chip register files, the accel SPI
// dummy-byte quirk, and the per-chip soft-reset opcodes. Coverage
// includes both happy paths and bus / chip-id failure modes for
// accel and gyro independently.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/imu/bmi088/bmi088_driver.hpp"
#include "drivers/imu/bmi088/registers.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_spi.hpp"

#include <array>
#include <cstdint>
#include <cstring>

using namespace jihad::drivers::bmi088;
using jihad::hal::HalStatus;
using jihad::hal::ISpi;
using jihad::hal::SpiMode;

namespace {

// ─────────────────────────────────────────────────────────────────────
// AccelMock — SPI slave that simulates the BMI088 accelerometer chip.
//
// Honours the silicon dummy-byte quirk: any read transaction returns
// rx[0] = 0 (cmd echo), rx[1] = 0 (dummy), rx[2..] = register data.
// ACC_CHIP_ID pre-loaded to 0x1E; ACC_SOFTRESET write to 0x7E with
// value 0xB6 self-clears the wake bits.
// ─────────────────────────────────────────────────────────────────────
class AccelMock final : public ISpi {
public:
    AccelMock() {
        std::memset(regs_.data(), 0, regs_.size());
        regs_[static_cast<size_t>(accel::Register::ACC_CHIP_ID)] = accel::kId088;
    }

    HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override {
        is_open_ = true; return HalStatus::OK;
    }
    HalStatus close() override { is_open_ = false; return HalStatus::OK; }
    bool is_open() const override { return is_open_; }
    const char* name() const override { return "accel-mock"; }

    HalStatus assert_cs()  override { ++cs_assertions_; return HalStatus::OK; }
    HalStatus release_cs() override { return HalStatus::OK; }

    HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override {
        if (force_bus_error_) return HalStatus::BUS_ERROR;
        if (len < 2 || tx == nullptr) return HalStatus::INVALID_PARAM;
        const uint8_t cmd = tx[0];
        const bool is_read = (cmd & kDirRead) != 0;
        uint8_t addr = cmd & 0x7F;

        if (is_read) {
            if (rx == nullptr) return HalStatus::INVALID_PARAM;
            // Accel quirk: rx[0]=cmd echo (junk), rx[1]=dummy, rx[2..]=data.
            rx[0] = 0;
            if (len >= 2) rx[1] = 0;
            for (std::size_t i = 2; i < len; ++i, ++addr) {
                rx[i] = regs_[addr & 0xFF];
            }
            ++reads_;
        } else {
            // Single-byte write: tx[0]=addr, tx[1]=payload.
            const uint8_t value = tx[1];
            regs_[addr & 0xFF] = value;
            on_write_(addr, value);
            ++writes_;
        }
        return HalStatus::OK;
    }

    void    set_reg(uint8_t addr, uint8_t value) noexcept { regs_[addr & 0xFF] = value; }
    uint8_t get_reg(uint8_t addr) const noexcept          { return regs_[addr & 0xFF]; }
    void    force_bus_error(bool v) { force_bus_error_ = v; }
    uint32_t reads()  const noexcept { return reads_; }
    uint32_t writes() const noexcept { return writes_; }
    uint32_t cs_assertions() const noexcept { return cs_assertions_; }

    void inject_accel_sample(int16_t ax, int16_t ay, int16_t az) noexcept {
        // Little-endian on wire: LSB first then MSB.
        regs_[reg_addr(accel::Register::ACC_X_LSB)] = static_cast<uint8_t>(ax & 0xFF);
        regs_[reg_addr(accel::Register::ACC_X_MSB)] = static_cast<uint8_t>((ax >> 8) & 0xFF);
        regs_[reg_addr(accel::Register::ACC_Y_LSB)] = static_cast<uint8_t>(ay & 0xFF);
        regs_[reg_addr(accel::Register::ACC_Y_MSB)] = static_cast<uint8_t>((ay >> 8) & 0xFF);
        regs_[reg_addr(accel::Register::ACC_Z_LSB)] = static_cast<uint8_t>(az & 0xFF);
        regs_[reg_addr(accel::Register::ACC_Z_MSB)] = static_cast<uint8_t>((az >> 8) & 0xFF);
    }

    // 11-bit signed temp stored as: TEMP_MSB[7:0] = bits[10:3];
    // TEMP_LSB[7:5] = bits[2:0].
    void inject_temp_11bit(int16_t raw11) noexcept {
        const uint8_t msb = static_cast<uint8_t>((raw11 >> 3) & 0xFF);
        const uint8_t lsb = static_cast<uint8_t>((raw11 & 0x07) << 5);
        regs_[reg_addr(accel::Register::TEMP_MSB)] = msb;
        regs_[reg_addr(accel::Register::TEMP_LSB)] = lsb;
    }

private:
    void on_write_(uint8_t addr, uint8_t value) {
        // Soft-reset semantics: writing 0xB6 to ACC_SOFTRESET clears
        // the wake bits but leaves CHIP_ID intact.
        if (addr == reg_addr(accel::Register::ACC_SOFTRESET)
            && value == accel::kSoftResetMagic) {
            regs_[reg_addr(accel::Register::ACC_PWR_CONF)] = accel::acc_pwr_save;
            regs_[reg_addr(accel::Register::ACC_PWR_CTRL)] = 0;
        }
    }

    std::array<uint8_t, 256> regs_{};
    bool     is_open_         {false};
    bool     force_bus_error_ {false};
    uint32_t reads_           {0};
    uint32_t writes_          {0};
    uint32_t cs_assertions_   {0};
};

// ─────────────────────────────────────────────────────────────────────
// GyroMock — SPI slave that simulates the BMI088 gyroscope chip.
// No dummy byte; otherwise mirrors AccelMock's protocol.
// ─────────────────────────────────────────────────────────────────────
class GyroMock final : public ISpi {
public:
    GyroMock() {
        std::memset(regs_.data(), 0, regs_.size());
        regs_[static_cast<size_t>(gyro::Register::GYRO_CHIP_ID)] = gyro::kId;
    }

    HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override {
        is_open_ = true; return HalStatus::OK;
    }
    HalStatus close() override { is_open_ = false; return HalStatus::OK; }
    bool is_open() const override { return is_open_; }
    const char* name() const override { return "gyro-mock"; }

    HalStatus assert_cs()  override { ++cs_assertions_; return HalStatus::OK; }
    HalStatus release_cs() override { return HalStatus::OK; }

    HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override {
        if (force_bus_error_) return HalStatus::BUS_ERROR;
        if (len < 2 || tx == nullptr) return HalStatus::INVALID_PARAM;
        const uint8_t cmd = tx[0];
        const bool is_read = (cmd & kDirRead) != 0;
        uint8_t addr = cmd & 0x7F;

        if (is_read) {
            if (rx == nullptr) return HalStatus::INVALID_PARAM;
            rx[0] = 0;
            for (std::size_t i = 1; i < len; ++i, ++addr) {
                rx[i] = regs_[addr & 0xFF];
            }
            ++reads_;
        } else {
            const uint8_t value = tx[1];
            regs_[addr & 0xFF] = value;
            ++writes_;
        }
        return HalStatus::OK;
    }

    void    set_reg(uint8_t addr, uint8_t value) noexcept { regs_[addr & 0xFF] = value; }
    uint8_t get_reg(uint8_t addr) const noexcept          { return regs_[addr & 0xFF]; }
    void    force_bus_error(bool v) { force_bus_error_ = v; }
    uint32_t reads()  const noexcept { return reads_; }
    uint32_t writes() const noexcept { return writes_; }
    uint32_t cs_assertions() const noexcept { return cs_assertions_; }

    void inject_gyro_sample(int16_t gx, int16_t gy, int16_t gz) noexcept {
        regs_[reg_addr(gyro::Register::RATE_X_LSB)] = static_cast<uint8_t>(gx & 0xFF);
        regs_[reg_addr(gyro::Register::RATE_X_MSB)] = static_cast<uint8_t>((gx >> 8) & 0xFF);
        regs_[reg_addr(gyro::Register::RATE_Y_LSB)] = static_cast<uint8_t>(gy & 0xFF);
        regs_[reg_addr(gyro::Register::RATE_Y_MSB)] = static_cast<uint8_t>((gy >> 8) & 0xFF);
        regs_[reg_addr(gyro::Register::RATE_Z_LSB)] = static_cast<uint8_t>(gz & 0xFF);
        regs_[reg_addr(gyro::Register::RATE_Z_MSB)] = static_cast<uint8_t>((gz >> 8) & 0xFF);
    }

private:
    std::array<uint8_t, 256> regs_{};
    bool     is_open_         {false};
    bool     force_bus_error_ {false};
    uint32_t reads_           {0};
    uint32_t writes_          {0};
    uint32_t cs_assertions_   {0};
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction + identity.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, NameAndNominalRate) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{};
    cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_STREQ(drv.name(), "bmi088");
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 1000.0);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Bmi088Driver, InitRejectsNullBuses) {
    Bmi088Config cfg{};   // both nullptr
    Bmi088Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::NOT_INITIALIZED);
    EXPECT_FALSE(drv.is_initialised());

    AccelMock acc;
    cfg.accel_spi = &acc;
    cfg.gyro_spi = nullptr;
    Bmi088Driver drv2(cfg);
    EXPECT_EQ(drv2.init(), HalStatus::NOT_INITIALIZED);
}

// ─────────────────────────────────────────────────────────────────────
// Probe — accel happy + BMI090L variant + rejection paths.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, ProbeAccelAcceptsBmi088) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.probe_accel());
    EXPECT_EQ(drv.counters().accel_bad_chip_id, 0u);
}

TEST(Bmi088Driver, ProbeAccelAcceptsBmi090LWhenAllowed) {
    AccelMock acc; GyroMock gyr;
    acc.set_reg(reg_addr(accel::Register::ACC_CHIP_ID), accel::kId090L);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    cfg.accept_bmi090l = true;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.probe_accel());
}

TEST(Bmi088Driver, ProbeAccelRejectsBmi090LWhenDisallowed) {
    AccelMock acc; GyroMock gyr;
    acc.set_reg(reg_addr(accel::Register::ACC_CHIP_ID), accel::kId090L);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    cfg.accept_bmi090l = false;
    Bmi088Driver drv(cfg);
    EXPECT_FALSE(drv.probe_accel());
    EXPECT_EQ(drv.counters().accel_bad_chip_id, 1u);
}

TEST(Bmi088Driver, ProbeAccelRejectsWrongChipId) {
    AccelMock acc; GyroMock gyr;
    acc.set_reg(reg_addr(accel::Register::ACC_CHIP_ID), 0x99);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_FALSE(drv.probe_accel());
    EXPECT_EQ(drv.counters().accel_bad_chip_id, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Probe — gyro paths.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, ProbeGyroAcceptsId0x0F) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.probe_gyro());
    EXPECT_EQ(drv.counters().gyro_bad_chip_id, 0u);
}

TEST(Bmi088Driver, ProbeGyroRejectsWrongChipId) {
    AccelMock acc; GyroMock gyr;
    gyr.set_reg(reg_addr(gyro::Register::GYRO_CHIP_ID), 0x11);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_FALSE(drv.probe_gyro());
    EXPECT_EQ(drv.counters().gyro_bad_chip_id, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Soft reset — accel writes 0xB6 to 0x7E.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, SoftResetAccelWritesMagicByte) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.soft_reset_accel());
    EXPECT_EQ(acc.get_reg(reg_addr(accel::Register::ACC_SOFTRESET)),
              accel::kSoftResetMagic);
    EXPECT_EQ(drv.counters().accel_reset_attempts, 1u);
}

TEST(Bmi088Driver, SoftResetGyroWritesMagicByte) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.soft_reset_gyro());
    EXPECT_EQ(gyr.get_reg(reg_addr(gyro::Register::GYRO_SOFTRESET)),
              gyro::kSoftResetMagic);
    EXPECT_EQ(drv.counters().gyro_reset_attempts, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Wake — accel power-up sequence.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, WakeAccelWritesPwrConfAndCtrl) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.wake_accel());
    EXPECT_EQ(acc.get_reg(reg_addr(accel::Register::ACC_PWR_CONF)),
              accel::acc_pwr_active);
    EXPECT_EQ(acc.get_reg(reg_addr(accel::Register::ACC_PWR_CTRL)),
              accel::acc_enable);
}

// ─────────────────────────────────────────────────────────────────────
// Configure — accel range + ODR + gyro range + bandwidth.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, ConfigureAccelWritesRangeAndOdr) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.configure_accel());
    EXPECT_EQ(acc.get_reg(reg_addr(accel::Register::ACC_RANGE)),
              static_cast<uint8_t>(accel::acc_range_24g));
    EXPECT_EQ(acc.get_reg(reg_addr(accel::Register::ACC_CONF)),
              static_cast<uint8_t>(accel::acc_bwp_Normal | accel::acc_odr_1600));
}

TEST(Bmi088Driver, ConfigureGyroWritesRangeAndBandwidth) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_TRUE(drv.configure_gyro());
    EXPECT_EQ(gyr.get_reg(reg_addr(gyro::Register::GYRO_RANGE)),
              static_cast<uint8_t>(gyro::gyro_range_2000_dps));
    EXPECT_EQ(gyr.get_reg(reg_addr(gyro::Register::GYRO_BANDWIDTH)),
              static_cast<uint8_t>(gyro::gyro_bw_2000_532_Hz));
}

// ─────────────────────────────────────────────────────────────────────
// Init — full happy path closes through to is_initialised().
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, InitHappyPath) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_TRUE(drv.is_initialised());
    EXPECT_EQ(acc.get_reg(reg_addr(accel::Register::ACC_PWR_CTRL)),
              accel::acc_enable);
    EXPECT_EQ(acc.get_reg(reg_addr(accel::Register::ACC_RANGE)),
              static_cast<uint8_t>(accel::acc_range_24g));
    EXPECT_EQ(gyr.get_reg(reg_addr(gyro::Register::GYRO_RANGE)),
              static_cast<uint8_t>(gyro::gyro_range_2000_dps));
}

TEST(Bmi088Driver, InitFailsWhenAccelChipIdWrong) {
    AccelMock acc; GyroMock gyr;
    acc.set_reg(reg_addr(accel::Register::ACC_CHIP_ID), 0x77);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(drv.is_initialised());
    EXPECT_GE(drv.counters().accel_bad_chip_id, 1u);
}

TEST(Bmi088Driver, InitFailsWhenGyroChipIdWrong) {
    AccelMock acc; GyroMock gyr;
    gyr.set_reg(reg_addr(gyro::Register::GYRO_CHIP_ID), 0x77);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(drv.is_initialised());
    EXPECT_GE(drv.counters().gyro_bad_chip_id, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Sample — engineering-unit conversion + sample_count.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, ReadProducesEngineeringUnits) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // Inject samples that match exact LSB → engineering-unit boundaries.
    // Accel: ±24 g over 32768 LSB → 1 LSB ≈ 0.732 mg.
    // For 1 g: raw = 32768 / 24 ≈ 1365 LSB. Round to 1365 → exactly
    // ≈ 0.9994 g (within < 1 LSB of 1 g).
    constexpr int16_t kAxLsb = 1365;            // ≈ 1 g
    constexpr int16_t kAyLsb = -682;            // ≈ -0.5 g
    constexpr int16_t kAzLsb = 2730;            // ≈ 2 g
    // Gyro: ±2000 dps over 32768 LSB → 1 LSB ≈ 0.061 dps.
    // For 100 dps: raw = 100 * 32768 / 2000 = 1638.
    constexpr int16_t kGxLsb = 1638;            // ≈ 100 dps
    constexpr int16_t kGyLsb = -3277;           // ≈ -200 dps
    constexpr int16_t kGzLsb = 5734;            // ≈ 350 dps
    acc.inject_accel_sample(kAxLsb, kAyLsb, kAzLsb);
    gyr.inject_gyro_sample(kGxLsb, kGyLsb, kGzLsb);
    // Temp: 11-bit signed value; for 35 °C → (35 - 23) * 64 = 768.
    acc.inject_temp_11bit(768);

    const auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    constexpr double kAccLsbMs2 = kAccelRange24G_GPerLsb * kGToMs2;
    constexpr double kGyroLsbRads = kGyroRange2000Dps_DpsPerLsb * kDpsToRad;
    EXPECT_NEAR(s.accel_m_s2[0], kAxLsb * kAccLsbMs2, kAccLsbMs2);   // ±1 LSB
    EXPECT_NEAR(s.accel_m_s2[1], kAyLsb * kAccLsbMs2, kAccLsbMs2);
    EXPECT_NEAR(s.accel_m_s2[2], kAzLsb * kAccLsbMs2, kAccLsbMs2);
    EXPECT_NEAR(s.gyro_rad_s[0], kGxLsb * kGyroLsbRads, kGyroLsbRads);
    EXPECT_NEAR(s.gyro_rad_s[1], kGyLsb * kGyroLsbRads, kGyroLsbRads);
    EXPECT_NEAR(s.gyro_rad_s[2], kGzLsb * kGyroLsbRads, kGyroLsbRads);
    EXPECT_NEAR(s.temperature_c, 35.0, 0.1);
    EXPECT_EQ(s.sample_count, 1u);
}

TEST(Bmi088Driver, ReadIncrementsSampleCount) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_EQ(drv.read().sample_count, 1u);
    EXPECT_EQ(drv.read().sample_count, 2u);
    EXPECT_EQ(drv.read().sample_count, 3u);
}

TEST(Bmi088Driver, ReadAccelBusErrorPropagates) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    acc.force_bus_error(true);
    const auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_GE(drv.counters().accel_reads_failed, 1u);
}

TEST(Bmi088Driver, ReadGyroBusErrorPropagates) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    gyr.force_bus_error(true);
    const auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_GE(drv.counters().gyro_reads_failed, 1u);
}

TEST(Bmi088Driver, ReadBeforeInitReturnsNotInitialized) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_EQ(drv.read().status, HalStatus::NOT_INITIALIZED);
}

// ─────────────────────────────────────────────────────────────────────
// SPI dummy-byte quirk — accel reads must skip 1 byte; gyro must not.
// We verify this by inspecting the raw register values returned.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, AccelReadSkipsDummyByte) {
    AccelMock acc; GyroMock gyr;
    acc.set_reg(reg_addr(accel::Register::ACC_RANGE), 0xAB);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    // The first ACC_CHIP_ID read in probe_accel() is a dummy; the second
    // returns the real value. The accel read protocol implicit in
    // register_read_accel() must already account for the per-transaction
    // dummy byte.
    EXPECT_EQ(drv.register_read_accel(accel::Register::ACC_RANGE), 0xAB);
}

TEST(Bmi088Driver, GyroReadHasNoDummyByte) {
    AccelMock acc; GyroMock gyr;
    gyr.set_reg(reg_addr(gyro::Register::GYRO_RANGE), 0x02);
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    EXPECT_EQ(drv.register_read_gyro(gyro::Register::GYRO_RANGE), 0x02);
}

// ─────────────────────────────────────────────────────────────────────
// Pure helpers.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, CombineLeMatchesLittleEndian) {
    EXPECT_EQ(Bmi088Driver::combine_le(0x34, 0x12), 0x1234);
    EXPECT_EQ(Bmi088Driver::combine_le(0xFF, 0xFF), -1);
    EXPECT_EQ(Bmi088Driver::combine_le(0x00, 0x80), INT16_MIN);
    EXPECT_EQ(Bmi088Driver::combine_le(0xFF, 0x7F), INT16_MAX);
}

TEST(Bmi088Driver, AccelRawToMs2MatchesDatasheet) {
    // 1365 LSB ≈ 1 g (matching ±24 g full-scale).
    EXPECT_NEAR(Bmi088Driver::accel_raw_to_ms2(1365), 9.80665, 0.01);
    EXPECT_NEAR(Bmi088Driver::accel_raw_to_ms2(-1365), -9.80665, 0.01);
    EXPECT_DOUBLE_EQ(Bmi088Driver::accel_raw_to_ms2(0), 0.0);
}

TEST(Bmi088Driver, GyroRawToRadSMatchesDatasheet) {
    // 1638 LSB ≈ 100 dps ≈ 1.745 rad/s (±2000 dps full-scale).
    EXPECT_NEAR(Bmi088Driver::gyro_raw_to_rad_s(1638), 1.745, 0.001);
    EXPECT_DOUBLE_EQ(Bmi088Driver::gyro_raw_to_rad_s(0), 0.0);
}

// ─────────────────────────────────────────────────────────────────────
// CS discipline — both buses get CS toggles during init.
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi088Driver, BothBusesAssertCsDuringInit) {
    AccelMock acc; GyroMock gyr;
    Bmi088Config cfg{}; cfg.accel_spi = &acc; cfg.gyro_spi = &gyr;
    Bmi088Driver drv(cfg);
    ASSERT_EQ(drv.init(), HalStatus::OK);
    EXPECT_GT(acc.cs_assertions(), 0u);
    EXPECT_GT(gyr.cs_assertions(), 0u);
}
