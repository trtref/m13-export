"""Authentication and hard-cutover checks for canonical Stage-6 APIs."""

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def test_configuration_service_requires_bearer_identity(client: TestClient) -> None:
    response = client.get("/api/hardware-configurations")
    assert response.status_code == 401


def test_catalog_remains_the_public_canonical_read_surface(client: TestClient) -> None:
    response = client.get("/api/hardware/catalog")
    assert response.status_code == 200, response.text
    assert response.json()["schema_version"] == 2


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/hardware/inventory/probe"),
        ("post", "/api/hardware/wiring/probe"),
        ("post", "/api/hardware/calibrate"),
        ("post", "/api/hardware/actuator/sweep"),
        ("get", "/api/hardware/power"),
        ("post", "/api/hardware/power/analyze"),
        ("get", "/api/hardware/comms"),
        ("get", "/api/components"),
        ("get", "/api/hw/catalog"),
    ],
)
def test_retired_api_has_no_auth_or_runtime_surface(
    client: TestClient,
    method: str,
    path: str,
) -> None:
    response = client.request(method, path, json={})
    assert response.status_code == 404
