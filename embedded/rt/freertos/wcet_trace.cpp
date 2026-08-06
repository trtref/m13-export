// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/wcet_trace.cpp
// @req SR-RT-WCET-TRACE-001
//
// Implementation of the per-task WCET trace table.  See header for the
// full contract + PROVENANCE.

#include "jihad/rt/freertos/wcet_trace.hpp"

#include <algorithm>
#include <cstring>

namespace jihad::rt::freertos {

// ──────────────────────────────────────────────────────────────────────
// Slot helpers
// ──────────────────────────────────────────────────────────────────────

void WcetTraceTable::Slot::reset_counters() noexcept {
    // `last_switch_in_us == UINT64_MAX` is the "no switch-in observed"
    // sentinel — picking the all-bits-set value lets a real switch-in
    // at t=0 (legal!) be distinguishable from the initial state.
    last_switch_in_us.store(UINT64_MAX, std::memory_order_relaxed);
    last_iter_us     .store(0,          std::memory_order_relaxed);
    peak_iter_us     .store(0,          std::memory_order_relaxed);
    iterations       .store(0,          std::memory_order_relaxed);
    deadline_misses  .store(0,          std::memory_order_relaxed);
    sum_iter_us      .store(0,          std::memory_order_relaxed);
}

// ──────────────────────────────────────────────────────────────────────
// Registration
// ──────────────────────────────────────────────────────────────────────

bool WcetTraceTable::register_task(void*       handle,
                                   const char* name,
                                   uint64_t    deadline_us) noexcept {
    if (handle == nullptr) return false;
    if (count_ >= kMaxTraceTasks) return false;

    // Reject duplicate registration so caller catches double-init bugs.
    if (find_slot(handle) >= 0) return false;

    Slot& slot = slots_[count_];
    slot.handle.store(handle, std::memory_order_release);
    slot.deadline_us = deadline_us;

    // Copy name with truncation, NUL-terminate.
    std::memset(slot.name, 0, kTraceNameCap);
    if (name != nullptr) {
        const std::size_t n = std::min(std::strlen(name), kTraceNameCap - 1);
        std::memcpy(slot.name, name, n);
        slot.name[n] = '\0';
    }

    slot.reset_counters();
    ++count_;
    return true;
}

// ──────────────────────────────────────────────────────────────────────
// Find slot — linear probe (≤ 8 comparisons).
// ──────────────────────────────────────────────────────────────────────

int WcetTraceTable::find_slot(void* handle) const noexcept {
    if (handle == nullptr) return -1;
    for (std::size_t i = 0; i < count_; ++i) {
        if (slots_[i].handle.load(std::memory_order_acquire) == handle) {
            return static_cast<int>(i);
        }
    }
    return -1;
}

// ──────────────────────────────────────────────────────────────────────
// Hot-path hooks
// ──────────────────────────────────────────────────────────────────────

void WcetTraceTable::on_task_switched_in(void* handle, uint64_t now_us) noexcept {
    const int idx = find_slot(handle);
    if (idx < 0) return;
    slots_[idx].last_switch_in_us.store(now_us, std::memory_order_release);
}

void WcetTraceTable::on_task_switched_out(void* handle, uint64_t now_us) noexcept {
    const int idx = find_slot(handle);
    if (idx < 0) return;
    Slot& slot = slots_[idx];

    const uint64_t t_in = slot.last_switch_in_us.load(std::memory_order_acquire);
    if (t_in == UINT64_MAX) {
        // No matching switch-in observed yet (the FreeRTOS scheduler
        // may emit a switched_out for the previously running task
        // before our registration's first switched_in, or a duplicate
        // switched_out was filed).  Skip without counter pollution.
        return;
    }
    if (now_us < t_in) {
        // Time travel — clock moved backward (rare on host, never on
        // DWT).  Don't pollute peaks; clear the timestamp so the next
        // switch-in re-anchors.
        slot.last_switch_in_us.store(UINT64_MAX, std::memory_order_release);
        return;
    }

    const uint64_t iter_us = now_us - t_in;

    slot.last_iter_us.store(iter_us, std::memory_order_release);
    slot.iterations.fetch_add(1, std::memory_order_acq_rel);
    slot.sum_iter_us.fetch_add(iter_us, std::memory_order_acq_rel);

    // Running peak — compare-and-exchange so multiple writers (we
    // claim "single writer per slot" but the atomic CAS is cheap
    // insurance against a future scheduler model).
    uint64_t prev_peak = slot.peak_iter_us.load(std::memory_order_relaxed);
    while (iter_us > prev_peak &&
           !slot.peak_iter_us.compare_exchange_weak(
               prev_peak, iter_us,
               std::memory_order_release, std::memory_order_relaxed)) {
        // prev_peak now holds the latest value; loop re-checks.
    }

    if (slot.deadline_us != 0 && iter_us > slot.deadline_us) {
        slot.deadline_misses.fetch_add(1, std::memory_order_acq_rel);
    }

    // Clear the switch-in stamp so a stray duplicate switch_out is a
    // no-op (defends against `traceTASK_SWITCHED_OUT` firing twice
    // for the same task — has been observed on tickless FreeRTOS).
    slot.last_switch_in_us.store(UINT64_MAX, std::memory_order_release);
}

// ──────────────────────────────────────────────────────────────────────
// Snapshot
// ──────────────────────────────────────────────────────────────────────

PerTaskWcetReport WcetTraceTable::poll() noexcept {
    PerTaskWcetReport report;
    report.populated = count_;
    for (std::size_t i = 0; i < count_; ++i) {
        const Slot& slot = slots_[i];
        PerTaskWcetSlotSnapshot& out = report.slots[i];

        out.handle      = slot.handle.load(std::memory_order_acquire);
        std::memcpy(out.name, slot.name, kTraceNameCap);
        out.deadline_us = slot.deadline_us;

        out.last_switch_in_us = slot.last_switch_in_us.load(std::memory_order_acquire);
        out.last_iter_us      = slot.last_iter_us     .load(std::memory_order_acquire);
        out.peak_iter_us      = slot.peak_iter_us     .load(std::memory_order_acquire);
        out.iterations        = slot.iterations       .load(std::memory_order_acquire);
        out.deadline_misses   = slot.deadline_misses  .load(std::memory_order_acquire);
        out.sum_iter_us       = slot.sum_iter_us      .load(std::memory_order_acquire);
    }
    report.polls_total = polls_total_.fetch_add(1, std::memory_order_acq_rel) + 1;
    return report;
}

void WcetTraceTable::reset_stats() noexcept {
    for (std::size_t i = 0; i < count_; ++i) {
        slots_[i].reset_counters();
    }
    // Note: `polls_total_` is NOT reset — it's lifetime-monotonic
    // telemetry, useful for "how many times did the health task wake
    // since boot?" sanity checks.
}

// ──────────────────────────────────────────────────────────────────────
// Pure-logic evaluator
// ──────────────────────────────────────────────────────────────────────

bool WcetTraceTable::evaluate_logic(const PerTaskWcetReport& report,
                                    uint64_t                 max_total_deadline_misses,
                                    const uint64_t*          peak_iter_budget_us,
                                    PerTaskViolation*        out_violation) noexcept {
    if (out_violation == nullptr) return false;
    *out_violation = PerTaskViolation{};

    uint64_t total_misses = 0;
    for (std::size_t i = 0; i < report.populated; ++i) {
        const PerTaskWcetSlotSnapshot& slot = report.slots[i];
        total_misses += slot.deadline_misses;

        if (peak_iter_budget_us != nullptr && peak_iter_budget_us[i] != 0
            && slot.peak_iter_us > peak_iter_budget_us[i]) {
            out_violation->any_violation  = true;
            out_violation->offending_slot = i;
            out_violation->cause          = PerTaskViolation::kPeakIterBudget;
            return true;
        }
    }

    if (total_misses > max_total_deadline_misses) {
        out_violation->any_violation  = true;
        out_violation->offending_slot = kMaxTraceTasks;   // aggregate
        out_violation->cause          = PerTaskViolation::kDeadlineMisses;
        return true;
    }

    return false;
}

// ──────────────────────────────────────────────────────────────────────
// Global registry (atomic pointer for ISR safety)
// ──────────────────────────────────────────────────────────────────────

namespace {

std::atomic<WcetTraceTable*> g_table_ptr{nullptr};

}  // namespace

void install_global_table(WcetTraceTable* table) noexcept {
    g_table_ptr.store(table, std::memory_order_release);
}

WcetTraceTable* installed_table() noexcept {
    return g_table_ptr.load(std::memory_order_acquire);
}

void clear_global_table() noexcept {
    g_table_ptr.store(nullptr, std::memory_order_release);
}

}  // namespace jihad::rt::freertos

// ──────────────────────────────────────────────────────────────────────
// C-linkage entry points — forward to the installed table.
// ──────────────────────────────────────────────────────────────────────

extern "C" {

void jihad_wcet_trace_switched_in(void* task_handle, uint64_t now_us) noexcept {
    auto* table = ::jihad::rt::freertos::installed_table();
    if (table != nullptr) {
        table->on_task_switched_in(task_handle, now_us);
    }
}

void jihad_wcet_trace_switched_out(void* task_handle, uint64_t now_us) noexcept {
    auto* table = ::jihad::rt::freertos::installed_table();
    if (table != nullptr) {
        table->on_task_switched_out(task_handle, now_us);
    }
}

}  // extern "C"
