# SPDX-License-Identifier: Apache-2.0
"""Rule #113 wire tests for effective catalog nozzle semantics."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _flush_catalog_cache() -> None:
    rockets_mod._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def test_raj_nozzle_semantics_reach_api_with_catalog_provenance(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/rockets/rocket_canard_warhead_raj/propulsion-status",
        params={"stage_index": 0},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "rocket_id",
        "stage_id",
        "stage_index",
        "nozzle_exit_pressure_pa",
        "nozzle_exit_pressure_source",
        "nozzle_exit_station_from_nose_m",
        "nozzle_exit_station_source",
    }
    assert (body["stage_id"], body["stage_index"]) == ("booster", 0)
    assert body["nozzle_exit_pressure_pa"] == pytest.approx(74_700.0)
    assert body["nozzle_exit_pressure_source"] == "catalog"
    assert body["nozzle_exit_station_from_nose_m"] == pytest.approx(4.188)
    assert body["nozzle_exit_station_source"] == "catalog"


def test_omitted_nozzle_semantics_disclose_effective_defaults(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/rockets/aim9_lite/propulsion-status",
        params={"stage_index": 0},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["nozzle_exit_pressure_pa"] == pytest.approx(101_325.0)
    assert body["nozzle_exit_pressure_source"] == "default"
    assert body["nozzle_exit_station_from_nose_m"] == pytest.approx(3.028)
    assert body["nozzle_exit_station_source"] == "default"


def test_inline_multistage_identity_is_resolved_per_stage(
    client: TestClient,
) -> None:
    response = client.get(
        "/api/rockets/sm6_lite/propulsion-status",
        params={"stage_index": 1},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stage_index"] == 1
    assert isinstance(body["stage_id"], str) and body["stage_id"]


def test_unknown_rocket_and_invalid_stage_fail_loud(
    client: TestClient,
) -> None:
    unknown = client.get("/api/rockets/__missing__/propulsion-status")
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["reason"] == "unknown_rocket"

    invalid = client.get(
        "/api/rockets/rocket_canard_warhead_raj/propulsion-status",
        params={"stage_index": 99},
    )
    assert invalid.status_code == 404
    assert invalid.json()["detail"]["reason"] == "invalid_stage_index"

