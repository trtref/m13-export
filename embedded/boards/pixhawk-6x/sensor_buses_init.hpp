// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/pixhawk-6x/sensor_buses_init.hpp
//
// SR-HW-IMU-WIRE-001 — Pixhawk 6X sensor-bus bring-up.
//
// Implements board_init.cpp's step 7 and connects the exact authored
// HardwareConfigurationV2 tuple to the board's late-bind consumers.
// The contract:
//
//   1. Take a `SensorBusFactory` (dependency-injected so the host
//      build can swap in `StubSpi` while the ARM build sees real
//      `StmSpiDriver` instances).
//   2. Detect the physical FMUv6X revision and reject a mismatch with
//      the authored variant before opening a runtime channel.
//   3. Open the selected SPI/I2C/UART/CAN/PWM buses and initialize the
//      exact compatible drivers authored for each endpoint.
//   4. On per-IMU success, call the matching `attach_imu_a/b/c()`
//      late-bind hook — this swaps the `HalImuSource` adapter from
//      its inert "no driver" state to live silicon reads.
//   5. Return a `SensorBusInitReport` carrying every selected endpoint's
//      init status. A missing required external channel is critical;
//      only the triple-IMU voter may tolerate one failed IMU.
//
// **The Simulator main loop / nav task is unchanged**. After this
// call the existing `imu_voter().vote()` machinery (already wired
// to `imu_source_a/b/c()`) starts seeing valid silicon samples
// instead of the boot `valid = false` shape — no other callsite
// edit needed.
//
// Honest scope:
//   * On a host build, the production SPI driver class is unavailable
//     (no STM32 silicon). The factory therefore defaults to a
//     "host stub" that returns nullopt for every bus, which makes
//     the whole bring-up cleanly skip with `degraded=true` — the
//     host test exercises the dependency-injection path by passing
//     a stub factory that emits StubSpi instances.
//   * The function never throws and never allocates — every driver
//     instance is a function-local static so its lifetime matches
//     the firmware lifetime (mirroring `iwdg_singleton`).
//
// PX4 reference (read-only, for SPI bus assignments):
//   /home/yoga/PX4-Autopilot/boards/px4/fmu-v6x/src/spi.cpp
//
// @req SR-HW-IMU-WIRE-001
// @req SR-HW-IMU-VOTE-001 (downstream consumer)
#pragma once

#include <cstdint>

#include "board_revision_detector.hpp"
#include "firmware/hardware_configuration_runtime.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/i_i2c.hpp"
#include "hal/i_pwm_out.hpp"
#include "hal/i_serial.hpp"
#include "hal/i_spi.hpp"

namespace jihad::boards::pixhawk_6x {

// ─────────────────────────────────────────────────────────────────────
// SPI bus selector — matches the 3-IMU layout encoded in pin_map.hpp.
// `unused` so test code can assert against an explicit enum value
// rather than raw integers.
// ─────────────────────────────────────────────────────────────────────
enum class SpiBus : uint8_t {
    Spi1Sensor       = 0,
    Spi2Sensor       = 1,
    Spi3Sensor       = 2,
    Spi3Bmi088Gyro   = 3,
};

enum class I2cBus : uint8_t {
    I2c4InternalSensors = 0,
    I2c1ExternalPower = 1,
};

enum class UartBus : uint8_t {
    Usart1Gps = 0,
    Uart7Telemetry = 1,
    Uart8Seeker = 2,
};

enum class CanBus : uint8_t {
    Fdcan1Servo = 0,
};

enum class VariantValidationCode : uint8_t {
    LegacyNoAuthoredVariant = 0,
    Match,
    MissingAuthoredVariant,
    DetectionUnavailable,
    DetectionFailed,
    AuthoredPhysicalMismatch,
    UnsupportedVariantDrivers,
};

// ─────────────────────────────────────────────────────────────────────
// Factory interface.
//
// The board boot owns the lifetime; the factory only **returns** an
// `ISpi*` (caller-owned by the singleton inside `sensor_buses_init`).
// Returning `nullptr` means "this bus cannot be opened right now" —
// `sensor_buses_init` treats it as a per-IMU init failure (the
// adapter stays in its inert boot state, the voter classifies that
// slot as `FaultedNoData`).
//
// In production, the factory wraps `StmSpiDriver` construction at the
// matching `kSpi{1,2,3}BaseH7` peripheral address. In host tests, the
// factory returns `StubSpi` instances that record register reads /
// writes for the assertion sweep.
// ─────────────────────────────────────────────────────────────────────
class SensorBusFactory {
public:
    virtual ~SensorBusFactory() = default;

