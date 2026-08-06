#   Copyright (c) 2026
#   All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# py_glue/tests/test_gain_synthesis.py
"""G4 acceptance suite — J-GNC-GAIN-SCHEDULING-MASTER Session 4.

Proves the closed-loop gain-synthesis engine (``gain_synthesis``) satisfies the
plan §7 obligations + the G4 gate:

  * §0.1 / §7.2 — the moment budget is the LOCAL physical authority
    (q̄·S·d·|Cm_δ|·δ_max), NEVER the catalog scalar → genuine variety, and every
    binding cap is physical (servo / local-moment), never ``catalog_runtime_clamp``.
  * §7.2 — every OK anchor clears Jackson GM≥6 dB / PM∈[30°,90°]; an interior
    failure makes the schedule non-runnable.
  * §3.4 — Qabthah1 flies roll-off in EVERY anchor (catalog decision + gate).
  * §7.5 — the utility verdict is honest (adaptive here, driven by real spread).
  * §7.6 — the Shamma scheduling-rate audit bounds |ġ/g| along a trace.
  * §7.7 — the interpolated commanded moment is C0-continuous (bumpless).
  * Rule #20 — the schedule ``content_sha256`` is bit-identical across restarts.
  * Rule #99 — increasing q̄ (Mach) strengthens the plant → higher achievable kp.

@req SR-DSN-GAIN-SYNTHESIS-001 Rule #18 Rule #20 Rule #38 Rule #99
"""
from __future__ import annotations

import math

import pytest

from m13_py.server import gain_synthesis as gs

PRESET = "Qabthah1"


# ---------------------------------------------------------------------------
# Session-scoped schedule (the synthesis is compute-heavy: ~30 anchors × the
# margin sweep). Build ONCE and share across the read-only assertions.
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def schedule() -> gs.GainSynthesisResult:
    return gs.synthesize_schedule(PRESET)


def _ok(result: gs.GainSynthesisResult) -> list[gs.SynthesizedAnchor]:
    return [a for a in result.anchors if a.status == "ok"]


# ── §7.2 — hard constraints on every OK anchor ──────────────────────────────
def test_every_ok_anchor_clears_jackson_margins(schedule) -> None:
    ok = _ok(schedule)
    assert ok, "expected a non-empty controllable envelope"
    for a in ok:
        rep = a.constraint
        assert rep.all_ok, f"M={a.mach} not all_ok: {rep.notes}"
        # GM: ∞ (no crossover) OR ≥ 6 dB
        assert rep.gm_db is None or rep.gm_db >= gs._GM_DB_MIN
        # PM: ∞ OR within the healthy [30, 90] window
        assert rep.pm_deg is None or (
            gs._PM_DEG_MIN <= rep.pm_deg <= gs._PM_DEG_MAX)
        assert rep.stable and rep.crossover_found


def test_schedule_is_runnable_with_no_interior_failure(schedule) -> None:
    # the only non-OK anchors are the peeled low-q boost boundary
    assert schedule.failed_count == 0
    assert schedule.runnable is True
    assert schedule.ok_count >= 2
    for a in schedule.anchors:
        assert a.status in ("ok", "excluded_boost_transient")


# ── §0.1 — the moment budget is LOCAL, never the catalog scalar ─────────────
def test_no_anchor_is_bound_by_the_catalog_scalar_clamp(schedule) -> None:
    # the §0.1 "blue-table lie": a catalog-scalar cap must NEVER drive sizing
    for a in _ok(schedule):
        assert "catalog_runtime_clamp" not in a.constraint.active_caps
        for cap in a.constraint.active_caps:
            assert cap in ("servo_bandwidth", "local_moment_budget",
                           "derivative_lead")


def test_local_moment_budget_produces_real_variety(schedule) -> None:
    # switching from the flat scalar to the local q̄·Cm_δ budget must yield a
    # genuinely varying pitch gain (the founding defect was kp≡0.300 flat).
    kps = sorted(a.kp_rate_pitch for a in _ok(schedule))
    assert kps[-1] > kps[0] * 5.0, "expected ≥5× kp spread across the envelope"
    # the local budget each anchor used tracks q̄ (Rule #99)
    for a in _ok(schedule):
        assert a.moment_avail_local_nm > 0.0


def test_higher_mach_allows_stronger_pitch_gain(schedule) -> None:
    # Rule #99: q̄ rises with Mach → more control authority → higher kp until
    # the servo-bandwidth ceiling clamps it. Check the low-Mach half is
    # strictly weaker than the high-Mach half at the sea-level column.
    col = sorted((a for a in _ok(schedule) if a.i_alt == 0),
                 key=lambda a: a.mach)
    assert len(col) >= 4
    assert col[0].kp_rate_pitch < col[-1].kp_rate_pitch


# ── §3.4 — Qabthah1 flies roll-off in EVERY anchor ──────────────────────────
def test_qabthah1_roll_is_off_in_every_anchor(schedule) -> None:
    for a in schedule.anchors:
        assert a.kp_rate_roll == 0.0
        assert a.ki_rate_roll == 0.0
        assert a.kd_rate_roll == 0.0
        assert a.k_att_roll == 0.0
        assert a.roll_channel in ("off_catalog", "off_no_authority")


