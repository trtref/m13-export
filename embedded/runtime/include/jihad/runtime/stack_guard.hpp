// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/stack_guard.hpp
// @req SR-STACK-GUARD-001
//
// Sprint D — per-task stack overflow watermark monitor.
//
// Two layers in the same split used by `iwdg.hpp` / `mpu.hpp` /
// `heap_guard.hpp` / `wcet_trace.hpp`:
//
//   1. Pure LOGIC: `paint_stack_canary()`, `measure_stack_watermark()`,
//      `validate_region()`, `compute_safety_margin_pct()` — operate on
//      caller-provided memory ranges. Zero coupling to MPU / FreeRTOS.
//      Exhaustively host-testable.
//
//   2. MANAGER: `StackGuardManager` — fixed-capacity registry of task
//      regions + per-task `PerTaskStackStats` snapshot, polled by the
//      10 Hz health task. Overflow events surface via a caller-installed
//      callback (`install_overflow_hook`) — the FreeRTOS
//      `vApplicationStackOverflowHook` and the MemManage MPU trip
//      handler are the two upstream call sites.
//
// PROVENANCE — Layer 2.1 references (algorithm only, NO source copied):
//   * `PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/src/common/
//     arm_checkstack.c` — the canary-walk algorithm (paint with a
//     sentinel 4-byte word, then scan upward for the first non-sentinel
//     word; high-water-mark = total - remaining_color_words * 4).
//     Re-implemented under Apache-2.0 (NuttX is Apache-2.0; the JIHAD
//     copy is independent code matching the same algorithm).
//   * `PX4-Autopilot/platforms/nuttx/NuttX/apps/system/stackmonitor/
//     stackmonitor.c` — the polled-monitor task structure (read-only
//     reference for the manager's `poll()` design).
//
// Sentinel choice: 0xDEADBEEF — distinct from 0x00 (default-zero BSS)
// and 0xFFFFFFFF (erased flash) so a half-formed canary is detectable.
// PX4 / NuttX use STACK_COLOR = 0xDEADBEEF too; this is industry-standard.
//
// Hot-path discipline:
//   * `paint_stack_canary()` runs ONCE per task before `Scheduler::start()`.
//   * `measure_stack_watermark()` runs at 10 Hz from the health task —
//     a 4 KB stack scan @ 480 MHz ≈ 2 µs which fits the SOFT_RT budget.
//   * `update_stats()` / `poll()` are atomic; no locks anywhere.
//   * `on_overflow_detected()` is ISR-safe (single atomic store + name copy).

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Constants
// ─────────────────────────────────────────────────────────────────────

// Default 32-bit sentinel — matches PX4 / NuttX STACK_COLOR convention.
constexpr uint32_t kDefaultStackCanary = 0xDEADBEEFu;

// Maximum registered tasks. 8 fits the standard 5-task flight loop plus
// 3 spare slots (BIT / mission / telemetry-tx).
constexpr uint8_t kMaxStackGuardTasks = 8;

// Task name buffer size (matches WcetTraceTable).
constexpr uint8_t kStackGuardNameLen = 16;

// Minimum stack guard band size (matches the MPU foundation guard of
// 256 B in `StandardLayout::stack_guard_size`). Software canary must
// not paint over the MPU-protected band.
constexpr uint32_t kMinProtectedGuardBytes = 32u;

// ─────────────────────────────────────────────────────────────────────
// LOGIC layer — pure functions over caller-provided memory ranges
// ─────────────────────────────────────────────────────────────────────

// User-facing task stack description. `stack_base` is the LOWEST
// address (push-down stack: SP starts at `stack_base + stack_size`).
// `uintptr_t` so the same struct works on 32-bit flight targets and
// 64-bit host test rigs without truncation.
struct TaskStackRegion {
    char       name[kStackGuardNameLen] = {};
    uintptr_t  stack_base               = 0;   // lowest address of stack allocation
    uint32_t   stack_size_bytes         = 0;   // total bytes
    uint32_t   protected_guard_bytes    = 32u; // bottom band the canary won't paint
    uint32_t   canary_color             = kDefaultStackCanary;
};

