#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_index_canonical_family_parity.py — F-4 Rule #14 guard.

Enforces that every entry in
``web/public/data/rocket_models/index.json`` carries the **canonical**
``family`` byte-for-byte equal to the matching
``rocket_properties.yaml::meta.family`` AND a ``display_family`` value
that maps from that canonical via the single source of truth
``tools/regenerate_index_json.py::FAMILY_BUCKETS``.

Why this gate exists (F-4 founding incident, J-F4.INDEX-CANONICAL-FAMILY,
2026-06-05)
-----------------------------------------------------------------------
Pre-F-4 the manifest collapsed every canonical family into one of three
legacy buckets (``tactical`` / ``glide``) — 38/38 rockets had a Rule #14
mismatch between ``index.json::family`` (bucket) and
``rocket_properties.yaml::meta.family`` (canonical). The wizard's
``inferFamily`` fallback then ran
``MANIFEST_LABEL_TO_CANONICAL['tactical'] → 'single_stage_tactical'``
(a lossy 14-to-1 coercion), so a YAML-fetch failure on Qabthah1
silently swapped its true ``anti_tank_atgm`` (L/D 0.8 → range ~2.9 km)
for ``single_stage_tactical`` (L/D 0.5 → range ~1.8 km — wrong range
badge by ~38 %).

Post-fix the two fields are explicit:

  * ``family``         → canonical, mirrors YAML byte-for-byte
  * ``display_family`` → legacy bucket, derived deterministically

This gate refuses to let the manifest drift back.

Exit codes
----------
  0  All 38 rockets match (canonical + display projection).
  1  Drift detected — prints per-rocket diff and how to refresh.
  2  Index file missing or unparseable.

Usage
-----
    python3 tools/check_index_canonical_family_parity.py            # --check (default)
    python3 tools/check_index_canonical_family_parity.py --report   # advisory only

@req Rule #14 (Cross-Language Schema Parity)
@req Rule #59 (Test-the-Tester) — see tools/tests/test_check_index_canonical_family_parity.py
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

# Import the FAMILY_BUCKETS table from the generator so the gate and the
# tool share a single source of truth for the canonical → bucket
# projection (Rule #23 reusability).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from regenerate_index_json import FAMILY_BUCKETS, _bucket  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"
INDEX_PATH = ROCKETS_DIR / "index.json"
PROPERTIES_FILENAME = "rocket_properties.yaml"


@dataclass(frozen=True)
class FamilyDrift:
    """One per-rocket mismatch."""

    rocket_id: str
    yaml_family: str
    index_family: str
    index_display_family: str
    expected_display_family: str
    kind: str  # 'canonical_drift' | 'display_drift' | 'missing_display' | 'missing_canonical'

    def describe(self) -> str:
        if self.kind == "canonical_drift":
            return (
                f"  {self.rocket_id:42s} index.family={self.index_family!r:32s} "
                f"yaml.family={self.yaml_family!r}"
            )
        if self.kind == "display_drift":
            return (
                f"  {self.rocket_id:42s} index.display_family={self.index_display_family!r:18s} "
                f"expected={self.expected_display_family!r}  (from canonical {self.yaml_family!r})"
            )
        if self.kind == "missing_display":
            return f"  {self.rocket_id:42s} MISSING display_family (expected {self.expected_display_family!r})"
        if self.kind == "missing_canonical":
            return f"  {self.rocket_id:42s} MISSING family (expected {self.yaml_family!r})"
        return f"  {self.rocket_id:42s} unknown drift kind: {self.kind}"


