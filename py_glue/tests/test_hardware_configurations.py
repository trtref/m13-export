"""HardwareConfigurationV2 durability, OCC, topology, and authority tests."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from fastapi import FastAPI, HTTPException, Response

from m13_py.server import hardware_configurations as hc


CATALOG_HASH = "a" * 64


def _catalog() -> dict:
    return {
        "schema_version": 2,
        "snapshot_sha256": CATALOG_HASH,
        "boards": [
            {
                "component_id": "board/pixhawk-6x",
                "board_profile": "mcu",
                "dal_target": "B",
                "runtime_status": "available",
            }
        ],
        "endpoints": [
            {
                "endpoint_id": "endpoint/pixhawk-6x/imu_primary",
                "board_id": "board/pixhawk-6x",
                "transports": ["i2c"],
                "bus_instance": "I2C1",
                "role": "imu",
                "pin_aliases": ["SCL", "SDA"],
                "driver_id": "driver/drivers_imu_bmi088",
                "compatible_item_ids": ["component/imu-bmi088"],
                "compatible_protocol_ids": [],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 1000.0,
                "capacity": 1,
                "data_ready_mode": "dedicated",
                "data_ready_pin_aliases": ["IMU1_DRDY"],
                "runtime_status": "available",
            },
            {
                "endpoint_id": "endpoint/pixhawk-6x/imu_secondary",
                "board_id": "board/pixhawk-6x",
                "transports": ["i2c"],
                "bus_instance": "I2C2",
                "role": "imu",
                "pin_aliases": ["SCL2", "SDA2"],
                "driver_id": "driver/drivers_imu_bmi088",
                "compatible_item_ids": ["component/imu-bmi088"],
                "compatible_protocol_ids": [],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 1000.0,
                "capacity": 1,
                "data_ready_mode": "dedicated",
                "data_ready_pin_aliases": ["IMU2_DRDY"],
                "runtime_status": "available",
            },
            {
                "endpoint_id": "endpoint/pixhawk-6x/gps_primary",
                "board_id": "board/pixhawk-6x",
                "transports": ["uart"],
                "bus_instance": "UART4",
                "role": "gps",
                "pin_aliases": ["TX4", "RX4"],
                "driver_id": "driver/drivers_gps_ubx",
                "compatible_item_ids": ["component/gps-ubx"],
                "compatible_protocol_ids": ["protocol/ubx"],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 10.0,
                "capacity": 1,
                "data_ready_mode": "not_applicable",
                "data_ready_pin_aliases": [],
                "runtime_status": "available",
            },
            {
                "endpoint_id": "endpoint/pixhawk-6x/power_monitor",
                "board_id": "board/pixhawk-6x",
                "transports": ["i2c"],
                "bus_instance": "I2C3",
                "role": "power-monitor",
                "pin_aliases": ["SCL3", "SDA3"],
                "driver_id": "driver/drivers_power_ina226",
                "compatible_item_ids": ["component/power-monitor-ina226"],
                "compatible_protocol_ids": [],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 100.0,
                "capacity": 1,
                "data_ready_mode": "not_applicable",
                "data_ready_pin_aliases": [],
                "runtime_status": "available",
            },
            {
                "endpoint_id": "endpoint/pixhawk-6x/radio_primary",
                "board_id": "board/pixhawk-6x",
                "transports": ["uart"],
                "bus_instance": "UART7",
                "role": "radio",
                "pin_aliases": ["TX7", "RX7"],
                "driver_id": "driver/drivers_radio_rfd900x",
                "compatible_item_ids": ["component/radio-rfd900x"],
                "compatible_protocol_ids": [],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 57600.0,
                "capacity": 1,
                "data_ready_mode": "not_applicable",
                "data_ready_pin_aliases": [],
                "runtime_status": "available",
            },
            {
                "endpoint_id": "endpoint/pixhawk-6x/fin_actuator_1",
                "board_id": "board/pixhawk-6x",
                "transports": ["pwm"],
                "bus_instance": "TIM1_CH1",
                "role": "fin-actuator",
                "pin_aliases": ["PWM1"],
                "driver_id": "driver/drivers_actuator_pwm",
                "compatible_item_ids": ["component/servo-x8"],
                "compatible_protocol_ids": [],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 400.0,
                "capacity": 1,
                "data_ready_mode": "not_applicable",
                "data_ready_pin_aliases": [],
                "runtime_status": "available",
            },
        ],
        "components": [
            {
                "component_id": "component/imu-bmi088",
                "category": "imu",
                "stats": {"voltage_v": 3.3},
                "runtime_status": "available",
            },
            {
                "component_id": "component/gps-ubx",
                "category": "gps",
                "stats": {"voltage_v": 3.3},
                "runtime_status": "available",
            },
            {
                "component_id": "component/battery-lipo",
                "category": "battery",
                "stats": {"voltage_v": 14.8},
                "runtime_status": "available",
            },
            {
                "component_id": "component/power-monitor-ina226",
                "category": "power-monitor",
                "stats": {"voltage_v": 3.3},
                "runtime_status": "available",
            },
            {
                "component_id": "component/radio-rfd900x",
                "category": "radio",
                "stats": {"voltage_v": 3.3},
                "runtime_status": "available",
            },
            {
                "component_id": "component/servo-x8",
                "category": "fin-actuator",
                "stats": {"voltage_v": 3.3},
                "runtime_status": "available",
            },
        ],
        "drivers": [
            {
                "driver_id": "driver/drivers_imu_bmi088",
                "applicable_profiles": ["mcu"],
                "endpoint_ids": [
                    "endpoint/pixhawk-6x/imu_primary",
                    "endpoint/pixhawk-6x/imu_secondary",
                ],
                "component_ids": ["component/imu-bmi088"],
                "protocol_ids": [],
                "implementation_paths": ["embedded/drivers/imu/bmi088"],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 1000.0,
                "runtime_status": "available",
            },
            {
                "driver_id": "driver/drivers_gps_ubx",
                "applicable_profiles": ["mcu"],
                "endpoint_ids": ["endpoint/pixhawk-6x/gps_primary"],
                "component_ids": ["component/gps-ubx"],
                "protocol_ids": ["protocol/ubx"],
                "implementation_paths": ["embedded/drivers/gps/ubx"],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 10.0,
                "runtime_status": "available",
            },
            {
                "driver_id": "driver/drivers_power_ina226",
                "applicable_profiles": ["mcu"],
                "endpoint_ids": ["endpoint/pixhawk-6x/power_monitor"],
                "component_ids": ["component/power-monitor-ina226"],
                "protocol_ids": [],
                "implementation_paths": ["embedded/drivers/power/ina226"],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 100.0,
                "runtime_status": "available",
            },
            {
                "driver_id": "driver/drivers_radio_rfd900x",
                "applicable_profiles": ["mcu"],
                "endpoint_ids": ["endpoint/pixhawk-6x/radio_primary"],
                "component_ids": ["component/radio-rfd900x"],
                "protocol_ids": [],
                "implementation_paths": ["embedded/drivers/radio/rfd900x"],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 57600.0,
                "runtime_status": "available",
            },
            {
                "driver_id": "driver/drivers_actuator_pwm",
                "applicable_profiles": ["mcu"],
                "endpoint_ids": ["endpoint/pixhawk-6x/fin_actuator_1"],
                "component_ids": ["component/servo-x8"],
                "protocol_ids": [],
                "implementation_paths": ["embedded/drivers/actuator/pwm"],
                "electrical_level_v": 3.3,
                "bandwidth_hz": 400.0,
                "runtime_status": "available",
            },
        ],
        "protocols": [
            {
                "protocol_id": "protocol/ubx",
                "transports": ["uart"],
                "dal_target": "B",
                "applicable_profiles": ["mcu"],
                "driver_ids": ["driver/drivers_gps_ubx"],
                "implementation_path": "embedded/drivers/gps/ubx/ubx_driver.cpp",
                "runtime_status": "available",
            }
        ],
    }


def _configuration(
    *,
    address: str = "0x68",
    driver: str = "driver/drivers_imu_bmi088",
    purpose: hc.ConfigurationPurpose = "flight",
) -> hc.HardwareConfigurationV2:
    return hc.HardwareConfigurationV2.model_validate(
        {
            "schema_version": 2,
            "configuration_purpose": purpose,
            "identity": {
                "vehicle_id": "vehicle-1",
                "vehicle_signed_hash": "1" * 64,
            },
            "board": {
                "component_id": "board/pixhawk-6x",
                "board_profile": "mcu",
            },
            "components": [
                {
                    "instance_id": "imu-primary",
                    "catalog_id": "component/imu-bmi088",
                    "role": "imu",
                    "redundancy_group": "nav-a",
                },
                {
                    "instance_id": "imu-secondary",
                    "catalog_id": "component/imu-bmi088",
                    "role": "imu",
                    "redundancy_group": "nav-a",
                },
                {
                    "instance_id": "gps-primary",
                    "catalog_id": "component/gps-ubx",
                    "role": "gps",
                },
                {
                    "instance_id": "battery-main",
                    "catalog_id": "component/battery-lipo",
                    "role": "battery",
                },
                {
                    "instance_id": "power-monitor",
                    "catalog_id": "component/power-monitor-ina226",
                    "role": "power-monitor",
                },
                {
                    "instance_id": "radio-primary",
                    "catalog_id": "component/radio-rfd900x",
                    "role": "radio",
                },
                {
                    "instance_id": "fin-actuator-1",
                    "catalog_id": "component/servo-x8",
                    "role": "fin-actuator",
                },
            ],
            "assignments": [
                {
                    "component_instance_id": "imu-primary",
                    "board_endpoint_id": "endpoint/pixhawk-6x/imu_primary",
                    "transport": "i2c",
                    "bus_instance": "I2C1",
                    "address_or_node": address,
                    "application_protocol_id": None,
                    "driver_id": driver,
                    "power_rail_id": "rail/avionics-3v3",
                    "connector_id": None,
                    "pin_aliases": ["SCL", "SDA"],
                },
                {
                    "component_instance_id": "imu-secondary",
                    "board_endpoint_id": "endpoint/pixhawk-6x/imu_secondary",
                    "transport": "i2c",
                    "bus_instance": "I2C2",
                    "address_or_node": "0x69",
                    "application_protocol_id": None,
                    "driver_id": "driver/drivers_imu_bmi088",
                    "power_rail_id": "rail/avionics-3v3",
                    "connector_id": None,
                    "pin_aliases": ["SCL2", "SDA2"],
                },
                {
                    "component_instance_id": "gps-primary",
                    "board_endpoint_id": "endpoint/pixhawk-6x/gps_primary",
                    "transport": "uart",
                    "bus_instance": "UART4",
                    "address_or_node": None,
                    "application_protocol_id": None,
                    "driver_id": "driver/drivers_gps_ubx",
                    "power_rail_id": "rail/avionics-3v3",
                    "connector_id": None,
                    "pin_aliases": ["TX4", "RX4"],
                },
                {
                    "component_instance_id": "power-monitor",
                    "board_endpoint_id": "endpoint/pixhawk-6x/power_monitor",
                    "transport": "i2c",
                    "bus_instance": "I2C3",
                    "address_or_node": "0x40",
                    "application_protocol_id": None,
                    "driver_id": "driver/drivers_power_ina226",
                    "power_rail_id": "rail/avionics-3v3",
                    "connector_id": None,
                    "pin_aliases": ["SCL3", "SDA3"],
                },
                {
                    "component_instance_id": "radio-primary",
                    "board_endpoint_id": "endpoint/pixhawk-6x/radio_primary",
                    "transport": "uart",
                    "bus_instance": "UART7",
                    "address_or_node": None,
                    "application_protocol_id": None,
                    "driver_id": "driver/drivers_radio_rfd900x",
                    "power_rail_id": "rail/avionics-3v3",
                    "connector_id": None,
                    "pin_aliases": ["TX7", "RX7"],
                },
                {
                    "component_instance_id": "fin-actuator-1",
                    "board_endpoint_id": "endpoint/pixhawk-6x/fin_actuator_1",
                    "transport": "pwm",
                    "bus_instance": "TIM1_CH1",
                    "address_or_node": None,
                    "application_protocol_id": None,
                    "driver_id": "driver/drivers_actuator_pwm",
                    "power_rail_id": "rail/avionics-3v3",
                    "connector_id": None,
                    "pin_aliases": ["PWM1"],
                },
            ],
            "power": {
                "battery_instance_id": "battery-main",
                "rails": [
                    {
                        "rail_id": "rail/avionics-3v3",
                        "nominal_voltage_v": 3.3,
                        "current_limit_a": 2.0,
                        "source_instance_id": "battery-main",
                    }
                ],
                "known_loads": [
                    {
                        "component_instance_id": "imu-primary",
                        "rail_id": "rail/avionics-3v3",
                        "current_max_a": 0.02,
                    },
                    {
                        "component_instance_id": "imu-secondary",
                        "rail_id": "rail/avionics-3v3",
                        "current_max_a": 0.02,
                    },
                    {
                        "component_instance_id": "gps-primary",
                        "rail_id": "rail/avionics-3v3",
                        "current_max_a": 0.05,
                    },
                    {
                        "component_instance_id": "power-monitor",
                        "rail_id": "rail/avionics-3v3",
                        "current_max_a": 0.01,
                    },
                    {
                        "component_instance_id": "radio-primary",
                        "rail_id": "rail/avionics-3v3",
                        "current_max_a": 0.2,
                    },
                    {
                        "component_instance_id": "fin-actuator-1",
                        "rail_id": "rail/avionics-3v3",
                        "current_max_a": 0.5,
                    },
                ],
            },
            "applicability": {
                "vehicle_family": "single_stage_tactical",
                "stabilization_mode": "fin",
                "target_profile": "mcu",
            },
        }
    )


def _real_hal_capture_body(
    record: hc.HardwareConfigurationRecord,
    kind: hc.EvidenceKind,
) -> dict:
    """Return one complete typed target-HAL capture for the authored topology."""

    measured_at = hc._utc_now()
    plan = hc.project_probe_plan(record)
    payload: dict = {
        "schema_version": 1,
        "kind": kind,
        "configuration_id": record.configuration_id,
        "configuration_version": record.version,
        "topology_fingerprint": record.topology_fingerprint,
        "probe_channel_ids": list(plan.channel_ids),
    }

    if kind == "inventory":
        sample_count = 8
        payload["devices"] = [
            {
                "component_instance_id": component.instance_id,
                "catalog_id": component.catalog_id,
                "device_identity": f"fixture-{component.instance_id}",
                "health": "healthy",
                "sample_count": sample_count,
            }
            for component in record.configuration.components
        ]
    elif kind == "wiring":
        sample_count = 8
        payload["channels"] = [
            {
                "channel_id": channel.channel_id,
                "channel_kind": channel.kind,
                "continuity_ok": True,
                "readback_ok": True,
                "sample_count": sample_count,
            }
            for channel in plan.channels
        ]
    elif kind == "calibration":
        sample_count = 32
        sensors_by_role = {
            "imu": ("accel", "gyro"),
            "mag": ("mag",),
            "pitot": ("pitot",),
            "baro": ("baro",),
        }
        rows = []
        for component in record.configuration.components:
            channel_ids = [
                channel.channel_id
                for channel in plan.channels
                if channel.kind == "data"
                and channel.target_node_id == component.instance_id
            ]
            for sensor_id in sensors_by_role.get(component.role, ()):
                vector = sensor_id in {"accel", "gyro", "mag"}
                rows.append(
                    {
                        "componentInstanceId": component.instance_id,
                        "sensorId": sensor_id,
                        "channelIds": channel_ids,
                        "source": "hardware",
                        "fittedAt": measured_at,
                        "sampleCount": sample_count,
                        "residualRms": 1.0e-4,
                        "bias": [0.0, 0.0, 0.0] if vector else 0.0,
                        "scale": [1.0, 1.0, 1.0] if vector else 1.0,
                        **({} if vector else {"zeroOffset": 0.0}),
                    }
                )
        payload["calibrations"] = rows
    elif kind == "actuator":
        sample_count = 16
        payload["channels"] = [
            {
                "channel_id": channel.channel_id,
                "command_normalized": 0.5,
                "feedback_normalized": 0.49,
                "settled": True,
                "sample_count": sample_count,
            }
            for channel in plan.channels
            if channel.kind == "control"
        ]
    elif kind == "power":
        sample_count = 32
        payload["rails"] = [
            {
                "rail_id": rail.rail_id,
                "nominal_voltage_v": rail.nominal_voltage_v,
                "current_limit_a": rail.current_limit_a,
                "measured_voltage_v": rail.nominal_voltage_v,
                "measured_current_a": sum(
                    load.current_max_a
                    for load in record.configuration.power.known_loads
                    if load.rail_id == rail.rail_id
                ),
                "sample_count": sample_count,
            }
            for rail in record.configuration.power.rails
        ]
    elif kind == "comms":
        sample_count = 100
        radio_instances = {
            component.instance_id
            for component in record.configuration.components
            if component.role == "radio"
        }
        payload["channels"] = [
            {
                "channel_id": channel.channel_id,
                "transmitted_frames": 100,
                "received_frames": 100,
                "crc_errors": 0,
                "timeout_count": 0,
                "max_round_trip_ms": 5.0,
                "sample_count": sample_count,
            }
            for channel in plan.channels
            if channel.kind == "data" and channel.target_node_id in radio_instances
        ]
    else:
        assert kind == "hardware_preflight"
        assert record.build_result is not None
        sample_count = 4
        components = {
            component.instance_id: component
            for component in record.configuration.components
        }
        payload.update(
            {
                "configuration_purpose": "hardware_preflight",
                "measurement_source": "physical_sensor_bus",
                "board_id": record.configuration.board.component_id,
                "configuration_hash": record.configuration_hash,
                "catalog_snapshot_sha256": record.catalog_snapshot_sha256,
                "build_audit_id": record.build_result.audit_id,
                "artifact_role": record.build_result.artifact_role,
                "artifact_sha256": record.build_result.artifact_sha256,
                "elf_sha256": record.build_result.elf_sha256,
                "materialization_hash": record.build_result.materialization_hash,
                "hardware_config_source_sha256": (
                    record.build_result.hardware_config_source_sha256
                ),
                "boot_id": "fixture-target-boot-0001",
                "processor_identity": "fixture-board-serial",
                "target_overall_status": 1,
                "memory_self_test_passed": True,
                "peripheral_bringup_status": 0,
                "devices": [
                    {
                        "component_instance_id": assignment.component_instance_id,
                        "catalog_id": components[
                            assignment.component_instance_id
                        ].catalog_id,
                        "endpoint_id": assignment.board_endpoint_id,
                        "driver_id": assignment.driver_id,
                        "device_identity": (
                            f"physical-{assignment.component_instance_id}"
                        ),
                        "status": "ready",
                        "fault_code": "none",
                        "probe_attempt_count": 1,
                        "sample_count": sample_count,
                    }
                    for assignment in record.configuration.assignments
                ],
            }
        )

    return {
        "producer": {
            "kind": "hal",
            "implementation_id": "fixture-device-hal",
            "device_identity": "fixture-board-serial",
            "sample_count": sample_count,
        },
        "payload": payload,
        "measured_at": measured_at,
    }


@pytest.fixture()
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from m13_py.server import bridge_service

    db_path = tmp_path / "hardware-configurations.db"
    monkeypatch.setattr(hc, "_DB_PATH", db_path)
    monkeypatch.setattr(hc, "_DB_INITIALIZED", False)
    monkeypatch.setattr(hc, "_MATERIALIZATION_ROOT", tmp_path / "materialized")
    monkeypatch.setattr(hc, "_catalog_payload", _catalog)
    monkeypatch.setattr(hc, "_resolve_upstream", lambda _identity: None)
    monkeypatch.setattr(
        hc,
        "_require_upstream_hardware_applicability",
        lambda _record: None,
    )
    monkeypatch.setattr(bridge_service, "has_real_hal_evidence", lambda: True)
    monkeypatch.setattr(
        bridge_service,
        "has_mpilot_preflight_swd",
        lambda: True,
    )
    monkeypatch.setattr(
        bridge_service,
        "capture_real_hal_evidence",
        lambda **kwargs: _real_hal_capture_body(
            hc.read_hardware_configuration(kwargs["configuration_id"]),
            kwargs["kind"],
        ),
    )
    with hc._LOCK:
        hc._STORE.clear()
    hc._ensure_db()
    yield db_path
    with hc._LOCK:
        hc._STORE.clear()
    monkeypatch.setattr(hc, "_DB_INITIALIZED", False)


def _create() -> tuple[hc.HardwareConfigurationRecord, Response]:
    response = Response()
    record = hc.create_hardware_configuration(
        hc.HardwareConfigurationCreate(configuration=_configuration()),
        response,
        actor="operator",
    )
    return record, response


def _create_preflight() -> tuple[hc.HardwareConfigurationRecord, Response]:
    response = Response()
    record = hc.create_hardware_configuration(
        hc.HardwareConfigurationCreate(
            configuration=_configuration(purpose="hardware_preflight")
        ),
        response,
        actor="operator",
    )
    return record, response


def test_create_returns_etag_and_server_owned_hashes(isolated_store: Path) -> None:
    record, response = _create()
    assert response.headers["etag"] == '"1"'
    assert record.version == 1
    assert record.catalog_snapshot_sha256 == CATALOG_HASH
    assert len(record.configuration_hash) == 64
    assert len(record.topology_fingerprint) == 64
    assert record.configuration.validation is not None
    assert record.configuration.validation.topology_fingerprint == record.topology_fingerprint


def test_create_rejects_values_firmware_materializer_cannot_encode(
    isolated_store: Path,
) -> None:
    configuration = _configuration().model_copy(deep=True)
    configuration.components[0].role = "primary imu"
    with pytest.raises(HTTPException) as caught:
        hc.create_hardware_configuration(
            hc.HardwareConfigurationCreate(configuration=configuration),
            Response(),
            actor="operator",
        )
    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "hardware_configuration_not_materializable"


def test_record_survives_simulated_restart_bit_exact(isolated_store: Path) -> None:
    record, _ = _create()
    before = record.model_dump(mode="json")
    hc._simulate_restart_for_tests()
    response = Response()
    after = hc.get_hardware_configuration(
        record.configuration_id,
        response,
        actor="operator",
    )
    assert after.model_dump(mode="json") == before
    assert response.headers["etag"] == '"1"'


def test_public_read_returns_an_isolated_durable_copy(isolated_store: Path) -> None:
    record, _ = _create()
    first = hc.read_hardware_configuration(record.configuration_id)
    first.owner_actor = "mutated-only-in-caller"
    second = hc.read_hardware_configuration(record.configuration_id)
    assert second.owner_actor == "operator"


def test_patch_requires_exact_occ_version_and_invalidates_verdict(isolated_store: Path) -> None:
    record, _ = _create()
    response = Response()
    verdict = hc.validate_hardware_configuration(
        record.configuration_id,
        response,
        if_match='"1"',
        actor="operator",
    )
    assert verdict.ok is True

    patched = hc.patch_hardware_configuration(
        record.configuration_id,
        hc.HardwareConfigurationPatch(
            assignments=_configuration(address="0x69").assignments,
        ),
        Response(),
        if_match="1",
        actor="operator",
    )
    assert patched.version == 2
    assert patched.validation_result is None
    assert patched.build_result is None
    assert patched.topology_fingerprint != record.topology_fingerprint

    for stale in ("1", "3"):
        with pytest.raises(HTTPException) as caught:
            hc.patch_hardware_configuration(
                record.configuration_id,
                hc.HardwareConfigurationPatch(assignments=_configuration().assignments),
                Response(),
                if_match=stale,
                actor="operator",
            )
        assert caught.value.status_code == 409
        assert caught.value.detail["reason"] == "configuration_version_conflict"


def test_topology_is_deterministic_and_contains_exact_authored_channels(
    isolated_store: Path,
) -> None:
    record, _ = _create()
    first = hc.project_topology(record)
    second = hc.project_topology(record.model_copy(deep=True))
    probe_plan = hc.project_probe_plan(record)
    assert first.model_dump() == second.model_dump()
    data_edges = [edge for edge in first.edges if edge.kind == "data"]
    assert len(data_edges) == 5
    primary = next(
        edge
        for edge in data_edges
        if edge.endpoint_id == "endpoint/pixhawk-6x/imu_primary"
    )
    assert primary.address_or_node == "0x68"
    assert primary.driver_id == "driver/drivers_imu_bmi088"
    assert {edge.kind for edge in first.edges} == {"data", "power", "control"}
    assert any(
        edge.source_node_id == "battery-main"
        and edge.target_node_id == "rail/avionics-3v3"
        for edge in first.edges
    )
    assert probe_plan.configuration_hash == record.configuration_hash
    assert probe_plan.topology_fingerprint == first.topology_fingerprint
    assert probe_plan.channel_ids == [edge.edge_id for edge in first.edges]
    assert [channel.model_dump() for channel in probe_plan.channels] == [
        {
            "channel_id": edge.edge_id,
            "kind": edge.kind,
            "source_node_id": edge.source_node_id,
            "target_node_id": edge.target_node_id,
            "endpoint_id": edge.endpoint_id,
            "transport": edge.transport,
            "bus_instance": edge.bus_instance,
            "address_or_node": edge.address_or_node,
            "application_protocol_id": edge.application_protocol_id,
            "driver_id": edge.driver_id,
            "connector_id": edge.connector_id,
            "pin_aliases": edge.pin_aliases,
        }
        for edge in first.edges
    ]

    patched = hc.patch_hardware_configuration(
        record.configuration_id,
        hc.HardwareConfigurationPatch(
            assignments=_configuration(address="0x69").assignments,
        ),
        Response(),
        if_match="1",
        actor="operator",
    )
    changed = hc.project_probe_plan(patched)
    assert changed.topology_fingerprint != probe_plan.topology_fingerprint
    assert changed.channel_ids != probe_plan.channel_ids


def test_each_authored_battery_must_source_a_physical_rail(
    isolated_store: Path,
) -> None:
    record, _ = _create()
    primary = next(
        item for item in record.configuration.components if item.role == "battery"
    )
    backup = primary.model_copy(update={"instance_id": "battery-backup"})
    record.configuration.components.append(backup)

    disconnected = hc.validate_configuration_record(record)
    assert any(
        finding.code == "battery-source-unused"
        and finding.node_id == "battery-backup"
        for finding in disconnected.findings
    )

    record.configuration.power.rails.append(
        hc.HardwarePowerRail(
            rail_id="rail/backup-input",
            nominal_voltage_v=8.4,
            current_limit_a=5.0,
            source_instance_id="battery-backup",
        )
    )
    connected = hc.validate_configuration_record(record)
    assert not any(
        finding.code == "battery-source-unused"
        and finding.node_id == "battery-backup"
        for finding in connected.findings
    )
    topology = hc.project_topology(record)
    assert any(
        edge.kind == "power"
        and edge.source_node_id == "battery-backup"
        and edge.target_node_id == "rail/backup-input"
        for edge in topology.edges
    )


def test_validation_rejects_unknown_runtime_driver(isolated_store: Path) -> None:
    configuration = _configuration(driver="driver/does-not-exist")
    response = Response()
    record = hc.create_hardware_configuration(
        hc.HardwareConfigurationCreate(configuration=configuration),
        response,
        actor="operator",
    )
    verdict = hc.validate_configuration_record(record)
    assert verdict.ok is False
    assert "unknown-driver" in {finding.code for finding in verdict.findings}


def test_board_only_configuration_is_never_signable(isolated_store: Path) -> None:
    empty = hc.HardwareConfigurationV2.model_validate(
        {
            "schema_version": 2,
            "identity": _configuration().identity.model_dump(mode="json"),
            "board": {
                "component_id": "board/pixhawk-6x",
                "board_profile": "mcu",
            },
            "applicability": {
                "vehicle_family": "single_stage_tactical",
                "stabilization_mode": "fin",
                "target_profile": "mcu",
            },
        }
    )
    record = hc.create_hardware_configuration(
        hc.HardwareConfigurationCreate(configuration=empty),
        Response(),
        actor="operator",
    )
    verdict = hc.validate_configuration_record(record)
    codes = {finding.code for finding in verdict.findings}
    assert verdict.ok is False
    assert {"zero-runtime-channels", "required-role-missing"} <= codes


def test_dal_b_requires_redundancy_groups(isolated_store: Path) -> None:
    record, _ = _create()
    next(
        item for item in record.configuration.components if item.role == "imu"
    ).redundancy_group = None
    verdict = hc.validate_configuration_record(record)
    assert verdict.ok is False
    assert "imu-redundancy-group-missing" in {
        finding.code for finding in verdict.findings
    }


def test_protocol_below_board_dal_is_rejected(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = _catalog()
    catalog["protocols"] = [
        {
            "protocol_id": "protocol/sbus",
            "transports": ["uart"],
            "dal_target": "C",
            "applicable_profiles": ["mcu"],
            "driver_ids": ["driver/drivers_radio_rfd900x"],
            "implementation_path": "embedded/drivers/radio/sbus/sbus_driver.cpp",
            "runtime_status": "available",
        }
    ]
    monkeypatch.setattr(hc, "_catalog_payload", lambda: catalog)
    record, _ = _create()
    radio = next(
        assignment
        for assignment in record.configuration.assignments
        if assignment.component_instance_id == "radio-primary"
    )
    radio.application_protocol_id = "protocol/sbus"
    verdict = hc.validate_configuration_record(record)
    assert verdict.ok is False
    assert "protocol-dal-insufficient" in {
        finding.code for finding in verdict.findings
    }


@pytest.mark.parametrize(
    "broken_relation",
    ("protocol-driver", "driver-protocol", "endpoint-protocol"),
)
def test_protocol_selection_requires_the_exact_endpoint_driver_tuple(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
    broken_relation: str,
) -> None:
    catalog = _catalog()
    if broken_relation == "protocol-driver":
        catalog["protocols"][0]["driver_ids"] = []
    elif broken_relation == "driver-protocol":
        next(
            row
            for row in catalog["drivers"]
            if row["driver_id"] == "driver/drivers_gps_ubx"
        )["protocol_ids"] = []
    else:
        next(
            row
            for row in catalog["endpoints"]
            if row["endpoint_id"] == "endpoint/pixhawk-6x/gps_primary"
        )["compatible_protocol_ids"] = []
    monkeypatch.setattr(hc, "_catalog_payload", lambda: catalog)

    record, _ = _create()
    gps = next(
        assignment
        for assignment in record.configuration.assignments
        if assignment.component_instance_id == "gps-primary"
    )
    gps.application_protocol_id = "protocol/ubx"
    verdict = hc.validate_configuration_record(record)

    assert verdict.ok is False
    assert "protocol-driver-endpoint-mismatch" in {
        finding.code for finding in verdict.findings
    }


@pytest.mark.parametrize(
    ("catalog_section", "catalog_id", "field", "value", "expected_code"),
    (
        (
            "endpoints",
            "endpoint/pixhawk-6x/imu_primary",
            "capacity",
            None,
            "endpoint-capacity-unknown",
        ),
        (
            "endpoints",
            "endpoint/pixhawk-6x/imu_primary",
            "electrical_level_v",
            None,
            "endpoint-electrical-level-unknown",
        ),
        (
            "endpoints",
            "endpoint/pixhawk-6x/imu_primary",
            "bandwidth_hz",
            None,
            "endpoint-bandwidth-unknown",
        ),
        (
            "endpoints",
            "endpoint/pixhawk-6x/imu_primary",
            "data_ready_mode",
            "unknown",
            "endpoint-data-ready-contract-unknown",
        ),
        (
            "drivers",
            "driver/drivers_imu_bmi088",
            "implementation_paths",
            [],
            "driver-implementation-missing",
        ),
        (
            "drivers",
            "driver/drivers_imu_bmi088",
            "electrical_level_v",
            None,
            "driver-electrical-level-unknown",
        ),
        (
            "drivers",
            "driver/drivers_imu_bmi088",
            "bandwidth_hz",
            None,
            "driver-bandwidth-unknown",
        ),
    ),
)
def test_catalog_compatibility_facts_fail_closed_when_absent(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
    catalog_section: str,
    catalog_id: str,
    field: str,
    value: object,
    expected_code: str,
) -> None:
    catalog = _catalog()
    id_key = "endpoint_id" if catalog_section == "endpoints" else "driver_id"
    target = next(
        row for row in catalog[catalog_section] if row[id_key] == catalog_id
    )
    target[field] = value
    monkeypatch.setattr(hc, "_catalog_payload", lambda: catalog)

    record, _ = _create()
    verdict = hc.validate_configuration_record(record)

    assert verdict.ok is False
    assert expected_code in {finding.code for finding in verdict.findings}


@pytest.mark.parametrize(
    ("field", "value", "expected_code"),
    [
        ("bus_instance", "I2C9", "endpoint-bus-instance-mismatch"),
        ("pin_aliases", ["FABRICATED"], "endpoint-pin-source-mismatch"),
        ("connector_id", "J-FABRICATED", "endpoint-connector-source-mismatch"),
    ],
)
def test_validation_rejects_authored_values_that_conflict_with_bsp_truth(
    isolated_store: Path,
    field: str,
    value: object,
    expected_code: str,
) -> None:
    record, _ = _create()
    setattr(record.configuration.assignments[0], field, value)
    verdict = hc.validate_configuration_record(record)
    assert verdict.ok is False
    assert expected_code in {finding.code for finding in verdict.findings}
    finding = next(item for item in verdict.findings if item.code == expected_code)
    assert finding.field_path is not None
    assert finding.edge_id == hc._assignment_edge_id(
        record.configuration.assignments[0]
    )


def test_validation_rejects_role_and_power_truth_mismatches(
    isolated_store: Path,
) -> None:
    record, _ = _create()
    record.configuration.components[0].role = "seeker"
    record.configuration.power.rails[0].nominal_voltage_v = 5.0
    record.configuration.power.known_loads[0].current_max_a = 0.0
    verdict = hc.validate_configuration_record(record)
    codes = {finding.code for finding in verdict.findings}
    assert verdict.ok is False
    assert {
        "component-role-mismatch",
        "component-power-load-missing",
        "component-rail-voltage-mismatch",
    } <= codes


def test_vehicle_seeker_metadata_does_not_create_hidden_hardware_requirement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Vehicle authoring metadata is not a FlightGncPackage authority."""

    from m13_py.server import vehicles

    vehicle = SimpleNamespace(
        owner_actor="operator",
        draft=SimpleNamespace(
            family="single_stage_tactical",
            aerodynamics=SimpleNamespace(stabilization_mode="fin"),
            seeker_config=SimpleNamespace(kind="IR"),
        ),
    )
    monkeypatch.setattr(vehicles, "get_vehicle", lambda _vehicle_id: vehicle)
    record = SimpleNamespace(
        configuration=_configuration(),
        owner_actor="operator",
    )

    hc._require_upstream_hardware_applicability(record)


