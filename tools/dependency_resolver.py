#!/usr/bin/env python3
"""R7.2.2 — Algorithm dependency resolver.

Reads <algo>.deps.yaml manifests and resolves the source file list
for a given algorithm selection + target profile.

@req SR-DEP-RESOLVER-001
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCAN_ROOT = "core_cpp/src"
VALID_CATEGORIES = ("flight_essential", "flight_optional", "design_only")


class DependencyResolverError(Exception):
    pass


@dataclass
class ResolvedBuild:
    flight_essential: List[str]
    flight_optional: List[str]
    excluded: List[str]
    tuning_artifacts: List[str]
    total_sources: int


def discover_manifests(scan_root: Path) -> List[Dict]:
    """Find and parse all *.deps.yaml under scan_root."""
    if not scan_root.is_dir():
        return []
    manifests: list[dict] = []
    for path in sorted(scan_root.rglob("*.deps.yaml")):
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if data and isinstance(data, dict) and "algorithm" in data:
            data["_manifest_path"] = str(path)
            manifests.append(data)
    return manifests


def resolve(
    algorithm_ids: List[str], profile: str, manifests: List[Dict]
) -> ResolvedBuild:
    """Resolve the source set for the given algorithms + profile.

    1. Start with all flight_essential sources (always ship).
    2. For each requested algorithm_id, validate profile compatibility,
       add its sources to flight_optional, route transitive_deps by category.
    3. Collect tuning_artifacts from selected manifests.
    4. Non-selected flight_optional manifest sources → excluded.
    """
    manifests_by_id = {m["algorithm"]: m for m in manifests}

    for algo_id in algorithm_ids:
        if algo_id not in manifests_by_id:
            known = sorted(manifests_by_id.keys())
            raise DependencyResolverError(
                f"unknown algorithm '{algo_id}'; known: {', '.join(known)}"
            )

    fe_set: set[str] = set()
    fo_set: set[str] = set()
    excluded_set: set[str] = set()
    tuning: list[str] = []

    for m in manifests:
        if m["category"] != "flight_essential":
            continue
        for src in m.get("sources", []):
            fe_set.add(src)
        for dep in m.get("transitive_deps", []):
            fe_set.add(dep["path"])
        art = m.get("tuning_artifact")
        if art and isinstance(art, dict) and art.get("path"):
            tuning.append(art["path"])

    selected = set(algorithm_ids)
    for algo_id in algorithm_ids:
        m = manifests_by_id[algo_id]
        if m["category"] == "flight_essential":
            continue

        applicable = m.get("applicable_profiles", [])
        excluded_profiles = m.get("excluded_from_profiles", [])
        if profile in excluded_profiles or (applicable and profile not in applicable):
            raise DependencyResolverError(
                f"algorithm '{algo_id}' does not support profile '{profile}'; "
                f"applicable: {applicable}, excluded: {excluded_profiles}"
            )

        for src in m.get("sources", []):
            if src not in fe_set:
                fo_set.add(src)

        for dep in m.get("transitive_deps", []):
            path, cat = dep["path"], dep.get("category", "flight_optional")
            if cat == "flight_essential":
                fe_set.add(path)
            elif cat == "design_only":
                if path not in fe_set and path not in fo_set:
                    excluded_set.add(path)
            else:
                if path not in fe_set:
                    fo_set.add(path)

        art = m.get("tuning_artifact")
        if art and isinstance(art, dict) and art.get("path"):
            tuning.append(art["path"])

    for m in manifests:
        if m["algorithm"] in selected or m["category"] == "flight_essential":
            continue
        for src in m.get("sources", []):
            if src not in fe_set and src not in fo_set:
                excluded_set.add(src)

    return ResolvedBuild(
        flight_essential=sorted(fe_set),
        flight_optional=sorted(fo_set),
        excluded=sorted(excluded_set),
        tuning_artifacts=sorted(set(tuning)),
        total_sources=len(fe_set) + len(fo_set),
    )


def _resolve_scan_root(raw: Optional[str]) -> Path:
    if raw is None:
        return (REPO_ROOT / DEFAULT_SCAN_ROOT).resolve()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = (REPO_ROOT / candidate).resolve()
    return candidate


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="dependency_resolver",
        description="R7.2.2 — Resolve algorithm dependencies for FlightGncPackage builds.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--resolve",
        action="store_true",
        help="Resolve source set for the given algorithms + profile.",
    )
    mode.add_argument(
        "--list-algorithms",
        action="store_true",
        help="List all known algorithm IDs from manifests.",
    )
    mode.add_argument(
        "--list-profiles",
        action="store_true",
        help="List the union of all applicable_profiles across manifests.",
    )
    parser.add_argument(
        "--algorithms",
        type=str,
        default=None,
        help="Comma-separated algorithm IDs (required for --resolve).",
    )
    parser.add_argument(
        "--profile",
        type=str,
        default=None,
        help="Target profile: mcu, linux, or accelerated (required for --resolve).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON instead of human-readable output (for --resolve).",
    )
    parser.add_argument(
        "--scan-root",
        default=None,
        help=f"Directory to scan for *.deps.yaml. Default: {DEFAULT_SCAN_ROOT}",
    )
    return parser.parse_args(argv)


def _format_text(result: ResolvedBuild) -> str:
    lines: list[str] = []
    lines.append(f"=== Resolved Build ({result.total_sources} sources) ===")
    lines.append("")
    lines.append(f"flight_essential ({len(result.flight_essential)}):")
    for s in result.flight_essential:
        lines.append(f"  {s}")
    lines.append("")
    lines.append(f"flight_optional ({len(result.flight_optional)}):")
    for s in result.flight_optional:
        lines.append(f"  {s}")
    lines.append("")
    lines.append(f"excluded ({len(result.excluded)}):")
    for s in result.excluded:
        lines.append(f"  {s}")
    if result.tuning_artifacts:
        lines.append("")
        lines.append(f"tuning_artifacts ({len(result.tuning_artifacts)}):")
        for s in result.tuning_artifacts:
            lines.append(f"  {s}")
    return "\n".join(lines)


def _format_json(result: ResolvedBuild) -> str:
    return json.dumps(
        {
            "flight_essential": result.flight_essential,
            "flight_optional": result.flight_optional,
            "excluded": result.excluded,
            "tuning_artifacts": result.tuning_artifacts,
            "total_sources": result.total_sources,
        },
        indent=2,
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    scan_root = _resolve_scan_root(args.scan_root)

    if not scan_root.is_dir():
        sys.stderr.write(f"error: scan root does not exist: {scan_root}\n")
        return 1

    manifests = discover_manifests(scan_root)

    if args.list_algorithms:
        for m in manifests:
            sys.stdout.write(f"{m['algorithm']}\n")
        return 0

    if args.list_profiles:
        profiles: set[str] = set()
        for m in manifests:
            profiles.update(m.get("applicable_profiles", []))
        for p in sorted(profiles):
            sys.stdout.write(f"{p}\n")
        return 0

    if not args.algorithms:
        sys.stderr.write("error: --resolve requires --algorithms\n")
        return 2
    if not args.profile:
        sys.stderr.write("error: --resolve requires --profile\n")
        return 2

    algo_ids = [a.strip() for a in args.algorithms.split(",") if a.strip()]

    try:
        result = resolve(algo_ids, args.profile, manifests)
    except DependencyResolverError as e:
        sys.stderr.write(f"error: {e}\n")
        return 1

    if args.json:
        sys.stdout.write(_format_json(result) + "\n")
    else:
        sys.stdout.write(_format_text(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
