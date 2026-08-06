// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/hal_imu_source.hpp
// @req SR-HW-IMU-VOTE-001, SR-RT-FLIGHT-TASKS-001
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.9 — HAL → Runtime adapter for the triple-IMU voter.
//
// Bridges the vendored-fork driver layer (`jihad::hal::IIMU` — emits
// `hal::ImuSample` with std::array<double,3> arrays and a HalStatus
// code) and the flight-task layer (`jihad::runtime::IImuSource` —
// emits `runtime::ImuSample` with Eigen StoredVec3 vectors and a
// boolean `valid` flag).
//
// Wiring topology after R2.3.9:
//
//   ICM-42688P (hal::IIMU) ─┐
//                           ├─> HalImuSource ×3 ─> gnc::TripleImuVoter ─> nav
//   ICM-45686  (hal::IIMU) ─┤
//                           │
//   BMI088     (hal::IIMU) ─┘
//
// Each `HalImuSource` owns:
//   * a non-owning `hal::IIMU*` (the actual driver instance)
//   * a clock callback used only to timestamp a NEW sample whose driver
//     timestamp is absent, and to age cached samples
//   * the last accepted sample_count/timestamp identity
//
// `latest()` calls the driver's `read()` and converts. The driver's
// `read()` is contractually non-blocking + allocation-free (see
// `hal/i_imu.hpp` and `hal/i_baro.hpp` "Hot-path discipline" note),
// so calling it on each invocation is appropriate for the 1 kHz nav
// cadence on a Cortex-M7. If a higher cadence demands a pull-cache,
// a later sprint can add `HalImuSource::set_cache_mode(POLLED_BY_RT_TASK)`.
//
// Status mapping (hal::HalStatus → runtime::ImuSample.valid):
//   * OK                              → valid = true
//   * any other (NOT_INITIALIZED,
//     DEVICE_ABSENT, BUS_ERROR,
//     CRC_ERROR, TIMEOUT,
//     INVALID_PARAM, ...)              → valid = false (voter excludes)
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "jihad/runtime/imu_source.hpp"

#include <cstdint>

namespace jihad::hal {
class IIMU;     // forward — defined in embedded/hal/i_imu.hpp
}  // namespace jihad::hal

namespace jihad::runtime {

// Clock callback type — returns the current monotonic time, in
// **seconds**. The default `system_clock_seconds()` reads
// `steady_clock`; flight builds inject a DWT- or RTOS-backed clock
// for sub-µs precision.
using ClockSecondsCallback = double (*)() noexcept;

double system_clock_seconds() noexcept;

// ─────────────────────────────────────────────────────────────────────
// HalImuSource — adapter from `hal::IIMU` to `runtime::IImuSource`.
//
// Lifetime contract:
//   * The wrapped driver and the clock callback must outlive this
//     adapter — `HalImuSource` does NOT own either.
//   * `latest()` is non-blocking, allocation-free, no exceptions.
//   * The wrapped driver's `init()` MUST be called by the caller
//     before the first `latest()` invocation — this adapter does NOT
//     run init, because the driver's init() is multi-ms (probe +
//     reset + configure) and belongs in the boot path, not the hot
//     path.
//   * If `init()` was never called or the driver reports a non-OK
//     status, the adapter returns `ImuSample{ valid = false }` —
//     the downstream voter treats that as a missing IMU and excludes
//     the channel.
// ─────────────────────────────────────────────────────────────────────
class HalImuSource final : public IImuSource {
public:
    explicit HalImuSource(jihad::hal::IIMU*    driver,
                          ClockSecondsCallback clock = &system_clock_seconds) noexcept;
    ~HalImuSource() override = default;

    // Hot-path entry. Returns the latest sample converted from the
    // driver's `read()` call.
    ImuSample latest() noexcept override;

    // Late-binding accessor — board init code constructs `HalImuSource`
    // adapters at boot with `nullptr` drivers (mirroring the brown-out
    // late-binding scaffold in `board_init.cpp`); the matching driver
    // is plumbed in once `sensor_buses_init()` brings up the SPI bus
    // that talks to the IMU silicon. Setting a new driver does NOT
    // reset the read counters — they remain a lifetime tally.
    //
    // Calling with `nullptr` detaches the source: subsequent `latest()`
    // calls return `ImuSample{ valid = false }` and the downstream
    // voter excludes the channel.
    //
    // Hot-path safe: the assignment is to a single pointer. If the
    // driver swap races with `latest()`, the worst outcome is one
    // sample read against either the old or the new driver — both of
    // which are required to be re-entrant-safe by the IIMU contract.
    void set_driver(jihad::hal::IIMU* driver) noexcept;

    // Read-back of the currently bound driver pointer. Returns nullptr
    // when detached. Used by the integration tests to confirm the
    // late-binding plumb-up matched the intent.
    jihad::hal::IIMU* driver() const noexcept { return driver_; }

    // Telemetry — how many ok / failed reads since construction.
    uint64_t reads_ok()     const noexcept { return reads_ok_; }
    uint64_t reads_failed() const noexcept { return reads_failed_; }
    uint64_t samples_new() const noexcept { return samples_new_; }
    uint64_t samples_duplicate() const noexcept { return samples_duplicate_; }
    uint64_t samples_stale() const noexcept { return samples_stale_; }
    uint64_t samples_regressed() const noexcept { return samples_regressed_; }
    uint64_t samples_invalid_identity() const noexcept {
        return samples_invalid_identity_;
    }

    // Identification — returns the wrapped driver's name() (e.g.
    // "icm42688p", "bmi088"). nullptr if no driver wired.
    const char* driver_name() const noexcept;

private:
    jihad::hal::IIMU*      driver_ {nullptr};
    ClockSecondsCallback   clock_  {nullptr};
    uint64_t               reads_ok_     {0};
    uint64_t               reads_failed_ {0};
    ImuSample              last_sample_ {};
    uint32_t               last_sample_count_ {0U};
    uint64_t               last_driver_timestamp_us_ {0U};
    double                 last_receipt_time_s_ {0.0};
    bool                   has_sample_ {false};
    uint64_t               samples_new_ {0U};
    uint64_t               samples_duplicate_ {0U};
    uint64_t               samples_stale_ {0U};
    uint64_t               samples_regressed_ {0U};
    uint64_t               samples_invalid_identity_ {0U};
};

}  // namespace jihad::runtime
