#!/usr/bin/env python3
"""Validate BoardEventBindingPackage contract, mirrors, and runtime consumer."""
from __future__ import annotations

import argparse
import ast
import io
import re
import sys
import tokenize
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
CONTRACT = Path("docs/system/BOARD_EVENT_BINDING_CONTRACTS.yaml")
PY_SCHEMA = Path("py_glue/m13_py/server/board_event_bindings.py")
TS_SCHEMA = Path("web/src/types/boardEventBinding.ts")
CPP_SCHEMA = Path("embedded/runtime/include/jihad/runtime/board_event_binding.hpp")
CPP_WIRE_HEADER = Path("embedded/runtime/include/jihad/runtime/flight_package_wire_loader.hpp")
CPP_WIRE_SOURCE = Path("embedded/runtime/flight_package_wire_loader.cpp")
CPP_SEMANTIC_HEADER = Path("embedded/runtime/include/jihad/runtime/flight_package_semantic_adapter.hpp")
CPP_SEMANTIC_SOURCE = Path("embedded/runtime/flight_package_semantic_adapter.cpp")
CPP_RUNTIME_HEADER = Path("embedded/runtime/include/jihad/runtime/board_event_coordinator.hpp")
CPP_RUNTIME_SOURCE = Path("embedded/runtime/board_event_coordinator.cpp")
BOARD_INVENTORY = Path("docs/system/BOARD_PAYLOAD_INVENTORY.yaml")
AUTHORITY_REGISTRY = Path("docs/system/AUTHORITY_DOMAIN_REGISTRY.yaml")

REQUIRED_EVENT_TYPES = {
    "separate_stage",
    "ignite_stage",
    "fire_pyro",
    "deploy_device",
}
REQUIRED_ROLES = {"pyro", "propulsion-interface", "motor"}
REQUIRED_FORBIDDEN = {
    "vehicle_id",
    "simulation_scenario_id",
    "mission_id",
    "target",
    "waypoints",
    "guidance_law",
    "guidance_program",
    "phase_state_machine",
    "flight_phase_policy",
    "stage_burnout_times_s",
    "qualified_envelope",
}


