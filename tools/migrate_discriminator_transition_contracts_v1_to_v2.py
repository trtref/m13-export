#!/usr/bin/env python3
"""Migrate Rule #115 registry v1 to v2 without hiding audit decisions.

The mechanical migration discovers every candidate and marks it as explicit
``audit_debt``. A maintainer must then classify each row under the v2 closed
taxonomy; the strict gate accepts the migration output only while its tracker
and removal session remain visible.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

import check_discriminator_transition_closure as gate


DISPOSITIONS = [
    "mutable_pair_contract",
    "embedded_discriminated_union",
    "request_constructed_atomically",
    "server_generated_or_opaque",
    "retained_variant_bank",
    "independent_fields_false_positive",
    "immutable_or_serialization_artifact",
    "audit_debt",
]


def migrate(data: dict[str, object]) -> dict[str, object]:
    if data.get("schema_version") != 1:
        raise ValueError("input registry must have schema_version: 1")
    migrated = dict(data)
    taxonomy = dict(migrated.get("taxonomy", {}))
    taxonomy["audit_disposition"] = list(DISPOSITIONS)
    migrated["taxonomy"] = taxonomy
    migrated["schema_version"] = 2
    migrated["audit_inventory"] = [
        {
            "candidate_key": key,
            "source_ref": source_ref,
            "disposition": "audit_debt",
            "rationale": "Mechanical v1→v2 migration; semantic classification pending.",
            "tracker": "RULE115-AUDIT-CLASSIFICATION",
            "remove_by_session": "J-RULE115-CLASSIFY-MIGRATED-INVENTORY",
        }
        for key, source_ref in gate._discover_python_candidates().items()
    ]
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
