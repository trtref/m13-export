from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
EXTRACTOR_PATH = ROOT / "tools" / "extract_board_protocols.py"
GATE_PATH = ROOT / "tools" / "check_board_protocols_truth.py"


def _load_module(path: Path, name: str):
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _write_minimal_tree(root: Path) -> None:
    board = root / "embedded" / "boards" / "pixhawk-6x"
    _write_yaml(
        board / "board.yaml",
        {
            "schema_version": 1,
            "board_id": "pixhawk-6x",
            "display_name": "Pixhawk test",
            "mcu": {"part_number": "STM32H753IIK6"},
            "sensors": {
                "imu_redundant": [
                    {"part": "ICM-42688-P", "bus": "spi"},
                    {"part": "BMI088", "bus": "spi"},
                ],
            },
        },
    )
    (board / "default.bsp").write_text(
        "\n".join(
            [
                "schema_version: 1",
                "board_id: pixhawk-6x",
                "drivers:",
                "  imu_redundant_1: drivers_imu_bmi088_pending # SPI3, gyro+accel",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (board / "pin_map.hpp").write_text(
        "\n".join(
            [
                "inline constexpr PinDesc SPI3_BMI088_GYRO_CS    {Port::I, 8};",
                "inline constexpr PinDesc SPI3_BMI088_ACCEL_CS   {Port::I, 4};",
                "",
            ]
        ),
        encoding="utf-8",
    )
    page_root = root / "web" / "src" / "views" / "stage6"
    page_root.mkdir(parents=True, exist_ok=True)
    (page_root / "HardwareConfiguratorView.vue").write_text(
        'HardwareTopologyCanvas currentProbePlan probe_channel_ids '
        'captureEvidence "comms"\n',
        encoding="utf-8",
    )


def _write_generated(root: Path) -> None:
    extractor = _load_module(EXTRACTOR_PATH, f"extract_board_protocols_{id(root)}")
    out = root / "data" / "components" / "board_protocols.generated.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        extractor.render_catalog(extractor.build_catalog(root)),
        encoding="utf-8",
    )


def test_live_board_protocol_truth_gate_passes() -> None:
    gate = _load_module(GATE_PATH, "check_board_protocols_truth_live")
    summary = gate.run_checks(ROOT)
    assert summary["issues"] == []
    assert summary["board_count"] >= 4


def test_generated_protocol_catalog_is_deterministic() -> None:
    extractor = _load_module(EXTRACTOR_PATH, "extract_board_protocols_live")
    expected = extractor.render_catalog(extractor.build_catalog(ROOT))
    actual = (ROOT / "data" / "components" / "board_protocols.generated.json").read_text(
        encoding="utf-8"
    )
    assert actual == expected


def test_live_endpoint_facts_preserve_known_drdy_and_unknowns() -> None:
    extractor = _load_module(EXTRACTOR_PATH, "extract_board_protocols_facts")
    generated = extractor.build_catalog(ROOT)
    pixhawk = generated["boards"]["pixhawk-6x"]["slots"]
    assert pixhawk["imu_redundant_0"]["data_ready_mode"] == "dedicated"
    assert pixhawk["imu_redundant_0"]["data_ready_pin_aliases"] == ["PA10"]
    assert pixhawk["imu_redundant_0"]["bandwidth_hz"] == 1000.0
    assert pixhawk["imu_redundant_0"]["capacity"] == 1
    assert pixhawk["gps"]["data_ready_mode"] == "not_applicable"
    assert pixhawk["gps"]["data_ready_pin_aliases"] == []


def test_mpilot_protocol_projection_preserves_bench_buses_and_ac160_authority() -> None:
    extractor = _load_module(EXTRACTOR_PATH, "extract_board_protocols_mpilot")
    generated = extractor.build_catalog(ROOT)
    slots = generated["boards"]["mpilot-h753"]["slots"]

    assert slots["imu_primary"]["bus_name"] == "SPI3"
    assert slots["imu_primary"]["pin_alias"] == "CS=PI4"
    assert slots["imu_primary"]["data_ready_mode"] == "dedicated"
    assert slots["imu_primary"]["data_ready_pin_aliases"] == ["PI7"]
    assert slots["imu_primary"]["component_ids"] == ["imu-lins688bf"]
    assert slots["imu_primary"]["power_supply_voltage_v"] == 3.3
    assert slots["imu_primary"]["power_current_limit_a"] == 0.25
    assert slots["imu_primary"]["power_limit_kind"] == (
        "reference_design_regulator_capacity"
    )
    assert slots["imu_primary"]["power_limit_source"] == (
        "docs/validation/mpilot-h753/catalog_sources_2026-08-02.md"
    )
    assert slots["imu_redundant_0"]["bus_name"] == "SPI1"
    assert slots["imu_redundant_0"]["bandwidth_hz"] == 1600.0
    assert slots["imu_redundant_0"]["data_ready_pin_aliases"] == ["PF2"]
    assert slots["imu_redundant_0"]["power_supply_voltage_v"] == 3.3
    assert slots["imu_redundant_0"]["power_current_limit_a"] == 0.25
    assert slots["imu_redundant_0"]["power_limit_kind"] == (
        "reference_design_regulator_capacity"
    )
    assert slots["imu_redundant_1"]["bus_name"] == "SPI2"
    assert slots["imu_redundant_1"]["pin_alias"] == "CS=PH5"
    assert slots["imu_redundant_1"]["data_ready_pin_aliases"] == ["PA10"]
    assert slots["imu_redundant_1"]["component_ids"] == ["imu-iim42652"]

    assert slots["gps_primary"]["bus_name"] == "UART5"
    assert slots["gps_primary"]["compatible_driver_tokens"] == [
        "drivers_gps_navdata160",
        "drivers_gps_ublox",
    ]
    assert slots["gps_primary"]["component_ids"] == [
        "gps-navdata160",
        "gps-ubx",
    ]
    assert slots["gps_primary"]["driver_component_ids"] == {
        "drivers_gps_navdata160": ["gps-navdata160"],
        "drivers_gps_ublox": ["gps-ubx"],
    }
    assert slots["gps_redundant"]["bus_name"] == "FDCAN1"
    assert slots["gps_redundant"]["address_or_node"] == "125"
    assert slots["baro"]["address_or_node"] == "0x76"
    assert slots["power_monitor_pm1"]["address_or_node"] == "0x41"
    assert slots["power_monitor_pm2"]["address_or_node"] == "0x41"
    assert slots["telemetry"]["bus_name"] == "UART5"
    assert slots["telemetry"]["driver_token"] == "drivers_uart_telemetry"
    assert slots["seeker"]["bus_name"] == "UART8"
    assert slots["seeker"]["protocol"] == "UART"
    assert slots["seeker"]["pin_alias"] == (
        "PE0 RX/PE1 TX AF8; P6 GPS2; 3.3 V TTL"
    )
    assert slots["seeker"]["bandwidth_hz"] == 50.0
    assert slots["seeker"]["binding_domain"] == "installation"
    assert slots["seeker"]["driver_token"] == "drivers_seeker_serial"
    assert slots["seeker"]["component_ids"] == ["seeker-gimbal-ir-serial"]
    assert slots["config_eeprom"]["pin_alias"] == "0x51"
    assert slots["fuze"]["bus_name"] == "FDCAN2"
    assert slots["ignition"]["bus_name"] == "FDCAN2"
    assert slots["servo_command"]["bus_name"] == "UART4"
    assert slots["servo_feedback"]["bus_name"] == "USART3_UART7"
    assert slots["servo"]["bus_name"] == "USART6:PX4IO:P9"
    assert slots["servo"]["pin_alias"] == "P9 IO_CH1..6"
    assert slots["servo"]["bandwidth_hz"] == 400.0
    assert slots["servo"]["driver_token"] == "drivers_servo_pwm_dshot"
    assert slots["servo_can"]["bus_name"] == "FDCAN1"
    assert slots["servo_can"]["pin_alias"] == "500 kbps external CAN connector"
    assert slots["servo_can"]["driver_token"] == "drivers_servo_xqpower_can"

    assert slots["config_eeprom"]["component_ids"] == ["storage-24lc64"]
    assert slots["servo_command"]["component_ids"] == ["fin-actuator-ac160"]
    assert slots["servo_command"]["driver_token"] == "drivers_actuator_ac160_uart"
    assert slots["servo_feedback"]["driver_token"] == "drivers_actuator_ac160_uart"
    assert slots["imu_primary"]["binding_domain"] == "onboard"
    assert slots["gps_primary"]["binding_domain"] == "installation"
    assert slots["servo_command"]["required_peer_slots"] == ["servo_feedback"]
    assert slots["servo_feedback"]["required_peer_slots"] == ["servo_command"]


def test_negative_driver_binding_domain_overlap_is_blocked(tmp_path: Path) -> None:
    extractor = _load_module(
        EXTRACTOR_PATH, "extract_board_protocols_binding_overlap"
    )
    _write_minimal_tree(tmp_path)
    bsp = tmp_path / "embedded" / "boards" / "pixhawk-6x" / "default.bsp"
    bsp.write_text(
        bsp.read_text(encoding="utf-8")
        + "\n"
        + "onboard_drivers:\n"
        + "  imu_redundant_1:\n"
        + "    - drivers_imu_bmi088_pending\n"
        + "installation_drivers:\n"
        + "  imu_redundant_1:\n"
        + "    - drivers_imu_bmi088_pending\n",
        encoding="utf-8",
    )

    with pytest.raises(extractor.ProtocolBuildError, match="domains overlap"):
        extractor.build_catalog(tmp_path)


def test_negative_orphan_endpoint_power_allocation_is_blocked(tmp_path: Path) -> None:
    extractor = _load_module(
        EXTRACTOR_PATH, "extract_board_protocols_orphan_power_allocation"
    )
    _write_minimal_tree(tmp_path)
    board_path = tmp_path / "embedded" / "boards" / "pixhawk-6x" / "board.yaml"
    board = yaml.safe_load(board_path.read_text(encoding="utf-8"))
    board["power"] = {
        "endpoint_allocations": {
            "imu_primary": {
                "rail_id": "VDD_3V3_SENSORS3",
                "supply_voltage_v": 3.3,
                "current_limit_a": 0.25,
                "limit_basis": "reference_design_regulator_capacity",
                "source": "docs/validation/test-sensor-rail.md",
            }
        }
    }
    _write_yaml(board_path, board)

    with pytest.raises(extractor.ProtocolBuildError, match="absent from default.bsp"):
        extractor.build_catalog(tmp_path)


def test_negative_onboard_slot_cannot_offer_driver_choices(tmp_path: Path) -> None:
    extractor = _load_module(
        EXTRACTOR_PATH, "extract_board_protocols_onboard_driver_choices"
    )
    _write_minimal_tree(tmp_path)
    bsp = tmp_path / "embedded" / "boards" / "pixhawk-6x" / "default.bsp"
    bsp.write_text(
        bsp.read_text(encoding="utf-8")
        + "\n"
        + "onboard_drivers:\n"
        + "  imu_redundant_1:\n"
        + "    - drivers_imu_bmi088_pending\n"
        + "    - drivers_imu_icm45686\n",
        encoding="utf-8",
    )

    with pytest.raises(extractor.ProtocolBuildError, match="exactly one driver"):
        extractor.build_catalog(tmp_path)


def test_negative_required_peer_relation_must_be_reciprocal(tmp_path: Path) -> None:
    extractor = _load_module(
        EXTRACTOR_PATH, "extract_board_protocols_nonreciprocal_peer"
    )
    _write_minimal_tree(tmp_path)
    bsp = tmp_path / "embedded" / "boards" / "pixhawk-6x" / "default.bsp"
    bsp.write_text(
        bsp.read_text(encoding="utf-8")
        + "\n"
        + "required_peer_endpoints:\n"
        + "  imu_redundant_1:\n"
        + "    - imu_primary\n",
        encoding="utf-8",
    )

    with pytest.raises(extractor.ProtocolBuildError, match="must be reciprocal"):
        extractor.build_catalog(tmp_path)


def test_negative_malformed_endpoint_fact_is_blocked(tmp_path: Path) -> None:
    gate = _load_module(GATE_PATH, "check_board_protocols_truth_bad_fact")
    _write_minimal_tree(tmp_path)
    _write_generated(tmp_path)
    generated_path = tmp_path / "data" / "components" / "board_protocols.generated.json"
    data = json.loads(generated_path.read_text(encoding="utf-8"))
    slot = data["boards"]["pixhawk-6x"]["slots"]["imu_redundant_1"]
    slot["data_ready_mode"] = "dedicated"
    slot["data_ready_pin_aliases"] = []
    generated_path.write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    summary = gate.run_checks(tmp_path)
    assert any("dedicated DRDY lacks a pin alias" in issue for issue in summary["issues"])


def test_negative_wrong_pixhawk_bmi088_bus_is_blocked(tmp_path: Path) -> None:
    gate = _load_module(GATE_PATH, "check_board_protocols_truth_wrong_bus")
    _write_minimal_tree(tmp_path)
    _write_generated(tmp_path)
    generated_path = tmp_path / "data" / "components" / "board_protocols.generated.json"
    data = json.loads(generated_path.read_text(encoding="utf-8"))
    data["boards"]["pixhawk-6x"]["slots"]["imu_redundant_1"]["bus_name"] = "CAN1"
    generated_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    summary = gate.run_checks(tmp_path)
    assert any("imu-bmi088 must map to SPI3" in issue for issue in summary["issues"])


def test_negative_workspace_fabricated_can_id_is_blocked(tmp_path: Path) -> None:
    gate = _load_module(GATE_PATH, "check_board_protocols_truth_workspace")
    _write_minimal_tree(tmp_path)
    _write_generated(tmp_path)
    workspace = (
        tmp_path / "web" / "src" / "views" / "stage6" / "HardwareConfiguratorView.vue"
    )
    workspace.write_text(
        'HardwareTopologyCanvas currentProbePlan probe_channel_ids '
        'captureEvidence "comms" 0x110\n',
        encoding="utf-8",
    )

    summary = gate.run_checks(tmp_path)
    assert any("0x110" in issue for issue in summary["issues"])


def test_negative_workspace_missing_server_evidence_consumer_is_blocked(
    tmp_path: Path,
) -> None:
    gate = _load_module(GATE_PATH, "check_board_protocols_truth_evidence")
    _write_minimal_tree(tmp_path)
    _write_generated(tmp_path)
    workspace = (
        tmp_path / "web" / "src" / "views" / "stage6" / "HardwareConfiguratorView.vue"
    )
    workspace.write_text(
        'HardwareTopologyCanvas currentProbePlan probe_channel_ids "comms"\n',
        encoding="utf-8",
    )

    summary = gate.run_checks(tmp_path)
    assert any("captureEvidence" in issue for issue in summary["issues"])
