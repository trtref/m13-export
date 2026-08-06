"""Canonical Stage-6 hardware catalog projection.

``HardwareCatalogV2`` projects generated part facts and the BSP slot map into
one typed, deterministically hashed snapshot consumed by both HTTP callers
and the durable hardware-configuration service. Transitional alias tables
were removed at the Phase-11 cut-over; runtime accepts canonical ids only.

Canonical identifiers are namespaced and stable:

* ``board/<board-id>``
* ``component/<component-id>``
* ``protocol/<protocol-id>``
* ``driver/<bsp-driver-token>``
* ``endpoint/<board-id>/<slot>``

Catalog integrity failures are fail-loud. In particular, a BSP slot that
names a component absent from the generated component catalog is never
silently dropped, and runtime never guesses a replacement board.
"""

from __future__ import annotations

import hashlib
import json
import math
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field


_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_COMPONENTS_PATH = _REPO_ROOT / "data" / "components" / "index.generated.json"
_DEFAULT_BOARD_PROTOCOLS_PATH = (
    _REPO_ROOT / "data" / "components" / "board_protocols.generated.json"
)
_DEFAULT_PROTOCOLS_PATH = _REPO_ROOT / "data" / "hw_catalog" / "protocols.yaml"


StatValue = str | int | float


# Closed authoring taxonomy.  ``motor`` remains present because it is a real
# legacy component category; the other entries are the complete Stage-6
# domain surface required by the unification plan.
class RuntimeStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"


class BoardProfile(str, Enum):
    MCU = "mcu"
    LINUX = "linux"
    ACCELERATED = "accelerated"
    UNKNOWN = "unknown"


class PhysicalValidationLevel(str, Enum):
    CATALOG_ONLY = "catalog_only"
    CFD_VALIDATED = "cfd_validated"
    WIND_TUNNEL_VALIDATED = "wind_tunnel_validated"
    PCB_FABRICATED = "pcb_fabricated"
    HIL_BENCH_TESTED = "hil_bench_tested"
    SUB_SCALE_FLOWN = "sub_scale_flown"
    FULL_SCALE_FLOWN = "full_scale_flown"