def test_hardware_identity_rejects_retired_gnc_authority_pins() -> None:
    raw = _configuration().model_dump(mode="json")
    raw["identity"]["gnc_config_id"] = "gnc-retired"
    raw["identity"]["gnc_signed_hash"] = "2" * 64

    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        hc.HardwareConfigurationV2.model_validate(raw)


def test_equivalent_numeric_i2c_addresses_collide() -> None:
    raw = _configuration().model_dump(mode="json")
    raw["assignments"][1]["bus_instance"] = "I2C1"
    raw["assignments"][1]["address_or_node"] = "104"
    with pytest.raises(ValueError, match="duplicate I2C address"):
        hc.HardwareConfigurationV2.model_validate(raw)


def test_i2c_address_is_canonical_before_identity_hashing() -> None:
    raw = _configuration().model_dump(mode="json")
    raw["assignments"][0]["address_or_node"] = "104"
    configuration = hc.HardwareConfigurationV2.model_validate(raw)
    assert configuration.assignments[0].address_or_node == "0x68"


def test_component_role_and_vehicle_family_are_closed_taxonomies() -> None:
    raw = _configuration().model_dump(mode="json")
    raw["components"][0]["role"] = "operator-invented-role"
    with pytest.raises(ValueError, match="Input should be"):
        hc.HardwareConfigurationV2.model_validate(raw)

    raw = _configuration().model_dump(mode="json")
    raw["applicability"]["vehicle_family"] = "operator-invented-family"
    with pytest.raises(ValueError, match="literal_error"):
        hc.HardwareConfigurationV2.model_validate(raw)


