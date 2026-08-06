// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/storage/fm25v05/fm25v05_driver.cpp
// @req SR-DRV-FRAM-001
//
// Re-authored from the in-house badr3-h753 flight firmware
// (.../Core/Src/FM25V05.cpp). Silicon opcodes transcribed as facts; the
// blocking HAL_SPI_* calls with ignored return codes are replaced by the
// checked ISpi transport (assert_cs → transfer → release_cs), every
// status is propagated (Rule #13), and CS is always released even on a
// mid-transaction fault. See header for full provenance.

#include "fm25v05_driver.hpp"

namespace jihad::drivers::fm25v05 {

using jihad::hal::HalStatus;
using jihad::hal::ISpi;

namespace {

// CS-framed transaction: send `cmd_len` command bytes, then (optionally)
// clock `data_len` bytes IN to dst. CS is released unconditionally so a
// transport fault never strands the bus asserted.
HalStatus cmd_then_read(ISpi& bus, const uint8_t* cmd, std::size_t cmd_len,
                        uint8_t* dst, std::size_t data_len) noexcept {
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(cmd, nullptr, cmd_len);
    }
    if (rc == HalStatus::OK && data_len > 0) {
        rc = bus.transfer(nullptr, dst, data_len);
    }
    const HalStatus rc_release = bus.release_cs();
    return (rc != HalStatus::OK) ? rc : rc_release;
}

// CS-framed transaction: send `cmd_len` command bytes, then (optionally)
// clock `data_len` bytes OUT from src.
HalStatus cmd_then_write(ISpi& bus, const uint8_t* cmd, std::size_t cmd_len,
                         const uint8_t* src, std::size_t data_len) noexcept {
    HalStatus rc = bus.assert_cs();
    if (rc == HalStatus::OK) {
        rc = bus.transfer(cmd, nullptr, cmd_len);
    }
    if (rc == HalStatus::OK && data_len > 0) {
        rc = bus.transfer(src, nullptr, data_len);
    }
    const HalStatus rc_release = bus.release_cs();
    return (rc != HalStatus::OK) ? rc : rc_release;
}

// Build a {opcode, addr_hi, addr_lo} 16-bit-address command frame.
void build_addr_cmd(uint8_t* cmd3, Opcode op, uint32_t address) noexcept {
    cmd3[0] = static_cast<uint8_t>(op);
    cmd3[1] = static_cast<uint8_t>((address >> 8) & 0xFF);
    cmd3[2] = static_cast<uint8_t>(address & 0xFF);
}

}  // namespace

void delay_us_noop(uint32_t /*microseconds*/, void * /*user*/) noexcept {}

// ─── Construction ────────────────────────────────────────────────────
Fm25v05Driver::Fm25v05Driver(const Fm25v05Config& cfg) noexcept : cfg_(cfg) {
    if (cfg_.delay_us == nullptr) {
        cfg_.delay_us = &delay_us_noop;
    }
}

const char* Fm25v05Driver::name() const { return "fm25v05"; }

// ─── Opcode-only command (WREN / WRDI / SLEEP) ───────────────────────
HalStatus Fm25v05Driver::command_(Opcode op) noexcept {
    if (cfg_.spi == nullptr) return HalStatus::NOT_INITIALIZED;
    const uint8_t byte = static_cast<uint8_t>(op);
    return cmd_then_write(*cfg_.spi, &byte, 1, nullptr, 0);
}

HalStatus Fm25v05Driver::write_enable()  noexcept { return command_(Opcode::WREN); }
HalStatus Fm25v05Driver::write_disable() noexcept { return command_(Opcode::WRDI); }
HalStatus Fm25v05Driver::sleep()         noexcept { return command_(Opcode::SLEEP); }

// ─── Status register ─────────────────────────────────────────────────
HalStatus Fm25v05Driver::read_status(uint8_t* out_status) noexcept {
    if (cfg_.spi == nullptr) return HalStatus::NOT_INITIALIZED;
    if (out_status == nullptr) return HalStatus::INVALID_PARAM;
    const uint8_t cmd = static_cast<uint8_t>(Opcode::RDSR);
    return cmd_then_read(*cfg_.spi, &cmd, 1, out_status, 1);
}

// ─── Device ID (9 bytes, opcode 0x9F) ────────────────────────────────
HalStatus Fm25v05Driver::read_device_id(uint8_t* out_id9) noexcept {
    if (cfg_.spi == nullptr) return HalStatus::NOT_INITIALIZED;
    if (out_id9 == nullptr) return HalStatus::INVALID_PARAM;
    const uint8_t cmd = static_cast<uint8_t>(Opcode::RDID);
    return cmd_then_read(*cfg_.spi, &cmd, 1, out_id9, kDeviceIdBytes);
}

