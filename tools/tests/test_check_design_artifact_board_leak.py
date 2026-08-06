from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from tools.check_design_artifact_board_leak import check


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _compliant_tree(root: Path) -> None:
    _write(root, "py_glue/m13_py/server/flight_packages.py", "import math\n")
    _write(root, "py_glue/m13_py/server/operational_missions.py", "import math\n")
    _write(
        root,
        "py_glue/m13_py/server/firmware_upload.py",
        "class FirmwareUploader:\n"
        "    def upload_payload_set(self, method, target, *, firmware, flight_gnc=None, board_event_binding=None):\n"
        "        return firmware\n",
    )
    _write(
        root,
        "py_glue/m13_py/server/burn.py",
        "def f():\n"
        "    reject_flight_execution_v2(\"build\")\n"
        "    reject_flight_execution_v2(\"burn_sign\")\n"
        "    reject_flight_execution_v2(\"upload\")\n",
    )
    _write(
        root,
        "py_glue/m13_py/server/app.py",
        "flight_packages.router\noperational_missions.router\nburn.router\n",
    )
    _write(
        root,
        "py_glue/m13_py/server/_flight_package_wire.py",
        "def f(kind):\n"
        "    if kind == \"flight_execution\":\n"
        "        reject_flight_execution_v2_wire()\n",
    )
    _write(
        root,
        "embedded/firmware/main.cpp",
        "evaluate_flight_package_boot_gate(\n"
        "BoardEventMissing\n"
        "FlightPackageBootGateStatus::Ready\n"
        "for (;;) { __asm__ volatile(\"bkpt 0x0E\"); }\n"
        "for (;;) { __asm__ volatile(\"bkpt 0x0F\"); }\n",
    )
    _write(
        root,
        "embedded/runtime/flight_package_boot_gate.cpp",
        "FlightPackageWireKind::FlightGnc\n"
        "FlightPackageWireKind::BoardEventBinding\n"
        "decode_board_event_binding_package(\n"
        "BoardEventBindingDecodeExpectations\n"
        "FlightPackageBootGateStatus::BoardEventMissing\n"
        "FlightPackageBootGateStatus::Ready\n",
    )
    _write(
        root,
        "py_glue/m13_py/server/gcs.py",
        "reject_flight_execution_v2(\"gcs_create_flight\")\n"
        "reject_flight_execution_v2(\"gcs_delete_flight\")\n"
        "reject_flight_execution_v2(\"gcs_checklist_update\")\n"
        "reject_flight_execution_v2(\"gcs_arm\")\n"
        "reject_flight_execution_v2(\"gcs_launch\")\n"
        "postlaunch_command_authority_removed\n",
    )


def test_compliant_containment_tree_is_accepted(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    assert check(tmp_path) == []


def test_design_store_import_is_rejected(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    _write(
        tmp_path,
        "py_glue/m13_py/server/operational_missions.py",
        "from m13_py.server import missions\n",
    )
    assert any("imports design stores" in row for row in check(tmp_path))


def test_runtime_arguments_and_wire_magic_are_rejected(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    _write(
        tmp_path,
        "py_glue/m13_py/server/firmware_upload.py",
        "class F:\n"
        "    def upload_payload_set(self, *, firmware, flight_execution):\n"
        "        return b\"JEXE\"\n",
    )
    findings = check(tmp_path)
    assert any("contained runtime argument" in row for row in findings)
    assert any("contained wire magic" in row for row in findings)


def test_old_burn_producer_and_transport_are_rejected(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    burn = tmp_path / "py_glue/m13_py/server/burn.py"
    burn.write_text(burn.read_text(encoding="utf-8") + "\nclass BuildRequest: pass\n", encoding="utf-8")
    _write(tmp_path, "py_glue/m13_py/server/operational_mission_transport.py", "pass\n")
    findings = check(tmp_path)
    assert any("retired producer" in row for row in findings)
    assert any("transport emulator" in row for row in findings)


def test_operational_board_consumer_is_rejected(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    main = tmp_path / "embedded/firmware/main.cpp"
    main.write_text(main.read_text(encoding="utf-8") + "\nOperationalMissionDualSlot\n", encoding="utf-8")
    assert any("retired forward path" in row for row in check(tmp_path))


def test_inline_main_cannot_replace_the_reusable_boot_gate(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    (tmp_path / "embedded/runtime/flight_package_boot_gate.cpp").unlink()
    findings = check(tmp_path)
    assert any("missing board package boot gate" in row for row in findings)


def test_simulation_launcher_cannot_reenter_board_source_set(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    _write(
        tmp_path,
        "core_cpp/src/sim/launchers/flight_launchers.deps.yaml",
        "algorithm: flight_launchers\ncategory: flight_essential\n",
    )
    _write(
        tmp_path,
        "core_cpp/src/sim/launchers/rail_launcher.cpp",
        "// CATEGORY: flight_essential\n",
    )
    findings = check(tmp_path)
    assert any("retired flight dependency manifest" in row for row in findings)
    assert any("launcher source is board-eligible" in row for row in findings)


def test_missing_authority_module_fails_closed(tmp_path: Path) -> None:
    _compliant_tree(tmp_path)
    (tmp_path / "py_glue/m13_py/server/flight_packages.py").unlink()
    assert any("missing authority module" in row for row in check(tmp_path))


def test_live_repository_gate_executes_cleanly() -> None:
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, str(root / "tools/check_design_artifact_board_leak.py")],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "PASS:" in result.stdout
