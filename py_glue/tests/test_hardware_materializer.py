"""HardwareConfigurationV2 → firmware materialization acceptance tests.

@req SR-HARDWARE-CONFIG-MATERIALIZATION-001
@req SR-DEP-001
@req Rule #9 Rule #13 Rule #14 Rule #20 Rule #59 Rule #101
"""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest


_HERE = Path(__file__).resolve()
_ROOT = _HERE.parents[2]
_PY_GLUE = _ROOT / "py_glue"
if str(_PY_GLUE) not in sys.path:
    sys.path.insert(0, str(_PY_GLUE))

from m13_py.server.hardware_materializer import (  # noqa: E402
    HardwareMaterializationError,
    materialize_hardware_configuration,
)


_CATALOG_HASH = "1a" * 32
_TOPOLOGY_HASH = "2b" * 32
_VEHICLE_HASH = "3c" * 32
_OUTPUT_NAMES = (
    "hardware_configuration.manifest.json",
    "hardware_configuration.generated.hpp",
    "hardware_configuration.generated.cpp",
    "hardware_configuration.cmake",
)


def _snapshot() -> dict[str, Any]:
    return {
        "schema_version": 2,
        "configuration_id": "4ea19850-3f63-4bb3-b0bb-a121d5796214",
        "version": 7,
        "identity": {
            "vehicle_id": "38e6db48-c4a0-45b0-896b-ef52e8e1d85e",
            "vehicle_signed_hash": _VEHICLE_HASH,
        },
        "board": {
            "component_id": "board/pixhawk-6x",
            "board_profile": "mcu",
        },
        "components": [
            {
                "instance_id": "imu-primary",
                "catalog_id": "component/bmi088",
                "role": "imu",
                "redundancy_group": "navigation-a",
            },
            {
                "instance_id": "gps-primary",
                "catalog_id": "component/ublox-zed-f9p",
                "role": "gps",
                "redundancy_group": None,
            },
            {
                "instance_id": "battery-main",
                "catalog_id": "component/6s-lipo",
                "role": "battery",
                "redundancy_group": None,
            },
        ],
        "assignments": [
            {
                "component_instance_id": "imu-primary",
                "board_endpoint_id": "endpoint/pixhawk-6x/i2c2",
                "transport": "i2c",
                "bus_instance": "I2C2",
                "address_or_node": "0x68",
                "application_protocol_id": "protocol/bosch-register-map",
                "driver_id": "driver/bmi088",
                "power_rail_id": "rail/sensors-3v3",
                "connector_id": "J2",
                "pin_aliases": ["PB11", "PB10"],
            },
            {
                "component_instance_id": "gps-primary",
                "board_endpoint_id": "endpoint/pixhawk-6x/uart4",
                "transport": "uart",
                "bus_instance": "UART4",
                "address_or_node": None,
                "application_protocol_id": "protocol/ubx",
                "driver_id": "driver/ubx",
                "power_rail_id": "rail/peripheral-5v",
                "connector_id": "J5",
                "pin_aliases": ["PA1", "PA0"],
            },
        ],
        "power": {
            "battery_instance_id": "battery-main",
            "rails": [
                {
                    "rail_id": "rail/sensors-3v3",
                    "nominal_voltage_v": 3.3,
                    "current_limit_a": 2.0,
                    "source_instance_id": "battery-main",
                },
                {
                    "rail_id": "rail/peripheral-5v",
                    "nominal_voltage_v": 5.0,
                    "current_limit_a": 3.0,
                    "source_instance_id": "battery-main",
                },
            ],
            "known_loads": [
                {
                    "component_instance_id": "imu-primary",
                    "rail_id": "rail/sensors-3v3",
                    "current_max_a": 0.25,
                    "evidence_basis": "engineering_limit",
                },
                {
                    "component_instance_id": "gps-primary",
                    "rail_id": "rail/peripheral-5v",
                    "current_max_a": 0.8,
                    "evidence_basis": "engineering_limit",
                },
            ],
        },
        "applicability": {
            "vehicle_family": "single_stage_tactical",
            "stabilization_mode": "fin",
            "target_profile": "mcu",
        },
        "validation": {
            "catalog_snapshot_sha256": _CATALOG_HASH,
            "topology_fingerprint": _TOPOLOGY_HASH,
        },
    }


