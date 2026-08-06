"""Parity guard for the mission-owned launcher operational contract."""
from __future__ import annotations

from m13_py.server.launcher_config_authority import (
    mission_owned_launcher_config_error,
)


def test_free_body_needs_no_variant_payload() -> None:
    assert mission_owned_launcher_config_error("free_body", None) is None


def test_non_free_body_requires_mission_owned_mapping() -> None:
    error = mission_owned_launcher_config_error("tube", None)
    assert error is not None
    assert "mission-owned launcher_config" in error
    assert mission_owned_launcher_config_error("tube", {}) is None


def test_rail_requires_finite_ordered_geometry() -> None:
    assert "finite mission-owned" in (
        mission_owned_launcher_config_error("rail", {}) or ""
    )
    assert "must not exceed" in (
        mission_owned_launcher_config_error(
            "rail",
            {"rail_length_m": 4.0, "rail_effective_length_m": 5.0},
        )
        or ""
    )
    assert (
        mission_owned_launcher_config_error(
            "rail",
            {"rail_length_m": 5.0, "rail_effective_length_m": 4.5},
        )
        is None
    )


def test_distributed_support_requires_its_mission_owned_pair() -> None:
    config = {
        "rail_length_m": 5.0,
        "rail_effective_length_m": 4.5,
        "support_transition_length_m": 0.5,
    }
    assert "support_station_from_nose_m" in (
        mission_owned_launcher_config_error("rail", config) or ""
    )
    config.update(
        support_station_from_nose_m=3.0,
        tip_off_time_constant_s=0.0,
    )
    assert mission_owned_launcher_config_error("rail", config) is None
