"""J-FRG-RUN-RESULT-IDENTITY-BINDING (Phase 3) — end-to-end app-level proof.

PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §5 Phase 3 (items #2/#4/#7),
§9 DoD ("separated mode regression يثبت عدم المساس" + "REST وWS يعيدان execution
manifest متطابقين"). Rule #53 (cross-protocol parity), Rule #36 (honest None),
Rule #73/#89 (execution-derived identity).

Unlike test_frg_execution_identity.py (which unit-tests the helper with fakes),
this drives the REAL /api/runs (REST) and /ws/telemetry (WS) endpoints:

  1. A separated run leaves ``frg_execution = None`` and still succeeds — the
     reserve identity never attaches to a non-reserve run, and the separated
     path is unaffected by this change.
  2. A fused_reserve run returns a populated ``frg_execution`` derived from the
     real ClosedLoopRunner trace (executed_mode='fused_reserve', direct fins).
  3. REST and WS return an IDENTICAL ``frg_execution`` block for the same input.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app

# Reuse the mission-reference fixtures that already drive a valid fused_reserve
# run end-to-end (sibling test module, importable under pytest prepend mode).
from test_frg_mission_reference_authority import (
    CASE_ID,
    GENERATION_HASH,
    MISSION_HASH,
    ROCKET_ID,
    SOURCE_HASH,
    _generated_reference,
    _runtime_tables,
)


def _binding_wire() -> dict:
    """camelCase reference-package binding as the /api/runs body expects it."""
    return {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": ROCKET_ID,
        "caseId": CASE_ID,
        "artifactSha256": GENERATION_HASH,
        "sourceArtifactSha256": SOURCE_HASH,
        "missionSolveRequestSha256": MISSION_HASH,
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": False,
        "appliedComponents": ["attitude_schedule", "lateral_reference"],
        "missingComponents": [],
    }


def _fused_body(tables: dict) -> dict:
    return {
        "preset": ROCKET_ID,
        "duration": 8.0,
        "dt": 0.02,
        "history_min_dt": 0.1,
        "integration_frame": "flat_ned",
        "launch_pitch_deg": 70.0,
        "launch_heading_deg": 67.0,
        "gnc_mode": "fused_reserve",
        "navigation_backend": "truth",
        "guidance_reference_package": _binding_wire(),
        "frg_params": tables,
        "target_pose": {
            "position_ned": [50_000.0, 0.0, 0.0],
            "velocity_ned": [0.0, 0.0, 0.0],
        },
    }


def _patch_reference(monkeypatch: pytest.MonkeyPatch, tables: dict) -> None:
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(tables),
    )


# --------------------------------------------------------------------------
# 1. Separated regression — the reserve identity never attaches.
# --------------------------------------------------------------------------
def test_separated_run_has_no_frg_execution() -> None:
    resp = TestClient(create_app(), raise_server_exceptions=False).post(
        "/api/runs",
        json={
            "preset": "Qabthah1",
            "duration": 5.0,
            "dt": 0.01,
            "integration_frame": "flat_ned",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["frg_execution"] is None


# --------------------------------------------------------------------------
# 2. Fused_reserve run — identity populated from the real runner trace.
# --------------------------------------------------------------------------
def test_fused_reserve_run_populates_execution_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    _patch_reference(monkeypatch, tables)
    resp = TestClient(create_app(), raise_server_exceptions=False).post(
        "/api/runs", json=_fused_body(tables)
    )
    assert resp.status_code == 200, resp.text
    fe = resp.json()["frg_execution"]
    assert fe is not None
    assert fe["requested_mode"] == "fused_reserve"
    assert fe["executed_mode"] == "fused_reserve"
    assert fe["topology"] == "FusedDirectFin"
    assert fe["authority_owner"] == "fused_gnc_core"
    assert fe["has_fin_cmd_direct"] is True
    assert fe["verified_from_trace"] is True
    assert fe["direct_fin_sample_count"] > 0
    assert fe["gnc_sample_count"] >= fe["direct_fin_sample_count"]
    assert len(fe["frg_config_hash"]) == 64
    # The adopted reference artifact identity is echoed from the run.
    assert fe["reference_package_artifact_sha256"] == GENERATION_HASH
    # §4.4 — read back from the REAL executed FusedGnc instance, not the request.
    assert fe["core_name"] == "fused-reserve"
    assert fe["core_output_domain"] == "DirectFin"
    assert fe["core_output_composition"] == "Single"
    assert fe["core_contract_verified"] is True


# --------------------------------------------------------------------------
# 3. REST↔WS cross-protocol parity (Rule #53) on the same input.
# --------------------------------------------------------------------------
def test_rest_ws_frg_execution_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    tables = _runtime_tables()
    _patch_reference(monkeypatch, tables)
    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)
    body = _fused_body(tables)

    rest = client.post("/api/runs", json=body)
    assert rest.status_code == 200, rest.text
    rest_fe = rest.json()["frg_execution"]
    assert rest_fe is not None
    assert rest_fe["executed_mode"] == "fused_reserve"

    ws_fe = None
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.send_json({"type": "start", **body})
        while True:
            msg = ws.receive_json()
            if msg.get("type") == "done":
                ws_fe = msg["data"]["frg_execution"]
                break
            if msg.get("type") == "error":
                pytest.fail(f"WS errored before done: {msg!r}")

    assert ws_fe == rest_fe
