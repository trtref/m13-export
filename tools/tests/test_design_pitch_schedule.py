"""Unit tests for `tools/design_pitch_schedule.py` (SR-GUI-PITCHPROG-003).

The design-only θ(t) schedule shaper must be:
 1. deterministic (Rule #20) — same inputs → byte-identical output.
 2. envelope-safe (Rule #32) — every pitch knot in [-90, 90]°.
 3. contract-shaped — paired arrays, strictly-increasing times, 2..16 knots.
 4. physically monotone — gravity-turn pitch decreases from gamma0.
 5. target-apogee bisection converges + is monotone in thrust.
 6. reuses the SHARED gravity-turn ODE (Rule #23) — the same integrator the
    frozen baseline consumes (verified by cross-checking the t=0 / gamma0 seed).
"""
from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "design_pitch_schedule.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("design_pitch_schedule", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def tool():
    return _load_tool()


def test_shape_mode_is_deterministic(tool):
    a = tool.design_schedule(n_knots=6, gamma0_deg=85.0, t_end_s=12.0)
    b = tool.design_schedule(n_knots=6, gamma0_deg=85.0, t_end_s=12.0)
    assert a == b


def test_target_apogee_mode_is_deterministic(tool):
    a = tool.design_schedule(n_knots=6, target_apogee_m=4000.0, t_end_s=12.0)
    b = tool.design_schedule(n_knots=6, target_apogee_m=4000.0, t_end_s=12.0)
    assert a == b


def test_output_is_paired_and_correct_length(tool):
    s = tool.design_schedule(n_knots=7, gamma0_deg=80.0, t_end_s=10.0)
    assert set(s.keys()) == {"schedule_time_s", "schedule_pitch_deg"}
    assert len(s["schedule_time_s"]) == 7
    assert len(s["schedule_pitch_deg"]) == 7


def test_times_are_strictly_increasing(tool):
    s = tool.design_schedule(n_knots=8, gamma0_deg=85.0, t_end_s=12.0)
    times = s["schedule_time_s"]
    assert all(times[i] > times[i - 1] for i in range(1, len(times)))
    assert times[0] == 0.0


def test_pitch_knots_inside_envelope(tool):
    s = tool.design_schedule(n_knots=10, gamma0_deg=89.0, t_end_s=15.0)
    for p in s["schedule_pitch_deg"]:
        assert tool.PITCH_MIN_DEG <= p <= tool.PITCH_MAX_DEG


def test_first_knot_matches_launch_angle(tool):
    s = tool.design_schedule(n_knots=5, gamma0_deg=82.5, t_end_s=8.0)
    assert s["schedule_pitch_deg"][0] == pytest.approx(82.5, abs=1e-6)
    assert s["schedule_time_s"][0] == 0.0


def test_gravity_turn_pitch_decreases_monotonically(tool):
    # Under a pure gravity turn, gamma decreases from gamma0 (Zarchan Ch.12).
    s = tool.design_schedule(n_knots=8, gamma0_deg=85.0, t_end_s=12.0)
    pitches = s["schedule_pitch_deg"]
    assert all(pitches[i] <= pitches[i - 1] + 1e-9 for i in range(1, len(pitches)))
    assert pitches[-1] < pitches[0]


def test_target_apogee_bisection_hits_target(tool):
    target = 3500.0
    thrust = tool.solve_thrust_for_apogee(target, 85.0, 30.0, 12.0)
    # Re-integrate at the solved thrust and confirm the final altitude is close.
    from _gravity_turn_ode import G0, integrate  # noqa: E402
    traj = integrate(math.radians(85.0), 30.0, tool.DT, 12.0, thrust, G0)
    assert traj[-1][4] == pytest.approx(target, rel=1e-3)


def test_higher_apogee_requires_more_thrust(tool):
    lo = tool.solve_thrust_for_apogee(2000.0, 85.0, 30.0, 12.0)
    hi = tool.solve_thrust_for_apogee(5000.0, 85.0, 30.0, 12.0)
    assert hi > lo


def test_rejects_too_few_knots(tool):
    with pytest.raises(ValueError):
        tool.sample_gamma_schedule(85.0, 30.0, 40.0, 12.0, 1)


def test_rejects_over_cap_knots(tool):
    with pytest.raises(ValueError):
        tool.sample_gamma_schedule(85.0, 30.0, 40.0, 12.0, tool.MAX_SCHEDULE_POINTS + 1)


def test_max_schedule_points_matches_core_cap(tool):
    # SSOT: must equal PitchProgramConfig::kMaxSchedulePoints (16).
    assert tool.MAX_SCHEDULE_POINTS == 16
