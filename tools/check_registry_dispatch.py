#!/usr/bin/env python3
"""check_registry_dispatch.py — Rule #24 / J-R7.13.1 CI gate.

Bans if-else cascades (≥ threshold branches) on string IDs in factory
modules where a registry or lookup-table pattern should be used instead.

The J-R7.13.2 refactor replaced 35 if-else branches in gnc_factories.py
with 4 lookup tables. This gate prevents regression — any new if-chain
on a string comparison ≥ THRESHOLD branches is rejected.

Detection (AST-based):
    Walks every function in the scoped files. For each function, counts
    chained ``if <var> == <string>: ... elif <var> == <string>:`` blocks.
    A chain of ≥ THRESHOLD such comparisons is flagged.

    The tool does NOT flag:
      * if-chains on non-string comparisons (enums, booleans, ints)
      * if-chains < THRESHOLD branches (small dispatchers are OK)
      * dict/table lookups (the desired pattern)
      * functions listed in the allow-list

Exit codes:
    0   no offending cascades found.
    1   one or more cascades discovered.
    2   usage error.

Usage:
    python3 tools/check_registry_dispatch.py
    python3 tools/check_registry_dispatch.py --threshold 3
    python3 tools/check_registry_dispatch.py --report
"""
from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence

THRESHOLD_DEFAULT = 4

_DEFAULT_SCOPE: Sequence[str] = (
    "py_glue/m13_py/server",
)

_EXCLUDE_PATH_HINTS = (
    "/tests/",
    "/__pycache__/",
    "/test_",
    "conftest.py",
)

_ALLOW_FUNCTIONS = frozenset({
    # Closed workflow/state-machine decisions, keyed by BOTH path and function
    # so a same-named factory elsewhere cannot inherit an accidental waiver.
    ("py_glue/m13_py/server/compliance.py", "_block_status"),
    ("py_glue/m13_py/server/flight_state.py", "transition"),
    ("py_glue/m13_py/server/foxglove_compat.py", "check_archive"),
    ("py_glue/m13_py/server/manufacturing_traveler.py", "_rollup_unit"),
    ("py_glue/m13_py/server/mcap_archive.py", "_summarise_finalized"),
})


@dataclass(frozen=True)
class Hit:
    path: Path
    lineno: int
    function: str
    chain_length: int
    var_name: str


def _count_string_if_chain(node: ast.If) -> tuple[int, str]:
    """Count consecutive if/elif branches that compare the SAME variable
    to a string literal. Returns (count, variable_name)."""
    count = 0
    var_name = ""

    current: Optional[ast.AST] = node
    while current is not None and isinstance(current, ast.If):
        test = current.test
        matched_var = _extract_string_compare_var(test)
        if matched_var is None:
            break
        if var_name and matched_var != var_name:
            break
        var_name = matched_var
        count += 1

        orelse = current.orelse
        if len(orelse) == 1 and isinstance(orelse[0], ast.If):
            current = orelse[0]
        else:
            break

    return count, var_name


def _count_sibling_string_ifs(stmts: list[ast.stmt]) -> list[tuple[int, int, str]]:
    """Scan a statement list for runs of consecutive ``if <var> == <str>:``
    statements (separate if's, not elif). Returns list of
    (start_line, count, var_name) for each run ≥ 2."""
    runs: list[tuple[int, int, str]] = []
    i = 0
    while i < len(stmts):
        stmt = stmts[i]
        if not isinstance(stmt, ast.If):
            i += 1
            continue
        var = _extract_string_compare_var(stmt.test)
        if var is None:
            i += 1
            continue
        run_start = stmt.lineno
        run_len = 1
        j = i + 1
        while j < len(stmts):
            nxt = stmts[j]
            if not isinstance(nxt, ast.If):
                break
            nxt_var = _extract_string_compare_var(nxt.test)
            if nxt_var != var:
                break
            run_len += 1
            j += 1
        if run_len >= 2:
            runs.append((run_start, run_len, var))
        i = j
    return runs


