// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/rt/heap_guard.cpp — Implementation.
// @req SR-RES-001
// @req SR-RES-003
//
// We track the per-thread scope depth in a thread_local int.  Counters
// of total allocations and violations are global atomics.  No malloc
// hooks are installed by default (they are an opt-in feature for the
// Linux test harness, configured via -DJIHAD_HEAP_CHECK_STRICT).
//
// CATEGORY: flight_essential

#include "jihad/rt/heap_guard.hpp"

#include <cstdio>
#include <cstdlib>

namespace jihad::rt {

namespace {

thread_local int g_scope_depth = 0;
thread_local char g_active_name[32] = {0};

#if defined(JIHAD_HEAP_CHECK_STRICT)
constexpr bool kStrict = true;
#else
constexpr bool kStrict = false;
#endif

}  // namespace

HeapGuard& HeapGuard::instance()
{
    static HeapGuard g;
    return g;
}

void HeapGuard::enter_scope(std::string_view name) noexcept
{
    if (g_scope_depth == 0) {
        const size_t n = std::min<size_t>(name.size(), sizeof(g_active_name) - 1);
        for (size_t i = 0; i < n; ++i) g_active_name[i] = name[i];
        g_active_name[n] = '\0';
    }
    ++g_scope_depth;
    scopes_observed_.fetch_add(1, std::memory_order_relaxed);
}

void HeapGuard::leave_scope() noexcept
{
    if (g_scope_depth > 0) {
        --g_scope_depth;
        if (g_scope_depth == 0) g_active_name[0] = '\0';
    }
}

bool HeapGuard::note_allocation() noexcept
{
    total_allocs_.fetch_add(1, std::memory_order_relaxed);
    if (g_scope_depth > 0) {
        total_violations_.fetch_add(1, std::memory_order_relaxed);
        if (kStrict) {
            std::fprintf(stderr,
                         "[jihad.rt] HEAP_GUARD VIOLATION inside '%s' — aborting.\n",
                         g_active_name);
            std::abort();
        }
        return true;
    }
    return false;
}

HeapGuard::Stats HeapGuard::stats() const noexcept
{
    Stats s;
    s.total_allocs     = total_allocs_.load(std::memory_order_relaxed);
    s.total_violations = total_violations_.load(std::memory_order_relaxed);
    s.scopes_observed  = scopes_observed_.load(std::memory_order_relaxed);
    return s;
}

void HeapGuard::reset() noexcept
{
    total_allocs_.store(0);
    total_violations_.store(0);
    scopes_observed_.store(0);
}

int HeapGuard::current_depth() noexcept { return g_scope_depth; }

HeapGuard::NoAllocScope::NoAllocScope(std::string_view name) noexcept
{
    HeapGuard::instance().enter_scope(name);
}

HeapGuard::NoAllocScope::~NoAllocScope() noexcept
{
    HeapGuard::instance().leave_scope();
}

}  // namespace jihad::rt
