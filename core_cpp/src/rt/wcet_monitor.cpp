// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/rt/wcet_monitor.cpp — Implementation.
// @req SR-RES-003
//
// CATEGORY: flight_essential

#include "jihad/rt/wcet_monitor.hpp"

#include <cstring>

namespace jihad::rt {

namespace {

// Map an elapsed duration to a histogram bin index.
// 0..10 µs → 0; 10..100 → 1; ...; >10 s → 7
size_t bin_for(Duration_us us) noexcept
{
    if (us < 10ULL)        return 0;
    if (us < 100ULL)       return 1;
    if (us < 1000ULL)      return 2;
    if (us < 10000ULL)     return 3;
    if (us < 100000ULL)    return 4;
    if (us < 1000000ULL)   return 5;
    if (us < 10000000ULL)  return 6;
    return 7;
}

}  // namespace

WcetMonitor& WcetMonitor::instance()
{
    static WcetMonitor mon;
    return mon;
}

size_t WcetMonitor::slot_for(std::string_view name) noexcept
{
    // First pass: find an existing slot with matching name.
    for (size_t i = 0; i < kMaxTasks; ++i) {
        if (slots_[i].active.load(std::memory_order_acquire)) {
            if (std::strncmp(slots_[i].name, name.data(),
                             std::min<size_t>(name.size(), sizeof(slots_[i].name) - 1)) == 0
                && std::strlen(slots_[i].name) == name.size()) {
                return i;
            }
        }
    }
    // Second pass: claim the first free slot.
    for (size_t i = 0; i < kMaxTasks; ++i) {
        bool expected = false;
        if (slots_[i].active.compare_exchange_strong(expected, true,
                                                     std::memory_order_acq_rel)) {
            const size_t n = std::min<size_t>(name.size(), sizeof(slots_[i].name) - 1);
            std::memcpy(slots_[i].name, name.data(), n);
            slots_[i].name[n] = '\0';
            return i;
        }
    }
    return kMaxTasks;   // overflow — caller should drop the measurement
}

void WcetMonitor::record(size_t id, Duration_us elapsed, Duration_us budget) noexcept
{
    if (id >= kMaxTasks) return;
    Slot& s = slots_[id];

    s.count.fetch_add(1, std::memory_order_relaxed);
    s.sum_us.fetch_add(elapsed, std::memory_order_relaxed);
    s.last_us.store(elapsed, std::memory_order_relaxed);

    // Atomic min/max via CAS loops.
    uint64_t cur_min = s.min_us.load(std::memory_order_relaxed);
    while (elapsed < cur_min &&
           !s.min_us.compare_exchange_weak(cur_min, elapsed,
                                           std::memory_order_relaxed)) {}
    uint64_t cur_max = s.max_us.load(std::memory_order_relaxed);
    while (elapsed > cur_max &&
           !s.max_us.compare_exchange_weak(cur_max, elapsed,
                                           std::memory_order_relaxed)) {}

    s.bins[bin_for(elapsed)].fetch_add(1, std::memory_order_relaxed);

    if (budget != 0 && elapsed > budget) {
        s.deadline_misses.fetch_add(1, std::memory_order_relaxed);
    }
}

WcetMonitor::TaskStats WcetMonitor::snapshot(size_t id) const noexcept
{
    TaskStats out;
    if (id >= kMaxTasks) return out;
    const Slot& s = slots_[id];
    if (!s.active.load(std::memory_order_acquire)) return out;

    std::memcpy(out.name, s.name, sizeof(out.name));
    out.count           = s.count.load(std::memory_order_relaxed);
    out.sum_us          = s.sum_us.load(std::memory_order_relaxed);
    out.min_us          = s.min_us.load(std::memory_order_relaxed);
    out.max_us          = s.max_us.load(std::memory_order_relaxed);
    out.last_us         = s.last_us.load(std::memory_order_relaxed);
    out.deadline_misses = s.deadline_misses.load(std::memory_order_relaxed);
    for (size_t i = 0; i < kNumBins; ++i) {
        out.bins[i] = s.bins[i].load(std::memory_order_relaxed);
    }
    return out;
}

size_t WcetMonitor::snapshot_all(TaskStats* out, size_t cap) const noexcept
{
    size_t n = 0;
    for (size_t i = 0; i < kMaxTasks && n < cap; ++i) {
        if (slots_[i].active.load(std::memory_order_acquire)) {
            out[n++] = snapshot(i);
        }
    }
    return n;
}

void WcetMonitor::reset() noexcept
{
    for (auto& s : slots_) {
        s.active.store(false, std::memory_order_release);
        std::memset(s.name, 0, sizeof(s.name));
        s.count.store(0);
        s.sum_us.store(0);
        s.min_us.store(UINT64_MAX);
        s.max_us.store(0);
        s.last_us.store(0);
        s.deadline_misses.store(0);
        for (auto& b : s.bins) b.store(0);
    }
}

// --- Scope -------------------------------------------------------------

WcetMonitor::Scope::Scope(size_t slot_id, Duration_us budget_us) noexcept
    : id_(slot_id),
      budget_(budget_us),
      start_(steady_clock().now_us())
{}

WcetMonitor::Scope::Scope(std::string_view name, Duration_us budget_us) noexcept
    : id_(WcetMonitor::instance().slot_for(name)),
      budget_(budget_us),
      start_(steady_clock().now_us())
{}

WcetMonitor::Scope::~Scope() noexcept
{
    Timestamp_us end = steady_clock().now_us();
    WcetMonitor::instance().record(id_, end - start_, budget_);
}

}  // namespace jihad::rt
