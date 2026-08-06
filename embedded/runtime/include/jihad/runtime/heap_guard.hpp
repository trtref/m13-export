// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/heap_guard.hpp
// @req SR-HEAP-GUARD-001
//
// Sprint A.5 — HeapGuard: runtime allocation tracker + post-init
// lockout.
//
// Two responsibilities:
//
//   1. ACCOUNTING — count every allocation + bytes allocated/freed.
//      Useful for catching unintended heap usage in flight tasks.
//
//   2. LOCKOUT — after `lock()` is called (typically from
//      `flight_boot()` once the foundation is up), any subsequent
//      allocation triggers a configurable policy:
//
//        * `OnLockedAllocation::Ignore`  — track but allow (default,
//          host friendly).
//        * `OnLockedAllocation::Trip`    — set an atomic flag the
//          watchdog can inspect; allocation still succeeds.
//        * `OnLockedAllocation::Forbid`  — allocation fails (returns
//          nullptr from the global new/delete shim — caller must be
//          ready for that, which most flight code is not, so use this
//          only in test harnesses).
//
// The class is **passive on host**: it must be explicitly wired via
// `install_global_hooks()` for the global `operator new` shim to
// route to it.  Flight firmware does the same install once at boot.

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

namespace jihad::runtime {

enum class OnLockedAllocation : uint8_t {
    Ignore = 0,
    Trip   = 1,
    Forbid = 2,
};

struct HeapGuardStats {
    uint64_t allocations   = 0;
    uint64_t deallocations = 0;
    uint64_t bytes_alloc   = 0;
    uint64_t bytes_free    = 0;
    uint64_t locked_attempts = 0;     // allocs after lock()
    bool     tripped       = false;   // sticky once OnLockedAllocation::Trip fires
    bool     locked        = false;
};

class HeapGuard {
public:
    HeapGuard() noexcept = default;

    // Configure the post-lock policy.  Default is Ignore so unit tests
    // can run normally without forbidding GoogleTest's own allocations.
    void set_policy(OnLockedAllocation p) noexcept {
        policy_.store(p, std::memory_order_relaxed);
    }
    OnLockedAllocation policy() const noexcept {
        return policy_.load(std::memory_order_relaxed);
    }

    // Toggle the lock.  Idempotent.
    void lock() noexcept   { locked_.store(true,  std::memory_order_release); }
    void unlock() noexcept { locked_.store(false, std::memory_order_release); }
    bool is_locked() const noexcept {
        return locked_.load(std::memory_order_acquire);
    }
    bool is_tripped() const noexcept {
        return tripped_.load(std::memory_order_acquire);
    }

    // Called from the allocation shim.  Returns true if the allocation
    // is permitted, false if the policy forbids it.
    //
    // Single-thread-friendly: the counters are atomic but the policy
    // decision is a single load — no mutex.
    bool on_allocate(std::size_t bytes) noexcept {
        allocations_.fetch_add(1, std::memory_order_relaxed);
        bytes_alloc_.fetch_add(bytes, std::memory_order_relaxed);

        if (!is_locked()) return true;

        locked_attempts_.fetch_add(1, std::memory_order_relaxed);
        const auto pol = policy();
        if (pol == OnLockedAllocation::Ignore) return true;
        if (pol == OnLockedAllocation::Trip) {
            tripped_.store(true, std::memory_order_release);
            return true;
        }
        // Forbid — caller will see nullptr.
        tripped_.store(true, std::memory_order_release);
        return false;
    }

    // Called from the deallocation shim.  `bytes` may be zero if the
    // size is not tracked at free time (the global delete only sees a
    // pointer on most ABIs).
    void on_deallocate(std::size_t bytes) noexcept {
        deallocations_.fetch_add(1, std::memory_order_relaxed);
        bytes_free_.fetch_add(bytes, std::memory_order_relaxed);
    }

    // Atomic snapshot of all stats.
    HeapGuardStats stats() const noexcept {
        HeapGuardStats s;
        s.allocations     = allocations_.load(std::memory_order_relaxed);
        s.deallocations   = deallocations_.load(std::memory_order_relaxed);
        s.bytes_alloc     = bytes_alloc_.load(std::memory_order_relaxed);
        s.bytes_free      = bytes_free_.load(std::memory_order_relaxed);
        s.locked_attempts = locked_attempts_.load(std::memory_order_relaxed);
        s.tripped         = is_tripped();
        s.locked          = is_locked();
        return s;
    }

    // Reset all counters + flags.  Single-threaded — must not be
    // called concurrently with allocation activity.
    void reset() noexcept {
        allocations_.store(0,     std::memory_order_relaxed);
        deallocations_.store(0,   std::memory_order_relaxed);
        bytes_alloc_.store(0,     std::memory_order_relaxed);
        bytes_free_.store(0,      std::memory_order_relaxed);
        locked_attempts_.store(0, std::memory_order_relaxed);
        tripped_.store(false,     std::memory_order_relaxed);
        locked_.store(false,      std::memory_order_relaxed);
        policy_.store(OnLockedAllocation::Ignore,
                      std::memory_order_relaxed);
    }

private:
    std::atomic<uint64_t>           allocations_    {0};
    std::atomic<uint64_t>           deallocations_  {0};
    std::atomic<uint64_t>           bytes_alloc_    {0};
    std::atomic<uint64_t>           bytes_free_     {0};
    std::atomic<uint64_t>           locked_attempts_{0};
    std::atomic<bool>               locked_         {false};
    std::atomic<bool>               tripped_        {false};
    std::atomic<OnLockedAllocation> policy_         {OnLockedAllocation::Ignore};
};

// ─────────────────────────────────────────────────────────────────────
// Global registration
// ─────────────────────────────────────────────────────────────────────
//
// The default-constructed singleton is a no-op until `install_global_hooks()`
// returns a non-null pointer (callers can verify wiring at boot).
//
// On flight firmware the runtime overrides of `operator new`/`delete`
// query `get_active_heap_guard()` and feed each allocation through.
// On host (where overriding the global new would interfere with the
// GoogleTest framework) the application explicitly calls
// `guard.on_allocate(n)` from its own allocator.

HeapGuard&  default_heap_guard() noexcept;
HeapGuard*  get_active_heap_guard() noexcept;
HeapGuard*  install_global_hooks(HeapGuard* g) noexcept;

}  // namespace jihad::runtime
