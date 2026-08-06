// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/bit.hpp
// @req SR-RT-BIT-001
//
// J-R2.6.5 — Pre-flight Built-In Test (BIT).
//
// `BitRunner` orchestrates the four checks required by SR-RT-BIT-001:
//
//   (a) every configured sensor responds and its ID matches
//   (b) every configured actuator reaches commanded position within
//       tolerance
//   (c) clock skew  < `clock_skew_max_ppm`           (default 1 ppm)
//   (d) heap fragmentation  < `heap_fragmentation_max_pct`  (default 25 %)
//
// Failures must block the arming gate — `arming_ok()` returns false on
// any failure or timeout.  The runner is a **host stub** today: probe
// implementations live in test code (mocks) or in board glue (real
// drivers come from `embedded/drivers/imu/...`, etc.).  The runner
// itself is allocation-free and deterministic so the same C++ unit can
// be re-used on real hardware in J-R2.6.7 without rewrite.
//
// Design notes:
//   * Each probe is given its own `BitProbeResult` slot so failure
//     diagnostics survive the run.  The aggregate `BitReport` carries a
//     fixed-capacity reason string for the first failure.
//   * Phases run **sequentially fail-fast** within a single phase, but
//     subsequent phases are skipped on first failure.  This mirrors what
//     a launch operator wants: stop after the first red light.
//   * Timeout is measured against a caller-supplied `NowProvider`.  Host
//     tests use a deterministic mock clock; firmware passes
//     `&rt::Clock::now_us`.
//   * Pure-logic helper `evaluate_report()` is exposed so the arming
//     surface can be unit-tested without ever running the probes.

#pragma once

#include <array>
#include <cstdint>

#include "jihad/common/types.hpp"
#include "jihad/rt/clock.hpp"

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Phase / status enums
// ─────────────────────────────────────────────────────────────────────

enum class BitPhase : uint8_t {
    Idle      = 0,
    Sensors   = 1,
    Actuators = 2,
    Clock     = 3,
    Heap      = 4,
    Done      = 5,
};

enum class BitStatus : uint8_t {
    NotRun     = 0,
    InProgress = 1,
    Passed     = 2,
    Failed     = 3,
    Timeout    = 4,
};

constexpr const char* to_string(BitPhase p) noexcept {
    switch (p) {
        case BitPhase::Idle:      return "idle";
        case BitPhase::Sensors:   return "sensors";
        case BitPhase::Actuators: return "actuators";
        case BitPhase::Clock:     return "clock";
        case BitPhase::Heap:      return "heap";
        case BitPhase::Done:      return "done";
    }
    return "unknown";
}

constexpr const char* to_string(BitStatus s) noexcept {
    switch (s) {
        case BitStatus::NotRun:     return "not_run";
        case BitStatus::InProgress: return "in_progress";
        case BitStatus::Passed:     return "passed";
        case BitStatus::Failed:     return "failed";
        case BitStatus::Timeout:    return "timeout";
    }
    return "unknown";
}

// ─────────────────────────────────────────────────────────────────────
// Per-probe result
// ─────────────────────────────────────────────────────────────────────

struct BitProbeResult {
    bool        ok          = false;
    uint32_t    error_code  = 0;          // 0 = OK; probe-defined otherwise
    uint32_t    duration_us = 0;          // time spent inside probe()
    // Fixed-capacity diagnostic string written by the probe.  Truncated
    // to capacity − 1 + NUL.  No heap.
    static constexpr std::size_t kDetailCap = 64;
    char        detail[kDetailCap] = {};
};

// ─────────────────────────────────────────────────────────────────────
// Probe interfaces.  Implementations live in test code (mocks) or in
// board glue (real drivers).  All methods are `noexcept` and must be
// O(1)-ish: the BIT runs in 30 s wall-time, every probe gets a slice.
// ─────────────────────────────────────────────────────────────────────

class ISensorProbe {
public:
    virtual ~ISensorProbe() = default;

    // Stable, human-readable name (lifetime ≥ runner).
    virtual const char* name() const noexcept = 0;

    // Expected hardware ID (e.g. ICM-42688P returns 0x47 in WHO_AM_I).
    // A probe that does not have a fixed ID should return 0 here and
    // populate `out_result->ok` by other means.
    virtual uint32_t expected_id() const noexcept = 0;

    // Read the WHO_AM_I / ID register.  Fill `*out_id` with the actual
    // value read and `*out_result` with a verdict + diagnostic.  Return
    // value mirrors `out_result->ok` for callers that don't want to
    // inspect the struct.
    virtual bool probe(uint32_t* out_id, BitProbeResult* out_result) noexcept = 0;
};

class IActuatorProbe {
public:
    virtual ~IActuatorProbe() = default;

    virtual const char* name() const noexcept = 0;

    // Send `command` (normalised in [-1, +1] for fins, [0, 1] for valves),
    // wait for readback, compare against `|command - readback| <= tolerance`.
    // `tolerance` is normalised: 0.05 means 5 % of full-scale.
    virtual bool probe(Scalar command, Scalar tolerance,
                       BitProbeResult* out_result) noexcept = 0;
};

class IClockProbe {
public:
    virtual ~IClockProbe() = default;

    // Returns the absolute clock skew in parts-per-million.  On the FC
    // this compares HSE against an external reference (GPS PPS, NTP).
    // On host tests it returns a configured mock value.
    virtual bool measure_skew_ppm(Scalar* out_ppm,
                                  BitProbeResult* out_result) noexcept = 0;
};

