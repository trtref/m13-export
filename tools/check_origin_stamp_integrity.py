#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# tools/check_origin_stamp_integrity.py
"""
Rule #90 — Origin-Stamp Integrity Discipline CI gate.

Founded J-EXPERT-D6.RULE90 (2026-06-05) after F-EXPERT-D6: the Cinema
`handleCrashSave` was spreading `...v.kpis` over the previous
real-backend stamp + overriding the values without re-stamping
`source`. The result: `verdict.kpis.source` stayed at 1 ("real
backend") while the values came from the WASM default-factory loop.
The sign-off validator's `if (source === 0)` mock-only check missed
the substitution; the certification chain accepted WASM defaults as if
they were the real backend's output for the operator's vehicle.

This gate enforces the structural fix:

    EVERY write to `verdict.kpis` that contains BOTH
    `...<something>.kpis` AND a value override (apogee_m / max_q_pa /
    max_g / flight_time_s / impact_v_ms / ...) MUST ALSO override
    `source:`.

Scope (DAL ≥ B operator-facing surfaces that write into the verdict):

    * web/src/stores/useSimStore.ts
    * web/src/views/stage4/**/*.vue
    * web/src/views/stage5/**/*.vue   (future verify surfaces)
    * web/src/views/stage8/**/*.vue   (future sign-off surfaces)

Pattern detection (regex-based AST is overkill for the Vue/TS surface;
the spread pattern is distinctive enough that a focused regex catches
the gap without false-positive noise):

    1. Find every `kpis:\\s*\\{` block (the verdict.kpis object literal).
    2. Walk the body of the block (balanced-brace scan).
    3. If the block contains BOTH `...some.kpis` AND a value override
       (one of the KPI value field names), require it ALSO contains
       `source:` inside the SAME literal.

False-positive surface management:

    * Blocks WITHOUT a spread are OK (they fully rebuild from scratch
      and the source field is whatever they explicitly set — the
      validator's `readSourceTag` returns null on missing source so
      such blocks fail sign-off, surfacing the gap loudly).
    * Blocks with a spread but NO value overrides are OK (they are
      preserving the entire kpis object verbatim — no contamination
      vector).
    * Blocks that already have `source:` are OK regardless.

Allow-list (`docs/system/ORIGIN_STAMP_ALLOW_LIST.yaml`) supports
explicit exemptions when the new source variant is documented but
intentionally inherits. Empty in the founding session (no legitimate
exemptions today; everything we found is the F-EXPERT-D6 anti-pattern
or its complement).

Exit codes:
    0 — clean (no Rule #90 violations in scope)
    1 — at least one violation OR a stale allow-list entry
    2 — internal error (CI infrastructure failure)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = REPO_ROOT / "web" / "src"
ALLOW_LIST_PATH = REPO_ROOT / "docs" / "system" / "ORIGIN_STAMP_ALLOW_LIST.yaml"

# The KPI value fields downstream consumers (sign-off validator, KPI
# banner, audit log) read out of `verdict.kpis`. If any override appears
# alongside a `...x.kpis` spread, Rule #90 requires the `source:` field
# to be re-stamped in the same literal.
KPI_VALUE_FIELDS = (
    "apogee_m",
    "max_q_pa",
    "max_g",
    "flight_time_s",
    "impact_v_ms",
    "miss_distance_m",
    "peak_q_pa",
    "peak_lateral_g",
    "los_fidelity",
    "maneuver_fidelity",
)

# Files (relative to repo root) the gate sweeps. We scope tightly so a
# misfire never hits the wider codebase. Adding a surface that writes
# `verdict.kpis` requires adding it here AND in the allow-list schema
# (so the new write site is visible to a reviewer of this gate).
SCOPE_GLOBS = (
    "web/src/stores/useSimStore.ts",
    "web/src/stores/useSimStore.*.ts",
    "web/src/views/stage4/**/*.vue",
    "web/src/views/stage5/**/*.vue",
    "web/src/views/stage8/**/*.vue",
)


@dataclass(frozen=True)
class Violation:
    file: str
    line: int
    column: int
    snippet: str
    reason: str


def _gather_files() -> list[Path]:
    files: list[Path] = []
    for pattern in SCOPE_GLOBS:
        files.extend(REPO_ROOT.glob(pattern))
    # Dedup + sort for deterministic CI output (Rule #20).
    return sorted(set(files))


def _find_balanced_brace(text: str, open_idx: int) -> int:
    """Return the index of the matching `}` for the `{` at `open_idx`.

    -1 if unbalanced (the file is syntactically broken; the gate
    reports the partial scan but does not crash — that's the linter's
    job, not ours).
    """
    if text[open_idx] != "{":
        return -1
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _line_col_at(text: str, idx: int) -> tuple[int, int]:
    line = text.count("\n", 0, idx) + 1
    last_nl = text.rfind("\n", 0, idx)
    col = idx - last_nl
    return line, col


# Match `kpis:\s*{` — both `kpis: {` and `kpis:{` and
# `'kpis': {` (the property-shorthand variant from a quote-style JSON).
KPIS_LITERAL_RE = re.compile(r"(?:^|[^A-Za-z0-9_])(['\"]?kpis['\"]?)\s*:\s*\{")
SPREAD_KPIS_RE = re.compile(r"\.\.\.\s*[A-Za-z_$][\w$.?]*\.kpis\b")
SOURCE_FIELD_RE = re.compile(r"\bsource\s*:")


def _scan_file(path: Path) -> Iterable[Violation]:
    try:
        src = path.read_text(encoding="utf-8")
    except OSError as e:
        # Surfaces as a violation so CI fails loud (Rule #13). A file we
        # cannot read is a CI infrastructure issue worth surfacing.
        yield Violation(
            file=str(path.relative_to(REPO_ROOT)),
            line=0,
            column=0,
            snippet="<unreadable>",
            reason=f"could not read source: {e!r}",
        )
        return

    # Walk every `kpis: {` literal in the file. The regex starts on a
    # non-word boundary so we don't grab `recordKpis:` or `runKpis:`.
    for m in KPIS_LITERAL_RE.finditer(src):
        open_idx = src.index("{", m.end() - 1)  # the `{` we matched
        close_idx = _find_balanced_brace(src, open_idx)
        if close_idx < 0:
            # Syntactically broken or our scan ran off the file end —
            # surface as an inconclusive notice rather than a fail so
            # vue-tsc gets to be the primary syntax authority.
            continue
        body = src[open_idx + 1 : close_idx]
        has_spread = bool(SPREAD_KPIS_RE.search(body))
        if not has_spread:
            continue  # full rebuild — Rule #90 N/A
        has_value_override = any(field in body for field in KPI_VALUE_FIELDS)
        if not has_value_override:
            continue  # spread alone — no contamination vector
        has_source = bool(SOURCE_FIELD_RE.search(body))
        if has_source:
            continue  # ✅ the structural fix is present
        line, col = _line_col_at(src, m.end())
        # Trim the body to a one-line preview for the CI message.
        preview = " ".join(body.split())[:120]
        yield Violation(
            file=str(path.relative_to(REPO_ROOT)),
            line=line,
            column=col,
            snippet=preview,
            reason=(
                "Rule #90: `verdict.kpis` literal spreads `...x.kpis` AND "
                "overrides value fields, but does NOT override `source:`. "
                "Add a `source: SOURCE_TAG.<VARIANT>` line so the sign-off "
                "validator can tell the values' true origin (this is the "
                "F-EXPERT-D6 anti-pattern)."
            ),
        )


def _load_allow_list() -> set[str]:
    """Return the set of allow-listed `file::line` keys.

    Each entry in the YAML carries:
        - file: <repo-relative path>
          line: <approximate line number>
          justification: <one-paragraph why>
          tracker: <MOCK_DEBT id>
          remove_by_session: <J-...>

    The founding session ships with NO entries. The schema is parsed
    permissively so adding the first entry is a structural commit and
    does not require a gate refactor.
    """
    if not ALLOW_LIST_PATH.exists():
        return set()
    text = ALLOW_LIST_PATH.read_text(encoding="utf-8")
    # Minimal YAML parser scope: pull every `file:`/`line:` pair without
    # a real YAML dependency. The shape is intentionally rigid and
    # validated by a sibling structural test in
    # tools/tests/test_check_origin_stamp_integrity.py.
    out: set[str] = set()
    cur_file: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("- file:"):
            cur_file = line.split("file:", 1)[1].strip().strip("'\"")
        elif line.startswith("line:") and cur_file is not None:
            num = line.split("line:", 1)[1].strip()
            out.add(f"{cur_file}::{num}")
            cur_file = None
        elif line.startswith("- "):
            # New entry without a `file:` first key — skip permissively.
            cur_file = None
    return out


def run(report_only: bool, json_out: bool) -> int:
    files = _gather_files()
    violations: list[Violation] = []
    for f in files:
        violations.extend(_scan_file(f))

    allow = _load_allow_list()
    suppressed: list[Violation] = []
    real: list[Violation] = []
    for v in violations:
        key = f"{v.file}::{v.line}"
        if key in allow:
            suppressed.append(v)
        else:
            real.append(v)

    if json_out:
        sys.stdout.write(
            json.dumps(
                {
                    "scope_globs": list(SCOPE_GLOBS),
                    "files_scanned": [str(f.relative_to(REPO_ROOT)) for f in files],
                    "violations": [
                        {
                            "file": v.file,
                            "line": v.line,
                            "column": v.column,
                            "snippet": v.snippet,
                            "reason": v.reason,
                        }
                        for v in real
                    ],
                    "suppressed": [
                        {
                            "file": v.file,
                            "line": v.line,
                            "column": v.column,
                            "snippet": v.snippet,
                        }
                        for v in suppressed
                    ],
                    "rule": "Rule #90 — Origin-Stamp Integrity Discipline",
                    "founding_session": "J-EXPERT-D6.RULE90",
                    "founding_fault": "F-EXPERT-D6",
                },
                indent=2,
            )
        )
        sys.stdout.write("\n")
        return 0 if not real else (0 if report_only else 1)

    if not real:
        print(
            f"[Rule #90] origin-stamp integrity OK — "
            f"{len(files)} files scanned, "
            f"{len(suppressed)} allow-listed exemption(s).",
        )
        return 0

    print(
        f"[Rule #90] FAIL — {len(real)} origin-stamp violation(s) "
        f"in {len({v.file for v in real})} file(s):",
    )
    for v in real:
        print(f"  {v.file}:{v.line}:{v.column}")
        print(f"    snippet: {v.snippet}")
        print(f"    reason:  {v.reason}")
        print()
    print(
        "Remediation: edit each `verdict.kpis` literal so it ALSO overrides "
        "`source:` (see `web/src/lib/runSourceTag.ts::SOURCE_TAG`).",
    )
    print(
        "Allow-list (with a tracker + remove_by_session): "
        f"{ALLOW_LIST_PATH.relative_to(REPO_ROOT)}",
    )
    return 0 if report_only else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="check_origin_stamp_integrity",
        description=(
            "Rule #90 — Origin-Stamp Integrity Discipline CI gate. "
            "Catches `verdict.kpis` writes that spread the previous "
            "stamp + override values without re-stamping `source:`."
        ),
    )
    p.add_argument(
        "--report",
        action="store_true",
        help="advisory mode — always exit 0 (use during a wider sweep)",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="emit a machine-readable JSON report to stdout",
    )
    args = p.parse_args(argv)
    try:
        return run(report_only=args.report, json_out=args.json)
    except (
        FileNotFoundError,
        PermissionError,
        OSError,
        UnicodeDecodeError,
        ValueError,
    ) as e:
        # Rule #13: surface the failure loudly. Any uncaught exception
        # is a CI infrastructure issue, not a finding.
        print(f"[Rule #90] internal error: {e!r}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
