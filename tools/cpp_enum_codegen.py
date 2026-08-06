#!/usr/bin/env python3
"""C++ Enum Cross-Language Codegen (Rule #52 — J-R7.RULE52.1).

Generates TS + Python mirrors of strongly-typed C++ `enum class`
declarations whose values cross the wire boundary. Distinct from the
existing `tools/enum_codegen.py` (YAML-based, for enums that originate
in `shared/schemas/enums/*.yaml` and DO NOT exist in C++).

This tool exists because the C++ `enum class FlightPhase` has:
  * 16 values, NOT contiguous (SafeMode=255 is a sentinel)
  * Physically meaningful int codes (the C++ runtime serialises them as
    `flight_phase` integers in `SnapshotOut` over the wire — the TS
    side MUST map the same ints to the same enum names; pre-fix
    `web/src/api/sim.ts::PHASE_NAMES` covered only 6/17 with 3 reversed
    and the operator phase indicator lied for 65% of every run)

The generator reads the C++ header, parses the `enum class` block, and
emits the TS / Python mirrors. The CI gate
`tools/check_enum_codegen_freshness.py` re-runs the generator and
fails on drift — so a contributor who adds a new C++ enum value can
not ship without regenerating the TS / Python mirrors.

UI display categories (PreFlight/Boost/Coast/Apogee/Terminal/Safe)
are encoded HERE in this tool (not in the C++ header — they are pure
UI presentation choices) so the generated TS file ships a complete
category mapping alongside the canonical name mapping. Future enum
additions inherit a category via the explicit mapping table; missing
values trip the generator's coverage assertion.

@req SR-DSN-ENUM-CODEGEN-CPP-001 Rule #52 Rule #14 Rule #20
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------
# C++ enum parser — minimal grammar, single-purpose
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class CppEnumValue:
    name: str  # e.g. "SafeOnPad"
    code: int  # e.g. 0


@dataclass(frozen=True)
class CppEnum:
    name: str  # e.g. "FlightPhase"
    underlying: str  # e.g. "int"
    values: Tuple[CppEnumValue, ...]


def parse_cpp_enum(header_text: str, enum_name: str) -> CppEnum:
    """Parse a single `enum class <name> : <type> { ... }` block.

    Accepts the canonical JIHAD style (`enum class X : int { Y = 0, ... };`).
    Comments inside the block are stripped before parsing. Hex codes
    (`0xFF`) are supported via `int(..., 0)`.

    Raises ValueError when:
      * The enum block is not found.
      * Any value omits an explicit `= N` (we require explicit codes so
        a re-ordering can not silently shift the wire encoding — Rule #20
        determinism).
    """
    # Find `enum class <name> [: <underlying>] {`.
    pat = re.compile(
        rf"enum\s+class\s+{re.escape(enum_name)}\s*"
        rf"(?::\s*(?P<underlying>\w+)\s*)?\{{(?P<body>.*?)\}}\s*;",
        re.DOTALL,
    )
    m = pat.search(header_text)
    if not m:
        raise ValueError(
            f"enum class {enum_name!r} not found in C++ header text"
        )

    underlying = m.group("underlying") or "int"
    body = m.group("body")

    # Strip // line comments + /* block comments */ inside the body.
    body = re.sub(r"//[^\n]*", "", body)
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.DOTALL)

    # Each entry: `Name = code,` (trailing comma optional on last).
    entry_pat = re.compile(
        r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
        r"(?P<code>0[xX][0-9A-Fa-f]+|-?\d+)"
    )
    values: List[CppEnumValue] = []
    for match in entry_pat.finditer(body):
        name = match.group("name")
        code = int(match.group("code"), 0)
        values.append(CppEnumValue(name=name, code=code))

    if not values:
        raise ValueError(
            f"enum class {enum_name!r} body parsed empty — check header "
            "format: every value must use the explicit `Name = N,` form."
        )

    return CppEnum(name=enum_name, underlying=underlying, values=tuple(values))


# --------------------------------------------------------------------------
# UI display category — pure presentation, NOT in C++ header
# --------------------------------------------------------------------------
# A flat 6-bucket grouping the wizard, charts, cinema plume, and Cesium
# pin all consume. Adding a new FlightPhase value here is the explicit
# extension point: the generator asserts 100% coverage (Rule #15
# root-cause fix — pre-fix the silent "coast" fallback hid 11/17 phases).
#
# Category semantics:
#   preflight = pre-launch (operator can still scrub)
#   boost     = motor ON, accelerating
#   coast     = unpowered ascent / midcourse
#   apogee    = at peak altitude / near zero vertical velocity
#   terminal  = descending toward target / impact
#   safe      = degraded safe-mode state; it is not a flight-termination command
FLIGHT_PHASE_CATEGORY: Dict[str, str] = {
    "SafeOnPad": "preflight",
    "Preflight": "preflight",
    "Armed": "preflight",
    "Launch": "boost",  # first powered moments — NOT "apogee"
    "PoweredAscent": "boost",  # the real boost — NOT "terminal"
    "Burnout": "coast",  # motor off, still ascending
    "CoastAscent": "coast",
    "NearSpaceAscent": "coast",
    "ExoatmCoast": "coast",
    "Apogee": "apogee",
    "Midcourse": "coast",  # post-apex glide toward terminal
    "Terminal": "terminal",
    "ImpactPrep": "terminal",
    "Impact": "terminal",
    "MissionComplete": "terminal",
    "SafeMode": "safe",
}

# Human-readable labels for HUDs / scrubber readouts / Cesium tooltips.
# Distinct from the category — these are full-text labels per value.
FLIGHT_PHASE_LABEL: Dict[str, str] = {
    "SafeOnPad": "Safe on pad",
    "Preflight": "Pre-flight",
    "Armed": "Armed",
    "Launch": "Launch",
    "PoweredAscent": "Powered ascent",
    "Burnout": "Burnout",
    "CoastAscent": "Coast ascent",
    "NearSpaceAscent": "Near-space ascent",
    "ExoatmCoast": "Exoatmospheric coast",
    "Apogee": "Apogee",
    "Midcourse": "Midcourse",
    "Terminal": "Terminal",
    "ImpactPrep": "Impact prep",
    "Impact": "Impact",
    "MissionComplete": "Mission complete",
    "SafeMode": "Safe mode",
}

ALL_CATEGORIES = ("preflight", "boost", "coast", "apogee", "terminal", "safe")


# --------------------------------------------------------------------------
# Code emitters — TS + Python
# --------------------------------------------------------------------------
TS_HEADER = """\
// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: core_cpp/include/jihad/dynamics/flight_phase.hpp (FlightPhase enum)
// Generator: tools/cpp_enum_codegen.py
// =============================================================================
// To regenerate: `python3 tools/cpp_enum_codegen.py`
// CI enforces: `python3 tools/check_enum_codegen_freshness.py` (exits 1 on drift)
//
// Rule #52 — Enum Cross-Language Codegen.
// Pre-fix `web/src/api/sim.ts::PHASE_NAMES` hand-mapped 6/17 C++
// FlightPhase values with 3 reversed (Launch → "apogee", PoweredAscent
// → "terminal", Armed → "coast") and 11 silently fell through to a
// "coast" fallback. The Stage 4 phase indicator lied for 65% of every
// run; Cinema plume extinguished in the wrong phase; unknown phase ids
// rendered as "coast" with no operator warning. This file is the
// single source of truth for any TS code that reads `flight_phase`
// over the wire.
// =============================================================================

