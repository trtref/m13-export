#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
JIHAD — Hardware Catalog Validator (Sprint 0a)
==============================================

Validates ``data/hw_catalog/`` YAML files against the JSON Schemas in
``data/hw_catalog/_schema/``.

This validator implements:

  * **SR-HW-CAT-001** — schema validation gate (CI fails on schema drift,
                        missing required field, unknown enum, broken xref).
  * **SR-HW-CAT-002** — semantic version pinning (`schema_version` field on
                        every entry must exist in `_schema/version.yaml`).

Files validated:

  * ``data/hw_catalog/boards.yaml``         → list of board entries
                                                 (schema: ``board_v1.yaml``)
  * ``data/hw_catalog/sensors.yaml``        → list of sensor entries
                                                 (schema: ``sensor_v1.yaml``)
  * ``data/hw_catalog/protocols.yaml``      → list of protocol entries
                                                 (schema: ``protocol_v1.yaml``)
  * ``data/hw_catalog/compatibility.yaml``  → single compatibility object
                                                 (schema: ``compatibility_v1.yaml``)

Cross-reference checks (run AFTER per-file schema validation):

  * Every ``compatibility_matrix.board_sensor[].board_id`` must reference
    a known ``catalog_id`` in ``boards.yaml`` (or be ``"*"`` wildcard).
  * Every ``compatibility_matrix.board_sensor[].sensor_id`` must reference
    a known ``catalog_id`` in ``sensors.yaml`` (or be ``"*"``).
  * Every ``compatibility_matrix.board_protocol[].protocol_id`` must
    reference a known ``catalog_id`` in ``protocols.yaml`` (or be ``"*"``).
  * Every ``board.l1_manifest_path`` (if present) must point to an
    existing file under ``embedded/boards/``.
  * Every ``sensor.bus_options[].protocol`` (if present) must reference
    a known ``protocol.catalog_id``.

Usage::

    # Validate the whole catalog (default mode)
    python3 tools/hw_catalog_validate.py

    # Validate only specific files
    python3 tools/hw_catalog_validate.py --boards data/hw_catalog/boards.yaml

    # Quiet mode (only failures)
    python3 tools/hw_catalog_validate.py --quiet

    # Allow empty catalog (Sprint 0a: catalog files do not exist yet,
    # only schemas. CI uses --allow-empty so the gate doesn't fail before
    # Sprint 1a / 2a populate the catalog).
    python3 tools/hw_catalog_validate.py --allow-empty

