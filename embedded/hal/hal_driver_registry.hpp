/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/hal_driver_registry.hpp — DAL-A Driver Dispatch Table.
// @req SR-HAL-DISP-001  Single source of truth for driver_id → factory.
// @req SR-HAL-DISP-002  BSP-driven HAL construction (no hard-coded make_unique).
// @req SR-HAL-DISP-003  DAL-A: deterministic + audit-logged dispatch.
//
// J-R3.15.7-ext-4 — HAL factory driver dispatch table.
//
// PROBLEM:
//   Before this header, `embedded/{mock,linux,stm32,px4}/<plat>_hal_factory.cpp`
//   each hard-coded `b.imu = std::make_unique<XyzImu>()` for every slot. A
//   BSP change in `embedded/boards/<board>/default.bsp` (the single source
//   of truth for slot ↔ driver assignment) did NOT propagate to the
//   HAL bundle — drivers were chosen by the *platform* factory, not by
//   the *board* manifest.
//
// SOLUTION:
//   * Per-kind type-safe registry of `(driver_id, platform) → factory_fn`.
//   * `build_hal_from_bsp()` iterates the component/peripheral slot arrays
//     supplied by the selected board integration and constructs each HAL
//     pointer via the registry. No `make_unique<>()` is hard-coded in the
//     factory.
//
// DAL CLASSIFICATION (DO-178C):
//   This file is DAL A: a wrong dispatch (e.g. IMU driver registered as
//   GPS) causes a wrong reading on a flight-critical path. The contract
//   enforced here:
//     * No two entries share the same (driver_id, platform, kind).
//     * Per-kind lookups are O(log N) deterministic (sorted vector).
//     * `register_*` rejects null factory pointers AT REGISTRATION TIME.
//     * `create_*` returns nullptr only when the entry truly does not
//       exist — never on silent dispatch failure.
//     * The registry is process-global but the test surface exposes a
//       `reset_for_tests()` hook; flight builds never call it (asserted
//       by a static-init guard in production registration TUs).
//
// REVIEWER NOTE (J-R3.15.7-ext-4):
//   This module requires DAL-A independent reviewer sign-off before any
//   flight binary may consume `build_hal_from_bsp()`. Until that
//   engagement closes, the existing per-platform `create_*_hal()`
//   factories remain the production path. The registry is wired but
//   gated by the `JIHAD_HAL_USE_DISPATCH_TABLE` build flag (OFF by
//   default for flight; ON for the dispatch unit tests).
//
// USE (after reviewer sign-off):
//
//   #include "embedded/hal/hal_driver_registry.hpp"
//   auto& reg = HalDriverRegistry::instance();
//   constexpr std::array pixhawk_component_slots = /* board integration */;
//   constexpr std::array pixhawk_all_slots = /* board integration */;
//   HalBundle b = build_hal_from_bsp(
//       PlatformId::STM32_H7,
//       pixhawk_component_slots,
//       pixhawk_all_slots);

#pragma once

#include <array>
#include <cstddef>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "hal_factory.hpp"   // HalBundle, PlatformId
#include "i_adc.hpp"
#include "i_baro.hpp"
#include "i_can_bus.hpp"
#include "i_comm.hpp"
#include "i_gpio.hpp"
#include "i_gps.hpp"
#include "i_imu.hpp"
#include "i_mag.hpp"
#include "i_motor_esc.hpp"
#include "i_pitot.hpp"
#include "i_pyro.hpp"
#include "i_seeker.hpp"
#include "i_serial.hpp"
#include "i_servo.hpp"
#include "i_spi.hpp"
#include "i_timer.hpp"
#include "i_watchdog.hpp"

