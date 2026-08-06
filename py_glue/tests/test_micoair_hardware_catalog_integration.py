"""MicoAir H743 catalog → API → materialized firmware tuple proofs."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from m13_py.server import hardware_catalog_v2
from m13_py.server import hardware_configurations
from m13_py.server import hardware_materializer


def _configuration(*, with_runtime: bool) -> hardware_configurations.HardwareConfigurationV2:
    components: list[dict[str, object]] = []
    assignments: list[dict[str, object]] = []
    if with_runtime:
        components = [
            {"instance_id": "baro-primary", "catalog_id": "component/baro-dps310", "role": "baro"},
            {
                "instance_id": "imu-primary",
                "catalog_id": "component/imu-bmi270",
                "role": "imu",
                "redundancy_group": "imu-dual",
            },
            {
                "instance_id": "imu-redundant",
                "catalog_id": "component/imu-bmi088",
                "role": "imu",
                "redundancy_group": "imu-dual",
            },
            {"instance_id": "mag-internal", "catalog_id": "component/mag-ist8310", "role": "mag"},
            {
                "instance_id": "power-external",
                "catalog_id": "component/power-monitor-ina228",
                "role": "power-monitor",
            },
        ]
        assignments = [
            {
                "component_instance_id": "baro-primary",
                "board_endpoint_id": "endpoint/micoair-h743/baro",
                "transport": "i2c",
                "bus_instance": "I2C2",
                "address_or_node": "0x76",
                "application_protocol_id": None,
                "driver_id": "driver/drivers_baro_dps310",
                "power_rail_id": None,
                "connector_id": None,
                "pin_aliases": ["0x76"],
            },
            {
                "component_instance_id": "imu-primary",
                "board_endpoint_id": "endpoint/micoair-h743/imu_primary",
                "transport": "spi",
                "bus_instance": "SPI2",
                "address_or_node": None,
                "application_protocol_id": None,
                "driver_id": "driver/drivers_imu_bmi270",
                "power_rail_id": None,
                "connector_id": None,
                "pin_aliases": ["CS=PA15"],
            },
            {
                "component_instance_id": "imu-redundant",
                "board_endpoint_id": "endpoint/micoair-h743/imu_redundant_0",
                "transport": "spi",
                "bus_instance": "SPI2",
                "address_or_node": None,
                "application_protocol_id": None,
                "driver_id": "driver/drivers_imu_bmi088",
                "power_rail_id": None,
                "connector_id": None,
                "pin_aliases": ["SPI2_BMI088_ACCEL_CS, SPI2_BMI088_GYRO_CS"],
            },
            {
                "component_instance_id": "mag-internal",
                "board_endpoint_id": "endpoint/micoair-h743/mag",
                "transport": "i2c",
                "bus_instance": "I2C2",
                "address_or_node": "0x0e",
                "application_protocol_id": None,
                "driver_id": "driver/drivers_mag_ist8310",
                "power_rail_id": None,
                "connector_id": None,
                "pin_aliases": ["0x0E"],
            },
            {
                "component_instance_id": "power-external",
                "board_endpoint_id": "endpoint/micoair-h743/power_monitor",
                "transport": "i2c",
                "bus_instance": "I2C1",
                "address_or_node": "0x40",
                "application_protocol_id": None,
                "driver_id": "driver/drivers_power_ina228",
                "power_rail_id": None,
                "connector_id": None,
                "pin_aliases": ["external digital power connector"],
            },
        ]
    return hardware_configurations.HardwareConfigurationV2.model_validate(
        {
            "schema_version": 2,
            "identity": {
                "vehicle_id": "micoair-catalog-proof",
                "vehicle_signed_hash": "4" * 64,
            },
            "board": {
                "component_id": "board/micoair-h743",
                "board_profile": "mcu",
            },
            "components": components,
            "assignments": assignments,
            "applicability": {
                "vehicle_family": "single_stage_tactical",
                "stabilization_mode": "fin",
                "target_profile": "mcu",
            },
        }
    )


def test_micoair_api_separates_fixed_silicon_from_installations() -> None:
    app = FastAPI()
    app.include_router(hardware_catalog_v2.router)
    response = TestClient(app).get("/api/hardware/catalog")
    assert response.status_code == 200, response.text
    payload = response.json()
    board = next(row for row in payload["boards"] if row["id"] == "board/micoair-h743")
    assert board["physical_validation_level"] == "catalog_only"
    assert board["runtime_status"] == "available"
    assert board["unavailable_reason"] is None

    endpoints = {
        row["slot"]: row for row in payload["endpoints"] if row["board_id"] == "board/micoair-h743"
    }
    for slot in ("imu_primary", "imu_redundant_0", "baro", "mag"):
        assert endpoints[slot]["binding_domain"] == "onboard"
    for slot in ("gps", "power_monitor", "battery_bms", "servo", "servo_can", "telemetry"):
        assert endpoints[slot]["binding_domain"] == "installation"
    assert endpoints["gps"]["bus_instance"] == "USART3"
    assert endpoints["telemetry"]["bus_instance"] == "USART1"
    assert endpoints["power_monitor"]["compatible_driver_ids"] == [
        "driver/drivers_power_ina226",
        "driver/drivers_power_ina228",
    ]
    components = {row["id"]: row for row in payload["components"]}
    assert components["component/power-monitor-ina226"]["stats"][
        "default_address"
    ] == "0x41"
    assert components["component/power-monitor-ina228"]["stats"][
        "default_address"
    ] == "0x40"


def test_micoair_board_only_flight_configuration_fails_closed() -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    configuration_id = "micoair-board-only"
    configuration, configuration_hash, topology_fingerprint = (
        hardware_configurations._stamp_configuration(
            _configuration(with_runtime=False),
            catalog.snapshot_sha256,
            configuration_id=configuration_id,
            version=1,
        )
    )
    now = datetime(2026, 8, 2, tzinfo=timezone.utc)
    record = hardware_configurations.HardwareConfigurationRecord(
        configuration_id=configuration_id,
        owner_actor="micoair-catalog-test",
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
    assert "onboard-device-missing" in codes
    assert "zero-runtime-channels" in codes


def test_micoair_ina228_tuple_materializes_with_all_fixed_devices(
    tmp_path: Path,
) -> None:
    catalog = hardware_catalog_v2.load_hardware_catalog_v2()
    configuration = _configuration(with_runtime=True)
    stamped, _, _ = hardware_configurations._stamp_configuration(
        configuration,
        catalog.snapshot_sha256,
        configuration_id="micoair-ina228-materialization",
        version=1,
    )
    result = hardware_materializer.materialize_hardware_configuration(
        {
            "configuration_id": "micoair-ina228-materialization",
            "version": 1,
            "configuration": stamped.model_dump(mode="json"),
        },
        catalog.snapshot_sha256,
        tmp_path / "materialized",
    )
    manifest = json.loads(result.manifest_path.read_text(encoding="ascii"))
    assignments = {
        row["board_endpoint_id"]: row
        for row in manifest["configuration"]["assignments"]
    }
    assert assignments["endpoint/micoair-h743/power_monitor"] == {
        "address_or_node": "0x40",
        "application_protocol_id": None,
        "board_endpoint_id": "endpoint/micoair-h743/power_monitor",
        "bus_instance": "I2C1",
        "component_instance_id": "power-external",
        "connector_id": None,
        "driver_id": "driver/drivers_power_ina228",
        "pin_aliases": ["external digital power connector"],
        "power_rail_id": None,
        "transport": "i2c",
    }
    assert {
        "endpoint/micoair-h743/imu_primary",
        "endpoint/micoair-h743/imu_redundant_0",
        "endpoint/micoair-h743/baro",
        "endpoint/micoair-h743/mag",
    } <= assignments.keys()
    source = result.source_path.read_text(encoding="ascii")
    assert '"driver/drivers_power_ina228"' in source
    assert '"external digital power connector"' in source
