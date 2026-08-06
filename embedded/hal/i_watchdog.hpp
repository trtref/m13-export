// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_watchdog.hpp — Per-module heartbeat watchdog interface.
// @req SR-HAL-001
// @req SR-FDIR-001
//
// Each *module* (EKF, Guidance, Control, Allocation, Telemetry, Sensors)
// owns an opaque slot in the watchdog and is required to call kick() at
// least every `timeout_ms` milliseconds.  When a slot misses its
// deadline the watchdog raises the timeout callback.
//
// The watchdog itself is *passive* — it does not steer the system into a
// safe state directly.  It only reports.  The supervisor (Phase 9 FDIR)
// decides what to do with the report (degrade / fail-over / restart).

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

// One slot per software module.  IDs are assigned by the watchdog at
// register time; they do not have to be contiguous.
using WatchdogSlot = uint8_t;
constexpr WatchdogSlot WATCHDOG_INVALID_SLOT = 0xFFu;

struct WatchdogStats {
    uint64_t kicks            {0};   // total successful kicks
    uint64_t missed_deadlines {0};   // total deadline misses
    Timestamp last_kick_us    {0};
    Timestamp last_miss_us    {0};
    uint32_t  timeout_ms      {0};
    bool      enabled         {false};
};

using WatchdogTimeoutCallback = void(*)(WatchdogSlot slot, void* user_data);

class IWatchdog {
public:
    virtual ~IWatchdog() = default;

    // Initialise the watchdog hardware/software.  Must be called before
    // any other method.  Multiple calls are idempotent.
    virtual HalStatus init() = 0;

    // Register a new module slot.  Returns the assigned slot ID, or
    // WATCHDOG_INVALID_SLOT on failure (e.g. table full).
    //
    //   name        — human-readable, ≤ 16 chars (truncated otherwise)
    //   timeout_ms  — deadline budget for one kick cycle
    //   on_timeout  — optional callback fired once per missed deadline
    //   user_data   — passed back to the callback
    virtual WatchdogSlot register_module(const char* name,
                                         uint32_t timeout_ms,
                                         WatchdogTimeoutCallback on_timeout = nullptr,
                                         void* user_data = nullptr) = 0;

    // Heart-beat: must be called at least once per `timeout_ms` for the
    // module to remain alive.
    virtual HalStatus kick(WatchdogSlot slot) = 0;

    // Enable/disable global watchdog action.  When disabled, kicks are
    // accepted but timeouts are not reported.  Useful during simulator
    // or HIL boot.
    virtual HalStatus enable()  = 0;
    virtual HalStatus disable() = 0;

    // Periodic check called by the scheduler (Phase 7) — examines all
    // slots and fires timeout callbacks for any whose deadlines lapsed.
    // The Linux/STM32 backends may run this from a timer thread; the
    // mock backend exposes it explicitly so tests can drive time
    // deterministically.
    virtual HalStatus poll(Timestamp now_us) = 0;

    // Inspect a slot's bookkeeping.
    virtual WatchdogStats stats(WatchdogSlot slot) const = 0;

    // Maximum number of slots the implementation supports.
    virtual std::size_t capacity() const = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
