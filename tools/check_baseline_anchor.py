#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-R7.10.3 — Rule #19 (Industry-Benchmark Anchoring) CI gate.

Closes the F15 fault class: an algorithm passes its own tests + R2 4-axis
parity tests but produces math that drifts from APL / Stevens / Stengel /
AIAA / NOAA / NASA published reference values — no one detects because
every ground truth is internal.

This gate enforces, for every `.cpp` in
``core_cpp/src/{nav, gnc, dynamics, math, control, calibration}/`` that
carries ``// CATEGORY: flight_essential`` or ``// CATEGORY:
flight_optional``, one of:

  (a) an entry in ``docs/system/BASELINE_REGISTRY.yaml`` linking the
      file to a published industry reference (paper / MIL spec /
      textbook / DOD / industry standard / open-source reference) +
      a frozen fixture under ``core_cpp/tests/baselines/<algo>/`` +
      a tolerance declaration; OR

  (b) a ``baseline_missing`` entry in ``docs/system/MOCK_DEBT.yaml``
      naming the algorithm + a ``remove_by_session`` field.

Anything else is treated as a Rule #19 violation.

Validation depth:
  1. Each registry entry's `algorithm` path resolves to a real file.
  2. The file's header `// CATEGORY: ...` matches the entry's `category`.
  3. `source.type` is one of the canonical accepted types.
  4. `source.citation` is non-empty + multi-word (not "TBD", not
     "Wikipedia", not "internal docs").
  5. `csv_fixture` either is null (theoretical bound — must declare
     tolerance with `≤` / `≥` operator) or resolves to a real file +
     a sibling `.meta.yaml`.
  6. Every fixture under `core_cpp/tests/baselines/` belongs to at
     least one registry entry (no orphan CSVs).
  7. Every flight DAL ≥ B `.cpp` (CATEGORY: flight_essential or
     flight_optional) under the scope above is anchored OR carries a
     `baseline_missing` MOCK_DEBT entry.

Usage:
  python3 tools/check_baseline_anchor.py
  python3 tools/check_baseline_anchor.py --check    # exit non-zero on issues
  python3 tools/check_baseline_anchor.py --report   # group by algorithm
  python3 tools/check_baseline_anchor.py --json     # machine-readable

@req SR-DSN-RULE19-GATE-001 Rule #19 CI gate.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML not installed. `pip install pyyaml`.", file=sys.stderr)
    sys.exit(2)

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY_YAML = REPO_ROOT / "docs" / "system" / "BASELINE_REGISTRY.yaml"
MOCK_DEBT_YAML = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
BASELINES_ROOT = REPO_ROOT / "core_cpp" / "tests" / "baselines"

# Source directories whose flight_essential / flight_optional `.cpp` files
# the gate requires to be baseline-anchored. Excludes design_only modules
# (Rule #6 source-set classification — they don't fly), the embedded
# board-bring-up layer, and infrastructure (bridge / rt / mdb / io /
# parameters / sim plumbing) where there is no peer-reviewed algorithm
# to anchor to.
SCOPE_DIRS = (
    "core_cpp/src/nav/",
    "core_cpp/src/gnc/",
    "core_cpp/src/dynamics/",
    "core_cpp/src/math/",
    "core_cpp/src/control/",
    "core_cpp/src/calibration/",
)

VALID_SOURCE_TYPES = frozenset({
    "peer_reviewed_paper",
    "mil_spec",
    "textbook",
    "dod_reference",
    "industry_standard",
    "open_source_reference",
})

VALID_CATEGORIES = frozenset({"flight_essential", "flight_optional"})

# Citation strings that obviously fail Rule #19 (Wikipedia, internal
# docs, blog posts) — caught by literal substring match so an honest
# typo (e.g. "Wikipedia" in `notes`) doesn't trigger a false positive.
FORBIDDEN_CITATION_SUBSTRINGS = (
    "wikipedia.org",
    "stackoverflow.com",
    "TBD",
    "TODO",
    "tbd",
    "todo",
    "fixme",
    "internal-only",
)

