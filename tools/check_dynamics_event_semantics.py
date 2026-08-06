#!/usr/bin/env python3
"""Rule #116 gate: preserve event-boundary semantics inside integration steps.

The gate is intentionally strict from founding.  A discontinuous dynamics
event is not fully specified by its threshold alone: evaluation phase,
crossing/equality policy, pre/post ownership, visibility, boundary triplet, and
a dense trace window are all required.  Path:fragment references bind the
contract to real implementation and test evidence, so deleting or changing the
named event surface fails CI instead of silently moving the event by one tick.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

import yaml


ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "DYNAMICS_EVENT_SEMANTICS.yaml"

TAXONOMY_FIELDS = {
    "event_kind",
    "status",
    "predicate_operator",
    "evaluation_phase",
    "cadence",
    "crossing_policy",
    "equality_policy",
    "visibility_phase",
}
REQUIRED_KINDS = {
    "launcher_transition",
    "ignition",
    "burnout",
    "separation",
    "guidance_mode_switch",
}
REQUIRED_ENTRY_FIELDS = {
    "id",
    "event_kind",
    "status",
    "owner",
    "predicate",
    "evaluation",
    "ownership",
    "boundary_cases",
    "dense_trace",
    "legacy_parity",
}
REQUIRED_TRACE_FIELDS = {"time_s", "event_value", "owner", "visible_state"}
SESSION_RE = re.compile(r"^J-[A-Z0-9][A-Z0-9._-]*$")
ID_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")


def _path_ref_issues(entry_id: str, field: str, value: Any) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        return [f"[{entry_id}] {field} must be a non-empty path:fragment reference"]
    raw_path, separator, fragment = value.partition(":")
    rel = Path(raw_path)
    if rel.is_absolute() or ".." in rel.parts:
        return [f"[{entry_id}] {field} must stay inside the repository"]
    path = ROOT / rel
    if not path.is_file():
        return [f"[{entry_id}] {field} file does not exist: {raw_path!r}"]
    if not separator or not fragment.strip():
        return [f"[{entry_id}] {field} must include a non-empty :fragment"]
    if fragment.strip() not in path.read_text(encoding="utf-8"):
        return [
            f"[{entry_id}] {field} fragment {fragment.strip()!r} "
            f"is absent from {raw_path!r}"
        ]
    return []


def _load_registry(path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    if not path.is_file():
        return None, [f"registry does not exist: {path}"]
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return None, [f"registry YAML is malformed: {type(exc).__name__}: {exc}"]
    if not isinstance(data, dict):
        return None, ["registry root must be a mapping"]
    return data, []


def _taxonomy_issues(data: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if data.get("schema_version") != 1:
        issues.append("schema_version must be 1")
    taxonomy = data.get("taxonomy")
    if not isinstance(taxonomy, dict):
        return issues + ["taxonomy must be a mapping"]
    missing = TAXONOMY_FIELDS - set(taxonomy)
    if missing:
        issues.append(f"taxonomy missing fields: {sorted(missing)}")
    for field in TAXONOMY_FIELDS:
        values = taxonomy.get(field)
        if not isinstance(values, list) or not values:
            issues.append(f"taxonomy.{field} must be a non-empty list")
        elif len(values) != len(set(values)):
            issues.append(f"taxonomy.{field} contains duplicate values")
    kinds = taxonomy.get("event_kind")
    if isinstance(kinds, list) and set(kinds) != REQUIRED_KINDS:
        issues.append(
            "taxonomy.event_kind must equal the closed Rule #116 founding set "
            f"{sorted(REQUIRED_KINDS)}"
        )
    required = data.get("required_event_kinds")
    if not isinstance(required, list) or set(required) != REQUIRED_KINDS:
        issues.append(
            "required_event_kinds must equal the closed Rule #116 founding set "
            f"{sorted(REQUIRED_KINDS)}"
        )
    roots = data.get("scope_roots")
    if not isinstance(roots, list) or not roots:
        issues.append("scope_roots must be a non-empty list")
    else:
        for raw in roots:
            if not isinstance(raw, str) or not (ROOT / raw).is_dir():
                issues.append(f"scope_root does not exist: {raw!r}")
    return issues


def _enum_issue(
    entry_id: str,
    field: str,
    value: Any,
    taxonomy: dict[str, Any],
    taxonomy_field: str,
) -> list[str]:
    allowed = taxonomy.get(taxonomy_field, [])
    if value not in allowed:
        return [
            f"[{entry_id}] invalid {field} {value!r}; expected one of "
            f"{sorted(allowed) if isinstance(allowed, list) else []}"
        ]
    return []


def _boundary_issues(
    entry_id: str,
    boundary_cases: Any,
    equality_policy: Any,
    operator: Any,
) -> list[str]:
    if not isinstance(boundary_cases, dict):
        return [f"[{entry_id}] boundary_cases must be a mapping"]
    expected_names = {"below", "exact", "above"}
    if set(boundary_cases) != expected_names:
        return [
            f"[{entry_id}] boundary_cases must contain exactly "
            "below/exact/above"
        ]
    issues: list[str] = []
    signs = {"below": -1, "exact": 0, "above": 1}
    for name, sign in signs.items():
        case = boundary_cases.get(name)
        if not isinstance(case, dict):
            issues.append(f"[{entry_id}] boundary_cases.{name} must be a mapping")
            continue
        delta = case.get("delta_steps")
        if not isinstance(delta, int) or (
            (sign < 0 and delta >= 0)
            or (sign == 0 and delta != 0)
            or (sign > 0 and delta <= 0)
        ):
            issues.append(
                f"[{entry_id}] boundary_cases.{name}.delta_steps has wrong sign"
            )
        if not isinstance(case.get("expected_fire"), bool):
            issues.append(
                f"[{entry_id}] boundary_cases.{name}.expected_fire must be boolean"
            )
        issues.extend(
            _path_ref_issues(
                entry_id, f"boundary_cases.{name}.test_ref", case.get("test_ref")
            )
        )
    exact_fire = boundary_cases.get("exact", {}).get("expected_fire")
    if equality_policy == "enters_on_exact" and exact_fire is not True:
        issues.append(
            f"[{entry_id}] enters_on_exact requires exact.expected_fire=true"
        )
    if equality_policy == "holds_on_exact" and exact_fire is not False:
        issues.append(
            f"[{entry_id}] holds_on_exact requires exact.expected_fire=false"
        )
    if operator in {"greater_than", "less_than"} and equality_policy == "enters_on_exact":
        issues.append(
            f"[{entry_id}] strict predicate operator conflicts with enters_on_exact"
        )
    return issues


def _validate_entry(
    entry: dict[str, Any], taxonomy: dict[str, Any]
) -> list[str]:
    entry_id = str(entry.get("id", "<unknown-id>"))
    missing = REQUIRED_ENTRY_FIELDS - set(entry)
    if missing:
        return [f"[{entry_id}] missing required fields: {sorted(missing)}"]
    issues: list[str] = []
    if not ID_RE.match(entry_id):
        issues.append(f"[{entry_id}] id must match {ID_RE.pattern}")
    issues.extend(
        _enum_issue(entry_id, "event_kind", entry.get("event_kind"), taxonomy, "event_kind")
    )
    status = entry.get("status")
    issues.extend(_enum_issue(entry_id, "status", status, taxonomy, "status"))
    owner = entry.get("owner")
    if not isinstance(owner, str) or not owner.strip():
        issues.append(f"[{entry_id}] owner must be a non-empty string")

    predicate = entry.get("predicate")
    if not isinstance(predicate, dict):
        issues.append(f"[{entry_id}] predicate must be a mapping")
        predicate = {}
    if not isinstance(predicate.get("expression"), str) or not predicate.get(
        "expression", ""
    ).strip():
        issues.append(f"[{entry_id}] predicate.expression must be non-empty")
    operator = predicate.get("operator")
    issues.extend(
        _enum_issue(
            entry_id, "predicate.operator", operator, taxonomy, "predicate_operator"
        )
    )
    issues.extend(
        _path_ref_issues(
            entry_id, "predicate.source_ref", predicate.get("source_ref")
        )
    )

    evaluation = entry.get("evaluation")
    if not isinstance(evaluation, dict):
        issues.append(f"[{entry_id}] evaluation must be a mapping")
        evaluation = {}
    for field, taxonomy_field in (
        ("phase", "evaluation_phase"),
        ("cadence", "cadence"),
        ("crossing_policy", "crossing_policy"),
        ("equality_policy", "equality_policy"),
        ("visibility_phase", "visibility_phase"),
    ):
        issues.extend(
            _enum_issue(
                entry_id,
                f"evaluation.{field}",
                evaluation.get(field),
                taxonomy,
                taxonomy_field,
            )
        )

    ownership = entry.get("ownership")
    if not isinstance(ownership, dict):
        issues.append(f"[{entry_id}] ownership must be a mapping")
    else:
        if set(ownership) != {"before", "during", "after"}:
            issues.append(
                f"[{entry_id}] ownership must contain exactly before/during/after"
            )
        for field in ("before", "during", "after"):
            value = ownership.get(field)
            if not isinstance(value, str) or not value.strip():
                issues.append(f"[{entry_id}] ownership.{field} must be non-empty")
        if ownership.get("before") == ownership.get("after"):
            issues.append(f"[{entry_id}] ownership.before and after must differ")

    issues.extend(
        _boundary_issues(
            entry_id,
            entry.get("boundary_cases"),
            evaluation.get("equality_policy"),
            operator,
        )
    )

    trace = entry.get("dense_trace")
    if not isinstance(trace, dict):
        issues.append(f"[{entry_id}] dense_trace must be a mapping")
    else:
        for field in ("samples_before", "samples_after"):
            value = trace.get(field)
            if not isinstance(value, int) or value < 2:
                issues.append(f"[{entry_id}] dense_trace.{field} must be an int >= 2")
        fields = trace.get("required_fields")
        if not isinstance(fields, list) or not REQUIRED_TRACE_FIELDS.issubset(fields):
            issues.append(
                f"[{entry_id}] dense_trace.required_fields must include "
                f"{sorted(REQUIRED_TRACE_FIELDS)}"
            )
        issues.extend(
            _path_ref_issues(
                entry_id, "dense_trace.dt_source_ref", trace.get("dt_source_ref")
            )
        )
        issues.extend(
            _path_ref_issues(
                entry_id, "dense_trace.proof_ref", trace.get("proof_ref")
            )
        )

    legacy = entry.get("legacy_parity")
    if not isinstance(legacy, dict) or not isinstance(legacy.get("required"), bool):
        issues.append(
            f"[{entry_id}] legacy_parity.required must be explicitly true or false"
        )
    elif legacy.get("required"):
        issues.extend(
            _path_ref_issues(
                entry_id,
                "legacy_parity.provenance_ref",
                legacy.get("provenance_ref"),
            )
        )
        issues.extend(
            _path_ref_issues(
                entry_id,
                "legacy_parity.comparison_ref",
                legacy.get("comparison_ref"),
            )
        )

    if status == "temporary_debt":
        tracker = entry.get("tracker")
        remove_by = entry.get("remove_by_session")
        rationale = entry.get("rationale")
        if not isinstance(tracker, str) or not tracker.strip():
            issues.append(f"[{entry_id}] temporary_debt requires tracker")
        if not isinstance(remove_by, str) or not SESSION_RE.match(remove_by):
            issues.append(
                f"[{entry_id}] temporary_debt requires remove_by_session matching ^J-..."
            )
        if not isinstance(rationale, str) or len(rationale.strip()) < 40:
            issues.append(
                f"[{entry_id}] temporary_debt requires rationale of at least 40 characters"
            )
    return issues


def run_audit(registry_path: Path | None = None) -> dict[str, Any]:
    data, issues = _load_registry(registry_path or REGISTRY_PATH)
    if data is None:
        return {
            "summary": {"entries": 0, "enforced": 0, "debt": 0, "issues": len(issues)},
            "issues": issues,
        }
    issues.extend(_taxonomy_issues(data))
    taxonomy = data.get("taxonomy")
    entries = data.get("entries")
    if not isinstance(entries, list) or not entries:
        issues.append("entries must be a non-empty list")
        entries = []
    seen_ids: set[str] = set()
    covered_kinds: set[str] = set()
    for raw in entries:
        if not isinstance(raw, dict):
            issues.append("[<unknown-id>] registry entry must be a mapping")
            continue
        entry_id = raw.get("id")
        if isinstance(entry_id, str):
            if entry_id in seen_ids:
                issues.append(f"[{entry_id}] duplicate registry id")
            seen_ids.add(entry_id)
        kind = raw.get("event_kind")
        if raw.get("status") == "enforced" and isinstance(kind, str):
            covered_kinds.add(kind)
        if isinstance(taxonomy, dict):
            issues.extend(_validate_entry(raw, taxonomy))
    missing_kinds = REQUIRED_KINDS - covered_kinds
    if missing_kinds:
        issues.append(
            "required event kinds lack an enforced contract: "
            f"{sorted(missing_kinds)}"
        )
    return {
        "summary": {
            "entries": len(entries),
            "enforced": sum(
                1 for e in entries if isinstance(e, dict) and e.get("status") == "enforced"
            ),
            "debt": sum(
                1
                for e in entries
                if isinstance(e, dict) and e.get("status") == "temporary_debt"
            ),
            "issues": len(issues),
        },
        "issues": issues,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail when issues exist")
    mode.add_argument("--report", action="store_true", help="report without failing")
    mode.add_argument("--json", action="store_true", help="print JSON report")
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    args = parser.parse_args(argv)

    result = run_audit(args.registry)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for issue in result["issues"]:
            print(f"F116: {issue}")
        summary = result["summary"]
        print(
            "Rule #116 dynamics-event semantics: "
            f"{summary['entries']} entries "
            f"({summary['enforced']} enforced, {summary['debt']} debt), "
            f"{summary['issues']} issue(s)"
        )
    if args.report or args.json:
        return 0
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
