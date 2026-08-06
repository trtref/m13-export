// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/wcet_monitor.hpp — Per-task execution-time histogram.
// @req SR-RES-003
// @req SR-TIM-002
//
// Records the wall-clock duration of every task invocation in a
// log-spaced histogram.  All updates are lock-free atomics so the
// hot path pays only an `add` and a `load`/`store` per measurement.
//
// Layout
// ------
// Eight bins per task, log-spaced:
//      bin 0:    0  ..   10 µs
//      bin 1:   10  ..  100 µs
//      bin 2:  100  .. 1000 µs (1 ms)
//      bin 3: 1000  .. 10  ms
//      bin 4: 10   .. 100  ms
//      bin 5: 100  .. 1000 ms (1 s)
//      bin 6: 1    .. 10  s
//      bin 7: > 10 s        (catastrophic)
// Plus running min / max / count / sum so we can compute mean and
// detect outliers without scanning bins.
//
// Capacity
// --------
// Up to `kMaxTasks` distinct slots (default 32) can be registered.
// Slots are looked up by name on first measurement; subsequent calls
// hit the cached slot index.

#pragma once

#include <array>
#include <atomic>
#include <cstdint>
#include <cstddef>
#include <string_view>

#include "clock.hpp"

namespace jihad::rt {

class WcetMonitor {
public:
    static constexpr size_t kMaxTasks  = 32;
    static constexpr size_t kNumBins   = 8;

    struct TaskStats {
        char        name[24]      {};
        uint64_t    count         {0};
        uint64_t    sum_us        {0};
        Duration_us min_us        {UINT64_MAX};
        Duration_us max_us        {0};
        Duration_us last_us       {0};
        uint64_t    deadline_misses {0};   // exceeded budget
        std::array<uint64_t, kNumBins> bins {};

        double mean_us() const noexcept
        {
            return count ? static_cast<double>(sum_us) / static_cast<double>(count) : 0.0;
        }
    };

    // Returns the global singleton.  Cheap, allocation-free.
    static WcetMonitor& instance();

    // Register (or look up) a slot.  Returns slot id, or kMaxTasks on overflow.
    size_t slot_for(std::string_view name) noexcept;

    // Hot-path: record a single measurement.  `id` should come from
    // `slot_for`.  Optional `budget_us` allows the monitor to count
    // deadline misses without the caller doing the comparison itself.
    void record(size_t id, Duration_us elapsed_us, Duration_us budget_us = 0) noexcept;

    // Thread-safe snapshot of one slot's counters.
    TaskStats snapshot(size_t id) const noexcept;

    // Convenience: snapshot all populated slots into a caller buffer.
    // Returns the number written.
    size_t snapshot_all(TaskStats* out, size_t cap) const noexcept;

    // Reset all slots — primarily for tests.  NOT safe to call while
    // recordings are in flight.
    void reset() noexcept;

    // ---- RAII helper for hot blocks ------------------------------------
    // Usage:
    //   void control_step() {
    //       JihadWcetScope scope("control");   // resolves slot once
    //       ... work ...
    //   }
    class Scope {
    public:
        Scope(size_t slot_id, Duration_us budget_us = 0) noexcept;
        explicit Scope(std::string_view name, Duration_us budget_us = 0) noexcept;
        ~Scope() noexcept;
        Scope(const Scope&)            = delete;
        Scope& operator=(const Scope&) = delete;
    private:
        size_t       id_;
        Duration_us  budget_;
        Timestamp_us start_;
    };

private:
    WcetMonitor()  = default;

    struct Slot {
        std::atomic<bool>      active        {false};
        char                   name[24]      {};
        std::atomic<uint64_t>  count         {0};
        std::atomic<uint64_t>  sum_us        {0};
        std::atomic<uint64_t>  min_us        {UINT64_MAX};
        std::atomic<uint64_t>  max_us        {0};
        std::atomic<uint64_t>  last_us       {0};
        std::atomic<uint64_t>  deadline_misses {0};
        std::array<std::atomic<uint64_t>, kNumBins> bins {};
    };

    std::array<Slot, kMaxTasks> slots_ {};
};

#define JIHAD_WCET_SCOPE(name)            ::jihad::rt::WcetMonitor::Scope wcet_scope_##__COUNTER__((name))
#define JIHAD_WCET_SCOPE_BUDGET(name, b)  ::jihad::rt::WcetMonitor::Scope wcet_scope_##__COUNTER__((name), (b))

}  // namespace jihad::rt
