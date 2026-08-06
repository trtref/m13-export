/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/task.hpp — Task descriptor used by Scheduler.
// @req SR-TIM-001
// @req SR-TIM-003
// @req SR-TIM-004
// @req SR-RES-003
//
// A `Task` is a value-type that registers (a) a callable, (b) a rate,
// (c) a deadline budget, and (d) a priority class.  The scheduler
// consumes a list of these and arranges them into the correct thread.
//
// Crucially: the callable is captured by `std::function`, but the
// scheduler stores it once at registration time and never copies it
// during steady-state operation.  Hot-path invocation goes through a
// raw pointer pulled from the function's storage, so no allocations
// happen per-tick.

#pragma once

#include <cstdint>
#include <functional>
#include <string>

#include "clock.hpp"

namespace jihad::rt {

// CLOSED-ENUM (Rule #24): adding Priority requires:
//   - task.cpp::priority_name() switch + scheduler dispatch branch
//   - posix_scheduler.cpp + freertos_scheduler.cpp mapping per priority
//   - WCET monitor + watchdog slot registration per priority
//   - DAL B reviewer pass (drives RT scheduling — affects flight timing)
// Rationale: 3 priorities cover the canonical hard-real-time / soft-RT /
// best-effort lattice (Stevens & Liu rate-monotonic theory). HARD_RT for
// 1kHz control + 200Hz nav, SOFT_RT for telemetry/health, BEST_EFFORT
// for I/O. A new priority = new RT band with its own analysis.
// Priority classes.  Map onto SCHED_FIFO + nice levels on POSIX and
// FreeRTOS task priorities on STM32.
enum class Priority : uint8_t {
    HARD_RT     = 0,   // 1 kHz control + 200 Hz nav.  SCHED_FIFO 90, prio 4.
    SOFT_RT     = 1,   // 50 Hz telemetry + 10 Hz health.  SCHED_FIFO 50, prio 2.
    BEST_EFFORT = 2,   // logging, file I/O.  SCHED_OTHER, idle hook.
};

const char* priority_name(Priority p) noexcept;

// Task descriptor.  Trivially copyable except for the std::function.
struct Task {
    // Stable identifier — must be unique per scheduler.  Used in WCET
    // monitor + watchdog slot registration.
    std::string name;

    // Steady-state execution rate (must divide evenly into the host
    // thread's tick rate; see Scheduler::add_task() for details).
    uint32_t rate_hz {1000};

    // Soft deadline — overruns are logged + counted by WcetMonitor but
    // do NOT abort the task.  0 means "use 1/rate_hz".
    Duration_us deadline_us {0};

    // Priority class — selects which thread runs the task.
    Priority prio {Priority::BEST_EFFORT};

    // The callable.  `void()` signature; a single instance is registered
    // once and reused per cycle.  Must be lifetime-stable for the
    // duration of the scheduler.  Hot-path code MUST avoid lambdas that
    // capture by-value large objects (they live in `std::function`'s
    // small-object buffer or, worse, on the heap).
    std::function<void()> step;

    // Optional one-shot init / teardown — run once on the owning thread
    // before/after the periodic loop starts.  Useful for thread-local
    // state (e.g. EKF resets) that must live in the same thread as
    // `step()`.
    std::function<void()> init;
    std::function<void()> shutdown;

    // Returns the effective deadline (auto-derived from rate when 0).
    Duration_us effective_deadline_us() const noexcept
    {
        return deadline_us == 0 ? from_hz(rate_hz) : deadline_us;
    }
};

}  // namespace jihad::rt
