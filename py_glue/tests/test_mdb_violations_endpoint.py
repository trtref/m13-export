"""Endpoint contract tests for `/api/mdb/violations` + `/stats`.

@req SR-MDB-014
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import app
from m13_py.server.telemetry_validator import get_validator


@pytest.fixture()
def client() -> TestClient:
    """Fresh validator state per test (the singleton is process-wide,
    so we explicitly reset between cases)."""
    v = get_validator()
    v.reset()
    v.set_audit_enabled(False)  # tests do not write the audit chain
    return TestClient(app)


# ---------------------------------------------------------------------------
# /api/mdb/violations
# ---------------------------------------------------------------------------

def test_empty_buffer_returns_empty_list(client: TestClient) -> None:
    r = client.get("/api/mdb/violations")
    assert r.status_code == 200
    body = r.json()
    assert body["violations"] == []
    assert body["total_in_buffer"] == 0


def test_violations_returned_newest_first(client: TestClient) -> None:
    v = get_validator()
    v.check_sample("altitude", 1.0e10, stream="ws_a")
    v.check_sample("mach", 999.0, stream="ws_b")
    r = client.get("/api/mdb/violations")
    body = r.json()
    assert len(body["violations"]) == 2
    # Newest first
    assert body["violations"][0]["param"] == "mach_number"
    assert body["violations"][0]["stream"] == "ws_b"
    assert body["violations"][1]["param"] == "altitude_msl_m"


def test_limit_query_param(client: TestClient) -> None:
    v = get_validator()
    for _ in range(20):
        v.check_sample("altitude", 1.0e10)
    r = client.get("/api/mdb/violations?limit=5")
    body = r.json()
    assert len(body["violations"]) == 5


def test_limit_out_of_bounds_rejected(client: TestClient) -> None:
    """FastAPI Query(ge=1, le=1024) gives a 422."""
    r = client.get("/api/mdb/violations?limit=99999")
    assert r.status_code == 422


def test_violation_payload_shape(client: TestClient) -> None:
    v = get_validator()
    v.check_sample("altitude", 1.0e10, stream="ws_telemetry")
    r = client.get("/api/mdb/violations")
    item = r.json()["violations"][0]
    assert set(item.keys()) == {
        "ts_ns", "param", "source_field", "value", "reason", "stream",
    }
    assert item["source_field"] == "altitude"
    assert item["param"] == "altitude_msl_m"
    assert item["value"] == 1.0e10
    assert "outside range" in item["reason"]


# ---------------------------------------------------------------------------
# /api/mdb/violations/stats
# ---------------------------------------------------------------------------

def test_stats_empty_starting_state(client: TestClient) -> None:
    r = client.get("/api/mdb/violations/stats")
    assert r.status_code == 200
    body = r.json()
    assert body["samples_checked"] == 0
    assert body["violations_total"] == 0
    assert body["violations_per_stream"] == {}
    assert body["violations_per_param"] == {}
    assert body["violations_by_reason"] == {}


def test_stats_aggregates_correctly(client: TestClient) -> None:
    v = get_validator()
    v.check_sample("altitude", 1500.0)               # pass
    v.check_sample("altitude", 1.0e10, stream="A")   # out_of_range
    v.check_sample("altitude", "bad", stream="A")    # type_mismatch
    v.check_sample("mach", float("nan"), stream="B") # non_finite
    r = client.get("/api/mdb/violations/stats")
    body = r.json()
    assert body["samples_checked"] == 4
    assert body["violations_total"] == 3
    assert body["violations_per_stream"] == {"A": 2, "B": 1}
    assert body["violations_per_param"] == {
        "altitude_msl_m": 2, "mach_number": 1,
    }
    assert body["violations_by_reason"]["out_of_range"] == 1
    assert body["violations_by_reason"]["type_mismatch"] == 1
    assert body["violations_by_reason"]["non_finite"] == 1


def test_stats_payload_shape(client: TestClient) -> None:
    """All stat keys must always be present (even when empty)."""
    r = client.get("/api/mdb/violations/stats")
    body = r.json()
    for key in (
        "samples_checked", "samples_skipped_no_mapping",
        "violations_total", "violations_per_stream",
        "violations_per_param", "violations_by_reason",
    ):
        assert key in body, f"missing key {key!r}"