namespace jihad::hal {

// ─────────────────────────────────────────────────────────────────────
// Error types — surface dispatch failures explicitly. NEVER silent.
// ─────────────────────────────────────────────────────────────────────

class HalDispatchError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// ─────────────────────────────────────────────────────────────────────
// Slot kinds the registry knows about. Mirrors the HalBundle layout.
// Encoded as `enum class` (not strings) at the API surface for type
// safety; the BSP slot_id → SlotKind mapping is done by `slot_kind_for()`
// inside `hal_driver_registry.cpp`.
// ─────────────────────────────────────────────────────────────────────

enum class SlotKind : uint8_t {
    Imu       = 0,
    Gps       = 1,
    Baro      = 2,
    Mag       = 3,
    Pitot     = 4,
    Seeker    = 5,
    Servo     = 6,
    MotorEsc  = 7,
    Pyro      = 8,
    Telemetry = 9,
    CanBus    = 10,
    Serial    = 11,
    Spi       = 12,
    Gpio      = 13,
    Adc       = 14,
    Timer     = 15,
    Watchdog  = 16,
};

constexpr const char* to_string(SlotKind k) noexcept {
    switch (k) {
        case SlotKind::Imu:       return "imu";
        case SlotKind::Gps:       return "gps";
        case SlotKind::Baro:      return "baro";
        case SlotKind::Mag:       return "mag";
        case SlotKind::Pitot:     return "pitot";
        case SlotKind::Seeker:    return "seeker";
        case SlotKind::Servo:     return "servo";
        case SlotKind::MotorEsc:  return "motor_esc";
        case SlotKind::Pyro:      return "pyro";
        case SlotKind::Telemetry: return "telemetry";
        case SlotKind::CanBus:    return "can_bus";
        case SlotKind::Serial:    return "serial";
        case SlotKind::Spi:       return "spi";
        case SlotKind::Gpio:      return "gpio";
        case SlotKind::Adc:       return "adc";
        case SlotKind::Timer:     return "timer";
        case SlotKind::Watchdog:  return "watchdog";
    }
    return "unknown";
}

// ─────────────────────────────────────────────────────────────────────
// Per-kind factory function pointer types.
//
// Factories MUST be `noexcept` and MUST return a valid pointer (or throw
// `HalDispatchError` if construction fails — never return null silently).
// ─────────────────────────────────────────────────────────────────────

using ImuFactory       = std::unique_ptr<IIMU>       (*)();
using GpsFactory       = std::unique_ptr<IGPS>       (*)();
using BaroFactory      = std::unique_ptr<IBaro>      (*)();
using MagFactory       = std::unique_ptr<IMag>       (*)();
using PitotFactory     = std::unique_ptr<IPitot>     (*)();
using SeekerFactory    = std::unique_ptr<ISeeker>    (*)();
using ServoFactory     = std::unique_ptr<IServo>     (*)();
using MotorEscFactory  = std::unique_ptr<IMotorESC>  (*)();
using PyroFactory      = std::unique_ptr<IPyro>      (*)();
using CommFactory      = std::unique_ptr<IComm>      (*)();
using CanBusFactory    = std::unique_ptr<ICanBus>    (*)();
using SerialFactory    = std::unique_ptr<ISerial>    (*)();
using SpiFactory       = std::unique_ptr<ISpi>       (*)();
using GpioFactory      = std::unique_ptr<IGpio>      (*)();
using AdcFactory       = std::unique_ptr<IAdc>       (*)();
using TimerFactory     = std::unique_ptr<ITimer>     (*)();
using WatchdogFactory  = std::unique_ptr<IWatchdog>  (*)();

// ─────────────────────────────────────────────────────────────────────
// Audit record — captures every registration + every dispatch for
// reviewer log replay. Stored as a fixed-size ring (oldest evicted).
// ─────────────────────────────────────────────────────────────────────

struct HalDispatchAuditEntry {
    enum class Kind : uint8_t { Registered = 0, Created = 1, Missing = 2 };

    Kind         action;
    SlotKind     slot_kind;
    PlatformId   platform;
    std::string  driver_id;       // owned copy — registry lifetime
    uint64_t     monotonic_seq;   // global counter, never reused
};

// ─────────────────────────────────────────────────────────────────────
// HalDriverRegistry — singleton-style process-global dispatch table.
//
// Thread-safety contract:
//   * Registration happens during static-init or test setup. Single-
//     threaded by construction.
//   * Lookup (`create_*`) is read-only after init and safe to call from
//     multiple threads concurrently.
//   * `reset_for_tests()` is test-only; callers MUST serialise.
// ─────────────────────────────────────────────────────────────────────

class HalDriverRegistry {
public:
    static HalDriverRegistry& instance() noexcept;

