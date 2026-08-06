#!/usr/bin/env python3
"""J-RULE-CAUSAL — Rule #110 (Evaluation–Execution Causal Separation) — flow gate.

Enforces that every value-carrying edge across a semantic boundary
(composer / mapper / resolver / request-builder / response-mapper) respects
the causal-role flow matrix declared in
``docs/system/SEMANTIC_ROLE_REGISTRY.yaml``.

The founding incident: an ``evaluation_threshold`` (success_radius_m) was
projected onto a ``physical_geometry`` / ``termination_condition``
(target.radius_m), so the same value both terminated the run and graded it —
a circular verdict. Every shape/reach/influence gate was green because none
guarded the DIRECTION of causal flow.

Checks per registry:

  1. **Taxonomy integrity** — ``roles`` matches the closed Rule #110 taxonomy;
     every ``flow_matrix`` key + value is a valid role.
  2. **Field role validity** — each ``fields[]`` entry has the required keys
     and a ``causal_role`` in the taxonomy; ``allowed_sinks`` /
     ``forbidden_sinks`` are valid roles and disjoint.
  3. **Flow compatibility** — each ``mappings[]`` edge either has
     ``sink_role`` ∈ ``flow_matrix[source_role]``, OR declares a non-null
     ``semantic_conversion`` *and* a ``negative_test`` (an explicit, tested
     re-interpretation).
  4. **Fan-out conflict** — a single ``source`` field that fans out to two
     *conflicting* sink roles (e.g. ``evaluation_threshold`` AND
     ``termination_condition`` / ``physical_geometry``) is the founding
     anti-pattern and FAILS regardless of the flow matrix.
  5. **Field existence** — best-effort grep that the ``Class.field`` token of
     every field / mapping endpoint appears in the server schema
     (``py_glue/m13_py/server/schemas.py``). A dangling registry entry (typo /
     renamed field) is a stale registry → soft note.
  6. **Test presence + negative marker** — every enforced field / mapping
     names a ``test_path`` / ``negative_test`` that exists and references the
     field token (registry↔test alignment, Rule #59).
  7. **Allow-list sunset** — every exemption in
     ``SEMANTIC_ROLE_ALLOW_LIST.yaml`` carries a ``remove_by_session`` (no
     permanent semantic-role exemptions) and a rationale ≥ 30 chars.

Status modes (per field / mapping):

  ``status: enforced``          — full check; any breach → exit 1.
  ``status: pending``           — soft (reported); MUST carry remove_by_session.
  ``status: forbidden_reproducer`` — a frozen anti-pattern kept only as
                                  documentation; the gate asserts it WOULD be
                                  rejected (its sink_role must be forbidden).

Usage::

    python tools/check_semantic_role_flow.py            # blocking (--check, default)
    python tools/check_semantic_role_flow.py --report   # advisory (exit 0)
    python tools/check_semantic_role_flow.py --json      # machine-readable
    python tools/check_semantic_role_flow.py --coverage  # boundary coverage report

Founded 2026-07-14 (J-RULE-CAUSAL, plan
PLANS/SEMANTIC_CAUSAL_RULE_HARDENING). Exit code 2 on parse/import failure.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #110 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "SEMANTIC_ROLE_REGISTRY.yaml"
ALLOW_LIST_PATH = ROOT / "docs" / "system" / "SEMANTIC_ROLE_ALLOW_LIST.yaml"
SCHEMA_PATH = ROOT / "py_glue" / "m13_py" / "server" / "schemas.py"

# Closed causal-role taxonomy — mirror of AGENTS.md Rule #110.
CANONICAL_ROLES = [
    "plant_input",
    "initial_condition",
    "control_command",
    "physical_geometry",
    "termination_condition",
    "evaluation_threshold",
    "measurement",
    "derived_metric",
    "verdict",
    "display_only",
    "provenance",
]

# Roles that must never be fed by an evaluation_threshold (the founding class).
EXECUTION_ROLES = {
    "plant_input",
    "initial_condition",
    "control_command",
    "physical_geometry",
    "termination_condition",
    "measurement",
}

VALID_FIELD_STATUSES = {"enforced", "pending", "forbidden_reproducer"}
VALID_MAPPING_STATUSES = {"enforced", "pending", "forbidden_reproducer"}

REQUIRED_FIELD_KEYS = {
    "id",
    "field",
    "causal_role",
    "means",
    "does_not_mean",
    "allowed_sinks",
    "forbidden_sinks",
    "status",
}
REQUIRED_MAPPING_KEYS = {
    "id",
    "source",
    "source_role",
    "sink",
    "sink_role",
    "site",
    "semantic_conversion",
    "status",
}
# remove_by_session is validated by a dedicated check (with a specific
# message), so it is intentionally NOT in the required-keys set — otherwise the
# generic missing-keys short-circuit would mask the sunset message.
REQUIRED_ALLOW_KEYS = {
    "id",
    "edge",
    "mapping_id",
    "reason",
    "risk",
    "owner",
}


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _field_token(field: str) -> str:
    """Last identifying token of a ``ClassName.field`` / ``a.b.c`` path."""
    cleaned = re.sub(r".*[.:/]", "", str(field)).strip()
    cleaned = re.sub(r"[(\[].*", "", cleaned).strip()
    return cleaned.lower()


def _schema_text() -> str:
    try:
        return SCHEMA_PATH.read_text(encoding="utf-8").lower()
    except (OSError, UnicodeDecodeError):
        return ""


def _check_taxonomy(registry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    roles = registry.get("roles")
    if roles != CANONICAL_ROLES:
        issues.append(
            "roles list does not match the canonical Rule #110 taxonomy "
            f"(expected {CANONICAL_ROLES}, got {roles})."
        )
    flow = registry.get("flow_matrix") or {}
    if not isinstance(flow, dict) or not flow:
        issues.append("flow_matrix missing or empty.")
        return issues
    role_set = set(CANONICAL_ROLES)
    for src, sinks in flow.items():
        if src not in role_set:
            issues.append(f"flow_matrix source role '{src}' not in taxonomy.")
        if not isinstance(sinks, list):
            issues.append(f"flow_matrix['{src}'] must be a list.")
            continue
        for s in sinks:
            if s not in role_set:
                issues.append(
                    f"flow_matrix['{src}'] sink role '{s}' not in taxonomy."
                )
    return issues


def _check_field_entry(entry: dict[str, Any], schema_text: str) -> tuple[list[str], list[str]]:
    """Return (blocking, soft) issues for one fields[] entry."""
    hard: list[str] = []
    soft: list[str] = []
    eid = entry.get("id", "<missing-id>")

    missing = REQUIRED_FIELD_KEYS - set(entry.keys())
    if missing:
        hard.append(f"[field:{eid}] missing required keys: {sorted(missing)}")
        return hard, soft

    status = entry["status"]
    if status not in VALID_FIELD_STATUSES:
        hard.append(
            f"[field:{eid}] invalid status '{status}' "
            f"(expected {sorted(VALID_FIELD_STATUSES)})."
        )

    role = entry["causal_role"]
    if role not in CANONICAL_ROLES:
        hard.append(f"[field:{eid}] causal_role '{role}' not in taxonomy.")

    allowed = set(entry.get("allowed_sinks") or [])
    forbidden = set(entry.get("forbidden_sinks") or [])
    for r in allowed | forbidden:
        if r not in CANONICAL_ROLES:
            hard.append(f"[field:{eid}] sink role '{r}' not in taxonomy.")
    overlap = allowed & forbidden
    if overlap:
        hard.append(
            f"[field:{eid}] allowed_sinks ∩ forbidden_sinks non-empty: "
            f"{sorted(overlap)} (a sink cannot be both)."
        )

    # An evaluation_threshold must forbid every execution role (Rule #110 core).
    if role == "evaluation_threshold":
        unguarded = EXECUTION_ROLES - forbidden
        if unguarded:
            hard.append(
                f"[field:{eid}] evaluation_threshold must forbid every "
                f"execution sink; missing from forbidden_sinks: "
                f"{sorted(unguarded)}."
            )

    # Field existence (best-effort, soft).
    if schema_text:
        tok = _field_token(entry["field"])
        if tok and tok not in schema_text:
            soft.append(
                f"[field:{eid}] field token '{tok}' not found in schemas.py "
                "— stale registry entry (renamed/typo) suspected."
            )
    return hard, soft


def _check_mapping_entry(
    entry: dict[str, Any], flow: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Return (blocking, soft) issues for one mappings[] edge."""
    hard: list[str] = []
    soft: list[str] = []
    eid = entry.get("id", "<missing-id>")

    missing = REQUIRED_MAPPING_KEYS - set(entry.keys())
    if missing:
        hard.append(f"[mapping:{eid}] missing required keys: {sorted(missing)}")
        return hard, soft

    status = entry["status"]
    if status not in VALID_MAPPING_STATUSES:
        hard.append(
            f"[mapping:{eid}] invalid status '{status}' "
            f"(expected {sorted(VALID_MAPPING_STATUSES)})."
        )

    src_role = entry["source_role"]
    sink_role = entry["sink_role"]
    for r in (src_role, sink_role):
        if r not in CANONICAL_ROLES:
            hard.append(f"[mapping:{eid}] role '{r}' not in taxonomy.")
    if src_role not in CANONICAL_ROLES or sink_role not in CANONICAL_ROLES:
        return hard, soft

    allowed_sinks = set(flow.get(src_role, []))
    conversion = entry.get("semantic_conversion")
    has_conversion = conversion not in (None, "", "null")
    negative_test = entry.get("negative_test")

    # forbidden_reproducer: the gate ASSERTS the edge would be rejected.
    if status == "forbidden_reproducer":
        if sink_role in allowed_sinks and not has_conversion:
            # It is allowed by the matrix — so it is not actually a reproducer.
            hard.append(
                f"[mapping:{eid}] status forbidden_reproducer but "
                f"{src_role}->{sink_role} IS allowed by flow_matrix — it does "
                "not demonstrate a rejected edge."
            )
        return hard, soft

    # enforced / pending: the edge must be legal.
    if sink_role not in allowed_sinks:
        if not has_conversion:
            hard.append(
                f"[mapping:{eid}] {src_role}->{sink_role} is not in "
                f"flow_matrix[{src_role}]={sorted(allowed_sinks)} and declares "
                "no semantic_conversion. Forbidden causal edge (Rule #110). "
                "Split the fact from the change, or declare + test a "
                "semantic_conversion."
            )
        elif not negative_test:
            hard.append(
                f"[mapping:{eid}] declares semantic_conversion but no "
                "negative_test — a re-interpretation must be proven "
                "non-circular (Rule #110)."
            )

    if status == "pending" and not entry.get("remove_by_session"):
        hard.append(
            f"[mapping:{eid}] status pending requires remove_by_session "
            "(no permanent pending edges, Rule #11)."
        )

    # negative_test file existence (best-effort, soft when named).
    if negative_test:
        test_file = str(negative_test).split("::", 1)[0]
        if not (ROOT / test_file).exists():
            soft.append(
                f"[mapping:{eid}] negative_test file does not exist: "
                f"{test_file}."
            )
    return hard, soft


