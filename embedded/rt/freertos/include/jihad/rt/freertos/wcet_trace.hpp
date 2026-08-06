// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/include/jihad/rt/freertos/wcet_trace.hpp
//
// @req SR-RT-WCET-TRACE-001
//
// Sprint A.4 — Per-task Worst-Case Execution Time tracker for FreeRTOS.
//
// PROVENANCE — PX4 / NuttX reference files consulted:
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/src/px4/stm/stm32_common/
//      board_critmon/board_critmon.c`
//       — analogous per-task critmon consumer for NuttX.  JIHAD's
//         WcetTraceTable serves the same role for FreeRTOS-on-JIHAD,
//         but uses DWT cycle counts (via `Dwt::cycles()`) for higher
//         precision than NuttX's tick-based `up_critmon_gettime()`.
//   * FreeRTOS Kernel manual §3 "Run-Time Statistics" — defines the
//         `traceTASK_SWITCHED_IN(pxCurrentTCB)` and
//         `traceTASK_SWITCHED_OUT(pxCurrentTCB)` hook macros that
//         `FreeRTOSConfig.h` MUST define to invoke our C-linkage
//         entry points (`jihad_wcet_trace_switched_in` /
//         `_switched_out`).  We do NOT depend on
//         `configGENERATE_RUN_TIME_STATS` — we measure independently
//         using `xTaskGetTickCount()` or `Dwt::cycles()`.
//
// ──────────────────────────────────────────────────────────────────────
// Design contract
// ──────────────────────────────────────────────────────────────────────
//
// The `WcetTraceTable` is a fixed-capacity, allocation-free associative
// store mapping `TaskHandle_t → PerTaskWcetSlot{…}`.  The hot path is
// the pair of switch-in/out hooks — each is exactly:
//   1. Linear-probe lookup over up to `kMaxTasks` slots.
//   2. If miss: early-return (unregistered tasks like IDLE / Tmr Svc
//      are silently ignored — DAL-aware: only registered flight tasks
//      contribute to the WCET picture).
//   3. If hit:
//      switched_in:  `last_switch_in_us := now_us`  (single store)
//      switched_out: compute iter_us, update peak + iterations +
//                    deadline_misses + sum_iter_us  (≤ 6 stores)
//
// All counters are `std::atomic<uint64_t>` so the `poll()` consumer
// (typically the 10 Hz health task on a different priority) can read
// without data races.  The `poll()` is NOT seqlock-protected — a poll
// concurrent with a switch may observe an inconsistent (iter, peak,
// count) triple FOR ONE TASK.  Documented as acceptable for telemetry
// (DAL-B); promote to seqlock if a DAL-A consumer demands it.
//
// Capacity rationale: 8 slots matches `RtWatchdog::kMaxChannels`.  The
// JIHAD flight loop today has 4 tasks (nav, control, telemetry,
// health); 8 leaves room for future RX / GCS / failover tasks without
// re-sizing. (FTS task slot REMOVED 2026-05-12 — fire-and-forget
// tactical scope, no RF uplink, see HARDWARE_MASTER_PLAN.md v1.15.)

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

namespace jihad::rt::freertos {

// ──────────────────────────────────────────────────────────────────────
// Per-task report POD — snapshot returned by `poll()`.
// ──────────────────────────────────────────────────────────────────────

inline constexpr std::size_t kMaxTraceTasks = 8;
inline constexpr std::size_t kTraceNameCap  = 16;

struct PerTaskWcetSlotSnapshot {
    // Stable identity captured at registration.
    void*    handle           = nullptr;
    char     name[kTraceNameCap] = {};
    uint64_t deadline_us      = 0;

    // Live counters captured at poll time.
    uint64_t last_switch_in_us = 0;
    uint64_t last_iter_us      = 0;
    uint64_t peak_iter_us      = 0;
    uint64_t iterations        = 0;
    uint64_t deadline_misses   = 0;
    uint64_t sum_iter_us       = 0;
};

struct PerTaskWcetReport {
    // Number of valid slots in `slots` — typically equals the count of
    // registered tasks (4 for the default JIHAD flight loop).
    std::size_t              populated = 0;
    PerTaskWcetSlotSnapshot  slots[kMaxTraceTasks] = {};

