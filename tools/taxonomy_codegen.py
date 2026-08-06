#!/usr/bin/env python3
"""Vehicle Taxonomy Code Generator (J-R3.1.6.1, DAL B).

Reads ``shared/schemas/vehicle_taxonomy.yaml`` (the single source of truth)
and emits three derived artifacts that mirror its content field-for-field:

  * ``web/src/types/vehicle_taxonomy.generated.ts``        (TypeScript)
  * ``py_glue/m13_py/server/vehicle_taxonomy_generated.py`` (Pydantic Literal)
  * ``shared/schemas/vehicle_family_enum.generated.json``   (JSON Schema)

The generator is **idempotent** — running it twice with no source change
produces a zero-byte diff. CI enforces this via ``--check``: if the
on-disk artifacts diverge from what the generator would produce now,
the build fails (someone hand-edited a generated file or forgot to
regenerate after editing the YAML).

Usage::

    # write artifacts
    python3 tools/taxonomy_codegen.py

    # CI gate — exits 1 if drift detected
    python3 tools/taxonomy_codegen.py --check

References:
    - SR-DSN-TAXONOMY-001 (single source of truth)
    - SR-DSN-TAXONOMY-002 (no UI duplication)
    - SR-SCHEMA-002 (extended: family value enumeration)

@req SR-DSN-TAXONOMY-001
@req SR-DSN-TAXONOMY-002
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

# ---------------------------------------------------------------------------
# Paths (resolved relative to the repository root, NOT the current cwd).
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]

SOURCE_YAML = REPO_ROOT / "shared/schemas/vehicle_taxonomy.yaml"

OUT_TS = REPO_ROOT / "web/src/types/vehicle_taxonomy.generated.ts"
OUT_PY = REPO_ROOT / "py_glue/m13_py/server/vehicle_taxonomy_generated.py"
OUT_JSON = REPO_ROOT / "shared/schemas/vehicle_family_enum.generated.json"

# J-R7.63 — canonical launcher archetypes (Rule #18). Mirror of
# `LAUNCHER_ARCHETYPES` (web/src/types/rocket.ts) +
# `core_cpp/src/sim/launchers/launcher_registrations.cpp`. Used to validate
# every family's `applicable_launchers` against a closed set.
CANONICAL_LAUNCHER_ARCHETYPES: tuple[str, ...] = (
    "free_body", "rail", "tube", "soft_tube", "canister_vls",
    "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
)

# Banner included verbatim at the top of every generated file. The hash is
# computed at generation time and embedded so that artefact-vs-source drift is
# obvious from the file header alone.
GENERATED_BANNER_TS = """// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: shared/schemas/vehicle_taxonomy.yaml
// Generator: tools/taxonomy_codegen.py
// =============================================================================
// To regenerate: `python3 tools/taxonomy_codegen.py`
// CI enforces: `python3 tools/taxonomy_codegen.py --check` (exits 1 on drift)
// =============================================================================
"""

GENERATED_BANNER_PY = '''"""Auto-generated vehicle taxonomy — do not edit by hand.

Source: ``shared/schemas/vehicle_taxonomy.yaml``
Generator: ``tools/taxonomy_codegen.py``

To regenerate::

    python3 tools/taxonomy_codegen.py

CI enforces::

    python3 tools/taxonomy_codegen.py --check  # exits 1 on drift
