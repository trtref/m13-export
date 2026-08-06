#!/usr/bin/env python3
"""Rule #101 active-package execution-equivalence CI gate.

The August 2026 authority separation retired ``RunRequest`` as a flight
payload, and Phase 0B contained ``FlightExecutionPackage v2``.  Until its
replacement board-event contract exists, the only active qualified package
in this gate is ``FlightGncPackage``.  A wired entry needs differential
package-replay/host-replay evidence; design scenarios, the contained v2
record, and operational mission instances are deliberately outside this
active scope.

The gate reads ``docs/system/PIPELINE_EQUIVALENCE_REGISTRY.yaml`` and the
companion ``PIPELINE_EQUIVALENCE_ALLOW_LIST.yaml`` and performs these
checks per entry whose ``status == 'wired'``:

  1. **Schema completeness** — required fields present
     (id, audience_field, perturbation{baseline,perturbed}, observable,
     expected_delta_threshold > 0, tolerance_pct in (0,100], test_path,
     status).
  2. **baseline != perturbed** — the test must vary the input.
  3. **expected_delta_threshold > 0** — a zero threshold is a backdoor.
  4. **tolerance_pct in (0, 100]** — a missing/zero/huge tolerance would
     let an arbitrarily-divergent flight path pass.
  5. **Test path exists** — the equivalence test file must exist.
  6. **Test references the field** — grep the test for the field token.

For ``status in {pending, partial}`` the gate reports the missing
equivalence test but exits 0 (registered stub awaiting closure). For
``status == deprecated`` no check runs.

Status modes:

  ``status: wired``      — full check; any missing piece -> exit 1.
  ``status: partial``    — soft check; report only.
  ``status: pending``    — soft check; report only.
  ``status: deprecated`` — no check.

Usage::

    python tools/check_pipeline_equivalence.py            # blocking (--check, default)
    python tools/check_pipeline_equivalence.py --report   # advisory (exit 0 always)
    python tools/check_pipeline_equivalence.py --json      # machine-readable manifest

Founded 2026-06-09 (J-PIPELINE.E2E.7.1). Wired into CI in advisory mode
by the Phase 7 closure session. It remains advisory until Phase 11's
wider sweep reaches the declared Rule #101 coverage threshold and flips
the workflow step to blocking ``--check`` mode.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #101 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "PIPELINE_EQUIVALENCE_REGISTRY.yaml"
ALLOW_LIST_PATH = ROOT / "docs" / "system" / "PIPELINE_EQUIVALENCE_ALLOW_LIST.yaml"
FLIGHT_PACKAGE_MODEL_PATH = ROOT / "py_glue" / "m13_py" / "server" / "flight_packages.py"
COVERAGE_MINIMUM_PCT = 100.0
COVERAGE_SCOPE_OVERRIDE: Sequence[str] | None = None

VALID_STATUSES = {"wired", "partial", "pending", "deprecated"}
VALID_FAILURE_MODES = {
    "silent_backdoor",
    "algorithm_divergence",
    "sim_only",
    "cosmetic",
}
VALID_ALLOW_AUDIENCES = {
    "display_only",
    "expert_only",
    "sim_only",
    "design_time",
    "deprecated",
}

REQUIRED_REGISTRY_FIELDS = {
    "id",
    "audience_field",
    "failure_mode",
    "baseline_scenario",
    "perturbation",
    "observable",
    "expected_delta_threshold",
    "tolerance_pct",
    "test_path",
    "status",
}

REQUIRED_ALLOW_LIST_FIELDS = {"id", "audience_field", "audience", "rationale"}


def _discover_active_qualified_package_fields() -> list[str]:
    """Return recursive fields from flight packages that are active now."""
    if COVERAGE_SCOPE_OVERRIDE is not None:
        return sorted(set(str(f) for f in COVERAGE_SCOPE_OVERRIDE))

    try:
        source = FLIGHT_PACKAGE_MODEL_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(FLIGHT_PACKAGE_MODEL_PATH))
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        raise RuntimeError(
            "Cannot inspect active flight-package models for Rule #101 scope: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    models = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
    }
    if "FlightGncPackage" not in models:
        raise RuntimeError("FlightGncPackage model is missing from flight_packages.py")

    fields: set[str] = set()

    def _walk(model_name: str, prefix: str, ancestors: frozenset[str]) -> None:
        if model_name in ancestors:
            return
        model = models.get(model_name)
        if model is None:
            return
        next_ancestors = ancestors | {model_name}
        for statement in model.body:
            if not isinstance(statement, ast.AnnAssign) or not isinstance(
                statement.target, ast.Name
            ):
                continue
            field_name = statement.target.id
            if field_name.startswith("_"):
                continue
            path = f"{prefix}.{field_name}" if prefix else field_name
            fields.add(path)
            nested_models = {
                node.id
                for node in ast.walk(statement.annotation)
                if isinstance(node, ast.Name) and node.id in models
            }
            for nested in sorted(nested_models):
                _walk(nested, path, next_ancestors)

    _walk("FlightGncPackage", "flight_gnc", frozenset())
    return sorted(fields)


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _load_registries() -> tuple[dict[str, Any], dict[str, Any]]:
    if not REGISTRY_PATH.exists():
        raise SystemExit(
            f"Rule #101 registry not found at {REGISTRY_PATH} — "
            "founding session J-PIPELINE.E2E.7.1 must ship the registry."
        )
    registry = _load_yaml(REGISTRY_PATH)
    allow_list = _load_yaml(ALLOW_LIST_PATH)
    return registry, allow_list


def _normalise_field_name(field: str) -> str:
    """Extract the most identifying token from a field path.

    Examples
    --------
    "guidance.pn_gain"            -> "pn_gain"
    "navigation.ekf_q_diag"       -> "ekf_q_diag"
    "board.imu_protocol"          -> "imu_protocol"
    """
    cleaned = re.sub(r".*[.:/]", "", str(field)).strip()
    cleaned = re.sub(r"[(\[].*", "", cleaned).strip()
    return cleaned.lower()


def _entry_coverage_rules(entry: dict[str, Any]) -> tuple[set[str], list[str]]:
    """Return exact fields and prefixes covered by one registry/allow entry."""
    exact: set[str] = set()
    prefixes: list[str] = []

    def add_rule(raw: Any, *, prefix_hint: bool = False) -> None:
        if not isinstance(raw, str) or not raw.strip():
            return
        value = raw.strip()
        if value.endswith(".*"):
            prefixes.append(value[:-2])
        elif prefix_hint:
            prefixes.append(value)
        else:
            exact.add(value)

    add_rule(entry.get("audience_field"), prefix_hint=bool(entry.get("covers_prefix")))
    for raw in entry.get("covered_fields", []) or []:
        add_rule(raw)
    for raw in entry.get("covered_prefixes", []) or []:
        add_rule(raw, prefix_hint=True)
    return exact, prefixes


def _coverage_summary(
    registry_entries: list[dict[str, Any]],
    allow_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    scope_fields = _discover_active_qualified_package_fields()
    exact: set[str] = set()
    prefixes: list[str] = []
    for entry in registry_entries + allow_entries:
        e, p = _entry_coverage_rules(entry)
        exact.update(e)
        prefixes.extend(p)

    def covered(field: str) -> bool:
        if field in exact:
            return True
        return any(field == prefix or field.startswith(prefix + ".") for prefix in prefixes)

    missing = [field for field in scope_fields if not covered(field)]
    covered_count = len(scope_fields) - len(missing)
    pct = 100.0 if not scope_fields else (covered_count / len(scope_fields)) * 100.0
    return {
        "scope": "active qualified FlightGncPackage fields (Execution v2 contained)",
        "minimum_pct": COVERAGE_MINIMUM_PCT,
        "total": len(scope_fields),
        "covered": covered_count,
        "missing": len(missing),
        "coverage_pct": round(pct, 2),
        "missing_fields_sample": missing[:25],
    }


def _check_registry_entry(entry: dict[str, Any]) -> list[str]:
    """Return a list of human-readable issues for one registry entry."""
    issues: list[str] = []
    eid = entry.get("id", "<missing-id>")

    # Check 1: schema completeness
    missing = REQUIRED_REGISTRY_FIELDS - set(entry.keys())
    if missing:
        issues.append(f"[{eid}] missing required fields: {sorted(missing)}")
        return issues  # early-out: can't validate further without schema

    status = entry["status"]
    if status not in VALID_STATUSES:
        issues.append(
            f"[{eid}] invalid status '{status}' "
            f"(expected one of {sorted(VALID_STATUSES)})"
        )

    failure_mode = entry["failure_mode"]
    if failure_mode not in VALID_FAILURE_MODES:
        issues.append(
            f"[{eid}] invalid failure_mode '{failure_mode}' "
            f"(expected one of {sorted(VALID_FAILURE_MODES)})"
        )

    # Check 2: perturbation has baseline + perturbed, and they differ
    perturbation = entry["perturbation"]
    if not isinstance(perturbation, dict) or (
        "baseline" not in perturbation or "perturbed" not in perturbation
    ):
        issues.append(
            f"[{eid}] perturbation must be a mapping with 'baseline' and "
            "'perturbed' keys."
        )
    else:
        baseline = perturbation["baseline"]
        perturbed = perturbation["perturbed"]
        if baseline == perturbed:
            issues.append(
                f"[{eid}] perturbation.baseline == perturbation.perturbed "
                f"({baseline!r}) — equivalence test would be trivially "
                "false. Vary the input."
            )

    # Check 3: expected_delta_threshold > 0
    threshold = entry["expected_delta_threshold"]
    try:
        threshold_f = float(threshold)
    except (TypeError, ValueError):
        issues.append(
            f"[{eid}] expected_delta_threshold not a number: {threshold!r}"
        )
        threshold_f = -1.0
    if threshold_f <= 0:
        issues.append(
            f"[{eid}] expected_delta_threshold must be > 0 "
            f"(got {threshold}). A zero threshold is a backdoor exemption."
        )

    # Check 4: tolerance_pct in (0, 100]
    tol = entry["tolerance_pct"]
    try:
        tol_f = float(tol)
    except (TypeError, ValueError):
        issues.append(f"[{eid}] tolerance_pct not a number: {tol!r}")
        tol_f = -1.0
    if not (0.0 < tol_f <= 100.0):
        issues.append(
            f"[{eid}] tolerance_pct must be in (0, 100] (got {tol}). A "
            "missing/zero tolerance lets an arbitrarily-divergent flight "
            "path pass; > 100 is meaningless."
        )

    # Checks 5 + 6 only apply to wired entries
    if status != "wired":
        return issues

    # Check 5: test path exists
    test_path = entry["test_path"]
    full_test_path = ROOT / test_path
    if not full_test_path.exists():
        issues.append(
            f"[{eid}] status: wired but test_path does not exist: {test_path}"
        )
        return issues

    # Check 6: test references the field token
    try:
        test_content = full_test_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        issues.append(f"[{eid}] could not read test_path {test_path}: {exc}")
        return issues

    field_token = _normalise_field_name(entry["audience_field"])
    if field_token and field_token not in test_content.lower():
        issues.append(
            f"[{eid}] test_path {test_path} does not reference field token "
            f"'{field_token}' — registry-test misalignment suspected."
        )

    return issues


def _check_allow_list_entry(entry: dict[str, Any]) -> list[str]:
    """Validate one allow-list entry."""
    issues: list[str] = []
    eid = entry.get("id", "<missing-id>")

    missing = REQUIRED_ALLOW_LIST_FIELDS - set(entry.keys())
    if missing:
        issues.append(
            f"[allow-list:{eid}] missing required fields: {sorted(missing)}"
        )
        return issues

    audience = entry["audience"]
    if audience not in VALID_ALLOW_AUDIENCES:
        issues.append(
            f"[allow-list:{eid}] invalid audience '{audience}' "
            f"(expected one of {sorted(VALID_ALLOW_AUDIENCES)})"
        )

    rationale = entry.get("rationale", "").strip()
    if len(rationale) < 30:
        issues.append(
            f"[allow-list:{eid}] rationale too short "
            f"({len(rationale)} chars; minimum 30 — explain why "
            "sim-vs-flight equivalence verification is N/A)."
        )

    if entry.get("permanent") is False and not entry.get("remove_by_session"):
        issues.append(
            f"[allow-list:{eid}] permanent: false requires "
            "remove_by_session (Rule #11 closure discipline)."
        )

    return issues


def run_checks() -> dict[str, Any]:
    """Run all checks and return a summary dict."""
    registry, allow_list = _load_registries()

    registry_entries = registry.get("entries", []) or []
    allow_entries = allow_list.get("entries", []) or []

    def _rel(p: Path) -> str:
        try:
            return str(p.relative_to(ROOT))
        except ValueError:
            return str(p)

    summary: dict[str, Any] = {
        "rule": "Rule #101 — Qualified-Package Execution Equivalence",
        "registry_path": _rel(REGISTRY_PATH),
        "allow_list_path": _rel(ALLOW_LIST_PATH),
        "registry_entry_count": len(registry_entries),
        "allow_list_entry_count": len(allow_entries),
        "wired": 0,
        "partial": 0,
        "pending": 0,
        "deprecated": 0,
        "coverage": {},
        "issues": [],
        "soft_issues": [],
    }

    for entry in registry_entries:
        status = entry.get("status", "pending")
        if status in summary:
            summary[status] += 1

    for entry in registry_entries:
        entry_issues = _check_registry_entry(entry)
        status = entry.get("status", "pending")
        if entry_issues:
            if status == "wired":
                summary["issues"].extend(entry_issues)
            else:
                summary["soft_issues"].extend(entry_issues)

    for entry in allow_entries:
        summary["issues"].extend(_check_allow_list_entry(entry))

    try:
        coverage = _coverage_summary(registry_entries, allow_entries)
        summary["coverage"] = coverage
        if coverage["coverage_pct"] < coverage["minimum_pct"]:
            summary["issues"].append(
                "Rule #101 coverage below threshold: "
                f"{coverage['coverage_pct']}% < {coverage['minimum_pct']}% "
                f"({coverage['covered']}/{coverage['total']} covered; "
                f"missing sample={coverage['missing_fields_sample']})"
            )
    except RuntimeError as exc:
        summary["issues"].append(str(exc))

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #101 (Qualified-Package Execution Equivalence) CI gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="blocking mode: exit 1 on any issue (default)",
    )
    mode.add_argument(
        "--report",
        action="store_true",
        help="advisory mode: report issues but always exit 0",
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="emit machine-readable JSON manifest, exit 0",
    )
    args = parser.parse_args(argv)

    summary = run_checks()

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    print("Rule #101 — Qualified-Package Execution Equivalence")
    print(f"  registry:   {summary['registry_path']}")
    print(f"  allow-list: {summary['allow_list_path']}")
    print(
        f"  entries:    {summary['registry_entry_count']} "
        f"(wired={summary['wired']}, "
        f"partial={summary['partial']}, "
        f"pending={summary['pending']}, "
        f"deprecated={summary['deprecated']})"
    )
    print(f"  allow-list: {summary['allow_list_entry_count']} entries")
    if summary.get("coverage"):
        cov = summary["coverage"]
        print(
            f"  coverage:   {cov['coverage_pct']}% "
            f"({cov['covered']}/{cov['total']} {cov['scope']}; "
            f"minimum={cov['minimum_pct']}%)"
        )
    print()

    if summary["issues"]:
        print(f"❌ {len(summary['issues'])} blocking issue(s):")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    if summary["soft_issues"]:
        print(
            f"⚠️  {len(summary['soft_issues'])} soft issue(s) "
            "(pending/partial entries):"
        )
        for issue in summary["soft_issues"]:
            print(f"   - {issue}")

    if not summary["issues"] and not summary["soft_issues"]:
        print("✅ All Rule #101 checks pass.")

    if args.report:
        return 0

    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