class DalTarget(str, Enum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"


class DataReadyMode(str, Enum):
    DEDICATED = "dedicated"
    POLLED = "polled"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class ComponentCategory(str, Enum):
    FC = "fc"
    IMU = "imu"
    GPS = "gps"
    BARO = "baro"
    MAG = "mag"
    PITOT = "pitot"
    SEEKER = "seeker"
    BATTERY = "battery"
    BMS = "bms"
    POWER_MONITOR = "power-monitor"
    RADIO = "radio"
    STORAGE = "storage"
    FIN_ACTUATOR = "fin-actuator"
    TVC = "tvc"
    RCS = "rcs"
    PYRO = "pyro"
    PROPULSION_INTERFACE = "propulsion-interface"
    MOTOR = "motor"


class EndpointRole(str, Enum):
    FC = "fc"
    IMU = "imu"
    GPS = "gps"
    BARO = "baro"
    MAG = "mag"
    PITOT = "pitot"
    SEEKER = "seeker"
    BATTERY = "battery"
    BMS = "bms"
    POWER_MONITOR = "power-monitor"
    RADIO = "radio"
    STORAGE = "storage"
    FIN_ACTUATOR = "fin-actuator"
    TVC = "tvc"
    RCS = "rcs"
    PYRO = "pyro"
    PROPULSION_INTERFACE = "propulsion-interface"
    MOTOR = "motor"
    BOARD_BUS = "board-bus"


_CATEGORY_ORDER: tuple[str, ...] = (
    "fc",
    "imu",
    "gps",
    "baro",
    "mag",
    "pitot",
    "seeker",
    "battery",
    "bms",
    "power-monitor",
    "radio",
    "storage",
    "fin-actuator",
    "tvc",
    "rcs",
    "pyro",
    "propulsion-interface",
    "motor",
)
_CATEGORY_SET = frozenset(item.value for item in ComponentCategory)
_ENDPOINT_ROLE_SET = frozenset(item.value for item in EndpointRole)


class CatalogV2Error(RuntimeError):
    """Base class for canonical-catalog failures."""


class CatalogSourceUnavailableError(CatalogV2Error):
    """A required source file is absent."""


class CatalogIntegrityError(CatalogV2Error):
    """A source exists but violates the canonical catalog contract."""


class _FactModel(BaseModel):
    """Read-only catalog fact; unknown fields are rejected at the boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class CatalogSourceVersions(_FactModel):
    components: int = Field(..., ge=1)
    board_protocols: int = Field(..., ge=1)
    protocol_schema_versions: list[str]


class CatalogCategoryV2(_FactModel):
    id: ComponentCategory
    runtime_status: RuntimeStatus
    unavailable_reason: str | None = None
    item_ids: list[str]


class HardwareComponentV2(_FactModel):
    id: str = Field(..., pattern=r"^component/.+")
    category: ComponentCategory
    name: str = Field(..., min_length=1)
    manufacturer: str | None = None
    mass_g: float = Field(..., ge=0.0)
    dimensions_mm: list[float] | None = Field(default=None, min_length=3, max_length=3)
    stats: dict[str, StatValue]
    source_path: str | None = None
    physical_validation_level: PhysicalValidationLevel = PhysicalValidationLevel.CATALOG_ONLY
    runtime_status: RuntimeStatus
    unavailable_reason: str | None = None


class HardwareVariantSensorV2(_FactModel):
    position: str
    part: str
    driver_token: str
    fallback_driver_token: str | None = None
    cs_pin: str | None = None
    gyro_cs_pin: str | None = None
    accel_cs_pin: str | None = None
    drdy_pin: str | None = None
    gyro_drdy_pin: str | None = None
    accel_drdy_pin: str | None = None
    rotation: int | None = None


class HardwareVariantInternalDeviceV2(_FactModel):
    role: Literal["baro", "mag"]
    part: str
    driver_token: str
    bus: str
    address: int = Field(..., ge=0, le=0x7F)


class HardwareBoardVariantV2(_FactModel):
    id: str
    fmu_module_id: int = Field(..., ge=0, le=255)
    runtime_status: Literal["available", "available_with_identity_fallback", "unsupported_driver"]
    extended_id_required: bool = False
    sensors: list[HardwareVariantSensorV2]
    internal_devices: list[HardwareVariantInternalDeviceV2]


class HardwareRevisionDetectionV2(_FactModel):
    method: Literal["split_adc_resistor_ladder"]
    adc: str
    drive_pin: str
    version_channel: int = Field(..., ge=0)
    version_pin: str
    revision_channel: int = Field(..., ge=0)
    revision_pin: str
    samples_per_level: int = Field(..., gt=0)
    adc_reference_bits: int = Field(..., ge=8, le=24)
    present_high_threshold_permille: int = Field(..., ge=1, le=1000)
    extended_id_ordinal: int = Field(..., ge=0)
    extended_id_device: str
    extended_id_bus: str
    extended_id_address: int = Field(..., ge=0, le=0x7F)
    extended_id_partition: str
    source_path: str
    upstream_commit: str = Field(..., pattern=r"^[0-9a-f]{40}$")


class HardwareProbeCapabilityV2(_FactModel):
    probe_key: str = Field(..., min_length=1)
    source_kind: Literal["board_core", "endpoint"]
    endpoint_slot: str | None = Field(default=None, min_length=1)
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


class HardwareProbeProviderV2(_FactModel):
    id: str = Field(..., min_length=1)
    contract_version: int = Field(..., ge=1)
    transport: Literal["swd_mailbox"]
    max_probe_entries: int = Field(..., ge=1, le=128)
    max_report_bytes: int = Field(..., ge=256)
    command_policy: Literal["observation_only"]
    capabilities: list[HardwareProbeCapabilityV2] = Field(default_factory=list)


class HardwareBoardV2(_FactModel):
    id: str = Field(..., pattern=r"^board/.+")
    display_name: str = Field(..., min_length=1)
    profile: BoardProfile
    dal_target: DalTarget | None = None
    physical_validation_level: PhysicalValidationLevel = PhysicalValidationLevel.CATALOG_ONLY
    physical_validation_evidence: str | None = None
    runtime_status: RuntimeStatus
    unavailable_reason: str | None = None
    endpoint_ids: list[str]
    driver_ids: list[str]
    source_board_yaml: str | None = None
    source_bsp: str | None = None
    source_pin_map: str | None = None
    revision_detection: HardwareRevisionDetectionV2 | None = None
    variants: list[HardwareBoardVariantV2] = Field(default_factory=list)
    hardware_probe_provider: HardwareProbeProviderV2 | None = None


class HardwareProtocolV2(_FactModel):
    id: str = Field(..., pattern=r"^protocol/.+")
    display_name: str = Field(..., min_length=1)
    kind: str = Field(..., min_length=1)
    transports: list[str]
    dal_target: DalTarget
    applicable_profiles: list[BoardProfile]
    driver_ids: list[str]
    implementation_path: str | None = None
    source_path: str
    runtime_status: RuntimeStatus
    unavailable_reason: str | None = None


class HardwareDriverV2(_FactModel):
    id: str = Field(..., pattern=r"^driver/.+")
    token: str = Field(..., min_length=1)
    applicable_profiles: list[BoardProfile]
    endpoint_ids: list[str]
    component_ids: list[str]
    protocol_ids: list[str]
    implementation_paths: list[str]
    electrical_level_v: float | None = Field(default=None, gt=0.0)
    electrical_standard: str | None = Field(default=None, min_length=1)
    bandwidth_hz: float | None = Field(default=None, gt=0.0)
    runtime_status: RuntimeStatus
    unavailable_reason: str | None = None


class HardwareEndpointV2(_FactModel):
    id: str = Field(..., pattern=r"^endpoint/.+")
    board_id: str = Field(..., pattern=r"^board/.+")
    slot: str = Field(..., min_length=1)
    role: EndpointRole
    transport: str = Field(..., min_length=1)
    bus_instance: str = Field(..., min_length=1)
    address_or_node: str | None = Field(default=None, min_length=1)
    pin_aliases: list[str]
    driver_id: str = Field(..., pattern=r"^driver/.+")
    compatible_driver_ids: list[str]
    binding_domain: Literal["onboard", "variant", "installation", "unspecified"]
    required_peer_endpoint_ids: list[str]
    compatible_item_ids: list[str]
    compatible_protocol_ids: list[str]
    electrical_level_v: float | None = Field(default=None, gt=0.0)
    electrical_standard: str | None = Field(default=None, min_length=1)
    bandwidth_hz: float | None = Field(default=None, gt=0.0)
    capacity: int | None = Field(default=None, ge=1)
    data_ready_mode: DataReadyMode
    data_ready_pin_aliases: list[str]
    power_supply_voltage_v: float | None = Field(default=None, gt=0.0)
    power_current_limit_a: float | None = Field(default=None, gt=0.0)
    power_limit_kind: Literal[
        "connector_protection",
        "reference_design_regulator_capacity",
    ] | None = None
    power_limit_source: str | None = Field(default=None, min_length=1)
    runtime_status: RuntimeStatus
    unavailable_reason: str | None = None
    source: str = Field(..., min_length=1)
    source_line: int = Field(..., ge=1)


class HardwareCatalogV2(_FactModel):
    schema_version: Literal[2]
    snapshot_sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    source_versions: CatalogSourceVersions
    categories: list[CatalogCategoryV2]
    boards: list[HardwareBoardV2]
    components: list[HardwareComponentV2]
    protocols: list[HardwareProtocolV2]
    drivers: list[HardwareDriverV2]
    endpoints: list[HardwareEndpointV2]


_ASSIGNMENT_TRANSPORTS = frozenset(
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
_BANDWIDTH_REQUIRED_ENDPOINT_ROLES = frozenset(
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
_DATA_READY_REQUIRED_ENDPOINT_ROLES = frozenset({"imu", "baro", "mag", "pitot"})
_PASSIVE_COMPONENT_CATEGORIES = frozenset({"battery"})
_BindingCandidate = tuple[
    HardwareEndpointV2,
    HardwareComponentV2,
    str | None,
    str | None,
    float,
    float,
    str,
    HardwareDriverV2,
]


def _positive_stat(component: HardwareComponentV2, key: str) -> float | None:
    value = component.stats.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) <= 0.0
    ):
        return None
    return float(value)


def _catalog_design_current(
    component: HardwareComponentV2,
) -> tuple[float, str] | None:
    """Return a sourced catalog current without relabelling typical as max.

    Catalog feasibility is allowed to author a draft from a manufacturer
    typical value, but the returned evidence basis travels with the load and
    validation keeps that draft non-signable until a peak/maximum or an
    explicitly authored engineering limit exists.
    """

    maximum = _positive_stat(component, "current_max_a")
    if maximum is not None:
        return maximum, "manufacturer_maximum"
    peak = _positive_stat(component, "current_peak_a")
    if peak is not None:
        return peak, "manufacturer_peak"
    typical = _positive_stat(component, "current_typ_a")
    if typical is not None:
        return typical, "manufacturer_typical"
    return None


def _interface_electrical_level(component: HardwareComponentV2) -> float | None:
    """Return the interface-side voltage without conflating it with load power.

    Most low-power sensors use the same rail for the component and its digital
    interface, so ``voltage_v`` remains the compatibility fallback.  Powered
    actuators such as AC160 explicitly provide ``interface_voltage_v`` because
    their 28 V load supply is not the board-side UART/transceiver level.
    """

    return _positive_stat(component, "interface_voltage_v") or _positive_stat(
        component, "voltage_v"
    )


def _interface_electrical_standard(
    component: HardwareComponentV2,
) -> str | None:
    """Return a non-voltage physical-layer contract such as ISO-11898-2."""

    value = component.stats.get("interface_standard")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _binding_candidates_for_roles(
    *,
    roles: frozenset[str],
    profile: BoardProfile,
    endpoints: list[HardwareEndpointV2],
    drivers_by_id: dict[str, HardwareDriverV2],
    components_by_id: dict[str, HardwareComponentV2],
) -> tuple[list[_BindingCandidate], list[str]]:
    """Return fully authored runtime tuples and exact missing-fact reasons.

    A driver-backed endpoint alone is insufficient.  Canonical validation also
    requires a physical component, an encodable transport/address, a nominal
    rail voltage, and a positive sourced load basis.  A typical-only value may
    author a draft but remains non-signable until a maximum/peak or approved
    engineering limit exists; inventing a value merely to make a board
    selectable would turn a host smoke test into false power authority.
    """

    candidates: list[_BindingCandidate] = []
    defects: set[str] = set()
    for endpoint in sorted(endpoints, key=lambda item: item.id):
        if endpoint.role.value not in roles:
            continue
        if endpoint.runtime_status != RuntimeStatus.AVAILABLE:
            defects.add(
                f"{endpoint.id} is {endpoint.runtime_status.value}: "
                f"{endpoint.unavailable_reason or 'no runtime authority'}"
            )
            continue
        endpoint_defects: set[str] = set()
        board_identity_bound_slot = endpoint.binding_domain in {
            "onboard",
            "variant",
        }
        compatible_driver_ids = (
            [endpoint.driver_id]
            if board_identity_bound_slot
            else (endpoint.compatible_driver_ids or [endpoint.driver_id])
        )
        compatible_drivers: list[HardwareDriverV2] = []
        for driver_id in compatible_driver_ids:
            driver = drivers_by_id.get(driver_id)
            if driver is None or driver.runtime_status != RuntimeStatus.AVAILABLE:
                endpoint_defects.add(f"{endpoint.id} has no available catalog driver {driver_id}")
                continue
            if endpoint.id not in driver.endpoint_ids:
                endpoint_defects.add(f"{driver.id} is not registered for {endpoint.id}")
                continue
            if profile not in driver.applicable_profiles:
                endpoint_defects.add(f"{driver.id} does not support profile {profile.value}")
                continue
            compatible_drivers.append(driver)
        if not compatible_drivers:
            defects.update(endpoint_defects)
            continue
        transport = endpoint.transport.casefold()
        if transport not in _ASSIGNMENT_TRANSPORTS:
            defects.add(
                f"{endpoint.id} transport {endpoint.transport!r} is not encodable "
                "by HardwareConfigurationV2"
            )
            continue
        if not endpoint.compatible_item_ids:
            defects.add(f"{endpoint.id} has no compatible catalog component")
            continue
        endpoint_candidate_count = len(candidates)
        for driver in compatible_drivers:
            for component_id in endpoint.compatible_item_ids:
                component = components_by_id.get(component_id)
                if component is None:
                    endpoint_defects.add(f"{endpoint.id} references missing {component_id}")
                    continue
                if component.id not in driver.component_ids:
                    # Alternative drivers normally implement disjoint parts;
                    # this is not a defect when another declared pair matches.
                    continue
                if component.runtime_status != RuntimeStatus.AVAILABLE:
                    endpoint_defects.add(f"{component.id} is not runtime available")
                    continue
                if component.category.value not in roles:
                    endpoint_defects.add(
                        f"{endpoint.id} role {endpoint.role.value!r} conflicts with "
                        f"{component.id} category {component.category.value!r}"
                    )
                    continue
                address: str | None = endpoint.address_or_node
                if transport in {"i2c", "smbus"}:
                    raw_address = address or component.stats.get("default_address")
                    if not isinstance(raw_address, str):
                        endpoint_defects.add(f"{component.id} lacks stats.default_address")
                        continue
                    try:
                        parsed_address = int(raw_address, 0)
                    except ValueError:
                        endpoint_defects.add(
                            f"{component.id} has invalid default_address {raw_address!r}"
                        )
                        continue
                    if parsed_address < 0x08 or parsed_address > 0x77:
                        endpoint_defects.add(
                            f"{component.id} default_address is outside 0x08..0x77"
                        )
                        continue
                    address = f"0x{parsed_address:02x}"
                elif transport in {"can", "fdcan"} and address is None:
                    raw_node = component.stats.get("expected_source_node_id")
                    if isinstance(raw_node, int) and not isinstance(raw_node, bool):
                        address = str(raw_node)
                common_protocol_ids = sorted(
                    set(endpoint.compatible_protocol_ids) & set(driver.protocol_ids)
                )
                if endpoint.compatible_protocol_ids and not common_protocol_ids:
                    endpoint_defects.add(
                        f"{driver.id} has no application protocol compatible with {endpoint.id}"
                    )
                    continue
                application_protocol_id = common_protocol_ids[0] if common_protocol_ids else None
                voltage_v = _positive_stat(component, "voltage_v")
                design_current = _catalog_design_current(component)
                if voltage_v is None:
                    endpoint_defects.add(f"{component.id} lacks positive stats.voltage_v")
                    continue
                if design_current is None:
                    endpoint_defects.add(
                        f"{component.id} lacks a positive sourced current value "
                        "(current_max_a, current_peak_a, or current_typ_a)"
                    )
                    continue
                current_a, current_basis = design_current
                if endpoint.power_current_limit_a is not None:
                    if endpoint.power_supply_voltage_v is None:
                        endpoint_defects.add(
                            f"{endpoint.id} has a current limit without a supply voltage"
                        )
                        continue
                    if not math.isclose(
                        endpoint.power_supply_voltage_v,
                        voltage_v,
                        rel_tol=1e-6,
                        abs_tol=1e-9,
                    ):
                        endpoint_defects.add(
                            f"{endpoint.id} supply voltage conflicts with {component.id}"
                        )
                        continue
                    if endpoint.power_current_limit_a < current_a:
                        endpoint_defects.add(
                            f"{endpoint.id} endpoint current limit is below the sourced "
                            f"load for {component.id}"
                        )
                        continue
                    current_a = endpoint.power_current_limit_a
                    current_basis = "engineering_limit"
                candidates.append(
                    (
                        endpoint,
                        component,
                        address,
                        application_protocol_id,
                        voltage_v,
                        current_a,
                        current_basis,
                        driver,
                    )
                )
        if len(candidates) == endpoint_candidate_count:
            if not endpoint_defects:
                endpoint_defects.add(
                    f"{endpoint.id} has no declared driver/component implementation pair"
                )
            defects.update(endpoint_defects)
    return candidates, sorted(defects)


def _derive_catalog_configuration_candidate(
    *,
    board_id: str,
    profile: BoardProfile,
    dal_target: DalTarget | None,
    components: list[HardwareComponentV2],
    endpoints: list[HardwareEndpointV2],
    drivers: list[HardwareDriverV2],
) -> tuple[dict[str, Any] | None, list[str]]:
    """Derive the least-demanding honest host configuration for one board.

    ``spin`` is intentionally used because it is the only canonical
    stabilization mode that does not assert an actuator architecture.  The
    common flight requirements remain unchanged: declared DAL, redundant IMU
    at DAL A/B, GPS, radio, battery, and BMS/power monitoring.  Returning no
    candidate means the board must not be exposed as runtime available.
    """

    board_endpoints = [item for item in endpoints if item.board_id == board_id]
    drivers_by_id = {item.id: item for item in drivers}
    components_by_id = {item.id: item for item in components}
    reasons: list[str] = []
    if dal_target is None:
        reasons.append("board-dal-undeclared: BSP board.yaml has no canonical dal_target")

    battery = next(
        (
            item
            for item in sorted(components, key=lambda component: component.id)
            if item.category == ComponentCategory.BATTERY
            and item.runtime_status == RuntimeStatus.AVAILABLE
            and _positive_stat(item, "voltage_v") is not None
        ),
        None,
    )
    if battery is None:
        reasons.append("required-role-missing: no available battery with catalog voltage")

    fixed_endpoints = sorted(
        (
            endpoint
            for endpoint in board_endpoints
            if endpoint.binding_domain in {"onboard", "variant"}
        ),
        key=lambda endpoint: endpoint.id,
    )
    fixed_endpoint_ids = {endpoint.id for endpoint in fixed_endpoints}
    options: list[list[_BindingCandidate]] = []
    for endpoint in fixed_endpoints:
        endpoint_candidates, defects = _binding_candidates_for_roles(
            roles=frozenset({endpoint.role.value}),
            profile=profile,
            endpoints=[endpoint],
            drivers_by_id=drivers_by_id,
            components_by_id=components_by_id,
        )
        endpoint_candidates = [
            candidate
            for candidate in endpoint_candidates
            if candidate[0].id == endpoint.id and candidate[7].id == endpoint.driver_id
        ]
        options.append(endpoint_candidates)
        if not endpoint_candidates:
            detail = "; ".join(defects) if defects else "no fixed tuple exists"
            reasons.append(
                f"onboard-device-missing: fixed endpoint {endpoint.id} has no "
                f"complete default driver/component/power tuple ({detail})"
            )

    is_pixhawk_v6x_candidate = board_id == "board/pixhawk-6x"
    imu_count = (
        3 if is_pixhawk_v6x_candidate else (2 if dal_target in {DalTarget.A, DalTarget.B} else 1)
    )
    role_requirements = [
        ("imu", frozenset({"imu"}), imu_count),
        ("gps", frozenset({"gps"}), 1),
        ("radio", frozenset({"radio"}), 1),
        ("power-health", frozenset({"bms", "power-monitor"}), 1),
    ]
    for demand_name, roles, minimum in role_requirements:
        fixed_count = sum(1 for endpoint in fixed_endpoints if endpoint.role.value in roles)
        remaining = max(minimum - fixed_count, 0)
        candidates, defects = _binding_candidates_for_roles(
            roles=roles,
            profile=profile,
            endpoints=[
                endpoint for endpoint in board_endpoints if endpoint.id not in fixed_endpoint_ids
            ],
            drivers_by_id=drivers_by_id,
            components_by_id=components_by_id,
        )
        distinct_endpoint_count = len({item[0].id for item in candidates})
        options.extend([candidates] * remaining)
        if distinct_endpoint_count < remaining:
            detail = "; ".join(defects) if defects else "no BSP endpoint exists"
            reasons.append(
                f"required-role-missing: {demand_name} requires {remaining} additional "
                f"endpoint/driver/component/power tuple(s), found "
                f"{distinct_endpoint_count} ({detail})"
            )

    selected: list[_BindingCandidate] | None = None
    if not reasons:
        chosen: list[_BindingCandidate] = []
        used_endpoints: set[str] = set()
        used_bus_addresses: set[tuple[str, str]] = set()

        def choose(index: int) -> bool:
            if index == len(options):
                return True
            for candidate in options[index]:
                (
                    endpoint,
                    _component,
                    address,
                    _protocol,
                    _voltage,
                    _current,
                    _basis,
                    _driver,
                ) = candidate
                if endpoint.id in used_endpoints:
                    continue
                address_key = (
                    (endpoint.bus_instance.casefold(), address) if address is not None else None
                )
                if address_key is not None and address_key in used_bus_addresses:
                    continue
                chosen.append(candidate)
                used_endpoints.add(endpoint.id)
                if address_key is not None:
                    used_bus_addresses.add(address_key)
                if choose(index + 1):
                    return True
                chosen.pop()
                used_endpoints.remove(endpoint.id)
                if address_key is not None:
                    used_bus_addresses.remove(address_key)
            return False

        if choose(0):
            selected = list(chosen)
        else:
            reasons.append(
                "assignment-collision: no collision-free endpoint/address selection "
                "satisfies all required roles"
            )

    if reasons or selected is None or battery is None:
        return None, reasons

    component_rows: list[dict[str, Any]] = [
        {
            "instance_id": "battery-main",
            "catalog_id": battery.id,
            "role": "battery",
            "redundancy_group": None,
        }
    ]
    assignments: list[dict[str, Any]] = []
    rails: list[dict[str, Any]] = []
    known_loads: list[dict[str, Any]] = []
    role_counts: dict[str, int] = {}
    for (
        endpoint,
        component,
        address,
        application_protocol_id,
        voltage_v,
        current_max_a,
        current_basis,
        driver,
    ) in selected:
        role = component.category.value
        role_counts[role] = role_counts.get(role, 0) + 1
        ordinal = role_counts[role]
        instance_id = f"{role}-{ordinal}"
        rail_id = f"rail/{role}-{ordinal}"
        component_rows.append(
            {
                "instance_id": instance_id,
                "catalog_id": component.id,
                "role": role,
                "redundancy_group": (f"navigation-{ordinal}" if role == "imu" else None),
            }
        )
        assignments.append(
            {
                "component_instance_id": instance_id,
                "board_endpoint_id": endpoint.id,
                "transport": endpoint.transport.casefold(),
                "bus_instance": endpoint.bus_instance,
                "address_or_node": address,
                "application_protocol_id": application_protocol_id,
                "driver_id": driver.id,
                "power_rail_id": rail_id,
                "connector_id": None,
                "pin_aliases": list(endpoint.pin_aliases),
            }
        )
        rails.append(
            {
                "rail_id": rail_id,
                "nominal_voltage_v": voltage_v,
                "current_limit_a": current_max_a,
                "source_instance_id": "battery-main",
            }
        )
        known_loads.append(
            {
                "component_instance_id": instance_id,
                "rail_id": rail_id,
                "current_max_a": current_max_a,
                "evidence_basis": current_basis,
            }
        )

    return (
        {
            "schema_version": 2,
            "identity": {
                "vehicle_id": "catalog-feasibility-vehicle",
                "vehicle_signed_hash": "1" * 64,
                "mission_id": None,
                "mission_signed_hash": None,
                "gnc_config_id": None,
                "gnc_signed_hash": None,
            },
            "board": {
                "component_id": board_id,
                "board_profile": profile.value,
                # The current Pixhawk candidate is derived from default.bsp,
                # whose source-backed tuple is explicitly V6X_8.  Other
                # families have no variant table and remain null.
                "variant_id": "V6X_8" if board_id == "board/pixhawk-6x" else None,
            },
            "components": component_rows,
            "assignments": assignments,
            "power": {
                "battery_instance_id": "battery-main",
                "rails": rails,
                "known_loads": known_loads,
            },
            "applicability": {
                "vehicle_family": "single_stage_tactical",
                "stabilization_mode": "spin",
                "target_profile": profile.value,
            },
            "validation": None,
        },
        [],
    )


class _CatalogPaths:
    """Mutable test seam; production keeps the defaults for process life."""

    repo_root = _REPO_ROOT
    components = _DEFAULT_COMPONENTS_PATH
    board_protocols = _DEFAULT_BOARD_PROTOCOLS_PATH
    protocols = _DEFAULT_PROTOCOLS_PATH


def _set_catalog_paths_for_tests(
    *,
    repo_root: Path,
    components: Path,
    board_protocols: Path,
    protocols: Path,
) -> None:
    """Override all source paths atomically for isolated tests."""

    _CatalogPaths.repo_root = repo_root
    _CatalogPaths.components = components
    _CatalogPaths.board_protocols = board_protocols
    _CatalogPaths.protocols = protocols
    load_hardware_catalog_v2.cache_clear()


def _reset_catalog_paths_for_tests() -> None:
    _CatalogPaths.repo_root = _REPO_ROOT
    _CatalogPaths.components = _DEFAULT_COMPONENTS_PATH
    _CatalogPaths.board_protocols = _DEFAULT_BOARD_PROTOCOLS_PATH
    _CatalogPaths.protocols = _DEFAULT_PROTOCOLS_PATH
    load_hardware_catalog_v2.cache_clear()


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise CatalogSourceUnavailableError(f"{label} source is missing at {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogIntegrityError(f"{label} source is invalid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise CatalogIntegrityError(f"{label} source must be a JSON object")
    return raw


def _read_yaml_list(path: Path, label: str) -> list[dict[str, Any]]:
    if not path.is_file():
        raise CatalogSourceUnavailableError(f"{label} source is missing at {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CatalogIntegrityError(f"{label} source is invalid YAML: {exc}") from exc
    if not isinstance(raw, list):
        raise CatalogIntegrityError(f"{label} source must be a YAML list")
    rows: list[dict[str, Any]] = []
    for index, row in enumerate(raw):
        if not isinstance(row, dict):
            raise CatalogIntegrityError(f"{label} row {index} must be a mapping")
        rows.append(row)
    return rows


def _required_text(mapping: dict[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CatalogIntegrityError(f"{context}.{key} must be a non-empty string")
    return value.strip()


def _canonical_transport(value: str) -> str:
    """Return the ASCII protocol token used by every catalog consumer.

    Generated BSP facts retain the spelling used in board documentation
    (for example ``UART``), while protocol authority uses wire tokens such as
    ``uart``.  Transport identity is case-insensitive, so the public catalog
    must project one deterministic spelling instead of forcing each consumer
    to guess whether those two values denote the same electrical path.
    """

    return value.strip().casefold()


def _required_mapping(mapping: dict[str, Any], key: str, context: str) -> dict[str, Any]:
    value = mapping.get(key)
    if not isinstance(value, dict):
        raise CatalogIntegrityError(f"{context}.{key} must be an object")
    return value


def _optional_positive_float(mapping: dict[str, Any], key: str, context: str) -> float | None:
    value = mapping.get(key)
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) <= 0.0
    ):
        raise CatalogIntegrityError(f"{context}.{key} must be a finite positive number or null")
    return float(value)


def _optional_positive_int(mapping: dict[str, Any], key: str, context: str) -> int | None:
    value = mapping.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CatalogIntegrityError(f"{context}.{key} must be a positive integer or null")
    return value


def _required_unique_strings(mapping: dict[str, Any], key: str, context: str) -> list[str]:
    value = mapping.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise CatalogIntegrityError(f"{context}.{key} must be a string list")
    if len(set(value)) != len(value):
        raise CatalogIntegrityError(f"{context}.{key} must contain unique values")
    return list(value)


def _canonical_id(namespace: str, raw_id: str) -> str:
    value = raw_id.strip()
    if not value or any(char.isspace() for char in value):
        raise CatalogIntegrityError(
            f"cannot canonicalize empty or whitespace-bearing {namespace} id {raw_id!r}"
        )
    if value.startswith("/") or value.endswith("/") or "//" in value:
        raise CatalogIntegrityError(f"malformed {namespace} id {raw_id!r}")
    return f"{namespace}/{value}"


def _source_file_exists(repo_root: Path, relative_path: str, context: str) -> bool:
    candidate = (repo_root / relative_path).resolve()
    root = repo_root.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise CatalogIntegrityError(
            f"{context} escapes repository root: {relative_path!r}"
        ) from exc
    return candidate.is_file()


def _runtime_driver_source(repo_root: Path, relative_path: str | None, context: str) -> str | None:
    """Return a source-backed driver directory or fail closed.

    Generated component metadata points at a directory. A directory name by
    itself is not implementation authority: it must contain CMake wiring and
    at least one non-test C++ translation unit.
    """

    if relative_path is None:
        return None
    candidate = (repo_root / relative_path).resolve()
    root = repo_root.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise CatalogIntegrityError(
            f"{context} escapes repository root: {relative_path!r}"
        ) from exc
    if not candidate.is_dir() or not (candidate / "CMakeLists.txt").is_file():
        return None
    if not any(path.is_file() for path in candidate.glob("*.cpp")):
        return None
    return relative_path


def _board_dal_target(
    repo_root: Path,
    relative_path: str | None,
    board_id: str,
) -> DalTarget | None:
    """Read the DAL ceiling from the immutable BSP board manifest."""

    if relative_path is None or not _source_file_exists(
        repo_root, relative_path, f"board {board_id}"
    ):
        return None
    path = (repo_root / relative_path).resolve()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CatalogIntegrityError(f"board {board_id!r} manifest is invalid YAML: {exc}") from exc
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise CatalogIntegrityError(f"board {board_id!r} manifest must be a mapping")
    value = raw.get("dal_target")
    if value is None:
        return None
    if value not in {"A", "B", "C", "D"}:
        raise CatalogIntegrityError(f"board {board_id!r} has invalid dal_target {value!r}")
    return DalTarget(value)


def _board_variant_facts(
    repo_root: Path,
    source_board_yaml: str | None,
    board_id: str,
) -> tuple[HardwareRevisionDetectionV2 | None, list[HardwareBoardVariantV2]]:
    """Load an optional fail-closed board-family revision table."""

    if source_board_yaml is None:
        return None, []
    board_path = (repo_root / source_board_yaml).resolve()
    variants_path = board_path.with_name("variants.yaml")
    if not variants_path.is_file():
        return None, []
    try:
        raw = yaml.safe_load(variants_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CatalogIntegrityError(f"board {board_id!r} variants.yaml is invalid: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("board_family") != board_id:
        raise CatalogIntegrityError(f"board {board_id!r} variants.yaml has a foreign board_family")
    upstream = raw.get("upstream")
    detection = raw.get("revision_detection")
    variant_map = raw.get("variants")
    variant_devices_map = raw.get("variant_devices")
    if not isinstance(upstream, dict) or not isinstance(detection, dict):
        raise CatalogIntegrityError(
            f"board {board_id!r} variants.yaml lacks upstream/revision_detection"
        )
    if not isinstance(variant_map, dict) or not variant_map:
        raise CatalogIntegrityError(
            f"board {board_id!r} variants.yaml lacks a non-empty variants map"
        )
    if not isinstance(variant_devices_map, dict):
        raise CatalogIntegrityError(f"board {board_id!r} variants.yaml lacks variant_devices")
    source_path = str(variants_path.relative_to(repo_root.resolve()))
    revision = HardwareRevisionDetectionV2(
        method=_required_text(detection, "method", f"board {board_id} detection"),
        adc=_required_text(detection, "adc", f"board {board_id} detection"),
        drive_pin=_required_text(detection, "drive_pin", f"board {board_id} detection"),
        version_channel=int(detection.get("version_channel", -1)),
        version_pin=_required_text(detection, "version_pin", f"board {board_id} detection"),
        revision_channel=int(detection.get("revision_channel", -1)),
        revision_pin=_required_text(detection, "revision_pin", f"board {board_id} detection"),
        samples_per_level=int(detection.get("samples_per_level", 0)),
        adc_reference_bits=int(detection.get("adc_reference_bits", 0)),
        present_high_threshold_permille=int(detection.get("present_high_threshold_permille", 0)),
        extended_id_ordinal=int(detection.get("extended_id_ordinal", -1)),
        extended_id_device=_required_text(
            _required_mapping(
                detection,
                "extended_id_source",
                f"board {board_id} detection",
            ),
            "device",
            f"board {board_id} extended id source",
        ),
        extended_id_bus=_required_text(
            _required_mapping(
                detection,
                "extended_id_source",
                f"board {board_id} detection",
            ),
            "bus",
            f"board {board_id} extended id source",
        ),
        extended_id_address=int(
            _required_mapping(
                detection,
                "extended_id_source",
                f"board {board_id} detection",
            ).get("address", -1)
        ),
        extended_id_partition=_required_text(
            _required_mapping(
                detection,
                "extended_id_source",
                f"board {board_id} detection",
            ),
            "partition",
            f"board {board_id} extended id source",
        ),
        source_path=source_path,
        upstream_commit=_required_text(upstream, "commit", f"board {board_id} variants upstream"),
    )
    variants: list[HardwareBoardVariantV2] = []
    for variant_id, row in sorted(variant_map.items()):
        if not isinstance(variant_id, str) or not isinstance(row, dict):
            raise CatalogIntegrityError(f"board {board_id!r} variants map contains an invalid row")
        raw_sensors = row.get("sensors")
        if not isinstance(raw_sensors, list) or not raw_sensors:
            raise CatalogIntegrityError(f"board {board_id!r} variant {variant_id!r} has no sensors")
        sensors: list[HardwareVariantSensorV2] = []
        for index, sensor in enumerate(raw_sensors):
            if not isinstance(sensor, dict):
                raise CatalogIntegrityError(
                    f"board {board_id!r} variant {variant_id!r} sensor[{index}] must be an object"
                )
            sensors.append(
                HardwareVariantSensorV2(
                    position=_required_text(
                        sensor, "position", f"variant {variant_id} sensor[{index}]"
                    ),
                    part=_required_text(sensor, "part", f"variant {variant_id} sensor[{index}]"),
                    driver_token=_required_text(
                        sensor,
                        "driver_token",
                        f"variant {variant_id} sensor[{index}]",
                    ),
                    fallback_driver_token=sensor.get("fallback_driver_token"),
                    cs_pin=sensor.get("cs_pin"),
                    gyro_cs_pin=sensor.get("gyro_cs_pin"),
                    accel_cs_pin=sensor.get("accel_cs_pin"),
                    drdy_pin=sensor.get("drdy_pin"),
                    gyro_drdy_pin=sensor.get("gyro_drdy_pin"),
                    accel_drdy_pin=sensor.get("accel_drdy_pin"),
                    rotation=(
                        int(sensor["rotation"]) if sensor.get("rotation") is not None else None
                    ),
                )
            )
        raw_internal_devices = variant_devices_map.get(variant_id)
        if not isinstance(raw_internal_devices, list) or not raw_internal_devices:
            raise CatalogIntegrityError(
                f"board {board_id!r} variant {variant_id!r} has no internal devices"
            )
        internal_devices: list[HardwareVariantInternalDeviceV2] = []
        for index, device in enumerate(raw_internal_devices):
            if not isinstance(device, dict):
                raise CatalogIntegrityError(
                    f"board {board_id!r} variant {variant_id!r} "
                    f"internal_device[{index}] must be an object"
                )
            internal_devices.append(
                HardwareVariantInternalDeviceV2(
                    role=_required_text(
                        device,
                        "role",
                        f"variant {variant_id} internal_device[{index}]",
                    ),
                    part=_required_text(
                        device,
                        "part",
                        f"variant {variant_id} internal_device[{index}]",
                    ),
                    driver_token=_required_text(
                        device,
                        "driver_token",
                        f"variant {variant_id} internal_device[{index}]",
                    ),
                    bus=_required_text(
                        device,
                        "bus",
                        f"variant {variant_id} internal_device[{index}]",
                    ),
                    address=int(device.get("address", -1)),
                )
            )
        variants.append(
            HardwareBoardVariantV2(
                id=variant_id,
                fmu_module_id=int(row.get("fmu_module_id", -1)),
                runtime_status=_required_text(
                    row, "runtime_status", f"board {board_id} variant {variant_id}"
                ),
                extended_id_required=bool(row.get("extended_id_required", False)),
                sensors=sensors,
                internal_devices=internal_devices,
            )
        )
    return revision, variants


def _register_canonical(seen: dict[str, str], canonical_id: str, source: str) -> None:
    previous = seen.get(canonical_id)
    if previous is not None:
        raise CatalogIntegrityError(
            f"duplicate canonical id {canonical_id!r}: {previous} and {source}"
        )
    seen[canonical_id] = source


def _component_source_path(stats: dict[str, StatValue]) -> str | None:
    for key in ("driver_path", "source_path"):
        value = stats.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _physical_validation_level(
    stats: dict[str, StatValue], context: str
) -> PhysicalValidationLevel:
    raw = stats.get("physical_validation_level", "catalog_only")
    try:
        return PhysicalValidationLevel(raw)
    except ValueError as exc:
        raise CatalogIntegrityError(
            f"{context}.physical_validation_level has invalid value {raw!r}"
        ) from exc


def _physical_validation_evidence(stats: dict[str, StatValue], context: str) -> str | None:
    raw = stats.get("physical_validation_evidence")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise CatalogIntegrityError(
            f"{context}.physical_validation_evidence must be a non-empty path"
        )
    return raw


def _profile(raw: object) -> BoardProfile:
    if raw == "mcu":
        return BoardProfile.MCU
    if raw == "linux":
        return BoardProfile.LINUX
    if raw == "accelerated":
        return BoardProfile.ACCELERATED
    return BoardProfile.UNKNOWN


def _build_catalog() -> HardwareCatalogV2:
    repo_root = Path(_CatalogPaths.repo_root)
    components_raw = _read_json_object(
        Path(_CatalogPaths.components), "generated component catalog"
    )
    board_protocols_raw = _read_json_object(
        Path(_CatalogPaths.board_protocols), "generated board-protocol catalog"
    )
    protocols_raw = _read_yaml_list(Path(_CatalogPaths.protocols), "legacy protocol catalog")

    component_version = components_raw.get("version")
    board_protocol_version = board_protocols_raw.get("version")
    if not isinstance(component_version, int) or isinstance(component_version, bool):
        raise CatalogIntegrityError("component catalog version must be an integer")
    if not isinstance(board_protocol_version, int) or isinstance(board_protocol_version, bool):
        raise CatalogIntegrityError("board-protocol catalog version must be an integer")

    raw_component_rows = components_raw.get("components")
    if not isinstance(raw_component_rows, list):
        raise CatalogIntegrityError("component catalog components must be a list")

    source_components: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(raw_component_rows):
        if not isinstance(row, dict):
            raise CatalogIntegrityError(f"component row {index} must be an object")
        source_id = _required_text(row, "id", f"component[{index}]")
        if source_id in source_components:
            raise CatalogIntegrityError(f"duplicate component id {source_id!r}")
        category = _required_text(row, "category", f"component[{index}]")
        if category not in _CATEGORY_SET:
            raise CatalogIntegrityError(
                f"component {source_id!r} has unsupported category {category!r}"
            )
        source_components[source_id] = row

    raw_boards = board_protocols_raw.get("boards")
    if not isinstance(raw_boards, dict):
        raise CatalogIntegrityError("board-protocol catalog boards must be an object")

    canonical_seen: dict[str, str] = {}
    components: list[HardwareComponentV2] = []
    source_board_components: dict[str, dict[str, Any]] = {}

    for source_id, row in sorted(source_components.items()):
        category = str(row["category"])
        if category == "fc":
            source_board_components[source_id] = row
            continue
        canonical_id = _canonical_id("component", source_id)
        _register_canonical(canonical_seen, canonical_id, f"component {source_id}")

        raw_stats = row.get("stats", {})
        if not isinstance(raw_stats, dict):
            raise CatalogIntegrityError(f"component {source_id!r}.stats must be an object")
        stats: dict[str, StatValue] = {}
        for key, value in raw_stats.items():
            if (
                not isinstance(key, str)
                or isinstance(value, bool)
                or not isinstance(value, (str, int, float))
            ):
                raise CatalogIntegrityError(
                    f"component {source_id!r}.stats must contain scalar values"
                )
            stats[key] = value

        raw_dimensions = row.get("dimensions_mm")
        dimensions: list[float] | None = None
        if raw_dimensions is not None:
            if not isinstance(raw_dimensions, list) or len(raw_dimensions) != 3:
                raise CatalogIntegrityError(
                    f"component {source_id!r}.dimensions_mm must contain 3 numbers"
                )
            if any(
                isinstance(value, bool) or not isinstance(value, (int, float))
                for value in raw_dimensions
            ):
                raise CatalogIntegrityError(
                    f"component {source_id!r}.dimensions_mm must be numeric"
                )
            dimensions = [float(value) for value in raw_dimensions]

        mass_g = row.get("mass_g")
        if isinstance(mass_g, bool) or not isinstance(mass_g, (int, float)):
            raise CatalogIntegrityError(f"component {source_id!r}.mass_g must be numeric")
        manufacturer = row.get("manufacturer")
        if manufacturer is not None and not isinstance(manufacturer, str):
            raise CatalogIntegrityError(
                f"component {source_id!r}.manufacturer must be a string or null"
            )

        components.append(
            HardwareComponentV2(
                id=canonical_id,
                category=category,  # type: ignore[arg-type]
                name=_required_text(row, "name", f"component {source_id}"),
                manufacturer=manufacturer,
                mass_g=float(mass_g),
                dimensions_mm=dimensions,
                stats=stats,
                source_path=_component_source_path(stats),
                physical_validation_level=_physical_validation_level(
                    stats, f"component {source_id!r}.stats"
                ),
                runtime_status="available",
            )
        )

    board_profiles: dict[str, BoardProfile] = {}
    board_source_facts: dict[str, dict[str, Any]] = {}
    for board_key, raw_board in sorted(raw_boards.items()):
        if not isinstance(board_key, str) or not board_key:
            raise CatalogIntegrityError("board-protocol map has an invalid board key")
        if not isinstance(raw_board, dict):
            raise CatalogIntegrityError(f"board {board_key!r} must be an object")
        board_id = _required_text(raw_board, "board_id", f"board {board_key}")
        if board_id != board_key:
            raise CatalogIntegrityError(
                f"board map key {board_key!r} does not match board_id {board_id!r}"
            )
        fc_component = source_board_components.get(board_id)
        if fc_component is None:
            raise CatalogIntegrityError(f"board {board_id!r} has no matching fc component record")
        raw_stats = fc_component.get("stats", {})
        if not isinstance(raw_stats, dict):
            raise CatalogIntegrityError(f"board component {board_id!r}.stats is invalid")
        board_profiles[board_id] = _profile(raw_stats.get("profile"))
        board_source_facts[board_id] = raw_board

    # An FC component without a protocol map is still a canonical board, but
    # must be disabled because no embedded BSP endpoint truth is available.
    for board_id, fc_component in source_board_components.items():
        if board_id not in board_profiles:
            raw_stats = fc_component.get("stats", {})
            board_profiles[board_id] = _profile(
                raw_stats.get("profile") if isinstance(raw_stats, dict) else None
            )

    board_ids = {board_id: _canonical_id("board", board_id) for board_id in board_profiles}
    for board_id, canonical_id in sorted(board_ids.items()):
        _register_canonical(canonical_seen, canonical_id, f"board {board_id}")

    endpoints: list[HardwareEndpointV2] = []
    components_by_id = {component.id: component for component in components}
    driver_accumulator: dict[str, dict[str, set[str]]] = {}
    board_endpoint_ids: dict[str, list[str]] = {key: [] for key in board_ids}
    board_driver_ids: dict[str, set[str]] = {key: set() for key in board_ids}
    board_available: dict[str, bool] = {}
    board_disable_reason: dict[str, str] = {}

    for board_id in sorted(board_profiles):
        raw_board = board_source_facts.get(board_id)
        if raw_board is None:
            board_available[board_id] = False
            board_disable_reason[board_id] = (
                f"Board {board_id!r} has no embedded BSP/pin-map projection; "
                "it is retained only as a legacy migration target."
            )
            continue

        source_board_yaml = _required_text(raw_board, "source_board_yaml", f"board {board_id}")
        source_bsp = _required_text(raw_board, "source_bsp", f"board {board_id}")
        source_pin_map = _required_text(raw_board, "source_pin_map", f"board {board_id}")
        missing_sources = [
            path
            for path in (source_board_yaml, source_bsp, source_pin_map)
            if not _source_file_exists(repo_root, path, f"board {board_id}")
        ]
        board_available[board_id] = not missing_sources
        if missing_sources:
            board_disable_reason[board_id] = (
                "Embedded BSP is incomplete; missing source(s): "
                + ", ".join(sorted(missing_sources))
            )

        raw_slots = raw_board.get("slots")
        if not isinstance(raw_slots, dict):
            raise CatalogIntegrityError(f"board {board_id!r}.slots must be an object")

        for slot_key, raw_slot in sorted(raw_slots.items()):
            if not isinstance(slot_key, str) or not slot_key:
                raise CatalogIntegrityError(f"board {board_id!r} has invalid slot key")
            if not isinstance(raw_slot, dict):
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot_key!r} must be an object"
                )
            slot = _required_text(raw_slot, "slot", f"board {board_id} slot {slot_key}")
            if slot != slot_key:
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot key {slot_key!r} does not match slot field {slot!r}"
                )
            role = _required_text(raw_slot, "component_category", f"board {board_id} slot {slot}")
            if role not in _ENDPOINT_ROLE_SET:
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot!r} has unknown role {role!r}"
                )
            token = _required_text(raw_slot, "driver_token", f"board {board_id} slot {slot}")
            driver_id = _canonical_id("driver", token)
            compatible_driver_tokens = _required_unique_strings(
                raw_slot,
                "compatible_driver_tokens",
                f"board {board_id} slot {slot}",
            )
            if token not in compatible_driver_tokens:
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot!r} compatible_driver_tokens "
                    f"does not include default token {token!r}"
                )
            binding_domain = _required_text(
                raw_slot, "binding_domain", f"board {board_id} slot {slot}"
            )
            if binding_domain not in {
                "onboard",
                "variant",
                "installation",
                "unspecified",
            }:
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot!r} has unknown binding "
                    f"domain {binding_domain!r}"
                )
            required_peer_slots = _required_unique_strings(
                raw_slot,
                "required_peer_slots",
                f"board {board_id} slot {slot}",
            )
            raw_driver_component_ids = raw_slot.get("driver_component_ids")
            if not isinstance(raw_driver_component_ids, dict):
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot!r}.driver_component_ids must be an object"
                )
            endpoint_id = _canonical_id("endpoint", f"{board_id}/{slot}")
            _register_canonical(canonical_seen, endpoint_id, f"board {board_id} slot {slot}")

            raw_component_ids = raw_slot.get("component_ids")
            if not isinstance(raw_component_ids, list) or not all(
                isinstance(value, str) and value for value in raw_component_ids
            ):
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot!r}.component_ids must be strings"
                )
            compatible_item_ids: list[str] = []
            canonical_component_ids: list[str] = []
            for raw_component_id in raw_component_ids:
                if raw_component_id == board_id and role == "fc":
                    compatible_item_ids.append(board_ids[board_id])
                    continue
                if raw_component_id not in source_components:
                    raise CatalogIntegrityError(
                        f"dangling BSP component id {raw_component_id!r} in "
                        f"board {board_id!r} slot {slot!r}"
                    )
                source_component = source_components[raw_component_id]
                if source_component.get("category") == "fc":
                    raise CatalogIntegrityError(
                        f"slot {board_id}/{slot} references foreign board component "
                        f"{raw_component_id!r}"
                    )
                canonical_component_id = _canonical_id("component", raw_component_id)
                compatible_item_ids.append(canonical_component_id)
                canonical_component_ids.append(canonical_component_id)

            installation_only_conflicts = sorted(
                component_id
                for component_id in canonical_component_ids
                if binding_domain == "installation"
                and (component := components_by_id.get(component_id)) is not None
                and component.stats.get("placement") == "onboard_only"
            )
            if installation_only_conflicts:
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot!r} exposes fixed onboard "
                    "component(s) as an installation choice: "
                    + ", ".join(installation_only_conflicts)
                )

            context = f"board {board_id} slot {slot}"
            bandwidth_hz = _optional_positive_float(raw_slot, "bandwidth_hz", context)
            capacity = _optional_positive_int(raw_slot, "capacity", context)
            power_supply_voltage_v = _optional_positive_float(
                raw_slot, "power_supply_voltage_v", context
            )
            power_current_limit_a = _optional_positive_float(
                raw_slot, "power_current_limit_a", context
            )
            raw_power_limit_kind = raw_slot.get("power_limit_kind")
            power_limit_kind = (
                raw_power_limit_kind.strip()
                if isinstance(raw_power_limit_kind, str) and raw_power_limit_kind.strip()
                else None
            )
            raw_power_limit_source = raw_slot.get("power_limit_source")
            power_limit_source = (
                raw_power_limit_source.strip()
                if isinstance(raw_power_limit_source, str) and raw_power_limit_source.strip()
                else None
            )
            power_tuple_present = (
                power_supply_voltage_v is not None,
                power_current_limit_a is not None,
                power_limit_kind is not None,
                power_limit_source is not None,
            )
            if any(power_tuple_present) and not all(power_tuple_present):
                raise CatalogIntegrityError(
                    f"{context} must author the complete endpoint power envelope"
                )
            if power_limit_kind not in {
                None,
                "connector_protection",
                "reference_design_regulator_capacity",
            }:
                raise CatalogIntegrityError(
                    f"{context}.power_limit_kind has invalid value {power_limit_kind!r}"
                )
            data_ready_mode = _required_text(raw_slot, "data_ready_mode", context)
            if data_ready_mode not in {item.value for item in DataReadyMode}:
                raise CatalogIntegrityError(
                    f"{context}.data_ready_mode has invalid value {data_ready_mode!r}"
                )
            data_ready_pin_aliases = _required_unique_strings(
                raw_slot, "data_ready_pin_aliases", context
            )
            if data_ready_mode == DataReadyMode.DEDICATED.value and not data_ready_pin_aliases:
                raise CatalogIntegrityError(
                    f"{context} declares dedicated data-ready without a pin alias"
                )
            if data_ready_mode != DataReadyMode.DEDICATED.value and data_ready_pin_aliases:
                raise CatalogIntegrityError(
                    f"{context} has data-ready pins but mode is {data_ready_mode!r}"
                )

            electrical_levels = sorted(
                {
                    level
                    for component_id in canonical_component_ids
                    if (component := components_by_id.get(component_id)) is not None
                    if (level := _interface_electrical_level(component)) is not None
                }
            )
            electrical_level_v = electrical_levels[0] if len(electrical_levels) == 1 else None
            electrical_standards = sorted(
                {
                    standard
                    for component_id in canonical_component_ids
                    if (component := components_by_id.get(component_id)) is not None
                    if (standard := _interface_electrical_standard(component)) is not None
                }
            )
            electrical_standard = (
                electrical_standards[0] if len(electrical_standards) == 1 else None
            )

            pending_driver = "_pending" in token
            endpoint_defects: list[str] = []
            endpoint_status = RuntimeStatus.AVAILABLE
            if not board_available[board_id]:
                endpoint_status = RuntimeStatus.DISABLED
                endpoint_defects.append(board_disable_reason[board_id])
            if pending_driver:
                endpoint_defects.append(
                    f"BSP driver token {token!r} is explicitly pending and has no "
                    "runtime implementation authority."
                )
            if not compatible_item_ids and role not in {"board-bus", "fc"}:
                endpoint_defects.append(
                    f"BSP endpoint {board_id}/{slot} has no catalog part binding."
                )
            if compatible_item_ids and capacity is None:
                endpoint_defects.append(
                    f"BSP endpoint {board_id}/{slot} has no authored assignment capacity."
                )
            if compatible_item_ids and electrical_level_v is None and electrical_standard is None:
                endpoint_defects.append(
                    f"BSP endpoint {board_id}/{slot} has no single sourced "
                    "electrical level or physical-layer standard."
                )
            if role in _BANDWIDTH_REQUIRED_ENDPOINT_ROLES and bandwidth_hz is None:
                endpoint_defects.append(
                    f"BSP endpoint {board_id}/{slot} has no sourced bandwidth requirement."
                )
            if (
                role in _DATA_READY_REQUIRED_ENDPOINT_ROLES
                and data_ready_mode == DataReadyMode.UNKNOWN.value
            ):
                endpoint_defects.append(
                    f"BSP endpoint {board_id}/{slot} has no sourced DRDY/polling contract."
                )
            if endpoint_status != RuntimeStatus.DISABLED and endpoint_defects:
                endpoint_status = RuntimeStatus.UNAVAILABLE
            endpoint_reason = " ".join(endpoint_defects) or None

            source_line = raw_slot.get("source_line")
            if not isinstance(source_line, int) or isinstance(source_line, bool):
                raise CatalogIntegrityError(
                    f"board {board_id!r} slot {slot!r}.source_line must be an integer"
                )
            pin_alias = _required_text(raw_slot, "pin_alias", f"board {board_id} slot {slot}")
            endpoint = HardwareEndpointV2(
                id=endpoint_id,
                board_id=board_ids[board_id],
                slot=slot,
                role=role,  # type: ignore[arg-type]
                transport=_canonical_transport(
                    _required_text(raw_slot, "protocol", f"board {board_id} slot {slot}")
                ),
                bus_instance=_required_text(raw_slot, "bus_name", f"board {board_id} slot {slot}"),
                address_or_node=(
                    str(raw_slot["address_or_node"])
                    if raw_slot.get("address_or_node") is not None
                    else None
                ),
                pin_aliases=[pin_alias],
                driver_id=driver_id,
                compatible_driver_ids=sorted(
                    _canonical_id("driver", item) for item in compatible_driver_tokens
                ),
                binding_domain=binding_domain,  # type: ignore[arg-type]
                required_peer_endpoint_ids=sorted(
                    _canonical_id("endpoint", f"{board_id}/{peer_slot}")
                    for peer_slot in required_peer_slots
                ),
                compatible_item_ids=sorted(compatible_item_ids),
                compatible_protocol_ids=[],
                electrical_level_v=electrical_level_v,
                electrical_standard=electrical_standard,
                bandwidth_hz=bandwidth_hz,
                capacity=capacity,
                data_ready_mode=data_ready_mode,  # type: ignore[arg-type]
                data_ready_pin_aliases=data_ready_pin_aliases,
                power_supply_voltage_v=power_supply_voltage_v,
                power_current_limit_a=power_current_limit_a,
                power_limit_kind=power_limit_kind,  # type: ignore[arg-type]
                power_limit_source=power_limit_source,
                runtime_status=endpoint_status,
                unavailable_reason=endpoint_reason,
                source=_required_text(raw_slot, "source", f"board {board_id} slot {slot}"),
                source_line=source_line,
            )
            endpoints.append(endpoint)
            board_endpoint_ids[board_id].append(endpoint_id)
            for compatible_token in compatible_driver_tokens:
                raw_token_components = raw_driver_component_ids.get(compatible_token)
                if not isinstance(raw_token_components, list) or not all(
                    isinstance(value, str) and value for value in raw_token_components
                ):
                    raise CatalogIntegrityError(
                        f"board {board_id!r} slot {slot!r} has invalid component "
                        f"mapping for driver {compatible_token!r}"
                    )
                token_components = {
                    _canonical_id("component", value) for value in raw_token_components
                }
                if not token_components <= set(canonical_component_ids):
                    raise CatalogIntegrityError(
                        f"board {board_id!r} slot {slot!r} driver "
                        f"{compatible_token!r} maps outside compatible components"
                    )
                compatible_driver_id = _canonical_id("driver", compatible_token)
                board_driver_ids[board_id].add(compatible_driver_id)
                accumulator = driver_accumulator.setdefault(
                    compatible_token,
                    {"endpoints": set(), "components": set(), "profiles": set()},
                )
                accumulator["endpoints"].add(endpoint_id)
                accumulator["components"].update(token_components)
                accumulator["profiles"].add(board_profiles[board_id])

    # A generic driver may be production code without being selected by any
    # board BSP yet. Protocol rows can register that board-neutral driver and
    # its concrete catalog component explicitly; endpoint/profile sets remain
    # empty until a board opts in. This avoids inventing a board binding merely
    # to make a reusable driver visible to the runtime catalog.
    for index, row in enumerate(protocols_raw):
        source_id = _required_text(row, "catalog_id", f"protocol[{index}]")
        raw_mapping = row.get("driver_component_ids")
        if raw_mapping is None:
            continue
        if not isinstance(raw_mapping, dict):
            raise CatalogIntegrityError(
                f"protocol {source_id!r}.driver_component_ids must be an object"
            )
        driver_tokens = _required_unique_strings(
            row, "driver_tokens", f"protocol {source_id}"
        )
        if set(raw_mapping) != set(driver_tokens):
            raise CatalogIntegrityError(
                f"protocol {source_id!r}.driver_component_ids must map every "
                "declared driver token exactly once"
            )
        for token in driver_tokens:
            raw_component_ids = raw_mapping.get(token)
            if not isinstance(raw_component_ids, list) or not raw_component_ids or not all(
                isinstance(value, str) and value for value in raw_component_ids
            ):
                raise CatalogIntegrityError(
                    f"protocol {source_id!r} has invalid component mapping for "
                    f"driver {token!r}"
                )
            unknown_component_ids = sorted(
                value for value in raw_component_ids if value not in source_components
            )
            if unknown_component_ids:
                raise CatalogIntegrityError(
                    f"protocol {source_id!r} driver {token!r} references unknown "
                    "component(s): " + ", ".join(unknown_component_ids)
                )
            canonical_component_ids = {
                _canonical_id("component", value) for value in raw_component_ids
            }
            if any(value not in components_by_id for value in canonical_component_ids):
                raise CatalogIntegrityError(
                    f"protocol {source_id!r} driver {token!r} may not map to a board "
                    "component"
                )
            accumulator = driver_accumulator.setdefault(
                token,
                {"endpoints": set(), "components": set(), "profiles": set()},
            )
            accumulator["components"].update(canonical_component_ids)

    drivers: list[HardwareDriverV2] = []
    for token, accumulator in sorted(driver_accumulator.items()):
        driver_id = _canonical_id("driver", token)
        _register_canonical(canonical_seen, driver_id, f"driver token {token}")
        pending = "_pending" in token
        driver_components = [
            components_by_id[component_id]
            for component_id in sorted(accumulator["components"])
            if component_id in components_by_id
        ]
        implementation_paths = sorted(
            {
                source
                for component in driver_components
                if (
                    source := _runtime_driver_source(
                        repo_root,
                        component.source_path,
                        f"driver {token} implementation",
                    )
                )
                is not None
            }
        )
        electrical_levels = sorted(
            {
                level
                for component in driver_components
                if (level := _interface_electrical_level(component)) is not None
            }
        )
        electrical_standards = sorted(
            {
                standard
                for component in driver_components
                if (standard := _interface_electrical_standard(component)) is not None
            }
        )
        rates = sorted(
            rate
            for component in driver_components
            if (rate := _positive_stat(component, "nominal_rate_hz")) is not None
        )
        driver_defects: list[str] = []
        if pending:
            driver_defects.append(f"BSP driver token {token!r} is explicitly pending.")
        if not implementation_paths:
            driver_defects.append(
                f"BSP driver token {token!r} has no catalog-linked C++/CMake implementation."
            )
        if driver_components and len(electrical_levels) != 1 and len(electrical_standards) != 1:
            driver_defects.append(
                f"BSP driver token {token!r} has no single sourced electrical "
                "level or physical-layer standard."
            )
        if (
            any(
                component.category.value in _BANDWIDTH_REQUIRED_ENDPOINT_ROLES
                for component in driver_components
            )
            and not rates
        ):
            driver_defects.append(f"BSP driver token {token!r} has no sourced bandwidth.")
        drivers.append(
            HardwareDriverV2(
                id=driver_id,
                token=token,
                applicable_profiles=sorted(accumulator["profiles"]),  # type: ignore[arg-type]
                endpoint_ids=sorted(accumulator["endpoints"]),
                component_ids=sorted(accumulator["components"]),
                protocol_ids=[],
                implementation_paths=implementation_paths,
                electrical_level_v=(electrical_levels[0] if len(electrical_levels) == 1 else None),
                electrical_standard=(
                    electrical_standards[0] if len(electrical_standards) == 1 else None
                ),
                bandwidth_hz=rates[0] if rates else None,
                runtime_status=(
                    RuntimeStatus.UNAVAILABLE if driver_defects else RuntimeStatus.AVAILABLE
                ),
                unavailable_reason=" ".join(driver_defects) or None,
            )
        )

    boards: list[HardwareBoardV2] = []
    for board_id in sorted(board_profiles):
        raw_board = board_source_facts.get(board_id)
        fc_component = source_board_components.get(board_id)
        if raw_board is not None:
            source_board_yaml = _required_text(raw_board, "source_board_yaml", f"board {board_id}")
            source_bsp = _required_text(raw_board, "source_bsp", f"board {board_id}")
            source_pin_map = _required_text(raw_board, "source_pin_map", f"board {board_id}")
            display_name = _required_text(raw_board, "display_name", f"board {board_id}")
            raw_probe_provider = raw_board.get("hardware_probe_provider")
            if raw_probe_provider is not None and not isinstance(raw_probe_provider, dict):
                raise CatalogIntegrityError(
                    f"board {board_id!r}.hardware_probe_provider must be an object or null"
                )
        else:
            source_board_yaml = None
            source_bsp = None
            source_pin_map = None
            raw_probe_provider = None
            display_name = (
                str(fc_component.get("name"))
                if fc_component is not None and fc_component.get("name")
                else board_id
            )
        dal_target = _board_dal_target(
            repo_root,
            source_board_yaml,
            board_id,
        )
        revision_detection, board_variants = _board_variant_facts(
            repo_root,
            source_board_yaml,
            board_id,
        )
        available = board_available.get(board_id, False)
        if available:
            candidate, feasibility_reasons = _derive_catalog_configuration_candidate(
                board_id=board_ids[board_id],
                profile=board_profiles[board_id],
                dal_target=dal_target,
                components=components,
                endpoints=endpoints,
                drivers=drivers,
            )
            if candidate is None:
                available = False
                board_disable_reason[board_id] = (
                    "Canonical host configuration is not feasible from catalog "
                    "facts: "
                    + " | ".join(
                        feasibility_reasons
                        or ["candidate derivation failed without a declared reason"]
                    )
                )
        boards.append(
            HardwareBoardV2(
                id=board_ids[board_id],
                display_name=display_name,
                profile=board_profiles[board_id],
                dal_target=dal_target,
                physical_validation_level=_physical_validation_level(
                    (
                        fc_component.get("stats", {})
                        if isinstance(fc_component, dict)
                        and isinstance(fc_component.get("stats"), dict)
                        else {}
                    ),
                    f"board {board_id!r}.stats",
                ),
                physical_validation_evidence=_physical_validation_evidence(
                    (
                        fc_component.get("stats", {})
                        if isinstance(fc_component, dict)
                        and isinstance(fc_component.get("stats"), dict)
                        else {}
                    ),
                    f"board {board_id!r}.stats",
                ),
                runtime_status="available" if available else "disabled",
                unavailable_reason=None
                if available
                else board_disable_reason.get(board_id, "Board has no complete embedded BSP."),
                endpoint_ids=sorted(board_endpoint_ids[board_id]),
                driver_ids=sorted(board_driver_ids[board_id]),
                source_board_yaml=source_board_yaml,
                source_bsp=source_bsp,
                source_pin_map=source_pin_map,
                revision_detection=revision_detection,
                variants=board_variants,
                hardware_probe_provider=raw_probe_provider,
            )
        )

    protocols: list[HardwareProtocolV2] = []
    protocol_schema_versions: set[str] = set()
    seen_protocol_ids: set[str] = set()
    protocol_source_path = str(Path(_CatalogPaths.protocols).relative_to(repo_root))
    for index, row in enumerate(protocols_raw):
        source_id = _required_text(row, "catalog_id", f"protocol[{index}]")
        if source_id in seen_protocol_ids:
            raise CatalogIntegrityError(f"duplicate protocol id {source_id!r}")
        seen_protocol_ids.add(source_id)
        canonical_id = _canonical_id("protocol", source_id)
        _register_canonical(canonical_seen, canonical_id, f"protocol {source_id}")
        schema_version = _required_text(row, "schema_version", f"protocol {source_id}")
        protocol_schema_versions.add(schema_version)
        raw_transports = row.get("transport")
        if (
            not isinstance(raw_transports, list)
            or not raw_transports
            or not all(isinstance(value, str) and value.strip() for value in raw_transports)
        ):
            raise CatalogIntegrityError(
                f"protocol {source_id!r}.transport must be a non-empty string list"
            )
        driver_tokens = _required_unique_strings(row, "driver_tokens", f"protocol {source_id}")
        driver_ids = sorted(_canonical_id("driver", token) for token in driver_tokens)
        known_driver_ids = {driver.id for driver in drivers}
        unknown_driver_ids = sorted(set(driver_ids) - known_driver_ids)
        if unknown_driver_ids:
            raise CatalogIntegrityError(
                f"protocol {source_id!r} references unknown BSP driver(s): "
                + ", ".join(unknown_driver_ids)
            )
        implementation = row.get("implementation")
        if not isinstance(implementation, dict):
            raise CatalogIntegrityError(f"protocol {source_id!r}.implementation must be an object")
        implementation_path = implementation.get("cpp_path")
        if implementation_path is not None and not isinstance(implementation_path, str):
            raise CatalogIntegrityError(
                f"protocol {source_id!r}.implementation.cpp_path must be a string"
            )
        implementation_present = bool(
            implementation_path
            and _source_file_exists(
                repo_root, implementation_path, f"protocol {source_id} implementation"
            )
        )
        dal_target = _required_text(row, "dal_target", f"protocol {source_id}")
        if dal_target not in {"A", "B", "C", "D"}:
            raise CatalogIntegrityError(
                f"protocol {source_id!r} has invalid DAL target {dal_target!r}"
            )
        declared_status = _required_text(row, "status", f"protocol {source_id}")
        runtime_statuses = {
            "software-closed",
            "validated",
            "production",
            "flight-certified",
        }
        protocol_defects: list[str] = []
        if not implementation_present:
            protocol_defects.append(
                f"Declared implementation path {implementation_path!r} is absent."
            )
        if not driver_ids:
            protocol_defects.append(
                "No BSP driver token consumes this protocol in HardwareCatalogV2."
            )
        if declared_status not in runtime_statuses:
            protocol_defects.append(
                f"Catalog lifecycle status {declared_status!r} has no runtime authority."
            )
        applicable_profiles = sorted(
            {
                profile
                for driver in drivers
                if driver.id in driver_ids
                for profile in driver.applicable_profiles
            },
            key=lambda item: item.value,
        )
        protocols.append(
            HardwareProtocolV2(
                id=canonical_id,
                display_name=_required_text(row, "display_name", f"protocol {source_id}"),
                kind=_required_text(row, "kind", f"protocol {source_id}"),
                transports=sorted({_canonical_transport(value) for value in raw_transports}),
                dal_target=dal_target,  # type: ignore[arg-type]
                applicable_profiles=applicable_profiles,
                driver_ids=driver_ids,
                implementation_path=implementation_path,
                source_path=protocol_source_path,
                runtime_status=(
                    RuntimeStatus.UNAVAILABLE if protocol_defects else RuntimeStatus.AVAILABLE
                ),
                unavailable_reason=" ".join(protocol_defects) or None,
            )
        )

    protocol_ids_by_driver: dict[str, list[str]] = {driver.id: [] for driver in drivers}
    for protocol in protocols:
        for driver_id in protocol.driver_ids:
            protocol_ids_by_driver[driver_id].append(protocol.id)
    drivers = [
        driver.model_copy(update={"protocol_ids": sorted(protocol_ids_by_driver[driver.id])})
        for driver in drivers
    ]
    drivers_by_id = {driver.id: driver for driver in drivers}
    finalized_endpoints: list[HardwareEndpointV2] = []
    for endpoint in endpoints:
        compatible_drivers = [
            drivers_by_id[driver_id]
            for driver_id in endpoint.compatible_driver_ids
            if driver_id in drivers_by_id
        ]
        defects: list[str] = []
        available_drivers = [
            driver
            for driver in compatible_drivers
            if driver.runtime_status == RuntimeStatus.AVAILABLE
        ]
        if not available_drivers:
            defects.append(
                "No compatible driver has runtime authority: "
                + "; ".join(
                    driver.unavailable_reason or f"Driver {driver.id!r} is unavailable."
                    for driver in compatible_drivers
                )
            )
        electrically_compatible = [
            driver
            for driver in available_drivers
            if (
                endpoint.electrical_level_v is not None
                and driver.electrical_level_v is not None
                and math.isclose(
                    endpoint.electrical_level_v,
                    driver.electrical_level_v,
                    rel_tol=1e-6,
                    abs_tol=1e-9,
                )
            )
            or (
                endpoint.electrical_standard is not None
                and endpoint.electrical_standard == driver.electrical_standard
            )
        ]
        bandwidth_compatible = [
            driver
            for driver in electrically_compatible
            if endpoint.bandwidth_hz is None
            or (driver.bandwidth_hz is not None and endpoint.bandwidth_hz <= driver.bandwidth_hz)
        ]
        if available_drivers and not electrically_compatible:
            defects.append("No available driver matches the endpoint electrical contract.")
        elif electrically_compatible and not bandwidth_compatible:
            defects.append(
                "No electrically compatible driver supplies the required "
                f"{endpoint.bandwidth_hz:g} Hz bandwidth."
            )
        status = endpoint.runtime_status
        reason_parts = [endpoint.unavailable_reason] if endpoint.unavailable_reason else []
        reason_parts.extend(defects)
        if status != RuntimeStatus.DISABLED and defects:
            status = RuntimeStatus.UNAVAILABLE
        finalized_endpoints.append(
            endpoint.model_copy(
                update={
                    "compatible_protocol_ids": sorted(
                        {
                            protocol_id
                            for driver in bandwidth_compatible
                            for protocol_id in driver.protocol_ids
                        }
                    ),
                    "runtime_status": status,
                    "unavailable_reason": " ".join(reason_parts) or None,
                }
            )
        )
    endpoints = finalized_endpoints

    # A catalog row is not runtime-selectable merely because its metadata
    # exists.  Active hardware needs at least one exact, available
    # endpoint+driver route.  Passive power sources are the sole exception:
    # they are authored as rail sources rather than board-bus assignments.
    selectable_component_ids = {
        component_id
        for endpoint in endpoints
        if endpoint.runtime_status == RuntimeStatus.AVAILABLE
        for component_id in endpoint.compatible_item_ids
        if component_id.startswith("component/")
    }
    components = [
        component
        if component.category.value in _PASSIVE_COMPONENT_CATEGORIES
        or component.id in selectable_component_ids
        else component.model_copy(
            update={
                "runtime_status": RuntimeStatus.UNAVAILABLE,
                "unavailable_reason": (
                    "No available board endpoint and source-backed driver tuple "
                    "is catalogued for this active component."
                ),
            }
        )
        for component in components
    ]

    # Board availability must be computed from the finalized endpoint and
    # driver graph. Earlier source-presence checks are only prerequisites;
    # they cannot be the operator-facing verdict because driver/protocol
    # defects are added after the first BSP projection pass.
    finalized_boards: list[HardwareBoardV2] = []
    for board in boards:
        candidate, reasons = _derive_catalog_configuration_candidate(
            board_id=board.id,
            profile=board.profile,
            dal_target=board.dal_target,
            components=components,
            endpoints=endpoints,
            drivers=drivers,
        )
        finalized_boards.append(
            board.model_copy(
                update={
                    "runtime_status": (
                        RuntimeStatus.AVAILABLE if candidate is not None else RuntimeStatus.DISABLED
                    ),
                    "unavailable_reason": (
                        None
                        if candidate is not None
                        else (
                            "Canonical host configuration is not feasible from "
                            "catalog facts: "
                            + " | ".join(
                                reasons or ["candidate derivation failed without a declared reason"]
                            )
                        )
                    ),
                }
            )
        )
    boards = finalized_boards

    available_items_by_category: dict[str, list[str]] = {
        category: [] for category in _CATEGORY_ORDER
    }
    all_items_by_category: dict[str, list[str]] = {category: [] for category in _CATEGORY_ORDER}
    for board in boards:
        all_items_by_category["fc"].append(board.id)
        if board.runtime_status == "available":
            available_items_by_category["fc"].append(board.id)
    for component in components:
        all_items_by_category[component.category].append(component.id)
        if component.runtime_status == "available":
            available_items_by_category[component.category].append(component.id)

    categories: list[CatalogCategoryV2] = []
    for category in _CATEGORY_ORDER:
        available_ids = sorted(available_items_by_category[category])
        item_ids = sorted(all_items_by_category[category])
        categories.append(
            CatalogCategoryV2(
                id=category,  # type: ignore[arg-type]
                runtime_status="available" if available_ids else "unavailable",
                unavailable_reason=None
                if available_ids
                else (
                    f"No selectable {category!r} part with runtime authority exists "
                    "in the canonical component sources."
                ),
                item_ids=item_ids,
            )
        )

    payload: dict[str, Any] = {
        "schema_version": 2,
        "source_versions": CatalogSourceVersions(
            components=component_version,
            board_protocols=board_protocol_version,
            protocol_schema_versions=sorted(protocol_schema_versions),
        ).model_dump(mode="json"),
        "categories": [item.model_dump(mode="json") for item in categories],
        "boards": [item.model_dump(mode="json") for item in sorted(boards, key=lambda x: x.id)],
        "components": [
            item.model_dump(mode="json") for item in sorted(components, key=lambda x: x.id)
        ],
        "protocols": [
            item.model_dump(mode="json") for item in sorted(protocols, key=lambda x: x.id)
        ],
        "drivers": [item.model_dump(mode="json") for item in sorted(drivers, key=lambda x: x.id)],
        "endpoints": [
            item.model_dump(mode="json") for item in sorted(endpoints, key=lambda x: x.id)
        ],
    }
    canonical_bytes = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    payload["snapshot_sha256"] = hashlib.sha256(canonical_bytes).hexdigest()
    return HardwareCatalogV2.model_validate(payload)


def _catalog_source_fingerprint() -> tuple[tuple[str, str], ...]:
    """Return a content identity for every authority read by ``_build_catalog``.

    The development server watches ``py_glue/m13_py`` but the generated
    component/BSP catalogs live under ``data/``. A process-lifetime zero-arg
    cache therefore served stale board availability after successful catalog
    regeneration. Hashing the three bounded authority files keeps the normal
    request path cheap while making regeneration visible without a server
    restart. Missing/unreadable sources remain part of the cache identity and
    are rejected fail-loud by the existing source readers.
    """

    fingerprint: list[tuple[str, str]] = []
    for path in (
        _CatalogPaths.components,
        _CatalogPaths.board_protocols,
        _CatalogPaths.protocols,
    ):
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            digest = f"unreadable:{type(exc).__name__}:{exc.errno}"
        fingerprint.append((str(path.resolve()), digest))
    return tuple(fingerprint)


@lru_cache(maxsize=4)
def _load_hardware_catalog_v2_cached(
    _source_fingerprint: tuple[tuple[str, str], ...],
) -> HardwareCatalogV2:
    return _build_catalog()


def load_hardware_catalog_v2() -> HardwareCatalogV2:
    """Load the canonical catalog, invalidating on authority-file changes."""

    return _load_hardware_catalog_v2_cached(_catalog_source_fingerprint())


# Preserve the explicit invalidation seam used by isolated tests and
# administrative callers while the normal path invalidates automatically.
load_hardware_catalog_v2.cache_clear = (  # type: ignore[attr-defined]
    _load_hardware_catalog_v2_cached.cache_clear
)


router = APIRouter(prefix="/api/hardware", tags=["hardware-catalog-v2"])


@router.get("/catalog", response_model=HardwareCatalogV2)
def get_hardware_catalog_v2() -> HardwareCatalogV2:
    """Return the immutable canonical catalog and its content hash."""

    try:
        return load_hardware_catalog_v2()
    except CatalogSourceUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except CatalogIntegrityError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


__all__ = [
    "CatalogIntegrityError",
    "CatalogSourceUnavailableError",
    "CatalogV2Error",
    "HardwareCatalogV2",
    "load_hardware_catalog_v2",
    "router",
]
