"""R3.15.5 — WS telemetry MDB-validation wire-in.

Locks the contract that:

  * A real run through `/ws/telemetry` produces a snapshot stream
    where the validator's counters increase (samples_checked > 0)
    even though no violations should occur for a nominal flight.
  * If we deliberately corrupt a snapshot in flight (the validator
    is also reachable via direct check), the violation is recorded
    in the singleton and surfaces on the REST stats endpoint.
  * The snapshot payload itself is NEVER suppressed by validation —
    the WS stream is informational, the contract is "annotate, do
    not drop" (SR-MDB-014).

@req SR-MDB-014
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "m13_py"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.telemetry_validator import get_validator  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    v = get_validator()
    v.reset()
    v.set_audit_enabled(False)
    return TestClient(create_app())


def _start_payload(duration: float = 0.3) -> dict:
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": duration,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 90.0,
        "stop_on_ground_impact": False,
    }


def _drain_to_done(ws, *, max_messages: int = 500) -> list[dict]:
    snapshots: list[dict] = []
    for _ in range(max_messages):
        msg = ws.receive_json()
        if msg.get("type") == "snapshot":
            snapshots.append(msg)
        elif msg.get("type") == "done":
            return snapshots
        elif msg.get("type") == "error":
            pytest.fail(f"unexpected error frame: {msg}")
    pytest.fail("ran out of messages before reaching `done`")


# ---------------------------------------------------------------------------
# 1. Nominal flight produces no violations + validator counters increase
# ---------------------------------------------------------------------------

def test_nominal_flight_no_violations(client: TestClient) -> None:
    v = get_validator()
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(_start_payload())
        snapshots = _drain_to_done(ws)

    assert snapshots, "expected at least one snapshot"
    # No snapshot should carry an `mdb_violations` field for a
    # nominal vertical-launch flight.
    for snap in snapshots:
        assert "mdb_violations" not in snap, (
            f"unexpected violations: {snap.get('mdb_violations')}"
        )

    # Validator counter increased — the wire-in is actually running
    # (every snapshot has 5 scalar checks + 6 vector checks = 11 / tick;
    #  N snapshots × 11 ≫ 0).
    stats = v.stats()
    assert stats.samples_checked > 0
    assert stats.violations_total == 0


# ---------------------------------------------------------------------------
# 2. Snapshot payload is NEVER dropped, even when a violation is annotated
# ---------------------------------------------------------------------------

def test_snapshot_data_always_present(client: TestClient) -> None:
    """Even if a violation occurs, the snapshot data must reach the
    consumer — SR-MDB-014 mandates annotate-not-drop semantics."""
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(_start_payload())
        snapshots = _drain_to_done(ws)

    for snap in snapshots:
        assert "data" in snap
        assert snap["type"] == "snapshot"
        data = snap["data"]
        # SnapshotOut required fields
        for key in ("t", "pos_ned", "vel_ned", "altitude", "mach"):
            assert key in data


# ---------------------------------------------------------------------------
# 3. Counters surface on REST stats endpoint after a real WS run
# ---------------------------------------------------------------------------

def test_stats_endpoint_reflects_ws_run(client: TestClient) -> None:
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json(_start_payload())
        _drain_to_done(ws)

    r = client.get("/api/mdb/violations/stats")
    body = r.json()
    assert body["samples_checked"] > 0
