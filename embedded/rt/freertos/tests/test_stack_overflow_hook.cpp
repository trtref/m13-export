// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/rt/freertos/tests/test_stack_overflow_hook.cpp
// @req SR-STACK-GUARD-001
//
// Sprint D follow-up — verify vApplicationStackOverflowHook forwards
// to the JIHAD StackGuardManager via jihad_stack_overflow_trip().

#include <gtest/gtest.h>

#include <cstring>

#include "jihad/runtime/stack_guard.hpp"

// Host-stub + vendor-FreeRTOS both declare this with C linkage.
extern "C" void vApplicationStackOverflowHook(
    void*  task_handle,
    char*  task_name) noexcept;

namespace jr = jihad::runtime;

TEST(FreeRtosStackOverflowHook, ForwardsToStackGuardManager) {
    // Install a fresh manager as the active one so the hook's
    // forwarder finds a target.
    auto* prev = jr::install_global_stack_guard_manager(nullptr);

    jr::StackGuardManager m;
    jr::install_global_stack_guard_manager(&m);

    char task_name[16];
    std::strncpy(task_name, "nav_step", sizeof(task_name) - 1);
    task_name[sizeof(task_name) - 1] = '\0';

    EXPECT_EQ(m.total_overflow_trips(), 0u);
    vApplicationStackOverflowHook(nullptr, task_name);
    EXPECT_EQ(m.total_overflow_trips(), 1u);

    char last[jr::kStackGuardNameLen];
    m.last_overflow_task(last);
    EXPECT_STREQ(last, "nav_step");

    jr::install_global_stack_guard_manager(prev);
}

TEST(FreeRtosStackOverflowHook, NoCrashWhenNoActiveManager) {
    auto* prev = jr::install_global_stack_guard_manager(nullptr);
    char nm[8] = "x";
    vApplicationStackOverflowHook(nullptr, nm);  // must not crash
    jr::install_global_stack_guard_manager(prev);
}

TEST(FreeRtosStackOverflowHook, ForwardsNullNameSafely) {
    auto* prev = jr::install_global_stack_guard_manager(nullptr);
    jr::StackGuardManager m;
    jr::install_global_stack_guard_manager(&m);

    vApplicationStackOverflowHook(nullptr, nullptr);
    EXPECT_EQ(m.total_overflow_trips(), 1u);

    jr::install_global_stack_guard_manager(prev);
}
