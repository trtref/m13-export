// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_heap_guard.cpp
// @req SR-HEAP-GUARD-001

#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>

#include "jihad/runtime/heap_guard.hpp"

namespace jr = jihad::runtime;

// =====================================================================
// Accounting — counters increment per call
// =====================================================================

TEST(HeapGuard, AllocationsAndBytesAreCounted) {
    jr::HeapGuard g;
    EXPECT_TRUE(g.on_allocate(64));
    EXPECT_TRUE(g.on_allocate(128));
    g.on_deallocate(64);

    auto s = g.stats();
    EXPECT_EQ(s.allocations,   2u);
    EXPECT_EQ(s.deallocations, 1u);
    EXPECT_EQ(s.bytes_alloc,   64u + 128u);
    EXPECT_EQ(s.bytes_free,    64u);
    EXPECT_FALSE(s.locked);
    EXPECT_FALSE(s.tripped);
}

TEST(HeapGuard, ResetClearsAll) {
    jr::HeapGuard g;
    g.on_allocate(100);
    g.on_deallocate(100);
    g.lock();
    g.set_policy(jr::OnLockedAllocation::Trip);
    g.on_allocate(50);   // trips
    ASSERT_TRUE(g.is_tripped());

    g.reset();
    auto s = g.stats();
    EXPECT_EQ(s.allocations,     0u);
    EXPECT_EQ(s.deallocations,   0u);
    EXPECT_EQ(s.bytes_alloc,     0u);
    EXPECT_EQ(s.bytes_free,      0u);
    EXPECT_EQ(s.locked_attempts, 0u);
    EXPECT_FALSE(s.tripped);
    EXPECT_FALSE(s.locked);
    EXPECT_EQ(g.policy(), jr::OnLockedAllocation::Ignore);
}

// =====================================================================
// Lockout policies
// =====================================================================

TEST(HeapGuard, IgnorePolicyAllowsAllocationsButCountsAttempts) {
    jr::HeapGuard g;
    g.set_policy(jr::OnLockedAllocation::Ignore);
    g.lock();

    EXPECT_TRUE(g.on_allocate(32));
    EXPECT_TRUE(g.on_allocate(32));
    EXPECT_TRUE(g.on_allocate(32));

    auto s = g.stats();
    EXPECT_EQ(s.locked_attempts, 3u);
    EXPECT_TRUE(s.locked);
    EXPECT_FALSE(s.tripped);
}

TEST(HeapGuard, TripPolicySetsStickyFlagButAllowsAllocation) {
    jr::HeapGuard g;
    g.set_policy(jr::OnLockedAllocation::Trip);
    g.lock();

    EXPECT_TRUE(g.on_allocate(16));
    EXPECT_TRUE(g.is_tripped());

    // Trip is sticky — even an unlock + further allocations keep
    // the flag set.
    g.unlock();
    EXPECT_TRUE(g.on_allocate(16));   // pre-lock, allowed
    EXPECT_TRUE(g.is_tripped());

    auto s = g.stats();
    EXPECT_EQ(s.locked_attempts, 1u);
    EXPECT_TRUE(s.tripped);
}

TEST(HeapGuard, ForbidPolicyDeniesAllocationAfterLock) {
    jr::HeapGuard g;
    g.set_policy(jr::OnLockedAllocation::Forbid);

    EXPECT_TRUE(g.on_allocate(64));   // pre-lock, allowed
    g.lock();
    EXPECT_FALSE(g.on_allocate(64));  // post-lock, denied
    EXPECT_TRUE(g.is_tripped());

    auto s = g.stats();
    EXPECT_EQ(s.allocations, 2u);     // both attempts were counted
    EXPECT_EQ(s.locked_attempts, 1u);
}

TEST(HeapGuard, UnlockReenablesAllocations) {
    jr::HeapGuard g;
    g.set_policy(jr::OnLockedAllocation::Forbid);
    g.lock();
    EXPECT_FALSE(g.on_allocate(8));

    g.unlock();
    EXPECT_TRUE(g.on_allocate(8));
}

TEST(HeapGuard, PolicyChangeAppliesImmediately) {
    jr::HeapGuard g;
    g.lock();

    g.set_policy(jr::OnLockedAllocation::Ignore);
    EXPECT_TRUE(g.on_allocate(8));

    g.set_policy(jr::OnLockedAllocation::Forbid);
    EXPECT_FALSE(g.on_allocate(8));
}

// =====================================================================
// Global registration
// =====================================================================

TEST(HeapGuardGlobal, InstallHooksRoundTrip) {
    auto prev = jr::install_global_hooks(nullptr);   // clear

    jr::HeapGuard g1;
    auto returned = jr::install_global_hooks(&g1);
    EXPECT_EQ(returned, nullptr);
    EXPECT_EQ(jr::get_active_heap_guard(), &g1);

    jr::HeapGuard g2;
    returned = jr::install_global_hooks(&g2);
    EXPECT_EQ(returned, &g1);
    EXPECT_EQ(jr::get_active_heap_guard(), &g2);

    // Clean up.
    jr::install_global_hooks(prev);
}

TEST(HeapGuardGlobal, DefaultGuardExistsAndIsUsable) {
    auto& g = jr::default_heap_guard();
    const auto before = g.stats().allocations;
    g.on_allocate(1);
    EXPECT_EQ(g.stats().allocations, before + 1);
}
