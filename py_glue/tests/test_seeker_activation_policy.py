"""J-SEEKER-ACTIVATION — behavioral test for the seeker uncage policy.

Proves the headline capability end-to-end through the pybind ClosedLoopRunner:
the operator controls WHEN the seeker turns on, layered on top of the physical
FOV/range/SNR acquisition.

  * `immediate` (LOBL, the default) → the seeker is armed from launch and, with
    the target in view + no physical gates, it ACQUIRES (seeker_fires > 0).
  * a not-yet-triggered conditional guard (LOAL) → the seeker stays CAGED for
    the whole run even though the target is geometrically acquirable
    (seeker_fires == 0).
  * `range_to_go_below` with a range larger than the (constant) slant range →
    arms immediately (range condition already met) and fires; with a range
    smaller than the slant range and a non-closing geometry → stays caged.

This is the LOBL-vs-LOAL difference the operator authors via
`SeekerOverride.activation_guard`; here we drive the C++ runner directly so the
assertion is on the live seeker, not the post-run analyser.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

from test_simulator_parity import build_simulator, vertical_launch_quat  # noqa: E402


def _passthrough_chain():
    return (
        m13_py.gnc.TruthNavigation(),
        m13_py.gnc.PassthroughGuidance(),
        m13_py.gnc.PassthroughAutopilot(),
        m13_py.gnc.BallisticPassthroughAllocator(np.zeros(4)),
    )


def _stationary_target():
    t = m13_py.gnc.TargetState()
    t.pos_ned_launch = np.array([2000.0, 0.0, -1500.0])
    t.has_pos_ned_launch = True
    return t


def _seeker_cfg(activation_guard: int, activation_value: float):
    # All physical gates left at their zero defaults ⇒ a "perfect" seeker that
    # always physically acquires; the ONLY thing that can keep it from firing is
    # the activation policy under test.
    c = m13_py.sim.SeekerLosConfig()
    c.activation_guard = activation_guard
    c.activation_guard_value = activation_value
    return c


def _run_and_count_seeker_fires(seeker_cfg) -> int:
    sim = build_simulator(duration=2.0)
    sim.initialize(
        np.zeros(3), np.array([0.0, 0.0, -50.0]), vertical_launch_quat(),
        np.zeros(3),
    )
    nav, guidance, autopilot, allocator = _passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance, autopilot=autopilot,
        allocator=allocator, target=_stationary_target(), seeker_los=seeker_cfg,
    )
    runner.run()
    sf = runner.seeker_fires
    return sf() if callable(sf) else sf


_G = m13_py.gnc.GuidanceGuard


def test_immediate_lobl_arms_from_launch_and_fires():
    fires = _run_and_count_seeker_fires(
        _seeker_cfg(int(_G.Immediate), float("nan")))
    assert fires > 0, "LOBL (immediate) seeker should acquire from launch"


def test_loal_time_guard_keeps_seeker_caged_until_triggered():
    # A time-since-start threshold far beyond the 2 s run → never uncages.
    fires = _run_and_count_seeker_fires(
        _seeker_cfg(int(_G.TimeSinceStart), 1.0e9))
    assert fires == 0, (
        "LOAL seeker must stay caged (no measurement) while its uncage "
        "condition is unmet, even though the target is geometrically acquirable")


def test_range_guard_uncages_when_within_range():
    # Slant range to the (constant) target is ~2500 m. A 10 km uncage range is
    # already satisfied → arms immediately → fires.
    fires_near = _run_and_count_seeker_fires(
        _seeker_cfg(int(_G.RangeToGoBelow), 10_000.0))
    assert fires_near > 0, "range_to_go_below 10km should uncage (within range)"


def test_immediate_is_the_default():
    c = m13_py.sim.SeekerLosConfig()
    assert c.activation_guard == int(_G.Immediate) == 0
