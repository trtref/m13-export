#!/usr/bin/env python3
"""Migrate enforcement registry v2 to truthful gap-gate status schema v3.

The migration makes only filesystem-verifiable claims: a missing target is
``planned`` and an existing target is conservatively ``partial``. It never
assigns ``exists`` because completeness of a detector requires human review.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import yaml

from check_rule_enforcement_registry import (
    EXPECTED_DEFINITIONS,
    EXPECTED_GAP_GATE_STATUS_DEFINITIONS,
    GAP_GATE_STATUSES,
)


ROOT = Path(__file__).resolve().parent.parent
NEW_INVARIANTS = (
    "every_gap_declares_gate_status",
    "planned_gate_must_be_absent",
    "partial_or_exists_gate_must_exist",
    "gap_gate_status_cannot_regress",
)


def _target_path(repo_root: Path, raw_path: Any, *, rule_number: Any) -> Path:
    if not isinstance(raw_path, str) or not raw_path:
        raise ValueError(f"gap Rule #{rule_number}: target_gate is required")
    path = Path(raw_path)
    if (
        path.is_absolute()
        or ".." in path.parts
        or not raw_path.startswith("tools/")
        or not raw_path.endswith(".py")
    ):
        raise ValueError(f"gap Rule #{rule_number}: unsafe target_gate {raw_path!r}")
    return repo_root / path


def migrate(data: dict[str, Any], *, repo_root: Path = ROOT) -> dict[str, Any]:
    """Return a deterministic v3 registry without mutating ``data``."""
    if data.get("schema_version") != 2:
        raise ValueError("input registry must have schema_version: 2")

    taxonomy = data.get("taxonomy")
    if not isinstance(taxonomy, dict):
        raise ValueError("input registry taxonomy must be a mapping")
    if "gap_gate_status" in taxonomy:
        raise ValueError("v2 taxonomy must not already declare gap_gate_status")

    definitions = data.get("definitions")
    if not isinstance(definitions, dict):
        raise ValueError("input registry definitions must be a mapping")
    invariants = data.get("invariants")
    if not isinstance(invariants, dict):
        raise ValueError("input registry invariants must be a mapping")
    gaps = data.get("gaps")
    if not isinstance(gaps, dict):
        raise ValueError("input registry gaps must be a mapping")

    migrated = dict(data)
    migrated["schema_version"] = 3

    next_taxonomy = dict(taxonomy)
    next_taxonomy["gap_gate_status"] = list(GAP_GATE_STATUSES)
    migrated["taxonomy"] = next_taxonomy
    migrated["gap_gate_status_definitions"] = dict(EXPECTED_GAP_GATE_STATUS_DEFINITIONS)

    next_definitions = dict(definitions)
    next_definitions["gap"] = EXPECTED_DEFINITIONS["gap"]
    migrated["definitions"] = next_definitions

    next_invariants = dict(invariants)
    for invariant in NEW_INVARIANTS:
        next_invariants[invariant] = True
    migrated["invariants"] = next_invariants

    next_gaps: dict[Any, Any] = {}
    for rule_number, raw_entry in gaps.items():
        if not isinstance(raw_entry, dict):
            raise ValueError(f"gap Rule #{rule_number}: entry must be a mapping")
        if "gate_status" in raw_entry:
            raise ValueError(f"gap Rule #{rule_number}: v2 entry already has gate_status")
        target = _target_path(
            repo_root,
            raw_entry.get("target_gate"),
            rule_number=rule_number,
        )
        entry = dict(raw_entry)
        entry["gate_status"] = "partial" if target.is_file() else "planned"
        next_gaps[rule_number] = entry
    migrated["gaps"] = next_gaps
    return migrated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=ROOT,
        help="repository root used to classify target-gate presence",
    )
    args = parser.parse_args()
    raw = yaml.safe_load(args.input.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("input registry must be a YAML mapping")
    args.output.write_text(
        yaml.safe_dump(
            migrate(raw, repo_root=args.repo_root),
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