def test_non_ascii_pin_binding_is_rejected_before_materialization() -> None:
    raw = _configuration().model_dump(mode="json")
    raw["assignments"][0]["pin_aliases"] = ["I²C_SCL"]
    with pytest.raises(ValueError, match="printable ASCII BSP bindings"):
        hc.HardwareConfigurationV2.model_validate(raw)


def test_synthetic_evidence_cannot_be_persisted_as_authority(isolated_store: Path) -> None:
    record, _ = _create()
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        hc.HardwareEvidenceCaptureRequest.model_validate(
            {
                "kind": "inventory",
                "configuration_version": record.version,
                "topology_fingerprint": record.topology_fingerprint,
                "source": "synthetic",
                "passed": True,
                "payload": {"fabricated": True},
            }
        )
    assert hc.list_hardware_evidence(record.configuration_id, actor="operator") == []


def test_engineer_cannot_mint_evidence_without_real_hal_scope(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create()
    monkeypatch.setattr(bridge_service, "has_real_hal_evidence", lambda: False)
    body = hc.HardwareEvidenceCaptureRequest(
        kind="inventory",
        configuration_version=record.version,
        topology_fingerprint=record.topology_fingerprint,
    )
    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(record.configuration_id, body, actor="operator")
    assert caught.value.status_code == 503
    assert caught.value.detail["reason"] == "real_hal_evidence_producer_unavailable"
    assert hc.list_hardware_evidence(record.configuration_id, actor="operator") == []


def test_evidence_is_bound_to_exact_version_and_topology(isolated_store: Path) -> None:
    record, _ = _create()
    body = hc.HardwareEvidenceCaptureRequest(
        kind="wiring",
        configuration_version=record.version + 1,
        topology_fingerprint=record.topology_fingerprint,
    )
    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(record.configuration_id, body, actor="operator")
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "evidence_configuration_version_stale"


def test_evidence_body_is_pulled_from_hal_with_exact_probe_channel_set(
    isolated_store: Path,
) -> None:
    record, _ = _create()
    plan = hc.project_probe_plan(record)
    evidence = hc.record_hardware_evidence(
        record.configuration_id,
        hc.HardwareEvidenceCaptureRequest(
            kind="wiring",
            configuration_version=record.version,
            topology_fingerprint=record.topology_fingerprint,
        ),
        actor="operator",
    )
    assert evidence.source == "hardware"
    assert evidence.producer.implementation_id == "fixture-device-hal"
    assert evidence.payload.probe_channel_ids == plan.channel_ids
    assert isinstance(evidence.payload, hc.HardwareWiringEvidencePayload)
    assert [row.channel_id for row in evidence.payload.channels] == sorted(plan.channel_ids)
    assert evidence.passed is True
    assert evidence.probe_channel_ids == plan.channel_ids
    assert evidence.configuration_version == record.version
    assert evidence.topology_fingerprint == record.topology_fingerprint


@pytest.mark.parametrize(
    "kind",
    ("inventory", "wiring", "calibration", "actuator", "power", "comms"),
)
def test_evidence_verdict_is_derived_server_side_for_every_typed_kind(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: hc.EvidenceKind,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create()
    body = _real_hal_capture_body(record, kind)
    payload = body["payload"]
    if kind == "inventory":
        payload["devices"][0]["health"] = "degraded"
    elif kind == "wiring":
        payload["channels"][0]["readback_ok"] = False
    elif kind == "calibration":
        payload["calibrations"][0]["residualRms"] = 1.0
    elif kind == "actuator":
        payload["channels"][0]["feedback_normalized"] = -0.5
    elif kind == "power":
        payload["rails"][0]["measured_voltage_v"] = 0.0
    else:
        payload["channels"][0]["received_frames"] = 99
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    evidence = hc.record_hardware_evidence(
        record.configuration_id,
        hc.HardwareEvidenceCaptureRequest(
            kind=kind,
            configuration_version=record.version,
            topology_fingerprint=record.topology_fingerprint,
        ),
        actor="operator",
    )

    assert evidence.passed is False
    assert hc._derive_evidence_passed(evidence.payload) is False


@pytest.mark.parametrize(
    ("kind", "expected_reason"),
    (
        ("inventory", "real_hal_evidence_contract_mismatch"),
        ("wiring", "real_hal_evidence_contract_mismatch"),
        ("calibration", "real_hal_evidence_capture_invalid"),
        ("actuator", "real_hal_evidence_capture_invalid"),
        ("power", "real_hal_evidence_contract_mismatch"),
        ("comms", "real_hal_evidence_capture_invalid"),
    ),
)
def test_each_typed_evidence_contract_rejects_missing_nonfinite_or_foreign_data(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: hc.EvidenceKind,
    expected_reason: str,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create()
    body = _real_hal_capture_body(record, kind)
    payload = body["payload"]
    if kind == "inventory":
        payload["devices"].pop()
    elif kind == "wiring":
        payload["channels"].pop()
    elif kind == "calibration":
        payload["calibrations"][0]["residualRms"] = float("nan")
    elif kind == "actuator":
        payload["channels"][0]["command_normalized"] = 2.0
    elif kind == "power":
        payload["rails"][0]["nominal_voltage_v"] = 5.0
    else:
        payload["channels"] = []
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            record.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind=kind,
                configuration_version=record.version,
                topology_fingerprint=record.topology_fingerprint,
            ),
            actor="operator",
        )

    assert caught.value.status_code == 502
    assert caught.value.detail["reason"] == expected_reason
    assert hc.list_hardware_evidence(record.configuration_id, actor="operator") == []


@pytest.mark.parametrize(
    "identity_field",
    ("configuration_id", "configuration_version", "topology_fingerprint", "probe_channel_ids"),
)
def test_hal_payload_identity_must_echo_the_exact_server_probe_request(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
    identity_field: str,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create()
    body = _real_hal_capture_body(record, "wiring")
    if identity_field == "configuration_id":
        body["payload"][identity_field] = "foreign-configuration"
    elif identity_field == "configuration_version":
        body["payload"][identity_field] = record.version + 1
    elif identity_field == "topology_fingerprint":
        body["payload"][identity_field] = "f" * 64
    else:
        body["payload"][identity_field] = list(
            reversed(body["payload"][identity_field])
        )
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            record.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="wiring",
                configuration_version=record.version,
                topology_fingerprint=record.topology_fingerprint,
            ),
            actor="operator",
        )

    assert caught.value.status_code == 502
    assert caught.value.detail["reason"] == "real_hal_evidence_contract_mismatch"


