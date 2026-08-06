#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/materialize_catalog_control_tuning.py — J-CAT-CONTROL.0-MATERIALIZE.

CATALOG_CONTROL_COMPLETENESS_PLAN.md Phase 0 — read-only catalog control
materialization trace. For every catalog rocket whose
``recommended_gnc.control == pid-cascade`` (or a single ``--rocket``), build
the LIVE pybind ``PIDCascadeParams`` exactly the production run path does and
print the full flat snapshot with per-field provenance:

    value  +  source ∈ {catalog, catalog_broadcast, cpp_default, expert_default}

This is the executable answer to «which values actually entered
``PIDCascadeAutopilot`` in the catalog reference run?» — Rule #36 output
provenance, never a visual verdict from the UI.

Requires the compiled ``jihad_py`` pybind module (the snapshot is read off
the REAL C++ params object, not a Python mirror).

Usage::

    python3 tools/materialize_catalog_control_tuning.py --rocket Qabthah1
    python3 tools/materialize_catalog_control_tuning.py --all
    python3 tools/materialize_catalog_control_tuning.py --rocket Qabthah1 --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"
PROPERTIES_FILENAME = "rocket_properties.yaml"

sys.path.insert(0, str(ROOT / "py_glue"))


def _load_recommended_gnc(rocket_id: str) -> dict | None:
    yml = ROCKETS_DIR / rocket_id / PROPERTIES_FILENAME
    if not yml.is_file():
        return None
    raw = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
    block = raw.get("recommended_gnc")
    return block if isinstance(block, dict) else None


def _iter_rocket_ids() -> list[str]:
    return sorted(
        p.parent.name for p in ROCKETS_DIR.glob(f"*/{PROPERTIES_FILENAME}")
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Materialize the effective PIDCascadeParams for catalog "
                    "pid-cascade recommended_gnc blocks (read-only trace)."
    )
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--rocket", help="single rocket id (e.g. Qabthah1)")
    group.add_argument("--all", action="store_true",
                       help="every catalog rocket with control=pid-cascade")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    from m13_py.server.control_materialize import materialize_pid_cascade

    rocket_ids = [args.rocket] if args.rocket else _iter_rocket_ids()
    snapshots: list[dict] = []
    errors: list[str] = []

    for rid in rocket_ids:
        block = _load_recommended_gnc(rid)
        if block is None:
            if args.rocket:
                errors.append(f"{rid}: no recommended_gnc block (or rocket not found)")
            continue
        controller = block.get("control")
        if controller != "pid-cascade":
            if args.rocket:
                errors.append(
                    f"{rid}: control={controller!r} — only pid-cascade has a "
                    f"materialization contract (Rule #104)"
                )
            continue
        snapshots.append(
            materialize_pid_cascade(block.get("control_tuning"), rocket_id=rid)
        )

    if args.json:
        print(json.dumps({"snapshots": snapshots, "errors": errors},
                         indent=2, ensure_ascii=False))
        return 1 if errors else 0

    for snap in snapshots:
        print(f"\n=== {snap['rocket_id']} (controller={snap['controller']}) ===")
        for field, info in snap["fields"].items():
            print(f"  {field:32s} = {info['value']:<12g} [{info['source']}]")
    for err in errors:
        print(f"✗ {err}", file=sys.stderr)
    print(f"\n{len(snapshots)} snapshot(s), {len(errors)} error(s).")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
