#!/usr/bin/env python3
"""MDB code generator — single source of truth → C++ + Python artifacts.

Reads ``docs/system/MDB.yaml`` and emits:

  * ``core_cpp/include/jihad/mdb/parameters_generated.hpp``
  * ``py_glue/m13_py/mdb/parameters_generated.py``

The generator is **idempotent** (re-running with no YAML changes produces
zero diff) and **deterministic** (sorted keys, fixed formatting).

Usage:
    python tools/mdb_codegen.py            # write outputs (creates dirs)
    python tools/mdb_codegen.py --check    # exit non-zero if outputs stale
    python tools/mdb_codegen.py --quiet    # suppress per-file messages

Design notes:
    * The YAML file is the single source of truth — the generated files
      MUST NOT be hand-edited. A WARN-DO-NOT-EDIT banner is emitted at
      the top of every generated file.
    * SHA-256 of the YAML source is embedded in every generated artifact
      so that downstream consumers can detect drift.
    * ``--check`` is intended for CI: it reads the current outputs,
      regenerates them in-memory, and compares byte-for-byte.

Phase: R3.15.2 — MDB codegen.
@req SR-MDB-001 single source of truth
@req SR-MDB-002 codegen idempotency
@req SR-MDB-003 every parameter has type/unit/range/dal/srs_refs
"""
from __future__ import annotations

import argparse
import hashlib
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent
MDB_YAML_PATH = REPO_ROOT / "docs" / "system" / "MDB.yaml"
CPP_OUT_PATH = REPO_ROOT / "core_cpp" / "include" / "jihad" / "mdb" / "parameters_generated.hpp"
PY_OUT_PATH = REPO_ROOT / "py_glue" / "m13_py" / "mdb" / "parameters_generated.py"
# R3.15.2-ext / R3.15.2-fox / R3.15.10 outputs.
PROTO_OUT_PATH = REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.proto"
FOXGLOVE_OUT_PATH = REPO_ROOT / "shared" / "schemas" / "mdb" / "parameters.foxglove.json"
XTCE_OUT_PATH = REPO_ROOT / "shared" / "schemas" / "mdb" / "jihad_mdb.xtce.xml"

# ---------------------------------------------------------------------------
# Schema validation — fail fast on malformed MDB.yaml
# ---------------------------------------------------------------------------
REQUIRED_PARAM_KEYS = {"type", "unit", "dal", "srs_refs", "description_en", "description_ar"}
REQUIRED_ALGO_KEYS = {"kind", "label", "availability", "dal", "srs_refs", "description_en"}
REQUIRED_COMPONENT_KEYS = {"kind", "label", "dal", "srs_refs", "description_en", "description_ar"}
VALID_DAL = {"A", "B", "C", "D"}
VALID_TYPES = {"double", "float", "int32", "int64", "uint32", "uint64", "bool", "string"}
VALID_ALGO_KINDS = {"guidance", "control", "navigation", "allocation"}
VALID_AVAILABILITY = {"available", "beta", "experimental", "deprecated"}  # 'unavailable' BANNED — VAPORWARE_AUDIT §7
# R3.15.7 — SR-MDB-008. Component kinds cover the full board surface
# (sensors + actuators + comms + storage + flight computer).
VALID_COMPONENT_KINDS = {
    # No in-flight termination receiver or command is part of the catalog.
    "fc", "imu", "gps", "baro", "mag", "pitot",
    "seeker",  # terminal-guidance target tracker (IR/ARH/SAL) — badr3-h753
    "servo", "pyro",
    "power", "battery", "comms", "storage",
}
NUMERIC_TYPES = {"double", "float", "int32", "int64", "uint32", "uint64"}


class MdbSchemaError(RuntimeError):
    """Raised when MDB.yaml violates the schema rules."""


