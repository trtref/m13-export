#!/usr/bin/env python3
"""J-OOSC Phase 6 — GNC-card deferral-honesty gate (tracked-or-bust).

Every deferral marker in a Stage-3 GNC card ``.vue`` file ("out of scope",
"deferred", "not yet surfaced", "TODO", "FIXME", "vaporware") MUST cite a
tracker *near* the marker so a reader / operator can find WHERE the deferred
work lives. An untracked deferral is silent vaporware (Rule #36) — the exact
anti-pattern J-OOSC closes — and fails the gate.

Valid trackers (any one within +/-{WINDOW} lines of the marker):
  * a ``MOCK_DEBT`` id (the debt register),
  * a ``J-<PLAN>`` id (a plan / session that owns the follow-up),
  * a ``Page N`` / ``Stage N`` reference (the surface that hosts it),
  * a ``Rule #N`` reference (the governing rule).

Only COMMENT text is inspected (JSDoc ``/* */``, line ``//``, and HTML
``<!-- -->`` blocks) — operator-visible template text and code strings are
never matched, so an honest banner that says "deferred" on screen is not a
false positive.

Usage:
    python3 tools/check_no_out_of_scope_in_gnc_cards.py [CARD_DIR]

Exit 0 = every deferral is tracker-referenced; exit 1 = at least one untracked
deferral; exit 2 = the card directory does not exist.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

DEFAULT_CARD_DIR = "web/src/components/gnc"
WINDOW = 5  # lines on either side of a deferral marker to scan for a tracker

# Honest-scope deferral markers. "follow-up" is intentionally EXCLUDED — it is
# benign dev language, not a vaporware claim. These are the words that assert
# "this exists in the UI but does not fully work / is not here yet".
DEFERRAL_RE = re.compile(
    r"\b(out[\s\-]of[\s\-]scope|deferred|not\s+yet\s+surfaced|vaporware|TODO|FIXME)\b",
    re.IGNORECASE,
)

# A tracker the reader can follow to find the deferred work.
TRACKER_RE = re.compile(
    r"(MOCK_DEBT|J-[A-Z][A-Z0-9.\-]{2,}|Page\s+\d|Stage\s+\d|Rule\s*#\d+)"
)


def comment_line_numbers(text: str) -> set[int]:
    """Return the 1-indexed line numbers that lie inside a comment.

    Handles multi-line ``/* ... */`` and ``<!-- ... -->`` regions plus single-
    line ``//`` comments. Good enough for ``.vue`` (ignores the pathological
    case of comment delimiters inside string literals, which the GNC cards do
    not contain)."""
    lines = text.splitlines()
    comment: set[int] = set()
    in_block = False  # inside /* ... */
    in_html = False  # inside <!-- ... -->
    for i, line in enumerate(lines, start=1):
        if in_block:
            comment.add(i)
            if "*/" in line:
                in_block = False
            continue
        if in_html:
            comment.add(i)
            if "-->" in line:
                in_html = False
            continue
        stripped = line.strip()
        if stripped.startswith("//"):
            comment.add(i)
            continue
        if "/*" in line:
            comment.add(i)
            if "*/" not in line[line.index("/*") + 2:]:
                in_block = True
            continue
        if "<!--" in line:
            comment.add(i)
            if "-->" not in line[line.index("<!--") + 4:]:
                in_html = True
            continue
    return comment


def find_untracked_deferrals(text: str) -> list[tuple[int, str, str]]:
    """Return ``(line_no, marker, line_text)`` for each untracked deferral."""
    lines = text.splitlines()
    comment_lines = comment_line_numbers(text)
    out: list[tuple[int, str, str]] = []
    for i, line in enumerate(lines, start=1):
        if i not in comment_lines:
            continue
        m = DEFERRAL_RE.search(line)
        if not m:
            continue
        lo = max(1, i - WINDOW)
        hi = min(len(lines), i + WINDOW)
        window = "\n".join(lines[lo - 1:hi])
        if not TRACKER_RE.search(window):
            out.append((i, m.group(0), line.strip()))
    return out


def violations_in_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [
        f"{path}:{line_no}: untracked deferral ({marker!r}) — {snippet}"
        for line_no, marker, snippet in find_untracked_deferrals(text)
    ]


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    repo_root = Path(__file__).resolve().parent.parent
    card_dir = Path(argv[0]) if argv else repo_root / DEFAULT_CARD_DIR
    if not card_dir.is_dir():
        print(f"ERROR: GNC card directory not found: {card_dir}", file=sys.stderr)
        return 2

    files = sorted(card_dir.glob("*.vue"))
    violations: list[str] = []
    for f in files:
        violations.extend(violations_in_file(f))

    if violations:
        print("J-OOSC deferral-honesty gate FAILED — untracked deferrals:\n")
        for v in violations:
            print(f"  {v}")
        print(
            "\nEvery deferral in a GNC card must cite a tracker within "
            f"+/-{WINDOW} lines (a MOCK_DEBT id, a J-<plan> id, a Page N / "
            "Stage N surface, or a Rule #N) so the reader can find where the "
            "deferred work lives (Rule #36). Either implement the item, or add "
            "the tracker reference."
        )
        return 1

    print(
        f"J-OOSC deferral-honesty gate PASSED — {len(files)} GNC cards scanned, "
        "every deferral is tracker-referenced."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