@req SR-HW-CAT-001, SR-HW-CAT-002
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-not-found]
except ImportError:
    print(
        "ERROR: PyYAML is required. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

# `jsonschema` is preferred but optional. Fall back to a hand-written
# validator that covers the v1 schema's required fields + enums. Both
# paths must produce identical pass/fail outcomes for the v1 catalog set.
try:
    import jsonschema  # type: ignore[import-not-found]
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CATALOG_DIR = REPO_ROOT / "data" / "hw_catalog"
SCHEMA_DIR = CATALOG_DIR / "_schema"

BOARDS_FILE = CATALOG_DIR / "boards.yaml"
SENSORS_FILE = CATALOG_DIR / "sensors.yaml"
PROTOCOLS_FILE = CATALOG_DIR / "protocols.yaml"
COMPAT_FILE = CATALOG_DIR / "compatibility.yaml"

VERSION_FILE = SCHEMA_DIR / "version.yaml"

SEMVER_RE = re.compile(r"^1\.[0-9]+\.[0-9]+$")


# ---------------------------------------------------------------------------
# Hand-written validator (fallback when jsonschema is unavailable)
# ---------------------------------------------------------------------------

class ValidationError(Exception):
    """Raised when an entry does not satisfy its schema."""


def _require(d: dict, key: str, ctx: str) -> Any:
    if key not in d:
        raise ValidationError(f"{ctx}: missing required field '{key}'")
    return d[key]


def _check_type(value: Any, expected: type | tuple, ctx: str) -> None:
    if not isinstance(value, expected):
        names = (
            expected.__name__
            if isinstance(expected, type)
            else "/".join(t.__name__ for t in expected)
        )
        raise ValidationError(
            f"{ctx}: expected {names}, got {type(value).__name__}"
        )


def _check_enum(value: Any, allowed: set, ctx: str) -> None:
    if value not in allowed:
        raise ValidationError(
            f"{ctx}: value '{value}' not in {sorted(allowed)}"
        )


def _check_semver(value: Any, ctx: str) -> None:
    if not isinstance(value, str) or not SEMVER_RE.match(value):
        raise ValidationError(
            f"{ctx}: schema_version '{value}' does not match SemVer 1.x.y"
        )


def _validate_board_entry(entry: dict, ctx: str) -> None:
    _check_type(entry, dict, ctx)
    for k in ("schema_version", "catalog_id", "vendor", "product",
              "tier", "dal_target", "status", "capabilities"):
        _require(entry, k, ctx)
    _check_semver(entry["schema_version"], f"{ctx}.schema_version")
    _check_type(entry["catalog_id"], str, f"{ctx}.catalog_id")
    _check_type(entry["tier"], int, f"{ctx}.tier")
    if not (1 <= entry["tier"] <= 5):
        raise ValidationError(f"{ctx}.tier {entry['tier']} not in [1, 5]")
    _check_enum(entry["dal_target"], {"A", "B", "C", "D"},
                f"{ctx}.dal_target")
    _check_enum(entry["status"], {
        "draft", "prototyped", "software-closed",
        "validated", "production", "flight-certified", "retired",
    }, f"{ctx}.status")
    caps = entry["capabilities"]
    _check_type(caps, list, f"{ctx}.capabilities")
    if not caps:
        raise ValidationError(f"{ctx}.capabilities must not be empty")


def _validate_sensor_entry(entry: dict, ctx: str) -> None:
    _check_type(entry, dict, ctx)
    for k in ("schema_version", "catalog_id", "vendor", "product",
              "kind", "bus_options", "dal_target", "status"):
        _require(entry, k, ctx)
    _check_semver(entry["schema_version"], f"{ctx}.schema_version")
    _check_enum(entry["dal_target"], {"A", "B", "C", "D"},
                f"{ctx}.dal_target")
    _check_enum(entry["status"], {
        "draft", "software-closed", "validated", "production",
        "flight-certified", "retired",
    }, f"{ctx}.status")
    bus_opts = entry["bus_options"]
    _check_type(bus_opts, list, f"{ctx}.bus_options")
    if not bus_opts:
        raise ValidationError(f"{ctx}.bus_options must not be empty")
    allowed_buses = {
        "spi", "i2c", "uart", "can", "fdcan", "ethernet",
        "pwm", "analog", "digital_in", "digital_out",
    }
    for i, opt in enumerate(bus_opts):
        _check_type(opt, dict, f"{ctx}.bus_options[{i}]")
        _require(opt, "bus", f"{ctx}.bus_options[{i}]")
        _check_enum(opt["bus"], allowed_buses, f"{ctx}.bus_options[{i}].bus")


def _validate_protocol_entry(entry: dict, ctx: str) -> None:
    _check_type(entry, dict, ctx)
    for k in ("schema_version", "catalog_id", "kind", "transport",
              "dal_target", "status", "protocols_md_section", "driver_tokens"):
        _require(entry, k, ctx)
    _check_semver(entry["schema_version"], f"{ctx}.schema_version")
    _check_enum(entry["dal_target"], {"A", "B", "C", "D"},
                f"{ctx}.dal_target")
    _check_enum(entry["status"], {
        "draft", "software-closed", "validated", "production",
        "flight-certified", "retired", "deferred",
    }, f"{ctx}.status")
    _check_type(entry["transport"], list, f"{ctx}.transport")
    if not entry["transport"]:
        raise ValidationError(f"{ctx}.transport must not be empty")
    _check_type(entry["driver_tokens"], list, f"{ctx}.driver_tokens")
    if not all(isinstance(token, str) and token for token in entry["driver_tokens"]):
        raise ValidationError(f"{ctx}.driver_tokens must contain non-empty strings")
    if len(set(entry["driver_tokens"])) != len(entry["driver_tokens"]):
        raise ValidationError(f"{ctx}.driver_tokens must be unique")


def _validate_protocol_driver_component_mapping(entry: dict, ctx: str) -> None:
    mapping = entry.get("driver_component_ids")
    if mapping is None:
        return
    if not isinstance(mapping, dict) or not mapping:
        raise ValidationError(f"{ctx}.driver_component_ids must be a non-empty object")
    tokens = entry.get("driver_tokens")
    if not isinstance(tokens, list) or set(mapping) != set(tokens):
        raise ValidationError(
            f"{ctx}.driver_component_ids must map every driver token exactly once"
        )
    for token, component_ids in mapping.items():
        if (
            not isinstance(component_ids, list)
            or not component_ids
            or len(set(component_ids)) != len(component_ids)
            or not all(isinstance(value, str) and value for value in component_ids)
        ):
            raise ValidationError(
                f"{ctx}.driver_component_ids[{token!r}] must contain unique "
                "non-empty component IDs"
            )


def _validate_compat_doc(doc: dict, ctx: str) -> None:
    _check_type(doc, dict, ctx)
    for k in ("schema_version", "compatibility_matrix", "constraints"):
        _require(doc, k, ctx)
    _check_semver(doc["schema_version"], f"{ctx}.schema_version")
    cm = doc["compatibility_matrix"]
    _check_type(cm, dict, f"{ctx}.compatibility_matrix")
    for sub in ("board_sensor", "board_protocol"):
        _require(cm, sub, f"{ctx}.compatibility_matrix")
        _check_type(cm[sub], list,
                    f"{ctx}.compatibility_matrix.{sub}")
    cons = doc["constraints"]
    _check_type(cons, dict, f"{ctx}.constraints")
    for sub in ("pin_uniqueness", "drdy_collision",
                "power_budget", "dal_mixing"):
        _require(cons, sub, f"{ctx}.constraints")


# ---------------------------------------------------------------------------
# jsonschema-backed validator
# ---------------------------------------------------------------------------

def _validate_with_jsonschema(
    instance: Any, schema: dict, ctx: str
) -> None:
    try:
        jsonschema.validate(instance=instance, schema=schema)
    except jsonschema.ValidationError as exc:
        # Render a compact path → message
        path = "/".join(str(p) for p in exc.absolute_path) or "<root>"
        raise ValidationError(f"{ctx}: {path}: {exc.message}") from exc


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def _load_yaml(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ValidationError(f"{path}: YAML parse error: {exc}") from exc


def _load_schema(name: str) -> dict:
    schema_path = SCHEMA_DIR / f"{name}_v1.yaml"
    schema = _load_yaml(schema_path)
    if not isinstance(schema, dict):
        raise ValidationError(f"{schema_path}: schema is empty or not a dict")
    return schema


def _load_version_manifest() -> dict:
    manifest = _load_yaml(VERSION_FILE)
    if not isinstance(manifest, dict):
        raise ValidationError(
            f"{VERSION_FILE}: version manifest missing or empty"
        )
    vm = manifest.get("version_manifest")
    if not isinstance(vm, dict):
        raise ValidationError(
            f"{VERSION_FILE}: 'version_manifest' top-level key missing"
        )
    return vm


# ---------------------------------------------------------------------------
# Per-file validators
# ---------------------------------------------------------------------------

def _entries_of(doc: Any, file_name: str) -> list:
    """Catalog files are either a top-level list or {entries: [...]} dict."""
    if doc is None:
        return []
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict) and "entries" in doc:
        entries = doc["entries"]
        if not isinstance(entries, list):
            raise ValidationError(
                f"{file_name}: 'entries' must be a list, got "
                f"{type(entries).__name__}"
            )
        return entries
    raise ValidationError(
        f"{file_name}: top-level must be a list of entries OR a dict "
        f"with an 'entries' key"
    )


def validate_boards(
    doc: Any, schema: dict, *, version_manifest: dict
) -> list[dict]:
    entries = _entries_of(doc, "boards.yaml")
    seen_ids: set[str] = set()
    for i, entry in enumerate(entries):
        ctx = f"boards.yaml[{i}]"
        if _HAS_JSONSCHEMA:
            _validate_with_jsonschema(entry, schema, ctx)
        else:
            _validate_board_entry(entry, ctx)
        cid = entry.get("catalog_id")
        if cid in seen_ids:
            raise ValidationError(f"{ctx}: duplicate catalog_id '{cid}'")
        seen_ids.add(cid)
        _check_pinned_version(
            entry.get("schema_version"), version_manifest, "board", ctx
        )
    return entries


def validate_sensors(
    doc: Any, schema: dict, *, version_manifest: dict
) -> list[dict]:
    entries = _entries_of(doc, "sensors.yaml")
    seen_ids: set[str] = set()
    for i, entry in enumerate(entries):
        ctx = f"sensors.yaml[{i}]"
        if _HAS_JSONSCHEMA:
            _validate_with_jsonschema(entry, schema, ctx)
        else:
            _validate_sensor_entry(entry, ctx)
        cid = entry.get("catalog_id")
        if cid in seen_ids:
            raise ValidationError(f"{ctx}: duplicate catalog_id '{cid}'")
        seen_ids.add(cid)
        _check_pinned_version(
            entry.get("schema_version"), version_manifest, "sensor", ctx
        )
    return entries


def validate_protocols(
    doc: Any, schema: dict, *, version_manifest: dict
) -> list[dict]:
    entries = _entries_of(doc, "protocols.yaml")
    seen_ids: set[str] = set()
    for i, entry in enumerate(entries):
        ctx = f"protocols.yaml[{i}]"
        if _HAS_JSONSCHEMA:
            _validate_with_jsonschema(entry, schema, ctx)
        else:
            _validate_protocol_entry(entry, ctx)
        _validate_protocol_driver_component_mapping(entry, ctx)
        cid = entry.get("catalog_id")
        if cid in seen_ids:
            raise ValidationError(f"{ctx}: duplicate catalog_id '{cid}'")
        seen_ids.add(cid)
        _check_pinned_version(
            entry.get("schema_version"), version_manifest, "protocol", ctx
        )
    return entries


def validate_compat(
    doc: Any, schema: dict, *, version_manifest: dict
) -> dict | None:
    if doc is None:
        return None
    ctx = "compatibility.yaml"
    if _HAS_JSONSCHEMA:
        _validate_with_jsonschema(doc, schema, ctx)
    else:
        _validate_compat_doc(doc, ctx)
    _check_pinned_version(
        doc.get("schema_version"), version_manifest, "compatibility", ctx
    )
    return doc


def _check_pinned_version(
    pinned: Any, version_manifest: dict, kind: str, ctx: str
) -> None:
    """SR-HW-CAT-002: schema_version must exist in version.yaml manifest."""
    if not isinstance(pinned, str):
        raise ValidationError(
            f"{ctx}: schema_version must be a string"
        )
    schemas = version_manifest.get("schemas") or {}
    declared = schemas.get(kind)
    if not isinstance(declared, dict):
        raise ValidationError(
            f"version.yaml: schemas.{kind} entry missing"
        )
    declared_version = declared.get("version")
    if pinned != declared_version:
        raise ValidationError(
            f"{ctx}: pinned schema_version '{pinned}' does not match "
            f"shipped {kind} version '{declared_version}' in version.yaml"
        )


# ---------------------------------------------------------------------------
# Cross-reference validator
# ---------------------------------------------------------------------------

def validate_xrefs(
    boards: list[dict],
    sensors: list[dict],
    protocols: list[dict],
    compat: dict | None,
) -> None:
    board_ids = {b["catalog_id"] for b in boards if "catalog_id" in b}
    sensor_ids = {s["catalog_id"] for s in sensors if "catalog_id" in s}
    protocol_ids = {p["catalog_id"] for p in protocols if "catalog_id" in p}

    # board.l1_manifest_path → file existence
    for i, b in enumerate(boards):
        path = b.get("l1_manifest_path")
        if path:
            full = REPO_ROOT / path
            if not full.is_file():
                raise ValidationError(
                    f"boards.yaml[{i}].l1_manifest_path: "
                    f"file '{path}' does not exist"
                )
        # board.capabilities mentioning protocol shorthand → reserved future
        # (cross-check kept lenient; protocol enforcement happens via
        # board_protocol matrix below).

    # sensor.bus_options[].protocol → protocols.catalog_id
    for i, s in enumerate(sensors):
        for j, opt in enumerate(s.get("bus_options") or []):
            pid = opt.get("protocol")
            if pid and pid not in protocol_ids:
                raise ValidationError(
                    f"sensors.yaml[{i}].bus_options[{j}].protocol: "
                    f"unknown protocol '{pid}'"
                )

    # compatibility cross-references
    if compat is None:
        return
    cm = compat.get("compatibility_matrix") or {}

    for i, rule in enumerate(cm.get("board_sensor") or []):
        bid = rule.get("board_id")
        sid = rule.get("sensor_id")
        if bid != "*" and bid not in board_ids:
            raise ValidationError(
                f"compatibility.yaml.compatibility_matrix.board_sensor[{i}]"
                f".board_id: unknown board '{bid}'"
            )
        if sid != "*" and sid not in sensor_ids:
            raise ValidationError(
                f"compatibility.yaml.compatibility_matrix.board_sensor[{i}]"
                f".sensor_id: unknown sensor '{sid}'"
            )

    for i, rule in enumerate(cm.get("board_protocol") or []):
        bid = rule.get("board_id")
        pid = rule.get("protocol_id")
        if bid != "*" and bid not in board_ids:
            raise ValidationError(
                f"compatibility.yaml.compatibility_matrix.board_protocol[{i}]"
                f".board_id: unknown board '{bid}'"
            )
        if pid != "*" and pid not in protocol_ids:
            raise ValidationError(
                f"compatibility.yaml.compatibility_matrix.board_protocol[{i}]"
                f".protocol_id: unknown protocol '{pid}'"
            )


# ---------------------------------------------------------------------------
# Top-level orchestration
# ---------------------------------------------------------------------------

def validate_all(*, allow_empty: bool = False, verbose: bool = False) -> int:
    """Run the whole catalog validation pipeline. Returns exit code."""

    if not SCHEMA_DIR.is_dir():
        print(
            f"FAIL  schema directory missing: {SCHEMA_DIR}",
            file=sys.stderr,
        )
        return 1

    try:
        version_manifest = _load_version_manifest()
    except ValidationError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1

    if verbose:
        print(
            f"PASS  version.yaml: "
            f"{len(version_manifest.get('schemas') or {})} schemas declared"
        )

    # Load schemas
    try:
        board_schema = _load_schema("board")
        sensor_schema = _load_schema("sensor")
        protocol_schema = _load_schema("protocol")
        compat_schema = _load_schema("compatibility")
    except ValidationError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1

    if verbose:
        engine = "jsonschema" if _HAS_JSONSCHEMA else "hand-written fallback"
        print(f"INFO  validation engine: {engine}")

    # Load catalog files (may not exist yet in Sprint 0a)
    catalog_files = {
        "boards.yaml": BOARDS_FILE,
        "sensors.yaml": SENSORS_FILE,
        "protocols.yaml": PROTOCOLS_FILE,
        "compatibility.yaml": COMPAT_FILE,
    }
    missing = [n for n, p in catalog_files.items() if not p.is_file()]
    if missing and not allow_empty:
        print(
            f"FAIL  catalog file(s) missing: {missing}. "
            f"Pass --allow-empty if Sprint 0a (schemas only).",
            file=sys.stderr,
        )
        return 1
    if missing and allow_empty and verbose:
        print(f"INFO  --allow-empty: skipping missing files {missing}")

    boards_doc = _load_yaml(BOARDS_FILE)
    sensors_doc = _load_yaml(SENSORS_FILE)
    protocols_doc = _load_yaml(PROTOCOLS_FILE)
    compat_doc = _load_yaml(COMPAT_FILE)

    # Per-file validation
    try:
        boards = validate_boards(
            boards_doc, board_schema, version_manifest=version_manifest
        )
        sensors = validate_sensors(
            sensors_doc, sensor_schema, version_manifest=version_manifest
        )
        protocols = validate_protocols(
            protocols_doc, protocol_schema, version_manifest=version_manifest
        )
        compat = validate_compat(
            compat_doc, compat_schema, version_manifest=version_manifest
        )
    except ValidationError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1

    if verbose:
        print(f"PASS  boards.yaml: {len(boards)} entries")
        print(f"PASS  sensors.yaml: {len(sensors)} entries")
        print(f"PASS  protocols.yaml: {len(protocols)} entries")
        print(
            f"PASS  compatibility.yaml: "
            f"{'present' if compat else 'absent (allow-empty)'}"
        )

    # Cross-reference validation
    try:
        validate_xrefs(boards, sensors, protocols, compat)
    except ValidationError as exc:
        print(f"FAIL  xref: {exc}", file=sys.stderr)
        return 1

    total_entries = len(boards) + len(sensors) + len(protocols) + (
        1 if compat else 0
    )
    if total_entries == 0 and allow_empty:
        print(
            "PASS  hardware catalog: schemas valid, no entries yet "
            "(--allow-empty)."
        )
    else:
        print(
            f"PASS  hardware catalog: {len(boards)} boards, "
            f"{len(sensors)} sensors, {len(protocols)} protocols, "
            f"compat={'yes' if compat else 'no'}."
        )
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate JIHAD hardware catalog against schemas v1. "
            "Implements SR-HW-CAT-001 + SR-HW-CAT-002 gates."
        )
    )
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help=(
            "Accept missing catalog files (schemas-only mode). "
            "Used during Sprint 0a before Sprint 1a/2a populate the catalog."
        ),
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
    )
    parser.add_argument(
        "-q", "--quiet",
        action="store_true",
        help="Suppress PASS lines (errors still printed).",
    )
    args = parser.parse_args(argv)

    if args.quiet and args.verbose:
        print("ERROR: --quiet and --verbose are mutually exclusive",
              file=sys.stderr)
        return 2

    rc = validate_all(allow_empty=args.allow_empty, verbose=args.verbose)
    return rc


if __name__ == "__main__":
    sys.exit(main())
