"""J-R-CTRL-1-WIRE-pid-cascade-pybind (2026-06-03) — Python operator API for
the PID-cascade 2-D gain scheduler. Follow-up of J-R-CTRL-1-WIRE-pid-cascade
(2026-06-03, the C++ side) that exposes the scheduler through pybind so
Python-side test fixtures + future operator tools can build a scheduler,
install it on PIDCascadeAutopilot, and verify the install landed.

Coverage matrix (mirrors test_pid_cascade_scheduler_2d_wire.cpp from the
C++ side):
  * GainSet defaults match the legacy scalar PIDCascadeParams defaults
    (Rule #20 bit-exact via mirror).
  * Construct + query gain_at at an anchor — bit-exact round-trip.
  * Scheduler::kind returns 'pid-cascade-2d-grid', anchor_count == grid size.
  * PIDCascadeAutopilot::set_schedule(PidCascadeScheduler2D) — empty grid
    leaves scheduling_active False; non-empty grid flips it True.
  * Empty-scheduler disable idiom: after a non-empty install, installing
    `PidCascadeScheduler2D()` reverts scheduling_active to False.
  * NaN anchor → throws (the inner LqrScheduler2D validator catches it).

@req SR-CTL-PID-SCHED2D-001, SR-CTL-PID-SCHED2D-002, Rule #20, Rule #46
"""
from __future__ import annotations

import math

import pytest


@pytest.fixture(scope="module")
def gnc():
    from m13_py import gnc
    return gnc


def _make_anchor(gnc, mach: float, alt_m: float, gain_multiplier: float = 1.0):
    pt = gnc.PidCascadeSchedule2DPoint()
    pt.mach = mach
    pt.altitude_m = alt_m
    g = gnc.PidCascadeGainSet()  # defaults mirror PIDCascadeParams legacy
    g.Kp_rate_pitch *= gain_multiplier
    g.Ki_rate_pitch *= gain_multiplier
    g.Kd_rate_pitch *= gain_multiplier
    g.K_att_pitch *= gain_multiplier
    pt.gains = g
    return pt


def _build_test_grid(gnc, gain_multiplier: float = 1.0):
    """2×2 grid that brackets (mach=1.5, alt=5000) — matches the C++ test
    pattern (test_pid_cascade_scheduler_2d_wire.cpp)."""
    anchors = []
    for m in (0.5, 3.0):
        for a in (0.0, 20000.0):
            anchors.append(_make_anchor(gnc, m, a, gain_multiplier))
    return gnc.PidCascadeScheduler2D([0.5, 3.0], [0.0, 20000.0], anchors)


# ---------------------------------------------------------------------------
# 1. GainSet defaults mirror the legacy PIDCascadeParams scalar defaults
# ---------------------------------------------------------------------------


def test_gain_set_defaults_mirror_legacy_pid_cascade_params(gnc) -> None:
    """The 12 default values in `PidCascadeGainSet` match the legacy
    `PIDCascadeParams` scalar defaults (Rule #20 bit-exact)."""
    g = gnc.PidCascadeGainSet()
    p = gnc.PIDCascadeParams()
    # All 9 rate-loop PID gains + 3 outer attitude P gains must mirror exactly.
    assert g.Kp_rate_pitch == p.Kp_rate_pitch
    assert g.Ki_rate_pitch == p.Ki_rate_pitch
    assert g.Kd_rate_pitch == p.Kd_rate_pitch
    assert g.Kp_rate_yaw == p.Kp_rate_yaw
    assert g.Ki_rate_yaw == p.Ki_rate_yaw
    assert g.Kd_rate_yaw == p.Kd_rate_yaw
    assert g.Kp_rate_roll == p.Kp_rate_roll
    assert g.Ki_rate_roll == p.Ki_rate_roll
    assert g.Kd_rate_roll == p.Kd_rate_roll
    assert g.K_att_pitch == p.K_att_pitch
    assert g.K_att_yaw == p.K_att_yaw
    assert g.K_att_roll == p.K_att_roll


# ---------------------------------------------------------------------------
# 2. Construct + query gain_at at an anchor → bit-exact round-trip
# ---------------------------------------------------------------------------