    // Register per kind. Returns true on success, false on duplicate.
    // A duplicate (same driver_id + platform + kind) is a programmer
    // error — DAL-A reviewer must catch it during init.
    bool register_imu      (std::string_view driver_id, PlatformId platform, ImuFactory      f) noexcept;
    bool register_gps      (std::string_view driver_id, PlatformId platform, GpsFactory      f) noexcept;
    bool register_baro     (std::string_view driver_id, PlatformId platform, BaroFactory     f) noexcept;
    bool register_mag      (std::string_view driver_id, PlatformId platform, MagFactory      f) noexcept;
    bool register_pitot    (std::string_view driver_id, PlatformId platform, PitotFactory    f) noexcept;
    bool register_seeker   (std::string_view driver_id, PlatformId platform, SeekerFactory   f) noexcept;
    bool register_servo    (std::string_view driver_id, PlatformId platform, ServoFactory    f) noexcept;
    bool register_motor_esc(std::string_view driver_id, PlatformId platform, MotorEscFactory f) noexcept;
    bool register_pyro     (std::string_view driver_id, PlatformId platform, PyroFactory     f) noexcept;
    bool register_telemetry(std::string_view driver_id, PlatformId platform, CommFactory     f) noexcept;
    bool register_can_bus  (std::string_view driver_id, PlatformId platform, CanBusFactory   f) noexcept;
    bool register_serial   (std::string_view driver_id, PlatformId platform, SerialFactory   f) noexcept;
    bool register_spi      (std::string_view driver_id, PlatformId platform, SpiFactory      f) noexcept;
    bool register_gpio     (std::string_view driver_id, PlatformId platform, GpioFactory     f) noexcept;
    bool register_adc      (std::string_view driver_id, PlatformId platform, AdcFactory      f) noexcept;
    bool register_timer    (std::string_view driver_id, PlatformId platform, TimerFactory    f) noexcept;
    bool register_watchdog (std::string_view driver_id, PlatformId platform, WatchdogFactory f) noexcept;

