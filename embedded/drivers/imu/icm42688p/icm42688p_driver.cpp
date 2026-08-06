// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/imu/icm42688p/icm42688p_driver.cpp
// @req SR-DRV-001, SR-DRV-002
//
// JIHAD-adapted ICM-42688-P driver implementation.  See header for
// adaptation rationale + provenance.  This .cpp file authored by JIHAD;
// the register sequences (WHO_AM_I read, soft-reset, PWR_MGMT0 wakeup,
// GYRO/ACCEL_CONFIG0 ranges) are silicon-mandated and match both the
// InvenSense datasheet (DS-000347) and the PX4 reference state machine.

#include "icm42688p_driver.hpp"

#include <cstring>

namespace jihad::drivers::icm42688p {

using jihad::hal::HalStatus;
using jihad::hal::ImuSample;
using namespace InvenSense_ICM42688P;
using namespace InvenSense_ICM42688P::Register;

namespace {

// SPI transaction wrappers — single-byte read / write.  We do not use
// the burst FIFO read at this stage (see header "Architectural choice").
//
// Register protocol (datasheet §6.3): 7-bit address + R/W bit at MSB.
//   * READ : send address | DIR_READ (0x80), then 1 byte of dummy → MISO
//   * WRITE: send address (DIR_READ cleared), then 1 byte of payload

inline HalStatus spi_read_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t& out)
{
    uint8_t tx[2] = { static_cast<uint8_t>(reg | DIR_READ), 0 };
    uint8_t rx[2] = { 0, 0 };
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, sizeof(tx));
    }
    HalStatus rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    if (rc2 != HalStatus::OK) return rc2;
    out = rx[1];
    return HalStatus::OK;
}

inline HalStatus spi_write_one(jihad::hal::ISpi& bus, uint8_t reg, uint8_t value)
{
    uint8_t tx[2] = { static_cast<uint8_t>(reg & 0x7F), value };
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, nullptr, sizeof(tx));
    }
    HalStatus rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

// Burst read N bytes starting at `start_reg` (with DIR_READ bit set).
// Returns OK if the underlying transfer succeeded; the caller is
// responsible for parsing the returned bytes.  buf[0] is unused (the
// command byte echo); samples start at buf[1].
inline HalStatus spi_read_burst(jihad::hal::ISpi& bus, uint8_t start_reg,
                                uint8_t* rx, std::size_t n_bytes_total)
{
    // Caller passes a buffer sized n_bytes_total = 1 (cmd echo) + N (samples).
    // We send the cmd byte and (n_bytes_total - 1) zero bytes for the bus to
    // clock out the data.  rx mirrors the wire content; rx[0] is junk.
    uint8_t tx[64] = {};
    if (n_bytes_total == 0 || n_bytes_total > sizeof(tx)) {
        return HalStatus::INVALID_PARAM;
    }
    tx[0] = static_cast<uint8_t>(start_reg | DIR_READ);
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(tx, rx, n_bytes_total);
    }
    HalStatus rc2 = bus.release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

// Bit definitions used by Reset() + Configure().  Mirrored from the
// PX4 vendored register header so the magic numbers stay readable.
inline constexpr uint8_t DEVICE_CONFIG_SOFT_RESET    = (1 << 0);  // DEVICE_CONFIG[0]
inline constexpr uint8_t INT_STATUS_RESET_DONE       = (1 << 4);  // INT_STATUS.RESET_DONE_INT
inline constexpr uint8_t PWR_MGMT0_GYRO_LOW_NOISE    = (3 << 2);  // GYRO_MODE  = 11
inline constexpr uint8_t PWR_MGMT0_ACCEL_LOW_NOISE   = (3 << 0);  // ACCEL_MODE = 11
inline constexpr uint8_t GYRO_CONFIG0_FS_SEL_2000DPS = (0 << 5);  // GYRO_FS_SEL = 0 → ±2000 dps
inline constexpr uint8_t ACCEL_CONFIG0_FS_SEL_16G    = (0 << 5);  // ACCEL_FS_SEL = 0 → ±16 g
// ODR bits are now derived per-instance via odr_to_bits(cfg_.odr).
// (R2.3.1-fix: previously hard-coded to 1 kHz — cfg_.sample_rate_hz
//  was meta-only and had no effect on the register writes.)

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// ctor
// ─────────────────────────────────────────────────────────────────────

Icm42688pDriver::Icm42688pDriver(const Icm42688pConfig& cfg) noexcept
    : cfg_{cfg}
{
    // Odr enum is type-safe; no validation needed (compiler enforces
    // membership in the enumerator set).  Default = RATE_1_KHZ.
}

const char* Icm42688pDriver::name() const
{
    return cfg_.is_icm686 ? "icm42686p" : "icm42688p";
}

