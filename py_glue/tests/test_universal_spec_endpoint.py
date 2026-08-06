#!/usr/bin/env python3
"""J-R3.1.4 — Tests for the UniversalSpec v2 schema + validate endpoints.

Routes covered:

* ``GET  /api/schema/v2``        — JSON Schema accessor (cached)
* ``POST /api/rockets/validate`` — body → schema_loader → structured response

Two layers of coverage:

1. **Happy path** — minimal valid v2 dict round-trips and gets back the
   post-derived spec (``ref_area_m2`` filled in, root mass rolled up).
2. **Reject paths** — one test per ``schema_loader.SchemaError`` subclass
   so the UI's branching logic stays under regression watch.

@req SR-SCHEMA-001 @req SR-SCHEMA-002 @req SR-SCHEMA-003 @req SR-SCHEMA-004
@req SR-SCHEMA-005 @req SR-SCHEMA-006 @req SR-SCHEMA-007
"""
from __future__ import annotations

import math
import sys
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _minimal_valid_v2() -> dict:
    """Smallest valid UniversalSpec v2 body."""
    return {
        "schema_version": {"major": 2, "minor": 0},
        "meta": {
            "id": "endpoint_test",
            "display_name": "Endpoint Test",
            "family": "test",
        },
        "geometry": {"length_m": 5.0, "diameter_m": 0.2},
        "stages": [
            {
                "stage_id": "main",
                "propellant": "solid",
                "mass": {
                    "mass_dry_kg": 50.0,
                    "mass_propellant_kg": 30.0,
                },
                "solid": {
                    "thrust_curve_csv": "thrust_curve.csv",
                    "burn_time_s": 5.0,
                    "isp_vacuum_s": 240.0,
                },
            }
        ],
    }


# ---------------------------------------------------------------------------
# GET /api/schema/v2
# ---------------------------------------------------------------------------

class TestGetSchema:
    def test_returns_schema_document(self, client: TestClient) -> None:
        r = client.get("/api/schema/v2")
        assert r.status_code == 200
        body = r.json()
        # Sanity: must be the v2 schema (id matches and required keys exist).
        assert body["$id"].endswith("universal_spec_v2.json")
        assert body["$schema"].startswith("https://json-schema.org/")
        assert "schema_version" in body["properties"]
        assert "stages" in body["properties"]

    def test_response_advertises_cache_control(self, client: TestClient) -> None:
        r = client.get("/api/schema/v2")
        assert r.status_code == 200
        cc = r.headers.get("cache-control", "")
        # Long-cache hint so the client doesn't re-fetch on every page load.
        assert "max-age=3600" in cc

    def test_schema_is_idempotent(self, client: TestClient) -> None:
        # Two consecutive GETs should return byte-identical JSON.
        first = client.get("/api/schema/v2").json()
        second = client.get("/api/schema/v2").json()
        assert first == second


# ---------------------------------------------------------------------------
# POST /api/rockets/validate — happy path
# ---------------------------------------------------------------------------

class TestValidateHappyPath:
    def test_minimal_valid_body_round_trips(self, client: TestClient) -> None:
        r = client.post("/api/rockets/validate", json=_minimal_valid_v2())
        assert r.status_code == 200
        body = r.json()
        assert body["valid"] is True
        assert body["error_count"] == 0
        assert body["errors"] == []
        assert body["spec"] is not None

    def test_response_includes_derived_fields(self, client: TestClient) -> None:
        r = client.post("/api/rockets/validate", json=_minimal_valid_v2())
        spec = r.json()["spec"]
        # ref_area auto-fill (π·(D/2)² = π·0.01)
        assert spec["geometry"]["ref_area_m2"] == pytest.approx(
            math.pi * (0.2 / 2) ** 2
        )
        # root mass rolled up from stages
        assert spec["mass"]["mass_dry_kg"] == pytest.approx(50.0)
        assert spec["mass"]["mass_propellant_kg"] == pytest.approx(30.0)


# ---------------------------------------------------------------------------
# POST /api/rockets/validate — reject paths (one per SchemaError subclass)
# ---------------------------------------------------------------------------

