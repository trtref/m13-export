#!/usr/bin/env python3
"""Prevent design artifacts and contained v2 producers reaching the board.

Phase 0B deliberately keeps historical FlightGnc/FlightExecution slots
recognisable so old images fail loudly, but removes every forward producer,
OperationalMission transport, and design-store dependency from the release
boundary.

@req Rule #59 Rule #87 Rule #96 Rule #112 Rule #120
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path


def _text(path: Path, findings: list[str], label: str) -> str:
    if not path.is_file():
        findings.append(f"missing {label}: {path}")
        return ""
    return path.read_text(encoding="utf-8")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                found.add(node.module)
            found.update(alias.name for alias in node.names)
    return found


def _function_parameters(path: Path, function_name: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            args = node.args
            return {
                item.arg
                for item in (*args.posonlyargs, *args.args, *args.kwonlyargs)
            }
    return set()


def check(root: Path) -> list[str]:
    findings: list[str] = []
    server = root / "py_glue/m13_py/server"

    # Release/archive authorities must never read mutable design stores.
    for relative in ("flight_packages.py", "operational_missions.py"):
        path = server / relative
        if not path.is_file():
            findings.append(f"missing authority module: {path.relative_to(root)}")
            continue
        forbidden = {
            name
            for name in _imports(path)
            if name.endswith("missions") or name.endswith("vehicles")
        }
        if forbidden:
            findings.append(
                f"{path.relative_to(root)} imports design stores: {sorted(forbidden)}"
            )

    # Release upload writes only board-consumed runtime authority packages:
    # firmware + signed FlightGNC (JGNC) + signed BoardEventBinding (JBEB).
    uploader = server / "firmware_upload.py"
    uploader_text = _text(uploader, findings, "firmware uploader")
    payload_parameters = _function_parameters(uploader, "upload_payload_set") if uploader.is_file() else set()
    if "firmware" not in payload_parameters:
        findings.append("uploader no longer requires the firmware payload")
    for required in ("flight_gnc", "board_event_binding"):
        if required not in payload_parameters:
            findings.append(f"uploader misses board runtime argument: {required}")
    for retired in (
        "flight_execution", "operational_mission", "release_digest",
        "flight_release",
    ):
        if retired in payload_parameters:
            findings.append(f"uploader accepts contained runtime argument: {retired}")
    for magic in ('b"JEXE"', "b'JEXE'", 'b"JOMS"', "b'JOMS'"):
        if magic in uploader_text:
            findings.append(f"uploader can emit contained wire magic: {magic}")

    # Burn is a read-only historical archive with body-free tombstones.
    burn_text = _text(server / "burn.py", findings, "burn archive")
    for required in (
        'reject_flight_execution_v2("build")',
        'reject_flight_execution_v2("burn_sign")',
        'reject_flight_execution_v2("upload")',
    ):
        if required not in burn_text:
            findings.append(f"burn archive missing containment tombstone: {required}")
    for retired in (
        "class BuildRequest", "class SignRequest", "class UploadRequest",
        "class BurnManifest", "class _BuildJob", "def _run_real_build",
        "flight_gnc_package_id", "flight_execution_package_id",
        "firmware_compatibility_hash", "BurnArtifactDomain",
    ):
        if retired in burn_text:
            findings.append(f"burn archive retains retired producer: {retired}")

    # The application keeps history/tombstone routers reachable.
    app_text = _text(server / "app.py", findings, "server application")
    for router_name in (
        "flight_packages.router", "operational_missions.router", "burn.router",
    ):
        if router_name not in app_text:
            findings.append(f"application does not mount {router_name}")
    if "legacy_simulation_scenarios" in app_text:
        findings.append("application still mounts the retired simulation alias")

    # JOMS has no producer and the board has no OperationalMission consumer.
    wire_text = _text(server / "_flight_package_wire.py", findings, "package wire")
    if 'kind == "flight_execution"' not in wire_text or \
            "reject_flight_execution_v2_wire" not in wire_text:
        findings.append("JEXE serializer is not unconditionally contained")
    for retired in ('"operational_mission"', 'b"JOMS"', "b'JOMS'"):
        if retired in wire_text:
            findings.append(f"wire module retains OperationalMission producer: {retired}")
    if (server / "operational_mission_transport.py").exists():
        findings.append("retired OperationalMission transport emulator still exists")

    main_text = _text(root / "embedded/firmware/main.cpp", findings, "board main")
    for required in (
        "evaluate_flight_package_boot_gate(",
        "BoardEventMissing",
        "Ready",
        "for (;;) { __asm__ volatile(\"bkpt 0x0E\"); }",
        "for (;;) { __asm__ volatile(\"bkpt 0x0F\"); }",
    ):
        if required not in main_text:
            findings.append(f"board main misses contained-package barrier: {required}")
    boot_gate_text = _text(
        root / "embedded/runtime/flight_package_boot_gate.cpp",
        findings,
        "board package boot gate",
    )
    for required in (
        "FlightPackageWireKind::FlightGnc",
        "FlightPackageWireKind::BoardEventBinding",
        "decode_board_event_binding_package(",
        "BoardEventBindingDecodeExpectations",
        "FlightPackageBootGateStatus::BoardEventMissing",
        "FlightPackageBootGateStatus::Ready",
    ):
        if required not in boot_gate_text:
            findings.append(
                f"board package boot gate misses containment: {required}"
            )
    if "decode_flight_execution_package(" in boot_gate_text:
        findings.append("board package boot gate still decodes retired JEXE")
    for retired in (
        "OperationalMissionDualSlot", "operational_slots.boot_select(",
        "Stm32H7OperationalMissionStorage", "FlightPackageWireKind::OperationalMission",
        "build_flight_bindings(", "flight_systems_init", "mission_from_flash",
        "_mission_section_start", "_operational_mission_section_start",
    ):
        if retired in main_text:
            findings.append(f"board main retains retired forward path: {retired}")

    # Simulation launchers remain plant-only and cannot be selected into the
    # board source set.
    launcher_root = root / "core_cpp/src/sim/launchers"
    if (launcher_root / "flight_launchers.deps.yaml").exists():
        findings.append("simulation launchers retain retired flight dependency manifest")
    if launcher_root.is_dir():
        for manifest in sorted(launcher_root.glob("*.deps.yaml")):
            if "category: design_only" not in manifest.read_text(encoding="utf-8"):
                findings.append(
                    f"simulation launcher manifest is board-eligible: {manifest.relative_to(root)}"
                )
        sources = list(launcher_root.glob("*.cpp"))
        sources.extend((root / "core_cpp/include/jihad/sim/launchers").glob("*.hpp"))
        for source in sorted(sources):
            source_text = source.read_text(encoding="utf-8")
            if "CATEGORY: flight_essential" in source_text or "CATEGORY: flight_optional" in source_text:
                findings.append(
                    f"simulation launcher source is board-eligible: {source.relative_to(root)}"
                )

    # Current GCS may read telemetry/history, but cannot create, arm, launch,
    # or mark an OperationalMission through the contained v2 chain.
    gcs_text = _text(server / "gcs.py", findings, "GCS module")
    for required in (
        'reject_flight_execution_v2("gcs_create_flight")',
        'reject_flight_execution_v2("gcs_delete_flight")',
        'reject_flight_execution_v2("gcs_checklist_update")',
        'reject_flight_execution_v2("gcs_arm")',
        'reject_flight_execution_v2("gcs_launch")',
        "postlaunch_command_authority_removed",
    ):
        if required not in gcs_text:
            findings.append(f"GCS boundary missing containment: {required}")
    if "mark_operational_mission_launched" in gcs_text:
        findings.append("GCS retains retired OperationalMission launch mutation")

    return findings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    findings = check(args.root.resolve())
    if findings:
        for finding in findings:
            print(f"FAIL: {finding}", file=sys.stderr)
        return 1
    print("PASS: design artifacts and contained v2 producers cannot reach the board")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
