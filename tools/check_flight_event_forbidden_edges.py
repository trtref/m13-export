#!/usr/bin/env python3
"""Guard forbidden post-GNC authority edges around FlightEventPlan."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
AUTHORITY_REGISTRY = Path("docs/system/AUTHORITY_DOMAIN_REGISTRY.yaml")
FEP_CONTRACT = Path("docs/system/FLIGHT_EVENT_PLAN_CONTRACTS.yaml")
FEP_PY = Path("py_glue/m13_py/server/flight_event_plans.py")
FEP_TS = Path("web/src/types/flightEventPlan.ts")
FEP_CPP = Path("embedded/runtime/include/jihad/runtime/flight_event_plan.hpp")

SCANNED_FEP_ARTIFACTS = (FEP_PY, FEP_TS, FEP_CPP)

# Some strings must appear in the Python deny-list and YAML contract; they are
# forbidden as *payload authority*, not forbidden as declared guard text.
DECLARATION_ARTIFACTS = {FEP_CONTRACT, FEP_PY}


def _load(root: Path, path: Path) -> dict[str, Any]:
    payload = yaml.safe_load((root / path).read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must be a mapping")
    return payload


def _forbidden_tokens_by_edge(registry: dict[str, Any]) -> dict[str, set[str]]:
    edges = registry.get("forbidden_edges")
    result: dict[str, set[str]] = {}
    if not isinstance(edges, list):
        return result
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        edge_id = edge.get("id")
        tokens = edge.get("forbidden_tokens")
        if isinstance(edge_id, str) and isinstance(tokens, list):
            result[edge_id] = {token for token in tokens if isinstance(token, str)}
    return result


def check(root: Path = ROOT) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    try:
        registry = _load(root, AUTHORITY_REGISTRY)
        fep = _load(root, FEP_CONTRACT)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        return [str(exc)]

    edge_tokens = _forbidden_tokens_by_edge(registry)
    required_edges = {
        "flight-event-plan-to-hardware-endpoint",
        "flight-event-plan-to-guidance-law",
        "flight-event-plan-to-phase-machine",
        "flight-execution-v2-to-board-runtime",
    }
    missing = required_edges - set(edge_tokens)
    if missing:
        errors.append(f"missing FlightEventPlan forbidden edges: {sorted(missing)}")

    shape = fep.get("flight_event_plan_shape")
    declared_forbidden = set(shape.get("forbidden_fields") or []) if isinstance(shape, dict) else set()
    for edge_id in required_edges - {"flight-execution-v2-to-board-runtime"}:
        for token in edge_tokens.get(edge_id, set()):
            if token not in declared_forbidden:
                errors.append(f"{edge_id}: token {token!r} is not forbidden by FlightEventPlan contract")

    for path in SCANNED_FEP_ARTIFACTS:
        try:
            text = (root / path).read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"cannot read {path}: {exc}")
            continue
        for edge_id, tokens in edge_tokens.items():
            if not edge_id.startswith("flight-event-plan"):
                continue
            for token in tokens:
                if path in DECLARATION_ARTIFACTS:
                    continue
                if token in text:
                    errors.append(f"{path}: forbidden edge token {token!r} from {edge_id} appears in mirror")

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
    print("PASS: FlightEventPlan forbidden authority edges are registered and guarded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
