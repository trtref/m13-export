"""Fail-closed migration tests for enforcement-registry schema v2."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import migrate_rule_enforcement_v1_to_v2 as migration  # noqa: E402


def _v1() -> dict:
    return {
        "schema_version": 1,
        "taxonomy": {
            "status": ["enforced", "gap", "guidance"],
            "guidance_reason": ["human_judgment", "retired"],
        },
        "invariants": {"every_manifest_rule_exactly_once": True},
        "gaps": {
            2: {
                "target_gate": "tools/check_two.py",
                "tracking": "J-RULES.ENFORCEMENT.GAP.002",
                "closure_condition_ar": "إغلاق آلي كامل.",
            }
        },
    }


def test_migration_bumps_schema_and_adds_closed_policy() -> None:
    migrated = migration.migrate(_v1())
    assert migrated["schema_version"] == 2
    assert migrated["taxonomy"]["gap_priority"] == [
        "critical",
        "high",
        "medium",
    ]
    assert migrated["gap_clock_policy"]["hard_deadline"] is True


def test_migration_does_not_invent_priority_or_deadline() -> None:
    migrated = migration.migrate(_v1())
    gap = migrated["gaps"][2]
    assert "priority" not in gap
    assert "original_deadline" not in gap
    assert migrated["migration_debt"]["unresolved_gaps"][0]["rule_number"] == 2


def test_migration_preserves_existing_sections() -> None:
    source = _v1()
    migrated = migration.migrate(source)
    assert migrated["gaps"] == source["gaps"]
    assert migrated["invariants"]["every_manifest_rule_exactly_once"] is True


def test_migration_rejects_wrong_version() -> None:
    source = _v1()
    source["schema_version"] = 2
    with pytest.raises(ValueError, match="schema_version: 1"):
        migration.migrate(source)