def test_hal_cannot_supply_a_trusted_passed_flag(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create()
    body = _real_hal_capture_body(record, "inventory")
    body["passed"] = True
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            record.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="inventory",
                configuration_version=record.version,
                topology_fingerprint=record.topology_fingerprint,
            ),
            actor="operator",
        )

    assert caught.value.status_code == 502
    assert caught.value.detail["reason"] == "real_hal_evidence_capture_invalid"


def test_evidence_openapi_payload_is_a_closed_seven_kind_discriminated_union() -> None:
    schema = hc.HardwareEvidenceRecord.model_json_schema()
    payload = schema["properties"]["payload"]
    assert payload["discriminator"]["propertyName"] == "kind"
    assert len(payload["oneOf"]) == 7
    referenced = {
        branch["$ref"].rsplit("/", 1)[-1] for branch in payload["oneOf"]
    }
    assert referenced == {
        "HardwareInventoryEvidencePayload",
        "HardwareWiringEvidencePayload",
        "HardwareCalibrationEvidencePayload",
        "HardwareActuatorEvidencePayload",
        "HardwarePowerEvidencePayload",
        "HardwareCommsEvidencePayload",
        "HardwarePreflightEvidencePayload",
    }
    assert all(
        schema["$defs"][name]["additionalProperties"] is False
        for name in referenced
    )


