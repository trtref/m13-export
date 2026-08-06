#!/usr/bin/env python3
"""Shared loader for the sharded Rule #7 mock-debt registry.

``docs/system/MOCK_DEBT.yaml`` is a small schema-v2 manifest.  Active debt
and immutable closed history live in bounded shards under
``docs/system/mock_debt/``.  Consumers must use this module rather than
opening one shard directly so identity and lifecycle semantics stay uniform.

Legacy single-file fixtures remain supported for gate unit tests: a mapping
with an ``entries`` list and no ``registry_type: mock_debt_manifest`` is
returned unchanged.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST_PATH = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
MANIFEST_TYPE = "mock_debt_manifest"
SHARD_TYPE = "mock_debt_shard"
SCHEMA_VERSION = 2


class MockDebtRegistryError(ValueError):
    """Raised when the manifest or one of its declared shards is invalid."""


@dataclass(frozen=True)
class LoadedShard:
    """One validated shard and its manifest declaration."""

    path: Path
    relative_path: str
    lifecycle: str
    domain: str
    entries: tuple[dict[str, Any], ...]
    sha256: str
    byte_count: int


def _read_yaml_mapping(path: Path, *, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise MockDebtRegistryError(f"{label} is missing: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise MockDebtRegistryError(f"{label} is unreadable: {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise MockDebtRegistryError(f"{label} must be a YAML mapping: {path}")
    return data


def _resolve_shard_path(manifest_path: Path, value: str) -> Path:
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise MockDebtRegistryError(
            f"shard path must be relative and traversal-free: {value!r}"
        )
    return manifest_path.parent / candidate


def _load_declared_shards(
    manifest_path: Path,
    declarations: Any,
    *,
    expected_lifecycle: str,
) -> list[LoadedShard]:
    if not isinstance(declarations, list):
        raise MockDebtRegistryError(
            f"{expected_lifecycle}_shards must be a list"
        )
    loaded: list[LoadedShard] = []
    for index, declaration in enumerate(declarations):
        label = f"{expected_lifecycle}_shards[{index}]"
        if not isinstance(declaration, dict):
            raise MockDebtRegistryError(f"{label} must be a mapping")
        relative_path = declaration.get("path")
        domain = declaration.get("domain")
        expected_sha = declaration.get("sha256")
        expected_count = declaration.get("entry_count")
        expected_bytes = declaration.get("byte_count")
        if not isinstance(relative_path, str) or not relative_path.endswith(".yaml"):
            raise MockDebtRegistryError(f"{label}.path must name a YAML file")
        if not isinstance(domain, str) or not domain:
            raise MockDebtRegistryError(f"{label}.domain must be a non-empty string")
        if not isinstance(expected_sha, str) or len(expected_sha) != 64:
            raise MockDebtRegistryError(f"{label}.sha256 must be a SHA-256 hex digest")
        path = _resolve_shard_path(manifest_path, relative_path)
        raw_bytes = path.read_bytes() if path.is_file() else b""
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha != expected_sha:
            raise MockDebtRegistryError(
                f"{label} digest mismatch for {relative_path}: "
                f"manifest={expected_sha}, actual={actual_sha}"
            )
        if expected_bytes != len(raw_bytes):
            raise MockDebtRegistryError(
                f"{label} byte_count mismatch for {relative_path}: "
                f"manifest={expected_bytes}, actual={len(raw_bytes)}"
            )
        data = _read_yaml_mapping(path, label=label)
        if data.get("schema_version") != SCHEMA_VERSION:
            raise MockDebtRegistryError(
                f"{label} requires schema_version: {SCHEMA_VERSION}"
            )
        if data.get("registry_type") != SHARD_TYPE:
            raise MockDebtRegistryError(
                f"{label} requires registry_type: {SHARD_TYPE}"
            )
        if data.get("lifecycle") != expected_lifecycle:
            raise MockDebtRegistryError(
                f"{label} lifecycle must be {expected_lifecycle!r}"
            )
        if data.get("domain") != domain:
            raise MockDebtRegistryError(
                f"{label} domain differs between manifest and shard"
            )
        entries = data.get("entries")
        if not isinstance(entries, list) or not all(
            isinstance(entry, dict) for entry in entries
        ):
            raise MockDebtRegistryError(f"{label}.entries must be mappings")
        if expected_count != len(entries):
            raise MockDebtRegistryError(
                f"{label} entry_count mismatch for {relative_path}: "
                f"manifest={expected_count}, actual={len(entries)}"
            )
        loaded.append(
            LoadedShard(
                path=path,
                relative_path=relative_path,
                lifecycle=expected_lifecycle,
                domain=domain,
                entries=tuple(entries),
                sha256=actual_sha,
                byte_count=len(raw_bytes),
            )
        )
    return loaded


def load_mock_debt(
    path: Path | str = DEFAULT_MANIFEST_PATH,
    *,
    include_archive: bool = False,
) -> dict[str, Any]:
    """Load active debt, optionally including immutable closed history.

    For schema-v2 repositories, ``entries`` contains active entries by
    default.  ``active_entries`` and ``archive_entries`` are always explicit.
    ``archive_entries`` and archive ``shards`` are populated only when
    ``include_archive=True`` so the common active-debt path does not pay the
    cost of parsing immutable history. Legacy single-file test fixtures are
    returned with all entries treated as active.
    """
    manifest_path = Path(path)
    data = _read_yaml_mapping(manifest_path, label="mock-debt registry")
    if data.get("registry_type") != MANIFEST_TYPE:
        entries = data.get("entries", [])
        if not isinstance(entries, list):
            raise MockDebtRegistryError("legacy mock-debt entries must be a list")
        return {
            **data,
            "entries": entries,
            "active_entries": entries,
            "archive_entries": [],
            "shards": [],
            "manifest_path": str(manifest_path),
            "legacy_single_file": True,
        }
    if data.get("schema_version") != SCHEMA_VERSION:
        raise MockDebtRegistryError(
            f"mock-debt manifest requires schema_version: {SCHEMA_VERSION}"
        )
    active_shards = _load_declared_shards(
        manifest_path,
        data.get("active_shards"),
        expected_lifecycle="active",
    )
    archive_shards = (
        _load_declared_shards(
            manifest_path,
            data.get("archive_shards"),
            expected_lifecycle="archive",
        )
        if include_archive
        else []
    )
    active_entries = [
        entry for shard in active_shards for entry in shard.entries
    ]
    archive_entries = [
        entry for shard in archive_shards for entry in shard.entries
    ]
    entries = active_entries + archive_entries if include_archive else active_entries
    return {
        **data,
        "entries": entries,
        "active_entries": active_entries,
        "archive_entries": archive_entries,
        "shards": [*active_shards, *archive_shards],
        "manifest_path": str(manifest_path),
        "legacy_single_file": False,
    }


def load_mock_debt_entries(
    path: Path | str = DEFAULT_MANIFEST_PATH,
    *,
    include_archive: bool = False,
) -> list[dict[str, Any]]:
    """Return the selected entry list."""
    return list(
        load_mock_debt(path, include_archive=include_archive).get("entries", [])
    )


def active_entry_ids(
    path: Path | str = DEFAULT_MANIFEST_PATH,
) -> set[str]:
    """Return all non-empty active debt IDs."""
    return {
        str(entry["id"])
        for entry in load_mock_debt_entries(path)
        if entry.get("id")
    }


def registry_contains_text(
    needle: str,
    path: Path | str = DEFAULT_MANIFEST_PATH,
    *,
    include_archive: bool = False,
) -> bool:
    """Search selected entry values without depending on shard layout."""

    def values(value: Any) -> Iterable[str]:
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for key, child in value.items():
                yield str(key)
                yield from values(child)
        elif isinstance(value, list):
            for child in value:
                yield from values(child)

    return any(
        needle in value
        for entry in load_mock_debt_entries(path, include_archive=include_archive)
        for value in values(entry)
    )
