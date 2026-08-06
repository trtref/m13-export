// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/imu/bmi270/tests/test_bmi270_driver.cpp
// @req SR-DRV-001, SR-DRV-002, SR-DRV-IMU-BMI270-001
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the BMI270 single-chip IMU driver (J-R2.3.X-bmi270).
//
// A mock SPI bus (`Bmi270Mock`) simulates the chip's behaviour:
//   * CHIP_ID pre-loaded to 0x24.
//   * SPI reads return rx[0]=cmd echo, rx[1]=dummy, rx[2..]=register data
//     (datasheet §3.3.1 dummy-byte quirk).
//   * CMD = 0xB6 acts as soft-reset.
//   * INIT_DATA burst writes record the streamed config blob.
//   * INTERNAL_STATUS.init_ok is settable by the test to simulate the
//     ~150 ms blob-load wait.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/imu/bmi270/bmi270_driver.hpp"
#include "drivers/imu/bmi270/registers.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_spi.hpp"

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

using namespace jihad::drivers::bmi270;
using jihad::hal::HalStatus;
using jihad::hal::ISpi;
using jihad::hal::SpiMode;

namespace {

// ─────────────────────────────────────────────────────────────────────
// Bmi270Mock — SPI slave that simulates BMI270.
// ─────────────────────────────────────────────────────────────────────
class Bmi270Mock final : public ISpi {
public:
    Bmi270Mock() {
        std::memset(regs_.data(), 0, regs_.size());
        regs_[static_cast<size_t>(Register::CHIP_ID)] = kChipId;
        // PX4 default after soft reset:
        //   ACC_RANGE = 0 (= acc_range_2g), GYR_RANGE = 0 (= gyr_range_2000_dps).
        regs_[static_cast<size_t>(Register::ACC_RANGE)] = 0;
        regs_[static_cast<size_t>(Register::GYR_RANGE)] = 0;
    }

    HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override {
        is_open_ = true; return HalStatus::OK;
    }
    HalStatus close() override { is_open_ = false; return HalStatus::OK; }
    bool is_open() const override { return is_open_; }
    const char* name() const override { return "bmi270-mock"; }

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
            rx[0] = 0;            // cmd echo (junk)
            if (len >= 2) rx[1] = 0;   // dummy byte
            for (std::size_t i = 2; i < len; ++i, ++addr) {
                rx[i] = regs_[addr & 0xFF];
            }
            ++reads_;
        } else {
            // First payload byte at tx[1]. INIT_DATA bursts can be many bytes.
            const uint8_t reg_addr = addr;
            if (reg_addr == static_cast<uint8_t>(Register::INIT_DATA)) {
                for (std::size_t i = 1; i < len; ++i) {
                    blob_received_.push_back(tx[i]);
                }
                ++init_data_bursts_;
            } else {
                // Standard single-byte write at tx[1].
                const uint8_t value = tx[1];
                regs_[reg_addr & 0xFF] = value;
                on_write_(reg_addr, value);
            }
            ++writes_;
        }
        return HalStatus::OK;
    }

    void    set_reg(Register r, uint8_t value) noexcept {
        regs_[static_cast<size_t>(r)] = value;
    }
    uint8_t get_reg(Register r) const noexcept {
        return regs_[static_cast<size_t>(r)];
    }
    void    force_bus_error(bool v) { force_bus_error_ = v; }
    uint32_t reads()  const noexcept { return reads_; }
    uint32_t writes() const noexcept { return writes_; }
    uint32_t cs_assertions() const noexcept { return cs_assertions_; }
    uint32_t init_data_bursts() const noexcept { return init_data_bursts_; }
    const std::vector<uint8_t>& blob_received() const noexcept { return blob_received_; }

    // Set the device-side response to "init_ok" + clear the cleared bits.
    void mark_init_ok() { regs_[static_cast<size_t>(Register::INTERNAL_STATUS)] = init_ok; }
    void mark_init_error() {
        regs_[static_cast<size_t>(Register::INTERNAL_STATUS)] = message_init_err;
    }

