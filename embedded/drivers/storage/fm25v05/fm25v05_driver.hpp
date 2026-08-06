// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/storage/fm25v05/fm25v05_driver.hpp
// @req SR-DRV-FRAM-001, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD FM25V05 serial F-RAM driver — IStorage implementation.
//
// Sensor:  Cypress / Infineon FM25V05 — 512 Kbit (64 KB) ferroelectric
//          RAM over SPI. Byte-writable, no erase cycle, ~10^14 write
//          endurance, instantaneous (bus-speed) persistence. On
//          badr3-h753 it backs the non-volatile config / calibration
//          store (SPI5, CS = PG7).
// Bus:     SPI Mode 0, MSB-first, ≤ 40 MHz. One `ISpi` instance, soft-NSS
//          via assert_cs/release_cs. The driver never touches a GPIO
//          directly — the BSP wires CS into the ISpi (same convention as
//          the BMI088 SPI driver).
// Probe:   Non-destructive WEL-toggle functional self-test (WREN sets
//          the write-enable latch, WRDI clears it). This proves both
//          device presence and a working bus WITHOUT writing to the
//          memory array. RDID (0x9F) is read for diagnostics; the
//          manufacturer byte (Cypress 0xC2) is checked softly (counter,
//          not a hard gate) — product/density bytes are device-reported
//          and not asserted against fabricated constants (Rule #36).
//
// Provenance: re-authored from the in-house badr3-h753 flight firmware
//   (.../Core/Src/FM25V05.cpp) — silicon opcodes + the structured-record
//   layout are transcribed, the code is JIHAD-authored. The native
//   firmware's blocking HAL_SPI calls + ignored return codes are
//   replaced by the checked ISpi transport (Rule #13) and the unbounded
//   record scan is bounded (Rule #26). The CRC-checked key/value layer
//   lives in ../record_store.hpp (device-agnostic, Rule #23).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstddef>
#include <cstdint>

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_spi.hpp"
#include "../../../hal/i_storage.hpp"

namespace jihad::drivers::fm25v05 {

// Delay hook — same convention as the IMU drivers (BSP injects a real
// busy-wait; tests pass a no-op).
using DelayUsCallback = void (*)(uint32_t microseconds, void *user) noexcept;
void delay_us_noop(uint32_t microseconds, void *user) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Operational counters — POD, telemetry-friendly. init() resets them.
// ─────────────────────────────────────────────────────────────────────
struct Fm25v05Counters {
    uint32_t reads_ok          {0};
    uint32_t reads_failed      {0};
    uint32_t writes_ok         {0};
    uint32_t writes_failed     {0};
    uint32_t probe_failures    {0};
    uint32_t bad_manufacturer  {0};   // RDID manufacturer != Cypress 0xC2
};

// ─────────────────────────────────────────────────────────────────────
// Configuration. The caller owns the ISpi (configured Mode 0, ≤ 40 MHz,
// soft-NSS) and keeps it alive for the driver's lifetime.
// ─────────────────────────────────────────────────────────────────────
struct Fm25v05Config {
    jihad::hal::ISpi* spi      {nullptr};
    DelayUsCallback   delay_us {&delay_us_noop};
    void*             delay_user {nullptr};
};

// ─────────────────────────────────────────────────────────────────────
// Fm25v05Driver — concrete IStorage backed by one SPI HAL instance.
// ─────────────────────────────────────────────────────────────────────
class Fm25v05Driver : public jihad::hal::IStorage {
public:
    explicit Fm25v05Driver(const Fm25v05Config& cfg) noexcept;
    ~Fm25v05Driver() override = default;

    // IStorage contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::HalStatus read(uint32_t address, uint8_t* dst, uint32_t length) override;
    jihad::hal::HalStatus write(uint32_t address, const uint8_t* src, uint32_t length) override;
    uint32_t              capacity_bytes() const override { return kCapacityBytes; }
    const char*           name() const override;

    // Device-level operations — public for tests + bench tools.
    jihad::hal::HalStatus write_enable() noexcept;
    jihad::hal::HalStatus write_disable() noexcept;
    jihad::hal::HalStatus read_status(uint8_t* out_status) noexcept;
    jihad::hal::HalStatus read_device_id(uint8_t* out_id9) noexcept;  // 9 bytes
    jihad::hal::HalStatus sleep() noexcept;
    jihad::hal::HalStatus wake() noexcept;

    // Non-destructive presence + bus self-test (WEL set/clear toggle).
    bool probe() noexcept;

    // Telemetry helpers.
    const Fm25v05Counters& counters() const noexcept { return counters_; }
    bool    is_initialised()   const noexcept { return initialised_; }
    uint8_t manufacturer_id()  const noexcept { return manufacturer_id_; }

private:
    // One CS-framed opcode-only command (WREN / WRDI / SLEEP).
    jihad::hal::HalStatus command_(Opcode op) noexcept;

    Fm25v05Config   cfg_;
    bool            initialised_     {false};
    uint8_t         manufacturer_id_ {0};
    Fm25v05Counters counters_        {};
};

}  // namespace jihad::drivers::fm25v05
