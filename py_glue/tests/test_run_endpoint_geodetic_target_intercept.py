"""Geodetic target -> WGS84 NED -> runner termination -> response contract."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import _runner_intercept_radius_m, create_app
from m13_py.server.schemas import RunRequest


@pytest.fixture(name="client")
def _client() -> TestClient:
    return TestClient(create_app())


def _payload(**updates):
    payload = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 2.0,
        "history_min_dt": 0.01,
        "integration_frame": "ecef",
        "launch_latitude_deg": 15.3694,
        "launch_longitude_deg": 44.1910,
        "launch_altitude_m": 2255.0,
        "launch_pitch_deg": 90.0,
        "navigation_backend": "truth",
        "target_geodetic": {
            "lat_deg": 15.3694,
            "lon_deg": 44.1910,
            # Ten metres above the launch point: this must be reached in
            # flight, not accepted trivially at t=0.
            "altitude_m": 2265.0,
            "altitude_reference": "msl",
            "is_ground_surface": False,
        },
        "target_radius_m": 1.0,
        "success_radius_m": 0.5,
    }
    payload.update(updates)
    return payload


def test_ground_target_footprint_does_not_stop_above_terrain() -> None:
    payload = _payload(target_radius_m=25.0)
    payload["target_geodetic"] = {
        **payload["target_geodetic"],
        "is_ground_surface": True,
    }
    assert _runner_intercept_radius_m(RunRequest(**payload)) is None


def test_air_target_keeps_three_dimensional_intercept_sphere() -> None:
    assert _runner_intercept_radius_m(RunRequest(**_payload())) == 1.0


def test_geodetic_target_entry_survives_the_full_run_boundary(client: TestClient) -> None:
    response = client.post("/api/runs", json=_payload())
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["impact_event"]["kind"] == "target_intercept"
    assert body["run_snapshot"]["ground_surface_kind"] == "route_dem_wgs84_hae"
    assert body["impact_event"]["ground_surface_kind"] == "route_dem_wgs84_hae"
    assert body["miss"]["metric_kind"] == "target_entry"
    assert body["miss"]["target_reached"] is True
    assert body["miss"]["range_at_target_reach_m"] <= 1.0
    launch_hae = body["launch_geodetic_at_run"]["altitude_hae_m"]
    target_hae = body["target_geodetic_at_run"]["resolved_altitude_hae_m"]
    impact_hae = body["impact_event"]["geodetic_altitude_hae_m"]
    assert launch_hae != 0.0
    assert target_hae - launch_hae == pytest.approx(10.0, abs=1.0e-6)
    # First entry into a 1 m vertical target sphere occurs 1 m below centre.
    assert impact_hae == pytest.approx(target_hae - 1.0, abs=1.0e-5)

    first, terminal = body["history"][0], body["history"][-1]
    assert first["ground_surface_kind"] == "route_dem_wgs84_hae"
    assert terminal["ground_surface_kind"] == "route_dem_wgs84_hae"
    assert first["altitude_msl_m"] == pytest.approx(2255.0, abs=0.1)
    assert terminal["altitude_msl_m"] == pytest.approx(2264.0, abs=1.0e-5)
    assert terminal["terminal_interpolated"] is True
    assert 0.0 < terminal["terminal_interpolation_fraction"] < 1.0


def test_success_radius_is_acceptance_only_not_a_termination_surface(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/runs",
        json=_payload(target_radius_m=None, success_radius_m=1000.0),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["impact_event"]["kind"] != "target_intercept"
    assert body["miss"]["target_reached"] is False
