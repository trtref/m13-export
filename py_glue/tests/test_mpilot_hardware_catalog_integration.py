"""mPilot H753 canonical catalog → API → configuration boundary tests."""

# @req SR-DRV-NAVDATA160-001

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from pydantic import ValidationError

from m13_py.server import hardware_catalog_v2
from m13_py.server import hardware_configurations
from m13_py.server import hardware_materializer


def _mpilot_board_only_configuration() -> hardware_configurations.HardwareConfigurationV2:
    return hardware_configurations.HardwareConfigurationV2.model_validate(
        {
            "schema_version": 2,
            "identity": {
                "vehicle_id": "mpilot-catalog-proof",
                "vehicle_signed_hash": "1" * 64,
            },
            "board": {
                "component_id": "board/mpilot-h753",
                "board_profile": "mcu",
            },
            "applicability": {
                "vehicle_family": "single_stage_tactical",
                "stabilization_mode": "fin",
                "target_profile": "mcu",
            },
        }
    )


def _mpilot_imu_preflight_configuration() -> hardware_configurations.HardwareConfigurationV2:
    """Return the canonical full immutable mPilot board-preflight set."""

    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    return hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )


@pytest.fixture()
def isolated_mpilot_authority_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        hardware_configurations,
        "_DB_PATH",
        tmp_path / "hardware-configurations.db",
    )
    monkeypatch.setattr(hardware_configurations, "_DB_INITIALIZED", False)
    monkeypatch.setattr(
        hardware_configurations,
        "_MATERIALIZATION_ROOT",
        tmp_path / "materialized",
    )
    with hardware_configurations._LOCK:
        hardware_configurations._STORE.clear()
    hardware_configurations._ensure_db()
    yield
    with hardware_configurations._LOCK:
        hardware_configurations._STORE.clear()
    monkeypatch.setattr(hardware_configurations, "_DB_INITIALIZED", False)


def test_mpilot_board_crosses_the_live_catalog_api_with_truth_status() -> None:
    app = FastAPI()
    app.include_router(hardware_catalog_v2.router)
    response = TestClient(app).get("/api/hardware/catalog")

    assert response.status_code == 200, response.text
    board = next(row for row in response.json()["boards"] if row["id"] == "board/mpilot-h753")
    assert board["profile"] == "mcu"
    assert board["physical_validation_level"] == "pcb_fabricated"
    assert (
        board["physical_validation_evidence"]
        == "docs/validation/mpilot-h753/board_bench_2026-07-19.md"
    )
    assert board["runtime_status"] == "available"
    assert board["unavailable_reason"] is None
    assert any(endpoint_id.endswith("/servo_command") for endpoint_id in board["endpoint_ids"])
    assert any(endpoint_id.endswith("/gps_redundant") for endpoint_id in board["endpoint_ids"])
    endpoints = {
        row["id"]: row
        for row in response.json()["endpoints"]
        if row["board_id"] == "board/mpilot-h753"
    }
    assert endpoints["endpoint/mpilot-h753/imu_primary"]["binding_domain"] == ("onboard")
    assert endpoints["endpoint/mpilot-h753/power_monitor_pm1"]["binding_domain"] == "onboard"
    assert endpoints["endpoint/mpilot-h753/baro"]["address_or_node"] == "0x76"
    assert endpoints["endpoint/mpilot-h753/power_monitor_pm1"]["address_or_node"] == "0x41"
    assert endpoints["endpoint/mpilot-h753/power_monitor_pm2"]["address_or_node"] == "0x41"
    assert endpoints["endpoint/mpilot-h753/imu_redundant_0"]["pin_aliases"] == [
        "CS=PI9"
    ]
    assert endpoints["endpoint/mpilot-h753/config_fram"]["pin_aliases"] == [
        "CS=PG7"
    ]
    assert endpoints["endpoint/mpilot-h753/power_monitor_pm1"]["pin_aliases"] == [
        "INA228 @0x41"
    ]
    assert endpoints["endpoint/mpilot-h753/power_monitor_pm2"]["pin_aliases"] == [
        "INA228 @0x41"
    ]
    assert endpoints["endpoint/mpilot-h753/gps_primary"]["binding_domain"] == ("installation")
    assert endpoints["endpoint/mpilot-h753/servo_command"]["required_peer_endpoint_ids"] == [
        "endpoint/mpilot-h753/servo_feedback"
    ]
    assert endpoints["endpoint/mpilot-h753/servo"]["runtime_status"] == "available"
    assert endpoints["endpoint/mpilot-h753/servo"]["transport"] == "pwm"
    assert endpoints["endpoint/mpilot-h753/servo"]["bus_instance"] == "USART6:PX4IO:P9"
    assert endpoints["endpoint/mpilot-h753/servo"]["pin_aliases"] == ["P9 IO_CH1..6"]
    assert endpoints["endpoint/mpilot-h753/servo"]["bandwidth_hz"] == 400.0
    assert endpoints["endpoint/mpilot-h753/servo"]["compatible_item_ids"] == [
        "component/fin-actuator-pwm-dshot"
    ]
    assert endpoints["endpoint/mpilot-h753/servo_can"]["runtime_status"] == "available"
    assert endpoints["endpoint/mpilot-h753/servo_can"]["transport"] == "can"
    assert endpoints["endpoint/mpilot-h753/servo_can"]["bus_instance"] == "FDCAN1"
    assert endpoints["endpoint/mpilot-h753/servo_can"]["compatible_item_ids"] == [
        "component/fin-actuator-xqpower-can"
    ]
    assert endpoints["endpoint/mpilot-h753/gps_redundant"]["address_or_node"] == "125"
    assert endpoints["endpoint/mpilot-h753/telemetry"]["runtime_status"] == ("available")
    seeker = endpoints["endpoint/mpilot-h753/seeker"]
    assert seeker["runtime_status"] == "available"
    assert seeker["binding_domain"] == "installation"
    assert seeker["transport"] == "uart"
    assert seeker["bus_instance"] == "UART8"
    assert seeker["pin_aliases"] == ["PE0 RX/PE1 TX AF8; P6 GPS2; 3.3 V TTL"]
    assert seeker["bandwidth_hz"] == 50.0
    assert seeker["compatible_item_ids"] == ["component/seeker-gimbal-ir-serial"]
    assert endpoints["endpoint/mpilot-h753/ethernet"]["role"] == "board-bus"
    assert endpoints["endpoint/mpilot-h753/ethernet"]["binding_domain"] != "installation"
    assert endpoints["endpoint/mpilot-h753/ethernet"]["runtime_status"] == "available"
    assert endpoints["endpoint/mpilot-h753/ethernet"]["driver_id"] == ("driver/drivers_eth_lan8742")
    assert endpoints["endpoint/mpilot-h753/config_eeprom"]["binding_domain"] == "unspecified"
    assert endpoints["endpoint/mpilot-h753/config_eeprom"]["runtime_status"] == "unavailable"


