// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_watchdog.cpp
// @req SR-HAL-001
// @req SR-FDIR-001

#include "linux_watchdog.hpp"

#include <ctime>

namespace jihad::hal::linux_impl {

namespace {

Timestamp clock_now_us()
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return static_cast<Timestamp>(static_cast<uint64_t>(ts.tv_sec) * 1000000ULL +
                                  static_cast<uint64_t>(ts.tv_nsec) / 1000ULL);
}

}  // namespace

HalStatus LinuxWatchdog::init()
{
    for (auto& s : slots_) {
        s.in_use.store(false);
        s.kicks.store(0);
        s.misses.store(0);
        s.last_kick.store(0);
        s.last_miss_us.store(0);
        s.miss_reported.store(false);
        s.cb = nullptr;
        s.user_data = nullptr;
    }
    registered_.store(0);
    enabled_.store(false);
    return HalStatus::OK;
}

WatchdogSlot LinuxWatchdog::register_module(const char* name,
                                             uint32_t timeout_ms,
                                             WatchdogTimeoutCallback on_timeout,
                                             void* user_data)
{
    std::size_t id = registered_.fetch_add(1);
    if (id >= MAX_SLOTS) {
        registered_.store(MAX_SLOTS);
        return WATCHDOG_INVALID_SLOT;
    }
    Slot& s = slots_[id];
    s.timeout_us.store(static_cast<uint64_t>(timeout_ms) * 1000ULL);
    s.cb        = on_timeout;
    s.user_data = user_data;
    {
        std::lock_guard<std::mutex> lk(name_mtx_);
        std::memset(s.name, 0, sizeof(s.name));
        if (name) std::strncpy(s.name, name, sizeof(s.name) - 1);
    }
    s.in_use.store(true);
    return static_cast<WatchdogSlot>(id);
}

HalStatus LinuxWatchdog::kick(WatchdogSlot slot)
{
    if (slot >= MAX_SLOTS || !slots_[slot].in_use.load()) return HalStatus::INVALID_PARAM;
    Slot& s = slots_[slot];
    s.last_kick.store(clock_now_us());
    s.kicks.fetch_add(1);
    s.miss_reported.store(false);   // re-arm the edge detector
    return HalStatus::OK;
}

HalStatus LinuxWatchdog::enable()
{
    enabled_.store(true);
    return HalStatus::OK;
}

HalStatus LinuxWatchdog::disable()
{
    enabled_.store(false);
    return HalStatus::OK;
}

HalStatus LinuxWatchdog::poll(Timestamp now_us)
{
    if (!enabled_.load()) return HalStatus::OK;

    const std::size_t n = registered_.load();
    for (std::size_t i = 0; i < n && i < MAX_SLOTS; ++i) {
        Slot& s = slots_[i];
        if (!s.in_use.load() || s.kicks.load() == 0) continue;
        const Timestamp last = s.last_kick.load();
        const uint64_t  to   = s.timeout_us.load();
        if (now_us > last && (now_us - last) > to && !s.miss_reported.load()) {
            s.miss_reported.store(true);
            s.misses.fetch_add(1);
            s.last_miss_us.store(now_us);
            if (s.cb) s.cb(static_cast<WatchdogSlot>(i), s.user_data);
        }
    }
    return HalStatus::OK;
}

WatchdogStats LinuxWatchdog::stats(WatchdogSlot slot) const
{
    WatchdogStats st {};
    if (slot >= MAX_SLOTS || !slots_[slot].in_use.load()) return st;
    const Slot& s = slots_[slot];
    st.kicks            = s.kicks.load();
    st.missed_deadlines = s.misses.load();
    st.last_kick_us     = s.last_kick.load();
    st.last_miss_us     = s.last_miss_us.load();
    st.timeout_ms       = static_cast<uint32_t>(s.timeout_us.load() / 1000ULL);
    st.enabled          = enabled_.load();
    return st;
}

HalStatus LinuxWatchdog::start_poller_thread(uint32_t period_ms)
{
    stop_thread_();
    th_run_.store(true);
    th_ = std::thread(&LinuxWatchdog::poller_loop_, this, period_ms);
    return HalStatus::OK;
}

HalStatus LinuxWatchdog::stop_poller_thread()
{
    stop_thread_();
    return HalStatus::OK;
}

void LinuxWatchdog::stop_thread_()
{
    th_run_.store(false);
    if (th_.joinable()) th_.join();
}

void LinuxWatchdog::poller_loop_(uint32_t period_ms)
{
    struct timespec ts;
    ts.tv_sec  = period_ms / 1000;
    ts.tv_nsec = static_cast<long>(period_ms % 1000) * 1000000L;
    while (th_run_.load()) {
        poll(clock_now_us());
        nanosleep(&ts, nullptr);
    }
}

}  // namespace jihad::hal::linux_impl
