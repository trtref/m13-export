"""J-R7.31.35 Gap F — wire-level contracts for the stabilization-physics-gap
warning collector (Rule #16 + Rule #34 honest disclosure).

Pre-closure the ``tvc`` and ``rcs`` stabilization modes were accepted on
the wire and stored in the C++ ``Simulator::stabilization_mode()`` enum,
but no physics model was attached for either mode and the operator
received ZERO feedback about the gap — the trajectory was identical to
``fin`` mode with no visible indication that gimbal / RCS physics was
absent. The Page 1.7 banner (line 853-862) documented this locally, but
a direct-API caller (curl, pybind, fleet scripts) bypassed the banner
and had no way to know the sim was not modelling their declared mode.

Post-closure, the server emits a ``rule-16-stabilization-physics-gap``
``info``-severity warning for ``tvc`` and ``rcs`` modes. The Stage 4
``RunWarningsBanner`` renders it so the operator can self-diagnose in-
flow (sandbox-style, non-blocking).

Test coverage mirrors the ``test_stage_fin_count_warning.py`` pattern:

  * Collector unit tests — fin/spin silent, tvc emits, rcs emits, both
    carry the expected structured payload.
  * Wire-level tests — FastAPI TestClient round-trip confirms the
    warning surfaces in ``RunResponse.warnings[]`` for direct-API callers.
  * Determinism — same input twice produces the same warning list.

@req SR-AER-SPIN-005 SR-DSN-SANDBOX-WARN-004 Rule #16 + Rule #34
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_stabilization_physics_gap_warnings,
)
from m13_py.server.app import create_app


# ── Collector unit tests ──────────────────────────────────────────────

class TestCollectorSilent:
    """fin and spin modes must produce ZERO warnings (physics fully wired)."""

    def test_fin_silent(self) -> None:
        out = collect_stabilization_physics_gap_warnings(stabilization_mode="fin")
        assert out == []

    def test_spin_silent(self) -> None:
        out = collect_stabilization_physics_gap_warnings(stabilization_mode="spin")
        assert out == []


class TestCollectorTvc:
    """tvc mode must emit one info-severity warning naming the gap."""

    def test_tvc_emits_one_warning(self) -> None:
        out = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")
        assert len(out) == 1

    def test_tvc_severity_is_info(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")[0]
        assert w.severity == "info"

    def test_tvc_rule_id(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")[0]
        assert w.rule == "rule-16-stabilization-physics-gap"

    def test_tvc_details_reason(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")[0]
        assert w.details["reason"] == "stabilization_physics_gap"
        assert w.details["mode"] == "tvc"

    def test_tvc_details_mock_debt_pointer(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")[0]
        assert w.details["mock_debt_id"] == "tvc-rcs-stabilization-physics-gap"

    def test_tvc_message_names_gimbal(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")[0]
        assert "gimbal" in w.message.lower()


class TestCollectorRcs:
    """rcs mode must emit one info-severity warning naming the gap."""

    def test_rcs_emits_one_warning(self) -> None:
        out = collect_stabilization_physics_gap_warnings(stabilization_mode="rcs")
        assert len(out) == 1

    def test_rcs_severity_is_info(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="rcs")[0]
        assert w.severity == "info"

    def test_rcs_rule_id(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="rcs")[0]
        assert w.rule == "rule-16-stabilization-physics-gap"

    def test_rcs_details_mode(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="rcs")[0]
        assert w.details["mode"] == "rcs"

    def test_rcs_message_names_cold_gas(self) -> None:
        w = collect_stabilization_physics_gap_warnings(stabilization_mode="rcs")[0]
        assert "coldgasrcsmodel" in w.message.lower() or "rcs" in w.message.lower()


class TestCollectorDeterminism:
    """Same input twice must produce the same warning list (Rule #20)."""

    def test_determinism(self) -> None:
        a = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")
        b = collect_stabilization_physics_gap_warnings(stabilization_mode="tvc")
        assert len(a) == len(b)
        assert a[0].rule == b[0].rule
        assert a[0].severity == b[0].severity
        assert a[0].message == b[0].message
        assert a[0].details == b[0].details


class TestCollectorUnknownMode:
    """Unknown mode must produce ZERO warnings (defensive, not crash)."""

    def test_unknown_returns_empty(self) -> None:
        out = collect_stabilization_physics_gap_warnings(stabilization_mode="jetpack")
        assert out == []


# ── Wire-level tests (FastAPI TestClient round-trip) ──────────────────

@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _baseline(mode: str = "fin") -> dict:
    return {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
        "stabilization_mode": mode,
    }


class TestWireLevel:
    """Confirm the warning surfaces in RunResponse.warnings[] via /api/runs."""

    def test_fin_mode_no_gap_warning(self, client: TestClient) -> None:
        resp = client.post("/api/runs", json=_baseline("fin"))
        assert resp.status_code == 200
        warnings = resp.json().get("warnings", [])
        gap_warnings = [
            w for w in warnings
            if w.get("rule") == "rule-16-stabilization-physics-gap"
        ]
        assert len(gap_warnings) == 0

    def test_spin_mode_no_gap_warning(self, client: TestClient) -> None:
        resp = client.post("/api/runs", json=_baseline("spin"))
        assert resp.status_code == 200
        warnings = resp.json().get("warnings", [])
        gap_warnings = [
            w for w in warnings
            if w.get("rule") == "rule-16-stabilization-physics-gap"
        ]
        assert len(gap_warnings) == 0

    def test_tvc_mode_emits_gap_warning(self, client: TestClient) -> None:
        resp = client.post("/api/runs", json=_baseline("tvc"))
        assert resp.status_code == 200
        warnings = resp.json().get("warnings", [])
        gap_warnings = [
            w for w in warnings
            if w.get("rule") == "rule-16-stabilization-physics-gap"
        ]
        assert len(gap_warnings) == 1
        assert gap_warnings[0]["severity"] == "info"
        assert gap_warnings[0]["details"]["mode"] == "tvc"

    def test_rcs_mode_emits_gap_warning(self, client: TestClient) -> None:
        resp = client.post("/api/runs", json=_baseline("rcs"))
        assert resp.status_code == 200
        warnings = resp.json().get("warnings", [])
        gap_warnings = [
            w for w in warnings
            if w.get("rule") == "rule-16-stabilization-physics-gap"
        ]
        assert len(gap_warnings) == 1
        assert gap_warnings[0]["severity"] == "info"
        assert gap_warnings[0]["details"]["mode"] == "rcs"

    def test_gap_warning_does_not_block_run(self, client: TestClient) -> None:
        """The run MUST succeed (200) even when the warning fires — the
        trajectory is valid under fin physics; the gap is informational."""
        resp = client.post("/api/runs", json=_baseline("tvc"))
        assert resp.status_code == 200
        data = resp.json()
        assert data["steps"] > 0
        assert len(data["history"]) > 0

    def test_determinism_wire(self, client: TestClient) -> None:
        """Same request twice → same warnings (Rule #20)."""
        body = _baseline("rcs")
        r1 = client.post("/api/runs", json=body)
        r2 = client.post("/api/runs", json=body)
        w1 = [w for w in r1.json()["warnings"] if w["rule"] == "rule-16-stabilization-physics-gap"]
        w2 = [w for w in r2.json()["warnings"] if w["rule"] == "rule-16-stabilization-physics-gap"]
        assert w1 == w2
