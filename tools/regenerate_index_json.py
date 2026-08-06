#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/regenerate_index_json.py — JIHAD rocket catalogue manifest generator.

Scans every rocket folder under ``web/public/data/rocket_models/`` and emits
a deterministic ``index.json`` manifest that the Vue picker + the FastAPI
``/api/rockets`` endpoint both consume. The previous generator (``tools/sync_rocket_catalogs.py``) used the
legacy rocket tree (deleted in Session 4) as its source — this
replacement reads the post-Session-4 SSOT instead.

Per ``docs/system/ROCKET_DATA_SSOT_PLAN.md`` §5.2 + AGENTS.md §6.2 the
SSOT lives under ``web/public/data/rocket_models/``; this tool keeps the
``index.json`` mirror in sync with the on-disk folders.

Each entry carries:

  * ``id``             — folder name
  * ``name``           — ``meta.display_name`` (fallback to id)
  * ``family``         — **CANONICAL** family from ``meta.family`` (e.g.
                         ``anti_tank_atgm``, ``hypersonic_glide_vehicle``).
                         Mirrors the YAML byte-for-byte so every consumer
                         that needs the precise classification (the wizard's
                         ``LIFT_TO_DRAG_BY_FAMILY[family]``, the controller
                         physics filter, the certification chain) reads
                         the same value the catalog declares.
                         F-4 closure (J-F4.INDEX-CANONICAL-FAMILY,
                         2026-06-05): pre-fix this field was the legacy
                         bucket label (``tactical`` / ``glide``), so any
                         consumer that fell back to the manifest hit the
                         3-to-1 lossy ``tactical → single_stage_tactical``
                         coercion (Qabthah1's true ``anti_tank_atgm`` with
                         L/D 0.8 became ``single_stage_tactical`` with
                         L/D 0.5 — wrong range badge by ~38 %).
  * ``display_family`` — legacy short bucket (``tactical``, ``glide``).
                         Kept for the library carousel + grid filters that
                         group rockets visually. Derived from ``family``
                         via the FAMILY_BUCKETS table below.
  * ``config``         — ``canard`` / ``tail`` / ``unknown`` (driven by
                         ``geometry.fin_location_kind`` or folder-name
                         heuristics).
  * ``stages``         — ``len(spec.stages)``.
  * ``description``    — short one-line summary built from envelope fields
                         (range_max_km + speed_max_mach) when present;
                         otherwise ``meta.notes`` first sentence; otherwise
                         "Migrated V1".
  * ``status``         — ``verified`` for the curated set, ``draft`` for
                         the rest.

Idempotent: re-running with no source change produces a byte-identical
manifest. ``--check`` mode exits non-zero on drift (CI gate).

Usage::

    python3 tools/regenerate_index_json.py --write
    python3 tools/regenerate_index_json.py --check

@req SR-DATA-INDEX-001 — rocket catalogue manifest deterministic + idempotent
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROCKETS_DIR = ROOT / "web" / "public" / "data" / "rocket_models"
INDEX_PATH = ROCKETS_DIR / "index.json"
PROPERTIES_FILENAME = "rocket_properties.yaml"

VERIFIED_IDS: frozenset[str] = frozenset({"Qabthah1"})

FAMILY_BUCKETS: dict[str, str] = {
    # ── Canonical families (J-R7.7.5.7 — single source of truth) ──
    # Mirrors shared/schemas/vehicle_taxonomy.yaml::canonical_families.
    # Display-group → manifest-bucket collapse:
    #   tactical / interceptor / cruise  → "tactical" (legacy bucket)
    #   glide                             → "glide"
    #   sounding REMOVED J-R7.7.5.23
    "air_to_air_short_range": "tactical",
    "air_to_air_medium_range": "tactical",
    "surface_to_air_atbm": "tactical",
    "surface_to_air_long_range": "tactical",
    "surface_to_air_multirole": "tactical",
    "manpads": "tactical",
    "anti_tank_atgm": "tactical",
    "air_to_ground_atgm": "tactical",
    "anti_ship_missile": "tactical",
    "anti_radiation_missile": "tactical",
    "artillery_rocket": "tactical",
    "loitering_munition": "tactical",
    "tactical_ballistic_missile": "tactical",
    "cruise_missile": "tactical",
    "single_stage_tactical": "tactical",
    # sounding_rocket + launch_vehicle REMOVED J-R7.7.5.23.
    "hypersonic_glide_vehicle": "glide",
    # ── Legacy short labels (kept for backwards-compat with any
    # downstream still reading the pre-J-R7.7.5.7 manifest snapshot).
    # New YAMLs MUST use canonical names; these entries exist only so
    # this tool keeps working during the rollout window.
    "air_to_air": "tactical",
    "air_to_ground": "tactical",
    "aam": "tactical",
    "anti_radiation": "tactical",
    "anti_tank_guided": "tactical",
    "anti_tank": "tactical",
    "anti_ship": "tactical",
    "artillery": "tactical",
    "ballistic": "tactical",
    "beyond_visual_range": "tactical",
    "cruise": "tactical",
    "surface_to_air": "tactical",
    "ship_launched_area_defense": "tactical",
    "tactical": "tactical",
    "hypersonic_glide": "glide",
    "glide": "glide",
    # sounding + space REMOVED J-R7.7.5.23.
    "strategic": "tactical",
    "migrated_v1": "tactical",
}


