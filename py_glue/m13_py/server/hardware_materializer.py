"""Deterministic HardwareConfigurationV2 firmware materializer.

The materializer is intentionally independent from the HTTP/configuration
service and the firmware build launcher.  Its only inputs are a sealed
configuration snapshot, the catalog snapshot digest, and an output directory.
It validates the closed wire contract, canonicalizes unordered collections,
and emits the four files consumed by the firmware CMake hook.

No catalog lookup happens here: canonical IDs have already been selected by
the authoring service.  This boundary fails closed when an ID is missing or
malformed, when a physical value is non-finite, or when the stamped catalog
identity disagrees with the caller's sealed catalog snapshot.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from .hardware_catalog_v2 import ComponentCategory
from .vehicle_taxonomy_generated import CANONICAL_FAMILIES


_SCHEMA_VERSION = 2
_MANIFEST_SCHEMA_VERSION = 1
_MAX_COMPONENTS = 256
_MAX_ASSIGNMENTS = 512
_MAX_RAILS = 128
_MAX_KNOWN_LOADS = 512
_MAX_PIN_ALIASES = 64
_MAX_ACTUATOR_CHANNELS = 32
_MAX_VERSION = (1 << 32) - 1

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SNAKE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CANONICAL_ID_RE = re.compile(
    r"^(?:board|component|protocol|driver|endpoint|rail)/"
    r"[A-Za-z0-9][A-Za-z0-9._+:/-]{0,126}$"
)
_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:+-]{0,127}$")

_BOARD_PROFILES = frozenset({"mcu", "linux", "accelerated"})
_CONFIGURATION_PURPOSES = frozenset({"flight", "hardware_preflight"})
_LOAD_EVIDENCE_BASES = frozenset(
    {
        "engineering_limit",
        "manufacturer_maximum",
        "manufacturer_peak",
        "manufacturer_typical",
    }
)
_STABILIZATION_MODES = frozenset({"fin", "tvc", "rcs", "spin"})
_COMPONENT_ROLES = frozenset(item.value for item in ComponentCategory)
_VEHICLE_FAMILIES = frozenset(CANONICAL_FAMILIES)
_TRANSPORTS = frozenset(
    {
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
    }
)

_MANIFEST_NAME = "hardware_configuration.manifest.json"
_HEADER_NAME = "hardware_configuration.generated.hpp"
_SOURCE_NAME = "hardware_configuration.generated.cpp"
_CMAKE_NAME = "hardware_configuration.cmake"


class HardwareMaterializationError(ValueError):
    """The input cannot safely be materialized into flight firmware."""


@dataclass(frozen=True)
class MaterializedHardwareConfiguration:
    """Paths and identities of one completed materialization transaction."""

    configuration_id: str
    version: int
    configuration_hash: str
    catalog_snapshot_sha256: str
    topology_fingerprint: str
    manifest_hash: str
    manifest_path: Path
    header_path: Path
    source_path: Path
    cmake_path: Path

    @property
    def configuration_sha256(self) -> str:
        """Compatibility alias using the digest-oriented field name."""

        return self.configuration_hash

    @property
    def manifest_sha256(self) -> str:
        """Compatibility alias using the digest-oriented field name."""

        return self.manifest_hash

    @property
    def materialization_hash(self) -> str:
        """Digest suitable for binding the generated materialization record."""

        return self.manifest_hash


def _fail(path: str, message: str) -> NoReturn:
    raise HardwareMaterializationError(f"{path}: {message}")


def _check_json_tree(
    value: Any,
    path: str = "$",
    *,
    active_containers: set[int] | None = None,
    depth: int = 0,
) -> None:
    """Reject non-JSON, cyclic, non-finite, and free-form object-key input."""

    if depth > 32:
        _fail(path, "nesting exceeds the supported HardwareConfigurationV2 depth")
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            _fail(path, "non-finite numeric value is forbidden")
        return

    if active_containers is None:
        active_containers = set()
    container_id = id(value)
    if container_id in active_containers:
        _fail(path, "cyclic input is forbidden")

    if isinstance(value, Mapping):
        active_containers.add(container_id)
        try:
            for key, child in value.items():
                if not isinstance(key, str):
                    _fail(path, "object keys must be strings")
                if _SNAKE_KEY_RE.fullmatch(key) is None:
                    _fail(f"{path}.{key}", "object key must be lower snake_case")
                _check_json_tree(
                    child,
                    f"{path}.{key}",
                    active_containers=active_containers,
                    depth=depth + 1,
                )
        finally:
            active_containers.remove(container_id)
        return

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        active_containers.add(container_id)
        try:
            for index, child in enumerate(value):
                _check_json_tree(
                    child,
                    f"{path}[{index}]",
                    active_containers=active_containers,
                    depth=depth + 1,
                )
        finally:
            active_containers.remove(container_id)
        return

    _fail(path, f"unsupported value type {type(value).__name__!r}")


def _object(
    value: Any,
    path: str,
    *,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(path, "must be an object")
    keys = set(value.keys())
    missing = sorted(required - keys)
    if missing:
        _fail(path, f"missing required field(s): {', '.join(missing)}")
    unknown = sorted(keys - required - optional)
    if unknown:
        _fail(path, f"unknown field(s): {', '.join(unknown)}")
    return value


def _array(value: Any, path: str, *, maximum: int) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        _fail(path, "must be an array")
    if len(value) > maximum:
        _fail(path, f"contains {len(value)} entries; maximum is {maximum}")
    return value


def _string(value: Any, path: str, *, maximum: int = 128) -> str:
    if not isinstance(value, str):
        _fail(path, "must be a string")
    if not value:
        _fail(path, "must not be empty")
    if len(value) > maximum:
        _fail(path, f"exceeds maximum length {maximum}")
    return value


def _token(value: Any, path: str, *, maximum: int = 128) -> str:
    token = _string(value, path, maximum=maximum)
    if _TOKEN_RE.fullmatch(token) is None:
        _fail(path, "must be a closed identifier token, not free-form text")
    return token


def _closed_token(
    value: Any,
    path: str,
    *,
    allowed: frozenset[str],
) -> str:
    token = _token(value, path)
    if token not in allowed:
        _fail(path, f"must be one of {sorted(allowed)}")
    return token


def _binding(value: Any, path: str, *, maximum: int = 128) -> str:
    binding = _string(value, path, maximum=maximum)
    if any(ord(character) < 0x20 or ord(character) > 0x7E for character in binding):
        _fail(path, "must contain printable ASCII BSP binding characters")
    return binding


def _instance_id(value: Any, path: str) -> str:
    token = _string(value, path, maximum=96)
    if _INSTANCE_ID_RE.fullmatch(token) is None:
        _fail(path, "contains unsupported instance-ID characters")
    return token


def _canonical_id(value: Any, path: str, prefix: str) -> str:
    token = _string(value, path)
    if not token.startswith(f"{prefix}/") or _CANONICAL_ID_RE.fullmatch(token) is None:
        _fail(path, f"must be a canonical {prefix}/<id>")
    if "//" in token or "/../" in token or token.endswith("/.."):
        _fail(path, "contains a non-canonical path segment")
    return token


def _optional_token(value: Any, path: str) -> str | None:
    if value is None:
        return None
    return _token(value, path)


def _optional_canonical_id(value: Any, path: str, prefix: str) -> str | None:
    if value is None:
        return None
    return _canonical_id(value, path, prefix)


def _digest(value: Any, path: str, *, allow_prefix: bool = False) -> str:
    digest = _string(value, path, maximum=71)
    if allow_prefix and digest.startswith("sha256:"):
        digest = digest[7:]
    if _SHA256_RE.fullmatch(digest) is None:
        _fail(path, "must be a lowercase SHA-256 hex digest")
    return digest


def _integer(value: Any, path: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(path, "must be an integer")
    if value < minimum or value > maximum:
        _fail(path, f"must be in range {minimum}..{maximum}")
    return value


def _finite_number(
    value: Any,
    path: str,
    *,
    minimum: float,
    inclusive: bool,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(path, "must be a number")
    number = float(value)
    if not math.isfinite(number):
        _fail(path, "must be finite")
    if (inclusive and number < minimum) or (not inclusive and number <= minimum):
        comparator = ">=" if inclusive else ">"
        _fail(path, f"must be {comparator} {minimum}")
    return 0.0 if number == 0.0 else number


def _normalize_identity(value: Any) -> dict[str, Any]:
    obj = _object(
        value,
        "$.identity",
        required=frozenset({"vehicle_id", "vehicle_signed_hash"}),
        optional=frozenset(),
    )
    return {
        "vehicle_id": _token(obj["vehicle_id"], "$.identity.vehicle_id"),
        "vehicle_signed_hash": _digest(
            obj["vehicle_signed_hash"], "$.identity.vehicle_signed_hash"
        ),
    }


def _normalize_board(value: Any) -> dict[str, Any]:
    obj = _object(
        value,
        "$.board",
        required=frozenset({"component_id", "board_profile"}),
        optional=frozenset({"variant_id"}),
    )
    profile = _string(obj["board_profile"], "$.board.board_profile", maximum=16)
    if profile not in _BOARD_PROFILES:
        _fail("$.board.board_profile", f"must be one of {sorted(_BOARD_PROFILES)}")
    variant_id = obj.get("variant_id")
    return {
        "component_id": _canonical_id(obj["component_id"], "$.board.component_id", "board"),
        "board_profile": profile,
        "variant_id": (
            None
            if variant_id is None
            else _string(variant_id, "$.board.variant_id", maximum=64)
        ),
    }


def _normalize_components(value: Any) -> list[dict[str, Any]]:
    rows = _array(value, "$.components", maximum=_MAX_COMPONENTS)
    normalized: list[dict[str, Any]] = []
    seen_instances: set[str] = set()
    for index, value_row in enumerate(rows):
        path = f"$.components[{index}]"
        row = _object(
            value_row,
            path,
            required=frozenset({"instance_id", "catalog_id", "role"}),
            optional=frozenset({"redundancy_group"}),
        )
        instance_id = _instance_id(row["instance_id"], f"{path}.instance_id")
        if instance_id in seen_instances:
            _fail(f"{path}.instance_id", f"duplicate instance ID {instance_id!r}")
        seen_instances.add(instance_id)
        normalized.append(
            {
                "instance_id": instance_id,
                "catalog_id": _canonical_id(row["catalog_id"], f"{path}.catalog_id", "component"),
                "role": _closed_token(
                    row["role"],
                    f"{path}.role",
                    allowed=_COMPONENT_ROLES,
                ),
                "redundancy_group": _optional_token(
                    row.get("redundancy_group"), f"{path}.redundancy_group"
                ),
            }
        )
    return sorted(
        normalized,
        key=lambda row: (
            row["instance_id"],
            row["catalog_id"],
            row["role"],
            row["redundancy_group"] or "",
        ),
    )


def _normalize_assignment(
    value: Any,
    path: str,
    *,
    known_instances: set[str],
) -> dict[str, Any]:
    row = _object(
        value,
        path,
        required=frozenset(
            {
                "component_instance_id",
                "board_endpoint_id",
                "transport",
                "bus_instance",
                "driver_id",
            }
        ),
        optional=frozenset(
            {
                "address_or_node",
                "application_protocol_id",
                "power_rail_id",
                "connector_id",
                "pin_aliases",
                "actuator_channels",
            }
        ),
    )
    instance_id = _instance_id(row["component_instance_id"], f"{path}.component_instance_id")
    if instance_id not in known_instances:
        _fail(
            f"{path}.component_instance_id",
            f"references unknown component instance {instance_id!r}",
        )
    transport = _string(row["transport"], f"{path}.transport", maximum=16)
    if transport not in _TRANSPORTS:
        _fail(f"{path}.transport", f"must be one of {sorted(_TRANSPORTS)}")

    address = _optional_token(row.get("address_or_node"), f"{path}.address_or_node")
    if transport in {"i2c", "smbus"}:
        if address is None:
            _fail(f"{path}.address_or_node", "is required for i2c/smbus")
        try:
            numeric_address = int(address, 0)
        except ValueError:
            _fail(
                f"{path}.address_or_node",
                "must be an integer such as 0x68 for i2c/smbus",
            )
        if numeric_address < 0x08 or numeric_address > 0x77:
            _fail(f"{path}.address_or_node", "must be in usable 7-bit range 0x08..0x77")
        address = f"0x{numeric_address:02x}"
    if transport in {"can", "fdcan"} and address is not None:
        try:
            node_id = int(address, 0)
        except ValueError:
            _fail(f"{path}.address_or_node", "must be an integer for CAN/FDCAN")
        if node_id < 0 or node_id > 127:
            _fail(f"{path}.address_or_node", "CAN/FDCAN node must be in range 0..127")
        address = str(node_id)

    pin_values = _array(row.get("pin_aliases", []), f"{path}.pin_aliases", maximum=_MAX_PIN_ALIASES)
    pins = [
        _binding(pin, f"{path}.pin_aliases[{index}]", maximum=128)
        for index, pin in enumerate(pin_values)
    ]
    if len(set(pins)) != len(pins):
        _fail(f"{path}.pin_aliases", "must not contain duplicates")
    raw_channels = _array(
        row.get("actuator_channels", []),
        f"{path}.actuator_channels",
        maximum=_MAX_ACTUATOR_CHANNELS,
    )
    actuator_channels: list[dict[str, Any]] = []
    logical_indices: set[int] = set()
    physical_channels: set[int] = set()
    for index, raw_channel in enumerate(raw_channels):
        channel = _object(
            raw_channel,
            f"{path}.actuator_channels[{index}]",
            required=frozenset({"logical_index", "physical_channel"}),
            optional=frozenset({"actuator_id"}),
        )
        logical_index = channel.get("logical_index")
        physical_channel = channel.get("physical_channel")
        if (
            isinstance(logical_index, bool)
            or not isinstance(logical_index, int)
            or logical_index < 0
            or logical_index > 31
        ):
            _fail(f"{path}.actuator_channels[{index}].logical_index", "must be 0..31")
        if (
            isinstance(physical_channel, bool)
            or not isinstance(physical_channel, int)
            or physical_channel < 1
            or physical_channel > 64
        ):
            _fail(f"{path}.actuator_channels[{index}].physical_channel", "must be 1..64")
        if logical_index in logical_indices:
            _fail(f"{path}.actuator_channels", "logical_index values must be unique")
        if physical_channel in physical_channels:
            _fail(f"{path}.actuator_channels", "physical_channel values must be unique")
        logical_indices.add(logical_index)
        physical_channels.add(physical_channel)
        actuator_channels.append(
            {
                "logical_index": logical_index,
                "physical_channel": physical_channel,
                "actuator_id": _optional_token(
                    channel.get("actuator_id"),
                    f"{path}.actuator_channels[{index}].actuator_id",
                ),
            }
        )

    return {
        "component_instance_id": instance_id,
        "board_endpoint_id": _canonical_id(
            row["board_endpoint_id"], f"{path}.board_endpoint_id", "endpoint"
        ),
        "transport": transport,
        "bus_instance": _binding(
            row["bus_instance"], f"{path}.bus_instance", maximum=64
        ),
        "address_or_node": address,
        "application_protocol_id": _optional_canonical_id(
            row.get("application_protocol_id"),
            f"{path}.application_protocol_id",
            "protocol",
        ),
        "driver_id": _canonical_id(row["driver_id"], f"{path}.driver_id", "driver"),
        "power_rail_id": _optional_canonical_id(
            row.get("power_rail_id"), f"{path}.power_rail_id", "rail"
        ),
        "connector_id": _optional_token(row.get("connector_id"), f"{path}.connector_id"),
        "pin_aliases": sorted(pins),
        "actuator_channels": sorted(
            actuator_channels,
            key=lambda channel: channel["logical_index"],
        ),
    }


def _normalize_assignments(
    value: Any,
    *,
    known_instances: set[str],
    require_runtime_assignment: bool = True,
) -> list[dict[str, Any]]:
    rows = _array(value, "$.assignments", maximum=_MAX_ASSIGNMENTS)
    normalized = [
        _normalize_assignment(row, f"$.assignments[{index}]", known_instances=known_instances)
        for index, row in enumerate(rows)
    ]
    if require_runtime_assignment and not normalized:
        _fail("$.assignments", "must contain at least one runtime assignment")
    seen_endpoints: set[str] = set()
    seen_i2c_addresses: set[tuple[str, str]] = set()
    seen_can_nodes: set[tuple[str, str]] = set()
    for row in normalized:
        endpoint = row["board_endpoint_id"]
        if endpoint in seen_endpoints:
            _fail("$.assignments", f"board endpoint {endpoint!r} is assigned more than once")
        seen_endpoints.add(endpoint)
        address = row["address_or_node"]
        if row["transport"] in {"i2c", "smbus"} and address is not None:
            key = (row["bus_instance"].casefold(), address.casefold())
            if key in seen_i2c_addresses:
                _fail(
                    "$.assignments", f"duplicate I2C address {address!r} on {row['bus_instance']}"
                )
            seen_i2c_addresses.add(key)
        if row["transport"] in {"can", "fdcan"} and address is not None:
            key = (row["bus_instance"].casefold(), address.casefold())
            if key in seen_can_nodes:
                _fail("$.assignments", f"duplicate CAN node {address!r} on {row['bus_instance']}")
            seen_can_nodes.add(key)
    return sorted(
        normalized,
        key=lambda row: (
            row["component_instance_id"],
            row["board_endpoint_id"],
            row["driver_id"],
            row["application_protocol_id"] or "",
            row["transport"],
            row["bus_instance"],
            row["address_or_node"] or "",
        ),
    )


def _normalize_power(value: Any, *, components: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    obj = _object(
        value,
        "$.power",
        required=frozenset({"rails", "known_loads"}),
        optional=frozenset({"battery_instance_id"}),
    )
    known_instances = {str(row["instance_id"]): str(row["role"]) for row in components}
    battery_instance_id = obj.get("battery_instance_id")
    if battery_instance_id is not None:
        battery_instance_id = _instance_id(battery_instance_id, "$.power.battery_instance_id")
        if known_instances.get(battery_instance_id) != "battery":
            _fail(
                "$.power.battery_instance_id",
                "must reference a configured component with role 'battery'",
            )

    raw_rails = _array(obj["rails"], "$.power.rails", maximum=_MAX_RAILS)
    rails: list[dict[str, Any]] = []
    rail_ids: set[str] = set()
    for index, value_rail in enumerate(raw_rails):
        path = f"$.power.rails[{index}]"
        rail = _object(
            value_rail,
            path,
            required=frozenset({"rail_id", "nominal_voltage_v", "current_limit_a"}),
            optional=frozenset({"source_instance_id"}),
        )
        rail_id = _canonical_id(rail["rail_id"], f"{path}.rail_id", "rail")
        if rail_id in rail_ids:
            _fail(f"{path}.rail_id", f"duplicate rail ID {rail_id!r}")
        rail_ids.add(rail_id)
        source = rail.get("source_instance_id")
        if source is not None:
            source = _instance_id(source, f"{path}.source_instance_id")
            if source not in known_instances:
                _fail(f"{path}.source_instance_id", f"references unknown instance {source!r}")
        rails.append(
            {
                "rail_id": rail_id,
                "nominal_voltage_v": _finite_number(
                    rail["nominal_voltage_v"],
                    f"{path}.nominal_voltage_v",
                    minimum=0.0,
                    inclusive=False,
                ),
                "current_limit_a": _finite_number(
                    rail["current_limit_a"],
                    f"{path}.current_limit_a",
                    minimum=0.0,
                    inclusive=False,
                ),
                "source_instance_id": source,
            }
        )

    raw_loads = _array(obj["known_loads"], "$.power.known_loads", maximum=_MAX_KNOWN_LOADS)
    loads: list[dict[str, Any]] = []
    seen_loads: set[tuple[str, str]] = set()
    for index, value_load in enumerate(raw_loads):
        path = f"$.power.known_loads[{index}]"
        load = _object(
            value_load,
            path,
            required=frozenset(
                {
                    "component_instance_id",
                    "rail_id",
                    "current_max_a",
                    "evidence_basis",
                }
            ),
        )
        component_instance_id = _instance_id(
            load["component_instance_id"], f"{path}.component_instance_id"
        )
        if component_instance_id not in known_instances:
            _fail(
                f"{path}.component_instance_id",
                f"references unknown instance {component_instance_id!r}",
            )
        rail_id = _canonical_id(load["rail_id"], f"{path}.rail_id", "rail")
        if rail_id not in rail_ids:
            _fail(f"{path}.rail_id", f"references unknown rail {rail_id!r}")
        load_key = (rail_id, component_instance_id)
        if load_key in seen_loads:
            _fail(path, "duplicates a known-load binding")
        seen_loads.add(load_key)
        loads.append(
            {
                "component_instance_id": component_instance_id,
                "rail_id": rail_id,
                "current_max_a": _finite_number(
                    load["current_max_a"],
                    f"{path}.current_max_a",
                    minimum=0.0,
                    inclusive=True,
                ),
                "evidence_basis": _closed_token(
                    load["evidence_basis"],
                    f"{path}.evidence_basis",
                    allowed=_LOAD_EVIDENCE_BASES,
                ),
            }
        )

    return {
        "battery_instance_id": battery_instance_id,
        "rails": sorted(rails, key=lambda row: row["rail_id"]),
        "known_loads": sorted(
            loads,
            key=lambda row: (row["rail_id"], row["component_instance_id"]),
        ),
    }


def _normalize_applicability(value: Any, *, board_profile: str) -> dict[str, Any]:
    obj = _object(
        value,
        "$.applicability",
        required=frozenset({"vehicle_family", "stabilization_mode", "target_profile"}),
    )
    stabilization_mode = _string(
        obj["stabilization_mode"], "$.applicability.stabilization_mode", maximum=16
    )
    if stabilization_mode not in _STABILIZATION_MODES:
        _fail(
            "$.applicability.stabilization_mode",
            f"must be one of {sorted(_STABILIZATION_MODES)}",
        )
    target_profile = _string(obj["target_profile"], "$.applicability.target_profile", maximum=16)
    if target_profile not in _BOARD_PROFILES:
        _fail(
            "$.applicability.target_profile",
            f"must be one of {sorted(_BOARD_PROFILES)}",
        )
    if target_profile != board_profile:
        _fail("$.applicability.target_profile", "must equal board.board_profile")
    return {
        "vehicle_family": _closed_token(
            obj["vehicle_family"],
            "$.applicability.vehicle_family",
            allowed=_VEHICLE_FAMILIES,
        ),
        "stabilization_mode": stabilization_mode,
        "target_profile": target_profile,
    }


def _extract_configuration_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Accept the plan's flat snapshot or a minimal service-record envelope."""

    if "configuration" not in snapshot:
        return dict(snapshot)
    envelope = _object(
        snapshot,
        "$",
        required=frozenset({"configuration_id", "version", "configuration"}),
    )
    configuration = envelope["configuration"]
    if not isinstance(configuration, Mapping):
        _fail("$.configuration", "must be an object")
    merged = dict(configuration)
    if "configuration_id" in merged or "version" in merged:
        _fail("$.configuration", "must not duplicate envelope identity fields")
    merged["configuration_id"] = envelope["configuration_id"]
    merged["version"] = envelope["version"]
    return merged