def _reverse_mapping_order(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _reverse_mapping_order(child)
            for key, child in reversed(list(value.items()))
        }
    if isinstance(value, list):
        return [_reverse_mapping_order(child) for child in value]
    return value


def _ac160_snapshot() -> dict[str, Any]:
    snapshot = _snapshot()
    snapshot["board"] = {
        "component_id": "board/mpilot-h753",
        "board_profile": "mcu",
    }
    snapshot["components"] = [
        {
            "instance_id": "fin-actuator-primary",
            "catalog_id": "component/fin-actuator-ac160",
            "role": "fin-actuator",
            "redundancy_group": None,
        },
        {
            "instance_id": "battery-main",
            "catalog_id": "component/6s-lipo",
            "role": "battery",
            "redundancy_group": None,
        },
    ]
    common = {
        "component_instance_id": "fin-actuator-primary",
        "transport": "uart",
        "address_or_node": None,
        "application_protocol_id": "protocol/ac160-rs232-v1",
        "driver_id": "driver/drivers_actuator_ac160_uart",
        "power_rail_id": "rail/actuator-28v",
        "connector_id": None,
    }
    snapshot["assignments"] = [
        {
            **common,
            "board_endpoint_id": "endpoint/mpilot-h753/servo_command",
            "bus_instance": "UART4",
            "pin_aliases": ["AC160 command bus"],
        },
        {
            **common,
            "board_endpoint_id": "endpoint/mpilot-h753/servo_feedback",
            "bus_instance": "USART3_UART7",
            "pin_aliases": ["AC160 identifier-routed feedback"],
        },
    ]
    snapshot["power"] = {
        "battery_instance_id": "battery-main",
        "rails": [
            {
                "rail_id": "rail/actuator-28v",
                "nominal_voltage_v": 28.0,
                "current_limit_a": 8.0,
                "source_instance_id": "battery-main",
            }
        ],
        "known_loads": [
            {
                "component_instance_id": "fin-actuator-primary",
                "rail_id": "rail/actuator-28v",
                "current_max_a": 1.43,
                "evidence_basis": "engineering_limit",
            }
        ],
    }
    return snapshot


def _dronecan_gps_snapshot() -> dict[str, Any]:
    snapshot = _snapshot()
    snapshot["board"] = {
        "component_id": "board/mpilot-h753",
        "board_profile": "mcu",
    }
    snapshot["components"] = [
        {
            "instance_id": "gps-redundant",
            "catalog_id": "component/gps-dronecan-fix2",
            "role": "gps",
            "redundancy_group": "navigation-backup",
        },
        {
            "instance_id": "battery-main",
            "catalog_id": "component/6s-lipo",
            "role": "battery",
            "redundancy_group": None,
        },
    ]
    snapshot["assignments"] = [
        {
            "component_instance_id": "gps-redundant",
            "board_endpoint_id": "endpoint/mpilot-h753/gps_redundant",
            "transport": "can",
            "bus_instance": "FDCAN1",
            "address_or_node": "125",
            "application_protocol_id": "protocol/dronecan-fix2-v0",
            "driver_id": "driver/drivers_gps_dronecan_fix2",
            "power_rail_id": "rail/peripheral-5v",
            "connector_id": None,
            "pin_aliases": ["board CAN connector"],
        }
    ]
    snapshot["power"] = {
        "battery_instance_id": "battery-main",
        "rails": [
            {
                "rail_id": "rail/peripheral-5v",
                "nominal_voltage_v": 5.0,
                "current_limit_a": 0.3,
                "source_instance_id": "battery-main",
            }
        ],
        "known_loads": [
            {
                "component_instance_id": "gps-redundant",
                "rail_id": "rail/peripheral-5v",
                "current_max_a": 0.3,
                "evidence_basis": "engineering_limit",
            }
        ],
    }
    return snapshot


