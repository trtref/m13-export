#!/usr/bin/env python3
"""_cpp_hot_path.py — shared C++ hot-path function-body scanner.

Rule #23 (Reusability) single source for the brace/string/comment-aware
function-body locator used by the Rule #26 family of hot-path CI gates:

  * tools/check_no_alloc_in_hot_path.py   (F22 — no heap alloc in tick)
  * tools/check_no_blocking_in_tick.py    (F22 — no blocking call in tick)

Both gates scan the *body* of a named DAL ≥ B hot-path function (the
control-rate tick) for banned patterns. The body locator below is the only
non-trivial piece they share — extracting it here prevents the two gates
from drifting apart (a Rule #23 violation if hand-copied).

This module is import-only (no ``main()``); the gates own their own
banned-pattern lists, waiver markers, and CLI.

@req SR-RES-001 (Rule #26 — Real-Time Bounded Execution)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Hex digits — used to distinguish a C++14 digit separator (``2'000``,
# ``0x1'ff``) from a char-literal delimiter (``'a'``). A ``'`` flanked by
# hex digits on BOTH sides is a separator, NOT a char literal; treating it
# as a char-literal opener would swallow every brace until the next ``'``
# and corrupt the body span (the ina226 soft_reset_ over-run bug fixed in
# J-FIX-AUDIT-2026-06-29).
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


@dataclass(frozen=True)
class HotPathEntry:
    """A single C++ function whose body a hot-path gate must scan."""

    file: str            # repo-relative path
    qualified_name: str  # e.g. "ClosedLoopRunner::step"
    rationale: str       # one-line description for the violation message


# ── The canonical hot-path set ──────────────────────────────────────────
#
# Every DAL ≥ B control-rate tick body. Both the alloc gate and the
# blocking gate scan this list. To broaden the scope, append an entry here
# (with a comment naming the session) and both gates pick it up.

HOT_PATH_FUNCTIONS: tuple[HotPathEntry, ...] = (
    HotPathEntry(
        file="core_cpp/src/gnc/flight_executive.cpp",
        qualified_name="FlightExecutive::execute",
        rationale=(
            "the shared simulation/firmware flight transaction — every "
            "guidance and control cycle crosses this boundary, so heap "
            "allocation or blocking here violates both adapters' deadlines."
        ),
    ),
    HotPathEntry(
        file="core_cpp/src/sim/closed_loop_runner.cpp",
        qualified_name="ClosedLoopRunner::step",
        rationale=(
            "the canonical closed-loop tick body — runs at the control "
            "rate (typically 1 kHz). Any heap touch or blocking call here "
            "causes drift the unit tests never see (tick #1 is always the "
            "measurement)."
        ),
    ),
    # Future entries — J-R7.15.x:
    #   HotPathEntry("core_cpp/src/sim/simulator.cpp", "Simulator::step", ...),
    #   HotPathEntry("core_cpp/src/sim/multi_rate_scheduler.cpp", ...),
)


def _scan_matching_brace(text: str, body_open: int) -> int | None:
    """Return the index of the ``}`` matching the ``{`` at ``body_open``.

    Brace/string/comment-aware (skips braces inside string/char literals
    and comments). Returns ``None`` if unbalanced.
    """
    depth = 0
    i = body_open
    n = len(text)
    in_str: str | None = None
    in_block_comment = False
    in_line_comment = False
    while i < n:
        ch = text[i]
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if ch == "*" and i + 1 < n and text[i + 1] == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                in_line_comment = True
                i += 2
                continue
            if nxt == "*":
                in_block_comment = True
                i += 2
                continue
        if ch in ('"', "'"):
            if ch == "'":
                prev = text[i - 1] if i > 0 else ""
                nxt = text[i + 1] if i + 1 < n else ""
                if prev in _HEX_DIGITS and nxt in _HEX_DIGITS:
                    # C++14 digit separator (e.g. 2'000) — not a char literal.
                    i += 1
                    continue
            in_str = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


# A C++ function-definition signature: a (possibly Class::-qualified) name,
# an argument list, optional trailing qualifiers, then the opening ``{``.
# Deliberately conservative + LINEAR (no lazy return-type group — that
# backtracks catastrophically on large files). The ``cls`` + ``name`` are
# captured directly; the return type is irrelevant to the recursion +
# loop-bound gates that consume this. ``[^;{}()]*`` for the arg list keeps
# it linear (function-pointer args with nested parens are rare in flight
# code and merely cause that one def to be skipped — handled by allow-list).
_DEF_SIG_RE = re.compile(
    r"(?:(?P<cls>[A-Za-z_]\w*)::)?"             # optional Class::
    r"(?P<name>~?[A-Za-z_]\w*)\s*"              # function name (or ~dtor)
    r"\([^;{}()]*\)\s*"                         # arg list (no ;{}() inside)
    r"(?:const|noexcept|override|final|mutable|&{1,2}|\s)*"  # trailing quals
    r"\{",                                       # opening brace
)

# Names that are not user functions (control-flow keywords that look like
# ``keyword (...) {``). Excluded so the def-scanner never treats them as
# function definitions.
_KEYWORD_NAMES = frozenset({
    "if", "for", "while", "switch", "catch", "do", "else", "return",
    "sizeof", "namespace", "struct", "class", "enum", "union", "decltype",
})


def iter_function_bodies(text: str):
    """Yield ``(name, cls, def_line_no, body_start, body_end)`` per function.

    Enumerates every top-level-looking C++ function/method DEFINITION in
    ``text`` (not declarations, not call sites) and returns the char span
    strictly inside its body. ``name`` is the unqualified function name;
    ``cls`` is the ``Class`` part of a ``Class::name`` definition (or
    ``None``). ``def_line_no`` is the 1-based line of the signature.

    Conservative + heuristic (regex-based, no real C++ frontend): it is
    used by the Rule #26 recursion + loop-bound gates, both of which
    pair it with an allow-list for the residual false positives.
    """
    for m in _DEF_SIG_RE.finditer(text):
        name = m.group("name")
        if name in _KEYWORD_NAMES:
            continue
        brace_idx = text.rindex("{", m.start(), m.end())
        end = _scan_matching_brace(text, brace_idx)
        if end is None:
            continue
        def_line_no = text.count("\n", 0, m.start()) + 1
        yield (name, m.group("cls"), def_line_no, brace_idx + 1, end)


def find_function_body(text: str, qualified_name: str) -> tuple[int, int] | None:
    """Locate ``[body_start, body_end)`` for the named function in ``text``.

    Matches the qualified signature (e.g. ``ClosedLoopRunner::step``) on a
    line that looks like a definition (parens follow, optional qualifiers,
    then an opening brace). Returns the [start, end) char span strictly
    inside the matching ``{...}`` (brace/string/comment-aware), or ``None``
    if the function is not found in this file.
    """
    sig_re = re.compile(
        rf"\b{re.escape(qualified_name)}\s*\([^)]*\)\s*(?:[a-zA-Z_:][\w:]*\s*)*\{{"
    )
    match = sig_re.search(text)
    if not match:
        return None
    body_open = match.end() - 1  # the literal `{` we matched
    end = _scan_matching_brace(text, body_open)
    if end is None:
        return None
    return (body_open + 1, end)
