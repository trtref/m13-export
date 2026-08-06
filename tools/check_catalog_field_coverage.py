#!/usr/bin/env python3
"""J-CAT-SCEN.4 — catalog field coverage registry gate.

Checks ``docs/system/CATALOG_FIELD_COVERAGE.yaml`` (UI/wizard field ->
catalog/scenario/operator source classification). This is the reverse of
``CATALOG_FIELD_REACH.yaml`` and prevents catalog-reference mode from
displaying fabricated launch sites, targets, or GNC defaults as catalog
truth.

Usage:

    python3 tools/check_catalog_field_coverage.py
    python3 tools/check_catalog_field_coverage.py --report
    python3 tools/check_catalog_field_coverage.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print("check_catalog_field_coverage.py requires PyYAML.", file=sys.stderr)
    sys.exit(2)


ROOT = Path(__file__).resolve().parent.parent
COVERAGE_PATH = ROOT / "docs" / "system" / "CATALOG_FIELD_COVERAGE.yaml"
REACH_PATH = ROOT / "docs" / "system" / "CATALOG_FIELD_REACH.yaml"
REACH_ALLOW_PATH = ROOT / "docs" / "system" / "CATALOG_FIELD_REACH_ALLOW_LIST.yaml"

VALID_OWNERS = {
    "catalog-owned",
    "scenario-owned",
    "operator-owned",
    "derived",
    "runtime-result",
    "missing-catalog-input",
}
VALID_MISSING_POLICIES = {
    "catalog-value-required",
    "missing-catalog-input",
    "operator-choice-required",
    "scenario-default-only",
    "derived-from-catalog",
    "runtime-result-only",
}
VALID_REQUIRED_FOR = {
    "catalog-reference-display",
    "catalog-reference-direct-run",
    "customize-seed",
}
REQUIRED_FIELDS = {
    "id",
    "stage",
    "ui_field",
    "ui_files",
    "owner",
    "catalog_paths",
    "catalog_registry_ids",
    "missing_policy",
    "required_for",
}
DIRECT_RUN_VALUE_REQUIRED = {"catalog-owned", "derived", "missing-catalog-input"}
VALID_APPLIES_WHEN_OPERATORS = {"equals", "not_equals"}
APPLIES_WHEN_FIELDS = {"path", "operator", "value"}


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _entries(path: Path) -> list[dict[str, Any]]:
    entries = _load_yaml(path).get("entries", [])
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _known_catalog_registry_ids() -> set[str]:
    ids: set[str] = set()
    for path in (REACH_PATH, REACH_ALLOW_PATH):
        for entry in _entries(path):
            entry_id = entry.get("id")
            if isinstance(entry_id, str):
                ids.add(entry_id)
    return ids


def _repo_file_exists(path_ref: str) -> bool:
    head = path_ref.split(":", 1)[0].strip()
    return bool(head) and (ROOT / head).exists()


def _validate_applies_when(entry: dict[str, Any]) -> list[str]:
    predicate = entry.get("applies_when")
    if predicate is None:
        return []

    entry_id = entry.get("id", "<unknown-id>")
    if not isinstance(predicate, dict):
        return [f"[{entry_id}] applies_when must be a mapping"]

    issues: list[str] = []
    keys = set(predicate)
    if keys != APPLIES_WHEN_FIELDS:
        issues.append(
            f"[{entry_id}] applies_when keys must be exactly "
            f"{sorted(APPLIES_WHEN_FIELDS)}"
        )

    path = predicate.get("path")
    if not isinstance(path, str) or not path.startswith("rocket_properties."):
        issues.append(
            f"[{entry_id}] applies_when.path must start with 'rocket_properties.'"
        )

    operator = predicate.get("operator")
    if operator not in VALID_APPLIES_WHEN_OPERATORS:
        issues.append(
            f"[{entry_id}] invalid applies_when.operator {operator!r}"
        )

    value = predicate.get("value")
    if not isinstance(value, str) or not value.strip():
        issues.append(f"[{entry_id}] applies_when.value must be a non-empty string")
    return issues


def _is_fused_reserve_entry(entry: dict[str, Any]) -> bool:
    predicate = entry.get("applies_when")
    return (
        isinstance(predicate, dict)
        and set(predicate) == APPLIES_WHEN_FIELDS
        and predicate.get("path") == "rocket_properties.recommended_gnc.gnc_mode"
        and predicate.get("operator") == "equals"
        and predicate.get("value") == "fused_reserve"
    )


def _validate_entry(entry: dict[str, Any], known_registry_ids: set[str]) -> list[str]:
    issues: list[str] = []
    entry_id = entry.get("id", "<unknown-id>")

    missing = REQUIRED_FIELDS - set(entry.keys())
    if missing:
        return [f"[{entry_id}] missing required fields: {sorted(missing)}"]

    issues.extend(_validate_applies_when(entry))

    owner = entry.get("owner")
    if owner not in VALID_OWNERS:
        issues.append(f"[{entry_id}] invalid owner {owner!r}")

    missing_policy = entry.get("missing_policy")
    if missing_policy not in VALID_MISSING_POLICIES:
        issues.append(f"[{entry_id}] invalid missing_policy {missing_policy!r}")

    required_for = entry.get("required_for")
    if not isinstance(required_for, list):
        issues.append(f"[{entry_id}] required_for must be a list")
        required_for = []
    else:
        for value in required_for:
            if value not in VALID_REQUIRED_FOR:
                issues.append(f"[{entry_id}] invalid required_for value {value!r}")

    ui_files = entry.get("ui_files")
    if not isinstance(ui_files, list) or not ui_files:
        issues.append(f"[{entry_id}] ui_files must be a non-empty list")
    else:
        for ui_file in ui_files:
            if not isinstance(ui_file, str) or not _repo_file_exists(ui_file):
                issues.append(f"[{entry_id}] ui_file does not exist: {ui_file!r}")

    catalog_paths = entry.get("catalog_paths")
    if not isinstance(catalog_paths, list):
        issues.append(f"[{entry_id}] catalog_paths must be a list")
        catalog_paths = []

    catalog_registry_ids = entry.get("catalog_registry_ids")
    if not isinstance(catalog_registry_ids, list):
        issues.append(f"[{entry_id}] catalog_registry_ids must be a list")
        catalog_registry_ids = []
    for catalog_id in catalog_registry_ids:
        if catalog_id not in known_registry_ids:
            issues.append(f"[{entry_id}] unknown catalog_registry_id {catalog_id!r}")

    if owner in {"catalog-owned", "derived"}:
        if not catalog_paths:
            issues.append(f"[{entry_id}] {owner} entries require catalog_paths")
        if not catalog_registry_ids:
            issues.append(f"[{entry_id}] {owner} entries require catalog_registry_ids")

    if "catalog-reference-direct-run" in required_for and owner in DIRECT_RUN_VALUE_REQUIRED:
        if missing_policy not in {"catalog-value-required", "missing-catalog-input", "derived-from-catalog"}:
            issues.append(
                f"[{entry_id}] direct-run catalog values need a catalog/missing policy"
            )
        if missing_policy == "missing-catalog-input" and not entry.get("completion_gap"):
            issues.append(f"[{entry_id}] missing-catalog-input requires completion_gap")

    ui_field = str(entry.get("ui_field", ""))
    all_paths = [str(path) for path in catalog_paths]

    if "target" in ui_field:
        for path in all_paths:
            if "envelope.range_" in path:
                issues.append(
                    f"[{entry_id}] target fields must not source from envelope range"
                )

    is_geo = "launchSite" in ui_field or "target.geo" in ui_field
    if is_geo and entry.get("zero_zero_zero_policy") != "reject_as_catalog_truth":
        issues.append(
            f"[{entry_id}] geodetic catalog fields must reject 0/0/0 as truth"
        )

    if ui_field.startswith("gnc.") and owner == "catalog-owned":
        paths_are_recommended = all(
            path.startswith("rocket_properties.recommended_gnc")
            for path in all_paths
        )
        paths_are_fused = _is_fused_reserve_entry(entry) and all(
            path.startswith("rocket_properties.frg_") for path in all_paths
        )
        if not (paths_are_recommended or paths_are_fused):
            issues.append(
                f"[{entry_id}] catalog-owned GNC fields must source "
                "recommended_gnc, or a fused_reserve-conditional frg_* path"
            )

    if "gains" in ui_field:
        if not any(
            "control_gain_table" in path
            or "control_tuning" in path
            or (_is_fused_reserve_entry(entry) and "frg_gain_schedule" in path)
            for path in all_paths
        ):
            issues.append(
                f"[{entry_id}] GNC gains require recommended_gnc.control_gain_table "
                "or control_tuning, or a fused_reserve-conditional "
                "frg_gain_schedule"
            )

    if owner in {"scenario-owned", "operator-owned", "runtime-result"} and catalog_paths:
        issues.append(f"[{entry_id}] {owner} entries must not claim catalog_paths")

    return issues


def run_audit() -> dict[str, Any]:
    coverage = _load_yaml(COVERAGE_PATH)
    entries = coverage.get("entries", [])
    if not isinstance(entries, list):
        entries = []

    known_registry_ids = _known_catalog_registry_ids()
    issues: list[str] = []
    seen_ids: set[str] = set()
    seen_ui_fields: set[str] = set()
    owner_counts = {owner: 0 for owner in sorted(VALID_OWNERS)}

    for raw_entry in entries:
        if not isinstance(raw_entry, dict):
            issues.append("[<non-mapping-entry>] entry must be a mapping")
            continue
        entry = raw_entry
        entry_id = entry.get("id")
        ui_field = entry.get("ui_field")
        if isinstance(entry_id, str):
            if entry_id in seen_ids:
                issues.append(f"[{entry_id}] duplicate id")
            seen_ids.add(entry_id)
        if isinstance(ui_field, str):
            if ui_field in seen_ui_fields:
                issues.append(f"[{entry_id}] duplicate ui_field {ui_field!r}")
            seen_ui_fields.add(ui_field)
        owner = entry.get("owner")
        if owner in owner_counts:
            owner_counts[owner] += 1
        issues.extend(_validate_entry(entry, known_registry_ids))

    summary = {
        "entries": len(entries),
        "issues_count": len(issues),
        "owner_counts": owner_counts,
        "direct_run_entries": sum(
            1
            for entry in entries
            if isinstance(entry, dict)
            and "catalog-reference-direct-run" in (entry.get("required_for") or [])
        ),
    }
    return {"summary": summary, "issues": issues}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check CATALOG_FIELD_COVERAGE.yaml integrity."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", default=True)
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args()

    result = run_audit()
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    summary = result["summary"]
    issues = result["issues"]
    print("=" * 72)
    print("J-CAT-SCEN.4 — Catalog Field Coverage gate")
    print("=" * 72)
    print(f"Entries: {summary['entries']}")
    print(f"Direct-run entries: {summary['direct_run_entries']}")
    print(f"Issues found: {summary['issues_count']}")
    print()
    if issues:
        print("Issues:")
        for issue in issues:
            print(f"  - {issue}")
        print()
    else:
        print("OK — no issues detected.")
        print()

    if args.report:
        return 0
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
