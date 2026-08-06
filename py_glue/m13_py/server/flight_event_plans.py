"""Logical post-GNC flight event plan contracts.

`FlightEventPlan` is deliberately *not* a board package.  It carries only the
reviewed meaning of intermittent commands after GNC: event intent, typed
predicates, ordering, acknowledgement, refusal policy, and bounded operational
parameters.  Hardware endpoints, firmware identity, vehicle/scenario facts,
GNC laws, and physical phase ownership are rejected before Pydantic dispatch.

@req J-MISSION-AUTHORITY-SEPARATION
@req Rule #14 Cross-Language Schema Parity
@req Rule #115 Discriminator-Payload Transition Closure
@req Rule #120 Replacement Closure Discipline
"""
from __future__ import annotations

import json
import re
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import Field, TypeAdapter, model_validator

from ._aliasing import StrictModel


FLIGHT_EVENT_PLAN_SCHEMA_VERSION = "m13.flight-event-plan.v1"
BOARD_EVENT_BINDING_SCHEMA_VERSION = "m13.board-event-binding-package.v1"
RETIRED_EXECUTION_SCHEMA_VERSION = "m13.flight-execution-package.v2"

FlightEventType = Literal[
    "separate_stage",
    "ignite_stage",
    "fire_pyro",
    "deploy_device",
]
FlightEventPredicateKind = Literal[
    "flight_phase_entered",
    "elapsed_since_event",
    "gnc_fact",
    "sensor_fact",
    "operator_release",
]
FlightPhaseFact = Literal["standby", "armed", "boost", "coast", "terminal", "free_flight"]
GncRuntimeFact = Literal[
    "guidance_ready",
    "target_track_valid",
    "seeker_lock_valid",
    "navigation_solution_valid",
]
SensorRuntimeFact = Literal[
    "continuity_ok",
    "separation_confirmed",
    "ignition_confirmed",
    "deployment_confirmed",
]
AcknowledgementMode = Literal["required", "not_expected"]
RefusalPolicy = Literal["fail_closed", "hold_and_report"]


FORBIDDEN_FIELD_NAMES = frozenset(
    {
        "actual_target",
        "aero",
        "altitude_above",
        "altitude_below",
        "board_id",
        "board_profile",
        "board_profiles",
        "burn_time_s",
        "burnout_accel_g",
        "burnout_detection_ratio",
        "burnout_hold_s",
        "calibration_id",
        "can_id",
        "catalog",
        "channel",
        "compatible_firmware_hashes",
        "control_gains",
        "control_params",
        "endpoint",
        "event_profile",
        "event_profiles",
        "firmware_artifact_hash",
        "firmware_sha256",
        "flight_execution_package_id",
        "flight_phase_policy",
        "from_phase",
        "gain_schedule",
        "gnc_runtime_parameters",
        "gpio",
        "guidance_law",
        "guidance_program",
        "hal_endpoint",
        "hardware_configuration_hash",
        "hardware_configuration_id",
        "ignition_delay_s",
        "launch_site",
        "launch_window",
        "lifecycle",
        "mass",
        "mission_id",
        "operational_mission_id",
        "phase_state_machine",
        "pin",
        "pwm",
        "pyro_channel",
        "qualified_envelope",
        "rocket_properties",
        "scenario_id",
        "simulation_scenario_id",
        "stage_burnout_times_s",
        "stage_ignition_delays_s",
        "target",
        "thrust",
        "to_phase",
        "vehicle_design_sha256",
        "vehicle_id",
        "velocity_above",
        "velocity_below",
        "waypoints",
    }
)

_IDENT = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"
_PARAM = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"
_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")
_PREDICATE_ADAPTER: TypeAdapter["FlightEventPredicate"] | None = None


def _normalise_field_name(raw: str) -> str:
    return _CAMEL_BOUNDARY.sub("_", raw.replace("-", "_")).lower()


