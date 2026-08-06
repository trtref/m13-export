#!/usr/bin/env python3
"""
tools/check_frontend_helper_adversarial.py — Rule #57 Frontend Helper Adversarial gate

Validates `FRONTEND_ADVERSARIAL_REGISTRY.yaml`:

  1. Every entry's `helper` file exists.
  2. Every entry declares a valid class:
     {projection, statistics, sampling, collection, general_math}.
  3. `sampling` entries declare `sampling_independence`.
  4. `collection` entries declare `size_cap`.
  5. `pending_implementation` entries carry `remove_by_session`.

Honest scope (Rule #38): an exhaustive "look at every TS/Py math
helper and check for an adversarial test" check requires a TS/Py
parser + heuristic test discovery. The MVP validates the explicit
registry; future enhancement: AST scan for un-registered helpers.

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on validation errors.
  --json     Machine-readable manifest.

@req SR-RULE57-001 Rule #57 — Frontend Helper Adversarial
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "FRONTEND_ADVERSARIAL_REGISTRY.yaml"

VALID_CLASSES = frozenset({
    "projection", "statistics", "sampling", "collection", "general_math",
})


def load_registry() -> dict:
    if not REGISTRY.exists():
        return {"schema_version": 1, "entries": []}
    with REGISTRY.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def validate_entry(entry: dict, idx: int) -> list[str]:
    errors: list[str] = []
    helper = entry.get("helper", f"<entry #{idx}>")
    cls = entry.get("class")
    if cls not in VALID_CLASSES:
        errors.append(
            f"{helper}: invalid class={cls!r}, must be one of {sorted(VALID_CLASSES)}"
        )
    helper_path = helper.split("::")[0].strip()
    if helper_path and not (REPO_ROOT / helper_path).exists():
        errors.append(f"{helper}: helper file does not exist: {helper_path}")
    if cls == "sampling" and not entry.get("sampling_independence"):
        errors.append(
            f"{helper}: class=sampling requires sampling_independence declaration"
        )
    if cls == "collection" and not entry.get("size_cap"):
        errors.append(
            f"{helper}: class=collection requires size_cap declaration"
        )
    if not entry.get("edge_cases"):
        errors.append(f"{helper}: must declare edge_cases (list of inputs)")
    status = entry.get("status", "wired")
    if status == "pending_implementation" and not entry.get("remove_by_session"):
        errors.append(
            f"{helper}: status=pending_implementation requires remove_by_session"
        )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not (args.report or args.check or args.json):
        args.report = True

    registry = load_registry()
    entries = registry.get("entries") or []

    all_errors: list[str] = []
    by_class: dict[str, int] = {c: 0 for c in VALID_CLASSES}
    pending = 0
    for idx, entry in enumerate(entries):
        all_errors.extend(validate_entry(entry, idx))
        cls = entry.get("class")
        if cls in by_class:
            by_class[cls] += 1
        if entry.get("status") == "pending_implementation":
            pending += 1

    report = {
        "schema_version": 1,
        "total_entries": len(entries),
        "by_class": by_class,
        "pending_implementation": pending,
        "validation_errors": all_errors,
    }

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Rule #57 — Frontend Helper Adversarial gate\n"
        f"  Total entries:        {len(entries)}\n"
        f"  By class:             {', '.join(f'{c}={n}' for c, n in by_class.items() if n)}\n"
        f"  Pending (debt-tracked):{pending}\n"
        f"  Validation errors:    {len(all_errors)}\n"
    )
    if all_errors:
        sys.stdout.write("\nErrors:\n")
        for err in all_errors:
            sys.stdout.write(f"  - {err}\n")

    if args.check and all_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
