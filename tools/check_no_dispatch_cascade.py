#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check_no_dispatch_cascade.py — J-R7.13.2 CI gate.

Locks the AGENTS.md Rule #24 (Extensibility — Open-Closed Principle) refactor
that landed in J-R7.13.2 (2026-06-02). Before the refactor,
`py_glue/m13_py/server/gnc_factories.py` carried ~32 `if g == "...": ...
elif g == "...": ...` dispatch branches across 4 factory functions
(`build_navigation_backend`, `build_guidance_backend`, `build_autopilot_
backend`, `build_allocator_backend`), even though the C++ side already had a
`jihad::gnc::registry` whose header literally says:

    Rule #3 (Pluginization): NO hardcoded if-else for algorithm selection.
    All discovery flows through this registry.

J-R7.13.2 converted each cascade to a `_<KIND>_TABLE: dict[str, Any]` +
`factory = _TABLE.get(name); if factory is None: raise ValueError(...)`
lookup-table pattern. This gate is the regression lock: any future edit
that reintroduces the if-else cascade pattern (the classic "F20 hidden
extensibility debt" smell from AGENTS.md §1) fails CI here.

The gate scans the 4 `build_*_backend` functions for the regression
patterns and counts:

  * Forbidden:  `if <name> == "..."` followed by `elif <name> == "..."`
                (any 2+ chain on the same dispatch variable is the F20
                signature; a single `if ==` is fine — it's the CHAIN
                that proves cascade-style dispatch)
  * Forbidden:  Long if-elif sequences on `name`/`g`/`c`/`n`/`a` (the
                conventional dispatch variable names used in this file)
  * Allowed:    `_<KIND>_TABLE: dict[str, Any] = {...}` lookup tables
  * Allowed:    Single `if name == "..."` for handling a one-off case
                (e.g. raising for "adaptive" — that's not dispatch)
  * Allowed:    `if g.startswith("...")` / `if name in {"a", "b"}` /
                other non-equality dispatches (different smell, not F20)

Exits 0 on PASS, 1 on FAIL. PASS prints a one-line summary. FAIL prints
the leaked cascade locations + a pointer to the lookup-table pattern.

Usage:
    python3 tools/check_no_dispatch_cascade.py

@req SR-R7.13.2-CASCADE-LOCK-001
"""
from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass, field
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
SCOPE_FILE = REPO_ROOT / "py_glue" / "m13_py" / "server" / "gnc_factories.py"

# The 4 factory functions the J-R7.13.2 refactor targeted. Any cascade
# regression inside these scopes fails the gate. (Functions outside this
# set may legitimately use if-elif chains for control flow that is NOT
# algorithm dispatch — e.g. parameter validation, error path branching.)
FACTORY_FUNCTIONS: frozenset[str] = frozenset({
    "build_navigation_backend",
    "build_guidance_backend",
    "build_autopilot_backend",
    "build_allocator_backend",
})

# Names typically used as the dispatch discriminator (one-letter lowercase
# alias of the `name: str` parameter, set near the top of each factory:
# `g = (name or "...").lower()`, `c = (name or "...").lower()`, etc.).
DISPATCH_VAR_NAMES: frozenset[str] = frozenset({
    "name", "g", "c", "n", "a", "kind", "id_",
})

# Threshold — a chain of 2+ if-elif comparisons on a dispatch variable is
# the F20 signature. A single `if name == "...": raise ...` is fine (it's
# handling a one-off, not dispatching across N algorithm types).
CASCADE_MIN_CHAIN_LENGTH: int = 2


@dataclass
class CascadeLeak:
    function: str
    lineno: int
    dispatch_var: str
    chain_length: int
    branches: list[str] = field(default_factory=list)


@dataclass
class GateResult:
    passed: bool
    scanned_file: Path
    functions_visited: list[str] = field(default_factory=list)
    lookup_tables_found: list[tuple[str, int]] = field(default_factory=list)
    leaks: list[CascadeLeak] = field(default_factory=list)


def _is_string_equality_compare(node: ast.Compare) -> tuple[str | None, str | None]:
    """If `node` is `<Name> == "<str>"`, return (Name.id, str-value).
    Otherwise return (None, None). Only matches the simple form — not
    `name.lower() == "..."` or any other expression.
    """
    if (len(node.ops) == 1
            and isinstance(node.ops[0], ast.Eq)
            and isinstance(node.left, ast.Name)
            and len(node.comparators) == 1
            and isinstance(node.comparators[0], ast.Constant)
            and isinstance(node.comparators[0].value, str)):
        return (node.left.id, str(node.comparators[0].value))
    return (None, None)


def _count_dispatch_chain(if_node: ast.If) -> tuple[str | None, int, list[str]]:
    """Walk an `if/elif` chain. Return (dispatch_var, chain_length, branches)
    when EVERY top-level `if`/`elif` test in the chain is a simple
    `dispatch_var == "<str>"` against the SAME `dispatch_var`. Otherwise
    return (None, 0, []) — the chain is not a cascade.
    """
    chain_var: str | None = None
    branches: list[str] = []
    cur: ast.If | None = if_node

    while isinstance(cur, ast.If):
        test = cur.test
        if not isinstance(test, ast.Compare):
            return (None, 0, [])
        var, lit = _is_string_equality_compare(test)
        if var is None or lit is None:
            return (None, 0, [])
        if chain_var is None:
            chain_var = var
        elif chain_var != var:
            return (None, 0, [])
        branches.append(lit)
        # Walk into the elif (orelse with single If) — but only if it
        # is structured as `elif` (single-If orelse), not a free `else:
        # if ...:` block (those still parse the same in AST, the
        # distinction is purely textual).
        if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If):
            cur = cur.orelse[0]
        else:
            break

    return (chain_var, len(branches), branches)


def scan_function(func: ast.FunctionDef) -> tuple[list[CascadeLeak], int]:
    """Scan `func` for cascade-style dispatch + lookup-table dispatch.
    Returns (cascade_leaks, lookup_tables_found_count). A function with
    zero cascades + at least one lookup table satisfies J-R7.13.2.
    """
    leaks: list[CascadeLeak] = []
    lookup_tables_count = 0

    # Find all top-level If chains via ast.walk + filter to the ones whose
    # parent is the function body (not nested inside a closure or list comp).
    # We use a recursive walk that skips into FunctionDef bodies (so closures
    # inside the factory still get scanned).
    for node in ast.walk(func):
        if isinstance(node, ast.If):
            # An `elif` cascade shows up as a chain of nested If nodes
            # in the orelse. We only count the TOP of each chain so we
            # don't double-count: detect-top by checking if this If is
            # the orelse of another If (= it's an elif, skip).
            #
            # ast doesn't carry parent links by default — instead we
            # detect "this is the top of a chain" by checking the chain
            # length: if walking from `node` produces a chain ≥ MIN, we
            # report it. Duplicate reports are filtered by lineno.
            var, length, branches = _count_dispatch_chain(node)
            if (var is not None
                    and var in DISPATCH_VAR_NAMES
                    and length >= CASCADE_MIN_CHAIN_LENGTH):
                # Skip if we already reported a chain that starts ABOVE
                # this lineno + covers it (= this is the orelse of an
                # earlier chain).
                already_covered = any(
                    leak.lineno < node.lineno
                    and node.lineno
                    <= leak.lineno + leak.chain_length * 5  # rough
                    for leak in leaks
                )
                if not already_covered:
                    leaks.append(CascadeLeak(
                        function=func.name,
                        lineno=node.lineno,
                        dispatch_var=var,
                        chain_length=length,
                        branches=branches,
                    ))
        # Detect `_FOO_TABLE: dict[str, Any] = {...}` — the J-R7.13.2
        # lookup-table pattern. Both AnnAssign (typed) and Assign (untyped)
        # forms count. We require the variable name to END WITH "_TABLE"
        # (matches the convention used throughout the refactor).
        if isinstance(node, ast.AnnAssign):
            targets = [node.target] if isinstance(node.target, ast.Name) else []
        elif isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
        else:
            continue
        for t in targets:
            if t.id.endswith("_TABLE"):
                lookup_tables_count += 1

    return leaks, lookup_tables_count


def check_gate() -> GateResult:
    src = SCOPE_FILE.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(SCOPE_FILE))

    result = GateResult(passed=True, scanned_file=SCOPE_FILE)

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in FACTORY_FUNCTIONS:
            result.functions_visited.append(node.name)
            leaks, lookups = scan_function(node)
            result.leaks.extend(leaks)
            for _ in range(lookups):
                result.lookup_tables_found.append((node.name, node.lineno))

    if result.leaks:
        result.passed = False

    # Sanity: every targeted function MUST have at least one lookup table.
    # If the refactor was reverted entirely, the cascade leak check would
    # already fire — but if someone DELETED the table without putting
    # anything back (or moved to a totally different pattern), this catches
    # it.
    funcs_with_tables = {f for f, _ in result.lookup_tables_found}
    funcs_without_tables = set(result.functions_visited) - funcs_with_tables
    if funcs_without_tables:
        # Demote this to a soft check by appending an "implicit leak" for
        # each missing function — keeps the gate fail-loud while the
        # error message stays informative.
        for fn in funcs_without_tables:
            result.leaks.append(CascadeLeak(
                function=fn,
                lineno=0,
                dispatch_var="(missing _TABLE)",
                chain_length=0,
                branches=[
                    "no `_<KIND>_TABLE: dict[str, Any] = {...}` lookup "
                    "table found in the function body — J-R7.13.2 pattern "
                    "lost"
                ],
            ))
        result.passed = False

    return result


def print_report(result: GateResult) -> None:
    print("=" * 72)
    print("J-R7.13.2 CI gate: no dispatch cascade in gnc_factories.py")
    print("=" * 72)
    print(f"Scope file : {result.scanned_file}")
    print(f"Functions  : {len(result.functions_visited)} visited "
          f"({', '.join(sorted(result.functions_visited))})")
    print(f"Tables     : {len(result.lookup_tables_found)} `_<KIND>_TABLE` "
          "lookups found")
    print(f"Cascades   : {len(result.leaks)} regression(s)")
    print()

    if result.leaks:
        print("FAIL — cascade-style dispatch pattern reintroduced:")
        print()
        for leak in result.leaks:
            print(f"  ✗ {leak.function} (line {leak.lineno}): "
                  f"chain on `{leak.dispatch_var}` of length {leak.chain_length}")
            for branch in leak.branches:
                print(f"      - {branch}")
        print()
        print("Replace with the J-R7.13.2 lookup-table pattern:")
        print("    _MY_TABLE: dict[str, Any] = {")
        print("        \"foo\": lambda: build_foo(),")
        print("        \"bar\": lambda: build_bar(),")
        print("    }")
        print("    factory = _MY_TABLE.get(name)")
        print("    if factory is None:")
        print("        raise ValueError(f\"Unknown ...: {name}. \"")
        print("                         f\"Supported: {', '.join(_MY_TABLE)}\")")
        print("    return factory()")
        print()
        print("See AGENTS.md §1 Rule #24 (Extensibility) + F20 fault class.")

    print("=" * 72)
    print("RESULT:", "PASS" if result.passed else "FAIL")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n", maxsplit=1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.parse_args()

    if not SCOPE_FILE.is_file():
        print(f"ERROR: scope file missing: {SCOPE_FILE}", file=sys.stderr)
        return 2

    result = check_gate()
    print_report(result)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