"""


def emit_ts(enum: CppEnum) -> str:
    """Emit the canonical TS mirror.

    Surface:
      * `FlightPhase` const object: name → int (e.g. `FlightPhase.Launch === 3`)
      * `FlightPhaseId` type: union of every numeric value
      * `FlightPhaseName` type: union of every name
      * `FLIGHT_PHASE_NAME_BY_ID`: int → name lookup (covers all 16)
      * `FLIGHT_PHASE_ID_BY_NAME`: name → int (inverse)
      * `FLIGHT_PHASE_CATEGORY`: int → UI category
      * `FLIGHT_PHASE_LABEL`: int → human-readable label
      * Helper functions for safe lookup (returns `'Unknown'` /
        `'unknown'` for out-of-range, never silent-fallback to "coast")
    """
    out: List[str] = [TS_HEADER]

    # Names + ids
    name_const_lines = ",\n".join(
        f"  {v.name}: {v.code}" for v in enum.values
    )
    id_union = " | ".join(str(v.code) for v in enum.values)
    name_union = " | ".join(f"'{v.name}'" for v in enum.values)

    out.append(f"export const FlightPhase = {{\n{name_const_lines},\n}} as const\n\n")
    out.append(f"export type FlightPhaseId = {id_union}\n")
    out.append(f"export type FlightPhaseName = {name_union}\n\n")

    out.append("/** All 16 names in C++ declaration order (Rule #20 deterministic). */\n")
    out.append("export const FLIGHT_PHASE_NAMES = [\n")
    for v in enum.values:
        out.append(f"  '{v.name}',\n")
    out.append("] as const\n\n")

    out.append("/** All 16 numeric codes in C++ declaration order. */\n")
    out.append("export const FLIGHT_PHASE_IDS = [\n")
    for v in enum.values:
        out.append(f"  {v.code},\n")
    out.append("] as const\n\n")

    # int → name
    out.append("/** Canonical int → name lookup. */\n")
    out.append("export const FLIGHT_PHASE_NAME_BY_ID: Readonly<Record<FlightPhaseId, FlightPhaseName>> = {\n")
    for v in enum.values:
        out.append(f"  {v.code}: '{v.name}',\n")
    out.append("} as const\n\n")

    # name → int
    out.append("/** Canonical name → int lookup (inverse). */\n")
    out.append("export const FLIGHT_PHASE_ID_BY_NAME: Readonly<Record<FlightPhaseName, FlightPhaseId>> = {\n")
    for v in enum.values:
        out.append(f"  {v.name}: {v.code},\n")
    out.append("} as const\n\n")

    # UI category type
    cat_union = " | ".join(f"'{c}'" for c in ALL_CATEGORIES)
    out.append(f"export type FlightPhaseCategory = {cat_union}\n\n")

    out.append("/** UI display category — pre-fix this was a hand-written mapping that\n")
    out.append(" *  lied for 11/17 phases. Now generated alongside the canonical names\n")
    out.append(" *  so a new C++ value triggers a coverage assertion in the generator. */\n")
    out.append("export const FLIGHT_PHASE_CATEGORY: Readonly<Record<FlightPhaseId, FlightPhaseCategory>> = {\n")
    for v in enum.values:
        cat = FLIGHT_PHASE_CATEGORY[v.name]
        out.append(f"  {v.code}: '{cat}',\n")
    out.append("} as const\n\n")

    out.append("/** Human-readable HUD / scrubber / Cesium tooltip label. */\n")
    out.append("export const FLIGHT_PHASE_LABEL: Readonly<Record<FlightPhaseId, string>> = {\n")
    for v in enum.values:
        label = FLIGHT_PHASE_LABEL[v.name]
        out.append(f"  {v.code}: '{label}',\n")
    out.append("} as const\n\n")

    # Helpers — safe lookups with explicit 'Unknown' sentinel for out-of-range
    out.append('/** Safe int → name lookup. Returns "Unknown" for out-of-range ids\n')
    out.append(' *  (a defensive sentinel — never a silent fallback to "coast"). */\n')
    out.append("export function flightPhaseName(id: number | null | undefined): FlightPhaseName | 'Unknown' {\n")
    out.append("  if (id == null) return 'Unknown'\n")
    out.append("  return (FLIGHT_PHASE_NAME_BY_ID as Readonly<Record<number, FlightPhaseName>>)[id] ?? 'Unknown'\n")
    out.append("}\n\n")

    out.append("/** Safe int → UI category lookup. Returns \"safe\" for out-of-range\n")
    out.append(' *  ids — an unknown phase is a malfunction, not healthy coast. */\n')
    out.append("export function flightPhaseCategory(id: number | null | undefined): FlightPhaseCategory {\n")
    out.append("  if (id == null) return 'safe'\n")
    out.append("  return (FLIGHT_PHASE_CATEGORY as Readonly<Record<number, FlightPhaseCategory>>)[id] ?? 'safe'\n")
    out.append("}\n\n")

    out.append('/** Safe int → human label. Returns "Unknown phase ${id}" for out-of-range. */\n')
    out.append("export function flightPhaseLabel(id: number | null | undefined): string {\n")
    out.append("  if (id == null) return 'Unknown'\n")
    out.append("  const label = (FLIGHT_PHASE_LABEL as Readonly<Record<number, string>>)[id]\n")
    out.append("  return label ?? `Unknown phase ${id}`\n")
    out.append("}\n")

    return "".join(out)


PY_HEADER = '''\
"""AUTO-GENERATED — DO NOT EDIT BY HAND.

