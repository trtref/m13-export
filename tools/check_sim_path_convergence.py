#!/usr/bin/env python3
"""J-RULE-FIX-2026-06-08 — Rule #100 (Sim Path Convergence) — CI gate.

Enforces that every simulator construction path in DAL >= B consumes
the same canonical catalog subset (or has a documented divergence
allow-list entry with rationale).

The gate reads ``docs/system/SIM_PATH_REGISTRY.yaml`` and the
companion ``SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml``, then:

  1. Validates registry schema (every path has entry_point_file,
     entry_point_function, dal_role, catalog_consumption_surface).
  2. Validates entry_point_file exists on disk.
  3. Validates allow-list schema (every entry has divergent_field,
     path_consumes, path_omits, divergence_rationale, permanent flag).
  4. Computes the symmetric difference between every pair of paths.
  5. For each (path_a, path_b, divergent_field) triple: looks up an
     allow-list entry. If none exists -> issue raised.

Status modes:

  ``--check``  (default) blocking — exit 1 on any unallowed divergence
  ``--report`` advisory — always exit 0
  ``--json``   machine-readable manifest

Founded 2026-06-08 (J-RULE-FIX-2026-06-08). Advisory mode by default
in CI per ``RULE_ADVISORY_DEADLINES.yaml::rule_100`` until v1.1
Phases 1-4 close the 10 founding divergent fields between
``cpp_fleet_runner`` and ``python_wizard_runs``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #100 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "SIM_PATH_REGISTRY.yaml"
ALLOW_LIST_PATH = (
    ROOT / "docs" / "system" / "SIM_PATH_DIVERGENCE_ALLOW_LIST.yaml"
)

VALID_DAL_ROLES = {
    "production",
    "production_secondary",
    "fleet_runner",
    "test_only",
    "embedded_build",
}

REQUIRED_PATH_FIELDS = {
    "id",
    "entry_point_file",
    "entry_point_function",
    "dal_role",
    "catalog_consumption_surface",
}

REQUIRED_ALLOW_LIST_FIELDS = {
    "id",
    "divergent_field",
    "path_consumes",
    "path_omits",
    "divergence_rationale",
}


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _load_registries() -> tuple[dict[str, Any], dict[str, Any]]:
    if not REGISTRY_PATH.exists():
        raise SystemExit(
            f"Rule #100 registry not found at {REGISTRY_PATH} — "
            "founding session J-RULE-FIX-2026-06-08 must ship the registry."
        )
    registry = _load_yaml(REGISTRY_PATH)
    allow_list = _load_yaml(ALLOW_LIST_PATH)
    return registry, allow_list


def _check_path_entry(path: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    pid = path.get("id", "<missing-id>")

    missing = REQUIRED_PATH_FIELDS - set(path.keys())
    if missing:
        issues.append(
            f"[path:{pid}] missing required fields: {sorted(missing)}"
        )
        return issues

    dal_role = path["dal_role"]
    if dal_role not in VALID_DAL_ROLES:
        issues.append(
            f"[path:{pid}] invalid dal_role '{dal_role}' "
            f"(expected one of {sorted(VALID_DAL_ROLES)})"
        )

    entry_point_file = path["entry_point_file"]
    full = ROOT / entry_point_file
    if not full.exists():
        issues.append(
            f"[path:{pid}] entry_point_file does not exist: "
            f"{entry_point_file}"
        )

    surface = path["catalog_consumption_surface"]
    if not isinstance(surface, list):
        issues.append(
            f"[path:{pid}] catalog_consumption_surface must be a list "
            f"(got {type(surface).__name__})"
        )
    elif not surface:
        issues.append(
            f"[path:{pid}] catalog_consumption_surface is empty — "
            "a simulator path with zero catalog consumption is "
            "either misregistered or trivially divergent from every "
            "other path."
        )

    return issues


def _check_allow_list_entry(entry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    eid = entry.get("id", "<missing-id>")

    missing = REQUIRED_ALLOW_LIST_FIELDS - set(entry.keys())
    if missing:
        issues.append(
            f"[allow-list:{eid}] missing required fields: {sorted(missing)}"
        )
        return issues

    rationale = entry.get("divergence_rationale", "").strip()
    if len(rationale) < 30:
        issues.append(
            f"[allow-list:{eid}] divergence_rationale too short "
            f"({len(rationale)} chars; minimum 30)."
        )

    if entry.get("permanent") is False and not entry.get(
        "remove_by_session"
    ):
        issues.append(
            f"[allow-list:{eid}] permanent: false requires "
            "remove_by_session (Rule #11 closure discipline)."
        )

    # Validate path lists are non-empty + don't overlap
    consumes = set(entry.get("path_consumes", []) or [])
    omits = set(entry.get("path_omits", []) or [])
    if not consumes:
        issues.append(
            f"[allow-list:{eid}] path_consumes is empty — divergence "
            "must reference at least one path that DOES consume the field."
        )
    if not omits:
        issues.append(
            f"[allow-list:{eid}] path_omits is empty — divergence "
            "must reference at least one path that OMITS the field."
        )
    overlap = consumes & omits
    if overlap:
        issues.append(
            f"[allow-list:{eid}] path overlap between consumes and omits: "
            f"{sorted(overlap)} — a path cannot both consume and omit."
        )

    return issues


def _compute_divergences(
    paths: list[dict[str, Any]],
) -> list[tuple[str, str, str]]:
    """Return list of (path_a, path_b, divergent_field) triples.

    A field consumed by path_a but not by path_b is one triple.
    The reverse (consumed by b, missing from a) is a separate triple.
    """
    triples: list[tuple[str, str, str]] = []
    for i, a in enumerate(paths):
        a_id = a.get("id", "")
        a_surface = set(a.get("catalog_consumption_surface", []) or [])
        for b in paths[i + 1 :]:
            b_id = b.get("id", "")
            b_surface = set(b.get("catalog_consumption_surface", []) or [])
            # Fields in A but not B
            for field in sorted(a_surface - b_surface):
                triples.append((a_id, b_id, field))
            # Fields in B but not A
            for field in sorted(b_surface - a_surface):
                triples.append((b_id, a_id, field))
    return triples


def _entry_matches_triple(
    entry: dict[str, Any],
    triple: tuple[str, str, str],
) -> bool:
    """Whether a single allow-list entry covers a divergence triple."""
    consumes_path, omits_path, field = triple
    entry_consumes = set(entry.get("path_consumes", []) or [])
    entry_omits = set(entry.get("path_omits", []) or [])
    entry_field = entry.get("divergent_field", "")
    # Wildcard: ALL_CSV_CONTENTS matches any field for the listed paths
    if entry_field == "ALL_CSV_CONTENTS":
        return consumes_path in entry_consumes and omits_path in entry_omits
    return (
        entry_field == field
        and consumes_path in entry_consumes
        and omits_path in entry_omits
    )


def _is_divergence_allowed(
    triple: tuple[str, str, str],
    allow_entries: list[dict[str, Any]],
) -> bool:
    """Check whether (path_consumes, path_omits, divergent_field) is allow-listed."""
    return any(_entry_matches_triple(entry, triple) for entry in allow_entries)


def _find_dead_allow_entries(
    triples: list[tuple[str, str, str]],
    allow_entries: list[dict[str, Any]],
) -> list[str]:
    """J-FIX-AUDIT-2026-06-29 (Rule #15 root-cause + Rule #38 honesty).

    An allow-list entry that matches ZERO computed divergence triples is
    DEAD WEIGHT: it suppresses a divergence the registry does not even
    model, so the gate stays green on FICTION. The founding instance was
    `fin-deflection-drag-cd-delta-python-wizard-pending` — the field was
    absent from `cpp_fleet_runner.catalog_consumption_surface`, so the
    symmetric-diff never produced the triple, so the entry covered nothing
    while the real code-level divergence (compute_fin_drag true vs False)
    flew under the gate.

    Returns a list of issue strings (one per dead entry).
    """
    issues: list[str] = []
    for entry in allow_entries:
        eid = entry.get("id", "<missing-id>")
        if any(_entry_matches_triple(entry, t) for t in triples):
            continue
        field = entry.get("divergent_field", "")
        issues.append(
            f"[allow-list:{eid}] DEAD ENTRY — divergent_field '{field}' "
            "(for the declared path_consumes/path_omits) matches NO computed "
            "divergence. Either the field is missing from the consuming path's "
            "catalog_consumption_surface in SIM_PATH_REGISTRY.yaml (so the real "
            "divergence is hidden — 'green on fiction'), or the entry is stale "
            "and should be removed (Rule #38 honesty + Rule #15 root-cause)."
        )
    return issues


def run_checks() -> dict[str, Any]:
    registry, allow_list = _load_registries()
    paths = registry.get("paths", []) or []
    allow_entries = allow_list.get("entries", []) or []

    def _rel(p: Path) -> str:
        try:
            return str(p.relative_to(ROOT))
        except ValueError:
            return str(p)

    summary: dict[str, Any] = {
        "rule": "Rule #100 — Sim Path Convergence Discipline",
        "registry_path": _rel(REGISTRY_PATH),
        "allow_list_path": _rel(ALLOW_LIST_PATH),
        "path_count": len(paths),
        "allow_list_entry_count": len(allow_entries),
        "divergences_total": 0,
        "divergences_allowed": 0,
        "divergences_blocked": 0,
        "issues": [],
        "blocked_divergences": [],
    }

    # Validate schemas
    for path in paths:
        summary["issues"].extend(_check_path_entry(path))
    for entry in allow_entries:
        summary["issues"].extend(_check_allow_list_entry(entry))

    # Compute divergences + cross-check allow-list
    if not summary["issues"]:
        triples = _compute_divergences(paths)
        summary["divergences_total"] = len(triples)
        for triple in triples:
            if _is_divergence_allowed(triple, allow_entries):
                summary["divergences_allowed"] += 1
            else:
                summary["divergences_blocked"] += 1
                consumes, omits, field = triple
                msg = (
                    f"Path '{consumes}' consumes '{field}' but path "
                    f"'{omits}' omits it — no allow-list entry. "
                    "Either wire the omitting path or add a "
                    "SIM_PATH_DIVERGENCE_ALLOW_LIST entry."
                )
                summary["blocked_divergences"].append(msg)
                summary["issues"].append(msg)

        # Rule #15 root-cause + Rule #38 honesty: an allow-list entry that
        # matches no computed divergence is dead weight ("green on fiction").
        dead = _find_dead_allow_entries(triples, allow_entries)
        summary["dead_allow_entries"] = len(dead)
        summary["issues"].extend(dead)

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #100 (Sim Path Convergence) CI gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking (default)")
    mode.add_argument("--report", action="store_true", help="advisory (exit 0)")
    mode.add_argument(
        "--json", action="store_true", help="machine-readable manifest"
    )
    args = parser.parse_args(argv)

    summary = run_checks()

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    # Human-readable report
    print(f"Rule #100 — Sim Path Convergence Discipline")
    print(f"  registry:   {summary['registry_path']}")
    print(f"  allow-list: {summary['allow_list_path']}")
    print(f"  paths:      {summary['path_count']}")
    print(f"  allow-list: {summary['allow_list_entry_count']} entries")
    print(
        f"  divergences: {summary['divergences_total']} total "
        f"({summary['divergences_allowed']} allowed, "
        f"{summary['divergences_blocked']} blocked)"
    )
    print()

    if summary["issues"]:
        print(f"❌ {len(summary['issues'])} issue(s):")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    else:
        print("✅ All Rule #100 checks pass.")

    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