// Result of a watermark scan.
struct WatermarkResult {
    uint32_t total_bytes  = 0;  // stack_size_bytes
    uint32_t used_bytes   = 0;  // high-water-mark (= total - virgin_canary_bytes)
    uint32_t free_bytes   = 0;  // virgin canary bytes still untouched
    bool     exhausted    = false;  // canary fully overwritten down to guard
};

// Validate a TaskStackRegion. Returns false (without writing memory) if:
//   * stack_base is not 4-byte aligned
//   * stack_size_bytes is 0 or not 4-byte aligned
//   * stack_size_bytes < 64 (no room for canary + guard)
//   * protected_guard_bytes < kMinProtectedGuardBytes
//   * protected_guard_bytes > stack_size_bytes / 4 (too aggressive)
//   * (stack_base + stack_size_bytes) overflows uint32_t
bool validate_region(const TaskStackRegion& r) noexcept;

// Paint every 4-byte word in (stack_base + protected_guard_bytes ..
// stack_base + stack_size_bytes) with `r.canary_color`. The bottom-most
// `protected_guard_bytes` are left untouched (they are typically the
// MPU NoAccess band — writing there would trip the MPU).
//
// Returns false if `validate_region(r)` rejects the input. On success
// writes exactly `(stack_size_bytes - protected_guard_bytes) / 4` words.
bool paint_stack_canary(const TaskStackRegion& r) noexcept;

// Scan from `stack_base + protected_guard_bytes` upward for the first
// 4-byte word that does NOT equal the canary. Returns:
//   * `used_bytes` = `stack_size_bytes - (virgin_words * 4)`. This is
//     the high-water-mark conservatively — if the SP ever pushed
//     below a coloured word, we observe the overwrite.
//   * `free_bytes` = virgin_words * 4 (still-coloured bytes).
//   * `exhausted == true` when virgin_words == 0 (canary fully eaten).
//
// Safe to call concurrently with task execution — the scan is
// read-only and a torn word read is acceptable (worst-case it appears
// "used" when it's actually free; we err on the conservative side).
WatermarkResult measure_stack_watermark(const TaskStackRegion& r) noexcept;

// Return safety margin as a percentage 0-100. `0` = exhausted,
// `100` = canary fully virgin. Conservative integer math.
uint8_t compute_safety_margin_pct(const WatermarkResult& wm) noexcept;

// ─────────────────────────────────────────────────────────────────────
// MANAGER layer
// ─────────────────────────────────────────────────────────────────────

// Per-task stats slot held by the manager. Atomic where the poll
// thread (10 Hz) writes and the telemetry thread reads.
struct PerTaskStackStats {
    char     name[kStackGuardNameLen] = {};
    uint32_t total_bytes              = 0;
    uint32_t high_water_mark_bytes    = 0;  // max used_bytes ever observed
    uint32_t current_used_bytes       = 0;  // last poll
    uint32_t current_free_bytes       = 0;  // last poll
    uint64_t poll_count               = 0;
    uint64_t last_poll_us             = 0;
    uint32_t overflow_trips           = 0;  // bumped from on_overflow_detected
    uint8_t  safety_margin_pct        = 100;
    bool     valid                    = false;
};

// Overflow-event callback signature. `task_name` is the buffer from the
// matching TaskStackRegion; `fault_address` is the offending SP value
// (0 on host tests / FreeRTOS hook callers that lack a CFSR snapshot).
using StackOverflowHook = void (*)(const char* task_name,
                                   uintptr_t  fault_address) noexcept;

class StackGuardManager {
public:
    StackGuardManager() noexcept = default;

    // Register a task region. Returns false if:
    //   * kMaxStackGuardTasks already registered
    //   * `validate_region(r)` rejects the input
    //   * a region with the same name already exists
    bool register_task(const TaskStackRegion& r) noexcept;

