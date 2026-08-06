"""J-R4.8.5 — /api/bridge/status + lifecycle endpoint tests.

Covers:

  * GET /status while daemon stopped → alive=false, reason set,
    counters all zero.
  * POST /daemon/start → audit row appended (BEFORE mutation), daemon
    transitions to running, status reflects fresh state.
  * GET /status while daemon running → alive=true, hal_platform set,
    uptime monotonic (two reads progress forward).
  * Stats schema integrity: every expected field present + non-negative.
  * Watchdog telemetry surfaces (no trips for idle MockServoHal).
  * Idempotency: a second start with the *same* config is a 200
    no-op; a second start with *different* config is 409.
  * POST /daemon/stop → audit row appended, daemon transitions to
    stopped, status returns to alive=false.
  * RBAC: viewer cannot start/stop; engineer can.
  * Backend-first: audit row is committed even when start fails (409).

@req SR-BRIDGE-STATUS-001  alive flag mirrors daemon.running()
@req SR-BRIDGE-STATUS-002  full stats schema (tick + cmd + watchdog + HAL)
@req SR-BRIDGE-STATUS-003  start/stop idempotent + audit-logged
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "m13_py"))

# Inject test users BEFORE importing the server modules so the role
# table is populated when `auth._USERS` is first built.
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer,"
    "viewer:viewer:viewer",
)

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, bridge_service  # noqa: E402
from m13_py.server.app import create_app                # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _ensure_test_users() -> None:
    auth._USERS["engineer"] = auth._hash("engineer")
    auth._USERS["fd"]       = auth._hash("fd")
    auth._USERS["viewer"]   = auth._hash("viewer")
    auth._ROLES["engineer"] = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]       = ["flight_director", "approver", "engineer", "viewer"]
    auth._ROLES["viewer"]   = ["viewer"]
    yield


@pytest.fixture(autouse=True)
def _reset_bridge() -> None:
    bridge_service._reset_for_tests()
    yield
    bridge_service._reset_for_tests()


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "engineer", pwd: str = "engineer") -> dict:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# ---------------------------------------------------------------------------
# Status while stopped
# ---------------------------------------------------------------------------


class TestStatusStopped:
    """GET /api/bridge/status with no running daemon."""

    def test_alive_false_with_reason(self, client: TestClient) -> None:
        r = client.get("/api/bridge/status")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["alive"] is False
        assert body["reason"] == "daemon not started"
        assert body["hal_platform"] is None
        # Counters must all be zero while stopped.
        assert body["tick_count"]    == 0
        assert body["cmds_received"] == 0
        assert body["cmds_dropped"]  == 0
        assert body["fb_published"]  == 0
        assert body["p99_tick_us"]   == 0
        assert body["latency_p99_ms"] == 0.0
        assert body["uptime_s"]      == 0.0
        # Watchdog idle.
        assert body["watchdog_trips"]   == 0
        assert body["watchdog_tripped"] is False
        # WS relay absent.
        assert body["ws_relay_running"]  is False
        assert body["ws_bound_port"]     == 0
        assert body["ws_client_connected"] is False
        assert body["host_ready"] is False
        assert "daemon" in body["readiness_reason"]
        assert body["source_scope"] == "host-process counters + mock HAL"


# ---------------------------------------------------------------------------
# Lifecycle + alive status
# ---------------------------------------------------------------------------


class TestDaemonLifecycle:
    """POST /api/bridge/daemon/{start,stop}."""

    def test_start_transitions_to_alive(self, client: TestClient) -> None:
        h = _login(client)
        before_n = len(audit._ENTRIES)

        r = client.post("/api/bridge/daemon/start", json={}, headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["was_running"] is False
        st = body["status"]
        assert st["alive"] is True
        assert st["hal_platform"] == "mock_servo_hal"
        assert st["reason"] is None

        # Audit chain grew by exactly one row (the start request).
        assert len(audit._ENTRIES) == before_n + 1
        last = audit._ENTRIES[-1]
        assert last.actor == "engineer"
        assert last.stageId == "simulate"
        assert "bridge.daemon.start" in last.summary
        assert "was_running=False" in last.summary

    def test_start_then_status_shows_uptime_increasing(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        client.post("/api/bridge/daemon/start", json={}, headers=h)

        r1 = client.get("/api/bridge/status")
        assert r1.status_code == 200
        u1 = r1.json()["uptime_s"]
        assert u1 >= 0.0

        # Force a measurable interval (>= 10 ms) so the monotonic
        # clock can resolve the difference even on coarse OSes.
        time.sleep(0.02)
        r2 = client.get("/api/bridge/status")
        u2 = r2.json()["uptime_s"]
        assert u2 > u1, f"uptime did not advance: {u1} -> {u2}"

    def test_start_then_stop_returns_to_stopped(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        client.post("/api/bridge/daemon/start", json={}, headers=h)
        assert bridge_service.is_alive() is True

        before_n = len(audit._ENTRIES)
        r = client.post("/api/bridge/daemon/stop", headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["was_running"] is True
        assert body["status"]["alive"] is False
        assert body["status"]["reason"] == "daemon not started"

        # Audit chain grew by exactly one row.
        assert len(audit._ENTRIES) == before_n + 1
        last = audit._ENTRIES[-1]
        assert "bridge.daemon.stop" in last.summary
        assert "was_running=True" in last.summary

        # Subsequent GET shows stopped state.
        r2 = client.get("/api/bridge/status")
        assert r2.json()["alive"] is False


# ---------------------------------------------------------------------------
# Stats schema integrity (the SR-BRIDGE-STATUS-002 contract)
# ---------------------------------------------------------------------------


class TestStatsSchema:
    """SR-BRIDGE-STATUS-002 — every documented field present + non-negative."""

    REQUIRED_FIELDS = {
        # Heartbeat
        "alive", "uptime_s", "hal_platform", "reason",
        # Tick stats
        "tick_count", "last_tick_us", "mean_tick_us", "max_tick_us",
        "p50_tick_us", "p99_tick_us", "latency_p99_ms",
        # Cmd / fb
        "cmds_received", "cmds_dropped", "fb_published",
        # Watchdog
        "watchdog_trips", "watchdog_tripped",
        # WS relay
        "ws_relay_running", "ws_bound_port", "ws_client_connected",
        "ws_frames_in", "ws_frames_in_dropped", "ws_frames_out",
        "ws_decode_errors",
        # Host bench readiness / provenance
        "host_ready", "readiness_reason", "source_scope",
    }

    def test_schema_complete_while_stopped(self, client: TestClient) -> None:
        body = client.get("/api/bridge/status").json()
        missing = self.REQUIRED_FIELDS - set(body.keys())
        assert not missing, f"missing fields: {missing}"

    def test_schema_complete_while_running(self, client: TestClient) -> None:
        h = _login(client)
        client.post("/api/bridge/daemon/start", json={}, headers=h)
        body = client.get("/api/bridge/status").json()
        missing = self.REQUIRED_FIELDS - set(body.keys())
        assert not missing, f"missing fields: {missing}"

    def test_counters_non_negative(self, client: TestClient) -> None:
        h = _login(client)
        client.post("/api/bridge/daemon/start", json={}, headers=h)
        # Give the daemon a moment to execute a few ticks.
        time.sleep(0.05)
        body = client.get("/api/bridge/status").json()
        for k in ("tick_count", "cmds_received", "cmds_dropped",
                  "fb_published", "watchdog_trips",
                  "p50_tick_us", "p99_tick_us",
                  "mean_tick_us", "max_tick_us"):
            assert body[k] >= 0, f"{k} negative: {body[k]}"
        # p50 <= p99 (latency histogram monotonicity).
        assert body["p50_tick_us"] <= body["p99_tick_us"]

    def test_host_gate_requires_daemon_relay_client_and_clear_watchdog(self) -> None:
        ready, reason = bridge_service._host_readiness(
            alive=True,
            relay_running=True,
            client_connected=True,
            watchdog_tripped=False,
        )
        assert ready is True
        assert reason == "host bench path ready"

        scenarios = [
            (False, True, True, False, "daemon"),
            (True, False, True, False, "relay"),
            (True, True, False, False, "client"),
            (True, True, True, True, "watchdog"),
        ]
        for alive, relay, client, watchdog, token in scenarios:
            passed, why = bridge_service._host_readiness(
                alive=alive,
                relay_running=relay,
                client_connected=client,
                watchdog_tripped=watchdog,
            )
            assert passed is False
            assert token.lower() in why.lower()


# ---------------------------------------------------------------------------
# Watchdog telemetry surfaces
# ---------------------------------------------------------------------------


class TestWatchdogTelemetry:
    """Idle MockServoHal: watchdog trips while no commands arrive."""

    def test_no_trips_on_immediate_status_read(
        self, client: TestClient
    ) -> None:
        # Right after start, no time has elapsed → watchdog has not
        # tripped yet (timeout is 100 ms by default).
        h = _login(client)
        client.post("/api/bridge/daemon/start", json={}, headers=h)
        body = client.get("/api/bridge/status").json()
        assert body["watchdog_trips"] == 0
        assert body["watchdog_tripped"] is False

    def test_watchdog_trips_after_timeout_with_no_commands(
        self, client: TestClient
    ) -> None:
        # With no producer pushing commands, the watchdog must trip
        # within ~timeout (100 ms). We poll for up to 1 s.
        h = _login(client)
        client.post(
            "/api/bridge/daemon/start",
            json={"tick_period_us": 1000, "watchdog_timeout_ms": 20},
            headers=h,
        )

        deadline = time.monotonic() + 1.0
        tripped = False
        while time.monotonic() < deadline:
            body = client.get("/api/bridge/status").json()
            if body["watchdog_tripped"] or body["watchdog_trips"] > 0:
                tripped = True
                break
            time.sleep(0.02)
        assert tripped, "watchdog never tripped within 1 s"


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    """SR-BRIDGE-STATUS-003 — start/stop are idempotent."""

    def test_double_start_same_config_returns_200(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        r1 = client.post("/api/bridge/daemon/start", json={}, headers=h)
        assert r1.status_code == 200
        assert r1.json()["was_running"] is False

        r2 = client.post("/api/bridge/daemon/start", json={}, headers=h)
        assert r2.status_code == 200
        assert r2.json()["was_running"] is True
        # Daemon stayed alive across the no-op.
        assert r2.json()["status"]["alive"] is True

    def test_start_with_different_config_returns_409(
        self, client: TestClient
    ) -> None:
        h = _login(client)
        client.post(
            "/api/bridge/daemon/start",
            json={"tick_period_us": 1000, "watchdog_timeout_ms": 100},
            headers=h,
        )
        r = client.post(
            "/api/bridge/daemon/start",
            json={"tick_period_us": 500, "watchdog_timeout_ms": 100},
            headers=h,
        )
        assert r.status_code == 409, r.text

    def test_double_stop_is_safe(self, client: TestClient) -> None:
        h = _login(client)
        client.post("/api/bridge/daemon/start", json={}, headers=h)

        r1 = client.post("/api/bridge/daemon/stop", headers=h)
        assert r1.status_code == 200
        assert r1.json()["was_running"] is True

        r2 = client.post("/api/bridge/daemon/stop", headers=h)
        assert r2.status_code == 200
        assert r2.json()["was_running"] is False
        # Status remains stopped.
        assert r2.json()["status"]["alive"] is False


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------


class TestRbac:
    def test_status_is_public(self, client: TestClient) -> None:
        # No Authorization header — must still succeed (read-only telemetry).
        r = client.get("/api/bridge/status")
        assert r.status_code == 200

    def test_viewer_cannot_start(self, client: TestClient) -> None:
        h = _login(client, "viewer", "viewer")
        r = client.post("/api/bridge/daemon/start", json={}, headers=h)
        assert r.status_code == 403

    def test_unauthenticated_cannot_start(self, client: TestClient) -> None:
        r = client.post("/api/bridge/daemon/start", json={})
        assert r.status_code == 401

    def test_engineer_can_stop(self, client: TestClient) -> None:
        h = _login(client, "engineer", "engineer")
        # Start first so stop has a target. The start call also
        # confirms engineer role can start.
        client.post("/api/bridge/daemon/start", json={}, headers=h)
        r = client.post("/api/bridge/daemon/stop", headers=h)
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Backend-first invariant — audit before state mutation, even on failure
# ---------------------------------------------------------------------------


class TestBackendFirst:
    def test_audit_row_committed_for_409_conflict(
        self, client: TestClient
    ) -> None:
        # When the operator requests a reconfigure-while-running, the
        # request fails with 409 but the audit chain MUST still grow —
        # intent capture is the chain's primary purpose.
        h = _login(client)
        client.post(
            "/api/bridge/daemon/start",
            json={"tick_period_us": 1000, "watchdog_timeout_ms": 100},
            headers=h,
        )
        before_n = len(audit._ENTRIES)

        r = client.post(
            "/api/bridge/daemon/start",
            json={"tick_period_us": 500, "watchdog_timeout_ms": 100},
            headers=h,
        )
        assert r.status_code == 409
        # Exactly one new audit row (the failed start attempt).
        assert len(audit._ENTRIES) == before_n + 1
        last = audit._ENTRIES[-1]
        assert "bridge.daemon.start" in last.summary
        assert "tick_us=500" in last.summary