def _load_yaml_family(rocket_id: str, base_dir: Path) -> str:
    """Read ``meta.family`` from the rocket's YAML; '' when absent."""
    yml_path = base_dir / rocket_id / PROPERTIES_FILENAME
    if not yml_path.is_file():
        return ""
    raw = yaml.safe_load(yml_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        return ""
    meta = raw.get("meta") or {}
    if not isinstance(meta, dict):
        return ""
    return str(meta.get("family") or "")


def find_drifts(base_dir: Path = ROCKETS_DIR) -> list[FamilyDrift]:
    """Walk every entry in ``index.json`` and report any drift."""
    index_path = base_dir / "index.json"
    if not index_path.is_file():
        raise FileNotFoundError(f"index.json not found at {index_path}")
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    rockets = payload.get("rockets") or []
    drifts: list[FamilyDrift] = []
    for entry in rockets:
        rocket_id = str(entry.get("id") or "")
        if not rocket_id:
            continue
        yaml_family = _load_yaml_family(rocket_id, base_dir)
        index_family = str(entry.get("family") or "")
        index_display_family = str(entry.get("display_family") or "")
        expected_display = _bucket(yaml_family) if yaml_family else "tactical"
        # 1. Missing canonical field altogether.
        if "family" not in entry:
            drifts.append(
                FamilyDrift(
                    rocket_id=rocket_id,
                    yaml_family=yaml_family,
                    index_family="",
                    index_display_family=index_display_family,
                    expected_display_family=expected_display,
                    kind="missing_canonical",
                )
            )
            continue
        # 2. Missing display_family field.
        if "display_family" not in entry:
            drifts.append(
                FamilyDrift(
                    rocket_id=rocket_id,
                    yaml_family=yaml_family,
                    index_family=index_family,
                    index_display_family="",
                    expected_display_family=expected_display,
                    kind="missing_display",
                )
            )
            continue
        # 3. Canonical drift: index.family must equal YAML meta.family.
        if index_family != yaml_family:
            drifts.append(
                FamilyDrift(
                    rocket_id=rocket_id,
                    yaml_family=yaml_family,
                    index_family=index_family,
                    index_display_family=index_display_family,
                    expected_display_family=expected_display,
                    kind="canonical_drift",
                )
            )
        # 4. Display drift: index.display_family must match FAMILY_BUCKETS[canonical].
        if index_display_family != expected_display:
            drifts.append(
                FamilyDrift(
                    rocket_id=rocket_id,
                    yaml_family=yaml_family,
                    index_family=index_family,
                    index_display_family=index_display_family,
                    expected_display_family=expected_display,
                    kind="display_drift",
                )
            )
    return drifts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "F-4 Rule #14 guard: enforce that index.json::family is the "
            "CANONICAL family (matches rocket_properties.yaml::meta.family) "
            "and that display_family is the legacy bucket projected from it."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        default=True,
        help="Exit 1 if any drift found (default).",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Advisory mode — always exit 0, just print drift summary.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of human-readable text.",
    )
    parser.add_argument(
        "--base",
        type=Path,
        default=None,
        help="Override rocket_models directory (test hook).",
    )
    args = parser.parse_args(argv)

    base = args.base.resolve() if args.base is not None else ROCKETS_DIR
    try:
        drifts = find_drifts(base)
    except FileNotFoundError as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"FATAL: {exc}", file=sys.stderr)
        return 2

    if args.json:
        payload = {
            "drift_count": len(drifts),
            "drifts": [
                {
                    "rocket_id": d.rocket_id,
                    "kind": d.kind,
                    "yaml_family": d.yaml_family,
                    "index_family": d.index_family,
                    "index_display_family": d.index_display_family,
                    "expected_display_family": d.expected_display_family,
                }
                for d in drifts
            ],
            "buckets_known": sorted(set(FAMILY_BUCKETS.values())),
        }
        print(json.dumps(payload, indent=2))
        return 0 if not drifts or args.report else 1

    if not drifts:
        print(
            f"OK: index.json canonical family parity holds "
            f"(checked {len(json.loads((base / 'index.json').read_text())['rockets'])} rockets)."
        )
        return 0

    print(f"DRIFT: {len(drifts)} mismatch(es) between index.json and rocket_properties.yaml:")
    for d in drifts:
        print(d.describe())
    print()
    print(
        "Fix: re-run `python3 tools/regenerate_index_json.py --write` to refresh\n"
        "     the manifest from the on-disk YAMLs, then\n"
        "     `python3 tools/build_catalog_manifest.py --write` to refresh\n"
        "     the Rule #68 catalog_manifest.json so its sealed hash includes\n"
        "     the new index.json bytes."
    )
    return 0 if args.report else 1


if __name__ == "__main__":
    sys.exit(main())
