"""GNC design-envelope run contract and flight-authority isolation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from m13_py.server.schemas import RunRequest, RunSnapshot


def _design_request(**updates: object) -> RunRequest:
    body: dict[str, object] = {
        "run_purpose": "gnc_design",
        "integration_frame": "flat_ned",
        "launch_pitch_deg": 34.0,
        "launch_altitude_m": 150.0,
        "target_pose": {
            "position_ned": [3500.0, 100.0, -20.0],
            "velocity_ned": [0.0, 0.0, 0.0],
        },
        "design_case": {
            "case_id": "pitch-34",
            "label": "Pitch 34 deg",
            "launch_pitch_deg": 34.0,
            "launch_altitude_m": 150.0,
            "target_position_ned": [3500.0, 100.0, -20.0],
        },
    }
    body.update(updates)
    return RunRequest.model_validate(body)


def test_design_case_is_bound_to_effective_plant_inputs() -> None:
    request = _design_request()
    assert request.launch_pitch_deg == request.design_case.launch_pitch_deg
    assert request.target_pose.position_ned == request.design_case.target_position_ned


def test_design_case_rejects_decorative_metadata_drift() -> None:
    with pytest.raises(
        ValidationError,
        match="must match effective RunRequest.launch_pitch_deg",
    ):
        _design_request(
            design_case={
                "case_id": "lying-label",
                "label": "Claims 35 but plant gets 34",
                "launch_pitch_deg": 35.0,
            }
        )


@pytest.mark.parametrize("purpose", ["gnc_design", "gnc_campaign", "gnc_robustness"])
def test_design_purpose_requires_design_case(purpose: str) -> None:
    with pytest.raises(ValidationError, match="requires design_case"):
        RunRequest(run_purpose=purpose, integration_frame="flat_ned")


def test_nominal_simulation_run_forbids_design_case() -> None:
    with pytest.raises(ValidationError, match="design_case is forbidden"):
        RunRequest(
            run_purpose="mission_simulation",
            integration_frame="flat_ned",
            launch_pitch_deg=34.0,
            design_case={
                "case_id": "wrong-purpose",
                "label": "Wrong purpose",
                "launch_pitch_deg": 34.0,
            },
        )


def test_fault_composition_is_explicit_robustness_not_nominal_design() -> None:
    with pytest.raises(
        ValidationError,
        match="must use run_purpose='gnc_robustness'",
    ):
        _design_request(
            actuator_faults={
                "servoStuck": {
                    "tStartS": 0.1,
                    "finIdx": 0,
                    "jamAngleRad": 0.1,
                }
            }
        )


def test_snapshot_marks_design_result_ineligible_for_flight_workflow() -> None:
    request = _design_request()
    case_json = request.design_case.model_dump(mode="json", exclude_none=True)
    case_hash = hashlib.sha256(
        json.dumps(case_json, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    snapshot = RunSnapshot(
        request_hash="0" * 64,
        run_purpose=request.run_purpose,
        design_case=request.design_case,
        design_case_hash=case_hash,
        flight_workflow_eligible=False,
        captured_at="2026-07-15T00:00:00Z",
        ground_surface_kind="flat_ned_pad_plane",
        gnc_execution={
            "closed_loop": False,
            "mode": "open_loop",
            "guidance_source": "none",
            "actuator_realization": {"status": "not_applicable"},
        },
    )
    assert snapshot.flight_workflow_eligible is False
    assert snapshot.design_case_hash == case_hash


def test_design_case_cannot_enter_active_flight_package_or_board_adapters() -> None:
    root = Path(__file__).resolve().parents[2]
    flight_authority_paths = (
        root / "py_glue/m13_py/server/flight_packages.py",
        root / "py_glue/m13_py/server/_flight_package_wire.py",
        root / "embedded/runtime/flight_package_semantic_adapter.cpp",
        root / "embedded/firmware/flight_bindings.cpp",
    )
    for path in flight_authority_paths:
        text = path.read_text(encoding="utf-8")
        assert "design_case" not in text
        assert "run_purpose" not in text
