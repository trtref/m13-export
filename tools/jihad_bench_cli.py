#!/usr/bin/env python3
"""P0.2 — CLI wrapper for JIHAD bench test suites.

Dispatches to pytest for each registered suite, normalises PYTHONPATH,
and reports pass/fail per suite when running ``--all``.

Usage
-----
::

    tools/jihad_bench_cli.py list
    tools/jihad_bench_cli.py run --test diagnostic
    tools/jihad_bench_cli.py run --all

Exit codes: 0 success, 1 test failure, 2 usage error.

@req SR-CLI-BENCH-001
"""
from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SUITES: dict[str, str] = {
    "property": "py_glue/tests/property/",
    "diagnostic": "py_glue/tests/test_diagnostic_*.py",
    "missions": "py_glue/tests/test_missions*.py",
    "source-category": "py_glue/tests/test_source_category_check.py",
    "preflight": "py_glue/tests/test_preflight_*.py",
    "fleet": "py_glue/tests/test_fleet_*.py",
    "gnc": "py_glue/tests/test_gnc_*.py",
    "parity": "py_glue/tests/test_*_parity*.py",
}

_COL_NAME = 20
_COL_PATH = 50


def _resolve_paths(pattern: str) -> list[str]:
    """Expand a suite pattern relative to REPO_ROOT and return matches."""
    full = str(REPO_ROOT / pattern)
    if full.endswith("/"):
        return [full] if Path(full).is_dir() else []
    return sorted(glob.glob(full))


def _pytest_env() -> dict[str, str]:
    env = os.environ.copy()
    py_path = str(REPO_ROOT / "py_glue")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{py_path}:{existing}" if existing else py_path
    return env


def _run_suite(name: str, pattern: str, *, verbose: bool = True) -> int:
    """Run a single suite via pytest. Returns the process exit code."""
    paths = _resolve_paths(pattern)
    if not paths:
        print(f"ERROR: suite '{name}' pattern '{pattern}' matched no files",
              file=sys.stderr)
        return 2

    cmd = [
        sys.executable, "-m", "pytest",
        *paths,
        "-v", "--tb=short",
    ]
    result = subprocess.run(cmd, cwd=str(REPO_ROOT), env=_pytest_env())
    return result.returncode


def cmd_list(args: argparse.Namespace) -> int:
    """Print the suite registry as a table."""
    hdr_name = "Suite".ljust(_COL_NAME)
    hdr_path = "Pattern".ljust(_COL_PATH)
    hdr_count = "Files"
    print(f"  {hdr_name} {hdr_path} {hdr_count}")
    print(f"  {'─' * _COL_NAME} {'─' * _COL_PATH} {'─' * 5}")
    for name, pattern in sorted(SUITES.items()):
        count = len(_resolve_paths(pattern))
        print(f"  {name.ljust(_COL_NAME)} {pattern.ljust(_COL_PATH)} {count}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Run one or all test suites."""
    if args.test:
        name = args.test
        if name not in SUITES:
            available = ", ".join(sorted(SUITES))
            print(f"ERROR: unknown suite '{name}'. "
                  f"Available: {available}", file=sys.stderr)
            return 2
        return _run_suite(name, SUITES[name])

    if args.all:
        results: dict[str, int] = {}
        for name, pattern in sorted(SUITES.items()):
            print(f"\n{'═' * 60}")
            print(f"  Suite: {name}")
            print(f"{'═' * 60}")
            rc = _run_suite(name, pattern)
            results[name] = rc

        print(f"\n{'═' * 60}")
        print("  Summary")
        print(f"{'═' * 60}")
        for name, rc in sorted(results.items()):
            status = "PASS" if rc == 0 else f"FAIL (exit {rc})"
            print(f"  {name.ljust(_COL_NAME)} {status}")

        failed = sum(1 for rc in results.values() if rc != 0)
        total = len(results)
        print(f"\n  {total - failed}/{total} suites passed.")
        return 1 if failed else 0

    print("ERROR: run requires --test <name> or --all", file=sys.stderr)
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jihad-bench",
        description="CLI wrapper for JIHAD bench test suites.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            examples:
              jihad-bench list
              jihad-bench run --test diagnostic
              jihad-bench run --all
        """),
    )
    sub = parser.add_subparsers(dest="command")

    p_list = sub.add_parser("list", help="list available test suites")
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser("run", help="run test suite(s)")
    grp = p_run.add_mutually_exclusive_group()
    grp.add_argument("--test", metavar="NAME", help="suite name to run")
    grp.add_argument("--all", action="store_true", help="run all suites")
    p_run.set_defaults(func=cmd_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help(sys.stderr)
        return 2

    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
