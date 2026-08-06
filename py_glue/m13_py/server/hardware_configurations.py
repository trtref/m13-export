"""Durable HardwareConfigurationV2 authoring and authority service.

This module is the single server-owned authoring boundary for Stage 6.  The
authored configuration, physical evidence, build result, and signature are
deliberately separate records joined by the immutable tuple
``(configuration_id, version, topology_fingerprint)``.

The service is DAL-B infrastructure:

* SQLite/WAL is the source of truth; the module dictionaries are caches only.
* every mutation requires an exact ``If-Match`` version (Rule #71),
* persistence commits before the cache changes (Rules #3/#13/#66),
* topology/configuration hashes use canonical JSON (Rules #20/#67),
* an authored edit invalidates validation/build/sign authority by construction,
* hardware evidence capture may be requested by the owning engineer, but its
  body is pulled exclusively from the target HAL and must carry device
  identity plus a non-zero sample count,
* signing re-resolves every upstream signed hash and requires current,
  hardware-sourced evidence for every readiness kind.

Host/SIL callers can still author, validate, and materialize a configuration,
but they cannot mint hardware readiness (Rules #2/#5/#36/#95/#112).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Mapping, Optional, Tuple, Union, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from fastapi.responses import FileResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from . import _record_durability
from .auth import current_user, require_role
from .hardware_catalog_v2 import ComponentCategory
from .hardware_probe_plan import (
    HardwareProbeChannel,
    HardwareProbeEntry,
    HardwareProbePlan,
    HardwareProbePlanError,
    finalize_probe_plan,
    project_probe_plan as _project_provider_probe_plan,
)
from .vehicle_taxonomy_generated import CanonicalFamily


SCHEMA_VERSION = 2
HASH_ALGORITHM = "sha256-canonical-json-v1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CANONICAL_ID_RE = re.compile(
    r"^(?:board|component|protocol|driver|endpoint|rail)/[A-Za-z0-9][A-Za-z0-9._+:/-]*$"
)
_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_EDGE_ID_RE = re.compile(r"^[0-9a-f]{24}$")

Transport = Literal[
    "spi",
    "i2c",
    "smbus",
    "uart",
    "can",
    "fdcan",
    "ethernet",
    "pwm",
    "dshot",
    "adc",
    "gpio",
]
BoardProfile = Literal["mcu", "linux", "accelerated"]
StabilizationMode = Literal["fin", "tvc", "rcs", "spin"]
ConfigurationPurpose = Literal["flight", "hardware_preflight"]
FindingSeverity = Literal["error", "warning", "info"]
EvidenceSource = Literal["hardware", "synthetic"]
EvidenceKind = Literal[
    "inventory",
    "wiring",
    "calibration",
    "actuator",
    "power",
    "comms",
    "hardware_preflight",
]
CalibrationSensorId = Literal["accel", "gyro", "mag", "pitot", "baro"]
HardwarePreflightDeviceStatus = Literal[
    "ready",
    "bus_unavailable",
    "probe_failed",
    "identity_mismatch",
    "sample_invalid",
]
HardwarePreflightFaultCode = Literal[
    "none",
    "rcc_configuration_failed",
    "gpio_configuration_failed",
    "bus_open_failed",
    "driver_init_failed",
    "identity_read_failed",
    "identity_mismatch",
    "sample_read_failed",
    "sample_nonfinite",
    "bus_close_failed",
]

_AVAILABLE_RUNTIME_STATUSES = frozenset({"available", "flight-ready", "prototyped"})
# Catalog rail voltage is a nominal component requirement rather than a
# calibrated measurement.  Five percent plus 0.1 V covers normal regulated
# rail tolerance while still rejecting a 3.3 V device placed on a 5/12 V rail.
_POWER_RAIL_VOLTAGE_REL_TOL = 0.05
_POWER_RAIL_VOLTAGE_ABS_TOL_V = 0.1
# These are acceptance limits owned by the authority service, not values a
# HAL producer may choose.  They intentionally mirror the calibrated-sensor
# limits used by the legacy laboratory endpoint while keeping this evidence
# contract independent from that endpoint.
_CALIBRATION_RESIDUAL_LIMITS = {
    "gyro": 5.0e-3,  # rad/s
    "accel": 5.0e-2,  # m/s^2
    "mag": 1.0e-1,  # normalized ellipsoid residual
    "pitot": 5.0,  # Pa
    "baro": 5.0,  # Pa
}
_ACTUATOR_TRACKING_ERROR_MAX_NORMALIZED = 0.05
_COMMS_ROUND_TRIP_MAX_MS = 250.0
_DAL_RANK = {"A": 0, "B": 1, "C": 2, "D": 3}
_STABILIZATION_ACTUATOR_ROLE = {
    "fin": "fin-actuator",
    "tvc": "tvc",
    "rcs": "rcs",
}
_BANDWIDTH_REQUIRED_ROLES = frozenset(
    {
        "imu",
        "gps",
        "baro",
        "mag",
        "pitot",
        "seeker",
        "bms",
        "power-monitor",
        "radio",
        "fin-actuator",
        "tvc",
        "rcs",
        "motor",
    }
)
_DATA_READY_REQUIRED_ROLES = frozenset({"imu", "baro", "mag", "pitot"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _model_dict(model: BaseModel, *, exclude_none: bool = False) -> Dict[str, Any]:
    return model.model_dump(mode="json", exclude_none=exclude_none)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HardwareIdentityBinding(_StrictModel):
    vehicle_id: str = Field(..., min_length=1, max_length=128)
    vehicle_signed_hash: str

    @field_validator("vehicle_signed_hash")
    @classmethod
    def _hash_shape(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("signed hash must be a lowercase SHA-256 hex digest")
        return value


class HardwareBoardSelection(_StrictModel):
    component_id: str
    board_profile: BoardProfile
    # Required by validation for board families that publish multiple
    # incompatible hardware tuples (for example Pixhawk 6X V6X_0..V6X_16).
    # Kept nullable at the wire boundary so legacy/non-variant boards migrate
    # without fabricating an identity; the authority gate below fails closed
    # when the selected catalog board actually declares variants.
    variant_id: Optional[str] = Field(None, min_length=1, max_length=64)

    @field_validator("component_id")
    @classmethod
    def _board_id(cls, value: str) -> str:
        if not value.startswith("board/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("board.component_id must be a canonical board/<id>")
        return value


class HardwareComponentInstance(_StrictModel):
    instance_id: str
    catalog_id: str
    role: ComponentCategory
    redundancy_group: Optional[str] = Field(None, min_length=1, max_length=64)

    @field_validator("instance_id")
    @classmethod
    def _instance_id(cls, value: str) -> str:
        if _INSTANCE_ID_RE.fullmatch(value) is None:
            raise ValueError("instance_id contains unsupported characters")
        return value

    @field_validator("catalog_id")
    @classmethod
    def _component_id(cls, value: str) -> str:
        if not value.startswith("component/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("catalog_id must be a canonical component/<id>")
        return value


class HardwareActuatorChannelBinding(_StrictModel):
    logical_index: int = Field(..., ge=0, le=31)
    physical_channel: int = Field(..., ge=1, le=64)
    actuator_id: Optional[str] = Field(None, min_length=1, max_length=64)


class HardwareAssignment(_StrictModel):
    component_instance_id: str
    board_endpoint_id: str
    transport: Transport
    bus_instance: str = Field(..., min_length=1, max_length=64)
    address_or_node: Optional[str] = Field(None, max_length=64)
    application_protocol_id: Optional[str] = None
    driver_id: str
    power_rail_id: Optional[str] = None
    connector_id: Optional[str] = Field(None, max_length=128)
    pin_aliases: List[str] = Field(default_factory=list, max_length=64)
    actuator_channels: List[HardwareActuatorChannelBinding] = Field(
        default_factory=list,
        max_length=32,
    )

    @field_validator("component_instance_id")
    @classmethod
    def _assignment_instance(cls, value: str) -> str:
        if _INSTANCE_ID_RE.fullmatch(value) is None:
            raise ValueError("component_instance_id contains unsupported characters")
        return value

    @field_validator("board_endpoint_id")
    @classmethod
    def _endpoint_id(cls, value: str) -> str:
        if not value.startswith("endpoint/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("board_endpoint_id must be a canonical endpoint/<board>/<slot>")
        return value

    @field_validator("application_protocol_id")
    @classmethod
    def _protocol_id(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and (
            not value.startswith("protocol/") or _CANONICAL_ID_RE.fullmatch(value) is None
        ):
            raise ValueError("application_protocol_id must be protocol/<id>")
        return value

    @field_validator("driver_id")
    @classmethod
    def _driver_id(cls, value: str) -> str:
        if not value.startswith("driver/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("driver_id must be a canonical driver/<id>")
        return value

    @field_validator("power_rail_id")
    @classmethod
    def _rail_id(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and (
            not value.startswith("rail/") or _CANONICAL_ID_RE.fullmatch(value) is None
        ):
            raise ValueError("power_rail_id must be rail/<id>")
        return value

    @field_validator("pin_aliases")
    @classmethod
    def _unique_pin_aliases(cls, value: List[str]) -> List[str]:
        if any(not pin or len(pin) > 128 for pin in value):
            raise ValueError("pin aliases must be non-empty and <= 128 characters")
        if any(
            ord(character) < 0x20 or ord(character) > 0x7E for pin in value for character in pin
        ):
            raise ValueError("pin aliases must contain printable ASCII BSP bindings")
        if len(set(value)) != len(value):
            raise ValueError("pin_aliases must be unique")
        return value

    @field_validator("actuator_channels")
    @classmethod
    def _unique_actuator_channels(
        cls,
        value: List[HardwareActuatorChannelBinding],
    ) -> List[HardwareActuatorChannelBinding]:
        logical = [row.logical_index for row in value]
        physical = [row.physical_channel for row in value]
        if len(set(logical)) != len(logical):
            raise ValueError("actuator logical channels must be unique")
        if len(set(physical)) != len(physical):
            raise ValueError("actuator physical channels must be unique")
        return sorted(value, key=lambda row: row.logical_index)

    @model_validator(mode="after")
    def _transport_address_contract(self) -> "HardwareAssignment":
        raw = self.address_or_node
        if self.transport == "i2c":
            if raw is None:
                raise ValueError("i2c assignment requires address_or_node")
            try:
                address = int(raw, 0)
            except ValueError as exc:
                raise ValueError("i2c address_or_node must be an integer such as 0x68") from exc
            if address < 0x08 or address > 0x77:
                raise ValueError("i2c address must be in the usable 7-bit range 0x08..0x77")
            self.address_or_node = f"0x{address:02x}"
        if self.transport in {"can", "fdcan"} and raw is not None:
            try:
                node = int(raw, 0)
            except ValueError as exc:
                raise ValueError("CAN address_or_node must be an integer") from exc
            if node < 0 or node > 127:
                raise ValueError("CAN node id must be in range 0..127")
            self.address_or_node = str(node)
        return self


class HardwarePowerRail(_StrictModel):
    rail_id: str
    nominal_voltage_v: float = Field(..., gt=0.0)
    current_limit_a: float = Field(..., gt=0.0)
    source_instance_id: Optional[str] = None

    @field_validator("rail_id")
    @classmethod
    def _power_rail_id(cls, value: str) -> str:
        if not value.startswith("rail/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("rail_id must be a canonical rail/<id>")
        return value

    @field_validator("nominal_voltage_v", "current_limit_a")
    @classmethod
    def _finite_physical(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("physical rail values must be finite")
        return value


class HardwareKnownLoad(_StrictModel):
    component_instance_id: str
    rail_id: str
    current_max_a: float = Field(..., ge=0.0)
    evidence_basis: Literal[
        "engineering_limit",
        "manufacturer_maximum",
        "manufacturer_peak",
        "manufacturer_typical",
    ] = "engineering_limit"

    @field_validator("current_max_a")
    @classmethod
    def _finite_load(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("current_max_a must be finite")
        return value


class HardwarePowerConfiguration(_StrictModel):
    battery_instance_id: Optional[str] = None
    rails: List[HardwarePowerRail] = Field(default_factory=list)
    known_loads: List[HardwareKnownLoad] = Field(default_factory=list)


class HardwareApplicability(_StrictModel):
    vehicle_family: CanonicalFamily
    stabilization_mode: StabilizationMode
    target_profile: BoardProfile


class HardwareValidationIdentity(_StrictModel):
    catalog_snapshot_sha256: str
    topology_fingerprint: str

    @field_validator("catalog_snapshot_sha256", "topology_fingerprint")
    @classmethod
    def _digest(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("validation identities must be lowercase SHA-256")
        return value


class HardwareConfigurationV2(_StrictModel):
    schema_version: Literal[2] = SCHEMA_VERSION
    configuration_purpose: ConfigurationPurpose = "flight"
    identity: HardwareIdentityBinding
    board: HardwareBoardSelection
    components: List[HardwareComponentInstance] = Field(default_factory=list, max_length=256)
    assignments: List[HardwareAssignment] = Field(default_factory=list, max_length=512)
    power: HardwarePowerConfiguration = Field(default_factory=HardwarePowerConfiguration)
    applicability: HardwareApplicability
    validation: Optional[HardwareValidationIdentity] = None

    @model_validator(mode="after")
    def _cross_field_invariants(self) -> "HardwareConfigurationV2":
        if self.board.board_profile != self.applicability.target_profile:
            raise ValueError("board_profile must equal applicability.target_profile")

        instance_ids = [item.instance_id for item in self.components]
        if len(set(instance_ids)) != len(instance_ids):
            raise ValueError("component instance_id values must be unique")
        known_instances = set(instance_ids)

        rail_ids = [rail.rail_id for rail in self.power.rails]
        if len(set(rail_ids)) != len(rail_ids):
            raise ValueError("power rail_id values must be unique")
        known_rails = set(rail_ids)
        load_keys: set[tuple[str, str]] = set()
        for load in self.power.known_loads:
            if load.component_instance_id not in known_instances:
                raise ValueError(
                    f"known load references unknown instance {load.component_instance_id!r}"
                )
            if load.rail_id not in known_rails:
                raise ValueError(f"known load references unknown rail {load.rail_id!r}")
            load_key = (load.component_instance_id, load.rail_id)
            if load_key in load_keys:
                raise ValueError("known loads must contain at most one row per component and rail")
            load_keys.add(load_key)
        for rail in self.power.rails:
            if (
                rail.source_instance_id is not None
                and rail.source_instance_id not in known_instances
            ):
                raise ValueError(
                    f"power rail references unknown source instance {rail.source_instance_id!r}"
                )

        endpoints: set[str] = set()
        i2c_addresses: set[tuple[str, int]] = set()
        can_nodes: set[tuple[str, int]] = set()
        for assignment in self.assignments:
            if assignment.component_instance_id not in known_instances:
                raise ValueError(
                    f"assignment references unknown component instance "
                    f"{assignment.component_instance_id!r}"
                )
            if assignment.board_endpoint_id in endpoints:
                raise ValueError(
                    f"board endpoint {assignment.board_endpoint_id!r} is assigned more than once"
                )
            endpoints.add(assignment.board_endpoint_id)
            if assignment.transport == "i2c" and assignment.address_or_node is not None:
                key = (
                    assignment.bus_instance.casefold(),
                    int(assignment.address_or_node, 0),
                )
                if key in i2c_addresses:
                    raise ValueError(
                        f"duplicate I2C address {assignment.address_or_node} on "
                        f"{assignment.bus_instance}"
                    )
                i2c_addresses.add(key)
            if assignment.transport in {"can", "fdcan"} and assignment.address_or_node is not None:
                key = (
                    assignment.bus_instance.casefold(),
                    int(assignment.address_or_node, 0),
                )
                if key in can_nodes:
                    raise ValueError(
                        f"duplicate CAN node {assignment.address_or_node} on "
                        f"{assignment.bus_instance}"
                    )
                can_nodes.add(key)
            if assignment.power_rail_id is not None and assignment.power_rail_id not in known_rails:
                raise ValueError(
                    f"assignment references unknown power rail {assignment.power_rail_id!r}"
                )
        if self.power.battery_instance_id is not None:
            battery = next(
                (
                    item
                    for item in self.components
                    if item.instance_id == self.power.battery_instance_id
                ),
                None,
            )
            if battery is None or battery.role != "battery":
                raise ValueError(
                    "battery_instance_id must reference a component with role='battery'"
                )
        return self


class HardwareConfigurationCreate(_StrictModel):
    configuration: HardwareConfigurationV2


class HardwareConfigurationRevisionCreate(_StrictModel):
    """Create a mutable successor without rewriting a sealed artifact."""

    identity: Optional[HardwareIdentityBinding] = None


class HardwareConfigurationPatch(_StrictModel):
    configuration_purpose: Optional[ConfigurationPurpose] = None
    identity: Optional[HardwareIdentityBinding] = None
    board: Optional[HardwareBoardSelection] = None
    components: Optional[List[HardwareComponentInstance]] = None
    assignments: Optional[List[HardwareAssignment]] = None
    power: Optional[HardwarePowerConfiguration] = None
    applicability: Optional[HardwareApplicability] = None


class HardwareFinding(_StrictModel):
    severity: FindingSeverity
    code: str
    message: str
    field_path: Optional[str] = None
    node_id: Optional[str] = None
    edge_id: Optional[str] = None
    remediation: Optional[str] = None


class HardwareValidationResult(_StrictModel):
    configuration_id: str
    version: int
    configuration_hash: str
    topology_fingerprint: str
    catalog_snapshot_sha256: str
    ok: bool
    findings: List[HardwareFinding]
    validated_at: datetime


class HardwareBuildBinding(_StrictModel):
    audit_id: str
    configuration_id: str
    version: int
    configuration_hash: str
    topology_fingerprint: str
    catalog_snapshot_sha256: str
    materialization_hash: str
    artifact_sha256: str
    artifact_signature_b64: str
    artifact_url: str
    artifact_role: Literal["hardware_preflight"]
    compiler: str
    mcu_profile: str
    elf_sha256: str
    elf_path: str
    map_sha256: str
    map_path: str
    hardware_config_source_sha256: str
    state: Literal["succeeded"] = "succeeded"
    built_at: datetime


class HardwareMaterializationResult(_StrictModel):
    configuration_id: str
    version: int
    configuration_hash: str
    catalog_snapshot_sha256: str
    topology_fingerprint: str
    manifest_hash: str
    manifest_path: str
    header_path: str
    source_path: str
    cmake_path: str


class _FirmwareProducerInput(_StrictModel):
    """Smallest honest input consumed by ``hw_build._produce_firmware``.

    The low-level producer only selects a BSP from ``board_id``.  The legacy
    public ``BuildRequest`` also carries mission-policy fields used by its own
    compatibility endpoint; inventing those fields here would stamp an
    unrelated policy into a HardwareConfigurationV2 build.
    """

    board_id: str


class HardwareConfigurationRecord(_StrictModel):
    configuration_id: str
    owner_actor: str
    version: int = Field(1, ge=1)
    configuration: HardwareConfigurationV2
    configuration_hash: str
    topology_fingerprint: str
    catalog_snapshot_sha256: str
    created_at: datetime
    updated_at: datetime
    supersedes_configuration_id: Optional[str] = None
    archived_at: Optional[datetime] = None
    archived_by: Optional[str] = None
    validation_result: Optional[HardwareValidationResult] = None
    build_result: Optional[HardwareBuildBinding] = None
    signed_at: Optional[datetime] = None
    signed_by: Optional[str] = None
    signed_hash: Optional[str] = None
    signature_b64: Optional[str] = None
    signed_manifest: Optional["HardwareArtifactManifest"] = None


class HardwareTopologyNode(_StrictModel):
    node_id: str
    kind: Literal["board", "component", "rail"]
    label: str
    catalog_id: Optional[str] = None


class HardwareTopologyEdge(_StrictModel):
    edge_id: str
    kind: Literal["data", "power", "control", "pyro"]
    source_node_id: str
    target_node_id: str
    endpoint_id: Optional[str] = None
    transport: Optional[str] = None
    bus_instance: Optional[str] = None
    address_or_node: Optional[str] = None
    application_protocol_id: Optional[str] = None
    driver_id: Optional[str] = None
    connector_id: Optional[str] = None
    pin_aliases: List[str] = Field(default_factory=list)


class HardwareTopologyProjection(_StrictModel):
    configuration_id: str
    version: int
    catalog_snapshot_sha256: str
    topology_fingerprint: str
    nodes: List[HardwareTopologyNode]
    edges: List[HardwareTopologyEdge]


class _HardwareEvidenceModel(_StrictModel):
    """Strict, finite measurement schema for authority-bearing evidence."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


def _validate_evidence_channel_ids(value: List[str]) -> List[str]:
    if any(_EDGE_ID_RE.fullmatch(channel_id) is None for channel_id in value):
        raise ValueError("evidence channel ids must be canonical topology edge ids")
    if len(set(value)) != len(value):
        raise ValueError("evidence channel ids must be unique")
    return value


class HardwareEvidenceProducer(_HardwareEvidenceModel):
    kind: Literal["hal"]
    implementation_id: str = Field(..., min_length=1, max_length=128)
    device_identity: str = Field(..., min_length=1, max_length=256)
    # Contract: maximum samples used by any measurement row in this capture.
    # A physical preflight where every device probe failed still carries
    # durable failure evidence, so zero is admissible at this envelope level.
    # Every legacy evidence row remains strictly positive in its own schema.
    sample_count: StrictInt = Field(..., ge=0)


