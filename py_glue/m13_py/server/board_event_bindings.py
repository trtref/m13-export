"""Board event binding package compiler.

Phase 3 resolves a reviewed logical :mod:`flight_event_plans` package to a
signed-hardware endpoint map.  It does not upload, boot, or execute anything;
those are later FlightRelease/EventCoordinator phases.

@req J-MISSION-AUTHORITY-SEPARATION
@req Rule #87 Pipeline End-to-End Chain Integrity
@req Rule #96 Payload Delivery Completeness
@req Rule #120 Replacement Closure Discipline
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from pydantic import Field, model_validator

from ._aliasing import StrictModel
from ._package_crypto import sha256_hex, sign_hash, verify_hash
from .flight_event_plans import (
    FLIGHT_EVENT_PLAN_SCHEMA_VERSION,
    RETIRED_EXECUTION_SCHEMA_VERSION,
    FlightEventPlan,
    FlightEventType,
    RefusalPolicy,
    validate_flight_event_plan,
)
from .hardware_configurations import HardwareConfigurationV2


BOARD_EVENT_BINDING_SCHEMA_VERSION = "m13.board-event-binding-package.v1"
BOARD_EVENT_BINDING_SIGNING_KEY_ENV = "JIHAD_BOARD_EVENT_BINDING_SIGNING_KEY"
_SHA = r"^[0-9a-f]{64}$"
_ID = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"

EndpointRole = Literal["pyro", "propulsion-interface", "motor"]
ContinuityPolicy = Literal["required", "not_required"]
AcknowledgementPolicy = Literal["required", "not_expected"]
PackageStatus = Literal["compiled", "signed", "revoked"]

EVENT_TYPE_ALLOWED_ROLES: dict[str, frozenset[str]] = {
    "separate_stage": frozenset({"pyro"}),
    "fire_pyro": frozenset({"pyro"}),
    "deploy_device": frozenset({"pyro"}),
    "ignite_stage": frozenset({"propulsion-interface", "motor", "pyro"}),
}

FORBIDDEN_BINDING_FIELD_NAMES = frozenset(
    {
        "vehicle_id",
        "vehicle_design_sha256",
        "scenario_id",
        "simulation_scenario_id",
        "mission_id",
        "operational_mission_id",
        "launch_site",
        "launch_window",
        "target",
        "waypoints",
        "guidance_law",
        "guidance_program",
        "control_params",
        "phase_state_machine",
        "lifecycle",
        "flight_phase_policy",
        "stage_burnout_times_s",
        "stage_ignition_delays_s",
        "qualified_envelope",
    }
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _reject_forbidden_payload(value: Any, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and key in FORBIDDEN_BINDING_FIELD_NAMES:
                raise ValueError(f"BoardEventBindingPackage forbids {path}.{key}")
            _reject_forbidden_payload(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_forbidden_payload(child, f"{path}[{index}]")


class EndpointSelection(StrictModel):
    logical_capability_id: str = Field(..., pattern=_ID)
    board_endpoint_id: str = Field(..., min_length=1, max_length=160)
    continuity: ContinuityPolicy = "required"
    acknowledgement: AcknowledgementPolicy = "required"


class CompileBoardEventBindingRequest(StrictModel):
    flight_event_plan: Dict[str, Any]
    flight_gnc_package_id: str = Field(..., pattern=_ID)
    flight_gnc_package_hash: str = Field(..., pattern=_SHA)
    hardware_configuration_id: str = Field(..., pattern=_ID)
    hardware_configuration_hash: str = Field(..., pattern=_SHA)
    hardware_configuration: HardwareConfigurationV2
    firmware_sha256: str = Field(..., pattern=_SHA)
    endpoint_selections: List[EndpointSelection] = Field(..., min_length=1, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def _reject_retired_or_mixed_payload(cls, value: Any) -> Any:
        if isinstance(value, dict):
            plan = value.get("flight_event_plan")
            _reject_forbidden_payload(plan)
            if isinstance(plan, dict) and plan.get("schema_version") == RETIRED_EXECUTION_SCHEMA_VERSION:
                raise ValueError("FlightExecutionPackage v2 cannot compile to BoardEventBindingPackage")
        return value


class BoundBoardEvent(StrictModel):
    event_id: str = Field(..., pattern=_ID)
    event_type: FlightEventType
    logical_capability_id: str = Field(..., pattern=_ID)
    predicates: List[Dict[str, Any]] = Field(..., min_length=1, max_length=8)
    depends_on: List[str] = Field(default_factory=list, max_length=8)
    board_endpoint_id: str
    component_instance_id: str
    component_role: EndpointRole
    transport: str
    driver_id: str
    continuity: ContinuityPolicy
    acknowledgement: AcknowledgementPolicy
    timeout_s: float = Field(..., gt=0.0, le=600.0, allow_inf_nan=False)
    max_attempts: int = Field(..., ge=1, le=3)
    refusal_policy: RefusalPolicy


class BoardEventBindingPackage(StrictModel):
    schema_version: Literal["m13.board-event-binding-package.v1"] = (
        BOARD_EVENT_BINDING_SCHEMA_VERSION
    )
    package_id: str = Field(..., pattern=_ID)
    created_at: datetime
    flight_event_plan_schema: Literal["m13.flight-event-plan.v1"] = (
        FLIGHT_EVENT_PLAN_SCHEMA_VERSION
    )
    flight_event_plan_id: str = Field(..., pattern=_ID)
    flight_event_plan_hash: str = Field(..., pattern=_SHA)
    flight_gnc_package_id: str = Field(..., pattern=_ID)
    flight_gnc_package_hash: str = Field(..., pattern=_SHA)
    hardware_configuration_id: str = Field(..., pattern=_ID)
    hardware_configuration_hash: str = Field(..., pattern=_SHA)
    firmware_sha256: str = Field(..., pattern=_SHA)
    board_component_id: str
    board_profile: Literal["mcu", "linux", "accelerated"]
    event_bindings: List[BoundBoardEvent] = Field(..., min_length=1, max_length=64)


class BoardEventBindingPackageRecord(StrictModel):
    package: BoardEventBindingPackage
    payload_sha256: str = Field(..., pattern=_SHA)
    status: PackageStatus = "compiled"
    compiled_by: str
    signed_at: Optional[datetime] = None
    signed_by: Optional[str] = None
    signer_role: Optional[Literal["board_event_binding_release_authority"]] = None
    signature_b64: Optional[str] = None
    public_key_b64: Optional[str] = None


def _hardware_endpoint_index(
    hardware: HardwareConfigurationV2,
) -> dict[str, tuple[str, str, str, str]]:
    roles = {
        component.instance_id: getattr(component.role, "value", str(component.role))
        for component in hardware.components
    }
    endpoints: dict[str, tuple[str, str, str, str]] = {}
    for assignment in hardware.assignments:
        role = roles.get(assignment.component_instance_id)
        if role is None:
            raise ValueError(f"hardware assignment references unknown component {assignment.component_instance_id!r}")
        endpoints[assignment.board_endpoint_id] = (
            assignment.component_instance_id,
            role,
            assignment.transport,
            assignment.driver_id,
        )
    return endpoints


def compile_board_event_binding(
    request: CompileBoardEventBindingRequest,
    *,
    actor: str,
) -> BoardEventBindingPackageRecord:
    plan = validate_flight_event_plan(request.flight_event_plan)
    plan_hash = sha256_hex(plan)
    endpoint_index = _hardware_endpoint_index(request.hardware_configuration)
    selections = {item.logical_capability_id: item for item in request.endpoint_selections}
    if len(selections) != len(request.endpoint_selections):
        raise ValueError("endpoint selections must use unique logical_capability_id values")

    events_by_capability = {event.logical_capability_id: event for event in plan.events}
    extra = set(selections) - set(events_by_capability)
    if extra:
        raise ValueError(f"endpoint selections reference unknown logical capabilities: {sorted(extra)}")

    bound: list[BoundBoardEvent] = []
    used_endpoints: set[str] = set()
    for event in plan.events:
        selection = selections.get(event.logical_capability_id)
        if selection is None:
            raise ValueError(f"missing endpoint selection for {event.logical_capability_id!r}")
        endpoint = endpoint_index.get(selection.board_endpoint_id)
        if endpoint is None:
            raise ValueError(f"unknown board endpoint {selection.board_endpoint_id!r}")
        if selection.board_endpoint_id in used_endpoints:
            raise ValueError(f"board endpoint {selection.board_endpoint_id!r} is reused")
        used_endpoints.add(selection.board_endpoint_id)
        component_instance_id, role, transport, driver_id = endpoint
        allowed = EVENT_TYPE_ALLOWED_ROLES[str(event.event_type)]
        if role not in allowed:
            raise ValueError(
                f"{event.event_type} cannot bind to component role {role!r}; "
                f"allowed roles are {sorted(allowed)}"
            )
        bound.append(
            BoundBoardEvent(
                event_id=event.event_id,
                event_type=event.event_type,
                logical_capability_id=event.logical_capability_id,
                predicates=[
                    predicate.model_dump(mode="json", by_alias=True, exclude_none=True)
                    for predicate in event.predicates
                ],
                depends_on=list(event.depends_on),
                board_endpoint_id=selection.board_endpoint_id,
                component_instance_id=component_instance_id,
                component_role=role,  # type: ignore[arg-type]
                transport=transport,
                driver_id=driver_id,
                continuity=selection.continuity,
                acknowledgement=selection.acknowledgement,
                timeout_s=event.timeout_s,
                max_attempts=event.max_attempts,
                refusal_policy=event.refusal_policy,
            )
        )

    package = BoardEventBindingPackage(
        package_id=f"beb-{plan.plan_id}",
        created_at=_now(),
        flight_event_plan_id=plan.plan_id,
        flight_event_plan_hash=plan_hash,
        flight_gnc_package_id=request.flight_gnc_package_id,
        flight_gnc_package_hash=request.flight_gnc_package_hash,
        hardware_configuration_id=request.hardware_configuration_id,
        hardware_configuration_hash=request.hardware_configuration_hash,
        firmware_sha256=request.firmware_sha256,
        board_component_id=request.hardware_configuration.board.component_id,
        board_profile=request.hardware_configuration.board.board_profile,
        event_bindings=bound,
    )
    return BoardEventBindingPackageRecord(
        package=package,
        payload_sha256=sha256_hex(package),
        compiled_by=actor,
    )


def sign_board_event_binding(
    record: BoardEventBindingPackageRecord,
    *,
    actor: str,
) -> BoardEventBindingPackageRecord:
    if record.payload_sha256 != sha256_hex(record.package):
        raise ValueError("payload_sha256 does not match package bytes")
    signature, public_key = sign_hash(
        record.payload_sha256,
        env_name=BOARD_EVENT_BINDING_SIGNING_KEY_ENV,
    )
    return record.model_copy(
        update={
            "status": "signed",
            "signed_at": _now(),
            "signed_by": actor,
            "signer_role": "board_event_binding_release_authority",
            "signature_b64": signature,
            "public_key_b64": public_key,
        }
    )


def verify_board_event_binding_record(record: BoardEventBindingPackageRecord) -> bool:
    if record.payload_sha256 != sha256_hex(record.package):
        return False
    if record.status != "signed":
        return False
    if not record.signature_b64 or not record.public_key_b64:
        return False
    return verify_hash(
        record.payload_sha256,
        signature_b64=record.signature_b64,
        public_key_b64=record.public_key_b64,
    )