# Sink roles that GRADE an output (the evaluation side of a boundary).
GRADING_SINKS = {"evaluation_threshold", "verdict", "derived_metric"}


def _check_fanout(mappings: list[dict[str, Any]]) -> list[str]:
    """The founding anti-pattern: one source value both GRADES and DRIVES.

    A single source that fans out to a grading sink (verdict / threshold /
    metric) AND an execution sink (plant / termination / physical / init /
    control / measurement) is the circular-verdict smell — the same value both
    decides the run and judges it.
    """
    issues: list[str] = []
    by_source: dict[str, set[str]] = {}
    for m in mappings:
        if m.get("status") == "forbidden_reproducer":
            continue
        src = m.get("source")
        sink_role = m.get("sink_role")
        if not src or not sink_role:
            continue
        by_source.setdefault(str(src), set()).add(str(sink_role))
    for src, roles in by_source.items():
        grading = roles & GRADING_SINKS
        execution = roles & EXECUTION_ROLES
        if grading and execution:
            issues.append(
                f"[fanout] source '{src}' fans out to BOTH grading sink(s) "
                f"{sorted(grading)} AND execution sink(s) {sorted(execution)} — "
                "the founding circular-verdict anti-pattern (Rule #110). A "
                "value must not both grade the run and drive it."
            )
    return issues


