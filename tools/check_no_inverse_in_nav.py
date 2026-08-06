#!/usr/bin/env python3
"""check_no_inverse_in_nav.py — Rule #12 / J-R7.6.1 CI gate.

Bans `Eigen::*.inverse()` calls inside `core_cpp/src/nav/` (and, optionally,
`core_cpp/src/gnc/`) because every such call on the hot path was the root
cause of the NaN-poisoning bug fixed in J-R7.6.1.

Pattern:
  * `S.inverse()` and friends produce NaN silently when S is singular.
  * `NaN > threshold == false` then bypasses the chi² gate and corrupts
    the state.

Allowed alternatives:
  * `Eigen::LDLT<Matrix> ldlt(S);` + `if (ldlt.info() != Eigen::Success ||
    !ldlt.isPositive())` rejection branch + `ldlt.solve(...)` for
    chi² / Kalman gain.
  * `Eigen::HouseholderQR<...>` for non-symmetric solves.

Exit codes:
  0  no offending sites found.
  1  one or more `.inverse()` calls discovered.
  2  usage error (bad CLI / missing directory).

Lines are skipped when:
  * the trimmed line starts with `//` (single-line comment), or
  * `.inverse()` appears inside backticks `...` (likely an audit comment),
  * the line ends with `// allow-inverse: <reason>` (explicit waiver).

Usage:
    python3 tools/check_no_inverse_in_nav.py [--include-gnc]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PATTERN = re.compile(r"\.inverse\s*\(")
COMMENT_LINE = re.compile(r"^\s*//")
BACKTICK_INVERSE = re.compile(r"`[^`]*\.inverse\(\)[^`]*`")
WAIVER = re.compile(r"//\s*allow-inverse:")


def _strip_inline_comment(line: str) -> str:
    """Return the code portion of a line, dropping any `//`-style inline
    comment. Mentions of `.inverse()` inside a comment are documentation,
    not a hot-path call (Rule #15: false-positive matches like
    `#include <Eigen/LU>  // .inverse() — explicit ...` are NOT what
    Rule #12 is guarding against). Plain `//` inside a string literal is
    rare in this scope and would still surface — the gate stays
    conservative when the line opens with `//` (handled by COMMENT_LINE).
    """
    idx = line.find("//")
    if idx == -1:
        return line
    return line[:idx]


def scan(root: Path) -> list[tuple[Path, int, str]]:
    hits: list[tuple[Path, int, str]] = []
    for cpp in sorted(root.rglob("*.cpp")):
        try:
            text = cpp.read_text(encoding="utf-8")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if COMMENT_LINE.match(line):
                continue
            if BACKTICK_INVERSE.search(line):
                continue
            if WAIVER.search(line):
                continue
            code = _strip_inline_comment(line)
            if not PATTERN.search(code):
                continue
            hits.append((cpp, lineno, line.rstrip()))
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--include-gnc",
        action="store_true",
        help="Also ban inverse() in core_cpp/src/gnc/ (J-R7.6.3 follow-up).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root (defaults to parent of this script's dir).",
    )
    args = parser.parse_args()

    nav_dir = args.repo_root / "core_cpp" / "src" / "nav"
    if not nav_dir.is_dir():
        print(f"error: {nav_dir} does not exist", file=sys.stderr)
        return 2

    targets = [nav_dir]
    if args.include_gnc:
        gnc_dir = args.repo_root / "core_cpp" / "src" / "gnc"
        if gnc_dir.is_dir():
            targets.append(gnc_dir)

    all_hits: list[tuple[Path, int, str]] = []
    for d in targets:
        all_hits.extend(scan(d))

    if not all_hits:
        print(
            "OK: no `.inverse()` calls found in "
            + ", ".join(str(t.relative_to(args.repo_root)) for t in targets)
        )
        return 0

    print(
        "FAIL: Rule #12 (J-R7.6.1) bans `.inverse()` on hot paths in nav/",
        file=sys.stderr,
    )
    print(
        "      Replace with `Eigen::LDLT<Matrix> ldlt(S); ldlt.solve(...)` "
        "and check `ldlt.info() == Success && ldlt.isPositive()` BEFORE "
        "the chi² gate. See `core_cpp/src/nav/ekf15.cpp::apply_update` "
        "for the canonical pattern.",
        file=sys.stderr,
    )
    print("", file=sys.stderr)
    for path, lineno, line in all_hits:
        rel = path.relative_to(args.repo_root)
        print(f"  {rel}:{lineno}: {line.strip()}", file=sys.stderr)
    print("", file=sys.stderr)
    print(f"      Found {len(all_hits)} offending site(s).", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
