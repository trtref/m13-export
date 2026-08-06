"""Phase-1 FlightEventPlan contract tests."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.flight_event_plans import (
    BOARD_EVENT_BINDING_SCHEMA_VERSION,
    FLIGHT_EVENT_PLAN_SCHEMA_VERSION,
    RETIRED_EXECUTION_SCHEMA_VERSION,
    canonical_flight_event_plan_bytes,
    find_forbidden_authority_fields,
    validate_flight_event_plan,
)


def _valid_plan() -> dict:
    return {
        "schema_version": FLIGHT_EVENT_PLAN_SCHEMA_VERSION,
        "plan_id": "mex397-events-v1",
        "reviewed_with_flight_gnc_package_id": "gnc.pkg.001",
        "events": [
            {
                "event_id": "ignite_booster",
                "event_type": "ignite_stage",
                "logical_capability_id": "stage0.ignite",
                "predicates": [
                    {
                        "kind": "operator_release",
                        "producer": "operations_gcs",
                        "release": "pre_t0_event_authorized",
                    },
                    {
                        "kind": "flight_phase_entered",
                        "producer": "flight_phase_manager",
                        "phase": "armed",
                        "dwell_s": 0.0,
                    },
                ],
                "timeout_s": 2.0,
                "acknowledgement": "required",
                "refusal_policy": "fail_closed",
                "one_shot": True,
            },
            {
                "event_id": "separate_stage0",
                "event_type": "separate_stage",
                "logical_capability_id": "stage0.separate",
                "predicates": [
                    {
                        "kind": "flight_phase_entered",
                        "producer": "flight_phase_manager",
                        "phase": "coast",
                        "dwell_s": 0.05,
                    },
                    {
                        "kind": "elapsed_since_event",
                        "producer": "event_coordinator",
                        "event_id": "ignite_booster",
                        "min_elapsed_s": 0.5,
                    },
                ],
                "depends_on": ["ignite_booster"],
                "timeout_s": 1.5,
                "max_attempts": 1,
                "acknowledgement": "required",
                "refusal_policy": "fail_closed",
                "one_shot": True,
                "parameter_bounds": [
                    {
                        "parameter_id": "separation_time_s",
                        "unit": "s",
                        "min_value": 0.0,
                        "max_value": 5.0,
                    }
                ],
            },
        ],
    }


def test_valid_logical_event_plan_accepts_no_board_or_vehicle_authority() -> None:
    plan = validate_flight_event_plan(_valid_plan())
    assert plan.schema_version == FLIGHT_EVENT_PLAN_SCHEMA_VERSION
    assert plan.events[1].depends_on == ["ignite_booster"]
    assert plan.events[1].predicates[0].producer == "flight_phase_manager"
    assert BOARD_EVENT_BINDING_SCHEMA_VERSION == "m13.board-event-binding-package.v1"


@pytest.mark.parametrize(
    "field,value",
    [
        ("board_id", "pixhawk-6x"),
        ("boardProfile", "pixhawk-6x"),
        ("hal_endpoint", "endpoint/pyro/a"),
        ("pyroChannel", 3),
        ("firmware_sha256", "a" * 64),
        ("hardware_configuration_id", "hw-1"),
    ],
)
def test_rejects_hardware_and_firmware_authority_fields(field: str, value: object) -> None:
    payload = _valid_plan()
    payload["events"][0][field] = value
    with pytest.raises(ValueError, match="forbidden .* fields"):
        validate_flight_event_plan(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("vehicle_id", "rocket_canard_warhead_mex397"),
        ("simulationScenarioId", "scenario-1"),
        ("target", {"lat": 0.0, "lon": 0.0}),
        ("waypoints", [{"lat": 0.0, "lon": 0.0}]),
        ("stage_burnout_times_s", [4.8]),
        ("qualified_envelope", {"mach_min": 0.0}),
    ],
)
def test_rejects_vehicle_mission_and_simulation_authority_fields(
    field: str,
    value: object,
) -> None:
    payload = _valid_plan()
    payload[field] = value
    with pytest.raises(ValueError, match="forbidden .* fields"):
        validate_flight_event_plan(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("guidance_law", "pn"),
        ("guidanceProgram", []),
        ("control_params", {"kp": 1.0}),
        ("phase_state_machine", {"boost": "coast"}),
        ("flight_phase_policy", {"burnout_accel_g": 1.0}),
        ("from_phase", "boost"),
    ],
)
def test_rejects_gnc_laws_and_duplicate_phase_machine_fields(
    field: str,
    value: object,
) -> None:
    payload = _valid_plan()
    payload["events"][0]["predicates"][0][field] = value
    with pytest.raises(ValueError, match="forbidden .* fields"):
        validate_flight_event_plan(payload)


def test_rejects_retired_flight_execution_v2_schema() -> None:
    payload = _valid_plan()
    payload["schema_version"] = RETIRED_EXECUTION_SCHEMA_VERSION
    with pytest.raises(ValueError, match="archive-only"):
        validate_flight_event_plan(payload)


def test_rejects_unknown_predicate_kind_without_open_string_guards() -> None:
    payload = _valid_plan()
    payload["events"][0]["predicates"] = [
        {"kind": "burnout_confirmed", "producer": "somewhere"}
    ]
    with pytest.raises(ValidationError, match="union_tag_invalid"):
        validate_flight_event_plan(payload)


def test_rejects_dependencies_that_are_missing_or_not_prior() -> None:
    payload = _valid_plan()
    payload["events"][0]["depends_on"] = ["separate_stage0"]
    with pytest.raises(ValidationError, match="must refer to an earlier event"):
        validate_flight_event_plan(payload)

    payload = _valid_plan()
    payload["events"][1]["predicates"][1]["event_id"] = "missing"
    with pytest.raises(ValidationError, match="references non-prior event"):
        validate_flight_event_plan(payload)


def test_rejects_duplicate_event_ids_and_self_dependency() -> None:
    payload = _valid_plan()
    payload["events"][1]["event_id"] = "ignite_booster"
    payload["events"][1]["depends_on"] = []
    with pytest.raises(ValidationError, match="duplicate event_id"):
        validate_flight_event_plan(payload)

    payload = _valid_plan()
    payload["events"][0]["depends_on"] = ["ignite_booster"]
    with pytest.raises(ValidationError, match="event cannot depend on itself"):
        validate_flight_event_plan(payload)


def test_canonical_bytes_are_stable_and_exclude_none() -> None:
    first = canonical_flight_event_plan_bytes(validate_flight_event_plan(_valid_plan()))
    second = canonical_flight_event_plan_bytes(validate_flight_event_plan(_valid_plan()))
    assert first == second
    assert b"null" not in first


def test_forbidden_field_scanner_reports_nested_locations() -> None:
    findings = find_forbidden_authority_fields(
        {"events": [{"payload": {"pyroChannel": 1, "target": "x"}}]}
    )
    assert findings == ["$.events[0].payload.pyroChannel", "$.events[0].payload.target"]
