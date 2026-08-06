// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/wcet_monitor.hpp
// @req SR-WCET-001
//
// Sprint A.4 — Worst-Case Execution Time monitor.
//
// The scheduler already tracks per-thread `peak_iter_us` + `last_iter_us`
// + `last_jitter_us` + `peak_jitter_us` + `deadline_misses` (atomic
// counters updated on every tick — zero overhead for the hot path).
//
// `WcetMonitor` consumes those stats periodically and:
//
//   1. Maintains a high-water mark across the entire mission (the
//      scheduler's `peak_*` fields never decrease, but a future
//      "reset peaks" feature could; the monitor's running peaks are
//      independent and survive scheduler-internal resets).
//
//   2. Computes a delta in `deadline_misses` since the previous poll
//      so callers can detect a recent miss without first observing the
//      absolute count.
//
//   3. Compares each metric against a `WcetBudget` and emits a single
//      `WcetReport`.  The caller (typically the RtWatchdog) uses the
//      report to decide whether to refresh the IWDG.
//
//   4. Fires an optional `ViolationCallback` on budget exceedance — for
//      telemetry / RtLogger emission / immediate FDIR action.
//
// Design choices:
//
//   * Pure-poll model.  No callbacks-into-scheduler — the Scheduler
//     interface stays frozen (its v0.1.0 ABI is closed).
//   * Allocation-free.  All fields are POD or pointers.  Safe to
//     instantiate at file scope or function-local-static.
//   * Single-thread.  Intended to be polled from one scheduler task
//     (typically `health_step` at 10 Hz).  The Scheduler's `stats()`
//     is internally seqlock-safe so the read is lock-free.

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/rt/clock.hpp"
#include "jihad/rt/scheduler.hpp"

namespace jihad::runtime {

// Per-priority-class WCET budget.  All limits in microseconds.  A zero
// limit disables the check for that class.
struct WcetBudget {
    rt::Duration_us hard_rt_iter_max_us       = 800;    // 80 % of 1 ms tick @ 1 kHz
    rt::Duration_us hard_rt_jitter_max_us     = 200;
    rt::Duration_us soft_rt_iter_max_us       = 16'000; // 80 % of 20 ms tick @ 50 Hz
    rt::Duration_us soft_rt_jitter_max_us     = 4'000;
    rt::Duration_us best_effort_iter_max_us   = 0;       // 0 = disabled
    rt::Duration_us best_effort_jitter_max_us = 0;

    // Maximum total deadline misses tolerated within a single poll
    // window.  Zero = strict (any new miss is a violation).
    uint64_t hard_rt_max_misses_per_window     = 0;
    uint64_t soft_rt_max_misses_per_window     = 3;
    uint64_t best_effort_max_misses_per_window = 100;
};

// Snapshot returned by `poll()`.  Callers can inspect every field;
// `all_within_budget` is the headline yes/no.
struct WcetReport {
    bool             all_within_budget = true;

    // Running high-water marks since construction or last `reset()`.
    rt::Duration_us  hard_rt_peak_iter_us       = 0;
    rt::Duration_us  hard_rt_peak_jitter_us     = 0;
    rt::Duration_us  soft_rt_peak_iter_us       = 0;
    rt::Duration_us  soft_rt_peak_jitter_us     = 0;
    rt::Duration_us  best_effort_peak_iter_us   = 0;
    rt::Duration_us  best_effort_peak_jitter_us = 0;

    // Deadline miss deltas since the previous poll.
    uint64_t hard_rt_misses_delta     = 0;
    uint64_t soft_rt_misses_delta     = 0;
    uint64_t best_effort_misses_delta = 0;

    // Absolute totals (mirror of scheduler stats at poll time).
    uint64_t hard_rt_misses_total     = 0;
    uint64_t soft_rt_misses_total     = 0;
    uint64_t best_effort_misses_total = 0;

    // Number of poll() calls since construction.
    uint64_t polls_total = 0;

    // Fixed-size buffer for the violation reason.  Empty when within
    // budget.  Truncated to capacity − 1 + NUL.  Single-thread, no
    // heap.
    static constexpr std::size_t kReasonCap = 96;
    char violation_reason[kReasonCap] = {};
};

class WcetMonitor {
public:
    using ViolationCallback = void (*)(const WcetReport& report,
                                       void*             user) noexcept;

    // `sch` must outlive the monitor.  May be nullptr in tests that
    // hand a `WcetReport` to `evaluate_logic()` directly.
    WcetMonitor(rt::Scheduler*    sch,
                WcetBudget        budget,
                ViolationCallback callback = nullptr,
                void*             user     = nullptr) noexcept;

    // Poll the scheduler, update running peaks, compute deltas,
    // evaluate budget, fire callback if violated.  Returns the report
    // by value.  Safe to call when scheduler is not running (returns
    // a zero report).
    WcetReport poll() noexcept;

    // Apply a new budget (e.g. tightened by mission phase).  Effective
    // on the next `poll()`.
    void set_budget(const WcetBudget& budget) noexcept;
    const WcetBudget& budget() const noexcept { return budget_; }

    // Reset running peaks + the previous-stats anchor.  Useful after a
    // known transient (sensor warmup, first GPS fix).  Does NOT clear
    // the absolute miss totals reported by the scheduler.
    void reset() noexcept;

    // Read-only access to the latest report for cheap re-reads without
    // re-polling.  Updated only by `poll()`.
    const WcetReport& last_report() const noexcept { return last_report_; }

    // Number of times the budget was violated across this monitor's
    // lifetime.  Compared to `last_report().polls_total` to compute
    // the violation rate.
    uint64_t violation_count() const noexcept { return violation_count_; }

    // Pure-logic helper exposed for host testing.  Given a candidate
    // report (already filled with peaks + miss deltas) and a budget,
    // populate `out_report->all_within_budget` and
    // `out_report->violation_reason`.  Does not touch a scheduler.
    static void evaluate_logic(const WcetBudget& budget,
                               WcetReport*       out_report) noexcept;

private:
    void format_reason(char        (&dst)[WcetReport::kReasonCap],
                       const char* msg) noexcept;

    rt::Scheduler*       sch_              = nullptr;
    WcetBudget           budget_           {};
    ViolationCallback    callback_         = nullptr;
    void*                callback_user_    = nullptr;

    rt::SchedulerStats   prev_stats_       {};
    bool                 has_prev_         = false;

    WcetReport           last_report_      {};
    uint64_t             violation_count_  = 0;
};

}  // namespace jihad::runtime
