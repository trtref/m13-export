from __future__ import annotations

from types import SimpleNamespace

from m13_py.server.presets import _resolve_start_in_free_flight


def _preset(*, dry: float, propellant: float, thrust: list[float], unpowered=False):
    return SimpleNamespace(
        mass_dry=dry,
        mass_propellant=propellant,
        thrust_profile_n=thrust,
        is_unpowered_glide=unpowered,
    )


def test_powered_high_thrust_glide_retains_boost_phase() -> None:
    agm88_like = _preset(
        dry=240.0,
        propellant=121.0,
        thrust=[0.0, 35_985.0, 35_985.0, 0.0],
    )

    assert not _resolve_start_in_free_flight(agm88_like, requested=True)


def test_low_thrust_air_drop_starts_in_free_flight() -> None:
    low_thrust = _preset(
        dry=90.0,
        propellant=10.0,
        thrust=[1_000.0],
    )

    assert _resolve_start_in_free_flight(low_thrust, requested=True)


def test_unpowered_glider_always_starts_in_free_flight() -> None:
    unpowered = _preset(
        dry=120.0,
        propellant=0.0,
        thrust=[],
        unpowered=True,
    )

    assert _resolve_start_in_free_flight(unpowered, requested=False)
