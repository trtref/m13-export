#!/usr/bin/env python3
"""J-PIPELINE.E2E.14.5 -- generated hardware catalog truth gate."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import generate_hardware_catalog as generator

ROOT = Path(__file__).resolve().parent.parent
GENERATED_PATH = ROOT / "data" / "components" / "index.generated.json"
LEGACY_PATH = ROOT / "data" / "components" / "index.json"

# The generator owns the category taxonomy.  Duplicating a subset here was
# the root cause that left storage and pyro outside the truth gate.
DRIVER_CATEGORIES = generator.DRIVER_CATEGORIES
NON_DRIVER_CATEGORIES = generator.NON_DRIVER_CATEGORIES
CATALOG_ONLY_CATEGORIES = generator.CATALOG_ONLY_CATEGORIES
SUPPORTED_CATEGORIES = generator.SUPPORTED_CATEGORIES
FORBIDDEN_LEGACY_IDS = {
    "fc-stm32h7-v1",
    "fc-pixhawk-6c",
    "baro-ms5611",
    "mag-rm3100",
    "seeker-iir-128",
    "seeker-arh-x",
    "actuator-volz-da-15",
}
def _rel(path: Path, root: Path = ROOT) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _driver_metadata(root: Path) -> dict[str, tuple[str, Path]]:
    out: dict[str, tuple[str, Path]] = {}
    for path in sorted((root / "embedded" / "drivers").glob("*/*/metadata.yaml")):
        data = generator._load_yaml(path)
        cid = data.get("id")
        category = data.get("category")
        if isinstance(cid, str) and isinstance(category, str):
            out[cid] = (category, path)
    return out


def _non_driver_metadata(root: Path) -> dict[str, tuple[str, Path]]:
    out: dict[str, tuple[str, Path]] = {}
    for path in sorted((root / "data" / "components" / "_non_driver").glob("*/*.yaml")):
        data = generator._load_yaml(path)
        cid = data.get("id")
        category = data.get("category")
        if isinstance(cid, str) and isinstance(category, str):
            out[cid] = (category, path)
    return out


def _catalog_only_metadata(root: Path) -> dict[str, tuple[str, Path]]:
    out: dict[str, tuple[str, Path]] = {}
    for path in sorted(
        (root / "data" / "components" / "_catalog_only").glob("*/*.yaml")
    ):
        data = generator._load_yaml(path)
        cid = data.get("id")
        category = data.get("category")
        if isinstance(cid, str) and isinstance(category, str):
            out[cid] = (category, path)
    return out


def run_checks(root: Path = ROOT) -> dict[str, Any]:
    generated_path = root / "data" / "components" / "index.generated.json"
    legacy_path = root / "data" / "components" / "index.json"
    summary: dict[str, Any] = {
        "catalog": _rel(generated_path, root),
        "issues": [],
        "component_count": 0,
        "driver_count": 0,
        "board_count": 0,
    }

    if legacy_path.exists():
        summary["issues"].append(
            f"legacy mock catalog still exists: {_rel(legacy_path, root)}"
        )
    if not generated_path.exists():
        summary["issues"].append(f"generated catalog missing: {_rel(generated_path, root)}")
        return summary

    try:
        actual_text = generated_path.read_text(encoding="utf-8")
        actual = json.loads(actual_text)
    except json.JSONDecodeError as exc:
        summary["issues"].append(f"generated catalog is invalid JSON: {exc}")
        return summary

    try:
        expected_text = generator.render_catalog(generator.build_catalog(root))
    except generator.CatalogBuildError as exc:
        summary["issues"].append(f"generator failed: {exc}")
        return summary

    if actual_text != expected_text:
        summary["issues"].append(
            "data/components/index.generated.json is stale; run "
            "python3 tools/generate_hardware_catalog.py --write"
        )

    components = actual.get("components", [])
    if not isinstance(components, list):
        summary["issues"].append("catalog components must be a list")
        return summary
    summary["component_count"] = len(components)

    board_ids = {
        path.parent.name
        for path in (root / "embedded" / "boards").glob("*/board.yaml")
    }
    driver_meta = _driver_metadata(root)
    non_driver_meta = _non_driver_metadata(root)
    catalog_only_meta = _catalog_only_metadata(root)
    seen: set[str] = set()
    driver_ids: set[str] = set()

    for idx, entry in enumerate(components):
        if not isinstance(entry, dict):
            summary["issues"].append(f"component index {idx} is not an object")
            continue
        cid = entry.get("id")
        category = entry.get("category")
        if not isinstance(cid, str) or not cid:
            summary["issues"].append(f"component index {idx} missing id")
            continue
        if cid in seen:
            summary["issues"].append(f"duplicate component id: {cid}")
        seen.add(cid)
        if cid in FORBIDDEN_LEGACY_IDS:
            summary["issues"].append(f"forbidden retired component still present: {cid}")

        if category == "fc":
            if cid not in board_ids:
                summary["issues"].append(
                    f"fc entry {cid} has no matching embedded/boards/{cid}/board.yaml"
                )
            else:
                summary["board_count"] += 1
        elif cid in catalog_only_meta:
            meta = catalog_only_meta[cid]
            if meta[0] != category:
                summary["issues"].append(
                    f"catalog-only component {cid} category {category!r} "
                    f"!= metadata {meta[0]!r}"
                )
        elif category in DRIVER_CATEGORIES:
            driver_ids.add(cid)
            meta = driver_meta.get(cid)
            if meta is None:
                summary["issues"].append(f"driver component {cid} has no metadata.yaml")
            elif meta[0] != category:
                summary["issues"].append(
                    f"driver component {cid} category {category!r} != metadata {meta[0]!r}"
                )
        elif category in NON_DRIVER_CATEGORIES:
            meta = non_driver_meta.get(cid)
            if meta is None:
                summary["issues"].append(f"non-driver component {cid} has no source YAML")
            elif meta[0] != category:
                summary["issues"].append(
                    f"non-driver component {cid} category {category!r} != metadata {meta[0]!r}"
                )
        elif category not in SUPPORTED_CATEGORIES:
            summary["issues"].append(f"component {cid} has unsupported category {category!r}")

    missing_boards = sorted(board_ids - seen)
    for board_id in missing_boards:
        summary["issues"].append(f"board {board_id} missing from generated catalog")

    # Exact source closure, not a hand-maintained sample list: every metadata
    # row in every supported category must survive generation and every
    # generated row must point back to its source.
    missing_driver_ids = sorted(set(driver_meta) - driver_ids)
    for cid in missing_driver_ids:
        summary["issues"].append(f"driver metadata component missing: {cid}")
    missing_non_driver_ids = sorted(set(non_driver_meta) - seen)
    for cid in missing_non_driver_ids:
        summary["issues"].append(f"non-driver metadata component missing: {cid}")
    missing_catalog_only_ids = sorted(set(catalog_only_meta) - seen)
    for cid in missing_catalog_only_ids:
        summary["issues"].append(f"catalog-only component missing: {cid}")

    summary["driver_count"] = len(driver_ids)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking mode (default)")
    mode.add_argument("--report", action="store_true", help="advisory mode")
    mode.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    summary = run_checks(ROOT)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    print("J-PIPELINE.E2E.14.5 -- Hardware Catalog Truth")
    print(f"  catalog:    {summary['catalog']}")
    print(f"  components: {summary['component_count']}")
    print(f"  boards:     {summary['board_count']}")
    print(f"  drivers:    {summary['driver_count']}")
    if summary["issues"]:
        print(f"  FAIL: {len(summary['issues'])} issue(s)")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    else:
        print("  OK: generated catalog matches boards, driver metadata, and non-driver sources.")

    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