def test_hardware_preflight_report_round_trips_with_exact_build_identity(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    assert current.build_result is not None

    evidence = hc.record_hardware_evidence(
        current.configuration_id,
        hc.HardwareEvidenceCaptureRequest(
            kind="hardware_preflight",
            configuration_version=current.version,
            topology_fingerprint=current.topology_fingerprint,
        ),
        actor="operator",
    )

    assert evidence.source == "hardware"
    assert evidence.passed is True
    assert isinstance(evidence.payload, hc.HardwarePreflightEvidencePayload)
    assert evidence.payload.measurement_source == "physical_sensor_bus"
    assert evidence.payload.board_id == current.configuration.board.component_id
    assert evidence.payload.configuration_hash == current.configuration_hash
    assert evidence.payload.catalog_snapshot_sha256 == current.catalog_snapshot_sha256
    assert evidence.payload.artifact_sha256 == current.build_result.artifact_sha256
    assert evidence.payload.elf_sha256 == current.build_result.elf_sha256
    assert evidence.payload.materialization_hash == current.build_result.materialization_hash
    assert evidence.payload.hardware_config_source_sha256 == (
        current.build_result.hardware_config_source_sha256
    )

    hc._simulate_restart_for_tests()
    restored = hc.list_hardware_evidence(current.configuration_id, actor="operator")
    assert restored == [evidence]
    assert restored[0].payload_sha256 == hc._sha256(
        hc._model_dict(restored[0].payload)
    )


def test_hardware_preflight_requires_swd_even_when_generic_hal_is_live(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    monkeypatch.setattr(bridge_service, "has_mpilot_preflight_swd", lambda: False)
    monkeypatch.setattr(bridge_service, "has_real_hal_evidence", lambda: True)

    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            current.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=current.version,
                topology_fingerprint=current.topology_fingerprint,
            ),
            actor="operator",
        )

    assert caught.value.status_code == 503
    assert caught.value.detail["reason"] == "mpilot_preflight_swd_unavailable"
    assert hc.list_hardware_evidence(current.configuration_id, actor="operator") == []


@pytest.mark.parametrize(
    ("field", "foreign_value"),
    (
        ("board_id", "board/foreign-target"),
        ("configuration_hash", "b" * 64),
        ("catalog_snapshot_sha256", "b" * 64),
        ("build_audit_id", "audit-foreign"),
        ("artifact_sha256", "b" * 64),
        ("elf_sha256", "b" * 64),
        ("materialization_hash", "b" * 64),
        ("hardware_config_source_sha256", "b" * 64),
    ),
)
def test_hardware_preflight_rejects_foreign_build_or_board_identity(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    foreign_value: str,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    body = _real_hal_capture_body(current, "hardware_preflight")
    body["payload"][field] = foreign_value
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            current.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=current.version,
                topology_fingerprint=current.topology_fingerprint,
            ),
            actor="operator",
        )

    assert caught.value.status_code == 502
    assert caught.value.detail["reason"] == "real_hal_evidence_contract_mismatch"
    assert hc.list_hardware_evidence(current.configuration_id, actor="operator") == []


