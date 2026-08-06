#!/usr/bin/env python3
"""J-R3.10.1 — DO-178C DAL Mapping populator.

Harvests ``docs/system/SRS.yaml`` and emits a single canonical YAML
at ``docs/system/standards/do178c_dal_mapping.yaml`` that answers the
two questions every DO-178C reviewer asks of a software product:

  1. **DAL assignment per requirement** — every SR has an assigned
     DAL (A/B/C/D), and every DAL bucket has the right verification
     level (test / review / analysis) per DO-178C §6.

  2. **Objective coverage per DAL** — DO-178C §A specifies a matrix
     of objectives (Tables A-1 through A-10) that must be satisfied
     for each DAL. We map JIHAD artifacts to the objectives we can
     demonstrably satisfy today, and mark the rest as
     ``deferred_dal_a_reviewer``.

Source-of-truth files harvested
-------------------------------

  - ``docs/system/SRS.yaml``  → live SR catalog (DAL A/B/C/D, verification
        levels, categories, components, test_file references).
  - ``docs/system/traceability_matrix.yaml`` → canonical, scanned
        SR-to-code/test traceability status and explicit gap inventory.
  - ``data/golden/fleet_v2/manifest.json`` → SHA-pinned trajectories
        (Solution Verification anchor — same source as AIAA G-077).
  - ``docs/system/standards/aiaa_g077_vv_evidence.yaml`` → V&V
        evidence catalog (closed via J-R3.10.4).

The populator does NOT re-run any tests. Like the AIAA G-077
populator, it harvests existing artifacts. Coverage that requires
external tools (MCDC via gcov, independent review by a DER) is
marked ``deferred_dal_a_reviewer`` rather than fabricated.

@req SR-CMP-DO178C-001
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml  # type: ignore[import]

from evidence_provenance import build_input_manifest, git_context, strip_volatile_metadata

ROOT = Path(__file__).resolve().parents[1]
PENDING_PLAN_PATH = ROOT / "PENDING_PLAN.md"
SRS_PATH = ROOT / "docs" / "system" / "SRS.yaml"
TRACEABILITY_PATH = ROOT / "docs" / "system" / "traceability_matrix.yaml"
AIAA_PATH = ROOT / "docs" / "system" / "standards" / "aiaa_g077_vv_evidence.yaml"
GOLDEN_MANIFEST = ROOT / "data" / "golden" / "fleet_v2" / "manifest.json"
PROJECT_PROVENANCE_PATH = ROOT / "docs" / "system" / "PROVENANCE.md"
WORKFLOWS_PATH = ROOT / ".github" / "workflows"
BOARD_MANIFEST_VALIDATOR = ROOT / "tools" / "board_manifest_validator.py"
EVIDENCE_OUT = ROOT / "docs" / "system" / "standards" / "do178c_dal_mapping.yaml"
GENERATOR_PATH = Path(__file__).resolve()
PROVENANCE_INPUTS = (
    PENDING_PLAN_PATH,
    SRS_PATH,
    TRACEABILITY_PATH,
    AIAA_PATH,
    GOLDEN_MANIFEST,
    PROJECT_PROVENANCE_PATH,
    WORKFLOWS_PATH,
    BOARD_MANIFEST_VALIDATOR,
    GENERATOR_PATH,
)

# DO-178C DAL definitions, in descending order of rigour.
DAL_ORDER: Tuple[str, ...] = ("A", "B", "C", "D")

# DO-178C verification level taxonomy from SRS.yaml's `verification:`
# field. The populator does not assign these; it harvests them.
VERIFICATION_LEVELS: Tuple[str, ...] = ("test", "review", "analysis")

# DO-178C Annex A objective tables (RTCA DO-178C §A, names per the
# standard). The "must be satisfied" rules are encoded in
# ``_objective_requirements`` below — each entry maps an objective
# id to (a) the DAL levels at which it is mandatory and (b) whether
# independence is required at DAL A. This is the canonical DO-178C
# §12 table flattened to data; it is the contract a reviewer signs
# off against.
_DO178C_OBJECTIVES: Tuple[Dict[str, Any], ...] = (
    {
        "table": "A-1",
        "name": "Software Planning Process",
        "objective_id": "A-1.1",
        "summary": "Plans for SW aspects of certification are produced",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": "PENDING_PLAN.md",
        "jihad_evidence_kind": "release_plans",
        "status": "closed",
    },
    {
        "table": "A-2",
        "name": "Software Development Process",
        "objective_id": "A-2.1",
        "summary": "Software requirements are developed",
        "mandatory_dals": ("A", "B", "C", "D"),
        "jihad_evidence_path": "docs/system/SRS.yaml",
        "jihad_evidence_kind": "requirements_catalog",
        "status": "closed",
    },
    {
        "table": "A-3",
        "name": "Verification of Outputs of SW Requirements Process",
        "objective_id": "A-3.1",
        "summary": "SW high-level requirements comply with system requirements",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": "docs/system/SRS.yaml + R*_PLAN.md cross-references",
        "jihad_evidence_kind": "traceability_text",
        "status": "partial",
    },
    {
        "table": "A-3",
        "name": "Verification of Outputs of SW Requirements Process",
        "objective_id": "A-3.7",
        "summary": "SW high-level requirements are traceable to system requirements",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": (
            "docs/system/SRS.yaml `phase:` links + "
            "docs/system/traceability_matrix.yaml"
        ),
        "jihad_evidence_kind": "phase_traceability",
        "status": "partial",
    },
    {
        "table": "A-4",
        "name": "Verification of Outputs of SW Design Process",
        "objective_id": "A-4.1",
        "summary": "Low-level requirements comply with high-level requirements",
        "mandatory_dals": ("A", "B"),
        "jihad_evidence_path": "Memory archive + design notes per release",
        "jihad_evidence_kind": "design_notes",
        "status": "deferred_dal_a_reviewer",
    },
    {
        "table": "A-5",
        "name": "Verification of Outputs of SW Coding & Integration",
        "objective_id": "A-5.1",
        "summary": "Source code complies with low-level requirements",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": "Every SR has a `component:` field pointing to the implementation file",
        "jihad_evidence_kind": "component_traceability",
        "status": "partial",
    },
    {
        "table": "A-6",
        "name": "Testing of Outputs of Integration Process",
        "objective_id": "A-6.1",
        "summary": "Executable Object Code complies with high-level requirements",
        "mandatory_dals": ("A", "B", "C", "D"),
        "jihad_evidence_path": "core_cpp/tests/ + py_glue/tests/ + web/src/**/__tests__/ + web/e2e/",
        "jihad_evidence_kind": "test_suite_count",
        "status": "partial",
    },
    {
        "table": "A-6",
        "name": "Testing of Outputs of Integration Process",
        "objective_id": "A-6.5",
        "summary": "Test coverage of high-level requirements is achieved",
        "mandatory_dals": ("A", "B", "C", "D"),
        "jihad_evidence_path": "SRS.yaml `verification: test` + `test_file:` cross-reference",
        "jihad_evidence_kind": "sr_to_test_traceability",
        "status": "partial",
    },
    {
        "table": "A-7",
        "name": "Verification of Verification Process Results",
        "objective_id": "A-7.1",
        "summary": "Test procedures are correct",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": "docs/system/standards/aiaa_g077_vv_evidence.yaml (J-R3.10.4)",
        "jihad_evidence_kind": "vv_catalog",
        "status": "closed",
    },
    {
        "table": "A-7",
        "name": "Verification of Verification Process Results",
        "objective_id": "A-7.5",
        "summary": "Test coverage of software structure (MCDC) is achieved",
        "mandatory_dals": ("A",),
        "jihad_evidence_path": "gcov / llvm-cov MCDC report (pending)",
        "jihad_evidence_kind": "mcdc_coverage",
        "status": "deferred_dal_a_reviewer",
    },
    {
        "table": "A-7",
        "name": "Verification of Verification Process Results",
        "objective_id": "A-7.6",
        "summary": "Test coverage of software structure (decision coverage) is achieved",
        "mandatory_dals": ("A", "B"),
        "jihad_evidence_path": "gcov / llvm-cov branch coverage report (pending)",
        "jihad_evidence_kind": "decision_coverage",
        "status": "deferred_dal_a_reviewer",
    },
    {
        "table": "A-7",
        "name": "Verification of Verification Process Results",
        "objective_id": "A-7.7",
        "summary": "Test coverage of software structure (statement coverage) is achieved",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": "gcov / llvm-cov line coverage report (pending)",
        "jihad_evidence_kind": "statement_coverage",
        "status": "deferred_dal_a_reviewer",
    },
    {
        "table": "A-8",
        "name": "Software Configuration Management Process",
        "objective_id": "A-8.1",
        "summary": "Configuration items are identified",
        "mandatory_dals": ("A", "B", "C", "D"),
        "jihad_evidence_path": "docs/system/PROVENANCE.md + data/golden/fleet_v2/manifest.json (SHA-pinned)",
        "jihad_evidence_kind": "provenance_doc",
        "status": "closed",
    },
    {
        "table": "A-9",
        "name": "Software Quality Assurance Process",
        "objective_id": "A-9.1",
        "summary": "Software quality assurance processes are followed",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": ".github/workflows/ + tools/board_manifest_validator.py + freshness gates",
        "jihad_evidence_kind": "ci_workflows",
        "status": "partial",
    },
    {
        "table": "A-10",
        "name": "Certification Liaison Process",
        "objective_id": "A-10.1",
        "summary": "Communication is established with the certification authority",
        "mandatory_dals": ("A", "B", "C"),
        "jihad_evidence_path": "Deferred — no certification authority engaged (commercial pre-cert state)",
        "jihad_evidence_kind": "external_engagement",
        "status": "deferred_dal_a_reviewer",
    },
)


# ---------------------------------------------------------------------------
# Harvesters
# ---------------------------------------------------------------------------


def _load_srs() -> List[Dict[str, Any]]:
    with SRS_PATH.open("r", encoding="utf-8") as fh:
        payload = yaml.safe_load(fh)
    if not isinstance(payload, dict):
        raise SystemExit(f"SRS.yaml did not parse to a dict; got {type(payload).__name__}")
    sr_list = payload.get("requirements", [])
    if not isinstance(sr_list, list):
        raise SystemExit("SRS.yaml.requirements is not a list")
    return [sr for sr in sr_list if isinstance(sr, dict)]


def _aiaa_summary() -> Dict[str, Any]:
    """Pull the AIAA G-077 catalog freshness chip so the DO-178C
    mapping inherits a single ``last_updated`` heartbeat across the
    compliance suite. Falls back to an empty dict if the AIAA catalog
    has not been populated yet.
    """
    if not AIAA_PATH.exists():
        return {}
    try:
        with AIAA_PATH.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError):
        return {}


def _traceability_summary() -> Dict[str, Any]:
    """Load the canonical scanner result and fail loudly if unavailable."""
    try:
        with TRACEABILITY_PATH.open("r", encoding="utf-8") as stream:
            payload = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise RuntimeError(
            "DO-178C evidence requires a readable canonical traceability matrix"
        ) from exc
    summary = payload.get("summary")
    rows = payload.get("rows")
    if not isinstance(summary, dict) or not isinstance(rows, list):
        raise RuntimeError("canonical traceability matrix has an invalid schema")
    gaps = [
        row.get("id")
        for row in rows
        if isinstance(row, dict) and row.get("status") != "traced"
    ]
    mandatory_gaps = [
        row.get("id")
        for row in rows
        if isinstance(row, dict)
        and row.get("dal") in {"A", "B", "C"}
        and row.get("status") != "traced"
    ]
    return {
        "source_schema": payload.get("schema_version"),
        "total_srs": summary.get("total_srs", len(rows)),
        "by_status": summary.get("by_status", {}),
        "gap_count": len(gaps),
        "mandatory_gap_count": len(mandatory_gaps),
        "mandatory_gap_ids": sorted(sr_id for sr_id in mandatory_gaps if sr_id),
        "complete": not gaps,
    }


# ---------------------------------------------------------------------------
# Per-DAL bucket aggregation
# ---------------------------------------------------------------------------


def _bucket_srs_by_dal(srs: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Group SRs by their assigned DAL. SRs with no `dal:` field land
    in the ``unassigned`` bucket so the gap is visible to a reviewer.
    """
    out: Dict[str, List[Dict[str, Any]]] = {d: [] for d in DAL_ORDER}
    out["unassigned"] = []
    for sr in srs:
        dal = sr.get("dal")
        if isinstance(dal, str) and dal.upper() in out:
            out[dal.upper()].append(sr)
        else:
            out["unassigned"].append(sr)
    return out