private:
    void on_write_(uint8_t addr, uint8_t value) {
        // CMD = 0xB6 → soft reset: clear PWR_CTRL, INT pins, ranges, INTERNAL_STATUS.
        if (addr == static_cast<uint8_t>(Register::CMD) && value == cmd_softreset) {
            regs_[static_cast<size_t>(Register::PWR_CTRL)] = 0;
            regs_[static_cast<size_t>(Register::INT1_IO_CTRL)] = 0;
            regs_[static_cast<size_t>(Register::INT_MAP_DATA)] = 0;
            regs_[static_cast<size_t>(Register::INTERNAL_STATUS)] = 0;
            regs_[static_cast<size_t>(Register::ACC_RANGE)] = 0;
            regs_[static_cast<size_t>(Register::GYR_RANGE)] = 0;
            // Optionally re-arm init_ok via the "device retains config across
            // reset" path for end-to-end init tests.
            if (init_ok_after_reset_) {
                regs_[static_cast<size_t>(Register::INTERNAL_STATUS)] = init_ok;
            }
        }
        // Auto-mark init_ok when the firmware closes the INIT_CTRL window
        // (write of 0x01). Mirrors the real device's behaviour: once the
        // blob is fully streamed and INIT_CTRL latches, the chip raises
        // INTERNAL_STATUS.init_ok within ~150 ms.
        if (addr == static_cast<uint8_t>(Register::INIT_CTRL) && value == 0x01 &&
            auto_init_ok_on_close_) {
            regs_[static_cast<size_t>(Register::INTERNAL_STATUS)] = init_ok;
        }
    }

    std::array<uint8_t, 256> regs_;
    std::vector<uint8_t>     blob_received_;
    uint32_t reads_                {0};
    uint32_t writes_               {0};
    uint32_t cs_assertions_        {0};
    uint32_t init_data_bursts_     {0};
    bool     is_open_              {false};
    bool     force_bus_error_      {false};

public:
    bool     init_ok_after_reset_  {false};
    bool     auto_init_ok_on_close_{false};
};

// Test-instrumented blob — 16 bytes for fast tests.
const uint8_t kFixtureBlob[16] = {
    0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
    0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F,
};

// Spy delay callback — verify init() actually waits.
uint64_t g_delay_total_us = 0;
void spy_delay(uint32_t us) { g_delay_total_us += us; }

Bmi270Config make_cfg(Bmi270Mock& mock,
                     const uint8_t* blob = kFixtureBlob,
                     std::size_t blob_size = sizeof(kFixtureBlob),
                     std::size_t chunk = 8) {
    Bmi270Config cfg{};
    cfg.spi = &mock;
    cfg.config_blob = blob;
    cfg.config_blob_size = blob_size;
    cfg.delay_us = &spy_delay;
    cfg.blob_chunk_size = chunk;
    return cfg;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction + identity
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, NameIsBmi270) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_STREQ(drv.name(), "bmi270");
    EXPECT_DOUBLE_EQ(drv.nominal_rate_hz(), 1000.0);
}

TEST(Bmi270Driver, InitFailsOnNullSpi) {
    Bmi270Config cfg{};
    Bmi270Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Bmi270Driver, ReadBeforeInitReturnsNotInitialized) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::NOT_INITIALIZED);
}

// ─────────────────────────────────────────────────────────────────────
// Probe
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, ProbeAcceptsCorrectChipId) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.probe());
    EXPECT_EQ(drv.counters().bad_chip_id, 0u);
}

