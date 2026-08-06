#!/usr/bin/env python3
"""J-AUH Phase 1 — every calibration write route must require a role.

CI gate #3 (PLANS/HARDWARE_AND_OPERATOR_GAPS/04_API_AUTH.md): AST-scan the
calibration flash router and fail if any ``@router.post|get|put|delete``
handler lacks a ``Depends(require_role(...))`` parameter default.

Modes:
  --check   (default) exit 1 if any route is unguarded.
  --report  advisory; always exit 0; prints the manifest.
  --json    machine-readable manifest.

Rule #59: see tools/tests/test_check_hardware_calibration_auth.py.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import List, NamedTuple

ROOT = Path(__file__).resolve().parents[1]

# The router modules whose every route must be role-guarded.
SCANNED_FILES = (
    "py_glue/m13_py/server/calibration_flash.py",
)
_HTTP_METHODS = {"post", "get", "put", "delete", "patch"}


class RouteFinding(NamedTuple):
    file: str
    function: str
    lineno: int
    http_method: str
    guarded: bool


def _is_router_route(decorator: ast.expr) -> str | None:
    """Return the HTTP method if ``decorator`` is ``@<x>.router.<method>(...)``
    or ``@router.<method>(...)``; else None."""
    if not isinstance(decorator, ast.Call):
        return None
    func = decorator.func
    if not isinstance(func, ast.Attribute):
        return None
    if func.attr.lower() not in _HTTP_METHODS:
        return None
    # The object the method is called on must be named/attr ending in "router".
    obj = func.value
    obj_name = ""
    if isinstance(obj, ast.Name):
        obj_name = obj.id
    elif isinstance(obj, ast.Attribute):
        obj_name = obj.attr
    if obj_name.endswith("router"):
        return func.attr.lower()
    return None


def _has_require_role_dependency(fn: ast.FunctionDef) -> bool:
    """True iff any parameter default is ``Depends(require_role(...))``."""
    defaults = list(fn.args.defaults) + list(fn.args.kw_defaults)
    for default in defaults:
        if default is None or not isinstance(default, ast.Call):
            continue
        # Depends(...)
        dep = default.func
        dep_name = dep.attr if isinstance(dep, ast.Attribute) else getattr(dep, "id", "")
        if dep_name != "Depends":
            continue
        for arg in default.args:
            if not isinstance(arg, ast.Call):
                continue
            inner = arg.func
            inner_name = (
                inner.attr if isinstance(inner, ast.Attribute) else getattr(inner, "id", "")
            )
            if inner_name == "require_role":
                return True
    return False


def scan_file(rel_path: str, source: str) -> List[RouteFinding]:
    """Return one RouteFinding per ``@router.<method>`` handler in ``source``."""
    tree = ast.parse(source, filename=rel_path)
    findings: List[RouteFinding] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            method = _is_router_route(dec)
            if method is None:
                continue
            findings.append(
                RouteFinding(
                    file=rel_path,
                    function=node.name,
                    lineno=node.lineno,
                    http_method=method,
                    guarded=_has_require_role_dependency(node),
                )
            )
    return findings


def scan_repo(root: Path = ROOT) -> List[RouteFinding]:
    out: List[RouteFinding] = []
    for rel in SCANNED_FILES:
        path = root / rel
        if not path.exists():
            continue
        out.extend(scan_file(rel, path.read_text(encoding="utf-8")))
    return out


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="exit 1 on unguarded route")
    g.add_argument("--report", action="store_true", help="advisory; exit 0")
    g.add_argument("--json", action="store_true", help="machine-readable manifest")
    args = ap.parse_args(argv)

    findings = scan_repo()
    unguarded = [f for f in findings if not f.guarded]

    if args.json:
        print(json.dumps({
            "total_routes": len(findings),
            "guarded": len(findings) - len(unguarded),
            "unguarded": [f._asdict() for f in unguarded],
        }, indent=2))
        return 0

    for f in findings:
        mark = "OK " if f.guarded else "MISSING require_role"
        print(f"[{mark}] {f.file}:{f.lineno} {f.http_method.upper()} {f.function}")

    if unguarded:
        print(
            f"\n[check_hardware_calibration_auth] {len(unguarded)} route(s) "
            f"without Depends(require_role(...)) (Rule #84 / J-AUH Phase 1)."
        )
        return 0 if args.report else 1

    print(
        f"\nPASS — all {len(findings)} hardware/calibration routes are "
        f"role-guarded (J-AUH Phase 1)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
