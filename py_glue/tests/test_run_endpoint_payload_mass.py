"""The obsolete payload-mass input must not be accepted by the run API.

Dry mass is the sole runtime mass authority and already includes payload.
Keeping a second accepted input that has no effect creates a false operator
contract, so schema validation must reject it instead of silently ignoring it.

@req SR-DSN-PAYLOAD-WIRE-001 Rules #13, #15, #111
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _base_payload(**overrides: object) -> dict:
    base = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 30.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    return base


def test_run_without_obsolete_payload_field_is_accepted(client: TestClient) -> None:
    response = client.post("/api/runs", json=_base_payload())
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("obsolete_value", [None, 0.0, 7.5, -10.0, 200_000.0])
def test_obsolete_payload_field_is_rejected_fail_loud(
    client: TestClient,
    obsolete_value: object,
) -> None:
    response = client.post(
        "/api/runs",
        json=_base_payload(payload_mass_kg=obsolete_value),
    )

    assert response.status_code == 422, response.text
    errors = response.json()["detail"]
    assert any(
        error["type"] == "extra_forbidden"
        and error["loc"][-1] == "payload_mass_kg"
        for error in errors
    ), errors
