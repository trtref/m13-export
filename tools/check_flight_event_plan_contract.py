#!/usr/bin/env python3
"""Validate the Phase-1 FlightEventPlan owner matrix and mirror contracts."""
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
CONTRACT = Path("docs/system/FLIGHT_EVENT_PLAN_CONTRACTS.yaml")
PY_SCHEMA = Path("py_glue/m13_py/server/flight_event_plans.py")
TS_SCHEMA = Path("web/src/types/flightEventPlan.ts")
CPP_SCHEMA = Path("embedded/runtime/include/jihad/runtime/flight_event_plan.hpp")
ADR = Path("docs/system/adr/R7-006-flight-event-plan-authority.md")

REQUIRED_EVENT_TYPES = {
    "separate_stage",
    "ignite_stage",
    "fire_pyro",
    "deploy_device",
}
REQUIRED_PREDICATES = {
    "flight_phase_entered",
    "elapsed_since_event",
    "gnc_fact",
    "sensor_fact",
    "operator_release",
}
REQUIRED_DOMAINS = {
    "vehicle_design",
    "simulation_scenario",
    "gnc",
    "flight_phase_manager",
    "flight_event_plan",
    "hardware_configuration",
    "operations_gcs",
    "board_runtime",
}
REQUIRED_FORBIDDEN_FIELDS = {
    "board_id",
    "board_profile",
    "channel",
    "compatible_firmware_hashes",
    "firmware_sha256",
    "flight_execution_package_id",
    "flight_phase_policy",
    "guidance_law",
    "guidance_program",
    "hal_endpoint",
    "hardware_configuration_id",
    "lifecycle",
    "mission_id",
    "phase_state_machine",
    "pin",
    "pyro_channel",
    "qualified_envelope",
    "scenario_id",
    "stage_burnout_times_s",
    "target",
    "vehicle_id",
    "waypoints",
}


def _load_yaml(root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    path = root / CONTRACT
    if not path.is_file():
        return None, [f"missing contract registry: {CONTRACT}"]
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return None, [f"cannot parse {CONTRACT}: {exc}"]
    if not isinstance(payload, dict):
        return None, [f"{CONTRACT} must be a mapping"]
    return payload, []


def _extract_python_forbidden(root: Path) -> set[str]:
    source = (root / PY_SCHEMA).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(PY_SCHEMA))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "FORBIDDEN_FIELD_NAMES":
                    value = ast.literal_eval(node.value.args[0])
                    return set(value)
    raise ValueError("FORBIDDEN_FIELD_NAMES not found in Python schema")


def _strings_in_file(root: Path, path: Path) -> set[str]:
    text = (root / path).read_text(encoding="utf-8")
    return set(re.findall(r'"([^"]+)"', text)) | set(re.findall(r"'([^']+)'", text))


def _python_string_literals(root: Path, path: Path) -> set[str]:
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


def check(root: Path = ROOT) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    contract, yaml_errors = _load_yaml(root)
    if contract is None:
        return yaml_errors
    errors.extend(yaml_errors)

    if contract.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if contract.get("registry_type") != "flight_event_plan_contracts":
        errors.append("registry_type must be flight_event_plan_contracts")

    schemas = contract.get("schemas")
    if not isinstance(schemas, dict):
        errors.append("schemas must be a mapping")
    else:
        if schemas.get("flight_event_plan") != "m13.flight-event-plan.v1":
            errors.append("schemas.flight_event_plan must be m13.flight-event-plan.v1")
        if schemas.get("board_event_binding_package") != "m13.board-event-binding-package.v1":
            errors.append(
                "schemas.board_event_binding_package must be "
                "m13.board-event-binding-package.v1"
            )
        if schemas.get("retired_execution_package") != "m13.flight-execution-package.v2":
            errors.append("retired execution schema must stay explicitly retired")

    vocabulary = contract.get("closed_vocabulary")
    if not isinstance(vocabulary, dict):
        errors.append("closed_vocabulary must be a mapping")
        vocabulary = {}
    event_types = set(vocabulary.get("event_types") or [])
    predicates = set(vocabulary.get("predicate_kinds") or [])
    if event_types != REQUIRED_EVENT_TYPES:
        errors.append(f"event_types mismatch: {sorted(event_types)}")
    if predicates != REQUIRED_PREDICATES:
        errors.append(f"predicate_kinds mismatch: {sorted(predicates)}")

    matrix = contract.get("owner_matrix")
    if not isinstance(matrix, dict):
        errors.append("owner_matrix must be a mapping")
        matrix = {}
    if set(matrix) != REQUIRED_DOMAINS:
        errors.append(f"owner_matrix domains mismatch: {sorted(set(matrix))}")
    for domain in REQUIRED_DOMAINS:
        entry = matrix.get(domain)
        if not isinstance(entry, dict):
            errors.append(f"owner_matrix.{domain} must be a mapping")
            continue
        for field in ("owns", "may_feed", "forbidden_in_flight_event_plan"):
            if not isinstance(entry.get(field), list) or not entry[field]:
                errors.append(f"owner_matrix.{domain}.{field} must be a non-empty list")

    shape = contract.get("flight_event_plan_shape")
    if not isinstance(shape, dict):
        errors.append("flight_event_plan_shape must be a mapping")
        shape = {}
    forbidden = set(shape.get("forbidden_fields") or [])
    missing_forbidden = REQUIRED_FORBIDDEN_FIELDS - forbidden
    if missing_forbidden:
        errors.append(f"contract forbidden_fields missing: {sorted(missing_forbidden)}")

    try:
        python_forbidden = _extract_python_forbidden(root)
    except (OSError, SyntaxError, ValueError) as exc:
        errors.append(f"cannot inspect Python schema: {exc}")
        python_forbidden = set()
    if python_forbidden != forbidden:
        errors.append(
            "Python FORBIDDEN_FIELD_NAMES must match contract forbidden_fields exactly"
        )

    for path in (PY_SCHEMA, TS_SCHEMA, CPP_SCHEMA, ADR):
        if not (root / path).is_file():
            errors.append(f"missing phase-1 artifact: {path}")

    for path in (PY_SCHEMA, TS_SCHEMA, CPP_SCHEMA):
        try:
            strings = (
                _python_string_literals(root, path)
                if path == PY_SCHEMA
                else _strings_in_file(root, path)
            )
        except OSError as exc:
            errors.append(f"cannot read {path}: {exc}")
            continue
        for literal in REQUIRED_EVENT_TYPES | REQUIRED_PREDICATES:
            if literal not in strings:
                errors.append(f"{path} missing literal {literal}")
        if "m13.flight-execution-package.v2" in strings and path in (TS_SCHEMA, CPP_SCHEMA):
            errors.append(f"{path} must not mirror retired FlightExecutionPackage v2")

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
    print("PASS: FlightEventPlan Phase-1 owner matrix and schema mirrors are closed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