TEST(Bmi270Driver, ProbeRejectsWrongChipId) {
    Bmi270Mock m;
    m.set_reg(Register::CHIP_ID, 0xAB);
    Bmi270Driver drv(make_cfg(m));
    EXPECT_FALSE(drv.probe());
    EXPECT_EQ(drv.counters().bad_chip_id, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Soft reset + SPI mode
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, SoftResetWritesCommand) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    g_delay_total_us = 0;
    EXPECT_TRUE(drv.soft_reset());
    EXPECT_EQ(drv.counters().reset_attempts, 1u);
    EXPECT_GE(g_delay_total_us, kSoftResetDelayUs);
}

TEST(Bmi270Driver, EnableSpiModeReadsChipIdRegister) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    const auto reads_before = m.reads();
    EXPECT_TRUE(drv.enable_spi_mode());
    EXPECT_EQ(m.reads(), reads_before + 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Config blob load
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, LoadConfigBlobStreamsAllBytes) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m, kFixtureBlob, sizeof(kFixtureBlob), /*chunk=*/8));
    EXPECT_TRUE(drv.load_config_blob());
    ASSERT_EQ(m.blob_received().size(), sizeof(kFixtureBlob));
    for (std::size_t i = 0; i < sizeof(kFixtureBlob); ++i) {
        EXPECT_EQ(m.blob_received()[i], kFixtureBlob[i]) << "byte " << i;
    }
    EXPECT_EQ(drv.counters().config_blob_loads, 1u);
    EXPECT_EQ(drv.counters().blob_write_chunks, 2u);   // 16 bytes / 8 per chunk
}

TEST(Bmi270Driver, LoadConfigBlobUsesSmallerChunks) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m, kFixtureBlob, sizeof(kFixtureBlob), /*chunk=*/4));
    EXPECT_TRUE(drv.load_config_blob());
    EXPECT_EQ(drv.counters().blob_write_chunks, 4u);   // 16 / 4
}

TEST(Bmi270Driver, LoadConfigBlobOpensAndClosesInitWindow) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.load_config_blob());
    // INIT_CTRL should be 0x01 (window closed → device armed).
    EXPECT_EQ(m.get_reg(Register::INIT_CTRL), 0x01);
}

TEST(Bmi270Driver, LoadConfigBlobFailsOnNullBlob) {
    Bmi270Mock m;
    Bmi270Config cfg = make_cfg(m);
    cfg.config_blob = nullptr;
    cfg.config_blob_size = 0;
    Bmi270Driver drv(cfg);
    EXPECT_FALSE(drv.load_config_blob());
    EXPECT_EQ(drv.counters().configure_failures, 1u);
}

TEST(Bmi270Driver, LoadConfigBlobSkipsIfAlreadyInitialised) {
    Bmi270Mock m;
    m.mark_init_ok();
    Bmi270Config cfg = make_cfg(m);
    cfg.skip_blob_if_already_initialised = true;
    Bmi270Driver drv(cfg);
    EXPECT_TRUE(drv.load_config_blob());
    EXPECT_EQ(drv.counters().config_blob_loads, 0u);
    EXPECT_TRUE(m.blob_received().empty());
}

TEST(Bmi270Driver, LoadConfigBlobDisablesAdvPwrSave) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.load_config_blob());
    EXPECT_EQ(m.get_reg(Register::PWR_CONF), 0x00);
}

// ─────────────────────────────────────────────────────────────────────
// init_ok wait
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, WaitForInitOkReturnsTrueOnFlag) {
    Bmi270Mock m;
    m.mark_init_ok();
    Bmi270Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.wait_for_init_ok());
    EXPECT_EQ(drv.counters().init_timeout, 0u);
}

TEST(Bmi270Driver, WaitForInitOkTimesOutWhenFlagNeverSet) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    g_delay_total_us = 0;
    EXPECT_FALSE(drv.wait_for_init_ok());
    EXPECT_EQ(drv.counters().init_timeout, 1u);
    EXPECT_GE(g_delay_total_us, kInitDoneTimeoutUs);
}