class TestValidateRejects:
    def _post(self, client: TestClient, body: dict) -> dict:
        r = client.post("/api/rockets/validate", json=body)
        assert r.status_code == 200, (
            f"unexpected status {r.status_code}: {r.text}"
        )
        return r.json()

    def test_schema_version_major_mismatch(self, client: TestClient) -> None:
        # SR-SCHEMA-001
        body = _minimal_valid_v2()
        body["schema_version"]["major"] = 1
        out = self._post(client, body)
        assert out["valid"] is False
        assert out["error_count"] == 1
        err = out["errors"][0]
        assert err["error_class"] == "SchemaVersionError"
        assert "schema_version" in err["path"]

    def test_missing_meta_id(self, client: TestClient) -> None:
        # SR-SCHEMA-002 — JSON Schema layer
        body = _minimal_valid_v2()
        del body["meta"]["id"]
        out = self._post(client, body)
        assert out["valid"] is False
        assert out["errors"][0]["error_class"] == "JsonSchemaError"

    def test_duplicate_stage_id(self, client: TestClient) -> None:
        # SR-SCHEMA-003 — semantic layer
        body = _minimal_valid_v2()
        body["stages"].append(deepcopy(body["stages"][0]))  # same stage_id 'main'
        out = self._post(client, body)
        assert out["valid"] is False
        # Either the JSON Schema layer (single-stage rule) or the semantic
        # layer can catch this depending on rule order.
        assert out["errors"][0]["error_class"] in (
            "StageError", "JsonSchemaError",
        )

    def test_propulsion_discriminator_mismatch(self, client: TestClient) -> None:
        # SR-SCHEMA-004
        body = _minimal_valid_v2()
        body["stages"][0]["liquid"] = {
            "chamber_pressure_bar": 25.0,
            "of_ratio": 2.5,
            "thrust_nominal_n": 1500.0,
            "isp_vacuum_s": 280.0,
        }
        # Now `propellant=solid` but both `solid` and `liquid` populated.
        out = self._post(client, body)
        assert out["valid"] is False
        assert out["errors"][0]["error_class"] == "PropulsionDiscriminatorError"
        assert "exactly-one" in out["errors"][0]["message"]

    def test_air_launch_missing_companions(self, client: TestClient) -> None:
        # SR-SCHEMA-005
        body = _minimal_valid_v2()
        body["launch"] = {"mode": "air"}  # missing altitude_m + carrier_speed_mps
        out = self._post(client, body)
        assert out["valid"] is False
        assert out["errors"][0]["error_class"] in (
            "LaunchModeError", "JsonSchemaError",
        )

    def test_rcs_zero_direction(self, client: TestClient) -> None:
        # SR-SCHEMA-007
        body = _minimal_valid_v2()
        body["rcs"] = {
            "thrusters": [
                {
                    "id": "t1",
                    "position_body_m": [1.0, 0.0, 0.0],
                    "direction_body": [0.0, 0.0, 0.0],
                    "thrust_n": 5.0,
                    "min_pulse_width_s": 0.01,
                }
            ],
            "tank": {
                "gas": "N2",
                "pressure_initial_bar": 200.0,
                "volume_liters": 2.0,
                "temperature_initial_k": 293.15,
                "tank_model": "isothermal",
            },
        }
        out = self._post(client, body)
        assert out["valid"] is False
        assert out["errors"][0]["error_class"] == "RcsError"
        assert "zero-magnitude" in out["errors"][0]["message"]


# ---------------------------------------------------------------------------
# POST /api/rockets/validate — bad-request handling
# ---------------------------------------------------------------------------

class TestValidateBadRequests:
    def test_non_json_body_returns_400(self, client: TestClient) -> None:
        r = client.post(
            "/api/rockets/validate",
            content=b"not-json",
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 400
        assert "valid JSON" in r.json()["detail"]

    def test_array_body_returns_structured_error(self, client: TestClient) -> None:
        # JSON list (not an object) → structured error, not 5xx.
        r = client.post("/api/rockets/validate", json=[1, 2, 3])
        assert r.status_code == 200
        body = r.json()
        assert body["valid"] is False
        assert body["errors"][0]["error_class"] == "SchemaError"
        assert "must be a JSON object" in body["errors"][0]["message"]

    def test_empty_object_returns_structured_error(
        self, client: TestClient
    ) -> None:
        # Empty body — schema_version missing → SchemaVersionError.
        r = client.post("/api/rockets/validate", json={})
        assert r.status_code == 200
        body = r.json()
        assert body["valid"] is False
        assert body["error_count"] == 1
        assert body["errors"][0]["error_class"] == "SchemaVersionError"


# ---------------------------------------------------------------------------
# Health smoke (regression guard)
# ---------------------------------------------------------------------------

def test_health_still_works_with_new_routers(client: TestClient) -> None:
    # Make sure registering the two new routers doesn't break the
    # existing /api/health endpoint.
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