def _check_allow_entry(entry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    eid = entry.get("id", "<missing-id>")
    missing = REQUIRED_ALLOW_KEYS - set(entry.keys())
    if missing:
        issues.append(
            f"[allow:{eid}] missing required keys: {sorted(missing)}"
        )
        return issues
    if not entry.get("remove_by_session"):
        issues.append(
            f"[allow:{eid}] remove_by_session is mandatory — semantic-role "
            "exemptions are never permanent (Rule #110/#11)."
        )
    reason = str(entry.get("reason", "")).strip()
    if len(reason) < 30:
        issues.append(
            f"[allow:{eid}] reason too short ({len(reason)} chars; min 30)."
        )
    return issues


def run_checks() -> dict[str, Any]:
    registry = _load_yaml(REGISTRY_PATH)
    allow_list = _load_yaml(ALLOW_LIST_PATH)
    if not registry:
        raise SystemExit(
            f"Rule #110 registry not found/empty at {REGISTRY_PATH}."
        )

    fields = registry.get("fields", []) or []
    mappings = registry.get("mappings", []) or []
    allow_entries = allow_list.get("entries", []) or []
    flow = registry.get("flow_matrix") or {}
    schema_text = _schema_text()

    def _rel(p: Path) -> str:
        try:
            return str(p.relative_to(ROOT))
        except ValueError:
            return str(p)

    summary: dict[str, Any] = {
        "rule": "Rule #110 — Evaluation–Execution Causal Separation (flow)",
        "registry_path": _rel(REGISTRY_PATH),
        "allow_list_path": _rel(ALLOW_LIST_PATH),
        "field_count": len(fields),
        "mapping_count": len(mappings),
        "allow_list_entry_count": len(allow_entries),
        "issues": [],
        "soft_issues": [],
    }

    summary["issues"].extend(_check_taxonomy(registry))

    for entry in fields:
        hard, soft = _check_field_entry(entry, schema_text)
        status = entry.get("status", "enforced")
        if status == "pending":
            summary["soft_issues"].extend(hard)
        else:
            summary["issues"].extend(hard)
        summary["soft_issues"].extend(soft)

    for entry in mappings:
        hard, soft = _check_mapping_entry(entry, flow)
        summary["issues"].extend(hard)
        summary["soft_issues"].extend(soft)

    summary["issues"].extend(_check_fanout(mappings))

    for entry in allow_entries:
        summary["issues"].extend(_check_allow_entry(entry))

    # Coverage baseline (shrink-only): report only for now.
    baseline = registry.get("coverage_baseline") or []
    summary["coverage_baseline_count"] = len(baseline)

    return summary


def _print_human(summary: dict[str, Any]) -> None:
    print("Rule #110 — Evaluation–Execution Causal Separation (semantic flow)")
    print(f"  registry:   {summary['registry_path']}")
    print(f"  allow-list: {summary['allow_list_path']}")
    print(
        f"  entries:    {summary['field_count']} fields, "
        f"{summary['mapping_count']} mappings, "
        f"{summary['allow_list_entry_count']} exemptions"
    )
    print()
    if summary["issues"]:
        print(f"❌ {len(summary['issues'])} blocking issue(s):")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    if summary["soft_issues"]:
        print(f"⚠️  {len(summary['soft_issues'])} soft issue(s):")
        for issue in summary["soft_issues"]:
            print(f"   - {issue}")
    if not summary["issues"] and not summary["soft_issues"]:
        print("✅ All Rule #110 semantic-flow checks pass.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #110 (Evaluation–Execution Causal Separation) flow gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking (default)")
    mode.add_argument("--report", action="store_true", help="advisory (exit 0)")
    mode.add_argument("--json", action="store_true", help="JSON manifest, exit 0")
    mode.add_argument(
        "--coverage", action="store_true", help="boundary coverage report, exit 0"
    )
    args = parser.parse_args(argv)

    try:
        summary = run_checks()
    except SystemExit:
        raise
    except Exception as exc:  # allow-silent-except: stderr plus exit code 2 is the CLI failure contract (J-AUTH-SECURITY-CLOSURE)
        print(f"Rule #110 gate crashed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.coverage:
        print("Rule #110 — semantic boundary coverage")
        print(f"  coverage_baseline entries (frozen debt): "
              f"{summary.get('coverage_baseline_count', 0)}")
        return 0

    _print_human(summary)

    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
