#!/usr/bin/env python3
"""HardwareCatalogV2 canonical projection and integrity tests."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import hardware_catalog_v2 as catalog_mod  # noqa: E402
from m13_py.server import hardware_configurations as configuration_mod  # noqa: E402


def _copy_sources(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    """Create an isolated repository-shaped source tree."""

    repo = tmp_path / "repo"
    components = repo / "data/components/index.generated.json"
    board_protocols = repo / "data/components/board_protocols.generated.json"
    protocols = repo / "data/hw_catalog/protocols.yaml"
    components.parent.mkdir(parents=True, exist_ok=True)
    protocols.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "data/components/index.generated.json", components)
    shutil.copy2(ROOT / "data/components/board_protocols.generated.json", board_protocols)
    shutil.copy2(ROOT / "data/hw_catalog/protocols.yaml", protocols)

    board_payload = json.loads(board_protocols.read_text(encoding="utf-8"))
    for board in board_payload["boards"].values():
        for source_key in ("source_board_yaml", "source_bsp", "source_pin_map"):
            path = repo / board[source_key]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# isolated HardwareCatalogV2 fixture\n", encoding="utf-8")
    return repo, components, board_protocols, protocols


def _activate(repo: Path, components: Path, board_protocols: Path, protocols: Path) -> None:
    catalog_mod._set_catalog_paths_for_tests(
        repo_root=repo,
        components=components,
        board_protocols=board_protocols,
        protocols=protocols,
    )


@pytest.fixture(autouse=True)
def _reset_catalog_paths() -> Iterator[None]:
    catalog_mod._reset_catalog_paths_for_tests()
    yield
    catalog_mod._reset_catalog_paths_for_tests()


def _test_client() -> TestClient:
    app = FastAPI()
    app.include_router(catalog_mod.router)
    return TestClient(app)


def test_live_catalog_is_typed_namespaced_and_hash_verified() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    assert catalog.schema_version == 2
    assert len(catalog.snapshot_sha256) == 64
    assert all(board.id.startswith("board/") for board in catalog.boards)
    assert all(item.id.startswith("component/") for item in catalog.components)
    assert all(item.id.startswith("protocol/") for item in catalog.protocols)
    assert all(item.id.startswith("driver/") for item in catalog.drivers)
    assert all(item.id.startswith("endpoint/") for item in catalog.endpoints)
    boards = {item.id: item for item in catalog.boards}
    assert boards["board/pixhawk-6x"].dal_target == "B"
    assert boards["board/micoair-h743"].dal_target == "B"
    assert boards["board/badr3-h753"].dal_target is None
    assert boards["board/mpilot-h753"].physical_validation_level == "pcb_fabricated"
    assert (
        boards["board/mpilot-h753"].physical_validation_evidence
        == "docs/validation/mpilot-h753/board_bench_2026-07-19.md"
    )

    dumped = catalog.model_dump(mode="json")
    digest = dumped.pop("snapshot_sha256")
    canonical = json.dumps(
        dumped,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    assert hashlib.sha256(canonical).hexdigest() == digest


@pytest.mark.parametrize(
    ("board_id", "component_id", "expected_endpoint_ids"),
    [
        (
            "board/pixhawk-6x",
            "component/fin-actuator-pwm-dshot",
            {"endpoint/pixhawk-6x/servo"},
        ),
        (
            "board/pixhawk-6x",
            "component/fin-actuator-xqpower-can",
            {"endpoint/pixhawk-6x/servo_can"},
        ),
        (
            "board/mpilot-h753",
            "component/fin-actuator-ac160",
            {
                "endpoint/mpilot-h753/servo_command",
                "endpoint/mpilot-h753/servo_feedback",
            },
        ),
        (
            "board/micoair-h743",
            "component/fin-actuator-pwm-dshot",
            {"endpoint/micoair-h743/servo"},
        ),
        (
            "board/micoair-h743",
            "component/fin-actuator-xqpower-can",
            {"endpoint/micoair-h743/servo_can"},
        ),
    ],
)
def test_backend_projects_every_source_backed_board_actuator_path(
    board_id: str,
    component_id: str,
    expected_endpoint_ids: set[str],
) -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    component = next(item for item in catalog.components if item.id == component_id)
    payload = {
        "schema_version": 2,
        "configuration_purpose": "hardware_preflight",
        "identity": {
            "vehicle_id": "actuator-matrix-proof",
            "vehicle_signed_hash": "8" * 64,
        },
        "board": {
            "component_id": board_id,
            "board_profile": "mcu",
            "variant_id": None,
        },
        "components": [
            {
                "instance_id": "fin-actuator-primary",
                "catalog_id": component_id,
                "role": component.category,
                "redundancy_group": None,
            }
        ],
        "assignments": [],
        "power": {"battery_instance_id": None, "rails": [], "known_loads": []},
        "applicability": {
            "vehicle_family": "single_stage_tactical",
            "stabilization_mode": "fin",
            "target_profile": "mcu",
        },
        "validation": None,
    }
    configuration = configuration_mod._configuration_with_runtime_assignment_fabrics(
        payload,
        catalog.model_dump(mode="json"),
    )
    assert {
        assignment.board_endpoint_id for assignment in configuration.assignments
    } == expected_endpoint_ids
    assert all(assignment.driver_id for assignment in configuration.assignments)

    stamped, configuration_hash, topology_fingerprint = configuration_mod._stamp_configuration(
        configuration,
        catalog.snapshot_sha256,
        configuration_id=f"actuator-matrix-{board_id.rsplit('/', 1)[-1]}",
        version=1,
    )
    timestamp = datetime(2026, 8, 2, tzinfo=timezone.utc)
    record = configuration_mod.HardwareConfigurationRecord(
        configuration_id=f"actuator-matrix-{board_id.rsplit('/', 1)[-1]}",
        owner_actor="catalog-test",
        version=1,
        configuration=stamped,
        configuration_hash=configuration_hash,
        topology_fingerprint=topology_fingerprint,
        catalog_snapshot_sha256=catalog.snapshot_sha256,
        created_at=timestamp,
        updated_at=timestamp,
    )
    topology = configuration_mod.project_topology(record)
    assert {
        edge.endpoint_id for edge in topology.edges if edge.kind == "control"
    } == expected_endpoint_ids


def test_get_catalog_wire_endpoint_returns_same_snapshot() -> None:
    response = _test_client().get("/api/hardware/catalog")
    assert response.status_code == 200, response.text
    body = response.json()
    direct = catalog_mod.load_hardware_catalog_v2()
    assert body["schema_version"] == 2
    assert body["snapshot_sha256"] == direct.snapshot_sha256
    assert body == direct.model_dump(mode="json")


def test_all_required_categories_exist_and_unroutable_ones_fail_closed() -> None:
    by_id = {
        category.id: category for category in catalog_mod.load_hardware_catalog_v2().categories
    }
    required = {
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
    }
    assert required <= set(by_id)
    assert by_id["storage"].item_ids == [
        "component/storage-24lc64",
        "component/storage-fm25v05",
        "component/storage-sdmmc2-card",
    ]
    assert by_id["pyro"].item_ids == [
        "component/pyro-can-relay-sa",
        "component/pyro-l431-fuze",
        "component/pyro-l431-ignition",
    ]
    assert by_id["bms"].runtime_status == "available"
    assert by_id["power-monitor"].runtime_status == "available"
    assert by_id["storage"].runtime_status == "available"
    assert by_id["pyro"].runtime_status == "available"
    for category_id in (
        "tvc",
        "rcs",
        "propulsion-interface",
    ):
        category = by_id[category_id]
        assert category.runtime_status == "unavailable"
        assert category.unavailable_reason


def test_mpilot_unimplemented_catalog_only_parts_are_never_selectable() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    component_ids = {
        "component/pyro-l431-ignition",
        "component/storage-24lc64",
        "component/storage-sdmmc2-card",
    }
    by_id = {component.id: component for component in catalog.components}
    assert component_ids <= set(by_id)
    for component_id in component_ids:
        component = by_id[component_id]
        assert component.physical_validation_level == "catalog_only"
        assert component.runtime_status == "unavailable"
        assert component.unavailable_reason
        assert component.stats["catalog_status"] == "prototyped"
        assert (
            component.stats["evidence_ref"]
            == "docs/validation/mpilot-h753/board_bench_2026-07-19.md"
        )


def test_mpilot_l431_presence_is_runtime_backed_without_actuation_authority() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    components = {item.id: item for item in catalog.components}
    drivers = {item.id: item for item in catalog.drivers}
    endpoints = {item.id: item for item in catalog.endpoints}
    protocols = {item.id: item for item in catalog.protocols}

    component = components["component/pyro-l431-fuze"]
    driver = drivers["driver/drivers_fuze_l431_fdcan"]
    endpoint = endpoints["endpoint/mpilot-h753/fuze"]
    protocol = protocols["protocol/l431-fuze-presence-v1"]

    assert component.runtime_status == "available"
    assert component.physical_validation_level == "catalog_only"
    assert component.stats["driver_interface"] == "IPresenceMonitor"
    assert component.stats["actuation_authority"] == "none"
    assert component.stats["bitrate_bps"] == 250_000
    assert driver.runtime_status == "available"
    assert driver.implementation_paths == [
        "embedded/drivers/pyro/l431_fuze_presence"
    ]
    assert endpoint.runtime_status == "available"
    assert endpoint.binding_domain == "installation"
    assert endpoint.bus_instance == "FDCAN2"
    assert endpoint.electrical_standard == "ISO-11898-2"
    assert protocol.runtime_status == "available"

    ignition = components["component/pyro-l431-ignition"]
    ignition_driver = drivers["driver/drivers_ignition_l431_fdcan_pending"]
    ignition_protocol = protocols["protocol/l431-ignition-command-v1"]
    assert ignition.runtime_status == "unavailable"
    assert ignition.stats["response_protocol"] == "none"
    assert ignition.stats["continuity_feedback"] == "none"
    assert ignition.stats["actuation_authority"] == "blocked"
    assert ignition_driver.runtime_status == "unavailable"
    assert ignition_protocol.runtime_status == "unavailable"


def test_lan8742_is_runtime_backed_board_plumbing_not_an_installation_radio() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    components = {item.id: item for item in catalog.components}
    drivers = {item.id: item for item in catalog.drivers}
    endpoints = {item.id: item for item in catalog.endpoints}

    component = components["component/radio-lan8742"]
    driver = drivers["driver/drivers_eth_lan8742"]
    endpoint = endpoints["endpoint/mpilot-h753/ethernet"]
    assert component.runtime_status == "available"
    assert component.stats["placement"] == "onboard_only"
    assert component.source_path == "embedded/drivers/ethernet/lan8742"
    assert driver.runtime_status == "available"
    assert driver.implementation_paths == ["embedded/drivers/ethernet/lan8742"]
    assert endpoint.role == "board-bus"
    assert endpoint.binding_domain != "installation"
    assert endpoint.runtime_status == "available"
    assert endpoint.electrical_standard == "IEEE 802.3 100BASE-TX / STM32 RMII"


def test_onboard_only_component_cannot_be_reclassified_as_an_installation(
    tmp_path: Path,
) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    payload = json.loads(board_protocols.read_text(encoding="utf-8"))
    payload["boards"]["mpilot-h753"]["slots"]["ethernet"]["binding_domain"] = "installation"
    board_protocols.write_text(json.dumps(payload), encoding="utf-8")
    _activate(repo, components, board_protocols, protocols)

    with pytest.raises(
        catalog_mod.CatalogIntegrityError,
        match="exposes fixed onboard component.*as an installation choice",
    ):
        catalog_mod.load_hardware_catalog_v2()


def test_ac160_catalog_tuple_is_source_backed_and_runtime_selectable() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    components = {item.id: item for item in catalog.components}
    drivers = {item.id: item for item in catalog.drivers}
    endpoints = {item.id: item for item in catalog.endpoints}
    protocols = {item.id: item for item in catalog.protocols}

    component = components["component/fin-actuator-ac160"]
    driver = drivers["driver/drivers_actuator_ac160_uart"]
    protocol = protocols["protocol/ac160-rs232-v1"]
    command = endpoints["endpoint/mpilot-h753/servo_command"]
    feedback = endpoints["endpoint/mpilot-h753/servo_feedback"]

    # Runtime availability is a software reachability statement; physical
    # validation intentionally remains catalog_only until m13 HIL is captured.
    assert component.runtime_status == "available"
    assert component.physical_validation_level == "catalog_only"
    assert component.source_path == "embedded/drivers/actuator/ac160_uart"
    assert component.stats["center_count"] == 8191
    assert component.stats["counts_per_degree"] == 40
    assert component.stats["servo_ids"] == "1,2,3,4"
    assert component.stats["feedback_ports_wired"] == 3
    assert component.stats["feedback_timeout_ms"] == 500
    assert component.stats["voltage_v"] == 28.0
    assert component.stats["interface_voltage_v"] == 3.3
    assert component.stats["torque_max_Nm"] == 80.0
    assert component.stats["rate_max_dps"] == 100.0
    assert component.stats["delta_max_deg"] == 25.0
    assert component.stats["model_order"] == 2
    assert component.stats["wn_rad_s"] == 44.7

    assert driver.runtime_status == "available"
    assert driver.implementation_paths == ["embedded/drivers/actuator/ac160_uart"]
    assert driver.endpoint_ids == [command.id, feedback.id]
    assert driver.protocol_ids == [protocol.id]
    assert driver.electrical_level_v == 3.3

    assert command.runtime_status == "available"
    assert command.bus_instance == "UART4"
    assert feedback.runtime_status == "available"
    assert feedback.bus_instance == "USART3_UART7"
    for endpoint in (command, feedback):
        assert endpoint.transport == "uart"
        assert endpoint.compatible_item_ids == [component.id]
        assert endpoint.compatible_protocol_ids == [protocol.id]
        assert endpoint.electrical_level_v == 3.3
    assert protocol.transports == ["uart"]

    assert protocol.runtime_status == "available"
    assert protocol.implementation_path.endswith("ac160_uart_driver.cpp")


def test_framed_servo_can_driver_is_available_without_board_binding() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    components = {item.id: item for item in catalog.components}
    drivers = {item.id: item for item in catalog.drivers}
    protocols = {item.id: item for item in catalog.protocols}

    component = components["component/fin-actuator-framed-servo-can"]
    driver = drivers["driver/drivers_actuator_framed_servo_can"]
    protocol = protocols["protocol/framed-servo-can-v1"]

    # Driver code is available, but the physical component stays unavailable
    # for operator assignment until some board explicitly declares an endpoint.
    assert component.runtime_status == "unavailable"
    assert component.physical_validation_level == "catalog_only"
    assert component.source_path == "embedded/drivers/actuator/framed_servo_can"
    assert component.stats["can_ids_default"] == "0x101,0x102,0x103,0x104"
    assert component.stats["feedback"] == "not-defined-by-source-contract"

    assert driver.runtime_status == "available"
    assert driver.implementation_paths == [
        "embedded/drivers/actuator/framed_servo_can"
    ]
    assert driver.endpoint_ids == []
    assert driver.protocol_ids == [protocol.id]

    assert protocol.runtime_status == "available"
    assert protocol.transports == ["can", "fdcan"]
    assert protocol.driver_ids == [driver.id]
    assert protocol.implementation_path.endswith("framed_servo_can_driver.cpp")


def test_generic_protocol_driver_mapping_rejects_dangling_component(
    tmp_path: Path,
) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    rows = yaml.safe_load(protocols.read_text(encoding="utf-8"))
    framed = next(
        row for row in rows if row.get("catalog_id") == "framed-servo-can-v1"
    )
    framed["driver_component_ids"]["drivers_actuator_framed_servo_can"] = [
        "missing-framed-servo"
    ]
    protocols.write_text(yaml.safe_dump(rows, sort_keys=False), encoding="utf-8")
    _activate(repo, components, board_protocols, protocols)

    with pytest.raises(catalog_mod.CatalogIntegrityError, match="unknown component"):
        catalog_mod.load_hardware_catalog_v2()


# @req SR-DRV-DRONECAN-GPS-001
def test_dronecan_gps_catalog_tuple_is_source_backed_and_diagnostic_only() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    components = {item.id: item for item in catalog.components}
    drivers = {item.id: item for item in catalog.drivers}
    endpoints = {item.id: item for item in catalog.endpoints}
    protocols = {item.id: item for item in catalog.protocols}

    component = components["component/gps-dronecan-fix2"]
    driver = drivers["driver/drivers_gps_dronecan_fix2"]
    endpoint = endpoints["endpoint/mpilot-h753/gps_redundant"]
    protocol = protocols["protocol/dronecan-fix2-v0"]

    assert component.runtime_status == "available"
    assert component.physical_validation_level == "catalog_only"
    assert component.source_path == "embedded/drivers/gps/dronecan"
    assert component.stats["subject_dtid"] == 1063
    assert component.stats["expected_source_node_id"] == 125
    assert component.stats["bitrate_bps"] == 1_000_000
    assert component.stats["data_type_signature"] == "0xCA41E7000F37435F"
    assert component.stats["navigation_policy"] == "diagnostic_hot_standby_only"
    assert component.stats["donor_validation_level"] == "donor_bench_only"

    assert driver.runtime_status == "available"
    assert driver.implementation_paths == ["embedded/drivers/gps/dronecan"]
    assert driver.endpoint_ids == [endpoint.id]
    assert driver.protocol_ids == [protocol.id]
    assert driver.electrical_level_v == 3.3

    assert endpoint.runtime_status == "available"
    assert endpoint.transport == "can"
    assert endpoint.bus_instance == "FDCAN1"
    assert endpoint.compatible_item_ids == [component.id]
    assert endpoint.compatible_protocol_ids == [protocol.id]

    assert protocol.runtime_status == "available"
    assert protocol.driver_ids == [driver.id]
    assert protocol.implementation_path.endswith("dronecan_gps_driver.cpp")


def test_power_slots_resolve_to_distinct_real_parts_without_battery_alias() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    component_ids = {item.id for item in catalog.components}
    assert "component/bms-bq40z80" in component_ids
    assert "component/power-monitor-ina226" in component_ids
    assert "component/power-monitor-ina228" in component_ids
    assert all(
        "battery-6s-5000" not in endpoint.compatible_item_ids for endpoint in catalog.endpoints
    )
    power_bindings = {
        item
        for endpoint in catalog.endpoints
        if endpoint.role in {"bms", "power-monitor"}
        for item in endpoint.compatible_item_ids
    }
    assert power_bindings == {
        "component/bms-bq40z80",
        "component/power-monitor-ina226",
        "component/power-monitor-ina228",
    }


def test_pending_driver_tokens_and_their_endpoints_are_unavailable() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    pending_drivers = [driver for driver in catalog.drivers if "_pending" in driver.token]
    assert pending_drivers
    assert all(driver.runtime_status == "unavailable" for driver in pending_drivers)
    pending_ids = {driver.id for driver in pending_drivers}
    pending_endpoints = [
        endpoint for endpoint in catalog.endpoints if endpoint.driver_id in pending_ids
    ]
    assert pending_endpoints
    assert all(endpoint.runtime_status == "unavailable" for endpoint in pending_endpoints)
    assert all(endpoint.unavailable_reason for endpoint in pending_endpoints)


def test_bsp_autowired_driver_tokens_are_runtime_selectable() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    drivers = {driver.id: driver for driver in catalog.drivers}
    endpoints = {endpoint.id: endpoint for endpoint in catalog.endpoints}
    wired = {
        "pixhawk-6x": {
            "imu_primary": "driver/drivers_imu_icm45686",
            "imu_redundant_0": "driver/drivers_imu_icm45686",
            "imu_redundant_1": "driver/drivers_imu_icm45686",
        },
        "micoair-h743": {
            "imu_primary": "driver/drivers_imu_bmi270",
            "imu_redundant_0": "driver/drivers_imu_bmi088",
        },
        "mpilot-h753": {
            "servo_command": "driver/drivers_actuator_ac160_uart",
            "servo_feedback": "driver/drivers_actuator_ac160_uart",
        },
    }
    for board_id, slots in wired.items():
        for slot, driver_id in slots.items():
            endpoint_id = f"endpoint/{board_id}/{slot}"
            assert drivers[driver_id].runtime_status == "available"
            assert endpoints[endpoint_id].driver_id == driver_id
            assert endpoints[endpoint_id].runtime_status == "available"

    # FM25V05 now carries the sourced manufacturer electrical contract used by
    # both the Badr and mPilot fixed onboard endpoints.
    badr_fram = endpoints["endpoint/badr3-h753/config_fram"]
    assert drivers["driver/drivers_storage_fm25v05"].runtime_status == "available"
    assert badr_fram.driver_id == "driver/drivers_storage_fm25v05"
    assert badr_fram.compatible_item_ids == ["component/storage-fm25v05"]
    assert badr_fram.runtime_status == "available"
    assert badr_fram.unavailable_reason is None

    # A real barometer driver likewise cannot compensate for an absent
    # DRDY-or-polling contract on its exact board endpoint.
    badr_baro = endpoints["endpoint/badr3-h753/baro"]
    assert drivers["driver/drivers_baro_bmp388"].runtime_status == "available"
    assert badr_baro.runtime_status == "unavailable"
    assert "DRDY/polling" in (badr_baro.unavailable_reason or "")

    # Pixhawk's INA226 now reaches the production I2C1 + brownout path.
    pixhawk_power = endpoints["endpoint/pixhawk-6x/power_monitor"]
    assert pixhawk_power.driver_id == "driver/drivers_power_ina226"
    assert pixhawk_power.runtime_status == "available"


def test_every_catalog_cross_reference_is_closed() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    endpoint_ids = {item.id for item in catalog.endpoints}
    driver_ids = {item.id for item in catalog.drivers}
    protocol_ids = {item.id for item in catalog.protocols}
    item_ids = {
        *(item.id for item in catalog.boards),
        *(item.id for item in catalog.components),
    }
    for board in catalog.boards:
        assert set(board.endpoint_ids) <= endpoint_ids
        assert set(board.driver_ids) <= driver_ids
        assert all(
            endpoint.board_id == board.id
            for endpoint in catalog.endpoints
            if endpoint.id in board.endpoint_ids
        )
    for endpoint in catalog.endpoints:
        assert endpoint.driver_id in driver_ids
        assert set(endpoint.compatible_item_ids) <= item_ids
        assert set(endpoint.compatible_protocol_ids) <= protocol_ids
    for driver in catalog.drivers:
        assert set(driver.endpoint_ids) <= endpoint_ids
        assert set(driver.component_ids) <= item_ids
        assert set(driver.protocol_ids) <= protocol_ids
    for protocol in catalog.protocols:
        assert set(protocol.driver_ids) <= driver_ids
        for driver_id in protocol.driver_ids:
            driver = next(item for item in catalog.drivers if item.id == driver_id)
            assert protocol.id in driver.protocol_ids


def test_protocol_availability_requires_real_code_but_not_a_pending_bsp_binding() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    protocols = {item.id: item for item in catalog.protocols}
    drivers = {item.id: item for item in catalog.drivers}

    ubx = protocols["protocol/ubx"]
    assert ubx.runtime_status == "available"
    assert ubx.implementation_path == "embedded/drivers/gps/ubx/ubx_driver.cpp"
    assert ubx.driver_ids
    assert drivers["driver/drivers_gps_ublox"].runtime_status == "available"
    assert drivers["driver/drivers_gps_ublox_pending"].runtime_status == "unavailable"

    dshot = protocols["protocol/dshot"]
    assert dshot.runtime_status == "available"
    assert dshot.implementation_path == "embedded/drivers/actuator/pwm_dshot/pwm_dshot_driver.cpp"
    assert dshot.driver_ids
    assert drivers["driver/drivers_servo_pwm_dshot"].runtime_status == "available"
    assert "driver/drivers_servo_pwm_dshot_pending" not in drivers

    ac160 = protocols["protocol/ac160-rs232-v1"]
    assert ac160.runtime_status == "available"
    assert ac160.driver_ids == ["driver/drivers_actuator_ac160_uart"]
    assert all(drivers[item].runtime_status == "available" for item in ac160.driver_ids)

    for protocol_id in ("protocol/mavlink-v2", "protocol/cyphal-v1", "protocol/sbus"):
        protocol = protocols[protocol_id]
        assert protocol.runtime_status == "unavailable"
        assert protocol.unavailable_reason


@pytest.mark.essential
def test_pixhawk_v8_candidate_matches_the_firmware_runtime_tuple() -> None:
    """The UI/backend candidate must be exactly consumable by board bring-up."""

    catalog = catalog_mod.load_hardware_catalog_v2()
    board = next(item for item in catalog.boards if item.id == "board/pixhawk-6x")
    candidate, reasons = catalog_mod._derive_catalog_configuration_candidate(
        board_id=board.id,
        profile=board.profile,
        dal_target=board.dal_target,
        components=catalog.components,
        endpoints=catalog.endpoints,
        drivers=catalog.drivers,
    )
    assert candidate is not None, reasons
    assert candidate["board"]["variant_id"] == "V6X_8"
    assignments = {
        row["board_endpoint_id"]: (
            row["driver_id"],
            row["transport"],
            row["bus_instance"],
            row["address_or_node"],
            row["application_protocol_id"],
        )
        for row in candidate["assignments"]
    }
    assert assignments == {
        "endpoint/pixhawk-6x/imu_primary": (
            "driver/drivers_imu_icm45686",
            "spi",
            "SPI1",
            None,
            None,
        ),
        "endpoint/pixhawk-6x/imu_redundant_0": (
            "driver/drivers_imu_icm45686",
            "spi",
            "SPI2",
            None,
            None,
        ),
        "endpoint/pixhawk-6x/imu_redundant_1": (
            "driver/drivers_imu_icm45686",
            "spi",
            "SPI3",
            None,
            None,
        ),
        "endpoint/pixhawk-6x/gps": (
            "driver/drivers_gps_ublox",
            "uart",
            "USART1",
            None,
            "protocol/ubx",
        ),
        "endpoint/pixhawk-6x/telemetry": (
            "driver/drivers_uart_telemetry",
            "uart",
            "UART7",
            None,
            "protocol/rfd900x-transparent-uart",
        ),
        "endpoint/pixhawk-6x/battery_bms": (
            "driver/drivers_power_bq40z80",
            "smbus",
            "battery SMBus",
            "0x0b",
            None,
        ),
        "endpoint/pixhawk-6x/baro": ("driver/drivers_baro_icp201", "i2c", "I2C4", "0x64", None),
        "endpoint/pixhawk-6x/mag": ("driver/drivers_mag_bmm150", "i2c", "I2C4", "0x10", None),
    }
    protocols = {item.id: item for item in catalog.protocols}
    assert protocols["protocol/rfd900x-transparent-uart"].dal_target == "B"

    bms_candidates, bms_defects = catalog_mod._binding_candidates_for_roles(
        roles=frozenset({"bms"}),
        profile=board.profile,
        endpoints=[item for item in catalog.endpoints if item.board_id == board.id],
        drivers_by_id={item.id: item for item in catalog.drivers},
        components_by_id={item.id: item for item in catalog.components},
    )
    assert not bms_defects
    assert [(row[0].id, row[1].id, row[2], row[0].transport) for row in bms_candidates] == [
        (
            "endpoint/pixhawk-6x/battery_bms",
            "component/bms-bq40z80",
            "0x0b",
            "smbus",
        )
    ]

    power_candidates, power_defects = catalog_mod._binding_candidates_for_roles(
        roles=frozenset({"power-monitor"}),
        profile=board.profile,
        endpoints=[item for item in catalog.endpoints if item.board_id == board.id],
        drivers_by_id={item.id: item for item in catalog.drivers},
        components_by_id={item.id: item for item in catalog.components},
    )
    assert not power_defects
    assert [(row[0].id, row[1].id, row[2], row[0].transport) for row in power_candidates] == [
        (
            "endpoint/pixhawk-6x/power_monitor",
            "component/power-monitor-ina226",
            "0x41",
            "i2c",
        ),
        (
            "endpoint/pixhawk-6x/power_monitor",
            "component/power-monitor-ina228",
            "0x40",
            "i2c",
        ),
    ]


@pytest.mark.essential
def test_live_catalog_board_status_requires_runtime_authoring_pipeline(
    tmp_path: Path,
) -> None:
    """Runtime availability stays distinct from certification readiness.

    A source-backed tuple may materialize even when a manufacturer publishes
    only typical current.  The validator must preserve that as an explicit
    sign-off blocker until the operator authors an approved engineering limit;
    it must not downgrade the implemented board/driver path to "unavailable".
    """

    from m13_py.server import hardware_configurations as hc
    from m13_py.server import hardware_materializer

    catalog = catalog_mod.load_hardware_catalog_v2()
    available_ids: list[str] = []
    for board in catalog.boards:
        candidate, reasons = catalog_mod._derive_catalog_configuration_candidate(
            board_id=board.id,
            profile=board.profile,
            dal_target=board.dal_target,
            components=catalog.components,
            endpoints=catalog.endpoints,
            drivers=catalog.drivers,
        )
        if candidate is None:
            assert reasons
            assert board.runtime_status == "disabled"
            reason = board.unavailable_reason or ""
            assert "Canonical host configuration is not feasible" in reason
            assert all(item in reason for item in reasons)
            continue

        available_ids.append(board.id)
        assert board.runtime_status == "available"
        configuration = hc.HardwareConfigurationV2.model_validate(candidate)
        configuration_id = "catalog-feasibility-" + board.id.removeprefix("board/")
        stamped, configuration_hash, topology_fingerprint = hc._stamp_configuration(
            configuration,
            catalog.snapshot_sha256,
            configuration_id=configuration_id,
            version=1,
        )
        now = datetime(2026, 7, 21, tzinfo=timezone.utc)
        record = hc.HardwareConfigurationRecord(
            configuration_id=configuration_id,
            owner_actor="catalog-feasibility-test",
            version=1,
            configuration=stamped,
            configuration_hash=configuration_hash,
            topology_fingerprint=topology_fingerprint,
            catalog_snapshot_sha256=catalog.snapshot_sha256,
            created_at=now,
            updated_at=now,
        )
        verdict = hc.validate_configuration_record(record)
        blocking_codes = {item.code for item in verdict.findings if item.severity == "error"}
        if verdict.ok:
            assert not blocking_codes
        else:
            assert blocking_codes == {"component-power-worst-case-unproven"}
        result = hardware_materializer.materialize_hardware_configuration(
            {
                "configuration_id": record.configuration_id,
                "version": record.version,
                "configuration": record.configuration.model_dump(mode="json"),
            },
            catalog.snapshot_sha256,
            tmp_path / board.id.removeprefix("board/"),
        )
        manifest = json.loads(result.manifest_path.read_text(encoding="ascii"))
        assert manifest["board_component_id"] == board.id
        assert manifest["configuration_hash"] == record.configuration_hash

    assert available_ids == [
        "board/micoair-h743",
        "board/mpilot-h753",
        "board/pixhawk-6x",
    ]
    disabled = {item.id: item.unavailable_reason or "" for item in catalog.boards}
    assert "board-dal-undeclared" in disabled["board/badr3-h753"]
    assert disabled["board/micoair-h743"] == ""
    assert disabled["board/mpilot-h753"] == ""
    assert disabled["board/pixhawk-6x"] == ""


def test_runtime_catalog_contains_no_transitional_alias_fields() -> None:
    catalog = catalog_mod.load_hardware_catalog_v2()
    payload = catalog.model_dump(mode="json")
    assert "migrations" not in payload
    for collection in ("boards", "components", "protocols"):
        for item in payload[collection]:
            assert "legacy_id" not in item
            assert "legacy_aliases" not in item


def test_snapshot_is_deterministic_and_auto_refreshes_with_source_content(
    tmp_path: Path,
) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    _activate(repo, components, board_protocols, protocols)
    first = catalog_mod.load_hardware_catalog_v2().snapshot_sha256
    catalog_mod.load_hardware_catalog_v2.cache_clear()
    second = catalog_mod.load_hardware_catalog_v2().snapshot_sha256
    assert first == second

    raw = json.loads(components.read_text(encoding="utf-8"))
    target = next(row for row in raw["components"] if row["id"] == "imu-bmi088")
    target["name"] = "BMI088 non-default hash probe"
    components.write_text(json.dumps(raw), encoding="utf-8")
    # No explicit cache clear: the live server must observe regenerated source
    # catalogs even though its reload watcher only covers py_glue/m13_py.
    third = catalog_mod.load_hardware_catalog_v2().snapshot_sha256
    assert third != first


def test_board_without_embedded_bsp_is_retained_but_disabled(tmp_path: Path) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    raw = json.loads(board_protocols.read_text(encoding="utf-8"))
    bsp_path = repo / raw["boards"]["pixhawk-6x"]["source_bsp"]
    bsp_path.unlink()
    _activate(repo, components, board_protocols, protocols)

    catalog = catalog_mod.load_hardware_catalog_v2()
    board = next(item for item in catalog.boards if item.id == "board/pixhawk-6x")
    assert board.runtime_status == "disabled"
    assert "missing source" in (board.unavailable_reason or "")
    assert board.endpoint_ids
    bound_endpoints = [item for item in catalog.endpoints if item.board_id == board.id]
    assert all(item.runtime_status == "disabled" for item in bound_endpoints)


def test_dangling_bsp_component_id_fails_loud_and_http_returns_500(
    tmp_path: Path,
) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    raw = json.loads(board_protocols.read_text(encoding="utf-8"))
    raw["boards"]["pixhawk-6x"]["slots"]["imu_primary"]["component_ids"] = ["imu-does-not-exist"]
    board_protocols.write_text(json.dumps(raw), encoding="utf-8")
    _activate(repo, components, board_protocols, protocols)

    with pytest.raises(catalog_mod.CatalogIntegrityError, match="dangling BSP"):
        catalog_mod.load_hardware_catalog_v2()
    response = _test_client().get("/api/hardware/catalog")
    assert response.status_code == 500
    assert "imu-does-not-exist" in response.json()["detail"]


def test_duplicate_component_id_fails_loud(tmp_path: Path) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    raw = json.loads(components.read_text(encoding="utf-8"))
    raw["components"].append(dict(raw["components"][0]))
    components.write_text(json.dumps(raw), encoding="utf-8")
    _activate(repo, components, board_protocols, protocols)
    with pytest.raises(catalog_mod.CatalogIntegrityError, match="duplicate component id"):
        catalog_mod.load_hardware_catalog_v2()


def test_duplicate_protocol_id_fails_loud(tmp_path: Path) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    raw = yaml.safe_load(protocols.read_text(encoding="utf-8"))
    raw.append(dict(raw[0]))
    protocols.write_text(yaml.safe_dump(raw), encoding="utf-8")
    _activate(repo, components, board_protocols, protocols)
    with pytest.raises(catalog_mod.CatalogIntegrityError, match="duplicate protocol id"):
        catalog_mod.load_hardware_catalog_v2()


def test_invalid_physical_validation_level_fails_loud(tmp_path: Path) -> None:
    repo, components, board_protocols, protocols = _copy_sources(tmp_path)
    raw = json.loads(components.read_text(encoding="utf-8"))
    target = next(row for row in raw["components"] if row["id"] == "mpilot-h753")
    target["stats"]["physical_validation_level"] = "bench_observed"
    components.write_text(json.dumps(raw), encoding="utf-8")
    _activate(repo, components, board_protocols, protocols)

    with pytest.raises(
        catalog_mod.CatalogIntegrityError,
        match="physical_validation_level has invalid value",
    ):
        catalog_mod.load_hardware_catalog_v2()


def test_missing_source_returns_503(tmp_path: Path) -> None:
    missing = tmp_path / "missing-components.json"
    catalog_mod._set_catalog_paths_for_tests(
        repo_root=ROOT,
        components=missing,
        board_protocols=ROOT / "data/components/board_protocols.generated.json",
        protocols=ROOT / "data/hw_catalog/protocols.yaml",
    )
    response = _test_client().get("/api/hardware/catalog")
    assert response.status_code == 503
    assert "missing" in response.json()["detail"]


def test_response_models_forbid_undeclared_fields() -> None:
    payload = catalog_mod.load_hardware_catalog_v2().model_dump(mode="json")
    payload["silent_future_field"] = True
    with pytest.raises(ValidationError, match="extra_forbidden"):
        catalog_mod.HardwareCatalogV2.model_validate(payload)