// ─── Wake from sleep (CS toggle + tREC recovery) ─────────────────────
HalStatus Fm25v05Driver::wake() noexcept {
    if (cfg_.spi == nullptr) return HalStatus::NOT_INITIALIZED;
    HalStatus rc = cfg_.spi->assert_cs();
    const HalStatus rc_release = cfg_.spi->release_cs();
    if (rc == HalStatus::OK) rc = rc_release;
    cfg_.delay_us(kSleepRecoveryUs, cfg_.delay_user);
    return rc;
}

// ─── Non-destructive presence + bus self-test (WEL toggle) ───────────
// WREN must set the write-enable latch; WRDI must clear it. Proving both
// transitions confirms the device answers AND the bus carries data, with
// zero writes to the memory array.
bool Fm25v05Driver::probe() noexcept {
    if (cfg_.spi == nullptr) return false;

    uint8_t status_after_wren = 0;
    uint8_t status_after_wrdi = 0;

    if (write_enable() != HalStatus::OK)                 { ++counters_.probe_failures; return false; }
    if (read_status(&status_after_wren) != HalStatus::OK){ ++counters_.probe_failures; return false; }
    if (write_disable() != HalStatus::OK)                { ++counters_.probe_failures; return false; }
    if (read_status(&status_after_wrdi) != HalStatus::OK){ ++counters_.probe_failures; return false; }

    const bool wel_set_then_clear =
        ((status_after_wren & kStatusWEL) != 0) &&
        ((status_after_wrdi & kStatusWEL) == 0);
    if (!wel_set_then_clear) ++counters_.probe_failures;
    return wel_set_then_clear;
}

// ─── Bring-up ────────────────────────────────────────────────────────
HalStatus Fm25v05Driver::init() {
    initialised_     = false;
    manufacturer_id_ = 0;
    counters_        = Fm25v05Counters{};

    if (cfg_.spi == nullptr) return HalStatus::NOT_INITIALIZED;

    if (!probe()) return HalStatus::DEVICE_ABSENT;

    // Read the 9-byte JEDEC ID for diagnostics. The leading bytes are
    // continuation codes (0x7F); the first non-0x7F byte is the
    // manufacturer ID. Cypress/Ramtron = 0xC2. Mismatch is recorded as a
    // soft counter, not a hard failure — the WEL toggle already proved
    // presence, and the product/density bytes are device-reported (not
    // asserted against fabricated constants, Rule #36).
    uint8_t id[kDeviceIdBytes] = {0};
    if (read_device_id(id) == HalStatus::OK) {
        for (uint32_t i = 0; i < kDeviceIdBytes; ++i) {
            if (id[i] != kJedecContinuation) {
                manufacturer_id_ = id[i];
                break;
            }
        }
        if (manufacturer_id_ != kManufacturerCypress) {
            ++counters_.bad_manufacturer;
        }
    }

    initialised_ = true;
    return HalStatus::OK;
}

// ─── Raw read ────────────────────────────────────────────────────────
HalStatus Fm25v05Driver::read(uint32_t address, uint8_t* dst, uint32_t length) {
    if (!initialised_)        return HalStatus::NOT_INITIALIZED;
    if (dst == nullptr)       return HalStatus::INVALID_PARAM;
    if (length == 0)          return HalStatus::OK;
    // Overflow-safe bound: address + length must stay within capacity.
    if (address > kCapacityBytes || length > kCapacityBytes - address) {
        return HalStatus::INVALID_PARAM;
    }

    uint8_t cmd[3];
    build_addr_cmd(cmd, Opcode::READ, address);
    const HalStatus rc = cmd_then_read(*cfg_.spi, cmd, sizeof(cmd), dst, length);
    if (rc == HalStatus::OK) ++counters_.reads_ok; else ++counters_.reads_failed;
    return rc;
}

// ─── Raw write ───────────────────────────────────────────────────────
HalStatus Fm25v05Driver::write(uint32_t address, const uint8_t* src, uint32_t length) {
    if (!initialised_)        return HalStatus::NOT_INITIALIZED;
    if (src == nullptr)       return HalStatus::INVALID_PARAM;
    if (length == 0)          return HalStatus::OK;
    if (address > kCapacityBytes || length > kCapacityBytes - address) {
        return HalStatus::INVALID_PARAM;
    }

    // Each write needs a fresh WREN (the WEL self-clears after every
    // WRITE), issued as its own CS frame before the WRITE.
    HalStatus rc = write_enable();
    if (rc != HalStatus::OK) { ++counters_.writes_failed; return rc; }

    uint8_t cmd[3];
    build_addr_cmd(cmd, Opcode::WRITE, address);
    rc = cmd_then_write(*cfg_.spi, cmd, sizeof(cmd), src, length);
    if (rc == HalStatus::OK) ++counters_.writes_ok; else ++counters_.writes_failed;
    return rc;
}

}  // namespace jihad::drivers::fm25v05