def validate_mdb(mdb: Dict[str, Any]) -> None:
    """Validate the structure of the parsed MDB.yaml.

    Per SR-MDB-003: every parameter must have type + unit + range + dal +
    srs_refs (range is optional only for non-numeric types).
    """
    if "mdb_version" not in mdb:
        raise MdbSchemaError("MDB.yaml missing top-level 'mdb_version' block")
    if "parameters" not in mdb or not isinstance(mdb["parameters"], dict):
        raise MdbSchemaError("MDB.yaml missing 'parameters' mapping")
    if "commands" not in mdb or not isinstance(mdb["commands"], dict):
        raise MdbSchemaError("MDB.yaml missing 'commands' mapping")

    for name, spec in mdb["parameters"].items():
        if not isinstance(spec, dict):
            raise MdbSchemaError(f"parameter '{name}' is not a mapping")
        missing = REQUIRED_PARAM_KEYS - set(spec.keys())
        if missing:
            raise MdbSchemaError(f"parameter '{name}' missing required keys: {sorted(missing)}")
        if spec["type"] not in VALID_TYPES:
            raise MdbSchemaError(f"parameter '{name}' has invalid type '{spec['type']}'")
        if spec["dal"] not in VALID_DAL:
            raise MdbSchemaError(f"parameter '{name}' has invalid dal '{spec['dal']}'")
        if not isinstance(spec["srs_refs"], list) or not spec["srs_refs"]:
            raise MdbSchemaError(f"parameter '{name}' must have non-empty srs_refs list")
        if spec["type"] in NUMERIC_TYPES:
            if "range" not in spec:
                raise MdbSchemaError(f"numeric parameter '{name}' missing required 'range'")
            rng = spec["range"]
            if not isinstance(rng, list) or len(rng) != 2:
                raise MdbSchemaError(f"parameter '{name}' range must be [min, max]")
            if rng[0] > rng[1]:
                raise MdbSchemaError(f"parameter '{name}' range min > max: {rng}")
            if "default" in spec:
                default = spec["default"]
                if isinstance(default, bool) or not isinstance(default, (int, float)):
                    raise MdbSchemaError(
                        f"parameter '{name}' numeric default must be a number")
                if not math.isfinite(float(default)):
                    raise MdbSchemaError(
                        f"parameter '{name}' default must be finite")
                if spec["type"] in {"int32", "int64", "uint32", "uint64"}:
                    if not float(default).is_integer():
                        raise MdbSchemaError(
                            f"parameter '{name}' integer default must be integral")
                    if spec["type"].startswith("uint") and int(default) < 0:
                        raise MdbSchemaError(
                            f"parameter '{name}' unsigned default must be non-negative")
                if float(default) < float(rng[0]) or float(default) > float(rng[1]):
                    raise MdbSchemaError(
                        f"parameter '{name}' default {default} outside range {rng}")
        if spec.get("category") == "tuning" and "default" not in spec:
            raise MdbSchemaError(
                f"tuning parameter '{name}' missing required 'default'")

    for cmd_name, cmd_spec in mdb["commands"].items():
        if not isinstance(cmd_spec, dict):
            raise MdbSchemaError(f"command '{cmd_name}' is not a mapping")
        for required_key in ("verification_required", "dal", "srs_refs", "description_en"):
            if required_key not in cmd_spec:
                raise MdbSchemaError(f"command '{cmd_name}' missing '{required_key}'")
        if cmd_spec["dal"] not in VALID_DAL:
            raise MdbSchemaError(f"command '{cmd_name}' has invalid dal '{cmd_spec['dal']}'")

    # algorithms section is optional in older MDB.yaml but required in R3.15.6+
    if "algorithms" in mdb:
        if not isinstance(mdb["algorithms"], dict):
            raise MdbSchemaError("'algorithms' must be a mapping")
        # J-NCS.A2 (2026-06-05) — same runtime id can appear under multiple
        # kinds (the founding case: `passthrough` exists as both `kind:
        # guidance` and `kind: control` — two unrelated C++ classes that
        # happen to share the wire id by convention). The YAML key MUST be
        # unique (YAML map cannot have duplicate keys — the parser silently
        # keeps the last), so the convention is: pick a disambiguated YAML
        # key (e.g. `passthrough-control`) and declare the runtime id via
        # an optional `id:` field. If `id:` is absent it defaults to the
        # YAML key (the historical behaviour — no migration needed for the
        # 36 existing entries). The codegen then guarantees that
        # (id, kind) pairs are unique across the whole `algorithms:` section
        # — re-using the same id under the same kind IS still a collision.
        seen_id_kind: set[tuple[str, str]] = set()
        for algo_id, algo_spec in mdb["algorithms"].items():
            if not isinstance(algo_spec, dict):
                raise MdbSchemaError(f"algorithm '{algo_id}' is not a mapping")
            missing = REQUIRED_ALGO_KEYS - set(algo_spec.keys())
            if missing:
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' missing required keys: {sorted(missing)}")
            if algo_spec["kind"] not in VALID_ALGO_KINDS:
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' has invalid kind '{algo_spec['kind']}'")
            if algo_spec["availability"] not in VALID_AVAILABILITY:
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' has invalid availability "
                    f"'{algo_spec['availability']}' — must be one of "
                    f"{sorted(VALID_AVAILABILITY)} (VAPORWARE_AUDIT §7 "
                    f"forbids 'unavailable')")
            if algo_spec["dal"] not in VALID_DAL:
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' has invalid dal '{algo_spec['dal']}'")
            if not isinstance(algo_spec["srs_refs"], list) or not algo_spec["srs_refs"]:
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' must have non-empty srs_refs")
            phases = algo_spec.get("phases")
            if phases is not None and not isinstance(phases, list):
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' phases must be a list")
            # Resolve the runtime id (J-NCS.A2): explicit `id:` overrides the
            # YAML key. The override is REQUIRED to disambiguate cross-kind
            # collisions (e.g. `passthrough` guidance vs control); within a
            # single kind, sharing an id is still a structural error.
            runtime_id = algo_spec.get("id", algo_id)
            if not isinstance(runtime_id, str) or not runtime_id:
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' has invalid id override "
                    f"{runtime_id!r} — must be a non-empty string")
            id_kind_key = (runtime_id, algo_spec["kind"])
            if id_kind_key in seen_id_kind:
                raise MdbSchemaError(
                    f"algorithm '{algo_id}' duplicates (id, kind) = "
                    f"{id_kind_key!r} — two entries cannot share the same "
                    f"runtime id under the same kind. Either use a different "
                    f"id or different kind.")
            seen_id_kind.add(id_kind_key)

    # components section (R3.15.7 — SR-MDB-008). Optional today; once any
    # board references it, becomes a hard requirement via the BSP CI gate.
    if "components" in mdb:
        if not isinstance(mdb["components"], dict):
            raise MdbSchemaError("'components' must be a mapping")
        for comp_id, comp_spec in mdb["components"].items():
            if not isinstance(comp_spec, dict):
                raise MdbSchemaError(f"component '{comp_id}' is not a mapping")
            missing = REQUIRED_COMPONENT_KEYS - set(comp_spec.keys())
            if missing:
                raise MdbSchemaError(
                    f"component '{comp_id}' missing required keys: {sorted(missing)}")
            if comp_spec["kind"] not in VALID_COMPONENT_KINDS:
                raise MdbSchemaError(
                    f"component '{comp_id}' has invalid kind '{comp_spec['kind']}' "
                    f"— must be one of {sorted(VALID_COMPONENT_KINDS)}")
            if comp_spec["dal"] not in VALID_DAL:
                raise MdbSchemaError(
                    f"component '{comp_id}' has invalid dal '{comp_spec['dal']}'")
            if "rate_hz" in comp_spec:
                raise MdbSchemaError(
                    f"component '{comp_id}' must not declare rate_hz — "
                    "component cadence is retired; use SCHEDULER_RATES.yaml "
                    "or driver/runtime metadata")
            if not isinstance(comp_spec["srs_refs"], list) or not comp_spec["srs_refs"]:
                raise MdbSchemaError(
                    f"component '{comp_id}' must have non-empty srs_refs")


