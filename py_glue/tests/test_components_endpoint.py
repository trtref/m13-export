"""The canonical HardwareCatalogV2 replaces the parallel components API."""

from fastapi.testclient import TestClient

from m13_py.server.app import create_app


def test_components_api_is_retired_and_catalog_v2_is_live() -> None:
    client = TestClient(create_app())
    assert client.get("/api/components").status_code == 404
    assert client.get("/api/components/categories").status_code == 404
    response = client.get("/api/hardware/catalog")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["schema_version"] == 2
    assert payload["snapshot_sha256"]


def test_catalog_rows_carry_canonical_namespaces() -> None:
    payload = TestClient(create_app()).get("/api/hardware/catalog").json()
    assert all(row["id"].startswith("component/") for row in payload["components"])
    assert all(row["id"].startswith("board/") for row in payload["boards"])
    assert all(row["id"].startswith("endpoint/") for row in payload["endpoints"])
