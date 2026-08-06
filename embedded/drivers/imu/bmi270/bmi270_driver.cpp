// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/bmi270/bmi270_driver.cpp
// @req SR-DRV-001, SR-DRV-002, SR-DRV-IMU-BMI270-001
//
// Adapted from PX4-Autopilot src/drivers/imu/bosch/bmi270/BMI270.cpp
// (BSD-3 © 2022 PX4 Development Team). See header for full provenance.

#include "bmi270_driver.hpp"

#include <cstring>

namespace jihad::drivers::bmi270 {

using jihad::hal::HalStatus;
using jihad::hal::ImuSample;

void delay_us_noop(uint32_t /*microseconds*/) noexcept {}

namespace {

// ─────────────────────────────────────────────────────────────────────
// SPI primitives. BMI270 uses the standard Bosch convention — the
// first byte after the read-command address is a **dummy byte**
// (datasheet §3.3.1 "SPI Read Sequence"). Burst reads emit one dummy
// then N data bytes, so the rx buffer layout is:
//     rx[0] = cmd echo (junk)
//     rx[1] = dummy byte
//     rx[2..1+N] = N data bytes
// Writes do NOT have a dummy byte — address byte then payload byte.
// ─────────────────────────────────────────────────────────────────────
HalStatus spi_read_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t& out) noexcept {
    uint8_t tx[3] { static_cast<uint8_t>(reg | kDirRead), 0, 0 };
    uint8_t rx[3] { 0, 0, 0 };
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, sizeof(tx));
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    if (rc2 != HalStatus::OK) return rc2;
    out = rx[2];   // skip cmd echo + dummy byte
    return HalStatus::OK;
}

HalStatus spi_write_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t value) noexcept {
    uint8_t tx[2] { static_cast<uint8_t>(reg & 0x7F), value };
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, nullptr, sizeof(tx));
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

HalStatus spi_read_burst(jihad::hal::ISpi& bus, uint8_t start_reg,
                         uint8_t* dst, std::size_t n_data_bytes) noexcept {
    // total = 1 cmd + 1 dummy + N data
    const std::size_t total_len = 2 + n_data_bytes;
    if (n_data_bytes == 0 || total_len > 64) {
        return HalStatus::INVALID_PARAM;
    }
    uint8_t tx[64] {};
    uint8_t rx[64] {};
    tx[0] = static_cast<uint8_t>(start_reg | kDirRead);
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, total_len);
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    if (rc2 != HalStatus::OK) return rc2;
    std::memcpy(dst, &rx[2], n_data_bytes);
    return HalStatus::OK;
}

// Write a burst into INIT_DATA: tx[0] = INIT_DATA reg (no DIR_READ),
// followed by N payload bytes. Used during config-blob streaming.
HalStatus spi_write_burst(jihad::hal::ISpi& bus, uint8_t reg,
                          const uint8_t* src, std::size_t n) noexcept {
    if (n == 0 || (n + 1) > 64) {
        return HalStatus::INVALID_PARAM;
    }
    uint8_t tx[64] {};
    tx[0] = static_cast<uint8_t>(reg & 0x7F);
    std::memcpy(&tx[1], src, n);
    auto rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, nullptr, n + 1);
    }
    auto rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
Bmi270Driver::Bmi270Driver(const Bmi270Config& cfg) noexcept : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
    if (cfg_.blob_chunk_size == 0) {
        cfg_.blob_chunk_size = 32;
    }
}

const char* Bmi270Driver::name() const {
    return "bmi270";
}

// ─────────────────────────────────────────────────────────────────────
// Register-level access — public for tests.
// ─────────────────────────────────────────────────────────────────────
uint8_t Bmi270Driver::register_read(Register reg) noexcept {
    if (cfg_.spi == nullptr) return 0;
    uint8_t v = 0;
    auto rc = spi_read_one(*cfg_.spi, static_cast<uint8_t>(reg), v);
    return (rc == HalStatus::OK) ? v : 0;
}

void Bmi270Driver::register_write(Register reg, uint8_t value) noexcept {
    if (cfg_.spi == nullptr) return;
    (void)spi_write_one(*cfg_.spi, static_cast<uint8_t>(reg), value);
}

HalStatus Bmi270Driver::burst_read_(Register start, uint8_t* dst,
                                     std::size_t n_data_bytes) noexcept {
    if (cfg_.spi == nullptr) return HalStatus::NOT_INITIALIZED;
    auto rc = spi_read_burst(*cfg_.spi, static_cast<uint8_t>(start), dst, n_data_bytes);
    if (rc != HalStatus::OK) {
        ++counters_.reads_failed;
    }
    return rc;
}

