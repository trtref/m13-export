#!/usr/bin/env python3
"""Rule #87 / #120 — Phase-0B containment and removal gate."""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List

REPO_ROOT = Path(__file__).resolve().parent.parent
BURN = "py_glue/m13_py/server/burn.py"
CERT_PACK = "py_glue/m13_py/server/cert_pack.py"
FLIGHT_PACKAGES = "py_glue/m13_py/server/flight_packages.py"
FIRMWARE_UPLOAD = "py_glue/m13_py/server/firmware_upload.py"
FLIGHT_PACKAGE_WIRE = "py_glue/m13_py/server/_flight_package_wire.py"
FLIGHT_EXECUTION_CONTAINMENT = (
    "py_glue/m13_py/server/_flight_execution_containment.py"
)
OPERATIONAL_MISSION_TRANSPORT = (
    "py_glue/m13_py/server/operational_mission_transport.py"
)
OPERATIONAL_MISSIONS = "py_glue/m13_py/server/operational_missions.py"
GCS = "py_glue/m13_py/server/gcs.py"
APPROVALS = "py_glue/m13_py/server/approvals.py"
BOARD_ADAPTER = "embedded/runtime/flight_package_semantic_adapter.cpp"
FLIGHT_PACKAGE_BOOT_GATE = "embedded/runtime/flight_package_boot_gate.cpp"
FIRMWARE_MAIN = "embedded/firmware/main.cpp"
GENERATOR = "tools/cert_pack_generator.py"
RETIRED = "py_glue/m13_py/server/_chain_integrity.py"


@dataclass
class GateFinding:
    severity: str
    source: str
    message: str


def _read(rel: str) -> str:
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def _tree(rel: str) -> ast.Module:
    return ast.parse(_read(rel), filename=rel)


