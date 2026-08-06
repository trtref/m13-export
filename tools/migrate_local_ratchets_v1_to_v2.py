#!/usr/bin/env python3
"""Migrate local count-only ratchets to exact-identity schema v2."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

import check_orphan_ratchet as orphan
import check_visual_clamp_ratchet as clamp
import exact_identity_ratchet as exact

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class MigrationSpec:
    path: Path
    ceiling_key: str
    ratchet_id: str
    source: str
    collect_identities: Callable[[], Iterable[str]]


SPECS = (
    MigrationSpec(
        path=orphan.BASELINE_PATH,
        ceiling_key=orphan.V1_CEILING_KEY,
        ratchet_id=orphan.RATCHET_ID,
        source=orphan.SOURCE,
        collect_identities=lambda: (
            entry.entry_id for entry in orphan.collect_ui_orphans()
        ),
    ),
    MigrationSpec(
        path=clamp.BASELINE_PATH,
        ceiling_key=clamp.V1_CEILING_KEY,
        ratchet_id=clamp.RATCHET_ID,
        source=clamp.SOURCE,
        collect_identities=lambda: (
            site.identity for site in clamp.collect_clamp_sites()
        ),
    ),
)


def migrate_document(
    previous: dict[str, Any],
    *,
    spec: MigrationSpec,
    identities: Iterable[str],
    recorded_at: str,
    recorded_in_session: str,
) -> dict[str, Any]:
    if previous.get("schema_version") != 1:
        raise ValueError(f"{spec.path}: expected schema_version 1")
    ceiling = previous.get(spec.ceiling_key)
    if not isinstance(ceiling, int) or isinstance(ceiling, bool) or ceiling < 0:
        raise ValueError(
            f"{spec.path}: {spec.ceiling_key} must be a non-negative integer"
        )
    return exact.build_v2_document(
        previous_v1=previous,
        previous_ceiling=ceiling,
        ratchet_id=spec.ratchet_id,
        source=spec.source,
        identities=identities,
        recorded_at=recorded_at,
        recorded_in_session=recorded_in_session,
        rationale=(
            "Reviewed migration from a stale count ceiling to the complete "
            "live exact-identity set; additions and substitutions now block."
        ),
    )


def _load(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: document must be a YAML mapping")
    return raw


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    parser.add_argument("--recorded-at", help="required with --write: YYYY-MM-DD")
    parser.add_argument(
        "--recorded-in-session",
        help="required with --write: immutable J-... session identifier",
    )
    args = parser.parse_args()

    if args.write and (not args.recorded_at or not args.recorded_in_session):
        parser.error("--write requires --recorded-at and --recorded-in-session")

    failures: list[str] = []
    for spec in SPECS:
        try:
            document = _load(spec.path)
            identities = list(spec.collect_identities())
            if args.write:
                migrated = migrate_document(
                    document,
                    spec=spec,
                    identities=identities,
                    recorded_at=args.recorded_at,
                    recorded_in_session=args.recorded_in_session,
                )
                spec.path.write_text(
                    yaml.safe_dump(
                        migrated,
                        allow_unicode=True,
                        sort_keys=False,
                    ),
                    encoding="utf-8",
                )
                print(f"migrated: {spec.path.relative_to(ROOT)}")
            else:
                issues = exact.validate_document(
                    document,
                    ratchet_id=spec.ratchet_id,
                    source=spec.source,
                )
                verdict = exact.classify(
                    identities,
                    document,
                    ratchet_id=spec.ratchet_id,
                    source=spec.source,
                )
                if issues or not verdict.ok:
                    failures.extend(
                        f"{spec.path}: {issue}"
                        for issue in [*issues, *verdict.issues]
                    )
                else:
                    print(
                        f"exact baseline OK: {spec.path.relative_to(ROOT)} "
                        f"({verdict.current_count} identities)"
                    )
        except (OSError, ValueError, yaml.YAMLError) as exc:
            failures.append(str(exc))
    for failure in failures:
        print(f"ERROR: {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
