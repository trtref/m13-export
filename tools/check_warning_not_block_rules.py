#!/usr/bin/env python3
"""check_warning_not_block_rules.py — Rule #13 + Rule #18/#32 / J-R7.34.10 CI gate.

Prevents regression of the J-R7.34.5 Sandbox Mode reframing: Rule #18
(vehicle-controller physics compatibility) and Rule #32 (physical
envelope) violations MUST flow through ``RunResponse.warnings[]`` on the
REST run path (``/api/runs``). HTTP 422 is reserved for the explicit
strict-mode opt-in (``RunRequest.strict_physics_check=True``), which is
centralised in ``_warnings.maybe_raise_on_strict``.

What this gate enforces
-----------------------
For each file in SCOPE, every ``raise HTTPException(422, ...)`` line is
classified:

  * Inside a function named ``maybe_raise_on_strict``  → ALLOWED
    (the cert-pipeline strict-mode escalator, by design).
  * Carrying an inline waiver comment
    ``# allowed-by-rule-18-strict-mode`` (or ``-32-``) in the ±2 line
    window around the raise                                → ALLOWED.
  * Otherwise                                              → VIOLATION.

The heuristic is deliberately tight: every file in SCOPE is dedicated to
physics-compatibility validation. Adding a new 422 here means we're
re-introducing the blocking-422 anti-pattern the Sandbox Mode plan
reframed. If a legitimate non-Rule-18/32 422 needs to live in these
files (a schema 422, an authentication 422), use the inline waiver
comment — the gate will respect it.

Scope rationale
---------------
* ``_physics_compat.py``  — owns ``PhysicsIncompatibleError`` (a
  ``ValueError``, not an ``HTTPException``). Any 422 here would mean a
  contributor migrated the policy back into the validator instead of
  leaving it in ``_warnings.py``.
* ``_warnings.py``        — owns the warning collector + the explicit
  strict-mode raise. Any 422 outside ``maybe_raise_on_strict`` would be
  a regression of the reframing.
* ``gnc_factories.py``    — algorithm-selection layer; 422s here would
  mean we're rejecting valid combos at the factory rather than letting
  the warning collector advise.

``app.py::run_sim`` is OUT of scope because the REST handler legitimately
raises 422 for unrelated ``ValueError`` failures from sub-factories
(RCS, propulsion, GNC). Scoping by function inside that ~500-line file
would require AST machinery the simpler grep can't do reliably. The WS
``/ws/telemetry`` handler is also out of scope — it preserves the legacy
raise behaviour by design (the WS protocol has no warnings channel; see
``app.py::telemetry``).

Exit codes
----------
  0 — no Rule #18/#32 blocking 422s found in the scope.
  1 — one or more violations.
  2 — usage error.

Usage
-----
    python3 tools/check_warning_not_block_rules.py             # default check
    python3 tools/check_warning_not_block_rules.py --json      # machine output
    python3 tools/check_warning_not_block_rules.py --report    # list hits, never fail

@req SR-DSN-SANDBOX-WARN-004 SR-DSN-SANDBOX-STRICT-009 Rule #13 Rule #14 Rule #29
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent

SCOPE: Tuple[Path, ...] = (
    REPO / "py_glue" / "m13_py" / "server" / "_physics_compat.py",
    REPO / "py_glue" / "m13_py" / "server" / "_warnings.py",
    REPO / "py_glue" / "m13_py" / "server" / "gnc_factories.py",
)

# Function names that are allowed to raise 422 inside the scope files.
ALLOWED_FUNCTIONS = frozenset({
    "maybe_raise_on_strict",  # The explicit strict-mode escalator.
})

# Inline comment markers that whitelist a single raise site. Must appear
# on the ``raise`` line itself OR within ±2 lines (covers multi-line
# ``raise HTTPException(...)`` blocks where the comment lives on the
# closing paren).
ALLOW_COMMENT_RE = re.compile(
    r"#\s*allowed-by-rule-(?:18|32)-strict-mode"
)

# What counts as a Rule-#18/#32-style 422.
# Pattern matches `raise HTTPException(422...` and `raise HTTPException(status_code=422...`.
RAISE_422_RE = re.compile(
    r"raise\s+HTTPException\s*\(\s*(?:status_code\s*=\s*)?422"
)


def _rel(path: Path) -> str:
    """Format ``path`` relative to REPO when possible, else absolute.

    Synthetic tmp paths in unit tests live outside REPO; the fallback
    keeps the gate's reporter usable from any cwd without crashing.
    """
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return str(path)


@dataclass(frozen=True)
class Violation:
    path: Path
    line_no: int
    line: str
    enclosing_function: Optional[str]

    def to_dict(self) -> dict:
        return {
            "path": _rel(self.path),
            "line_no": self.line_no,
            "line": self.line,
            "enclosing_function": self.enclosing_function,
        }


def _function_at_line(tree: ast.Module, line_no: int) -> Optional[str]:
    """Return the innermost ``def`` or ``async def`` name containing line_no.

    Walks the AST; multiple functions can claim the same line when they
    nest, so we return the deepest (smallest body) match.
    """
    best: Optional[ast.FunctionDef | ast.AsyncFunctionDef] = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        start = node.lineno
        end = getattr(node, "end_lineno", start)
        if start <= line_no <= end:
            if best is None:
                best = node
                continue
            best_start = best.lineno
            best_end = getattr(best, "end_lineno", best_start)
            if (end - start) < (best_end - best_start):
                best = node
    return best.name if best is not None else None


def _has_inline_waiver(lines: List[str], line_no: int) -> bool:
    """Look for the waiver comment within ±2 lines around ``line_no``."""
    lo = max(1, line_no - 2)
    hi = min(len(lines), line_no + 2)
    for i in range(lo, hi + 1):
        if ALLOW_COMMENT_RE.search(lines[i - 1]):
            return True
    return False


def check_file(path: Path) -> List[Violation]:
    """Return all unauthorised ``raise HTTPException(422)`` sites in ``path``."""
    out: List[Violation] = []
    if not path.exists():
        return out
    src = path.read_text(encoding="utf-8")
    lines = src.splitlines()
    try:
        tree = ast.parse(src, filename=str(path))
    except SyntaxError:
        # If the file is unparseable we cannot reliably classify; surface
        # this as a violation so the operator sees the broken state.
        out.append(Violation(
            path=path,
            line_no=0,
            line="<syntax error — see Python parser>",
            enclosing_function=None,
        ))
        return out

    for line_no, line in enumerate(lines, start=1):
        if not RAISE_422_RE.search(line):
            continue
        enclosing = _function_at_line(tree, line_no)
        if enclosing in ALLOWED_FUNCTIONS:
            continue
        if _has_inline_waiver(lines, line_no):
            continue
        out.append(Violation(
            path=path,
            line_no=line_no,
            line=line.rstrip(),
            enclosing_function=enclosing,
        ))
    return out


def _main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json", action="store_true",
        help="Emit JSON instead of human-readable text.",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Print violations but exit 0 (informational mode).",
    )
    args = parser.parse_args(argv)

    all_violations: List[Violation] = []
    for path in SCOPE:
        all_violations.extend(check_file(path))

    if args.json:
        payload = {
            "violation_count": len(all_violations),
            "violations": [v.to_dict() for v in all_violations],
        }
        print(json.dumps(payload, indent=2))
        return 0 if (not all_violations or args.report) else 1

    if not all_violations:
        print(
            "Rule #18/#32 reframing gate ✅ — no blocking 422s in the "
            "REST run path (scope: "
            + ", ".join(p.name for p in SCOPE)
            + ")."
        )
        return 0

    print(f"Rule #18/#32 reframing gate: {len(all_violations)} violation(s)\n")
    for v in all_violations:
        rel = _rel(v.path)
        fn = v.enclosing_function or "<module>"
        print(f"  {rel}:{v.line_no} (in {fn})")
        print(f"    {v.line}")
        print(
            "    → Use response.warnings[] + RunRequest.strict_physics_check "
            "instead of HTTP 422 (J-R7.34.5 reframing). If this is a "
            "legitimate non-Rule-18/32 422 in a physics-compat module, "
            "add `# allowed-by-rule-18-strict-mode` (or `-32-`) within "
            "±2 lines."
        )
        print()
    if args.report:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
