/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/gnc/gain_scheduler.hpp — abstract gain-scheduler interface
// (Rule #46 formalisation, founded J-R-CTRL-1, 2026-06-02).
//
//
// ─────────────────────────────────────────────────────────────────────────
// WHY THIS INTERFACE EXISTS
// ─────────────────────────────────────────────────────────────────────────
//
// JIHAD has THREE concrete gain schedulers today, each native to one
// controller family:
//
//   * `LqrScheduler2D`            — Mach × altitude bilinear K matrix
//                                    (consumed by `LqrController::set_schedule`)
//   * `ThreeLoopScheduler`        — Mach × altitude bilinear (k_a, k_q, k_d, k_roll)
//                                    (consumed by `ThreeLoopAutopilot::set_schedule`)
//   * `HinfScheduler`             — Mach × altitude bilinear (A_K, B_K, C_K, D_K)
//                                    (consumed by `HInfController::set_schedule`)
//
// Those three controllers each accept their CONCRETE scheduler type
// directly (J-GS.1.6 closure) — they remain unchanged here so their
// bit-exact parity tests continue to pass (Rule #20).
//
// The OTHER seven controllers in the registry — pid-cascade, indi, smc,
// linear-mpc, nonlinear-mpc, adaptive (L1), autothrottle — currently have
// NO scheduler binding at all. Per Rule #46:
//
//   "controller لا يَدعَم `set_schedule` = blocker لِأَيّ rocket يَحتاج
//    gain scheduling، أَو يُسَجَّل صَراحَةً كَ `scheduling_unsupported`
//    في `MDB.yaml` مَع تَبرير."
//
// The user-authored gain table for any of those seven is therefore
// silently orphaned (Rule #16 F12). J-R-CTRL-1 closes that gap by adding
// a UNIFORM `set_schedule(const IGainScheduler&)` entry point to every
// controller (the 5 "declared_but_scalar" stash the schedule and warn
// once; the 2 "supports_scheduling=false" reject loudly). `IGainScheduler`
// is the abstract supertype that lets a single test loop touch all seven.
//
// ─────────────────────────────────────────────────────────────────────────
// SCOPE
// ─────────────────────────────────────────────────────────────────────────
//
// The interface is INTENTIONALLY minimal:
//
//   * `kind()`         — diagnostic name of the concrete scheduler
//                         (e.g. "lqr-2d-grid", "three-loop-2d-grid",
//                          "noop") for the stash-and-warn log message
//   * `anchor_count()` — number of grid anchors (0 = empty)
//
// It does NOT expose a `gain_at(...)` query because the per-controller
// gain shape differs (3×6 matrix vs 4 scalars vs 4 LTI matrices). The
// existing concrete schedulers each define their own query surface.
//
// This base is deliberately a marker interface today. A future session
// (J-R-CTRL-1-WIRE-* — see `MOCK_DEBT.yaml::controller-scheduling-*`)
// will give each of the 5 declared_but_scalar controllers its own
// per-family scheduler type that implements `IGainScheduler` for
// uniform discovery AND a concrete `gain_at(...)` for the hot path.
// Until then, the abstract supertype is sufficient for the install-time
// contract (uniform `set_schedule` API + diagnostic stash).
//
// ─────────────────────────────────────────────────────────────────────────
// RELATIONSHIP TO EXISTING SCHEDULERS
// ─────────────────────────────────────────────────────────────────────────
//
// `LqrScheduler2D`, `ThreeLoopScheduler`, `HinfScheduler` do NOT inherit
// from `IGainScheduler` in this session (Rule #20 — their downstream
// users rely on bit-exact behaviour, and changing the inheritance chain
// risks a vtable-induced size change that would propagate to disk-format
// `static_assert` checks on the JTLS / JTLQ binaries). They each ship a
// thin `IGainScheduler` adapter (a follow-up `J-R-CTRL-1-ADAPT-*`
// session — out of scope here).
//
// The seven controllers wired in this session each take `const
// IGainScheduler&` and store ONLY the kind/anchor_count for diagnostic
// purposes — they DO NOT keep a reference to the abstract object beyond
// the `set_schedule` call return (Rule #45 encapsulation — no shared
// mutable state across translation units).
//
// @req SR-CTL-SCHED-INTERFACE-001 (registered in docs/system/SRS.yaml —
//   J-R7.SR-BACKFILL-2, 2026-06-03).

#pragma once

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// IGainScheduler — abstract marker base for controller-agnostic
// scheduler installation (Rule #46).
//
// Concrete schedulers are NOT required to inherit from this base today;
// the seven controllers in J-R-CTRL-1 accept it through a NoOpScheduler
// (test code) or a thin adapter (a future `J-R-CTRL-1-ADAPT-*` session).
//
// Lifetime: the controller does NOT take ownership; the reference is
// only valid during the `set_schedule` call. Implementations must be
// stack-friendly (no expensive RAII tail, no thread-shared state).
// ---------------------------------------------------------------------------
class IGainScheduler {
   public:
    virtual ~IGainScheduler() = default;

    // Diagnostic name of the concrete scheduler. Lifetime: must outlive
    // the `set_schedule` call (typically a string literal, so trivially
    // satisfied). Used in the one-time stash-and-warn log message and
    // by tests that introspect which scheduler was last installed.
    virtual const char* kind() const noexcept = 0;

    // Number of design anchors in the scheduler (e.g. `mach_count() *
    // altitude_count()` for a 2-D grid). 0 means "empty — treat as
    // disable". Concrete callers may interpret a non-zero value
    // differently per family (e.g. h-infinity controller order).
    virtual int anchor_count() const noexcept = 0;
};

// ---------------------------------------------------------------------------
// NoOpScheduler — trivial IGainScheduler for tests and the "disable"
// idiom on the 5 declared_but_scalar controllers.
//
// `anchor_count() == 0` so installing a `NoOpScheduler` on any of the
// J-R-CTRL-1 controllers leaves them on the legacy scalar-gain path
// (the stash slot is cleared) without raising the stash-warning.
//
// Defined inline because the only state is the kind string and the
// implementation is trivially `noexcept`.
// ---------------------------------------------------------------------------
class NoOpScheduler final : public IGainScheduler {
   public:
    const char* kind() const noexcept override { return "noop"; }
    int anchor_count() const noexcept override { return 0; }
};

}  // namespace jihad::gnc