def _classify_sr_bucket(dal: str, bucket: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One-row classification: counts the bucket and surfaces drift
    indicators (SRs missing a `component:` or `test_file:`).
    """
    n_total = len(bucket)
    verif_counts = {lvl: 0 for lvl in VERIFICATION_LEVELS}
    verif_counts["other_or_missing"] = 0
    n_with_component = 0
    n_with_test_file = 0
    categories: Dict[str, int] = {}

    for sr in bucket:
        v = sr.get("verification")
        if v in verif_counts:
            verif_counts[v] += 1
        else:
            verif_counts["other_or_missing"] += 1
        if isinstance(sr.get("component"), str) and sr["component"]:
            n_with_component += 1
        if isinstance(sr.get("test_file"), str) and sr["test_file"]:
            n_with_test_file += 1
        cat = sr.get("category", "uncategorized")
        if isinstance(cat, str):
            categories[cat] = categories.get(cat, 0) + 1

    coverage_pct = (
        round((n_with_component / n_total) * 100.0, 1) if n_total else 0.0
    )
    test_link_pct = (
        round((n_with_test_file / n_total) * 100.0, 1) if n_total else 0.0
    )

    return {
        "dal": dal,
        "sr_count": n_total,
        "verification_breakdown": verif_counts,
        "sr_with_component": n_with_component,
        "sr_with_test_file": n_with_test_file,
        "component_coverage_pct": coverage_pct,
        "test_file_link_pct": test_link_pct,
        "categories": dict(sorted(categories.items(), key=lambda kv: -kv[1])),
    }


def _per_sr_record(sr: Dict[str, Any]) -> Dict[str, Any]:
    """Slim per-SR record for the verbose endpoint. We do not embed
    the full SR text (too big for a JSON heatmap response); the UI
    can fetch the full SR detail from SRS.yaml directly if needed.
    """
    return {
        "id": sr.get("id", ""),
        "dal": sr.get("dal", ""),
        "category": sr.get("category", ""),
        "phase": sr.get("phase", ""),
        "verification": sr.get("verification", ""),
        "component": sr.get("component", ""),
        "test_file": sr.get("test_file", ""),
        "has_component": bool(sr.get("component")),
        "has_test_file": bool(sr.get("test_file")),
    }


# ---------------------------------------------------------------------------
# Objective coverage harvesters
# ---------------------------------------------------------------------------


def _objective_evidence_eval(
    obj: Dict[str, Any], traceability: Dict[str, Any]
) -> Dict[str, Any]:
    """Evaluate one DO-178C objective. The ``status`` baked into the
    objective table is the today-truth; this function snapshots it
    plus the runtime evidence count where applicable (e.g. the
    test-suite-count objective records the current number).
    """
    out = dict(obj)
    # Wrap mandatory_dals into a list for YAML hygiene.
    out["mandatory_dals"] = list(obj["mandatory_dals"])
    if obj["objective_id"] in {"A-3.7", "A-5.1", "A-6.1", "A-6.5"}:
        out["traceability_evidence"] = {
            "complete": traceability["complete"],
            "gap_count": traceability["gap_count"],
            "mandatory_gap_count": traceability["mandatory_gap_count"],
        }
        # Annotation closure is necessary evidence, not by itself proof of a
        # DO-178C objective. Existing gaps therefore can only preserve or
        # downgrade the authored status; they can never promote it to closed.
        if traceability["gap_count"]:
            out["status"] = "partial"
    return out


# ---------------------------------------------------------------------------
# Top-level builder
# ---------------------------------------------------------------------------


def build_do178c_yaml() -> Dict[str, Any]:
    srs = _load_srs()
    traceability = _traceability_summary()
    if traceability["total_srs"] != len(srs):
        raise RuntimeError(
            "traceability/SRS count mismatch: regenerate the canonical matrix first"
        )
    by_dal = _bucket_srs_by_dal(srs)

    dal_rows = [_classify_sr_bucket(dal, by_dal[dal]) for dal in DAL_ORDER]
    unassigned_row = _classify_sr_bucket("unassigned", by_dal["unassigned"])

    # Per-objective rows. Each row carries the static "is this
    # objective satisfied today?" classification plus a runtime
    # counter where applicable.
    objectives = [
        _objective_evidence_eval(o, traceability) for o in _DO178C_OBJECTIVES
    ]

    # Roll-up of objective statuses by DAL: how many mandatory
    # objectives at DAL X are ``closed`` vs ``partial`` vs ``deferred``.
    objective_rollup: Dict[str, Dict[str, int]] = {}
    for dal in DAL_ORDER:
        rollup = {"closed": 0, "partial": 0, "deferred_dal_a_reviewer": 0}
        for obj in objectives:
            if dal not in obj["mandatory_dals"]:
                continue
            status = obj["status"]
            rollup[status] = rollup.get(status, 0) + 1
        objective_rollup[dal] = rollup

    aiaa = _aiaa_summary()
    inherited_inventory = aiaa.get("global_inventory", {}) or {}

    git = git_context(ROOT, PROVENANCE_INPUTS)
    return {
        "schema": "jihad.standards.do178c",
        "schema_version": "1.0.0",
        "standard": "RTCA DO-178C / EUROCAE ED-12C",
        "standard_title": (
            "Software Considerations in Airborne Systems and Equipment Certification"
        ),
        "evidence_purpose": (
            "DO-178C Annex A objective + DAL allocation evidence for the "
            "JIHAD GNC software. Harvested from SRS.yaml + manifest "
            "PROVENANCE + AIAA G-077 V&V catalog. Independent review by a "
            "DAL-A reviewer (DER or equivalent) is required for the "
            "deferred_dal_a_reviewer rows before flight-cert sign-off."
        ),
        "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "git_sha": git["git_sha"],
        "dirty_inputs": git["dirty_inputs"],
        "provenance": {"inputs": build_input_manifest(ROOT, PROVENANCE_INPUTS)},
        "sr_count_total": len(srs),
        "traceability_evidence": traceability,
        "dal_rows": dal_rows,
        "unassigned_row": unassigned_row,
        "objectives": objectives,
        "objective_rollup_by_dal": objective_rollup,
        "inherited_test_inventory": inherited_inventory,
        "rule_1_audit_status": aiaa.get("rule_1_audit_status", ""),
        "dependencies": {
            "aiaa_g077_vv_evidence": "docs/system/standards/aiaa_g077_vv_evidence.yaml",
            "srs_yaml": "docs/system/SRS.yaml",
            "traceability_matrix": "docs/system/traceability_matrix.yaml",
            "fleet_manifest": "data/golden/fleet_v2/manifest.json",
        },
        # Per-SR table — slim records, suitable for a JSON response of
        # ~30 KB. The UI uses this for the per-DAL drill-down.
        "sr_records": [_per_sr_record(sr) for sr in srs],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out",
        type=Path,
        default=EVIDENCE_OUT,
        help="Output YAML path (default: %(default)s)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Compare against the on-disk YAML and exit non-zero if the "
            "harvested mapping drifts; do not write."
        ),
    )
    args = parser.parse_args()

    payload = build_do178c_yaml()
    serialized = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)

    if args.check:
        if not args.out.exists():
            print(f"[DO-178C] missing {args.out}", file=sys.stderr)
            return 1
        existing = args.out.read_text(encoding="utf-8")
        if strip_volatile_metadata(serialized) != strip_volatile_metadata(existing):
            print(
                "[DO-178C] mapping drift detected — re-run build_do178c_mapping.py",
                file=sys.stderr,
            )
            return 1
        print("[DO-178C] mapping is fresh against source-of-truth files")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(serialized, encoding="utf-8")
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]
    print(
        f"[DO-178C] wrote {args.out.relative_to(ROOT)}  sha256={digest}  "
        f"sr_count={payload['sr_count_total']}  objectives={len(payload['objectives'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