    // Per-kind create. Returns nullptr if no entry exists for
    // (driver_id, platform). Audit-logs the lookup outcome.
    std::unique_ptr<IIMU>      create_imu      (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IGPS>      create_gps      (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IBaro>     create_baro     (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IMag>      create_mag      (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IPitot>    create_pitot    (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<ISeeker>   create_seeker   (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IServo>    create_servo    (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IMotorESC> create_motor_esc(std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IPyro>     create_pyro     (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IComm>     create_telemetry(std::string_view driver_id, PlatformId platform);
    std::unique_ptr<ICanBus>   create_can_bus  (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<ISerial>   create_serial   (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<ISpi>      create_spi      (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IGpio>     create_gpio     (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IAdc>      create_adc      (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<ITimer>    create_timer    (std::string_view driver_id, PlatformId platform);
    std::unique_ptr<IWatchdog> create_watchdog (std::string_view driver_id, PlatformId platform);

    // Membership check — does the registry know about (driver_id, kind, platform)?
    bool has(std::string_view driver_id, SlotKind kind, PlatformId platform) const noexcept;

    // Diagnostics + reviewer surface.
    std::size_t size() const noexcept;
    std::size_t size_for_kind(SlotKind kind) const noexcept;
    std::vector<std::string> driver_ids() const;
    std::vector<std::string> driver_ids_for_kind(SlotKind kind) const;

    // Audit log access — reviewer evidence bundle. Returns a snapshot.
    std::vector<HalDispatchAuditEntry> audit_log() const;
    std::size_t                        audit_log_size() const noexcept;
    static constexpr std::size_t       audit_log_capacity() noexcept { return kAuditCapacity; }

    // Test-only — clears every kind + audit log. Asserted-off in flight
    // builds (NDEBUG strips the call site; production registration
    // translation units guard with `#ifndef NDEBUG`).
    void reset_for_tests() noexcept;

private:
    HalDriverRegistry() noexcept;
    HalDriverRegistry(const HalDriverRegistry&)            = delete;
    HalDriverRegistry(HalDriverRegistry&&)                 = delete;
    HalDriverRegistry& operator=(const HalDriverRegistry&) = delete;
    HalDriverRegistry& operator=(HalDriverRegistry&&)      = delete;

    static constexpr std::size_t kAuditCapacity = 1024;

    struct Impl;                       // pimpl-style hide of vectors
    std::unique_ptr<Impl> p_;
};

// ─────────────────────────────────────────────────────────────────────
// build_hal_from_bsp — DAL-A entry point.
//
// Consumes a board's `kComponentSlots[]` + `kAllSlots[]` (codegen output)
// and produces a HalBundle by dispatching every slot through the
// registry. A missing driver registration for (slot_id, platform)
// throws `HalDispatchError`.
//
// Why two arrays?
//   * `kComponentSlots` covers flight components (sensors, actuators) —
//     each one must resolve to a registered driver. Failure to resolve
//     is fatal for flight builds.
//   * `kAllSlots` additionally covers peripherals (spi, gpio, timer, ...)
//     which DO populate the HalBundle but live in the platform-side
//     `linux_*` / `stm32_*` namespaces. They MAY also be registered if
//     a board wants to override (e.g. swap STM32 SPI1 for SPI3).
//
// `build_hal_from_bsp()` is alias-stable: same inputs always produce the
// same bundle. Order of registrations does NOT matter (sorted internally
// for deterministic dispatch).
//
// CAVEAT: `imu_redundant` slots map to `b.imu_redundant[0/1]` by
// suffix matching. Slots whose `slot_id` is not recognised raise
// `HalDispatchError` rather than being silently dropped.
// ─────────────────────────────────────────────────────────────────────

struct BspSlotEntry {
    std::string_view slot_id;
    std::string_view driver;
};

HalBundle build_hal_from_bsp(
    PlatformId                          platform,
    const std::vector<BspSlotEntry>&    component_slots,
    const std::vector<BspSlotEntry>&    peripheral_slots);

// Convenience overload taking constexpr arrays of `BspSlot` from
// `bsp::generated::<board>::kComponentSlots`. Accepts ANY array size.
// Uses a small `std::vector` shim internally — flight code that needs
// allocation-free dispatch should call the std::vector overload above
// once during boot and cache the HalBundle.
template <typename CompArr, typename AllArr>
inline HalBundle build_hal_from_bsp(PlatformId platform,
                                    const CompArr& kComponentSlots,
                                    const AllArr&  kAllSlots) {
    std::vector<BspSlotEntry> comp;
    comp.reserve(kComponentSlots.size());
    for (auto const& s : kComponentSlots) {
        comp.push_back({s.slot_id, s.driver});
    }
    std::vector<BspSlotEntry> all;
    all.reserve(kAllSlots.size());
    for (auto const& s : kAllSlots) {
        all.push_back({s.slot_id, s.driver});
    }
    return build_hal_from_bsp(platform, comp, all);
}

// ─────────────────────────────────────────────────────────────────────
// slot_id ↔ SlotKind mapping (single source of truth).
//
// Returns `false` + leaves `*out` unchanged when `slot_id` is unknown.
// Recognises canonical BSP slot ids: imu_primary, imu_redundant_0,
// imu_redundant_1, gps, baro, mag, pitot, seeker, servo, motor_esc,
// pyro, telemetry, can_bus, serial, spi, gpio, adc, timer, watchdog.
// ─────────────────────────────────────────────────────────────────────

bool slot_kind_for(std::string_view slot_id, SlotKind* out) noexcept;

// Inverse: enumerate every canonical slot_id that maps to a given kind.
std::vector<std::string_view> canonical_slot_ids_for(SlotKind kind);

}  // namespace jihad::hal