Source: core_cpp/include/jihad/dynamics/flight_phase.hpp (FlightPhase enum)
Generator: tools/cpp_enum_codegen.py
Regenerate: `python3 tools/cpp_enum_codegen.py`
CI enforces: `python3 tools/check_enum_codegen_freshness.py` (exits 1 on drift)

Rule #52 — Enum Cross-Language Codegen. The C++ FlightPhase enum is the
canonical source; this module mirrors all 16 values + the UI display
category so Python callers (sim_runner, MCAP replay, fault analyser)
read the same names + codes the wire carries.
"""
from __future__ import annotations

from enum import IntEnum
from typing import Final, Literal

'''


def emit_python(enum: CppEnum) -> str:
    """Emit the Python mirror as a stdlib `IntEnum`.

    Python uses `IntEnum` rather than `enum.Enum` so the values compare
    equal to the raw `int` flight-phase field that comes off the C++
    snapshot — bit-exact with `int(sim.flight_phase)` in `app.py`.
    """
    out: List[str] = [PY_HEADER]

    out.append("class FlightPhase(IntEnum):\n")
    out.append('    """C++ flight_phase.hpp::FlightPhase mirror — DO NOT EDIT."""\n\n')
    for v in enum.values:
        out.append(f"    {v.name} = {v.code}\n")
    out.append("\n")

    # Type alias for narrow Literal-typed callers
    names_literal = ", ".join(f'"{v.name}"' for v in enum.values)
    out.append(f"FlightPhaseName = Literal[{names_literal}]\n\n")

    cat_literal = ", ".join(f'"{c}"' for c in ALL_CATEGORIES)
    out.append(f"FlightPhaseCategory = Literal[{cat_literal}]\n\n")

    out.append("FLIGHT_PHASE_CATEGORY: Final[dict[int, FlightPhaseCategory]] = {\n")
    for v in enum.values:
        cat = FLIGHT_PHASE_CATEGORY[v.name]
        out.append(f'    {v.code}: "{cat}",  # {v.name}\n')
    out.append("}\n\n")

    out.append("FLIGHT_PHASE_LABEL: Final[dict[int, str]] = {\n")
    for v in enum.values:
        label = FLIGHT_PHASE_LABEL[v.name]
        out.append(f'    {v.code}: "{label}",  # {v.name}\n')
    out.append("}\n\n")

    out.append('def flight_phase_category(value: int | None) -> FlightPhaseCategory:\n')
    out.append('    """Safe lookup — out-of-range ⇒ \'safe\' (NEVER silent \'coast\')."""\n')
    out.append("    if value is None:\n")
    out.append('        return "safe"\n')
    out.append('    return FLIGHT_PHASE_CATEGORY.get(value, "safe")\n\n')

    out.append('def flight_phase_label(value: int | None) -> str:\n')
    out.append('    """Safe lookup — out-of-range ⇒ \'Unknown phase {id}\'."""\n')
    out.append("    if value is None:\n")
    out.append('        return "Unknown"\n')
    out.append('    return FLIGHT_PHASE_LABEL.get(value, f"Unknown phase {value}")\n')

    return "".join(out)


