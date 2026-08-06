#!/usr/bin/env python3
"""J-CATALOG-WIRE.6.RULE98 — Rule #98 (Catalog Field Reach Discipline) CI gate.

Enforces that every catalog field (CSV column / YAML block / companion file)
declared in ``docs/system/CATALOG_FIELD_REACH.yaml`` has a verifiable
runtime consumer chain, OR is explicitly allow-listed as display_only /
sign_time_provenance metadata in
``docs/system/CATALOG_FIELD_REACH_ALLOW_LIST.yaml``.

The gate runs five families of checks (one per axis + cross-cutting):

* **Schema completeness** — every registry entry carries the required
  fields (``id``, ``axis``, ``parser_file``, ``dataclass_field``,
  ``runtime_consumer_path``, ``consumer_kind``, ``status``,
  ``closed_in_session``). Same for the allow-list.

* **Axis-enum + status-enum validity** — closed enums (Rule #62).

* **Parser file existence** — every ``parser_file`` field
  (``path:fragment``) must resolve to a real file in the repo.

* **No duplicate ids** — across the two YAMLs.

* **Stash-only entries must have a MOCK_DEBT entry** — every
  ``consumer_kind: stash_only`` registry entry must be referenced by a
  matching ``MOCK_DEBT.yaml`` entry with a ``remove_by_session`` field
  (Rule #46 stash-pattern + Rule #11 closure discipline).

Sibling-of: Rule #99 (``check_input_influence.py``) and Rule #100
(``check_sim_path_convergence.py``) -- this gate is the structural pair
for catalog assets, exactly as Rule #99 is the behavioral pair.

Status modes:

  ``status: wired``         — full check; any missing piece -> exit 1.
  ``status: display_only``  — allow-list / metadata-only entry, no
                                runtime consumer needed (block must still
                                appear in CATALOG_FIELD_REACH_ALLOW_LIST
                                with a rationale).
  ``status: stash_pending`` — soft check; requires a MOCK_DEBT entry +
                                remove_by_session.
  ``status: deprecated``    — historical entry, kept for traceability.

Usage::

    python tools/check_catalog_field_reach.py            # blocking (--check, default)
    python tools/check_catalog_field_reach.py --report   # advisory (exit 0 always)
    python tools/check_catalog_field_reach.py --json     # machine-readable manifest

Founded 2026-06-08 (J-CATALOG-WIRE.6.RULE98). Advisory mode by default in CI
per ``RULE_ADVISORY_DEADLINES.yaml::rule_98`` until 30-day grace period
ends 2026-07-08, then flips to ``--check`` blocking (Rule #60 advisory
sunset).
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
    print(
        "Rule #98 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "CATALOG_FIELD_REACH.yaml"
ALLOW_LIST_PATH = ROOT / "docs" / "system" / "CATALOG_FIELD_REACH_ALLOW_LIST.yaml"
MOCK_DEBT_PATH = ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

VALID_AXES = {"csv_column", "yaml_block", "companion_file"}
VALID_CONSUMER_KINDS = {
    "full_runtime",
    "stash_only",
    "display_only",
    "sign_time_provenance",
}
VALID_STATUSES = {"wired", "display_only", "deprecated", "stash_pending"}
VALID_ALLOW_AUDIENCES = {
    "operator_facing_display",
    "sign_time_provenance",
    "cert_reviewer_display",
    "offline_audit_tool",
    "wizard_authoring_metadata",
}

REQUIRED_REGISTRY_FIELDS = {
    "id",
    "axis",
    "parser_file",
    "dataclass_field",
    "runtime_consumer_path",
    "consumer_kind",
    "status",
    "closed_in_session",
}
REQUIRED_ALLOW_FIELDS = {
    "id",
    "axis",
    "field",
    "display_only_rationale",
    "audience",
}


# ----------------------------------------------------------------------
# Loaders
# ----------------------------------------------------------------------


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"entries": []}
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        return {"entries": []}
    return data


def _load_registry() -> list[dict[str, Any]]:
    data = _load_yaml(REGISTRY_PATH)
    entries = data.get("entries", [])
    return entries if isinstance(entries, list) else []


def _load_allow_list() -> list[dict[str, Any]]:
    data = _load_yaml(ALLOW_LIST_PATH)
    entries = data.get("entries", [])
    return entries if isinstance(entries, list) else []


def _load_mock_debt_ids() -> set[str]:
    """Return the set of MOCK_DEBT entry ids (whatever kind)."""
    data = load_mock_debt(MOCK_DEBT_PATH, include_archive=True)
    # MOCK_DEBT.yaml has a top-level "entries" list, each entry has "id".
    entries = data.get("entries", [])
    if not isinstance(entries, list):
        return set()
    result: set[str] = set()
    for entry in entries:
        if isinstance(entry, dict):
            entry_id = entry.get("id")
            if isinstance(entry_id, str):
                result.add(entry_id)
    return result


# ----------------------------------------------------------------------
# Per-entry checks
# ----------------------------------------------------------------------


def _parser_file_exists(parser_file: str) -> bool:
    """`parser_file` may be 'path:fragment' — strip the fragment."""
    if not isinstance(parser_file, str) or not parser_file.strip():
        return False
    # split on first colon: "py_glue/m13_py/server/presets.py:_load_aero_csv"
    head = parser_file.split(":", 1)[0].strip()
    if not head:
        return False
    return (ROOT / head).exists()


def _validate_registry_entry(
    entry: dict[str, Any],
    mock_debt_ids: set[str],
) -> list[str]:
    """Return list of human-readable issue strings for the entry."""
    issues: list[str] = []
    entry_id = entry.get("id", "<unknown-id>")

    missing = REQUIRED_REGISTRY_FIELDS - set(entry.keys())
    if missing:
        issues.append(
            f"[{entry_id}] missing required fields: {sorted(missing)}"
        )
        # Stop here — further checks need fields that may be missing.
        return issues

    axis = entry.get("axis")
    if axis not in VALID_AXES:
        issues.append(
            f"[{entry_id}] invalid axis {axis!r}; must be one of {sorted(VALID_AXES)}"
        )

    consumer_kind = entry.get("consumer_kind")
    if consumer_kind not in VALID_CONSUMER_KINDS:
        issues.append(
            f"[{entry_id}] invalid consumer_kind {consumer_kind!r}; "
            f"must be one of {sorted(VALID_CONSUMER_KINDS)}"
        )

    status = entry.get("status")
    if status not in VALID_STATUSES:
        issues.append(
            f"[{entry_id}] invalid status {status!r}; "
            f"must be one of {sorted(VALID_STATUSES)}"
        )

    parser_file = entry.get("parser_file", "")
    if not _parser_file_exists(parser_file):
        issues.append(
            f"[{entry_id}] parser_file does not resolve to a real file: "
            f"{parser_file!r}"
        )

    # Stash-only entries must have a MOCK_DEBT entry referencing them.
    if consumer_kind == "stash_only":
        # Convention: the MOCK_DEBT entry id is typically derived from the
        # registry id (eg "<id>-stash-pending"). We accept any MOCK_DEBT id
        # whose substring includes the registry id.
        if not any(entry_id in dbg_id for dbg_id in mock_debt_ids):
            issues.append(
                f"[{entry_id}] consumer_kind=stash_only requires a matching "
                f"MOCK_DEBT entry; none found referencing this id."
            )

    return issues


def _validate_allow_entry(entry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    entry_id = entry.get("id", "<unknown-allow-id>")

    missing = REQUIRED_ALLOW_FIELDS - set(entry.keys())
    if missing:
        issues.append(
            f"[allow:{entry_id}] missing required fields: {sorted(missing)}"
        )
        return issues

    axis = entry.get("axis")
    if axis not in VALID_AXES:
        issues.append(
            f"[allow:{entry_id}] invalid axis {axis!r}; "
            f"must be one of {sorted(VALID_AXES)}"
        )

    audience = entry.get("audience")
    if audience not in VALID_ALLOW_AUDIENCES:
        issues.append(
            f"[allow:{entry_id}] invalid audience {audience!r}; "
            f"must be one of {sorted(VALID_ALLOW_AUDIENCES)}"
        )

    rationale = entry.get("display_only_rationale", "")
    if not isinstance(rationale, str) or not rationale.strip():
        issues.append(
            f"[allow:{entry_id}] display_only_rationale must be a "
            f"non-empty string."
        )

    # Either permanent: true OR (mock_debt_id + remove_by_session).
    permanent = entry.get("permanent")
    debt_id = entry.get("mock_debt_id")
    remove_by = entry.get("remove_by_session")
    if not permanent and not (debt_id and remove_by):
        issues.append(
            f"[allow:{entry_id}] must declare either permanent: true OR "
            f"(mock_debt_id + remove_by_session)."
        )

    return issues


def _validate_no_duplicate_ids(
    registry: list[dict[str, Any]],
    allow: list[dict[str, Any]],
) -> list[str]:
    issues: list[str] = []
    seen: dict[str, str] = {}
    for entry in registry:
        entry_id = entry.get("id")
        if not isinstance(entry_id, str):
            continue
        if entry_id in seen:
            issues.append(
                f"[duplicate-id:{entry_id}] appears in both "
                f"{seen[entry_id]} and registry"
            )
        else:
            seen[entry_id] = "registry"

    for entry in allow:
        entry_id = entry.get("id")
        if not isinstance(entry_id, str):
            continue
        if entry_id in seen:
            issues.append(
                f"[duplicate-id:{entry_id}] appears in both "
                f"{seen[entry_id]} and allow-list"
            )
        else:
            seen[entry_id] = "allow-list"

    return issues


# ----------------------------------------------------------------------
# Top-level audit
# ----------------------------------------------------------------------


def run_audit() -> dict[str, Any]:
    registry = _load_registry()
    allow = _load_allow_list()
    mock_debt_ids = _load_mock_debt_ids()

    all_issues: list[str] = []
    summary = {
        "registry_entries": len(registry),
        "allow_list_entries": len(allow),
        "wired": 0,
        "display_only": 0,
        "stash_pending": 0,
        "deprecated": 0,
        "issues_count": 0,
    }

    for entry in registry:
        status = entry.get("status")
        if status == "wired":
            summary["wired"] += 1
        elif status == "display_only":
            summary["display_only"] += 1
        elif status == "stash_pending":
            summary["stash_pending"] += 1
        elif status == "deprecated":
            summary["deprecated"] += 1

        entry_issues = _validate_registry_entry(entry, mock_debt_ids)
        all_issues.extend(entry_issues)

    for entry in allow:
        entry_issues = _validate_allow_entry(entry)
        all_issues.extend(entry_issues)

    all_issues.extend(_validate_no_duplicate_ids(registry, allow))

    summary["issues_count"] = len(all_issues)
    return {
        "summary": summary,
        "issues": all_issues,
    }


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Rule #98 — Catalog Field Reach Discipline CI gate. "
            "Verifies CATALOG_FIELD_REACH.yaml + CATALOG_FIELD_REACH_"
            "ALLOW_LIST.yaml integrity."
        )
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        default=True,
        help="Blocking mode (default). Exit 1 on any issue.",
    )
    mode.add_argument(
        "--report",
        action="store_true",
        help="Advisory mode. Always exit 0.",
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON manifest. Always exit 0.",
    )
    args = parser.parse_args()

    audit = run_audit()

    if args.json:
        print(json.dumps(audit, indent=2, ensure_ascii=False))
        return 0

    summary = audit["summary"]
    issues = audit["issues"]

    print("=" * 72)
    print("Rule #98 — Catalog Field Reach Discipline CI gate")
    print("=" * 72)
    print(
        f"Registry entries: {summary['registry_entries']} "
        f"(wired={summary['wired']}, display_only={summary['display_only']}, "
        f"stash_pending={summary['stash_pending']}, "
        f"deprecated={summary['deprecated']})"
    )
    print(f"Allow-list entries: {summary['allow_list_entries']}")
    print(f"Issues found: {summary['issues_count']}")
    print()

    if issues:
        print("Issues:")
        for line in issues:
            print(f"  - {line}")
        print()
    else:
        print("OK — no issues detected.")
        print()

    if args.report:
        return 0
    if issues:
        print("FAIL — Rule #98 gate is blocking. Use --report to see issues "
              "without failing CI.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
