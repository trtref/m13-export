// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/heap_guard.hpp — Hot-path allocation tripwire.
// @req SR-RES-001
// @req SR-RES-003
//
// Pattern
// -------
//      void control_step() {
//          NoAllocScope guard("control");   // ARM the tripwire
//          ... HARD_RT body ...
//      }                                    // disarm on scope exit
//
// While ANY thread holds an active NoAllocScope, the per-thread
// `alloc_count_in_hot_block` counter is incremented for every call
// to `malloc`, `calloc`, `realloc`, `aligned_alloc`, `posix_memalign`,
// or `operator new`.
//
// Behaviour
// ---------
// * In Debug builds (`-DJIHAD_HEAP_CHECK_STRICT`) the first violation
//   triggers an `abort()` after printing the offending caller name.
// * In Release the counter just increments and the global counter is
//   exposed via `HeapGuard::stats()`. Tests inspect this counter.
//
// Implementation
// --------------
// We rely on weak symbol overrides for `operator new` and a hook list
// for malloc-family calls (set up only if `JIHAD_HEAP_CHECK` is on).
// The runtime overhead in non-checking mode is zero — the symbol is
// not even linked.

#pragma once

#include <atomic>
#include <cstdint>
#include <cstddef>
#include <string_view>

namespace jihad::rt {

class HeapGuard {
public:
    struct Stats {
        uint64_t total_allocs       {0};
        uint64_t total_violations   {0};   // allocs while any scope was active
        uint64_t aborts             {0};   // strict-mode aborts (always 0 here; abort() exits)
        uint64_t scopes_observed    {0};
    };

    static HeapGuard& instance();

    // Increment / decrement scope nesting on the current thread.
    // Public so the Scope class below can call them; do not use directly.
    void enter_scope(std::string_view name) noexcept;
    void leave_scope() noexcept;

    // Called from the malloc/new hooks.  Returns true if the call is
    // happening inside a NoAllocScope on this thread — strict mode
    // will then abort().
    bool note_allocation() noexcept;

    Stats stats() const noexcept;
    void  reset() noexcept;

    // Per-thread depth — useful for assertions in tests.
    static int current_depth() noexcept;

    class NoAllocScope {
    public:
        explicit NoAllocScope(std::string_view name) noexcept;
        ~NoAllocScope() noexcept;
        NoAllocScope(const NoAllocScope&)            = delete;
        NoAllocScope& operator=(const NoAllocScope&) = delete;
    };

private:
    HeapGuard() = default;

    std::atomic<uint64_t> total_allocs_     {0};
    std::atomic<uint64_t> total_violations_ {0};
    std::atomic<uint64_t> scopes_observed_  {0};
};

}  // namespace jihad::rt
