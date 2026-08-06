# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the open-loop ballistic impact-vs-aim miss helper (J-R7.71).

Pure-function coverage of ``compute_ballistic_impact_miss`` — the Rule #16 F12
closure for the Page 2.4 deep-inspection finding (an unguided ballistic run's
fixed aim point produced no accuracy KPI). Asserts the honest-by-construction
contract (Rule #36): a real CEP from the descent when it applies, ``None``
otherwise — never a fabricated impact.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List

import pytest

from m13_py.server._ballistic_impact import compute_ballistic_impact_miss
from m13_py.server.schemas import TargetPose


@dataclass
class _Snap:
    """Minimal trajectory sample matching the helper's structural protocol."""

    t: float
    altitude: float
    pos_ned: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])


def _static_aim(n: float, e: float, d: float = 0.0) -> TargetPose:
    return TargetPose(
        position_ned=[n, e, d],
        velocity_ned=[0.0, 0.0, 0.0],
        acceleration_ned=[0.0, 0.0, 0.0],
        moving=False,
    )


def _arc(impact_n: float, impact_e: float, apogee_alt: float = 500.0) -> List[_Snap]:
    """A simple up-then-down arc landing horizontally at (impact_n, impact_e)."""
    return [
        _Snap(t=0.0, altitude=0.0, pos_ned=[0.0, 0.0, 0.0]),
        _Snap(t=5.0, altitude=apogee_alt, pos_ned=[impact_n / 2, impact_e / 2, -apogee_alt]),
        _Snap(t=10.0, altitude=0.0, pos_ned=[impact_n, impact_e, 0.0]),
    ]


def test_static_ground_impact_reports_ballistic_cep():
    # Impact at N=1010 vs aim N=1000 ⇒ 10 m horizontal CEP.
    miss = compute_ballistic_impact_miss(_arc(1010.0, 0.0), _static_aim(1000.0, 0.0), 50.0)
    assert miss is not None
    assert miss.metric_kind == "ballistic_impact"
    assert miss.intercepted is False
    assert miss.miss_distance_m == pytest.approx(10.0, abs=1e-6)
    assert miss.miss_vertical_m is None
    assert miss.min_range_m is None
    assert miss.time_of_cpa_s == pytest.approx(10.0, abs=1e-6)


def test_success_radius_gate_pass_and_fail():
    near = compute_ballistic_impact_miss(_arc(1010.0, 0.0), _static_aim(1000.0, 0.0), 50.0)
    assert near is not None and near.hit is True
    far = compute_ballistic_impact_miss(_arc(1010.0, 0.0), _static_aim(1000.0, 0.0), 5.0)
    assert far is not None and far.hit is False
    no_gate = compute_ballistic_impact_miss(_arc(1010.0, 0.0), _static_aim(1000.0, 0.0), None)
    assert no_gate is not None and no_gate.hit is None


def test_physical_hit_gate_independent_of_accuracy_gate():
    # J-R7.MISSION-TARGET-SIM-REACH — radius_m (footprint) → physical_hit, a
    # gate DISTINCT from success_radius_m (accuracy CEP). 10 m miss:
    #   target_radius_m=50 (generous footprint) ⇒ physical_hit True
    #   success_radius_m=5 (tight CEP)          ⇒ hit          False
    miss = compute_ballistic_impact_miss(
        _arc(1010.0, 0.0),
        _static_aim(1000.0, 0.0),
        5.0,  # success_radius_m (CEP)
        target_radius_m=50.0,  # footprint
    )
    assert miss is not None
    assert miss.physical_hit is True
    assert miss.hit is False
    assert miss.target_radius_m == pytest.approx(50.0)


def test_physical_hit_none_without_threshold():
    miss = compute_ballistic_impact_miss(
        _arc(1010.0, 0.0), _static_aim(1000.0, 0.0), None
    )
    assert miss is not None
    assert miss.target_radius_m is None
    assert miss.physical_hit is None  # no fabricated verdict (Rule #36)


def test_tof_gate_pass_and_fail():
    # Impact at t=10 s (from _arc). success_tof_s=20 ⇒ met; =5 ⇒ not met.
    met = compute_ballistic_impact_miss(
        _arc(1010.0, 0.0), _static_aim(1000.0, 0.0), None, success_tof_s=20.0
    )
    assert met is not None and met.tof_met is True
    assert met.success_tof_s == pytest.approx(20.0)
    late = compute_ballistic_impact_miss(
        _arc(1010.0, 0.0), _static_aim(1000.0, 0.0), None, success_tof_s=5.0
    )
    assert late is not None and late.tof_met is False
    no_gate = compute_ballistic_impact_miss(
        _arc(1010.0, 0.0), _static_aim(1000.0, 0.0), None
    )
    assert no_gate is not None and no_gate.tof_met is None


def test_cross_range_component_included():
    # Impact offset purely cross-range (E) ⇒ CEP = |dE|.
    miss = compute_ballistic_impact_miss(_arc(1000.0, 30.0), _static_aim(1000.0, 0.0), None)
    assert miss is not None
    assert miss.miss_distance_m == pytest.approx(30.0, abs=1e-6)