# ---------------------------------------------------------------------------
# Source loading
# ---------------------------------------------------------------------------
def load_mdb() -> Tuple[Dict[str, Any], str]:
    """Load and validate MDB.yaml; return (parsed_dict, sha256_hex)."""
    if not MDB_YAML_PATH.exists():
        raise FileNotFoundError(f"MDB source not found: {MDB_YAML_PATH}")
    raw = MDB_YAML_PATH.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()
    mdb = yaml.safe_load(raw)
    validate_mdb(mdb)
    return mdb, sha256


# ---------------------------------------------------------------------------
# Header banner — shared across all generated files
# ---------------------------------------------------------------------------
def banner_lines(
    *,
    comment_prefix: str,
    source_sha256: str,
    file_header_extras: Optional[List[str]] = None,
) -> List[str]:
    """Return banner lines with the given comment prefix (e.g. '//', '#').

    ``file_header_extras`` lets specific emitters (currently the C++ header)
    prepend SPDX / CATEGORY / @req lines BEFORE the generated banner so the
    AGENTS.md Rule #6/#22 gates accept generated files the same as
    hand-written ones (Rule #61 universal scope — no founding-instance-only
    coverage).
    """
    p = comment_prefix
    head: List[str] = []
    if file_header_extras:
        head.extend(f"{p} {line}" for line in file_header_extras)
    return head + [
        f"{p} ============================================================================",
        f"{p} GENERATED FILE — DO NOT EDIT BY HAND",
        f"{p} ----------------------------------------------------------------------------",
        f"{p} Source       : docs/system/MDB.yaml",
        f"{p} Source SHA256: {source_sha256}",
        f"{p} Generator    : tools/mdb_codegen.py",
        f"{p} Re-generate  : python tools/mdb_codegen.py",
        f"{p} CI gate      : python tools/mdb_codegen.py --check",
        f"{p} ============================================================================",
        "",
    ]


# ---------------------------------------------------------------------------
# C++ emitter
# ---------------------------------------------------------------------------
_CPP_TYPE_MAP = {
    "double": "double",
    "float": "float",
    "int32": "std::int32_t",
    "int64": "std::int64_t",
    "uint32": "std::uint32_t",
    "uint64": "std::uint64_t",
    "bool": "bool",
    "string": "std::string_view",
}


def _cpp_escape(s: str) -> str:
    """Escape a string for embedding inside a C++ string literal."""
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _format_double_cpp(x: float) -> str:
    """Format a floating-point number deterministically for C++ literals."""
    # Use repr to preserve precision; %g would lose digits.
    s = repr(float(x))
    if "." not in s and "e" not in s and "E" not in s and "inf" not in s and "nan" not in s:
        s += ".0"
    return s


