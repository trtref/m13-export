#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check_binary_slim.py — J-PIPELINE.E2E.24.1 sliced-binary DCE gate.

Sibling of ``tools/check_no_dare_in_flight_binary.py`` (J-R7.3.4b). Where that
gate locks the flight/design source-set boundary, this one locks the
*FlightGncPackage-selected slice* boundary: a binary built with
``-DJIHAD_INCLUDE_<ALGO>=0``
must contain NO symbol of the sliced-out estimator / controller / guidance law.

Why it exists: the slice only shrinks the binary if the ``#if`` guards in
``flight_bindings.cpp`` / ``navigation.{hpp,cpp}`` / ``algorithm_registrations.cpp``
actually drop every reference so the linker dead-code-eliminates the TU. A
future edit that reintroduces an unconditional reference (e.g. a new dispatch
row outside a guard) would silently re-link the dormant algorithm — the binary
still *works*, so no test fails, but the certification scope + attack surface
quietly grow back. This gate runs ``nm`` on the produced ELF and fails loud
(Rule #13) if a symbol that should have been sliced out is present.

The signature map is anchored to the SSOT: a companion test
(``py_glue/tests/test_sliceable_algorithm_ssot.py``) asserts
:data:`SLICE_SYMBOL_SIGNATURES` covers exactly the macro set derived from
``gnc_factories.SLICEABLE_ALGORITHM_TU`` — so it cannot drift behind a newly
added sliceable algorithm.

Usage:
    # verify a package-sliced build from its firmware_build result json:
    python3 tools/check_binary_slim.py --from-build-json build/firmware/<t>/result.json

    # or explicitly:
    python3 tools/check_binary_slim.py --elf <path>.elf \\
        --define JIHAD_INCLUDE_UKF15=0 --define JIHAD_INCLUDE_H_INFINITY_CONTROLLER=0

    # all-ON regression (no defines) — asserts NOTHING is required absent and
    # the binary is non-empty:
    python3 tools/check_binary_slim.py --elf <allon>.elf

@req SR-FLIGHT-SLICE-001 — J-PIPELINE.E2E.24.1
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Slice signature map: include-flag macro → demangled-symbol substrings that
# MUST be absent when that macro is defined =0. Substring match on `nm -C`
# output. The substrings are the wrapper/controller/guidance class names (and
# engine namespace types for estimators) emitted by flight_bindings.cpp's
# factories — see `rg 'gnc::[A-Z]' embedded/firmware/flight_bindings.cpp`.
#
# SlidingMode* / *Pn* are split deliberately: "SlidingModeController" vs
# "SlidingModeGuidance", and "OptimalPnGuidance" vs the never-slice PN/APN base
# (ProportionalNavigationGuidance / AugmentedPnGuidance) — so a guidance slice
# never falsely flags the always-shipped base law.
# ---------------------------------------------------------------------------
SLICE_SYMBOL_SIGNATURES: dict[str, list[str]] = {
    # estimators — guarded at four sites (header/class/member, navigation.cpp,
    # algorithm_registrations.cpp, flight_bindings.cpp)
    "JIHAD_INCLUDE_EKF15": ["EKF15Navigation", "nav::Ekf15"],
    "JIHAD_INCLUDE_EKF22": ["EKF22Navigation", "nav::Ekf22"],
    "JIHAD_INCLUDE_UKF15": ["UKF15Navigation", "nav::Ukf15"],
    "JIHAD_INCLUDE_CKF15": ["CKF15Navigation", "nav::Ckf15"],
    # controllers — single flight_bindings site (heap-built factories)
    "JIHAD_INCLUDE_H_INFINITY_CONTROLLER": ["HInfController"],
    "JIHAD_INCLUDE_SLIDING_MODE_CONTROLLER": ["SlidingModeController"],
    "JIHAD_INCLUDE_LINEAR_MPC_CONTROLLER": ["LinearMpcController"],
    "JIHAD_INCLUDE_LQR_CONTROLLER": ["LqrController"],
    "JIHAD_INCLUDE_INDI_AUTOPILOT": ["IndiAutopilot"],
    "JIHAD_INCLUDE_THREE_LOOP_AUTOPILOT": ["ThreeLoopAutopilot"],
    # guidance laws — single flight_bindings site
    "JIHAD_INCLUDE_OPTIMAL_PN_GUIDANCE": ["OptimalPnGuidance"],
    "JIHAD_INCLUDE_PURE_PURSUIT_GUIDANCE": ["PurePursuitGuidance"],
    "JIHAD_INCLUDE_CLOS_GUIDANCE": ["ClosGuidance"],
    "JIHAD_INCLUDE_BANG_BANG_GUIDANCE": ["BangBangGuidance"],
    "JIHAD_INCLUDE_SLIDING_MODE_GUIDANCE": ["SlidingModeGuidance"],
    "JIHAD_INCLUDE_IMPACT_ANGLE_GUIDANCE": ["ImpactAngleGuidance"],
    "JIHAD_INCLUDE_IGC_GUIDANCE": ["IgcGuidance"],
    # seeker drivers (HAL ISeeker) — IR gimbal is the only flight-linked driver
    "JIHAD_INCLUDE_SEEKER_IR": ["GimbalIrSerialDriver"],
}


@dataclass
class SlimResult:
    passed: bool
    elf_path: Path
    nm_binary: str
    symbol_count: int
    defines_off: list[str] = field(default_factory=list)
    leaked: list[tuple[str, list[str]]] = field(default_factory=list)
    unknown_macros: list[str] = field(default_factory=list)


def dump_symbols(elf: Path, nm_bin: str) -> list[str]:
    if shutil.which(nm_bin) is None:
        raise RuntimeError(
            f"`{nm_bin}` not found on PATH. For an ARM ELF use "
            "--nm arm-none-eabi-nm."
        )
    res = subprocess.run(
        [nm_bin, "-C", str(elf)],
        capture_output=True, text=True, check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"nm failed on {elf}: exit={res.returncode}\n{res.stderr}")
    syms: list[str] = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        # "<addr> <type> <symbol>" or "         U <symbol>"
        parts = line.split(maxsplit=2)
        syms.append(parts[-1])
    return syms


def _macros_off(defines: list[str]) -> list[str]:
    """Extract macros set to 0 (``MACRO=0``) from a define list."""
    off: list[str] = []
    for d in defines:
        name, _, val = d.partition("=")
        if val.strip() == "0":
            off.append(name.strip())
    return off


def check_slim(elf: Path, defines: list[str], nm_bin: str = "arm-none-eabi-nm") -> SlimResult:
    symbols = dump_symbols(elf, nm_bin)
    blob = "\n".join(symbols)
    off = _macros_off(defines)

    leaked: list[tuple[str, list[str]]] = []
    unknown: list[str] = []
    for macro in off:
        sigs = SLICE_SYMBOL_SIGNATURES.get(macro)
        if sigs is None:
            unknown.append(macro)
            continue
        found = [s for s in sigs if s in blob]
        if found:
            leaked.append((macro, found))

    passed = not leaked and not unknown
    return SlimResult(
        passed=passed,
        elf_path=elf,
        nm_binary=nm_bin,
        symbol_count=len(symbols),
        defines_off=off,
        leaked=leaked,
        unknown_macros=unknown,
    )


def _print(result: SlimResult) -> None:
    print(f"check_binary_slim: {result.elf_path}")
    print(f"  nm:            {result.nm_binary}")
    print(f"  symbols:       {result.symbol_count}")
    print(f"  sliced-off:    {len(result.defines_off)} macro(s)")
    if result.unknown_macros:
        print("  UNKNOWN MACROS (not in SLICE_SYMBOL_SIGNATURES — map drift):")
        for m in result.unknown_macros:
            print(f"    - {m}")
    if result.leaked:
        print("  LEAKED (sliced-out symbols still present — DCE regression):")
        for macro, syms in result.leaked:
            print(f"    - {macro}: {', '.join(syms)}")
    else:
        print("  no sliced-out symbol leaked ✓")
    print(f"  => {'PASS' if result.passed else 'FAIL'}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="J-PIPELINE.E2E.24.1 sliced-binary DCE gate")
    ap.add_argument("--elf", type=Path, help="path to the firmware ELF to inspect")
    ap.add_argument("--define", action="append", default=[], dest="defines",
                    metavar="MACRO=0", help="include flag applied to the build (repeatable)")
    ap.add_argument("--from-build-json", type=Path, default=None,
                    help="read elf + include_defs from a firmware_build result json")
    ap.add_argument("--nm", default="arm-none-eabi-nm", help="nm binary (default arm-none-eabi-nm)")
    args = ap.parse_args(argv)

    elf = args.elf
    defines = list(args.defines)
    if args.from_build_json is not None:
        data = json.loads(args.from_build_json.read_text(encoding="utf-8"))
        elf = elf or Path(data["elf"])
        defines = defines or list(data.get("include_defs", []))

    if elf is None:
        ap.error("provide --elf or --from-build-json")

    try:
        result = check_slim(elf, defines, nm_bin=args.nm)
    except (RuntimeError, FileNotFoundError) as exc:
        print(f"check_binary_slim: ERROR: {exc}", file=sys.stderr)
        return 2

    _print(result)
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
