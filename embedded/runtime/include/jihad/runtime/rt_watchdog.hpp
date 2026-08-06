// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/rt_watchdog.hpp
// @req SR-RT-WDG-001
//
// Sprint A.5 — Real-time software watchdog.
//
// Sits between the WcetMonitor (software policy) and the IWDG driver
// (hardware safety primitive).  The RtWatchdog is the **only** entity
// allowed to call `Iwdg::refresh()` in production firmware.  It refuses
// to refresh the IWDG when any of the following is true:
//
//   * The WcetMonitor reports an out-of-budget condition.
//   * Any registered "checkpoint" channel has missed its deadline (a
//     channel = a logical heartbeat from a critical task, e.g.
//     `nav_step` must check in every 5 ms).
//   * The mission has been explicitly disarmed via `force_starve()`
//     (e.g., uncommanded actuator energization detected → let IWDG
//     reset the MCU to a known good state).
//
// Two layers:
//
//   1. Pure LOGIC: `evaluate_decision()` — given a snapshot of channel
//      check-ins, a WcetReport, and the current time, decide whether
//      the IWDG should be fed.  No MMIO, no syscalls, exhaustive
//      host coverage.
//
//   2. Stateful WRAPPER: `class RtWatchdog` — keeps channel state,
//      counters, owns the optional callback into `Iwdg::refresh()`.
//
// Channels:
//   * Up to `kMaxChannels` (default 8) logical heartbeats can be
//     registered.  Each has a name + max-silence-budget.
//   * Channels report check-ins via `checkpoint(channel_id, now_us)`.
//     Designed to be ISR-safe (atomic store of a timestamp).
//
// Threading:
//   * `checkpoint()` is called from many task contexts (one per
//     channel) — uses `std::atomic<uint64_t>` per channel.
//   * `tick()` is called from ONE scheduler task (typically the
//     same `health_step` that polls the WcetMonitor) — single-reader.

#pragma once

#include <array>
#include <atomic>
#include <cstdint>

#include "jihad/platform/stm32/iwdg.hpp"
#include "jihad/rt/clock.hpp"
#include "jihad/runtime/wcet_monitor.hpp"

namespace jihad::runtime {

constexpr std::size_t kRtWdgMaxChannels = 8;

struct RtWdgChannelConfig {
    const char*       name           = nullptr;    // null-terminated; lifetime ≥ monitor
    rt::Duration_us   max_silence_us = 0;          // 0 = disabled
};

// Snapshot of a single channel — useful for telemetry.
struct RtWdgChannelState {
    const char*       name           = nullptr;
    rt::Duration_us   max_silence_us = 0;
    rt::Timestamp_us  last_checkpoint_us = 0;      // 0 = never seen
    uint64_t          checkpoints    = 0;
    bool              starved        = false;
};

// Aggregate decision returned by `evaluate_decision` / `tick`.
struct RtWdgDecision {
    bool     should_refresh_iwdg = true;
    uint8_t  starved_channel_mask = 0;             // bit n = channel n is starved
    bool     wcet_blocking        = false;          // WCET monitor said no
    bool     forced_starve        = false;          // operator override
    // Index of the FIRST starved channel; -1 if none.
    int      first_starved_index  = -1;
};

class RtWatchdog {
public:
    using ChannelMask = uint8_t;
    static_assert(kRtWdgMaxChannels <= 8, "ChannelMask is 8-bit");

    // The IWDG pointer may be nullptr — useful in tests where we want
    // to verify the decision logic without an actual driver.  When
    // present, `tick()` calls `iwdg->refresh()` on a positive decision.
    explicit RtWatchdog(platform::stm32::iwdg::Iwdg* iwdg = nullptr) noexcept;

    // Register a channel.  Returns the channel index (0..kRtWdgMaxChannels-1)
    // or -1 if the table is full.  Must be called BEFORE the scheduler
    // starts feeding the watchdog.
    int add_channel(const RtWdgChannelConfig& cfg) noexcept;

    // Number of registered channels.
    std::size_t channel_count() const noexcept { return channel_count_; }

    // Report a check-in from `channel_id` at `now_us`.  ISR-safe.
    // Out-of-range or never-registered channels are silently ignored
    // (defensive — we don't want a typo to crash a fault handler).
    void checkpoint(int channel_id, rt::Timestamp_us now_us) noexcept;

    // Force-disable refreshes until `clear_force_starve()` is called.
    // Used by emergency stop / arming-disable / FDIR escalation.
    void force_starve(const char* reason = nullptr) noexcept;
    void clear_force_starve() noexcept;
    bool is_force_starved() const noexcept;

    // Evaluate the decision and (optionally) feed the IWDG.  Returns
    // the decision so callers can take additional action on starvation
    // (telemetry, RtLogger emit, etc.).
    RtWdgDecision tick(rt::Timestamp_us       now_us,
                       const WcetReport&      wcet) noexcept;

    // Read-only snapshot of a single channel.  Returns false if index
    // is out of range.
    bool read_channel(int channel_id, RtWdgChannelState* out) const noexcept;

    // Total number of times `tick()` decided to refresh, decided to
    // starve, and the most recent decision.
    uint64_t refresh_count() const noexcept { return refresh_count_; }
    uint64_t starve_count()  const noexcept { return starve_count_;  }
    RtWdgDecision last_decision() const noexcept { return last_decision_; }

    // Pure-logic helper exposed for host tests.  Given a fully-populated
    // array of channel states + a WcetReport + force-starve flag + the
    // current time, fills `out`.  Does not touch atomic channel state.
    static RtWdgDecision evaluate_decision(
        const RtWdgChannelState*   channels,
        std::size_t                channel_count,
        const WcetReport&          wcet,
        bool                       forced_starve,
        rt::Timestamp_us           now_us) noexcept;

private:
    // Internal per-channel atomic state.  Separated from the public
    // POD `RtWdgChannelState` so checkpoints can be lock-free.
    struct Channel {
        const char*                  name           = nullptr;
        rt::Duration_us              max_silence_us = 0;
        std::atomic<rt::Timestamp_us> last_us       {0};
        std::atomic<uint64_t>         checkpoints   {0};
    };

    platform::stm32::iwdg::Iwdg*           iwdg_       = nullptr;
    std::array<Channel, kRtWdgMaxChannels> channels_   {};
    std::size_t                            channel_count_ = 0;

    std::atomic<bool> forced_starve_ {false};

    uint64_t          refresh_count_ = 0;
    uint64_t          starve_count_  = 0;
    RtWdgDecision     last_decision_ {};
};

}  // namespace jihad::runtime
