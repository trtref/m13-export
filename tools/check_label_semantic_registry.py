#!/usr/bin/env python3
"""
tools/check_label_semantic_registry.py — Rule #56 Label Semantic Conditional gate

Validates `LABEL_SEMANTIC_REGISTRY.yaml` consistency:

  1. Every entry's `file` exists.
  2. Static-label entries carry both a fallback plan + remove_by_session.
  3. Entries with `conditional_expression: static` are debt-tracked.

Honest scope (Rule #38): a full Vue-template AST scan that catches
*new* static labels added without a registry entry requires Vue
template parsing infrastructure (vue-eslint-parser or @vue/compiler-
core). For the founding gate we validate the explicit registry
entries; future enhancement: add the heuristic scan once a Vue
template parser is wired into the tools/ codebase.

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on validation errors.
  --json     Machine-readable manifest.

@req SR-RULE56-001 Rule #56 — Label Semantic Conditional
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "LABEL_SEMANTIC_REGISTRY.yaml"


def load_registry() -> dict:
    if not REGISTRY.exists():
        return {"schema_version": 1, "entries": []}
    with REGISTRY.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def validate_entry(entry: dict, idx: int) -> list[str]:
    errors: list[str] = []
    label = entry.get("label", f"<entry #{idx}>")
    file_path = entry.get("file", "")
    if not file_path or not (REPO_ROOT / file_path).exists():
        errors.append(f"{label}: file does not exist: {file_path}")
    cond = entry.get("conditional_expression", "")
    if cond == "static":
        if not entry.get("fallback"):
            errors.append(
                f"{label}: static label requires fallback plan"
            )
        if not entry.get("remove_by_session"):
            errors.append(
                f"{label}: static label requires remove_by_session (debt)"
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
    static_count = 0
    conditional_count = 0
    for idx, entry in enumerate(entries):
        all_errors.extend(validate_entry(entry, idx))
        if entry.get("conditional_expression") == "static":
            static_count += 1
        else:
            conditional_count += 1

    report = {
        "schema_version": 1,
        "total_entries": len(entries),
        "conditional": conditional_count,
        "static_debt_tracked": static_count,
        "validation_errors": all_errors,
    }

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Rule #56 — Label Semantic Conditional gate\n"
        f"  Total entries:        {len(entries)}\n"
        f"  Conditional:          {conditional_count}\n"
        f"  Static (debt-tracked):{static_count}\n"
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