    // Paint canaries for every registered task in one pass. Returns the
    // number of regions painted (== task_count() on success, < on
    // partial failure — typically a `validate_region` regression).
    uint8_t paint_all_canaries() noexcept;

    // Re-measure all registered regions and update stats. Call from the
    // 10 Hz health task. `now_us` is the wall-clock timestamp recorded
    // on each stats row (callers typically pass `clock::now_us()`).
    void poll(uint64_t now_us) noexcept;

    // Snapshot the stats for a given task (by name). Returns `valid=false`
    // if no matching task is registered.
    PerTaskStackStats stats_for(const char* task_name) const noexcept;

    // Snapshot all stats in declaration order. Caller passes a buffer
    // of at least `kMaxStackGuardTasks` entries; the manager fills the
    // first `task_count()` slots and returns that count.
    uint8_t stats_all(PerTaskStackStats out[kMaxStackGuardTasks]) const noexcept;

    uint8_t task_count() const noexcept {
        return count_.load(std::memory_order_acquire);
    }

    // Overflow-hook surface.
    void install_overflow_hook(StackOverflowHook fn) noexcept {
        hook_.store(fn, std::memory_order_release);
    }
    StackOverflowHook overflow_hook() const noexcept {
        return hook_.load(std::memory_order_acquire);
    }

    // Called from the FreeRTOS overflow hook OR the MemManage trip
    // handler. `task_name` is matched against the registered names; if
    // unknown, the event is still recorded (in a "sticky last-overflow"
    // surface) but no per-task counter is bumped.
    void on_overflow_detected(const char* task_name,
                              uintptr_t   fault_address) noexcept;

    // Total overflow events seen across all tasks (sticky).
    uint32_t total_overflow_trips() const noexcept {
        return total_trips_.load(std::memory_order_acquire);
    }

    // Last task name reported via `on_overflow_detected` (sticky).
    // Returns "" if no overflow has ever fired.
    void last_overflow_task(char out[kStackGuardNameLen]) const noexcept;

    // Reset all state (single-threaded; intended for test teardown).
    void reset() noexcept;

private:
    // Linear-probe lookup: returns index or 0xFF if not found.
    uint8_t find_index_(const char* name) const noexcept;

    // Internal: write a single per-task stats row atomically (one cas
    // per scalar field is fine — the poll thread is the only writer per
    // slot; readers tolerate a torn snapshot since `valid` is set last).
    void store_stats_(uint8_t idx, const WatermarkResult& wm,
                      uint64_t now_us) noexcept;

    TaskStackRegion             regions_[kMaxStackGuardTasks] = {};
    PerTaskStackStats           stats_[kMaxStackGuardTasks]   = {};
    std::atomic<uint8_t>        count_       {0};
    std::atomic<uint32_t>       total_trips_ {0};
    std::atomic<StackOverflowHook> hook_     {nullptr};
    char                        last_trip_name_[kStackGuardNameLen] = {};
    std::atomic<bool>           last_trip_valid_ {false};
};

// ─────────────────────────────────────────────────────────────────────
// Global accessors — single instance per image
// ─────────────────────────────────────────────────────────────────────

StackGuardManager&  default_stack_guard_manager() noexcept;
StackGuardManager*  get_active_stack_guard_manager() noexcept;
StackGuardManager*  install_global_stack_guard_manager(
                        StackGuardManager* m) noexcept;

}  // namespace jihad::runtime

// ─────────────────────────────────────────────────────────────────────
// FreeRTOS / MemManage entry-point shim (global C linkage)
// ─────────────────────────────────────────────────────────────────────
// Declared OUTSIDE `jihad::runtime` so the asm thunk and the FreeRTOS
// port's `vApplicationStackOverflowHook` can call the unmangled symbol
// directly without a namespace qualifier.

extern "C" void jihad_stack_overflow_trip(const char* task_name,
                                          uintptr_t   fault_address) noexcept;