def emit_cpp(mdb: Dict[str, Any], source_sha256: str) -> str:
    """Emit the C++ header text from the parsed MDB.yaml."""
    lines: List[str] = []
    lines.extend(
        banner_lines(
            comment_prefix="//",
            source_sha256=source_sha256,
            file_header_extras=[
                # Rule #6/#22 file-header completeness — Rule #61 universal
                # scope (gate must apply to headers, not just .cpp).
                "SPDX-License-Identifier: Apache-2.0",
                "@req SR-MDB-CODEGEN-001",
                "CATEGORY: flight_essential",
            ],
        )
    )
    lines.append("#pragma once")
    lines.append("")
    lines.append("#include <array>")
    lines.append("#include <cstdint>")
    lines.append("#include <string_view>")
    lines.append("")
    lines.append("namespace jihad::mdb::generated {")
    lines.append("")
    lines.append("// MDB schema version + source hash for runtime cross-checks.")
    lines.append(f'inline constexpr std::string_view kSchemaSha256 = "{source_sha256}";')
    version = mdb["mdb_version"]
    lines.append(f"inline constexpr int kSchemaMajor = {int(version['major'])};")
    lines.append(f"inline constexpr int kSchemaMinor = {int(version['minor'])};")
    lines.append(f"inline constexpr int kSchemaPatch = {int(version.get('patch', 0))};")
    lines.append("")

    lines.append("// Parameter metadata (one struct entry per MDB parameter).")
    lines.append("struct ParameterMeta {")
    lines.append("    std::string_view name;")
    lines.append("    std::string_view type;          // 'double', 'int32', ...")
    lines.append("    std::string_view unit;          // SI base unit")
    lines.append("    double           range_min;     // ignored when has_range == false")
    lines.append("    double           range_max;     // ignored when has_range == false")
    lines.append("    bool             has_range;     // false for bool/string/enum-string")
    lines.append("    char             dal;           // 'A' | 'B' | 'C' | 'D'")
    lines.append("    std::string_view category;      // grouping for UI")
    lines.append("    double           rate_hz;       // 0.0 = static config")
    lines.append("    double           default_value; // numeric tuning default")
    lines.append("    bool             has_default;   // false when YAML omits default")
    lines.append("    std::string_view description_en;")
    lines.append("    std::string_view description_ar;")
    lines.append("};")
    lines.append("")

    params = mdb["parameters"]
    sorted_names = sorted(params.keys())
    lines.append(f"inline constexpr std::size_t kParameterCount = {len(sorted_names)};")
    lines.append("")
    lines.append("inline constexpr std::array<ParameterMeta, kParameterCount> kParameters = {{")

    for name in sorted_names:
        spec = params[name]
        rng = spec.get("range")
        has_range = rng is not None and spec["type"] in NUMERIC_TYPES
        rmin = _format_double_cpp(rng[0]) if has_range else "0.0"
        rmax = _format_double_cpp(rng[1]) if has_range else "0.0"
        category = spec.get("category", "")
        rate_hz = float(spec.get("rate_hz", 0.0))
        default = spec.get("default")
        has_default = default is not None and spec["type"] in NUMERIC_TYPES
        default_value = _format_double_cpp(default) if has_default else "0.0"
        lines.append("    ParameterMeta{")
        lines.append(f'        "{name}",')
        lines.append(f'        "{_cpp_escape(spec["type"])}",')
        lines.append(f'        "{_cpp_escape(spec["unit"])}",')
        lines.append(f"        {rmin}, {rmax}, {'true' if has_range else 'false'},")
        lines.append(f"        '{spec['dal']}',")
        lines.append(f'        "{_cpp_escape(category)}",')
        lines.append(f"        {_format_double_cpp(rate_hz)},")
        lines.append(f"        {default_value}, {'true' if has_default else 'false'},")
        lines.append(f'        "{_cpp_escape(spec["description_en"])}",')
        lines.append(f'        "{_cpp_escape(spec["description_ar"])}"')
        lines.append("    },")
    lines.append("}};")
    lines.append("")

    lines.append("// Linear lookup is fine — the parameter set is small (<200) and the C++")
    lines.append("// runtime caches the result; switch to perfect-hash if profiling shows hot.")
    lines.append("constexpr ParameterMeta const* find_parameter(std::string_view name) {")
    lines.append("    for (auto const& p : kParameters) {")
    lines.append("        if (p.name == name) return &p;")
    lines.append("    }")
    lines.append("    return nullptr;")
    lines.append("}")
    lines.append("")

    cmds = mdb["commands"]
    sorted_cmds = sorted(cmds.keys())
    lines.append("// Algorithm metadata (R3.15.6 — wizard-facing catalog).")
    lines.append("struct AlgorithmMeta {")
    lines.append("    std::string_view id;")
    lines.append("    std::string_view kind;          // 'guidance' | 'control' | ...")
    lines.append("    std::string_view label;")
    lines.append("    std::string_view availability;  // 'available' | 'beta' | ...")
    lines.append("    char             dal;")
    lines.append("    std::string_view description_en;")
    lines.append("};")
    lines.append("")

    algos = mdb.get("algorithms") or {}
    sorted_algos = sorted(algos.keys())
    lines.append(f"inline constexpr std::size_t kAlgorithmCount = {len(sorted_algos)};")
    lines.append("")
    lines.append("inline constexpr std::array<AlgorithmMeta, kAlgorithmCount> kAlgorithms = {{")
    for aid in sorted_algos:
        aspec = algos[aid]
        # J-NCS.A2 — honor optional `id:` override; default to YAML key.
        runtime_id = aspec.get("id", aid)
        lines.append("    AlgorithmMeta{")
        lines.append(f'        "{_cpp_escape(runtime_id)}",')
        lines.append(f'        "{_cpp_escape(aspec["kind"])}",')
        lines.append(f'        "{_cpp_escape(aspec["label"])}",')
        lines.append(f'        "{_cpp_escape(aspec["availability"])}",')
        lines.append(f"        '{aspec['dal']}',")
        lines.append(f'        "{_cpp_escape(aspec["description_en"])}"')
        lines.append("    },")
    lines.append("}};")
    lines.append("")

    # Component metadata (R3.15.7 — board hardware slot identities).
    # R3.15.7-ext-3: srs_refs encoded via flat kSrsRefs + [offset, count)
    # slice so each ComponentMeta stays trivially constexpr.
    lines.append("// Component metadata (R3.15.7 — board hardware slot catalog).")
    lines.append("struct ComponentMeta {")
    lines.append("    std::string_view id;")
    lines.append("    std::string_view kind;          // 'fc' | 'imu' | 'gps' | ...")
    lines.append("    std::string_view label;")
    lines.append("    char             dal;")
    lines.append("    std::string_view description_en;")
    lines.append("    std::string_view description_ar;")
    lines.append("    // R3.15.7-ext-3 — indices into kSrsRefs: srs_refs_offset")
    lines.append("    // is the first valid element, srs_refs_count is how many.")
    lines.append("    std::uint16_t    srs_refs_offset;")
    lines.append("    std::uint16_t    srs_refs_count;")
    lines.append("};")
    lines.append("")

    components = mdb.get("components") or {}
    sorted_components = sorted(components.keys())

    # Pre-compute the flat SR refs array and per-component slices so the
    # ComponentMeta entries can reference stable offsets.
    flat_srs: List[str] = []
    srs_slices: Dict[str, tuple] = {}
    for cid in sorted_components:
        refs = tuple(components[cid].get("srs_refs", ()) or ())
        srs_slices[cid] = (len(flat_srs), len(refs))
        flat_srs.extend(refs)

    lines.append(f"inline constexpr std::size_t kSrsRefsTotal = {len(flat_srs)};")
    lines.append("")
    lines.append("inline constexpr std::array<std::string_view, kSrsRefsTotal> kSrsRefs = {{")
    for sr in flat_srs:
        lines.append(f'    "{_cpp_escape(sr)}",')
    lines.append("}};")
    lines.append("")

    lines.append(f"inline constexpr std::size_t kComponentCount = {len(sorted_components)};")
    lines.append("")
    lines.append("inline constexpr std::array<ComponentMeta, kComponentCount> kComponents = {{")
    for cid in sorted_components:
        cspec = components[cid]
        off, count = srs_slices[cid]
        lines.append("    ComponentMeta{")
        lines.append(f'        "{cid}",')
        lines.append(f'        "{_cpp_escape(cspec["kind"])}",')
        lines.append(f'        "{_cpp_escape(cspec["label"])}",')
        lines.append(f"        '{cspec['dal']}',")
        lines.append(f'        "{_cpp_escape(cspec["description_en"])}",')
        lines.append(f'        "{_cpp_escape(cspec["description_ar"])}",')
        lines.append(f"        static_cast<std::uint16_t>({off}),")
        lines.append(f"        static_cast<std::uint16_t>({count})")
        lines.append("    },")
    lines.append("}};")
    lines.append("")

    # R3.15.7-ext-2 — Linear-scan lookup mirroring find_parameter.
    lines.append("constexpr ComponentMeta const* find_component(std::string_view id) {")
    lines.append("    for (auto const& c : kComponents) {")
    lines.append("        if (c.id == id) return &c;")
    lines.append("    }")
    lines.append("    return nullptr;")
    lines.append("}")
    lines.append("")

    lines.append("// Command metadata.")
    lines.append("struct CommandMeta {")
    lines.append("    std::string_view name;")
    lines.append("    bool             verification_required;")
    lines.append("    char             dal;")
    lines.append("    std::string_view description_en;")
    lines.append("    std::string_view description_ar;")
    lines.append("};")
    lines.append("")
    lines.append(f"inline constexpr std::size_t kCommandCount = {len(sorted_cmds)};")
    lines.append("")
    lines.append("inline constexpr std::array<CommandMeta, kCommandCount> kCommands = {{")
    for cname in sorted_cmds:
        cspec = cmds[cname]
        lines.append("    CommandMeta{")
        lines.append(f'        "{cname}",')
        lines.append(f"        {'true' if cspec['verification_required'] else 'false'},")
        lines.append(f"        '{cspec['dal']}',")
        lines.append(f'        "{_cpp_escape(cspec["description_en"])}",')
        lines.append(f'        "{_cpp_escape(cspec.get("description_ar", ""))}"')
        lines.append("    },")
    lines.append("}};")
    lines.append("")
    lines.append("}  // namespace jihad::mdb::generated")
    lines.append("")  # trailing newline

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Python emitter
# ---------------------------------------------------------------------------
def _format_repr(value: Any) -> str:
    """Deterministic repr for primitives, lists, and nested dicts."""
    if isinstance(value, dict):
        items = ", ".join(f"{_format_repr(k)}: {_format_repr(v)}" for k, v in sorted(value.items()))
        return "{" + items + "}"
    if isinstance(value, list):
        items = ", ".join(_format_repr(v) for v in value)
        return "[" + items + "]"
    return repr(value)