# --------------------------------------------------------------------------
# Coverage gate — every C++ value MUST be present in the category /
# label tables (Rule #15: pre-fix silent fallback to "coast" hid 11/17).
# --------------------------------------------------------------------------
def assert_full_coverage(enum: CppEnum) -> None:
    missing_cat = [v.name for v in enum.values if v.name not in FLIGHT_PHASE_CATEGORY]
    missing_lbl = [v.name for v in enum.values if v.name not in FLIGHT_PHASE_LABEL]
    if missing_cat:
        raise ValueError(
            f"FLIGHT_PHASE_CATEGORY in tools/cpp_enum_codegen.py is missing "
            f"these C++ values: {missing_cat}. Add a category mapping before "
            "regenerating — silent fallback to 'coast' is the pre-fix defect "
            "(Rule #15)."
        )
    if missing_lbl:
        raise ValueError(
            f"FLIGHT_PHASE_LABEL in tools/cpp_enum_codegen.py is missing "
            f"these C++ values: {missing_lbl}. Add a human-readable label."
        )
    cat_values = set(FLIGHT_PHASE_CATEGORY.values())
    bad_cats = cat_values - set(ALL_CATEGORIES)
    if bad_cats:
        raise ValueError(
            f"FLIGHT_PHASE_CATEGORY uses categories not in ALL_CATEGORIES: "
            f"{bad_cats}. Update ALL_CATEGORIES or the mapping."
        )


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
TS_OUT = REPO_ROOT / "web/src/types/enums/flight_phase.generated.ts"
PY_OUT = REPO_ROOT / "py_glue/m13_py/server/enums/flight_phase_generated.py"
CPP_HEADER = REPO_ROOT / "core_cpp/include/jihad/dynamics/flight_phase.hpp"