class _HardwareEvidencePayloadBase(_HardwareEvidenceModel):
    schema_version: Literal[1] = 1
    kind: EvidenceKind
    configuration_id: str = Field(..., min_length=1, max_length=128)
    configuration_version: StrictInt = Field(..., ge=1)
    topology_fingerprint: str
    probe_channel_ids: List[str] = Field(..., min_length=1, max_length=1024)

    @field_validator("topology_fingerprint")
    @classmethod
    def _payload_fingerprint(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("payload topology_fingerprint must be lowercase SHA-256")
        return value

    @field_validator("probe_channel_ids")
    @classmethod
    def _payload_probe_channel_ids(cls, value: List[str]) -> List[str]:
        return _validate_evidence_channel_ids(value)


class HardwareInventoryObservation(_HardwareEvidenceModel):
    component_instance_id: str
    catalog_id: str
    device_identity: str = Field(..., min_length=1, max_length=256)
    health: Literal["healthy", "degraded", "failed"]
    sample_count: StrictInt = Field(..., gt=0)

    @field_validator("component_instance_id")
    @classmethod
    def _inventory_instance_id(cls, value: str) -> str:
        if _INSTANCE_ID_RE.fullmatch(value) is None:
            raise ValueError("inventory component_instance_id is invalid")
        return value

    @field_validator("catalog_id")
    @classmethod
    def _inventory_catalog_id(cls, value: str) -> str:
        if not value.startswith("component/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("inventory catalog_id must be canonical component/<id>")
        return value


class HardwareInventoryEvidencePayload(_HardwareEvidencePayloadBase):
    kind: Literal["inventory"]
    devices: List[HardwareInventoryObservation] = Field(..., min_length=1, max_length=256)

    @field_validator("devices")
    @classmethod
    def _unique_inventory_devices(
        cls, value: List[HardwareInventoryObservation]
    ) -> List[HardwareInventoryObservation]:
        ids = [row.component_instance_id for row in value]
        if len(set(ids)) != len(ids):
            raise ValueError("inventory devices must be unique by component_instance_id")
        return sorted(value, key=lambda row: row.component_instance_id)


class HardwareWiringObservation(_HardwareEvidenceModel):
    channel_id: str
    channel_kind: Literal["data", "power", "control", "pyro"]
    continuity_ok: StrictBool
    readback_ok: StrictBool
    sample_count: StrictInt = Field(..., gt=0)

    @field_validator("channel_id")
    @classmethod
    def _wiring_channel_id(cls, value: str) -> str:
        return _validate_evidence_channel_ids([value])[0]


class HardwareWiringEvidencePayload(_HardwareEvidencePayloadBase):
    kind: Literal["wiring"]
    channels: List[HardwareWiringObservation] = Field(..., min_length=1, max_length=1024)

    @field_validator("channels")
    @classmethod
    def _unique_wiring_channels(
        cls, value: List[HardwareWiringObservation]
    ) -> List[HardwareWiringObservation]:
        ids = [row.channel_id for row in value]
        if len(set(ids)) != len(ids):
            raise ValueError("wiring channels must be unique by channel_id")
        return sorted(value, key=lambda row: row.channel_id)


CalibrationScalarOrVector = Union[
    StrictFloat,
    tuple[StrictFloat, StrictFloat, StrictFloat],
]


class HardwareCalibrationObservation(_HardwareEvidenceModel):
    """One silicon-backed calibration fit for one configured sensor role."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
        populate_by_name=True,
        serialize_by_alias=True,
    )

    component_instance_id: str = Field(..., alias="componentInstanceId")
    sensor_id: CalibrationSensorId = Field(..., alias="sensorId")
    channel_ids: List[str] = Field(..., min_length=1, max_length=64, alias="channelIds")
    source: Literal["hardware"]
    fitted_at: datetime = Field(..., alias="fittedAt")
    sample_count: StrictInt = Field(..., gt=0, alias="sampleCount")
    residual_rms: StrictFloat = Field(..., ge=0.0, alias="residualRms")
    bias: CalibrationScalarOrVector
    scale: CalibrationScalarOrVector
    hard_iron: Optional[tuple[StrictFloat, StrictFloat, StrictFloat]] = Field(
        None, alias="hardIron"
    )
    soft_iron: Optional[
        tuple[
            tuple[StrictFloat, StrictFloat, StrictFloat],
            tuple[StrictFloat, StrictFloat, StrictFloat],
            tuple[StrictFloat, StrictFloat, StrictFloat],
        ]
    ] = Field(None, alias="softIron")
    zero_offset: Optional[StrictFloat] = Field(None, alias="zeroOffset")
    notes: Optional[str] = Field(None, max_length=512)

    @field_validator("component_instance_id")
    @classmethod
    def _calibration_instance_id(cls, value: str) -> str:
        if _INSTANCE_ID_RE.fullmatch(value) is None:
            raise ValueError("calibration componentInstanceId is invalid")
        return value

    @field_validator("channel_ids")
    @classmethod
    def _calibration_channel_ids(cls, value: List[str]) -> List[str]:
        return _validate_evidence_channel_ids(value)

    @field_validator("fitted_at")
    @classmethod
    def _timezone_aware_fit(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("calibration fittedAt must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _sensor_shape_contract(self) -> "HardwareCalibrationObservation":
        is_vector_sensor = self.sensor_id in {"accel", "gyro", "mag"}
        if is_vector_sensor:
            if not isinstance(self.bias, tuple) or not isinstance(self.scale, tuple):
                raise ValueError(f"{self.sensor_id} bias and scale must be three-vectors")
            if any(value <= 0.0 for value in self.scale):
                raise ValueError("vector calibration scale entries must be positive")
        else:
            if isinstance(self.bias, tuple) or isinstance(self.scale, tuple):
                raise ValueError(f"{self.sensor_id} bias and scale must be scalar")
            if self.scale <= 0.0:
                raise ValueError("scalar calibration scale must be positive")
            if self.zero_offset is None:
                raise ValueError(f"{self.sensor_id} calibration requires zeroOffset")
        if self.sensor_id != "mag" and (self.hard_iron is not None or self.soft_iron is not None):
            raise ValueError("hardIron/softIron are valid only for magnetometer fits")
        return self


class HardwareCalibrationEvidencePayload(_HardwareEvidencePayloadBase):
    kind: Literal["calibration"]
    calibrations: List[HardwareCalibrationObservation] = Field(..., min_length=1, max_length=512)

    @field_validator("calibrations")
    @classmethod
    def _unique_calibrations(
        cls, value: List[HardwareCalibrationObservation]
    ) -> List[HardwareCalibrationObservation]:
        keys = [(row.component_instance_id, row.sensor_id) for row in value]
        if len(set(keys)) != len(keys):
            raise ValueError("calibrations must be unique by componentInstanceId and sensorId")
        return sorted(value, key=lambda row: (row.component_instance_id, row.sensor_id))


class HardwareActuatorObservation(_HardwareEvidenceModel):
    channel_id: str
    command_normalized: StrictFloat = Field(..., ge=-1.0, le=1.0)
    feedback_normalized: StrictFloat = Field(..., ge=-1.0, le=1.0)
    settled: StrictBool
    sample_count: StrictInt = Field(..., gt=0)

    @field_validator("channel_id")
    @classmethod
    def _actuator_channel_id(cls, value: str) -> str:
        return _validate_evidence_channel_ids([value])[0]


class HardwareActuatorEvidencePayload(_HardwareEvidencePayloadBase):
    kind: Literal["actuator"]
    channels: List[HardwareActuatorObservation] = Field(..., min_length=1, max_length=256)

    @field_validator("channels")
    @classmethod
    def _unique_actuator_channels(
        cls, value: List[HardwareActuatorObservation]
    ) -> List[HardwareActuatorObservation]:
        ids = [row.channel_id for row in value]
        if len(set(ids)) != len(ids):
            raise ValueError("actuator channels must be unique by channel_id")
        return sorted(value, key=lambda row: row.channel_id)


class HardwarePowerRailObservation(_HardwareEvidenceModel):
    rail_id: str
    nominal_voltage_v: StrictFloat = Field(..., gt=0.0)
    current_limit_a: StrictFloat = Field(..., gt=0.0)
    measured_voltage_v: StrictFloat = Field(..., ge=0.0)
    measured_current_a: StrictFloat = Field(..., ge=0.0)
    sample_count: StrictInt = Field(..., gt=0)

    @field_validator("rail_id")
    @classmethod
    def _evidence_rail_id(cls, value: str) -> str:
        if not value.startswith("rail/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("power evidence rail_id must be canonical rail/<id>")
        return value


class HardwarePowerEvidencePayload(_HardwareEvidencePayloadBase):
    kind: Literal["power"]
    rails: List[HardwarePowerRailObservation] = Field(..., min_length=1, max_length=128)

    @field_validator("rails")
    @classmethod
    def _unique_power_rails(
        cls, value: List[HardwarePowerRailObservation]
    ) -> List[HardwarePowerRailObservation]:
        ids = [row.rail_id for row in value]
        if len(set(ids)) != len(ids):
            raise ValueError("power evidence rails must be unique by rail_id")
        return sorted(value, key=lambda row: row.rail_id)


class HardwareCommsObservation(_HardwareEvidenceModel):
    channel_id: str
    transmitted_frames: StrictInt = Field(..., gt=0)
    received_frames: StrictInt = Field(..., ge=0)
    crc_errors: StrictInt = Field(..., ge=0)
    timeout_count: StrictInt = Field(..., ge=0)
    max_round_trip_ms: StrictFloat = Field(..., ge=0.0)
    sample_count: StrictInt = Field(..., gt=0)

    @field_validator("channel_id")
    @classmethod
    def _comms_channel_id(cls, value: str) -> str:
        return _validate_evidence_channel_ids([value])[0]

    @model_validator(mode="after")
    def _frame_sample_contract(self) -> "HardwareCommsObservation":
        if self.transmitted_frames != self.sample_count:
            raise ValueError("comms sample_count must equal transmitted_frames")
        if self.received_frames > self.transmitted_frames:
            raise ValueError("received_frames cannot exceed transmitted_frames")
        return self


class HardwareCommsEvidencePayload(_HardwareEvidencePayloadBase):
    kind: Literal["comms"]
    channels: List[HardwareCommsObservation] = Field(..., min_length=1, max_length=128)

    @field_validator("channels")
    @classmethod
    def _unique_comms_channels(
        cls, value: List[HardwareCommsObservation]
    ) -> List[HardwareCommsObservation]:
        ids = [row.channel_id for row in value]
        if len(set(ids)) != len(ids):
            raise ValueError("comms channels must be unique by channel_id")
        return sorted(value, key=lambda row: row.channel_id)


class HardwarePreflightDeviceObservation(_HardwareEvidenceModel):
    component_instance_id: str
    catalog_id: str
    endpoint_id: str
    driver_id: str
    device_identity: Optional[str] = Field(None, min_length=1, max_length=256)
    status: HardwarePreflightDeviceStatus
    fault_code: HardwarePreflightFaultCode
    probe_attempt_count: StrictInt = Field(..., gt=0)
    sample_count: StrictInt = Field(..., ge=0)
    sample: Optional["HardwarePreflightDeviceSample"] = None

    @field_validator("component_instance_id")
    @classmethod
    def _preflight_instance_id(cls, value: str) -> str:
        if _INSTANCE_ID_RE.fullmatch(value) is None:
            raise ValueError("preflight component_instance_id is invalid")
        return value

    @field_validator("catalog_id")
    @classmethod
    def _preflight_catalog_id(cls, value: str) -> str:
        if not value.startswith("component/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("preflight catalog_id must be canonical component/<id>")
        return value

    @field_validator("endpoint_id")
    @classmethod
    def _preflight_endpoint_id(cls, value: str) -> str:
        if not value.startswith("endpoint/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("preflight endpoint_id must be canonical endpoint/<id>")
        return value

    @field_validator("driver_id")
    @classmethod
    def _preflight_driver_id(cls, value: str) -> str:
        if not value.startswith("driver/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("preflight driver_id must be canonical driver/<id>")
        return value

    @model_validator(mode="after")
    def _status_matches_probe_result(self) -> "HardwarePreflightDeviceObservation":
        if self.status == "ready":
            if self.fault_code != "none":
                raise ValueError("ready preflight device must have fault_code='none'")
            if self.device_identity is None:
                raise ValueError("ready preflight device requires a physical device_identity")
            if self.sample_count <= 0:
                raise ValueError("ready preflight device requires at least one sample")
        elif self.fault_code == "none":
            raise ValueError("failed preflight device requires a non-none fault_code")
        return self


class HardwarePreflightDeviceSample(_HardwareEvidenceModel):
    """Fixed-point target sample decoded from the mPilot SWD mailbox."""

    timestamp_us: StrictInt = Field(..., ge=0)
    sample_kind: Literal["imu", "mag", "baro", "power", "storage", "unknown"]
    gyro_rad_s: Optional[Tuple[StrictFloat, StrictFloat, StrictFloat]] = None
    accel_m_s2: Optional[Tuple[StrictFloat, StrictFloat, StrictFloat]] = None
    field_mgauss: Optional[Tuple[StrictFloat, StrictFloat, StrictFloat]] = None
    pressure_pa: Optional[StrictFloat] = None
    altitude_m: Optional[StrictFloat] = None
    voltage_v: Optional[StrictFloat] = None
    current_a: Optional[StrictFloat] = None
    power_w: Optional[StrictFloat] = None
    shunt_voltage_v: Optional[StrictFloat] = None
    temperature_c: Optional[StrictFloat] = None


class HardwarePreflightEvidencePayload(_HardwareEvidencePayloadBase):
    """Target-boot report read from the physical mPilot mailbox.

    The running image echoes the configuration/catalog/topology identity. The
    SWD collector separately hashes the connected target's FLASH against the
    server-owned firmware artifact before adding the remaining build-chain
    identity. A caller cannot submit this body directly; it only enters
    through the trusted physical capture.
    """

    kind: Literal["hardware_preflight"]
    configuration_purpose: Literal["hardware_preflight"]
    measurement_source: Literal["physical_sensor_bus"]
    board_id: str
    configuration_hash: str
    catalog_snapshot_sha256: str
    build_audit_id: str = Field(..., min_length=1, max_length=128)
    artifact_role: Literal["hardware_preflight"]
    artifact_sha256: str
    elf_sha256: str
    materialization_hash: str
    hardware_config_source_sha256: str
    boot_id: str = Field(..., min_length=1, max_length=128)
    processor_identity: str = Field(..., min_length=1, max_length=256)
    target_overall_status: StrictInt = Field(..., ge=1, le=10)
    memory_self_test_passed: StrictBool
    peripheral_bringup_status: StrictInt = Field(..., ge=0, le=12)
    devices: List[HardwarePreflightDeviceObservation] = Field(..., min_length=1, max_length=256)

    @field_validator("board_id")
    @classmethod
    def _preflight_board_id(cls, value: str) -> str:
        if not value.startswith("board/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("preflight board_id must be canonical board/<id>")
        return value

    @field_validator(
        "configuration_hash",
        "catalog_snapshot_sha256",
        "artifact_sha256",
        "elf_sha256",
        "materialization_hash",
        "hardware_config_source_sha256",
    )
    @classmethod
    def _preflight_digest(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("preflight build identities must be lowercase SHA-256")
        return value

    @field_validator("devices")
    @classmethod
    def _unique_preflight_devices(
        cls, value: List[HardwarePreflightDeviceObservation]
    ) -> List[HardwarePreflightDeviceObservation]:
        ids = [row.component_instance_id for row in value]
        if len(set(ids)) != len(ids):
            raise ValueError("preflight devices must be unique by component_instance_id")
        return sorted(value, key=lambda row: row.component_instance_id)

    @model_validator(mode="after")
    def _overall_status_matches_report(self) -> "HardwarePreflightEvidencePayload":
        constituents_passed = (
            self.memory_self_test_passed
            and self.peripheral_bringup_status == 0
            and all(row.status == "ready" for row in self.devices)
        )
        if (self.target_overall_status == 1) is not constituents_passed:
            raise ValueError(
                "preflight target_overall_status contradicts memory, peripheral, "
                "or device probe results"
            )
        return self


class HardwareLiveBoardSnapshot(_StrictModel):
    """Observation-only Assemble snapshot read directly from the target."""

    source: Literal["swd_preflight_mailbox"]
    board_id: str
    configuration_id: str
    configuration_version: int = Field(..., ge=0)
    configuration_hash: str
    catalog_snapshot_sha256: str
    topology_fingerprint: str
    report_sha256: str
    captured_at: datetime
    processor_identity: str = Field(..., min_length=1, max_length=256)
    target_overall_status: StrictInt = Field(..., ge=1, le=10)
    memory_self_test_passed: StrictBool
    peripheral_bringup_status: StrictInt = Field(..., ge=0, le=12)
    matches_configuration: StrictBool
    mismatch_fields: List[str] = Field(default_factory=list)
    devices: List[HardwarePreflightDeviceObservation] = Field(..., min_length=1, max_length=256)

    @field_validator("board_id")
    @classmethod
    def _live_board_id(cls, value: str) -> str:
        if not value.startswith("board/") or _CANONICAL_ID_RE.fullmatch(value) is None:
            raise ValueError("live board_id must be canonical board/<id>")
        return value

    @field_validator(
        "configuration_hash",
        "catalog_snapshot_sha256",
        "topology_fingerprint",
        "report_sha256",
    )
    @classmethod
    def _live_digest(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("live snapshot digests must be lowercase SHA-256")
        return value


HardwarePreflightDeviceObservation.model_rebuild()


HardwareEvidencePayload = Annotated[
    Union[
        HardwareInventoryEvidencePayload,
        HardwareWiringEvidencePayload,
        HardwareCalibrationEvidencePayload,
        HardwareActuatorEvidencePayload,
        HardwarePowerEvidencePayload,
        HardwareCommsEvidencePayload,
        HardwarePreflightEvidencePayload,
    ],
    Field(discriminator="kind"),
]


def _evidence_payload_max_sample_count(payload: HardwareEvidencePayload) -> int:
    if isinstance(payload, HardwareInventoryEvidencePayload):
        rows = payload.devices
    elif isinstance(payload, HardwarePreflightEvidencePayload):
        rows = payload.devices
    elif isinstance(payload, HardwareCalibrationEvidencePayload):
        rows = payload.calibrations
    elif isinstance(payload, HardwarePowerEvidencePayload):
        rows = payload.rails
    else:
        rows = payload.channels
    return max(row.sample_count for row in rows)


def _derive_evidence_passed(payload: HardwareEvidencePayload) -> bool:
    """Derive the verdict from typed measurements and server-owned limits."""

    if isinstance(payload, HardwareInventoryEvidencePayload):
        return all(row.health == "healthy" for row in payload.devices)
    if isinstance(payload, HardwarePreflightEvidencePayload):
        return (
            payload.target_overall_status == 1
            and payload.memory_self_test_passed
            and payload.peripheral_bringup_status == 0
            and all(row.status == "ready" for row in payload.devices)
        )
    if isinstance(payload, HardwareWiringEvidencePayload):
        return all(row.continuity_ok and row.readback_ok for row in payload.channels)
    if isinstance(payload, HardwareCalibrationEvidencePayload):
        return all(
            row.residual_rms <= _CALIBRATION_RESIDUAL_LIMITS[row.sensor_id]
            for row in payload.calibrations
        )
    if isinstance(payload, HardwareActuatorEvidencePayload):
        return all(
            row.settled
            and abs(row.feedback_normalized - row.command_normalized)
            <= _ACTUATOR_TRACKING_ERROR_MAX_NORMALIZED
            for row in payload.channels
        )
    if isinstance(payload, HardwarePowerEvidencePayload):
        return all(
            abs(row.measured_voltage_v - row.nominal_voltage_v)
            <= max(
                _POWER_RAIL_VOLTAGE_ABS_TOL_V,
                row.nominal_voltage_v * _POWER_RAIL_VOLTAGE_REL_TOL,
            )
            and row.measured_current_a <= row.current_limit_a
            for row in payload.rails
        )
    return all(
        row.received_frames == row.transmitted_frames
        and row.crc_errors == 0
        and row.timeout_count == 0
        and row.max_round_trip_ms <= _COMMS_ROUND_TRIP_MAX_MS
        for row in payload.channels
    )


class HardwareEvidenceCaptureRequest(_StrictModel):
    kind: EvidenceKind
    configuration_version: int = Field(..., ge=1)
    topology_fingerprint: str

    @field_validator("topology_fingerprint")
    @classmethod
    def _capture_fingerprint(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("topology_fingerprint must be lowercase SHA-256")
        return value


class HardwareEvidenceCaptureResult(_StrictModel):
    """Measurement body returned only by the trusted device-HAL adapter."""

    producer: HardwareEvidenceProducer
    payload: HardwareEvidencePayload
    measured_at: datetime

    @field_validator("measured_at")
    @classmethod
    def _timezone_aware_measurement(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("measured_at must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _sample_count_matches_measurements(self) -> "HardwareEvidenceCaptureResult":
        expected = _evidence_payload_max_sample_count(self.payload)
        if self.producer.sample_count != expected:
            raise ValueError(
                "producer.sample_count must equal the maximum payload row sample_count"
            )
        return self


class HardwareEvidenceCreate(_StrictModel):
    kind: EvidenceKind
    source: Literal["hardware"]
    configuration_version: int = Field(..., ge=1)
    topology_fingerprint: str
    # The default exists only so corrupt/legacy rows fail through the envelope
    # consistency validator with a precise mismatch.  Opaque pre-contract
    # evidence is intentionally non-replayable as physical authority.
    probe_channel_ids: List[str] = Field(default_factory=list, max_length=1024)
    producer: HardwareEvidenceProducer
    passed: StrictBool
    payload: HardwareEvidencePayload
    measured_at: datetime

    @field_validator("topology_fingerprint")
    @classmethod
    def _fingerprint(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("topology_fingerprint must be lowercase SHA-256")
        return value

    @field_validator("probe_channel_ids")
    @classmethod
    def _probe_channel_ids(cls, value: List[str]) -> List[str]:
        return _validate_evidence_channel_ids(value)

    @field_validator("measured_at")
    @classmethod
    def _stored_measurement_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("measured_at must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _server_derived_evidence_envelope(self) -> "HardwareEvidenceCreate":
        if self.kind != self.payload.kind:
            raise ValueError("evidence kind must match payload kind")
        if self.configuration_version != self.payload.configuration_version:
            raise ValueError("evidence version must match payload version")
        if self.topology_fingerprint != self.payload.topology_fingerprint:
            raise ValueError("evidence fingerprint must match payload fingerprint")
        if self.probe_channel_ids != self.payload.probe_channel_ids:
            raise ValueError("evidence probe channels must match payload probe channels")
        if self.producer.sample_count != _evidence_payload_max_sample_count(self.payload):
            raise ValueError("producer.sample_count must match payload measurement rows")
        if isinstance(self.payload, HardwareCalibrationEvidencePayload) and any(
            row.fitted_at != self.measured_at for row in self.payload.calibrations
        ):
            raise ValueError("calibration fittedAt must match evidence measured_at")
        if self.passed is not _derive_evidence_passed(self.payload):
            raise ValueError("evidence passed must equal the server-derived payload verdict")
        return self


class HardwareEvidenceRecord(HardwareEvidenceCreate):
    evidence_id: str
    configuration_id: str
    payload_sha256: str
    recorded_at: datetime
    recorded_by: str

    @field_validator("payload_sha256")
    @classmethod
    def _payload_digest_shape(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("payload_sha256 must be lowercase SHA-256")
        return value

    @model_validator(mode="after")
    def _record_payload_integrity(self) -> "HardwareEvidenceRecord":
        if self.configuration_id != self.payload.configuration_id:
            raise ValueError("record configuration_id must match payload configuration_id")
        expected_hash = _sha256(_model_dict(self.payload))
        if self.payload_sha256 != expected_hash:
            raise ValueError("payload_sha256 does not match the typed evidence payload")
        return self


class HardwarePreflightSafetyAcknowledgements(_StrictModel):
    """Operator attestations required immediately before an SWD write.

    ``Literal[True]`` is deliberate: omission, false, strings, and numeric
    stand-ins all fail request validation.  These fields are safety interlocks
    and audit statements, not measured hardware evidence.
    """

    board_only_connected: Literal[True]
    actuator_power_isolated: Literal[True]
    pyro_power_isolated: Literal[True]
    current_limited_supply_enabled: Literal[True]
    swd_wiring_verified: Literal[True]


class HardwarePreflightFlashRequest(_StrictModel):
    expected_build_audit_id: str = Field(..., min_length=1, max_length=128)
    safety: HardwarePreflightSafetyAcknowledgements


class HardwarePreflightFlashResponse(_StrictModel):
    configuration_id: str
    version: int = Field(..., ge=1)
    configuration_hash: str
    topology_fingerprint: str
    catalog_snapshot_sha256: str
    build_audit_id: str
    artifact_sha256: str
    readback_sha256: str
    flash_address: str
    bytes_written: int = Field(..., gt=0)
    tool: str
    device_identity: str
    flashed_at: datetime
    evidence: HardwareEvidenceRecord

    @field_validator(
        "configuration_hash",
        "topology_fingerprint",
        "catalog_snapshot_sha256",
        "artifact_sha256",
        "readback_sha256",
    )
    @classmethod
    def _preflight_digest_shape(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("preflight identity digests must be lowercase SHA-256")
        return value

    @model_validator(mode="after")
    def _preflight_readback_matches_artifact(self) -> "HardwarePreflightFlashResponse":
        if self.readback_sha256 != self.artifact_sha256:
            raise ValueError("readback_sha256 must match artifact_sha256")
        return self


class HardwareSignRequest(_StrictModel):
    expected_version: int = Field(..., ge=1)
    expected_configuration_hash: str
    expected_topology_fingerprint: str

    @field_validator("expected_configuration_hash", "expected_topology_fingerprint")
    @classmethod
    def _sign_digest(cls, value: str) -> str:
        if _SHA256_RE.fullmatch(value) is None:
            raise ValueError("expected hash must be lowercase SHA-256")
        return value


class HardwareArtifactManifest(_StrictModel):
    schema_version: Literal[2] = SCHEMA_VERSION
    configuration_id: str
    version: int
    configuration_hash: str
    topology_fingerprint: str
    catalog_snapshot_sha256: str
    identity: HardwareIdentityBinding
    evidence_hashes: Dict[str, str]
    build_artifact_sha256: str
    build_artifact_role: Literal["hardware_preflight"]
    materialization_hash: str
    signed_at: datetime
    signed_by: str


class HardwareSignResponse(_StrictModel):
    configuration_id: str
    version: int
    signed_hash: str
    signature_b64: str
    manifest: HardwareArtifactManifest


HardwareConfigurationRecord.model_rebuild()


class HardwareConfigurationRecordCorruptError(_record_durability.RecordCorruptError):
    """A durable hardware configuration row failed Pydantic replay."""


class HardwareConfigurationIdentityError(RuntimeError):
    """Authoring and firmware materialization identities diverged."""


class HardwareConfigurationArtifactVerificationError(RuntimeError):
    """A persisted firmware/signature artifact failed authority verification."""


class HardwareFixedDeviceProjectionError(RuntimeError):
    """Catalog facts cannot produce an exact fixed-device board tuple."""


class HardwareAssignmentFabricProjectionError(RuntimeError):
    """Catalog facts cannot close an authored runtime endpoint fabric."""


_LOCK = threading.RLock()
_MATERIALIZATION_LOCK = threading.Lock()
_DB_INIT_LOCK = threading.Lock()
_STORE: Dict[str, HardwareConfigurationRecord] = {}
_DB_INITIALIZED = False
_DB_PATH = Path(
    os.environ.get(
        "JIHAD_HARDWARE_CONFIG_DB_PATH",
        str(Path(__file__).resolve().parent / "hardware_configurations.db"),
    )
).expanduser()
_MATERIALIZATION_ROOT = Path(
    os.environ.get(
        "JIHAD_HARDWARE_MATERIALIZATION_ROOT",
        str(Path(__file__).resolve().parents[3] / "data" / "builds" / "hardware-configurations"),
    )
).expanduser()


def _db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _ensure_db() -> None:
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    with _DB_INIT_LOCK:
        if _DB_INITIALIZED:
            return
        _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _db_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hardware_configurations (
                    configuration_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hardware_configuration_evidence (
                    evidence_id TEXT PRIMARY KEY,
                    configuration_id TEXT NOT NULL,
                    configuration_version INTEGER NOT NULL,
                    topology_fingerprint TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    FOREIGN KEY(configuration_id)
                        REFERENCES hardware_configurations(configuration_id)
                )
                """
            )
            rows = conn.execute(
                "SELECT configuration_id, payload_json FROM hardware_configurations"
            ).fetchall()
        loaded: Dict[str, HardwareConfigurationRecord] = {}
        for row_id, raw in rows:
            try:
                payload = json.loads(raw)
                record = HardwareConfigurationRecord.model_validate(payload)
            except (json.JSONDecodeError, ValidationError, TypeError) as exc:
                raise HardwareConfigurationRecordCorruptError(
                    f"hardware configuration row {row_id!r} is corrupt: {type(exc).__name__}: {exc}"
                ) from exc
            if record.configuration_id != row_id:
                raise HardwareConfigurationRecordCorruptError(
                    f"hardware configuration row key {row_id!r} does not match "
                    f"payload id {record.configuration_id!r}"
                )
            loaded[row_id] = record
        with _LOCK:
            _STORE.clear()
            _STORE.update(loaded)
        _DB_INITIALIZED = True


def _persist_record(record: HardwareConfigurationRecord) -> None:
    payload = json.dumps(_model_dict(record), sort_keys=True, separators=(",", ":"))
    with _db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO hardware_configurations(configuration_id, payload_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(configuration_id) DO UPDATE SET
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (record.configuration_id, payload, record.updated_at.isoformat()),
        )
        conn.commit()


def _persist_evidence(record: HardwareEvidenceRecord) -> None:
    payload = json.dumps(_model_dict(record), sort_keys=True, separators=(",", ":"))
    with _db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO hardware_configuration_evidence(
                evidence_id, configuration_id, configuration_version,
                topology_fingerprint, kind, payload_json, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.evidence_id,
                record.configuration_id,
                record.configuration_version,
                record.topology_fingerprint,
                record.kind,
                payload,
                record.recorded_at.isoformat(),
            ),
        )
        conn.commit()


