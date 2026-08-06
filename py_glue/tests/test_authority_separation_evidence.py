"""Authority-separation evidence for the design -> board boundary.

The current contract has one active qualified package and two pending future
authorities:

* qualified GNC reaches the board through FlightGncPackage;
* FlightExecution v2 is historical and rejected before release/board activation;
* the replacement operational-mission authority will be owned by the ground
  station, but no OperationalMission/JOMS package reaches the board in Phase 0B.

Raw vehicle design and SimulationScenario authoring objects are not board
payloads.  These assertions intentionally avoid historical catalog counts or
retired Mission/Params/Lock implementation details.

@req SR-DOC-AUTHORITY-SEPARATION-001
"""
from __future__ import annotations

from pathlib import Path

from m13_py.server import flight_packages, hardware_configurations
from m13_py.server import operational_missions
from m13_py.server.app import app


REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DOC = REPO_ROOT / "docs" / "system" / "AUTHORITY_SEPARATION.md"
ADR = (
    REPO_ROOT
    / "docs"
    / "system"
    / "adr"
    / "R7-005-authority-separated-flight-packages.md"
)


def _fields(model: type) -> set[str]:
    return set(model.model_fields)


def test_authority_contract_is_current_and_points_to_r7_005() -> None:
    text = CONTRACT_DOC.read_text(encoding="utf-8")
    assert "R7-005-authority-separated-flight-packages.md" in text
    assert "FlightGncPackage" in text
    assert "replacement OperationalMission contract" in text
    assert "[PENDING; no current transfer]" in text
    assert "ground station" in text


def test_r7_005_records_the_execution_containment_amendment() -> None:
    text = ADR.read_text(encoding="utf-8")
    status = text.split("## Context", maxsplit=1)[0]
    assert "## Status" in status
    assert "ACCEPTED WITH AMENDMENT" in status
    assert "historical/read-only" in status
    assert "supersedes R7-001, R7-003, and R7-004" in status


def test_flight_gnc_package_is_a_real_board_configuration_payload() -> None:
    fields = _fields(flight_packages.FlightGncPackage)
    assert {
        "navigation_id",
        "guidance_program",
        "control_id",
        "allocation_id",
        "runtime_parameters",
        "scheduler_rates",
        "sensor_acceptance_matrix",
    } <= fields
    assert fields.isdisjoint(
        {
            "launch_site",
            "target",
            "waypoints",
            "launch_window_start",
            "events",
            "operational_mission_id",
            "board_profiles",
            "compatible_firmware_hashes",
            "design_evidence_hash",
            "vehicle_design_hash",
        }
    )


def test_execution_v2_model_is_retained_only_for_historical_records() -> None:
    fields = _fields(flight_packages.FlightExecutionPackage)
    assert {"flight_gnc_package_hash", "hardware_configuration_hash"} <= fields
    assert flight_packages.FlightExecutionPackage.model_fields[
        "hardware_configuration_hash"
    ].default is None
    assert fields.isdisjoint({"target", "launch_site", "waypoints"})
    server_source = (
        REPO_ROOT / "py_glue" / "m13_py" / "server" / "flight_packages.py"
    ).read_text(encoding="utf-8")
    containment_source = (
        REPO_ROOT
        / "py_glue"
        / "m13_py"
        / "server"
        / "_flight_execution_containment.py"
    ).read_text(encoding="utf-8")
    assert "reject_flight_execution_v2" in server_source
    assert "flight_execution_v2_contained" in containment_source


def test_hardware_identity_does_not_own_gnc_selection() -> None:
    fields = _fields(hardware_configurations.HardwareIdentityBinding)
    assert fields == {"vehicle_id", "vehicle_signed_hash"}
    assert fields.isdisjoint({"gnc_config_id", "gnc_signed_hash"})


def test_operational_mission_v1_is_archive_shape_not_current_board_authority() -> None:
    fields = _fields(operational_missions.OperationalMissionPackage)
    assert {
        "flight_release_hash",
        "flight_gnc_package_hash",
        "flight_execution_package_hash",
        "launch_site",
        "target",
        "events",
    } <= fields
    assert fields.isdisjoint(
        {
            "runtime_parameters",
            "navigation_id",
            "control_id",
            "allocation_id",
            "hardware_configuration_hash",
        }
    )
    source = (
        REPO_ROOT
        / "py_glue"
        / "m13_py"
        / "server"
        / "operational_missions.py"
    ).read_text(encoding="utf-8")
    assert 'Literal["m13.operational-mission-package.v1"]' in source
    assert 'reject_flight_execution_v2("operational_mission_create")' in source
    assert 'reject_flight_execution_v2("operational_mission_commit")' in source


def test_ground_and_flight_authorities_have_distinct_api_roots() -> None:
    paths = {route.path for route in app.routes}
    assert "/api/flight-packages/gnc/compile" in paths
    assert "/api/flight-packages/execution/compile" in paths
    assert "/api/flight-packages/execution/authoring-status" in paths
    assert "/api/flight-packages/releases" in paths
    assert "/api/gcs/operational-missions" in paths
    assert "/api/missions/{mission_id}/lock" not in paths


def test_board_adapter_consumes_packages_without_retired_aggregates() -> None:
    adapter = (
        REPO_ROOT / "embedded" / "runtime" / "flight_package_semantic_adapter.cpp"
    ).read_text(encoding="utf-8")
    bindings = (
        REPO_ROOT / "embedded" / "firmware" / "flight_bindings.cpp"
    ).read_text(encoding="utf-8")
    assert "m13.flight-gnc-package.v1" in adapter
    assert "m13.flight-execution-package.v2" in adapter
    assert "FlightPackageSemanticStatus::ContainedSchema" in adapter
    assert "flight_execution_v2_contained" in adapter
    assert "m13.operational-mission-package.v1" not in adapter
    assert "JOMS" not in adapter
    assert "OperationalMissionDualSlot" not in bindings
    assert "FlightGncPackage" in bindings
    for retired in (
        "MissionFileLoader",
        "ParamsLoader",
        "build_legacy_sandbox_flight_bindings",
    ):
        assert retired not in adapter
        assert retired not in bindings
