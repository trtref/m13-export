#!/usr/bin/env python3
"""R5.12 — WebSocket broadcast tests (J-R5.12.GAP6.WS-PUSH, 2026-06-06).

Pins the live-push contract that closes Gap #6 of the 4-gap user
brief:

* Auth via ``?token=...`` — closes 4401 on missing/invalid token
* ``{type: "joined", snapshots: [...]}`` initial frame includes the
  full current cache (sticky reconnect — operator who refreshes the
  tab keeps seeing every active command without polling)
* Every transition (load + forward + failure) fires a
  ``{type: "snapshot", snapshot: <CommandSnapshot dict>}`` frame
  within one network round-trip — addresses the «delay observable
  in critical states» the user flagged on the 1000-ms polling default
* **Rule #14 + Rule #53 cross-protocol parity**: the ``snapshot``
  field shape is byte-identical to the REST ``CommandSnapshot``
  returned by ``GET /api/commands/<seq_id>`` — operators / E2E
  / certification reviewers see the SAME structure regardless of
  which protocol fetched it

The native ``jihad_py.command`` binding is mandatory.

@req SR-CMD-001 @req SR-CMD-002 @req SR-CMD-003 @req SR-CMD-004
@req SR-CMD-005 @req SR-CMD-006 @req SR-CMD-007
"""
from __future__ import annotations

import asyncio
import base64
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
from starlette.websockets import WebSocketDisconnect  # noqa: E402

try:
    import jihad_py  # noqa: F401
    _HAVE_NATIVE = hasattr(jihad_py, "command")
except ImportError:
    _HAVE_NATIVE = False

if not _HAVE_NATIVE:
    pytest.skip(
        "jihad_py.command bindings unavailable — rebuild py_glue/jihad_py to enable",
        allow_module_level=True,
    )

from m13_py.server import audit, auth, command_verifier, create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures (mirror test_command_verifier_endpoint.py to keep the env soup
# byte-identical so test pollution can't cross modules)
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
def _reset_state() -> None:
    command_verifier._reset_for_tests()  # noqa: SLF001
    reset_audit = getattr(audit, "_reset_for_tests", None)
    if callable(reset_audit):
        reset_audit()
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "fd", pwd: str = "fd") -> str:
    """Return a bearer token for the WS query-string."""
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return str(r.json()["token"])