def test_hardware_preflight_rejects_synthetic_source_and_ready_without_sample(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    body = _real_hal_capture_body(current, "hardware_preflight")
    body["payload"]["measurement_source"] = "simulation"
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    with pytest.raises(HTTPException) as synthetic:
        hc.record_hardware_evidence(
            current.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=current.version,
                topology_fingerprint=current.topology_fingerprint,
            ),
            actor="operator",
        )
    assert synthetic.value.status_code == 502
    assert synthetic.value.detail["reason"] == "real_hal_evidence_capture_invalid"

    body = _real_hal_capture_body(current, "hardware_preflight")
    body["payload"]["devices"][0]["sample_count"] = 0
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)
    with pytest.raises(HTTPException) as empty_sample:
        hc.record_hardware_evidence(
            current.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=current.version,
                topology_fingerprint=current.topology_fingerprint,
            ),
            actor="operator",
        )
    assert empty_sample.value.status_code == 502
    assert empty_sample.value.detail["reason"] == "real_hal_evidence_capture_invalid"
    assert hc.list_hardware_evidence(current.configuration_id, actor="operator") == []


def test_failed_physical_preflight_is_durable_but_never_passes(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    body = _real_hal_capture_body(current, "hardware_preflight")
    body["producer"]["sample_count"] = 0
    body["payload"]["target_overall_status"] = 5
    for device in body["payload"]["devices"]:
        device.update(
            {
                "device_identity": None,
                "status": "probe_failed",
                "fault_code": "driver_init_failed",
                "sample_count": 0,
            }
        )
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    evidence = hc.record_hardware_evidence(
        current.configuration_id,
        hc.HardwareEvidenceCaptureRequest(
            kind="hardware_preflight",
            configuration_version=current.version,
            topology_fingerprint=current.topology_fingerprint,
        ),
        actor="operator",
    )

    assert evidence.source == "hardware"
    assert evidence.passed is False
    hc._simulate_restart_for_tests()
    restored = hc.list_hardware_evidence(current.configuration_id, actor="operator")
    assert restored == [evidence]
    assert restored[0].passed is False


def test_hardware_preflight_rejects_foreign_device_tuple(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    body = _real_hal_capture_body(current, "hardware_preflight")
    body["payload"]["devices"][0]["driver_id"] = "driver/foreign-device"
    monkeypatch.setattr(bridge_service, "capture_real_hal_evidence", lambda **_: body)

    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            current.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=current.version,
                topology_fingerprint=current.topology_fingerprint,
            ),
            actor="operator",
        )
    assert caught.value.status_code == 502
    assert caught.value.detail["reason"] == "real_hal_evidence_contract_mismatch"
    assert hc.list_hardware_evidence(current.configuration_id, actor="operator") == []


def test_hardware_preflight_detects_build_change_during_capture(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import bridge_service

    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    assert current.build_result is not None
    body = _real_hal_capture_body(current, "hardware_preflight")

    def _capture_and_change_build(**_: object) -> dict:
        with hc._LOCK:
            stored = hc._STORE[current.configuration_id]
            assert stored.build_result is not None
            hc._STORE[current.configuration_id] = stored.model_copy(
                update={
                    "build_result": stored.build_result.model_copy(
                        update={"artifact_sha256": "b" * 64}
                    )
                }
            )
        return body

    monkeypatch.setattr(
        bridge_service,
        "capture_real_hal_evidence",
        _capture_and_change_build,
    )
    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            current.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=current.version,
                topology_fingerprint=current.topology_fingerprint,
            ),
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == (
        "hardware_build_changed_during_preflight_capture"
    )
    assert hc.list_hardware_evidence(current.configuration_id, actor="operator") == []


def test_hardware_preflight_requires_purpose_and_current_build_before_capture(
    isolated_store: Path,
) -> None:
    preflight, _ = _create_preflight()
    with pytest.raises(HTTPException) as no_build:
        hc.record_hardware_evidence(
            preflight.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=preflight.version,
                topology_fingerprint=preflight.topology_fingerprint,
            ),
            actor="operator",
        )
    assert no_build.value.status_code == 409
    assert no_build.value.detail["reason"] == "hardware_preflight_build_missing_or_stale"

    flight, _ = _create()
    with pytest.raises(HTTPException) as wrong_purpose:
        hc.record_hardware_evidence(
            flight.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="hardware_preflight",
                configuration_version=flight.version,
                topology_fingerprint=flight.topology_fingerprint,
            ),
            actor="operator",
        )
    assert wrong_purpose.value.status_code == 409
    assert wrong_purpose.value.detail["reason"] == "hardware_preflight_purpose_required"


def test_persisted_evidence_payload_hash_is_verified_on_reload(
    isolated_store: Path,
) -> None:
    record, _ = _create()
    evidence = hc.record_hardware_evidence(
        record.configuration_id,
        hc.HardwareEvidenceCaptureRequest(
            kind="inventory",
            configuration_version=record.version,
            topology_fingerprint=record.topology_fingerprint,
        ),
        actor="operator",
    )
    with sqlite3.connect(str(isolated_store)) as conn:
        raw = conn.execute(
            "SELECT payload_json FROM hardware_configuration_evidence WHERE evidence_id=?",
            (evidence.evidence_id,),
        ).fetchone()[0]
        tampered = json.loads(raw)
        tampered["payload"]["devices"][0]["health"] = "failed"
        conn.execute(
            "UPDATE hardware_configuration_evidence SET payload_json=? WHERE evidence_id=?",
            (json.dumps(tampered), evidence.evidence_id),
        )
        conn.commit()

    with pytest.raises(RuntimeError, match="hardware evidence row.*corrupt"):
        hc.list_hardware_evidence(record.configuration_id, actor="operator")


def test_sign_is_fail_closed_without_current_build_and_hil_evidence(isolated_store: Path) -> None:
    record, _ = _create()
    hc.validate_hardware_configuration(
        record.configuration_id,
        Response(),
        if_match="1",
        actor="operator",
    )
    with pytest.raises(HTTPException) as caught:
        hc.sign_hardware_configuration(
            record.configuration_id,
            hc.HardwareSignRequest(
                expected_version=record.version,
                expected_configuration_hash=record.configuration_hash,
                expected_topology_fingerprint=record.topology_fingerprint,
            ),
            actor="operator",
        )
    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "build_missing_or_stale"


def test_upstream_resign_is_detected_before_validation(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, _ = _create()

    def _stale(_identity: hc.HardwareIdentityBinding) -> None:
        raise HTTPException(status_code=409, detail={"reason": "vehicle_signed_hash_stale"})

    monkeypatch.setattr(hc, "_resolve_upstream", _stale)
    with pytest.raises(HTTPException) as caught:
        hc.validate_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "vehicle_signed_hash_stale"


def test_validate_never_reports_green_before_upstream_applicability_check(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, _ = _create()

    def _inapplicable(_record: hc.HardwareConfigurationRecord) -> None:
        raise HTTPException(
            status_code=422,
            detail={"reason": "hardware_upstream_applicability_mismatch"},
        )

    monkeypatch.setattr(hc, "_require_upstream_hardware_applicability", _inapplicable)
    with pytest.raises(HTTPException) as caught:
        hc.validate_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "hardware_upstream_applicability_mismatch"
    assert hc.read_hardware_configuration(record.configuration_id).validation_result is None


def test_corrupt_durable_row_fails_loud_on_restart(isolated_store: Path) -> None:
    record, _ = _create()
    with sqlite3.connect(str(isolated_store)) as conn:
        conn.execute(
            "UPDATE hardware_configurations SET payload_json=? WHERE configuration_id=?",
            (json.dumps({"configuration_id": record.configuration_id}), record.configuration_id),
        )
        conn.commit()
    with pytest.raises(hc.HardwareConfigurationRecordCorruptError):
        hc._simulate_restart_for_tests()


def _validate(record: hc.HardwareConfigurationRecord) -> None:
    verdict = hc.validate_hardware_configuration(
        record.configuration_id,
        Response(),
        if_match=str(record.version),
        actor="operator",
    )
    assert verdict.ok is True


def test_materialize_and_build_wire_contract_requires_if_match_header() -> None:
    app = FastAPI()
    app.include_router(hc.router)
    paths = app.openapi()["paths"]
    for suffix in ("materialize", "build", "preflight/flash"):
        operation = paths[f"/api/hardware-configurations/{{configuration_id}}/{suffix}"]["post"]
        if_match = next(
            parameter
            for parameter in operation["parameters"]
            if parameter["in"] == "header" and parameter["name"] == "If-Match"
        )
        assert if_match["required"] is True


def test_real_materializer_hash_matches_durable_configuration_identity(
    isolated_store: Path,
) -> None:
    configuration = _configuration()
    configuration.assignments[0].pin_aliases = ["SDA", "SCL"]
    record = hc.create_hardware_configuration(
        hc.HardwareConfigurationCreate(configuration=configuration),
        Response(),
        actor="operator",
    )
    _validate(record)

    response = Response()
    result = hc.materialize_hardware_configuration(
        record.configuration_id,
        response,
        if_match='"1"',
        actor="operator",
    )

    assert response.headers["etag"] == '"1"'
    assert result.configuration_hash == record.configuration_hash
    assert result.topology_fingerprint == record.topology_fingerprint
    assignment = next(
        item
        for item in record.configuration.assignments
        if item.component_instance_id == "imu-primary"
    )
    assert assignment.pin_aliases == ["SCL", "SDA"]
    assert (
        hc.compute_topology_fingerprint(record.configuration, CATALOG_HASH)
        == record.topology_fingerprint
    )
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="ascii"))
    assert manifest["configuration_hash"] == record.configuration_hash
    assert manifest["configuration"]["configuration_id"] == record.configuration_id
    assert manifest["driver_ids"] == sorted(
        {
            "driver/drivers_imu_bmi088",
            "driver/drivers_gps_ubx",
            "driver/drivers_power_ina226",
            "driver/drivers_radio_rfd900x",
            "driver/drivers_actuator_pwm",
        }
    )
    assert manifest["endpoint_ids"] == sorted(
        assignment.board_endpoint_id
        for assignment in record.configuration.assignments
    )


