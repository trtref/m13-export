// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/bridge/mock_servo_hal.hpp — Software-only servo
// backend for the bridge daemon (J-R4.8.2).
//
// CATEGORY: design_only  (bench/host mock — never flies; see the .cpp)
//
// @req SR-BRIDGE-DAEMON-004
//
// `MockServoHal` is the stand-in `IServoHal` that lets the entire
// bridge stack (daemon, watchdog, WS relay, status endpoint, soak test)
// be developed and tested **before any physical servo arrives**. It is
// not a release artefact; once R4.7.x lands a real backend
// (`RpiPwmHal`, `StmFdcanHal`, …), the daemon factory swaps the type
// and `MockServoHal` continues to live in unit tests.
//
// Behaviour:
//   * Every `write_command(seq, fin_rad)` is appended to an internal
//     command_log accessible via `snapshot_command_log()`.
//   * `read_feedback(seq, &out)` returns a synthetic state computed
//     deterministically from the latest commanded fin angles:
//       fin_meas_rad[i] = (1 - lag_factor) * fin_rad[i] +
//                          lag_factor       * last_meas[i]
//       current_a[i]    = abs(fin_rad[i]) * current_per_rad
//       temp_c[i]       = ambient_c + abs(fin_rad[i]) * temp_per_rad
//       reachable[i]    = true
//       status          = 0  (HalStatus::Ok)
//   * Default knobs: lag_factor=0.0, current_per_rad=0.5, ambient_c=25,
//     temp_per_rad=10.0. With lag_factor=0 the feedback is a bit-exact
//     echo of the command (parity gate).
//
// Determinism contract (locked by `test_mock_servo_hal_determinism`):
//   Two MockServoHal instances constructed with identical config and
//   driven through the same command sequence shall produce byte-
//   identical command_log and feedback log.
//
// Thread safety:
//   The bridge daemon serialises all `write_command` / `read_feedback`
//   calls on its own tick thread, so the mock does NOT need to be
//   thread-safe for daemon use. `snapshot_command_log()` is intended
//   for after-the-fact inspection; it copies under a mutex so a
//   monitoring thread can read it concurrently with the daemon.

#pragma once

#include <array>
#include <atomic>
#include <cstdint>
#include <limits>
#include <mutex>
#include <random>
#include <string>
#include <vector>

#include "i_servo_hal.hpp"

namespace jihad::bridge {

// ─────────────────────────────────────────────────────────────────────
// ServoFaultKnobs (J-MFI Phase 1) — bench-only servo fault injection.
//
// CATEGORY: design_only (never flies; lives in jihad_core_design with the
// rest of MockServoHal). Before this struct, the bench MockServoHal could
// not fail by design — `read_feedback` always returned HalStatus::Ok and
// `reachable[i] = true` — so the fault-handling code paths in the
// actuator voter / bridge daemon / fault-recovery path were never exercised
// from bench, and the Page-6.4 actuator sweep on a synthetic source
// always passed (HARDWARE_STAGE6_AUDIT §42 / §57).
//
// Each knob is **default-off** and **bit-exact passthrough when off**
// (Rule #20): with a default-constructed ServoFaultKnobs, MockServoHal
// behaviour is byte-identical to the pre-J-MFI mock, locked by
// `MockServoHal.NoFaultIsBitIdenticalBaseline`.
//
// Time-triggering: each fault carries its own `*_after_tick` so a fault
// can be scheduled to engage mid-run (e.g. "channel 2 stuck at 0.6 rad
// after tick 2000 ≈ 2 s @ 1 kHz"). The mock's monotonic command counter
// is the tick clock — no separate FaultSchedule parser is needed; the
// per-knob `after_tick` fields subsume it and multi-fault scenarios are
// expressed by setting several knobs with distinct trigger ticks. This
// deviates from the plan's standalone YAML `FaultSchedule` (which would
// add a YAML dependency at the bench layer for no extra capability — see
// PENDING_PLAN.md J-MFI closure, Rule #38 honest deviation).
//
// Channel knobs are ignored when their channel index is ≥ kFinChannels
// (no out-of-range write). `random_drop` uses a seeded std::mt19937 so
// the dropped-tick sequence is deterministic and replayable (Rule #20).
// ─────────────────────────────────────────────────────────────────────
struct ServoFaultKnobs {
    // ── NaN injection (the voter's NaN-detect path must triage) ──
    bool      inject_nan        {false};
    uint32_t  inject_nan_at_tick{0};        // engage when tick ≥ this