def _load(root: Path, path: Path) -> dict[str, Any]:
    payload = yaml.safe_load((root / path).read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must be a mapping")
    return payload


def _python_literals(root: Path, path: Path) -> set[str]:
    text = (root / path).read_text(encoding="utf-8")
    literals: set[str] = set()
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type != tokenize.STRING:
            continue
        try:
            value = ast.literal_eval(token.string)
        except (SyntaxError, ValueError):
            continue
        if isinstance(value, str):
            literals.add(value)
    return literals


def _strings(root: Path, path: Path) -> set[str]:
    text = (root / path).read_text(encoding="utf-8")
    return set(re.findall(r'"([^"]+)"', text)) | set(re.findall(r"'([^']+)'", text))


def _extract_python_forbidden(root: Path) -> set[str]:
    tree = ast.parse((root / PY_SCHEMA).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "FORBIDDEN_BINDING_FIELD_NAMES":
                    return set(ast.literal_eval(node.value.args[0]))
    raise ValueError("FORBIDDEN_BINDING_FIELD_NAMES not found")


def check(root: Path = ROOT) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    try:
        contract = _load(root, CONTRACT)
        board = _load(root, BOARD_INVENTORY)
        authority = _load(root, AUTHORITY_REGISTRY)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        return [str(exc)]

    if contract.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if contract.get("registry_type") != "board_event_binding_contracts":
        errors.append("registry_type must be board_event_binding_contracts")
    schema = contract.get("schema")
    if not isinstance(schema, dict) or schema.get("board_event_binding_package") != "m13.board-event-binding-package.v1":
        errors.append("schema.board_event_binding_package must be m13.board-event-binding-package.v1")

    vocabulary = contract.get("closed_vocabulary")
    if not isinstance(vocabulary, dict):
        errors.append("closed_vocabulary must be a mapping")
        vocabulary = {}
    if set(vocabulary.get("event_types") or []) != REQUIRED_EVENT_TYPES:
        errors.append("event_types mismatch")
    if set(vocabulary.get("endpoint_roles") or []) != REQUIRED_ROLES:
        errors.append("endpoint_roles mismatch")

    role_allow = contract.get("event_type_endpoint_role_allowlist")
    if not isinstance(role_allow, dict):
        errors.append("event_type_endpoint_role_allowlist must be a mapping")
    else:
        if set(role_allow) != REQUIRED_EVENT_TYPES:
            errors.append("role allowlist event type set mismatch")
        for event_type, roles in role_allow.items():
            if not isinstance(roles, list) or not set(roles).issubset(REQUIRED_ROLES):
                errors.append(f"invalid roles for {event_type}")

    shape = contract.get("package_shape")
    forbidden = set(shape.get("forbidden_fields") or []) if isinstance(shape, dict) else set()
    binding_fields = set(shape.get("binding_fields") or []) if isinstance(shape, dict) else set()
    for required in ("predicates", "depends_on"):
        if required not in binding_fields:
            errors.append(f"package_shape.binding_fields missing {required}")
    missing = REQUIRED_FORBIDDEN - forbidden
    if missing:
        errors.append(f"contract forbidden_fields missing {sorted(missing)}")
    try:
        py_forbidden = _extract_python_forbidden(root)
    except (OSError, SyntaxError, ValueError) as exc:
        errors.append(f"cannot inspect Python forbidden list: {exc}")
        py_forbidden = set()
    if py_forbidden != forbidden:
        errors.append("Python FORBIDDEN_BINDING_FIELD_NAMES must match contract forbidden_fields exactly")

    for path in (PY_SCHEMA, TS_SCHEMA, CPP_SCHEMA):
        if not (root / path).is_file():
            errors.append(f"missing mirror {path}")
            continue
        literals = _python_literals(root, path) if path == PY_SCHEMA else _strings(root, path)
        for literal in REQUIRED_EVENT_TYPES | REQUIRED_ROLES | {"m13.board-event-binding-package.v1"}:
            if literal not in literals:
                errors.append(f"{path} missing literal {literal}")
        if "m13.flight-execution-package.v2" in literals and path in (TS_SCHEMA, CPP_SCHEMA):
            errors.append(f"{path} must not mirror retired FlightExecutionPackage v2")

    target_allow = set(board.get("target_production_allow_list_after_binding") or [])
    if "board_event_binding_package" not in target_allow:
        errors.append("BOARD_PAYLOAD_INVENTORY target allow-list missing board_event_binding_package")
    categories = set(board.get("taxonomy", {}).get("category") or [])
    if "board_event_binding_package" not in categories:
        errors.append("BOARD_PAYLOAD_INVENTORY taxonomy missing board_event_binding_package")
    entries = board.get("entries")
    if isinstance(entries, list):
        beb_entries = [entry for entry in entries if isinstance(entry, dict) and entry.get("id") == "board_event_binding_package"]
        if len(beb_entries) != 1:
            errors.append("BOARD_PAYLOAD_INVENTORY needs exactly one board_event_binding_package row")
        elif beb_entries[0].get("status") != "partial":
            errors.append("board_event_binding_package row must remain partial until transfer/loader/HIL exist")

    domains = authority.get("authority_domains")
    if not isinstance(domains, dict) or "board_event_binding_package" not in domains:
        errors.append("AUTHORITY_DOMAIN_REGISTRY missing board_event_binding_package domain")
    runtime = contract.get("runtime_consumer")
    if not isinstance(runtime, dict):
        errors.append("runtime_consumer section is required")
    else:
        sources = set(runtime.get("source") or [])
        for path in (
            CPP_WIRE_HEADER,
            CPP_WIRE_SOURCE,
            CPP_SEMANTIC_HEADER,
            CPP_SEMANTIC_SOURCE,
            CPP_RUNTIME_HEADER,
            CPP_RUNTIME_SOURCE,
        ):
            if str(path) not in sources:
                errors.append(f"runtime_consumer.source missing {path}")
            if not (root / path).is_file():
                errors.append(f"runtime source file missing: {path}")
        semantic_text = (root / CPP_SEMANTIC_SOURCE).read_text(encoding="utf-8")
        for literal in (
            "m13.board-event-binding-package.v1",
            "m13.flight-event-plan.v1",
            "pre_t0_event_authorized",
            "operations_gcs",
            "flight_phase_manager",
            "flight_gnc_runtime",
            "board_safety_monitor",
            "event_coordinator",
        ):
            if literal not in semantic_text:
                errors.append(f"{CPP_SEMANTIC_SOURCE} missing decoder literal {literal}")
        wire_text = (root / CPP_WIRE_SOURCE).read_text(encoding="utf-8")
        if "{'J', 'B', 'E', 'B'}" not in wire_text:
            errors.append(f"{CPP_WIRE_SOURCE} missing JBEB wire magic")
        invariants = runtime.get("invariants")
        if not isinstance(invariants, list) or len(invariants) < 5:
            errors.append("runtime_consumer.invariants must document at least five fail-closed invariants")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    errors = check(args.root)
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print("PASS: BoardEventBindingPackage contract, mirrors, and runtime consumer are closed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
