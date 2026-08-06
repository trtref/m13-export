/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/scheduler_stash.cpp — Rule #46 stash-and-warn helper impl.
//
// CATEGORY: flight_essential
//
// Pattern reuse: identical sink + format to
// `core_cpp/src/gnc/three_loop_autopilot.cpp::set_schedule` and
// `core_cpp/src/rt/heap_guard.cpp:64`. Migrates to
// `jihad::observability::Logger` when J-R7.33.2 (structured logging
// infrastructure) lands.
//
// @req SR-CTL-SCHED-INTERFACE-001 (placeholder, see header)

#include "jihad/gnc/scheduler_stash.hpp"

#include <cstdio>  // std::fputs — bridge until J-R7.33.2 structured logger

namespace jihad::gnc::scheduler_stash {

namespace {

// Buffer just long enough for the kind + anchor count + boilerplate.
// 256 bytes is enough for every controller_id + scheduler kind we know
// of today (longest pair: "nonlinear-mpc" + "lqr-2d-grid" → ~24 chars
// + ~150 chars boilerplate). The boundary is the install path, never
// the tick body (Rule #26).
constexpr int kMessageBufferLen = 256;

}  // namespace

void emit_stash_warning(const char* controller_id,
                         const IGainScheduler& scheduler) noexcept {
    char buf[kMessageBufferLen];
    // snprintf is allow-listed for bounded format strings (precedent:
    // `embedded/runtime/bit.cpp` + `embedded/runtime/wcet_monitor.cpp`
    // — see Rule #42 STDLIB_ALLOW_LIST).
    //
    // The message points at the wire-through follow-up family rather
    // than a specific MOCK_DEBT id because the controller's `name()`
    // (the `controller_id` we receive) and the MOCK_DEBT id suffix
    // differ for 3 of 5 declared_but_scalar controllers (`pid` vs
    // `pid-cascade`, `dynamic-inversion` vs `indi`, `sliding-mode-
    // control` vs `smc`). The operator greps MOCK_DEBT for the
    // controller name; the J-R-CTRL-1-WIRE-* family is the canonical
    // landing point for the per-family wire-through.
    std::snprintf(
        buf, sizeof(buf),
        "WARN: jihad::gnc::%s::set_schedule — installed schedule "
        "(kind=%s, anchors=%d) is STASHED but NOT yet wired to the "
        "runtime gain lookup. compute() continues using the legacy "
        "scalar baseline gains until the per-family wire-through "
        "session (J-R-CTRL-1-WIRE-*) lands. See MOCK_DEBT.yaml — "
        "grep `controller-scheduling-*-wire-pending` for the entry.\n",
        controller_id,
        scheduler.kind(),
        scheduler.anchor_count());
    std::fputs(buf, stderr);
}

void emit_reject_warning(const char* controller_id,
                          const IGainScheduler& scheduler) noexcept {
    char buf[kMessageBufferLen];
    std::snprintf(
        buf, sizeof(buf),
        "ERROR: jihad::gnc::%s::set_schedule — controller rejects "
        "scheduling (supports_scheduling=false in MDB.yaml). The "
        "installed schedule (kind=%s, anchors=%d) is DROPPED — the "
        "rocket catalog should not declare a gain_table for this "
        "controller. See AGENTS.md Rule #46 + "
        "docs/system/MDB.yaml::components::controllers::%s.\n",
        controller_id,
        scheduler.kind(),
        scheduler.anchor_count(),
        controller_id);
    std::fputs(buf, stderr);
}

}  // namespace jihad::gnc::scheduler_stash