def _auth_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _load_via_rest(client: TestClient, headers: Dict[str, str], *,
                   kind: str = "arm",
                   payload: Dict[str, Any] | None = None) -> dict:
    """Issue a command via REST + return the seeded snapshot."""
    body = {"kind": kind, "payload": payload or {}}
    r = client.post("/api/commands", headers=headers, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _drain_ws(ws, expected_type: str, timeout_s: float = 2.0) -> dict:
    """Block on `ws.receive_json` for a frame with a specific `type`."""
    deadline = asyncio.get_event_loop().time() if False else None  # placeholder
    # TestClient WS is sync — use receive_json which blocks until a frame
    # arrives or the test's overall timeout fires.
    msg = ws.receive_json()
    assert msg.get("type") == expected_type, (
        f"expected {expected_type!r}, got {msg!r}"
    )
    return msg


# ---------------------------------------------------------------------------
# 1. Auth — missing/invalid token closes WS with code 4401
# ---------------------------------------------------------------------------

def test_ws_rejects_missing_token(client: TestClient) -> None:
    """Operator opens the WS without ever logging in → server closes
    with 4401 BEFORE accept (no `joined` frame is ever sent)."""
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/commands/ws"):
            pass
    assert exc_info.value.code == 4401, (
        f"expected close code 4401, got {exc_info.value.code}"
    )


def test_ws_rejects_invalid_token(client: TestClient) -> None:
    """Garbage token (e.g. a stale value from a prior session) →
    server closes with 4401 before any frame is sent."""
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(
            "/api/commands/ws?token=garbage-not-a-real-token"
        ):
            pass
    assert exc_info.value.code == 4401, (
        f"expected close code 4401, got {exc_info.value.code}"
    )


# ---------------------------------------------------------------------------
# 2. Initial frame on connect — sticky reconnect for operator UX
# ---------------------------------------------------------------------------

def test_ws_initial_frame_is_empty_on_fresh_cache(client: TestClient) -> None:
    """Operator opens the GCS Commands page on a fresh server →
    `joined` frame arrives with an empty snapshot list."""
    token = _login(client)
    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws:
        frame = _drain_ws(ws, "joined")
        assert frame == {"type": "joined", "snapshots": []}


def test_ws_initial_frame_includes_existing_commands(client: TestClient) -> None:
    """Operator reconnects after a transient network blip →
    `joined` carries every active command, sorted by seq_id, in the
    SAME wire shape as the REST list endpoint (Rule #14 + Rule #53)."""
    token = _login(client)
    headers = _auth_headers(token)
    snap_arm = _load_via_rest(client, headers, kind="arm", payload={"safe": True})
    snap_launch = _load_via_rest(client, headers, kind="launch", payload={"go": 1})

    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws:
        frame = _drain_ws(ws, "joined")
        snaps = frame["snapshots"]
        assert len(snaps) == 2
        # snake_case matches the REST surface (Rule #14 + Rule #53 parity).
        assert [s["seq_id"] for s in snaps] == sorted([s["seq_id"] for s in snaps])
        assert snaps[0]["kind"] == "arm"
        assert snaps[1]["kind"] == "launch"
        # The REST and WS shapes MUST agree key-for-key (the parity
        # contract Rule #14 + Rule #53 guard).
        assert snaps[0] == snap_arm
        assert snaps[1] == snap_launch


# ---------------------------------------------------------------------------
# 3. Live push — every transition fires a snapshot frame
# ---------------------------------------------------------------------------

def test_ws_push_on_load(client: TestClient) -> None:
    """Connect first, THEN load a command → the load-time snapshot
    arrives over the WS without any polling roundtrip."""
    token = _login(client)
    headers = _auth_headers(token)

    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws:
        joined = _drain_ws(ws, "joined")
        assert joined["snapshots"] == []

        # Issue the load via REST. The transition fire-path
        # (`_broadcast_snapshot`) must push the new snapshot to every
        # connected subscriber within the same event loop tick.
        snap_rest = _load_via_rest(client, headers, kind="arm")
        push = _drain_ws(ws, "snapshot")
        # The pushed snapshot MUST equal the REST response byte-for-byte.
        assert push["snapshot"] == snap_rest


def test_ws_push_on_full_forward_walk(client: TestClient) -> None:
    """The full 4-step forward walk (Uplinked → Acked → Executing →
    Completed) emits exactly 4 push frames, each one carrying the
    advanced stage. Mirrors an authorized API actor advancing every
    transition; the current browser surface remains read-only."""
    token = _login(client)
    headers = _auth_headers(token)

    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws:
        _drain_ws(ws, "joined")
        snap = _load_via_rest(client, headers, kind="arm")
        # The load fired one push already; drain it before walking forward.
        _drain_ws(ws, "snapshot")

        seq = snap["seq_id"]
        stages = ["Uplinked", "AckedByFc", "Executing", "Completed"]
        endpoints = ["uplink", "ack", "executing", "completed"]
        for endpoint, expected_stage in zip(endpoints, stages):
            r = client.post(
                f"/api/commands/{seq}/{endpoint}",
                headers=headers,
                json={"timestamp_us": None},
            )
            assert r.status_code == 200, r.text
            push = _drain_ws(ws, "snapshot")
            assert push["snapshot"]["stage"] == expected_stage
            # Parity invariant — wire shapes agree at every tick.
            assert push["snapshot"] == r.json()


def test_ws_push_on_failure_transition(client: TestClient) -> None:
    """A failure transition (Rejected) carries the operator's reason
    in the pushed snapshot's `lastEvent.reason` field — operator on a
    sibling tab sees the rejection reason without waiting for the next
    polling tick (the user's «delay observable in critical states»
    pain point)."""
    token = _login(client)
    headers = _auth_headers(token)

    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws:
        _drain_ws(ws, "joined")
        snap = _load_via_rest(client, headers, kind="launch")
        _drain_ws(ws, "snapshot")  # drain the load push

        seq = snap["seq_id"]
        r = client.post(
            f"/api/commands/{seq}/rejected",
            headers=headers,
            json={"timestamp_us": None, "reason": "range red"},
        )
        assert r.status_code == 200, r.text

        push = _drain_ws(ws, "snapshot")
        assert push["snapshot"]["stage"] == "Rejected"
        assert push["snapshot"]["is_terminal"] is True
        assert push["snapshot"]["is_terminal_failure"] is True
        assert push["snapshot"]["last_event"]["reason"] == "range red"
        assert push["snapshot"] == r.json()


# ---------------------------------------------------------------------------
# 4. Cross-protocol parity (Rule #14 + Rule #53) — wire shape
# ---------------------------------------------------------------------------

def test_ws_snapshot_shape_matches_rest_get(client: TestClient) -> None:
    """The structural parity gate — pushed `snapshot` dict has the
    SAME keys + types as `GET /api/commands/<seq_id>` returns. If
    these ever drift, the operator's UI breaks asymmetrically (works
    in polling mode, breaks in WS mode or vice versa). Rule #14 +
    Rule #53 specifically demand this."""
    token = _login(client)
    headers = _auth_headers(token)
    snap_rest = _load_via_rest(client, headers, kind="set_param")

    # Fetch the same snapshot over REST GET (the canonical wire shape).
    get_r = client.get(
        f"/api/commands/{snap_rest['seq_id']}", headers=headers,
    )
    assert get_r.status_code == 200, get_r.text
    snap_get = get_r.json()

    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws:
        joined = _drain_ws(ws, "joined")
        snap_ws = joined["snapshots"][0]

    # All three views (POST response + GET response + WS joined frame)
    # MUST be the SAME dict.
    assert snap_rest == snap_get
    assert snap_get == snap_ws
    # The keys are byte-identical (no extras, no missing).
    assert set(snap_ws.keys()) == set(snap_get.keys())


# ---------------------------------------------------------------------------
# 5. Multi-subscriber fan-out — every connected client sees every push
# ---------------------------------------------------------------------------

def test_ws_fanout_two_clients_each_receive_every_push(client: TestClient) -> None:
    """Two operators on two tabs both watch the same command transitions —
    the broadcast registry MUST fan out so every subscriber sees every
    frame independently. If this fails, only the first subscriber gets
    updates while the second silently drifts (a worse-than-polling
    regression)."""
    token = _login(client)
    headers = _auth_headers(token)

    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws_a:
        with client.websocket_connect(f"/api/commands/ws?token={token}") as ws_b:
            _drain_ws(ws_a, "joined")
            _drain_ws(ws_b, "joined")

            # Issue ONE load — expect BOTH clients to see the push.
            _load_via_rest(client, headers, kind="set_param")

            push_a = _drain_ws(ws_a, "snapshot")
            push_b = _drain_ws(ws_b, "snapshot")
            assert push_a == push_b
            assert push_a["snapshot"]["kind"] == "set_param"


# ---------------------------------------------------------------------------
# 6. Disconnect cleanup — closed clients don't leak in the subscriber set
# ---------------------------------------------------------------------------

def test_ws_unsubscribes_on_disconnect(client: TestClient) -> None:
    """When a WS client disconnects, the broadcaster must drop its
    queue from `_SUBSCRIBERS` — otherwise the set grows unbounded
    across operator session lifetimes (memory leak + slow-consumer
    drop affecting other live clients)."""
    token = _login(client)

    # Snapshot the subscriber count before / during / after.
    before = len(command_verifier._SUBSCRIBERS)
    with client.websocket_connect(f"/api/commands/ws?token={token}") as ws:
        _drain_ws(ws, "joined")
        during = len(command_verifier._SUBSCRIBERS)
        assert during == before + 1

    # After the `with` block exits the WS is closed → subscriber must
    # be removed within a tick or two. Give the cleanup task a moment.
    import time
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if len(command_verifier._SUBSCRIBERS) == before:
            break
        time.sleep(0.05)
    after = len(command_verifier._SUBSCRIBERS)
    assert after == before, (
        f"subscriber leaked: before={before} during={during} after={after}"
    )
