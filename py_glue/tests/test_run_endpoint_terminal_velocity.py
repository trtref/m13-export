"""R7.PAGE29-REACH (Rule #16 F12) — wire-level regression: the Stage 2.9
"Terminal velocity ≥" success criterion reaches the run as
``RunResponse.success`` instead of dying in ``SimulationScenarioDraft.success``.

Page 2.9 (Success) authored 13 fields; the deep inspection found 11 had
NO runtime consumer AND no registry entry (F12). ``minTerminalVelocity_mps`` is
now WIRED as a backend-computed acceptance gate:

  * ``RunRequest.min_terminal_velocity_mps`` (> 0 ⇒ active gate).
  * ``app.py`` computes the achieved terminal speed = ‖vel_ned‖ at the final
    simulated state (ground impact / end of run) — a real value from the same
    history the response carries, never fabricated (Rule #36).
  * ``RunResponse.success`` (SuccessReport) echoes the threshold + achieved
    speed + ``terminal_velocity_met`` PASS/FAIL.
  * Provenance (Rule #36): ``success`` is None when no threshold (or 0) was
    requested; ``terminal_velocity_met`` is None when no finite speed exists.
  * Informational gate (parity with miss.hit / tof_met): it does NOT change the
    run or its signable verdict status.

Proven through the live FastAPI TestClient (Rule #14 wire-level — no mocks for
the schema seam). The gate is target-INDEPENDENT (a pure ballistic test mission
with a "none" target still gets a terminal-speed verdict), so the payloads here
carry no engagement target.

@req Rule #14 Rule #16 Rule #36
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    """An open-loop ballistic run that returns to ground (so the final state is
    a real moving descent — a deterministic, non-zero terminal speed; Rule #20).
    No target → exercises the gate's target-independence."""
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 120.0,
        "stop_on_ground_impact": True,
        "mission_type": "ballistic",
    }
    base.update(overrides)
    return base


class TestTerminalVelocityGate:
    def test_no_threshold_means_no_success_block(self, client: TestClient) -> None:
        """No min_terminal_velocity_mps ⇒ success is None (Rule #36 — the UI
        renders "—", never a fabricated verdict)."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert r.json().get("success") is None

    def test_zero_threshold_is_no_gate(self, client: TestClient) -> None:
        """0 ⇒ inactive (mirrors the > 0 convention) ⇒ success stays None."""
        r = client.post("/api/runs", json=_payload(min_terminal_velocity_mps=0.0))
        assert r.status_code == 200, r.text
        assert r.json().get("success") is None

    def test_low_threshold_is_met(self, client: TestClient) -> None:
        """A 1 mm/s floor ⇒ the real descent speed clears it ⇒ PASS, and the
        achieved speed echoes a finite, positive, measured value (Rule #36)."""
        r = client.post("/api/runs", json=_payload(min_terminal_velocity_mps=0.001))
        assert r.status_code == 200, r.text
        success = r.json().get("success")
        assert success is not None, "a requested threshold must report success"
        assert success["min_terminal_velocity_mps"] == pytest.approx(0.001)
        achieved = success["terminal_velocity_mps"]
        assert achieved is not None
        assert achieved > 0.0
        assert success["terminal_velocity_met"] is True
        assert achieved >= 0.001

    def test_high_threshold_is_not_met(self, client: TestClient) -> None:
        """A 100 km/s floor is physically unreachable ⇒ FAIL (the achieved
        terminal speed is real, the verdict is honest)."""
        r = client.post(
            "/api/runs", json=_payload(min_terminal_velocity_mps=100000.0)
        )
        assert r.status_code == 200, r.text
        success = r.json()["success"]
        assert success["min_terminal_velocity_mps"] == pytest.approx(100000.0)
        assert success["terminal_velocity_met"] is False
        # The verdict was evaluated against a real terminal speed, not fabricated.
        assert success["terminal_velocity_mps"] is not None
        assert success["terminal_velocity_mps"] < 100000.0

    def test_negative_threshold_rejected(self, client: TestClient) -> None:
        """min_terminal_velocity_mps < 0 is a schema violation (ge=0)."""
        r = client.post(
            "/api/runs", json=_payload(min_terminal_velocity_mps=-1.0)
        )
        assert r.status_code == 422, r.text

    def test_gate_is_target_independent(self, client: TestClient) -> None:
        """Unlike the miss gates, the terminal-speed gate needs no engagement
        target — a pure ballistic test mission still gets a verdict."""
        r = client.post("/api/runs", json=_payload(min_terminal_velocity_mps=0.001))
        assert r.status_code == 200, r.text
        body = r.json()
        # No target ⇒ no miss block, but the success block is still present.
        assert body.get("miss") is None
        assert body.get("success") is not None

    def test_does_not_break_signable_verdict_status(self, client: TestClient) -> None:
        """A FAILED terminal-speed gate is informational — the run still
        completes normally; this acceptance KPI only grades the result,
        mirroring miss.hit / tof_met."""
        r = client.post(
            "/api/runs", json=_payload(min_terminal_velocity_mps=100000.0)
        )
        assert r.status_code == 200, r.text
        body = r.json()
        # The run produced a full history + envelope despite the gate FAIL.
        assert body["steps"] > 0
        assert body["success"]["terminal_velocity_met"] is False