@pytest.mark.essential
def test_materialization_is_byte_deterministic_for_semantic_ordering(tmp_path: Path) -> None:
    first = _snapshot()
    second = _reverse_mapping_order(copy.deepcopy(first))
    second["components"].reverse()
    second["assignments"].reverse()
    second["power"]["rails"].reverse()
    second["power"]["known_loads"].reverse()
    for assignment in second["assignments"]:
        assignment["pin_aliases"].reverse()

    first_result = materialize_hardware_configuration(first, _CATALOG_HASH, tmp_path / "a")
    second_result = materialize_hardware_configuration(second, _CATALOG_HASH, tmp_path / "b")

    assert first_result.configuration_hash == second_result.configuration_hash
    assert first_result.manifest_hash == second_result.manifest_hash
    for name in _OUTPUT_NAMES:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()

    manifest_bytes = first_result.manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    assert manifest["configuration_id"] == first["configuration_id"]
    assert manifest["version"] == first["version"]
    assert manifest["catalog_snapshot_sha256"] == _CATALOG_HASH
    assert manifest["topology_fingerprint"] == _TOPOLOGY_HASH
    assert manifest["driver_ids"] == ["driver/bmi088", "driver/ubx"]
    assert manifest["protocol_ids"] == ["protocol/bosch-register-map", "protocol/ubx"]
    assert manifest["endpoint_ids"] == [
        "endpoint/pixhawk-6x/i2c2",
        "endpoint/pixhawk-6x/uart4",
    ]
    i2c_assignment = next(
        row
        for row in manifest["configuration"]["assignments"]
        if row["board_endpoint_id"] == "endpoint/pixhawk-6x/i2c2"
    )
    assert i2c_assignment["address_or_node"] == "0x68"
    assert hashlib.sha256(manifest_bytes).hexdigest() == first_result.manifest_hash


@pytest.mark.essential
def test_numeric_bus_addresses_are_canonicalized_before_hashing(tmp_path: Path) -> None:
    hexadecimal = _snapshot()
    decimal = copy.deepcopy(hexadecimal)
    decimal["assignments"][0]["address_or_node"] = "104"

    first = materialize_hardware_configuration(
        hexadecimal, _CATALOG_HASH, tmp_path / "hex"
    )
    second = materialize_hardware_configuration(
        decimal, _CATALOG_HASH, tmp_path / "decimal"
    )

    assert first.configuration_hash == second.configuration_hash
    assert first.manifest_hash == second.manifest_hash
    assert first.source_path.read_bytes() == second.source_path.read_bytes()


@pytest.mark.essential
def test_ac160_command_and_feedback_materialize_into_firmware_contract(
    tmp_path: Path,
) -> None:
    result = materialize_hardware_configuration(
        _ac160_snapshot(), _CATALOG_HASH, tmp_path / "ac160"
    )
    manifest = json.loads(result.manifest_path.read_bytes())
    assert manifest["driver_ids"] == ["driver/drivers_actuator_ac160_uart"]
    assert manifest["protocol_ids"] == ["protocol/ac160-rs232-v1"]
    assert manifest["endpoint_ids"] == [
        "endpoint/mpilot-h753/servo_command",
        "endpoint/mpilot-h753/servo_feedback",
    ]
    generated = result.source_path.read_text(encoding="ascii")
    for exact_value in (
        "driver/drivers_actuator_ac160_uart",
        "protocol/ac160-rs232-v1",
        "endpoint/mpilot-h753/servo_command",
        "endpoint/mpilot-h753/servo_feedback",
        "AC160 command bus",
        "AC160 identifier-routed feedback",
    ):
        assert exact_value in generated


@pytest.mark.essential
# @req SR-DRV-DRONECAN-GPS-001
def test_dronecan_gps_materializes_exact_node_and_protocol_into_firmware_contract(
    tmp_path: Path,
) -> None:
    result = materialize_hardware_configuration(
        _dronecan_gps_snapshot(), _CATALOG_HASH, tmp_path / "dronecan-gps"
    )
    manifest = json.loads(result.manifest_path.read_bytes())
    assert manifest["driver_ids"] == ["driver/drivers_gps_dronecan_fix2"]
    assert manifest["protocol_ids"] == ["protocol/dronecan-fix2-v0"]
    assert manifest["endpoint_ids"] == [
        "endpoint/mpilot-h753/gps_redundant"
    ]
    assignment = manifest["configuration"]["assignments"][0]
    assert assignment["address_or_node"] == "125"
    assert assignment["bus_instance"] == "FDCAN1"
    generated = result.source_path.read_text(encoding="ascii")
    for exact_value in (
        "driver/drivers_gps_dronecan_fix2",
        "protocol/dronecan-fix2-v0",
        "endpoint/mpilot-h753/gps_redundant",
        "board CAN connector",
        '"125"',
    ):
        assert exact_value in generated


