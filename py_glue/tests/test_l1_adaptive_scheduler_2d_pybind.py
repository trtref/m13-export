"""J-R-CTRL-1-WIRE-adaptive-l1-pybind (2026-06-03) — Python operator API for
the L1-Adaptive 2-D operator-tunable subset scheduler. Mirrors
test_pid_cascade_scheduler_2d_pybind. Also covers the NEW 5-arg
update(x, r, t, mach, altitude_m) overload introduced in the C++ side.

@req SR-CTL-L1A-SCHED2D-001, Rule #20, Rule #46
"""
from __future__ import annotations

import math

import numpy as np
import pytest


@pytest.fixture(scope="module")
def gnc():
    from m13_py import gnc
    return gnc


def _make_anchor(gnc, mach: float, alt_m: float, sigma_max: float = 100.0):
    pt = gnc.L1AdaptiveSchedule2DPoint()
    pt.mach = mach
    pt.altitude_m = alt_m
    g = gnc.L1AdaptiveGainSet()  # defaults match L1AdaptiveParams
    g.sigma_max = sigma_max
    pt.gains = g
    return pt


def _build_grid(gnc, sigma_max: float = 100.0):
    anchors = []
    for m in (0.5, 3.0):
        for a in (0.0, 20000.0):
            anchors.append(_make_anchor(gnc, m, a, sigma_max))
    return gnc.L1AdaptiveScheduler2D([0.5, 3.0], [0.0, 20000.0], anchors)


def _make_l1(gnc):
    p = gnc.L1AdaptiveParams()
    p.A_m = np.array([[-2.0, 0.0], [0.0, -3.0]])
    p.b = np.array([1.0, 1.0])
    p.c = np.array([1.0, 0.0])
    return gnc.L1AdaptiveController(p)


def test_gain_set_defaults_match_legacy(gnc) -> None:
    g = gnc.L1AdaptiveGainSet()
    p = gnc.L1AdaptiveParams()
    assert g.omega_lo == p.omega_lo
    assert g.omega_hi == p.omega_hi
    assert g.sigma_max == p.sigma_max
    assert g.gamma_omega == p.gamma_omega
    assert g.gamma_sigma == p.gamma_sigma
    assert g.omega_c_filter == p.omega_c_filter


def test_construct_and_query_gain_at_round_trips(gnc) -> None:
    sched = _build_grid(gnc, sigma_max=5.0)
    g = sched.gain_at(0.5, 0.0)
    assert g.sigma_max == pytest.approx(5.0)


def test_scheduler_metadata(gnc) -> None:
    sched = _build_grid(gnc)
    assert sched.kind == "l1-adaptive-2d-grid"
    assert sched.anchor_count == 4
    assert gnc.L1AdaptiveScheduler2D().anchor_count == 0


def test_set_schedule_flips_scheduling_active(gnc) -> None:
    l1 = _make_l1(gnc)
    assert l1.scheduling_active is False
    l1.set_schedule(_build_grid(gnc))
    assert l1.scheduling_active is True


def test_empty_schedule_disables(gnc) -> None:
    l1 = _make_l1(gnc)
    l1.set_schedule(_build_grid(gnc))
    assert l1.scheduling_active is True
    l1.set_schedule(gnc.L1AdaptiveScheduler2D())
    assert l1.scheduling_active is False


def test_five_arg_update_bit_exact_with_three_arg_when_no_scheduler(gnc) -> None:
    """Rule #20 — the 5-arg update path must produce bit-identical output
    with the 3-arg path when no scheduler is installed."""
    l1_a = _make_l1(gnc)
    l1_b = _make_l1(gnc)
    x = np.array([0.1, 0.0])
    u3 = l1_a.update(x, 1.0, 0.01)
    u5 = l1_b.update(x, 1.0, 0.01, 1.5, 5000.0)
    assert u3 == u5, (
        f"3-arg vs 5-arg with no scheduler must be bit-identical; got {u3} vs {u5}"
    )


def test_nan_anchor_rejected_by_constructor(gnc) -> None:
    pt = _make_anchor(gnc, mach=0.5, alt_m=0.0)
    g = gnc.L1AdaptiveGainSet()
    g.sigma_max = math.nan
    pt.gains = g
    others = [
        _make_anchor(gnc, mach=3.0, alt_m=0.0),
        _make_anchor(gnc, mach=0.5, alt_m=20000.0),
        _make_anchor(gnc, mach=3.0, alt_m=20000.0),
    ]
    with pytest.raises(Exception):
        gnc.L1AdaptiveScheduler2D([0.5, 3.0], [0.0, 20000.0], [pt, *others])
