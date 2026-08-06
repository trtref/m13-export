# SPDX-License-Identifier: Apache-2.0
"""Cross-language contract for exact piecewise-linear mass depletion."""

from __future__ import annotations

import pytest

from m13_py import mass_properties as mass
from m13_py import propulsion as prop


def test_runtime_and_design_surfaces_integrate_inside_segment_exactly() -> None:
    curve = mass.MassThrustCurve(
        [0.0, 1.0, 2.0],
        [0.0, 2.0, 0.0],
        None,
        None,
    )
    motor = prop.PropulsionModel(
        time_data=[0.0, 1.0, 2.0],
        thrust_data=[0.0, 2.0, 0.0],
        propellant_mass=4.0,
    )

    # Integral[0,.5] = 0.25 of a 2.0 N.s total: 12.5% consumed.
    assert curve.get_propellant_fraction_consumed(0.5) == pytest.approx(
        0.125, rel=1e-12
    )
    assert motor.propellant_mass_remaining(0.5) == pytest.approx(
        3.5, rel=1e-12
    )


def test_explicit_mdot_is_authoritative_on_both_surfaces() -> None:
    mdot = [0.0, 2.0, 0.0]
    curve = mass.MassThrustCurve(
        [0.0, 1.0, 2.0], [1.0, 1.0, 0.0], mdot, 4.0
    )
    motor = prop.PropulsionModel(
        time_data=[0.0, 1.0, 2.0],
        thrust_data=[1.0, 1.0, 0.0],
        mass_flow_data=mdot,
        propellant_mass=4.0,
    )

    assert curve.get_propellant_fraction_consumed(1.5) == pytest.approx(
        0.4375, rel=1e-12
    )
    assert motor.propellant_mass_remaining(1.5) == pytest.approx(
        2.25, rel=1e-12
    )


def test_non_finite_mass_query_fails_loudly() -> None:
    motor = prop.PropulsionModel(
        time_data=[0.0, 1.0],
        thrust_data=[1.0, 0.0],
        propellant_mass=1.0,
    )
    with pytest.raises((ValueError, RuntimeError)):
        motor.propellant_mass_remaining(float("nan"))
