"""J-FRG-INTERNAL-STAGE-ORDER (§0.5b FRG-STAGE-ORDER-001 / G4c) — E2E proof.

Drives a real fused_reserve run through /api/runs, then proves the executed
ClosedLoopRunner trace satisfies the bound
Navigation → Guidance → Control → Allocator/Output → Actuator order: the carrier
``fin_cmd_direct`` is the inverse-mix allocation of the control stage's
``virtual_fin_cmd``, so allocation runs AFTER control and owns the surfaces —
refuting the G4c "the direct-fin carrier makes Guidance look like the fin owner"
concern from the REAL executed core (no rebuild).
"""
import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server.frg_stage_order import verify_stage_order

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


def test_real_fused_run_satisfies_internal_stage_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(tables),
    )
    resp = TestClient(create_app(), raise_server_exceptions=False).post(
        "/api/runs", json=_fused_body(tables)
    )
    assert resp.status_code == 200, resp.text
    trace = resp.json().get("gnc_trace")
    assert trace, "a fused_reserve run must expose the closed-loop GNC trace"

    report = verify_stage_order(trace)
    assert report.allocation_verified is True
    assert report.allocation_witness_ticks >= 1
    assert report.armed_ticks >= 1
    assert report.control_present is True
    assert report.actuator_present is True