@pytest.mark.essential
@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("driver_id", "driver/bmi088-alt"),
        ("application_protocol_id", "protocol/bosch-register-map-v2"),
        ("board_endpoint_id", "endpoint/pixhawk-6x/i2c3"),
    ],
)
def test_driver_protocol_endpoint_selection_changes_generated_bytes(
    tmp_path: Path,
    field: str,
    replacement: str,
) -> None:
    baseline = _snapshot()
    changed = copy.deepcopy(baseline)
    changed["assignments"][0][field] = replacement

    result_a = materialize_hardware_configuration(
        baseline, _CATALOG_HASH, tmp_path / f"{field}-a"
    )
    result_b = materialize_hardware_configuration(
        changed, _CATALOG_HASH, tmp_path / f"{field}-b"
    )

    assert result_a.configuration_hash != result_b.configuration_hash
    assert result_a.manifest_path.read_bytes() != result_b.manifest_path.read_bytes()
    assert result_a.source_path.read_bytes() != result_b.source_path.read_bytes()
    assert replacement.encode("ascii") in result_b.source_path.read_bytes()

    compiler = shutil.which("g++")
    if compiler is not None:
        object_a = tmp_path / f"{field}-a.o"
        object_b = tmp_path / f"{field}-b.o"
        for result, object_path in ((result_a, object_a), (result_b, object_b)):
            subprocess.run(
                [
                    compiler,
                    "-std=c++17",
                    "-I",
                    str(_ROOT / "embedded" / "firmware"),
                    "-I",
                    str(result.source_path.parent),
                    "-c",
                    str(result.source_path),
                    "-o",
                    str(object_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        assert object_a.read_bytes() != object_b.read_bytes()
        assert replacement.encode("ascii") in object_b.read_bytes()


@pytest.mark.essential
def test_generated_source_links_to_constant_time_runtime_consumer(tmp_path: Path) -> None:
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ is unavailable")

    result = materialize_hardware_configuration(_snapshot(), _CATALOG_HASH, tmp_path / "out")
    consumer = tmp_path / "consumer.cpp"
    consumer.write_text(
        """#include <cstring>
#include "hardware_configuration_runtime.hpp"

int main() {
    const auto& view = jihad::firmware::active_hardware_configuration();
    if (!jihad::firmware::hardware_configuration_available()) { return 1; }
    if (view.configuration_version != 7U) { return 2; }
    if (view.driver_ids.count != 2U || view.protocol_ids.count != 2U) { return 3; }
    if (view.assignments.count != 2U) { return 4; }
    if (std::strcmp(view.configuration_id,
                    "4ea19850-3f63-4bb3-b0bb-a121d5796214") != 0) { return 5; }
    const auto selection =
        jihad::firmware::active_hardware_configuration_selection(
            "board/pixhawk-6x", "mcu");
    if (!selection.is_authored()) { return 6; }
    const auto* assignment = selection.assignment_for_endpoint(
        "endpoint/pixhawk-6x/i2c2");
    if (assignment == nullptr
        || std::strcmp(assignment->driver_id, "driver/bmi088") != 0
        || std::strcmp(assignment->bus_instance, "I2C2") != 0
        || std::strcmp(assignment->address_or_node, "0x68") != 0
        || assignment->pin_aliases.count != 2U) { return 7; }
    return view.manifest_json_size == 0U ? 8 : 0;
}
""",
        encoding="ascii",
    )
    executable = tmp_path / "hardware-consumer"
    subprocess.run(
        [
            compiler,
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DJIHAD_HAS_HARDWARE_CONFIGURATION=1",
            "-I",
            str(_ROOT / "embedded" / "firmware"),
            "-I",
            str(result.source_path.parent),
            str(_ROOT / "embedded" / "firmware" / "hardware_configuration_runtime.cpp"),
            str(result.source_path),
            str(consumer),
            "-o",
            str(executable),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run([str(executable)], check=True)


@pytest.mark.essential
def test_minimal_service_envelope_has_same_bytes_as_flat_snapshot(tmp_path: Path) -> None:
    flat = _snapshot()
    envelope = {
        "configuration_id": flat["configuration_id"],
        "version": flat["version"],
        "configuration": {
            key: copy.deepcopy(value)
            for key, value in flat.items()
            if key not in {"configuration_id", "version"}
        },
    }
    flat_result = materialize_hardware_configuration(flat, _CATALOG_HASH, tmp_path / "flat")
    envelope_result = materialize_hardware_configuration(
        envelope, _CATALOG_HASH, tmp_path / "envelope"
    )
    assert flat_result.configuration_hash == envelope_result.configuration_hash
    for name in _OUTPUT_NAMES:
        assert (tmp_path / "flat" / name).read_bytes() == (
            tmp_path / "envelope" / name
        ).read_bytes()


@pytest.mark.essential
@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ("missing_driver", "missing required field.*driver_id"),
        ("missing_configuration_id", "missing required field.*configuration_id"),
        ("empty_assignments", "at least one runtime assignment"),
        ("nonfinite", "non-finite numeric value"),
        ("free_form_endpoint", "canonical endpoint"),
        ("non_ascii_pin", "printable ASCII BSP binding"),
        ("control_bus_instance", "printable ASCII BSP binding"),
        ("unknown_component", "unknown component instance"),
        ("catalog_mismatch", "does not match the sealed catalog hash"),
        ("unknown_purpose", "must be one of"),
        ("retired_identity", "unknown field.*mission_id"),
    ],
)
def test_invalid_inputs_fail_loudly(tmp_path: Path, mutation: str, message: str) -> None:
    snapshot = _snapshot()
    supplied_catalog_hash = _CATALOG_HASH
    if mutation == "missing_driver":
        snapshot["assignments"][0].pop("driver_id")
    elif mutation == "missing_configuration_id":
        snapshot.pop("configuration_id")
    elif mutation == "empty_assignments":
        snapshot["assignments"] = []
    elif mutation == "nonfinite":
        snapshot["power"]["rails"][0]["nominal_voltage_v"] = float("nan")
    elif mutation == "free_form_endpoint":
        snapshot["assignments"][0]["board_endpoint_id"] = "endpoint/pixhawk-6x/i2c2;drop"
    elif mutation == "non_ascii_pin":
        snapshot["assignments"][0]["pin_aliases"] = ["I²C_SCL"]
    elif mutation == "control_bus_instance":
        snapshot["assignments"][0]["bus_instance"] = "I2C2\nunsafe"
    elif mutation == "unknown_component":
        snapshot["assignments"][0]["component_instance_id"] = "imu-not-authored"
    elif mutation == "catalog_mismatch":
        supplied_catalog_hash = "9f" * 32
    elif mutation == "unknown_purpose":
        snapshot["configuration_purpose"] = "bench"
    elif mutation == "retired_identity":
        snapshot["identity"]["mission_id"] = "retired-simulation-authority"
    else:  # pragma: no cover - parametrization is closed above
        raise AssertionError(f"unhandled mutation {mutation}")

    with pytest.raises(HardwareMaterializationError, match=message):
        materialize_hardware_configuration(snapshot, supplied_catalog_hash, tmp_path / mutation)


@pytest.mark.essential
def test_cmake_fragment_references_only_relocatable_generated_paths(tmp_path: Path) -> None:
    result = materialize_hardware_configuration(_snapshot(), _CATALOG_HASH, tmp_path / "out")
    cmake = result.cmake_path.read_text(encoding="ascii")
    assert "${CMAKE_CURRENT_LIST_DIR}/hardware_configuration.generated.cpp" in cmake
    assert "${CMAKE_CURRENT_LIST_DIR}/hardware_configuration.manifest.json" in cmake
    assert str(tmp_path) not in cmake
    assert result.configuration_hash in cmake
    assert _TOPOLOGY_HASH in cmake
