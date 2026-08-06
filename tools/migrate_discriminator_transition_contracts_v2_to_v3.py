#!/usr/bin/env python3
"""Migrate the Rule #115 registry from v2 to v3 fail-closed.

Version 3 adds source-discovered frontend hydration guards. A mechanical
migration cannot infer which owning store or reconciler is semantically
correct, so it deliberately leaves ``hydration_guards`` empty and does not
invent ``store_update_guard_ref`` values. The v3 gate then remains red until a
maintainer records and implements those decisions.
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
    migrated["hydration_guards"] = []
    migrated["migration_debt"] = {
        "tracker": "RULE115-V3-HYDRATION-CLASSIFICATION",
        "remove_by_session": "J-RULE115-V3-CLASSIFY-HYDRATION",
        "rationale": (
            "Mechanical v2→v3 migration cannot infer owning-store hydration "
            "semantics; classify every store boundary before the gate can pass."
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