"""
'''


# ---------------------------------------------------------------------------
# YAML loader
# ---------------------------------------------------------------------------
def load_taxonomy() -> dict[str, Any]:
    """Read and minimally validate the canonical taxonomy YAML."""
    if not SOURCE_YAML.exists():
        raise FileNotFoundError(
            f"Canonical taxonomy not found: {SOURCE_YAML}\n"
            "This file is required by SR-DSN-TAXONOMY-001."
        )
    with SOURCE_YAML.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)

    # Minimal structural validation — full schema validation is a separate
    # concern (test_taxonomy_data_coverage.py).
    required_keys = {"schema_version", "canonical_families", "display_groups", "mission_classes"}
    missing = required_keys - set(data.keys())
    if missing:
        raise ValueError(f"vehicle_taxonomy.yaml missing required keys: {sorted(missing)}")
    if data["schema_version"] != 1:
        raise ValueError(f"Unsupported schema_version: {data['schema_version']}")

    # Canonical-family ordering is preserved (yaml.safe_load on PyYAML returns
    # an ordered dict-equivalent on CPython 3.7+). Display-group references
    # are validated.
    valid_groups = {g["id"] for g in data["display_groups"]}
    valid_classes = {c["id"] for c in data["mission_classes"]}
    valid_launchers = set(CANONICAL_LAUNCHER_ARCHETYPES)
    family_to_group: dict[str, str] = {}
    for fam in data["canonical_families"]:
        if fam["display_group"] not in valid_groups:
            raise ValueError(
                f"family {fam['id']!r} references unknown display_group "
                f"{fam['display_group']!r}"
            )
        if fam["typical_staging"] not in valid_classes:
            raise ValueError(
                f"family {fam['id']!r} references unknown typical_staging "
                f"{fam['typical_staging']!r}"
            )
        # J-R7.63 — Rule #18 launcher compatibility (SSOT for derivation).
        launchers = fam.get("applicable_launchers")
        if not isinstance(launchers, list) or not launchers:
            raise ValueError(
                f"family {fam['id']!r} missing/empty applicable_launchers "
                "(Rule #18 — every family must declare its launch platforms)"
            )
        unknown = [lt for lt in launchers if lt not in valid_launchers]
        if unknown:
            raise ValueError(
                f"family {fam['id']!r} applicable_launchers has unknown "
                f"archetype(s) {unknown}; valid: {sorted(valid_launchers)}"
            )
        if "free_body" not in launchers:
            raise ValueError(
                f"family {fam['id']!r} applicable_launchers must include "
                "'free_body' (Rule #34 — the operator can always run a "
                "vehicle unconstrained for sandbox/training)"
            )
        family_to_group[fam["id"]] = fam["display_group"]

    # Every display_group MUST declare a default_family that exists and lives
    # in the same group. Catches typos before they ship to the UI.
    for grp in data["display_groups"]:
        default = grp.get("default_family")
        if default is None:
            raise ValueError(f"display_group {grp['id']!r} missing default_family")
        if default not in family_to_group:
            raise ValueError(
                f"display_group {grp['id']!r} default_family {default!r} "
                "is not a known canonical family"
            )
        if family_to_group[default] != grp["id"]:
            raise ValueError(
                f"display_group {grp['id']!r} default_family {default!r} "
                f"belongs to a different group ({family_to_group[default]!r})"
            )
    return data


# ---------------------------------------------------------------------------
# TypeScript emitter
# ---------------------------------------------------------------------------
def emit_typescript(data: dict[str, Any]) -> str:
    """Build the ``.generated.ts`` artefact as a single string."""
    families = data["canonical_families"]
    groups = sorted(data["display_groups"], key=lambda g: g["order"])
    classes = data["mission_classes"]

    lines: list[str] = [GENERATED_BANNER_TS, ""]

    # Canonical family enum (string-literal union, frozen const array).
    lines.append("export const CANONICAL_FAMILIES = [")
    for fam in families:
        lines.append(f"  {fam['id']!r},")
    lines.append("] as const")
    lines.append("export type CanonicalFamily = typeof CANONICAL_FAMILIES[number]")
    lines.append("")

    # Display groups (5 high-level categories shown in wizard).
    lines.append("export const DISPLAY_GROUPS = [")
    for grp in groups:
        lines.append(f"  {grp['id']!r},")
    lines.append("] as const")
    lines.append("export type DisplayGroup = typeof DISPLAY_GROUPS[number]")
    lines.append("")

    # Mission classes (staging structure only — no family duplication).
    lines.append("export const MISSION_CLASSES = [")
    for cls in classes:
        lines.append(f"  {cls['id']!r},")
    lines.append("] as const")
    lines.append("export type MissionClass = typeof MISSION_CLASSES[number]")
    lines.append("")

    # Family metadata (label, description, group, typical staging).
    lines.append("export interface CanonicalFamilyMeta {")
    lines.append("  readonly id: CanonicalFamily")
    lines.append("  readonly displayGroup: DisplayGroup")
    lines.append("  readonly label: string")
    lines.append("  readonly description: string")
    lines.append("  readonly typicalStaging: MissionClass")
    lines.append("}")
    lines.append("")
    lines.append("export const FAMILY_META: Record<CanonicalFamily, CanonicalFamilyMeta> = {")
    for fam in families:
        lines.append(f"  {fam['id']}: {{")
        lines.append(f"    id: {fam['id']!r},")
        lines.append(f"    displayGroup: {fam['display_group']!r},")
        lines.append(f"    label: {fam['label']!r},")
        lines.append(f"    description: {fam['description']!r},")
        lines.append(f"    typicalStaging: {fam['typical_staging']!r},")
        lines.append("  },")
    lines.append("}")
    lines.append("")

    # Display-group metadata (label, description).
    lines.append("export interface DisplayGroupMeta {")
    lines.append("  readonly id: DisplayGroup")
    lines.append("  readonly label: string")
    lines.append("  readonly description: string")
    lines.append("  readonly order: number")
    lines.append("  readonly defaultFamily: CanonicalFamily")
    lines.append("}")
    lines.append("")
    lines.append("export const GROUP_META: Record<DisplayGroup, DisplayGroupMeta> = {")
    for grp in groups:
        lines.append(f"  {grp['id']}: {{")
        lines.append(f"    id: {grp['id']!r},")
        lines.append(f"    label: {grp['label']!r},")
        lines.append(f"    description: {grp['description']!r},")
        lines.append(f"    order: {grp['order']},")
        lines.append(f"    defaultFamily: {grp['default_family']!r},")
        lines.append("  },")
    lines.append("}")
    lines.append("")

    # Mission-class metadata (staging count helper).
    lines.append("export interface MissionClassMeta {")
    lines.append("  readonly id: MissionClass")
    lines.append("  readonly label: string")
    lines.append("  readonly description: string")
    lines.append("  readonly numStages: number")
    lines.append("}")
    lines.append("")
    lines.append("export const CLASS_META: Record<MissionClass, MissionClassMeta> = {")
    for cls in classes:
        # quote keys that contain hyphens (which TypeScript object literals
        # otherwise reject as identifiers).
        key = f"'{cls['id']}'" if "-" in cls["id"] else cls["id"]
        lines.append(f"  {key}: {{")
        lines.append(f"    id: {cls['id']!r},")
        lines.append(f"    label: {cls['label']!r},")
        lines.append(f"    description: {cls['description']!r},")
        lines.append(f"    numStages: {cls['num_stages']},")
        lines.append("  },")
    lines.append("}")
    lines.append("")

    # Convenience: families grouped by display group, in YAML order.
    lines.append("export const FAMILIES_BY_GROUP: Record<DisplayGroup, readonly CanonicalFamily[]> = {")
    for grp in groups:
        members = [f["id"] for f in families if f["display_group"] == grp["id"]]
        rendered = ", ".join(repr(m) for m in members)
        lines.append(f"  {grp['id']}: [{rendered}] as const,")
    lines.append("}")
    lines.append("")

    # J-R7.63 — Rule #18 launcher compatibility: archetypes each family may
    # fire from. Values are launcher archetype ids (mirror of
    # LAUNCHER_ARCHETYPES in web/src/types/rocket.ts). `free_body` is in every
    # set (Rule #34 — unconstrained sandbox run is always allowed). The server
    # derives each rocket's applicable_launcher_types from this map; the TS copy
    # keeps Py↔TS parity for any client-side use.
    lines.append("export const FAMILY_LAUNCHERS: Record<CanonicalFamily, readonly string[]> = {")
    for fam in families:
        rendered = ", ".join(repr(lt) for lt in fam["applicable_launchers"])
        lines.append(f"  {fam['id']}: [{rendered}] as const,")
    lines.append("}")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Python emitter
# ---------------------------------------------------------------------------
def emit_python(data: dict[str, Any]) -> str:
    """Build the ``.generated.py`` artefact as a single string."""
    families = data["canonical_families"]
    groups = sorted(data["display_groups"], key=lambda g: g["order"])
    classes = data["mission_classes"]

    lines: list[str] = [GENERATED_BANNER_PY, ""]
    lines.append("from __future__ import annotations")
    lines.append("")
    lines.append("from typing import Final, Literal")
    lines.append("")

    # Canonical family Literal (Pydantic accepts this directly).
    fam_ids = [f["id"] for f in families]
    fam_literal = ", ".join(repr(f) for f in fam_ids)
    lines.append(f"CanonicalFamily = Literal[{fam_literal}]")
    lines.append("")
    lines.append("CANONICAL_FAMILIES: Final[tuple[CanonicalFamily, ...]] = (")
    for fid in fam_ids:
        lines.append(f"    {fid!r},")
    lines.append(")")
    lines.append("")

    # Display groups.
    grp_ids = [g["id"] for g in groups]
    grp_literal = ", ".join(repr(g) for g in grp_ids)
    lines.append(f"DisplayGroup = Literal[{grp_literal}]")
    lines.append("")
    lines.append("DISPLAY_GROUPS: Final[tuple[DisplayGroup, ...]] = (")
    for gid in grp_ids:
        lines.append(f"    {gid!r},")
    lines.append(")")
    lines.append("")

    # Mission classes.
    cls_ids = [c["id"] for c in classes]
    cls_literal = ", ".join(repr(c) for c in cls_ids)
    lines.append(f"MissionClass = Literal[{cls_literal}]")
    lines.append("")
    lines.append("MISSION_CLASSES: Final[tuple[MissionClass, ...]] = (")
    for cid in cls_ids:
        lines.append(f"    {cid!r},")
    lines.append(")")
    lines.append("")

    # Family metadata mapping.
    lines.append("FAMILY_META: Final[dict[CanonicalFamily, dict[str, object]]] = {")
    for fam in families:
        lines.append(f"    {fam['id']!r}: {{")
        lines.append(f"        'id': {fam['id']!r},")
        lines.append(f"        'display_group': {fam['display_group']!r},")
        lines.append(f"        'label': {fam['label']!r},")
        lines.append(f"        'description': {fam['description']!r},")
        lines.append(f"        'typical_staging': {fam['typical_staging']!r},")
        lines.append("    },")
    lines.append("}")
    lines.append("")

    # Display-group metadata.
    lines.append("GROUP_META: Final[dict[DisplayGroup, dict[str, object]]] = {")
    for grp in groups:
        lines.append(f"    {grp['id']!r}: {{")
        lines.append(f"        'id': {grp['id']!r},")
        lines.append(f"        'label': {grp['label']!r},")
        lines.append(f"        'description': {grp['description']!r},")
        lines.append(f"        'order': {grp['order']},")
        lines.append(f"        'default_family': {grp['default_family']!r},")
        lines.append("    },")
    lines.append("}")
    lines.append("")

    # Mission-class metadata.
    lines.append("CLASS_META: Final[dict[MissionClass, dict[str, object]]] = {")
    for cls in classes:
        lines.append(f"    {cls['id']!r}: {{")
        lines.append(f"        'id': {cls['id']!r},")
        lines.append(f"        'label': {cls['label']!r},")
        lines.append(f"        'description': {cls['description']!r},")
        lines.append(f"        'num_stages': {cls['num_stages']},")
        lines.append("    },")
    lines.append("}")
    lines.append("")

    # Families grouped by display group.
    lines.append("FAMILIES_BY_GROUP: Final[dict[DisplayGroup, tuple[CanonicalFamily, ...]]] = {")
    for grp in groups:
        members = [f["id"] for f in families if f["display_group"] == grp["id"]]
        rendered = ", ".join(repr(m) for m in members)
        trailing = "," if len(members) == 1 else ""
        lines.append(f"    {grp['id']!r}: ({rendered}{trailing}),")
    lines.append("}")
    lines.append("")

    # J-R7.63 — Rule #18 launcher compatibility: the SSOT consumed by
    # rockets.py (derive applicable_launcher_types), universal_spec.py (validate
    # guard) and _warnings.py (run-path sandbox warning). `free_body` is in
    # every set (Rule #34 unconstrained sandbox run is always allowed).
    lines.append("FAMILY_LAUNCHERS: Final[dict[CanonicalFamily, tuple[str, ...]]] = {")
    for fam in families:
        launchers = fam["applicable_launchers"]
        rendered = ", ".join(repr(lt) for lt in launchers)
        trailing = "," if len(launchers) == 1 else ""
        lines.append(f"    {fam['id']!r}: ({rendered}{trailing}),")
    lines.append("}")
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# JSON Schema emitter
# ---------------------------------------------------------------------------
def emit_json_schema(data: dict[str, Any]) -> str:
    """Build the JSON Schema enum fragment.

    Designed to be referenced from ``universal_spec_v2.json`` via
    ``$ref: "vehicle_family_enum.generated.json#/$defs/CanonicalFamily"`` once
    the schema split is implemented (R3.1.6.4 — out of scope for this session).
    """
    families = data["canonical_families"]
    classes = data["mission_classes"]
    groups = data["display_groups"]

    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://jihad.local/schemas/vehicle_family_enum.generated.json",
        "title": "Vehicle Taxonomy — Canonical Enums (Generated)",
        "description": (
            "Auto-generated from shared/schemas/vehicle_taxonomy.yaml. "
            "Do not edit by hand. Run `python3 tools/taxonomy_codegen.py` to "
            "regenerate. CI enforces idempotency via `--check`."
        ),
        "$defs": {
            "CanonicalFamily": {
                "type": "string",
                "enum": [f["id"] for f in families],
                "description": "Authoritative vehicle.family identifier.",
            },
            "DisplayGroup": {
                "type": "string",
                "enum": [g["id"] for g in sorted(groups, key=lambda x: x["order"])],
                "description": "UI display category for Stage 1.0 wizard.",
            },
            "MissionClass": {
                "type": "string",
                "enum": [c["id"] for c in classes],
                "description": "Staging structure (independent of family).",
            },
        },
    }
    # Stable, compact-ish JSON: 2-space indent + sorted top-level keys is
    # *not* applied (we want the order above), but each enum array is
    # already deterministic via YAML order.
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------
def _ensure_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _write_if_changed(path: Path, content: str, *, check: bool) -> bool:
    """Write ``content`` to ``path`` (creating dirs).

    Returns ``True`` if the on-disk content already matched (no drift).
    In ``--check`` mode we never write; we only compare.
    """
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    if existing == content:
        return True
    if check:
        sys.stderr.write(
            f"[taxonomy_codegen] DRIFT in {path.relative_to(REPO_ROOT)}\n"
        )
        if existing is None:
            sys.stderr.write("    (file does not exist on disk)\n")
        return False
    _ensure_dir(path)
    path.write_text(content, encoding="utf-8")
    return False  # written (so caller knows to log it)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 if any generated file would change (CI gate)",
    )
    args = parser.parse_args(argv)

    data = load_taxonomy()
    artefacts: list[tuple[Path, str]] = [
        (OUT_TS, emit_typescript(data)),
        (OUT_PY, emit_python(data)),
        (OUT_JSON, emit_json_schema(data)),
    ]

    drift = False
    for path, content in artefacts:
        unchanged = _write_if_changed(path, content, check=args.check)
        if not args.check and not unchanged:
            print(f"[taxonomy_codegen] wrote {path.relative_to(REPO_ROOT)}")
        if args.check and not unchanged:
            drift = True

    if args.check:
        if drift:
            sys.stderr.write(
                "\n[taxonomy_codegen] FAIL: regenerate via "
                "`python3 tools/taxonomy_codegen.py`\n"
            )
            return 1
        print(f"[taxonomy_codegen] OK — {len(artefacts)} artefacts in sync")
    return 0


if __name__ == "__main__":
    sys.exit(main())
