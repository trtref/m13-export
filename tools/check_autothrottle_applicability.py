#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-ATH.4.1 — Autothrottle applicability gate (Rule #18).

Speed-hold autothrottle is exclusive to AIR-BREATHING propulsion (a rocket has
no continuous throttle to hold a cruise speed). Three surfaces must agree on
WHICH propulsion kinds are air-breathing, or the operator gets an inconsistent
experience (the UI offers it, the warning misses it, the runner ignores it):

  1. `_warnings.py::_AUTOTHROTTLE_AIR_BREATHING_KINDS`  (the runtime warning)
  2. The air-breathing subset of `schemas.py::PropulsionOverride.kind`
     (= all override kinds minus the rockets liquid/hybrid)
  3. The expected canonical set {turbofan, turbojet, ramjet, scramjet}

This gate fails if any drift exists (e.g. a 5th air-breathing kind added to the
override taxonomy but not to the warning set → the autothrottle would silently
never warn for it).

Usage:
    python3 tools/check_autothrottle_applicability.py            # report
    python3 tools/check_autothrottle_applicability.py --check    # CI gate
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WARNINGS_PY = ROOT / "py_glue" / "m13_py" / "server" / "_warnings.py"
SCHEMAS_PY = ROOT / "py_glue" / "m13_py" / "server" / "schemas.py"

CANONICAL_AIR_BREATHING = {"turbofan", "turbojet", "ramjet", "scramjet"}
ROCKET_KINDS = {"liquid", "hybrid"}  # override kinds that are NOT air-breathing


def _warning_set(text: str) -> set[str]:
    m = re.search(
        r"_AUTOTHROTTLE_AIR_BREATHING_KINDS\s*=\s*frozenset\(\s*\{([^}]*)\}",
        text, re.S,
    )
    if not m:
        return set()
    return set(re.findall(r'"([^"]+)"', m.group(1)))


def _override_kinds(text: str) -> set[str]:
    m = re.search(
        r"class\s+PropulsionOverride\b.*?kind:\s*Literal\[(.*?)\]", text, re.S
    )
    if not m:
        return set()
    return set(re.findall(r'"([^"]+)"', m.group(1)))


def main() -> int:
    ap = argparse.ArgumentParser(description="Autothrottle applicability gate (Rule #18)")
    ap.add_argument("--check", action="store_true", help="exit 1 on drift")
    args = ap.parse_args()

    warn = _warning_set(WARNINGS_PY.read_text(encoding="utf-8"))
    override = _override_kinds(SCHEMAS_PY.read_text(encoding="utf-8"))
    override_air = override - ROCKET_KINDS

    errors: list[str] = []
    if not warn:
        errors.append("could not parse _AUTOTHROTTLE_AIR_BREATHING_KINDS")
    if not override:
        errors.append("could not parse PropulsionOverride.kind")
    if warn and warn != CANONICAL_AIR_BREATHING:
        errors.append(
            f"warning set {sorted(warn)} != canonical {sorted(CANONICAL_AIR_BREATHING)}"
        )
    if override and override_air != CANONICAL_AIR_BREATHING:
        errors.append(
            f"override air-breathing subset {sorted(override_air)} != canonical "
            f"{sorted(CANONICAL_AIR_BREATHING)} (override kinds {sorted(override)})"
        )
    if warn and override and warn != override_air:
        errors.append(
            f"warning set {sorted(warn)} != override air-breathing subset "
            f"{sorted(override_air)} — drift between the runtime warning and the wire"
        )

    if errors:
        print("AUTOTHROTTLE APPLICABILITY DRIFT (Rule #18):", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1 if args.check else 0

    print(
        "autothrottle applicability clean: warning == override air-breathing == "
        f"{sorted(CANONICAL_AIR_BREATHING)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
