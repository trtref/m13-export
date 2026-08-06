"""Run-wire contract for server-owned geodetic target projection."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from m13_py.server import elevation, geodesy
from m13_py.server.app import _fallback_ground_shell_hae
from m13_py.server.elevation import msl_to_hae_m
from m13_py.server.schemas import RunRequest


LAUNCH = (15.3694, 44.1910, 2255.0)
TARGET = (16.824166418974475, 41.97831717640871, -1.941835071)


def _request(**updates) -> RunRequest:
    payload = {
        "integration_frame": "ecef",
        "launch_latitude_deg": LAUNCH[0],
        "launch_longitude_deg": LAUNCH[1],
        "launch_altitude_m": LAUNCH[2],
        "launch_heading_deg": None,
        "target_geodetic": {
            "lat_deg": TARGET[0],
            "lon_deg": TARGET[1],
            "altitude_m": TARGET[2],
            "altitude_reference": "msl",
            "is_ground_surface": True,
        },
    }
    payload.update(updates)
    return RunRequest.model_validate(payload)


def test_geodetic_target_is_resolved_by_wgs84_ssot() -> None:
    req = _request()
    launch_hae = msl_to_hae_m(*LAUNCH)
    target_hae = msl_to_hae_m(*TARGET)
    expected = geodesy.geodetic_to_ned(
        TARGET[0], TARGET[1], target_hae, LAUNCH[0], LAUNCH[1], launch_hae
    )

    assert req.launch_altitude_hae_m == pytest.approx(launch_hae, abs=1e-9)
    assert req.target_geodetic is not None
    assert req.target_geodetic.resolved_altitude_hae_m == pytest.approx(
        target_hae, abs=1e-9
    )
    assert req.target_pose is not None
    assert req.target_pose.position_ned == pytest.approx(expected, abs=1e-6)
    # At this ~286 km range the curvature term is kilometres, not the raw MSL
    # height difference a flat browser projection would produce.
    assert req.target_pose.position_ned[2] > 8_000.0
    assert req.launch_heading_deg == pytest.approx(
        math.degrees(math.atan2(expected[1], expected[0])), abs=1e-10
    )


def test_target_geodetic_and_direct_ned_are_mutually_exclusive() -> None:
    with pytest.raises(ValidationError, match="mutually exclusive"):
        _request(
            target_pose={
                "position_ned": [1.0, 2.0, 3.0],
                "velocity_ned": [0.0, 0.0, 0.0],
            }
        )


def test_geodetic_target_requires_complete_launch_origin() -> None:
    with pytest.raises(ValidationError, match="requires both"):
        _request(launch_longitude_deg=None)


def test_moving_ground_target_is_rejected_in_ecef_until_terrain_following() -> None:
    with pytest.raises(ValidationError, match="terrain-following"):
        _request(
            target_geodetic={
                "lat_deg": TARGET[0],
                "lon_deg": TARGET[1],
                "altitude_m": TARGET[2],
                "altitude_reference": "msl",
                "is_ground_surface": True,
                "moving": True,
                "velocity_ned": [10.0, 0.0, 0.0],
            }
        )


def test_missing_geoid_becomes_structured_validation_error(monkeypatch) -> None:
    def _missing(*_args, **_kwargs):
        raise elevation.GeoidModelUnavailableError("test geoid missing")

    monkeypatch.setattr(elevation, "msl_to_hae_m", _missing)
    with pytest.raises(ValidationError, match="vertical datum conversion is unavailable"):
        _request()


def test_ecef_fallback_shell_uses_launch_ground_not_ellipsoid_zero() -> None:
    req = RunRequest.model_validate(
        {
            "integration_frame": "ecef",
            "launch_latitude_deg": LAUNCH[0],
            "launch_longitude_deg": LAUNCH[1],
            "launch_altitude_m": LAUNCH[2],
        }
    )
    assert req.launch_altitude_hae_m is not None
    assert _fallback_ground_shell_hae(req) == pytest.approx(
        req.launch_altitude_hae_m
    )
    assert _fallback_ground_shell_hae(req) != 0.0


def test_ecef_fallback_shell_allows_a_lower_geodetic_target() -> None:
    req = _request()
    assert req.target_geodetic is not None
    assert req.target_geodetic.resolved_altitude_hae_m is not None
    assert _fallback_ground_shell_hae(req) == pytest.approx(
        req.target_geodetic.resolved_altitude_hae_m
    )


def test_ecef_fallback_shell_allows_lower_gnc_design_terminal_shell() -> None:
    terminal_shell_hae_m = 330.0
    req = RunRequest.model_validate(
        {
            "integration_frame": "ecef",
            "launch_latitude_deg": LAUNCH[0],
            "launch_longitude_deg": LAUNCH[1],
            "launch_altitude_m": LAUNCH[2],
            "run_purpose": "gnc_design",
            "design_case": {
                "case_id": "reference:m397-alt1900-490km",
                "label": "M397 reference-authoring regression",
                "terminal_altitude_shell_hae_m": terminal_shell_hae_m,
                "terminal_altitude_shell_min_time_s": 100.0,
            },
        }
    )

    assert req.target_geodetic is None
    assert req.launch_altitude_hae_m is not None
    assert req.launch_altitude_hae_m > terminal_shell_hae_m
    assert _fallback_ground_shell_hae(req) == pytest.approx(
        terminal_shell_hae_m
    )
