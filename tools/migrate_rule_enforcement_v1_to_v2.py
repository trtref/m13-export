#!/usr/bin/env python3
"""Migrate enforcement registry v1 to v2 without inventing gap deadlines.

The migration installs the closed priority taxonomy and hard-deadline policy,
but deliberately leaves every legacy gap's priority and clock for reviewed
backfill. The v2 checker therefore remains red until each gap receives an
evidence-backed classification and deadline.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import yaml

from check_rule_enforcement_registry import (
    EXPECTED_GAP_CLOCK_POLICY,
    GAP_PRIORITIES,
)


NEW_INVARIANTS = (
    "every_gap_has_hard_deadline",
    "gap_deadline_history_is_append_only",
    "enforced_status_cannot_regress",
)


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("schema_version") != 1:
        raise ValueError("input registry must have schema_version: 1")
    migrated = dict(data)
    migrated["schema_version"] = 2

    taxonomy = data.get("taxonomy")
    if not isinstance(taxonomy, dict):
        raise ValueError("input registry taxonomy must be a mapping")
    next_taxonomy = dict(taxonomy)
    next_taxonomy["gap_priority"] = list(GAP_PRIORITIES)
    migrated["taxonomy"] = next_taxonomy
    migrated["gap_clock_policy"] = {
        key: (
            dict(value)
            if isinstance(value, dict)
            else value
        )
        for key, value in EXPECTED_GAP_CLOCK_POLICY.items()
    }

    invariants = data.get("invariants")
    if not isinstance(invariants, dict):
        raise ValueError("input registry invariants must be a mapping")
    next_invariants = dict(invariants)
    for invariant in NEW_INVARIANTS:
        next_invariants[invariant] = True
    migrated["invariants"] = next_invariants

    gaps = data.get("gaps")
    if not isinstance(gaps, dict):
        raise ValueError("input registry gaps must be a mapping")
    unresolved = [
        {
            "rule_number": rule_number,
            "required_review": (
                "assign priority + priority_rationale_ar + clock_started_at + "
                "original_deadline/current_deadline + empty extension history"
            ),
        }
        for rule_number in sorted(gaps)
    ]
    if unresolved:
        migrated["migration_debt"] = {
            "tracker": "J-RULE60-GAP-CLOCK-BACKFILL",
            "rationale": (
                "A mechanical migration cannot infer safety priority or invent "
                "a closure deadline for an existing enforcement gap."
            ),
            "unresolved_gaps": unresolved,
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
        yaml.safe_dump(migrate(raw), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
