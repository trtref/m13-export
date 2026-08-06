#!/usr/bin/env python3
"""Migrate Rule #95 registry v1 to v2 source-evidence schema."""
from __future__ import annotations

import argparse
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]


def _load_contract() -> ModuleType:
    module_path = ROOT / "py_glue/m13_py/server/physical_validation.py"
    spec = importlib.util.spec_from_file_location(
        "m13_rule95_physical_validation_migration", module_path
    )
    if spec is None or spec.loader is None:  # pragma: no cover - importlib guard
        raise RuntimeError(f"cannot load Rule #95 contract: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pv = _load_contract()


class MigrationError(RuntimeError):
    """The source registry cannot be migrated without inventing data."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """Reject duplicate authority keys instead of silently overwriting them."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def load_document(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except OSError as exc:
        raise MigrationError(f"cannot read registry {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise MigrationError(f"registry YAML is invalid: {exc}") from exc
    if not isinstance(raw, dict):
        raise MigrationError("registry root must be a mapping")
    return raw


def migrate_document(raw: dict[str, Any]) -> dict[str, Any]:
    version = raw.get("schema_version")
    if version not in {1, 2}:
        raise MigrationError(f"expected schema_version 1 or 2, got {version!r}")
    taxonomy = raw.get("taxonomy")
    entries = raw.get("entries")
    if not isinstance(taxonomy, dict) or not isinstance(entries, list):
        raise MigrationError("taxonomy must be a mapping and entries must be a list")
    if version == 2:
        if tuple(taxonomy.get("source_evidence_basis", ())) != pv.SOURCE_EVIDENCE_BASES:
            raise MigrationError("v2 source_evidence_basis taxonomy is malformed")
        return raw

    migrated = dict(raw)
    migrated_taxonomy = dict(taxonomy)
    migrated_taxonomy["source_evidence_basis"] = list(pv.SOURCE_EVIDENCE_BASES)
    migrated_entries: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise MigrationError(f"entries[{index}] must be a mapping")
        migrated_entry = dict(entry)
        migrated_entry.setdefault("source_evidence", None)
        migrated_entries.append(migrated_entry)
    migrated["schema_version"] = 2
    migrated["taxonomy"] = migrated_taxonomy
    migrated["entries"] = migrated_entries
    return migrated


def render_document(raw: dict[str, Any]) -> str:
    return yaml.safe_dump(
        raw,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--registry",
        type=Path,
        default=ROOT / "docs/system/PHYSICAL_VALIDATION_LEVELS.yaml",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    try:
        migrated = migrate_document(load_document(args.registry.resolve()))
        rendered = render_document(migrated)
        output = (args.output or args.registry).resolve()
        if args.write:
            write_atomic(output, rendered)
        else:
            sys.stdout.write(rendered)
    except MigrationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