def _load_evidence(configuration_id: str) -> List[HardwareEvidenceRecord]:
    _ensure_db()
    with _db_conn() as conn:
        rows = conn.execute(
            """
            SELECT evidence_id, payload_json
            FROM hardware_configuration_evidence
            WHERE configuration_id=?
            ORDER BY recorded_at ASC, evidence_id ASC
            """,
            (configuration_id,),
        ).fetchall()
    out: List[HardwareEvidenceRecord] = []
    for evidence_id, raw in rows:
        try:
            payload = json.loads(raw)
            row = HardwareEvidenceRecord.model_validate(payload)
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            raise HardwareConfigurationRecordCorruptError(
                f"hardware evidence row {evidence_id!r} is corrupt: {type(exc).__name__}: {exc}"
            ) from exc
        out.append(row)
    return out


def _simulate_restart_for_tests() -> None:
    global _DB_INITIALIZED
    with _LOCK:
        _STORE.clear()
    _DB_INITIALIZED = False
    _ensure_db()


def _catalog_payload() -> Dict[str, Any]:
    """Return the canonical catalog without depending on its HTTP layer."""
    from . import hardware_catalog_v2

    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    if isinstance(catalog, BaseModel):
        return catalog.model_dump(mode="json")
    if isinstance(catalog, dict):
        return dict(catalog)
    raise RuntimeError("HardwareCatalogV2 loader returned an unsupported value")


def _catalog_hash(catalog: Mapping[str, Any]) -> str:
    stamped = catalog.get("snapshot_sha256")
    if isinstance(stamped, str) and _SHA256_RE.fullmatch(stamped):
        return stamped
    payload = dict(catalog)
    payload.pop("snapshot_sha256", None)
    return _sha256(payload)


def _configuration_topology_payload(
    configuration: HardwareConfigurationV2,
    catalog_snapshot_sha256: str,
) -> Dict[str, Any]:
    assignment_rows: List[Dict[str, Any]] = []
    for assignment in configuration.assignments:
        row = _model_dict(assignment, exclude_none=True)
        row["pin_aliases"] = sorted(row["pin_aliases"])
        assignment_rows.append(row)
    return {
        "schema_version": SCHEMA_VERSION,
        "catalog_snapshot_sha256": catalog_snapshot_sha256,
        "board": _model_dict(configuration.board),
        "components": sorted(
            (_model_dict(item) for item in configuration.components),
            key=lambda item: item["instance_id"],
        ),
        "assignments": sorted(
            assignment_rows,
            key=lambda item: (item["board_endpoint_id"], item["component_instance_id"]),
        ),
        "power": {
            "battery_instance_id": configuration.power.battery_instance_id,
            "rails": sorted(
                (_model_dict(item, exclude_none=True) for item in configuration.power.rails),
                key=lambda item: item["rail_id"],
            ),
            "known_loads": sorted(
                (_model_dict(item) for item in configuration.power.known_loads),
                key=lambda item: (item["rail_id"], item["component_instance_id"]),
            ),
        },
    }


def compute_topology_fingerprint(
    configuration: HardwareConfigurationV2,
    catalog_snapshot_sha256: str,
) -> str:
    return _sha256(_configuration_topology_payload(configuration, catalog_snapshot_sha256))


def _stamp_configuration(
    configuration: HardwareConfigurationV2,
    catalog_snapshot_sha256: str,
    *,
    configuration_id: str,
    version: int,
) -> tuple[HardwareConfigurationV2, str, str]:
    candidate = configuration.model_copy(deep=True)
    topology = compute_topology_fingerprint(candidate, catalog_snapshot_sha256)
    candidate.validation = HardwareValidationIdentity(
        catalog_snapshot_sha256=catalog_snapshot_sha256,
        topology_fingerprint=topology,
    )
    # The durable record and the flight materializer must share one canonical
    # representation.  In particular, the materializer sorts set-like lists
    # and makes optional values explicit; hashing the raw authored list order
    # here would create two identities for the same generated firmware input.
    from . import hardware_materializer

    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "configuration_id": configuration_id,
        "version": version,
        **_model_dict(candidate),
    }
    normalized = hardware_materializer.canonicalize_hardware_configuration(
        snapshot,
        catalog_snapshot_sha256,
        # Stage 6 is a durable authoring workspace.  A board-only draft must
        # be saveable even though validate/materialize/build remain strictly
        # closed until at least one runtime assignment exists.
        require_runtime_assignments=False,
    )
    normalized_configuration = {
        key: value
        for key, value in normalized.items()
        if key not in {"configuration_id", "version"}
    }
    candidate = HardwareConfigurationV2.model_validate(normalized_configuration)
    config_hash = hardware_materializer.compute_hardware_configuration_hash(
        normalized,
        catalog_snapshot_sha256,
        require_runtime_assignments=False,
    )
    return candidate, config_hash, topology


def _stamp_configuration_or_422(
    configuration: HardwareConfigurationV2,
    catalog_snapshot_sha256: str,
    *,
    configuration_id: str,
    version: int,
) -> tuple[HardwareConfigurationV2, str, str]:
    from . import hardware_materializer

    try:
        return _stamp_configuration(
            configuration,
            catalog_snapshot_sha256,
            configuration_id=configuration_id,
            version=version,
        )
    except hardware_materializer.HardwareMaterializationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "hardware_configuration_not_materializable",
                "message": str(exc),
            },
        ) from exc


def _assignment_edge_id(assignment: HardwareAssignment) -> str:
    """Return the single stable identity shared by canvas, findings, and HAL."""

    return _sha256(
        {
            "endpoint": assignment.board_endpoint_id,
            "instance": assignment.component_instance_id,
            "transport": assignment.transport,
            "bus": assignment.bus_instance,
            "address": assignment.address_or_node,
        }
    )[:24]


def project_topology(record: HardwareConfigurationRecord) -> HardwareTopologyProjection:
    cfg = record.configuration
    nodes: List[HardwareTopologyNode] = [
        HardwareTopologyNode(
            node_id=cfg.board.component_id,
            kind="board",
            label=cfg.board.component_id.removeprefix("board/"),
            catalog_id=cfg.board.component_id,
        )
    ]
    for component in sorted(cfg.components, key=lambda item: item.instance_id):
        nodes.append(
            HardwareTopologyNode(
                node_id=component.instance_id,
                kind="component",
                label=f"{component.role} · {component.instance_id}",
                catalog_id=component.catalog_id,
            )
        )
    for rail in sorted(cfg.power.rails, key=lambda item: item.rail_id):
        nodes.append(
            HardwareTopologyNode(
                node_id=rail.rail_id,
                kind="rail",
                label=rail.rail_id.removeprefix("rail/"),
                catalog_id=rail.rail_id,
            )
        )

    role_by_instance = {item.instance_id: item.role for item in cfg.components}
    edges: List[HardwareTopologyEdge] = []
    for rail in sorted(cfg.power.rails, key=lambda item: item.rail_id):
        if rail.source_instance_id is None:
            continue
        edges.append(
            HardwareTopologyEdge(
                edge_id=_sha256(
                    {
                        "power_source": rail.source_instance_id,
                        "rail": rail.rail_id,
                    }
                )[:24],
                kind="power",
                source_node_id=rail.source_instance_id,
                target_node_id=rail.rail_id,
            )
        )
    for assignment in sorted(
        cfg.assignments,
        key=lambda item: (item.board_endpoint_id, item.component_instance_id),
    ):
        role = role_by_instance[assignment.component_instance_id]
        edge_kind: Literal["data", "power", "control", "pyro"] = "data"
        if role in {"actuator", "fin-actuator", "tvc", "rcs"}:
            edge_kind = "control"
        elif role in {"pyro", "igniter"}:
            edge_kind = "pyro"
        edges.append(
            HardwareTopologyEdge(
                edge_id=_assignment_edge_id(assignment),
                kind=edge_kind,
                source_node_id=cfg.board.component_id,
                target_node_id=assignment.component_instance_id,
                endpoint_id=assignment.board_endpoint_id,
                transport=assignment.transport,
                bus_instance=assignment.bus_instance,
                address_or_node=assignment.address_or_node,
                application_protocol_id=assignment.application_protocol_id,
                driver_id=assignment.driver_id,
                connector_id=assignment.connector_id,
                pin_aliases=list(assignment.pin_aliases),
            )
        )
        if assignment.power_rail_id is not None:
            edges.append(
                HardwareTopologyEdge(
                    edge_id=_sha256(
                        {
                            "rail": assignment.power_rail_id,
                            "instance": assignment.component_instance_id,
                        }
                    )[:24],
                    kind="power",
                    source_node_id=assignment.power_rail_id,
                    target_node_id=assignment.component_instance_id,
                )
            )
    return HardwareTopologyProjection(
        configuration_id=record.configuration_id,
        version=record.version,
        catalog_snapshot_sha256=record.catalog_snapshot_sha256,
        topology_fingerprint=record.topology_fingerprint,
        nodes=nodes,
        edges=edges,
    )


def project_probe_plan(record: HardwareConfigurationRecord) -> HardwareProbePlan:
    """Project the provider-owned diagnostic channels for this configuration.

    The authored topology may include devices that are physically installed
    later.  Board preflight must therefore consume a bounded provider plan
    instead of blindly demanding every topology edge from the bare-board flash.
    """

    try:
        return _project_provider_probe_plan(record)
    except HardwareProbePlanError as exc:
        if "has no hardware_probe_provider" not in str(exc):
            raise

    topology = project_topology(record)
    channels = [
        HardwareProbeChannel(
            channel_id=edge.edge_id,
            kind=edge.kind,
            source_node_id=edge.source_node_id,
            target_node_id=edge.target_node_id,
            endpoint_id=edge.endpoint_id,
            transport=edge.transport,
            bus_instance=edge.bus_instance,
            address_or_node=edge.address_or_node,
            application_protocol_id=edge.application_protocol_id,
            driver_id=edge.driver_id,
            connector_id=edge.connector_id,
            pin_aliases=list(edge.pin_aliases),
        )
        for edge in topology.edges
    ]
    entries = [
        HardwareProbeEntry(
            probe_key=f"legacy/{channel.channel_id}",
            source_kind="endpoint",
            endpoint_id=channel.endpoint_id,
            endpoint_slot=(
                channel.endpoint_id.rsplit("/", 1)[-1]
                if channel.endpoint_id is not None
                else None
            ),
            component_instance_id=channel.target_node_id
            if channel.target_node_id.startswith("component") is False
            else None,
            component_catalog_id=None,
            requirement="configured_external",
            board_preflight_policy="required",
            assemble_policy="continuous",
            observability="identity_and_sample",
            sample_schema_id="legacy_topology_channel_v1",
            safety_class="read_only_passive",
            handler_id="legacy.topology_channel",
            source="py_glue/m13_py/server/hardware_configurations.py",
            selected=True,
            required_for_board_preflight=True,
            channel_ids=[channel.channel_id],
            transport=channel.transport,
            bus_instance=channel.bus_instance,
            address_or_node=channel.address_or_node,
            application_protocol_id=channel.application_protocol_id,
            driver_id=channel.driver_id,
            connector_id=channel.connector_id,
            pin_aliases=list(channel.pin_aliases),
        )
        for channel in channels
    ]
    payload = {
        "schema_version": 1,
        "configuration_id": record.configuration_id,
        "version": record.version,
        "configuration_hash": record.configuration_hash,
        "catalog_snapshot_sha256": topology.catalog_snapshot_sha256,
        "topology_fingerprint": topology.topology_fingerprint,
        "board_id": record.configuration.board.component_id,
        "provider_id": "legacy-topology-projection",
        "provider_contract_version": 1,
        "transport": "swd_mailbox",
        "command_policy": "observation_only",
        "max_report_bytes": 8192,
        "required_probe_keys": [entry.probe_key for entry in entries],
        "deferred_probe_keys": [],
        "prohibited_probe_keys": [],
        "channel_ids": [channel.channel_id for channel in channels],
        "channels": [channel.model_dump(mode="json") for channel in channels],
        "entries": [entry.model_dump(mode="json") for entry in entries],
    }
    return finalize_probe_plan(payload)


def _rows_by_id(rows: Any, *keys: str) -> Dict[str, Dict[str, Any]]:
    if not isinstance(rows, list):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_id: Optional[str] = None
        for key in keys:
            value = row.get(key)
            if isinstance(value, str):
                row_id = value
                break
        if row_id:
            out[row_id] = row
    return out


def _catalog_string_set(row: Mapping[str, Any], key: str) -> set[str]:
    value = row.get(key)
    if not isinstance(value, list):
        return set()
    return {item for item in value if isinstance(item, str) and item}


def _catalog_positive_float(row: Mapping[str, Any], key: str) -> Optional[float]:
    value = row.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) <= 0.0
    ):
        return None
    return float(value)


def _catalog_positive_int(row: Mapping[str, Any], key: str) -> Optional[int]:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _fixed_device_current(
    component: Mapping[str, Any],
) -> tuple[float, str]:
    stats = component.get("stats")
    if not isinstance(stats, dict):
        raise HardwareFixedDeviceProjectionError(
            f"{component.get('id')!r} has no typed power facts"
        )
    for key, basis in (
        ("current_max_a", "manufacturer_maximum"),
        ("current_peak_a", "manufacturer_peak"),
        ("current_typ_a", "manufacturer_typical"),
    ):
        current = _catalog_positive_float(stats, key)
        if current is not None:
            return current, basis
    raise HardwareFixedDeviceProjectionError(
        f"{component.get('id')!r} has no positive sourced current fact"
    )


def _fixed_device_voltage(component: Mapping[str, Any]) -> float:
    stats = component.get("stats")
    voltage = _catalog_positive_float(stats, "voltage_v") if isinstance(stats, dict) else None
    if voltage is None:
        raise HardwareFixedDeviceProjectionError(
            f"{component.get('id')!r} has no positive nominal voltage fact"
        )
    return voltage


def _normalize_actuator_channel_assignments(
    *,
    raw_assignments: List[Dict[str, Any]],
    raw_components: List[Dict[str, Any]],
    catalog_components: Mapping[str, Dict[str, Any]],
    catalog_endpoints: Mapping[str, Dict[str, Any]],
) -> None:
    """Fill derived actuator channel maps without overriding authored maps."""

    instances = {
        str(row.get("instance_id")): row
        for row in raw_components
        if isinstance(row.get("instance_id"), str)
    }
    for assignment in raw_assignments:
        existing = assignment.get("actuator_channels")
        if isinstance(existing, list) and existing:
            continue
        instance_id = assignment.get("component_instance_id")
        endpoint_id = assignment.get("board_endpoint_id")
        if not isinstance(instance_id, str) or not isinstance(endpoint_id, str):
            continue
        instance = instances.get(instance_id)
        endpoint = catalog_endpoints.get(endpoint_id)
        if instance is None or endpoint is None:
            continue
        component_id = instance.get("catalog_id")
        component = catalog_components.get(component_id) if isinstance(component_id, str) else None
        if component is None:
            continue
        bindings = _actuator_channel_bindings_for_tuple(
            endpoint=endpoint,
            component=component,
        )
        if bindings:
            assignment["actuator_channels"] = bindings


def _fixed_device_tuple(
    *,
    endpoint_id: str,
    endpoint: Mapping[str, Any],
    components: Mapping[str, Dict[str, Any]],
    drivers: Mapping[str, Dict[str, Any]],
) -> tuple[Dict[str, Any], Dict[str, Any], Optional[str], float, float, str]:
    expected_driver = endpoint.get("driver_id")
    driver_candidates = (
        [expected_driver] if isinstance(expected_driver, str) and expected_driver else []
    )
    compatible_driver_ids = _catalog_string_set(endpoint, "compatible_driver_ids")
    if not compatible_driver_ids:
        compatible_driver_ids = _catalog_string_set(endpoint, "driver_ids")
    if not compatible_driver_ids:
        if isinstance(expected_driver, str):
            compatible_driver_ids = {expected_driver}
    resolved: list[tuple[Dict[str, Any], Dict[str, Any]]] = []
    for driver_id in driver_candidates:
        if driver_id not in compatible_driver_ids:
            continue
        driver = drivers.get(driver_id)
        if driver is None or driver.get("runtime_status") not in {
            None,
            *_AVAILABLE_RUNTIME_STATUSES,
        }:
            continue
        endpoint_ids = _catalog_string_set(driver, "endpoint_ids")
        if endpoint_ids and endpoint_id not in endpoint_ids:
            continue
        component_ids = _catalog_string_set(endpoint, "compatible_item_ids") & _catalog_string_set(
            driver, "component_ids"
        )
        for component_id in sorted(component_ids):
            component = components.get(component_id)
            if component is None or component.get("runtime_status") not in {
                None,
                *_AVAILABLE_RUNTIME_STATUSES,
            }:
                continue
            if component.get("category") != endpoint.get("role"):
                continue
            resolved.append((driver, component))
    if len(resolved) != 1:
        raise HardwareFixedDeviceProjectionError(
            f"{endpoint_id!r} resolves to {len(resolved)} available driver/component tuples"
        )
    driver, component = resolved[0]
    protocol_ids = sorted(
        _catalog_string_set(endpoint, "compatible_protocol_ids")
        & _catalog_string_set(driver, "protocol_ids")
    )
    protocol_id = protocol_ids[0] if protocol_ids else None
    voltage = _fixed_device_voltage(component)
    current, current_basis = _fixed_device_current(component)
    return driver, component, protocol_id, voltage, current, current_basis


def _configuration_with_fixed_board_devices(
    payload: Mapping[str, Any],
    catalog: Mapping[str, Any],
) -> HardwareConfigurationV2:
    """Project soldered board devices into flight or board-preflight drafts.

    The operator authors installation hardware only.  Fixed board identity is
    reconstructed from the current catalog on create, board changes, and
    rebind. Existing exact fixed assignments are retained so historical
    stable instance ids and authored shared rails do not churn.  An mPilot
    preflight still projects the complete immutable RC06 onboard set owned by
    the target mailbox collector, but configured external installations remain
    in the durable configuration and are classified by the board probe provider
    as required, deferred assemble checks, or prohibited actions.
    """

    candidate = dict(payload)
    purpose = candidate.get("configuration_purpose", "flight")
    if purpose not in {"flight", "hardware_preflight"}:
        return HardwareConfigurationV2.model_validate(candidate)
    board_selection = candidate.get("board")
    if not isinstance(board_selection, dict):
        return HardwareConfigurationV2.model_validate(candidate)
    board_id = board_selection.get("component_id")
    boards = _rows_by_id(catalog.get("boards"), "component_id", "board_id", "id")
    board = boards.get(board_id) if isinstance(board_id, str) else None
    if board is None:
        return HardwareConfigurationV2.model_validate(candidate)

    components = _rows_by_id(catalog.get("components"), "component_id", "catalog_id", "id")
    drivers = _rows_by_id(catalog.get("drivers"), "driver_id", "id")
    all_endpoints = _rows_by_id(catalog.get("endpoints"), "endpoint_id", "id")
    all_endpoints.update(_rows_by_id(board.get("endpoints"), "endpoint_id", "id"))
    fixed_endpoint_ids = {
        endpoint_id
        for endpoint_id, endpoint in all_endpoints.items()
        if endpoint.get("binding_domain") == "onboard"
    }
    selected_fixed_endpoints = {
        endpoint_id: endpoint
        for endpoint_id, endpoint in all_endpoints.items()
        if endpoint.get("board_id") == board_id and endpoint.get("binding_domain") == "onboard"
    }
    if purpose == "hardware_preflight":
        if board_id != "board/mpilot-h753":
            return HardwareConfigurationV2.model_validate(candidate)
        from . import mpilot_preflight_swd

        supported_endpoint_ids = frozenset(mpilot_preflight_swd.PREFLIGHT_ENDPOINT_IDS)
        selected_fixed_endpoints = {
            endpoint_id: endpoint
            for endpoint_id, endpoint in selected_fixed_endpoints.items()
            if endpoint_id in supported_endpoint_ids
        }

    raw_components = [dict(row) for row in candidate.get("components", []) if isinstance(row, dict)]
    raw_assignments = [
        dict(row) for row in candidate.get("assignments", []) if isinstance(row, dict)
    ]
    removed_instance_ids = {
        str(row.get("component_instance_id"))
        for row in raw_assignments
        if row.get("board_endpoint_id") in fixed_endpoint_ids
        and row.get("board_endpoint_id") not in selected_fixed_endpoints
    }
    raw_assignments = [
        row
        for row in raw_assignments
        if row.get("board_endpoint_id") not in fixed_endpoint_ids
        or row.get("board_endpoint_id") in selected_fixed_endpoints
    ]
    retained_assignment_instances = {
        str(row.get("component_instance_id")) for row in raw_assignments
    }
    raw_components = [
        row
        for row in raw_components
        if row.get("instance_id") not in removed_instance_ids
        or row.get("instance_id") in retained_assignment_instances
    ]

    power = candidate.get("power")
    raw_power = dict(power) if isinstance(power, dict) else {}
    raw_rails = [dict(row) for row in raw_power.get("rails", []) if isinstance(row, dict)]
    raw_loads = [
        dict(row)
        for row in raw_power.get("known_loads", [])
        if isinstance(row, dict) and row.get("component_instance_id") not in removed_instance_ids
    ]
    assignments_by_endpoint = {str(row.get("board_endpoint_id")): row for row in raw_assignments}
    components_by_instance = {str(row.get("instance_id")): row for row in raw_components}
    rails_by_id = {str(row.get("rail_id")): row for row in raw_rails}
    load_keys = {
        (str(row.get("component_instance_id")), str(row.get("rail_id"))) for row in raw_loads
    }

    for endpoint_id, endpoint in sorted(selected_fixed_endpoints.items()):
        if endpoint.get("runtime_status") not in {
            None,
            *_AVAILABLE_RUNTIME_STATUSES,
        }:
            raise HardwareFixedDeviceProjectionError(
                f"fixed endpoint {endpoint_id!r} is not runtime available"
            )
        (
            driver,
            component,
            protocol_id,
            voltage,
            current,
            current_basis,
        ) = _fixed_device_tuple(
            endpoint_id=endpoint_id,
            endpoint=endpoint,
            components=components,
            drivers=drivers,
        )
        slot = str(endpoint.get("slot") or endpoint_id.rsplit("/", 1)[-1])
        instance_id = f"onboard-{slot}"
        assignment = assignments_by_endpoint.get(endpoint_id)
        if assignment is not None:
            instance_id = str(assignment.get("component_instance_id"))
        existing_component = components_by_instance.get(instance_id)
        if existing_component is None:
            component_row = {
                "instance_id": instance_id,
                "catalog_id": component.get("id") or component.get("component_id"),
                "role": component.get("category"),
                "redundancy_group": (
                    f"navigation-{slot}" if endpoint.get("role") == "imu" else None
                ),
            }
            raw_components.append(component_row)
            components_by_instance[instance_id] = component_row
        elif existing_component.get("catalog_id") != (
            component.get("id") or component.get("component_id")
        ):
            raise HardwareFixedDeviceProjectionError(
                f"fixed instance {instance_id!r} conflicts with catalog component "
                f"{existing_component.get('catalog_id')!r}"
            )

        rail_id = f"rail/onboard-{slot}"
        if assignment is None:
            assignment = {
                "component_instance_id": instance_id,
                "board_endpoint_id": endpoint_id,
                "transport": str(
                    endpoint.get("transport") or next(iter(endpoint.get("transports", [])), "")
                ).casefold(),
                "bus_instance": endpoint.get("bus_instance"),
                "address_or_node": endpoint.get("address_or_node"),
                "application_protocol_id": protocol_id,
                "driver_id": driver.get("id") or driver.get("driver_id"),
                "power_rail_id": rail_id,
                "connector_id": endpoint.get("connector_id"),
                "pin_aliases": list(endpoint.get("pin_aliases", [])),
            }
            raw_assignments.append(assignment)
            assignments_by_endpoint[endpoint_id] = assignment
        elif not assignment.get("power_rail_id"):
            assignment["power_rail_id"] = rail_id
        else:
            rail_id = str(assignment["power_rail_id"])

        if rail_id not in rails_by_id:
            rail = {
                "rail_id": rail_id,
                "nominal_voltage_v": voltage,
                "current_limit_a": current,
                "source_instance_id": raw_power.get("battery_instance_id"),
            }
            raw_rails.append(rail)
            rails_by_id[rail_id] = rail
        load_key = (instance_id, rail_id)
        if load_key not in load_keys:
            raw_loads.append(
                {
                    "component_instance_id": instance_id,
                    "rail_id": rail_id,
                    "current_max_a": current,
                    "evidence_basis": current_basis,
                }
            )
            load_keys.add(load_key)

    referenced_rail_ids = {
        str(row.get("power_rail_id")) for row in raw_assignments if row.get("power_rail_id")
    } | {str(row.get("rail_id")) for row in raw_loads}
    raw_rails = [
        row
        for row in raw_rails
        if not str(row.get("rail_id", "")).startswith("rail/onboard-")
        or str(row.get("rail_id")) in referenced_rail_ids
    ]
    raw_power["rails"] = raw_rails
    raw_power["known_loads"] = raw_loads
    _normalize_actuator_channel_assignments(
        raw_assignments=raw_assignments,
        raw_components=raw_components,
        catalog_components=components,
        catalog_endpoints=all_endpoints,
    )
    candidate["components"] = raw_components
    candidate["assignments"] = raw_assignments
    candidate["power"] = raw_power
    return HardwareConfigurationV2.model_validate(candidate)


