#!/usr/bin/env python3
"""Deterministically migrate monolithic MOCK_DEBT schema v1 to shards."""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "docs" / "system" / "mock_debt"
SCHEMA_VERSION = 2
MAX_SHARD_BYTES = 256 * 1024
MAX_ACTIVE_ENTRIES = 300
MAX_ARCHIVE_ENTRIES = 2_000
MAX_TOTAL_REGISTRY_BYTES = 4 * 1024 * 1024
DOMAINS = ("core", "embedded", "governance", "server", "ui", "general")
ACTIVE_STATUSES = ("open", "partial", "documented_residual", "open_permanent")
ARCHIVE_STATUSES = ("closed",)

def _safe_dump(data: Any) -> bytes:
    text = yaml.safe_dump(
        data,
        allow_unicode=True,
        default_flow_style=False,
        sort_keys=False,
        width=100,
    )
    return text.encode("utf-8")


def _source_mapping(source: Path) -> tuple[dict[str, Any], bytes]:
    raw = source.read_bytes()
    data = yaml.safe_load(raw)
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError("source must be a monolithic schema-v1 entries registry")
    if data.get("registry_type") == "mock_debt_manifest":
        raise ValueError("source is already a schema-v2 manifest")
    return data, raw


def _closure_markers(entry: dict[str, Any]) -> bool:
    return any(
        entry.get(key)
        for key in (
            "closed_at",
            "closed_by",
            "closed_by_session",
            "closed_date",
            "closed_in",
            "closed_in_session",
            "closure",
            "closure_note",
        )
    )


def _normalized_status(entry: dict[str, Any]) -> tuple[str, str | None]:
    raw = entry.get("status")
    text = str(raw or "").strip()
    lower = text.lower()
    if raw is None:
        return ("closed" if _closure_markers(entry) else "open"), None
    if lower in {"open", "open_permanent", "documented_residual"}:
        return lower, None if text == lower else text
    if lower in {"partial", "partial_closed"}:
        return "partial", None if lower == "partial" and text == lower else text
    if lower == "closed":
        return "closed", None if text == lower else text
    if "closed" in lower or "complete" in lower:
        return "closed", text
    raise ValueError(f"unrecognized legacy status for {entry.get('id')}: {text!r}")


def _domain_for(entry: dict[str, Any]) -> str:
    haystack = " ".join(
        str(entry.get(key, ""))
        for key in ("id", "kind", "location", "file", "owner", "pattern")
    ).lower()
    if re.search(r"\b(web/|vue|frontend|ui_|ui-|wizard|cesium|visual)", haystack):
        return "ui"
    if re.search(
        r"\b(embedded|firmware|board|bootloader|flash|hal|pixhawk|mpilot|sensor)",
        haystack,
    ):
        return "embedded"
    if re.search(r"\b(py_glue|server|fastapi|endpoint|api/)", haystack):
        return "server"
    if re.search(
        r"\b(tools/|check_|gate|registry|rule_|ci|test_priority|audit)",
        haystack,
    ):
        return "governance"
    if re.search(
        r"\b(core_cpp|gnc|dynamics|physics|controller|estimator|simulation)",
        haystack,
    ):
        return "core"
    return "general"


def _fill_legacy_required_fields(entry: dict[str, Any]) -> None:
    missing = [
        key
        for key in ("kind", "owner", "remove_by_session", "blocker", "rationale")
        if not entry.get(key)
    ]
    if not missing:
        return
    entry["migration_incomplete_fields"] = sorted(missing)
    if not entry.get("kind"):
        entry["kind"] = "unspecified_legacy"
    if not entry.get("owner"):
        entry["owner"] = "Rule #7 registry steward (legacy owner not recorded)"
    if not entry.get("remove_by_session"):
        entry["remove_by_session"] = "J-MOCK-DEBT-V2-LEGACY-COMPLETION"
    if not entry.get("blocker"):
        entry["blocker"] = (
            "Legacy schema-v1 entry omitted its blocker; domain review is "
            "required by J-MOCK-DEBT-V2-LEGACY-COMPLETION."
        )
    if not entry.get("rationale"):
        entry["rationale"] = (
            "Preserved during the schema-v2 lossless migration; the v1 entry "
            "did not record a rationale."
        )


