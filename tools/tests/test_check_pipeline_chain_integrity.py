"""Rule #59 tests for the Rule #87/#120 Phase-0B gate."""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_pipeline_chain_integrity as gate  # noqa: E402


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_live_repository_passes() -> None:
    assert gate.run_all_checks() == []


def test_retired_chain_module_is_rejected(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    for rel in (gate.BURN, gate.CERT_PACK, gate.GENERATOR):
        _write(tmp_path, rel, "")
    _write(tmp_path, gate.RETIRED, "def verify_full_chain(): pass")
    assert any(
        "retired chain walker" in item.message
        for item in gate.check_retired_chain_absent()
    )


def test_retired_operational_transport_is_rejected(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    for rel in (gate.BURN, gate.CERT_PACK, gate.GENERATOR):
        _write(tmp_path, rel, "")
    _write(tmp_path, gate.OPERATIONAL_MISSION_TRANSPORT, "def prepare(): pass\n")
    assert any(
        "OperationalMission forward transport" in item.message
        for item in gate.check_retired_chain_absent()
    )


def test_tombstone_requires_stable_rejection(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(tmp_path, gate.BURN, "async def post_build():\n    return None\n")
    findings = gate._require_tombstone(gate.BURN, "post_build", "build")
    assert any("stable v2 containment" in item.message for item in findings)


def test_tombstone_rejects_retained_side_effect(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.BURN,
        "async def post_upload():\n"
        "    reject_flight_execution_v2('upload')\n"
        "    upload_payload_set()\n",
    )
    findings = gate._require_tombstone(
        gate.BURN,
        "post_upload",
        "upload",
        forbidden=("upload_payload_set",),
    )
    assert any("retains removed" in item.message for item in findings)


def test_removed_forward_class_is_detected(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(tmp_path, gate.BURN, "class BuildRequest:\n    pass\n")
    findings = gate._require_absent_names(gate.BURN, ("BuildRequest",))
    assert any("BuildRequest" in item.message for item in findings)


def test_body_parameter_is_machine_detectable(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.CERT_PACK,
        "def generate(req, actor=None):\n"
        "    reject_flight_execution_v2('cert_pack_generate')\n",
    )
    assert "req" in gate._function_args(gate.CERT_PACK, "generate")


def test_generic_serializer_cannot_recreate_jexe(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.FLIGHT_PACKAGE_WIRE,
        "def serialize_signed_package(kind, payload):\n"
        "    return MAGIC_BY_KIND[kind] + bytes(payload)\n",
    )
    source = gate._callable_source(
        gate.FLIGHT_PACKAGE_WIRE, "serialize_signed_package"
    )
    assert "reject_flight_execution_v2_wire" not in source


def test_joms_wire_producer_is_machine_detectable(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    for rel in (
        gate.FLIGHT_PACKAGES,
        gate.BURN,
        gate.CERT_PACK,
        gate.GCS,
        gate.OPERATIONAL_MISSIONS,
        gate.APPROVALS,
        gate.FIRMWARE_UPLOAD,
        gate.FLIGHT_EXECUTION_CONTAINMENT,
    ):
        _write(tmp_path, rel, "")
    _write(
        tmp_path,
        gate.FLIGHT_PACKAGE_WIRE,
        'MAGIC_BY_KIND = {"operational_mission": b"JOMS"}\n',
    )
    assert any(
        "JOMS wire producer" in item.message
        for item in gate.check_execution_v2_server_containment()
    )


def test_firmware_uploader_runtime_args_are_detectable(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.FIRMWARE_UPLOAD,
        "class FirmwareUploader:\n"
        "    def upload_payload_set(self, *, firmware, flight_execution=None):\n"
        "        pass\n",
    )
    assert "flight_execution" in gate._function_args(
        gate.FIRMWARE_UPLOAD, "upload_payload_set"
    )


def test_board_adapter_requires_stable_containment_reason(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.BOARD_ADAPTER,
        "m13.flight-execution-package.v2\n"
        "FlightPackageSemanticStatus::ContainedSchema\n",
    )
    _write(
        tmp_path,
        gate.FLIGHT_PACKAGE_BOOT_GATE,
        "decode_flight_gnc_package();\n"
        "FlightPackageWireKind::FlightGnc\n"
        "FlightPackageWireKind::BoardEventBinding\n"
        "BoardEventBindingDecodeExpectations\n"
        "decode_board_event_binding_package();\n"
        "return FlightPackageBootGateStatus::BoardEventMissing;\n"
        "return FlightPackageBootGateStatus::Ready;\n",
    )
    _write(tmp_path, gate.FIRMWARE_MAIN, "")
    findings = gate.check_execution_v2_board_containment()
    assert any("flight_execution_v2_contained" in item.message for item in findings)


def test_board_boot_rejects_before_event_initialization(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.BOARD_ADAPTER,
        "m13.flight-execution-package.v2\n"
        "FlightPackageSemanticStatus::ContainedSchema\n"
        "flight_execution_v2_contained\n",
    )
    _write(
        tmp_path,
        gate.FLIGHT_PACKAGE_BOOT_GATE,
        "decode_flight_gnc_package();\n"
        "FlightPackageWireKind::FlightGnc\n"
        "FlightPackageWireKind::BoardEventBinding\n"
        "BoardEventBindingDecodeExpectations\n"
        "decode_board_event_binding_package();\n"
        "return FlightPackageBootGateStatus::BoardEventMissing;\n"
        "return FlightPackageBootGateStatus::Ready;\n",
    )
    _write(
        tmp_path,
        gate.FIRMWARE_MAIN,
        "evaluate_flight_package_boot_gate();\n"
        "if (status == BoardEventMissing) { bkpt 0x0E; }\n"
        "if (status == FlightPackageBootGateStatus::Ready) { bkpt 0x0F; }\n"
        "OperationalMissionFlashLayout layout;\n",
    )
    findings = gate.check_execution_v2_board_containment()
    assert any("retains runtime/event activation" in item.message for item in findings)


def test_board_boot_accepts_ordered_jgnc_jbeb_activation_halt(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.BOARD_ADAPTER,
        "m13.flight-execution-package.v2\n"
        "FlightPackageSemanticStatus::ContainedSchema\n"
        "flight_execution_v2_contained\n",
    )
    _write(
        tmp_path,
        gate.FLIGHT_PACKAGE_BOOT_GATE,
        "decode_flight_gnc_package();\n"
        "FlightPackageWireKind::FlightGnc\n"
        "FlightPackageWireKind::BoardEventBinding\n"
        "BoardEventBindingDecodeExpectations\n"
        "decode_board_event_binding_package();\n"
        "return FlightPackageBootGateStatus::BoardEventMissing;\n"
        "return FlightPackageBootGateStatus::Ready;\n",
    )
    _write(
        tmp_path,
        gate.FIRMWARE_MAIN,
        "evaluate_flight_package_boot_gate();\n"
        "if (status == BoardEventMissing) { bkpt 0x0E; }\n"
        "if (status == FlightPackageBootGateStatus::Ready) { bkpt 0x0F; }\n",
    )
    assert gate.check_execution_v2_board_containment() == []


def test_board_boot_rejects_retired_jexe_decode(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.BOARD_ADAPTER,
        "m13.flight-execution-package.v2\n"
        "FlightPackageSemanticStatus::ContainedSchema\n"
        "flight_execution_v2_contained\n",
    )
    _write(
        tmp_path,
        gate.FLIGHT_PACKAGE_BOOT_GATE,
        "decode_flight_execution_package();\n"
        "decode_flight_gnc_package();\n"
        "FlightPackageWireKind::FlightGnc\n"
        "FlightPackageWireKind::BoardEventBinding\n"
        "BoardEventBindingDecodeExpectations\n"
        "decode_board_event_binding_package();\n"
        "return FlightPackageBootGateStatus::BoardEventMissing;\n"
        "return FlightPackageBootGateStatus::Ready;\n",
    )
    _write(tmp_path, gate.FIRMWARE_MAIN, "")
    findings = gate.check_execution_v2_board_containment()
    assert any("retired JEXE path" in item.message for item in findings)


def test_board_boot_requires_jbeb_missing_and_ready_halts(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(gate, "REPO_ROOT", tmp_path)
    _write(
        tmp_path,
        gate.BOARD_ADAPTER,
        "m13.flight-execution-package.v2\n"
        "FlightPackageSemanticStatus::ContainedSchema\n"
        "flight_execution_v2_contained\n",
    )
    _write(
        tmp_path,
        gate.FLIGHT_PACKAGE_BOOT_GATE,
        "decode_flight_gnc_package();\n"
        "FlightPackageWireKind::FlightGnc\n"
        "FlightPackageWireKind::BoardEventBinding\n"
        "BoardEventBindingDecodeExpectations\n"
        "decode_board_event_binding_package();\n"
        "return FlightPackageBootGateStatus::BoardEventMissing;\n"
        "return FlightPackageBootGateStatus::Ready;\n",
    )
    _write(
        tmp_path,
        gate.FIRMWARE_MAIN,
        "evaluate_flight_package_boot_gate();\n"
        "if (status == BoardEventMissing) { bkpt 0x0E; }\n",
    )
    findings = gate.check_execution_v2_board_containment()
    assert any("does not fail closed on missing JBEB" in item.message for item in findings)
