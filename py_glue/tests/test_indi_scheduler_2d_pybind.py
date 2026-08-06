"""J-R-CTRL-1-WIRE-indi-pybind (2026-06-03) — Python operator API for the
INDI 2-D scheduler (heaviest payload — 11 scalars per anchor: G matrix
row-major + g_pinv_damping + omega_dot_cutoff_hz).

@req SR-CTL-INDI-SCHED2D-001, Rule #20, Rule #46
"""
from __future__ import annotations

import math

import numpy as np
import pytest


@pytest.fixture(scope="module")
def gnc():
    from m13_py import gnc
    return gnc


def _make_anchor(gnc, mach: float, alt_m: float, g_scale: float = 1.0):
    pt = gnc.IndiSchedule2DPoint()
    pt.mach = mach
    pt.altitude_m = alt_m
    g = gnc.IndiGainSet()  # control_effectiveness defaults to Identity
    g.control_effectiveness = g_scale * np.eye(3)
    pt.gains = g
    return pt


def _build_grid(gnc, g_scale: float = 1.0):
    anchors = []
    for m in (0.5, 3.0):
        for a in (0.0, 20000.0):
            anchors.append(_make_anchor(gnc, m, a, g_scale))
    return gnc.IndiScheduler2D([0.5, 3.0], [0.0, 20000.0], anchors)


def _make_indi(gnc):
    return gnc.IndiAutopilot(gnc.IndiAutopilotParams())


def test_gain_set_defaults_match_legacy(gnc) -> None:
    g = gnc.IndiGainSet()
    p = gnc.IndiAutopilotParams()
    G = np.asarray(g.control_effectiveness)
    Pg = np.asarray(p.control_effectiveness)
    np.testing.assert_array_equal(G, Pg)
    assert g.g_pinv_damping == p.g_pinv_damping
    assert g.omega_dot_cutoff_hz == p.omega_dot_cutoff_hz


def test_construct_and_query_gain_at_round_trips(gnc) -> None:
    sched = _build_grid(gnc, g_scale=2.5)
    g = sched.gain_at(0.5, 0.0)
    G = np.asarray(g.control_effectiveness)
    np.testing.assert_allclose(G, 2.5 * np.eye(3))


def test_scheduler_metadata(gnc) -> None:
    sched = _build_grid(gnc)
    assert sched.kind == "indi-2d-grid"
    assert sched.anchor_count == 4
    assert gnc.IndiScheduler2D().anchor_count == 0


def test_set_schedule_flips_scheduling_active(gnc) -> None:
    indi = _make_indi(gnc)
    assert indi.scheduling_active is False
    indi.set_schedule(_build_grid(gnc, g_scale=100.0))
    assert indi.scheduling_active is True


def test_empty_schedule_disables(gnc) -> None:
    indi = _make_indi(gnc)
    indi.set_schedule(_build_grid(gnc, g_scale=100.0))
    assert indi.scheduling_active is True
    indi.set_schedule(gnc.IndiScheduler2D())
    assert indi.scheduling_active is False


def test_nan_anchor_rejected_by_constructor(gnc) -> None:
    pt = _make_anchor(gnc, mach=0.5, alt_m=0.0)
    g = gnc.IndiGainSet()
    G = np.eye(3)
    G[1, 1] = math.nan  # poison center cell
    g.control_effectiveness = G
    pt.gains = g
    others = [
        _make_anchor(gnc, mach=3.0, alt_m=0.0),
        _make_anchor(gnc, mach=0.5, alt_m=20000.0),
        _make_anchor(gnc, mach=3.0, alt_m=20000.0),
    ]
    with pytest.raises(Exception):
        gnc.IndiScheduler2D([0.5, 3.0], [0.0, 20000.0], [pt, *others])