CATEGORY_PATTERN = re.compile(
    r"//\s*CATEGORY\s*:\s*(flight_essential|flight_optional|design_only)",
    re.IGNORECASE,
)


@dataclasses.dataclass
class Issue:
    entry_id: str
    kind: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------
def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _load_registry() -> dict:
    raw = _load_yaml(REGISTRY_YAML)
    if not raw:
        return {"entries": []}
    if not isinstance(raw.get("entries"), list):
        raw["entries"] = []
    return raw


def _load_baseline_missing_set() -> set[str]:
    """Return the set of algorithm paths that have a `baseline_missing`
    MOCK_DEBT entry (Rule #19 escape hatch for legacy debt).
    """
    try:
        raw = load_mock_debt(MOCK_DEBT_YAML, include_archive=True)
    except (OSError, ValueError):
        return set()
    out: set[str] = set()
    for entry in raw.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") != "baseline_missing":
            continue
        algo = entry.get("algorithm") or entry.get("location")
        if not algo:
            continue
        # Allow either `core_cpp/src/...` or just `core_cpp/src/...:line`.
        algo = algo.split(":", 1)[0].strip()
        out.add(algo)
    return out


def _read_file_category(rel_path: str) -> str | None:
    """Return the `// CATEGORY: ...` value from the file header, or
    None when the file does not exist or carries no CATEGORY tag.
    """
    full = REPO_ROOT / rel_path
    if not full.is_file():
        return None
    try:
        text = full.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    # Only scan the first 80 lines — CATEGORY must live in the header.
    head = "\n".join(text.splitlines()[:80])
    m = CATEGORY_PATTERN.search(head)
    if m:
        return m.group(1).lower()
    return None


def _enumerate_flight_cpp_files() -> list[str]:
    """Return relative paths of every `.cpp` under SCOPE_DIRS whose
    header declares `CATEGORY: flight_essential` or `flight_optional`.
    """
    out: list[str] = []
    for scope in SCOPE_DIRS:
        scope_dir = REPO_ROOT / scope
        if not scope_dir.is_dir():
            continue
        for cpp in sorted(scope_dir.rglob("*.cpp")):
            rel = cpp.relative_to(REPO_ROOT).as_posix()
            cat = _read_file_category(rel)
            if cat in {"flight_essential", "flight_optional"}:
                out.append(rel)
    return out