def _configuration_with_catalog_power_projection(
    payload: Mapping[str, Any],
    catalog: Mapping[str, Any],
) -> HardwareConfigurationV2:
    """Fill missing power topology from source-backed component facts.

    Runtime endpoint projection proves that an installed component has a real
    board path.  When the same catalog row also publishes a nominal voltage
    and a positive maximum, peak, or typical current, the authority service
    can deterministically close the remaining power draft without asking the
    operator to retype those facts.  Existing rail, load, and source choices
    are retained; ambiguous authored multi-rail installations remain
    fail-loud instead of being guessed.
    """

    candidate = dict(payload)
    raw_components = [dict(row) for row in candidate.get("components", []) if isinstance(row, dict)]
    raw_assignments = [
        dict(row) for row in candidate.get("assignments", []) if isinstance(row, dict)
    ]
    raw_power_value = candidate.get("power")
    raw_power = dict(raw_power_value) if isinstance(raw_power_value, dict) else {}
    raw_rails = [dict(row) for row in raw_power.get("rails", []) if isinstance(row, dict)]
    raw_loads = [dict(row) for row in raw_power.get("known_loads", []) if isinstance(row, dict)]

    battery_instance_ids = {
        str(row.get("instance_id"))
        for row in raw_components
        if row.get("role") == "battery" and row.get("instance_id")
    }
    primary_battery = raw_power.get("battery_instance_id")
    if primary_battery is None and len(battery_instance_ids) == 1:
        primary_battery = next(iter(battery_instance_ids))
        raw_power["battery_instance_id"] = primary_battery
    sourced_battery = str(primary_battery) if primary_battery in battery_instance_ids else None

    rails_by_id = {str(row.get("rail_id")): row for row in raw_rails}
    if sourced_battery is not None:
        for rail in raw_rails:
            if rail.get("source_instance_id") is None:
                rail["source_instance_id"] = sourced_battery

    components = _rows_by_id(catalog.get("components"), "component_id", "catalog_id", "id")
    endpoints = _rows_by_id(catalog.get("endpoints"), "endpoint_id", "id")
    assignments_by_instance: Dict[str, list[Dict[str, Any]]] = {}
    for assignment in raw_assignments:
        instance_id = assignment.get("component_instance_id")
        if isinstance(instance_id, str):
            assignments_by_instance.setdefault(instance_id, []).append(assignment)
    loads_by_key = {
        (str(row.get("component_instance_id")), str(row.get("rail_id"))): row for row in raw_loads
    }

    passive_roles = {"battery", "structure", "passive"}
    for instance in sorted(raw_components, key=lambda row: str(row.get("instance_id", ""))):
        instance_id = instance.get("instance_id")
        catalog_id = instance.get("catalog_id")
        if (
            not isinstance(instance_id, str)
            or not isinstance(catalog_id, str)
            or instance.get("role") in passive_roles
        ):
            continue
        instance_assignments = assignments_by_instance.get(instance_id, [])
        if not instance_assignments:
            continue
        component = components.get(catalog_id)
        if component is None:
            continue
        try:
            voltage = _fixed_device_voltage(component)
        except HardwareFixedDeviceProjectionError:
            # Missing catalog facts are an explicit validation finding, not a
            # license to fabricate a supply voltage.
            continue
        try:
            current, current_basis = _fixed_device_current(component)
        except HardwareFixedDeviceProjectionError:
            current = None
            current_basis = None

        endpoint_limits: list[float] = []
        for assignment in instance_assignments:
            endpoint_id = assignment.get("board_endpoint_id")
            endpoint = endpoints.get(endpoint_id) if isinstance(endpoint_id, str) else None
            if endpoint is None:
                continue
            endpoint_voltage = _catalog_positive_float(endpoint, "power_supply_voltage_v")
            endpoint_current = _catalog_positive_float(endpoint, "power_current_limit_a")
            if (
                endpoint_voltage is not None
                and endpoint_current is not None
                and endpoint.get("power_limit_kind") in {
                    "connector_protection",
                    "reference_design_regulator_capacity",
                }
                and isinstance(endpoint.get("power_limit_source"), str)
                and math.isclose(
                    endpoint_voltage,
                    voltage,
                    rel_tol=1e-6,
                    abs_tol=1e-9,
                )
            ):
                endpoint_limits.append(endpoint_current)
        if endpoint_limits:
            first_limit = endpoint_limits[0]
            if all(
                math.isclose(value, first_limit, rel_tol=1e-6, abs_tol=1e-9)
                for value in endpoint_limits[1:]
            ) and (current is None or first_limit >= current):
                # A source-backed endpoint bound is a conservative authored
                # load allocation, not a claim about manufacturer consumption.
                current = first_limit
                current_basis = "engineering_limit"
        if current is None or current_basis is None:
            # No component maximum/peak/typical value and no complete sourced
            # endpoint envelope: keep the missing-power finding explicit.
            continue

        assigned_rail_ids = {
            str(row.get("power_rail_id"))
            for row in instance_assignments
            if row.get("power_rail_id")
        }
        if len(assigned_rail_ids) > 1:
            # The operator has described a split/multi-rail installation.  A
            # single catalog load cannot be apportioned safely between it.
            continue
        rail_id = next(iter(assigned_rail_ids)) if assigned_rail_ids else f"rail/{instance_id}"
        rail = rails_by_id.get(rail_id)
        if rail is None:
            rail = {
                "rail_id": rail_id,
                "nominal_voltage_v": voltage,
                "current_limit_a": current,
                "source_instance_id": sourced_battery,
            }
            raw_rails.append(rail)
            rails_by_id[rail_id] = rail
        elif rail.get("source_instance_id") is None and sourced_battery is not None:
            rail["source_instance_id"] = sourced_battery

        for assignment in instance_assignments:
            if assignment.get("power_rail_id") is None:
                assignment["power_rail_id"] = rail_id

        load_key = (instance_id, rail_id)
        existing_load = loads_by_key.get(load_key)
        if existing_load is None:
            raw_loads.append(
                {
                    "component_instance_id": instance_id,
                    "rail_id": rail_id,
                    "current_max_a": current,
                    "evidence_basis": current_basis,
                }
            )
            loads_by_key[load_key] = raw_loads[-1]
        elif (
            rail_id == f"rail/{instance_id}"
            and current_basis == "engineering_limit"
            and existing_load.get("evidence_basis") == "manufacturer_typical"
        ):
            previous_current = _catalog_positive_float(existing_load, "current_max_a")
            if previous_current is not None and current >= previous_current:
                existing_load["current_max_a"] = current
                existing_load["evidence_basis"] = current_basis
                rail_current = _catalog_positive_float(rail, "current_limit_a")
                if rail_current is not None and math.isclose(
                    rail_current,
                    previous_current,
                    rel_tol=1e-6,
                    abs_tol=1e-9,
                ):
                    rail["current_limit_a"] = current

    raw_power["rails"] = raw_rails
    raw_power["known_loads"] = raw_loads
    _normalize_actuator_channel_assignments(
        raw_assignments=raw_assignments,
        raw_components=raw_components,
        catalog_components=components,
        catalog_endpoints=endpoints,
    )
    candidate["assignments"] = raw_assignments
    candidate["power"] = raw_power
    return HardwareConfigurationV2.model_validate(candidate)


def _runtime_protocol_for_assignment(
    *,
    endpoint: Mapping[str, Any],
    driver_id: str,
    driver: Mapping[str, Any],
    protocols: Mapping[str, Dict[str, Any]],
    board_profile: str,
) -> tuple[bool, Optional[str]]:
    endpoint_protocols = _catalog_string_set(endpoint, "compatible_protocol_ids")
    driver_protocols = _catalog_string_set(driver, "protocol_ids")
    protocol_is_declared = bool(endpoint_protocols or driver_protocols)
    transport = str(endpoint.get("transport") or "").casefold()
    resolved: list[str] = []
    for protocol_id in sorted(endpoint_protocols & driver_protocols):
        protocol = protocols.get(protocol_id)
        if protocol is None or protocol.get("runtime_status") not in {
            None,
            *_AVAILABLE_RUNTIME_STATUSES,
        }:
            continue
        implementation_path = protocol.get("implementation_path")
        if not isinstance(implementation_path, str) or not implementation_path:
            continue
        if transport not in {str(item).casefold() for item in (protocol.get("transports") or [])}:
            continue
        if driver_id not in _catalog_string_set(protocol, "driver_ids"):
            continue
        profiles = _catalog_string_set(protocol, "applicable_profiles")
        if profiles and board_profile not in profiles:
            continue
        resolved.append(protocol_id)
    if protocol_is_declared:
        return len(resolved) == 1, resolved[0] if len(resolved) == 1 else None
    return True, None


def _actuator_channel_bindings_for_tuple(
    *,
    endpoint: Mapping[str, Any],
    component: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    if component.get("category") not in {"fin-actuator", "tvc", "rcs", "motor"}:
        return []
    endpoint_capacity = _catalog_positive_int(endpoint, "capacity")
    stats = component.get("stats") if isinstance(component.get("stats"), Mapping) else {}
    channel_count = _catalog_positive_int(stats, "channel_count")
    if channel_count is None:
        # A board endpoint that exposes one or more concrete actuator output
        # lanes already carries the electrical/protocol channel count.  This
        # keeps generic catalog actuators usable without forcing the operator
        # to retype a channel table by hand.
        channel_count = endpoint_capacity
    physical_channels: list[int] = []
    raw_servo_ids = stats.get("servo_ids") if isinstance(stats, Mapping) else None
    if isinstance(raw_servo_ids, str):
        for item in raw_servo_ids.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                parsed = int(item, 0)
            except ValueError:
                physical_channels = []
                break
            if parsed <= 0:
                physical_channels = []
                break
            physical_channels.append(parsed)
    if physical_channels:
        channel_count = len(physical_channels)
    if channel_count is None:
        return []
    if endpoint_capacity is not None:
        channel_count = min(channel_count, endpoint_capacity)
    if channel_count <= 0:
        return []
    if not physical_channels:
        physical_channels = list(range(1, channel_count + 1))
    return [
        {
            "logical_index": index,
            "physical_channel": physical_channels[index],
            "actuator_id": str(physical_channels[index]),
        }
        for index in range(channel_count)
    ]


def _runtime_assignment_for_endpoint(
    *,
    endpoint_id: str,
    endpoint: Mapping[str, Any],
    component_id: str,
    component: Mapping[str, Any],
    board_profile: str,
    drivers: Mapping[str, Dict[str, Any]],
    protocols: Mapping[str, Dict[str, Any]],
    power_rail_id: Optional[str],
) -> Optional[Dict[str, Any]]:
    if endpoint.get("runtime_status") not in {
        None,
        *_AVAILABLE_RUNTIME_STATUSES,
    }:
        return None
    if component.get("runtime_status") not in {
        None,
        *_AVAILABLE_RUNTIME_STATUSES,
    }:
        return None
    if component_id not in _catalog_string_set(endpoint, "compatible_item_ids"):
        return None
    if endpoint.get("role") != component.get("category"):
        return None
    if _catalog_positive_int(endpoint, "capacity") is None:
        return None

    endpoint_voltage = _catalog_positive_float(endpoint, "electrical_level_v")
    endpoint_standard = endpoint.get("electrical_standard")
    endpoint_bandwidth = _catalog_positive_float(endpoint, "bandwidth_hz")
    compatible_driver_ids = _catalog_string_set(endpoint, "compatible_driver_ids")
    if not compatible_driver_ids:
        default_driver_id = endpoint.get("driver_id")
        if isinstance(default_driver_id, str) and default_driver_id:
            compatible_driver_ids = {default_driver_id}

    # Installation endpoints can deliberately offer several drivers. The
    # selected component identity determines the one executable driver tuple;
    # endpoint.driver_id is only the board's legacy/default installation and
    # must not overwrite an operator-selected alternative.
    resolved_drivers: list[tuple[str, Mapping[str, Any], Optional[str]]] = []
    for driver_id in sorted(compatible_driver_ids):
        driver = drivers.get(driver_id)
        if driver is None or driver.get("runtime_status") not in {
            None,
            *_AVAILABLE_RUNTIME_STATUSES,
        }:
            continue
        if endpoint_id not in _catalog_string_set(driver, "endpoint_ids"):
            continue
        if component_id not in _catalog_string_set(driver, "component_ids"):
            continue
        if board_profile not in _catalog_string_set(driver, "applicable_profiles"):
            continue
        if not _catalog_string_set(driver, "implementation_paths"):
            continue

        driver_voltage = _catalog_positive_float(driver, "electrical_level_v")
        driver_standard = driver.get("electrical_standard")
        voltage_matches = (
            endpoint_voltage is not None
            and driver_voltage is not None
            and math.isclose(
                endpoint_voltage,
                driver_voltage,
                rel_tol=1e-6,
                abs_tol=1e-9,
            )
        )
        standard_matches = (
            isinstance(endpoint_standard, str)
            and endpoint_standard
            and endpoint_standard == driver_standard
        )
        if not voltage_matches and not standard_matches:
            continue
        if component.get("category") in _BANDWIDTH_REQUIRED_ROLES:
            driver_bandwidth = _catalog_positive_float(driver, "bandwidth_hz")
            if (
                endpoint_bandwidth is None
                or driver_bandwidth is None
                or endpoint_bandwidth > driver_bandwidth
            ):
                continue

        protocol_ok, protocol_id = _runtime_protocol_for_assignment(
            endpoint=endpoint,
            driver_id=driver_id,
            driver=driver,
            protocols=protocols,
            board_profile=board_profile,
        )
        if protocol_ok:
            resolved_drivers.append((driver_id, driver, protocol_id))

    # Zero matches means unavailable; multiple matches mean the catalog has
    # not supplied enough identity to make a deterministic DAL-B selection.
    if len(resolved_drivers) != 1:
        return None
    driver_id, driver, protocol_id = resolved_drivers[0]
    transport = str(endpoint.get("transport") or "").casefold()
    bus_instance = endpoint.get("bus_instance")
    if not transport or not isinstance(bus_instance, str) or not bus_instance:
        return None
    return {
        "board_endpoint_id": endpoint_id,
        "transport": transport,
        "bus_instance": bus_instance,
        "address_or_node": endpoint.get("address_or_node"),
        "application_protocol_id": protocol_id,
        "driver_id": driver_id,
        "power_rail_id": power_rail_id,
        "connector_id": endpoint.get("connector_id"),
        "pin_aliases": list(endpoint.get("pin_aliases") or []),
        "actuator_channels": _actuator_channel_bindings_for_tuple(
            endpoint=endpoint,
            component=component,
        ),
    }


def _runtime_endpoint_fabric(
    *,
    root_endpoint_id: str,
    endpoints: Mapping[str, Dict[str, Any]],
    component_id: str,
    component: Mapping[str, Any],
    board_id: str,
    board_profile: str,
    drivers: Mapping[str, Dict[str, Any]],
    protocols: Mapping[str, Dict[str, Any]],
    power_rail_id: Optional[str],
) -> Optional[Dict[str, Dict[str, Any]]]:
    resolved: Dict[str, Dict[str, Any]] = {}
    pending = [root_endpoint_id]
    while pending:
        endpoint_id = pending.pop()
        if endpoint_id in resolved:
            continue
        endpoint = endpoints.get(endpoint_id)
        if (
            endpoint is None
            or endpoint.get("board_id") != board_id
            or endpoint.get("binding_domain") != "installation"
        ):
            return None
        assignment = _runtime_assignment_for_endpoint(
            endpoint_id=endpoint_id,
            endpoint=endpoint,
            component_id=component_id,
            component=component,
            board_profile=board_profile,
            drivers=drivers,
            protocols=protocols,
            power_rail_id=power_rail_id,
        )
        if assignment is None:
            return None
        resolved[endpoint_id] = assignment
        pending.extend(sorted(_catalog_string_set(endpoint, "required_peer_endpoint_ids")))
    return resolved


def _configuration_with_runtime_assignment_fabrics(
    payload: Mapping[str, Any],
    catalog: Mapping[str, Any],
) -> HardwareConfigurationV2:
    """Close exact BSP endpoint fabrics in the authority service.

    The UI authors component choice and, only when several physical buses are
    possible, one endpoint choice.  This service owns deterministic endpoint,
    driver, protocol, pin and required-peer projection into the durable
    configuration consumed by topology, materialization and firmware build.
    """

    base = _configuration_with_fixed_board_devices(payload, catalog)
    candidate = _model_dict(base)
    board_id = base.board.component_id
    board_profile = base.board.board_profile
    components = _rows_by_id(catalog.get("components"), "component_id", "catalog_id", "id")
    drivers = _rows_by_id(catalog.get("drivers"), "driver_id", "id")
    protocols = _rows_by_id(catalog.get("protocols"), "protocol_id", "id")
    endpoints = _rows_by_id(catalog.get("endpoints"), "endpoint_id", "id")

    raw_assignments = [
        dict(row) for row in candidate.get("assignments", []) if isinstance(row, dict)
    ]
    assignments_by_instance: Dict[str, list[Dict[str, Any]]] = {}
    endpoint_owner: Dict[str, str] = {}
    for assignment in raw_assignments:
        instance_id = str(assignment.get("component_instance_id"))
        endpoint_id = str(assignment.get("board_endpoint_id"))
        assignments_by_instance.setdefault(instance_id, []).append(assignment)
        endpoint_owner[endpoint_id] = instance_id

    for instance in base.components:
        component = components.get(instance.catalog_id)
        if component is None or instance.role == "battery":
            continue
        existing = assignments_by_instance.get(instance.instance_id, [])
        power_rails = {
            str(row.get("power_rail_id")) for row in existing if row.get("power_rail_id")
        }
        power_rail_id = next(iter(power_rails)) if len(power_rails) == 1 else None

        fabrics: Dict[str, Dict[str, Dict[str, Any]]] = {}
        roots = [
            str(row.get("board_endpoint_id"))
            for row in existing
            if str(row.get("board_endpoint_id")) in endpoints
            and endpoints[str(row.get("board_endpoint_id"))].get("binding_domain") == "installation"
        ]
        if not roots:
            roots = sorted(
                endpoint_id
                for endpoint_id, endpoint in endpoints.items()
                if endpoint.get("board_id") == board_id
                and endpoint.get("binding_domain") == "installation"
                and instance.catalog_id in _catalog_string_set(endpoint, "compatible_item_ids")
            )
        for root_endpoint_id in roots:
            fabric = _runtime_endpoint_fabric(
                root_endpoint_id=root_endpoint_id,
                endpoints=endpoints,
                component_id=instance.catalog_id,
                component=component,
                board_id=board_id,
                board_profile=board_profile,
                drivers=drivers,
                protocols=protocols,
                power_rail_id=power_rail_id,
            )
            if fabric is None:
                continue
            fabric_key = "\0".join(sorted(fabric))
            fabrics[fabric_key] = fabric

        selected_fabrics: list[Dict[str, Dict[str, Any]]]
        if existing:
            selected_fabrics = list(fabrics.values())
        elif len(fabrics) == 1:
            selected_fabrics = [next(iter(fabrics.values()))]
        else:
            selected_fabrics = []
        required_assignments = {
            endpoint_id: assignment
            for fabric in selected_fabrics
            for endpoint_id, assignment in fabric.items()
        }
        for index, assignment in enumerate(raw_assignments):
            if assignment.get("component_instance_id") != instance.instance_id:
                continue
            endpoint_id = str(assignment.get("board_endpoint_id"))
            canonical = required_assignments.get(endpoint_id)
            if canonical is None:
                continue
            authored_power_rail_id = assignment.get("power_rail_id")
            raw_assignments[index] = {
                "component_instance_id": instance.instance_id,
                **canonical,
                "power_rail_id": (
                    authored_power_rail_id
                    if authored_power_rail_id is not None
                    else canonical.get("power_rail_id")
                ),
            }
        existing_endpoint_ids = {str(row.get("board_endpoint_id")) for row in existing}
        for endpoint_id in sorted(required_assignments):
            if endpoint_id in existing_endpoint_ids:
                continue
            owner = endpoint_owner.get(endpoint_id)
            if owner is not None and owner != instance.instance_id:
                raise HardwareAssignmentFabricProjectionError(
                    f"endpoint {endpoint_id!r} required by {instance.instance_id!r} "
                    f"is already assigned to {owner!r}"
                )
            assignment = {
                "component_instance_id": instance.instance_id,
                **required_assignments[endpoint_id],
            }
            raw_assignments.append(assignment)
            assignments_by_instance.setdefault(instance.instance_id, []).append(assignment)
            endpoint_owner[endpoint_id] = instance.instance_id

    candidate["assignments"] = raw_assignments
    return _configuration_with_catalog_power_projection(candidate, catalog)


def _configuration_with_fixed_board_devices_or_422(
    payload: Mapping[str, Any],
    catalog: Mapping[str, Any],
) -> HardwareConfigurationV2:
    try:
        return _configuration_with_runtime_assignment_fabrics(payload, catalog)
    except HardwareAssignmentFabricProjectionError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "runtime_assignment_fabric_projection_failed",
                "message": f"{type(exc).__name__}: {exc}",
            },
        ) from exc
    except HardwareFixedDeviceProjectionError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "fixed_board_device_projection_failed",
                "message": f"{type(exc).__name__}: {exc}",
            },
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "hardware_configuration_not_materializable",
                "errors": exc.errors(include_context=False),
            },
        ) from None


def _catalog_requires_authority_projection(
    configuration: HardwareConfigurationV2,
    catalog: Mapping[str, Any],
) -> bool:
    board_id = configuration.board.component_id
    boards = _rows_by_id(catalog.get("boards"), "component_id", "board_id", "id")
    endpoints = _rows_by_id(catalog.get("endpoints"), "endpoint_id", "id")
    board = boards.get(board_id)
    if board is not None:
        endpoints.update(_rows_by_id(board.get("endpoints"), "endpoint_id", "id"))
    selected_component_ids = {item.catalog_id for item in configuration.components}
    return any(
        endpoint.get("board_id") == board_id
        and (
            endpoint.get("binding_domain") == "onboard"
            or (
                endpoint.get("binding_domain") in {None, "installation"}
                and bool(
                    selected_component_ids & _catalog_string_set(endpoint, "compatible_item_ids")
                )
            )
        )
        for endpoint in endpoints.values()
    )