def test_interpolates_sub_step_impact_point():
    # Aim altitude = 0; the descent brackets it between t=5 (alt 100, N=100) and
    # t=7 (alt -100, N=300). Linear interp ⇒ crossing at N=200, t=6.
    hist = [
        _Snap(t=0.0, altitude=0.0, pos_ned=[0.0, 0.0, 0.0]),
        _Snap(t=3.0, altitude=200.0, pos_ned=[60.0, 0.0, -200.0]),
        _Snap(t=5.0, altitude=100.0, pos_ned=[100.0, 0.0, -100.0]),
        _Snap(t=7.0, altitude=-100.0, pos_ned=[300.0, 0.0, 100.0]),
    ]
    miss = compute_ballistic_impact_miss(hist, _static_aim(0.0, 0.0), None)
    assert miss is not None
    # Crossing at N=200 vs aim N=0 ⇒ 200 m; time 6 s.
    assert miss.miss_distance_m == pytest.approx(200.0, abs=1e-6)
    assert miss.time_of_cpa_s == pytest.approx(6.0, abs=1e-6)


def test_elevated_target_uses_aim_altitude_plane():
    # Aim 300 m up (alt_m=300 ⇒ pos_ned D=-300). The descent crosses alt=300
    # between t=3 (alt 400, N=400) and t=5 (alt 200, N=600) ⇒ interp N=500.
    hist = [
        _Snap(t=0.0, altitude=0.0, pos_ned=[0.0, 0.0, 0.0]),
        _Snap(t=2.0, altitude=500.0, pos_ned=[300.0, 0.0, -500.0]),
        _Snap(t=3.0, altitude=400.0, pos_ned=[400.0, 0.0, -400.0]),
        _Snap(t=5.0, altitude=200.0, pos_ned=[600.0, 0.0, -200.0]),
    ]
    miss = compute_ballistic_impact_miss(hist, _static_aim(520.0, 0.0, d=-300.0), None)
    assert miss is not None
    # Crossing at N=500 vs aim N=520 ⇒ 20 m.
    assert miss.miss_distance_m == pytest.approx(20.0, abs=1e-6)


def test_no_target_returns_none():
    assert compute_ballistic_impact_miss(_arc(1010.0, 0.0), None, None) is None


def test_moving_target_returns_none():
    tp = TargetPose(
        position_ned=[1000.0, 0.0, 0.0],
        velocity_ned=[10.0, 0.0, 0.0],
        acceleration_ned=[0.0, 0.0, 0.0],
        moving=True,
    )
    assert compute_ballistic_impact_miss(_arc(1010.0, 0.0), tp, None) is None


def test_accelerating_target_returns_none():
    tp = TargetPose(
        position_ned=[1000.0, 0.0, 0.0],
        velocity_ned=[0.0, 0.0, 0.0],
        acceleration_ned=[0.0, 5.0, 0.0],
        moving=False,
    )
    assert compute_ballistic_impact_miss(_arc(1010.0, 0.0), tp, None) is None


def test_never_descends_returns_none():
    # Monotonic climb (sim hit the time limit before impact) ⇒ no CEP.
    climb = [
        _Snap(t=0.0, altitude=0.0, pos_ned=[0.0, 0.0, 0.0]),
        _Snap(t=5.0, altitude=500.0, pos_ned=[500.0, 0.0, -500.0]),
        _Snap(t=10.0, altitude=1500.0, pos_ned=[1010.0, 0.0, -1500.0]),
    ]
    assert compute_ballistic_impact_miss(climb, _static_aim(1000.0, 0.0), None) is None


def test_aim_above_apogee_returns_none():
    # Target altitude (800 m) is above the trajectory apogee (500 m) ⇒ the
    # rocket never reaches the aim plane ⇒ no impact-vs-aim (honest None).
    miss = compute_ballistic_impact_miss(
        _arc(1010.0, 0.0, apogee_alt=500.0), _static_aim(1000.0, 0.0, d=-800.0), None
    )
    assert miss is None


def test_too_few_samples_returns_none():
    assert compute_ballistic_impact_miss([_Snap(t=0.0, altitude=0.0)], _static_aim(1000.0, 0.0), None) is None
    assert compute_ballistic_impact_miss([], _static_aim(1000.0, 0.0), None) is None


def test_nan_altitude_is_skipped_not_poisoned():
    # A NaN intermediate altitude must not poison the result (Rule #12): the
    # clean bracketing crossing is still found.
    hist = [
        _Snap(t=0.0, altitude=0.0, pos_ned=[0.0, 0.0, 0.0]),
        _Snap(t=4.0, altitude=400.0, pos_ned=[400.0, 0.0, -400.0]),
        _Snap(t=6.0, altitude=float("nan"), pos_ned=[600.0, 0.0, float("nan")]),
        _Snap(t=8.0, altitude=100.0, pos_ned=[800.0, 0.0, -100.0]),
        _Snap(t=10.0, altitude=-50.0, pos_ned=[1010.0, 0.0, 50.0]),
    ]
    miss = compute_ballistic_impact_miss(hist, _static_aim(1000.0, 0.0), None)
    assert miss is not None
    assert math.isfinite(miss.miss_distance_m)