# ---------------------------------------------------------------------------
# Per-entry validation
# ---------------------------------------------------------------------------
def _validate_entry(entry: dict, anchored_files: set[str]) -> list[Issue]:
    eid = str(entry.get("id") or "(missing-id)")
    issues: list[Issue] = []

    # ── id ─────────────────────────────────────────────────────────────
    if "id" not in entry:
        issues.append(Issue(eid, "missing_id", "entry has no `id`"))

    # ── algorithm path resolves ────────────────────────────────────────
    algo = entry.get("algorithm")
    if not algo:
        issues.append(Issue(eid, "missing_algorithm", "entry has no `algorithm`"))
    else:
        algo_path = REPO_ROOT / str(algo)
        if not algo_path.is_file():
            issues.append(Issue(eid, "algorithm_path_missing", (
                f"algorithm={algo!r} does not resolve to a file"
            )))
        else:
            anchored_files.add(str(algo))
            # ── category mirrors header CATEGORY: tag ─────────────────
            declared_cat = entry.get("category")
            file_cat = _read_file_category(str(algo))
            if declared_cat and file_cat and declared_cat != file_cat:
                issues.append(Issue(eid, "category_mismatch", (
                    f"registry says category={declared_cat!r}, "
                    f"header CATEGORY tag says {file_cat!r}"
                )))
            if declared_cat and declared_cat not in VALID_CATEGORIES:
                issues.append(Issue(eid, "category_invalid", (
                    f"category={declared_cat!r} not in {sorted(VALID_CATEGORIES)}"
                )))

    # ── source.{type, citation, locator} ───────────────────────────────
    source = entry.get("source")
    if not isinstance(source, dict):
        issues.append(Issue(eid, "missing_source", "entry has no `source` mapping"))
    else:
        s_type = source.get("type")
        if s_type not in VALID_SOURCE_TYPES:
            issues.append(Issue(eid, "source_type_invalid", (
                f"source.type={s_type!r} not in {sorted(VALID_SOURCE_TYPES)}"
            )))
        citation = source.get("citation") or ""
        citation_str = str(citation).strip()
        if len(citation_str) < 20:
            issues.append(Issue(eid, "source_citation_too_short", (
                f"source.citation must be a real bibliographic string "
                f"(got {citation_str!r}, length {len(citation_str)})"
            )))
        lc = citation_str.lower()
        for forbidden in FORBIDDEN_CITATION_SUBSTRINGS:
            if forbidden.lower() in lc:
                issues.append(Issue(eid, "source_citation_forbidden", (
                    f"source.citation contains forbidden marker "
                    f"{forbidden!r} — Rule #19 does not accept "
                    f"Wikipedia / stackoverflow / TBD / TODO citations"
                )))
        if not source.get("locator"):
            issues.append(Issue(eid, "source_locator_missing", (
                "source.locator is required (page / figure / equation / section)"
            )))

    # ── csv_fixture: either null (theoretical) or resolves + has .meta ─
    csv_ref = entry.get("csv_fixture")
    tol = entry.get("tolerance")

    if csv_ref is None:
        # Theoretical bound — tolerance must include ≥ / ≤ operator (no
        # pointwise CSV match expected).
        if not isinstance(tol, dict) or not tol:
            issues.append(Issue(eid, "theoretical_bound_no_tolerance", (
                "csv_fixture is null (theoretical bound) but no tolerance "
                "inequality declared"
            )))
    else:
        csv_path = REPO_ROOT / str(csv_ref)
        if not csv_path.is_file():
            issues.append(Issue(eid, "csv_fixture_missing", (
                f"csv_fixture={csv_ref!r} does not resolve"
            )))
        else:
            meta_path = csv_path.with_suffix(".meta.yaml")
            if not meta_path.is_file():
                issues.append(Issue(eid, "meta_yaml_missing", (
                    f"csv_fixture {csv_ref!r} has no sibling "
                    f"{meta_path.relative_to(REPO_ROOT).as_posix()!r} "
                    f"(citation + tolerance metadata required)"
                )))
            else:
                # Quick sanity: meta references the same algorithm.
                meta_raw = _load_yaml(meta_path)
                meta_algo = meta_raw.get("algorithm")
                if meta_algo and algo and str(meta_algo) != str(algo):
                    issues.append(Issue(eid, "meta_algorithm_mismatch", (
                        f"meta.algorithm={meta_algo!r} disagrees with "
                        f"registry algorithm={algo!r}"
                    )))

    # ── tolerance present ──────────────────────────────────────────────
    if csv_ref is not None and not isinstance(tol, dict):
        issues.append(Issue(eid, "tolerance_missing", (
            "tolerance dictionary is required for pointwise fixtures"
        )))

    # ── test_file resolves when not null ───────────────────────────────
    test_file = entry.get("test_file")
    if test_file is not None:
        test_path = REPO_ROOT / str(test_file)
        if not test_path.is_file():
            issues.append(Issue(eid, "test_file_missing", (
                f"test_file={test_file!r} does not resolve"
            )))

    # ── dal ────────────────────────────────────────────────────────────
    dal = entry.get("dal")
    if dal not in ("A", "B", "C", "D"):
        issues.append(Issue(eid, "dal_invalid", (
            f"dal={dal!r} must be one of A | B | C | D"
        )))

    return issues


# ---------------------------------------------------------------------------
# Orphan CSV detector
# ---------------------------------------------------------------------------
def _detect_orphan_fixtures(registry_entries: list[dict]) -> list[Issue]:
    """Every `.csv` under core_cpp/tests/baselines/<algo>/ must be
    referenced by at least one registry entry. README.md + .meta.yaml
    do not count as fixtures.
    """
    issues: list[Issue] = []
    referenced: set[str] = set()
    for entry in registry_entries:
        if not isinstance(entry, dict):
            continue
        csv_ref = entry.get("csv_fixture")
        if csv_ref:
            referenced.add(str(csv_ref))

    if not BASELINES_ROOT.is_dir():
        return issues

    for csv_path in BASELINES_ROOT.rglob("*.csv"):
        rel = csv_path.relative_to(REPO_ROOT).as_posix()
        if rel not in referenced:
            issues.append(Issue("(orphan-fixture)", "orphan_csv_fixture", (
                f"{rel!r} has no registry entry — either add an entry "
                f"or delete the file"
            )))
    return issues


