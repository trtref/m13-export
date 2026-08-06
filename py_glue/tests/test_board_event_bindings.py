"""Phase-3 BoardEventBindingPackage compiler tests."""
from __future__ import annotations

import pytest

from m13_py.server._package_crypto import sha256_hex
from m13_py.server.board_event_bindings import (
    BOARD_EVENT_BINDING_SCHEMA_VERSION,
    CompileBoardEventBindingRequest,
    compile_board_event_binding,
    sign_board_event_binding,
    verify_board_event_binding_record,
)


def _plan() -> dict:
    return {
        "schema_version": "m13.flight-event-plan.v1",
        "plan_id": "events-v1",
        "reviewed_with_flight_gnc_package_id": "gnc.pkg.1",
        "events": [
            {
                "event_id": "ignite",
                "event_type": "ignite_stage",
                "logical_capability_id": "stage0.ignite",
                "predicates": [
                    {
                        "kind": "operator_release",
                        "producer": "operations_gcs",
                        "release": "pre_t0_event_authorized",
                    }
                ],
                "timeout_s": 2.0,
                "one_shot": True,
            },
            {
                "event_id": "separate",
                "event_type": "separate_stage",
                "logical_capability_id": "stage0.separate",
                "predicates": [
                    {
                        "kind": "elapsed_since_event",
                        "producer": "event_coordinator",
                        "event_id": "ignite",
                        "min_elapsed_s": 1.0,
                    }
                ],
                "depends_on": ["ignite"],
                "timeout_s": 1.0,
                "one_shot": True,
            },
        ],
    }


def _hardware() -> dict:
    return {
        "schema_version": 2,
        "configuration_purpose": "flight",
        "identity": {"vehicle_id": "mex397", "vehicle_signed_hash": "1" * 64},
        "board": {"component_id": "board/pixhawk-6x", "board_profile": "mcu"},
        "components": [
            {
                "instance_id": "igniter0",
                "catalog_id": "component/igniter0",
                "role": "propulsion-interface",
            },
            {
                "instance_id": "pyro0",
                "catalog_id": "component/pyro0",
                "role": "pyro",
            },
        ],
        "assignments": [
            {
                "component_instance_id": "igniter0",
                "board_endpoint_id": "endpoint/pixhawk-6x/igniter0",
                "transport": "gpio",
                "bus_instance": "gpioA",
                "driver_id": "driver/stm32/gpio",
            },
            {
                "component_instance_id": "pyro0",
                "board_endpoint_id": "endpoint/pixhawk-6x/pyro0",
                "transport": "gpio",
                "bus_instance": "gpioB",
                "driver_id": "driver/stm32/gpio",
            },
        ],
        "power": {"rails": [], "known_loads": []},
        "applicability": {
            "vehicle_family": "single_stage_tactical",
            "stabilization_mode": "fin",
            "target_profile": "mcu",
        },
    }


def _request(**overrides: object) -> CompileBoardEventBindingRequest:
    payload = {
        "flight_event_plan": _plan(),
        "flight_gnc_package_id": "gnc.pkg.1",
        "flight_gnc_package_hash": "a" * 64,
        "hardware_configuration_id": "hw.pixhawk.1",
        "hardware_configuration_hash": "b" * 64,
        "hardware_configuration": _hardware(),
        "firmware_sha256": "c" * 64,
        "endpoint_selections": [
            {
                "logical_capability_id": "stage0.ignite",
                "board_endpoint_id": "endpoint/pixhawk-6x/igniter0",
            },
            {
                "logical_capability_id": "stage0.separate",
                "board_endpoint_id": "endpoint/pixhawk-6x/pyro0",
            },
        ],
    }
    payload.update(overrides)
    return CompileBoardEventBindingRequest.model_validate(payload)


def test_compile_binding_maps_all_logical_events_to_hardware_endpoints() -> None:
    record = compile_board_event_binding(_request(), actor="operator")
    package = record.package
    assert package.schema_version == BOARD_EVENT_BINDING_SCHEMA_VERSION
    assert package.board_component_id == "board/pixhawk-6x"
    assert package.board_profile == "mcu"
    assert [binding.logical_capability_id for binding in package.event_bindings] == [
        "stage0.ignite",
        "stage0.separate",
    ]
    assert package.event_bindings[0].predicates == _plan()["events"][0]["predicates"]
    assert package.event_bindings[1].depends_on == ["ignite"]
    assert package.event_bindings[0].component_role == "propulsion-interface"
    assert package.event_bindings[1].component_role == "pyro"
    assert record.payload_sha256 == sha256_hex(package)