// ─────────────────────────────────────────────────────────────────────
// Range / power configuration
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, ConfigurePwrAndRangesSetsRegistersFromCookbook) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.configure_pwr_and_ranges());
    EXPECT_EQ(m.get_reg(Register::ACC_RANGE), acc_range_8g);
    EXPECT_EQ(m.get_reg(Register::ACC_CONF),
              static_cast<uint8_t>(acc_bwp_Normal | acc_odr_1600));
    EXPECT_EQ(m.get_reg(Register::GYR_RANGE), gyr_range_2000_dps);
    EXPECT_EQ(m.get_reg(Register::PWR_CTRL),
              static_cast<uint8_t>(acc_en | gyr_en | temp_en));
}

TEST(Bmi270Driver, ConfigureInterruptsMapsDrdyToInt1) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_TRUE(drv.configure_interrupts());
    EXPECT_EQ(m.get_reg(Register::INT_MAP_DATA),
              static_cast<uint8_t>(int1_drdy));
    EXPECT_EQ(m.get_reg(Register::INT1_IO_CTRL),
              static_cast<uint8_t>(int1_out));
}

// ─────────────────────────────────────────────────────────────────────
// End-to-end init()
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, InitHappyPathReturnsOk) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_EQ(drv.init(), HalStatus::OK);
    EXPECT_TRUE(drv.is_initialised());
    EXPECT_EQ(drv.counters().config_blob_loads, 1u);
}

TEST(Bmi270Driver, InitFailsDeviceAbsentOnBadChipId) {
    Bmi270Mock m;
    m.set_reg(Register::CHIP_ID, 0x99);
    m.auto_init_ok_on_close_ = true;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Bmi270Driver, InitTimesOutIfDeviceNeverReportsInitOk) {
    Bmi270Mock m;
    Bmi270Driver drv(make_cfg(m));
    EXPECT_EQ(drv.init(), HalStatus::TIMEOUT);
    EXPECT_FALSE(drv.is_initialised());
}

TEST(Bmi270Driver, InitFailsBusErrorOnNullBlob) {
    Bmi270Mock m;
    Bmi270Config cfg = make_cfg(m);
    cfg.config_blob = nullptr;
    cfg.config_blob_size = 0;
    Bmi270Driver drv(cfg);
    EXPECT_EQ(drv.init(), HalStatus::BUS_ERROR);
}

// ─────────────────────────────────────────────────────────────────────
// Sample reads
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Driver, ReadReturnsZeroSampleWhenRegistersZero) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    Bmi270Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::OK);
    EXPECT_DOUBLE_EQ(s.accel_m_s2[0], 0.0);
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[0],  0.0);
    EXPECT_EQ(s.sample_count, 1u);
}

TEST(Bmi270Driver, ReadConvertsAccelFromRawLittleEndian) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    // ACC_X = +16384 → mid of ±8g range → +4g → +4·9.80665 m/s²
    m.set_reg(Register::ACC_X_LSB,  0x00);
    m.set_reg(static_cast<Register>(static_cast<uint8_t>(Register::ACC_X_LSB) + 1), 0x40);
    Bmi270Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    auto s = drv.read();
    EXPECT_NEAR(s.accel_m_s2[0], 4.0 * kGToMs2, 1e-3);
}

TEST(Bmi270Driver, ReadConvertsGyroFromRawLittleEndian) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    // GYR_X = +16384 → +1000 dps → +1000 · π/180 rad/s
    m.set_reg(Register::GYR_X_LSB,  0x00);
    m.set_reg(static_cast<Register>(static_cast<uint8_t>(Register::GYR_X_LSB) + 1), 0x40);
    Bmi270Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    auto s = drv.read();
    EXPECT_NEAR(s.gyro_rad_s[0], 1000.0 * kDpsToRad, 1e-3);
}

TEST(Bmi270Driver, ReadConvertsTemperatureFromRaw) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    // raw = 5120 → 5120/512 = +10 °C above 23 °C offset → 33 °C
    m.set_reg(Register::TEMP_LSB, 0x00);
    m.set_reg(Register::TEMP_MSB, 0x14);    // 0x1400 = 5120
    Bmi270Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    auto s = drv.read();
    EXPECT_NEAR(s.temperature_c, 33.0, 1e-3);
}