def test_flight_create_projects_only_fixed_mpilot_devices_automatically(
    isolated_mpilot_authority_store: None,
) -> None:
    record = hardware_configurations.create_hardware_configuration(
        hardware_configurations.HardwareConfigurationCreate(
            configuration=_mpilot_board_only_configuration()
        ),
        response=Response(),
        actor="operator",
    )
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    onboard_endpoint_ids = {
        endpoint.id
        for endpoint in catalog.endpoints
        if endpoint.board_id == "board/mpilot-h753" and endpoint.binding_domain == "onboard"
    }
    authored_endpoint_ids = {
        assignment.board_endpoint_id for assignment in record.configuration.assignments
    }

    assert authored_endpoint_ids == onboard_endpoint_ids
    assert len(record.configuration.components) == len(onboard_endpoint_ids) == 8
    assert all(
        component.instance_id.startswith("onboard-")
        for component in record.configuration.components
    )
    assert {component.role for component in record.configuration.components} == {
        "imu",
        "baro",
        "mag",
        "power-monitor",
        "storage",
    }
    assert len(record.configuration.power.rails) == 8
    assert len(record.configuration.power.known_loads) == 8
    loads_by_instance = {
        load.component_instance_id: load
        for load in record.configuration.power.known_loads
    }
    for instance_id in ("onboard-imu_primary", "onboard-imu_redundant_0"):
        assert loads_by_instance[instance_id].current_max_a == pytest.approx(0.25)
        assert loads_by_instance[instance_id].evidence_basis == "engineering_limit"
    verdict = hardware_configurations.validate_configuration_record(record)
    worst_case_nodes = {
        finding.node_id
        for finding in verdict.findings
        if finding.code == "component-power-worst-case-unproven"
    }
    assert "onboard-imu_primary" not in worst_case_nodes
    assert "onboard-imu_redundant_0" not in worst_case_nodes
    assert not {
        "gps",
        "radio",
        "seeker",
        "fin-actuator",
    } & {component.role for component in record.configuration.components}


def test_mpilot_board_preflight_auto_projects_only_implemented_probes_without_battery(
    isolated_mpilot_authority_store: None,
) -> None:
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    record = hardware_configurations.create_hardware_configuration(
        hardware_configurations.HardwareConfigurationCreate(
            configuration=hardware_configurations.HardwareConfigurationV2.model_validate(
                payload
            )
        ),
        response=Response(),
        actor="operator",
    )

    assert {
        assignment.board_endpoint_id
        for assignment in record.configuration.assignments
    } == {
        "endpoint/mpilot-h753/imu_primary",
        "endpoint/mpilot-h753/imu_redundant_0",
        "endpoint/mpilot-h753/imu_redundant_1",
        "endpoint/mpilot-h753/mag",
        "endpoint/mpilot-h753/baro",
        "endpoint/mpilot-h753/power_monitor_pm1",
        "endpoint/mpilot-h753/power_monitor_pm2",
        "endpoint/mpilot-h753/config_fram",
    }
    assert {component.role for component in record.configuration.components} == {
        "imu",
        "mag",
        "baro",
        "power-monitor",
        "storage",
    }
    assert record.configuration.power.battery_instance_id is None
    assert hardware_configurations.validate_configuration_record(record).ok is True


def test_preflight_safety_request_rejects_any_unconfirmed_interlock() -> None:
    with pytest.raises(ValidationError):
        hardware_configurations.HardwarePreflightFlashRequest.model_validate(
            {
                "expected_build_audit_id": "build-1",
                "safety": {
                    "board_only_connected": True,
                    "actuator_power_isolated": True,
                    "pyro_power_isolated": False,
                    "current_limited_supply_enabled": True,
                    "swd_wiring_verified": True,
                },
            }
        )


