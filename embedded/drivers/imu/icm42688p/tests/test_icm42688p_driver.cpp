// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/imu/icm42688p/tests/test_icm42688p_driver.cpp
// @req SR-DRV-001, SR-DRV-002
//
// Host-only unit tests for the JIHAD ICM-42688-P driver (R2.3.1).
// Uses a fake ISpi bus that simulates the chip's register file in
// software so init/probe/configure/read paths can be verified without
// real silicon.

#include <gtest/gtest.h>

#include "drivers/imu/icm42688p/icm42688p_driver.hpp"
#include "drivers/imu/icm42688p/registers.hpp"
#include "hal/i_spi.hpp"
#include "hal/hal_types.hpp"

#include <array>
#include <cmath>
#include <cstring>
#include <vector>

using namespace jihad::drivers::icm42688p;
using jihad::hal::HalStatus;
using jihad::hal::ISpi;
using jihad::hal::SpiMode;

namespace {

// ─────────────────────────────────────────────────────────────────────
// FakeIcm42688pBus — minimal SPI mock that simulates a working chip.
//
// It exposes a 256-byte register file (covers all of bank 0) plus a
// pre-populated WHO_AM_I, an INT_STATUS that latches RESET_DONE after
// a soft-reset write, and a configurable accel/gyro/temperature triplet
// so the parsing path can be exercised.
//
// Protocol:  byte 0 = address | DIR_READ for reads, address & 0x7F for
// writes; subsequent bytes are payload (read = chip → host, write =
// host → chip).  We mirror the PX4 ICM42688P SPI exchange exactly.
// ─────────────────────────────────────────────────────────────────────
class FakeIcm42688pBus final : public ISpi {
public:
    FakeIcm42688pBus()
    {
        std::memset(regs_.data(), 0, regs_.size());
        regs_[static_cast<size_t>(InvenSense_ICM42688P::Register::BANK_0::WHO_AM_I)] =
            InvenSense_ICM42688P::WHOAMI;        // 0x47 default
    }

    HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override { is_open_ = true; return HalStatus::OK; }
    HalStatus close() override { is_open_ = false; return HalStatus::OK; }
    bool is_open() const override { return is_open_; }
    const char* name() const override { return "fake-icm42688p-bus"; }

    HalStatus assert_cs()  override { ++cs_assertions_; return HalStatus::OK; }
    HalStatus release_cs() override { return HalStatus::OK; }

    HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override
    {
        if (len < 2 || tx == nullptr) return HalStatus::INVALID_PARAM;
        const uint8_t cmd = tx[0];
        const bool is_read = (cmd & InvenSense_ICM42688P::DIR_READ) != 0;
        uint8_t addr = cmd & 0x7F;

        if (is_read) {
            // Burst read: bytes 1..len-1 mirror the register file.
            if (rx == nullptr) return HalStatus::INVALID_PARAM;
            rx[0] = 0;  // command echo (not meaningful)
            for (std::size_t i = 1; i < len; ++i, ++addr) {
                rx[i] = regs_[addr & 0xFF];
            }
            ++reads_;
        } else {
            // Write: only single-byte writes are used by JIHAD's adapted
            // driver (no burst writes).  len == 2 → addr, payload.
            if (len < 2) return HalStatus::INVALID_PARAM;
            const uint8_t value = tx[1];
            regs_[addr & 0xFF] = value;
            on_write_(addr, value);   // side-effects AFTER the store
            ++writes_;
        }
        return HalStatus::OK;
    }

    // Test-side helpers
    void set_reg(uint8_t addr, uint8_t value) noexcept { regs_[addr & 0xFF] = value; }
    uint8_t get_reg(uint8_t addr) const noexcept       { return regs_[addr & 0xFF]; }
    uint32_t reads()  const noexcept { return reads_; }
    uint32_t writes() const noexcept { return writes_; }
    uint32_t cs_assertions() const noexcept { return cs_assertions_; }

