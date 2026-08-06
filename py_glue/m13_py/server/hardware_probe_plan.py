"""Deterministic HardwareConfigurationV2 probe-plan projection.

The probe plan is a bounded diagnostic contract, not a clone of the authored
topology.  Required onboard capabilities are always probed during board
preflight; configured external devices remain in the plan as deferred assemble
observations unless their provider capability explicitly prohibits active
testing.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .hardware_catalog_v2 import HardwareCatalogV2, load_hardware_catalog_v2


class HardwareProbePlanError(RuntimeError):
    """Raised when a durable configuration cannot be mapped to board probes."""


class _StrictProbeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HardwareProbeEntry(_StrictProbeModel):
    probe_key: str = Field(..., min_length=1)
    source_kind: Literal["board_core", "endpoint"]
    endpoint_id: str | None = None
    endpoint_slot: str | None = None
    component_instance_id: str | None = None
    component_catalog_id: str | None = None
    requirement: Literal[
        "board_infrastructure",
        "required_onboard",
        "configured_external",
    ]
    board_preflight_policy: Literal["required", "deferred", "prohibited"]
    assemble_policy: Literal["continuous", "deferred", "prohibited"]
    observability: Literal[
        "identity_and_sample",
        "identity_only",
        "passive_stream",
        "connection_not_observable",
        "active_test_prohibited",
    ]
    sample_schema_id: str = Field(..., min_length=1)
    safety_class: Literal[
        "read_only_passive",
        "non_actuating_identity_query",
        "connection_not_observable",
        "active_test_prohibited",
    ]
    handler_id: str = Field(..., min_length=1)
    cadence_hz: float | None = Field(default=None, gt=0.0)
    freshness_ms: int | None = Field(default=None, ge=1)
    source: str = Field(..., min_length=1)
    selected: bool
    required_for_board_preflight: bool
    channel_ids: list[str] = Field(default_factory=list)
    transport: str | None = None
    bus_instance: str | None = None
    address_or_node: str | None = None
    application_protocol_id: str | None = None
    driver_id: str | None = None
    connector_id: str | None = None
    pin_aliases: list[str] = Field(default_factory=list)


class HardwareProbeChannel(_StrictProbeModel):
    channel_id: str
    kind: Literal["data", "power", "control", "pyro"]
    source_node_id: str
    target_node_id: str
    endpoint_id: str | None = None
    transport: str | None = None
    bus_instance: str | None = None
    address_or_node: str | None = None
    application_protocol_id: str | None = None
    driver_id: str | None = None
    connector_id: str | None = None
    pin_aliases: list[str] = Field(default_factory=list)


class HardwareProbePlan(_StrictProbeModel):
    schema_version: Literal[1] = 1
    configuration_id: str
    version: int = Field(..., ge=1)
    configuration_hash: str
    catalog_snapshot_sha256: str
    topology_fingerprint: str
    board_id: str
    provider_id: str
    provider_contract_version: int = Field(..., ge=1)
    transport: Literal["swd_mailbox"]
    command_policy: Literal["observation_only"]
    max_report_bytes: int = Field(..., ge=256)
    probe_plan_hash: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    required_probe_keys: list[str]
    deferred_probe_keys: list[str]
    prohibited_probe_keys: list[str]
    channel_ids: list[str]
    channels: list[HardwareProbeChannel]
    entries: list[HardwareProbeEntry]

    @model_validator(mode="after")
    def _hash_matches_payload(self) -> "HardwareProbePlan":
        expected = _hash_probe_plan(self)
        if self.probe_plan_hash != expected:
            raise ValueError("probe_plan_hash does not match canonical probe-plan payload")
        return self


def _canonical_hash(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
            "utf-8"
        )
    ).hexdigest()


def _hash_probe_plan(plan: HardwareProbePlan) -> str:
    payload = plan.model_dump(mode="json")
    payload.pop("probe_plan_hash", None)
    return _canonical_hash(payload)


def finalize_probe_plan(payload: dict[str, Any]) -> HardwareProbePlan:
    """Attach and verify the deterministic probe-plan hash."""

    stamped = dict(payload)
    stamped["probe_plan_hash"] = _canonical_hash(payload)
    return HardwareProbePlan(**stamped)


def _entry_channel_id(*, probe_key: str, endpoint_id: str | None, component_id: str | None) -> str:
    return _canonical_hash(
        {"probe_key": probe_key, "endpoint_id": endpoint_id, "component_id": component_id}
    )[:24]


def _slot_from_endpoint(endpoint_id: str) -> str:
    return endpoint_id.rsplit("/", 1)[-1]


def _channel_kind(endpoint_role: str) -> Literal["data", "power", "control", "pyro"]:
    if endpoint_role in {"fin-actuator", "tvc", "rcs", "motor"}:
        return "control"
    if endpoint_role == "pyro":
        return "pyro"
    return "data"


def project_probe_plan(record: Any, catalog: HardwareCatalogV2 | None = None) -> HardwareProbePlan:
    catalog = catalog or load_hardware_catalog_v2()
    cfg = record.configuration
    board_id = cfg.board.component_id
    board = next((item for item in catalog.boards if item.id == board_id), None)
    if board is None:
        raise HardwareProbePlanError(f"configuration board {board_id!r} is absent from catalog")
    provider = board.hardware_probe_provider
    if provider is None:
        raise HardwareProbePlanError(f"board {board_id!r} has no hardware_probe_provider")

    board_key = board_id.removeprefix("board/")
    endpoint_by_slot = {
        endpoint.slot: endpoint
        for endpoint in catalog.endpoints
        if endpoint.board_id == board_id
    }
    assignment_by_endpoint = {
        assignment.board_endpoint_id: assignment for assignment in cfg.assignments
    }
    component_by_instance = {component.instance_id: component for component in cfg.components}
    entries: list[HardwareProbeEntry] = []
    required: list[str] = []
    deferred: list[str] = []
    prohibited: list[str] = []

    seen_probe_keys: set[str] = set()
    for capability in sorted(provider.capabilities, key=lambda item: item.probe_key):
        if capability.probe_key in seen_probe_keys:
            raise HardwareProbePlanError(
                f"board {board_id!r} has duplicate probe key {capability.probe_key!r}"
            )
        seen_probe_keys.add(capability.probe_key)

        endpoint = None
        assignment = None
        selected = capability.source_kind == "board_core"
        endpoint_id = None
        if capability.source_kind == "endpoint":
            slot = capability.endpoint_slot
            if not slot:
                raise HardwareProbePlanError(
                    f"probe capability {capability.probe_key!r} is missing endpoint_slot"
                )
            endpoint = endpoint_by_slot.get(slot)
            if endpoint is None:
                raise HardwareProbePlanError(
                    f"probe capability {capability.probe_key!r} references absent slot {slot!r}"
                )
            endpoint_id = endpoint.id
            assignment = assignment_by_endpoint.get(endpoint.id)
            selected = assignment is not None
            if capability.requirement in {"board_infrastructure", "required_onboard"}:
                selected = True

        if capability.requirement == "configured_external" and not selected:
            continue

        component_instance_id = (
            assignment.component_instance_id if assignment is not None else None
        )
        component_catalog_id = None
        if component_instance_id is not None:
            component = component_by_instance.get(component_instance_id)
            if component is None:
                raise HardwareProbePlanError(
                    f"probe assignment references absent component {component_instance_id!r}"
                )
            component_catalog_id = component.catalog_id

        required_for_board_preflight = (
            capability.board_preflight_policy == "required"
            and capability.requirement in {"board_infrastructure", "required_onboard"}
        )
        channel_ids: list[str] = []
        if endpoint_id is not None and (
            selected or capability.requirement in {"board_infrastructure", "required_onboard"}
        ):
            channel_ids.append(
                _entry_channel_id(
                    probe_key=capability.probe_key,
                    endpoint_id=endpoint_id,
                    component_id=component_instance_id,
                )
            )

        if capability.board_preflight_policy == "required":
            required.append(capability.probe_key)
        elif capability.board_preflight_policy == "prohibited":
            prohibited.append(capability.probe_key)
        else:
            deferred.append(capability.probe_key)

        entries.append(
            HardwareProbeEntry(
                probe_key=capability.probe_key,
                source_kind=capability.source_kind,
                endpoint_id=endpoint_id,
                endpoint_slot=capability.endpoint_slot,
                component_instance_id=component_instance_id,
                component_catalog_id=component_catalog_id,
                requirement=capability.requirement,
                board_preflight_policy=capability.board_preflight_policy,
                assemble_policy=capability.assemble_policy,
                observability=capability.observability,
                sample_schema_id=capability.sample_schema_id,
                safety_class=capability.safety_class,
                handler_id=capability.handler_id,
                cadence_hz=capability.cadence_hz,
                freshness_ms=capability.freshness_ms,
                source=capability.source,
                selected=selected,
                required_for_board_preflight=required_for_board_preflight,
                channel_ids=channel_ids,
                transport=assignment.transport if assignment is not None else None,
                bus_instance=assignment.bus_instance if assignment is not None else None,
                address_or_node=assignment.address_or_node if assignment is not None else None,
                application_protocol_id=(
                    assignment.application_protocol_id if assignment is not None else None
                ),
                driver_id=assignment.driver_id if assignment is not None else None,
                connector_id=assignment.connector_id if assignment is not None else None,
                pin_aliases=list(assignment.pin_aliases) if assignment is not None else [],
            )
        )

    selected_endpoint_slots = {
        _slot_from_endpoint(endpoint_id)
        for endpoint_id in assignment_by_endpoint
        if endpoint_id.startswith(f"endpoint/{board_key}/")
    }
    probed_slots = {
        entry.endpoint_slot
        for entry in entries
        if entry.endpoint_slot is not None
    }
    unhandled = sorted(selected_endpoint_slots - probed_slots)
    if unhandled:
        raise HardwareProbePlanError(
            f"board {board_id!r} has configured endpoint(s) without probe capability: "
            + ", ".join(unhandled)
        )

    if len(entries) > provider.max_probe_entries:
        raise HardwareProbePlanError(
            f"probe plan has {len(entries)} entries, provider limit is {provider.max_probe_entries}"
        )

    channels: list[HardwareProbeChannel] = []
    for entry in entries:
        if not entry.channel_ids or entry.endpoint_id is None:
            continue
        endpoint = next(
            (item for item in catalog.endpoints if item.id == entry.endpoint_id),
            None,
        )
        if endpoint is None:
            raise HardwareProbePlanError(
                f"probe entry {entry.probe_key!r} references absent endpoint {entry.endpoint_id!r}"
            )
        for channel_id in entry.channel_ids:
            channels.append(
                HardwareProbeChannel(
                    channel_id=channel_id,
                    kind=_channel_kind(endpoint.role.value),
                    source_node_id=board_id,
                    target_node_id=entry.component_instance_id or entry.endpoint_id,
                    endpoint_id=entry.endpoint_id,
                    transport=entry.transport,
                    bus_instance=entry.bus_instance,
                    address_or_node=entry.address_or_node,
                    application_protocol_id=entry.application_protocol_id,
                    driver_id=entry.driver_id,
                    connector_id=entry.connector_id,
                    pin_aliases=list(entry.pin_aliases),
                )
            )

    channel_ids = sorted({channel.channel_id for channel in channels})
    plan_without_hash = {
        "schema_version": 1,
        "configuration_id": record.configuration_id,
        "version": record.version,
        "configuration_hash": record.configuration_hash,
        "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
        "topology_fingerprint": record.topology_fingerprint,
        "board_id": board_id,
        "provider_id": provider.id,
        "provider_contract_version": provider.contract_version,
        "transport": provider.transport.value
        if hasattr(provider.transport, "value")
        else provider.transport,
        "command_policy": provider.command_policy.value
        if hasattr(provider.command_policy, "value")
        else provider.command_policy,
        "max_report_bytes": provider.max_report_bytes,
        "required_probe_keys": sorted(required),
        "deferred_probe_keys": sorted(deferred),
        "prohibited_probe_keys": sorted(prohibited),
        "channel_ids": channel_ids,
        "channels": [channel.model_dump(mode="json") for channel in channels],
        "entries": [entry.model_dump(mode="json") for entry in entries],
    }
    return finalize_probe_plan(plan_without_hash)