def find_forbidden_authority_fields(payload: Any, path: str = "$") -> List[str]:
    """Return forbidden authority-field locations in a candidate plan payload."""

    findings: List[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if isinstance(key, str):
                normalised = _normalise_field_name(key)
                if normalised in FORBIDDEN_FIELD_NAMES:
                    findings.append(f"{path}.{key}")
            findings.extend(find_forbidden_authority_fields(value, f"{path}.{key}"))
    elif isinstance(payload, list):
        for index, value in enumerate(payload):
            findings.extend(find_forbidden_authority_fields(value, f"{path}[{index}]"))
    return findings


def reject_forbidden_authority_fields(payload: Any) -> None:
    findings = find_forbidden_authority_fields(payload)
    if findings:
        joined = ", ".join(sorted(findings))
        raise ValueError(
            "FlightEventPlan may contain only logical event authority; forbidden "
            f"vehicle/mission/GNC/hardware fields found at: {joined}"
        )


class FlightPhaseEnteredPredicate(StrictModel):
    kind: Literal["flight_phase_entered"]
    producer: Literal["flight_phase_manager"] = "flight_phase_manager"
    phase: FlightPhaseFact
    dwell_s: float = Field(0.0, ge=0.0, le=60.0, allow_inf_nan=False)


class ElapsedSinceEventPredicate(StrictModel):
    kind: Literal["elapsed_since_event"]
    producer: Literal["event_coordinator"] = "event_coordinator"
    event_id: str = Field(..., pattern=_IDENT)
    min_elapsed_s: float = Field(..., gt=0.0, le=86_400.0, allow_inf_nan=False)


class GncFactPredicate(StrictModel):
    kind: Literal["gnc_fact"]
    producer: Literal["flight_gnc_runtime"] = "flight_gnc_runtime"
    fact: GncRuntimeFact


class SensorFactPredicate(StrictModel):
    kind: Literal["sensor_fact"]
    producer: Literal["board_safety_monitor"] = "board_safety_monitor"
    fact: SensorRuntimeFact
    dwell_s: float = Field(0.0, ge=0.0, le=60.0, allow_inf_nan=False)


class OperatorReleasePredicate(StrictModel):
    kind: Literal["operator_release"]
    producer: Literal["operations_gcs"] = "operations_gcs"
    release: Literal["pre_t0_event_authorized"]


FlightEventPredicate = Annotated[
    Union[
        FlightPhaseEnteredPredicate,
        ElapsedSinceEventPredicate,
        GncFactPredicate,
        SensorFactPredicate,
        OperatorReleasePredicate,
    ],
    Field(discriminator="kind"),
]


def _predicate_adapter() -> TypeAdapter[FlightEventPredicate]:
    global _PREDICATE_ADAPTER
    if _PREDICATE_ADAPTER is None:
        _PREDICATE_ADAPTER = TypeAdapter(FlightEventPredicate)
    return _PREDICATE_ADAPTER


class EventParameterBound(StrictModel):
    """Operational value range reviewed with the plan, not a selected value."""

    parameter_id: str = Field(..., pattern=_PARAM)
    unit: str = Field(..., min_length=1, max_length=32)
    min_value: float = Field(..., allow_inf_nan=False)
    max_value: float = Field(..., allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self) -> "EventParameterBound":
        if self.min_value > self.max_value:
            raise ValueError("min_value must not exceed max_value")
        return self


class FlightEvent(StrictModel):
    event_id: str = Field(..., pattern=_IDENT)
    event_type: FlightEventType
    logical_capability_id: str = Field(..., pattern=_IDENT)
    predicates: List[FlightEventPredicate] = Field(..., min_length=1, max_length=8)
    depends_on: List[str] = Field(default_factory=list, max_length=8)
    timeout_s: float = Field(..., gt=0.0, le=600.0, allow_inf_nan=False)
    max_attempts: int = Field(1, ge=1, le=3)
    acknowledgement: AcknowledgementMode = "required"
    refusal_policy: RefusalPolicy = "fail_closed"
    one_shot: Literal[True] = True
    parameter_bounds: List[EventParameterBound] = Field(default_factory=list, max_length=16)

    @model_validator(mode="before")
    @classmethod
    def _reject_old_authorities(cls, value: Any) -> Any:
        reject_forbidden_authority_fields(value)
        return value

    @model_validator(mode="after")
    def _event_semantics(self) -> "FlightEvent":
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError(f"{self.event_id}: depends_on must be unique")
        if self.event_id in self.depends_on:
            raise ValueError(f"{self.event_id}: event cannot depend on itself")
        if len({bound.parameter_id for bound in self.parameter_bounds}) != len(
            self.parameter_bounds
        ):
            raise ValueError(f"{self.event_id}: parameter_bounds must be unique")
        return self


class FlightEventPlan(StrictModel):
    schema_version: Literal["m13.flight-event-plan.v1"] = (
        FLIGHT_EVENT_PLAN_SCHEMA_VERSION
    )
    plan_id: str = Field(..., pattern=_IDENT)
    reviewed_with_flight_gnc_package_id: str = Field(..., pattern=_IDENT)
    events: List[FlightEvent] = Field(..., min_length=1, max_length=32)
    notes: Optional[str] = Field(None, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def _reject_old_authorities(cls, value: Any) -> Any:
        reject_forbidden_authority_fields(value)
        if isinstance(value, dict) and value.get("schema_version") == RETIRED_EXECUTION_SCHEMA_VERSION:
            raise ValueError(
                "FlightExecutionPackage v2 is archive-only and cannot be "
                "submitted as a FlightEventPlan"
            )
        return value

    @model_validator(mode="after")
    def _graph_closure(self) -> "FlightEventPlan":
        seen: set[str] = set()
        for event in self.events:
            if event.event_id in seen:
                raise ValueError(f"duplicate event_id: {event.event_id}")
            for dependency in event.depends_on:
                if dependency not in seen:
                    raise ValueError(
                        f"{event.event_id}: dependency {dependency!r} must refer "
                        "to an earlier event in the same plan"
                    )
            for predicate in event.predicates:
                if isinstance(predicate, ElapsedSinceEventPredicate):
                    if predicate.event_id not in seen:
                        raise ValueError(
                            f"{event.event_id}: elapsed_since_event predicate "
                            f"references non-prior event {predicate.event_id!r}"
                        )
            seen.add(event.event_id)
        return self


def validate_flight_event_predicate(payload: Dict[str, Any]) -> FlightEventPredicate:
    reject_forbidden_authority_fields(payload)
    return _predicate_adapter().validate_python(payload)


def validate_flight_event_plan(payload: Dict[str, Any]) -> FlightEventPlan:
    return FlightEventPlan.model_validate(payload)


def canonical_flight_event_plan_bytes(plan: FlightEventPlan) -> bytes:
    return json.dumps(
        plan.model_dump(mode="json", by_alias=True, exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