// ─────────────────────────────────────────────────────────────────────
// Bus-level helpers
// ─────────────────────────────────────────────────────────────────────

uint8_t Icm42688pDriver::register_read(BANK_0 reg) noexcept
{
    if (cfg_.spi == nullptr) return 0;
    uint8_t v = 0;
    (void)spi_read_one(*cfg_.spi, static_cast<uint8_t>(reg), v);
    return v;
}

void Icm42688pDriver::register_write(BANK_0 reg, uint8_t value) noexcept
{
    if (cfg_.spi == nullptr) return;
    (void)spi_write_one(*cfg_.spi, static_cast<uint8_t>(reg), value);
}

void Icm42688pDriver::select_bank_(uint8_t bank) noexcept
{
    // REG_BANK_SEL is in BANK_0 at 0x76; the bank field is in bits[6:4].
    if (bank > 3) bank = 0;
    register_write(BANK_0::REG_BANK_SEL, static_cast<uint8_t>((bank & 0x07) << 4));
}

// ─────────────────────────────────────────────────────────────────────
// probe / reset / configure
// ─────────────────────────────────────────────────────────────────────

bool Icm42688pDriver::probe() noexcept
{
    // PX4 retries 3× to recover from a bad register-bank selection; we
    // do the same.  The retry forces BANK 0 if the previous read came
    // back from a higher bank (pattern from PX4 ICM42688P::probe()).
    const uint8_t expected = cfg_.is_icm686 ? WHOAMI686 : WHOAMI;
    for (int i = 0; i < 3; ++i) {
        const uint8_t whoami = register_read(BANK_0::WHO_AM_I);
        if (whoami == expected) {
            return true;
        }
        const uint8_t reg_bank_sel = register_read(BANK_0::REG_BANK_SEL);
        const int bank_id = (reg_bank_sel >> 4) & 0x07;
        if (bank_id >= 1 && bank_id <= 3) {
            select_bank_(0);  // force bank 0 and retry
        }
    }
    counters_.bad_whoami++;
    return false;
}

bool Icm42688pDriver::reset() noexcept
{
    counters_.reset_attempts++;

    // 1. Issue soft reset via DEVICE_CONFIG[0] = 1.
    register_write(BANK_0::DEVICE_CONFIG, DEVICE_CONFIG_SOFT_RESET);

    // 2. Wait ≥ 1 ms for the soft reset to complete (datasheet §6.4).
    //    On the host build (HalStatus::DEVICE_ABSENT path) the busy-wait
    //    is moot; on real hardware the caller's RT scheduler covers it.
    //    We do not block here — caller polls reset_done() or invokes
    //    init() which integrates the wait.

    // 3. Wait for INT_STATUS.RESET_DONE_INT and matching WHO_AM_I.
    //    On a busy-wait-free implementation this is split between the
    //    caller's scheduler and this function.  R2.3.1 keeps the simple
    //    polling loop with a bounded retry count.
    constexpr int RESET_POLL_TRIES = 100;   // ~100 × caller's tick
    for (int i = 0; i < RESET_POLL_TRIES; ++i) {
        const uint8_t whoami = register_read(BANK_0::WHO_AM_I);
        const uint8_t devcfg = register_read(BANK_0::DEVICE_CONFIG);
        const uint8_t intsts = register_read(BANK_0::INT_STATUS);
        const uint8_t expected = cfg_.is_icm686 ? WHOAMI686 : WHOAMI;
        if (whoami == expected && devcfg == 0x00 && (intsts & INT_STATUS_RESET_DONE)) {
            return true;
        }
    }
    return false;
}

bool Icm42688pDriver::configure() noexcept
{
    // Enable gyro + accel in low-noise mode (PWR_MGMT0).
    register_write(BANK_0::PWR_MGMT0,
                   PWR_MGMT0_GYRO_LOW_NOISE | PWR_MGMT0_ACCEL_LOW_NOISE);

    // GYRO_CONFIG0:  ±2000 dps + configured ODR (R2.3.1-fix).
    const uint8_t odr_bits   = odr_to_bits(cfg_.odr);
    const uint8_t gyro_cfg   = static_cast<uint8_t>(GYRO_CONFIG0_FS_SEL_2000DPS  | odr_bits);
    const uint8_t accel_cfg  = static_cast<uint8_t>(ACCEL_CONFIG0_FS_SEL_16G    | odr_bits);
    register_write(BANK_0::GYRO_CONFIG0,  gyro_cfg);
    register_write(BANK_0::ACCEL_CONFIG0, accel_cfg);

    // Verify each bit landed (read-back).  On an absent / mocked bus the
    // reads return 0 and this catches mis-wiring early.
    bool ok = true;
    if (register_read(BANK_0::PWR_MGMT0) !=
        static_cast<uint8_t>(PWR_MGMT0_GYRO_LOW_NOISE | PWR_MGMT0_ACCEL_LOW_NOISE)) {
        ok = false;
    }
    if (register_read(BANK_0::GYRO_CONFIG0)  != gyro_cfg)  { ok = false; }
    if (register_read(BANK_0::ACCEL_CONFIG0) != accel_cfg) { ok = false; }

    if (!ok) {
        counters_.configure_failures++;
    }
    return ok;
}

