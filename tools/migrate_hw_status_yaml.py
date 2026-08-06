#!/usr/bin/env python3
"""
J-HSH Phase 5 — workspace back-fill for hw_status.yaml files.

Closes HARDWARE_STAGE6_AUDIT.md §28–§32 + J-HSH Phase 5.

Operator workspaces may contain ``hw_status.yaml`` files written by
J-CWE Phase 3 (the exporter) BEFORE this Phase 5 migration landed.
Those files omit the ``source`` + ``audit_row_id`` per probe because
the exporter at the time didn't have those fields on the draft.

This one-shot tool walks every ``hw_status.yaml`` under the operator
workspace directory and back-fills each probe's ``source`` with the
honest ``legacy_pre_J_HSH`` value (cert pack still refuses signing on
this value — the operator must re-probe to sign).

Usage::

    python3 tools/migrate_hw_status_yaml.py [--workspace PATH] [--dry-run]

Defaults:
  --workspace  ~/.jihad/workspace  (or $JIHAD_WORKSPACE if set)
  --dry-run    False (pass --dry-run to preview without writing)

The tool is idempotent: running it on a workspace whose files are
already migrated is a no-op (the ``source`` field is preserved).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import yaml

# The honest "we don't know" marker. Cert pack refuses signing on
# this value (Phase 3 server-side gate); the operator must re-probe
# to upgrade source to ``hardware`` / ``synthetic`` / ``operator_override``.
LEGACY_SOURCE = "legacy_pre_J_HSH"

# The probe categories that need a source field. Mirrors the
# Stage-6 audit row kinds (HARDWARE_STAGE6_AUDIT.md §28–§32).
PROBE_KEYS = ("inventory", "calibration", "actuator", "power", "comms")


def backfill_yaml(data: Any) -> tuple[Any, int]:
    """Walk a parsed hw_status.yaml dict + back-fill source where missing.

    Returns the (possibly modified) data and a count of fields
    back-filled.
    """
    if not isinstance(data, dict):
        return data, 0

    count = 0

    def _ensure_source(node: Any) -> None:
        nonlocal count
        if not isinstance(node, dict):
            return
        if "source" not in node:
            node["source"] = LEGACY_SOURCE
            count += 1

    # Top-level probe categories.
    for key in PROBE_KEYS:
        if key in data:
            _ensure_source(data[key])

    # Per-sensor source under calibration.sensors.{accel,gyro,...}
    cal = data.get("calibration")
    if isinstance(cal, dict) and isinstance(cal.get("sensors"), dict):
        for sensor in cal["sensors"].values():
            _ensure_source(sensor)

    return data, count


def find_workspace_yamls(workspace: Path) -> list[Path]:
    """Return every hw_status.yaml under ``workspace``."""
    return sorted(workspace.rglob("hw_status.yaml"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    default_workspace = os.environ.get(
        "JIHAD_WORKSPACE",
        str(Path.home() / ".jihad" / "workspace"),
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path(default_workspace),
        help=f"operator workspace root (default: {default_workspace})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="preview without writing",
    )
    args = parser.parse_args(argv)

    if not args.workspace.exists():
        print(f"workspace not found: {args.workspace}", file=sys.stderr)
        return 1

    yaml_files = find_workspace_yamls(args.workspace)
    if not yaml_files:
        print(f"no hw_status.yaml files under {args.workspace}")
        return 0

    total_backfilled = 0
    files_touched = 0
    for path in yaml_files:
        text = path.read_text(encoding="utf-8")
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            print(f"  ✗ skip (parse error): {path} — {exc}", file=sys.stderr)
            continue

        new_data, count = backfill_yaml(data)
        if count == 0:
            continue

        if not args.dry_run:
            # Preserve key order via sort_keys=False; round-trip is
            # safe because we only ADD keys, never rename / remove.
            new_text = yaml.safe_dump(new_data, sort_keys=False, allow_unicode=True)
            path.write_text(new_text, encoding="utf-8")
            files_touched += 1
        total_backfilled += count
        print(f"  {'would back-fill' if args.dry_run else 'back-filled'} "
              f"{count} fields in {path}")

    suffix = " (dry-run)" if args.dry_run else ""
    print(
        f"\nJ-HSH Phase 5 back-fill complete{suffix}: "
        f"{total_backfilled} fields across {files_touched} files "
        f"(of {len(yaml_files)} hw_status.yaml scanned)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