def _bucket(family: str) -> str:
    return FAMILY_BUCKETS.get(family, "tactical")


def _config(spec: dict[str, Any], rocket_id: str) -> str:
    geom = spec.get("geometry") if isinstance(spec, dict) else None
    if isinstance(geom, dict):
        loc = str(geom.get("fin_location_kind") or "").lower()
        if loc == "canard":
            return "canard"
        if loc == "tail":
            return "tail"
    lower = rocket_id.lower()
    if "canard" in lower:
        return "canard"
    if "tail" in lower:
        return "tail"
    return "tail"


def _humanise(rocket_id: str) -> str:
    return rocket_id.replace("_", " ").title()


def _description(spec: dict[str, Any], family: str) -> str:
    envelope = spec.get("envelope") if isinstance(spec, dict) else None
    if isinstance(envelope, dict):
        rng = envelope.get("range_max_km")
        mach = envelope.get("speed_max_mach")
        if isinstance(rng, (int, float)) and isinstance(mach, (int, float)):
            return (
                f"{_humanise(family)} — ~{int(round(rng))} km, "
                f"Mach {float(mach):.1f}."
            )
    return "Migrated V1"


def _entry(rocket_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    meta = spec.get("meta") if isinstance(spec, dict) else {}
    family_raw = ""
    display_name = rocket_id
    if isinstance(meta, dict):
        family_raw = str(meta.get("family") or "")
        display_name = str(meta.get("display_name") or rocket_id)
    # F-4 closure (J-F4.INDEX-CANONICAL-FAMILY, 2026-06-05): write the
    # CANONICAL family verbatim so every consumer that needs the precise
    # classification reads the same value the YAML declares. The legacy
    # 3-bucket label is preserved as `display_family` for the library
    # carousel / grid filters that group rockets visually.
    #
    # Backwards-compat note: pre-F-4 manifests carried `family` = bucket
    # only. Old clients that grep for `family: "tactical"` will see the
    # canonical (e.g. `anti_tank_atgm`) instead — they should switch to
    # `display_family`. The Rule #14 gate
    # `tools/check_index_canonical_family_parity.py` enforces the
    # canonical wire shape per-rocket so a regression cannot reintroduce
    # the lossy 3-to-1 collapse silently.
    bucket = _bucket(family_raw)
    stages = spec.get("stages") if isinstance(spec, dict) else None
    stage_count = len(stages) if isinstance(stages, list) else 1
    entry: dict[str, Any] = {
        "config": _config(spec, rocket_id),
        "description": _description(spec, family_raw or "tactical"),
        "display_family": bucket,
        "family": family_raw or "",
        "id": rocket_id,
        "name": display_name,
        "stages": stage_count,
        "status": "verified" if rocket_id in VERIFIED_IDS else "draft",
    }
    model_glb = ROCKETS_DIR / rocket_id / "model.glb"
    if model_glb.is_file():
        entry["model"] = True
    return entry


def _serialise(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def build_index(base: Path) -> dict[str, Any]:
    if not base.is_dir():
        raise FileNotFoundError(f"Rockets root not found: {base}")
    entries: list[dict[str, Any]] = []
    for child in sorted(base.iterdir(), key=lambda p: p.name):
        if not child.is_dir():
            continue
        if child.name.startswith("_"):
            continue
        spec_path = child / PROPERTIES_FILENAME
        if not spec_path.is_file():
            continue
        spec = yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
        if not isinstance(spec, dict):
            continue
        entries.append(_entry(child.name, spec))
    return {
        "_comment": (
            "AUTO-GENERATED by tools/regenerate_index_json.py from "
            "web/public/data/rocket_models/. DO NOT EDIT BY HAND \u2014 "
            "run `python3 tools/regenerate_index_json.py --write` to "
            "regenerate after adding/removing a rocket folder."
        ),
        "rockets": entries,
        "version": 1,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate web/public/data/rocket_models/index.json from the on-disk "
            "folder layout (deterministic, idempotent). Post-SSOT-migration "
            "replacement for tools/sync_rocket_catalogs.py."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if index.json is missing or out-of-date (no writes).",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help=(
            "Default behaviour \u2014 write index.json when drift is detected. "
            "Accepted explicitly so wrapper scripts can document intent."
        ),
    )
    parser.add_argument(
        "--base",
        type=Path,
        default=None,
        help=(
            "Override the rockets directory (defaults to "
            "web/public/data/rocket_models/). Used by tests."
        ),
    )
    args = parser.parse_args(argv)

    base = args.base.resolve() if args.base is not None else ROCKETS_DIR
    index_path = base / "index.json"
    payload = build_index(base)
    new_text = _serialise(payload)
    old_text = index_path.read_text(encoding="utf-8") if index_path.exists() else None

    if old_text == new_text:
        print(f"OK: index.json fresh ({len(payload['rockets'])} rockets).")
        return 0

    if args.check:
        print(
            f"DRIFT: index.json is out-of-date "
            f"(expected {len(payload['rockets'])} rockets).\n"
            f"Run `python3 tools/regenerate_index_json.py --write` to refresh."
        )
        return 1

    index_path.write_text(new_text, encoding="utf-8")
    print(f"OK: wrote index.json ({len(payload['rockets'])} rockets).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