def _attach_fixture_preflight_build(
    record: hardware_configurations.HardwareConfigurationRecord,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> hardware_configurations.HardwareConfigurationRecord:
    from m13_py.server import hw_build

    artifact = b"mpilot-h753-preflight-fixture"
    artifact_sha256 = hashlib.sha256(artifact).hexdigest()
    build_id = "mpilot-preflight-build-1"
    build_dir = tmp_path / "builds" / build_id
    build_dir.mkdir(parents=True)
    (build_dir / "firmware.bin").write_bytes(artifact)
    monkeypatch.setattr(hw_build, "BUILDS_DIR", tmp_path / "builds")
    binding = hardware_configurations.HardwareBuildBinding(
        audit_id=build_id,
        configuration_id=record.configuration_id,
        version=record.version,
        configuration_hash=record.configuration_hash,
        topology_fingerprint=record.topology_fingerprint,
        catalog_snapshot_sha256=record.catalog_snapshot_sha256,
        materialization_hash="3" * 64,
        artifact_sha256=artifact_sha256,
        artifact_signature_b64="fixture-signature",
        artifact_url="/fixture/firmware.bin",
        artifact_role="hardware_preflight",
        compiler="arm-none-eabi-gcc fixture",
        mcu_profile="stm32h753",
        elf_sha256="4" * 64,
        elf_path=str(build_dir / "firmware.elf"),
        map_sha256="5" * 64,
        map_path=str(build_dir / "firmware.map"),
        hardware_config_source_sha256="6" * 64,
        built_at=datetime.now(timezone.utc),
    )
    with hardware_configurations._LOCK:
        current = hardware_configurations._get_record_locked(record.configuration_id)
        candidate = current.model_copy(deep=True)
        candidate.build_result = binding
        hardware_configurations._persist_record(candidate)
        hardware_configurations._STORE[record.configuration_id] = candidate
    return candidate


def _fixture_preflight_capture(
    record: hardware_configurations.HardwareConfigurationRecord,
) -> dict[str, object]:
    assert record.build_result is not None
    plan = hardware_configurations.project_probe_plan(record)
    components = {
        component.instance_id: component for component in record.configuration.components
    }
    return {
        "producer": {
            "kind": "hal",
            "implementation_id": "mpilot-h753-swd-mailbox-v2",
            "device_identity": (
                "stm32h75x-dev:0x450-rev:0x1000-cortex-m7:0xc27-"
                "uid:00112233445566778899aabb"
            ),
            "sample_count": 1,
        },
        "payload": {
            "kind": "hardware_preflight",
            "configuration_id": record.configuration_id,
            "configuration_version": record.version,
            "topology_fingerprint": record.topology_fingerprint,
            "probe_channel_ids": plan.channel_ids,
            "configuration_purpose": "hardware_preflight",
            "measurement_source": "physical_sensor_bus",
            "board_id": "board/mpilot-h753",
            "configuration_hash": record.configuration_hash,
            "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
            "build_audit_id": record.build_result.audit_id,
            "artifact_role": "hardware_preflight",
            "artifact_sha256": record.build_result.artifact_sha256,
            "elf_sha256": record.build_result.elf_sha256,
            "materialization_hash": record.build_result.materialization_hash,
            "hardware_config_source_sha256": (
                record.build_result.hardware_config_source_sha256
            ),
            "boot_id": "swd-report-sha256:" + "7" * 64,
            "processor_identity": (
                "stm32h75x-dev:0x450-rev:0x1000-cortex-m7:0xc27-"
                "uid:00112233445566778899aabb"
            ),
            "target_overall_status": 1,
            "memory_self_test_passed": True,
            "peripheral_bringup_status": 0,
            "devices": [
                {
                    "component_instance_id": assignment.component_instance_id,
                    "catalog_id": components[assignment.component_instance_id].catalog_id,
                    "endpoint_id": assignment.board_endpoint_id,
                    "driver_id": assignment.driver_id,
                    "device_identity": f"physical-{assignment.component_instance_id}",
                    "status": "ready",
                    "fault_code": "none",
                    "probe_attempt_count": 1,
                    "sample_count": 1,
                }
                for assignment in sorted(
                    record.configuration.assignments,
                    key=lambda row: (
                        row.component_instance_id,
                        row.board_endpoint_id,
                        row.driver_id,
                    ),
                )
            ],
        },
        "measured_at": datetime.now(timezone.utc),
    }


def test_preflight_flash_endpoint_persists_exact_readback_and_boot_evidence(
    isolated_mpilot_authority_store: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service, mpilot_preflight_swd

    monkeypatch.setattr(hardware_configurations, "_resolve_upstream", lambda _identity: None)
    monkeypatch.setattr(
        hardware_configurations,
        "_require_upstream_hardware_applicability",
        lambda _record: None,
    )
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    record = hardware_configurations.create_hardware_configuration(
        hardware_configurations.HardwareConfigurationCreate(
            configuration=hardware_configurations.HardwareConfigurationV2.model_validate(
                payload
            )
        ),
        response=Response(),
        actor="operator",
    )
    verdict = hardware_configurations.validate_hardware_configuration(
        record.configuration_id,
        Response(),
        if_match="1",
        actor="operator",
    )
    assert verdict.ok is True
    current = _attach_fixture_preflight_build(record, tmp_path, monkeypatch)
    assert current.build_result is not None

    monkeypatch.setattr(
        hardware_configurations,
        "verify_hardware_configuration_authority",
        lambda _record, *, require_configuration_signature: None,
    )
    physical_calls: list[dict[str, object]] = []

    def flash(**kwargs: object) -> dict[str, object]:
        physical_calls.append(dict(kwargs))
        return {
            "tool": "st-flash",
            "flash_address": "0x08000000",
            "bytes_written": len(b"mpilot-h753-preflight-fixture"),
            "artifact_sha256": current.build_result.artifact_sha256,
            "readback_sha256": current.build_result.artifact_sha256,
            "device_identity": (
                "stm32h75x-dev:0x450-rev:0x1000-cortex-m7:0xc27-"
                "uid:00112233445566778899aabb"
            ),
        }

    monkeypatch.setattr(mpilot_preflight_swd, "flash_physical_preflight", flash)
    monkeypatch.setattr(bridge_service, "has_mpilot_preflight_swd", lambda: True)
    monkeypatch.setattr(
        bridge_service,
        "capture_real_hal_evidence",
        lambda **_kwargs: _fixture_preflight_capture(current),
    )
    audit_events: list[dict[str, object]] = []

    def audit(**kwargs: object) -> SimpleNamespace:
        audit_events.append(dict(kwargs))
        return SimpleNamespace(id=f"preflight-flash-{len(audit_events)}")

    monkeypatch.setattr(
        hardware_configurations,
        "_append_preflight_flash_audit",
        audit,
    )
    safety = hardware_configurations.HardwarePreflightSafetyAcknowledgements(
        board_only_connected=True,
        actuator_power_isolated=True,
        pyro_power_isolated=True,
        current_limited_supply_enabled=True,
        swd_wiring_verified=True,
    )
    response = Response()
    result = hardware_configurations.flash_hardware_preflight(
        current.configuration_id,
        hardware_configurations.HardwarePreflightFlashRequest(
            expected_build_audit_id=current.build_result.audit_id,
            safety=safety,
        ),
        response,
        if_match="1",
        actor="operator",
    )

    assert response.headers["etag"] == '"1"'
    assert result.artifact_sha256 == result.readback_sha256
    assert result.device_identity.endswith("uid:00112233445566778899aabb")
    assert result.evidence.passed is True
    assert result.evidence.payload.kind == "hardware_preflight"
    assert len(physical_calls) == 1
    assert [event["state"] for event in audit_events] == ["attempted", "succeeded"]
    assert hardware_configurations.list_hardware_evidence(
        current.configuration_id,
        actor="operator",
    ) == [result.evidence]

    with pytest.raises(HTTPException) as caught:
        hardware_configurations.flash_hardware_preflight(
            current.configuration_id,
            hardware_configurations.HardwarePreflightFlashRequest(
                expected_build_audit_id="foreign-build",
                safety=safety,
            ),
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert len(physical_calls) == 1


def test_mpilot_component_selection_is_bound_by_backend_to_complete_ac160_fabric(
    isolated_mpilot_authority_store: None,
    tmp_path: Path,
) -> None:
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    created = hardware_configurations.create_hardware_configuration(
        hardware_configurations.HardwareConfigurationCreate(
            configuration=(hardware_configurations.HardwareConfigurationV2.model_validate(payload))
        ),
        response=Response(),
        actor="operator",
    )

    patched = hardware_configurations.patch_hardware_configuration(
        created.configuration_id,
        hardware_configurations.HardwareConfigurationPatch(
            components=[
                hardware_configurations.HardwareComponentInstance(
                    instance_id="fin-actuator-primary",
                    catalog_id="component/fin-actuator-ac160",
                    role="fin-actuator",
                )
            ]
        ),
        Response(),
        if_match='"1"',
        actor="operator",
    )

    assignments = {
        assignment.board_endpoint_id: assignment for assignment in patched.configuration.assignments
    }
    assert {
        endpoint_id
        for endpoint_id, assignment in assignments.items()
        if assignment.component_instance_id == "fin-actuator-primary"
    } == {
        "endpoint/mpilot-h753/servo_command",
        "endpoint/mpilot-h753/servo_feedback",
    }
    actuator_assignments = [
        assignment
        for assignment in assignments.values()
        if assignment.component_instance_id == "fin-actuator-primary"
    ]
    assert {assignment.driver_id for assignment in actuator_assignments} == {
        "driver/drivers_actuator_ac160_uart"
    }
    assert {assignment.application_protocol_id for assignment in actuator_assignments} == {
        "protocol/ac160-rs232-v1"
    }
    topology = hardware_configurations.project_topology(patched)
    assert {edge.endpoint_id for edge in topology.edges if edge.kind == "control"} == {
        "endpoint/mpilot-h753/servo_command",
        "endpoint/mpilot-h753/servo_feedback",
    }
    materialized = hardware_materializer.materialize_hardware_configuration(
        {
            "configuration_id": patched.configuration_id,
            "version": patched.version,
            "configuration": patched.configuration.model_dump(mode="json"),
        },
        patched.catalog_snapshot_sha256,
        tmp_path / "ac160-backend-fabric",
    )
    manifest = materialized.manifest_path.read_text(encoding="utf-8")
    assert "endpoint/mpilot-h753/servo_command" in manifest
    assert "endpoint/mpilot-h753/servo_feedback" in manifest
    assert "driver/drivers_actuator_ac160_uart" in manifest


@pytest.mark.parametrize(
    (
        "instance_id",
        "component_id",
        "role",
        "expected_endpoint_ids",
        "expected_voltage_v",
        "expected_current_a",
        "expected_basis",
    ),
    [
        (
            "fin-actuator-1",
            "component/fin-actuator-ac160",
            "fin-actuator",
            {
                "endpoint/mpilot-h753/servo_command",
                "endpoint/mpilot-h753/servo_feedback",
            },
            28.0,
            1.43,
            "manufacturer_maximum",
        ),
        (
            "gps-1",
            "component/gps-ubx",
            "gps",
            {"endpoint/mpilot-h753/gps_primary"},
            5.0,
            1.0,
            "engineering_limit",
        ),
        (
            "radio-1",
            "component/radio-rfd900x",
            "radio",
            {"endpoint/mpilot-h753/telemetry"},
            5.0,
            1.0,
            "manufacturer_peak",
        ),
    ],
)
def test_mpilot_external_runtime_path_projects_source_backed_power_automatically(
    instance_id: str,
    component_id: str,
    role: str,
    expected_endpoint_ids: set[str],
    expected_voltage_v: float,
    expected_current_a: float,
    expected_basis: str,
) -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "battery-1",
            "catalog_id": "component/battery-li-ion-6s-3500",
            "role": "battery",
            "redundancy_group": None,
        },
        {
            "instance_id": instance_id,
            "catalog_id": component_id,
            "role": role,
            "redundancy_group": None,
        },
    ]
    payload["assignments"] = []
    payload["power"] = {
        "battery_instance_id": None,
        "rails": [],
        "known_loads": [],
    }

    projected = hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )

    assignments = [
        assignment
        for assignment in projected.assignments
        if assignment.component_instance_id == instance_id
    ]
    assert {assignment.board_endpoint_id for assignment in assignments} == (expected_endpoint_ids)
    assert {assignment.power_rail_id for assignment in assignments} == {f"rail/{instance_id}"}
    assert projected.power.battery_instance_id == "battery-1"
    rail = next(
        rail for rail in projected.power.rails if rail.rail_id == f"rail/{instance_id}"
    )
    assert rail.rail_id == f"rail/{instance_id}"
    assert rail.nominal_voltage_v == pytest.approx(expected_voltage_v)
    assert rail.current_limit_a == pytest.approx(expected_current_a)
    assert rail.source_instance_id == "battery-1"
    load = next(
        load
        for load in projected.power.known_loads
        if load.component_instance_id == instance_id
    )
    assert load.component_instance_id == instance_id
    assert load.rail_id == rail.rail_id
    assert load.current_max_a == pytest.approx(expected_current_a)
    assert load.evidence_basis == expected_basis


