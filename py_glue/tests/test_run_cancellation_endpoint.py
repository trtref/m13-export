"""HTTP-to-native cooperative cancellation contract tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from m13_py.server.app import create_app


def test_cancel_before_dispatch_stops_run_before_first_tick() -> None:
    operation_id = "run-cancel-before-dispatch"
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        cancellation = client.post(f"/api/runs/{operation_id}/cancel")
        assert cancellation.status_code == 200
        assert cancellation.json()["was_active"] is False

        response = client.post(
            "/api/runs",
            json={
                "preset": "single_stage_tactical",
                "duration": 30.0,
                "integration_frame": "flat_ned",
            },
            headers={
                "X-Jihad-Run-Id": operation_id,
                "X-Jihad-Run-Group": "gnc-live-lab-test",
                "X-Jihad-Response-Profile": "trajectory",
            },
        )

    assert response.status_code == 499, response.text
    assert response.json()["detail"]["operation_id"] == operation_id


def test_run_transport_headers_fail_loudly_when_invalid() -> None:
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        missing_id = client.post(
            "/api/runs",
            json={"preset": "single_stage_tactical", "integration_frame": "flat_ned"},
            headers={"X-Jihad-Run-Group": "gnc-live-lab-test"},
        )
        invalid_profile = client.post(
            "/api/runs",
            json={"preset": "single_stage_tactical", "integration_frame": "flat_ned"},
            headers={
                "X-Jihad-Run-Id": "run-invalid-profile",
                "X-Jihad-Response-Profile": "summary-only",
            },
        )

    assert missing_id.status_code == 422
    assert invalid_profile.status_code == 422


def test_profiled_run_omits_duplicate_legacy_trajectory() -> None:
    """Live-Lab profiles carry one authoritative sample list, not two copies."""
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        response = client.post(
            "/api/runs",
            json={
                "preset": "single_stage_tactical",
                "dt": 0.01,
                "duration": 0.02,
                "history_min_dt": 0.01,
                "integration_frame": "flat_ned",
                "stop_on_ground_impact": False,
            },
            headers={
                "X-Jihad-Run-Id": "run-profile-no-duplicate-trajectory",
                "X-Jihad-Run-Group": "gnc-live-lab-test",
                "X-Jihad-Response-Profile": "full",
            },
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["history"]
    assert body["trajectory"] is None