def _normalize_entries(entries: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    source_ids = [
        entry.get("id")
        for entry in entries
        if isinstance(entry, dict)
    ]
    duplicate_ids = {
        entry_id for entry_id in source_ids if source_ids.count(entry_id) > 1
    }
    for index, raw_entry in enumerate(entries):
        if not isinstance(raw_entry, dict):
            raise ValueError(f"entry #{index + 1} must be a mapping")
        entry = dict(raw_entry)
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError(f"entry #{index + 1} has no valid id")
        status, legacy_status = _normalized_status(entry)
        explicit: str | None = None
        if (
            entry_id == "packed-blob-on-board-parser-pending"
            and status == "closed"
        ):
            explicit = (
                "packed-blob-on-board-parser-pending"
                "--duplicate-retired-20260628"
            )
        elif (
            entry_id == "gain-schedule-2d-editor-pending"
            and "GncControlCard.vue" in str(entry.get("location", ""))
        ):
            explicit = "gain-schedule-2d-inline-card-editor--retired-20260628"
        elif entry_id in duplicate_ids and entry_id not in {
            "packed-blob-on-board-parser-pending",
            "gain-schedule-2d-editor-pending",
        }:
            raise ValueError(f"duplicate id has no reviewed resolution: {entry_id}")
        if explicit is not None:
            entry["legacy_duplicate_of"] = entry_id
            entry["id"] = explicit
        entry["status"] = status
        if legacy_status is not None:
            entry["legacy_status"] = legacy_status
        _fill_legacy_required_fields(entry)
        normalized.append(entry)
    ids = [str(entry["id"]) for entry in normalized]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate IDs remain after reviewed migration")
    return normalized


def _shard_document(
    lifecycle: str,
    domain: str,
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "registry_type": "mock_debt_shard",
        "lifecycle": lifecycle,
        "domain": domain,
        "entries": sorted(entries, key=lambda item: str(item["id"])),
    }


def _bounded_chunks(
    lifecycle: str,
    domain: str,
    entries: list[dict[str, Any]],
) -> list[tuple[list[dict[str, Any]], bytes]]:
    chunks: list[tuple[list[dict[str, Any]], bytes]] = []
    current: list[dict[str, Any]] = []
    for entry in sorted(entries, key=lambda item: str(item["id"])):
        candidate = [*current, entry]
        payload = _safe_dump(_shard_document(lifecycle, domain, candidate))
        if len(payload) <= MAX_SHARD_BYTES:
            current = candidate
            continue
        if not current:
            raise ValueError(
                f"entry {entry['id']} alone exceeds {MAX_SHARD_BYTES} bytes"
            )
        current_payload = _safe_dump(_shard_document(lifecycle, domain, current))
        chunks.append((current, current_payload))
        current = [entry]
    if current:
        payload = _safe_dump(_shard_document(lifecycle, domain, current))
        if len(payload) > MAX_SHARD_BYTES:
            raise ValueError(
                f"entry {current[0]['id']} alone exceeds {MAX_SHARD_BYTES} bytes"
            )
        chunks.append((current, payload))
    return chunks


def build_outputs(source: Path) -> dict[str, bytes]:
    data, source_bytes = _source_mapping(source)
    entries = _normalize_entries(data["entries"])
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        lifecycle = "archive" if entry["status"] == "closed" else "active"
        grouped[(lifecycle, _domain_for(entry))].append(entry)

    outputs: dict[str, bytes] = {}
    active_declarations: list[dict[str, Any]] = []
    archive_declarations: list[dict[str, Any]] = []
    for lifecycle in ("active", "archive"):
        for domain in DOMAINS:
            shard_entries = grouped.get((lifecycle, domain), [])
            if not shard_entries:
                continue
            chunks = _bounded_chunks(lifecycle, domain, shard_entries)
            for part_index, (chunk_entries, payload) in enumerate(chunks, start=1):
                suffix = "" if len(chunks) == 1 else f"-{part_index:02d}"
                relative = f"mock_debt/{lifecycle}/{domain}{suffix}.yaml"
                outputs[relative] = payload
                declaration = {
                    "path": relative,
                    "domain": domain,
                    "entry_count": len(chunk_entries),
                    "byte_count": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                target = (
                    active_declarations
                    if lifecycle == "active"
                    else archive_declarations
                )
                target.append(declaration)

    kinds = sorted({str(entry["kind"]) for entry in entries})
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "registry_type": "mock_debt_manifest",
        "authority": "Rule #7 active debt + immutable closed history",
        "migrated_from": {
            "schema_version": data.get("schema_version", 1),
            "entry_count": len(data["entries"]),
            "sha256": hashlib.sha256(source_bytes).hexdigest(),
            "session": "J-MOCK-DEBT-SHARDING",
            "date": "2026-07-31",
        },
        "taxonomy": {
            "lifecycle": ["active", "archive"],
            "domain": list(DOMAINS),
            "status": {
                "active": list(ACTIVE_STATUSES),
                "archive": list(ARCHIVE_STATUSES),
            },
            "kind": kinds,
        },
        "limits": {
            "max_shard_bytes": MAX_SHARD_BYTES,
            "max_active_entries": MAX_ACTIVE_ENTRIES,
            "max_archive_entries": MAX_ARCHIVE_ENTRIES,
            "max_total_registry_bytes": MAX_TOTAL_REGISTRY_BYTES,
        },
        "active_shards": active_declarations,
        "archive_shards": archive_declarations,
        "summary": "mock_debt/SUMMARY.md",
    }
    outputs["MOCK_DEBT.yaml"] = _safe_dump(manifest)
    return outputs


def write_outputs(
    source: Path,
    output_root: Path,
    *,
    outputs: dict[str, bytes] | None = None,
) -> None:
    outputs = outputs if outputs is not None else build_outputs(source)
    system_root = output_root.parent
    expected = {system_root / relative for relative in outputs}
    existing = {
        path
        for lifecycle in ("active", "archive")
        for path in (output_root / lifecycle).glob("*.yaml")
    }
    stale = existing - expected
    if stale:
        raise ValueError(
            "refusing to leave undeclared stale shards: "
            + ", ".join(str(path) for path in sorted(stale))
        )
    for path in sorted(expected):
        path.parent.mkdir(parents=True, exist_ok=True)
    for relative, payload in outputs.items():
        target = system_root / relative
        target.write_bytes(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    try:
        outputs = build_outputs(args.source)
        if args.write:
            write_outputs(args.source, args.output_root, outputs=outputs)
            print(
                f"MOCK_DEBT v2 migration wrote {len(outputs) - 1} shards "
                f"and one manifest"
            )
        else:
            print(
                f"MOCK_DEBT v2 migration preview: {len(outputs) - 1} shards; "
                f"use --write to apply"
            )
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"MOCK_DEBT migration failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