def emit_py(mdb: Dict[str, Any], source_sha256: str) -> str:
    """Emit the Python module text from the parsed MDB.yaml."""
    lines: List[str] = []
    lines.extend(banner_lines(comment_prefix="#", source_sha256=source_sha256))
    lines.append('"""Generated MDB parameter and command catalog (R3.15.2).')
    lines.append("")
    lines.append("Mirrors ``core_cpp/include/jihad/mdb/parameters_generated.hpp``.")
    lines.append("Both files are produced by ``tools/mdb_codegen.py`` from the same")
    lines.append("``docs/system/MDB.yaml`` source — keeping C++ and Python bit-exact.")
    lines.append('"""')
    lines.append("from __future__ import annotations")
    lines.append("")
    lines.append("from dataclasses import dataclass, field")
    lines.append("from typing import Optional, Tuple")
    lines.append("")
    lines.append(f'SCHEMA_SHA256: str = "{source_sha256}"')
    version = mdb["mdb_version"]
    lines.append(
        f"SCHEMA_VERSION: Tuple[int, int, int] = ("
        f"{int(version['major'])}, {int(version['minor'])}, {int(version.get('patch', 0))})"
    )
    lines.append("")

    lines.append("@dataclass(frozen=True)")
    lines.append("class ParameterMeta:")
    lines.append('    """One MDB parameter — read-only, hashable, comparable."""')
    lines.append("    name: str")
    lines.append("    type: str")
    lines.append("    unit: str")
    lines.append("    range: Optional[Tuple[float, float]]")
    lines.append("    dal: str")
    lines.append("    category: str")
    lines.append("    rate_hz: float")
    lines.append("    srs_refs: Tuple[str, ...]")
    lines.append("    description_en: str")
    lines.append("    description_ar: str")
    lines.append("    default: object | None = None")
    lines.append("")

    lines.append("@dataclass(frozen=True)")
    lines.append("class CommandArg:")
    lines.append('    """One argument of a command."""')
    lines.append("    name: str")
    lines.append("    type: str")
    lines.append("    range: Optional[Tuple[float, float]] = None")
    lines.append("    values: Tuple[str, ...] = field(default_factory=tuple)")
    lines.append("    max_length: Optional[int] = None")
    lines.append("")

    lines.append("@dataclass(frozen=True)")
    lines.append("class CommandMeta:")
    lines.append('    """One MDB command — read-only."""')
    lines.append("    name: str")
    lines.append("    args: Tuple[CommandArg, ...]")
    lines.append("    verification_required: bool")
    lines.append("    dal: str")
    lines.append("    srs_refs: Tuple[str, ...]")
    lines.append("    description_en: str")
    lines.append("    description_ar: str")
    lines.append("")

    params = mdb["parameters"]
    lines.append("PARAMETERS: dict[str, ParameterMeta] = {")
    for name in sorted(params.keys()):
        spec = params[name]
        rng = spec.get("range")
        if rng is not None and spec["type"] in NUMERIC_TYPES:
            range_repr = f"({float(rng[0])!r}, {float(rng[1])!r})"
        else:
            range_repr = "None"
        category = spec.get("category", "")
        rate_hz = float(spec.get("rate_hz", 0.0))
        srs = tuple(spec["srs_refs"])
        lines.append(f"    {name!r}: ParameterMeta(")
        lines.append(f"        name={name!r},")
        lines.append(f"        type={spec['type']!r},")
        lines.append(f"        unit={spec['unit']!r},")
        lines.append(f"        range={range_repr},")
        lines.append(f"        dal={spec['dal']!r},")
        lines.append(f"        category={category!r},")
        lines.append(f"        rate_hz={rate_hz!r},")
        lines.append(f"        srs_refs={srs!r},")
        lines.append(f"        description_en={spec['description_en']!r},")
        lines.append(f"        description_ar={spec['description_ar']!r},")
        lines.append(f"        default={spec.get('default')!r},")
        lines.append("    ),")
    lines.append("}")
    lines.append("")

    # Algorithms section (R3.15.6).
    lines.append("@dataclass(frozen=True)")
    lines.append("class AlgorithmMeta:")
    lines.append('    """One MDB algorithm catalog entry — read-only."""')
    lines.append("    id: str")
    lines.append("    kind: str")
    lines.append("    label: str")
    lines.append("    availability: str")
    lines.append("    dal: str")
    lines.append("    phases: Tuple[str, ...]")
    lines.append("    srs_refs: Tuple[str, ...]")
    lines.append("    description_en: str")
    lines.append("    description_ar: str")
    lines.append("")

    algos = mdb.get("algorithms") or {}
    lines.append("ALGORITHMS: dict[str, AlgorithmMeta] = {")
    for aid in sorted(algos.keys()):
        aspec = algos[aid]
        phases = tuple(aspec.get("phases") or ())
        srs = tuple(aspec["srs_refs"])
        # J-NCS.A2 — runtime `id` defaults to the YAML key but may be
        # overridden via an explicit `id:` field to disambiguate cross-kind
        # name collisions (e.g. `passthrough-control` YAML key with
        # `id: "passthrough"` so the wire name remains canonical even though
        # the YAML key is namespaced). Validation in `_validate_mdb` already
        # enforces (id, kind) uniqueness.
        runtime_id = aspec.get("id", aid)
        lines.append(f"    {aid!r}: AlgorithmMeta(")
        lines.append(f"        id={runtime_id!r},")
        lines.append(f"        kind={aspec['kind']!r},")
        lines.append(f"        label={aspec['label']!r},")
        lines.append(f"        availability={aspec['availability']!r},")
        lines.append(f"        dal={aspec['dal']!r},")
        lines.append(f"        phases={phases!r},")
        lines.append(f"        srs_refs={srs!r},")
        lines.append(f"        description_en={aspec['description_en']!r},")
        lines.append(f"        description_ar={aspec.get('description_ar', '')!r},")
        lines.append("    ),")
    lines.append("}")
    lines.append("")

    # Components section (R3.15.7 — SR-MDB-008).
    lines.append("@dataclass(frozen=True)")
    lines.append("class ComponentMeta:")
    lines.append('    """One MDB component — board hardware slot identity (read-only)."""')
    lines.append("    id: str")
    lines.append("    kind: str")
    lines.append("    label: str")
    lines.append("    dal: str")
    lines.append("    srs_refs: Tuple[str, ...]")
    lines.append("    description_en: str")
    lines.append("    description_ar: str")
    lines.append("")

    components = mdb.get("components") or {}
    lines.append("COMPONENTS: dict[str, ComponentMeta] = {")
    for cid in sorted(components.keys()):
        cspec = components[cid]
        srs = tuple(cspec["srs_refs"])
        lines.append(f"    {cid!r}: ComponentMeta(")
        lines.append(f"        id={cid!r},")
        lines.append(f"        kind={cspec['kind']!r},")
        lines.append(f"        label={cspec['label']!r},")
        lines.append(f"        dal={cspec['dal']!r},")
        lines.append(f"        srs_refs={srs!r},")
        lines.append(f"        description_en={cspec['description_en']!r},")
        lines.append(f"        description_ar={cspec['description_ar']!r},")
        lines.append("    ),")
    lines.append("}")
    lines.append("")

    cmds = mdb["commands"]
    lines.append("COMMANDS: dict[str, CommandMeta] = {")
    for cname in sorted(cmds.keys()):
        cspec = cmds[cname]
        lines.append(f"    {cname!r}: CommandMeta(")
        lines.append(f"        name={cname!r},")
        lines.append("        args=(")
        for arg in cspec.get("args") or []:
            arg_name = arg.get("name", "")
            arg_type = arg.get("type", "")
            arg_range = arg.get("range")
            arg_values = tuple(arg.get("values") or ())
            arg_maxlen = arg.get("max_length")
            range_repr = (
                f"({float(arg_range[0])!r}, {float(arg_range[1])!r})"
                if isinstance(arg_range, list) and len(arg_range) == 2
                else "None"
            )
            lines.append(
                "            CommandArg("
                f"name={arg_name!r}, type={arg_type!r}, range={range_repr}, "
                f"values={arg_values!r}, max_length={arg_maxlen!r}),"
            )
        lines.append("        ),")
        lines.append(f"        verification_required={bool(cspec['verification_required'])!r},")
        lines.append(f"        dal={cspec['dal']!r},")
        lines.append(f"        srs_refs={tuple(cspec['srs_refs'])!r},")
        lines.append(f"        description_en={cspec['description_en']!r},")
        lines.append(f"        description_ar={cspec.get('description_ar', '')!r},")
        lines.append("    ),")
    lines.append("}")
    lines.append("")

    lines.append("__all__ = [")
    lines.append('    "SCHEMA_SHA256",')
    lines.append('    "SCHEMA_VERSION",')
    lines.append('    "ParameterMeta",')
    lines.append('    "CommandArg",')
    lines.append('    "CommandMeta",')
    lines.append('    "AlgorithmMeta",')
    lines.append('    "ComponentMeta",')
    lines.append('    "PARAMETERS",')
    lines.append('    "COMMANDS",')
    lines.append('    "ALGORITHMS",')
    lines.append('    "COMPONENTS",')
    lines.append("]")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Protobuf emitter (J-R3.15.2-ext)