def _normalize_configuration(
    snapshot: Mapping[str, Any],
    catalog_snapshot_sha256: str,
    *,
    require_runtime_assignments: bool = True,
) -> dict[str, Any]:
    flat = _extract_configuration_snapshot(snapshot)
    obj = _object(
        flat,
        "$",
        required=frozenset(
            {
                "schema_version",
                "configuration_id",
                "version",
                "identity",
                "board",
                "components",
                "assignments",
                "power",
                "applicability",
                "validation",
            }
        ),
        optional=frozenset({"configuration_purpose"}),
    )
    schema_version = _integer(
        obj["schema_version"], "$.schema_version", minimum=_SCHEMA_VERSION, maximum=_SCHEMA_VERSION
    )
    configuration_id = _instance_id(obj["configuration_id"], "$.configuration_id")
    version = _integer(obj["version"], "$.version", minimum=1, maximum=_MAX_VERSION)
    board = _normalize_board(obj["board"])
    components = _normalize_components(obj["components"])
    assignments = _normalize_assignments(
        obj["assignments"],
        known_instances={row["instance_id"] for row in components},
        require_runtime_assignment=require_runtime_assignments,
    )

    validation = _object(
        obj["validation"],
        "$.validation",
        required=frozenset({"catalog_snapshot_sha256", "topology_fingerprint"}),
    )
    stamped_catalog_hash = _digest(
        validation["catalog_snapshot_sha256"],
        "$.validation.catalog_snapshot_sha256",
        allow_prefix=True,
    )
    if stamped_catalog_hash != catalog_snapshot_sha256:
        _fail(
            "$.validation.catalog_snapshot_sha256",
            "does not match the sealed catalog hash supplied to the materializer",
        )

    return {
        "schema_version": schema_version,
        "configuration_id": configuration_id,
        "version": version,
        "configuration_purpose": _closed_token(
            obj.get("configuration_purpose", "flight"),
            "$.configuration_purpose",
            allowed=_CONFIGURATION_PURPOSES,
        ),
        "identity": _normalize_identity(obj["identity"]),
        "board": board,
        "components": components,
        "assignments": assignments,
        "power": _normalize_power(obj["power"], components=components),
        "applicability": _normalize_applicability(
            obj["applicability"], board_profile=board["board_profile"]
        ),
        "validation": {
            "catalog_snapshot_sha256": catalog_snapshot_sha256,
            "topology_fingerprint": _digest(
                validation["topology_fingerprint"],
                "$.validation.topology_fingerprint",
                allow_prefix=True,
            ),
        },
    }


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def canonicalize_hardware_configuration(
    snapshot: Mapping[str, Any],
    catalog_snapshot_sha256: str,
    *,
    require_runtime_assignments: bool = True,
) -> dict[str, Any]:
    """Return the one canonical flight-materialization representation.

    Authoring, build, and materialization identities must be computed from
    exactly the same bytes.  Keeping this as a public, side-effect-free helper
    prevents the durable service from growing a second approximation of the
    materializer's ordering and null-normalization rules.
    """

    if not isinstance(snapshot, Mapping):
        _fail("$", "snapshot must be a Mapping")
    _check_json_tree(snapshot)
    catalog_hash = _digest(
        catalog_snapshot_sha256,
        "catalog_snapshot_sha256",
        allow_prefix=True,
    )
    return _normalize_configuration(
        snapshot,
        catalog_hash,
        require_runtime_assignments=require_runtime_assignments,
    )