class IHeapProbe {
public:
    virtual ~IHeapProbe() = default;

    // Returns heap fragmentation as a percentage in [0, 100].  Definition
    // for the host stub: `100 * (1 - largest_free_block / total_free)`.
    // A fully un-fragmented heap returns 0 %; a heap whose largest
    // contiguous block is half the total free space returns 50 %.
    virtual bool measure_fragmentation_pct(Scalar* out_pct,
                                           BitProbeResult* out_result) noexcept = 0;
};

// ─────────────────────────────────────────────────────────────────────
// Configuration + report
// ─────────────────────────────────────────────────────────────────────

struct BitConfig {
    // SR-RT-BIT-001: "within 30 s of boot".
    rt::Duration_us total_timeout_us            = 30'000'000;

    Scalar          clock_skew_max_ppm          = 1.0;
    Scalar          heap_fragmentation_max_pct  = 25.0;

    // Actuator probe parameters.
    Scalar          actuator_test_command      = 0.5;  // 50 % of full-scale
    Scalar          actuator_tolerance_norm    = 0.05; // 5 % of full-scale
};

struct BitReport {
    static constexpr std::size_t kMaxSensors    = 16;
    static constexpr std::size_t kMaxActuators  = 8;
    static constexpr std::size_t kReasonCap     = 96;

    BitStatus       status                  = BitStatus::NotRun;
    BitPhase        failure_phase           = BitPhase::Idle;

    // Sensor + actuator counts and per-probe results.
    uint8_t         sensor_count            = 0;
    uint8_t         sensors_passed          = 0;
    uint8_t         actuator_count          = 0;
    uint8_t         actuators_passed        = 0;
    int8_t          first_failed_sensor     = -1;   // index, -1 = none
    int8_t          first_failed_actuator   = -1;

    BitProbeResult  sensor_results[kMaxSensors]   = {};
    BitProbeResult  actuator_results[kMaxActuators] = {};

    // Clock + heap measurements (NaN if phase was skipped).
    Scalar          measured_clock_skew_ppm = 0;
    Scalar          measured_heap_frag_pct  = 0;
    bool            clock_phase_run         = false;
    bool            heap_phase_run          = false;
    BitProbeResult  clock_result            = {};
    BitProbeResult  heap_result             = {};

    // Wall-time spent in run() (microseconds).
    uint32_t        total_duration_us       = 0;

    // First-failure reason; empty if status == Passed.
    char            failure_reason[kReasonCap] = {};
};

// ─────────────────────────────────────────────────────────────────────
// Runner
// ─────────────────────────────────────────────────────────────────────

class BitRunner {
public:
    static constexpr std::size_t kMaxSensors   = BitReport::kMaxSensors;
    static constexpr std::size_t kMaxActuators = BitReport::kMaxActuators;

    using NowProvider = uint64_t (*)() noexcept;

    explicit BitRunner(BitConfig config = {}) noexcept;

    // Register a sensor probe.  Returns the channel index (0..kMaxSensors-1)
    // or -1 if the table is full.  The runner does not take ownership;
    // probes must outlive the runner.
    int add_sensor(ISensorProbe* probe) noexcept;

    // Register an actuator probe.  Returns the channel index or -1.
    int add_actuator(IActuatorProbe* probe) noexcept;

    // Set (or replace) the clock + heap probes.  Passing nullptr
    // **skips** the corresponding phase — useful for host tests that
    // don't have a clock reference yet.
    void set_clock_probe(IClockProbe* probe) noexcept;
    void set_heap_probe(IHeapProbe*  probe) noexcept;

    std::size_t sensor_count()    const noexcept { return sensor_count_;   }
    std::size_t actuator_count()  const noexcept { return actuator_count_; }
    const BitConfig& config()     const noexcept { return config_;         }
    void set_config(const BitConfig& cfg) noexcept { config_ = cfg;        }

    // Execute the full sequence.  `now_provider` returns a monotonic
    // microsecond count (any epoch — only deltas are used).  When
    // `now_provider == nullptr` (host smoke test only), the runner uses
    // a zero clock; all phases run but no timeout is enforced.
    BitReport run(NowProvider now_provider) noexcept;

    // After run(), return the verdict + cached report.  `arming_ok()`
    // is the single-bool gate the arming UI consumes.
    bool             arming_ok()   const noexcept;
    const BitReport& last_report() const noexcept { return last_report_; }

    // Pure-logic helper: given a populated BitReport, decide whether
    // arming is permitted and write a single-line reason.  Intended
    // for the arming-gate to call (so reviewers can audit one function
    // instead of the full runner).  Writes nothing to *reason on PASS.
    static void evaluate_report(const BitReport& report,
                                bool*            out_arming_ok,
                                char           (*reason)[BitReport::kReasonCap]
                                ) noexcept;

private:
    BitConfig                                       config_         {};
    std::array<ISensorProbe*,   kMaxSensors>        sensors_        {};
    std::array<IActuatorProbe*, kMaxActuators>      actuators_      {};
    std::size_t                                     sensor_count_   = 0;
    std::size_t                                     actuator_count_ = 0;
    IClockProbe*                                    clock_probe_    = nullptr;
    IHeapProbe*                                     heap_probe_     = nullptr;
    BitReport                                       last_report_    {};
};

}  // namespace jihad::runtime