def validate_configuration_record(
    record: HardwareConfigurationRecord,
) -> HardwareValidationResult:
    catalog = _catalog_payload()
    catalog_hash = _catalog_hash(catalog)
    findings: List[HardwareFinding] = []
    cfg = record.configuration
    is_hardware_preflight = cfg.configuration_purpose == "hardware_preflight"

    if record.catalog_snapshot_sha256 != catalog_hash:
        findings.append(
            HardwareFinding(
                severity="error",
                code="catalog-snapshot-stale",
                message="The configuration is pinned to a catalog snapshot that is no longer current.",
                field_path="validation.catalog_snapshot_sha256",
                remediation="Rebind the configuration to the reviewed HardwareCatalogV2 snapshot.",
            )
        )

    boards = _rows_by_id(catalog.get("boards"), "component_id", "board_id", "id")
    components = _rows_by_id(catalog.get("components"), "component_id", "catalog_id", "id")
    protocols = _rows_by_id(catalog.get("protocols"), "protocol_id", "catalog_id", "id")
    drivers = _rows_by_id(catalog.get("drivers"), "driver_id", "id")
    all_endpoints = _rows_by_id(catalog.get("endpoints"), "endpoint_id", "id")
    board = boards.get(cfg.board.component_id)
    board_dal_target: Optional[str] = None
    if board is None:
        findings.append(
            HardwareFinding(
                severity="error",
                code="unknown-board",
                message=f"Board {cfg.board.component_id!r} is absent from HardwareCatalogV2.",
                field_path="board.component_id",
                node_id=cfg.board.component_id,
            )
        )
        endpoint_map: Dict[str, Dict[str, Any]] = {}
    else:
        endpoint_map = {
            endpoint_id: endpoint
            for endpoint_id, endpoint in all_endpoints.items()
            if endpoint.get("board_id") == cfg.board.component_id
        }
        # Transitional tolerance for a catalog producer that nests endpoint
        # rows under its board.  Top-level endpoints remain the canonical
        # representation; duplicate ids are bit-identical or the catalog
        # loader rejects them before this function runs.
        endpoint_map.update(_rows_by_id(board.get("endpoints"), "endpoint_id", "id"))
        if board.get("runtime_status") not in {None, *_AVAILABLE_RUNTIME_STATUSES}:
            unavailable_reason = str(
                board.get("unavailable_reason")
                or board.get("disabled_reason")
                or "Selected board is not materializable."
            )
            # A hardware-preflight configuration deliberately exercises a
            # source-backed subset of a board before the complete flight role
            # tuple exists.  Only the canonical-host-feasibility disablement
            # may be downgraded: missing BSP/pin-map sources, undeclared DAL,
            # or any selected unavailable endpoint remain hard errors below.
            preflight_subset_only = is_hardware_preflight and unavailable_reason.startswith(
                "Canonical host configuration is not feasible"
            )
            findings.append(
                HardwareFinding(
                    severity="warning" if preflight_subset_only else "error",
                    code=(
                        "board-flight-runtime-incomplete"
                        if preflight_subset_only
                        else "board-unavailable"
                    ),
                    message=unavailable_reason,
                    field_path="board.component_id",
                    node_id=cfg.board.component_id,
                    remediation=(
                        "Use this artifact only for hardware preflight; complete "
                        "the missing flight roles before selecting purpose='flight'."
                        if preflight_subset_only
                        else None
                    ),
                )
            )
        profile = board.get("board_profile") or board.get("profile")
        if isinstance(profile, str) and profile != cfg.board.board_profile:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="board-profile-mismatch",
                    message=f"Board profile is {profile!r}, not {cfg.board.board_profile!r}.",
                    field_path="board.board_profile",
                    node_id=cfg.board.component_id,
                )
            )
        raw_board_dal = board.get("dal_target")
        if isinstance(raw_board_dal, str) and raw_board_dal in _DAL_RANK:
            board_dal_target = raw_board_dal
        else:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="board-dal-undeclared",
                    message=(
                        "The selected board has no declared DAL ceiling in its "
                        "BSP manifest and cannot authorize a flight configuration."
                    ),
                    field_path="board.component_id",
                    node_id=cfg.board.component_id,
                )
            )

        raw_variants = board.get("variants")
        variants = (
            {
                str(row.get("id")): row
                for row in raw_variants
                if isinstance(row, dict) and isinstance(row.get("id"), str)
            }
            if isinstance(raw_variants, list)
            else {}
        )
        if variants:
            selected_variant = variants.get(cfg.board.variant_id or "")
            if cfg.board.variant_id is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="board-variant-unselected",
                        message=(
                            "This board family has revision-specific hardware; "
                            "select or physically detect the exact variant before "
                            "validation."
                        ),
                        field_path="board.variant_id",
                        node_id=cfg.board.component_id,
                    )
                )
            elif selected_variant is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="board-variant-unknown",
                        message=(
                            f"Variant {cfg.board.variant_id!r} is not declared by "
                            f"{cfg.board.component_id!r}."
                        ),
                        field_path="board.variant_id",
                        node_id=cfg.board.component_id,
                    )
                )
            elif selected_variant.get("runtime_status") == "unsupported_driver":
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="board-variant-driver-unsupported",
                        message=(
                            f"Variant {cfg.board.variant_id!r} is source-known but "
                            "one or more of its sensor drivers are not implemented "
                            "in this repository."
                        ),
                        field_path="board.variant_id",
                        node_id=cfg.board.component_id,
                    )
                )

            if selected_variant is not None:
                # V6X_N identifies only devices soldered to the FMU.  Keep
                # external GPS/radio/power/seeker/actuator choices independent;
                # they are validated by endpoint protocol/electrical contracts
                # later in this function, not by the board revision.
                selected_internal_tuples = sorted(
                    (
                        str(endpoint.get("role")),
                        assignment.bus_instance.upper(),
                        assignment.driver_id.removeprefix("driver/"),
                    )
                    for assignment in cfg.assignments
                    if (
                        (endpoint := endpoint_map.get(assignment.board_endpoint_id)) is not None
                        and (
                            endpoint.get("role") == "imu"
                            or (
                                endpoint.get("role") in {"baro", "mag"}
                                and assignment.bus_instance.upper() == "I2C4"
                            )
                        )
                    )
                )
                expected_internal_tuples: list[tuple[str, str, frozenset[str]]] = [
                    (
                        "imu",
                        str(sensor.get("position", "")).upper(),
                        frozenset(
                            str(token)
                            for token in (
                                sensor.get("driver_token"),
                                sensor.get("fallback_driver_token"),
                            )
                            if isinstance(token, str) and token
                        ),
                    )
                    for sensor in selected_variant.get("sensors", [])
                    if isinstance(sensor, dict)
                ]
                expected_internal_tuples.extend(
                    (
                        str(device.get("role", "")),
                        str(device.get("bus", "")).upper(),
                        frozenset({str(device.get("driver_token"))}),
                    )
                    for device in selected_variant.get("internal_devices", [])
                    if isinstance(device, dict) and isinstance(device.get("driver_token"), str)
                )
                unmatched_selected = list(selected_internal_tuples)
                missing_expected: list[str] = []
                for role, bus, allowed_drivers in expected_internal_tuples:
                    match_index = next(
                        (
                            index
                            for index, selected in enumerate(unmatched_selected)
                            if selected[0] == role
                            and selected[1] == bus
                            and selected[2] in allowed_drivers
                        ),
                        None,
                    )
                    if match_index is None:
                        missing_expected.append(f"{role}@{bus}={sorted(allowed_drivers)!r}")
                    else:
                        unmatched_selected.pop(match_index)
                if missing_expected or unmatched_selected:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="board-variant-sensor-tuple-mismatch",
                            message=(
                                f"Authored internal devices do not match "
                                f"{cfg.board.variant_id!r}; missing="
                                f"{missing_expected!r}, unexpected="
                                f"{unmatched_selected!r}. External devices are "
                                "not part of this comparison."
                            ),
                            field_path="assignments",
                            node_id=cfg.board.component_id,
                            remediation=(
                                "Regenerate the assignments from the selected board "
                                "variant; do not mix sensors from different revisions."
                            ),
                        )
                    )

    instances = {item.instance_id: item for item in cfg.components}
    role_instances: Dict[str, List[HardwareComponentInstance]] = {}
    for instance in cfg.components:
        role_instances.setdefault(instance.role, []).append(instance)

    if is_hardware_preflight:
        # Preflight is a bare-board/channel bring-up artifact, never a flight
        # power design.  A current-limited bench supply is acknowledged at the
        # irreversible SWD action boundary; inventing a battery component here
        # would corrupt the durable flight topology.
        required_role_minimums: Dict[str, int] = {}
    else:
        required_role_minimums = {
            "imu": 2 if board_dal_target in {"A", "B"} else 1,
            "gps": 1,
            "battery": 1,
            "radio": 1,
        }
        actuator_role = _STABILIZATION_ACTUATOR_ROLE.get(cfg.applicability.stabilization_mode)
        if actuator_role is not None:
            required_role_minimums[actuator_role] = 1
    for role, minimum in required_role_minimums.items():
        count = len(role_instances.get(role, []))
        if count < minimum:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="required-role-missing",
                    message=(
                        f"{cfg.applicability.stabilization_mode}/{board_dal_target or 'unknown-DAL'} "
                        f"requires at least {minimum} {role!r} component instance(s); "
                        f"found {count}."
                    ),
                    field_path="components",
                    remediation=f"Add {minimum - count} compatible {role} instance(s).",
                )
            )
    if not is_hardware_preflight and not (
        role_instances.get("bms") or role_instances.get("power-monitor")
    ):
        findings.append(
            HardwareFinding(
                severity="error",
                code="power-health-monitor-missing",
                message="A BMS or power-monitor instance is required for flight power evidence.",
                field_path="components",
            )
        )
    if not cfg.assignments and not is_hardware_preflight:
        findings.append(
            HardwareFinding(
                severity="error",
                code="zero-runtime-channels",
                message="The configuration has no runtime endpoint assignments.",
                field_path="assignments",
            )
        )
    if is_hardware_preflight:
        try:
            probe_plan = project_probe_plan(record)
        except HardwareProbePlanError as exc:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="hardware-preflight-probe-plan-unavailable",
                    message=f"Board preflight probe plan cannot be derived: {exc}",
                    field_path="assignments",
                    node_id=cfg.board.component_id,
                    remediation=(
                        "Add a board hardware_probe_provider capability for the "
                        "selected endpoint, or remove that external installation "
                        "from this draft."
                    ),
                )
            )
        else:
            if not probe_plan.required_probe_keys:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="hardware-preflight-required-probes-missing",
                        message="Board preflight provider declares no required probes.",
                        field_path="board.component_id",
                        node_id=cfg.board.component_id,
                        remediation=(
                            "Author required onboard probe capabilities in the "
                            "board manifest before building hardware_preflight."
                        ),
                    )
                )
    if not is_hardware_preflight and board_dal_target in {"A", "B"}:
        for imu in role_instances.get("imu", []):
            if imu.redundancy_group is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="imu-redundancy-group-missing",
                        message=(
                            f"DAL {board_dal_target} IMU {imu.instance_id!r} must "
                            "declare its redundancy group."
                        ),
                        field_path="components",
                        node_id=imu.instance_id,
                    )
                )

    battery_instances = {item.instance_id for item in role_instances.get("battery", [])}
    rail_source_instances = {
        rail.source_instance_id for rail in cfg.power.rails if rail.source_instance_id is not None
    }
    for unused_battery_instance in sorted(
        (battery_instances - rail_source_instances) if not is_hardware_preflight else set()
    ):
        findings.append(
            HardwareFinding(
                severity="error",
                code="battery-source-unused",
                message=(
                    f"Battery instance {unused_battery_instance!r} does not source "
                    "any authored power rail."
                ),
                field_path="components",
                node_id=unused_battery_instance,
                remediation=(
                    "Bind the battery to at least one physical rail or remove the unused instance."
                ),
            )
        )
    if not is_hardware_preflight and cfg.power.battery_instance_id not in battery_instances:
        findings.append(
            HardwareFinding(
                severity="error",
                code="battery-source-binding-missing",
                message=(
                    "power.battery_instance_id must reference an authored battery "
                    "component instance."
                ),
                field_path="power.battery_instance_id",
            )
        )
    for rail in cfg.power.rails if not is_hardware_preflight else []:
        if rail.source_instance_id not in battery_instances:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="power-rail-source-missing",
                    message=(
                        f"Rail {rail.rail_id!r} must identify its authored battery "
                        "source so the power topology is physically closed."
                    ),
                    field_path="power.rails",
                    node_id=rail.rail_id,
                )
            )
    assignment_count = {instance_id: 0 for instance_id in instances}
    catalog_component_by_instance: Dict[str, Dict[str, Any]] = {}
    for index, component in enumerate(cfg.components):
        catalog_row = components.get(component.catalog_id)
        if catalog_row is None:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="unknown-component",
                    message=f"Component {component.catalog_id!r} is absent from HardwareCatalogV2.",
                    field_path=f"components[{index}].catalog_id",
                    node_id=component.instance_id,
                )
            )
            continue
        catalog_component_by_instance[component.instance_id] = catalog_row
        runtime_status = catalog_row.get("runtime_status")
        if runtime_status not in {None, *_AVAILABLE_RUNTIME_STATUSES}:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="component-unavailable",
                    message=str(
                        catalog_row.get("unavailable_reason")
                        or catalog_row.get("disabled_reason")
                        or "Component has no runtime consumer."
                    ),
                    field_path=f"components[{index}].catalog_id",
                    node_id=component.instance_id,
                )
            )
        category = catalog_row.get("category")
        if isinstance(category, str) and component.role != category:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="component-role-mismatch",
                    message=(
                        f"Component {component.catalog_id!r} has catalog category "
                        f"{category!r}; authored role {component.role!r} would change "
                        "its topology and authority semantics."
                    ),
                    field_path=f"components[{index}].role",
                    node_id=component.instance_id,
                    remediation="Use the catalog category as the immutable component role.",
                )
            )

    endpoint_assignment_counts: Dict[str, int] = {}
    data_ready_pin_owners: Dict[str, str] = {}
    for index, assignment in enumerate(cfg.assignments):
        assignment_edge_id = _assignment_edge_id(assignment)
        assignment_count[assignment.component_instance_id] += 1
        component = instances[assignment.component_instance_id]
        component_row = catalog_component_by_instance.get(assignment.component_instance_id)
        endpoint = endpoint_map.get(assignment.board_endpoint_id)
        if endpoint is None:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="unknown-board-endpoint",
                    message=(
                        f"Endpoint {assignment.board_endpoint_id!r} does not belong to "
                        f"{cfg.board.component_id!r}."
                    ),
                    field_path=f"assignments[{index}].board_endpoint_id",
                    node_id=assignment.component_instance_id,
                    edge_id=assignment_edge_id,
                )
            )
        else:
            if endpoint.get("runtime_status") not in _AVAILABLE_RUNTIME_STATUSES:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-unavailable",
                        message=str(
                            endpoint.get("unavailable_reason")
                            or "Selected endpoint is not available for runtime use."
                        ),
                        field_path=f"assignments[{index}].board_endpoint_id",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            transports = endpoint.get("transports")
            if not isinstance(transports, list):
                one = endpoint.get("transport") or endpoint.get("protocol")
                transports = [str(one).lower()] if one else []
            allowed = {str(item).lower() for item in transports}
            if not allowed or assignment.transport not in allowed:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-transport-mismatch",
                        message=(
                            f"Endpoint accepts {sorted(allowed)}, not {assignment.transport!r}."
                        ),
                        field_path=f"assignments[{index}].transport",
                        node_id=assignment.component_instance_id,
                    )
                )
            expected_bus = endpoint.get("bus_instance")
            if isinstance(expected_bus, str) and assignment.bus_instance != expected_bus:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-bus-instance-mismatch",
                        message=(
                            f"Endpoint is physically bound to {expected_bus!r}, not "
                            f"{assignment.bus_instance!r}."
                        ),
                        field_path=f"assignments[{index}].bus_instance",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            expected_address_or_node = endpoint.get("address_or_node")
            if (
                isinstance(expected_address_or_node, str)
                and assignment.address_or_node != expected_address_or_node
            ):
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-address-source-mismatch",
                        message=(
                            "Endpoint address/node is physically strapped to "
                            f"{expected_address_or_node!r}, not "
                            f"{assignment.address_or_node!r}."
                        ),
                        field_path=f"assignments[{index}].address_or_node",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            compatible_items = _catalog_string_set(endpoint, "compatible_item_ids")
            if component.catalog_id not in compatible_items:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-component-mismatch",
                        message=(
                            f"Endpoint {assignment.board_endpoint_id!r} does not support "
                            f"component {component.catalog_id!r}."
                        ),
                        field_path=f"assignments[{index}].board_endpoint_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            expected_driver = endpoint.get("driver_id")
            compatible_drivers = _catalog_string_set(endpoint, "compatible_driver_ids")
            if not compatible_drivers and isinstance(expected_driver, str):
                # Backward-compatible projection for catalog fixtures created
                # before revision-aware endpoints were introduced.
                compatible_drivers = {expected_driver}
            if not isinstance(expected_driver, str) or not expected_driver:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-driver-contract-missing",
                        message="The endpoint has no canonical runtime driver binding.",
                        field_path=f"assignments[{index}].board_endpoint_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            elif assignment.driver_id not in compatible_drivers:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-driver-mismatch",
                        message=(
                            f"Endpoint accepts {sorted(compatible_drivers)!r}, not "
                            f"{assignment.driver_id!r}."
                        ),
                        field_path=f"assignments[{index}].driver_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            elif (
                endpoint.get("binding_domain") == "onboard"
                and assignment.driver_id != expected_driver
            ):
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="onboard-driver-immutable",
                        message=(
                            f"Onboard endpoint {assignment.board_endpoint_id!r} "
                            f"is soldered to driver {expected_driver!r}; it is not "
                            "an operator-selectable installation."
                        ),
                        field_path=f"assignments[{index}].driver_id",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                        remediation=("Restore the BSP-authored onboard driver tuple."),
                    )
                )
            expected_pins = endpoint.get("pin_aliases")
            if isinstance(expected_pins, list) and sorted(assignment.pin_aliases) != sorted(
                str(pin) for pin in expected_pins
            ):
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-pin-source-mismatch",
                        message=(
                            "Pin aliases must be copied exactly from the BSP endpoint; "
                            "operator-authored terminals are not physical truth."
                        ),
                        field_path=f"assignments[{index}].pin_aliases",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            expected_connector = endpoint.get("connector_id")
            if assignment.connector_id != expected_connector:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-connector-source-mismatch",
                        message=(
                            "Connector identity is absent or different in BSP truth; "
                            "it cannot be invented in the authored configuration."
                        ),
                        field_path=f"assignments[{index}].connector_id",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )

            endpoint_assignment_counts[assignment.board_endpoint_id] = (
                endpoint_assignment_counts.get(assignment.board_endpoint_id, 0) + 1
            )
            capacity = _catalog_positive_int(endpoint, "capacity")
            if capacity is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-capacity-unknown",
                        message="Endpoint assignment capacity is absent from catalog truth.",
                        field_path=f"assignments[{index}].board_endpoint_id",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            elif endpoint_assignment_counts[assignment.board_endpoint_id] > capacity:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-capacity-exceeded",
                        message=(
                            f"Endpoint capacity is {capacity}, but assignment count is "
                            f"{endpoint_assignment_counts[assignment.board_endpoint_id]}."
                        ),
                        field_path=f"assignments[{index}].board_endpoint_id",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            if component.role in {"fin-actuator", "tvc", "rcs", "motor"}:
                if not assignment.actuator_channels:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="actuator-channel-binding-missing",
                            message=(
                                f"Actuator {assignment.component_instance_id!r} has no "
                                "authored logical-to-physical channel map."
                            ),
                            field_path=f"assignments[{index}].actuator_channels",
                            node_id=assignment.component_instance_id,
                            edge_id=assignment_edge_id,
                            remediation=(
                                "Regenerate the runtime assignment from the board catalog "
                                "so driver channel_count and endpoint capacity are applied."
                            ),
                        )
                    )
                elif capacity is not None and len(assignment.actuator_channels) > capacity:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="actuator-channel-capacity-exceeded",
                            message=(
                                f"Actuator maps {len(assignment.actuator_channels)} "
                                f"channels onto endpoint capacity {capacity}."
                            ),
                            field_path=f"assignments[{index}].actuator_channels",
                            node_id=assignment.component_instance_id,
                            edge_id=assignment_edge_id,
                        )
                    )

            endpoint_electrical_v = _catalog_positive_float(endpoint, "electrical_level_v")
            endpoint_electrical_standard = endpoint.get("electrical_standard")
            if not isinstance(endpoint_electrical_standard, str):
                endpoint_electrical_standard = None
            if endpoint_electrical_v is None and endpoint_electrical_standard is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-electrical-level-unknown",
                        message=(
                            "Endpoint electrical level or physical-layer standard "
                            "is absent from catalog truth."
                        ),
                        field_path=f"assignments[{index}].board_endpoint_id",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            endpoint_bandwidth_hz = _catalog_positive_float(endpoint, "bandwidth_hz")
            if component.role in _BANDWIDTH_REQUIRED_ROLES and endpoint_bandwidth_hz is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="endpoint-bandwidth-unknown",
                        message="Endpoint bandwidth is absent from catalog truth.",
                        field_path=f"assignments[{index}].board_endpoint_id",
                        node_id=assignment.component_instance_id,
                        edge_id=assignment_edge_id,
                    )
                )
            data_ready_mode = endpoint.get("data_ready_mode")
            data_ready_pins = _catalog_string_set(endpoint, "data_ready_pin_aliases")
            if component.role in _DATA_READY_REQUIRED_ROLES:
                if data_ready_mode not in {"dedicated", "polled"}:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="endpoint-data-ready-contract-unknown",
                            message=(
                                "Sensor endpoint must declare a dedicated DRDY GPIO "
                                "or an explicit polled mode."
                            ),
                            field_path=f"assignments[{index}].board_endpoint_id",
                            node_id=assignment.component_instance_id,
                            edge_id=assignment_edge_id,
                        )
                    )
                elif data_ready_mode == "dedicated" and not data_ready_pins:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="endpoint-data-ready-pin-missing",
                            message="Dedicated DRDY mode requires a sourced GPIO alias.",
                            field_path=f"assignments[{index}].board_endpoint_id",
                            node_id=assignment.component_instance_id,
                            edge_id=assignment_edge_id,
                        )
                    )
                for pin in sorted(data_ready_pins):
                    owner = data_ready_pin_owners.get(pin)
                    if owner is not None and owner != assignment.board_endpoint_id:
                        findings.append(
                            HardwareFinding(
                                severity="error",
                                code="data-ready-pin-collision",
                                message=(
                                    f"DRDY/GPIO alias {pin!r} is already owned by "
                                    f"endpoint {owner!r}."
                                ),
                                field_path=f"assignments[{index}].board_endpoint_id",
                                node_id=assignment.component_instance_id,
                                edge_id=assignment_edge_id,
                            )
                        )
                    data_ready_pin_owners[pin] = assignment.board_endpoint_id

        driver = drivers.get(assignment.driver_id)
        if driver is None:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="unknown-driver",
                    message=f"Driver {assignment.driver_id!r} is absent from HardwareCatalogV2.",
                    field_path=f"assignments[{index}].driver_id",
                    node_id=assignment.component_instance_id,
                )
            )
        elif driver.get("runtime_status") not in _AVAILABLE_RUNTIME_STATUSES:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="driver-unavailable",
                    message=str(
                        driver.get("unavailable_reason")
                        or driver.get("disabled_reason")
                        or "Driver is unavailable for runtime use."
                    ),
                    field_path=f"assignments[{index}].driver_id",
                    node_id=assignment.component_instance_id,
                )
            )
        else:
            driver_endpoints = _catalog_string_set(driver, "endpoint_ids")
            if assignment.board_endpoint_id not in driver_endpoints:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="driver-endpoint-mismatch",
                        message=(
                            f"Driver {assignment.driver_id!r} is not registered for "
                            f"endpoint {assignment.board_endpoint_id!r}."
                        ),
                        field_path=f"assignments[{index}].driver_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            driver_components = _catalog_string_set(driver, "component_ids")
            if component.catalog_id not in driver_components:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="driver-component-mismatch",
                        message=(
                            f"Driver {assignment.driver_id!r} does not implement "
                            f"component {component.catalog_id!r}."
                        ),
                        field_path=f"assignments[{index}].driver_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            driver_profiles = _catalog_string_set(driver, "applicable_profiles")
            if cfg.board.board_profile not in driver_profiles:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="driver-profile-mismatch",
                        message=(
                            f"Driver {assignment.driver_id!r} does not support board "
                            f"profile {cfg.board.board_profile!r}."
                        ),
                        field_path=f"assignments[{index}].driver_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            implementation_paths = _catalog_string_set(driver, "implementation_paths")
            if not implementation_paths:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="driver-implementation-missing",
                        message=(
                            f"Driver {assignment.driver_id!r} has no source-backed "
                            "C++/CMake implementation."
                        ),
                        field_path=f"assignments[{index}].driver_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            driver_electrical_v = _catalog_positive_float(driver, "electrical_level_v")
            driver_electrical_standard = driver.get("electrical_standard")
            if not isinstance(driver_electrical_standard, str):
                driver_electrical_standard = None
            if driver_electrical_v is None and driver_electrical_standard is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="driver-electrical-level-unknown",
                        message=(
                            "Driver electrical level or physical-layer standard is "
                            "absent from catalog truth."
                        ),
                        field_path=f"assignments[{index}].driver_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            elif endpoint is not None and driver_electrical_v is not None:
                endpoint_electrical_v = _catalog_positive_float(endpoint, "electrical_level_v")
                if endpoint_electrical_v is not None and not math.isclose(
                    endpoint_electrical_v,
                    driver_electrical_v,
                    rel_tol=1e-6,
                    abs_tol=1e-9,
                ):
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="endpoint-driver-electrical-mismatch",
                            message=(
                                f"Endpoint is {endpoint_electrical_v:g} V but driver "
                                f"requires {driver_electrical_v:g} V."
                            ),
                            field_path=f"assignments[{index}].driver_id",
                            node_id=assignment.component_instance_id,
                        )
                    )
            if endpoint is not None and driver_electrical_standard is not None:
                endpoint_standard = endpoint.get("electrical_standard")
                if endpoint_standard != driver_electrical_standard:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="endpoint-driver-electrical-standard-mismatch",
                            message=(
                                f"Endpoint physical layer is {endpoint_standard!r} "
                                f"but driver requires {driver_electrical_standard!r}."
                            ),
                            field_path=f"assignments[{index}].driver_id",
                            node_id=assignment.component_instance_id,
                        )
                    )
            driver_bandwidth_hz = _catalog_positive_float(driver, "bandwidth_hz")
            if component.role in _BANDWIDTH_REQUIRED_ROLES:
                if driver_bandwidth_hz is None:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="driver-bandwidth-unknown",
                            message="Driver bandwidth is absent from catalog truth.",
                            field_path=f"assignments[{index}].driver_id",
                            node_id=assignment.component_instance_id,
                        )
                    )
                elif endpoint is not None:
                    endpoint_bandwidth_hz = _catalog_positive_float(endpoint, "bandwidth_hz")
                    if (
                        endpoint_bandwidth_hz is not None
                        and endpoint_bandwidth_hz > driver_bandwidth_hz
                    ):
                        findings.append(
                            HardwareFinding(
                                severity="error",
                                code="endpoint-driver-bandwidth-mismatch",
                                message=(
                                    f"Endpoint requires {endpoint_bandwidth_hz:g} Hz but "
                                    f"driver supports {driver_bandwidth_hz:g} Hz."
                                ),
                                field_path=f"assignments[{index}].driver_id",
                                node_id=assignment.component_instance_id,
                            )
                        )

        if assignment.application_protocol_id is not None:
            protocol = protocols.get(assignment.application_protocol_id)
            if protocol is None:
                findings.append(
                    HardwareFinding(
                        severity="error",
                        code="unknown-application-protocol",
                        message=(
                            f"Application protocol {assignment.application_protocol_id!r} "
                            "is absent from HardwareCatalogV2."
                        ),
                        field_path=f"assignments[{index}].application_protocol_id",
                        node_id=assignment.component_instance_id,
                    )
                )
            else:
                transports = {str(item).lower() for item in (protocol.get("transports") or [])}
                if not transports or assignment.transport not in transports:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="protocol-transport-mismatch",
                            message=(
                                f"Protocol accepts {sorted(transports)}, not "
                                f"{assignment.transport!r}."
                            ),
                            field_path=f"assignments[{index}].application_protocol_id",
                            node_id=assignment.component_instance_id,
                        )
                    )
                if protocol.get("runtime_status") not in _AVAILABLE_RUNTIME_STATUSES:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="protocol-unavailable",
                            message=str(
                                protocol.get("unavailable_reason")
                                or protocol.get("disabled_reason")
                                or "Protocol has no available runtime implementation."
                            ),
                            field_path=f"assignments[{index}].application_protocol_id",
                            node_id=assignment.component_instance_id,
                        )
                    )
                profiles = _catalog_string_set(protocol, "applicable_profiles")
                if cfg.board.board_profile not in profiles:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="protocol-profile-mismatch",
                            message=(
                                f"Protocol {assignment.application_protocol_id!r} does "
                                f"not support profile {cfg.board.board_profile!r}."
                            ),
                            field_path=(f"assignments[{index}].application_protocol_id"),
                            node_id=assignment.component_instance_id,
                        )
                    )
                protocol_drivers = _catalog_string_set(protocol, "driver_ids")
                driver_protocols = (
                    _catalog_string_set(driver, "protocol_ids") if driver is not None else set()
                )
                endpoint_protocols = (
                    _catalog_string_set(endpoint, "compatible_protocol_ids")
                    if endpoint is not None
                    else set()
                )
                if (
                    assignment.driver_id not in protocol_drivers
                    or assignment.application_protocol_id not in driver_protocols
                    or assignment.application_protocol_id not in endpoint_protocols
                ):
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="protocol-driver-endpoint-mismatch",
                            message=(
                                "Application protocol is not registered for the exact "
                                "selected endpoint and runtime driver tuple."
                            ),
                            field_path=f"assignments[{index}].application_protocol_id",
                            node_id=assignment.component_instance_id,
                        )
                    )
                implementation_path = protocol.get("implementation_path")
                if not isinstance(implementation_path, str) or not implementation_path:
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="protocol-implementation-missing",
                            message="Protocol has no source-backed runtime implementation.",
                            field_path=f"assignments[{index}].application_protocol_id",
                            node_id=assignment.component_instance_id,
                        )
                    )
                protocol_dal = protocol.get("dal_target")
                if (
                    board_dal_target is not None
                    and isinstance(protocol_dal, str)
                    and protocol_dal in _DAL_RANK
                    and _DAL_RANK[protocol_dal] > _DAL_RANK[board_dal_target]
                ):
                    findings.append(
                        HardwareFinding(
                            severity="error",
                            code="protocol-dal-insufficient",
                            message=(
                                f"Protocol DAL {protocol_dal} is below the selected "
                                f"board DAL {board_dal_target} authority ceiling."
                            ),
                            field_path=(f"assignments[{index}].application_protocol_id"),
                            node_id=assignment.component_instance_id,
                        )
                    )

    if not is_hardware_preflight:
        missing_onboard_endpoints = sorted(
            endpoint_id
            for endpoint_id, endpoint in endpoint_map.items()
            if endpoint.get("binding_domain") == "onboard"
            and endpoint.get("runtime_status") in _AVAILABLE_RUNTIME_STATUSES
            and _catalog_string_set(endpoint, "compatible_item_ids")
            and endpoint_assignment_counts.get(endpoint_id, 0) == 0
        )
        if missing_onboard_endpoints:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="onboard-device-missing",
                    message=(
                        "Flight configuration omits fixed onboard endpoint(s): "
                        + ", ".join(missing_onboard_endpoints)
                        + ". Soldered board hardware is not an installation choice."
                    ),
                    field_path="assignments",
                    node_id=cfg.board.component_id,
                    remediation=(
                        "Restore every available BSP onboard endpoint with its "
                        "exact component and driver tuple."
                    ),
                )
            )

    assigned_endpoint_ids = set(endpoint_assignment_counts)
    for endpoint_id in sorted(assigned_endpoint_ids):
        endpoint = endpoint_map.get(endpoint_id)
        if endpoint is None:
            continue
        missing_peers = sorted(
            _catalog_string_set(endpoint, "required_peer_endpoint_ids") - assigned_endpoint_ids
        )
        if missing_peers:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="endpoint-fabric-incomplete",
                    message=(
                        f"Endpoint {endpoint_id!r} requires peer endpoint(s) "
                        f"{missing_peers!r} in the same runtime fabric."
                    ),
                    field_path="assignments",
                    node_id=cfg.board.component_id,
                    remediation="Author the complete BSP-declared endpoint fabric.",
                )
            )

    passive_roles = {"battery", "structure", "passive"}
    for instance_id, count in assignment_count.items():
        if count == 0 and instances[instance_id].role not in passive_roles:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="component-unassigned",
                    message=f"Component instance {instance_id!r} has no board endpoint assignment.",
                    field_path="assignments",
                    node_id=instance_id,
                    remediation="Assign a compatible endpoint and runtime driver.",
                )
            )

    loads_by_binding = {
        (load.component_instance_id, load.rail_id): load for load in cfg.power.known_loads
    }
    rails_by_id = {rail.rail_id: rail for rail in cfg.power.rails}
    for index, assignment in enumerate(cfg.assignments):
        if is_hardware_preflight:
            continue
        component = instances[assignment.component_instance_id]
        if component.role in passive_roles:
            continue
        if assignment.power_rail_id is None:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="component-power-rail-missing",
                    message=(f"Powered component {component.instance_id!r} has no authored rail."),
                    field_path=f"assignments[{index}].power_rail_id",
                    node_id=component.instance_id,
                )
            )
            continue
        load = loads_by_binding.get((assignment.component_instance_id, assignment.power_rail_id))
        if load is None or load.current_max_a <= 0.0:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="component-power-load-missing",
                    message=(
                        f"Powered component {component.instance_id!r} needs a positive "
                        "worst-case load on its assigned rail."
                    ),
                    field_path="power.known_loads",
                    node_id=component.instance_id,
                )
            )
        elif load.evidence_basis == "manufacturer_typical":
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="component-power-worst-case-unproven",
                    message=(
                        f"Powered component {component.instance_id!r} has only a "
                        "manufacturer-typical current value; this is enough to "
                        "author a catalog draft but not enough for sign-off."
                    ),
                    field_path="power.known_loads",
                    node_id=component.instance_id,
                    remediation=(
                        "Author a source-backed manufacturer maximum/peak or an "
                        "approved engineering current limit."
                    ),
                )
            )
        component_row = catalog_component_by_instance.get(component.instance_id)
        expected_voltage = (
            component_row.get("stats", {}).get("voltage_v")
            if isinstance(component_row, dict) and isinstance(component_row.get("stats"), dict)
            else None
        )
        rail = rails_by_id.get(assignment.power_rail_id)
        if (
            rail is not None
            and isinstance(expected_voltage, (int, float))
            and not isinstance(expected_voltage, bool)
            and not math.isclose(
                rail.nominal_voltage_v,
                float(expected_voltage),
                rel_tol=_POWER_RAIL_VOLTAGE_REL_TOL,
                abs_tol=_POWER_RAIL_VOLTAGE_ABS_TOL_V,
            )
        ):
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="component-rail-voltage-mismatch",
                    message=(
                        f"Component {component.catalog_id!r} requires nominal "
                        f"{float(expected_voltage):.6g} V but rail "
                        f"{rail.rail_id!r} is {rail.nominal_voltage_v:.6g} V."
                    ),
                    field_path="power.rails",
                    node_id=component.instance_id,
                )
            )

    for rail in cfg.power.rails if not is_hardware_preflight else []:
        demand = sum(
            load.current_max_a for load in cfg.power.known_loads if load.rail_id == rail.rail_id
        )
        if demand > rail.current_limit_a:
            findings.append(
                HardwareFinding(
                    severity="error",
                    code="power-rail-overload",
                    message=(
                        f"Rail {rail.rail_id!r} demand {demand:.6g} A exceeds "
                        f"its {rail.current_limit_a:.6g} A limit."
                    ),
                    field_path="power.known_loads",
                    node_id=rail.rail_id,
                )
            )

    errors = [finding for finding in findings if finding.severity == "error"]
    return HardwareValidationResult(
        configuration_id=record.configuration_id,
        version=record.version,
        configuration_hash=record.configuration_hash,
        topology_fingerprint=record.topology_fingerprint,
        catalog_snapshot_sha256=record.catalog_snapshot_sha256,
        ok=not errors,
        findings=findings,
        validated_at=_utc_now(),
    )


