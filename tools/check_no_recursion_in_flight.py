#!/usr/bin/env python3
"""check_no_recursion_in_flight.py — Rule #26 / F22 CI gate.

J-FIX-AUDIT-2026-06-29 (v8 — founding instance: the Rule #26 sub-gate was
policy-only in AGENTS.md; this builds it).

Enforces Rule #26 (Real-Time Bounded Execution) + JSF-AV Rule 119 (no
recursion in flight code): a recursive call in a flight binary grows the
stack by an amount the static stack-size analysis cannot bound. On a
Cortex-M7 with a fixed per-task stack (≤ 256 KB) an unbounded recursion =
stack overflow = corrupted memory = loss of vehicle (F22 — Hidden Temporal
/ Spatial Non-Determinism). Convert to iterative + an explicit
fixed-capacity stack.

Scope (CATEGORY: flight_essential / flight_optional only — design_only
files are skipped per Rule #6, recursion is fine in offline solvers):
  - core_cpp/src/nav/      core_cpp/src/gnc/      core_cpp/src/dynamics/
  - embedded/drivers/      embedded/runtime/      embedded/rt/

Detection scope + honesty (Rule #38):
  This gate reliably detects DIRECT self-recursion — a function whose body
  calls its own unqualified name. This is the dominant + reliably-static
  recursion risk. INDIRECT (mutual) recursion (f→g→f) needs a full C++
  call-graph (overload + virtual resolution) which a regex scanner cannot
  do soundly; that is the documented future hardening
  (MOCK_DEBT::rule26-mutual-recursion-callgraph-pending) and is NOT claimed
  here. The gate's docstring + AGENTS.md must not over-promise.

Allowed (explicitly not flagged):
  * Lines waived by ``// allow-recursion: <reason>`` (registered in
    docs/system/RECURSION_ALLOW_LIST.yaml).
  * (file, function) pairs in RECURSION_ALLOW_LIST.yaml.
  * Constructors/destructors (``Foo::Foo`` / ``Foo::~Foo``) — a ``Foo(...)``
    inside them is construction, not recursion.
  * design_only files.

Usage:
    python3 tools/check_no_recursion_in_flight.py
    python3 tools/check_no_recursion_in_flight.py --report   # exit 0 always
    python3 tools/check_no_recursion_in_flight.py --json

Exit codes:
    0 — no un-allow-listed direct recursion
    1 — at least one violation (CI blocker)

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
from _cpp_hot_path import REPO_ROOT, iter_function_bodies  # noqa: E402

SCOPE_DIRS: tuple[str, ...] = (
    "core_cpp/src/nav",
    "core_cpp/src/gnc",
    "core_cpp/src/dynamics",
    "embedded/drivers",
    "embedded/runtime",
    "embedded/rt",
)

ALLOW_LIST_PATH = REPO_ROOT / "docs" / "system" / "RECURSION_ALLOW_LIST.yaml"
WAIVER_RE = re.compile(r"//\s*allow-recursion\s*:")
DESIGN_ONLY_RE = re.compile(r"//\s*CATEGORY:\s*design_only")
# Operator-function names we never treat as recursion candidates.
_OPERATOR_RE = re.compile(r"^operator\b")

# String + char literals — masked before the self-call search so a function
# name appearing inside a log/format string (e.g. fprintf("add_task('%s')"))
# is not mistaken for a recursive call.
_STR_LIT_RE = re.compile(r'"(?:\\.|[^"\\])*"')
_CHAR_LIT_RE = re.compile(r"'(?:\\.|[^'\\\n])'")


def _mask_literals(line: str) -> str:
    """Replace string/char-literal contents with empty quotes."""
    return _CHAR_LIT_RE.sub("''", _STR_LIT_RE.sub('""', line))


@dataclass(frozen=True)
class Violation:
    file: str
    function: str
    def_line_no: int
    call_line_no: int
    call_line: str


def _load_allow_list() -> set[tuple[str, str]]:
    """Return the set of allow-listed ``(file, function)`` pairs."""
    if not ALLOW_LIST_PATH.exists():
        return set()
    try:
        import yaml
    except ImportError:  # pragma: no cover - PyYAML is a repo dep
        return set()
    data = yaml.safe_load(ALLOW_LIST_PATH.read_text(encoding="utf-8")) or {}
    out: set[tuple[str, str]] = set()
    for e in data.get("entries", []) or []:
        f = e.get("file")
        fn = e.get("function")
        if f and fn:
            out.add((f, fn))
    return out


def _iter_scope_files() -> list[Path]:
    files: list[Path] = []
    for d in SCOPE_DIRS:
        base = REPO_ROOT / d
        if not base.is_dir():
            continue
        for ext in ("*.cpp", "*.cc", "*.hpp", "*.h"):
            for p in sorted(base.rglob(ext)):
                # Test files are not flight code (Rule #6) + their gtest
                # TEST(...) {...} macros look like self-recursive functions
                # to a regex scanner. Skip any path under a tests/ dir.
                if "tests" in p.relative_to(REPO_ROOT).parts:
                    continue
                files.append(p)
    return files


def _body_lines_no_comments(body: str, start_line_no: int):
    """Yield ``(abs_line_no, line)`` skipping pure-comment lines."""
    for offset, line in enumerate(body.splitlines()):
        stripped = line.lstrip()
        if stripped.startswith("//") or stripped.startswith("*"):
            continue
        yield (start_line_no + offset, line)


def scan_text(text: str, rel_path: str) -> list[Violation]:
    """Return direct-self-recursion violations in one C++ translation unit."""
    if DESIGN_ONLY_RE.search(text):
        return []
    out: list[Violation] = []
    for name, cls, def_line_no, bstart, bend in iter_function_bodies(text):
        if _OPERATOR_RE.match(name):
            continue
        # ctor / dtor: a Foo(...) inside Foo::Foo is construction.
        if cls is not None and (name == cls or name == "~" + cls):
            continue
        esc = re.escape(name)
        # A genuine direct self-call is the bare name with an implicit
        # ``this`` — i.e. NOT preceded by ``.``/``->``/``::``/a word char
        # (those mean a call on ANOTHER object or a qualified other-class
        # function, e.g. ``m.filter->predict(...)`` or ``Base::predict(...)``
        # — NOT recursion). The explicit ``this->name(`` form is also a
        # genuine self-call and matched separately.
        bare_call_re = re.compile(rf"(?<![\w.>:]){esc}\s*\(")
        this_call_re = re.compile(rf"\bthis\s*->\s*{esc}\s*\(")
        body = text[bstart:bend]
        body_first_line = text.count("\n", 0, bstart) + 1
        for abs_no, line in _body_lines_no_comments(body, body_first_line):
            if WAIVER_RE.search(line):
                continue
            masked = _mask_literals(line)
            if this_call_re.search(masked) or bare_call_re.search(masked):
                out.append(Violation(
                    file=rel_path,
                    function=(f"{cls}::{name}" if cls else name),
                    def_line_no=def_line_no,
                    call_line_no=abs_no,
                    call_line=line.strip(),
                ))
                break  # one report per function is enough
    return out


def run_checks() -> list[Violation]:
    allow = _load_allow_list()
    out: list[Violation] = []
    for path in _iter_scope_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        for v in scan_text(text, rel):
            unqual = v.function.split("::")[-1]
            if (rel, unqual) in allow or (rel, v.function) in allow:
                continue
            out.append(v)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #26 / F22 — no direct recursion in flight code.",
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
            "gate": "no_recursion_in_flight",
            "scope_dirs": list(SCOPE_DIRS),
            "violations": [
                {"file": v.file, "function": v.function,
                 "def_line": v.def_line_no, "call_line": v.call_line_no}
                for v in violations
            ],
        }, indent=2))
        return 0 if (not violations or args.report) else 1

    if not violations:
        print(
            f"Rule #26 (F22) no-recursion gate ✅ — no direct recursion.\n"
            f"  scope dirs: {len(SCOPE_DIRS)}\n"
            f"  files scanned: {len(_iter_scope_files())}"
        )
        return 0

    print(
        f"Rule #26 (F22) no-recursion gate — "
        f"{len(violations)} direct-recursion violation(s):\n"
    )
    for v in violations:
        print(
            f"  {v.file}:{v.call_line_no}\n"
            f"    function {v.function} (defined @ line {v.def_line_no}) "
            f"calls itself\n"
            f"    line: {v.call_line}\n"
            f"    fix : convert to iterative + an explicit fixed-capacity "
            f"stack (JSF-AV Rule 119 — no recursion in flight code)\n"
            f"    waiver: add `// allow-recursion: <reason>` + register in "
            f"docs/system/RECURSION_ALLOW_LIST.yaml\n"
        )
    if args.report:
        print(f"(--report mode: exiting 0 despite {len(violations)} "
              f"violation(s))")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