    // ── Stuck servo: channel freezes at a value, ignores commands ──
    bool      stuck_at_value {false};
    uint8_t   stuck_channel  {0};
    float     stuck_value_rad{0.0f};
    uint32_t  stuck_after_tick{0};

    // ── Over-current runaway: feedback current pegged high ──
    bool      over_current_runaway {false};
    uint8_t   over_current_channel {0};
    float     over_current_amps    {30.0f};
    uint32_t  over_current_after_tick{0};

    // ── Temperature runaway: feedback temp ramps without bound ──
    bool      temperature_runaway   {false};
    uint8_t   temp_runaway_channel  {0};
    float     temp_runaway_dC_per_tick{1.0f};
    uint32_t  temp_runaway_after_tick{0};

    // ── Channel unreachable: reachable[ch] flips false ──
    bool      channel_unreachable {false};
    uint8_t   unreachable_channel {0};
    uint32_t  unreachable_after_tick{0};

    // ── Random command drop: deterministic seeded per-tick drop ──
    bool      random_drop      {false};
    float     random_drop_rate {0.0f};      // [0, 1] per-tick probability
    uint32_t  random_drop_seed {0};         // deterministic (Rule #20)
};

struct MockServoHalConfig {
    // Output-side first-order lag: 0.0 → no lag, 1.0 → no movement.
    double lag_factor      {0.0};
    // Synthetic motor current per rad of commanded angle.
    double current_per_rad {0.5};
    // Synthetic temperature offset per |rad|.
    double temp_per_rad    {10.0};
    // Ambient temperature in °C.
    double ambient_c       {25.0};
    // Reservation hint for command_log so the typical run does not
    // re-allocate. 60 s @ 1 kHz = 60_000 entries.
    std::size_t reserve_log_entries {64u * 1024u};

    // Bench fault injection (J-MFI). Default-off; bit-exact when off.
    ServoFaultKnobs faults {};
};

// Sentinel written to HalFeedback::status when any bench fault override
// is active. Distinct from the real driver HalStatus codes (OK=0,
// DEVICE_ABSENT, …) so a consumer can tell an injected bench fault from a
// genuine driver error. Value chosen high in the uint8_t range to avoid
// collision with the small real-driver enum.
constexpr uint8_t kMockServoFaultInjectedStatus = 0xF0;

struct MockCommandLogEntry {
    uint64_t                          seq          {0};
    uint64_t                          wall_time_us {0};
    std::array<double, kFinChannels>  fin_rad      {};
};

// ─────────────────────────────────────────────────────────────────────
// MockServoHal
// ─────────────────────────────────────────────────────────────────────
class MockServoHal final : public IServoHal {
public:
    explicit MockServoHal(MockServoHalConfig cfg = {});

    void write_command(uint64_t                                seq,
                       const std::array<double, kFinChannels>& fin_rad,
                       uint64_t                                wall_time_us) noexcept override;

    void read_feedback(uint64_t      seq,
                       HalFeedback&  out) noexcept override;

    std::string platform_name() const override { return "mock_servo_hal"; }

    // Test/inspection-only — copies under a mutex so an observer thread
    // can read while the daemon is producing.
    std::vector<MockCommandLogEntry> snapshot_command_log() const;

    // Number of write_command calls observed. Lock-free for the daemon
    // path (it is the only writer); observer reads are eventually
    // consistent.
    std::size_t command_count() const noexcept { return command_count_.load(std::memory_order_acquire); }

    const MockServoHalConfig& config() const noexcept { return cfg_; }

private:
    // Applies the active ServoFaultKnobs overrides to `out` for the given
    // monotonic tick. No-op (and never touches `out`) when every knob is
    // off — the Rule #20 bit-exact passthrough guarantee. `tick` is the
    // command counter value at the read (1-based: tick N is the read that
    // follows the Nth write_command).
    void apply_faults(std::size_t tick, HalFeedback& out) noexcept;

    MockServoHalConfig                 cfg_;
    mutable std::mutex                 log_mutex_;
    std::vector<MockCommandLogEntry>   command_log_;
    std::atomic<std::size_t>           command_count_ {0};
    std::array<double, kFinChannels>   last_meas_ {};
    std::array<double, kFinChannels>   last_cmd_  {};
    // Seeded PRNG for the random_drop knob. Only drawn when
    // faults.random_drop is set, so the no-fault path makes zero draws
    // (bit-exact baseline preserved).
    std::mt19937                       drop_rng_;
};

}  // namespace jihad::bridge