def _resolve_upstream(identity: HardwareIdentityBinding) -> None:
    """Resolve the signed vehicle pin at hardware-authority time."""
    from . import vehicles

    try:
        vehicle = vehicles.get_vehicle(identity.vehicle_id)
    except HTTPException as exc:
        raise HTTPException(
            status_code=422,
            detail={"reason": "vehicle_not_found", "field": "identity.vehicle_id"},
        ) from exc
    if vehicle.signed_hash is None or vehicle.signed_at is None:
        raise HTTPException(
            status_code=422,
            detail={"reason": "vehicle_not_signed", "field": "identity.vehicle_id"},
        )
    if vehicle.signed_hash != identity.vehicle_signed_hash:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "vehicle_signed_hash_stale",
                "field": "identity.vehicle_signed_hash",
                "expected": vehicle.signed_hash,
                "stored": identity.vehicle_signed_hash,
            },
        )

def _require_upstream_hardware_applicability(
    record: HardwareConfigurationRecord,
) -> None:
    """Derive hardware requirements from the sealed vehicle authority.

    GNC-to-hardware compatibility does not belong to HardwareConfiguration.
    FlightExecutionPackage v2 formerly claimed this binding but is now
    historical and contained.  A future board-event binding package must bind
    the signed FlightGncPackage and signed HardwareConfiguration explicitly;
    that replacement is not active yet.  HardwareConfiguration must not
    acquire GNC authority early.
    """

    from . import vehicles

    cfg = record.configuration
    identity = cfg.identity
    vehicle = vehicles.get_vehicle(identity.vehicle_id)
    issues: List[Dict[str, Any]] = []

    if vehicle.owner_actor != record.owner_actor:
        issues.append(
            {
                "field": "identity.vehicle_id",
                "reason": "cross-owner-authority",
                "expected_owner": record.owner_actor,
                "actual_owner": vehicle.owner_actor,
            }
        )

    if vehicle.draft.family != cfg.applicability.vehicle_family:
        issues.append(
            {
                "field": "applicability.vehicle_family",
                "reason": "vehicle-family-mismatch",
                "expected": vehicle.draft.family,
                "configured": cfg.applicability.vehicle_family,
            }
        )
    upstream_stabilization = (
        vehicle.draft.aerodynamics.stabilization_mode
        if vehicle.draft.aerodynamics is not None
        else "fin"
    )
    if upstream_stabilization != cfg.applicability.stabilization_mode:
        issues.append(
            {
                "field": "applicability.stabilization_mode",
                "reason": "vehicle-stabilization-mismatch",
                "expected": upstream_stabilization,
                "configured": cfg.applicability.stabilization_mode,
            }
        )
    if cfg.configuration_purpose == "hardware_preflight":
        if issues:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "upstream_hardware_applicability_mismatch",
                    "issues": issues,
                },
            )
        return

    required_roles = {"imu", "gps", "battery", "radio"}
    actuator_role = _STABILIZATION_ACTUATOR_ROLE.get(upstream_stabilization)
    if actuator_role is not None:
        required_roles.add(actuator_role)

    present_roles = {item.role for item in cfg.components}
    missing_roles = sorted(required_roles - present_roles)
    if not ({"bms", "power-monitor"} & present_roles):
        missing_roles.append("bms-or-power-monitor")
    if missing_roles:
        issues.append(
            {
                "field": "components",
                "reason": "upstream-required-hardware-missing",
                "missing_roles": missing_roles,
            }
        )

    if issues:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "upstream_hardware_applicability_mismatch",
                "issues": issues,
            },
        )


def _parse_if_match(if_match: str) -> int:
    try:
        version = int(if_match.strip().strip('"'))
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"reason": "invalid_if_match", "message": "If-Match must be an integer ETag."},
        ) from exc
    if version < 1:
        raise HTTPException(status_code=400, detail={"reason": "invalid_if_match"})
    return version


def _get_record_locked(configuration_id: str) -> HardwareConfigurationRecord:
    record = _STORE.get(configuration_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail={
                "reason": "hardware_configuration_not_found",
                "configuration_id": configuration_id,
            },
        )
    return record


def read_hardware_configuration(configuration_id: str) -> HardwareConfigurationRecord:
    """Read one durable record without reaching into service-owned globals.

    Internal authority consumers (for example the generic approval service)
    use this boundary so SQLite replay/corruption handling and deep-copy
    isolation remain owned by the HardwareConfiguration service.
    """

    _ensure_db()
    with _LOCK:
        return _get_record_locked(configuration_id).model_copy(deep=True)


def _set_etag(response: Response, version: int) -> None:
    response.headers["ETag"] = f'"{version}"'


def _record_identity(record: HardwareConfigurationRecord) -> tuple[Any, ...]:
    return (
        record.configuration_id,
        record.version,
        record.configuration_hash,
        record.topology_fingerprint,
        record.catalog_snapshot_sha256,
    )


def _require_current_validated_snapshot_locked(
    configuration_id: str,
    *,
    expected_version: int,
    actor: str,
    allow_signed: bool,
) -> HardwareConfigurationRecord:
    stored = _get_record_locked(configuration_id)
    if stored.owner_actor != actor:
        raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    if stored.archived_at is not None:
        raise HTTPException(
            status_code=409,
            detail={"reason": "hardware_configuration_archived"},
        )
    if expected_version != stored.version:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "configuration_version_conflict",
                "expected_version": expected_version,
                "stored_version": stored.version,
            },
        )
    if not allow_signed and stored.signed_at is not None:
        raise HTTPException(
            status_code=409,
            detail={"reason": "configuration_signed_and_frozen"},
        )

    _resolve_upstream(stored.configuration.identity)
    _require_upstream_hardware_applicability(stored)
    live_verdict = validate_configuration_record(stored)
    if not live_verdict.ok:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "hardware_configuration_invalid",
                "findings": [_model_dict(item) for item in live_verdict.findings],
            },
        )

    persisted_verdict = stored.validation_result
    if (
        persisted_verdict is None
        or not persisted_verdict.ok
        or persisted_verdict.configuration_id != stored.configuration_id
        or persisted_verdict.version != stored.version
        or persisted_verdict.configuration_hash != stored.configuration_hash
        or persisted_verdict.topology_fingerprint != stored.topology_fingerprint
        or persisted_verdict.catalog_snapshot_sha256 != stored.catalog_snapshot_sha256
    ):
        raise HTTPException(
            status_code=422,
            detail={"reason": "validation_missing_or_stale"},
        )
    return stored.model_copy(deep=True)


def _materialization_directory(record: HardwareConfigurationRecord) -> Path:
    return (
        _MATERIALIZATION_ROOT
        / record.configuration_id
        / f"v{record.version}-{record.configuration_hash}"
    )


def _materialize_detached(
    record: HardwareConfigurationRecord,
) -> HardwareMaterializationResult:
    from . import hardware_materializer

    # Identical requests target the same content-addressed directory.  The
    # individual writes are atomic; this lock also makes the four-file commit
    # indivisible relative to another in-process materialization request.
    with _MATERIALIZATION_LOCK:
        materialized = hardware_materializer.materialize_hardware_configuration(
            {
                "configuration_id": record.configuration_id,
                "version": record.version,
                "configuration": _model_dict(record.configuration),
            },
            record.catalog_snapshot_sha256,
            _materialization_directory(record),
        )
    materialized_identity = (
        materialized.configuration_id,
        materialized.version,
        materialized.configuration_hash,
        materialized.topology_fingerprint,
        materialized.catalog_snapshot_sha256,
    )
    if materialized_identity != _record_identity(record):
        raise HardwareConfigurationIdentityError(
            "HardwareConfigurationV2 materializer identity does not match the "
            "durable authoring record"
        )
    return HardwareMaterializationResult(
        configuration_id=materialized.configuration_id,
        version=materialized.version,
        configuration_hash=materialized.configuration_hash,
        catalog_snapshot_sha256=materialized.catalog_snapshot_sha256,
        topology_fingerprint=materialized.topology_fingerprint,
        manifest_hash=materialized.manifest_hash,
        manifest_path=str(materialized.manifest_path),
        header_path=str(materialized.header_path),
        source_path=str(materialized.source_path),
        cmake_path=str(materialized.cmake_path),
    )


def _append_build_audit(
    *,
    actor: str,
    action: Literal["rerun", "approve", "reject"],
    state: Literal["attempted", "succeeded", "failed"],
    record: HardwareConfigurationRecord,
    attempt_audit_id: Optional[str] = None,
    artifact_hash: Optional[str] = None,
    reason: Optional[str] = None,
) -> Any:
    from . import audit

    notes = {
        "state": state,
        "configuration_id": record.configuration_id,
        "version": record.version,
        "configuration_hash": record.configuration_hash,
        "topology_fingerprint": record.topology_fingerprint,
        "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
        "attempt_audit_id": attempt_audit_id,
        "reason": reason,
    }
    return audit.append_internal(
        actor=actor,
        stageId="hardware",
        pageNumber="6.8",
        action=action,
        summary=f"hardware configuration build {state}",
        artifactHash=artifact_hash or record.configuration_hash,
        notes=json.dumps(notes, sort_keys=True, separators=(",", ":")),
    )


def _append_preflight_flash_audit(
    *,
    actor: str,
    action: Literal["rerun", "approve", "reject"],
    state: Literal["attempted", "succeeded", "failed"],
    record: HardwareConfigurationRecord,
    build_audit_id: str,
    safety: HardwarePreflightSafetyAcknowledgements,
    attempt_audit_id: Optional[str] = None,
    physical_result: Optional[Mapping[str, Any]] = None,
    evidence_id: Optional[str] = None,
    reason: Optional[str] = None,
) -> Any:
    """Durably record every transition around the irreversible SWD action."""

    from . import audit

    notes = {
        "state": state,
        "configuration_id": record.configuration_id,
        "version": record.version,
        "configuration_hash": record.configuration_hash,
        "topology_fingerprint": record.topology_fingerprint,
        "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
        "build_audit_id": build_audit_id,
        "attempt_audit_id": attempt_audit_id,
        "safety_acknowledgements": _model_dict(safety),
        "physical_result": dict(physical_result) if physical_result is not None else None,
        "evidence_id": evidence_id,
        "reason": reason,
    }
    artifact_hash = (
        str(physical_result.get("readback_sha256"))
        if physical_result is not None and physical_result.get("readback_sha256")
        else record.configuration_hash
    )
    return audit.append_internal(
        actor=actor,
        stageId="hardware",
        pageNumber="6.7",
        action=action,
        summary=f"mPilot board preflight flash {state}",
        artifactHash=artifact_hash,
        notes=json.dumps(notes, sort_keys=True, separators=(",", ":")),
    )


def _write_artifact_signature(
    binary_path: Path,
    signed_manifest: Mapping[str, Any],
    signature_b64: str,
) -> None:
    sidecar_path = binary_path.with_suffix(".bin.sig")
    payload = (
        _canonical_bytes(
            {
                "signed_manifest": dict(signed_manifest),
                "signature_b64": signature_b64,
            }
        )
        + b"\n"
    )
    sidecar_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{sidecar_path.name}.",
            suffix=".tmp",
            dir=sidecar_path.parent,
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, sidecar_path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


router = APIRouter(
    prefix="/api/hardware-configurations",
    tags=["hardware-configurations"],
)


@router.post("", response_model=HardwareConfigurationRecord, status_code=status.HTTP_201_CREATED)
def create_hardware_configuration(
    body: HardwareConfigurationCreate,
    response: Response,
    actor: str = Depends(current_user),
) -> HardwareConfigurationRecord:
    _ensure_db()
    catalog = _catalog_payload()
    configuration = body.configuration
    if _catalog_requires_authority_projection(configuration, catalog):
        configuration = _configuration_with_fixed_board_devices_or_422(
            _model_dict(configuration),
            catalog,
        )
    catalog_hash = _catalog_hash(catalog)
    configuration_id = str(uuid.uuid4())
    stamped, config_hash, topology = _stamp_configuration_or_422(
        configuration,
        catalog_hash,
        configuration_id=configuration_id,
        version=1,
    )
    now = _utc_now()
    record = HardwareConfigurationRecord(
        configuration_id=configuration_id,
        owner_actor=actor,
        version=1,
        configuration=stamped,
        configuration_hash=config_hash,
        topology_fingerprint=topology,
        catalog_snapshot_sha256=catalog_hash,
        created_at=now,
        updated_at=now,
    )
    with _LOCK:
        _persist_record(record)
        _STORE[record.configuration_id] = record
    _set_etag(response, record.version)
    return record.model_copy(deep=True)


@router.get("", response_model=List[HardwareConfigurationRecord])
def list_hardware_configurations(
    owner: Optional[str] = None,
    vehicle_id: Optional[str] = None,
    include_archived: bool = False,
    actor: str = Depends(current_user),
) -> List[HardwareConfigurationRecord]:
    if owner is not None and owner != actor:
        raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    _ensure_db()
    with _LOCK:
        records = [
            item.model_copy(deep=True)
            for item in _STORE.values()
            if item.owner_actor == actor and (include_archived or item.archived_at is None)
        ]
    if vehicle_id is not None:
        records = [item for item in records if item.configuration.identity.vehicle_id == vehicle_id]
    return sorted(records, key=lambda item: (item.updated_at, item.configuration_id), reverse=True)


@router.get("/{configuration_id}", response_model=HardwareConfigurationRecord)
def get_hardware_configuration(
    configuration_id: str,
    response: Response,
    actor: str = Depends(current_user),
) -> HardwareConfigurationRecord:
    record = read_hardware_configuration(configuration_id)
    if record.owner_actor != actor:
        raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    _set_etag(response, record.version)
    return record


@router.patch("/{configuration_id}", response_model=HardwareConfigurationRecord)
def patch_hardware_configuration(
    configuration_id: str,
    body: HardwareConfigurationPatch,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: str = Depends(current_user),
) -> HardwareConfigurationRecord:
    expected_version = _parse_if_match(if_match)
    patch = body.model_dump(exclude_unset=True)
    if not patch:
        raise HTTPException(status_code=400, detail={"reason": "empty_patch"})
    _ensure_db()
    with _LOCK:
        stored = _get_record_locked(configuration_id)
        if stored.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
        if stored.archived_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_configuration_archived"},
            )
        if stored.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "configuration_signed_and_frozen"},
            )
        if expected_version != stored.version:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "configuration_version_conflict",
                    "expected_version": expected_version,
                    "stored_version": stored.version,
                },
            )
        merged = _model_dict(stored.configuration)
        merged.update(patch)
        merged["schema_version"] = SCHEMA_VERSION
        merged["validation"] = None
        catalog = _catalog_payload()
        configuration = _configuration_with_fixed_board_devices_or_422(
            merged,
            catalog,
        )
        catalog_hash = _catalog_hash(catalog)
        next_version = stored.version + 1
        stamped, config_hash, topology = _stamp_configuration_or_422(
            configuration,
            catalog_hash,
            configuration_id=stored.configuration_id,
            version=next_version,
        )
        candidate = stored.model_copy(deep=True)
        candidate.version = next_version
        candidate.configuration = stamped
        candidate.configuration_hash = config_hash
        candidate.topology_fingerprint = topology
        candidate.catalog_snapshot_sha256 = catalog_hash
        candidate.updated_at = _utc_now()
        candidate.validation_result = None
        candidate.build_result = None
        candidate.signed_at = None
        candidate.signed_by = None
        candidate.signed_hash = None
        candidate.signature_b64 = None
        candidate.signed_manifest = None
        _persist_record(candidate)
        _STORE[configuration_id] = candidate
        result = candidate.model_copy(deep=True)
    _set_etag(response, result.version)
    return result


@router.post("/{configuration_id}/rebind", response_model=HardwareConfigurationRecord)
def rebind_hardware_configuration(
    configuration_id: str,
    identity: HardwareIdentityBinding,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: str = Depends(current_user),
) -> HardwareConfigurationRecord:
    return patch_hardware_configuration(
        configuration_id,
        HardwareConfigurationPatch(identity=identity),
        response,
        if_match,
        actor,
    )


@router.post(
    "/{configuration_id}/revisions",
    response_model=HardwareConfigurationRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_hardware_configuration_revision(
    configuration_id: str,
    body: HardwareConfigurationRevisionCreate,
    response: Response,
    actor: str = Depends(current_user),
) -> HardwareConfigurationRecord:
    """Fork a signed configuration into a new mutable durable record.

    Sealed bytes never become editable again.  Rebind/rework therefore gets a
    new identity with an explicit ``supersedes_configuration_id`` lineage.
    """

    _ensure_db()
    with _LOCK:
        source = _get_record_locked(configuration_id)
        if source.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
        if source.archived_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_configuration_archived"},
            )
        if source.signed_at is None or source.signed_hash is None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "revision_source_must_be_signed"},
            )

        configuration_id_new = str(uuid.uuid4())
        config_payload = _model_dict(source.configuration)
        if body.identity is not None:
            config_payload["identity"] = _model_dict(body.identity)
        config_payload["validation"] = None
        catalog = _catalog_payload()
        configuration = _configuration_with_fixed_board_devices_or_422(
            config_payload,
            catalog,
        )
        catalog_hash = _catalog_hash(catalog)
        stamped, config_hash, topology = _stamp_configuration_or_422(
            configuration,
            catalog_hash,
            configuration_id=configuration_id_new,
            version=1,
        )
        now = _utc_now()
        revision = HardwareConfigurationRecord(
            configuration_id=configuration_id_new,
            owner_actor=actor,
            version=1,
            configuration=stamped,
            configuration_hash=config_hash,
            topology_fingerprint=topology,
            catalog_snapshot_sha256=catalog_hash,
            created_at=now,
            updated_at=now,
            supersedes_configuration_id=source.configuration_id,
        )
        _persist_record(revision)
        _STORE[revision.configuration_id] = revision
        result = revision.model_copy(deep=True)
    _set_etag(response, result.version)
    return result


