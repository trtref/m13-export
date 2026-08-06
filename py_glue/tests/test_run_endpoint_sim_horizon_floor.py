"""Run-duration authority contract.

Catalog horizons are recommendations used to seed an unconfirmed UI.  A
positive duration explicitly submitted by the operator is never raised to 30
seconds or to the catalog horizon.  Non-positive values remain fail-loud at
the request-schema boundary.

@req Rule #13 Rule #15 Rule #20 Rule #36 Rule #99 Rule #100
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import catalog_scenarios
from m13_py.server._run_request_resolution import resolve_run_request
from m13_py.server.app import create_app
from m13_py.server.schemas import RunRequest


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


class TestCatalogHorizonRecommendation:
    def test_known_catalog_rocket_still_exposes_recommended_horizon(self) -> None:
        assert catalog_scenarios.authored_end_time_s("Qabthah1") == pytest.approx(55.0)

    def test_unknown_preset_has_no_recommendation(self) -> None:
        assert catalog_scenarios.authored_end_time_s("does_not_exist_xyz") is None

    def test_recommended_mission_fallback_remains_available_for_ui_seeding(self) -> None:
        assert catalog_scenarios.authored_end_time_s(
            "rocket_canard_warhead_raj"
        ) == pytest.approx(500.0)


class TestOperatorDurationAuthority:
    @pytest.mark.parametrize("duration_s", [0.25, 8.0, 30.0, 55.0])
    def test_resolver_preserves_every_positive_explicit_duration(
        self,
        duration_s: float,
    ) -> None:
        submitted = RunRequest(
            preset="Qabthah1",
            duration=duration_s,
            integration_frame="flat_ned",
        )

        resolved = resolve_run_request(submitted)

        assert resolved.request.duration == pytest.approx(duration_s)

    def test_short_endpoint_run_echoes_and_stops_at_requested_duration(
        self,
        client: TestClient,
    ) -> None:
        response = client.post(
            "/api/runs",
            json={
                # Raj remains propulsive beyond 8 s, so this endpoint proof is
                # independent of Qabthah1's separate burnout-mass defect.
                "preset": "rocket_canard_warhead_raj",
                "dt": 0.01,
                "duration": 8.0,
                "integration_frame": "flat_ned",
                "stop_on_ground_impact": True,
            },
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["duration"] == pytest.approx(8.0)
        assert float(body["final_time"]) <= 8.01

    def test_non_positive_duration_is_rejected_instead_of_rewritten(
        self,
        client: TestClient,
    ) -> None:
        response = client.post(
            "/api/runs",
            json={
                "preset": "Qabthah1",
                "duration": 0.0,
                "integration_frame": "flat_ned",
            },
        )

        assert response.status_code == 422
        assert "duration" in response.text
