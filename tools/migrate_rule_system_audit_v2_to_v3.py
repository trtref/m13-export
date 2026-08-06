#!/usr/bin/env python3
"""Deterministically wrap Rule #58 schema-v2 entries as immutable legacy.

The migration never invents findings, owners, deadlines, reviewers, or
resolution evidence.  It preserves every v2 entry byte-semantically as the
legacy suffix and records a canonical SHA-256.  A real schema-v3 audit must
then be prepended by a reviewer before the outcome gate can pass.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

from check_rule_system_audit_outcomes import (
    ALLOWED_BUCKETS,
    ALLOWED_CLUSTER_DISPOSITIONS,
    ALLOWED_EVIDENCE_KINDS,
    ALLOWED_REVIEWER_ATTRIBUTIONS,
    ALLOWED_STATUSES,
    ALLOWED_TRIGGERS,
    DEFAULT_MAX_OPEN_DAYS,
    DEFAULT_RELEASE_BLOCKING_SEVERITIES,
    REGISTRY,
    SCHEMA_VERSION,
    STRICT_ENTRY_VERSION,
    canonical_sha256,
)


def migrate(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("registry root must be a mapping")
    if payload.get("schema_version") != 2:
        raise ValueError("source must be RULE_SYSTEM_AUDIT schema_version 2")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise ValueError("schema v2 entries must be a list")
    return {
        "schema_version": SCHEMA_VERSION,
        "taxonomy": {
            "trigger": sorted(ALLOWED_TRIGGERS),
            "bucket": sorted(ALLOWED_BUCKETS),
            "severity": ["critical", "high", "medium", "low"],
            "status": sorted(ALLOWED_STATUSES),
            "evidence_kind": sorted(ALLOWED_EVIDENCE_KINDS),
            "reviewer_attribution": sorted(ALLOWED_REVIEWER_ATTRIBUTIONS),
            "cluster_disposition": sorted(ALLOWED_CLUSTER_DISPOSITIONS),
        },
        "outcome_policy": {
            "strict_entry_schema_version": STRICT_ENTRY_VERSION,
            "legacy_entry_count": len(entries),
            "legacy_entries_sha256": canonical_sha256(entries),
            "max_open_days": DEFAULT_MAX_OPEN_DAYS,
            "release_blocking_severities": sorted(
                DEFAULT_RELEASE_BLOCKING_SEVERITIES
            ),
        },
        "entries": entries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    args = parser.parse_args(argv)

    try:
        with args.registry.open("r", encoding="utf-8") as handle:
            source = yaml.safe_load(handle)
        migrated = migrate(source)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        sys.stderr.write(f"Rule #58 v2→v3 migration failed loud: {exc}\n")
        return 1

    rendered = yaml.safe_dump(
        migrated,
        allow_unicode=True,
        sort_keys=False,
        width=100,
    )
    if args.check:
        sys.stdout.write(
            f"migration-ready: {len(migrated['entries'])} legacy entries, "
            f"sha256={migrated['outcome_policy']['legacy_entries_sha256']}\n"
        )
        return 0
    args.registry.write_text(rendered, encoding="utf-8")
    sys.stdout.write(
        f"wrote schema v3 wrapper to {args.registry}; prepend a real v3 audit "
        "before running check_rule_system_audit_outcomes.py --check\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