    // Open and return an ISpi* for the given bus. Lifetime semantics:
    //   * Returned pointer is non-owning from the caller's perspective.
    //   * Implementations must guarantee the pointee lives for the
    //     firmware lifetime (function-local static / arena allocation).
    //   * Return nullptr to signal "bus unavailable" — never an
    //     exception, never an assertion failure.
    virtual jihad::hal::ISpi* open_bus(SpiBus bus) noexcept = 0;
    virtual jihad::hal::II2c* open_i2c(I2cBus) noexcept { return nullptr; }
    virtual jihad::hal::ISerial* open_uart(UartBus) noexcept { return nullptr; }
    virtual jihad::hal::ICanBus* open_can(CanBus) noexcept { return nullptr; }
    virtual jihad::hal::IPwmOut* open_pwm() noexcept { return nullptr; }
    virtual void delay_us(std::uint32_t) noexcept {}
    virtual std::uint64_t timestamp_us() noexcept { return 0U; }
};

// ─────────────────────────────────────────────────────────────────────
// Per-IMU bring-up status.
//
// The boot sequence keeps going even if one IMU fails — the voter
// tolerates 2-of-3. We surface the per-slot result so the board can
// log it + push it to telemetry on the next available downlink.
// ─────────────────────────────────────────────────────────────────────
struct ImuSlotStatus {
    bool        selected       {false};
    bool        configuration_error {false};
    char component_instance_id[
        jihad::firmware::kHardwareConfigurationMaxInstanceIdBytes + 1U] {};
    bool        bus_open       {false};
    bool        driver_init_ok {false};
    bool        attached       {false};
    const char* fail_reason    {""};   // static string, never freed
};

struct SensorBusInitReport {
    jihad::firmware::HardwareConfigurationValidationResult configuration {
        jihad::firmware::HardwareConfigurationValidationCode::NoGeneratedConfiguration,
        jihad::firmware::HardwareConfigurationTable::None,
        0U,
    };
    VariantValidationCode variant_validation {
        VariantValidationCode::LegacyNoAuthoredVariant};
    BoardDetectionResult physical_detection {};
    bool all_assignments_consumed {true};
    ImuSlotStatus imu_a {};    // authored primary IMU endpoint
    ImuSlotStatus imu_b {};    // authored redundant IMU endpoint 0
    ImuSlotStatus imu_c {};    // authored redundant IMU endpoint 1
    ImuSlotStatus baro {};
    ImuSlotStatus mag {};
    ImuSlotStatus gps {};
    ImuSlotStatus power_monitor {};
    ImuSlotStatus battery_bms {};
    ImuSlotStatus seeker {};
    ImuSlotStatus servo_pwm {};
    ImuSlotStatus servo_can {};
    ImuSlotStatus telemetry {};

    // Convenience: how many IMUs are alive (attached + driver_init_ok).
    uint8_t alive_count() const noexcept {
        const unsigned count = static_cast<unsigned>(imu_a.attached)
                             + static_cast<unsigned>(imu_b.attached)
                             + static_cast<unsigned>(imu_c.attached);
        return static_cast<uint8_t>(count);
    }

    uint8_t selected_count() const noexcept {
        const unsigned count = static_cast<unsigned>(imu_a.selected)
                             + static_cast<unsigned>(imu_b.selected)
                             + static_cast<unsigned>(imu_c.selected);
        return static_cast<uint8_t>(count);
    }

    bool has_configuration_error() const noexcept {
        const bool variant_error =
            variant_validation != VariantValidationCode::LegacyNoAuthoredVariant
            && variant_validation != VariantValidationCode::Match;
        return !configuration.is_usable() || variant_error
            || !all_assignments_consumed
            || imu_a.configuration_error
            || imu_b.configuration_error
            || imu_c.configuration_error
            || baro.configuration_error
            || mag.configuration_error
            || gps.configuration_error
            || power_monitor.configuration_error
            || battery_bms.configuration_error
            || seeker.configuration_error
            || servo_pwm.configuration_error
            || servo_can.configuration_error
            || telemetry.configuration_error
            || (servo_pwm.selected && servo_can.selected);
    }

    // Degraded if at least one IMU failed but ≥ 2 are alive (voter-
    // safe). Critical if < 2 IMUs are alive — the board must surface
    // this on telemetry before any nav step.
    bool is_degraded() const noexcept {
        return configuration.is_usable()
            && !is_critical()
            && alive_count() < selected_count();
    }

    bool is_critical() const noexcept {
        if (has_configuration_error()) {
            return true;
        }
        const uint8_t requested = selected_count();
        if (requested == 0U) {
            return true;
        }
        const uint8_t required_alive = requested >= 2U ? 2U : requested;
        if (alive_count() < required_alive) {
            return true;
        }
        const ImuSlotStatus* operational[] = {
            &baro, &mag, &gps, &power_monitor, &battery_bms,
            &seeker, &servo_pwm, &servo_can, &telemetry,
        };
        for (const auto* slot : operational) {
            if (slot->selected && !slot->attached) return true;
        }
        return false;
    }
};

// ─────────────────────────────────────────────────────────────────────
// Bring-up driver. Pass `nullptr` to use the host-stub factory (every
// bus returns nullptr → every selected endpoint reports init failure → the voter
// stays in `AllFaulted`, which is the safe boot default). Pass a real
// factory on ARM builds so the selected physical peripherals are opened.
//
// Returns the complete peripheral report. Caller is responsible for telemetry /
// boot-admission decisions; this function never sets watchdogs or fires
// failsafes — that's the caller's policy.
//
// Idempotent: calling twice with the same factory does not re-init
// drivers (subsequent `attach_imu_a/b/c()` calls are guarded by the
// `set_driver()` slot remaining non-null). Soft-reset boot loops are
// safe.
// ─────────────────────────────────────────────────────────────────────
SensorBusInitReport sensor_buses_init_impl(
    SensorBusFactory* factory,
    const jihad::firmware::HardwareConfigurationManifestView*
        configuration_override = nullptr,
    BoardRevisionIo* revision_io = nullptr) noexcept;

const char* variant_validation_code_name(VariantValidationCode code) noexcept;

}  // namespace jihad::boards::pixhawk_6x
