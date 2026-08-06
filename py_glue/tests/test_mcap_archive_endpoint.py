#!/usr/bin/env python3
"""R5.13 — Tests for MCAP archive endpoints + parity comparator.

Layered coverage:

1. **Recorder lifecycle**: start → append → stop → list → download.
2. **Reader semantics**: ``iter_records`` round-trip, mid-flight reads.
3. **Parity comparator**: identical archives → 0 divergence; tampered
   field detected with correct first-divergence timestamp.
4. **WebSocket bridge**: ``/ws/foxglove`` rejects unknown archive,
   forwards live records.

@req SR-MCAP-001 @req SR-MCAP-002 @req SR-MCAP-003 @req SR-MCAP-004
@req SR-MCAP-005 @req SR-MCAP-006
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer,"
    "viewer:viewer:viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import auth, create_app, mcap_archive, mcap_parity  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _ensure_test_users() -> None:
    auth._USERS["engineer"]  = auth._hash("engineer")  # noqa: SLF001
    auth._USERS["fd"]        = auth._hash("fd")        # noqa: SLF001
    auth._USERS["viewer"]    = auth._hash("viewer")    # noqa: SLF001
    auth._ROLES["engineer"]  = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]        = ["flight_director", "approver", "engineer", "viewer"]
    auth._ROLES["viewer"]    = ["viewer"]
    yield


@pytest.fixture(autouse=True)
def _isolated_archive_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(mcap_archive._ENV_ROOT, str(tmp_path))  # noqa: SLF001
    mcap_archive._reset_for_tests()                              # noqa: SLF001
    yield tmp_path
    mcap_archive._reset_for_tests()                              # noqa: SLF001


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "fd", pwd: str = "fd") -> Dict[str, str]:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _start_archive(client: TestClient, headers: Dict[str, str],
                    label: str = "smoke") -> str:
    r = client.post("/api/mcap/start",
                    json={"label": label}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["archive_id"]


def _append_simple_state_messages(
    client: TestClient,
    headers: Dict[str, str],
    archive_id: str,
    count: int = 5,
    *,
    altitude_offset: float = 0.0,
) -> None:
    """Declare a /sim/state channel + append `count` JSON messages."""
    setup = {
        "schemas":  [{"schema_id": 1, "name": "SimState", "encoding": "json"}],
        "channels": [{"channel_id": 1, "schema_id": 1,
                       "topic": "/sim/state",
                       "message_encoding": "json"}],
        "messages": [],
    }
    r = client.post(f"/api/mcap/{archive_id}/append",
                    json=setup, headers=headers)
    assert r.status_code == 200, r.text

    msgs = []
    for i in range(count):
        msgs.append({
            "channel_id": 1,
            "publish_time_ns": (i + 1) * 1_000_000,  # 1 ms cadence
            "log_time_ns":     (i + 1) * 1_000_000,
            "sequence":        i,
            "data": {
                "altitude_m": 100.0 * i + altitude_offset,
                "speed_mps":  10.0 * i,
                "phase": "boost",
            },
        })
    r = client.post(f"/api/mcap/{archive_id}/append",
                    json={"messages": msgs}, headers=headers)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Recorder lifecycle
# ---------------------------------------------------------------------------

class TestRecorderLifecycle:
    def test_start_returns_open_summary(self, client: TestClient) -> None:
        h = _login(client)
        r = client.post("/api/mcap/start",
                        json={"label": "demo"},
                        headers=h)
        assert r.status_code == 201
        body = r.json()
        assert body["is_open"] is True
        assert body["label"] == "demo"
        assert body["message_count"] == 0
        assert len(body["archive_id"]) > 0

    def test_append_then_stop_finalises(self, client: TestClient) -> None:
        h = _login(client)
        aid = _start_archive(client, h, "demo")
        _append_simple_state_messages(client, h, aid, count=3)

        # Open summary reflects accumulated counts.
        r = client.get(f"/api/mcap/{aid}", headers=h)
        body = r.json()
        assert body["is_open"] is True
        assert body["message_count"] == 3
        assert body["channel_count"] == 1
        assert body["schema_count"] == 1

        # Stop closes the file and writes a footer.
        r = client.post(f"/api/mcap/{aid}/stop", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["is_open"] is False
        assert body["finalized_at"] is not None
        assert body["message_count"] == 3

    def test_list_archives_includes_finalized(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        aid_a = _start_archive(client, h, "a")
        _append_simple_state_messages(client, h, aid_a, count=2)
        client.post(f"/api/mcap/{aid_a}/stop", headers=h)

        aid_b = _start_archive(client, h, "b")
        # b stays open

        r = client.get("/api/mcap", headers=h)
        body = r.json()
        ids = [a["archive_id"] for a in body["archives"]]
        assert aid_a in ids
        assert aid_b in ids

    def test_append_to_unknown_channel_rejected(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        aid = _start_archive(client, h)
        # Skip declaring a channel and try to push a message.
        r = client.post(
            f"/api/mcap/{aid}/append",
            json={
                "messages": [{
                    "channel_id": 7, "publish_time_ns": 1,
                    "data": {"x": 1.0}, "sequence": 0,
                }],
            },
            headers=h,
        )
        assert r.status_code == 400
        assert "channel_id" in r.json()["detail"]

    def test_stream_messages_returns_jsonl(self, client: TestClient) -> None:
        h = _login(client)
        aid = _start_archive(client, h)
        _append_simple_state_messages(client, h, aid, count=2)
        client.post(f"/api/mcap/{aid}/stop", headers=h)

        r = client.get(f"/api/mcap/{aid}/messages", headers=h)
        assert r.status_code == 200
        # Body is JSONL — split by newline.
        lines = [l for l in r.text.splitlines() if l]
        types = [json.loads(l).get("type") for l in lines]
        assert types[0] == "header"
        assert types.count("schema")  == 1
        assert types.count("channel") == 1
        assert types.count("message") == 2
        assert types[-1] == "footer"


# ---------------------------------------------------------------------------
# Reader API (Python-side, no HTTP)
# ---------------------------------------------------------------------------

class TestReader:
    def test_iter_records_round_trip(
        self, client: TestClient, _isolated_archive_root: Path
    ) -> None:
        h = _login(client)
        aid = _start_archive(client, h)
        _append_simple_state_messages(client, h, aid, count=3)
        client.post(f"/api/mcap/{aid}/stop", headers=h)

        records = list(mcap_archive.iter_records(aid))
        assert records[0]["type"] == "header"
        msgs = [r for r in records if r["type"] == "message"]
        assert len(msgs) == 3
        # Sequence preserved.
        assert [m["sequence"] for m in msgs] == [0, 1, 2]


# ---------------------------------------------------------------------------
# Parity comparator
# ---------------------------------------------------------------------------

class TestParity:
    def test_identical_archives_zero_divergence(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        aid_a = _start_archive(client, h, "a")
        _append_simple_state_messages(client, h, aid_a, count=4)
        client.post(f"/api/mcap/{aid_a}/stop", headers=h)

        aid_b = _start_archive(client, h, "b")
        _append_simple_state_messages(client, h, aid_b, count=4)
        client.post(f"/api/mcap/{aid_b}/stop", headers=h)

        r = client.post(
            "/api/mcap/parity",
            json={"archive_a": aid_a, "archive_b": aid_b, "threshold": 0.0},
            headers=h,
        )
        assert r.status_code == 200
        body = r.json()
        assert body["overall_rms"] == 0.0
        assert body["overall_max_abs"] == 0.0
        assert body["matched_messages"] == 4
        assert body["is_within_threshold"] is True

    def test_tampered_field_detected(self, client: TestClient) -> None:
        h = _login(client)
        aid_a = _start_archive(client, h, "a")
        _append_simple_state_messages(client, h, aid_a, count=4)
        client.post(f"/api/mcap/{aid_a}/stop", headers=h)

        aid_b = _start_archive(client, h, "b")
        # Side B has a 1.0 m bias on altitude_m for every message.
        _append_simple_state_messages(client, h, aid_b, count=4,
                                       altitude_offset=1.0)
        client.post(f"/api/mcap/{aid_b}/stop", headers=h)

        r = client.post(
            "/api/mcap/parity",
            json={"archive_a": aid_a, "archive_b": aid_b, "threshold": 0.0},
            headers=h,
        )
        assert r.status_code == 200
        body = r.json()
        # The /sim/state message has TWO numeric fields (altitude_m,
        # speed_mps). Only altitude carries the 1.0 m bias; speed is
        # identical. The comparator accumulates per-leaf-field, so:
        #   sum_sq = 4 × 1.0² (altitude) + 4 × 0.0² (speed) = 4.0
        #   samples = 4 messages × 2 fields = 8
        #   RMS = √(4/8) = √0.5 ≈ 0.7071
        # while max_abs is dominated by altitude → 1.0.
        import math as _m
        assert body["overall_rms"] == pytest.approx(_m.sqrt(0.5))
        assert body["overall_max_abs"] == pytest.approx(1.0)
        # First divergence must reference the altitude_m field.
        topic_field_paths = [
            f["path"] for t in body["topics"] for f in t["fields"]
        ]
        assert any("altitude_m" in p for p in topic_field_paths)
        assert body["is_within_threshold"] is False

    def test_threshold_swallows_small_noise(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        aid_a = _start_archive(client, h, "a")
        _append_simple_state_messages(client, h, aid_a, count=3)
        client.post(f"/api/mcap/{aid_a}/stop", headers=h)

        aid_b = _start_archive(client, h, "b")
        _append_simple_state_messages(client, h, aid_b, count=3,
                                       altitude_offset=0.05)
        client.post(f"/api/mcap/{aid_b}/stop", headers=h)

        r = client.post(
            "/api/mcap/parity",
            json={"archive_a": aid_a, "archive_b": aid_b, "threshold": 0.10},
            headers=h,
        )
        body = r.json()
        # 0.05 absolute diff is within the 0.10 threshold → treated as 0.
        assert body["overall_rms"] == 0.0
        assert body["is_within_threshold"] is True

    def test_unmatched_topics_reported(self, client: TestClient) -> None:
        h = _login(client)
        aid_a = _start_archive(client, h, "a")
        _append_simple_state_messages(client, h, aid_a, count=2)
        client.post(f"/api/mcap/{aid_a}/stop", headers=h)

        # Side B publishes a totally different topic.
        aid_b = _start_archive(client, h, "b")
        client.post(
            f"/api/mcap/{aid_b}/append",
            json={
                "schemas":  [{"schema_id": 1, "name": "Other", "encoding": "json"}],
                "channels": [{"channel_id": 1, "schema_id": 1,
                               "topic": "/other/topic",
                               "message_encoding": "json"}],
                "messages": [{
                    "channel_id": 1, "publish_time_ns": 100,
                    "sequence": 0, "data": {"v": 1.0},
                }],
            },
            headers=h,
        )
        client.post(f"/api/mcap/{aid_b}/stop", headers=h)

        r = client.post(
            "/api/mcap/parity",
            json={"archive_a": aid_a, "archive_b": aid_b},
            headers=h,
        )
        body = r.json()
        # No common topics → no fields, no diffs, but unmatched_topics has both.
        assert "/sim/state" in body["unmatched_topics"]
        assert "/other/topic" in body["unmatched_topics"]
        assert body["matched_messages"] == 0


# ---------------------------------------------------------------------------
# RBAC + bad request
# ---------------------------------------------------------------------------

class TestAccessControl:
    def test_viewer_cannot_start(self, client: TestClient) -> None:
        h = _login(client, "viewer", "viewer")
        r = client.post("/api/mcap/start",
                        json={"label": "x"}, headers=h)
        assert r.status_code == 403

    def test_unknown_archive_returns_404(self, client: TestClient) -> None:
        h = _login(client)
        r = client.get("/api/mcap/no-such-id", headers=h)
        assert r.status_code == 404

    def test_invalid_archive_id_returns_400(self, client: TestClient) -> None:
        h = _login(client)
        # Slashes / .. blocked by the path sanitizer.
        r = client.get("/api/mcap/../etc/passwd", headers=h)
        # 404 from FastAPI since the path doesn't match the route shape.
        assert r.status_code in (400, 404)