def test_mpilot_gps_connector_limit_closes_worst_case_power_automatically(
    isolated_mpilot_authority_store: None,
) -> None:
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "battery-1",
            "catalog_id": "component/battery-li-ion-6s-3500",
            "role": "battery",
            "redundancy_group": None,
        },
        {
            "instance_id": "gps-1",
            "catalog_id": "component/gps-ubx",
            "role": "gps",
            "redundancy_group": None,
        },
    ]
    record = hardware_configurations.create_hardware_configuration(
        hardware_configurations.HardwareConfigurationCreate(
            configuration=hardware_configurations.HardwareConfigurationV2.model_validate(payload)
        ),
        response=Response(),
        actor="operator",
    )

    verdict = hardware_configurations.validate_configuration_record(record)
    gps_findings = {finding.code for finding in verdict.findings if finding.node_id == "gps-1"}
    assert "component-power-worst-case-unproven" not in gps_findings
    assert "component-power-rail-missing" not in gps_findings
    assert "component-power-load-missing" not in gps_findings
    gps_load = next(
        load
        for load in record.configuration.power.known_loads
        if load.component_instance_id == "gps-1"
    )
    assert gps_load.current_max_a == pytest.approx(1.0)
    assert gps_load.evidence_basis == "engineering_limit"


def test_mpilot_gps_endpoint_retains_sourced_connector_power_envelope() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    endpoint = next(
        item for item in catalog.endpoints if item.id == "endpoint/mpilot-h753/gps_primary"
    )

    assert endpoint.power_supply_voltage_v == pytest.approx(5.0)
    assert endpoint.power_current_limit_a == pytest.approx(1.0)
    assert endpoint.power_limit_kind == "connector_protection"
    assert endpoint.power_limit_source == (
        "docs/validation/mpilot-h753/catalog_sources_2026-08-02.md"
    )


@pytest.mark.parametrize(
    ("endpoint_id", "expected_component_id"),
    [
        ("endpoint/mpilot-h753/imu_primary", "component/imu-lins688bf"),
        ("endpoint/mpilot-h753/imu_redundant_0", "component/imu-icm45686"),
    ],
)
def test_mpilot_imu_endpoint_retains_reference_design_rail_allocation(
    endpoint_id: str,
    expected_component_id: str,
) -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    endpoint = next(item for item in catalog.endpoints if item.id == endpoint_id)

    assert endpoint.compatible_item_ids == [expected_component_id]
    assert endpoint.power_supply_voltage_v == pytest.approx(3.3)
    assert endpoint.power_current_limit_a == pytest.approx(0.25)
    assert endpoint.power_limit_kind == "reference_design_regulator_capacity"
    assert endpoint.power_limit_source == (
        "docs/validation/mpilot-h753/catalog_sources_2026-08-02.md"
    )


