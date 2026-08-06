"""Tier 1.9 — Traceability endpoint contract tests.

Locks the shape of `/api/compliance/traceability` + `/summary` so
the Vue dashboard can render without spelunking the populator code.

@req SR-TRACEABILITY-001
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("yaml")

from fastapi.testclient import TestClient
from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# ──────────────── Full payload ────────────────

def test_traceability_full_payload_schema(client):
    r = client.get("/api/compliance/traceability")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schema_version"] == "jihad.traceability-matrix.v1"
    assert "summary" in body
    assert "rows" in body
    assert isinstance(body["rows"], list)
    assert len(body["rows"]) > 100


def test_full_row_has_required_fields(client):
    r = client.get("/api/compliance/traceability")
    rows = r.json()["rows"]
    sample = rows[0]
    for k in (
        "id", "dal", "category", "phase", "verification",
        "status", "severity_score",
        "test_file_declared", "test_file_actual",
        "component_declared", "component_actual",
    ):
        assert k in sample, f"missing {k} in row"


# ──────────────── Summary endpoint ────────────────

def test_summary_schema(client):
    r = client.get("/api/compliance/traceability/summary")
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["schema_version"] == "jihad.traceability-matrix.v1"
    for k in (
        "total_srs", "traced_pct", "status_totals",
        "dal_status_grid", "top_gaps", "orphan_refs", "freshness",
    ):
        assert k in s, f"missing {k}"


def test_summary_dal_grid_complete(client):
    s = client.get("/api/compliance/traceability/summary").json()
    grid = s["dal_status_grid"]
    for d in ("A", "B", "C", "D"):
        assert d in grid
        for st in ("traced", "test_missing", "component_missing", "orphan"):
            assert st in grid[d]
            assert isinstance(grid[d][st], int)


def test_summary_top_gaps_sorted_desc(client):
    s = client.get("/api/compliance/traceability/summary").json()
    sevs = [g["severity"] for g in s["top_gaps"]]
    assert sevs == sorted(sevs, reverse=True)


def test_summary_dal_a_session_srs_traced(client):
    """The 4 DAL-A SRs we closed should NOT appear in top_gaps."""
    s = client.get("/api/compliance/traceability/summary").json()
    gap_ids = {g["id"] for g in s["top_gaps"]}
    for closed in (
        "SR-STACK-GUARD-001",
        "SR-HW-IMU-VOTE-001",
        "SR-PWR-BROWNOUT-001",
    ):
        assert closed not in gap_ids, (
            f"{closed} should be traced but appears in top_gaps"
        )


def test_traced_pct_in_range(client):
    s = client.get("/api/compliance/traceability/summary").json()
    assert 0.0 <= s["traced_pct"] <= 100.0