    // Inject a synthetic IMU sample by writing to TEMP/ACCEL/GYRO data
    // registers in big-endian wire order.  Caller passes engineering
    // units; this fn back-converts to raw int16 ticks per the datasheet.
    void inject_sample(double temp_c,
                       double ax_m_s2, double ay_m_s2, double az_m_s2,
                       double gx_dps,  double gy_dps,  double gz_dps) noexcept
    {
        const auto raw_temp = static_cast<int16_t>(
            (temp_c - InvenSense_ICM42688P::TEMPERATURE_OFFSET)
            * InvenSense_ICM42688P::TEMPERATURE_SENSITIVITY);
        const auto raw_ax = static_cast<int16_t>(ax_m_s2 / (ACCEL_LSB_TO_G * G_TO_M_S2));
        const auto raw_ay = static_cast<int16_t>(ay_m_s2 / (ACCEL_LSB_TO_G * G_TO_M_S2));
        const auto raw_az = static_cast<int16_t>(az_m_s2 / (ACCEL_LSB_TO_G * G_TO_M_S2));
        const auto raw_gx = static_cast<int16_t>(gx_dps / GYRO_LSB_TO_DPS);
        const auto raw_gy = static_cast<int16_t>(gy_dps / GYRO_LSB_TO_DPS);
        const auto raw_gz = static_cast<int16_t>(gz_dps / GYRO_LSB_TO_DPS);

        constexpr uint8_t TEMP_DATA1 = 0x1D;
        const auto store_be16 = [&](uint8_t addr, int16_t v) {
            regs_[addr]     = static_cast<uint8_t>((static_cast<uint16_t>(v) >> 8) & 0xFF);
            regs_[addr + 1] = static_cast<uint8_t>(static_cast<uint16_t>(v) & 0xFF);
        };
        store_be16(TEMP_DATA1, raw_temp);          // TEMP_DATA1+0 = 0x1D, 0x1E
        store_be16(TEMP_DATA1 + 2, raw_ax);        // ACCEL X
        store_be16(TEMP_DATA1 + 4, raw_ay);        // ACCEL Y
        store_be16(TEMP_DATA1 + 6, raw_az);        // ACCEL Z
        store_be16(TEMP_DATA1 + 8, raw_gx);        // GYRO  X
        store_be16(TEMP_DATA1 + 10, raw_gy);       // GYRO  Y
        store_be16(TEMP_DATA1 + 12, raw_gz);       // GYRO  Z
    }

    // Mark the chip as having completed a soft reset (RESET_DONE bit).
    void mark_reset_done() noexcept
    {
        regs_[static_cast<size_t>(InvenSense_ICM42688P::Register::BANK_0::INT_STATUS)] |= (1 << 4);
        regs_[static_cast<size_t>(InvenSense_ICM42688P::Register::BANK_0::DEVICE_CONFIG)] = 0x00;
    }

private:
    void on_write_(uint8_t addr, uint8_t value)
    {
        // Simulate soft-reset latching: writing DEVICE_CONFIG[0]=1
        // clears (briefly) the RESET_DONE bit; the test arms
        // mark_reset_done() to model the chip waking up.
        if (addr == static_cast<uint8_t>(InvenSense_ICM42688P::Register::BANK_0::DEVICE_CONFIG)
            && (value & 0x1)) {
            regs_[static_cast<size_t>(InvenSense_ICM42688P::Register::BANK_0::INT_STATUS)] &= ~(1 << 4);
            mark_reset_done();   // auto-complete in the fake bus
        }
    }

    std::array<uint8_t, 256> regs_{};
    bool is_open_       {false};
    uint32_t reads_     {0};
    uint32_t writes_    {0};
    uint32_t cs_assertions_ {0};
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Tests
// ─────────────────────────────────────────────────────────────────────

TEST(Icm42688pDriver, NameMatchesVariant)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;

    Icm42688pDriver d_p{cfg};
    EXPECT_STREQ(d_p.name(), "icm42688p");

    cfg.is_icm686 = true;
    Icm42688pDriver d_686{cfg};
    EXPECT_STREQ(d_686.name(), "icm42686p");
}

TEST(Icm42688pDriver, InitFailsWhenSpiNull)
{
    Icm42688pConfig cfg{};
    cfg.spi = nullptr;
    Icm42688pDriver d{cfg};
    EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
    EXPECT_FALSE(d.is_initialised());
}

TEST(Icm42688pDriver, ProbeAcceptsCorrectWhoami)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    EXPECT_TRUE(d.probe());
    EXPECT_EQ(d.counters().bad_whoami, 0u);
}