def test_mpilot_gps_projection_upgrades_its_legacy_typical_auto_load() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "battery-1",
            "catalog_id": "component/battery-li-ion-6s-3500",
            "role": "battery",
            "redundancy_group": None,
        },
        {
            "instance_id": "gps-1",
            "catalog_id": "component/gps-ubx",
            "role": "gps",
            "redundancy_group": None,
        },
    ]
    projected = hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    ).model_dump(mode="json")
    gps_rail = next(
        rail for rail in projected["power"]["rails"] if rail["rail_id"] == "rail/gps-1"
    )
    gps_load = next(
        load
        for load in projected["power"]["known_loads"]
        if load["component_instance_id"] == "gps-1"
    )
    gps_rail["current_limit_a"] = 0.25
    gps_load["current_max_a"] = 0.25
    gps_load["evidence_basis"] = "manufacturer_typical"

    upgraded = hardware_configurations._configuration_with_catalog_power_projection(
        projected,
        catalog.model_dump(mode="json"),
    )

    upgraded_rail = next(
        rail for rail in upgraded.power.rails if rail.rail_id == "rail/gps-1"
    )
    upgraded_load = next(
        load
        for load in upgraded.power.known_loads
        if load.component_instance_id == "gps-1"
    )
    assert upgraded_rail.current_limit_a == pytest.approx(1.0)
    assert upgraded_load.current_max_a == pytest.approx(1.0)
    assert upgraded_load.evidence_basis == "engineering_limit"


def test_mpilot_missing_external_power_facts_are_not_fabricated() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "battery-1",
            "catalog_id": "component/battery-li-ion-6s-3500",
            "role": "battery",
            "redundancy_group": None,
        },
        {
            "instance_id": "pyro-1",
            "catalog_id": "component/pyro-l431-fuze",
            "role": "pyro",
            "redundancy_group": None,
        },
    ]

    projected = hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )

    pyro_assignment = next(
        assignment
        for assignment in projected.assignments
        if assignment.component_instance_id == "pyro-1"
    )
    assert pyro_assignment.power_rail_id is None
    assert all(rail.rail_id != "rail/pyro-1" for rail in projected.power.rails)
    assert all(
        load.component_instance_id != "pyro-1"
        for load in projected.power.known_loads
    )


def test_mpilot_power_projection_preserves_operator_authored_limits_and_loads() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "battery-1",
            "catalog_id": "component/battery-li-ion-6s-3500",
            "role": "battery",
            "redundancy_group": None,
        },
        {
            "instance_id": "fin-actuator-1",
            "catalog_id": "component/fin-actuator-ac160",
            "role": "fin-actuator",
            "redundancy_group": None,
        },
    ]
    payload["assignments"] = [
        {
            "component_instance_id": "fin-actuator-1",
            "board_endpoint_id": "endpoint/mpilot-h753/servo_command",
            "transport": "uart",
            "bus_instance": "UART4",
            "address_or_node": None,
            "application_protocol_id": "protocol/ac160-rs232-v1",
            "driver_id": "driver/drivers_actuator_ac160_uart",
            "power_rail_id": "rail/operator-actuator-28v",
            "connector_id": "authored-connector",
            "pin_aliases": ["authored-pin"],
        }
    ]
    payload["power"] = {
        "battery_instance_id": "battery-1",
        "rails": [
            {
                "rail_id": "rail/operator-actuator-28v",
                "nominal_voltage_v": 28.0,
                "current_limit_a": 9.0,
                "source_instance_id": "battery-1",
            }
        ],
        "known_loads": [
            {
                "component_instance_id": "fin-actuator-1",
                "rail_id": "rail/operator-actuator-28v",
                "current_max_a": 2.0,
                "evidence_basis": "engineering_limit",
            }
        ],
    }

    projected = hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )

    actuator_assignments = [
        assignment
        for assignment in projected.assignments
        if assignment.component_instance_id == "fin-actuator-1"
    ]
    assert len(actuator_assignments) == 2
    assert {assignment.power_rail_id for assignment in actuator_assignments} == {
        "rail/operator-actuator-28v"
    }
    assert projected.power.rails[0].current_limit_a == pytest.approx(9.0)
    assert projected.power.known_loads[0].current_max_a == pytest.approx(2.0)
    assert projected.power.known_loads[0].evidence_basis == "engineering_limit"


@pytest.mark.parametrize(
    (
        "component_id",
        "endpoint_id",
        "transport",
        "bus_instance",
        "protocol_id",
        "driver_id",
    ),
    [
        (
            "component/fin-actuator-pwm-dshot",
            "endpoint/mpilot-h753/servo",
            "pwm",
            "USART6:PX4IO:P9",
            "protocol/dshot",
            "driver/drivers_servo_pwm_dshot",
        ),
        (
            "component/fin-actuator-xqpower-can",
            "endpoint/mpilot-h753/servo_can",
            "can",
            "FDCAN1",
            "protocol/xqpower-canopen",
            "driver/drivers_servo_xqpower_can",
        ),
    ],
)
def test_mpilot_external_servo_selection_materializes_the_physical_runtime_path(
    isolated_mpilot_authority_store: None,
    tmp_path: Path,
    component_id: str,
    endpoint_id: str,
    transport: str,
    bus_instance: str,
    protocol_id: str,
    driver_id: str,
) -> None:
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    created = hardware_configurations.create_hardware_configuration(
        hardware_configurations.HardwareConfigurationCreate(
            configuration=hardware_configurations.HardwareConfigurationV2.model_validate(payload)
        ),
        response=Response(),
        actor="operator",
    )

    patched = hardware_configurations.patch_hardware_configuration(
        created.configuration_id,
        hardware_configurations.HardwareConfigurationPatch(
            components=[
                hardware_configurations.HardwareComponentInstance(
                    instance_id="fin-actuator-primary",
                    catalog_id=component_id,
                    role="fin-actuator",
                )
            ]
        ),
        Response(),
        if_match='"1"',
        actor="operator",
    )

    assignment = next(
        row
        for row in patched.configuration.assignments
        if row.component_instance_id == "fin-actuator-primary"
    )
    assert assignment.board_endpoint_id == endpoint_id
    assert assignment.transport == transport
    assert assignment.bus_instance == bus_instance
    assert assignment.application_protocol_id == protocol_id
    assert assignment.driver_id == driver_id

    materialized = hardware_materializer.materialize_hardware_configuration(
        {
            "configuration_id": patched.configuration_id,
            "version": patched.version,
            "configuration": patched.configuration.model_dump(mode="json"),
        },
        patched.catalog_snapshot_sha256,
        tmp_path / component_id.rsplit("/", 1)[-1],
    )
    manifest = materialized.manifest_path.read_text(encoding="utf-8")
    assert endpoint_id in manifest
    assert driver_id in manifest
    assert protocol_id in manifest