    // Total number of `poll()` invocations on the owning table.
    uint64_t                 polls_total = 0;
};

// Pure-logic violation report for `evaluate_logic`.
struct PerTaskViolation {
    bool        any_violation    = false;
    std::size_t offending_slot   = kMaxTraceTasks;   // sentinel
    enum Cause : uint8_t {
        kNone               = 0,
        kPeakIterBudget     = 1,
        kDeadlineMisses     = 2,
    } cause = kNone;
};

// ──────────────────────────────────────────────────────────────────────
// WcetTraceTable — the table itself.
// ──────────────────────────────────────────────────────────────────────

class WcetTraceTable {
public:
    // ---------- Registration (call BEFORE scheduler start) ----------

    // Register a task with its deadline budget (microseconds).  Returns
    // false if `handle == nullptr`, the table is full, or `handle` is
    // already registered.  Idempotent registration is intentionally
    // refused so the caller catches double-init bugs.
    bool register_task(void*       handle,
                       const char* name,
                       uint64_t    deadline_us) noexcept;

    // ---------- Hot-path hooks (ISR-safe, allocation-free) ----------

    // Called from `traceTASK_SWITCHED_IN(pxCurrentTCB)` macro.  Stamps
    // the task's switch-in time.  Unregistered handles are ignored
    // (FreeRTOS internal tasks like IDLE/Tmr Svc).
    //
    // `now_us` should be the host-wide monotonic microsecond clock.
    // Production firmware passes `Dwt::cycles_to_us(Dwt::cycles())`;
    // tests pass any deterministic value.
    void on_task_switched_in(void* handle, uint64_t now_us) noexcept;

    // Called from `traceTASK_SWITCHED_OUT(pxCurrentTCB)` macro.
    // Computes iter_us = (now_us - last_switch_in_us), updates peak,
    // iterations, sum, and bumps deadline_misses if iter_us >
    // deadline_us.  If `last_switch_in_us` is 0 (first switch_out
    // before any switch_in for this task), the call is a no-op.
    void on_task_switched_out(void* handle, uint64_t now_us) noexcept;

    // ---------- Telemetry consumer (call from a lower-priority task) ----------

    // Returns a snapshot of the table.  Increments `polls_total`.
    // The snapshot is copy-constructed onto the caller's stack —
    // allocation-free.  Each slot is read via atomic-load.
    PerTaskWcetReport poll() noexcept;

    // Clear all hot-path counters (`last_*`, `peak_*`, `iterations`,
    // `deadline_misses`, `sum_iter_us`).  Keeps the registration.
    // Single-threaded (test teardown or post-bootstrap reset).
    void reset_stats() noexcept;

    // Lookup the slot index for `handle`.  Returns -1 if unregistered.
    int find_slot(void* handle) const noexcept;

    // How many slots are populated by `register_task`.
    std::size_t count() const noexcept { return count_; }

    static constexpr std::size_t capacity() noexcept { return kMaxTraceTasks; }

    // ---------- Pure-logic helper (host testable, no table needed) ----------

    // Examine a previously captured report against per-slot budgets.
    // `peak_iter_budget_us` MUST be a pointer to an array of at least
    // `report.populated` entries; a zero entry disables the check for
    // that slot.  `max_total_deadline_misses` caps the SUM of
    // `deadline_misses` across every slot.
    //
    // Writes into `*out_violation` and returns true on the FIRST
    // violation encountered (deterministic ordering: slot 0 first).
    // Returns false when every slot is within budget.
    static bool evaluate_logic(const PerTaskWcetReport& report,
                               uint64_t                 max_total_deadline_misses,
                               const uint64_t*          peak_iter_budget_us,
                               PerTaskViolation*        out_violation) noexcept;

private:
    struct Slot {
        // Identity — set once at registration, then read-only on the
        // hot path.  `std::atomic<void*>` so a concurrent `find_slot`
        // never observes a torn pointer (the FreeRTOS hot path may
        // invoke the hook before `register_task` returns on a system
        // where tasks are created live; today we forbid that, but
        // the atomic is cheap insurance).
        std::atomic<void*>    handle      {nullptr};
        char                  name[kTraceNameCap] = {};
        uint64_t              deadline_us = 0;