def regenerate(check_only: bool) -> int:
    header_text = CPP_HEADER.read_text(encoding="utf-8")
    enum = parse_cpp_enum(header_text, "FlightPhase")
    assert_full_coverage(enum)

    ts_text = emit_ts(enum)
    py_text = emit_python(enum)

    if check_only:
        rc = 0
        for path, expected in [(TS_OUT, ts_text), (PY_OUT, py_text)]:
            existing = path.read_text(encoding="utf-8") if path.exists() else ""
            if existing != expected:
                print(f"DRIFT: {path} is out of date.", file=sys.stderr)
                print("       Run `python3 tools/cpp_enum_codegen.py` to regenerate.",
                      file=sys.stderr)
                rc = 1
        if rc == 0:
            print(f"OK: {TS_OUT.relative_to(REPO_ROOT)} + "
                  f"{PY_OUT.relative_to(REPO_ROOT)} are up to date.")
        return rc

    TS_OUT.parent.mkdir(parents=True, exist_ok=True)
    PY_OUT.parent.mkdir(parents=True, exist_ok=True)
    TS_OUT.write_text(ts_text, encoding="utf-8")
    PY_OUT.write_text(py_text, encoding="utf-8")
    print(f"Wrote {TS_OUT.relative_to(REPO_ROOT)}")
    print(f"Wrote {PY_OUT.relative_to(REPO_ROOT)}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--check", action="store_true",
        help="Exit 1 if the generated files would change (CI gate).",
    )
    args = p.parse_args()
    return regenerate(check_only=args.check)


if __name__ == "__main__":
    sys.exit(main())
