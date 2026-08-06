// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/rt_watchdog.hpp — Scheduler-aware wrapper around IWatchdog.
// @req SR-AVL-003
//
// What it adds on top of `jihad::hal::IWatchdog`
// ----------------------------------------------
// * Slot allocation table keyed by `std::string_view` so callers do not
//   have to track raw `WatchdogSlot` integers.
// * `kick(name)` overload that hashes once on first use.
// * `poll_all(now)` convenience used by the SOFT_RT thread.
// * `record_safe_state_event` hook that the timeout callback fires —
//   Phase 9 will subscribe to it.
//
// We deliberately do NOT mirror every IWatchdog API.  Use the underlying
// pointer for advanced control (enable/disable, capacity introspection).

#pragma once

#include <atomic>
#include <cstdint>
#include <string_view>

#include "hal/i_watchdog.hpp"
#include "clock.hpp"

namespace jihad::rt {

class RtWatchdog {
public:
    static constexpr size_t kMaxSlots = 16;

    using TimeoutCallback = void(*)(std::string_view module_name, void* user_data);

    explicit RtWatchdog(jihad::hal::IWatchdog& backend) noexcept;

    // Register a module with a deadline budget.  Returns true on
    // success, false if the table is full or the backend rejects.
    bool register_module(std::string_view name,
                         uint32_t deadline_ms,
                         TimeoutCallback cb = nullptr,
                         void* user_data = nullptr) noexcept;

    // Hot-path kick: O(N) lookup the first time, O(1) thereafter via
    // an in-place hash cache.  Returns false if the module is not
    // registered.
    bool kick(std::string_view name) noexcept;

    // SOFT_RT thread calls this every ~100 ms (10 Hz).
    void poll_all(Timestamp_us now_us) noexcept;

    // Counters surfaced for SR-AVL-003 verification + telemetry.
    struct Stats {
        uint64_t total_kicks       {0};
        uint64_t total_misses      {0};
        uint64_t safe_state_events {0};
    };
    Stats stats() const noexcept;

    // Most recent miss latency in microseconds — populated by the
    // backend through poll_all.  Used by SR-AVL-003 acceptance test
    // (`< 2 ms`).
    Duration_us last_miss_latency_us() const noexcept;

private:
    struct SlotEntry {
        std::atomic<bool>            active   {false};
        char                         name[16] {0};
        jihad::hal::WatchdogSlot     hw_slot  {jihad::hal::WATCHDOG_INVALID_SLOT};
        TimeoutCallback              cb       {nullptr};
        void*                        user_data{nullptr};
    };

    static void hw_timeout_thunk(jihad::hal::WatchdogSlot slot, void* user_data) noexcept;

    SlotEntry* find_slot(std::string_view name) noexcept;

    jihad::hal::IWatchdog&       backend_;
    SlotEntry                    slots_[kMaxSlots];
    std::atomic<uint64_t>        kicks_total_     {0};
    std::atomic<uint64_t>        misses_total_    {0};
    std::atomic<uint64_t>        safe_state_evts_ {0};
    std::atomic<Duration_us>     last_miss_lat_us_{0};
};

}  // namespace jihad::rt
