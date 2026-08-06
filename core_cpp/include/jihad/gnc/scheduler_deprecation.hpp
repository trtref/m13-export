/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc/scheduler_deprecation.hpp — Rule #24 deprecation lane.
//
//
// J-GS.QNORM.F (2026-06-02) — emits a soft warning when a classical
// `ThreeLoopScheduler` is installed with an envelope wide enough that the
// q-normalised sibling (`QNormalisedThreeLoopScheduler`) would significantly
// help. The check is HEURISTIC: it walks the schedule's `mach × altitude`
// anchor set, computes the dynamic pressure
//
//     q(M, h) = ½ · ρ(h) · (M · a_s)²
//
// at every anchor using an ISA exponential atmosphere approximation
// (ρ(h) ≈ ρ₀ · exp(−h / H), H ≈ 8500 m) and a fixed speed of sound
// a_s ≈ 340 m/s. The classical scheduler stores `k = K · q_design` directly,
// so adjacent anchors that span a wide range of `q` produce a schedule whose
// `|Δk|/Δaxis` rates can exceed the lipschitz CI gate's default bound by
// 10×–100×. The q-normalised scheduler stores q-INVARIANT factors and divides
// by the runtime `q` from `nav.air_data`, producing ~50× smoother schedules.
//
// **What this header does NOT do:**
//   * Emit the warning itself — that lives at the caller
//     (`ThreeLoopAutopilot::set_schedule`, which has the schedule in hand at
//     install time). This header only answers the boolean «is the envelope
//     wide enough that q-normalisation would help?».
//   * Run inside the tick body (Rule #26) — the check is install-time only.
//     The classical scheduler stays valid for A1_tactical (q variation ~2×),
//     which is precisely the envelope this heuristic refuses to flag.
//   * Read `nav.air_data` — it only inspects the anchor grid (static,
//     known at install time). No runtime state, no allocations, deterministic
//     (Rule #20) — same anchors → same boolean every time.
//
// The threshold of `q_max / q_min > 5` is calibrated to fire on cruise / SAM /
// SRBM / HGV envelopes (the 10 rockets currently failing the lipschitz gate
// with default bounds) without firing on A1_tactical (q variation ~2× across
// Mach 0.5..3 × alt 0..20km). The constant is named (Rule #25) for one-line
// audit visibility.
//
// **Approximation regime** (J-ATM-UNIFY.0 audit 2026-07-13, Rule #72): the
// exp density used here is only < 5 % accurate in [0, ~8 km] — measured
// error is +7.8 % @ 15 km, +31 % @ 20 km, +95 % @ 30 km (see
// `APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa`). This is
// ACCEPTABLE HERE because the check is a boolean advisory (5× ratio gate),
// not a flight-path quantity — a ±31 % error on q_max/q_min at the top of
// the envelope only shifts the ratio by a fraction that stays clearly
// above or below 5 for the classes we care about. **J-ATM-UNIFY.4.7
// fast-check verdict (2026-07-14): exp STAYS — no migration.** Any envelope
// reaching ≥ ~14 km has density ratio exp(h/H) ≥ 5 ALONE, so q_max/q_min
// ≫ 5 under BOTH exp and the sealed table (10-120× for the cruise / SAM /
// SRBM / HGV rockets this gate fires on — see LIPSCHITZ_BOUNDS.yaml); the
// only reachable flip is a contrived narrow ≤ 5 km envelope within ~4 % of
// the 5× threshold (exp 4.83 vs table 5.03), which is neither a wide
// envelope nor a flight quantity. Migrating a pure-scalar deprecation-lane
// advisory to pull in the (Eigen-bearing) AtmosphereModel would also cost
// the file's ARM/WASM portability (Rule #21) for zero verdict change.
//
// @req SR-CTL-DEPR-QNORM-001 — TODO (J-GS.QNORM.F closure): register in
//   docs/system/SRS.yaml + docs/system/SR_TRACEABILITY.yaml. Tracked under
//   MOCK_DEBT::gain-schedule-q-normalised-scheduler.

#pragma once

#include "jihad/gnc/three_loop_scheduler.hpp"

namespace jihad::gnc::deprecation {

// Returns true iff the schedule's envelope is "wide" — i.e. the ratio
// q_max / q_min across the (mach × altitude) anchor set exceeds 5×.
//
// When true, `ThreeLoopAutopilot::set_schedule` SHOULD emit a deprecation
// warning recommending the q-normalised scheduler. When false (empty
// schedule, single-anchor schedule, or A1_tactical-class envelope), the
// caller stays silent — the classical scheduler is the appropriate choice
// for narrow envelopes.
//
// Implementation: exponential ISA atmosphere ρ(h) = ρ₀·exp(−h/H) with
// H = 8500 m and a fixed speed of sound 340 m/s; `q = ½·ρ·V²`. Adversarially
// guarded against NaN / non-finite anchor values (Rule #12) and the empty-
// schedule case (returns false — nothing to warn about).
//
// noexcept — pure function of the schedule's axes; no allocation, no
// exceptions, no global state.
bool schedule_envelope_recommends_q_normalisation(
    const ThreeLoopScheduler& schedule) noexcept;

}  // namespace jihad::gnc::deprecation
