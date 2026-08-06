#!/usr/bin/env python3
"""J-R4.1.6 — TypeScript type codegen for the WASM sim bindings.

Single source of truth: ``core_cpp/src/wasm/wasm_sim_bindings.cpp``.

The Embind side declares three artefacts that must round-trip into the
TypeScript layer with bit-faithful field names:

  * ``value_object<jihad::sim::SimConfig>("SimConfig").field(...)``     — N fields
  * ``value_object<SnapshotJs>("SnapshotJs").field(...)``                — N fields
  * ``enum_<jihad::sim::ControlMode>("ControlMode").value(...)``         — N values

Today these are hand-mirrored in ``web/src/lib/wasm/types.ts``. Hand
mirroring is fine for one engineer but a recipe for silent drift the
moment two PRs touch both layers in the same week. This generator:

  1. Parses the cpp file for the three blocks above (Embind exposes only
     the fields/values listed in the binding, so this is the canonical
     wire shape).
  2. Emits ``web/src/lib/wasm/sim-types.ts`` with:

       export interface SimConfig { ... }
       export interface SnapshotJs { ... }
       export enum ControlMode { ... }

     plus matching ``defaultSimConfig()`` and ``defaultSnapshotJs()``
     factories so wizard code can construct a fresh value without
     reaching into the WASM module.

Usage::

    # write the file
    python3 tools/sim_types_codegen.py

    # CI gate — exits 1 on drift
    python3 tools/sim_types_codegen.py --check

@req SR-PER-005
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WASM_BINDINGS = REPO_ROOT / "core_cpp/src/wasm/wasm_sim_bindings.cpp"
# Member-type inference also reads jihad/sim/simulator.hpp (SimConfig lives
# there) — without this hint, ``bool`` members would degrade to ``number``.
SIMULATOR_HPP = REPO_ROOT / "core_cpp/include/jihad/sim/simulator.hpp"
OUT_TS = REPO_ROOT / "web/src/lib/wasm/sim-types.ts"

GENERATED_BANNER = """\
// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: core_cpp/src/wasm/wasm_sim_bindings.cpp
// Generator: tools/sim_types_codegen.py
// =============================================================================
// To regenerate: `python3 tools/sim_types_codegen.py`
// CI enforces: `python3 tools/sim_types_codegen.py --check` (exits 1 on drift)
//
// J-R4.1.6 — `SimConfig` + `SnapshotJs` + `ControlMode` are the WASM
// Simulator surface (Phase R4.1). Field names + enum values match the C++
// bindings 1-to-1 so Embind value_object / enum_ marshalling is bit-faithful.
//
// @req SR-PER-005
// =============================================================================
"""


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

@dataclass
class StructField:
    name: str  # e.g. "dt", "posNed"
    cpp_member: str  # e.g. "&jihad::sim::SimConfig::dt"
    ts_type: str  # inferred — number / number[] / boolean / string

    @property
    def is_vector(self) -> bool:
        return self.ts_type.endswith("[]")


@dataclass
class StructBlock:
    name: str  # e.g. "SimConfig"
    fields: list[StructField]


@dataclass
class EnumValue:
    name: str  # e.g. "Auto"
    cpp_path: str  # e.g. "jihad::sim::ControlMode::Auto"


@dataclass
class EnumBlock:
    name: str  # e.g. "ControlMode"
    values: list[EnumValue]


# Parse value_object<Type>("ExportedName") then a chain of .field("name", &Type::member)
# until the trailing ;. Embind allows the chain to span many lines.
_VALUE_OBJECT_RE = re.compile(
    r"value_object<\s*([\w:]+)\s*>\s*\(\s*\"(\w+)\"\s*\)([^;]+);",
    re.DOTALL,
)
_FIELD_RE = re.compile(
    r"\.field\s*\(\s*\"(\w+)\"\s*,\s*([^,)]+?)\s*\)",
    re.DOTALL,
)

_ENUM_BLOCK_RE = re.compile(
    r"enum_<\s*([\w:]+)\s*>\s*\(\s*\"(\w+)\"\s*\)([^;]+);",
    re.DOTALL,
)
_ENUM_VALUE_RE = re.compile(
    r"\.value\s*\(\s*\"(\w+)\"\s*,\s*([\w:]+)\s*\)",
    re.DOTALL,
)


def _ts_type_for_member(cpp_type: str, src: str) -> str:
    """Infer the TS type from the underlying C++ member declaration.

    Strategy: locate the member in the source, sniff its declared C++ type,
    map it to a TS primitive. Falls back to ``number`` for any pure-scalar
    types we have not seen, and to ``number[]`` for any std::vector<...>.
    """
    cpp_type = cpp_type.strip()
    # The cpp_member arg looks like "&Some::Path::field_name". Pull out the
    # final ::field token to grep for the declaration.
    m = re.match(r"&\s*([\w:]+)::(\w+)$", cpp_type)
    if not m:
        return "number"
    field_name = m.group(2)
    # Try to find a typed member declaration of the form "TYPE field_name"
    # (Embind value_objects expose either trivial scalars or std::vector).
    decl_re = re.compile(
        r"(\b(?:bool|int|double|float|std::vector<double>|std::vector<int>)\b)"
        r"\s+" + re.escape(field_name) + r"\b"
    )
    hit = decl_re.search(src)
    if hit is None:
        # Fall back to brace-init form "TYPE field_name{...}"
        decl_re_brace = re.compile(
            r"(std::vector<\w+>)\s+" + re.escape(field_name) + r"\s*\{",
        )
        hit = decl_re_brace.search(src)
    if hit is None:
        return "number"
    cpp_decl = hit.group(1)
    return {
        "bool": "boolean",
        "int": "number",
        "double": "number",
        "float": "number",
        "std::vector<double>": "number[]",
        "std::vector<int>": "number[]",
    }.get(cpp_decl, "number")


def parse_bindings(
    src: str,
    extra_sources: list[str] | None = None,
) -> tuple[list[StructBlock], list[EnumBlock]]:
    """Parse the value_object + enum_ blocks out of the binding source.

    ``extra_sources`` are concatenated when sniffing C++ member declarations
    so structs whose body lives in a header (e.g. ``SimConfig`` in
    ``simulator.hpp``) can still have their ``bool`` members typed
    correctly. The binding cpp itself is always searched first.
    """
    haystack = src
    if extra_sources:
        haystack = src + "\n" + "\n".join(extra_sources)
    structs: list[StructBlock] = []
    for m in _VALUE_OBJECT_RE.finditer(src):
        _cpp_name, exported_name, body = m.group(1), m.group(2), m.group(3)
        fields: list[StructField] = []
        for f in _FIELD_RE.finditer(body):
            field_name, cpp_member = f.group(1), f.group(2).strip()
            ts_type = _ts_type_for_member(cpp_member, haystack)
            fields.append(StructField(field_name, cpp_member, ts_type))
        structs.append(StructBlock(exported_name, fields))

    enums: list[EnumBlock] = []
    for m in _ENUM_BLOCK_RE.finditer(src):
        _cpp_name, exported_name, body = m.group(1), m.group(2), m.group(3)
        values = [
            EnumValue(name=v.group(1), cpp_path=v.group(2))
            for v in _ENUM_VALUE_RE.finditer(body)
        ]
        enums.append(EnumBlock(exported_name, values))

    return structs, enums


# ---------------------------------------------------------------------------
# Emitter
# ---------------------------------------------------------------------------

def _default_for_field(f: StructField) -> str:
    """JS literal used by the ``defaultX()`` factory."""
    if f.ts_type == "number":
        # SimConfig defaults are intentionally non-zero (dt=0.01, duration=30…).
        # We pick *plausible* defaults — but we cannot read the C++ default
        # member initializers from this generator (we are AST-free). So the
        # factory just returns a zeroed shape; callers that want the C++
        # defaults call `module.SimConfig` value-object ctor instead.
        return "0"
    if f.ts_type == "boolean":
        return "false"
    if f.ts_type == "number[]":
        # Length-3 by far the common case; the wizard treats the actual
        # length as runtime-checked anyway. Quaternion (length 4) gets a
        # special case via the field name.
        if f.name == "quat":
            return "[1, 0, 0, 0]"
        if f.name == "finDeflections":
            return "[0, 0, 0, 0]"
        return "[0, 0, 0]"
    return "null"


def emit(structs: list[StructBlock], enums: list[EnumBlock]) -> str:
    lines: list[str] = [GENERATED_BANNER, ""]

    # Enums first (interfaces below may reference them).
    for e in enums:
        lines.append(f"export enum {e.name} {{")
        for i, v in enumerate(e.values):
            comma = "," if i < len(e.values) - 1 else ","
            lines.append(f"  {v.name} = {i}{comma}")
        lines.append("}")
        lines.append("")

    # Interfaces.
    for s in structs:
        lines.append(f"/** Mirrors WASM `value_object<{s.name}>`. */")
        lines.append(f"export interface {s.name} {{")
        for f in s.fields:
            lines.append(f"  {f.name}: {f.ts_type}")
        lines.append("}")
        lines.append("")

    # Default factories.
    for s in structs:
        camel = s.name[0].lower() + s.name[1:]
        lines.append(
            f"/** Zero-shaped {s.name} used as a placeholder before the "
            f"WASM module is loaded. */"
        )
        lines.append(f"export function default{s.name}(): {s.name} {{")
        lines.append("  return {")
        for f in s.fields:
            lines.append(f"    {f.name}: {_default_for_field(f)},")
        lines.append("  }")
        lines.append("}")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def _write_if_changed(path: Path, content: str, *, check: bool) -> bool:
    if path.exists():
        existing = path.read_text(encoding="utf-8")
    else:
        existing = None
    if existing == content:
        return True  # unchanged
    if check:
        sys.stderr.write(
            f"[sim_types_codegen] DRIFT in {path.relative_to(REPO_ROOT)}\n"
        )
        if existing is None:
            sys.stderr.write("    (file does not exist on disk)\n")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if generated file would change (CI gate)",
    )
    args = p.parse_args(argv)

    if not WASM_BINDINGS.exists():
        sys.stderr.write(
            f"[sim_types_codegen] missing source {WASM_BINDINGS}\n"
        )
        return 2

    src = WASM_BINDINGS.read_text(encoding="utf-8")
    extra: list[str] = []
    if SIMULATOR_HPP.exists():
        extra.append(SIMULATOR_HPP.read_text(encoding="utf-8"))
    structs, enums = parse_bindings(src, extra_sources=extra)

    # Sanity — the binding must surface the three artefacts we expect.
    by_name = {s.name for s in structs}
    expected_structs = {"SimConfig", "SnapshotJs"}
    missing = expected_structs - by_name
    if missing:
        sys.stderr.write(
            f"[sim_types_codegen] expected value_objects {sorted(missing)} "
            f"not found in {WASM_BINDINGS.name}\n"
        )
        return 2
    enum_names = {e.name for e in enums}
    if "ControlMode" not in enum_names:
        sys.stderr.write(
            "[sim_types_codegen] expected enum_<ControlMode> not found "
            f"in {WASM_BINDINGS.name}\n"
        )
        return 2

    rendered = emit(structs, enums)
    unchanged = _write_if_changed(OUT_TS, rendered, check=args.check)

    if args.check:
        if not unchanged:
            sys.stderr.write(
                "\n[sim_types_codegen] FAIL: regenerate via "
                "`python3 tools/sim_types_codegen.py`\n"
            )
            return 1
        n_fields = sum(len(s.fields) for s in structs)
        n_values = sum(len(e.values) for e in enums)
        print(
            f"[sim_types_codegen] OK — {len(structs)} value_object(s) "
            f"({n_fields} fields), {len(enums)} enum(s) ({n_values} values)"
        )
    else:
        if not unchanged:
            print(
                f"[sim_types_codegen] wrote {OUT_TS.relative_to(REPO_ROOT)}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