def compute_hardware_configuration_hash(
    snapshot: Mapping[str, Any],
    catalog_snapshot_sha256: str,
    *,
    require_runtime_assignments: bool = True,
) -> str:
    """Hash the canonical representation consumed by flight firmware."""

    configuration = canonicalize_hardware_configuration(
        snapshot,
        catalog_snapshot_sha256,
        require_runtime_assignments=require_runtime_assignments,
    )
    return _sha256_bytes(_canonical_json_bytes(configuration))


def _cpp_literal_lines(value: str) -> str:
    chunks = [value[index : index + 88] for index in range(0, len(value), 88)] or [""]
    encoded: list[str] = []
    for chunk in chunks:
        escaped = (
            chunk.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        encoded.append(f'    "{escaped}"')
    return "\n".join(encoded)


def _cpp_string(value: str) -> str:
    """Return one deterministic ASCII C++ string literal."""

    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _cpp_nullable_string(value: str | None) -> str:
    return "nullptr" if value is None else _cpp_string(value)


def _cpp_string_array(name: str, values: Sequence[str]) -> str:
    entries = list(values)
    if entries:
        body = "\n".join(f"    {_cpp_string(value)}," for value in entries)
    else:
        body = "    nullptr,"
    return f"JIHAD_HARDWARE_CONFIG_USED const char* const {name}[] = {{\n{body}\n}};"


def _cpp_assignment_table(assignments: Sequence[Mapping[str, Any]]) -> str:
    ordered = sorted(assignments, key=lambda row: row["board_endpoint_id"])
    declarations: list[str] = []
    entries: list[str] = []
    for index, row in enumerate(ordered):
        pin_name = f"jihad_hardware_configuration_assignment_{index}_pins"
        pins = list(row["pin_aliases"])
        channel_name = f"jihad_hardware_configuration_assignment_{index}_actuator_channels"
        actuator_channels = list(row.get("actuator_channels") or [])
        declarations.append(_cpp_string_array(pin_name, pins))
        if actuator_channels:
            channel_rows = [
                "    {"
                f"{int(channel['logical_index'])}U, "
                f"{int(channel['physical_channel'])}U, "
                f"{_cpp_nullable_string(channel.get('actuator_id'))}"
                "},"
                for channel in actuator_channels
            ]
            declarations.append(
                "JIHAD_HARDWARE_CONFIG_USED const "
                "jihad::firmware::HardwareConfigurationActuatorChannelBinding\n"
                f"    {channel_name}[] = {{\n"
                + "\n".join(channel_rows)
                + "\n};"
            )
        else:
            declarations.append(
                "JIHAD_HARDWARE_CONFIG_USED const "
                "jihad::firmware::HardwareConfigurationActuatorChannelBinding*\n"
                f"    {channel_name} = nullptr;"
            )
        entries.append(
            "    {\n"
            f"        {_cpp_string(row['component_instance_id'])},\n"
            f"        {_cpp_string(row['driver_id'])},\n"
            f"        {_cpp_string(row['board_endpoint_id'])},\n"
            f"        {_cpp_string(row['transport'])},\n"
            f"        {_cpp_string(row['bus_instance'])},\n"
            f"        {_cpp_nullable_string(row['address_or_node'])},\n"
            f"        {_cpp_nullable_string(row['application_protocol_id'])},\n"
            f"        {_cpp_nullable_string(row['power_rail_id'])},\n"
            f"        {_cpp_nullable_string(row['connector_id'])},\n"
            f"        {{{pin_name}, {len(pins)}U}},\n"
            f"        {{{channel_name}, {len(actuator_channels)}U}},\n"
            "    },"
        )
    if not entries:
        entries.append(
            "    {nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, "
            "nullptr, nullptr, nullptr, {nullptr, 0U}, {nullptr, 0U}},"
        )
    declarations.append(
        "JIHAD_HARDWARE_CONFIG_USED const "
        "jihad::firmware::HardwareConfigurationAssignmentView\n"
        "    jihad_hardware_configuration_assignments[] = {\n"
        + "\n".join(entries)
        + "\n};"
    )
    declarations.append(
        "JIHAD_HARDWARE_CONFIG_USED const std::size_t\n"
        "    jihad_hardware_configuration_assignment_count = "
        f"{len(ordered)}U;"
    )
    return "\n\n".join(declarations)


def _render_header() -> bytes:
    return (
        "// SPDX-License-Identifier: Apache-2.0\n"
        "// CATEGORY: flight_essential\n"
        "// Generated by hardware_materializer.py. DO NOT EDIT.\n"
        "#pragma once\n\n"
        "#include <cstddef>\n"
        "#include <cstdint>\n\n"
        '#include "hardware_configuration_runtime.hpp"\n\n'
        'extern "C" {\n'
        "extern const char jihad_hardware_configuration_manifest_json[];\n"
        "extern const std::size_t jihad_hardware_configuration_manifest_json_size;\n"
        "extern const char* const jihad_hardware_configuration_component_ids[];\n"
        "extern const std::size_t jihad_hardware_configuration_component_id_count;\n"
        "extern const char* const jihad_hardware_configuration_driver_ids[];\n"
        "extern const std::size_t jihad_hardware_configuration_driver_id_count;\n"
        "extern const char* const jihad_hardware_configuration_protocol_ids[];\n"
        "extern const std::size_t jihad_hardware_configuration_protocol_id_count;\n"
        "extern const char* const jihad_hardware_configuration_endpoint_ids[];\n"
        "extern const std::size_t jihad_hardware_configuration_endpoint_id_count;\n"
        "extern const jihad::firmware::HardwareConfigurationAssignmentView\n"
        "    jihad_hardware_configuration_assignments[];\n"
        "extern const std::size_t jihad_hardware_configuration_assignment_count;\n"
        "extern const jihad::firmware::HardwareConfigurationManifestView\n"
        "    jihad_hardware_configuration_manifest;\n"
        "}\n"
    ).encode("ascii")


def _render_source(manifest: Mapping[str, Any], manifest_payload: bytes) -> bytes:
    component_ids = list(manifest["component_ids"])
    driver_ids = list(manifest["driver_ids"])
    protocol_ids = list(manifest["protocol_ids"])
    endpoint_ids = list(manifest["endpoint_ids"])
    assignments = list(manifest["configuration"]["assignments"])
    literal = _cpp_literal_lines(manifest_payload.decode("ascii"))
    source = f"""// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// Generated by hardware_materializer.py. DO NOT EDIT.

#include "hardware_configuration.generated.hpp"

#if defined(__GNUC__) || defined(__clang__)
#define JIHAD_HARDWARE_CONFIG_USED __attribute__((used))
#else
#define JIHAD_HARDWARE_CONFIG_USED
#endif

extern "C" {{
JIHAD_HARDWARE_CONFIG_USED const char jihad_hardware_configuration_manifest_json[] =
{literal};

JIHAD_HARDWARE_CONFIG_USED const std::size_t
    jihad_hardware_configuration_manifest_json_size =
        sizeof(jihad_hardware_configuration_manifest_json) - 1U;

{_cpp_string_array("jihad_hardware_configuration_component_ids", component_ids)}
JIHAD_HARDWARE_CONFIG_USED const std::size_t
    jihad_hardware_configuration_component_id_count = {len(component_ids)}U;

{_cpp_string_array("jihad_hardware_configuration_driver_ids", driver_ids)}
JIHAD_HARDWARE_CONFIG_USED const std::size_t
    jihad_hardware_configuration_driver_id_count = {len(driver_ids)}U;

{_cpp_string_array("jihad_hardware_configuration_protocol_ids", protocol_ids)}
JIHAD_HARDWARE_CONFIG_USED const std::size_t
    jihad_hardware_configuration_protocol_id_count = {len(protocol_ids)}U;

{_cpp_string_array("jihad_hardware_configuration_endpoint_ids", endpoint_ids)}
JIHAD_HARDWARE_CONFIG_USED const std::size_t
    jihad_hardware_configuration_endpoint_id_count = {len(endpoint_ids)}U;

{_cpp_assignment_table(assignments)}

JIHAD_HARDWARE_CONFIG_USED const jihad::firmware::HardwareConfigurationManifestView
    jihad_hardware_configuration_manifest{{
        true,
        "{manifest["configuration_id"]}",
        {manifest["version"]}U,
        "{manifest["configuration_hash"]}",
        "{manifest["catalog_snapshot_sha256"]}",
        "{manifest["topology_fingerprint"]}",
        "{manifest["board_component_id"]}",
        "{manifest["board_profile"]}",
        jihad_hardware_configuration_manifest_json,
        jihad_hardware_configuration_manifest_json_size,
        {{jihad_hardware_configuration_component_ids,
          jihad_hardware_configuration_component_id_count}},
        {{jihad_hardware_configuration_driver_ids,
          jihad_hardware_configuration_driver_id_count}},
        {{jihad_hardware_configuration_protocol_ids,
          jihad_hardware_configuration_protocol_id_count}},
        {{jihad_hardware_configuration_endpoint_ids,
          jihad_hardware_configuration_endpoint_id_count}},
        {{jihad_hardware_configuration_assignments,
          jihad_hardware_configuration_assignment_count}},
        "{manifest["configuration_purpose"]}",
        {_cpp_nullable_string(manifest["board_variant_id"])},
    }};
}}  // extern "C"

#undef JIHAD_HARDWARE_CONFIG_USED
"""
    return source.encode("ascii")


def _render_cmake(manifest: Mapping[str, Any]) -> bytes:
    return f"""# Generated by hardware_materializer.py. DO NOT EDIT.
set(JIHAD_HARDWARE_CONFIG_SOURCE
    "${{CMAKE_CURRENT_LIST_DIR}}/{_SOURCE_NAME}"
    CACHE FILEPATH "Generated HardwareConfigurationV2 source" FORCE)
set(JIHAD_HARDWARE_CONFIG_MANIFEST
    "${{CMAKE_CURRENT_LIST_DIR}}/{_MANIFEST_NAME}"
    CACHE FILEPATH "Generated HardwareConfigurationV2 manifest" FORCE)
set(JIHAD_HARDWARE_CONFIGURATION_ID
    "{manifest["configuration_id"]}" CACHE STRING "Hardware configuration ID" FORCE)
set(JIHAD_HARDWARE_CONFIGURATION_VERSION
    "{manifest["version"]}" CACHE STRING "Hardware configuration version" FORCE)
set(JIHAD_HARDWARE_CONFIGURATION_SHA256
    "{manifest["configuration_hash"]}" CACHE STRING "Hardware configuration digest" FORCE)
set(JIHAD_HARDWARE_CATALOG_SHA256
    "{manifest["catalog_snapshot_sha256"]}" CACHE STRING "Hardware catalog digest" FORCE)
set(JIHAD_HARDWARE_TOPOLOGY_SHA256
    "{manifest["topology_fingerprint"]}" CACHE STRING "Hardware topology digest" FORCE)
set(JIHAD_HARDWARE_CONFIGURATION_PURPOSE
    "{manifest["configuration_purpose"]}" CACHE STRING "Hardware configuration purpose" FORCE)
set(JIHAD_HARDWARE_BOARD_VARIANT_ID
    "{manifest["board_variant_id"] or ""}" CACHE STRING "Authored board variant" FORCE)
""".encode("ascii")


def _atomic_write(path: Path, payload: bytes) -> None:
    descriptor = -1
    temporary_name = ""
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=str(path.parent),
        )
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
        temporary_name = ""
    except OSError as exc:
        raise HardwareMaterializationError(f"failed to write {path}: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary_name:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass


def materialize_hardware_configuration(
    snapshot: Mapping[str, Any],
    catalog_snapshot_sha256: str,
    output_dir: str | os.PathLike[str],
) -> MaterializedHardwareConfiguration:
    """Validate and deterministically materialize one sealed hardware snapshot.

    ``snapshot`` may use the flat plan contract (where ``configuration_id`` and
    ``version`` are top-level HardwareConfigurationV2 fields) or a minimal
    service envelope containing exactly ``configuration_id``, ``version``, and
    ``configuration``.  Every output byte is derived solely from these inputs.
    The sidecar manifest is written last and acts as the transaction's commit
    marker.
    """

    configuration = canonicalize_hardware_configuration(
        snapshot,
        catalog_snapshot_sha256,
    )
    catalog_hash = configuration["validation"]["catalog_snapshot_sha256"]
    configuration_payload = _canonical_json_bytes(configuration)
    configuration_hash = _sha256_bytes(configuration_payload)

    assignments = configuration["assignments"]
    manifest: dict[str, Any] = {
        "schema_version": _MANIFEST_SCHEMA_VERSION,
        "artifact_kind": "jihad.hardware_configuration",
        "configuration_schema_version": _SCHEMA_VERSION,
        "configuration_id": configuration["configuration_id"],
        "version": configuration["version"],
        "configuration_hash": configuration_hash,
        "catalog_snapshot_sha256": catalog_hash,
        "topology_fingerprint": configuration["validation"]["topology_fingerprint"],
        "board_component_id": configuration["board"]["component_id"],
        "board_profile": configuration["board"]["board_profile"],
        "board_variant_id": configuration["board"]["variant_id"],
        "configuration_purpose": configuration["configuration_purpose"],
        "component_ids": sorted({row["catalog_id"] for row in configuration["components"]}),
        "driver_ids": sorted({row["driver_id"] for row in assignments}),
        "protocol_ids": sorted(
            {
                row["application_protocol_id"]
                for row in assignments
                if row["application_protocol_id"] is not None
            }
        ),
        "endpoint_ids": sorted({row["board_endpoint_id"] for row in assignments}),
        "configuration": configuration,
    }
    manifest_payload = _canonical_json_bytes(manifest) + b"\n"
    manifest_hash = _sha256_bytes(manifest_payload)

    output_path = Path(output_dir)
    try:
        output_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HardwareMaterializationError(
            f"failed to create output directory {output_path}: {exc}"
        ) from exc
    if not output_path.is_dir():
        raise HardwareMaterializationError(f"output path is not a directory: {output_path}")

    manifest_path = output_path / _MANIFEST_NAME
    header_path = output_path / _HEADER_NAME
    source_path = output_path / _SOURCE_NAME
    cmake_path = output_path / _CMAKE_NAME

    rendered = (
        (header_path, _render_header()),
        (source_path, _render_source(manifest, manifest_payload)),
        (cmake_path, _render_cmake(manifest)),
        (manifest_path, manifest_payload),
    )
    # Invalidate an older commit marker before replacing any member.  A write
    # fault can therefore leave an incomplete set, but never a stale manifest
    # that falsely certifies a partially updated set.
    try:
        manifest_path.unlink(missing_ok=True)
    except OSError as exc:
        raise HardwareMaterializationError(
            f"failed to invalidate prior manifest {manifest_path}: {exc}"
        ) from exc
    for path, payload in rendered:
        _atomic_write(path, payload)

    return MaterializedHardwareConfiguration(
        configuration_id=configuration["configuration_id"],
        version=configuration["version"],
        configuration_hash=configuration_hash,
        catalog_snapshot_sha256=catalog_hash,
        topology_fingerprint=configuration["validation"]["topology_fingerprint"],
        manifest_hash=manifest_hash,
        manifest_path=manifest_path,
        header_path=header_path,
        source_path=source_path,
        cmake_path=cmake_path,
    )


__all__ = [
    "HardwareMaterializationError",
    "MaterializedHardwareConfiguration",
    "canonicalize_hardware_configuration",
    "compute_hardware_configuration_hash",
    "materialize_hardware_configuration",
]