@router.delete("/{configuration_id}", response_model=HardwareConfigurationRecord)
def archive_hardware_configuration(
    configuration_id: str,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: str = Depends(current_user),
) -> HardwareConfigurationRecord:
    """Archive one record without deleting certification evidence."""

    expected_version = _parse_if_match(if_match)
    _ensure_db()
    with _LOCK:
        stored = _get_record_locked(configuration_id)
        if stored.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
        if expected_version != stored.version:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "configuration_version_conflict",
                    "expected_version": expected_version,
                    "stored_version": stored.version,
                },
            )
        if stored.archived_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_configuration_already_archived"},
            )
        archived = stored.model_copy(deep=True)
        archived.archived_at = _utc_now()
        archived.archived_by = actor
        archived.updated_at = archived.archived_at
        _persist_record(archived)
        _STORE[configuration_id] = archived
        result = archived.model_copy(deep=True)
    _set_etag(response, result.version)
    return result


@router.get("/{configuration_id}/topology", response_model=HardwareTopologyProjection)
def get_hardware_topology(
    configuration_id: str,
    actor: str = Depends(current_user),
) -> HardwareTopologyProjection:
    _ensure_db()
    with _LOCK:
        record = _get_record_locked(configuration_id).model_copy(deep=True)
        if record.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    return project_topology(record)


@router.get("/{configuration_id}/probe-plan", response_model=HardwareProbePlan)
def get_hardware_probe_plan(
    configuration_id: str,
    actor: str = Depends(current_user),
) -> HardwareProbePlan:
    _ensure_db()
    with _LOCK:
        record = _get_record_locked(configuration_id).model_copy(deep=True)
        if record.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    return project_probe_plan(record)


@router.get("/{configuration_id}/live-board-snapshot", response_model=HardwareLiveBoardSnapshot)
def get_hardware_live_board_snapshot(
    configuration_id: str,
    reset_first: bool = True,
    actor: str = Depends(current_user),
) -> HardwareLiveBoardSnapshot:
    """Read one observation-only mPilot board sample through SWD.

    This endpoint is for Assemble/bench visibility.  It deliberately does not
    create durable evidence and does not relax the signed preflight evidence
    path used by review/sign-off.
    """

    _ensure_db()
    with _LOCK:
        record = _get_record_locked(configuration_id).model_copy(deep=True)
        if record.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    if record.configuration.board.component_id != "board/mpilot-h753":
        raise HTTPException(
            status_code=400,
            detail={
                "reason": "live_board_snapshot_unsupported_board",
                "message": "SWD live snapshots are implemented for mPilot H753 only.",
            },
        )

    from . import mpilot_preflight_swd

    try:
        raw_snapshot = dict(
            mpilot_preflight_swd.capture_live_board_snapshot(
                reset_first=reset_first
            )
        )
    except mpilot_preflight_swd.MpilotPreflightSwdUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"reason": "mpilot_preflight_swd_unavailable", "message": str(exc)},
        ) from exc
    except mpilot_preflight_swd.MpilotPreflightSwdError as exc:
        raise HTTPException(
            status_code=502,
            detail={"reason": "mpilot_live_board_snapshot_failed", "message": str(exc)},
        ) from exc

    expected_identity = {
        "configuration_id": record.configuration_id,
        "configuration_version": record.version,
        "configuration_hash": record.configuration_hash,
        "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
        "topology_fingerprint": record.topology_fingerprint,
    }
    mismatch_fields = sorted(
        key for key, expected in expected_identity.items() if raw_snapshot.get(key) != expected
    )
    return HardwareLiveBoardSnapshot(
        source=raw_snapshot["source"],
        board_id=record.configuration.board.component_id,
        configuration_id=raw_snapshot["configuration_id"],
        configuration_version=raw_snapshot["configuration_version"],
        configuration_hash=raw_snapshot["configuration_hash"],
        catalog_snapshot_sha256=raw_snapshot["catalog_snapshot_sha256"],
        topology_fingerprint=raw_snapshot["topology_fingerprint"],
        report_sha256=raw_snapshot["report_sha256"],
        captured_at=raw_snapshot["captured_at"],
        processor_identity=raw_snapshot["processor_identity"],
        target_overall_status=raw_snapshot["overall_status"],
        memory_self_test_passed=raw_snapshot["memory_self_test_passed"],
        peripheral_bringup_status=raw_snapshot["peripheral_bringup_status"],
        matches_configuration=not mismatch_fields,
        mismatch_fields=mismatch_fields,
        devices=raw_snapshot["devices"],
    )


@router.post("/{configuration_id}/validate", response_model=HardwareValidationResult)
def validate_hardware_configuration(
    configuration_id: str,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: str = Depends(current_user),
) -> HardwareValidationResult:
    expected_version = _parse_if_match(if_match)
    _ensure_db()
    with _LOCK:
        stored = _get_record_locked(configuration_id)
        if stored.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
        if stored.archived_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_configuration_archived"},
            )
        if expected_version != stored.version:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "configuration_version_conflict",
                    "expected_version": expected_version,
                    "stored_version": stored.version,
                },
            )
        _resolve_upstream(stored.configuration.identity)
        _require_upstream_hardware_applicability(stored)
        verdict = validate_configuration_record(stored)
        candidate = stored.model_copy(deep=True)
        candidate.validation_result = verdict
        candidate.updated_at = _utc_now()
        _persist_record(candidate)
        _STORE[configuration_id] = candidate
    _set_etag(response, expected_version)
    return verdict


@router.post(
    "/{configuration_id}/materialize",
    response_model=HardwareMaterializationResult,
)
def materialize_hardware_configuration(
    configuration_id: str,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: str = Depends(current_user),
) -> HardwareMaterializationResult:
    """Materialize one exact, currently validated durable snapshot."""

    expected_version = _parse_if_match(if_match)
    _ensure_db()
    with _LOCK:
        snapshot = _require_current_validated_snapshot_locked(
            configuration_id,
            expected_version=expected_version,
            actor=actor,
            allow_signed=True,
        )
    from . import hardware_materializer

    try:
        result = _materialize_detached(snapshot)
    except hardware_materializer.HardwareMaterializationError as exc:
        # HardwareMaterializationError derives from ValueError.  A valid
        # durable record should normally be materializable; retain a 422
        # boundary for a newly tightened generator contract and expose its
        # precise field path instead of returning an unstructured 500.
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "hardware_materialization_rejected",
                "message": str(exc),
            },
        ) from exc

    # File generation happens without the service lock.  Recheck the exact
    # OCC identity and authority chain before returning paths as current.
    with _LOCK:
        current = _require_current_validated_snapshot_locked(
            configuration_id,
            expected_version=expected_version,
            actor=actor,
            allow_signed=True,
        )
        if _record_identity(current) != _record_identity(snapshot):
            raise HTTPException(
                status_code=409,
                detail={"reason": "configuration_changed_during_materialization"},
            )
    _set_etag(response, expected_version)
    return result


@router.post(
    "/{configuration_id}/build",
    response_model=HardwareBuildBinding,
)
def build_hardware_configuration(
    configuration_id: str,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: str = Depends(current_user),
) -> HardwareBuildBinding:
    """Build and sign firmware from a detached HardwareConfigurationV2 snapshot.

    The compiler runs outside ``_LOCK``.  Before the result is attached, the
    full OCC/upstream/catalog/validation identity is checked again.  Thus a
    concurrent PATCH may leave a content-addressed orphan artifact, but it can
    never attach that artifact to a newer configuration revision.
    """

    expected_version = _parse_if_match(if_match)
    _ensure_db()
    with _LOCK:
        snapshot = _require_current_validated_snapshot_locked(
            configuration_id,
            expected_version=expected_version,
            actor=actor,
            allow_signed=False,
        )
        if snapshot.build_result is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "hardware_build_already_exists_for_version",
                    "audit_id": snapshot.build_result.audit_id,
                },
            )

    attempted = _append_build_audit(
        actor=actor,
        action="rerun",
        state="attempted",
        record=snapshot,
    )
    attempt_audit_id = str(attempted.id)

    from . import hardware_materializer, hw_build

    try:
        materialized = _materialize_detached(snapshot)
        producer_input = cast(
            hw_build.BuildRequest,
            _FirmwareProducerInput(
                board_id=snapshot.configuration.board.component_id.removeprefix("board/")
            ),
        )
        schema_pins = hw_build._schema_pins()
        binary_path, firmware_meta = hw_build._produce_firmware(
            attempt_audit_id,
            producer_input,
            schema_pins,
            hardware_config_source=Path(materialized.source_path),
        )
        binary_bytes = binary_path.read_bytes()
        binary_sha256 = hashlib.sha256(binary_bytes).hexdigest()
        compiler = firmware_meta.get("compiler")
        mcu_profile = firmware_meta.get("mcu_profile")
        artifact_role = firmware_meta.get("artifact_role")
        if not isinstance(compiler, str) or not compiler:
            raise hw_build.FirmwareToolchainError("firmware producer omitted its compiler identity")
        if not isinstance(mcu_profile, str) or not mcu_profile:
            raise hw_build.FirmwareToolchainError(
                "firmware producer omitted its MCU profile identity"
            )
        if artifact_role != "hardware_preflight":
            raise hw_build.FirmwareToolchainError(
                "Stage-6 producer must return "
                "artifact_role='hardware_preflight'; final mission firmware "
                "is assembled only by the Burn mission-slice pipeline"
            )
        required_hashes = {
            "elf_sha256": firmware_meta.get("elf_sha256"),
            "map_sha256": firmware_meta.get("map_sha256"),
            "hardware_config_source_sha256": firmware_meta.get("hardware_config_source_sha256"),
        }
        invalid_hashes = sorted(
            key
            for key, value in required_hashes.items()
            if not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
        )
        required_paths = {
            "elf_path": firmware_meta.get("elf_path"),
            "map_path": firmware_meta.get("map_path"),
        }
        invalid_paths = sorted(
            key for key, value in required_paths.items() if not isinstance(value, str) or not value
        )
        if invalid_hashes or invalid_paths:
            missing = ", ".join(invalid_hashes + invalid_paths)
            raise hw_build.FirmwareToolchainError(
                "firmware producer omitted required provenance fields: " + missing
            )
        elf_sha256 = cast(str, required_hashes["elf_sha256"])
        map_sha256 = cast(str, required_hashes["map_sha256"])
        hardware_config_source_sha256 = cast(str, required_hashes["hardware_config_source_sha256"])
        elf_path = cast(str, required_paths["elf_path"])
        map_path = cast(str, required_paths["map_path"])

        built_at = _utc_now()
        signed_manifest: Dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "artifact_kind": "jihad.hardware_configuration_preflight",
            "artifact_role": artifact_role,
            "audit_id": attempt_audit_id,
            "configuration_id": snapshot.configuration_id,
            "version": snapshot.version,
            "configuration_hash": snapshot.configuration_hash,
            "topology_fingerprint": snapshot.topology_fingerprint,
            "catalog_snapshot_sha256": snapshot.catalog_snapshot_sha256,
            "materialization_hash": materialized.manifest_hash,
            "artifact_sha256": binary_sha256,
            "compiler": compiler,
            "mcu_profile": mcu_profile,
            "elf_sha256": elf_sha256,
            "elf_path": elf_path,
            "map_sha256": map_sha256,
            "map_path": map_path,
            "hardware_config_source_sha256": hardware_config_source_sha256,
            "schema_pins": schema_pins,
            "built_at": built_at.isoformat(),
        }
        artifact_signature_b64 = hw_build._sign_payload(_canonical_bytes(signed_manifest))
        if artifact_signature_b64 is None:
            _append_build_audit(
                actor=actor,
                action="reject",
                state="failed",
                record=snapshot,
                attempt_audit_id=attempt_audit_id,
                reason="hardware_build_signing_key_unavailable",
            )
            raise HTTPException(
                status_code=503,
                detail={
                    "reason": "hardware_build_signing_key_unavailable",
                    "audit_id": attempt_audit_id,
                },
            )
        _write_artifact_signature(
            binary_path,
            signed_manifest,
            artifact_signature_b64,
        )
    except HTTPException:
        raise
    except hardware_materializer.HardwareMaterializationError as exc:
        _append_build_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            attempt_audit_id=attempt_audit_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "hardware_materialization_rejected",
                "audit_id": attempt_audit_id,
                "message": str(exc),
            },
        ) from exc
    except hw_build.FirmwareToolchainError as exc:
        _append_build_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            attempt_audit_id=attempt_audit_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "firmware_toolchain_unavailable",
                "audit_id": attempt_audit_id,
                "message": str(exc),
            },
        ) from exc
    except hw_build.SigningKeyConfigurationError as exc:
        _append_build_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            attempt_audit_id=attempt_audit_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "signing_key_misconfigured",
                "audit_id": attempt_audit_id,
                "message": str(exc),
            },
        ) from exc
    except OSError as exc:
        _append_build_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            attempt_audit_id=attempt_audit_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "hardware_build_artifact_io_failed",
                "audit_id": attempt_audit_id,
                "message": str(exc),
            },
        ) from exc
    except Exception as exc:
        # Rule #13: unexpected producer failures are never swallowed.  Record
        # the terminal state durably, then preserve the original traceback.
        _append_build_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            attempt_audit_id=attempt_audit_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise

    binding = HardwareBuildBinding(
        audit_id=attempt_audit_id,
        configuration_id=snapshot.configuration_id,
        version=snapshot.version,
        configuration_hash=snapshot.configuration_hash,
        topology_fingerprint=snapshot.topology_fingerprint,
        catalog_snapshot_sha256=snapshot.catalog_snapshot_sha256,
        materialization_hash=materialized.manifest_hash,
        artifact_sha256=binary_sha256,
        artifact_signature_b64=artifact_signature_b64,
        artifact_url=(
            f"/api/hardware-configurations/{snapshot.configuration_id}/builds/"
            f"{attempt_audit_id}/firmware.bin"
        ),
        artifact_role="hardware_preflight",
        compiler=compiler,
        mcu_profile=mcu_profile,
        elf_sha256=elf_sha256,
        elf_path=elf_path,
        map_sha256=map_sha256,
        map_path=map_path,
        hardware_config_source_sha256=hardware_config_source_sha256,
        built_at=built_at,
    )

    try:
        with _LOCK:
            current = _require_current_validated_snapshot_locked(
                configuration_id,
                expected_version=expected_version,
                actor=actor,
                allow_signed=False,
            )
            if _record_identity(current) != _record_identity(snapshot):
                raise HTTPException(
                    status_code=409,
                    detail={"reason": "configuration_changed_during_build"},
                )
            if current.build_result != snapshot.build_result:
                raise HTTPException(
                    status_code=409,
                    detail={"reason": "build_result_changed_during_build"},
                )
            # The success audit is appended while the configuration lock holds;
            # no PATCH can interleave between the final identity check and the
            # durable record write.  A persistence failure is followed by an
            # immutable reject event below.
            _append_build_audit(
                actor=actor,
                action="approve",
                state="succeeded",
                record=snapshot,
                attempt_audit_id=attempt_audit_id,
                artifact_hash=binary_sha256,
            )
            candidate = current.model_copy(deep=True)
            candidate.build_result = binding
            candidate.updated_at = built_at
            _persist_record(candidate)
            _STORE[configuration_id] = candidate
    except HTTPException as exc:
        _append_build_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            attempt_audit_id=attempt_audit_id,
            reason=f"HTTPException: {exc.detail}",
        )
        raise
    except sqlite3.Error as exc:
        _append_build_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            attempt_audit_id=attempt_audit_id,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise

    _set_etag(response, expected_version)
    return binding


def _owned_build_artifact(
    configuration_id: str,
    audit_id: str,
    actor: str,
) -> tuple[HardwareBuildBinding, Path]:
    """Resolve a current, owner-visible build and verify its stored bytes."""

    from . import hw_build

    record = read_hardware_configuration(configuration_id)
    if record.owner_actor != actor:
        raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    binding = record.build_result
    if binding is None or binding.audit_id != audit_id:
        raise HTTPException(status_code=404, detail={"reason": "hardware_build_not_found"})
    artifact_path = hw_build.BUILDS_DIR / audit_id / "firmware.bin"
    if not artifact_path.is_file():
        raise HTTPException(status_code=404, detail={"reason": "hardware_build_bytes_missing"})
    actual_sha256 = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    if actual_sha256 != binding.artifact_sha256:
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "hardware_build_artifact_hash_mismatch",
                "expected": binding.artifact_sha256,
                "actual": actual_sha256,
            },
        )
    return binding, artifact_path


def verify_hardware_configuration_authority(
    record: HardwareConfigurationRecord,
    *,
    require_configuration_signature: bool = True,
) -> None:
    """Cryptographically verify the current Stage-6 artifact chain.

    This re-reads the exact firmware bytes and signed sidecar from durable
    storage.  Comparing database strings alone is insufficient: an attacker
    or disk fault could replace the artifact after build while leaving the
    binding row intact.
    """

    from . import hw_build

    if record.archived_at is not None:
        raise HardwareConfigurationArtifactVerificationError("hardware configuration is archived")

    # Re-resolve the signed upstream chain every time an authority consumer
    # asks.  A locally intact Stage-6 signature must not survive a Vehicle,
    # Mission, or GNC re-sign that changed one of its captured pins.
    _resolve_upstream(record.configuration.identity)
    _require_upstream_hardware_applicability(record)

    binding = record.build_result
    if binding is None:
        raise HardwareConfigurationArtifactVerificationError(
            "hardware configuration has no build binding"
        )
    artifact_path = hw_build.BUILDS_DIR / binding.audit_id / "firmware.bin"
    if not artifact_path.is_file():
        raise HardwareConfigurationArtifactVerificationError("hardware build bytes are missing")
    actual_artifact_sha256 = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    if actual_artifact_sha256 != binding.artifact_sha256:
        raise HardwareConfigurationArtifactVerificationError(
            "hardware build artifact SHA-256 does not match its durable binding"
        )

    # The ELF and linker map are authority-bearing reproducibility evidence,
    # not decorative metadata.  Re-read the fixed build outputs so a disk
    # replacement cannot survive merely because the signed sidecar retained
    # the old digest strings.
    bound_files = (
        (artifact_path.with_suffix(".elf"), binding.elf_sha256, "ELF"),
        (artifact_path.with_suffix(".map"), binding.map_sha256, "linker map"),
        (
            _materialization_directory(record) / "hardware_configuration.generated.cpp",
            binding.hardware_config_source_sha256,
            "materialized hardware configuration source",
        ),
    )
    for bound_path, expected_sha256, label in bound_files:
        if not bound_path.is_file():
            raise HardwareConfigurationArtifactVerificationError(
                f"hardware build {label} is missing"
            )
        actual_sha256 = hashlib.sha256(bound_path.read_bytes()).hexdigest()
        if actual_sha256 != expected_sha256:
            raise HardwareConfigurationArtifactVerificationError(
                f"hardware build {label} SHA-256 does not match its durable binding"
            )

    sidecar_path = artifact_path.with_suffix(".bin.sig")
    if not sidecar_path.is_file():
        raise HardwareConfigurationArtifactVerificationError(
            "hardware build signature sidecar is missing"
        )
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HardwareConfigurationArtifactVerificationError(
            f"hardware build signature sidecar is unreadable: {type(exc).__name__}"
        ) from exc
    if not isinstance(sidecar, dict):
        raise HardwareConfigurationArtifactVerificationError(
            "hardware build signature sidecar must be a JSON object"
        )
    signed_manifest = sidecar.get("signed_manifest")
    signature_b64 = sidecar.get("signature_b64")
    if not isinstance(signed_manifest, dict) or not isinstance(signature_b64, str):
        raise HardwareConfigurationArtifactVerificationError(
            "hardware build signature sidecar has an invalid shape"
        )
    expected_manifest_fields: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "artifact_kind": "jihad.hardware_configuration_preflight",
        "artifact_role": binding.artifact_role,
        "audit_id": binding.audit_id,
        "configuration_id": record.configuration_id,
        "version": record.version,
        "configuration_hash": record.configuration_hash,
        "topology_fingerprint": record.topology_fingerprint,
        "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
        "materialization_hash": binding.materialization_hash,
        "artifact_sha256": binding.artifact_sha256,
        "compiler": binding.compiler,
        "mcu_profile": binding.mcu_profile,
        "elf_sha256": binding.elf_sha256,
        "elf_path": binding.elf_path,
        "map_sha256": binding.map_sha256,
        "map_path": binding.map_path,
        "hardware_config_source_sha256": binding.hardware_config_source_sha256,
        "built_at": binding.built_at.isoformat(),
    }
    mismatched_fields = [
        field
        for field, expected in expected_manifest_fields.items()
        if signed_manifest.get(field) != expected
    ]
    if mismatched_fields or signature_b64 != binding.artifact_signature_b64:
        raise HardwareConfigurationArtifactVerificationError(
            "hardware build sidecar disagrees with its durable binding: "
            + ", ".join(sorted(mismatched_fields or ["signature_b64"]))
        )
    if not hw_build._verify_payload(_canonical_bytes(signed_manifest), signature_b64):
        raise HardwareConfigurationArtifactVerificationError(
            "hardware build sidecar Ed25519 signature is invalid"
        )

    if require_configuration_signature:
        if (
            record.signed_hash is None
            or record.signature_b64 is None
            or record.signed_manifest is None
        ):
            raise HardwareConfigurationArtifactVerificationError(
                "hardware configuration signature or signed manifest is missing"
            )
        recomputed_signed_hash = _sha256(_model_dict(record.signed_manifest))
        if recomputed_signed_hash != record.signed_hash:
            raise HardwareConfigurationArtifactVerificationError(
                "hardware configuration signed manifest hash does not match signed_hash"
            )
        if not hw_build._verify_payload(
            record.signed_hash.encode("ascii"),
            record.signature_b64,
        ):
            raise HardwareConfigurationArtifactVerificationError(
                "hardware configuration Ed25519 signature is invalid"
            )


@router.post(
    "/{configuration_id}/preflight/flash",
    response_model=HardwarePreflightFlashResponse,
)
def flash_hardware_preflight(
    configuration_id: str,
    body: HardwarePreflightFlashRequest,
    response: Response,
    if_match: str = Header(..., alias="If-Match"),
    actor: str = Depends(require_role("engineer")),
) -> HardwarePreflightFlashResponse:
    """Flash and prove the exact current mPilot board-preflight artifact.

    The caller can acknowledge physical safety, but cannot choose a path,
    address, tool, target family, or binary.  Those values are derived from
    the current durable build binding and linker layout.  A successful result
    requires two independent read-backs: exact FLASH SHA-256 and the freshly
    booted target mailbox, which is persisted as physical evidence.
    """

    from . import firmware_upload, hw_build, mpilot_preflight_swd

    expected_version = _parse_if_match(if_match)
    _ensure_db()
    with _LOCK:
        snapshot = _require_current_validated_snapshot_locked(
            configuration_id,
            expected_version=expected_version,
            actor=actor,
            allow_signed=False,
        )
        if snapshot.configuration.configuration_purpose != "hardware_preflight":
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_preflight_purpose_required"},
            )
        if snapshot.configuration.board.component_id != "board/mpilot-h753":
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "hardware_preflight_board_unsupported",
                    "supported_board": "board/mpilot-h753",
                },
            )
        build = snapshot.build_result
        if (
            build is None
            or build.configuration_id != snapshot.configuration_id
            or build.version != snapshot.version
            or build.configuration_hash != snapshot.configuration_hash
            or build.topology_fingerprint != snapshot.topology_fingerprint
            or build.catalog_snapshot_sha256 != snapshot.catalog_snapshot_sha256
            or build.artifact_role != "hardware_preflight"
        ):
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_preflight_build_missing_or_stale"},
            )
        if body.expected_build_audit_id != build.audit_id:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "hardware_preflight_build_identity_mismatch",
                    "expected": build.audit_id,
                    "received": body.expected_build_audit_id,
                },
            )

    try:
        verify_hardware_configuration_authority(
            snapshot,
            require_configuration_signature=False,
        )
        owned_build, artifact_path = _owned_build_artifact(
            snapshot.configuration_id,
            build.audit_id,
            actor,
        )
    except HardwareConfigurationArtifactVerificationError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "hardware_build_authority_verification_failed",
                "message": str(exc),
            },
        ) from exc
    except hw_build.SigningKeyConfigurationError as exc:
        raise HTTPException(
            status_code=500,
            detail={"reason": "signing_key_misconfigured", "message": str(exc)},
        ) from exc
    if owned_build != build:
        raise HTTPException(
            status_code=409,
            detail={"reason": "hardware_preflight_build_changed_before_flash"},
        )

    # The attempted audit must commit before any command that can mutate the
    # target.  If audit storage is unavailable, the physical action is denied.
    attempted = _append_preflight_flash_audit(
        actor=actor,
        action="rerun",
        state="attempted",
        record=snapshot,
        build_audit_id=build.audit_id,
        safety=body.safety,
    )
    attempt_audit_id = str(attempted.id)
    physical_result: Optional[Mapping[str, Any]] = None
    try:
        physical_result = mpilot_preflight_swd.flash_physical_preflight(
            artifact_path=artifact_path,
            artifact_sha256=build.artifact_sha256,
        )

        # ``record_hardware_evidence`` performs a fresh OCC/build check, then
        # pulls the just-booted mailbox through the trusted SWD collector.  No
        # measurement fields come from this request body.
        evidence = record_hardware_evidence(
            configuration_id,
            HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=snapshot.version,
                topology_fingerprint=snapshot.topology_fingerprint,
            ),
            actor,
        )
        succeeded_at = _utc_now()
        _append_preflight_flash_audit(
            actor=actor,
            action="approve",
            state="succeeded",
            record=snapshot,
            build_audit_id=build.audit_id,
            safety=body.safety,
            attempt_audit_id=attempt_audit_id,
            physical_result=physical_result,
            evidence_id=evidence.evidence_id,
        )
    except (firmware_upload.ToolNotFoundError, mpilot_preflight_swd.MpilotPreflightSwdUnavailable) as exc:
        _append_preflight_flash_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            build_audit_id=build.audit_id,
            safety=body.safety,
            attempt_audit_id=attempt_audit_id,
            physical_result=physical_result,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise HTTPException(
            status_code=503,
            detail={"reason": "mpilot_preflight_swd_unavailable", "message": str(exc)},
        ) from exc
    except firmware_upload.UnsupportedUploadMethodError as exc:
        _append_preflight_flash_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            build_audit_id=build.audit_id,
            safety=body.safety,
            attempt_audit_id=attempt_audit_id,
            physical_result=physical_result,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise HTTPException(
            status_code=400,
            detail={"reason": "mpilot_preflight_swd_method_unsupported", "message": str(exc)},
        ) from exc
    except (firmware_upload.UploadFailedError, mpilot_preflight_swd.MpilotPreflightSwdError) as exc:
        _append_preflight_flash_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            build_audit_id=build.audit_id,
            safety=body.safety,
            attempt_audit_id=attempt_audit_id,
            physical_result=physical_result,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise HTTPException(
            status_code=502,
            detail={"reason": "mpilot_preflight_flash_or_capture_failed", "message": str(exc)},
        ) from exc
    except HTTPException as exc:
        _append_preflight_flash_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            build_audit_id=build.audit_id,
            safety=body.safety,
            attempt_audit_id=attempt_audit_id,
            physical_result=physical_result,
            reason=f"HTTPException: {exc.detail}",
        )
        raise
    except Exception as exc:
        _append_preflight_flash_audit(
            actor=actor,
            action="reject",
            state="failed",
            record=snapshot,
            build_audit_id=build.audit_id,
            safety=body.safety,
            attempt_audit_id=attempt_audit_id,
            physical_result=physical_result,
            reason=f"{type(exc).__name__}: {exc}",
        )
        raise

    _set_etag(response, expected_version)
    return HardwarePreflightFlashResponse(
        configuration_id=snapshot.configuration_id,
        version=snapshot.version,
        configuration_hash=snapshot.configuration_hash,
        topology_fingerprint=snapshot.topology_fingerprint,
        catalog_snapshot_sha256=snapshot.catalog_snapshot_sha256,
        build_audit_id=build.audit_id,
        artifact_sha256=build.artifact_sha256,
        readback_sha256=str(physical_result["readback_sha256"]),
        flash_address=str(physical_result["flash_address"]),
        bytes_written=int(physical_result["bytes_written"]),
        tool=str(physical_result["tool"]),
        device_identity=str(physical_result["device_identity"]),
        flashed_at=succeeded_at,
        evidence=evidence,
    )


