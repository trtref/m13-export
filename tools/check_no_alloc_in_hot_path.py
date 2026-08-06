#!/usr/bin/env python3
"""check_no_alloc_in_hot_path.py — Rule #26 / F22 CI gate.

J-R7.RCS-ALLOC-FIX (2026-06-02 — founding instance).

Enforces Rule #26 (Real-Time Bounded Execution): the tick body of every
DAL ≥ B closed-loop runner is allocation-free in steady state. Heap touch
in the tick body ⇒ heap fragmentation ⇒ tick #1 = 0.8 ms but tick #N>>1
unbounded (F22 — Hidden Temporal Non-Determinism). Pre-allocate in the
constructor and reuse the buffer.

Scope (founding instance — explicit list, broadened by future sessions):
  - core_cpp/src/sim/closed_loop_runner.cpp::ClosedLoopRunner::step()

Future scope (J-R7.15.x extensions):
  - core_cpp/src/sim/simulator.cpp::Simulator::step()
  - core_cpp/src/sim/multi_rate_scheduler.cpp::tick()
  - embedded/runtime/flight_tasks.cpp::flight_control_task()
  - Each addition: append to ``HOT_PATH_FUNCTIONS`` below and audit any
    new violations as MOCK_DEBT entries or fixes.

Banned patterns inside a hot-path function body:

  1. ``std::vector<T>`` constructor with size — e.g. ``std::vector<bool>
     pulses(n, false)`` (the J-R7.RCS-ALLOC-FIX founding instance).
  2. ``.push_back(`` / ``.emplace_back(`` / ``.reserve(`` / ``.resize(``
     on any container — every call may grow the backing storage.
  3. ``std::make_unique`` / ``std::make_shared`` — both allocate on the
     heap, even if the wrapped type itself is small.
  4. ``new`` (the operator) — flagged regardless of context inside the
     body; placement new is allowed via the ``allow-alloc`` waiver.
  5. ``std::string`` concatenation with ``+`` — every ``a + b`` creates
     a temporary string that allocates. ``+=`` on a pre-sized string is
     allocation-free and not flagged.

Allowed (explicitly not flagged):

  * Calls inside nested types' member functions (the regex tracks brace
    depth ⇒ it only sees the immediate function body it's scanning).
  * Lines waived by ``// allow-alloc: <one-line justification>``. The
    waiver must be registered in MOCK_DEBT.yaml::hot_path_alloc_waiver.
  * Anything outside the named hot-path functions.

Usage:
    python3 tools/check_no_alloc_in_hot_path.py
    python3 tools/check_no_alloc_in_hot_path.py --report   # exit 0 always
    python3 tools/check_no_alloc_in_hot_path.py --strict   # synonym for default

Exit codes:
    0 — no violations
    1 — at least one un-waived violation (CI blocker)

@req SR-RES-001 (Rule #26 — Real-Time Bounded Execution)
@req SR-RCS-WIRE-001 (J-R7.RCS-ALLOC-FIX founding instance)
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# Rule #23 — the hot-path function-body scanner + the canonical hot-path
# set live in tools/_cpp_hot_path.py (shared with check_no_blocking_in_tick).
# Bootstrap sys.path so the import resolves whether this gate is run as a
# script, imported via importlib (the test harness), or imported as a
# package module.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _cpp_hot_path import (  # noqa: E402
    HOT_PATH_FUNCTIONS,
    REPO_ROOT,
    HotPathEntry,
    find_function_body as _find_function_body,
)


# ── Banned-pattern detectors ────────────────────────────────────────────
#
# Each pattern is a compiled regex + a human-readable description that
# names both the bug and the canonical fix. The descriptions are quoted
# verbatim in the failure message so the offender knows WHY their line
# was flagged and WHAT to do about it.

@dataclass(frozen=True)
class BannedPattern:
    name: str
    regex: re.Pattern[str]
    fix: str


BANNED_PATTERNS: tuple[BannedPattern, ...] = (
    BannedPattern(
        name="vector-with-size-ctor",
        # `std::vector<T>(N, ...)` — matches `std::vector<bool> p(n, false)`
        # but NOT `std::vector<int> v;` (default ctor, size 0, no alloc).
        # The leading word-boundary + `std::vector<` anchors to the type,
        # the close-angle `>` plus an identifier-then-`(` plus the sized
        # arg make it specific.
        regex=re.compile(
            r"\bstd::vector\s*<[^>]+>\s+\w+\s*\(\s*\w"
        ),
        fix=(
            "pre-allocate the vector as a member in the ctor and reuse "
            "(see closed_loop_runner.cpp::rcs_pulses_buf_ for the canonical "
            "pattern: assign(n, false) once on first use, then overwrite "
            "bits in place every tick)"
        ),
    ),
    BannedPattern(
        name="container-grow",
        # `.push_back(`, `.emplace_back(`, `.reserve(`, `.resize(`. Each
        # may grow the backing storage. The dot anchors to a method call.
        regex=re.compile(
            r"\.(?:push_back|emplace_back|reserve|resize)\s*\("
        ),
        fix=(
            "size the container once in the ctor; the tick body should "
            "only assign-by-index into pre-allocated slots"
        ),
    ),
    BannedPattern(
        name="make-unique-or-shared",
        regex=re.compile(r"\bstd::make_(?:unique|shared)\b"),
        fix=(
            "construct the owned object in the ctor and hold it as a "
            "member (unique_ptr/shared_ptr<T> field — not constructed "
            "per tick)"
        ),
    ),
    BannedPattern(
        name="raw-new",
        # `new T` / `new T(...)` / `new T[N]`. Excludes `noexcept`,
        # `newline`, `renew`, etc. by requiring whitespace + a capital
        # letter or namespace-qualified type after `new`.
        regex=re.compile(r"\bnew\s+(?:[A-Z]|std::|::)"),
        fix=(
            "use a stack-allocated value or a pre-constructed member "
            "instead of operator new in the hot path"
        ),
    ),
    BannedPattern(
        name="string-concat",
        # `string +` or `+ string` literal — creates a temporary
        # std::string that allocates. Matches:
        #   `"foo" + bar`
        #   `foo + "bar"`
        #   `s + t` where one operand is a string literal
        # Does NOT match `s += t` (in-place, allocation-free if capacity
        # already big enough).
        regex=re.compile(r'"[^"]*"\s*\+|\+\s*"[^"]*"'),
        fix=(
            "build the string in the ctor (or skip the formatting "
            "entirely — hot-path code should rarely format strings)"
        ),
    ),
)


# ── Waiver markers ──────────────────────────────────────────────────────
#
# An offending line can be silenced by adding a same-line comment of the
# form ``// allow-alloc: <reason>``. The waiver must be registered in
# MOCK_DEBT.yaml::hot_path_alloc_waiver with the same reason text + a
# planned-removal session id. The gate does not validate the YAML entry
# here (that's a separate Rule #7 concern) — it just trusts the marker
# and the gate auditor.

WAIVER_RE = re.compile(r"//\s*allow-alloc\s*:")


@dataclass(frozen=True)
class Violation:
    entry: HotPathEntry
    line_no: int
    line: str
    pattern_name: str
    fix: str


def _scan_entry(entry: HotPathEntry) -> list[Violation]:
    """Return every violation in the named hot-path function."""
    path = REPO_ROOT / entry.file
    if not path.exists():
        # Missing file is a configuration error (the entry referenced a
        # path that no longer exists). Surface loudly rather than
        # silently zero out the count — Rule #13.
        raise FileNotFoundError(
            f"check_no_alloc_in_hot_path: HOT_PATH_FUNCTIONS entry "
            f"references missing file: {entry.file}"
        )
    text = path.read_text(encoding="utf-8")
    span = _find_function_body(text, entry.qualified_name)
    if span is None:
        raise RuntimeError(
            f"check_no_alloc_in_hot_path: cannot locate "
            f"{entry.qualified_name} in {entry.file} "
            f"(signature regex failed — check the qualified name + "
            f"that the function definition lives in this file)"
        )
    body_start, body_end = span
    # Build a list of (absolute_line_no, line_text) for every line that
    # overlaps the body. We need absolute line numbers for the error
    # message, so we compute them by counting newlines up to body_start.
    prefix = text[:body_start]
    line_no_at_body_start = prefix.count("\n") + 1
    body = text[body_start:body_end]
    out: list[Violation] = []
    for offset, line in enumerate(body.splitlines()):
        if WAIVER_RE.search(line):
            continue
        # Skip pure-comment lines (the body extractor preserved
        # comments because brace depth doesn't change inside them).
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
        description="Rule #26 / F22 — no allocations in DAL ≥ B hot paths.",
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
            f"Rule #26 (F22) hot-path allocation gate ✅ — no violations.\n"
            f"  hot-path functions scanned: {len(HOT_PATH_FUNCTIONS)}\n"
            f"  banned patterns: {len(BANNED_PATTERNS)}"
        )
        return 0

    print(
        f"Rule #26 (F22) hot-path allocation gate — "
        f"{len(violations)} violation(s):\n"
    )
    for v in violations:
        print(
            f"  [{v.pattern_name}] {v.entry.file}:{v.line_no}\n"
            f"    in {v.entry.qualified_name} — {v.entry.rationale}\n"
            f"    line: {v.line.strip()}\n"
            f"    fix : {v.fix}\n"
            f"    waiver: add `// allow-alloc: <reason>` + register in "
            f"MOCK_DEBT.yaml::hot_path_alloc_waiver\n"
        )
    if args.report:
        print(
            f"(--report mode: exiting 0 despite {len(violations)} violation(s))"
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