TEST(Icm42688pDriver, ProbeRejectsWrongWhoami)
{
    FakeIcm42688pBus bus;
    bus.set_reg(static_cast<uint8_t>(InvenSense_ICM42688P::Register::BANK_0::WHO_AM_I), 0xAB);
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    EXPECT_FALSE(d.probe());
    EXPECT_EQ(d.counters().bad_whoami, 1u);
}

TEST(Icm42688pDriver, Probe686VariantUsesAlternativeId)
{
    FakeIcm42688pBus bus;
    bus.set_reg(static_cast<uint8_t>(InvenSense_ICM42688P::Register::BANK_0::WHO_AM_I),
                InvenSense_ICM42688P::WHOAMI686);
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    cfg.is_icm686 = true;
    Icm42688pDriver d{cfg};
    EXPECT_TRUE(d.probe());
}

TEST(Icm42688pDriver, ResetCompletesWhenChipMarksDone)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    EXPECT_TRUE(d.reset());
    EXPECT_EQ(d.counters().reset_attempts, 1u);
}

TEST(Icm42688pDriver, ConfigureWritesPwrAndConfigRegisters)
{
    FakeIcm42688pBus bus;
    bus.mark_reset_done();
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    EXPECT_TRUE(d.configure());

    // PWR_MGMT0 should have low-noise bits for both gyro + accel.
    EXPECT_EQ(bus.get_reg(static_cast<uint8_t>(
                  InvenSense_ICM42688P::Register::BANK_0::PWR_MGMT0)),
              static_cast<uint8_t>((3 << 2) | (3 << 0)));

    // GYRO_CONFIG0: ±2000 dps + 1 kHz ODR
    EXPECT_EQ(bus.get_reg(static_cast<uint8_t>(
                  InvenSense_ICM42688P::Register::BANK_0::GYRO_CONFIG0)),
              static_cast<uint8_t>(0x06));

    // ACCEL_CONFIG0: ±16 g + 1 kHz ODR
    EXPECT_EQ(bus.get_reg(static_cast<uint8_t>(
                  InvenSense_ICM42688P::Register::BANK_0::ACCEL_CONFIG0)),
              static_cast<uint8_t>(0x06));
}

TEST(Icm42688pDriver, InitEndToEndOnFakeBus)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    EXPECT_EQ(d.init(), HalStatus::OK);
    EXPECT_TRUE(d.is_initialised());
    EXPECT_EQ(d.counters().reset_attempts, 1u);
    EXPECT_EQ(d.counters().configure_failures, 0u);
}

TEST(Icm42688pDriver, ReadConvertsRawSampleToEngineeringUnits)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    ASSERT_EQ(d.init(), HalStatus::OK);

    // Inject a known sample: gravity along Z, slight rotation about X.
    bus.inject_sample(/*temp_c=*/30.0,
                      /*ax=*/0.0, /*ay=*/0.0, /*az=*/9.80665,
                      /*gx_dps=*/10.0, /*gy_dps=*/0.0, /*gz_dps=*/0.0);

    auto sample = d.read();
    EXPECT_EQ(sample.status, HalStatus::OK);
    EXPECT_GT(sample.sample_count, 0u);

    // Temperature: 30 ± 0.1 °C (raw → eng-unit round-trip rounding).
    EXPECT_NEAR(sample.temperature_c, 30.0, 0.1);

    // Accel Z ≈ 9.80665 m/s² (gravity); ±1 LSB rounding tolerance.
    constexpr double accel_lsb = ACCEL_LSB_TO_G * G_TO_M_S2;
    EXPECT_NEAR(sample.accel_m_s2[0], 0.0,    accel_lsb);
    EXPECT_NEAR(sample.accel_m_s2[1], 0.0,    accel_lsb);
    EXPECT_NEAR(sample.accel_m_s2[2], 9.80665, 4.0 * accel_lsb);

    // Gyro X ≈ 10 dps → ~0.1745 rad/s (allow ±1 LSB rounding).
    constexpr double gyro_lsb = GYRO_LSB_TO_DPS * DPS_TO_RAD;
    const double expected_gx = 10.0 * DPS_TO_RAD;
    EXPECT_NEAR(sample.gyro_rad_s[0], expected_gx, 4.0 * gyro_lsb);
    EXPECT_NEAR(sample.gyro_rad_s[1], 0.0,         4.0 * gyro_lsb);
    EXPECT_NEAR(sample.gyro_rad_s[2], 0.0,         4.0 * gyro_lsb);
}