def _callable_source(rel: str, name: str) -> str:
    body = _read(rel)
    for node in ast.walk(_tree(rel)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(body, node) or ""
    return ""


def _top_level_names(rel: str) -> set[str]:
    names: set[str] = set()
    for node in _tree(rel).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
    return names


def _function_args(rel: str, name: str) -> set[str]:
    for node in ast.walk(_tree(rel)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return {
                arg.arg
                for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
            }
    return set()


def _require_tombstone(
    rel: str,
    function: str,
    operation: str,
    *,
    forbidden: tuple[str, ...] = (),
) -> List[GateFinding]:
    source = _callable_source(rel, function)
    if not source:
        return [GateFinding("error", rel, f"containment tombstone missing: {function}")]
    findings: List[GateFinding] = []
    if "reject_flight_execution_v2" not in source or operation not in source:
        findings.append(
            GateFinding(
                "error",
                rel,
                f"{function} lacks stable v2 containment operation {operation!r}",
            )
        )
    for token in forbidden:
        if token in source:
            findings.append(
                GateFinding(
                    "error",
                    rel,
                    f"{function} retains removed forward implementation: {token}",
                )
            )
    return findings


def _require_absent_names(rel: str, names: tuple[str, ...]) -> List[GateFinding]:
    present = _top_level_names(rel)
    return [
        GateFinding("error", rel, f"retired forward symbol remains: {name}")
        for name in names
        if name in present
    ]


def check_retired_chain_absent() -> List[GateFinding]:
    findings: List[GateFinding] = []
    if (REPO_ROOT / RETIRED).exists():
        findings.append(GateFinding("error", RETIRED, "retired chain walker still exists"))
    if (REPO_ROOT / OPERATIONAL_MISSION_TRANSPORT).exists():
        findings.append(
            GateFinding(
                "error",
                OPERATIONAL_MISSION_TRANSPORT,
                "retired OperationalMission forward transport still exists",
            )
        )
    forbidden = ("verify_full_chain", "bypass_chain_check", "JIHAD_DISALLOW_CHAIN_BYPASS")
    for rel in (BURN, CERT_PACK, GENERATOR):
        body = _read(rel)
        for token in forbidden:
            if token in body:
                findings.append(GateFinding("error", rel, f"retired token remains: {token}"))
    return findings


def check_execution_v2_server_containment() -> List[GateFinding]:
    """Require tombstones and negative evidence for every former producer."""

    findings: List[GateFinding] = []
    tombstones = (
        (FLIGHT_PACKAGES, "compile_flight_execution", "compile"),
        (FLIGHT_PACKAGES, "sign_flight_execution", "sign"),
        (FLIGHT_PACKAGES, "create_flight_release", "release_create"),
        (FLIGHT_PACKAGES, "approve_flight_release", "release_approve"),
        (FLIGHT_PACKAGES, "sign_flight_release", "release_sign"),
        (BURN, "post_build", "build"),
        (BURN, "post_sign", "burn_sign"),
        (BURN, "post_upload", "upload"),
        (CERT_PACK, "generate", "cert_pack_generate"),
        (GCS, "create_flight", "gcs_create_flight"),
        (GCS, "delete_flight", "gcs_delete_flight"),
        (GCS, "update_checklist", "gcs_checklist_update"),
        (GCS, "arm_flight", "gcs_arm"),
        (GCS, "launch_flight", "gcs_launch"),
    )
    side_effects = (
        "_put(", "_save(", "_insert(", "REGISTRY.create", "REGISTRY.transition",
        "REGISTRY.delete", "upload_payload_set", "build_cert_pack", "subprocess",
        "transport.prepare", "transport.commit", "sign_hash(",
    )
    for rel, function, operation in tombstones:
        findings.extend(
            _require_tombstone(
                rel,
                function,
                operation,
                forbidden=side_effects,
            )
        )

    for function, operation in (
        ("create_operational_mission", "operational_mission_create"),
        ("create_operational_mission_revision", "operational_mission_revision"),
        ("update_operational_mission", "operational_mission_update"),
        ("validate_operational_mission", "operational_mission_validate"),
        ("approve_operational_mission", "operational_mission_approve"),
        ("sign_operational_mission", "operational_mission_sign"),
        ("stage_operational_mission", "operational_mission_stage"),
        ("verify_staged_operational_mission", "operational_mission_verify"),
        ("commit_operational_mission", "operational_mission_commit"),
        ("abort_operational_mission", "operational_mission_abort"),
    ):
        findings.extend(
            _require_tombstone(
                OPERATIONAL_MISSIONS,
                function,
                operation,
                forbidden=side_effects,
            )
        )

    findings.extend(
        _require_absent_names(
            BURN,
            (
                "BuildRequest", "SignRequest", "UploadRequest", "BurnManifest",
                "SignedManifest", "_BuildJob", "_BuildRegistry", "_run_build",
                "_run_real_build", "get_artifact", "get_manifest", "ws_stream",
            ),
        )
    )
    findings.extend(
        _require_absent_names(
            OPERATIONAL_MISSIONS,
            (
                "CreateOperationalMissionRequest", "UpdateOperationalMissionRequest",
                "ExpectedVersionRequest", "_release_context", "_build_package",
                "_validate_package", "_wire", "mark_operational_mission_launched",
            ),
        )
    )
    findings.extend(
        _require_absent_names(
            GCS,
            ("CreateFlightRequest", "ArmRequest", "ChecklistUpdate"),
        )
    )
    findings.extend(
        _require_absent_names(
            CERT_PACK,
            ("GenerateRequest", "GenerateResponse", "SectionInfo"),
        )
    )

    for rel, function in (
        (FLIGHT_PACKAGES, "compile_flight_execution"),
        (FLIGHT_PACKAGES, "create_flight_release"),
        (BURN, "post_build"),
        (BURN, "post_sign"),
        (BURN, "post_upload"),
        (CERT_PACK, "generate"),
        (GCS, "create_flight"),
        (GCS, "update_checklist"),
        (GCS, "arm_flight"),
    ):
        args = _function_args(rel, function)
        if args & {"body", "req", "request"}:
            findings.append(
                GateFinding(
                    "error", rel, f"{function} containment tombstone still accepts a request body"
                )
            )

    serializer = _callable_source(FLIGHT_PACKAGES, "package_canonical_bytes")
    if "reject_flight_execution_v2_wire" not in serializer:
        findings.append(
            GateFinding("error", FLIGHT_PACKAGES, "historical v2 serializer is not blocked")
        )
    if 'kind="flight_execution"' in serializer or "kind='flight_execution'" in serializer:
        findings.append(
            GateFinding(
                "error",
                FLIGHT_PACKAGES,
                "historical JEXE serializer implementation remains after containment",
            )
        )
    wire_serializer = _callable_source(FLIGHT_PACKAGE_WIRE, "serialize_signed_package")
    if "reject_flight_execution_v2_wire" not in wire_serializer:
        findings.append(
            GateFinding("error", FLIGHT_PACKAGE_WIRE, "generic serializer can recreate JEXE")
        )
    if "operational_mission" in _read(FLIGHT_PACKAGE_WIRE) or "JOMS" in _read(
        FLIGHT_PACKAGE_WIRE
    ):
        findings.append(
            GateFinding(
                "error",
                FLIGHT_PACKAGE_WIRE,
                "retired OperationalMission JOMS wire producer remains",
            )
        )
    findings.extend(
        _require_absent_names(
            FLIGHT_EXECUTION_CONTAINMENT,
            (
                "require_flight_execution_schema_releasable",
                "require_flight_execution_record_releasable",
                "require_flight_execution_wire_releasable",
            ),
        )
    )

    uploader_args = _function_args(FIRMWARE_UPLOAD, "upload_payload_set")
    for required_arg in ("flight_gnc", "board_event_binding"):
        if required_arg not in uploader_args:
            findings.append(
                GateFinding(
                    "error",
                    FIRMWARE_UPLOAD,
                    f"release uploader misses board runtime argument: {required_arg}",
                )
            )
    for retired_arg in (
        "flight_execution", "operational_mission", "release_digest",
        "flight_release",
    ):
        if retired_arg in uploader_args:
            findings.append(
                GateFinding(
                    "error",
                    FIRMWARE_UPLOAD,
                    f"release uploader retains retired runtime argument: {retired_arg}",
                )
            )
    findings.extend(
        _require_absent_names(
            FIRMWARE_UPLOAD,
            ("_validate_authority_separated_payload",),
        )
    )

    for function, operation in (
        ("submit_burn", "burn_approve"),
        ("issue_certificate", "certificate_issue"),
        ("burn_state", "burn_state"),
    ):
        findings.extend(
            _require_tombstone(
                APPROVALS,
                function,
                operation,
                forbidden=side_effects + ("_BURN_", "append_internal"),
            )
        )
        if _function_args(APPROVALS, function) & {"body", "req", "request"}:
            findings.append(
                GateFinding(
                    "error",
                    APPROVALS,
                    f"{function} containment tombstone still accepts a request body",
                )
            )

    approval_source = _read(APPROVALS)
    for token in (
        "BURN_WINDOW_SEC",
        "_BURN_GROUP_ID",
        "_BURN_GROUP_EXPIRES_AT",
        "_BURN_SIGNERS",
        "_BURN_LAST_COMMIT_GROUP",
        "commitGroup",
    ):
        if token in approval_source:
            findings.append(
                GateFinding(
                    "error",
                    APPROVALS,
                    f"retired Burn approval state remains: {token}",
                )
            )
    findings.extend(
        _require_absent_names(
            APPROVALS,
            (
                "BurnState",
                "CertificateRequest",
                "CertificateResponse",
                "_check_burn_signable",
                "_reset_burn",
                "current_user_roles_safe",
            ),
        )
    )

    for function, first_side_effect in (
        ("challenge", "secrets.token_bytes"),
        ("submit", "_consume_challenge"),
    ):
        source = _callable_source(APPROVALS, function)
        reject_pos = source.find('reject_flight_execution_v2("burn_approve")')
        side_effect_pos = source.find(first_side_effect)
        if reject_pos < 0 or (side_effect_pos >= 0 and reject_pos > side_effect_pos):
            findings.append(
                GateFinding(
                    "error",
                    APPROVALS,
                    f"{function} does not contain direct Burn clients before mutation",
                )
            )
    return findings


def check_execution_v2_board_containment() -> List[GateFinding]:
    body = _read(BOARD_ADAPTER)
    required = (
        "m13.flight-execution-package.v2",
        "FlightPackageSemanticStatus::ContainedSchema",
        "flight_execution_v2_contained",
    )
    findings = [
        GateFinding("error", BOARD_ADAPTER, f"board containment missing: {token}")
        for token in required
        if token not in body
    ]
    boot_gate = _read(FLIGHT_PACKAGE_BOOT_GATE)
    for retired in (
        "decode_flight_execution_package(",
        "FlightPackageWireKind::FlightExecution",
        "HistoricalExecution",
        "historical_execution",
    ):
        if retired in boot_gate:
            findings.append(
                GateFinding(
                    "error",
                    FLIGHT_PACKAGE_BOOT_GATE,
                    f"boot gate retains retired JEXE path: {retired}",
                )
            )

    for required_token in (
        "FlightPackageWireKind::FlightGnc",
        "FlightPackageWireKind::BoardEventBinding",
        "decode_board_event_binding_package(",
        "BoardEventBindingDecodeExpectations",
        "FlightPackageBootGateStatus::BoardEventMissing",
        "FlightPackageBootGateStatus::Ready",
    ):
        if required_token not in boot_gate:
            findings.append(
                GateFinding(
                    "error",
                    FLIGHT_PACKAGE_BOOT_GATE,
                    f"boot gate misses active JGNC/JBEB path: {required_token}",
                )
            )

    decode_gnc_pos = boot_gate.find("decode_flight_gnc_package(")
    decode_beb_pos = boot_gate.find("decode_board_event_binding_package(")
    ready_pos = boot_gate.find("FlightPackageBootGateStatus::Ready", decode_beb_pos)
    if (
        decode_gnc_pos < 0
        or decode_beb_pos < decode_gnc_pos
        or ready_pos < decode_beb_pos
    ):
        findings.append(
            GateFinding(
                "error",
                FLIGHT_PACKAGE_BOOT_GATE,
                "boot gate does not order JGNC before JBEB before Ready",
            )
        )

    main = _read(FIRMWARE_MAIN)
    for retired in ("AwaitingBoardEventAuthority", "HistoricalExecutionContained"):
        if retired in main:
            findings.append(
                GateFinding(
                    "error",
                    FIRMWARE_MAIN,
                    f"firmware boot retains retired status: {retired}",
                )
            )
    evaluate_pos = main.find("evaluate_flight_package_boot_gate")
    missing_pos = main.find("BoardEventMissing", evaluate_pos)
    missing_halt_pos = main.find('bkpt 0x0E', missing_pos)
    ready_pos_main = main.find("FlightPackageBootGateStatus::Ready", evaluate_pos)
    ready_halt_pos = main.find('bkpt 0x0F', ready_pos_main)
    if (
        evaluate_pos < 0
        or missing_pos < evaluate_pos
        or missing_halt_pos < missing_pos
        or ready_pos_main < evaluate_pos
        or ready_halt_pos < ready_pos_main
    ):
        findings.append(
            GateFinding(
                "error",
                FIRMWARE_MAIN,
                "firmware boot does not fail closed on missing JBEB and halt "
                "after validated JGNC/JBEB",
            )
        )

    activation_tokens = (
        "register_flight_tasks",
        "OperationalMissionFlashLayout",
        "build_flight_bindings",
        "scheduler.start",
        "actuator_sink.write",
    )
    retained_activation = [token for token in activation_tokens if token in main]
    if retained_activation:
        findings.append(
            GateFinding(
                "error",
                FIRMWARE_MAIN,
                "Phase-0B containment main retains runtime/event activation: "
                + ", ".join(retained_activation),
            )
        )
    return findings


def run_all_checks() -> List[GateFinding]:
    findings: List[GateFinding] = []
    findings.extend(check_retired_chain_absent())
    findings.extend(check_execution_v2_server_containment())
    findings.extend(check_execution_v2_board_containment())
    return findings


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Rule #87 Phase-0B containment gate")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    findings = run_all_checks()
    if args.json:
        print(json.dumps([asdict(item) for item in findings], indent=2))
    elif findings:
        print("Rule #87/#120 — Phase-0B containment gate: FAIL")
        for item in findings:
            print(f"  - [{item.severity.upper()}] {item.source}: {item.message}")
    else:
        print("Rule #87/#120 — Phase-0B containment gate: PASS")
    if args.report or args.json:
        return 0
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
