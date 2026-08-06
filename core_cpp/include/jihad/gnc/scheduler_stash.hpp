/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/gnc/scheduler_stash.hpp — Rule #46 stash-and-warn helper
// for the 5 declared_but_scalar controllers (founded J-R-CTRL-1,
// 2026-06-02).
//
//
// ─────────────────────────────────────────────────────────────────────────
// WHY THIS HELPER EXISTS
// ─────────────────────────────────────────────────────────────────────────
//
// J-R-CTRL-1 added a uniform `set_schedule(const IGainScheduler&)` API
// to the 5 declared_but_scalar controllers (pid-cascade, indi, smc,
// linear-mpc, adaptive). Per the Rule #46 "fail-loud stash-not-applied"
// contract, the first non-empty install must emit a one-time stderr
// warning so the operator sees that the controller accepted a schedule
// but is still using its scalar baseline gains (the actual scheduler
// → gain-table tick wiring is the J-R-CTRL-1-WIRE-<controller> follow-up
// — see `MOCK_DEBT.yaml::controller-scheduling-*-wire-pending`).
//
// All 5 controllers emit IDENTICAL boilerplate (Rule #23 reusability):
//
//   "WARN: jihad::gnc::<Controller>::set_schedule — installed schedule
//    (kind=<kind>, anchors=<n>) is STASHED but NOT yet wired to the
//    runtime gain lookup. compute() continues using the legacy scalar
//    baseline gains until J-R-CTRL-1-WIRE-<controller> lands. See
//    MOCK_DEBT.yaml::controller-scheduling-<controller>-wire-pending."
//
// — extracting it to a single helper keeps the 5 `set_schedule` bodies
// to ~5 lines each and ensures the message stays consistent.
//
// **NOT a tick-body helper**: the warning is emitted at the INSTALL
// boundary (the `set_schedule` call) and never inside `compute()`.
// Rule #26 — no allocation, no I/O in the hot path. The stash slot
// stored on each controller is read by tests and post-flight tooling,
// not by the controller logic.
//
// Sink: stderr via `std::fputs` — identical precedent to
// `core_cpp/src/gnc/three_loop_autopilot.cpp:103` (J-GS.QNORM.F
// deprecation lane) and `core_cpp/src/rt/heap_guard.cpp:64`. Migrates
// to `jihad::observability::Logger` when J-R7.33.2 lands (Rule #33
// structured logging).
//
// @req SR-CTL-SCHED-INTERFACE-001 (shared with `gain_scheduler.hpp`)

#pragma once

#include "jihad/gnc/gain_scheduler.hpp"

namespace jihad::gnc::scheduler_stash {

// Emit the one-time stash-and-warn message for a declared_but_scalar
// controller. `controller_id` MUST match the controller's
// `name()` (e.g. "pid", "linear-mpc"). `scheduler` is the abstract
// schedule the caller is stashing.
//
// Side-effects: writes one line to stderr the first time the helper is
// called per (controller_id, *this*-shaped invocation). The "one-time"
// part is the caller's responsibility — pass `is_first_install=true`
// only on the first non-empty `set_schedule` call on a given instance.
//
// noexcept — `std::fputs` is noexcept on every C++17 standard library
// implementation; the helper does not throw.
void emit_stash_warning(const char* controller_id,
                         const IGainScheduler& scheduler) noexcept;

// Emit the hard-reject error message for a `supports_scheduling=false`
// controller (autothrottle, nonlinear-mpc). Written to stderr at the
// REJECT boundary; the caller is responsible for the actual reject
// signalling (return false / JIHAD_THROW_OR_TRAP).
//
// noexcept — same `std::fputs` rationale as above.
void emit_reject_warning(const char* controller_id,
                          const IGainScheduler& scheduler) noexcept;

}  // namespace jihad::gnc::scheduler_stash
