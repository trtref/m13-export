"""R5.14 — WS endpoint contract tests for ``/api/awareness/ws``.

Locks the wire shape of the live recommendation stream that the
cockpit's ``useAwarenessStore.ts`` subscribes to.

Coverage
--------

  * Missing / invalid bearer token → close code 4401.
  * Valid token → initial handshake frame (empty recs + null severity + tick=0).
  * Valid context → one frame per submitted MissionContext.
  * Multi-rule context → all rules fire, sorted critical→warning→info,
    ``overall_severity`` = highest severity in the list.
  * Empty / nominal context → ``overall_severity = None``.
  * Malformed payload (missing ``state``) → ``{"type": "error", ...}``
    frame, connection stays open, next valid payload still works.
  * Repeated submissions → ``tick`` advances monotonically.
  * Server-computed ``overall_severity`` matches TS ``dominantSeverity``
    (critical > warning > info) for every covered case.

@req SR-AWARE-WS-001
@req SR-AWARE-WS-002
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator

import pytest

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from m13_py.server import auth, create_app  # noqa: E402
from m13_py.server import mission_awareness as ma  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _ensure_test_users() -> Iterator[None]:
    auth._USERS["fd"] = auth._hash("fd")  # noqa: SLF001
    auth._ROLES["fd"] = ["flight_director", "approver", "engineer", "viewer"]
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": "fd", "password": "fd"},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _baseline_state(**overrides: Any) -> Dict[str, Any]:
    """Nominal state snapshot — no rules fire by default."""
    base = {
        "pos_ned_m":     {"x": 0.0, "y": 0.0, "z": -10_000.0},
        "vel_ned_mps":   {"x": 200.0, "y": 0.0, "z": -50.0},
        "altitude_m":    10_000.0,
        "mach":          1.5,
        "speed_mps":     500.0,
        "accel_body_g":  3.0,
        "mass_kg":       50.0,
        "fuel_remaining_pct": 60.0,
    }
    base.update(overrides)
    return base


def _nominal_context(**overrides: Any) -> Dict[str, Any]:
    return {"state": _baseline_state(**overrides)}


# ---------------------------------------------------------------------------
# Auth gate
# ---------------------------------------------------------------------------

class TestAuth:
    def test_no_token_closes_4401(self, client: TestClient) -> None:
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect("/api/awareness/ws") as ws:
                ws.receive_json()
        assert excinfo.value.code == 4401

    def test_invalid_token_closes_4401(self, client: TestClient) -> None:
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect(
                "/api/awareness/ws?token=garbage.not-a-token"
            ) as ws:
                ws.receive_json()
        assert excinfo.value.code == 4401

    def test_valid_token_opens_and_handshakes(self, client: TestClient) -> None:
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            hi = ws.receive_json()
            assert hi["type"] == "recommendations"
            assert hi["recommendations"] == []
            assert hi["overall_severity"] is None
            assert hi["tick"] == 0


# ---------------------------------------------------------------------------
# Happy path — nominal + critical + warning + info
# ---------------------------------------------------------------------------

class TestHappyPath:
    def test_nominal_context_returns_empty_recommendations(
        self, client: TestClient,
    ) -> None:
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()  # handshake
            ws.send_json(_nominal_context())
            frame = ws.receive_json()
            assert frame["type"] == "recommendations"
            assert frame["recommendations"] == []
            assert frame["overall_severity"] is None
            assert frame["tick"] == 1

    def test_critical_context_fires_R001(self, client: TestClient) -> None:
        """Altitude > envelope_max → R-001 (critical)."""
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()
            ws.send_json({
                "state": _baseline_state(altitude_m=100_000.0),
                "envelope": {"altitude_max_m": 80_000.0},
            })
            frame = ws.receive_json()
            assert frame["overall_severity"] == "critical"
            assert any(
                r["rule_id"] == "R-001" and r["severity"] == "critical"
                for r in frame["recommendations"]
            )

    def test_warning_context_fires_R006(self, client: TestClient) -> None:
        """accel_body_g > envelope_max → R-006 (warning)."""
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()
            ws.send_json({
                "state": _baseline_state(accel_body_g=15.0),
                "envelope": {"accel_max_g": 12.0},
            })
            frame = ws.receive_json()
            assert frame["overall_severity"] == "warning"
            ids = [r["rule_id"] for r in frame["recommendations"]]
            assert "R-006" in ids

    def test_info_context_fires_R004(self, client: TestClient) -> None:
        """Controller fault + backup available → R-004 (info)."""
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()
            ws.send_json({
                "state": _baseline_state(),
                "fdir_active_faults": ["CONTROLLER_DEGRADED"],
                "backup_controller_available": True,
            })
            frame = ws.receive_json()
            assert frame["overall_severity"] == "info"
            assert any(r["rule_id"] == "R-004"
                       for r in frame["recommendations"])

    def test_multi_rule_sorted_critical_first(
        self, client: TestClient,
    ) -> None:
        """Critical + warning + info simultaneously → all 3 in one
        frame, sorted critical→warning→info; overall = critical."""
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()
            ws.send_json({
                "state": _baseline_state(
                    altitude_m=100_000.0,    # R-001 critical
                    accel_body_g=15.0,       # R-006 warning
                ),
                "envelope": {
                    "altitude_max_m": 80_000.0,
                    "accel_max_g":     12.0,
                },
                "fdir_active_faults": ["CONTROLLER_DEGRADED"],  # R-004 info
                "backup_controller_available": True,
            })
            frame = ws.receive_json()
            sevs = [r["severity"] for r in frame["recommendations"]]
            assert sevs.count("critical") >= 1
            assert sevs.count("warning") >= 1
            assert sevs.count("info") >= 1
            # Sorted: critical-first invariant.
            assert sevs[0] == "critical"
            # Overall = highest = critical.
            assert frame["overall_severity"] == "critical"


# ---------------------------------------------------------------------------
# Tick monotonicity
# ---------------------------------------------------------------------------

class TestTickMonotonicity:
    def test_ticks_advance_per_frame(self, client: TestClient) -> None:
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            hi = ws.receive_json()
            assert hi["tick"] == 0
            for expected_tick in range(1, 6):
                ws.send_json(_nominal_context())
                frame = ws.receive_json()
                assert frame["tick"] == expected_tick


# ---------------------------------------------------------------------------
# Error recovery
# ---------------------------------------------------------------------------

class TestErrorRecovery:
    def test_malformed_payload_returns_error_keeps_connection_open(
        self, client: TestClient,
    ) -> None:
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()  # handshake
            ws.send_json({"this_is_not": "a context"})
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "detail" in err
            assert err["tick"] == 1

            # Connection still open — send a valid context next.
            ws.send_json(_nominal_context())
            ok = ws.receive_json()
            assert ok["type"] == "recommendations"
            assert ok["tick"] == 2

    def test_missing_state_field_returns_error_with_loc(
        self, client: TestClient,
    ) -> None:
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()
            ws.send_json({"envelope": {"altitude_max_m": 50_000.0}})
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "state" in err.get("loc", [])


# ---------------------------------------------------------------------------
# Server-side overall_severity matches the TS dominantSeverity helper
# ---------------------------------------------------------------------------

class TestDominantSeverityServerSide:
    """The WS frame's ``overall_severity`` is the dominantSeverity of
    the embedded list. Lock that invariant so the cockpit can stop
    re-computing client-side (Backend-First helper)."""

    def test_empty_list_yields_none(self) -> None:
        assert ma.dominant_severity([]) is None

    def test_picks_critical_when_present(self) -> None:
        recs = [
            ma.Recommendation(rule_id="R-A", severity="warning",
                              title="t", rationale="r"),
            ma.Recommendation(rule_id="R-B", severity="critical",
                              title="t", rationale="r"),
            ma.Recommendation(rule_id="R-C", severity="info",
                              title="t", rationale="r"),
        ]
        assert ma.dominant_severity(recs) == "critical"

    def test_falls_back_to_warning_then_info(self) -> None:
        recs_w = [ma.Recommendation(rule_id="R", severity="info",
                                    title="t", rationale="r"),
                  ma.Recommendation(rule_id="R", severity="warning",
                                    title="t", rationale="r")]
        assert ma.dominant_severity(recs_w) == "warning"
        recs_i = [ma.Recommendation(rule_id="R", severity="info",
                                    title="t", rationale="r")]
        assert ma.dominant_severity(recs_i) == "info"

    def test_ws_frame_overall_severity_matches_helper(
        self, client: TestClient,
    ) -> None:
        """Whatever ``dominant_severity()`` decides must be exactly
        what the WS frame advertises — single source of truth."""
        tok = _login(client)
        with client.websocket_connect(
            f"/api/awareness/ws?token={tok}"
        ) as ws:
            ws.receive_json()
            ws.send_json({
                "state": _baseline_state(altitude_m=100_000.0),
                "envelope": {"altitude_max_m": 80_000.0},
            })
            frame = ws.receive_json()
            recs = [ma.Recommendation(**r) for r in frame["recommendations"]]
            expected = ma.dominant_severity(recs)
            assert frame["overall_severity"] == (
                None if expected is None else str(expected)
            )
