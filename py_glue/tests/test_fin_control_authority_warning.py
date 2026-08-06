"""J-R7.CH7.13 — Rule #13/#16: a homing run on an airframe with NO live fin
control table cannot steer (inert fins → zero control moment → ballistic). The
fin-deflection CSV load failure used to degrade SILENTLY; this surfaces it.

Covers the collector logic + the live FastAPI wire (Rule #14 — no mock for the
aero/fin-table seam): a preset whose fin table loads (Qabthah1) emits NO
warning; a preset whose fin table is missing/malformed (aim120 has none;
an absent fin table emits the warning.

@req SR-GUI-WIRE-001 SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #16
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import collect_fin_control_authority_warnings
from m13_py.server.app import create_app

_RULE = "rule-16-no-fin-control-authority"


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _rules(j: Dict[str, Any]) -> List[str]:
    return [w["rule"] for w in j.get("warnings", [])]


def _payload(**ov: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 2.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "target_pose": {"position_ned": [200.0, 0.0, -300.0],
                        "velocity_ned": [0.0, 0.0, 0.0], "moving": False},
    }
    base.update(ov)
    return base


# ── Unit ────────────────────────────────────────────────────────────────────
class TestCollector:
    def test_homing_no_fin_authority_warns(self) -> None:
        ws = collect_fin_control_authority_warnings(
            guidance_backend="pn", target_present=True, fin_control_live=False)
        assert len(ws) == 1
        assert ws[0].rule == _RULE
        assert ws[0].severity == "warn"
        assert ws[0].details["reason"] == "no_fin_control_authority"

    def test_live_fins_silent(self) -> None:
        assert collect_fin_control_authority_warnings(
            guidance_backend="pn", target_present=True, fin_control_live=True) == []

    def test_no_target_silent(self) -> None:
        assert collect_fin_control_authority_warnings(
            guidance_backend="pn", target_present=False, fin_control_live=False) == []

    def test_none_backend_silent(self) -> None:
        assert collect_fin_control_authority_warnings(
            guidance_backend=None, target_present=True, fin_control_live=False) == []

    def test_non_target_seeking_silent(self) -> None:
        assert collect_fin_control_authority_warnings(
            guidance_backend="ballistic", target_present=True,
            fin_control_live=False) == []

    def test_apn_warns(self) -> None:
        ws = collect_fin_control_authority_warnings(
            guidance_backend="apn", target_present=True, fin_control_live=False)
        assert [w.rule for w in ws] == [_RULE]

    def test_determinism(self) -> None:
        kw = dict(guidance_backend="pn", target_present=True, fin_control_live=False)
        a = collect_fin_control_authority_warnings(**kw)
        b = collect_fin_control_authority_warnings(**kw)
        assert [w.model_dump() for w in a] == [w.model_dump() for w in b]


# ── Wire-level (Rule #14) ─────────────────────────────────────────────────────
class TestWire:
    def test_live_fin_preset_no_warning(self, client: TestClient) -> None:
        # Qabthah1's fin_deflection_coeffs.csv loads (Mach×delta) ⇒ live fins.
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert _RULE not in _rules(r.json())

    def test_missing_fin_table_preset_warns(self, client: TestClient) -> None:
        # rocket_tail_single_s has no fin_deflection_csv ⇒ inert fins ⇒ warning.
        r = client.post("/api/runs", json=_payload(preset="rocket_tail_single_s"))
        assert r.status_code == 200, r.text
        assert _RULE in _rules(r.json())

    def test_no_target_no_warning(self, client: TestClient) -> None:
        r = client.post("/api/runs",
                        json=_payload(preset="aim120_amraam_lite", target_pose=None))
        assert r.status_code == 200, r.text
        assert _RULE not in _rules(r.json())