TEST(Bmi270Driver, ReadHandlesNegativeAccelTwosComplement) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    // 0x8000 = -32768 → -8g full scale
    m.set_reg(Register::ACC_X_LSB,  0x00);
    m.set_reg(static_cast<Register>(static_cast<uint8_t>(Register::ACC_X_LSB) + 1), 0x80);
    Bmi270Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    auto s = drv.read();
    EXPECT_NEAR(s.accel_m_s2[0], -8.0 * kGToMs2, 1e-3);
}

TEST(Bmi270Driver, ReadIncrementsSampleCounter) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    Bmi270Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    auto a = drv.read();
    auto b = drv.read();
    auto c = drv.read();
    EXPECT_EQ(a.sample_count, 1u);
    EXPECT_EQ(b.sample_count, 2u);
    EXPECT_EQ(c.sample_count, 3u);
}

TEST(Bmi270Driver, ReadReturnsBusErrorOnTransportFailure) {
    Bmi270Mock m;
    m.auto_init_ok_on_close_ = true;
    Bmi270Driver drv(make_cfg(m));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    m.force_bus_error(true);
    auto s = drv.read();
    EXPECT_EQ(s.status, HalStatus::BUS_ERROR);
    EXPECT_GE(drv.counters().reads_failed, 1u);
}

// ─────────────────────────────────────────────────────────────────────
// Static helpers — exercised for ULP determinism
// ─────────────────────────────────────────────────────────────────────
TEST(Bmi270Helpers, CombineLeMatchesLittleEndianTwosComplement) {
    EXPECT_EQ(Bmi270Driver::combine_le(0x00, 0x00), 0);
    EXPECT_EQ(Bmi270Driver::combine_le(0xFF, 0x7F), 32767);
    EXPECT_EQ(Bmi270Driver::combine_le(0x00, 0x80), -32768);
    EXPECT_EQ(Bmi270Driver::combine_le(0x00, 0x40), 16384);
}

TEST(Bmi270Helpers, AccelRawToMs2IsLinear) {
    EXPECT_DOUBLE_EQ(Bmi270Driver::accel_raw_to_ms2(0), 0.0);
    // raw=32767 = 32767/32768 of full scale ⇒ result is short of 8g by
    // one LSB. Compare to the exact LSB-aware expectation.
    const double full_scale = 8.0 * kGToMs2;
    const double one_lsb    = full_scale / 32768.0;
    EXPECT_NEAR(Bmi270Driver::accel_raw_to_ms2(32767),
                 full_scale - one_lsb, 1e-6);
    EXPECT_NEAR(Bmi270Driver::accel_raw_to_ms2(-32768),
                -full_scale, 1e-6);
}

TEST(Bmi270Helpers, GyroRawToRadSIsLinear) {
    EXPECT_DOUBLE_EQ(Bmi270Driver::gyro_raw_to_rad_s(0), 0.0);
    const double full_scale = 2000.0 * kDpsToRad;
    const double one_lsb    = full_scale / 32768.0;
    EXPECT_NEAR(Bmi270Driver::gyro_raw_to_rad_s(32767),
                 full_scale - one_lsb, 1e-6);
    EXPECT_NEAR(Bmi270Driver::gyro_raw_to_rad_s(-32768),
                -full_scale, 1e-6);
}

TEST(Bmi270Helpers, TempRawToCMatchesDatasheet) {
    EXPECT_NEAR(Bmi270Driver::temp_raw_to_c(0),      23.0, 1e-9);
    EXPECT_NEAR(Bmi270Driver::temp_raw_to_c(512),    24.0, 1e-9);
    EXPECT_NEAR(Bmi270Driver::temp_raw_to_c(-512),   22.0, 1e-9);
}
