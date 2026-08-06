#!/usr/bin/env python3
"""Verify that each *declared closed sub-replacement* removed its predecessor.

The registry contains only closed replacements. Transitional compatibility is
owned by DEPRECATIONS.yaml and may not be represented as closed here. A green
result therefore does not claim that active transitions (for example the
contained FlightExecution v2 archive) have completed.

@req Rule #120 Replacement Closure Discipline
@req Rule #59 Test-the-Tester Discipline
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml


REGISTRY = Path("docs/system/REPLACEMENT_CLOSURE_CONTRACTS.yaml")
VALID_STATUS = {"closed"}
VALID_KINDS = {
    "runtime_path",
    "hardware_path",
    "build_target",
    "approval_path",
    "api_path",
}


def _safe_relative(root: Path, raw: Any, field: str, errors: list[str]) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        errors.append(f"{field}: expected a non-empty relative path")
        return None
    candidate = (root / raw).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        errors.append(f"{field}: path escapes repository root: {raw}")
        return None
    return candidate


def _string_list(entry: dict[str, Any], field: str, prefix: str,
                 errors: list[str]) -> list[str]:
    value = entry.get(field)
    if not isinstance(value, list) or not value:
        errors.append(f"{prefix}.{field}: expected a non-empty list")
        return []
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{prefix}.{field}[{index}]: expected non-empty text")
        else:
            result.append(item)
    return result


def _iter_text_files(root: Path) -> list[Path]:
    if root.is_file():
        return [root]
    if not root.is_dir():
        return []
    files: list[Path] = []
    for candidate in sorted(root.rglob("*")):
        if not candidate.is_file() or ".git" in candidate.parts:
            continue
        try:
            candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        files.append(candidate)
    return files


def check(root: Path) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    registry_path = root / REGISTRY
    if not registry_path.is_file():
        return [f"missing replacement closure registry: {REGISTRY}"]
    try:
        document = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return [f"cannot read replacement closure registry: {exc}"]
    if not isinstance(document, dict):
        return ["replacement closure registry must be a mapping"]
    if document.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if document.get("registry_type") != "replacement_closure_contracts":
        errors.append("registry_type must be replacement_closure_contracts")
    taxonomy = document.get("taxonomy")
    expected_taxonomy = {
        "status": ["closed"],
        "kind": sorted(VALID_KINDS),
    }
    if not isinstance(taxonomy, dict):
        errors.append("taxonomy must be a mapping")
    else:
        if taxonomy.get("status") != expected_taxonomy["status"]:
            errors.append("taxonomy.status must be exactly [closed]")
        kinds = taxonomy.get("kind")
        if not isinstance(kinds, list) or sorted(kinds) != expected_taxonomy["kind"]:
            errors.append("taxonomy.kind does not match the closed kind set")
    entries = document.get("entries")
    if not isinstance(entries, list):
        errors.append("entries must be a list")
        return errors
    if not entries:
        errors.append(
            "entries must contain at least one closed replacement; "
            "an empty registry is a vacuous pass"
        )
        return errors

    seen: set[str] = set()
    for index, raw in enumerate(entries):
        prefix = f"entries[{index}]"
        if not isinstance(raw, dict):
            errors.append(f"{prefix}: expected a mapping")
            continue
        entry_id = raw.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            errors.append(f"{prefix}.id: expected non-empty text")
            entry_id = prefix
        elif entry_id in seen:
            errors.append(f"{prefix}.id: duplicate id {entry_id}")
        seen.add(str(entry_id))
        prefix = str(entry_id)
        if raw.get("status") not in VALID_STATUS:
            errors.append(f"{prefix}.status: only closed is allowed")
        if raw.get("kind") not in VALID_KINDS:
            errors.append(f"{prefix}.kind: unknown replacement kind")

        replacement_artifacts = _string_list(
            raw, "replacement_artifacts", prefix, errors)
        retired_artifacts = _string_list(raw, "retired_artifacts", prefix, errors)
        forbidden_symbols = _string_list(raw, "forbidden_symbols", prefix, errors)
        scan_roots = _string_list(raw, "scan_roots", prefix, errors)
        evidence_tests = _string_list(raw, "evidence_tests", prefix, errors)

        for field, values, must_exist in (
            ("replacement_artifacts", replacement_artifacts, True),
            ("retired_artifacts", retired_artifacts, False),
            ("evidence_tests", evidence_tests, True),
        ):
            for item_index, item in enumerate(values):
                path = _safe_relative(
                    root, item, f"{prefix}.{field}[{item_index}]", errors)
                if path is None:
                    continue
                if must_exist and not path.is_file():
                    errors.append(f"{prefix}: required artifact is missing: {item}")
                if not must_exist and path.exists():
                    errors.append(f"{prefix}: retired artifact still exists: {item}")

        scanned_files: list[Path] = []
        for item_index, item in enumerate(scan_roots):
            path = _safe_relative(
                root, item, f"{prefix}.scan_roots[{item_index}]", errors)
            if path is None:
                continue
            if not path.exists():
                errors.append(f"{prefix}: scan root is missing: {item}")
                continue
            scanned_files.extend(_iter_text_files(path))
        for symbol in forbidden_symbols:
            for path in scanned_files:
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if symbol in text:
                    errors.append(
                        f"{prefix}: forbidden symbol {symbol!r} remains in "
                        f"{path.relative_to(root)}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path,
                        default=Path(__file__).resolve().parents[1])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    errors = check(args.root)
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print(
        "PASS: every declared closed sub-replacement satisfies its negative "
        "evidence; active transitions remain governed by DEPRECATIONS.yaml"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
