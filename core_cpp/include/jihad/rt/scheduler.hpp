/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/scheduler.hpp — Abstract Scheduler interface.
// @req SR-TIM-001
// @req SR-TIM-002
// @req SR-TIM-003
// @req SR-TIM-004
// @req SR-RES-003
//
// Concrete implementations:
//   * `core_cpp/src/rt/posix_scheduler.cpp` — pthread + SCHED_FIFO.
//   * `embedded/rt/freertos/freertos_scheduler.cpp` — xTaskCreate.
//   * `embedded/rt/px4/px4_scheduler_bridge.cpp` — uORB work_queue.
//
// Lifecycle:
//      Scheduler s;
//      s.set_clock(steady_clock());   // default; rarely overridden
//      s.add_task({"control", 1000, 1000, Priority::HARD_RT, control_step});
//      s.add_task({"nav",      200, 5000, Priority::HARD_RT, nav_step});
//      s.add_task({"tlm",       50,    0, Priority::SOFT_RT, tlm_step});
//      s.start();
//      ... mission run ...
//      s.stop();          // joins all threads cleanly
//
// Threading model: a `Scheduler` owns *exactly three threads*:
//   1. Hard RT — runs all HARD_RT tasks coop-style at gcd(rates).
//   2. Soft RT — runs all SOFT_RT tasks coop-style at their gcd.
//   3. Best Effort — runs all BEST_EFFORT tasks coop-style at their gcd.
// All three threads live for the lifetime of the scheduler.

#pragma once

#include <cstdint>
#include <memory>
#include <vector>

#include "clock.hpp"
#include "task.hpp"

namespace jihad::rt {

// Per-thread runtime statistics.  Snapshot is taken atomically by
// `Scheduler::stats()` under a Seqlock — readers see a consistent
// view without blocking the hot path.
struct ThreadStats {
    Priority   priority {Priority::BEST_EFFORT};
    uint64_t   ticks_executed   {0};
    uint64_t   deadline_misses  {0};
    Duration_us last_jitter_us  {0};
    Duration_us peak_jitter_us  {0};
    Duration_us last_iter_us    {0};   // wall-clock for last full iteration
    Duration_us peak_iter_us    {0};
    bool       is_running       {false};
};

struct SchedulerStats {
    ThreadStats hard_rt;
    ThreadStats soft_rt;
    ThreadStats best_effort;
    Timestamp_us start_time_us {0};
    Timestamp_us now_us        {0};
};

// Configuration knobs — sensible defaults for development; tuned per
// platform via `set_config()` before `start()`.
struct SchedulerConfig {
    // Pin the Hard RT thread to this CPU (0-based).  -1 means "let the
    // kernel decide".  Recommended: pass an `isolcpus` core on Jetson.
    int hard_rt_cpu {-1};

    // SCHED_FIFO priority for each class.  Ignored on non-RT kernels
    // (graceful fallback to SCHED_OTHER + nice).
    int hard_rt_fifo_prio {90};
    int soft_rt_fifo_prio {50};

    // Lock all current + future memory pages.  Recommended ON for
    // flight; auto-disabled when the process lacks CAP_IPC_LOCK.
    bool mlockall {true};

    // Enable PR_SET_NAME on each thread (visible in `top`/`htop`).
    bool set_thread_names {true};
};

class Scheduler {
public:
    virtual ~Scheduler() = default;

    // Override the clock — primarily for tests that drive virtual time.
    virtual void set_clock(ISteadyClock& clk) = 0;

    // Apply configuration.  Must be called BEFORE `start()`.
    virtual void set_config(const SchedulerConfig& cfg) = 0;

    // Register a task.  Tasks added after `start()` returns INVALID_ARG.
    virtual bool add_task(Task task) = 0;

    // Blocking start: spawns the three threads, returns when all are up.
    // Subsequent `add_task` calls are rejected.
    virtual bool start() = 0;

    // Cooperative shutdown — sets the run flag false and joins all
    // threads.  Called automatically by the destructor.
    virtual void stop() = 0;

    // Atomic snapshot of all internal counters.
    virtual SchedulerStats stats() const = 0;

    // True after start() and before stop().
    virtual bool is_running() const = 0;

    virtual const char* name() const = 0;
};

// Concrete factory — picks the right backend for the current platform.
// Linux/Jetson → POSIX backend.  Future cross-builds will use
// preprocessor switches.
std::unique_ptr<Scheduler> make_scheduler();

}  // namespace jihad::rt