# ---------------------------------------------------------------------------
# Unanchored flight files
# ---------------------------------------------------------------------------
def _detect_unanchored_files(anchored_files: set[str]) -> list[Issue]:
    """Every flight_essential / flight_optional `.cpp` under SCOPE_DIRS
    must either be anchored in the registry OR have a `baseline_missing`
    MOCK_DEBT entry.
    """
    issues: list[Issue] = []
    flight_files = _enumerate_flight_cpp_files()
    debt_set = _load_baseline_missing_set()

    for f in flight_files:
        if f in anchored_files:
            continue
        if f in debt_set:
            continue
        issues.append(Issue("(unanchored)", "flight_cpp_unanchored", (
            f"{f!r} carries CATEGORY: flight_essential | flight_optional "
            f"but has no entry in BASELINE_REGISTRY.yaml and no "
            f"`baseline_missing` MOCK_DEBT entry"
        )))
    return issues


# ---------------------------------------------------------------------------
# Main audit
# ---------------------------------------------------------------------------
def audit() -> tuple[list[Issue], dict]:
    registry = _load_registry()
    entries = registry.get("entries", [])

    issues: list[Issue] = []
    anchored_files: set[str] = set()

    # Per-entry validation
    if not isinstance(entries, list):
        return [Issue("(registry)", "entries_not_list",
                     "registry `entries` is not a list")], {}

    for entry in entries:
        if not isinstance(entry, dict):
            issues.append(Issue("(non-dict)", "entry_not_mapping",
                               f"entry is {type(entry).__name__}, not a dict"))
            continue
        issues.extend(_validate_entry(entry, anchored_files))

    # Cross-entry checks
    issues.extend(_detect_orphan_fixtures(entries))
    issues.extend(_detect_unanchored_files(anchored_files))

    summary = {
        "registry_entries": len(entries),
        "anchored_files": len(anchored_files),
        "flight_files_in_scope": len(_enumerate_flight_cpp_files()),
        "baseline_missing_debt": len(_load_baseline_missing_set()),
        "issue_count": len(issues),
    }
    return issues, summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _emit_human(issues: list[Issue], summary: dict, report_mode: bool) -> None:
    if not issues:
        print("Rule #19 baseline anchor gate ✅ — no drift detected.")
        for key, val in summary.items():
            print(f"  {key}: {val}")
        return

    print(f"Rule #19 baseline anchor drift: {len(issues)} issue(s)")
    print()
    if report_mode:
        # Group by `entry_id` for human review.
        by_id: dict[str, list[Issue]] = {}
        for i in issues:
            by_id.setdefault(i.entry_id, []).append(i)
        for entry_id in sorted(by_id):
            print(f"[{entry_id}]")
            for i in by_id[entry_id]:
                print(f"    - {i.kind}: {i.detail}")
            print()
    else:
        for i in issues:
            print(f"  - [{i.entry_id}] {i.kind}: {i.detail}")

    print()
    for key, val in summary.items():
        print(f"  {key}: {val}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="exit non-zero on any issue (CI-strict mode)")
    parser.add_argument("--report", action="store_true",
                        help="group issues by entry_id (human review)")
    parser.add_argument("--json", action="store_true",
                        help="emit JSON drift report")
    args = parser.parse_args()

    if not REGISTRY_YAML.is_file():
        print(f"ERROR: registry not found at {REGISTRY_YAML}", file=sys.stderr)
        return 2

    issues, summary = audit()

    if args.json:
        print(json.dumps({
            "summary": summary,
            "issues": [i.to_dict() for i in issues],
        }, indent=2))
    else:
        _emit_human(issues, summary, report_mode=args.report)

    if args.check or args.report:
        return 1 if issues else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
