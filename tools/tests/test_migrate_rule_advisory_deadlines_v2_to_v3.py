"""Fail-closed migration tests for Rule #60 registry schema v3."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import migrate_rule_advisory_deadlines_v2_to_v3 as migration  # noqa: E402


def test_zero_extension_entry_gets_empty_history():
    migrated = migration.migrate(
        {
            "schema_version": 2,
            "entries": [{"rule_number": 1, "extension_count": 0}],
        }
    )
    assert migrated["schema_version"] == 3
    assert migrated["entries"][0]["extension_history"] == []


def test_extension_and_flip_evidence_are_not_fabricated():
    migrated = migration.migrate(
        {
            "schema_version": 2,
            "entries": [
                {
                    "rule_number": 1,
                    "gate": "tools/check_x.py",
                    "extension_count": 1,
                    "status": "flipped",
                }
            ],
        }
    )
    entry = migrated["entries"][0]
    assert "extension_history" not in entry
    assert "blocking_mode" not in entry
    assert len(migrated["migration_debt"]["unresolved"]) == 2


def test_wrong_source_version_is_rejected():
    with pytest.raises(ValueError, match="schema_version: 2"):
        migration.migrate({"schema_version": 3, "entries": []})
