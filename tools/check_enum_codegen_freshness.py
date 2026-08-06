#!/usr/bin/env python3
"""Rule #52 — Enum codegen freshness CI gate.

Re-runs every registered C++ enum generator with `--check` and exits 1
on any drift. The registry of C++-sourced enums lives in
`docs/system/ENUM_CODEGEN_REGISTRY.yaml`; each entry whose generator
is `tools/cpp_enum_codegen.py` is exercised here.

This is the converse of `tools/cpp_enum_codegen.py`:
  * Generator (`cpp_enum_codegen.py`)  emits the TS + Python mirrors
  * Freshness gate (this file)         asserts the on-disk mirrors
                                       match what the generator would
                                       emit RIGHT NOW from the C++ source

Pre-fix the registry tracked the C++ FlightPhase as `pending_codegen`
but nothing in CI ran the generator — a developer could merge a new
C++ enum value without regenerating the TS mirror, and the operator
phase indicator would silently fall back to "coast" again (the exact
D2 founding defect this rule was created to prevent).

Usage::

    # Local: regenerate if drift exists.
    python3 tools/check_enum_codegen_freshness.py --autofix

    # CI: assert + exit 1 on any drift.
    python3 tools/check_enum_codegen_freshness.py

The YAML-based codegen (`tools/enum_codegen.py`, for enums whose SoT
is `shared/schemas/enums/*.yaml`) is NOT exercised here — those carry
no C++ dependency. The matching gate for that pipeline already exists
as `python3 tools/enum_codegen.py --check`.

@req SR-DSN-ENUM-CODEGEN-FRESHNESS-001 Rule #52
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Registered C++ enum generators. Today only `cpp_enum_codegen.py` lives
# here; if Rule #52 adds more C++ enum generators (separation_mode,
# availability_status — both currently `pending_codegen` in the
# ENUM_CODEGEN_REGISTRY.yaml), append them to this list.
CPP_ENUM_GENERATORS = [
    "tools/cpp_enum_codegen.py",
]


def run_generator(rel: str, *, check_only: bool) -> int:
    """Spawn the generator with or without `--check`."""
    cmd = [sys.executable, str(REPO_ROOT / rel)]
    if check_only:
        cmd.append("--check")
    rc = subprocess.call(cmd)
    return rc


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--autofix",
        action="store_true",
        help="Regenerate the mirrors in place (default: check-only).",
    )
    args = p.parse_args()

    failures: list[str] = []
    for gen in CPP_ENUM_GENERATORS:
        print(f"==> {gen} {'(autofix)' if args.autofix else '(--check)'}")
        rc = run_generator(gen, check_only=not args.autofix)
        if rc != 0:
            failures.append(gen)

    if failures and not args.autofix:
        print("\nDRIFT detected. Regenerate with:")
        for gen in failures:
            print(f"  python3 {gen}")
        print("\nOr in this gate: python3 tools/check_enum_codegen_freshness.py --autofix")
        return 1

    if failures and args.autofix:
        print("\nAutofix applied. Re-run the gate without --autofix to confirm.")
        return 1

    print("\nAll C++ enum mirrors are up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
