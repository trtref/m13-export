"""J-R-CTRL-1-WIRE-linear-mpc-pybind (2026-06-03) — Python operator API for
the LMPC integral-trio 2-D scheduler. Mirrors test_pid_cascade_scheduler_2d_pybind.

@req SR-CTL-LMPC-SCHED2D-001, Rule #20, Rule #46
"""
from __future__ import annotations

import math

import pytest


@pytest.fixture(scope="module")
def gnc():
    from m13_py import gnc
    return gnc


def _make_anchor(gnc, mach: float, alt_m: float, gain: float = 0.0):
    pt = gnc.LinearMpcSchedule2DPoint()
    pt.mach = mach
    pt.altitude_m = alt_m
    g = gnc.LinearMpcGainSet()  # defaults: gain=0, clamp=(1,1,1), leak=0
    g.attitude_integral_gain = gain
    pt.gains = g
    return pt


def _build_grid(gnc, gain: float = 0.0):
    anchors = []
    for m in (0.5, 3.0):
        for a in (0.0, 20000.0):
            anchors.append(_make_anchor(gnc, m, a, gain))
    return gnc.LinearMpcScheduler2D([0.5, 3.0], [0.0, 20000.0], anchors)


def _make_lmpc(gnc):
    return gnc.LinearMpcController(gnc.LinearMpcParams.make_default())


def test_gain_set_defaults_match_legacy(gnc) -> None:
    g = gnc.LinearMpcGainSet()
    # Defaults mirror LinearMpcParams.attitude_integral_*
    assert g.attitude_integral_gain == 0.0
    assert g.attitude_integral_clamp_roll == 1.0
    assert g.attitude_integral_clamp_pitch == 1.0
    assert g.attitude_integral_clamp_yaw == 1.0
    assert g.attitude_integral_leak_hz == 0.0


def test_construct_and_query_gain_at_round_trips(gnc) -> None:
    sched = _build_grid(gnc, gain=1.5)
    g = sched.gain_at(0.5, 0.0)
    assert g.attitude_integral_gain == pytest.approx(1.5)


def test_scheduler_metadata(gnc) -> None:
    sched = _build_grid(gnc)
    assert sched.kind == "linear-mpc-2d-grid"
    assert sched.anchor_count == 4
    assert gnc.LinearMpcScheduler2D().anchor_count == 0


def test_set_schedule_flips_scheduling_active(gnc) -> None:
    lmpc = _make_lmpc(gnc)
    assert lmpc.scheduling_active is False
    lmpc.set_schedule(_build_grid(gnc, gain=1.0))
    assert lmpc.scheduling_active is True


def test_empty_schedule_disables(gnc) -> None:
    lmpc = _make_lmpc(gnc)
    lmpc.set_schedule(_build_grid(gnc, gain=1.0))
    assert lmpc.scheduling_active is True
    lmpc.set_schedule(gnc.LinearMpcScheduler2D())
    assert lmpc.scheduling_active is False


def test_nan_anchor_rejected_by_constructor(gnc) -> None:
    pt = _make_anchor(gnc, mach=0.5, alt_m=0.0)
    g = gnc.LinearMpcGainSet()
    g.attitude_integral_gain = math.nan
    pt.gains = g
    others = [
        _make_anchor(gnc, mach=3.0, alt_m=0.0),
        _make_anchor(gnc, mach=0.5, alt_m=20000.0),
        _make_anchor(gnc, mach=3.0, alt_m=20000.0),
    ]
    with pytest.raises(Exception):
        gnc.LinearMpcScheduler2D([0.5, 3.0], [0.0, 20000.0], [pt, *others])