def _extract_string_compare_var(test: ast.expr) -> Optional[str]:
    """If ``test`` is ``<var> == <string>`` or ``<var> in (<strings>)``,
    return the variable name. Otherwise return None."""
    if isinstance(test, ast.Compare):
        if len(test.ops) != 1 or len(test.comparators) != 1:
            return None
        operator = test.ops[0]
        comp = test.comparators[0]
        if isinstance(operator, ast.Eq):
            if isinstance(comp, ast.Constant) and isinstance(comp.value, str):
                return ast.unparse(test.left)
            if (
                isinstance(test.left, ast.Constant)
                and isinstance(test.left.value, str)
            ):
                return ast.unparse(comp)
        if isinstance(operator, ast.In) and isinstance(
            comp, (ast.Tuple, ast.List, ast.Set)
        ):
            if comp.elts and all(
                isinstance(item, ast.Constant) and isinstance(item.value, str)
                for item in comp.elts
            ):
                return ast.unparse(test.left)
    return None


def _scan_file(path: Path, threshold: int) -> List[Hit]:
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []

    hits: List[Hit] = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        normalized_path = path.as_posix()
        if any(
            normalized_path.endswith(allowed_path)
            and node.name == allowed_function
            for allowed_path, allowed_function in _ALLOW_FUNCTIONS
        ):
            continue

        # Detect if/elif chains.
        for child in ast.walk(node):
            if not isinstance(child, ast.If):
                continue
            chain_len, var_name = _count_string_if_chain(child)
            if chain_len >= threshold:
                hits.append(Hit(
                    path=path,
                    lineno=child.lineno,
                    function=node.name,
                    chain_length=chain_len,
                    var_name=var_name,
                ))

        # Detect consecutive separate if-statements (the gnc_factories pattern).
        for run_line, run_len, var_name in _count_sibling_string_ifs(node.body):
            if run_len >= threshold:
                hits.append(Hit(
                    path=path,
                    lineno=run_line,
                    function=node.name,
                    chain_length=run_len,
                    var_name=var_name,
                ))

    return hits


def _is_excluded(path: Path, repo_root: Path) -> bool:
    rel = "/" + str(path.relative_to(repo_root)) + "/"
    return any(hint in rel for hint in _EXCLUDE_PATH_HINTS)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--threshold", type=int, default=THRESHOLD_DEFAULT,
        help=f"Minimum chain length to flag (default: {THRESHOLD_DEFAULT}).",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Print all hits and exit 0 (audit mode).",
    )
    parser.add_argument(
        "--repo-root", type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args(argv)

    all_hits: List[Hit] = []
    for scope in _DEFAULT_SCOPE:
        base = args.repo_root / scope
        if not base.is_dir():
            continue
        for py in sorted(base.rglob("*.py")):
            if _is_excluded(py, args.repo_root):
                continue
            all_hits.extend(_scan_file(py, args.threshold))

    if not all_hits:
        print(
            f"OK: no if-else cascades ≥ {args.threshold} branches on string IDs "
            f"in {', '.join(_DEFAULT_SCOPE)}"
        )
        return 0

    out = sys.stdout if args.report else sys.stderr
    label = "REPORT" if args.report else "FAIL"
    print(f"{label}: Rule #24 — {len(all_hits)} if-else cascade(s) found:", file=out)
    print(
        f"      Use a lookup table or registry.create() instead of if-else dispatch.",
        file=out,
    )
    print("", file=out)
    for hit in all_hits:
        rel = hit.path.relative_to(args.repo_root)
        print(
            f"  {rel}:{hit.lineno}  {hit.function}()  "
            f"{hit.chain_length} branches on `{hit.var_name}`",
            file=out,
        )
    print("", file=out)

    if args.report:
        print(f"REPORT: {len(all_hits)} hit(s) — non-fatal audit mode.")
        return 0

    print(
        f"      Found {len(all_hits)} cascade(s) ≥ {args.threshold} branches.",
        file=out,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
