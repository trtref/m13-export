#!/usr/bin/env python3
"""check_loop_bounds.py — Rule #26 / F22 CI gate (Holzmann Rule 2).

J-FIX-AUDIT-2026-06-29 (v8 — founding instance: the Rule #26 sub-gate was
policy-only in AGENTS.md; this builds it).

Enforces Rule #26 (Real-Time Bounded Execution) / Holzmann "Power of Ten"
Rule 2: every loop in flight code must have a statically provable upper
bound. A loop with NO bound by construction (``while (true)``, ``while
(1)``, ``for (;;)``) is "runaway code" unless it is INTENTIONALLY
non-terminating (an RTOS task main loop, the scheduler tick loop, a
watchdog loop). The achievable static check: flag every unbounded-by-
construction loop form and require each to be DECLARED intentional — via a
same-line ``// allow-unbounded-loop: <reason>`` waiver or a file-level
entry in docs/system/LOOP_BOUNDS_ALLOW_LIST.yaml. This makes every
non-terminating loop an explicit, reviewed decision (the founding intent of
Holzmann Rule 2) and catches the accidental ``while (true)`` that forgot
its ``break``.

Honesty (Rule #38): this gate does NOT attempt to prove bounds for
``while (cond)`` / ``for (init; cond; step)`` loops — that is undecidable
in general. It targets only the unbounded-BY-CONSTRUCTION forms, where the
absence of a bound is syntactic and certain. Counted-loop bound proof is
out of scope (documented, not claimed).

Scope (CATEGORY: flight_essential / flight_optional only — design_only +
tests/ skipped):
  - core_cpp/src/nav/   core_cpp/src/gnc/   core_cpp/src/dynamics/
  - embedded/drivers/   embedded/runtime/   embedded/rt/

Usage:
    python3 tools/check_loop_bounds.py
    python3 tools/check_loop_bounds.py --report   # exit 0 always
    python3 tools/check_loop_bounds.py --json

Exit codes:
    0 — every unbounded-by-construction loop is declared intentional
    1 — at least one undeclared unbounded loop (CI blocker)

@req SR-RES-001 (Rule #26 — Real-Time Bounded Execution)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _cpp_hot_path import REPO_ROOT  # noqa: E402

SCOPE_DIRS: tuple[str, ...] = (
    "core_cpp/src/nav",
    "core_cpp/src/gnc",
    "core_cpp/src/dynamics",
    "embedded/drivers",
    "embedded/runtime",
    "embedded/rt",
)

ALLOW_LIST_PATH = REPO_ROOT / "docs" / "system" / "LOOP_BOUNDS_ALLOW_LIST.yaml"
WAIVER_RE = re.compile(r"//\s*allow-unbounded-loop\s*:")
DESIGN_ONLY_RE = re.compile(r"//\s*CATEGORY:\s*design_only")

# Unbounded-by-construction loop forms.
UNBOUNDED_RE = re.compile(
    r"\bwhile\s*\(\s*(?:true|1)\s*\)"   # while (true) / while (1)
    r"|\bfor\s*\(\s*;\s*;\s*\)"         # for (;;)
)

_STR_LIT_RE = re.compile(r'"(?:\\.|[^"\\])*"')


@dataclass(frozen=True)
class Violation:
    file: str
    line_no: int
    line: str


def _load_allow_files() -> set[str]:
    """Return the set of repo-relative files allow-listed wholesale."""
    if not ALLOW_LIST_PATH.exists():
        return set()
    try:
        import yaml
    except ImportError:  # pragma: no cover - PyYAML is a repo dep
        return set()
    data = yaml.safe_load(ALLOW_LIST_PATH.read_text(encoding="utf-8")) or {}
    return {e["file"] for e in (data.get("entries", []) or []) if e.get("file")}


def _iter_scope_files() -> list[Path]:
    files: list[Path] = []
    for d in SCOPE_DIRS:
        base = REPO_ROOT / d
        if not base.is_dir():
            continue
        for ext in ("*.cpp", "*.cc", "*.hpp", "*.h"):
            for p in sorted(base.rglob(ext)):
                if "tests" in p.relative_to(REPO_ROOT).parts:
                    continue
                files.append(p)
    return files


def scan_text(text: str, rel_path: str) -> list[Violation]:
    """Return undeclared unbounded-by-construction loops in one file."""
    if DESIGN_ONLY_RE.search(text):
        return []
    out: list[Violation] = []
    for offset, raw in enumerate(text.splitlines()):
        stripped = raw.lstrip()
        if stripped.startswith("//") or stripped.startswith("*"):
            continue
        if WAIVER_RE.search(raw):
            continue
        masked = _STR_LIT_RE.sub('""', raw)
        if UNBOUNDED_RE.search(masked):
            out.append(Violation(
                file=rel_path,
                line_no=offset + 1,
                line=raw.strip(),
            ))
    return out


def run_checks() -> list[Violation]:
    allow_files = _load_allow_files()
    out: list[Violation] = []
    for path in _iter_scope_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel in allow_files:
            continue
        text = path.read_text(encoding="utf-8")
        out.extend(scan_text(text, rel))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #26 / F22 / Holzmann-2 — loop bounds in flight code.",
    )
    parser.add_argument("--report", action="store_true",
                        help="print violations but always exit 0 (advisory)")
    parser.add_argument("--json", action="store_true",
                        help="emit a machine-readable JSON summary")
    args = parser.parse_args()

    violations = run_checks()

    if args.json:
        print(json.dumps({
            "rule": 26,
            "gate": "loop_bounds",
            "scope_dirs": list(SCOPE_DIRS),
            "violations": [
                {"file": v.file, "line": v.line_no} for v in violations
            ],
        }, indent=2))
        return 0 if (not violations or args.report) else 1

    if not violations:
        print(
            f"Rule #26 (F22 / Holzmann-2) loop-bounds gate ✅ — "
            f"every unbounded-by-construction loop is declared intentional.\n"
            f"  scope dirs: {len(SCOPE_DIRS)}\n"
            f"  files scanned: {len(_iter_scope_files())}"
        )
        return 0

    print(
        f"Rule #26 (F22 / Holzmann-2) loop-bounds gate — "
        f"{len(violations)} undeclared unbounded loop(s):\n"
    )
    for v in violations:
        print(
            f"  {v.file}:{v.line_no}\n"
            f"    line: {v.line}\n"
            f"    fix : give the loop a static upper bound "
            f"(for (i = 0; i < kMax; ++i) + break-on-done), OR — if it is "
            f"intentionally non-terminating (RTOS task / scheduler / "
            f"watchdog main loop) — declare it:\n"
            f"    waiver: add `// allow-unbounded-loop: <reason>` on the "
            f"loop line, or add the file to "
            f"docs/system/LOOP_BOUNDS_ALLOW_LIST.yaml\n"
        )
    if args.report:
        print(f"(--report mode: exiting 0 despite {len(violations)} "
              f"violation(s))")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
