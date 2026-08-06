#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-PROP.C — Propulsion taxonomy parity gate (Rule #14 + Rule #18).

Verifies the propulsion-kind taxonomy stays in lock-step across the TS↔Python
boundary so a turbofan/turbojet authored in the wizard reaches the backend
without a silent 422 (the F10 cross-language schema-drift fault class):

  1. TS  ``PropulsionOverrideRequest.kind`` union  (web/src/api/sim.ts)
     ==  Python ``PropulsionOverride.kind`` Literal (server/schemas.py)

  2. TS  ``PropulsionReport.kind`` union
     ==  Python ``PropulsionReport.kind`` Literal

  3. Every air-breathing kind that the live deck supports
     (``turbofan``/``turbojet`` — the C++ ``AirBreathingKind`` enum) is present
     in the override taxonomy (so the engine the C++ models is actually
     selectable end-to-end).

Usage:
    python3 tools/check_propulsion_taxonomy.py            # report
    python3 tools/check_propulsion_taxonomy.py --check    # CI gate (exit 1 on drift)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIM_TS = ROOT / "web" / "src" / "api" / "sim.ts"
SCHEMAS_PY = ROOT / "py_glue" / "m13_py" / "server" / "schemas.py"
DECK_HPP = ROOT / "core_cpp" / "include" / "jihad" / "dynamics" / "air_breathing_deck.hpp"

# The live deck's air-breathing kinds — must be selectable end-to-end.
REQUIRED_AIRBREATHING = {"turbofan", "turbojet"}


def _ts_union(text: str, interface: str, field: str) -> set[str] | None:
    """Extract a string-literal union for `field` inside `interface { ... }`."""
    m = re.search(rf"interface\s+{re.escape(interface)}\s*\{{(.*?)\n\}}", text, re.S)
    if not m:
        return None
    body = m.group(1)
    fm = re.search(rf"\b{re.escape(field)}\s*:\s*([^;]+);", body)
    if not fm:
        return None
    return set(re.findall(r'"([^"]+)"', fm.group(1)))


def _py_literal(text: str, cls: str, field: str) -> set[str] | None:
    """Extract a Literal[...] member set for `field` inside `class cls(...)`."""
    cm = re.search(rf"class\s+{re.escape(cls)}\b.*?(?=\nclass\s)", text, re.S)
    block = cm.group(0) if cm else text
    fm = re.search(rf"\b{re.escape(field)}\s*:\s*Literal\[(.*?)\]", block, re.S)
    if not fm:
        return None
    return set(re.findall(r'"([^"]+)"', fm.group(1)))


def _cpp_kinds(text: str) -> set[str]:
    """Extract AirBreathingKind enum members (lowercased)."""
    m = re.search(r"enum\s+class\s+AirBreathingKind\s*\{([^}]*)\}", text, re.S)
    if not m:
        return set()
    return {tok.strip().lower() for tok in m.group(1).split(",") if tok.strip()}


def main() -> int:
    ap = argparse.ArgumentParser(description="Propulsion taxonomy parity (Rule #14/#18)")
    ap.add_argument("--check", action="store_true", help="exit 1 on any drift")
    args = ap.parse_args()

    ts = SIM_TS.read_text(encoding="utf-8")
    py = SCHEMAS_PY.read_text(encoding="utf-8")
    cpp = DECK_HPP.read_text(encoding="utf-8")

    errors: list[str] = []

    pairs = [
        ("override kind", "PropulsionOverrideRequest", "PropulsionOverride", "kind"),
        ("report kind", "PropulsionReport", "PropulsionReport", "kind"),
    ]
    ts_override: set[str] = set()
    for label, ts_iface, py_cls, field in pairs:
        ts_set = _ts_union(ts, ts_iface, field)
        py_set = _py_literal(py, py_cls, field)
        if ts_set is None:
            errors.append(f"{label}: could not parse TS {ts_iface}.{field}")
            continue
        if py_set is None:
            errors.append(f"{label}: could not parse Python {py_cls}.{field}")
            continue
        if label == "override kind":
            ts_override = ts_set
        if ts_set != py_set:
            errors.append(
                f"{label} DRIFT: TS={sorted(ts_set)} != Python={sorted(py_set)}"
            )
        else:
            print(f"  OK {label}: {sorted(ts_set)}")

    # The C++ deck kinds must be selectable in the override taxonomy.
    cpp_set = _cpp_kinds(cpp)
    if cpp_set != REQUIRED_AIRBREATHING:
        errors.append(
            f"AirBreathingKind C++ enum {sorted(cpp_set)} != "
            f"expected {sorted(REQUIRED_AIRBREATHING)}"
        )
    missing = REQUIRED_AIRBREATHING - ts_override
    if missing:
        errors.append(
            f"air-breathing kinds {sorted(missing)} modelled in C++ but NOT "
            f"selectable in PropulsionOverrideRequest.kind (Rule #18 reach gap)"
        )
    if not errors:
        print(f"  OK air-breathing deck kinds selectable: {sorted(REQUIRED_AIRBREATHING)}")

    if errors:
        print("\nPROPULSION TAXONOMY DRIFT:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1 if args.check else 0

    print("\npropulsion taxonomy parity clean (TS == Python == C++ deck).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
