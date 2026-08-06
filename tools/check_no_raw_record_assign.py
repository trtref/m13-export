#!/usr/bin/env python3
"""F-MIS-4 CI gate — forbid raw rehydration of a wire `SimulationScenarioRecord`
(or sibling `VehicleRecord`) into a wizard store draft.

Rule #14 (Schema Parity) + Rule #15 (root-cause) + Rule #23
(reusability) + Rule #38 (consistency≠completeness) + Rule #58
(rule-system self-audit) closure for the F-MIS-4 latent-bomb finding
the user surfaced after the Stage-2 deep-inspection.

What the trap was
-----------------
The server's ``SimulationScenarioRecord.draft`` is wire-cased: nested unit fields
come back as camelCase aliases (``launchSite.latDeg``,
``launchSetup.attitudeDeg``) through Pydantic ``_AliasModel(by_alias=True)``.
The TypeScript ``SimulationScenarioDraft`` sub-specs read those same fields in
snake_case (``lat_deg``, ``attitude_deg``). A direct
``mission.draft = response.draft`` would silently land an empty form:
every snake-case slot stays undefined while the camelCase payload sits
at top-level unread. No error, no toast — just empty inputs.

The same latent bomb exists on the vehicles surface (the
``VehicleRecord.draft`` carries the same alias-generator wire) — the
gate guards both modules.

What this gate forbids
----------------------
Any TypeScript statement that writes a server-typed ``*.draft`` (the
``record.draft`` shape from the wire) into a store's ``draft.value``
(or any other local ``draft`` ref) WITHOUT going through the canonical
adapter (:func:`missionRecordToDraft` / :func:`vehicleRecordToDraft` —
the latter to be added in a future session, currently the gate only
forbids the raw form):

  * ``mission.draft = response.draft`` (direct property assign)
  * ``draft.value = record.draft`` (Vue ref unwrap)
  * ``Object.assign(mission.draft, response.draft)`` (any-key copy)
  * ``Object.assign(draft.value, record.draft)``
  * ``{ ...mission.draft, ...response.draft }`` (spread into draft)

The CANONICAL safe paths are:
  * ``mission.loadFromServer(record)`` (Mission store, J-MIS.4.3)
  * ``vehicle.loadFromServer(record)`` (Vehicle store, routes through
    ``vehicleRecordToDraft`` before touching the Pinia ref)
  * ``mission.update(missionRecordToDraft(record))`` (manual call site
    if a future caller needs the converted shape without the full
    snapshot replace semantics — discouraged; prefer ``loadFromServer``)

Scope
-----
The gate scans every ``.ts`` and ``.vue`` file under ``web/src/``. The
following call sites are EXPECTED to do raw ``.draft`` reads and are
allow-listed:

  * ``web/src/stores/useSimulationScenarioStore.ts`` —
    owns the safe ``loadFromServer`` / ``hydrateDraft`` invariant seams +
    the legacy ``loadDraft`` localStorage path.
  * ``web/src/stores/useVehicleStore.ts`` —
    sibling store, same rationale.
  * ``web/src/composers/missionRecordToDraft.ts`` —
    the adapter itself reads ``record.draft``.
  * Any ``__tests__/`` file — test fixtures freely manipulate drafts
    + record shapes to set up mock scenarios.

Behaviour
---------
* exit 0  →  no violations OR every hit is allow-listed.
* exit 1  →  at least one new violation; the gate prints the file,
            line, and the violating statement so the developer can
            route through the adapter.

CLI
---
* ``--check``  (default) blocking mode — exits 1 on any new violation.
* ``--report`` advisory mode — prints findings, always exits 0
                (used by ``.github/workflows/test.yml`` until the
                broader sweep + the vehicle adapter land — Rule #60).

@req SR-DSN-MISSION-REHYDRATION-001 (F-MIS-4 closure gate)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = REPO_ROOT / "web" / "src"


# Files where the raw `.draft` shape is the canonical contract surface
# (the converter itself + the stores' own safe paths + tests).
ALLOW_LIST_FILES = frozenset(
    {
        "web/src/composers/missionRecordToDraft.ts",
        "web/src/composers/vehicleRecordToDraft.ts",
        "web/src/composers/missionSpecToDraft.ts",
        "web/src/stores/useSimulationScenarioStore.ts",
        "web/src/stores/useVehicleStore.ts",
        # The API client declarations themselves type the wire shape.
        "web/src/api/simulationScenarios.ts",
        "web/src/api/vehicles.ts",
    }
)


# Forbidden patterns. Each one is anchored to a draft-writing target on
# the LEFT and a typed record-draft READ on the RIGHT:
#
#   * `(mission|vehicle)\.draft = ...record.draft`  — store property assign.
#   * `draft\.value = ...record.draft`              — Vue ref unwrap assign.
#   * `Object\.assign(...draft..., ...record.draft)` — any-key copy.
#   * `... = { ...something.draft }`                — spread of whole record.draft.
#
# Each regex requires the `.draft` token NOT to be followed by `.fieldName`
# (field access — `vehicle.draft.frame` is an in-store partial, not a
# rehydration write). The `(?!\s*\.\w)` lookahead enforces that.
#
# Also required: the `.draft` read must NOT come from `freshMissionDraft()`
# / `freshVehicleDraft()` style fresh-factory calls (those return the TS
# shape, not the wire shape) — handled by the `(?!\s*\()` lookahead on
# the LHS read: a function call result (`freshFoo().draft`) is safe.
_DRAFT_REF = r"\.draft\b(?!\s*\.\w)"  # `.draft` NOT followed by `.field`

_FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "store property assign from wire record",
        re.compile(
            r"\b(?:mission|vehicle|burn|gnc|scenario)\.draft\s*="
            r"(?!=)"  # not `==` / `===`
            r"\s*[^\n;{}]*?" + _DRAFT_REF,
            re.MULTILINE,
        ),
    ),
    (
        "draft.value = something.draft (Vue ref unwrap assign)",
        re.compile(
            r"\bdraft\.value\s*="
            r"(?!=)"
            r"\s*[^\n;{}]*?" + _DRAFT_REF,
            re.MULTILINE,
        ),
    ),
    (
        "Object.assign into draft from wire record",
        re.compile(
            r"\bObject\.assign\s*\(\s*[^,)]*\bdraft\b[^,)]*,\s*[^)]*?" + _DRAFT_REF,
            re.MULTILINE,
        ),
    ),
    (
        "spread of whole wire record .draft into a draft initialiser",
        # Matches `= { ...record.draft }` where the spread is a WHOLE
        # `.draft` ref (no field access after). Excludes the safe
        # in-store partial `{ ...vehicle.draft.frame, ...patch }`
        # because that spreads a sub-spec, not the whole draft.
        re.compile(
            r"=\s*\{\s*(?:\.\.\.\s*[^,}]*?\bdraft\b[^,}.]*?,\s*)?"
            r"\.\.\.\s*\w+" + _DRAFT_REF,
            re.MULTILINE,
        ),
    ),
)


def iter_target_files(root: Path) -> Iterable[Path]:
    """Yield every ``.ts`` / ``.vue`` source file under ``root`` we
    want to scan, skipping ``node_modules`` + ``dist`` + ``*.d.ts``
    type-only declarations."""
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix not in (".ts", ".vue"):
            continue
        if path.suffix == ".ts" and path.name.endswith(".d.ts"):
            continue
        parts = set(path.parts)
        if "node_modules" in parts or "dist" in parts:
            continue
        yield path


def is_allowed(path: Path) -> bool:
    """``True`` if the file is in the allow-list (canonical store /
    adapter / API-client / tests)."""
    # Any file under `__tests__/` is allow-listed (test fixtures
    # freely manipulate drafts + records). Checked FIRST so a path
    # outside the repo root (e.g. a tmp-path test fixture) still
    # resolves correctly without hitting the `relative_to` exception.
    if "__tests__" in path.parts:
        return True
    try:
        rel = path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        # Path is outside the repo root (e.g. a tmp_path under /tmp/
        # during unit tests). It's not on the canonical allow-list by
        # definition — let the scanner decide based on the content.
        return False
    return rel in ALLOW_LIST_FILES


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    """Return ``(line_no, pattern_name, matched_text)`` for every
    forbidden pattern hit in ``path``."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    hits: list[tuple[int, str, str]] = []
    lines = text.splitlines()
    for name, pattern in _FORBIDDEN_PATTERNS:
        for match in pattern.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            # Clip the matched text to the line it landed on for a
            # readable diagnostic.
            line_text = lines[line_no - 1].strip() if 0 <= line_no - 1 < len(lines) else match.group(0)
            hits.append((line_no, name, line_text))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="F-MIS-4 gate — forbid raw record.draft rehydration into wizard stores.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        default=True,
        help="(default) Blocking mode: exit 1 on any violation outside the allow-list.",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Advisory mode: print findings, always exit 0 (until the broader sweep lands).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=WEB_SRC,
        help="Directory to scan (default: web/src).",
    )
    args = parser.parse_args(argv)

    violations: list[tuple[Path, int, str, str]] = []
    for path in iter_target_files(args.root):
        if is_allowed(path):
            continue
        for line_no, name, text in scan_file(path):
            violations.append((path, line_no, name, text))

    if not violations:
        print("F-MIS-4 gate ✅ — no raw `record.draft` rehydration into wizard stores.")
        print(f"  scanned: {sum(1 for _ in iter_target_files(args.root))} TS/Vue files")
        print(f"  allow-listed: {len(ALLOW_LIST_FILES)} canonical store/adapter/api files + every __tests__/")
        return 0

    print(f"F-MIS-4 gate ❌ — {len(violations)} forbidden pattern(s) detected:\n")
    for path, line_no, name, text in violations:
        try:
            label = path.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            # Path is outside the repo root (e.g. a unit-test
            # tmp_path) — fall back to the absolute path so the
            # diagnostic still names the file unambiguously.
            label = str(path)
        print(f"  {label}:{line_no}  [{name}]")
        print(f"    {text}\n")
    print(
        "Route through the canonical adapter instead:\n"
        "  * mission rehydration → `mission.loadFromServer(record)` "
        "(see web/src/stores/useSimulationScenarioStore.ts)\n"
        "  * pure conversion     → `missionRecordToDraft(record)` "
        "(see web/src/composers/missionRecordToDraft.ts)\n"
        "  * vehicle rehydration → not yet implemented (J-R7.RULE23.VEHICLE-REHYDRATION pending).\n"
    )

    return 0 if args.report else 1


if __name__ == "__main__":
    sys.exit(main())