def test_compile_binding_hash_changes_with_firmware_and_endpoint_selection() -> None:
    first = compile_board_event_binding(_request(), actor="operator")
    second = compile_board_event_binding(
        _request(firmware_sha256="d" * 64),
        actor="operator",
    )
    assert first.payload_sha256 != second.payload_sha256


def test_compile_binding_rejects_unknown_endpoint() -> None:
    request = _request(
        endpoint_selections=[
            {
                "logical_capability_id": "stage0.ignite",
                "board_endpoint_id": "endpoint/pixhawk-6x/missing",
            },
            {
                "logical_capability_id": "stage0.separate",
                "board_endpoint_id": "endpoint/pixhawk-6x/pyro0",
            },
        ]
    )
    with pytest.raises(ValueError, match="unknown board endpoint"):
        compile_board_event_binding(request, actor="operator")


def test_compile_binding_rejects_wrong_endpoint_role() -> None:
    request = _request(
        endpoint_selections=[
            {
                "logical_capability_id": "stage0.ignite",
                "board_endpoint_id": "endpoint/pixhawk-6x/igniter0",
            },
            {
                "logical_capability_id": "stage0.separate",
                "board_endpoint_id": "endpoint/pixhawk-6x/igniter0",
            },
        ]
    )
    with pytest.raises(ValueError, match="board endpoint .* is reused"):
        compile_board_event_binding(request, actor="operator")

    hardware = _hardware()
    hardware["assignments"][1]["component_instance_id"] = "igniter0"
    request = _request(hardware_configuration=hardware)
    with pytest.raises(ValueError, match="separate_stage cannot bind"):
        compile_board_event_binding(request, actor="operator")


def test_compile_binding_rejects_missing_or_extra_logical_capability() -> None:
    with pytest.raises(ValueError, match="missing endpoint selection"):
        compile_board_event_binding(
            _request(endpoint_selections=[{"logical_capability_id": "stage0.ignite", "board_endpoint_id": "endpoint/pixhawk-6x/igniter0"}]),
            actor="operator",
        )
    with pytest.raises(ValueError, match="unknown logical capabilities"):
        compile_board_event_binding(
            _request(
                endpoint_selections=[
                    {"logical_capability_id": "stage0.ignite", "board_endpoint_id": "endpoint/pixhawk-6x/igniter0"},
                    {"logical_capability_id": "stage0.separate", "board_endpoint_id": "endpoint/pixhawk-6x/pyro0"},
                    {"logical_capability_id": "extra.event", "board_endpoint_id": "endpoint/pixhawk-6x/pyro0"},
                ]
            ),
            actor="operator",
        )


def test_compile_binding_rejects_retired_execution_v2_and_mission_fields() -> None:
    with pytest.raises(ValueError, match="FlightExecutionPackage v2"):
        CompileBoardEventBindingRequest.model_validate(
            {
                "flight_event_plan": {"schema_version": "m13.flight-execution-package.v2"},
                "flight_gnc_package_id": "gnc.pkg.1",
                "flight_gnc_package_hash": "a" * 64,
                "hardware_configuration_id": "hw.pixhawk.1",
                "hardware_configuration_hash": "b" * 64,
                "hardware_configuration": _hardware(),
                "firmware_sha256": "c" * 64,
                "endpoint_selections": [],
            }
        )
    plan = _plan()
    plan["target"] = {"lat": 0}
    with pytest.raises(ValueError, match="forbids"):
        CompileBoardEventBindingRequest.model_validate(
            {
                "flight_event_plan": plan,
                "flight_gnc_package_id": "gnc.pkg.1",
                "flight_gnc_package_hash": "a" * 64,
                "hardware_configuration_id": "hw.pixhawk.1",
                "hardware_configuration_hash": "b" * 64,
                "hardware_configuration": _hardware(),
                "firmware_sha256": "c" * 64,
                "endpoint_selections": [
                    {
                        "logical_capability_id": "stage0.ignite",
                        "board_endpoint_id": "endpoint/pixhawk-6x/igniter0",
                    }
                ],
            }
        )


def test_sign_and_verify_binding_record_in_development_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIHAD_AUTH_MODE", "development")
    monkeypatch.setenv("JIHAD_AUTH_SECRET", "x" * 40)
    record = compile_board_event_binding(_request(), actor="operator")
    signed = sign_board_event_binding(record, actor="operator")
    assert signed.status == "signed"
    assert verify_board_event_binding_record(signed)
    tampered = signed.model_copy(
        deep=True,
        update={"package": signed.package.model_copy(update={"firmware_sha256": "d" * 64})},
    )
    assert not verify_board_event_binding_record(tampered)