def test_materialize_requires_current_persisted_validation(isolated_store: Path) -> None:
    record, _ = _create()
    with pytest.raises(HTTPException) as caught:
        hc.materialize_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "validation_missing_or_stale"


@pytest.mark.parametrize(
    ("if_match", "actor", "expected_status", "expected_reason"),
    [
        ("2", "operator", 409, "configuration_version_conflict"),
        ("1", "intruder", 403, "not_configuration_owner"),
    ],
)
def test_materialize_enforces_exact_occ_and_owner_before_writing(
    isolated_store: Path,
    if_match: str,
    actor: str,
    expected_status: int,
    expected_reason: str,
) -> None:
    record, _ = _create()
    _validate(record)
    with pytest.raises(HTTPException) as caught:
        hc.materialize_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match=if_match,
            actor=actor,
        )
    assert caught.value.status_code == expected_status
    assert caught.value.detail["reason"] == expected_reason
    assert not hc._materialization_directory(record).exists()


def _install_fake_build_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[dict], list[bytes], Ed25519PublicKey]:
    from m13_py.server import hw_build

    audit_events: list[dict] = []
    signed_payloads: list[bytes] = []
    signing_key = Ed25519PrivateKey.from_private_bytes(b"h" * 32)

    def _audit(**kwargs: object) -> SimpleNamespace:
        audit_events.append(dict(kwargs))
        return SimpleNamespace(id=f"audit-{len(audit_events)}")

    def _produce(
        audit_id: str,
        req: object,
        schema_pins: dict[str, str],
        *,
        hardware_config_source: Path,
    ) -> tuple[Path, dict[str, str]]:
        assert audit_id == "audit-1"
        assert getattr(req, "board_id") == "pixhawk-6x"
        assert schema_pins == {"hardware_configuration": "2"}
        generated_source = hardware_config_source.read_text(encoding="ascii")
        assert "driver/drivers_imu_bmi088" in generated_source
        assert "endpoint/pixhawk-6x/imu_primary" in generated_source
        output = tmp_path / "builds" / audit_id / "firmware.bin"
        output.parent.mkdir(parents=True)
        output.write_bytes(b"real-cross-compiled-fixture")
        elf = output.with_suffix(".elf")
        map_file = output.with_suffix(".map")
        elf.write_bytes(b"elf-fixture")
        map_file.write_bytes(b"map-fixture")
        return output, {
            "artifact_role": "hardware_preflight",
            "compiler": "arm-none-eabi-gcc fixture-13.2",
            "mcu_profile": "stm32h7",
            "elf_sha256": hashlib.sha256(elf.read_bytes()).hexdigest(),
            "elf_path": str(elf),
            "map_sha256": hashlib.sha256(map_file.read_bytes()).hexdigest(),
            "map_path": str(map_file),
            "hardware_config_source_sha256": hashlib.sha256(
                hardware_config_source.read_bytes()
            ).hexdigest(),
        }

    def _sign(payload: bytes) -> str:
        signed_payloads.append(payload)
        return base64.b64encode(signing_key.sign(payload)).decode("ascii")

    def _verify(payload: bytes, signature_b64: str) -> bool:
        try:
            signing_key.public_key().verify(base64.b64decode(signature_b64), payload)
        except (ValueError, InvalidSignature):
            return False
        return True

    monkeypatch.setattr(hc, "_append_build_audit", _audit)
    monkeypatch.setattr(hw_build, "BUILDS_DIR", tmp_path / "builds")
    monkeypatch.setattr(hw_build, "_schema_pins", lambda: {"hardware_configuration": "2"})
    monkeypatch.setattr(hw_build, "_produce_firmware", _produce)
    monkeypatch.setattr(hw_build, "_sign_payload", _sign)
    monkeypatch.setattr(hw_build, "_verify_payload", _verify)
    return audit_events, signed_payloads, signing_key.public_key()