# ---------------------------------------------------------------------------
# Generates one .proto file with one message per parameter. Each message
# has the canonical `(timestamp_ns, value)` shape so that an MCAP channel
# named after the parameter id can use the corresponding message type.
# Foxglove Studio auto-discovers schemas embedded in the MCAP file.

# Map MDB types → proto3 scalar types.
PROTO_TYPE_MAP: Dict[str, str] = {
    "double": "double",
    "float":  "float",
    "int32":  "sint32",
    "int64":  "sint64",
    "uint32": "uint32",
    "uint64": "uint64",
    "bool":   "bool",
    "string": "string",
}


def _to_camel_case(snake: str) -> str:
    """Convert snake_case → CamelCase for proto message names."""
    return "".join(part.capitalize() for part in snake.split("_") if part)


def emit_proto(mdb: Dict[str, Any], source_sha256: str) -> str:
    """Emit the .proto schema text from the parsed MDB.yaml.

    @req SR-MDB-009 proto codegen for MCAP channel schemas
    """
    lines: List[str] = []
    lines.extend(banner_lines(comment_prefix="//", source_sha256=source_sha256))
    lines.append('syntax = "proto3";')
    lines.append("")
    lines.append("package jihad.mdb;")
    lines.append("")
    lines.append("// One message per parameter: canonical (timestamp_ns, value)")
    lines.append("// shape lets an MCAP channel named after the parameter id use")
    lines.append("// this message type. Foxglove Studio auto-discovers schemas")
    lines.append("// embedded in the MCAP file via these definitions.")
    lines.append("")

    parameters = mdb.get("parameters") or {}
    for name in sorted(parameters):
        spec = parameters[name]
        type_str = spec["type"]
        proto_type = PROTO_TYPE_MAP.get(type_str)
        if proto_type is None:
            raise MdbSchemaError(
                f"parameter '{name}': type '{type_str}' has no proto3 mapping")

        unit = spec.get("unit", "dimensionless")
        dal = spec["dal"]
        rng = spec.get("range")
        rate_hz = spec.get("rate_hz", "—")
        cls_name = _to_camel_case(name)

        lines.append(f"// {name}")
        lines.append(f"//   unit  : {unit}")
        lines.append(f"//   dal   : {dal}")
        lines.append(f"//   rate  : {rate_hz} Hz")
        if rng is not None and len(rng) == 2:
            lines.append(f"//   range : [{rng[0]}, {rng[1]}]")
        desc = spec.get("description_en", "")
        if desc:
            lines.append(f"//   {desc}")
        lines.append(f"message {cls_name} {{")
        lines.append("  int64 timestamp_ns = 1;")
        lines.append(f"  {proto_type} value = 2;")
        lines.append("}")
        lines.append("")

    # ParameterMeta — runtime-queryable metadata schema (mirrors the C++
    # ParameterMeta struct so that ground-station tooling can read MDB
    # metadata from the same binary stream as the live values).
    lines.append("// Generic metadata view (matches m13_py.mdb.ParameterMeta).")
    lines.append("// Useful when you want to write the metadata once at the")
    lines.append("// start of an MCAP file as an attachment.")
    lines.append("message ParameterMeta {")
    lines.append("  string name = 1;")
    lines.append('  string type = 2;')
    lines.append("  string unit = 3;")
    lines.append('  string dal = 4;')
    lines.append("  string category = 5;")
    lines.append("  double rate_hz = 6;")
    lines.append("  double range_min = 7;")
    lines.append("  double range_max = 8;")
    lines.append("  bool   has_range = 9;")
    lines.append("  string description_en = 10;")
    lines.append("  string description_ar = 11;")
    lines.append("  repeated string srs_refs = 12;")
    lines.append("}")
    lines.append("")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Foxglove WebSocket Protocol emitter (J-R3.15.2-fox)
