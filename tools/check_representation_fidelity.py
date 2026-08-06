#!/usr/bin/env python3
"""Rule #114 gate: a shaped backend quantity must reach a shape-preserving view.

A non-scalar quantity (time_series, field_2d, distribution, matrix_structure,
spatial_geometric, event_timeline, enum_state, profile_1d) that reaches the UI
is not adequately represented until it is rendered in a form that preserves its
shape. Rendering it as a scalar / table / enum-number is a silent
representation-fidelity loss (F114): green on the reach rules (#10/#113), blind
to the operator.

The registry `docs/system/VISUAL_REPRESENTATION_CONTRACTS.yaml` records, per
quantity: its shape_class, the source_ref that produces/types it, and either
(a) status=shape_adequate with a view_component + tests that prove the shape is
drawn, or (b) status=scalar_reduced_debt with a tracker + remove_by_session so
the gap is loud (Rule #7 + Rule #13), never hidden.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

import yaml


ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "VISUAL_REPRESENTATION_CONTRACTS.yaml"

# shape_class == scalar is the only class for which a plain number is adequate.
VALID_SHAPE_CLASSES = {
    "scalar",
    "enum_state",
    "time_series",
    "profile_1d",
    "field_2d",
    "distribution",
    "spatial_geometric",
    "matrix_structure",
    "event_timeline",
}
VALID_STATUS = {"shape_adequate", "scalar_reduced_debt"}

REQUIRED_COMMON = {
    "id",
    "quantity_id",
    "shape_class",
    "source_ref",
    "required_view_kind",
    "status",
}

SESSION_RE = re.compile(r"^J-[A-Z0-9][A-Z0-9._-]*$")


def _load_registry(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return []
    entries = data.get("entries", [])
    return entries if isinstance(entries, list) else []


def _validate_path_ref(entry_id: str, field: str, value: Any) -> list[str]:
    """A path:fragment reference must point at a real file containing fragment."""
    if not isinstance(value, str) or not value.strip():
        return [f"[{entry_id}] {field} must be a non-empty path:fragment reference"]
    raw_path, separator, fragment = value.partition(":")
    path = ROOT / raw_path
    issues: list[str] = []
    if not path.is_file():
        issues.append(f"[{entry_id}] {field} file does not exist: {raw_path!r}")
        return issues
    if not separator or not fragment.strip():
        issues.append(f"[{entry_id}] {field} must include a non-empty :fragment")
        return issues
    if fragment.strip() not in path.read_text(encoding="utf-8"):
        issues.append(
            f"[{entry_id}] {field} fragment {fragment.strip()!r} is absent from {raw_path!r}"
        )
    return issues


def _validate_entry(entry: dict[str, Any]) -> list[str]:
    entry_id = entry.get("id", "<unknown-id>")
    missing = REQUIRED_COMMON - set(entry)
    if missing:
        return [f"[{entry_id}] missing required fields: {sorted(missing)}"]

    issues: list[str] = []

    shape_class = entry.get("shape_class")
    if shape_class not in VALID_SHAPE_CLASSES:
        issues.append(
            f"[{entry_id}] invalid shape_class {shape_class!r}; expected one of "
            f"{sorted(VALID_SHAPE_CLASSES)}"
        )

    status = entry.get("status")
    if status not in VALID_STATUS:
        issues.append(
            f"[{entry_id}] invalid status {status!r}; expected one of {sorted(VALID_STATUS)}"
        )

    view_kind = entry.get("required_view_kind")
    if not isinstance(view_kind, str) or not view_kind.strip():
        issues.append(f"[{entry_id}] required_view_kind must be a non-empty string")

    issues.extend(_validate_path_ref(str(entry_id), "source_ref", entry.get("source_ref")))

    if status == "shape_adequate":
        # A number is adequate only for a genuine scalar; every other class
        # must name a shape-preserving view component + a proving test.
        if shape_class == "scalar":
            pass
        else:
            issues.extend(
                _validate_path_ref(str(entry_id), "view_component", entry.get("view_component"))
            )
            tests = entry.get("tests")
            if not isinstance(tests, list) or not tests:
                issues.append(
                    f"[{entry_id}] shape_adequate non-scalar must list >=1 test path:proof"
                )
            else:
                for test_ref in tests:
                    issues.extend(_validate_path_ref(str(entry_id), "tests", test_ref))

    elif status == "scalar_reduced_debt":
        if shape_class == "scalar":
            issues.append(
                f"[{entry_id}] scalar shape_class cannot be scalar_reduced_debt "
                "(a scalar has no shape to lose)"
            )
        tracker = entry.get("tracker")
        if not isinstance(tracker, str) or not tracker.strip():
            issues.append(f"[{entry_id}] scalar_reduced_debt requires a non-empty tracker")
        remove_by = entry.get("remove_by_session")
        if not isinstance(remove_by, str) or not SESSION_RE.match(remove_by or ""):
            issues.append(
                f"[{entry_id}] scalar_reduced_debt requires remove_by_session matching "
                "^J-... (loud, dated debt per Rule #7/#13)"
            )

    return issues


def run_audit(registry_path: Path | None = None) -> dict[str, Any]:
    entries = _load_registry(registry_path or REGISTRY_PATH)
    issues: list[str] = []
    seen_ids: set[str] = set()
    seen_quantities: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            issues.append("[<unknown-id>] registry entry must be a mapping")
            continue
        entry_id = entry.get("id")
        if isinstance(entry_id, str):
            if entry_id in seen_ids:
                issues.append(f"[{entry_id}] duplicate registry id")
            seen_ids.add(entry_id)
        quantity_id = entry.get("quantity_id")
        if isinstance(quantity_id, str):
            if quantity_id in seen_quantities:
                issues.append(f"[{entry_id}] duplicate quantity_id {quantity_id!r}")
            seen_quantities.add(quantity_id)
        issues.extend(_validate_entry(entry))
    return {
        "summary": {
            "entries": len(entries),
            "shape_adequate": sum(
                1 for e in entries if isinstance(e, dict) and e.get("status") == "shape_adequate"
            ),
            "scalar_reduced_debt": sum(
                1
                for e in entries
                if isinstance(e, dict) and e.get("status") == "scalar_reduced_debt"
            ),
            "issues": len(issues),
        },
        "issues": issues,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail when issues exist")
    mode.add_argument("--report", action="store_true", help="report without failing")
    mode.add_argument("--json", action="store_true", help="print JSON report")
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    args = parser.parse_args(argv)

    result = run_audit(args.registry)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for issue in result["issues"]:
            print(f"F114: {issue}")
        summary = result["summary"]
        print(
            "Rule #114 representation-fidelity: "
            f"{summary['entries']} entries "
            f"({summary['shape_adequate']} adequate, "
            f"{summary['scalar_reduced_debt']} debt), "
            f"{summary['issues']} issue(s)"
        )
    if args.report or args.json:
        return 0
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