// ─────────────────────────────────────────────────────────────────────
// High-level steps.
// ─────────────────────────────────────────────────────────────────────
bool Bmi270Driver::probe() noexcept {
    if (cfg_.spi == nullptr) return false;
    uint8_t id = register_read(Register::CHIP_ID);
    if (id != kChipId) {
        ++counters_.bad_chip_id;
        return false;
    }
    return true;
}

bool Bmi270Driver::soft_reset() noexcept {
    ++counters_.reset_attempts;
    register_write(Register::CMD, cmd_softreset);
    cfg_.delay_us(kSoftResetDelayUs);
    return true;
}

bool Bmi270Driver::enable_spi_mode() noexcept {
    // Datasheet §"Interface selection": after power-up or soft reset
    // the chip is in I²C mode by default. Doing a single read of any
    // register latches it into SPI mode. CHIP_ID is the conventional
    // pick because it leaves no state change.
    (void)register_read(Register::CHIP_ID);
    cfg_.delay_us(kSpiEnableDelayUs);
    return true;
}

bool Bmi270Driver::load_config_blob() noexcept {
    if (cfg_.config_blob == nullptr || cfg_.config_blob_size == 0) {
        ++counters_.configure_failures;
        return false;
    }

    if (cfg_.skip_blob_if_already_initialised) {
        const uint8_t st = register_read(Register::INTERNAL_STATUS);
        if ((st & init_ok) != 0) {
            return true;
        }
    }

    // Step 1: disable advanced power save (PX4: pwr_conf = 0x00).
    register_write(Register::PWR_CONF, 0x00);
    cfg_.delay_us(kPwrConfDelayUs);

    // Step 2: open INIT_CTRL window (write 0x00).
    register_write(Register::INIT_CTRL, 0x00);

    // Step 3: stream the blob through INIT_DATA in chunked writes.
    const std::size_t chunk_size = cfg_.blob_chunk_size;
    std::size_t offset = 0;
    while (offset < cfg_.config_blob_size) {
        const std::size_t remaining = cfg_.config_blob_size - offset;
        const std::size_t n = (remaining < chunk_size) ? remaining : chunk_size;

        // PX4 sets INIT_ADDR_{0,1} before each chunk to point at the
        // half-word offset in the device's INIT_DATA window. Address
        // unit is 16-bit words → offset/2.
        const uint16_t word_addr = static_cast<uint16_t>(offset / 2);
        register_write(Register::INIT_ADDR_0, static_cast<uint8_t>(word_addr & 0x0F));
        register_write(Register::INIT_ADDR_1, static_cast<uint8_t>((word_addr >> 4) & 0xFF));

        auto rc = spi_write_burst(*cfg_.spi,
                                  static_cast<uint8_t>(Register::INIT_DATA),
                                  cfg_.config_blob + offset, n);
        if (rc != HalStatus::OK) {
            ++counters_.configure_failures;
            return false;
        }
        ++counters_.blob_write_chunks;
        offset += n;
    }

    // Step 4: close INIT_CTRL window (write 0x01) and arm the
    // device's internal startup sequence.
    register_write(Register::INIT_CTRL, 0x01);

    ++counters_.config_blob_loads;
    return true;
}

bool Bmi270Driver::wait_for_init_ok() noexcept {
    uint32_t elapsed = 0;
    while (elapsed < kInitDoneTimeoutUs) {
        const uint8_t st = register_read(Register::INTERNAL_STATUS);
        if ((st & init_ok) != 0) {
            return true;
        }
        cfg_.delay_us(kInitPollIntervalUs);
        elapsed += kInitPollIntervalUs;
    }
    ++counters_.init_timeout;
    return false;
}