# ---------------------------------------------------------------------------
# Foxglove WS Protocol uses a JSON Schema per channel. We emit a single
# JSON file with `schemas` + `channels` arrays so the live telemetry
# server can advertise capabilities to Foxglove Studio without manual
# topic registration.

# Map MDB types → JSON Schema types.
JSONSCHEMA_TYPE_MAP: Dict[str, Dict[str, Any]] = {
    "double": {"type": "number"},
    "float":  {"type": "number"},
    "int32":  {"type": "integer", "minimum": -2**31, "maximum": 2**31 - 1},
    "int64":  {"type": "integer"},
    "uint32": {"type": "integer", "minimum": 0, "maximum": 2**32 - 1},
    "uint64": {"type": "integer", "minimum": 0},
    "bool":   {"type": "boolean"},
    "string": {"type": "string"},
}


def emit_foxglove_schema(mdb: Dict[str, Any], source_sha256: str) -> str:
    """Emit Foxglove WebSocket Protocol schemas + channels JSON.

    @req SR-MDB-010 foxglove channel schemas
    """
    import json as _json

    parameters = mdb.get("parameters") or {}
    schemas: List[Dict[str, Any]] = []
    channels: List[Dict[str, Any]] = []
    for idx, name in enumerate(sorted(parameters), start=1):
        spec = parameters[name]
        type_str = spec["type"]
        value_schema = dict(JSONSCHEMA_TYPE_MAP[type_str])

        rng = spec.get("range")
        if rng is not None and len(rng) == 2 and type_str in NUMERIC_TYPES:
            value_schema["minimum"] = float(rng[0])
            value_schema["maximum"] = float(rng[1])

        schema_name = f"jihad.mdb.{_to_camel_case(name)}"
        schema_obj: Dict[str, Any] = {
            "type": "object",
            "title": schema_name,
            "description": spec.get("description_en", ""),
            "properties": {
                "timestamp_ns": {"type": "integer"},
                "value": value_schema,
            },
            "required": ["timestamp_ns", "value"],
            "x-mdb-unit": spec.get("unit", "dimensionless"),
            "x-mdb-dal": spec["dal"],
        }
        if "rate_hz" in spec:
            schema_obj["x-mdb-rate-hz"] = spec["rate_hz"]
        srs = spec.get("srs_refs") or []
        if srs:
            schema_obj["x-mdb-srs-refs"] = list(srs)

        schemas.append({
            "id": idx,
            "name": schema_name,
            "encoding": "jsonschema",
            "data": _json.dumps(schema_obj, sort_keys=True),
        })
        channels.append({
            "id": idx,
            "topic": f"/{name}",
            "encoding": "json",
            "schema_id": idx,
            "schema_name": schema_name,
        })

    payload = {
        "_generated_from": "docs/system/MDB.yaml",
        "_generator": "tools/mdb_codegen.py",
        "_source_sha256": source_sha256,
        "_warning": "DO NOT EDIT BY HAND — regenerate via mdb_codegen.py",
        "schemas": schemas,
        "channels": channels,
    }
    return _json.dumps(payload, indent=2, sort_keys=True) + "\n"


# ---------------------------------------------------------------------------
# XTCE emitter (J-R3.15.10)
# ---------------------------------------------------------------------------
# XTCE = XML Telemetric and Command Exchange (CCSDS standard). Allows
# external ground stations (Yamcs, COSMOS, ESA SCOS) to read JIHAD
# parameters without writing custom drivers. We emit a minimal XTCE
# document that captures parameter type + unit + range + valid values.

