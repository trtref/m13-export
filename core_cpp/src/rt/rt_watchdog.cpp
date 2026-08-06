// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/rt/rt_watchdog.cpp — Implementation.
// @req SR-AVL-003
//
// CATEGORY: flight_essential

#include "jihad/rt/rt_watchdog.hpp"

#include <algorithm>
#include <cstring>

namespace jihad::rt {

namespace {

bool name_eq(const char* a, std::string_view b) noexcept
{
    if (std::strlen(a) != b.size()) return false;
    return std::memcmp(a, b.data(), b.size()) == 0;
}

}  // namespace

RtWatchdog::RtWatchdog(jihad::hal::IWatchdog& backend) noexcept
    : backend_(backend)
{
    backend_.init();
}

bool RtWatchdog::register_module(std::string_view name,
                                 uint32_t deadline_ms,
                                 TimeoutCallback cb,
                                 void* user_data) noexcept
{
    // Reject duplicates and overflow.
    for (auto& s : slots_) {
        if (s.active.load(std::memory_order_acquire) && name_eq(s.name, name)) {
            return false;
        }
    }
    for (auto& s : slots_) {
        bool expected = false;
        if (!s.active.compare_exchange_strong(expected, true,
                                              std::memory_order_acq_rel)) {
            continue;
        }
        const size_t n = std::min<size_t>(name.size(), sizeof(s.name) - 1);
        std::memcpy(s.name, name.data(), n);
        s.name[n] = '\0';
        s.cb = cb;
        s.user_data = user_data;
        s.hw_slot = backend_.register_module(s.name, deadline_ms,
                                             &RtWatchdog::hw_timeout_thunk, this);
        if (s.hw_slot == jihad::hal::WATCHDOG_INVALID_SLOT) {
            s.active.store(false, std::memory_order_release);
            return false;
        }
        return true;
    }
    return false;
}

RtWatchdog::SlotEntry* RtWatchdog::find_slot(std::string_view name) noexcept
{
    for (auto& s : slots_) {
        if (s.active.load(std::memory_order_acquire) && name_eq(s.name, name)) {
            return &s;
        }
    }
    return nullptr;
}

bool RtWatchdog::kick(std::string_view name) noexcept
{
    SlotEntry* s = find_slot(name);
    if (!s) return false;
    auto rc = backend_.kick(s->hw_slot);
    if (rc == jihad::hal::HalStatus::OK) {
        kicks_total_.fetch_add(1, std::memory_order_relaxed);
        return true;
    }
    return false;
}

void RtWatchdog::poll_all(Timestamp_us now_us) noexcept
{
    backend_.poll(now_us);

    // Refresh aggregate stats from the backend.  We pick the largest
    // observed kick-to-detection gap across all slots that have actually
    // missed a deadline; this is the "detection latency" surfaced to
    // SR-AVL-003.
    uint64_t    misses    = 0;
    Duration_us last_miss = 0;
    for (auto& s : slots_) {
        if (!s.active.load(std::memory_order_acquire)) continue;
        auto st = backend_.stats(s.hw_slot);
        misses += st.missed_deadlines;
        if (st.missed_deadlines > 0 && st.last_miss_us >= st.last_kick_us) {
            Duration_us lat = static_cast<Duration_us>(st.last_miss_us - st.last_kick_us);
            if (lat > last_miss) last_miss = lat;
        }
    }
    misses_total_.store(misses, std::memory_order_relaxed);
    last_miss_lat_us_.store(last_miss, std::memory_order_relaxed);
}

void RtWatchdog::hw_timeout_thunk(jihad::hal::WatchdogSlot slot, void* user_data) noexcept
{
    auto* self = static_cast<RtWatchdog*>(user_data);
    if (!self) return;
    self->safe_state_evts_.fetch_add(1, std::memory_order_relaxed);

    // Translate hardware slot back to user-facing entry.
    for (auto& s : self->slots_) {
        if (s.active.load(std::memory_order_acquire) && s.hw_slot == slot) {
            if (s.cb) s.cb(s.name, s.user_data);
            break;
        }
    }
}

RtWatchdog::Stats RtWatchdog::stats() const noexcept
{
    Stats s;
    s.total_kicks       = kicks_total_.load(std::memory_order_relaxed);
    s.total_misses      = misses_total_.load(std::memory_order_relaxed);
    s.safe_state_events = safe_state_evts_.load(std::memory_order_relaxed);
    return s;
}

Duration_us RtWatchdog::last_miss_latency_us() const noexcept
{
    return last_miss_lat_us_.load(std::memory_order_relaxed);
}

}  // namespace jihad::rt