def test_mpilot_backend_replaces_ui_transport_details_with_bsp_authority() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "fin-actuator-primary",
            "catalog_id": "component/fin-actuator-ac160",
            "role": "fin-actuator",
            "redundancy_group": None,
        }
    ]
    payload["assignments"] = [
        {
            "component_instance_id": "fin-actuator-primary",
            "board_endpoint_id": "endpoint/mpilot-h753/servo_command",
            "transport": "spi",
            "bus_instance": "UI_IS_NOT_AUTHORITY",
            "address_or_node": "0x7f",
            "application_protocol_id": None,
            "driver_id": "driver/ui-is-not-authority",
            "power_rail_id": None,
            "connector_id": "ui-connector",
            "pin_aliases": ["ui-pin"],
        }
    ]

    projected = hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )
    assignments = {assignment.board_endpoint_id: assignment for assignment in projected.assignments}

    assert {
        endpoint_id
        for endpoint_id, assignment in assignments.items()
        if assignment.component_instance_id == "fin-actuator-primary"
    } == {
        "endpoint/mpilot-h753/servo_command",
        "endpoint/mpilot-h753/servo_feedback",
    }
    command = assignments["endpoint/mpilot-h753/servo_command"]
    assert command.transport == "uart"
    assert command.bus_instance == "UART4"
    assert command.address_or_node is None
    assert command.application_protocol_id == "protocol/ac160-rs232-v1"
    assert command.driver_id == "driver/drivers_actuator_ac160_uart"
    assert command.connector_id is None
    assert command.pin_aliases == ["AC160 command bus"]


def test_mpilot_backend_projects_serial_ir_seeker_to_exact_uart8_tuple() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "seeker-primary",
            "catalog_id": "component/seeker-gimbal-ir-serial",
            "role": "seeker",
            "redundancy_group": None,
        }
    ]
    payload["assignments"] = []

    projected = hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )
    assignment = next(
        row for row in projected.assignments if row.component_instance_id == "seeker-primary"
    )

    assert assignment.board_endpoint_id == "endpoint/mpilot-h753/seeker"
    assert assignment.transport == "uart"
    assert assignment.bus_instance == "UART8"
    assert assignment.application_protocol_id == ("protocol/gimbal-ir-framed-serial")
    assert assignment.driver_id == "driver/drivers_seeker_serial"
    assert assignment.pin_aliases == ["PE0 RX/PE1 TX AF8; P6 GPS2; 3.3 V TTL"]


def test_rpi_camera_v3_is_not_misrepresented_as_direct_mpilot_hardware() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    camera = next(row for row in catalog.components if row.id == "component/seeker-rpi-camera-v3")
    mpilot_endpoints = [
        endpoint for endpoint in catalog.endpoints if endpoint.board_id == "board/mpilot-h753"
    ]

    assert camera.runtime_status == "unavailable"
    assert camera.stats["runtime_target"] == "linux_companion"
    assert camera.stats["direct_mcu_connection"] == "unsupported"
    assert all(camera.id not in endpoint.compatible_item_ids for endpoint in mpilot_endpoints)


def test_rebind_upgrades_a_stale_board_only_record_with_fixed_devices(
    isolated_mpilot_authority_store: None,
) -> None:
    stale_catalog_hash = "7" * 64
    stamped, configuration_hash, topology_fingerprint = (
        hardware_configurations._stamp_configuration(
            _mpilot_board_only_configuration(),
            stale_catalog_hash,
            configuration_id="stale-mpilot-board-only",
            version=1,
        )
    )
    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    stale = hardware_configurations.HardwareConfigurationRecord(
        configuration_id="stale-mpilot-board-only",
        owner_actor="operator",
        version=1,
        configuration=stamped,
        configuration_hash=configuration_hash,
        topology_fingerprint=topology_fingerprint,
        catalog_snapshot_sha256=stale_catalog_hash,
        created_at=now,
        updated_at=now,
    )
    with hardware_configurations._LOCK:
        hardware_configurations._persist_record(stale)
        hardware_configurations._STORE[stale.configuration_id] = stale

    rebound = hardware_configurations.rebind_hardware_configuration(
        stale.configuration_id,
        stale.configuration.identity,
        response=Response(),
        if_match='"1"',
        actor="operator",
    )

    assert rebound.version == 2
    assert rebound.catalog_snapshot_sha256 == (
        hardware_catalog_v2.load_hardware_catalog_v2().snapshot_sha256
    )
    assert len(rebound.configuration.components) == 8
    assert len(rebound.configuration.assignments) == 8
    assert all(
        assignment.board_endpoint_id.startswith("endpoint/mpilot-h753/")
        for assignment in rebound.configuration.assignments
    )


def test_mpilot_board_only_draft_is_saveable_but_validation_and_materialization_fail_closed(
    tmp_path: Path,
) -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    configuration_id = "mpilot-board-only"
    configuration, configuration_hash, topology_fingerprint = (
        hardware_configurations._stamp_configuration(
            _mpilot_board_only_configuration(),
            catalog.snapshot_sha256,
            configuration_id=configuration_id,
            version=1,
        )
    )
    now = datetime(2026, 7, 28, tzinfo=timezone.utc)
    record = hardware_configurations.HardwareConfigurationRecord(
        configuration_id=configuration_id,
        owner_actor="catalog-integration-test",
        version=1,
        configuration=configuration,
        configuration_hash=configuration_hash,
        topology_fingerprint=topology_fingerprint,
        catalog_snapshot_sha256=catalog.snapshot_sha256,
        created_at=now,
        updated_at=now,
    )

    verdict = hardware_configurations.validate_configuration_record(record)
    assert verdict.ok is False
    codes = {finding.code for finding in verdict.findings}
    assert "board-unavailable" not in codes
    assert "zero-runtime-channels" in codes
    assert "onboard-device-missing" in codes

    snapshot = {
        "schema_version": 2,
        "configuration_id": configuration_id,
        "version": 1,
        **configuration.model_dump(mode="json"),
    }
    with pytest.raises(
        hardware_materializer.HardwareMaterializationError,
        match="runtime assignment",
    ):
        hardware_materializer.materialize_hardware_configuration(
            snapshot,
            catalog.snapshot_sha256,
            tmp_path / "materialized",
        )


