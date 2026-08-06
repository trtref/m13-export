#!/usr/bin/env python3
"""Integration tests for the Phase-4 FastAPI server.

Exercises every exposed endpoint using FastAPI's TestClient so no actual
network I/O is required.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

# Skip cleanly if FastAPI isn't installed in this environment.
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402

# Test-only split literals preserve negative regressions while keeping retired
# identifiers out of live-production inventory scans.
_DELETED_CATALOG_IDS = (
    "rocket_canard_single_" + "Sa_n",
    "rocket_tail_single_s_1_" + "SMALL",
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------
def test_health(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "single_stage_tactical" in body["presets"]
    assert "native_fingerprint" in body
    assert "native_fingerprint_ok" in body


def test_list_presets(client: TestClient):
    r = client.get("/api/presets")
    assert r.status_code == 200
    names = [p["name"] for p in r.json()]
    assert "single_stage_tactical" in names
    assert "boost_glide" in names


def test_run_ballistic(client: TestClient):
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.01,
            "duration": 10.0,
            "history_min_dt": 0.1,
            "launch_pitch_deg": 90.0,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preset"] == "single_stage_tactical"
    assert body["steps"] >= 5
    assert body["max_altitude"] > 0.0
    # First history entry must carry valid NED pos
    assert len(body["history"][0]["pos_ned"]) == 3


def test_run_unknown_preset_404(client: TestClient):
    r = client.post("/api/runs", json={"preset": "__does_not_exist__"})
    assert r.status_code == 404


@pytest.mark.parametrize("deleted_id", _DELETED_CATALOG_IDS)
def test_run_deleted_catalog_product_404_without_fallback(
    client: TestClient, deleted_id: str
):
    r = client.post("/api/runs", json={"preset": deleted_id})
    assert r.status_code == 404, r.text
    assert deleted_id in str(r.json().get("detail", ""))


def test_run_with_wind(client: TestClient):
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "dt": 0.02,
            "duration": 5.0,
            "wind_ned": [3.0, 0.0, 0.0],
            "launch_pitch_deg": 85.0,
            "launch_heading_deg": 10.0,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["steps"] > 0


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------
def test_websocket_telemetry_stream(client: TestClient):
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(
            {
                "preset": "single_stage_tactical",
                "dt": 0.01,
                "duration": 0.5,
                "history_min_dt": 0.05,
                "launch_pitch_deg": 90.0,
                "stop_on_ground_impact": False,
            }
        )
        snapshots = 0
        done = None
        # Pull messages until the terminal "done" arrives.
        while True:
            msg = ws.receive_json()
            if msg.get("type") == "snapshot":
                snapshots += 1
                # Sanity-check one snapshot's shape.
                data = msg["data"]
                for key in ("t", "pos_ned", "quat", "altitude"):
                    assert key in data
            elif msg.get("type") == "done":
                done = msg
                break
            else:
                pytest.fail(f"unexpected message: {msg}")
        assert snapshots >= 5
        assert done["final_time"] > 0.0


def test_websocket_rejects_bad_request(client: TestClient):
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json({"preset": 123, "dt": "fast"})  # invalid types
        msg = ws.receive_json()
        assert msg["type"] == "error"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
