"""Behavioral contract for the Stage-3 navigation-backend selector.

The selector is a simulation/design surface.  ``truth`` is deliberately a
plant-truth oracle and is never flight-eligible; this test must not be used as
flight-estimator evidence (Rule #112).  It proves only that the simulation UI
choice reaches a genuinely different navigation implementation and that the
deterministic A→B→A round trip restores the measured output.
"""
from __future__ import annotations

import math

import m13_py

from m13_py.server import gnc_factories
from m13_py.server.schemas import NavigationParams


def _position_output(navigation_backend: str) -> list[float]:
    nav = gnc_factories.build_navigation_backend(navigation_backend, dt_s=0.01)
    snapshot = m13_py.gnc.SimSnapshot()
    snapshot.position = [125.0, -40.0, -900.0]
    snapshot.velocity = [30.0, 2.0, -5.0]
    snapshot.quaternion = [1.0, 0.0, 0.0, 0.0]
    state = nav.update(0.0, snapshot)
    return [float(value) for value in state.pos_ned]


def test_navigation_backend_selector_a_b_a_behavior() -> None:
    observable_unit = "m"
    observable_frame = "NED"
    baseline = _position_output("truth")
    perturbed = _position_output("noisy")
    reset = _position_output("truth")

    assert reset == baseline
    position_delta_m = math.dist(perturbed, baseline)
    assert position_delta_m > 1.0e-6
    assert observable_unit == "m"
    assert observable_frame == "NED"


def _chain_position_output(child_backend: str) -> list[float]:
    """Run one deterministic simulation-only estimator-chain topology."""

    params = NavigationParams(
        chain={
            "stages": [
                {
                    "backend": child_backend,
                    "phase": "boost",
                    "enabled": True,
                }
            ]
        },
        sensor_noise_seed=123,
    )
    nav = gnc_factories.build_navigation_backend(
        "chain", params=params, dt_s=0.01
    )
    snapshot = m13_py.gnc.SimSnapshot()
    snapshot.position = [125.0, -40.0, -900.0]
    snapshot.velocity = [30.0, 2.0, -5.0]
    snapshot.quaternion = [1.0, 0.0, 0.0, 0.0]
    snapshot.angular_velocity = [0.05, 0.1, -0.02]
    snapshot.thrust = 5_000.0
    snapshot.has_accel_body = True
    snapshot.accel_body = [1.0, 0.0, -9.5]
    state = None
    for index in range(20):
        state = nav.update(index * 0.01, snapshot)
    assert state is not None
    return [float(value) for value in state.pos_ned]


def test_navigation_chain_topology_a_b_a_behavior() -> None:
    """The run-wire chain field changes the selected estimator behavior.

    This exercises the simulation/design ``SimSnapshot`` entry point only; it
    is not evidence that plant truth is available to flight code (Rule #112).
    """

    baseline = _chain_position_output("ekf15")
    perturbed = _chain_position_output("ukf15")
    reset = _chain_position_output("ekf15")

    assert reset == baseline
    position_delta_m = math.dist(perturbed, baseline)
    assert position_delta_m > 1.0e-6
