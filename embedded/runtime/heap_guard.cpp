// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/heap_guard.cpp
// @req SR-HEAP-GUARD-001

#include "jihad/runtime/heap_guard.hpp"

namespace jihad::runtime {

namespace {

// Default-constructed singleton — accounting only, lockout disabled.
HeapGuard            g_default_guard;
std::atomic<HeapGuard*> g_active{nullptr};

}  // namespace

HeapGuard& default_heap_guard() noexcept
{
    return g_default_guard;
}

HeapGuard* get_active_heap_guard() noexcept
{
    return g_active.load(std::memory_order_acquire);
}

HeapGuard* install_global_hooks(HeapGuard* g) noexcept
{
    return g_active.exchange(g, std::memory_order_acq_rel);
}

}  // namespace jihad::runtime