def test_mpilot_full_immutable_set_validates_and_materializes_only_as_preflight(
    tmp_path: Path,
) -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    configuration_id = "mpilot-imu-preflight"
    configuration, configuration_hash, topology_fingerprint = (
        hardware_configurations._stamp_configuration(
            _mpilot_imu_preflight_configuration(),
            catalog.snapshot_sha256,
            configuration_id=configuration_id,
            version=1,
        )
    )
    now = datetime(2026, 7, 28, tzinfo=timezone.utc)
    record = hardware_configurations.HardwareConfigurationRecord(
        configuration_id=configuration_id,
        owner_actor="catalog-integration-test",
        version=1,
        configuration=configuration,
        configuration_hash=configuration_hash,
        topology_fingerprint=topology_fingerprint,
        catalog_snapshot_sha256=catalog.snapshot_sha256,
        created_at=now,
        updated_at=now,
    )

    verdict = hardware_configurations.validate_configuration_record(record)
    assert verdict.ok is True
    assert verdict.findings == []

    snapshot = {
        "schema_version": 2,
        "configuration_id": configuration_id,
        "version": 1,
        **configuration.model_dump(mode="json"),
    }
    result = hardware_materializer.materialize_hardware_configuration(
        snapshot,
        catalog.snapshot_sha256,
        tmp_path / "materialized",
    )
    manifest = result.manifest_path.read_text(encoding="ascii")
    source = result.source_path.read_text(encoding="ascii")
    cmake = result.cmake_path.read_text(encoding="ascii")
    assert '"configuration_purpose":"hardware_preflight"' in manifest
    assert '"endpoint/mpilot-h753/imu_primary"' in manifest
    assert '"endpoint/mpilot-h753/imu_redundant_0"' in manifest
    assert '"endpoint/mpilot-h753/imu_redundant_1"' in manifest
    assert '"endpoint/mpilot-h753/mag"' in manifest
    assert '"endpoint/mpilot-h753/baro"' in manifest
    assert '"endpoint/mpilot-h753/power_monitor_pm1"' in manifest
    assert '"endpoint/mpilot-h753/power_monitor_pm2"' in manifest
    assert '"endpoint/mpilot-h753/config_fram"' in manifest
    assert '"driver/drivers_imu_lins688bf"' in manifest
    assert '"driver/drivers_imu_iim42652"' in manifest
    assert '"hardware_preflight"' in source
    assert ('set(JIHAD_HARDWARE_CONFIGURATION_PURPOSE\n    "hardware_preflight"') in cmake


def test_mpilot_primary_gps_endpoint_offers_navdata_and_ubx_without_claiming_hil() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    endpoint = next(
        row for row in catalog.endpoints if row.id == "endpoint/mpilot-h753/gps_primary"
    )
    driver = next(row for row in catalog.drivers if row.id == "driver/drivers_gps_navdata160")
    ubx_driver = next(row for row in catalog.drivers if row.id == "driver/drivers_gps_ublox")
    protocol = next(row for row in catalog.protocols if row.id == "protocol/navdata160")
    ubx_protocol = next(row for row in catalog.protocols if row.id == "protocol/ubx")

    assert endpoint.runtime_status == "available"
    assert endpoint.bus_instance == "UART5"
    assert endpoint.transport == "uart"
    assert endpoint.driver_id == "driver/drivers_gps_navdata160"
    assert endpoint.compatible_driver_ids == [
        "driver/drivers_gps_navdata160",
        "driver/drivers_gps_ublox",
    ]
    assert endpoint.compatible_item_ids == [
        "component/gps-navdata160",
        "component/gps-ubx",
    ]
    assert endpoint.compatible_protocol_ids == [
        "protocol/navdata160",
        "protocol/ubx",
    ]
    assert driver.runtime_status == "available"
    assert driver.protocol_ids == ["protocol/navdata160"]
    assert ubx_driver.runtime_status == "available"
    assert endpoint.id in ubx_driver.endpoint_ids
    assert ubx_driver.component_ids == ["component/gps-ubx"]
    assert ubx_driver.protocol_ids == ["protocol/ubx"]
    assert protocol.runtime_status == "available"
    assert protocol.driver_ids == ["driver/drivers_gps_navdata160"]
    assert ubx_protocol.runtime_status == "available"
    assert "driver/drivers_gps_ublox" in ubx_protocol.driver_ids

    board = next(row for row in catalog.boards if row.id == "board/mpilot-h753")
    assert board.runtime_status == "available"
    assert board.physical_validation_level == "pcb_fabricated"


def test_mpilot_backend_projects_holybro_f9p_to_the_ubx_uart5_tuple() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_board_only_configuration().model_dump(mode="json")
    payload["configuration_purpose"] = "hardware_preflight"
    payload["components"] = [
        {
            "instance_id": "gps-f9p",
            "catalog_id": "component/gps-ubx",
            "role": "gps",
            "redundancy_group": None,
        }
    ]
    payload["assignments"] = []

    projected = hardware_configurations._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )
    assignment = next(
        row for row in projected.assignments if row.component_instance_id == "gps-f9p"
    )

    assert assignment.board_endpoint_id == "endpoint/mpilot-h753/gps_primary"
    assert assignment.transport == "uart"
    assert assignment.bus_instance == "UART5"
    assert assignment.driver_id == "driver/drivers_gps_ublox"
    assert assignment.application_protocol_id == "protocol/ubx"
    assert assignment.pin_aliases == ["board UART connector"]


def test_mpilot_canonical_candidate_preserves_exact_rc06_runtime_tuples() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    board = next(row for row in catalog.boards if row.id == "board/mpilot-h753")
    candidate, reasons = hardware_catalog_v2._derive_catalog_configuration_candidate(
        board_id=board.id,
        profile=board.profile,
        dal_target=board.dal_target,
        components=catalog.components,
        endpoints=catalog.endpoints,
        drivers=catalog.drivers,
    )
    assert candidate is not None, reasons
    assignments = {
        row["board_endpoint_id"]: (
            row["driver_id"],
            row["bus_instance"],
            row["address_or_node"],
            row["application_protocol_id"],
        )
        for row in candidate["assignments"]
    }
    assert assignments["endpoint/mpilot-h753/baro"] == (
        "driver/drivers_baro_bmp388",
        "I2C2",
        "0x76",
        None,
    )
    assert assignments["endpoint/mpilot-h753/power_monitor_pm1"] == (
        "driver/drivers_power_ina228",
        "I2C1",
        "0x41",
        None,
    )
    assert assignments["endpoint/mpilot-h753/power_monitor_pm2"] == (
        "driver/drivers_power_ina228",
        "I2C2",
        "0x41",
        None,
    )
    assert assignments["endpoint/mpilot-h753/gps_primary"] == (
        "driver/drivers_gps_navdata160",
        "UART5",
        None,
        "protocol/navdata160",
    )
    assert assignments["endpoint/mpilot-h753/telemetry"] == (
        "driver/drivers_uart_telemetry",
        "UART5",
        None,
        "protocol/rfd900x-transparent-uart",
    )