# ── §7.5 — honest utility verdict ───────────────────────────────────────────
def test_schedule_utility_is_adaptive_with_physical_caps(schedule) -> None:
    u = schedule.utility
    assert u.utility == "adaptive"
    assert u.unique_gain_sets >= 2
    assert u.max_distance_from_static >= gs._ADAPTIVE_MIN_SPREAD
    # every histogrammed cap is physical (no scalar-cap masquerade)
    for cap in u.cap_histogram:
        assert cap in ("servo_bandwidth", "local_moment_budget",
                       "derivative_lead", "none")


def test_interior_failure_forces_non_runnable_invalid(schedule) -> None:
    # strict mode (no boost-transient peel) turns the low-q boundary failures
    # into hard failures ⇒ non-runnable ⇒ utility invalid (G4 obligation).
    strict = gs.synthesize_schedule(PRESET, peel_boost_transient=False)
    assert strict.failed_count >= 1
    assert strict.runnable is False
    assert strict.utility.utility == "invalid"


# ── §7.7 — bumpless (C0-continuous interpolated moment) ─────────────────────
def test_commanded_moment_is_bumpless(schedule) -> None:
    b = schedule.bumpless
    assert b.ok is True
    assert b.max_jump_frac <= b.limit


# ── §7.6 — Shamma scheduling-rate audit ─────────────────────────────────────
def test_scheduling_rate_audit_needs_a_trace(schedule) -> None:
    # a freshly-built schedule has NOT been audited (the signed trace is a
    # Session-8 artifact) — honest absence, not a fabricated pass.
    assert schedule.scheduling_rate.evaluated is False
    assert schedule.scheduling_rate.ok is None


def test_scheduling_rate_audit_bounds_a_gentle_trace(schedule) -> None:
    # a SLOW cruise sweep (Mach 0.5→0.6 over 10 s) keeps |ġ/g| under η·ω_inner.
    n = 21
    times = tuple(0.5 * k for k in range(n))            # 0..10 s
    mach = tuple(0.5 + 0.1 * k / (n - 1) for k in range(n))
    alt = tuple(0.0 for _ in range(n))
    sr = gs.scheduling_rate_audit(schedule, times_s=times, mach_of_t=mach,
                                  altitude_of_t_m=alt)
    assert sr.evaluated is True
    assert sr.eta_bound is not None and sr.eta_bound > 0.0
    assert sr.max_normalised_gain_rate is not None
    assert sr.ok is True, f"gentle trace tripped Shamma: {sr}"


def test_scheduling_rate_audit_flags_an_aggressive_boost(schedule) -> None:
    # a FAST boost (Mach 0.3→1.0 in 3 s) sweeps the 54× kp spread too quickly
    # ⇒ the Shamma bound is violated ⇒ the audit reports it (§7.6 honest flag).
    n = 31
    times = tuple(3.0 * k / (n - 1) for k in range(n))
    mach = tuple(0.3 + 0.7 * k / (n - 1) for k in range(n))
    alt = tuple(0.0 for _ in range(n))
    sr = gs.scheduling_rate_audit(schedule, times_s=times, mach_of_t=mach,
                                  altitude_of_t_m=alt)
    assert sr.evaluated is True
    assert sr.ok is False
    assert sr.max_normalised_gain_rate > sr.eta_bound


# ── Rule #20 — determinism ──────────────────────────────────────────────────
def test_schedule_hash_is_stable_across_rebuilds(schedule) -> None:
    again = gs.synthesize_schedule(PRESET)
    assert again.content_sha256 == schedule.content_sha256


def test_single_anchor_matches_the_schedule_anchor(schedule) -> None:
    # synthesize_anchor in isolation must reproduce the same gains the whole
    # schedule computed for that (Mach, alt) — no hidden cross-anchor state.
    target = next(a for a in _ok(schedule) if a.i_alt == 0 and a.mach == 0.5)
    solo = gs.synthesize_anchor(PRESET, 0.5, 0.0, i_mach=target.i_mach, i_alt=0)
    assert solo.status == "ok"
    assert math.isclose(solo.kp_rate_pitch, target.kp_rate_pitch, rel_tol=0,
                        abs_tol=0)
    assert math.isclose(solo.k_att_pitch, target.k_att_pitch, rel_tol=0,
                        abs_tol=0)
    assert solo.kp_rate_roll == 0.0


# ── boundary / honesty ──────────────────────────────────────────────────────
def test_low_q_boost_transient_is_peeled_not_faked(schedule) -> None:
    # the sub-controllable Mach 0.1 corner is EXCLUDED (reachable-envelope
    # boundary), never accepted with fabricated gains (Rule #38).
    excluded = [a for a in schedule.anchors
                if a.status == "excluded_boost_transient"]
    assert excluded, "expected the low-q boost boundary to be peeled"
    for a in excluded:
        assert a.mach <= 0.25  # only the low-Mach edge


def test_out_of_domain_mach_anchor_fails_honestly() -> None:
    # an anchor outside the aero domain records design_error, never raises.
    a = gs.synthesize_anchor(PRESET, 5.0, 1000.0)
    assert a.status == "failed"
    assert a.design_error is not None
    assert "LocalPlantError" in a.design_error or "domain" in a.design_error.lower()
