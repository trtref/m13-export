#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check_no_dare_in_flight_binary.py — J-R7.3.4b CI gate.

Run `nm` on `libjihad_core_flight.a` (the flight library produced by the
Rule #6 source-set split in `core_cpp/CMakeLists.txt`) and assert the
machine-enforced boundary between flight code and design tools:

  Required in flight (must be PRESENT):
    * jihad::gnc::LqrController::load_from_table  — signed gain-table path

  FORBIDDEN in flight (must be ABSENT — present means a regression):
    * jihad::math::try_solve_dare      — offline DARE iteration kernel
    * jihad::math::dare_status_name    — belongs to the offline kernel TU
    * jihad::math::solve_dare          — throwing wrapper (lives in dare_throwing.cpp)
    * jihad::gnc::LqrController::try_from_params  — calls try_solve_dare
    * jihad::gnc::LqrController::LqrController(LqrControllerParams)
                                       — throwing ctor (lives in lqr_controller_design.cpp)
    * jihad::gnc::LqrController::recompute_gain  — calls solve_dare
    * jihad::gnc::HInfControllerParams::make_lqg_default
                                       — calls design_lqg_ltr → solve_dare
                                         (lives in h_infinity_controller_design.cpp)
    * jihad::design::design_lqg_ltr   — LTR design tool (lives in ltr_recovery.cpp)

Why this gate exists: AGENTS.md Rule #6 (Source-Set Classification) requires
flight binaries to exclude all `design_only` translation units. The throwing
DARE is an unbounded offline synthesis procedure. `noexcept` only changes
error transport; it does not make the iteration/eigen work flight-safe. This
gate locks the complete source-set boundary at the binary level.

Output: prints a structured PASS/FAIL summary. Exits 0 on PASS, 1 on FAIL.

Usage:
    python3 tools/check_no_dare_in_flight_binary.py
        [--lib PATH] [--nm BIN] [--verbose]

  --lib       path to the flight static library (default: auto-discover
              the most recent build via Glob)
  --nm        nm binary name (default: 'nm'; use 'arm-none-eabi-nm' for the
              ARM canary library)
  --verbose   print the full symbol table that was matched

@req SR-FLIGHT-SPLIT-001 — J-R7.3.4b
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path


# ---------------------------------------------------------------------------
# Symbol allow-list / blocklist contract.
#
# The match uses substring containment on the *demangled* symbol name (we
# invoke `nm -C` to get C++ names). Substring is intentional — it tolerates
# the compiler's noise around template / inline / vague-linkage variants.
# ---------------------------------------------------------------------------
ALLOWED_PRESENT_FLIGHT: list[str] = [
    "jihad::gnc::LqrController::load_from_table",
]

FORBIDDEN_IN_FLIGHT: list[str] = [
    "jihad::math::try_solve_dare",
    "jihad::math::dare_status_name",
    "jihad::math::solve_dare(",
    "jihad::gnc::LqrController::try_from_params",
    "jihad::gnc::LqrController::LqrController(jihad::gnc::LqrControllerParams)",
    "jihad::gnc::LqrController::recompute_gain",
    "jihad::gnc::HInfControllerParams::make_lqg_default",
    "jihad::design::design_lqg_ltr",
]


@dataclass
class GateResult:
    passed: bool
    library_path: Path
    nm_binary: str
    symbol_count: int
    allowed_found: list[str] = field(default_factory=list)
    allowed_missing: list[str] = field(default_factory=list)
    forbidden_leaked: list[tuple[str, list[str]]] = field(default_factory=list)


def discover_flight_library() -> Path:
    """Locate `libjihad_core_flight.a` in the most-recent core_cpp build."""
    repo_root = Path(__file__).resolve().parent.parent
    candidates = sorted(
        repo_root.glob("core_cpp/build*/libjihad_core_flight.a"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(
            "libjihad_core_flight.a not found under core_cpp/build*/. "
            "Run a build first: cd core_cpp && cmake --build build -j"
        )
    return candidates[0]


def dump_symbols(lib: Path, nm_bin: str) -> list[str]:
    """Return all demangled symbol names from `lib` using `nm`."""
    if shutil.which(nm_bin) is None:
        raise RuntimeError(
            f"`{nm_bin}` not found on PATH. Install binutils (provides nm) "
            "or pass --nm with the correct path."
        )
    # `-C` demangles C++, `--defined-only` skips undefined references that
    # the static library doesn't actually contain.
    res = subprocess.run(
        [nm_bin, "-C", "--defined-only", str(lib)],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"nm failed on {lib}: exit={res.returncode}\nstderr={res.stderr}"
        )
    # nm output format:   <addr> <type> <symbol>
    # We only want the symbol column. Skip blank lines + archive headers.
    symbols: list[str] = []
    for line in res.stdout.splitlines():
        # Archive headers look like "foo.cpp.o:" — skip them.
        if not line or line.endswith(":"):
            continue
        parts = line.split(maxsplit=2)
        if len(parts) < 2:
            continue
        # If the line has 3 columns (addr + type + symbol) take the 3rd.
        # If 2 (type + symbol — undefined entries on some platforms) take the 2nd.
        symbols.append(parts[-1])
    return symbols


def check_gate(lib: Path, nm_bin: str) -> GateResult:
    syms = dump_symbols(lib, nm_bin)
    result = GateResult(
        passed=True,
        library_path=lib,
        nm_binary=nm_bin,
        symbol_count=len(syms),
    )

    # Pass 1 — every ALLOWED_PRESENT_FLIGHT entry MUST appear at least once.
    for pattern in ALLOWED_PRESENT_FLIGHT:
        if any(pattern in s for s in syms):
            result.allowed_found.append(pattern)
        else:
            result.allowed_missing.append(pattern)
            result.passed = False

    # Pass 2 — every FORBIDDEN_IN_FLIGHT entry MUST NOT appear.
    for pattern in FORBIDDEN_IN_FLIGHT:
        leaks = [s for s in syms if pattern in s]
        if leaks:
            result.forbidden_leaked.append((pattern, leaks))
            result.passed = False

    return result


def print_report(result: GateResult, *, verbose: bool) -> None:
    print("=" * 72)
    print("Rule #6 CI gate: no DARE solver in jihad_core_flight")
    print("=" * 72)
    print(f"Library : {result.library_path}")
    print(f"nm bin  : {result.nm_binary}")
    print(f"Symbols : {result.symbol_count} defined")
    print()

    print("Allowed (must be PRESENT in flight):")
    for pat in ALLOWED_PRESENT_FLIGHT:
        marker = "✓" if pat in result.allowed_found else "✗"
        print(f"  {marker} {pat}")
    print()

    print("Forbidden (must be ABSENT from flight):")
    for pat in FORBIDDEN_IN_FLIGHT:
        leaked = [l for p, ls in result.forbidden_leaked
                  if p == pat for l in ls]
        marker = "✗ LEAK" if leaked else "✓"
        print(f"  {marker} {pat}")
        if verbose and leaked:
            for sym in leaked:
                print(f"         leak: {sym}")
    print()

    if result.allowed_missing:
        print("FAIL — flight library is missing required noexcept symbols:")
        for pat in result.allowed_missing:
            print(f"  - {pat}")
        print()

    if result.forbidden_leaked:
        print("FAIL — flight library contains forbidden design symbols:")
        print("  These were supposed to live in `jihad_core_design` only.")
        print("  J-R7.3.4b split moved them; if any reappears in flight, a")
        print("  later edit re-introduced the backdoor. See AGENTS.md §1")
        print("  Rule #6 (Source-Set Classification).")
        for pat, leaks in result.forbidden_leaked:
            print(f"  - {pat}:")
            for sym in leaks[:5]:  # cap at 5 to keep output readable
                print(f"      {sym}")
            if len(leaks) > 5:
                print(f"      … and {len(leaks) - 5} more leak(s)")

    print("=" * 72)
    print("RESULT:", "PASS" if result.passed else "FAIL")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n", maxsplit=1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--lib",
        type=Path,
        default=None,
        help="Path to libjihad_core_flight.a (default: auto-discover).",
    )
    parser.add_argument(
        "--nm",
        default="nm",
        help="nm binary (default: 'nm'; use arm-none-eabi-nm for the ARM canary).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print the leaked symbol names verbatim.",
    )
    args = parser.parse_args()

    try:
        lib = args.lib if args.lib else discover_flight_library()
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    try:
        result = check_gate(lib, args.nm)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print_report(result, verbose=args.verbose)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