@router.get("/{configuration_id}/builds/{audit_id}/firmware.bin")
def download_hardware_configuration_artifact(
    configuration_id: str,
    audit_id: str,
    actor: str = Depends(current_user),
) -> FileResponse:
    binding, artifact_path = _owned_build_artifact(configuration_id, audit_id, actor)
    return FileResponse(
        artifact_path,
        media_type="application/octet-stream",
        filename=f"hardware_configuration_{configuration_id}_v{binding.version}.bin",
        headers={
            "X-JIHAD-Artifact-SHA256": binding.artifact_sha256,
            "X-JIHAD-Configuration-Hash": binding.configuration_hash,
            "X-JIHAD-Topology-Fingerprint": binding.topology_fingerprint,
        },
    )


@router.get("/{configuration_id}/builds/{audit_id}/firmware.bin.sig")
def download_hardware_configuration_signature(
    configuration_id: str,
    audit_id: str,
    actor: str = Depends(current_user),
) -> FileResponse:
    _binding, artifact_path = _owned_build_artifact(configuration_id, audit_id, actor)
    signature_path = artifact_path.with_suffix(".bin.sig")
    if not signature_path.is_file():
        raise HTTPException(
            status_code=404,
            detail={"reason": "hardware_build_signature_missing"},
        )
    return FileResponse(
        signature_path,
        media_type="application/json",
        filename=f"hardware_configuration_{configuration_id}.bin.sig",
    )


@router.get("/{configuration_id}/evidence", response_model=List[HardwareEvidenceRecord])
def list_hardware_evidence(
    configuration_id: str,
    actor: str = Depends(current_user),
) -> List[HardwareEvidenceRecord]:
    _ensure_db()
    with _LOCK:
        record = _get_record_locked(configuration_id)
        if record.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
    return _load_evidence(configuration_id)


class HardwareEvidenceContractError(RuntimeError):
    """The HAL returned well-formed evidence for the wrong authored truth."""


def _require_exact_evidence_ids(*, actual: List[str], expected: List[str], label: str) -> None:
    if len(actual) != len(expected) or set(actual) != set(expected):
        missing = sorted(set(expected) - set(actual))
        unexpected = sorted(set(actual) - set(expected))
        raise HardwareEvidenceContractError(
            f"{label} does not match the server probe contract "
            f"(missing={missing}, unexpected={unexpected})"
        )


def _validate_captured_evidence_contract(
    *,
    record: HardwareConfigurationRecord,
    probe_plan: HardwareProbePlan,
    requested_kind: EvidenceKind,
    captured: HardwareEvidenceCaptureResult,
) -> bool:
    """Bind typed HAL measurements to the exact server-authored topology.

    Shape validation alone cannot prove that a live HAL measured the requested
    configuration.  This cross-check rejects stale/wrong-device projections,
    checks every kind-specific identity, and only then derives the verdict.
    """

    payload = captured.payload
    if payload.kind != requested_kind:
        raise HardwareEvidenceContractError(
            f"HAL returned payload kind {payload.kind!r} for {requested_kind!r} request"
        )
    if payload.configuration_id != record.configuration_id:
        raise HardwareEvidenceContractError("payload configuration_id is stale or foreign")
    if payload.configuration_version != record.version:
        raise HardwareEvidenceContractError("payload configuration_version is stale")
    if payload.topology_fingerprint != record.topology_fingerprint:
        raise HardwareEvidenceContractError("payload topology_fingerprint is stale or foreign")
    if payload.probe_channel_ids != probe_plan.channel_ids:
        raise HardwareEvidenceContractError(
            "payload probe_channel_ids must exactly equal the ordered server probe plan"
        )

    channels_by_id = {channel.channel_id: channel for channel in probe_plan.channels}
    cfg = record.configuration

    if isinstance(payload, HardwareInventoryEvidencePayload):
        expected_components = {
            component.instance_id: component.catalog_id for component in cfg.components
        }
        actual_components = {
            device.component_instance_id: device.catalog_id for device in payload.devices
        }
        _require_exact_evidence_ids(
            actual=list(actual_components),
            expected=list(expected_components),
            label="inventory component identities",
        )
        mismatched_catalog_ids = sorted(
            instance_id
            for instance_id, catalog_id in actual_components.items()
            if expected_components[instance_id] != catalog_id
        )
        if mismatched_catalog_ids:
            raise HardwareEvidenceContractError(
                f"inventory catalog identity mismatch for instances {mismatched_catalog_ids}"
            )

    elif isinstance(payload, HardwareWiringEvidencePayload):
        _require_exact_evidence_ids(
            actual=[row.channel_id for row in payload.channels],
            expected=probe_plan.channel_ids,
            label="wiring channel identities",
        )
        wrong_kind = sorted(
            row.channel_id
            for row in payload.channels
            if channels_by_id[row.channel_id].kind != row.channel_kind
        )
        if wrong_kind:
            raise HardwareEvidenceContractError(f"wiring channel kind mismatch for {wrong_kind}")

    elif isinstance(payload, HardwareCalibrationEvidencePayload):
        sensors_by_role: Mapping[ComponentCategory, tuple[CalibrationSensorId, ...]] = {
            ComponentCategory.IMU: ("accel", "gyro"),
            ComponentCategory.MAG: ("mag",),
            ComponentCategory.PITOT: ("pitot",),
            ComponentCategory.BARO: ("baro",),
        }
        expected_keys = sorted(
            (component.instance_id, sensor_id)
            for component in cfg.components
            for sensor_id in sensors_by_role.get(component.role, ())
        )
        actual_keys = [(row.component_instance_id, row.sensor_id) for row in payload.calibrations]
        if actual_keys != expected_keys:
            raise HardwareEvidenceContractError(
                "calibration rows must exactly cover every configured calibratable "
                f"sensor (expected={expected_keys}, actual={actual_keys})"
            )
        for row in payload.calibrations:
            expected_channels = [
                channel.channel_id
                for channel in probe_plan.channels
                if channel.kind == "data" and channel.target_node_id == row.component_instance_id
            ]
            if not expected_channels:
                raise HardwareEvidenceContractError(
                    "calibration sensor has no authored data/readback channel: "
                    f"{row.component_instance_id}"
                )
            if row.channel_ids != expected_channels:
                raise HardwareEvidenceContractError(
                    "calibration channel identity mismatch for "
                    f"{row.component_instance_id}/{row.sensor_id}"
                )
            if row.fitted_at != captured.measured_at:
                raise HardwareEvidenceContractError(
                    "calibration fittedAt must equal the capture measured_at"
                )

    elif isinstance(payload, HardwareActuatorEvidencePayload):
        actuator_instances = {
            component.instance_id
            for component in cfg.components
            if component.role
            in {
                ComponentCategory.FIN_ACTUATOR,
                ComponentCategory.TVC,
                ComponentCategory.RCS,
            }
        }
        expected_channels = [
            channel.channel_id
            for channel in probe_plan.channels
            if channel.kind == "control" and channel.target_node_id in actuator_instances
        ]
        _require_exact_evidence_ids(
            actual=[row.channel_id for row in payload.channels],
            expected=expected_channels,
            label="actuator readback channel identities",
        )

    elif isinstance(payload, HardwarePowerEvidencePayload):
        expected_rails = {rail.rail_id: rail for rail in cfg.power.rails}
        _require_exact_evidence_ids(
            actual=[row.rail_id for row in payload.rails],
            expected=list(expected_rails),
            label="power rail identities",
        )
        mismatched_limits = sorted(
            row.rail_id
            for row in payload.rails
            if not math.isclose(
                row.nominal_voltage_v,
                expected_rails[row.rail_id].nominal_voltage_v,
                rel_tol=0.0,
                abs_tol=1.0e-12,
            )
            or not math.isclose(
                row.current_limit_a,
                expected_rails[row.rail_id].current_limit_a,
                rel_tol=0.0,
                abs_tol=1.0e-12,
            )
        )
        if mismatched_limits:
            raise HardwareEvidenceContractError(
                f"power evidence attempted to redefine authored rail limits for {mismatched_limits}"
            )

    elif isinstance(payload, HardwarePreflightEvidencePayload):
        build = record.build_result
        if cfg.configuration_purpose != "hardware_preflight":
            raise HardwareEvidenceContractError(
                "hardware preflight evidence requires configuration_purpose='hardware_preflight'"
            )
        if build is None:
            raise HardwareEvidenceContractError(
                "hardware preflight evidence has no server-owned build binding"
            )
        expected_build_identity = {
            "board_id": cfg.board.component_id,
            "configuration_hash": record.configuration_hash,
            "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
            "build_audit_id": build.audit_id,
            "artifact_role": build.artifact_role,
            "artifact_sha256": build.artifact_sha256,
            "elf_sha256": build.elf_sha256,
            "materialization_hash": build.materialization_hash,
            "hardware_config_source_sha256": build.hardware_config_source_sha256,
        }
        mismatched_build_fields = sorted(
            field
            for field, expected in expected_build_identity.items()
            if getattr(payload, field) != expected
        )
        if mismatched_build_fields:
            raise HardwareEvidenceContractError(
                "preflight target image identity does not match the current build "
                f"for fields {mismatched_build_fields}"
            )
        if captured.producer.device_identity != payload.processor_identity:
            raise HardwareEvidenceContractError(
                "preflight processor identity does not match the HAL producer identity"
            )

        expected_devices = sorted(
            (
                assignment.component_instance_id,
                next(
                    component.catalog_id
                    for component in cfg.components
                    if component.instance_id == assignment.component_instance_id
                ),
                assignment.board_endpoint_id,
                assignment.driver_id,
            )
            for assignment in cfg.assignments
        )
        actual_devices = [
            (
                row.component_instance_id,
                row.catalog_id,
                row.endpoint_id,
                row.driver_id,
            )
            for row in payload.devices
        ]
        if actual_devices != expected_devices:
            raise HardwareEvidenceContractError(
                "preflight device rows must exactly cover the authored assignments "
                f"(expected={expected_devices}, actual={actual_devices})"
            )

    else:
        radio_instances = {
            component.instance_id
            for component in cfg.components
            if component.role == ComponentCategory.RADIO
        }
        expected_channels = [
            channel.channel_id
            for channel in probe_plan.channels
            if channel.kind == "data" and channel.target_node_id in radio_instances
        ]
        _require_exact_evidence_ids(
            actual=[row.channel_id for row in payload.channels],
            expected=expected_channels,
            label="flight-radio comms channel identities",
        )

    return _derive_evidence_passed(payload)


@router.post(
    "/{configuration_id}/evidence",
    response_model=HardwareEvidenceRecord,
    status_code=status.HTTP_201_CREATED,
)
def record_hardware_evidence(
    configuration_id: str,
    body: HardwareEvidenceCaptureRequest,
    actor: str = Depends(require_role("engineer")),
) -> HardwareEvidenceRecord:
    from . import bridge_service, hw_build

    _ensure_db()
    with _LOCK:
        snapshot = _get_record_locked(configuration_id).model_copy(deep=True)
        if snapshot.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
        if snapshot.archived_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_configuration_archived"},
            )
        if snapshot.signed_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "configuration_signed_and_frozen"},
            )
        if body.configuration_version != snapshot.version:
            raise HTTPException(
                status_code=409,
                detail={"reason": "evidence_configuration_version_stale"},
            )
        if body.topology_fingerprint != snapshot.topology_fingerprint:
            raise HTTPException(
                status_code=409,
                detail={"reason": "evidence_topology_fingerprint_mismatch"},
            )
        if body.kind == "hardware_preflight":
            if snapshot.configuration.configuration_purpose != "hardware_preflight":
                raise HTTPException(
                    status_code=409,
                    detail={"reason": "hardware_preflight_purpose_required"},
                )
            build = snapshot.build_result
            if (
                build is None
                or build.configuration_id != snapshot.configuration_id
                or build.version != snapshot.version
                or build.configuration_hash != snapshot.configuration_hash
                or build.topology_fingerprint != snapshot.topology_fingerprint
                or build.catalog_snapshot_sha256 != snapshot.catalog_snapshot_sha256
                or build.artifact_role != "hardware_preflight"
            ):
                raise HTTPException(
                    status_code=409,
                    detail={"reason": "hardware_preflight_build_missing_or_stale"},
                )
    probe_plan = project_probe_plan(snapshot)

    # A role claim and bridge liveness are both insufficient. The server pulls
    # the measurement from either the trusted device HAL or the read-only SWD
    # target mailbox and stamps the identity itself; no caller-supplied
    # passed/payload/producer fields can become physical readiness authority.
    if body.kind == "hardware_preflight" and not bridge_service.has_mpilot_preflight_swd():
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "mpilot_preflight_swd_unavailable",
                "message": (
                    "The mPilot physical SWD mailbox collector is required; "
                    "a generic bridge HAL or host/SIL source is not accepted."
                ),
            },
        )
    if body.kind != "hardware_preflight" and not bridge_service.has_real_hal_evidence():
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "real_hal_evidence_producer_unavailable",
                "message": (
                    "A live target-device HAL producer with source_scope="
                    f"{bridge_service.REAL_HAL_SOURCE_SCOPE!r} is required."
                ),
            },
        )
    try:
        captured_raw = bridge_service.capture_real_hal_evidence(
            kind=body.kind,
            configuration_id=snapshot.configuration_id,
            configuration_version=snapshot.version,
            configuration_hash=snapshot.configuration_hash,
            catalog_snapshot_sha256=snapshot.catalog_snapshot_sha256,
            topology_fingerprint=snapshot.topology_fingerprint,
            build_audit_id=(
                snapshot.build_result.audit_id if snapshot.build_result is not None else None
            ),
            artifact_sha256=(
                snapshot.build_result.artifact_sha256 if snapshot.build_result is not None else None
            ),
            elf_sha256=(
                snapshot.build_result.elf_sha256 if snapshot.build_result is not None else None
            ),
            materialization_hash=(
                snapshot.build_result.materialization_hash
                if snapshot.build_result is not None
                else None
            ),
            hardware_config_source_sha256=(
                snapshot.build_result.hardware_config_source_sha256
                if snapshot.build_result is not None
                else None
            ),
            artifact_path=(
                hw_build.BUILDS_DIR / snapshot.build_result.audit_id / "firmware.bin"
                if snapshot.build_result is not None
                else None
            ),
            channel_ids=probe_plan.channel_ids,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "reason": "real_hal_evidence_capture_failed",
                "message": str(exc),
            },
        ) from exc
    if captured_raw is None:
        raise HTTPException(
            status_code=503,
            detail={"reason": "real_hal_evidence_capture_unavailable"},
        )
    try:
        captured = HardwareEvidenceCaptureResult.model_validate(captured_raw)
        passed = _validate_captured_evidence_contract(
            record=snapshot,
            probe_plan=probe_plan,
            requested_kind=body.kind,
            captured=captured,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "reason": "real_hal_evidence_capture_invalid",
                "errors": exc.errors(include_context=False),
            },
        ) from exc
    except HardwareEvidenceContractError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "reason": "real_hal_evidence_contract_mismatch",
                "message": str(exc),
            },
        ) from exc
    authoritative = HardwareEvidenceCreate(
        kind=body.kind,
        source="hardware",
        configuration_version=snapshot.version,
        topology_fingerprint=snapshot.topology_fingerprint,
        probe_channel_ids=list(probe_plan.channel_ids),
        producer=captured.producer,
        passed=passed,
        payload=captured.payload,
        measured_at=captured.measured_at,
    )

    with _LOCK:
        stored = _get_record_locked(configuration_id)
        if stored.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
        if _record_identity(stored) != _record_identity(snapshot):
            raise HTTPException(
                status_code=409,
                detail={"reason": "configuration_changed_during_evidence_capture"},
            )
        if body.kind == "hardware_preflight" and stored.build_result != snapshot.build_result:
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_build_changed_during_preflight_capture"},
            )
        payload_hash = _sha256(_model_dict(authoritative.payload))
        record = HardwareEvidenceRecord(
            **_model_dict(authoritative),
            evidence_id=str(uuid.uuid4()),
            configuration_id=configuration_id,
            payload_sha256=payload_hash,
            recorded_at=_utc_now(),
            recorded_by=actor,
        )
        _persist_evidence(record)
    return record


def current_evidence_by_kind(
    record: HardwareConfigurationRecord,
) -> Dict[str, HardwareEvidenceRecord]:
    current: Dict[str, HardwareEvidenceRecord] = {}
    for evidence in _load_evidence(record.configuration_id):
        if (
            evidence.configuration_version == record.version
            and evidence.topology_fingerprint == record.topology_fingerprint
        ):
            current[evidence.kind] = evidence
    return current


@router.post("/{configuration_id}/sign", response_model=HardwareSignResponse)
def sign_hardware_configuration(
    configuration_id: str,
    body: HardwareSignRequest,
    actor: str = Depends(require_role("approver", "flight_director")),
) -> HardwareSignResponse:
    from . import hw_build

    _ensure_db()
    with _LOCK:
        stored = _get_record_locked(configuration_id)
        if stored.owner_actor != actor:
            raise HTTPException(status_code=403, detail={"reason": "not_configuration_owner"})
        if stored.archived_at is not None:
            raise HTTPException(
                status_code=409,
                detail={"reason": "hardware_configuration_archived"},
            )
        if stored.signed_at is not None:
            raise HTTPException(status_code=409, detail={"reason": "configuration_already_signed"})
        if body.expected_version != stored.version:
            raise HTTPException(
                status_code=409, detail={"reason": "configuration_version_conflict"}
            )
        if body.expected_configuration_hash != stored.configuration_hash:
            raise HTTPException(status_code=409, detail={"reason": "configuration_hash_mismatch"})
        if body.expected_topology_fingerprint != stored.topology_fingerprint:
            raise HTTPException(status_code=409, detail={"reason": "topology_fingerprint_mismatch"})
        _resolve_upstream(stored.configuration.identity)

        verdict = validate_configuration_record(stored)
        if not verdict.ok:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "hardware_configuration_invalid",
                    "findings": [_model_dict(item) for item in verdict.findings],
                },
            )
        if (
            stored.validation_result is None
            or stored.validation_result.version != stored.version
            or stored.validation_result.configuration_hash != stored.configuration_hash
            or not stored.validation_result.ok
        ):
            raise HTTPException(status_code=422, detail={"reason": "validation_missing_or_stale"})
        if (
            stored.build_result is None
            or stored.build_result.version != stored.version
            or stored.build_result.configuration_hash != stored.configuration_hash
            or stored.build_result.topology_fingerprint != stored.topology_fingerprint
        ):
            raise HTTPException(status_code=422, detail={"reason": "build_missing_or_stale"})

        try:
            verify_hardware_configuration_authority(
                stored,
                require_configuration_signature=False,
            )
        except HardwareConfigurationArtifactVerificationError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "hardware_build_authority_verification_failed",
                    "message": str(exc),
                },
            ) from exc
        except hw_build.SigningKeyConfigurationError as exc:
            raise HTTPException(
                status_code=500,
                detail={"reason": "signing_key_misconfigured", "message": str(exc)},
            ) from exc

        evidence = current_evidence_by_kind(stored)
        if stored.configuration.configuration_purpose == "hardware_preflight":
            required_kinds = {"hardware_preflight"}
        else:
            required_kinds = {
                "inventory",
                "wiring",
                "calibration",
                "actuator",
                "power",
                "comms",
            }
        expected_probe_channels = project_probe_plan(stored).channel_ids
        missing = sorted(required_kinds - set(evidence))
        failed = sorted(
            kind for kind in required_kinds if kind in evidence and not evidence[kind].passed
        )
        invalid_source = sorted(
            kind
            for kind in required_kinds
            if kind in evidence and evidence[kind].source != "hardware"
        )
        invalid_channel_binding = sorted(
            kind
            for kind in required_kinds
            if (kind in evidence and evidence[kind].probe_channel_ids != expected_probe_channels)
        )
        if missing or failed or invalid_source or invalid_channel_binding:
            raise HTTPException(
                status_code=422,
                detail={
                    "reason": "hardware_evidence_not_ready",
                    "missing": missing,
                    "failed": failed,
                    "invalid_source": invalid_source,
                    "invalid_channel_binding": invalid_channel_binding,
                },
            )

        signed_at = _utc_now()
        manifest = HardwareArtifactManifest(
            configuration_id=stored.configuration_id,
            version=stored.version,
            configuration_hash=stored.configuration_hash,
            topology_fingerprint=stored.topology_fingerprint,
            catalog_snapshot_sha256=stored.catalog_snapshot_sha256,
            identity=stored.configuration.identity,
            evidence_hashes={
                kind: _sha256(_model_dict(evidence[kind])) for kind in sorted(required_kinds)
            },
            build_artifact_sha256=stored.build_result.artifact_sha256,
            build_artifact_role=stored.build_result.artifact_role,
            materialization_hash=stored.build_result.materialization_hash,
            signed_at=signed_at,
            signed_by=actor,
        )
        signed_hash = _sha256(_model_dict(manifest))
        try:
            signature_b64 = hw_build._sign_payload(signed_hash.encode("ascii"))
        except hw_build.SigningKeyConfigurationError as exc:
            raise HTTPException(
                status_code=500,
                detail={"reason": "signing_key_misconfigured", "message": str(exc)},
            ) from exc
        if signature_b64 is None:
            raise HTTPException(
                status_code=503,
                detail={"reason": "hardware_signing_key_unavailable"},
            )
        candidate = stored.model_copy(deep=True)
        candidate.validation_result = verdict
        candidate.signed_at = signed_at
        candidate.signed_by = actor
        candidate.signed_hash = signed_hash
        candidate.signature_b64 = signature_b64
        candidate.signed_manifest = manifest
        candidate.updated_at = signed_at
        _persist_record(candidate)
        _STORE[configuration_id] = candidate

    return HardwareSignResponse(
        configuration_id=configuration_id,
        version=stored.version,
        signed_hash=signed_hash,
        signature_b64=signature_b64,
        manifest=manifest,
    )


__all__ = [
    "HardwareConfigurationV2",
    "HardwareConfigurationRecord",
    "HardwareConfigurationRecordCorruptError",
    "HardwareConfigurationIdentityError",
    "HardwareConfigurationArtifactVerificationError",
    "HardwareValidationResult",
    "HardwareBuildBinding",
    "HardwareMaterializationResult",
    "HardwareEvidenceRecord",
    "HardwarePreflightSafetyAcknowledgements",
    "HardwarePreflightFlashRequest",
    "HardwarePreflightFlashResponse",
    "HardwareProbePlan",
    "compute_topology_fingerprint",
    "project_probe_plan",
    "project_topology",
    "read_hardware_configuration",
    "verify_hardware_configuration_authority",
    "validate_configuration_record",
    "flash_hardware_preflight",
    "router",
]