# Map MDB types → XTCE base types.
XTCE_TYPE_MAP: Dict[str, str] = {
    "double": "FloatParameterType",
    "float":  "FloatParameterType",
    "int32":  "IntegerParameterType",
    "int64":  "IntegerParameterType",
    "uint32": "IntegerParameterType",
    "uint64": "IntegerParameterType",
    "bool":   "BooleanParameterType",
    "string": "StringParameterType",
}


def _xml_escape(value: Any) -> str:
    """Minimal XML attribute/text escaping (XTCE is XML)."""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def emit_xtce(mdb: Dict[str, Any], source_sha256: str) -> str:
    """Emit a minimal XTCE 1.2 document for the MDB parameters.

    @req SR-MDB-011 XTCE export for ground-station interop
    """
    lines: List[str] = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append("<!--")
    for line in banner_lines(comment_prefix="  ", source_sha256=source_sha256):
        # banner_lines includes a trailing blank line; skip it inside XML comment.
        if line.strip():
            lines.append(line)
    lines.append("-->")
    lines.append('<SpaceSystem xmlns="http://www.omg.org/spec/XTCE/20180204"')
    lines.append('             xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"')
    lines.append('             name="jihad_mdb">')
    lines.append("  <TelemetryMetaData>")
    lines.append("    <ParameterTypeSet>")

    parameters = mdb.get("parameters") or {}
    sorted_params = sorted(parameters.items())

    # Emit one ParameterType per parameter (named "<name>_t").
    for name, spec in sorted_params:
        xtce_type = XTCE_TYPE_MAP[spec["type"]]
        unit = _xml_escape(spec.get("unit", "dimensionless"))
        type_name = f"{name}_t"
        if xtce_type == "FloatParameterType":
            lines.append(f'      <FloatParameterType name="{type_name}" sizeInBits="64">')
            lines.append(f'        <UnitSet><Unit>{unit}</Unit></UnitSet>')
            rng = spec.get("range")
            if rng is not None and len(rng) == 2:
                lines.append('        <ValidRange minInclusive="'
                             f'{_xml_escape(rng[0])}" maxInclusive="{_xml_escape(rng[1])}"/>')
            lines.append('      </FloatParameterType>')
        elif xtce_type == "IntegerParameterType":
            lines.append(f'      <IntegerParameterType name="{type_name}" sizeInBits="64">')
            lines.append(f'        <UnitSet><Unit>{unit}</Unit></UnitSet>')
            rng = spec.get("range")
            if rng is not None and len(rng) == 2:
                lines.append('        <ValidRange minInclusive="'
                             f'{_xml_escape(rng[0])}" maxInclusive="{_xml_escape(rng[1])}"/>')
            lines.append('      </IntegerParameterType>')
        elif xtce_type == "BooleanParameterType":
            lines.append(f'      <BooleanParameterType name="{type_name}"/>')
        else:  # StringParameterType
            lines.append(f'      <StringParameterType name="{type_name}"/>')

    lines.append("    </ParameterTypeSet>")
    lines.append("    <ParameterSet>")
    for name, spec in sorted_params:
        type_name = f"{name}_t"
        desc = _xml_escape(spec.get("description_en", ""))
        dal = _xml_escape(spec.get("dal", "D"))
        lines.append(f'      <Parameter name="{name}" parameterTypeRef="{type_name}">')
        lines.append('        <AliasSet>')
        lines.append(f'          <Alias nameSpace="dal" alias="{dal}"/>')
        lines.append('        </AliasSet>')
        if desc:
            lines.append(f'        <LongDescription>{desc}</LongDescription>')
        lines.append('      </Parameter>')
    lines.append("    </ParameterSet>")
    lines.append("  </TelemetryMetaData>")
    lines.append("</SpaceSystem>")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------
def write_if_changed(path: Path, content: str, *, quiet: bool = False) -> bool:
    """Write ``content`` to ``path`` only when it differs.

    Returns True if a write occurred, False otherwise.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        if not quiet:
            print(f"  unchanged  {path.relative_to(REPO_ROOT)}")
        return False
    path.write_text(content, encoding="utf-8")
    if not quiet:
        print(f"  WROTE      {path.relative_to(REPO_ROOT)}")
    return True


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MDB → C++/Python codegen.")
    parser.add_argument("--check", action="store_true",
                        help="Compare generated outputs to current files; exit 1 if drift.")
    parser.add_argument("--quiet", action="store_true", help="Suppress per-file messages.")
    args = parser.parse_args(argv)

    mdb, source_sha256 = load_mdb()
    cpp_text = emit_cpp(mdb, source_sha256)
    py_text = emit_py(mdb, source_sha256)
    proto_text = emit_proto(mdb, source_sha256)
    foxglove_text = emit_foxglove_schema(mdb, source_sha256)
    xtce_text = emit_xtce(mdb, source_sha256)

    targets = [
        (CPP_OUT_PATH, cpp_text),
        (PY_OUT_PATH, py_text),
        (PROTO_OUT_PATH, proto_text),
        (FOXGLOVE_OUT_PATH, foxglove_text),
        (XTCE_OUT_PATH, xtce_text),
    ]

    if args.check:
        drift: List[Path] = []
        for path, content in targets:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                drift.append(path)
        if drift:
            print("MDB codegen drift detected:")
            for p in drift:
                print(f"  - {p.relative_to(REPO_ROOT)}")
            print("Run: python tools/mdb_codegen.py")
            return 1
        if not args.quiet:
            print(f"MDB codegen OK ({len(mdb['parameters'])} parameters, "
                  f"{len(mdb['commands'])} commands, "
                  f"{len(mdb.get('algorithms') or {})} algorithms, "
                  f"{len(mdb.get('components') or {})} components, "
                  f"sha256={source_sha256[:12]}...)")
        return 0

    if not args.quiet:
        print(f"MDB codegen — sha256={source_sha256[:12]}...  "
              f"params={len(mdb['parameters'])}  commands={len(mdb['commands'])}  "
              f"algorithms={len(mdb.get('algorithms') or {})}  "
              f"components={len(mdb.get('components') or {})}")
    for path, content in targets:
        write_if_changed(path, content, quiet=args.quiet)
    if not args.quiet:
        print(f"  generated_at={datetime.now(timezone.utc).isoformat()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