def test_construct_and_query_gain_at_anchor_round_trips(gnc) -> None:
    sched = _build_test_grid(gnc, gain_multiplier=2.5)
    # Query at the exact (mach=0.5, alt=0) anchor corner — bilinear interp
    # collapses to the corner anchor's gains (no surprise blending).
    g = sched.gain_at(0.5, 0.0)
    # Defaults * 2.5 — see _make_anchor.
    base = gnc.PidCascadeGainSet()
    assert g.Kp_rate_pitch == pytest.approx(base.Kp_rate_pitch * 2.5)
    assert g.Ki_rate_pitch == pytest.approx(base.Ki_rate_pitch * 2.5)
    assert g.Kd_rate_pitch == pytest.approx(base.Kd_rate_pitch * 2.5)
    assert g.K_att_pitch == pytest.approx(base.K_att_pitch * 2.5)
    # The fields the helper did NOT scale (yaw + roll) stay at their defaults.
    assert g.Kp_rate_yaw == pytest.approx(base.Kp_rate_yaw)
    assert g.K_att_yaw == pytest.approx(base.K_att_yaw)


# ---------------------------------------------------------------------------
# 3. Scheduler metadata (kind + anchor_count + axis counts)
# ---------------------------------------------------------------------------


def test_scheduler_metadata(gnc) -> None:
    sched = _build_test_grid(gnc)
    assert sched.kind == "pid-cascade-2d-grid"
    assert sched.anchor_count == 4  # 2 × 2 grid
    assert sched.mach_count == 2
    assert sched.altitude_count == 2

    empty = gnc.PidCascadeScheduler2D()
    assert empty.kind == "pid-cascade-2d-grid"
    assert empty.anchor_count == 0


# ---------------------------------------------------------------------------
# 4. PIDCascadeAutopilot::set_schedule install + scheduling_active flag
# ---------------------------------------------------------------------------


def test_pid_cascade_autopilot_set_schedule_flips_scheduling_active(gnc) -> None:
    ap = gnc.PIDCascadeAutopilot()
    # Default ⇒ no schedule installed.
    assert ap.scheduling_active is False, "default autopilot has no schedule"

    # Install a non-empty schedule — flag flips True.
    sched = _build_test_grid(gnc)
    ap.set_schedule(sched)
    assert ap.scheduling_active is True, (
        "after set_schedule with anchor_count=4, scheduling_active must be True"
    )


# ---------------------------------------------------------------------------
# 5. Disable idiom — empty scheduler clears the install (Rule #20 + #24)
# ---------------------------------------------------------------------------


def test_pid_cascade_autopilot_empty_schedule_disables(gnc) -> None:
    ap = gnc.PIDCascadeAutopilot()
    ap.set_schedule(_build_test_grid(gnc))
    assert ap.scheduling_active is True

    # Install an EMPTY scheduler — must revert scheduling_active to False.
    # This is the Rule #24 disable idiom (the ONLY way to clear a previously
    # installed schedule, per the C++ header contract).
    ap.set_schedule(gnc.PidCascadeScheduler2D())
    assert ap.scheduling_active is False, (
        "empty PidCascadeScheduler2D must disable scheduling (Rule #20 + #24)"
    )


# ---------------------------------------------------------------------------
# 6. NaN anchor → throws via the inner LqrScheduler2D validator (Rule #13)
# ---------------------------------------------------------------------------


def test_nan_anchor_rejected_by_constructor(gnc) -> None:
    pt = _make_anchor(gnc, mach=0.5, alt_m=0.0)
    g = gnc.PidCascadeGainSet()
    g.Kp_rate_pitch = math.nan  # poison the anchor
    pt.gains = g

    # Build 4-anchor grid where one is NaN; ctor must throw before
    # reaching the autopilot install path (Rule #13 fail-loud).
    other = _make_anchor(gnc, mach=3.0, alt_m=0.0)
    other2 = _make_anchor(gnc, mach=0.5, alt_m=20000.0)
    other3 = _make_anchor(gnc, mach=3.0, alt_m=20000.0)
    with pytest.raises(Exception):
        gnc.PidCascadeScheduler2D(
            [0.5, 3.0], [0.0, 20000.0], [pt, other, other2, other3],
        )
