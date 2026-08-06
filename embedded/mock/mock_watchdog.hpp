// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_watchdog.hpp — Deterministic watchdog for tests.
// @req SR-HAL-002
// @req SR-FDIR-001
//
// Time is *driven externally* via poll(now_us); no real timers run.
// This makes deadline-miss scenarios fully deterministic in unit tests.

#pragma once

#include <array>
#include <cstring>

#include "../hal/i_watchdog.hpp"

namespace jihad::hal::mock {

class MockWatchdog : public IWatchdog {
public:
    static constexpr std::size_t MAX_SLOTS = 16;

    HalStatus init() override
    {
        for (auto& s : slots_) s = Slot{};
        enabled_ = false;
        registered_ = 0;
        return HalStatus::OK;
    }

    WatchdogSlot register_module(const char* name,
                                  uint32_t timeout_ms,
                                  WatchdogTimeoutCallback on_timeout = nullptr,
                                  void* user_data = nullptr) override
    {
        if (registered_ >= MAX_SLOTS) return WATCHDOG_INVALID_SLOT;
        WatchdogSlot id = static_cast<WatchdogSlot>(registered_++);
        Slot& s = slots_[id];
        s.in_use     = true;
        s.timeout_us = static_cast<uint64_t>(timeout_ms) * 1000ULL;
        s.last_kick  = 0;
        s.kicks      = 0;
        s.misses     = 0;
        s.cb         = on_timeout;
        s.user_data  = user_data;
        std::memset(s.name, 0, sizeof(s.name));
        if (name) std::strncpy(s.name, name, sizeof(s.name) - 1);
        return id;
    }

    HalStatus kick(WatchdogSlot slot) override
    {
        if (slot >= MAX_SLOTS || !slots_[slot].in_use) return HalStatus::INVALID_PARAM;
        Slot& s = slots_[slot];
        s.last_kick     = current_time_us_;
        s.miss_reported = false;     // re-arm the edge detector
        ++s.kicks;
        return HalStatus::OK;
    }

    HalStatus enable() override  { enabled_ = true;  return HalStatus::OK; }
    HalStatus disable() override { enabled_ = false; return HalStatus::OK; }

    HalStatus poll(Timestamp now_us) override
    {
        current_time_us_ = now_us;
        if (!enabled_) return HalStatus::OK;
        for (WatchdogSlot i = 0; i < registered_; ++i) {
            Slot& s = slots_[i];
            if (!s.in_use || s.kicks == 0) continue;            // never kicked → skip
            if (now_us < s.last_kick) continue;
            const uint64_t age = now_us - s.last_kick;
            if (age > s.timeout_us && !s.miss_reported) {
                s.miss_reported = true;          // edge: re-armed only by kick()
                ++s.misses;
                s.last_miss_us  = now_us;
                if (s.cb) s.cb(i, s.user_data);
            }
        }
        return HalStatus::OK;
    }

    WatchdogStats stats(WatchdogSlot slot) const override
    {
        WatchdogStats st {};
        if (slot >= MAX_SLOTS || !slots_[slot].in_use) return st;
        const Slot& s = slots_[slot];
        st.kicks            = s.kicks;
        st.missed_deadlines = s.misses;
        st.last_kick_us     = s.last_kick;
        st.last_miss_us     = s.last_miss_us;
        st.timeout_ms       = static_cast<uint32_t>(s.timeout_us / 1000ULL);
        st.enabled          = enabled_;
        return st;
    }

    std::size_t capacity() const override { return MAX_SLOTS; }
    const char* name()     const override { return "mock-watchdog"; }

    // ---- test helpers --------------------------------------------------
    void advance_time(uint64_t delta_us) { current_time_us_ += delta_us; }
    Timestamp current_time_us() const    { return current_time_us_; }

private:
    struct Slot {
        bool      in_use {false};
        uint64_t  timeout_us {0};
        Timestamp last_kick {0};
        uint64_t  kicks  {0};
        uint64_t  misses {0};
        Timestamp last_miss_us {0};
        bool      miss_reported {false};   // edge-trigger flag (cleared by kick())
        WatchdogTimeoutCallback cb {nullptr};
        void* user_data {nullptr};
        char  name[16] {};
    };

    std::array<Slot, MAX_SLOTS> slots_ {};
    std::size_t registered_ {0};
    bool        enabled_   {false};
    Timestamp   current_time_us_ {0};
};

}  // namespace jihad::hal::mock
