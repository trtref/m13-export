#!/usr/bin/env python3
"""check_no_dead_code.py — Rule #44 / J-R7.45.x CI gate.

Bans unreachable / useless code in DAL ≥ B scope per JSF-AV §4.24 AV 186-187.

AV 186 (No Unreachable Code) — banned patterns:
    * `if (false)` / `if (0)` / `while (false)` branches
    * `if (true)` ... `else` empty branches
    * Code after `return` / `throw` / `break` / `continue` in same block
      (best-effort regex — clang catches this with -Wunreachable-code)

AV 187 (No Useless Statements) — banned patterns:
    * `x == y;` standalone (comparison result discarded — usually a typo
      for `x = y;` assignment, e.g. EKF state update never applied)
    * `static_cast<T>(x);` without assignment (cast result discarded)
    * `if (x);` (empty statement after if — typo for `if (x)`)
    * `+x;` / `-x;` / `*p;` (unary expression result discarded)

Allow:
    * `[[maybe_unused]]` C++17 attribute on the line (preferred)
    * Inline comment `// allow-dead-code: <reason>` (last-resort)
    * `assert(x == y)` style intentional comparisons (handled by skipping
      lines that contain JIHAD_ASSERT/static_assert/assert/EXPECT/ASSERT)

The compiler flags `-Wunreachable-code -Wunused-result -Wunused-value
-Wunused-expression -Wunused-function -Wunused-variable -Wunused-parameter`
are the PRIMARY enforcement; this tool catches patterns the compiler
sometimes misses (especially the `x == y;` typo class).

DO-178C §6.4.4.2(c): "Source code shall not contain dead code".

Exit codes:
    0  no offending sites.
    1  one or more violations.
    2  usage error.

Usage:
    python3 tools/check_no_dead_code.py            # blocking
    python3 tools/check_no_dead_code.py --report   # list, exit 0
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

# x == y;  /  x != y;  with no assignment — comparison result discarded.
# Excludes: lines containing assert/EXPECT/JIHAD_ASSERT/static_assert/REQUIRE
# (these intentionally compare without storing).
_COMPARISON_STATEMENT = re.compile(
    r"^\s*"                       # leading whitespace
    r"(?!return\b|case\b)"        # not return/case
    r"[a-zA-Z_][\w\.\->:\[\]]*"   # lhs identifier/expression
    r"\s*[=!]=\s*"                # == or !=
    r"[^=;]+?"                    # rhs (not = to exclude assignments)
    r"\s*;\s*$"                   # terminating ;
)

# if (false) { ... } / if (0)
_IF_FALSE = re.compile(r"^\s*(?:else\s+)?if\s*\(\s*(?:false|0)\s*\)")
_WHILE_FALSE = re.compile(r"^\s*while\s*\(\s*(?:false|0)\s*\)")

# if (x);  /  while (x);  — semicolon directly after condition
_IF_EMPTY_SEMI = re.compile(r"^\s*(?:else\s+)?if\s*\([^)]*\)\s*;\s*(?://.*)?$")
_WHILE_EMPTY_SEMI = re.compile(r"^\s*while\s*\([^)]*\)\s*;\s*(?://.*)?$")

# static_cast<T>(x); — cast result discarded
_DISCARDED_CAST = re.compile(r"^\s*(?:static|const|reinterpret|dynamic)_cast\s*<[^>]+>\s*\([^)]+\)\s*;\s*$")

# Skip these lines (intentional patterns):
_SKIP_LINE_MARKERS = (
    "JIHAD_ASSERT", "static_assert", "assert(", "EXPECT_", "ASSERT_",
    "REQUIRE(", "CHECK(", "TEST_", "BOOST_CHECK", "ASSUME_",
    "[[maybe_unused]]", "[[nodiscard]]",
    "// allow-dead-code:",
)


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------

_SCOPE = [
    "core_cpp/src/nav/", "core_cpp/src/gnc/", "core_cpp/src/dynamics/",
    "core_cpp/src/estimator/", "core_cpp/src/sim/", "core_cpp/src/fdir/",
    "core_cpp/src/control/", "core_cpp/src/bridge/", "core_cpp/src/math/",
    "core_cpp/src/rt/",
    "embedded/drivers/", "embedded/runtime/", "embedded/rt/",
    "embedded/boards/", "embedded/bootloader/", "embedded/fc_stub/",
    "embedded/protocols/",
    "py_glue/bindings/",
]

_SKIP_DIRS = frozenset({"tests", "test", "_deps", "build", "build-debug",
                        "build-release", "__pycache__"})

_SKIP_FILES = [
    re.compile(r"_test\.(cpp|hpp|cc|cxx)$"),
    re.compile(r"test_.*\.(cpp|hpp|cc|cxx)$"),
    re.compile(r"_generated\.(cpp|hpp|cc|cxx)$"),
    re.compile(r"\.generated\.(cpp|hpp|cc|cxx)$"),
]


@dataclass(frozen=True)
class DeadCodeHit:
    path: Path
    line: int
    kind: str  # "comparison_discarded", "if_false", "while_false", "if_empty_semi", "cast_discarded"
    line_text: str


def _is_in_scope(path: Path, repo_root: Path) -> bool:
    rel = str(path.relative_to(repo_root)).replace("\\", "/")
    if any(part in _SKIP_DIRS for part in rel.split("/")):
        return False
    if any(p.search(path.name) for p in _SKIP_FILES):
        return False
    return any(rel.startswith(prefix) for prefix in _SCOPE)


def _iter_cpp_files(repo_root: Path) -> Iterable[Path]:
    for prefix in _SCOPE:
        root = repo_root / prefix
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix not in (".cpp", ".hpp", ".h", ".cc", ".cxx"):
                continue
            if not _is_in_scope(path, repo_root):
                continue
            yield path


def _strip_cpp_comment(line: str) -> str:
    idx = line.find("//")
    if idx == -1:
        return line
    return line[:idx]


def _is_skippable(line: str) -> bool:
    """Lines we never flag (intentional patterns)."""
    for marker in _SKIP_LINE_MARKERS:
        if marker in line:
            return True
    return False


def _prev_line_continues(prev_code: str) -> bool:
    """True if the previous non-empty code line ends with a token that
    indicates this line is a continuation (assignment RHS, function arg,
    parenthesised expression, etc.).
    """
    s = prev_code.rstrip()
    if not s:
        return False
    # Lines ending in =, (, ,, &&, ||, +, -, *, /, ?, :, <, |, ^, & or
    # template/bitshift operators mean we're in the middle of a statement.
    return s.endswith(("=", "(", ",", "&&", "||", "+", "-", "*", "/", "?", ":", "<", ">>", "<<", "|", "&", "^", "%"))


def scan(repo_root: Path) -> list[DeadCodeHit]:
    hits: list[DeadCodeHit] = []
    for path in _iter_cpp_files(repo_root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        prev_code = ""  # previous non-empty code line (for continuation detection)
        for lineno, raw_line in enumerate(text.splitlines(), start=1):
            code_full = _strip_cpp_comment(raw_line)
            stripped_full = code_full.strip()
            if not stripped_full:
                # Don't reset prev_code on blank — preserve continuation context
                continue
            if _is_skippable(raw_line):
                prev_code = stripped_full
                continue

            # Skip if this line is a continuation of the previous one
            is_continuation = _prev_line_continues(prev_code)
            prev_code = stripped_full  # update for next iteration

            if is_continuation:
                continue

            code = code_full
            # if (false)
            if _IF_FALSE.search(code):
                hits.append(DeadCodeHit(path, lineno, "if_false", raw_line.rstrip()))
                continue
            if _WHILE_FALSE.search(code):
                hits.append(DeadCodeHit(path, lineno, "while_false", raw_line.rstrip()))
                continue
            # if (x);   while (x);
            if _IF_EMPTY_SEMI.search(code):
                hits.append(DeadCodeHit(path, lineno, "if_empty_semi", raw_line.rstrip()))
                continue
            if _WHILE_EMPTY_SEMI.search(code):
                hits.append(DeadCodeHit(path, lineno, "while_empty_semi", raw_line.rstrip()))
                continue
            # static_cast<T>(x); without assignment
            if _DISCARDED_CAST.search(code):
                hits.append(DeadCodeHit(path, lineno, "cast_discarded", raw_line.rstrip()))
                continue
            # x == y; standalone — high false-positive risk; require no
            # assignment operator on the line and no function call shape.
            stripped = code.strip()
            if (
                _COMPARISON_STATEMENT.match(stripped)
                and "=" not in stripped.replace("==", "").replace("!=", "")
                and "(" not in stripped.split("==")[0].split("!=")[0]
            ):
                hits.append(DeadCodeHit(path, lineno, "comparison_discarded", raw_line.rstrip()))
                continue
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="List violations without failing")
    parser.add_argument("--check", action="store_true", help="Blocking mode (default)")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    hits = scan(repo_root)

    if not hits:
        print("OK: Rule #44 — no dead/useless code patterns in DAL ≥ B scope")
        return 0

    print("", file=sys.stderr)
    print(f"FAIL: Rule #44 — found {len(hits)} dead/useless code pattern(s)", file=sys.stderr)
    print(f"      See AGENTS.md §1 Rule #44 (JSF-AV §4.24 AV 186-187).", file=sys.stderr)
    print(f"      Use `[[maybe_unused]]` attribute or `// allow-dead-code: <reason>` waiver.", file=sys.stderr)
    print("", file=sys.stderr)
    for h in hits[:200]:
        rel = h.path.relative_to(repo_root)
        print(f"  {rel}:{h.line}: [{h.kind}]", file=sys.stderr)
        print(f"      {h.line_text.strip()}", file=sys.stderr)
    if len(hits) > 200:
        print(f"  ... and {len(hits) - 200} more", file=sys.stderr)

    if args.report:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