        // Counters — hot-path single-writer-per-slot, multi-reader.
        //
        // `last_switch_in_us == UINT64_MAX` is the "no switch-in
        // observed" sentinel (so a real switch-in at t=0 stays
        // distinguishable from the initial state).  `register_task`
        // calls `reset_counters()` which installs the sentinel before
        // the slot is published; unregistered slots leave it at 0
        // but those slots are never touched by `find_slot` because
        // `count_` excludes them.
        std::atomic<uint64_t> last_switch_in_us {0};
        std::atomic<uint64_t> last_iter_us      {0};
        std::atomic<uint64_t> peak_iter_us      {0};
        std::atomic<uint64_t> iterations        {0};
        std::atomic<uint64_t> deadline_misses   {0};
        std::atomic<uint64_t> sum_iter_us       {0};

        void reset_counters() noexcept;
    };

    Slot                  slots_[kMaxTraceTasks] = {};
    std::size_t           count_                  = 0;
    std::atomic<uint64_t> polls_total_           {0};
};

// ──────────────────────────────────────────────────────────────────────
// Global registry — the FreeRTOS `traceTASK_SWITCHED_IN/OUT` macros
// invoke the C-linkage entry points below; the entry points forward
// to the currently installed table.  This indirection lets us:
//   * Compile the C entry points into a single TU without dragging
//     the entire `WcetTraceTable` definition into `FreeRTOSConfig.h`.
//   * Swap the active table for tests (`install_global_table` /
//     `clear_global_table`).
// ──────────────────────────────────────────────────────────────────────

// Install `*table` as the active sink for the C-linkage hook entries.
// Pass `nullptr` (or call `clear_global_table()`) to deactivate.
// The caller MUST keep `*table` alive at least until the next call.
void install_global_table(WcetTraceTable* table) noexcept;

// Returns the active table (or nullptr if none).  ISR-safe.
WcetTraceTable* installed_table() noexcept;

// Synonym for `install_global_table(nullptr)`.
void clear_global_table() noexcept;

}  // namespace jihad::rt::freertos

// ──────────────────────────────────────────────────────────────────────
// C-linkage entry points — exported under C symbol names so the
// FreeRTOSConfig.h macros can forward to them without C++ name
// mangling concerns.  Define `traceTASK_SWITCHED_IN(pxCurrentTCB)` /
// `traceTASK_SWITCHED_OUT(pxCurrentTCB)` to call these.
//
// Suggested `FreeRTOSConfig.h` snippet:
//
//   extern "C" {
//     void jihad_wcet_trace_switched_in (void* task_handle, uint64_t now_us);
//     void jihad_wcet_trace_switched_out(void* task_handle, uint64_t now_us);
//   }
//   #define traceTASK_SWITCHED_IN()
//       jihad_wcet_trace_switched_in (pxCurrentTCB, jihad_wcet_now_us())
//   #define traceTASK_SWITCHED_OUT()
//       jihad_wcet_trace_switched_out(pxCurrentTCB, jihad_wcet_now_us())
//
//   (line continuations are intentionally omitted in this doc block; the
//   real FreeRTOSConfig.h adds the trailing `\` before each newline.)
//
// `jihad_wcet_now_us()` is a thin user-supplied helper that returns
// the monotonic µs clock (production: `Dwt::cycles_to_us(Dwt::cycles())`;
// host stub: `xTaskGetTickCount()`).
// ──────────────────────────────────────────────────────────────────────

extern "C" {

// Forward `traceTASK_SWITCHED_IN` to the installed table.  No-op when
// no table is installed.  Allocation-free, exception-free, ISR-safe.
void jihad_wcet_trace_switched_in(void* task_handle, uint64_t now_us) noexcept;

// Forward `traceTASK_SWITCHED_OUT` to the installed table.
void jihad_wcet_trace_switched_out(void* task_handle, uint64_t now_us) noexcept;

}  // extern "C"
