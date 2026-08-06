#!/usr/bin/env python3
"""J-R7.21.20 — Rule #29 essential 9 × 10 archetypes coverage gate.

Reads `docs/system/LAUNCHER_TEST_MATRIX.yaml` and verifies the claims it
makes against the actual test files. Three invariants:

  1. **Schema completeness** — 10 archetypes × 9 categories = 90 cells
     present, each with a valid status (passed / partial / missing / n_a).

  2. **Test existence** — every `TEST(suite, name)` claimed by a passed
     cell is present in the corresponding `test_file`. Stale claims
     (test deleted, matrix not updated) fail the gate at PR time.

  3. **Test-file presence** — every archetype's `test_file` must exist
     and contain at least one `TEST()` declaration. (Per-test orphan
     detection is intentionally NOT enforced — the matrix lists
     representative tests per cell, not an exhaustive enumeration of
     every TEST() in the file. Each cell asserts coverage exists; the
     finer-grained "is every TEST classified" question would require
     tagging conventions in the test files themselves and is deferred.)

Usage:

    python3 tools/check_launcher_test_coverage.py            # check mode
    python3 tools/check_launcher_test_coverage.py --report   # non-blocking

Exit codes:
    0 — clean
    1 — violation(s) — fail PR
    2 — config error (matrix YAML missing / malformed)

@req SR-DSN-RULE29-LAUNCHER-001  SR-LAUNCH-METRICS-001 (partial)
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import yaml

ROOT = Path(__file__).resolve().parent.parent
MATRIX_PATH = ROOT / "docs" / "system" / "LAUNCHER_TEST_MATRIX.yaml"

# Frozen list — mirror of `LAUNCHER_TEST_MATRIX.yaml::archetypes` keys.
# Drift is caught by `_validate_archetypes` below.
EXPECTED_ARCHETYPES: tuple[str, ...] = (
    "free_body",
    "rail",
    "tube",
    "soft_tube",
    "canister_vls",
    "silo",
    "tel",
    "tower",
    "aircraft_pylon",
    "aircraft_rail",
)

# Frozen list — Rule #29 essential 9 categories.
CATEGORIES: tuple[str, ...] = (
    "smoke",
    "numerical",
    "property",
    "adversarial",
    "wire_level",
    "fault_injection",
    "acceptance",
    "reproducibility",
    "performance",
)

VALID_STATUSES: frozenset[str] = frozenset({"passed", "partial", "missing", "n_a"})


@dataclass(frozen=True)
class Violation:
    archetype: str
    category: str
    kind: str
    message: str

    def __str__(self) -> str:
        return f"  [{self.kind}] {self.archetype}::{self.category} — {self.message}"


# ---------------------------------------------------------------------------
# Schema completeness
# ---------------------------------------------------------------------------

def _validate_archetypes(matrix: dict) -> list[Violation]:
    out: list[Violation] = []
    declared = list(matrix.get("archetypes", {}).keys())
    if tuple(declared) != EXPECTED_ARCHETYPES:
        out.append(
            Violation(
                archetype="<root>",
                category="<schema>",
                kind="archetype_drift",
                message=(
                    f"matrix archetype list {declared!r} does not match the frozen "
                    f"10-archetype canonical set {list(EXPECTED_ARCHETYPES)!r}; "
                    "update CATEGORIES/EXPECTED_ARCHETYPES atomically with the matrix"
                ),
            )
        )
    return out


def _validate_cells(matrix: dict) -> list[Violation]:
    out: list[Violation] = []
    archetypes = matrix.get("archetypes", {})
    for archetype, body in archetypes.items():
        if not isinstance(body, dict):
            out.append(
                Violation(
                    archetype=archetype,
                    category="<root>",
                    kind="malformed",
                    message=f"expected mapping, got {type(body).__name__}",
                )
            )
            continue
        cells = body.get("cells", {})
        for category in CATEGORIES:
            cell = cells.get(category)
            if cell is None:
                out.append(
                    Violation(
                        archetype=archetype,
                        category=category,
                        kind="missing_cell",
                        message="cell absent from matrix — Rule #29 essential 9 requires all 9 categories declared",
                    )
                )
                continue
            if not isinstance(cell, dict):
                out.append(
                    Violation(
                        archetype=archetype,
                        category=category,
                        kind="malformed_cell",
                        message=f"cell must be a mapping with at least `status`, got {type(cell).__name__}",
                    )
                )
                continue
            status = cell.get("status")
            if status not in VALID_STATUSES:
                out.append(
                    Violation(
                        archetype=archetype,
                        category=category,
                        kind="invalid_status",
                        message=f"status={status!r} is not in {sorted(VALID_STATUSES)}",
                    )
                )
                continue
            if status == "n_a" and not cell.get("reason"):
                out.append(
                    Violation(
                        archetype=archetype,
                        category=category,
                        kind="missing_reason",
                        message="status=n_a requires a `reason` field explaining why the category is inapplicable",
                    )
                )
            if status == "missing" and not cell.get("planned_session"):
                out.append(
                    Violation(
                        archetype=archetype,
                        category=category,
                        kind="missing_planned_session",
                        message="status=missing requires a `planned_session` field naming the J-R7.21.x session that will close it",
                    )
                )
            if status in {"passed", "partial"}:
                tests = cell.get("tests")
                if not isinstance(tests, list) or not tests:
                    out.append(
                        Violation(
                            archetype=archetype,
                            category=category,
                            kind="missing_tests",
                            message=f"status={status!r} requires a non-empty `tests` list of TEST(suite, name) pairs",
                        )
                    )
        # Detect unknown extra categories (typo-detection).
        unknown = set(cells.keys()) - set(CATEGORIES)
        for extra in sorted(unknown):
            out.append(
                Violation(
                    archetype=archetype,
                    category=extra,
                    kind="unknown_category",
                    message=f"category {extra!r} is not in the Rule #29 essential 9",
                )
            )
    return out


# ---------------------------------------------------------------------------
# Test existence
# ---------------------------------------------------------------------------

_TEST_DECL_RE = re.compile(r"^\s*TEST(?:_F)?\s*\(\s*([A-Za-z_][\w]*)\s*,\s*([A-Za-z_][\w]*)\s*\)")


def _read_test_pairs(path: Path) -> set[tuple[str, str]]:
    """Return the set of (suite, name) pairs declared in a GoogleTest file."""
    if not path.exists():
        return set()
    pairs: set[tuple[str, str]] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _TEST_DECL_RE.match(line)
        if m:
            pairs.add((m.group(1), m.group(2)))
    return pairs


_CLAIM_RE = re.compile(r"^TEST\s*\(\s*([A-Za-z_][\w]*)\s*,\s*([A-Za-z_][\w]*)\s*\)\s*$")


def _parse_claim(claim: str) -> tuple[str, str] | None:
    m = _CLAIM_RE.match(claim.strip())
    if not m:
        return None
    return m.group(1), m.group(2)


def _validate_test_existence(matrix: dict) -> list[Violation]:
    out: list[Violation] = []
    archetypes = matrix.get("archetypes", {})
    for archetype, body in archetypes.items():
        test_file_rel = body.get("test_file")
        if not test_file_rel:
            continue
        test_file = ROOT / test_file_rel
        existing_pairs = _read_test_pairs(test_file)
        for category, cell in (body.get("cells", {}) or {}).items():
            if not isinstance(cell, dict):
                continue
            if cell.get("status") not in {"passed", "partial"}:
                continue
            for claim in cell.get("tests", []) or []:
                parsed = _parse_claim(claim)
                if parsed is None:
                    out.append(
                        Violation(
                            archetype=archetype,
                            category=category,
                            kind="malformed_claim",
                            message=f"claim {claim!r} is not in TEST(suite, name) form",
                        )
                    )
                    continue
                if parsed not in existing_pairs:
                    out.append(
                        Violation(
                            archetype=archetype,
                            category=category,
                            kind="stale_claim",
                            message=f"matrix claims TEST({parsed[0]}, {parsed[1]}) in {test_file_rel} but it does not exist",
                        )
                    )
    return out


def _validate_test_file_presence(matrix: dict) -> list[Violation]:
    """Each archetype's test_file must exist + contain ≥ 1 TEST() declaration.

    Lighter than full orphan detection — answers the question "is the
    coverage matrix wired to a real test suite?" without requiring every
    individual test to be classified.
    """
    out: list[Violation] = []
    archetypes = matrix.get("archetypes", {})
    for archetype, body in archetypes.items():
        test_file_rel = body.get("test_file")
        if not test_file_rel:
            out.append(
                Violation(
                    archetype=archetype,
                    category="<test_file>",
                    kind="missing_test_file",
                    message="archetype has no `test_file` field; the matrix cannot reference any tests",
                )
            )
            continue
        test_file = ROOT / test_file_rel
        if not test_file.exists():
            out.append(
                Violation(
                    archetype=archetype,
                    category="<test_file>",
                    kind="test_file_not_found",
                    message=f"declared test_file {test_file_rel} does not exist on disk",
                )
            )
            continue
        existing_pairs = _read_test_pairs(test_file)
        if not existing_pairs:
            out.append(
                Violation(
                    archetype=archetype,
                    category="<test_file>",
                    kind="empty_test_file",
                    message=f"{test_file_rel} contains no TEST() declarations — coverage is hollow",
                )
            )
    return out


# ---------------------------------------------------------------------------
# Roll-up + main
# ---------------------------------------------------------------------------

def _roll_up(matrix: dict) -> dict[str, int]:
    counts: dict[str, int] = {s: 0 for s in VALID_STATUSES}
    counts["total"] = 0
    for body in matrix.get("archetypes", {}).values():
        for cell in (body.get("cells", {}) or {}).values():
            if isinstance(cell, dict):
                status = cell.get("status")
                if status in counts:
                    counts[status] += 1
                counts["total"] += 1
    return counts


def main(argv: Iterable[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--matrix",
        default=str(MATRIX_PATH),
        help=f"path to LAUNCHER_TEST_MATRIX.yaml (default: {MATRIX_PATH})",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="non-blocking mode — prints violations but exits 0",
    )
    args = parser.parse_args(list(argv))

    matrix_path = Path(args.matrix)
    try:
        matrix = yaml.safe_load(matrix_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"[check_launcher_test_coverage] ❌ matrix file not found: {matrix_path}", file=sys.stderr)
        return 2
    except yaml.YAMLError as e:
        print(f"[check_launcher_test_coverage] ❌ malformed YAML: {e}", file=sys.stderr)
        return 2

    if not isinstance(matrix, dict):
        print(f"[check_launcher_test_coverage] ❌ matrix root must be a mapping", file=sys.stderr)
        return 2

    violations: list[Violation] = []
    violations.extend(_validate_archetypes(matrix))
    violations.extend(_validate_cells(matrix))
    violations.extend(_validate_test_existence(matrix))
    violations.extend(_validate_test_file_presence(matrix))

    counts = _roll_up(matrix)
    summary = (
        f"{counts.get('total', 0)} cells "
        f"({counts.get('passed', 0)} passed, "
        f"{counts.get('partial', 0)} partial, "
        f"{counts.get('missing', 0)} missing, "
        f"{counts.get('n_a', 0)} n_a)"
    )

    if violations:
        print(
            f"[check_launcher_test_coverage] ❌ {len(violations)} violation(s) — {summary}:",
            file=sys.stderr,
        )
        for v in violations:
            print(str(v), file=sys.stderr)
        return 0 if args.report else 1

    print(f"[check_launcher_test_coverage] ✅ {summary} — Rule #29 launcher gate clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
