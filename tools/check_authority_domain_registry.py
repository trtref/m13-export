#!/usr/bin/env python3
"""Validate Phase-2 authority-domain registry consistency."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
REGISTRY = Path("docs/system/AUTHORITY_DOMAIN_REGISTRY.yaml")
BOARD_INVENTORY = Path("docs/system/BOARD_PAYLOAD_INVENTORY.yaml")
FEP_CONTRACT = Path("docs/system/FLIGHT_EVENT_PLAN_CONTRACTS.yaml")

REQUIRED_DOMAINS = {
    "vehicle_design",
    "simulation_scenario",
    "gnc",
    "flight_phase_manager",
    "flight_event_plan",
    "hardware_configuration",
    "board_event_binding_package",
    "operational_mission",
    "calibration",
    "board_runtime",
}

REQUIRED_FORBIDDEN_EDGES = {
    "vehicle-design-to-board-runtime",
    "simulation-scenario-to-board-runtime",
    "simulation-scenario-to-operational-mission",
    "flight-event-plan-to-hardware-endpoint",
    "flight-event-plan-to-guidance-law",
    "flight-event-plan-to-phase-machine",
    "flight-execution-v2-to-board-runtime",
}

REQUIRED_ALLOWED_EDGES = {
    "gnc-to-board-runtime",
    "flight-event-plan-to-binding",
    "hardware-to-binding",
    "binding-to-board-runtime",
    "operational-mission-to-board-runtime",
    "calibration-to-board-runtime",
}


def _load(root: Path, path: Path) -> dict[str, Any]:
    payload = yaml.safe_load((root / path).read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must be a mapping")
    return payload


def _nonempty_list(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(v, str) and v for v in value)


def check(root: Path = ROOT) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    try:
        registry = _load(root, REGISTRY)
        board = _load(root, BOARD_INVENTORY)
        fep = _load(root, FEP_CONTRACT)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        return [str(exc)]

    if registry.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if registry.get("registry_type") != "authority_domain_registry":
        errors.append("registry_type must be authority_domain_registry")

    domains = registry.get("authority_domains")
    if not isinstance(domains, dict):
        errors.append("authority_domains must be a mapping")
        domains = {}
    if set(domains) != REQUIRED_DOMAINS:
        errors.append(f"authority domain set mismatch: {sorted(set(domains))}")
    for name in REQUIRED_DOMAINS:
        entry = domains.get(name)
        if not isinstance(entry, dict):
            errors.append(f"authority_domains.{name} must be a mapping")
            continue
        for field in ("owner", "rationale"):
            if not isinstance(entry.get(field), str) or not entry[field].strip():
                errors.append(f"authority_domains.{name}.{field} must be non-empty text")
        for field in ("canonical_artifacts", "may_feed", "forbidden_to_feed"):
            if not _nonempty_list(entry.get(field)):
                errors.append(f"authority_domains.{name}.{field} must be a non-empty string list")

    for edge_field, required in (
        ("allowed_edges", REQUIRED_ALLOWED_EDGES),
        ("forbidden_edges", REQUIRED_FORBIDDEN_EDGES),
    ):
        raw_edges = registry.get(edge_field)
        if not isinstance(raw_edges, list):
            errors.append(f"{edge_field} must be a list")
            continue
        ids: set[str] = set()
        for index, edge in enumerate(raw_edges):
            if not isinstance(edge, dict):
                errors.append(f"{edge_field}[{index}] must be a mapping")
                continue
            edge_id = edge.get("id")
            if not isinstance(edge_id, str) or not edge_id:
                errors.append(f"{edge_field}[{index}].id must be non-empty")
                continue
            if edge_id in ids:
                errors.append(f"{edge_field}.{edge_id}: duplicate id")
            ids.add(edge_id)
            for endpoint in ("from", "to"):
                if edge.get(endpoint) not in REQUIRED_DOMAINS:
                    errors.append(f"{edge_field}.{edge_id}.{endpoint}: unknown domain {edge.get(endpoint)!r}")
            if edge_field == "forbidden_edges" and not _nonempty_list(edge.get("forbidden_tokens")):
                errors.append(f"{edge_field}.{edge_id}.forbidden_tokens must be non-empty")
        missing = required - ids
        if missing:
            errors.append(f"{edge_field} missing required ids: {sorted(missing)}")

    bindings = registry.get("registry_bindings")
    expected_bindings = {
        "board_payload_inventory": str(BOARD_INVENTORY),
        "flight_event_plan_contract": str(FEP_CONTRACT),
        "ui_runtime_reach": "docs/system/UI_RUNTIME_REACH.yaml",
        "input_influence_registry": "docs/system/INPUT_INFLUENCE_REGISTRY.yaml",
        "catalog_field_reach": "docs/system/CATALOG_FIELD_REACH.yaml",
    }
    if bindings != expected_bindings:
        errors.append("registry_bindings must exactly name the Phase-2 registries")

    if board.get("authority_domain_registry") != str(REGISTRY):
        errors.append("BOARD_PAYLOAD_INVENTORY must point to AUTHORITY_DOMAIN_REGISTRY")
    target_allow = set(board.get("target_production_allow_list_after_binding") or [])
    for required in ("board_event_binding_package", "operational_mission_package"):
        if required not in target_allow:
            errors.append(f"target_production_allow_list_after_binding missing {required}")
    forbidden = set(board.get("production_forbidden") or [])
    for required in (
        "vehicle_design_draft",
        "simulation_scenario_draft",
        "mission_draft",
        "flight_execution_package_v2",
    ):
        if required not in forbidden:
            errors.append(f"BOARD_PAYLOAD_INVENTORY.production_forbidden missing {required}")

    owner_matrix = fep.get("owner_matrix")
    if not isinstance(owner_matrix, dict):
        errors.append("FLIGHT_EVENT_PLAN_CONTRACTS.owner_matrix must be a mapping")
    else:
        for required in (
            "vehicle_design",
            "simulation_scenario",
            "gnc",
            "flight_phase_manager",
            "flight_event_plan",
            "hardware_configuration",
            "operations_gcs",
            "board_runtime",
        ):
            if required not in owner_matrix:
                errors.append(f"FlightEventPlan owner_matrix missing {required}")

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
    print("PASS: authority-domain registry and Phase-2 bindings are consistent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
