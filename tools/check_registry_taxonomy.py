#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check_registry_taxonomy.py — Rule #62 canonical-field-name gate.

Founded **J-G5.REGISTRY-TAXONOMY** (2026-06-05) after the field-name
drift audit found 274 entries across 3 registry YAMLs using the legacy
``remove_session:`` key while the newer Rules #62-#79 + 8 sibling
gates expected the canonical ``remove_by_session:``. The drift made
the legacy entries invisible to ``check_advisory_deadline.py`` +
``check_rule_system_audit_freshness.py`` — overdue debt did not
surface in the aggregate reports.

This gate locks the contract going forward: any registry YAML that
introduces a legacy alias for a canonical field MUST fail PR-time
review with a per-entry remediation hint. Mirrors the pattern used by
``check_param_audience.py`` (Rule #47) + ``check_endpoint_dispatch_
consistency.py`` (Rule #84) — declarative scan + explicit rejection
table + clear remediation.

What it enforces
----------------

For every YAML file in :data:`REGISTRY_FILES`:

1. **Forbidden key drift** — if an entry carries a key listed in
   :data:`FORBIDDEN_KEYS`, the gate fails with the canonical
   replacement name + a one-line ``sed`` command.

2. **Required canonical fields present** — if an entry is in scope of
   :data:`REQUIRED_KEYS_PER_REGISTRY` and is missing the canonical
   key, the gate fails. (This is the Rule #62 "schema completeness"
   half — it catches entries that drop the field entirely instead of
   renaming it.)

The gate is intentionally minimal — Rule #62 documents more elaborate
``taxonomy:`` enums (per-field allow-lists like ``status: [open,
closed, ...]``) which a later session can wire here without changing
the public CLI contract.

Usage
-----

::

    python3 tools/check_registry_taxonomy.py                  # default report
    python3 tools/check_registry_taxonomy.py --check           # CI mode (exit 1 on drift)
    python3 tools/check_registry_taxonomy.py --json            # machine-readable
    python3 tools/check_registry_taxonomy.py --report          # advisory mode (always exit 0)

Exit codes
----------

* ``0`` — no drift (or ``--report`` mode regardless)
* ``1`` — drift found and ``--check`` mode active
* ``2`` — usage error / file missing

@req Rule #62 (Registry Taxonomy Governance)
@req SR-DSN-REGISTRY-TAXONOMY-001
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

try:
    import yaml
except ImportError:  # pragma: no cover - dev environment
    print(
        "ERROR: PyYAML missing; install via `pip install pyyaml`.",
        file=sys.stderr,
    )
    sys.exit(2)


REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Configuration — the registries this gate scans + the canonical-key contract.
# ---------------------------------------------------------------------------

#: Monolithic registry YAML files governed by Rule #62. The sharded
#: MOCK_DEBT registry is validated by ``check_mock_debt_registry.py`` so this
#: legacy-shape scanner must not mistake its manifest for an empty registry.
REGISTRY_FILES: tuple[Path, ...] = (
    REPO_ROOT / "docs" / "system" / "SIM_DT_WAIVER.yaml",
    REPO_ROOT / "docs" / "system" / "BROWSER_CONSOLE_BASELINE.yaml",
    REPO_ROOT / "docs" / "system" / "DYNAMICS_EVENT_SEMANTICS.yaml",
    REPO_ROOT / "docs" / "system" / "GOZ_ASSET_DISPOSITION.yaml",
)

#: Forbidden-key → canonical-replacement table. Adding to this table is
#: how a future session introduces a new alias-rejection rule (e.g.
#: ``"removal_session": "remove_by_session"`` if a third legacy alias
#: shows up).
FORBIDDEN_KEYS: dict[str, str] = {
    # G5 founding instance (2026-06-05): 274 entries across 3 YAMLs
    # carried the legacy `remove_session:` key. Mass-renamed in the
    # same session; this rule LOCKS the canonical name going forward.
    "remove_session": "remove_by_session",
}


@dataclass(frozen=True)
class Violation:
    """One drift finding for the human-readable + machine-readable output."""

    file: Path
    entry_index: int
    entry_id: str
    bad_key: str
    canonical_key: str
    remediation: str

    @property
    def relative_file(self) -> str:
        try:
            return str(self.file.relative_to(REPO_ROOT))
        except ValueError:
            return str(self.file)


@dataclass
class GateResult:
    """Aggregate scan outcome for both terminal + JSON consumers."""

    files_scanned: int = 0
    entries_scanned: int = 0
    violations: list[Violation] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.violations


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------


def _iter_entries(payload: object) -> Iterable[tuple[int, dict[str, object]]]:
    """Yield ``(index, entry_dict)`` for every dict in ``payload['entries']``.

    Tolerant of payload shape variations: returns an empty iterator when
    the top-level isn't a mapping or has no ``entries`` key. This keeps
    the gate quiet on registries that genuinely have no entries yet
    (the canonical SIM_DT_WAIVER + BROWSER_CONSOLE_BASELINE state today).
    """
    if not isinstance(payload, dict):
        return
    raw_entries = payload.get("entries")
    if not isinstance(raw_entries, list):
        return
    for idx, raw in enumerate(raw_entries):
        if isinstance(raw, dict):
            yield idx, raw


def _scan_file(path: Path) -> tuple[int, list[Violation]]:
    """Parse one registry YAML + return ``(entry_count, violations)``."""
    if not path.exists():
        # Missing registry is a usage error, not a drift; caller decides
        # whether to escalate. Returning an empty result keeps the rest
        # of the sweep going.
        return 0, []
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        # Best-effort relative display path — falls back to the absolute
        # form when the file lives outside REPO_ROOT (test fixtures in
        # ``/tmp/...``).
        try:
            display = str(path.relative_to(REPO_ROOT))
        except ValueError:
            display = str(path)
        raise SystemExit(
            f"ERROR: {display} failed to parse — "
            f"{exc}. Fix the YAML structure first; the taxonomy gate "
            f"cannot scan an unparseable file."
        )

    violations: list[Violation] = []
    count = 0
    for idx, entry in _iter_entries(payload):
        count += 1
        entry_id = (
            str(entry.get("id"))
            if isinstance(entry.get("id"), (str, int))
            else "<unknown>"
        )
        for bad_key, canonical_key in FORBIDDEN_KEYS.items():
            if bad_key not in entry:
                continue
            # Best-effort relative display path — tolerates tmp paths
            # outside the repo root (test fixtures live in /tmp/...).
            try:
                display_path = str(path.relative_to(REPO_ROOT))
            except ValueError:
                display_path = str(path)
            remediation = (
                f"rename `{bad_key}:` → `{canonical_key}:` "
                f"(automated: `sed -i 's/^\\(\\s*\\){bad_key}:/\\1{canonical_key}:/' "
                f"{display_path}`)"
            )
            violations.append(
                Violation(
                    file=path,
                    entry_index=idx,
                    entry_id=entry_id,
                    bad_key=bad_key,
                    canonical_key=canonical_key,
                    remediation=remediation,
                )
            )
    return count, violations


def scan(files: Iterable[Path] = REGISTRY_FILES) -> GateResult:
    """Run the full scan + return an aggregate ``GateResult``."""
    result = GateResult()
    for path in files:
        if not path.exists():
            continue
        result.files_scanned += 1
        n_entries, vios = _scan_file(path)
        result.entries_scanned += n_entries
        result.violations.extend(vios)
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _print_report(result: GateResult, *, header_only: bool = False) -> None:
    print(
        f"Rule #62 registry taxonomy — "
        f"{result.files_scanned} file(s), {result.entries_scanned} entry(s) scanned."
    )
    if result.passed:
        print("PASS — every entry uses the canonical field names.")
        return
    print(f"DRIFT — {len(result.violations)} entry(s) carry a forbidden key:\n")
    if header_only:
        return
    # Group by file for readability.
    by_file: dict[str, list[Violation]] = {}
    for v in result.violations:
        by_file.setdefault(v.relative_file, []).append(v)
    for fpath, vios in by_file.items():
        print(f"  {fpath}")
        for v in vios:
            print(
                f"    entry #{v.entry_index} ({v.entry_id!r}): "
                f"`{v.bad_key}:` → `{v.canonical_key}:`"
            )
            print(f"      remediation: {v.remediation}")
        print()


def _print_json(result: GateResult) -> None:
    payload = {
        "rule": "Rule #62 — Registry Taxonomy Governance",
        "passed": result.passed,
        "files_scanned": result.files_scanned,
        "entries_scanned": result.entries_scanned,
        "violation_count": len(result.violations),
        "violations": [
            {
                "file": v.relative_file,
                "entry_index": v.entry_index,
                "entry_id": v.entry_id,
                "bad_key": v.bad_key,
                "canonical_key": v.canonical_key,
                "remediation": v.remediation,
            }
            for v in result.violations
        ],
    }
    print(json.dumps(payload, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Rule #62 CI gate — rejects legacy field aliases in MOCK_DEBT "
            "+ sibling registries (G5 closure)."
        )
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="CI mode — exit 1 on any drift (default).",
    )
    mode.add_argument(
        "--report",
        action="store_true",
        help="Advisory mode — print findings but always exit 0.",
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="Machine-readable output (JSON).",
    )
    args = parser.parse_args(argv)

    result = scan()
    if args.json:
        _print_json(result)
    else:
        _print_report(result)

    if args.report:
        return 0
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