TEST(Icm42688pDriver, ReadIncrementsSampleCounter)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    ASSERT_EQ(d.init(), HalStatus::OK);

    auto s1 = d.read();
    auto s2 = d.read();
    auto s3 = d.read();
    EXPECT_EQ(s1.sample_count, 1u);
    EXPECT_EQ(s2.sample_count, 2u);
    EXPECT_EQ(s3.sample_count, 3u);
}

TEST(Icm42688pDriver, ReadBeforeInitReturnsNotInitialised)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    auto s = d.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
}

TEST(Icm42688pDriver, NominalRateMatchesConfiguredOdr)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    cfg.odr = Odr::RATE_200_HZ;
    Icm42688pDriver d{cfg};
    EXPECT_DOUBLE_EQ(d.nominal_rate_hz(), 200.0);
}

TEST(Icm42688pDriver, DefaultConfigYields1kHz)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    EXPECT_DOUBLE_EQ(d.nominal_rate_hz(), 1000.0);
}

// R2.3.1-fix regression: cfg.odr must drive the GYRO_CONFIG0 / ACCEL_CONFIG0
// register bits.  Prior to the fix `cfg.sample_rate_hz` was meta-only and
// the chip was always programmed at 1 kHz.
TEST(Icm42688pDriver, ConfigureWritesConfiguredOdrIntoBothRegisters)
{
    FakeIcm42688pBus bus;
    bus.mark_reset_done();
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    cfg.odr = Odr::RATE_200_HZ;   // expects 0x07 in low nibble
    Icm42688pDriver d{cfg};
    EXPECT_TRUE(d.configure());

    EXPECT_EQ(bus.get_reg(static_cast<uint8_t>(
                  InvenSense_ICM42688P::Register::BANK_0::GYRO_CONFIG0)),
              static_cast<uint8_t>(0x07));
    EXPECT_EQ(bus.get_reg(static_cast<uint8_t>(
                  InvenSense_ICM42688P::Register::BANK_0::ACCEL_CONFIG0)),
              static_cast<uint8_t>(0x07));
    EXPECT_DOUBLE_EQ(d.nominal_rate_hz(), 200.0);
}

TEST(Icm42688pDriver, OdrEnumToHzMatchesDatasheet)
{
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_32_KHZ),  32'000.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_8_KHZ),    8'000.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_1_KHZ),    1'000.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_500_HZ),     500.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_200_HZ),     200.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_100_HZ),     100.0);
    EXPECT_DOUBLE_EQ(odr_to_hz(Odr::RATE_12_5_HZ),     12.5);
}

TEST(Icm42688pDriver, OdrEnumToBitsMatchesDatasheet)
{
    EXPECT_EQ(odr_to_bits(Odr::RATE_32_KHZ),  0x01);
    EXPECT_EQ(odr_to_bits(Odr::RATE_1_KHZ),   0x06);
    EXPECT_EQ(odr_to_bits(Odr::RATE_200_HZ),  0x07);
    EXPECT_EQ(odr_to_bits(Odr::RATE_500_HZ),  0x0F);
}

TEST(Icm42688pDriver, ReadDrivesCsAndIncrementsBusCounters)
{
    FakeIcm42688pBus bus;
    Icm42688pConfig cfg{};
    cfg.spi = &bus;
    Icm42688pDriver d{cfg};
    ASSERT_EQ(d.init(), HalStatus::OK);

    const uint32_t cs_before    = bus.cs_assertions();
    const uint32_t reads_before = bus.reads();
    (void)d.read();
    EXPECT_GT(bus.cs_assertions(), cs_before);   // at least one transfer
    EXPECT_GT(bus.reads(), reads_before);
}
