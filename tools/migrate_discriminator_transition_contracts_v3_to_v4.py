#!/usr/bin/env python3
"""Migrate the Rule #115 registry from v3 to v4 fail-closed.

Version 4 adds the authoritative PATCH-merge boundary to every mutable
discriminator/payload contract. A mechanical migration cannot infer the
correct persistence helper or prove its wire-level transition test, so it
deliberately leaves those required fields absent. The v4 gate remains red
until a maintainer implements and records both decisions.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml


def migrate(data: dict[str, object]) -> dict[str, object]:
    if data.get("schema_version") != 3:
        raise ValueError("input registry must have schema_version: 3")
    migrated = dict(data)
    migrated["schema_version"] = 4
    migrated["migration_debt"] = {
        "tracker": "RULE115-V4-PATCH-TRANSITION-CLASSIFICATION",
        "remove_by_session": "J-RULE115-V4-CLASSIFY-PATCH-TRANSITIONS",
        "rationale": (
            "Mechanical v3→v4 migration cannot infer authoritative PATCH "
            "merge semantics or fabricate wire-level transition evidence; "
            "classify and implement every mutable pair before the gate passes."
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