def test_build_materializes_compiles_signs_and_binds_exact_snapshot(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, _ = _create()
    _validate(record)
    audit_events, signed_payloads, verification_key = _install_fake_build_pipeline(
        tmp_path, monkeypatch
    )

    response = Response()
    binding = hc.build_hardware_configuration(
        record.configuration_id,
        response,
        if_match="1",
        actor="operator",
    )

    assert response.headers["etag"] == '"1"'
    assert binding.configuration_id == record.configuration_id
    assert binding.configuration_hash == record.configuration_hash
    assert binding.topology_fingerprint == record.topology_fingerprint
    assert binding.catalog_snapshot_sha256 == CATALOG_HASH
    assert binding.artifact_sha256 == hashlib.sha256(b"real-cross-compiled-fixture").hexdigest()
    assert binding.artifact_url == (
        f"/api/hardware-configurations/{record.configuration_id}/builds/"
        "audit-1/firmware.bin"
    )
    assert binding.artifact_role == "hardware_preflight"
    assert len(binding.materialization_hash) == 64
    assert binding.elf_sha256 == hashlib.sha256(b"elf-fixture").hexdigest()
    assert binding.map_sha256 == hashlib.sha256(b"map-fixture").hexdigest()
    assert [event["state"] for event in audit_events] == ["attempted", "succeeded"]

    persisted = hc.read_hardware_configuration(record.configuration_id)
    assert persisted.build_result == binding
    sidecar = json.loads(
        (tmp_path / "builds" / "audit-1" / "firmware.bin.sig").read_text(encoding="utf-8")
    )
    assert sidecar["signed_manifest"]["configuration_hash"] == record.configuration_hash
    assert sidecar["signed_manifest"]["materialization_hash"] == binding.materialization_hash
    assert sidecar["signed_manifest"]["artifact_sha256"] == binding.artifact_sha256
    assert sidecar["signed_manifest"]["artifact_kind"] == (
        "jihad.hardware_configuration_preflight"
    )
    assert sidecar["signed_manifest"]["artifact_role"] == "hardware_preflight"
    assert sidecar["signed_manifest"]["elf_sha256"] == binding.elf_sha256
    assert sidecar["signed_manifest"]["map_sha256"] == binding.map_sha256
    assert (
        sidecar["signed_manifest"]["hardware_config_source_sha256"]
        == binding.hardware_config_source_sha256
    )
    assert sidecar["signature_b64"] == binding.artifact_signature_b64
    assert signed_payloads == [hc._canonical_bytes(sidecar["signed_manifest"])]
    verification_key.verify(
        base64.b64decode(binding.artifact_signature_b64),
        signed_payloads[0],
    )
    artifact_response = hc.download_hardware_configuration_artifact(
        record.configuration_id,
        "audit-1",
        actor="operator",
    )
    signature_response = hc.download_hardware_configuration_signature(
        record.configuration_id,
        "audit-1",
        actor="operator",
    )
    assert Path(artifact_response.path).read_bytes() == b"real-cross-compiled-fixture"
    assert Path(signature_response.path).read_bytes() == (
        tmp_path / "builds" / "audit-1" / "firmware.bin.sig"
    ).read_bytes()

    with pytest.raises(HTTPException) as caught:
        hc.build_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "hardware_build_already_exists_for_version"
    assert [event["state"] for event in audit_events] == ["attempted", "succeeded"]


def _build_with_fake_pipeline(
    record: hc.HardwareConfigurationRecord,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _validate(record)
    _install_fake_build_pipeline(tmp_path, monkeypatch)
    hc.build_hardware_configuration(
        record.configuration_id,
        Response(),
        if_match=str(record.version),
        actor="operator",
    )


def _capture_all_evidence(record: hc.HardwareConfigurationRecord) -> None:
    for kind in ("inventory", "wiring", "calibration", "actuator", "power", "comms"):
        hc.record_hardware_evidence(
            record.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind=kind,
                configuration_version=record.version,
                topology_fingerprint=record.topology_fingerprint,
            ),
            actor="operator",
        )


def _sign_request(record: hc.HardwareConfigurationRecord) -> hc.HardwareSignRequest:
    return hc.HardwareSignRequest(
        expected_version=record.version,
        expected_configuration_hash=record.configuration_hash,
        expected_topology_fingerprint=record.topology_fingerprint,
    )


def test_preflight_configuration_signing_requires_passing_preflight_report(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, _ = _create_preflight()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    current = hc.read_hardware_configuration(record.configuration_id)
    _capture_all_evidence(current)

    with pytest.raises(HTTPException) as missing:
        hc.sign_hardware_configuration(
            current.configuration_id,
            _sign_request(current),
            actor="operator",
        )
    assert missing.value.status_code == 422
    assert missing.value.detail["reason"] == "hardware_evidence_not_ready"
    assert missing.value.detail["missing"] == ["hardware_preflight"]

    preflight = hc.record_hardware_evidence(
        current.configuration_id,
        hc.HardwareEvidenceCaptureRequest(
            kind="hardware_preflight",
            configuration_version=current.version,
            topology_fingerprint=current.topology_fingerprint,
        ),
        actor="operator",
    )
    assert preflight.passed is True
    signed = hc.sign_hardware_configuration(
        current.configuration_id,
        _sign_request(current),
        actor="operator",
    )
    assert signed.manifest.evidence_hashes["hardware_preflight"] == hc._sha256(
        hc._model_dict(preflight)
    )


def test_sign_verifies_artifact_and_hashes_complete_evidence_envelopes(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, _ = _create()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    _capture_all_evidence(record)

    signed = hc.sign_hardware_configuration(
        record.configuration_id,
        _sign_request(record),
        actor="operator",
    )
    current = hc.read_hardware_configuration(record.configuration_id)
    evidence = hc.current_evidence_by_kind(current)
    assert signed.signed_hash == current.signed_hash
    assert signed.manifest.evidence_hashes == {
        kind: hc._sha256(hc._model_dict(item))
        for kind, item in sorted(evidence.items())
    }
    assert all(item.probe_channel_ids for item in evidence.values())

    with pytest.raises(HTTPException) as caught:
        hc.record_hardware_evidence(
            record.configuration_id,
            hc.HardwareEvidenceCaptureRequest(
                kind="wiring",
                configuration_version=record.version,
                topology_fingerprint=record.topology_fingerprint,
            ),
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "configuration_signed_and_frozen"


def test_signed_configuration_revision_and_archive_preserve_lineage(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, _ = _create()
    _build_with_fake_pipeline(source, tmp_path, monkeypatch)
    _capture_all_evidence(source)
    hc.sign_hardware_configuration(
        source.configuration_id,
        _sign_request(source),
        actor="operator",
    )

    response = Response()
    revision = hc.create_hardware_configuration_revision(
        source.configuration_id,
        hc.HardwareConfigurationRevisionCreate(),
        response,
        actor="operator",
    )
    assert response.headers["etag"] == '"1"'
    assert revision.configuration_id != source.configuration_id
    assert revision.supersedes_configuration_id == source.configuration_id
    assert revision.signed_at is None
    assert revision.build_result is None
    assert revision.validation_result is None
    assert revision.configuration.validation is not None
    # A revision is a distinct, versioned authority snapshot even when its
    # authored hardware payload begins with identical values.
    assert revision.configuration_hash != source.configuration_hash
    assert revision.configuration.model_dump(mode="json") == source.configuration.model_dump(
        mode="json"
    )

    archived = hc.archive_hardware_configuration(
        source.configuration_id,
        Response(),
        if_match='"1"',
        actor="operator",
    )
    assert archived.archived_at is not None
    assert archived.archived_by == "operator"
    assert hc.list_hardware_configurations(actor="operator") == [revision]
    all_records = hc.list_hardware_configurations(
        include_archived=True,
        actor="operator",
    )
    assert {item.configuration_id for item in all_records} == {
        source.configuration_id,
        revision.configuration_id,
    }
    with pytest.raises(hc.HardwareConfigurationArtifactVerificationError):
        hc.verify_hardware_configuration_authority(
            hc.read_hardware_configuration(source.configuration_id)
        )
    with pytest.raises(HTTPException) as caught:
        hc.patch_hardware_configuration(
            source.configuration_id,
            hc.HardwareConfigurationPatch(assignments=_configuration().assignments),
            Response(),
            if_match='"1"',
            actor="operator",
        )
    assert caught.value.detail["reason"] == "hardware_configuration_archived"


@pytest.mark.parametrize(
    "tamper",
    ["artifact", "elf", "map", "materialized_source", "sidecar"],
)
def test_sign_refuses_tampered_build_authority(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tamper: str,
) -> None:
    record, _ = _create()
    _build_with_fake_pipeline(record, tmp_path, monkeypatch)
    artifact = tmp_path / "builds" / "audit-1" / "firmware.bin"
    if tamper == "artifact":
        artifact.write_bytes(b"tampered-firmware")
    elif tamper == "elf":
        artifact.with_suffix(".elf").write_bytes(b"tampered-elf")
    elif tamper == "map":
        artifact.with_suffix(".map").write_bytes(b"tampered-map")
    elif tamper == "materialized_source":
        source = (
            hc._materialization_directory(record)
            / "hardware_configuration.generated.cpp"
        )
        source.write_text("// tampered\n", encoding="ascii")
    else:
        sidecar_path = artifact.with_suffix(".bin.sig")
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        sidecar["signed_manifest"]["configuration_hash"] = "f" * 64
        sidecar_path.write_text(json.dumps(sidecar), encoding="utf-8")

    with pytest.raises(HTTPException) as caught:
        hc.sign_hardware_configuration(
            record.configuration_id,
            _sign_request(record),
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "hardware_build_authority_verification_failed"


def test_read_surfaces_are_owner_scoped(isolated_store: Path) -> None:
    record, _ = _create()
    calls = (
        lambda: hc.list_hardware_configurations(actor="intruder"),
        lambda: hc.get_hardware_configuration(
            record.configuration_id,
            Response(),
            actor="intruder",
        ),
        lambda: hc.get_hardware_topology(record.configuration_id, actor="intruder"),
        lambda: hc.get_hardware_probe_plan(record.configuration_id, actor="intruder"),
        lambda: hc.list_hardware_evidence(record.configuration_id, actor="intruder"),
    )
    # Listing is intentionally non-enumerating: another user sees no rows.
    assert calls[0]() == []
    for call in calls[1:]:
        with pytest.raises(HTTPException) as caught:
            call()
        assert caught.value.status_code == 403
        assert caught.value.detail["reason"] == "not_configuration_owner"


def test_build_failure_is_audited_and_never_attached(
    isolated_store: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import hw_build

    record, _ = _create()
    _validate(record)
    audit_events: list[dict] = []

    def _audit(**kwargs: object) -> SimpleNamespace:
        audit_events.append(dict(kwargs))
        return SimpleNamespace(id=f"audit-{len(audit_events)}")

    def _fail(*_args: object, **_kwargs: object) -> None:
        raise hw_build.FirmwareToolchainError("compiler fixture unavailable")

    monkeypatch.setattr(hc, "_append_build_audit", _audit)
    monkeypatch.setattr(hw_build, "_schema_pins", lambda: {})
    monkeypatch.setattr(hw_build, "_produce_firmware", _fail)

    with pytest.raises(HTTPException) as caught:
        hc.build_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 503
    assert caught.value.detail["reason"] == "firmware_toolchain_unavailable"
    assert [event["state"] for event in audit_events] == ["attempted", "failed"]
    assert hc.read_hardware_configuration(record.configuration_id).build_result is None


def test_unsigned_build_is_rejected_audited_and_never_attached(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import hw_build

    record, _ = _create()
    _validate(record)
    audit_events, _, _ = _install_fake_build_pipeline(tmp_path, monkeypatch)
    monkeypatch.setattr(hw_build, "_sign_payload", lambda _payload: None)

    with pytest.raises(HTTPException) as caught:
        hc.build_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 503
    assert caught.value.detail["reason"] == "hardware_build_signing_key_unavailable"
    assert [event["state"] for event in audit_events] == ["attempted", "failed"]
    assert hc.read_hardware_configuration(record.configuration_id).build_result is None


def test_detached_build_rejects_concurrent_configuration_edit(
    isolated_store: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from m13_py.server import hw_build

    record, _ = _create()
    _validate(record)
    audit_events: list[dict] = []

    def _audit(**kwargs: object) -> SimpleNamespace:
        audit_events.append(dict(kwargs))
        return SimpleNamespace(id=f"audit-{len(audit_events)}")

    def _produce(
        audit_id: str,
        _req: object,
        _schema_pins: dict[str, str],
        *,
        hardware_config_source: Path,
    ) -> tuple[Path, dict[str, str]]:
        assert hardware_config_source.is_file()
        hc.patch_hardware_configuration(
            record.configuration_id,
            hc.HardwareConfigurationPatch(
                assignments=_configuration(address="0x69").assignments,
            ),
            Response(),
            if_match="1",
            actor="operator",
        )
        output = tmp_path / "builds" / audit_id / "firmware.bin"
        output.parent.mkdir(parents=True)
        output.write_bytes(b"stale-build")
        elf = output.with_suffix(".elf")
        map_file = output.with_suffix(".map")
        elf.write_bytes(b"stale-elf")
        map_file.write_bytes(b"stale-map")
        return output, {
            "artifact_role": "hardware_preflight",
            "compiler": "fixture",
            "mcu_profile": "stm32h7",
            "elf_sha256": hashlib.sha256(elf.read_bytes()).hexdigest(),
            "elf_path": str(elf),
            "map_sha256": hashlib.sha256(map_file.read_bytes()).hexdigest(),
            "map_path": str(map_file),
            "hardware_config_source_sha256": hashlib.sha256(
                hardware_config_source.read_bytes()
            ).hexdigest(),
        }

    monkeypatch.setattr(hc, "_append_build_audit", _audit)
    monkeypatch.setattr(hw_build, "_schema_pins", lambda: {})
    monkeypatch.setattr(hw_build, "_produce_firmware", _produce)
    monkeypatch.setattr(hw_build, "_sign_payload", lambda _payload: "c2ln")

    with pytest.raises(HTTPException) as caught:
        hc.build_hardware_configuration(
            record.configuration_id,
            Response(),
            if_match="1",
            actor="operator",
        )
    assert caught.value.status_code == 409
    assert caught.value.detail["reason"] == "configuration_version_conflict"
    assert [event["state"] for event in audit_events] == ["attempted", "failed"]
    current = hc.read_hardware_configuration(record.configuration_id)
    assert current.version == 2
    assert current.build_result is None