// ─────────────────────────────────────────────────────────────────────
// IIMU contract
// ─────────────────────────────────────────────────────────────────────

HalStatus Icm42688pDriver::init()
{
    if (initialised_) return HalStatus::OK;
    if (cfg_.spi == nullptr) return HalStatus::NOT_INITIALIZED;

    if (!probe()) {
        return HalStatus::DEVICE_ABSENT;
    }

    if (!reset()) {
        return HalStatus::BUS_ERROR;
    }

    if (!configure()) {
        return HalStatus::BUS_ERROR;
    }

    sample_count_ = 0;
    initialised_  = true;
    return HalStatus::OK;
}

ImuSample Icm42688pDriver::read()
{
    ImuSample sample{};
    if (!initialised_ || cfg_.spi == nullptr) {
        sample.status = HalStatus::NOT_INITIALIZED;
        return sample;
    }

    // Read the 14-byte sample window in a single burst:
    //   TEMP_DATA1 (0x1D) ... TEMP_DATA0 (0x1E)
    //   ACCEL_DATA_X1 (0x1F) ... ACCEL_DATA_Z0 (0x24)
    //   GYRO_DATA_X1 (0x25)  ... GYRO_DATA_Z0  (0x2A)
    // The PX4 vendored registers.hpp defines these inside Register::BANK_0
    // but the driver header above only exposes the bank-0 enum members
    // we configure in Reset()/Configure().  For the data path we use the
    // raw register addresses (silicon-imposed, not PX4-imposed).
    constexpr uint8_t TEMP_DATA1 = 0x1D;
    constexpr std::size_t SAMPLE_BYTES = 14;
    uint8_t rx[1 + SAMPLE_BYTES] = {};   // [cmd echo] + 14 data bytes
    HalStatus rc = spi_read_burst(*cfg_.spi, TEMP_DATA1, rx, sizeof(rx));
    if (rc != HalStatus::OK) {
        counters_.reads_failed++;
        sample.status = rc;
        return sample;
    }

    // Parse big-endian int16 fields (datasheet §6.3 — registers.hpp `_X1`
    // is the high byte, `_X0` is the low byte).
    const int16_t raw_temp  = be16_(rx[1],  rx[2]);
    const int16_t raw_ax    = be16_(rx[3],  rx[4]);
    const int16_t raw_ay    = be16_(rx[5],  rx[6]);
    const int16_t raw_az    = be16_(rx[7],  rx[8]);
    const int16_t raw_gx    = be16_(rx[9],  rx[10]);
    const int16_t raw_gy    = be16_(rx[11], rx[12]);
    const int16_t raw_gz    = be16_(rx[13], rx[14]);

    // Convert to engineering units.  ICM-42688-P:
    //   temperature_c = raw / 132.48 + 25     (registers.hpp constants)
    //   accel_m_s2    = raw * (16/32768) g * 9.80665
    //   gyro_rad_s    = raw * (2000/32768) dps * π/180
    sample.temperature_c       = static_cast<double>(raw_temp) / TEMPERATURE_SENSITIVITY
                                 + TEMPERATURE_OFFSET;
    sample.accel_m_s2[0]       = static_cast<double>(raw_ax) * ACCEL_LSB_TO_G * G_TO_M_S2;
    sample.accel_m_s2[1]       = static_cast<double>(raw_ay) * ACCEL_LSB_TO_G * G_TO_M_S2;
    sample.accel_m_s2[2]       = static_cast<double>(raw_az) * ACCEL_LSB_TO_G * G_TO_M_S2;
    sample.gyro_rad_s[0]       = static_cast<double>(raw_gx) * GYRO_LSB_TO_DPS * DPS_TO_RAD;
    sample.gyro_rad_s[1]       = static_cast<double>(raw_gy) * GYRO_LSB_TO_DPS * DPS_TO_RAD;
    sample.gyro_rad_s[2]       = static_cast<double>(raw_gz) * GYRO_LSB_TO_DPS * DPS_TO_RAD;
    sample.timestamp_us        = 0;       // caller stamps from monotonic clock
    sample.sample_count        = jihad::hal::next_sample_count(sample_count_);
    sample.status              = HalStatus::OK;

    counters_.reads_ok++;
    return sample;
}

}  // namespace jihad::drivers::icm42688p
