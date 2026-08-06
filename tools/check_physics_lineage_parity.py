#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_physics_lineage_parity.py — J-CLONESOURCE-SEMANTIC-SPLIT
(2026-06-22) cross-language parity gate.

Enforces that the ``kind`` enum of the PhysicsLineage SSOT
``shared/schemas/physics_lineage.json`` matches BOTH
  * ``web/src/types/vehicle.ts::PHYSICS_LINEAGE_KINDS`` (TS frontend)
  * ``py_glue/m13_py/server/vehicles.py::PhysicsLineageKind`` (Pydantic backend)
byte-for-byte after sorting. Refuses to merge any commit where a kind
was added/renamed/removed on one side but not the other.

This is the structural prevention for the §54-class silent-data-leak
the plan closes. Without the gate a future contributor could ship a
fourth lineage kind (e.g. ``imported-yaml``) on the TS side, the
backend would 422 every save, and the operator would experience a
silent persistence failure (same failure-mode that bit the J-VEH-
LOAD-WHITELIST schema parity work in 2026-06-08).

Exit codes
----------
  0  All three lists match.
  1  Drift detected — prints per-source diff and how to refresh.
  2  Invocation error (missing file, parser failure).

Usage
-----
    python3 tools/check_physics_lineage_parity.py            # CI mode
    python3 tools/check_physics_lineage_parity.py --report   # advisory only

@req Rule #14 (Cross-Language Schema Parity)
@req Rule #59 (Test-the-Tester) — see tools/tests/test_check_physics_lineage_parity.py
@req J-CLONESOURCE-SEMANTIC-SPLIT
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "shared" / "schemas" / "physics_lineage.json"
TS_PATH = ROOT / "web" / "src" / "types" / "vehicle.ts"
PY_PATH = ROOT / "py_glue" / "m13_py" / "server" / "vehicles.py"


@dataclass(frozen=True)
class ParityDiff:
    source: str  # 'ts' | 'py'
    found: Tuple[str, ...]
    expected: Tuple[str, ...]


# ---------------------------------------------------------------------
# Source-of-truth: the JSONSchema enum
# ---------------------------------------------------------------------


def _read_schema_kinds(schema_path: Path) -> Tuple[str, ...]:
    if not schema_path.exists():
        print(f"FATAL: schema missing: {schema_path}", file=sys.stderr)
        sys.exit(2)
    try:
        doc = json.loads(schema_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"FATAL: schema parse: {e}", file=sys.stderr)
        sys.exit(2)
    try:
        enum = doc["properties"]["kind"]["enum"]
    except (KeyError, TypeError):
        print(
            f"FATAL: schema has no properties.kind.enum: {schema_path}",
            file=sys.stderr,
        )
        sys.exit(2)
    if not isinstance(enum, list) or not all(isinstance(k, str) for k in enum):
        print(
            f"FATAL: properties.kind.enum is not a list[str]: {schema_path}",
            file=sys.stderr,
        )
        sys.exit(2)
    return tuple(sorted(enum))


# ---------------------------------------------------------------------
# TS extractor — PHYSICS_LINEAGE_KINDS constant
# ---------------------------------------------------------------------

_TS_KINDS_RE = re.compile(
    r"PHYSICS_LINEAGE_KINDS\s*:\s*readonly\s+PhysicsLineageKind\[\]\s*="
    r"\s*Object\.freeze\(\s*\[([^\]]*)\]\s*\)",
    re.DOTALL,
)
_TS_STRING_LITERAL_RE = re.compile(r"['\"]([a-zA-Z][a-zA-Z0-9_-]*)['\"]")


def _read_ts_kinds(ts_path: Path) -> Tuple[str, ...]:
    if not ts_path.exists():
        print(f"FATAL: TS file missing: {ts_path}", file=sys.stderr)
        sys.exit(2)
    text = ts_path.read_text(encoding="utf-8")
    match = _TS_KINDS_RE.search(text)
    if not match:
        print(
            f"FATAL: PHYSICS_LINEAGE_KINDS constant not found in {ts_path}",
            file=sys.stderr,
        )
        sys.exit(2)
    inner = match.group(1)
    kinds = _TS_STRING_LITERAL_RE.findall(inner)
    return tuple(sorted(kinds))


# ---------------------------------------------------------------------
# Python extractor — PhysicsLineageKind Literal
# ---------------------------------------------------------------------

_PY_LITERAL_RE = re.compile(
    r"PhysicsLineageKind\s*=\s*Literal\[([^\]]*)\]",
    re.DOTALL,
)
_PY_STRING_LITERAL_RE = re.compile(r"['\"]([a-zA-Z][a-zA-Z0-9_-]*)['\"]")


def _read_py_kinds(py_path: Path) -> Tuple[str, ...]:
    if not py_path.exists():
        print(f"FATAL: Python file missing: {py_path}", file=sys.stderr)
        sys.exit(2)
    text = py_path.read_text(encoding="utf-8")
    match = _PY_LITERAL_RE.search(text)
    if not match:
        print(
            f"FATAL: PhysicsLineageKind = Literal[...] not found in {py_path}",
            file=sys.stderr,
        )
        sys.exit(2)
    inner = match.group(1)
    kinds = _PY_STRING_LITERAL_RE.findall(inner)
    return tuple(sorted(kinds))


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------


def compute_diffs(
    schema_path: Path = SCHEMA_PATH,
    ts_path: Path = TS_PATH,
    py_path: Path = PY_PATH,
) -> List[ParityDiff]:
    expected = _read_schema_kinds(schema_path)
    diffs: List[ParityDiff] = []
    ts_kinds = _read_ts_kinds(ts_path)
    if ts_kinds != expected:
        diffs.append(ParityDiff(source="ts", found=ts_kinds, expected=expected))
    py_kinds = _read_py_kinds(py_path)
    if py_kinds != expected:
        diffs.append(ParityDiff(source="py", found=py_kinds, expected=expected))
    return diffs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print drift but exit 0 (advisory mode).",
    )
    args = parser.parse_args()

    diffs = compute_diffs()
    if not diffs:
        print("OK: physics_lineage kinds match across schema, TS, and Python.")
        return 0

    print(
        "DRIFT: physics_lineage kinds diverge across the schema, TS, and Python:",
        file=sys.stderr,
    )
    for d in diffs:
        print(
            f"  {d.source}: found={list(d.found)} expected={list(d.expected)}",
            file=sys.stderr,
        )
    print(
        "Fix: align the kinds in:",
        file=sys.stderr,
    )
    print(f"  {SCHEMA_PATH.relative_to(ROOT)} (SSOT)", file=sys.stderr)
    print(f"  {TS_PATH.relative_to(ROOT)} (PHYSICS_LINEAGE_KINDS)", file=sys.stderr)
    print(f"  {PY_PATH.relative_to(ROOT)} (PhysicsLineageKind Literal)", file=sys.stderr)
    return 0 if args.report else 1


if __name__ == "__main__":
    sys.exit(main())
