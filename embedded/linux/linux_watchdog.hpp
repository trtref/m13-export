// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_watchdog.hpp — POSIX software watchdog.
// @req SR-HAL-001
// @req SR-FDIR-001
//
// Implementation strategy:
//   - kicks update an atomic per-slot Timestamp (CLOCK_MONOTONIC µs).
//   - poll() is called either from the scheduler tick (Phase 7) or from
//     a dedicated low-priority thread (started by init() if requested).
//   - timeout callbacks run on the *poller* thread/context — they MUST
//     be short and non-blocking.
//
// For the host build we keep it lock-free and entirely in user-space
// (no /dev/watchdog dependency).  STM32 backends will wrap IWDG/WWDG.

#pragma once

#include <array>
#include <atomic>
#include <cstring>
#include <mutex>
#include <thread>

#include "../hal/i_watchdog.hpp"

namespace jihad::hal::linux_impl {

class LinuxWatchdog : public IWatchdog {
public:
    static constexpr std::size_t MAX_SLOTS = 32;

    LinuxWatchdog() = default;
    ~LinuxWatchdog() override { stop_thread_(); }

    HalStatus init() override;
    WatchdogSlot register_module(const char* name,
                                  uint32_t timeout_ms,
                                  WatchdogTimeoutCallback on_timeout = nullptr,
                                  void* user_data = nullptr) override;
    HalStatus kick(WatchdogSlot slot) override;
    HalStatus enable()  override;
    HalStatus disable() override;
    HalStatus poll(Timestamp now_us) override;
    WatchdogStats stats(WatchdogSlot slot) const override;
    std::size_t capacity() const override { return MAX_SLOTS; }
    const char* name()     const override { return "linux-watchdog-soft"; }

    // Spawn a background poller at the requested period.
    // If never called, the user must drive poll() externally (e.g. from
    // the scheduler tick).
    HalStatus start_poller_thread(uint32_t period_ms);
    HalStatus stop_poller_thread();

private:
    struct Slot {
        std::atomic<bool>      in_use {false};
        std::atomic<uint64_t>  timeout_us {0};
        std::atomic<Timestamp> last_kick {0};
        std::atomic<uint64_t>  kicks  {0};
        std::atomic<uint64_t>  misses {0};
        std::atomic<Timestamp> last_miss_us {0};
        std::atomic<bool>      miss_reported {false};   // edge-trigger
        WatchdogTimeoutCallback cb {nullptr};
        void* user_data {nullptr};
        char  name[16] {};
    };

    void stop_thread_();
    void poller_loop_(uint32_t period_ms);

    std::array<Slot, MAX_SLOTS> slots_ {};
    std::atomic<std::size_t>    registered_ {0};
    std::atomic<bool>           enabled_ {false};

    std::thread       th_;
    std::atomic<bool> th_run_ {false};
    mutable std::mutex name_mtx_;   // protects name field of slots
};

}  // namespace jihad::hal::linux_impl
