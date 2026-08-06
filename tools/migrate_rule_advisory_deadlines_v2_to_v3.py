#!/usr/bin/env python3
"""Migrate Rule #60 deadline registry v2 to v3 without fabricating history.

Version 3 requires append-only extension events and an explicit blocking mode.
A mechanical migration cannot reconstruct when an old deadline was extended
or prove whether a historical flip is strict versus ratcheted, so it leaves
those evidence fields absent and records migration debt. The v3 checker stays
red until a maintainer reconstructs them from durable Git/session evidence.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml


def migrate(data: dict[str, object]) -> dict[str, object]:
    if data.get("schema_version") != 2:
        raise ValueError("input registry must have schema_version: 2")
    migrated = dict(data)
    migrated["schema_version"] = 3
    entries: list[object] = []
    unresolved: list[str] = []
    raw_entries = data.get("entries", [])
    if not isinstance(raw_entries, list):
        raise ValueError("input registry entries must be a list")
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            entries.append(raw_entry)
            continue
        entry = dict(raw_entry)
        extension_count = entry.get("extension_count", 0)
        if extension_count == 0:
            entry["extension_history"] = []
        else:
            unresolved.append(
                f"Rule #{entry.get('rule_number')}::{entry.get('gate')} "
                "needs reconstructed extension_history"
            )
        if entry.get("status") == "flipped":
            unresolved.append(
                f"Rule #{entry.get('rule_number')}::{entry.get('gate')} "
                "needs reviewed blocking_mode"
            )
        entries.append(entry)
    migrated["entries"] = entries
    if unresolved:
        migrated["migration_debt"] = {
            "tracker": "RULE60-V3-PROVENANCE-RECONSTRUCTION",
            "remove_by_session": "J-RULE60-TEMPORAL-INTEGRITY",
            "unresolved": unresolved,
            "rationale": (
                "Mechanical migration cannot invent extension events or "
                "declare a historical flip genuinely blocking."
            ),
        }
    return migrated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = yaml.safe_load(args.input.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("input registry must be a YAML mapping")
    args.output.write_text(
        yaml.safe_dump(migrate(raw), sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
