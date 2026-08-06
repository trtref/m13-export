#!/usr/bin/env python3
"""check_no_blocking_in_tick.py — Rule #26 / F22 CI gate.

J-FIX-AUDIT-2026-06-29 (v8 — founding instance: the Rule #26 sub-gate was
policy-only in AGENTS.md; this builds it).

Enforces Rule #26 (Real-Time Bounded Execution): the tick body of every
DAL ≥ B closed-loop runner contains NO blocking call. A blocking primitive
in the control-rate tick can stall the loop for an unbounded time (mutex
contention → priority inversion, condition_variable::wait → indefinite,
sleep → fixed stall) → the loop misses its deadline → the hardware watchdog
fires (F22 — Hidden Temporal Non-Determinism). Use lock-free primitives
(SPSC ring, std::atomic) — the Track B closed-loop runner is lock-free by
design.

Scope: the canonical hot-path set in tools/_cpp_hot_path.py (shared with
check_no_alloc_in_hot_path.py — Rule #23). Both gates scan the same tick
bodies; this one for blocking calls, the other for heap allocation.

Banned patterns inside a hot-path function body:

  1. ``std::lock_guard`` / ``std::unique_lock`` / ``std::scoped_lock`` —
     mutex acquisition; blocks unbounded under contention.
  2. ``std::condition_variable`` / ``.wait(`` — blocks until signalled.
  3. ``std::this_thread::sleep_for`` / ``sleep_until`` / ``usleep(`` /
     ``nanosleep(`` — fixed stall in the control loop.
  4. ``.lock()`` (a bare mutex acquire) — same hazard as #1 without the
     RAII guard.

Allowed (explicitly not flagged):

  * Lines waived by ``// allow-blocking: <one-line justification>``. The
    waiver must be registered in MOCK_DEBT.yaml::hot_path_blocking_waiver.
  * Pure-comment lines.
  * Anything outside the named hot-path functions.
  * ``try_lock`` / ``try_pop`` / ``compare_exchange`` (non-blocking — not
    matched).

Usage:
    python3 tools/check_no_blocking_in_tick.py
    python3 tools/check_no_blocking_in_tick.py --report   # exit 0 always

Exit codes:
    0 — no violations
    1 — at least one un-waived violation (CI blocker)

@req SR-RES-001 (Rule #26 — Real-Time Bounded Execution)
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _cpp_hot_path import (  # noqa: E402
    HOT_PATH_FUNCTIONS,
    REPO_ROOT,
    HotPathEntry,
    find_function_body,
)


@dataclass(frozen=True)
class BannedPattern:
    name: str
    regex: re.Pattern[str]
    fix: str


BANNED_PATTERNS: tuple[BannedPattern, ...] = (
    BannedPattern(
        name="mutex-guard",
        regex=re.compile(r"\bstd::(?:lock_guard|unique_lock|scoped_lock)\b"),
        fix=(
            "drop the mutex from the tick path; use a lock-free SPSC ring "
            "(jihad/bridge/spsc_ring.hpp) or a std::atomic field instead"
        ),
    ),
    BannedPattern(
        name="condition-variable",
        regex=re.compile(r"\bstd::condition_variable\b|\.wait\s*\("),
        fix=(
            "condition_variable::wait blocks unbounded; poll a lock-free "
            "queue's try_pop() once per tick and continue if empty"
        ),
    ),
    BannedPattern(
        name="thread-sleep",
        regex=re.compile(
            r"\bstd::this_thread::sleep_(?:for|until)\b"
            r"|\b(?:usleep|nanosleep)\s*\("
        ),
        fix=(
            "the tick must not sleep; pacing is the scheduler's job "
            "(the runner advances by sim_time / dt, never wall-clock sleep)"
        ),
    ),
    BannedPattern(
        name="bare-mutex-lock",
        # `.lock()` with empty args — a manual mutex acquire (no RAII).
        # `try_lock()` is non-blocking and NOT matched (it isn't `.lock(`).
        regex=re.compile(r"\.lock\s*\(\s*\)"),
        fix=(
            "manual mutex acquire blocks unbounded; replace with a "
            "lock-free primitive or move the locked work out of the tick"
        ),
    ),
)


WAIVER_RE = re.compile(r"//\s*allow-blocking\s*:")


@dataclass(frozen=True)
class Violation:
    entry: HotPathEntry
    line_no: int
    line: str
    pattern_name: str
    fix: str


def _scan_entry(entry: HotPathEntry) -> list[Violation]:
    """Return every blocking-call violation in the named hot-path function."""
    path = REPO_ROOT / entry.file
    if not path.exists():
        raise FileNotFoundError(
            f"check_no_blocking_in_tick: HOT_PATH_FUNCTIONS entry "
            f"references missing file: {entry.file}"
        )
    text = path.read_text(encoding="utf-8")
    span = find_function_body(text, entry.qualified_name)
    if span is None:
        raise RuntimeError(
            f"check_no_blocking_in_tick: cannot locate "
            f"{entry.qualified_name} in {entry.file} "
            f"(signature regex failed — check the qualified name + that "
            f"the function definition lives in this file)"
        )
    body_start, body_end = span
    prefix = text[:body_start]
    line_no_at_body_start = prefix.count("\n") + 1
    body = text[body_start:body_end]
    out: list[Violation] = []
    for offset, line in enumerate(body.splitlines()):
        if WAIVER_RE.search(line):
            continue
        stripped = line.lstrip()
        if stripped.startswith("//") or stripped.startswith("*"):
            continue
        for pat in BANNED_PATTERNS:
            if pat.regex.search(line):
                out.append(Violation(
                    entry=entry,
                    line_no=line_no_at_body_start + offset,
                    line=line.rstrip(),
                    pattern_name=pat.name,
                    fix=pat.fix,
                ))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #26 / F22 — no blocking calls in DAL ≥ B tick.",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="print violations but always exit 0 (advisory mode)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="synonym for default (CI-blocking) mode",
    )
    args = parser.parse_args()

    violations: list[Violation] = []
    for entry in HOT_PATH_FUNCTIONS:
        violations.extend(_scan_entry(entry))

    if not violations:
        print(
            f"Rule #26 (F22) hot-path blocking gate ✅ — no violations.\n"
            f"  hot-path functions scanned: {len(HOT_PATH_FUNCTIONS)}\n"
            f"  banned patterns: {len(BANNED_PATTERNS)}"
        )
        return 0

    print(
        f"Rule #26 (F22) hot-path blocking gate — "
        f"{len(violations)} violation(s):\n"
    )
    for v in violations:
        print(
            f"  [{v.pattern_name}] {v.entry.file}:{v.line_no}\n"
            f"    in {v.entry.qualified_name} — {v.entry.rationale}\n"
            f"    line: {v.line.strip()}\n"
            f"    fix : {v.fix}\n"
            f"    waiver: add `// allow-blocking: <reason>` + register in "
            f"MOCK_DEBT.yaml::hot_path_blocking_waiver\n"
        )
    if args.report:
        print(
            f"(--report mode: exiting 0 despite {len(violations)} violation(s))"
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
