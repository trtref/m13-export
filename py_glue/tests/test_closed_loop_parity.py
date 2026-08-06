#!/usr/bin/env python3
"""Track B (J-TB.7) — Closed-loop runner parity & determinism gate.

Honours four parity properties:

  1. **Determinism (SR-CTL-TB-001)** — same inputs ⇒ byte-identical
     ``Simulator.history``.
  2. **Tick budget (SR-CTL-TB-003)** — ``runner.last_tick_us`` ≤ 1 ms
     averaged over 200 ticks on the host reference machine.
  3. **Open-loop cross-runner parity** — ClosedLoopRunner with a
     passthrough chain (TruthNav + PassthroughGuidance +
     PassthroughAutopilot + BallisticPassthroughAllocator with zero
     fins) yields the same ``Simulator.history`` as the legacy
     ``sim.run()`` open-loop path. Drift here would break every
     existing parity test in the suite.
  4. **Backend-independence sanity** — switching the navigation
     backend while keeping the rest of the chain at passthrough does
     NOT alter the trajectory (because no information flows from nav
     back to the actuators in the passthrough chain).

⚠️ **Not yet implemented in this session**:
``6DOF_v4_pure`` Python-reference golden CSVs (the full SR-CTL-TB-005
gate). Producing those requires:

  * Building a parallel Python rocket configuration that matches the
    canonical Qabthah1-equivalent C++ default rocket bit-exactly.
  * Independent DAL-A reviewer sign-off per the plan.

The four trajectories (zero-cmd, pid step, lqr ramp, apn maneuvering)
are tracked in the Track B closure block of `PENDING_PLAN.md` for the
DAL-A engagement.

@req SR-CTL-TB-001 SR-CTL-TB-003
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

from test_simulator_parity import (  # noqa: E402
    build_simulator,
    vertical_launch_quat,
)


def _passthrough_chain():
    nav = m13_py.gnc.TruthNavigation()
    guidance = m13_py.gnc.PassthroughGuidance()
    autopilot = m13_py.gnc.PassthroughAutopilot()
    allocator = m13_py.gnc.BallisticPassthroughAllocator(np.zeros(4))
    return nav, guidance, autopilot, allocator


def _initialize(sim):
    sim.initialize(
        np.zeros(3),
        np.array([0.0, 0.0, -50.0]),  # 50 m/s upward
        vertical_launch_quat(),
        np.zeros(3),
    )


def _history_as_arrays(sim):
    """Project Simulator.history into a flat structured array for byte-exact
    comparison."""
    hist = sim.history
    n = len(hist)
    out = {
        "t": np.empty(n),
        "pos_ned": np.empty((n, 3)),
        "vel_ned": np.empty((n, 3)),
        "quat": np.empty((n, 4)),
        "omega_body": np.empty((n, 3)),
        "mass": np.empty(n),
        "fin_deflections": np.empty((n, 4)),
        "altitude": np.empty(n),
    }
    for i, s in enumerate(hist):
        out["t"][i] = s.t
        out["pos_ned"][i] = list(s.pos_ned)
        out["vel_ned"][i] = list(s.vel_ned)
        out["quat"][i] = list(s.quat)
        out["omega_body"][i] = list(s.omega_body)
        out["mass"][i] = s.mass
        out["fin_deflections"][i] = list(s.fin_deflections)
        out["altitude"][i] = s.altitude
    return out


# ---------------------------------------------------------------------------
# 1. Determinism — SR-CTL-TB-001
# ---------------------------------------------------------------------------
def test_runner_history_byte_exact_across_repeated_runs():
    def run_once():
        sim = build_simulator(duration=0.5, history_min_dt=0.05)
        _initialize(sim)
        nav, guidance, autopilot, allocator = _passthrough_chain()
        runner = m13_py.sim.ClosedLoopRunner(
            sim=sim, nav=nav, guidance=guidance,
            autopilot=autopilot, allocator=allocator,
        )
        runner.run()
        return _history_as_arrays(sim)

    a = run_once()
    b = run_once()

    assert set(a.keys()) == set(b.keys())
    for key in a:
        np.testing.assert_array_equal(
            a[key], b[key],
            err_msg=f"runner determinism broken on field '{key}'")


# ---------------------------------------------------------------------------
# 2. Tick budget — SR-CTL-TB-003
# ---------------------------------------------------------------------------
def test_average_tick_budget_under_1ms_on_host():
    sim = build_simulator(dt=0.001, duration=1.0)
    _initialize(sim)
    nav, guidance, autopilot, allocator = _passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )

    sum_us = 0.0
    n = 0
    while n < 200 and runner.step():
        sum_us += runner.last_tick_us
        n += 1
    assert n > 0
    avg_us = sum_us / n
    # Budget for the passthrough chain on x86_64 host. Real autopilots
    # (LQR, MPC) approach the budget; this asserts the runner overhead
    # itself fits comfortably.
    assert avg_us < 1000.0, (
        f"Average tick took {avg_us:.1f} µs; SR-CTL-TB-003 budget is "
        "1000 µs (1 ms). Investigate whether a backend regression "
        "introduced allocations or O(N²) computation per tick."
    )


# ---------------------------------------------------------------------------
# 3. Open-loop cross-runner parity — passthrough = legacy sim.run()
# ---------------------------------------------------------------------------
def test_passthrough_chain_matches_legacy_open_loop_history():
    """ClosedLoopRunner with a passthrough chain must reproduce the
    legacy ``sim.run()`` history bit-exactly (otherwise Track B
    introduces silent drift)."""
    sim_legacy = build_simulator(duration=0.5, history_min_dt=0.05)
    _initialize(sim_legacy)
    sim_legacy.run()
    legacy = _history_as_arrays(sim_legacy)

    sim_runner = build_simulator(duration=0.5, history_min_dt=0.05)
    _initialize(sim_runner)
    nav, guidance, autopilot, allocator = _passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim_runner, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )
    runner.run()
    closed = _history_as_arrays(sim_runner)

    assert legacy["t"].size == closed["t"].size, (
        "Track B closed-loop run produced a different history length "
        "than legacy open-loop — this is a Track B regression.")
    for key in legacy:
        np.testing.assert_array_equal(
            legacy[key], closed[key],
            err_msg=(
                f"Cross-runner parity broken on field '{key}'. "
                f"ClosedLoopRunner with passthrough chain must produce "
                f"bit-exact identical history to legacy sim.run()."))


# ---------------------------------------------------------------------------
# 4. Backend independence — nav swap doesn't move the trajectory
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("nav_id", ["truth", "ekf15", "ukf15"])
def test_nav_swap_keeps_passthrough_trajectory_byte_exact(nav_id):
    """When guidance/control/allocation are passthrough, no information
    flows from nav back to the actuators. Switching nav backends must
    not alter the trajectory."""
    sim_a = build_simulator(duration=0.3, history_min_dt=0.05)
    _initialize(sim_a)
    sim_a.run()
    base = _history_as_arrays(sim_a)

    sim_b = build_simulator(duration=0.3, history_min_dt=0.05)
    _initialize(sim_b)
    from m13_py.server.gnc_factories import (
        build_navigation_backend, build_guidance_backend,
        build_autopilot_backend, build_allocator_backend,
    )
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim_b,
        nav=build_navigation_backend(nav_id),
        guidance=build_guidance_backend("passthrough"),
        autopilot=build_autopilot_backend("passthrough"),
        allocator=build_allocator_backend("ballistic-passthrough"),
    )
    runner.run()
    swapped = _history_as_arrays(sim_b)

    for key in ("t", "pos_ned", "vel_ned", "quat", "omega_body", "mass"):
        np.testing.assert_array_equal(
            base[key], swapped[key],
            err_msg=(
                f"Trajectory '{key}' changed when nav was swapped to "
                f"'{nav_id}' under a passthrough chain. Nav must not "
                f"influence the trajectory unless the autopilot consumes "
                f"its output."))


# ---------------------------------------------------------------------------
# 5. Saturation telemetry plumbing — controller and allocator stay independent
# ---------------------------------------------------------------------------
def test_sat_flag_is_legacy_controller_clipping_mirror():
    """The runner's ``sat_flag`` must mirror the latest control_cmd's
    saturation flag. Passthrough autopilot never saturates."""
    sim = build_simulator(duration=0.1)
    _initialize(sim)
    nav, guidance, autopilot, allocator = _passthrough_chain()
    runner = m13_py.sim.ClosedLoopRunner(
        sim=sim, nav=nav, guidance=guidance,
        autopilot=autopilot, allocator=allocator,
    )
    runner.step()
    runner.step()
    # Passthrough autopilot emits zero moment → saturated never trips.
    assert runner.sat_flag is False
    sample = runner.trace[-1]
    assert sample.control_saturated is False
    # BallisticPassthroughAllocator publishes no allocator verdict.  The wire
    # must preserve that evidence gap instead of aliasing the controller flag.
    assert sample.allocator_saturation_available is False
    assert sample.allocator_saturated is False
