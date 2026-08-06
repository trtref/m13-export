/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// core_cpp/include/jihad/bridge/watchdog.hpp — Bridge command-link
// watchdog (J-R4.8.3).
//
// (Pure deterministic neutral-on-timeout state machine — no threads, no
//  clock reads inside observe() (now_us is caller-supplied). Cross-compiles
//  for bare-metal Cortex-M and matches watchdog.cpp. Rule #6.)
//
// @req SR-BRIDGE-WATCHDOG-001
// @req SR-BRIDGE-WATCHDOG-002
//
// Pattern reference (read-only — no code copied):
//   PX4 `src/lib/mixer_module/mixer_module.cpp` lines 491-506 implements
//   a 3-tier output override policy (armed → outputs ; lockdown →
//   disarmed_value ; termination → failsafe_value). JIHAD's bridge
//   watchdog adopts the conceptual 2-tier (Forward / Override) — a
//   silent command link converts to a "fly straight" neutral hold so
//   stuck servos cannot run a vehicle into the ground. PROVENANCE.md
//   §3 row dated 2026-05-16 documents this influence; the
//   implementation here is hand-authored.
//
// State machine:
//
//             ┌─────────────────────────────┐
//             │ first observe (any fresh?)  │  → Fresh, last = now
//             └─────────────────────────────┘
//                       │
//                       ▼
//        ┌──────────┐   fresh=true, last := now    ┌──────────┐
//        │  Fresh   │ ────────────────────────────▶│  Fresh   │
//        └──────────┘                              └──────────┘
//             │
//             │  fresh=false  &&  now − last > timeout
//             ▼
//        ┌──────────┐
//        │ Tripped  │  (rising edge → ++trip_count)
//        └──────────┘
//             │
//             │  fresh=true, last := now
//             ▼
//        ┌──────────┐
//        │  Fresh   │  (recovery — does NOT increment trip_count)
//        └──────────┘
//
// Determinism:
//   `observe(fresh, now_us)` is a pure function of (cfg, last_command_us,
//   trip_count, state). Two `Watchdog`s constructed with identical
//   `WatchdogConfig` and driven through the same `(fresh, now_us)` trace
//   produce identical `(action, state, trip_count)` traces — locked by
//   `test_watchdog_determinism`.

#pragma once

#include <array>
#include <chrono>
#include <cstdint>

#include "i_servo_hal.hpp"   // for kFinChannels

namespace jihad::bridge {

struct WatchdogConfig {
    // Maximum tolerated gap between consecutive fresh commands before
    // the watchdog trips. Default = 100 ms — matches J-R4.8.3
    // SR-BRIDGE-WATCHDOG-001 acceptance text.
    std::chrono::milliseconds timeout {std::chrono::milliseconds(100)};

    // The 4-channel neutral position the daemon writes to the HAL while
    // the watchdog is Tripped. Default 0 rad on every fin (centred).
    std::array<double, kFinChannels> neutral_fin_rad {};
};

class Watchdog {
public:
    // CLOSED-ENUM (Rule #24): adding Watchdog::State requires:
    //   - watchdog.cpp observe() transition + every external reader
    //   - test_watchdog.cpp + bridge daemon downstream policy
    //   - DAL B reviewer pass (drives flight-critical fail-safe override)
    // Rationale: 2 states (Fresh = forward, Tripped = override) cover the
    // canonical watchdog binary lifecycle. A new state = new safety-state
    // requiring SR + reviewer signoff.
    enum class State  : uint8_t { Fresh = 0, Tripped = 1 };
    // CLOSED-ENUM (Rule #24): adding Watchdog::Action requires:
    //   - watchdog.cpp observe() return + bridge daemon dispatcher
    //   - test_watchdog.cpp + actuator HAL invocation path
    //   - DAL B reviewer pass (drives every actuator command tick)
    // Rationale: 2 actions (Forward operator cmd / Override to neutral
    // fins) cover the canonical watchdog binary action. A new action =
    // new safety-response policy.
    enum class Action : uint8_t { Forward = 0, Override = 1 };

    explicit Watchdog(WatchdogConfig cfg);

    // Per-tick observation. Returns the action the daemon should take.
    // `now_us` is the daemon's wall clock for this tick (any
    // monotonically-non-decreasing value will do — we never compare to
    // wall time, only to the previous `last_command_us`).
    Action observe(bool fresh_command_arrived, uint64_t now_us) noexcept;

    // Read-only observers — safe from any thread but every read
    // returns a point-in-time snapshot.
    State    state()           const noexcept { return state_; }
    uint64_t trip_count()      const noexcept { return trip_count_; }
    uint64_t last_command_us() const noexcept { return last_command_us_; }
    uint64_t timeout_us()      const noexcept { return timeout_us_; }

    const std::array<double, kFinChannels>& neutral() const noexcept {
        return cfg_.neutral_fin_rad;
    }

    const WatchdogConfig& config() const noexcept { return cfg_; }

    // Test-only helper: rewind the state machine to "uninitialised" so a
    // single test can drive multiple observe sequences from a clean
    // slate.
    void reset_for_test() noexcept;

private:
    WatchdogConfig cfg_;
    uint64_t       timeout_us_       {0};
    uint64_t       last_command_us_  {0};
    uint64_t       trip_count_       {0};
    State          state_            {State::Fresh};
    // Separate from last_command_us_==0 sentinel: when steady_clock is
    // very close to t_origin_, two consecutive ticks can both report
    // wall_us = 0, in which case treating 0 as "uninitialised" plus
    // coercing to 1 caused a phantom backward jump (now_us=0 < last=1
    // → unsigned underflow → false trip). Track init via a bool.
    bool           initialized_      {false};
};

}  // namespace jihad::bridge
