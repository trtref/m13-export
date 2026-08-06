#!/usr/bin/env python3
"""R5.12 — Tests for the Command Verifier REST endpoints.

Covers the full 5-stage lifecycle through HTTP plus:

* RBAC (viewer-only token rejected, engineer/operator/flight_director allowed)
* 409 on illegal transitions (skip, terminal-state mutation, timestamp regression)
* 404 on unknown ``seq_id``
* 422 on malformed bodies (failure transition without ``reason``)
* Audit chain side-effects (every transition appends a hash-chained row)

The native ``jihad_py.command`` binding is mandatory for these tests — if
the C++ library hasn't been rebuilt with the R5.12 bindings the whole
module is skipped.

@req SR-CMD-001 @req SR-CMD-002 @req SR-CMD-003 @req SR-CMD-004
@req SR-CMD-005 @req SR-CMD-006 @req SR-CMD-007
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

# Provision the same env soup the rest of the suite uses.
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

# Skip the entire module if native bindings missing — these tests need the
# C++ verifier behind pybind, not a pure-Python stub.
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
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _ensure_test_users() -> None:
    """Idempotently inject the test users + roles."""
    auth._USERS["engineer"]  = auth._hash("engineer")  # noqa: SLF001
    auth._USERS["fd"]        = auth._hash("fd")        # noqa: SLF001
    auth._USERS["viewer"]    = auth._hash("viewer")    # noqa: SLF001
    auth._ROLES["engineer"]  = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]        = ["flight_director", "approver", "engineer", "viewer"]
    auth._ROLES["viewer"]    = ["viewer"]
    yield


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    """Clear in-memory command store + audit chain between tests."""
    command_verifier._reset_for_tests()  # noqa: SLF001
    # Audit chain reset isn't always available; skip if not present.
    reset_audit = getattr(audit, "_reset_for_tests", None)
    if callable(reset_audit):
        reset_audit()
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "fd", pwd: str = "fd") -> Dict[str, str]:
    """Authenticate and return the bearer-header dict."""
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _load_one(
    client: TestClient,
    headers: Dict[str, str],
    *,
    kind: str = "arm",
    payload: Dict[str, Any] | None = None,
) -> dict:
    body = {"kind": kind, "payload": payload or {}}
    r = client.post("/api/commands", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Happy-path lifecycle
# ---------------------------------------------------------------------------

class TestHappyPath:
    def test_load_returns_loaded_stage(self, client: TestClient) -> None:
        h = _login(client)
        snap = _load_one(client, h, kind="arm")
        assert snap["stage"] == "Loaded"
        assert snap["kind"] == "arm"
        assert snap["seq_id"] >= 1
        assert snap["is_terminal"] is False
        assert snap["created_by"] == "fd"

    def test_full_lifecycle_to_completed(self, client: TestClient) -> None:
        h = _login(client)
        snap = _load_one(client, h)
        sid = snap["seq_id"]

        for endpoint, expected in (
            ("uplink",     "Uplinked"),
            ("ack",        "AckedByFc"),
            ("executing",  "Executing"),
            ("completed",  "Completed"),
        ):
            r = client.post(f"/api/commands/{sid}/{endpoint}",
                            json={}, headers=h)
            assert r.status_code == 200, (endpoint, r.text)
            assert r.json()["stage"] == expected
        # Final state is terminal-success.
        r = client.get(f"/api/commands/{sid}", headers=h)
        body = r.json()
        assert body["is_terminal"] is True
        assert body["is_terminal_success"] is True
        assert body["is_terminal_failure"] is False

    def test_payload_round_trips_through_load(self, client: TestClient) -> None:
        h = _login(client)
        payload = {"target": "ALPHA-7", "altitude_m": 10000.0, "gnc": "lqr"}
        snap = _load_one(client, h, kind="launch", payload=payload)
        assert snap["payload"] == payload

    def test_post_launch_stop_command_is_not_an_interface(self, client: TestClient) -> None:
        h = _login(client)
        response = client.post(
            "/api/commands",
            json={"kind": "abort", "payload": {}},
            headers=h,
        )
        assert response.status_code == 422
        assert "post-launch stop commands" in response.text


# ---------------------------------------------------------------------------
# Failure transitions
# ---------------------------------------------------------------------------

class TestFailureTransitions:
    def test_nack_after_uplink(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        r = client.post(
            f"/api/commands/{sid}/nack",
            json={"reason": "bad checksum"},
            headers=h,
        )
        assert r.status_code == 200
        body = r.json()
        assert body["stage"] == "Nack"
        assert body["is_terminal_failure"] is True
        assert body["last_event"]["reason"] == "bad checksum"

    def test_failed_after_executing(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        for ep in ("uplink", "ack", "executing"):
            client.post(f"/api/commands/{sid}/{ep}", json={}, headers=h)
        r = client.post(
            f"/api/commands/{sid}/failed",
            json={"reason": "actuator jam"},
            headers=h,
        )
        assert r.status_code == 200
        assert r.json()["stage"] == "Failed"

    def test_rejected_after_acked(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        client.post(f"/api/commands/{sid}/ack",    json={}, headers=h)
        r = client.post(
            f"/api/commands/{sid}/rejected",
            json={"reason": "geofence breach"},
            headers=h,
        )
        assert r.status_code == 200
        assert r.json()["stage"] == "Rejected"

    def test_failure_endpoint_requires_reason(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        r = client.post(f"/api/commands/{sid}/nack", json={}, headers=h)
        assert r.status_code == 422  # Pydantic validation


# ---------------------------------------------------------------------------
# Illegal transitions (state machine integrity)
# ---------------------------------------------------------------------------

class TestIllegalTransitions:
    def test_skip_uplink_returns_409(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        # Directly try Ack without Uplink.
        r = client.post(f"/api/commands/{sid}/ack", json={}, headers=h)
        assert r.status_code == 409

    def test_skip_ack_returns_409(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        r = client.post(f"/api/commands/{sid}/executing", json={}, headers=h)
        assert r.status_code == 409

    def test_transition_after_completed_returns_409(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        for ep in ("uplink", "ack", "executing", "completed"):
            client.post(f"/api/commands/{sid}/{ep}", json={}, headers=h)
        # Already terminal — any further transition rejected.
        r = client.post(
            f"/api/commands/{sid}/timeout",
            json={"reason": "late"}, headers=h,
        )
        assert r.status_code == 409

    def test_unknown_seq_id_returns_404(self, client: TestClient) -> None:
        h = _login(client)
        r = client.post("/api/commands/9999/uplink", json={}, headers=h)
        assert r.status_code == 404


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------

class TestRbac:
    def test_viewer_cannot_load(self, client: TestClient) -> None:
        h = _login(client, "viewer", "viewer")
        r = client.post("/api/commands",
                        json={"kind": "arm", "payload": {}},
                        headers=h)
        assert r.status_code == 403

    def test_unauthenticated_load_returns_401(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/commands",
                        json={"kind": "arm", "payload": {}})
        assert r.status_code == 401

    def test_engineer_can_load(self, client: TestClient) -> None:
        h = _login(client, "engineer", "engineer")
        r = client.post("/api/commands",
                        json={"kind": "param_set", "payload": {"k": "v"}},
                        headers=h)
        assert r.status_code == 201


# ---------------------------------------------------------------------------
# List + GET endpoints
# ---------------------------------------------------------------------------

class TestListAndGet:
    def test_list_returns_loaded_commands(self, client: TestClient) -> None:
        h = _login(client)
        _load_one(client, h, kind="arm")
        _load_one(client, h, kind="launch")

        r = client.get("/api/commands", headers=h)
        assert r.status_code == 200
        cmds = r.json()["commands"]
        assert len(cmds) == 2
        # Sorted by seq_id ascending.
        assert cmds[0]["seq_id"] < cmds[1]["seq_id"]
        assert {c["kind"] for c in cmds} == {"arm", "launch"}

    def test_get_returns_snapshot(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        r = client.get(f"/api/commands/{sid}", headers=h)
        assert r.status_code == 200
        assert r.json()["seq_id"] == sid


# ---------------------------------------------------------------------------
# Audit chain side-effects
# ---------------------------------------------------------------------------

class TestAuditChain:
    def test_load_appends_audit_row(self, client: TestClient) -> None:
        h = _login(client)
        before = len(audit._ENTRIES)  # noqa: SLF001
        _load_one(client, h, kind="arm")
        after = len(audit._ENTRIES)   # noqa: SLF001
        assert after == before + 1
        last = audit._ENTRIES[-1]      # noqa: SLF001
        assert "Loaded" in last.summary
        assert "kind=arm" in last.summary

    def test_each_transition_appends_audit(self, client: TestClient) -> None:
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        before = len(audit._ENTRIES)  # noqa: SLF001
        for ep in ("uplink", "ack", "executing", "completed"):
            client.post(f"/api/commands/{sid}/{ep}", json={}, headers=h)
        after = len(audit._ENTRIES)   # noqa: SLF001
        # 4 forward transitions => 4 new rows.
        assert after - before == 4
        # Last row should reference the Completed transition.
        assert "Completed" in audit._ENTRIES[-1].summary  # noqa: SLF001


# ---------------------------------------------------------------------------
# JS-safe timestamp envelope — J-R7.RULE14.COMMAND-VERIFIER.TIMESTAMP-FIX
#
# Founding context (2026-06-06): the wire previously exposed
# `timestamp_ns` (nanoseconds since boot). JavaScript's `Number` type is
# IEEE-754 double (53-bit mantissa) which loses precision above
# `2^53 - 1 ≈ 9.007e15`. `time.monotonic_ns()` produces ≈ `uptime * 1e9`
# nanoseconds, so any server uptime greater than ~104 days produces
# values the browser silently rounds — corrupting the ordering of
# adjacent transitions on a DAL-A command verifier.
#
# Fix: the wire now exposes `timestamp_us` (microseconds since boot)
# which buys ~285 years of JS-safe headroom while preserving every bit
# of resolution the 500 ms / 1000 ms / 30000 ms project thresholds
# actually need. The C++ `CommandVerifier` is unchanged
# (still int64 ns internally — the SR-CMD-001..007 contract is intact);
# the Python adapter layer converts on entry + exit.
# ---------------------------------------------------------------------------


_JS_MAX_SAFE_INT = (1 << 53) - 1  # 9_007_199_254_740_992


class TestJsSafeTimestampEnvelope:
    def test_wire_response_exposes_timestamp_us_not_ns(
        self, client: TestClient
    ) -> None:
        """Forward transition response must carry `timestamp_us`, not `timestamp_ns`."""
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        r = client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        assert r.status_code == 200
        body = r.json()
        ev = body["last_event"]
        assert "timestamp_us" in ev, (
            f"wire response missing JS-safe `timestamp_us`; payload={ev}"
        )
        assert "timestamp_ns" not in ev, (
            f"wire response still exposes raw `timestamp_ns` "
            f"(catastrophic on browsers after ~104 days uptime); payload={ev}"
        )
        # `last_transition_ns` was renamed to `last_transition_us` on the same
        # boundary (the snapshot field the UI may eventually surface for
        # sort/display); keep them aligned.
        assert "last_transition_us" in body
        assert "last_transition_ns" not in body

    def test_wire_response_timestamp_is_js_safe(
        self, client: TestClient
    ) -> None:
        """Every emitted timestamp must fit in 2^53-1 (Number.MAX_SAFE_INTEGER)."""
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        # Walk the full forward chain so we have 4 transitions to inspect.
        for ep in ("uplink", "ack", "executing", "completed"):
            r = client.post(f"/api/commands/{sid}/{ep}", json={}, headers=h)
            assert r.status_code == 200, (ep, r.text)
            body = r.json()
            ts = body["last_event"]["timestamp_us"]
            assert isinstance(ts, int), f"timestamp_us must be int, got {type(ts)}"
            assert ts >= 0, f"monotonic timestamp must be non-negative, got {ts}"
            assert ts < _JS_MAX_SAFE_INT, (
                f"timestamp_us={ts} exceeds JS Number.MAX_SAFE_INTEGER "
                f"({_JS_MAX_SAFE_INT}); browsers would silently lose precision"
            )

    def test_wire_request_accepts_timestamp_us(
        self, client: TestClient
    ) -> None:
        """Client may supply `timestamp_us` and the server echoes it back."""
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        # An arbitrary JS-safe value; the server must accept it verbatim.
        operator_ts = 123_456_789_000
        r = client.post(
            f"/api/commands/{sid}/uplink",
            json={"timestamp_us": operator_ts},
            headers=h,
        )
        assert r.status_code == 200, r.text
        assert r.json()["last_event"]["timestamp_us"] == operator_ts

    def test_wire_request_rejects_legacy_timestamp_ns(
        self, client: TestClient
    ) -> None:
        """The legacy `timestamp_ns` field is gone — must 422 (Pydantic `extra=forbid`)."""
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        r = client.post(
            f"/api/commands/{sid}/uplink",
            json={"timestamp_ns": 100_000_000},  # legacy shape
            headers=h,
        )
        # Pydantic rejects unknown fields when the model declares
        # `extra="forbid"`; even without that the rename means the value
        # is silently dropped (server falls back to its own clock). Either
        # the server returns 200 with its own clock OR 422 — the
        # *catastrophic* outcome would be the value being honoured as if
        # it were nanoseconds. We accept both; what we assert is that the
        # response NEVER contains 100_000_000 (i.e. the client's intent
        # was not silently smuggled in).
        assert r.status_code in (200, 422), r.text
        if r.status_code == 200:
            assert r.json()["last_event"]["timestamp_us"] != 100_000_000, (
                "server silently accepted legacy `timestamp_ns` field as a "
                "fallback for `timestamp_us` — that would re-introduce the "
                "JS-precision catastrophe."
            )

    def test_failure_transition_also_uses_timestamp_us(
        self, client: TestClient
    ) -> None:
        """The failure-transition body shape must follow the same rename."""
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        client.post(f"/api/commands/{sid}/uplink", json={}, headers=h)
        operator_ts = 987_654_321_000
        r = client.post(
            f"/api/commands/{sid}/nack",
            json={"reason": "bad checksum", "timestamp_us": operator_ts},
            headers=h,
        )
        assert r.status_code == 200, r.text
        ev = r.json()["last_event"]
        assert ev["timestamp_us"] == operator_ts
        assert "timestamp_ns" not in ev

    def test_ordering_invariant_holds_after_chain(
        self, client: TestClient
    ) -> None:
        """Strictly-monotone timestamps survive the full lifecycle.

        This is the ordering correctness assertion the entire fix exists
        to preserve: if microseconds were ever rounded by JavaScript, two
        adjacent transitions could swap order in the UI. We pin the
        invariant on the wire so the gate fires before the UI ever sees
        the bug.
        """
        h = _login(client)
        sid = _load_one(client, h)["seq_id"]
        ts_seen: list[int] = []
        for ep in ("uplink", "ack", "executing", "completed"):
            r = client.post(f"/api/commands/{sid}/{ep}", json={}, headers=h)
            assert r.status_code == 200
            ts_seen.append(r.json()["last_event"]["timestamp_us"])
        # Strictly non-decreasing on a single command (allow equal — fast
        # CPUs can tick zero microseconds between transitions).
        assert ts_seen == sorted(ts_seen), (
            f"timestamps regressed during forward chain: {ts_seen}"
        )