def test_mpilot_fixed_ina228_strap_rejects_pixhawk_address() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    board = next(row for row in catalog.boards if row.id == "board/mpilot-h753")
    candidate, reasons = hardware_catalog_v2._derive_catalog_configuration_candidate(
        board_id=board.id,
        profile=board.profile,
        dal_target=board.dal_target,
        components=catalog.components,
        endpoints=catalog.endpoints,
        drivers=catalog.drivers,
    )
    assert candidate is not None, reasons
    for assignment in candidate["assignments"]:
        if assignment["board_endpoint_id"].endswith("/power_monitor_pm1"):
            assignment["address_or_node"] = "0x40"
            break
    configuration_id = "mpilot-wrong-ina228-strap"
    configuration, configuration_hash, topology_fingerprint = (
        hardware_configurations._stamp_configuration(
            hardware_configurations.HardwareConfigurationV2.model_validate(candidate),
            catalog.snapshot_sha256,
            configuration_id=configuration_id,
            version=1,
        )
    )
    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    record = hardware_configurations.HardwareConfigurationRecord(
        configuration_id=configuration_id,
        owner_actor="catalog-integration-test",
        version=1,
        configuration=configuration,
        configuration_hash=configuration_hash,
        topology_fingerprint=topology_fingerprint,
        catalog_snapshot_sha256=catalog.snapshot_sha256,
        created_at=now,
        updated_at=now,
    )
    verdict = hardware_configurations.validate_configuration_record(record)
    assert "endpoint-address-source-mismatch" in {finding.code for finding in verdict.findings}


def test_mpilot_preflight_full_set_covers_every_soldered_device() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    configuration_id = "mpilot-preflight-fixed-subset"
    configuration, configuration_hash, topology_fingerprint = (
        hardware_configurations._stamp_configuration(
            _mpilot_imu_preflight_configuration(),
            catalog.snapshot_sha256,
            configuration_id=configuration_id,
            version=1,
        )
    )
    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    record = hardware_configurations.HardwareConfigurationRecord(
        configuration_id=configuration_id,
        owner_actor="catalog-integration-test",
        version=1,
        configuration=configuration,
        configuration_hash=configuration_hash,
        topology_fingerprint=topology_fingerprint,
        catalog_snapshot_sha256=catalog.snapshot_sha256,
        created_at=now,
        updated_at=now,
    )

    verdict = hardware_configurations.validate_configuration_record(record)
    assert "onboard-device-missing" not in {finding.code for finding in verdict.findings}
    assert len(record.configuration.assignments) == 8


def test_mpilot_ac160_half_fabric_is_rejected_even_for_preflight() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    payload = _mpilot_imu_preflight_configuration().model_dump(mode="json")
    actuator_rail_id = payload["power"]["rails"][0]["rail_id"]
    payload["components"].append(
        {
            "instance_id": "fin-actuator-primary",
            "catalog_id": "component/fin-actuator-ac160",
            "role": "fin-actuator",
            "redundancy_group": None,
        }
    )
    payload["assignments"].append(
        {
            "component_instance_id": "fin-actuator-primary",
            "board_endpoint_id": "endpoint/mpilot-h753/servo_command",
            "transport": "uart",
            "bus_instance": "UART4",
            "address_or_node": None,
            "application_protocol_id": "protocol/ac160-rs232-v1",
            "driver_id": "driver/drivers_actuator_ac160_uart",
            "power_rail_id": actuator_rail_id,
            "connector_id": None,
            "pin_aliases": ["AC160 command bus"],
        }
    )
    payload["power"]["known_loads"].append(
        {
            "component_instance_id": "fin-actuator-primary",
            "rail_id": actuator_rail_id,
            "current_max_a": 1.0,
        }
    )
    configuration_id = "mpilot-preflight-ac160-half-fabric"
    configuration, configuration_hash, topology_fingerprint = (
        hardware_configurations._stamp_configuration(
            hardware_configurations.HardwareConfigurationV2.model_validate(payload),
            catalog.snapshot_sha256,
            configuration_id=configuration_id,
            version=1,
        )
    )
    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    record = hardware_configurations.HardwareConfigurationRecord(
        configuration_id=configuration_id,
        owner_actor="catalog-integration-test",
        version=1,
        configuration=configuration,
        configuration_hash=configuration_hash,
        topology_fingerprint=topology_fingerprint,
        catalog_snapshot_sha256=catalog.snapshot_sha256,
        created_at=now,
        updated_at=now,
    )

    verdict = hardware_configurations.validate_configuration_record(record)
    assert "endpoint-fabric-incomplete" in {finding.code for finding in verdict.findings}


def test_board_component_id_projects_mpilot_firmware_inputs_a_b_a(
    tmp_path: Path,
) -> None:
    """Prove the Stage 6 board identity changes the board-owned runtime input."""

    catalog_record = hardware_catalog_v2.load_hardware_catalog_v2()
    catalog = catalog_record.model_dump(mode="json")
    template = _mpilot_board_only_configuration().model_dump(mode="json")

    def project(board_id: str) -> hardware_configurations.HardwareConfigurationV2:
        payload = {
            **template,
            "board": {
                **template["board"],
                "component_id": board_id,
            },
        }
        return hardware_configurations._configuration_with_fixed_board_devices(
            payload,
            catalog,
        )

    def mpilot_assignment_count(
        configuration: hardware_configurations.HardwareConfigurationV2,
    ) -> int:
        return sum(
            assignment.board_endpoint_id.startswith("endpoint/mpilot-h753/")
            for assignment in configuration.assignments
        )

    baseline_configuration = project("board/pixhawk-6x")
    perturbed_configuration = project("board/mpilot-h753")
    reset_configuration = project("board/pixhawk-6x")

    baseline = mpilot_assignment_count(baseline_configuration)
    perturbed = mpilot_assignment_count(perturbed_configuration)
    reset = mpilot_assignment_count(reset_configuration)
    observable_unit = "dimensionless"
    observable_frame = "not_applicable"

    assert baseline_configuration.board.component_id == "board/pixhawk-6x"
    assert perturbed_configuration.board.component_id == "board/mpilot-h753"
    assert reset_configuration == baseline_configuration
    assert reset == baseline
    assert perturbed > baseline
    assert perturbed - baseline == 8
    assert observable_unit == "dimensionless"
    assert observable_frame == "not_applicable"

    configuration_id = "mpilot-board-selection-proof"
    configuration, _, _ = hardware_configurations._stamp_configuration(
        perturbed_configuration,
        catalog_record.snapshot_sha256,
        configuration_id=configuration_id,
        version=1,
    )
    materialized = hardware_materializer.materialize_hardware_configuration(
        {
            "configuration_id": configuration_id,
            "version": 1,
            "configuration": configuration.model_dump(mode="json"),
        },
        catalog_record.snapshot_sha256,
        tmp_path / "mpilot-board-selection",
    )
    manifest = materialized.manifest_path.read_text(encoding="utf-8")
    generated_source = materialized.source_path.read_text(encoding="utf-8")
    assert '"board_component_id":"board/mpilot-h753"' in manifest
    assert '"board/mpilot-h753"' in generated_source
    assert "endpoint/mpilot-h753/imu_primary" in generated_source