bool Bmi270Driver::configure_pwr_and_ranges() noexcept {
    // Range + ODR cookbook (PX4 defaults).
    register_write(Register::ACC_RANGE, acc_range_8g);
    register_write(Register::ACC_CONF,
                   static_cast<uint8_t>(acc_bwp_Normal | acc_odr_1600));

    register_write(Register::GYR_RANGE, gyr_range_2000_dps);
    register_write(Register::GYR_CONF,
                   static_cast<uint8_t>(gyr_odr_1k6 | gyr_flt_mode_normal |
                                         gyr_noise_hp | gyr_flt_hp));

    // Verify by reading back. (Bosch parts can NACK an OOB value
    // silently — explicit read-back catches that.)
    if (register_read(Register::ACC_RANGE) != static_cast<uint8_t>(acc_range_8g)) {
        ++counters_.configure_failures;
        return false;
    }
    if (register_read(Register::GYR_RANGE) != static_cast<uint8_t>(gyr_range_2000_dps)) {
        ++counters_.configure_failures;
        return false;
    }

    // Enable accel + gyro + temp in PWR_CTRL.
    register_write(Register::PWR_CTRL,
                   static_cast<uint8_t>(acc_en | gyr_en | temp_en));
    cfg_.delay_us(kPwrConfDelayUs);

    return true;
}

bool Bmi270Driver::configure_interrupts() noexcept {
    // PX4 maps drdy to INT1 (active low, push-pull, output enabled).
    register_write(Register::INT1_IO_CTRL,
                   static_cast<uint8_t>(int1_out));
    register_write(Register::INT_MAP_DATA,
                   static_cast<uint8_t>(int1_drdy));
    return true;
}

// ─────────────────────────────────────────────────────────────────────
// IIMU contract — init().
// ─────────────────────────────────────────────────────────────────────
HalStatus Bmi270Driver::init() {
    if (cfg_.spi == nullptr) return HalStatus::INVALID_PARAM;
    initialised_ = false;
    sample_count_ = 0;
    counters_ = Bmi270Counters{};

    if (!soft_reset())                     { return HalStatus::DEVICE_ABSENT; }
    if (!enable_spi_mode())                { return HalStatus::DEVICE_ABSENT; }
    if (!probe())                          { return HalStatus::DEVICE_ABSENT; }

    if (!load_config_blob())               { return HalStatus::BUS_ERROR; }
    if (!wait_for_init_ok())               { return HalStatus::TIMEOUT; }

    if (!configure_pwr_and_ranges())       { return HalStatus::BUS_ERROR; }
    if (!configure_interrupts())           { return HalStatus::BUS_ERROR; }

    initialised_ = true;
    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// IIMU contract — read().
// ─────────────────────────────────────────────────────────────────────
ImuSample Bmi270Driver::read() {
    ImuSample sample{};
    if (!initialised_) {
        sample.status = HalStatus::NOT_INITIALIZED;
        return sample;
    }

    // 12-byte burst from ACC_X_LSB: 6 bytes accel + 6 bytes gyro
    // (BMI270 places gyro registers immediately after accel — addr
    //  0x0C..0x11 = accel X/Y/Z, 0x12..0x17 = gyro X/Y/Z).
    uint8_t data[12] {};
    auto rc = burst_read_(Register::ACC_X_LSB, data, sizeof(data));
    if (rc != HalStatus::OK) {
        sample.status = rc;
        return sample;
    }
    const int16_t ax = combine_le(data[0],  data[1]);
    const int16_t ay = combine_le(data[2],  data[3]);
    const int16_t az = combine_le(data[4],  data[5]);
    const int16_t gx = combine_le(data[6],  data[7]);
    const int16_t gy = combine_le(data[8],  data[9]);
    const int16_t gz = combine_le(data[10], data[11]);

    sample.accel_m_s2 = {
        accel_raw_to_ms2(ax),
        accel_raw_to_ms2(ay),
        accel_raw_to_ms2(az),
    };
    sample.gyro_rad_s = {
        gyro_raw_to_rad_s(gx),
        gyro_raw_to_rad_s(gy),
        gyro_raw_to_rad_s(gz),
    };

    // Temperature — separate 2-byte burst at TEMP_LSB (datasheet
    // §"Temperature data": signed 16-bit, sensitivity 1/512 °C/LSB).
    uint8_t temp_data[2] {};
    auto trc = burst_read_(Register::TEMP_LSB, temp_data, sizeof(temp_data));
    if (trc == HalStatus::OK) {
        const int16_t t = combine_le(temp_data[0], temp_data[1]);
        sample.temperature_c = temp_raw_to_c(t);
    } else {
        sample.temperature_c = 0.0;
    }

    sample.timestamp_us = 0;             // caller-injected when wired into runtime
    sample.sample_count = jihad::hal::next_sample_count(sample_count_);
    sample.status       = HalStatus::OK;
    ++counters_.reads_ok;
    return sample;
}

}  // namespace jihad::drivers::bmi270
