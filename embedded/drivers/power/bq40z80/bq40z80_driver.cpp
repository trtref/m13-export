// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/bq40z80/bq40z80_driver.cpp
// @req SR-DRV-BMS-001
// J-R2.4.4 — see header for design notes.

#include "bq40z80_driver.hpp"

#include <cstring>

namespace jihad::drivers::bq40z80 {

namespace {

// SBS uses **little-endian** wire format for word commands (datasheet
// §7.3.1 + SBS rev 1.1 §5.1). The `i_i2c::read_register()` returns the
// raw byte stream so we just unswap.
inline uint16_t read_le16(const uint8_t buf[2]) noexcept {
    return le16_to_host(buf[0], buf[1]);
}

}  // namespace

Bq40z80Driver::Bq40z80Driver(jihad::hal::II2c* bus, Bq40z80Config cfg) noexcept
    : bus_(bus), cfg_(cfg) {
    if (cfg_.pack_name == nullptr) {
        cfg_.pack_name = "bq40z80";
    }
    // Clamp cells to the supported range.
    if (cfg_.cells == 0)            cfg_.cells = 1;
    if (cfg_.cells > 4)             cfg_.cells = 4;
}

// ─────────────────────────────────────────────────────────────────────
// Word-level SBS reads.
// ─────────────────────────────────────────────────────────────────────
jihad::hal::HalStatus Bq40z80Driver::read_word(SbsCmd c,
                                                uint16_t& out_value) noexcept {
    if (bus_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
    uint8_t buf[2] = {0, 0};
    const auto st = bus_->read_register(cmd(c), buf, sizeof(buf));
    if (st != jihad::hal::HalStatus::OK) {
        counters_.bus_errors += 1;
        return st;
    }
    out_value = read_le16(buf);
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus Bq40z80Driver::mfg_access(uint16_t subcmd,
                                                 uint16_t& out_value) noexcept {
    if (bus_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
    // Two-step round-trip per TRM §12: write the subcommand to MAC,
    // read back the 16-bit response.
    uint8_t tx[2] = {0, 0};
    host_to_le16(subcmd, tx);
    auto st = bus_->write_register(cmd(SbsCmd::MANUFACTURER_ACCESS),
                                   tx, sizeof(tx));
    if (st != jihad::hal::HalStatus::OK) {
        counters_.bus_errors += 1;
        return st;
    }

    uint8_t rx[2] = {0, 0};
    st = bus_->read_register(cmd(SbsCmd::MANUFACTURER_ACCESS), rx, sizeof(rx));
    if (st != jihad::hal::HalStatus::OK) {
        counters_.bus_errors += 1;
        return st;
    }
    out_value = read_le16(rx);
    return jihad::hal::HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// Probe: optional DeviceType check.
// ─────────────────────────────────────────────────────────────────────
jihad::hal::HalStatus Bq40z80Driver::probe_() {
    if (cfg_.skip_device_type_check) {
        // Caller asked us not to require BQ40Z80; we still want
        // *some* liveness check, so issue a single SBS read on
        // VOLTAGE — it's the most universally implemented register.
        uint16_t v_unused = 0;
        return read_word(SbsCmd::VOLTAGE, v_unused);
    }

    uint16_t dev = 0;
    auto st = mfg_access(kMfgAccDeviceType, dev);
    if (st != jihad::hal::HalStatus::OK) return st;
    if (dev != kDeviceTypeBq40z80) {
        counters_.device_mismatch += 1;
        device_type_ = dev;
        return jihad::hal::HalStatus::DEVICE_ABSENT;
    }
    device_type_ = dev;
    return jihad::hal::HalStatus::OK;
}

jihad::hal::HalStatus Bq40z80Driver::init() {
    if (bus_ == nullptr) return jihad::hal::HalStatus::NOT_INITIALIZED;
    if (!bus_->is_open())  return jihad::hal::HalStatus::NOT_INITIALIZED;

    auto st = bus_->set_slave(cfg_.i2c_address);
    if (st != jihad::hal::HalStatus::OK) return st;

    st = probe_();
    if (st != jihad::hal::HalStatus::OK) return st;

    ready_ = true;
    return jihad::hal::HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// Sample read. Each sub-read is best-effort: if a single command
// fails we keep its previous value but mark the sample with the
// most-severe status seen across all sub-reads.
// ─────────────────────────────────────────────────────────────────────
jihad::hal::HalStatus Bq40z80Driver::try_read_word_(SbsCmd c,
                                                    uint16_t& out_value) noexcept {
    const auto st = read_word(c, out_value);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.partial_reads += 1;
    }
    return st;
}

jihad::hal::BatterySample Bq40z80Driver::read() {
    if (!ready_ || bus_ == nullptr) {
        counters_.reads_failed += 1;
        auto s = last_sample_;
        s.status = jihad::hal::HalStatus::NOT_INITIALIZED;
        return s;
    }

    auto st = bus_->set_slave(cfg_.i2c_address);
    if (st != jihad::hal::HalStatus::OK) {
        counters_.reads_failed += 1;
        auto s = last_sample_;
        s.status = st;
        return s;
    }

    // The BatterySample we'll publish.
    jihad::hal::BatterySample sample{};
    sample.cells  = cfg_.cells;
    sample.status = jihad::hal::HalStatus::OK;

    auto worst_status = jihad::hal::HalStatus::OK;
    auto note = [&worst_status](jihad::hal::HalStatus s) {
        if (s != jihad::hal::HalStatus::OK &&
            worst_status == jihad::hal::HalStatus::OK) {
            worst_status = s;
        }
    };

    // ── Pack-level vitals ──────────────────────────────────────────
    uint16_t voltage_mv = 0;
    note(try_read_word_(SbsCmd::VOLTAGE, voltage_mv));
    sample.voltage_pack_v = static_cast<double>(voltage_mv) * kVoltLsbV;

    uint16_t current_raw = 0;
    if (try_read_word_(SbsCmd::CURRENT, current_raw) != jihad::hal::HalStatus::OK) {
        note(jihad::hal::HalStatus::TIMEOUT);
    } else {
        // SBS Current() is signed 16-bit — sign-extend.
        const int16_t signed_ma = static_cast<int16_t>(current_raw);
        sample.current_a = static_cast<double>(signed_ma) * kCurrentLsbA;
    }

    uint16_t temp_raw = 0;
    note(try_read_word_(SbsCmd::TEMPERATURE, temp_raw));
    sample.temperature_c = temperature_to_c(temp_raw);

    // ── State of charge / health ──────────────────────────────────
    uint16_t soc = 0;
    note(try_read_word_(SbsCmd::RELATIVE_STATE_OF_CHARGE, soc));
    sample.soc_percent = static_cast<double>(soc);

    uint16_t soh = 0;
    note(try_read_word_(SbsCmd::STATE_OF_HEALTH, soh));
    sample.soh_percent = static_cast<double>(soh);

    uint16_t remaining_mah = 0;
    note(try_read_word_(SbsCmd::REMAINING_CAPACITY, remaining_mah));
    sample.remaining_mah = static_cast<double>(remaining_mah);

    uint16_t fcc_mah = 0;
    note(try_read_word_(SbsCmd::FULL_CHARGE_CAPACITY, fcc_mah));
    sample.full_capacity_mah = static_cast<double>(fcc_mah);

    uint16_t cycle = 0;
    note(try_read_word_(SbsCmd::CYCLE_COUNT, cycle));
    sample.cycle_count = cycle;

    // ── Per-cell voltages ─────────────────────────────────────────
    // Cells are addressed in the 0x3C..0x3F range (4 → 1).
    const SbsCmd cell_cmds[4] = {
        SbsCmd::CELL_VOLTAGE_1,
        SbsCmd::CELL_VOLTAGE_2,
        SbsCmd::CELL_VOLTAGE_3,
        SbsCmd::CELL_VOLTAGE_4,
    };
    for (uint8_t i = 0; i < 4; ++i) {
        if (i >= cfg_.cells) {
            sample.cell_voltage_v[i] = 0.0;
            continue;
        }
        uint16_t cell_mv = 0;
        if (try_read_word_(cell_cmds[i], cell_mv) == jihad::hal::HalStatus::OK) {
            sample.cell_voltage_v[i] = static_cast<double>(cell_mv) * kCellVoltLsbV;
        } else {
            note(jihad::hal::HalStatus::TIMEOUT);
            sample.cell_voltage_v[i] = last_sample_.cell_voltage_v[i];
        }
    }

    // ── Status flags ──────────────────────────────────────────────
    uint16_t status_flags = 0;
    note(try_read_word_(SbsCmd::BATTERY_STATUS, status_flags));
    sample.battery_status = status_flags;

    sample.timestamp_us = (cfg_.clock_us != nullptr) ? cfg_.clock_us() : 0u;
    sample.status       = worst_status;

    if (worst_status == jihad::hal::HalStatus::OK) {
        counters_.reads_ok += 1;
    } else {
        counters_.reads_failed += 1;
    }

    last_sample_ = sample;
    return sample;
}

}  // namespace jihad::drivers::bq40z80
