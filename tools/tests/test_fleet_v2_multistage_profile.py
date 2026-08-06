from __future__ import annotations

import math

from tools.generate_fleet_v2_golden import G0, _build_sequential_solid_thrust_profile


def test_sequential_solid_profile_preserves_motor_order_without_catalog_timing() -> None:
    raw = {
        "stages": [
            {
                "propellant": "solid",
                "mass": {"mass_propellant_kg": 100.0},
                "solid": {"burn_time_s": 10.0, "isp_vacuum_s": 200.0},
            },
            {
                "propellant": "solid",
                "mass": {"mass_propellant_kg": 50.0},
                "solid": {"burn_time_s": 5.0, "isp_vacuum_s": 250.0},
            },
            {
                "propellant": "coast",
                "mass": {"mass_propellant_kg": 0.0},
            },
        ]
    }

    result = _build_sequential_solid_thrust_profile(raw)

    assert result is not None
    times, thrusts, peak_thrust, burnout_s = result
    assert all(right > left for left, right in zip(times, times[1:]))
    assert math.isclose(thrusts[0], 100.0 / 10.0 * 200.0 * G0)
    assert math.isclose(peak_thrust, 50.0 / 5.0 * 250.0 * G0)
    assert math.isclose(burnout_s, 15.001)
