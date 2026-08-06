#!/usr/bin/env python3
"""J-RULE-FIX-2026-06-08 — Rule #99 (Input Influence Verification) — CI gate.

Enforces that every catalog field / operator-tagged Pydantic field /
runtime parameter declared in DAL >= B with a claim to affect physics
or behavior has a *differential test* proving the claim.

The gate reads ``docs/system/INPUT_INFLUENCE_REGISTRY.yaml`` and the
companion ``INPUT_INFLUENCE_ALLOW_LIST.yaml`` and performs 5 checks
per entry whose ``status in {'wired', 'verified'}``:

  1. **Schema completeness** — required fields present
     (field, baseline_value, perturbed_value, observable_kpi,
     expected_delta_threshold > 0, test_path).
  2. **Baseline != perturbed** — the test must vary the input
     (catches the false-positive where the same value is used twice).
  3. **Threshold > 0** — a zero threshold is a backdoor exemption.
  4. **Test path exists** — the differential test file must exist.
  5. **Test references the field** — grep the test file for the
     field name (snake_case substring) to catch
     registry-test misalignment.

Rule #111 extends the same registry to compound-input partitions (table rows,
grid regions, schedule phases, array channels). A partition entry declares
``granularity: partition`` plus its semantic contract, target query and an
isolation query. The gate then requires explicit assertion tokens proving both
local influence and non-leakage into a disjoint partition.

For ``status == 'verified'`` entries, ``--check`` additionally runs the exact
``test_selector`` through the declared ``pytest`` runner. A selector that is
not executed successfully is not behavioral evidence.

For ``status == 'pending'`` entries the gate reports the missing
differential test but exits 0 (the entry is a registered stub
awaiting closure; the matching wire session will land the test).

For entries in INPUT_INFLUENCE_ALLOW_LIST.yaml the gate honors the
exemption (entry must declare audience + rationale).

Status modes:

  ``status: verified``— structural checks + exact differential test execution.
  ``status: wired``   — legacy structural checks; no behavioral-proof claim.
  ``status: pending`` — soft check; report only.
  ``status: exempt``  — no check (entries listed for completeness).

COVERAGE RATCHET (J-RULE99.GNC-KNOB-COVERAGE, 2026-06-29)
--------------------------------------------------------
The five per-entry checks above only validate fields someone REMEMBERED
to register — they have no *converse* check ("is every GNC input knob
accounted for?"). The Live Lab promise "every GNC edit moves the curve"
had zero differential proof for ~86 of the ~90 knobs the operator tunes.

The gate now also reads ``coverage_scope`` (the run-wire GNC input
param sub-models — ControlParams / GuidanceParams / NavigationParams /
AllocationParams) and ``coverage_baseline`` (the frozen known-debt set)
from the registry, then enforces a ratchet:

  uncovered     = scope_operator_fields - (registry.fields | allow.fields)
  new_uncovered = uncovered - coverage_baseline   -> BLOCKING (exit 1)
  stale_baseline= coverage_baseline - uncovered   -> soft (shrink hint)

A NEW operator knob added to a coverage_scope class WITHOUT a registry
or allow-list entry FAILS CI today — the silent-backdoor the operator
feared. Coverage scanning is best-effort: if the Pydantic models can't
be imported, coverage is skipped with a soft note (the 13-entry
validation still runs).

Usage::

    python tools/check_input_influence.py            # blocking (--check, default)
    python tools/check_input_influence.py --report   # advisory (exit 0 always)
    python tools/check_input_influence.py --json     # machine-readable manifest
    python tools/check_input_influence.py --coverage # focused coverage report (exit 0)

Founded 2026-06-08 (J-RULE-FIX-2026-06-08). The registry + allow-list +
coverage ratchet shipped 2026-06-29 (J-RULE99.REGISTRY-SHIP +
J-RULE99.GNC-KNOB-COVERAGE). The gate runs BLOCKING (--check, no
continue-on-error). The 85-knob coverage_baseline backfill is tracked in
``MOCK_DEBT.yaml::gnc-knob-coverage-backfill`` (remove_by_session
J-RULE99.GNC-KNOB-COVERAGE.N), not the advisory-deadline registry — the
ratchet itself is teeth-on from day one (a NEW unguarded knob fails CI).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #99 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "INPUT_INFLUENCE_REGISTRY.yaml"
ALLOW_LIST_PATH = ROOT / "docs" / "system" / "INPUT_INFLUENCE_ALLOW_LIST.yaml"

VALID_STATUSES = {"verified", "wired", "pending", "exempt"}
SUPPORTED_REGISTRY_SCHEMA_VERSIONS = {3}
VALID_AUDIENCES = {"operator", "expert", "catalog_physics"}
VALID_ALLOW_AUDIENCES = {
    "display_only",
    "design_time",
    "deprecated",
    "sign_time_metadata",
}
VALID_GRANULARITIES = {"field", "partition"}
VALID_SEMANTIC_CONTRACTS = {
    "direct_signed",
    "magnitude_even",
    "magnitude_odd",
    "direct_indexed",
}
QUOTIENT_SEMANTIC_CONTRACTS = {"magnitude_even", "magnitude_odd"}

REQUIRED_REGISTRY_FIELDS = {
    "id",
    "field",
    "audience",
    "baseline_scenario",
    "baseline_value",
    "perturbed_value",
    "observable_kpi",
    "expected_delta_threshold",
    "test_path",
    "status",
}

REQUIRED_ALLOW_LIST_FIELDS = {"id", "field", "audience", "rationale"}
REQUIRED_PARTITION_FIELDS = {
    "semantic_contract",
    "partition_selector",
    "target_query",
    "isolation_query",
    "test_assertion_tokens",
}
REQUIRED_VERIFIED_FIELDS = {"test_selector", "test_runner"}
VALID_TEST_RUNNERS = {"pytest"}
_SAFE_PYTEST_SELECTOR = re.compile(r"^[A-Za-z0-9_./:\-\[\]]+$")


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _load_registries() -> tuple[dict[str, Any], dict[str, Any]]:
    if not REGISTRY_PATH.exists():
        raise SystemExit(
            f"Rule #99 registry not found at {REGISTRY_PATH} — "
            "founding session J-RULE-FIX-2026-06-08 must ship the registry."
        )
    registry = _load_yaml(REGISTRY_PATH)
    allow_list = _load_yaml(ALLOW_LIST_PATH)
    return registry, allow_list


def _normalise_field_name(field: str) -> str:
    """Extract the most identifying token from a field path.

    Examples
    --------
    "guidance_params.pn_gain"           -> "pn_gain"
    "damping_coeffs.csv::Cmq(Mach,...)" -> "cmq"
    "gain_table.json::pid_cascade..."   -> "pid_cascade"
    """
    # Take the segment after the last "." or "::" or "/"
    cleaned = re.sub(r".*[.:/]", "", field).strip()
    # Strip any function-call syntax / brackets / whitespace
    cleaned = re.sub(r"[(\[].*", "", cleaned).strip()
    return cleaned.lower()


def _check_registry_entry(entry: dict[str, Any]) -> list[str]:
    """Return a list of human-readable issues for one registry entry."""
    issues: list[str] = []
    eid = entry.get("id", "<missing-id>")

    # Check 1: schema completeness
    missing = REQUIRED_REGISTRY_FIELDS - set(entry.keys())
    if missing:
        issues.append(
            f"[{eid}] missing required fields: {sorted(missing)}"
        )
        return issues  # early-out: can't validate further without schema

    status = entry["status"]
    if status not in VALID_STATUSES:
        issues.append(
            f"[{eid}] invalid status '{status}' "
            f"(expected one of {sorted(VALID_STATUSES)})"
        )

    audience = entry["audience"]
    if audience not in VALID_AUDIENCES:
        issues.append(
            f"[{eid}] invalid audience '{audience}' "
            f"(expected one of {sorted(VALID_AUDIENCES)})"
        )

    granularity = entry.get("granularity", "field")
    if granularity not in VALID_GRANULARITIES:
        issues.append(
            f"[{eid}] invalid granularity '{granularity}' "
            f"(expected one of {sorted(VALID_GRANULARITIES)})"
        )
    if granularity == "partition":
        missing_partition = REQUIRED_PARTITION_FIELDS - set(entry.keys())
        if missing_partition:
            issues.append(
                f"[{eid}] partition entry missing required fields: "
                f"{sorted(missing_partition)}"
            )
        contract = entry.get("semantic_contract")
        if contract not in VALID_SEMANTIC_CONTRACTS:
            issues.append(
                f"[{eid}] invalid semantic_contract '{contract}' "
                f"(expected one of {sorted(VALID_SEMANTIC_CONTRACTS)})"
            )
        for field_name in ("partition_selector", "target_query", "isolation_query"):
            value = entry.get(field_name)
            if not isinstance(value, str) or not value.strip():
                issues.append(
                    f"[{eid}] partition field '{field_name}' must be a "
                    "non-empty string"
                )
        if entry.get("target_query") == entry.get("isolation_query"):
            issues.append(
                f"[{eid}] target_query and isolation_query must identify "
                "disjoint queries"
            )
        tokens = entry.get("test_assertion_tokens")
        if not isinstance(tokens, list) or len(tokens) < 2 or not all(
            isinstance(token, str) and token.strip() for token in tokens
        ):
            issues.append(
                f"[{eid}] partition entry requires at least two non-empty "
                "test_assertion_tokens (target influence + isolation)"
            )
        elif len(set(tokens)) != len(tokens):
            issues.append(
                f"[{eid}] partition test_assertion_tokens must be distinct "
                "(one target assertion and one isolation assertion)"
            )
        equivalence_tokens = entry.get("equivalence_assertion_tokens")
        if contract in QUOTIENT_SEMANTIC_CONTRACTS and (
            not isinstance(equivalence_tokens, list)
            or not equivalence_tokens
            or not all(
                isinstance(token, str) and token.strip()
                for token in equivalence_tokens
            )
        ):
            issues.append(
                f"[{eid}] semantic_contract '{contract}' folds the authored "
                "domain and requires non-empty equivalence_assertion_tokens"
            )

    # Check 2: baseline != perturbed
    baseline = entry["baseline_value"]
    perturbed = entry["perturbed_value"]
    if baseline == perturbed:
        issues.append(
            f"[{eid}] baseline_value == perturbed_value "
            f"({baseline!r}) — differential test would be trivially "
            "false. Vary the input."
        )

    # Check 3: threshold > 0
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

    # Wired is retained as an honest structural migration state.  Only
    # verified entries may claim a behavioral proof, and those proofs are
    # executed by --check below.
    if status not in {"wired", "verified"}:
        return issues

    if status == "verified":
        missing_verified = REQUIRED_VERIFIED_FIELDS - set(entry.keys())
        if missing_verified:
            issues.append(
                f"[{eid}] verified entry missing required fields: "
                f"{sorted(missing_verified)}"
            )
        runner = entry.get("test_runner")
        if runner not in VALID_TEST_RUNNERS:
            issues.append(
                f"[{eid}] invalid test_runner {runner!r}; expected pytest"
            )
        selector = entry.get("test_selector")
        test_path_value = entry.get("test_path")
        if (
            not isinstance(selector, str)
            or not isinstance(test_path_value, str)
            or not selector.startswith(f"{test_path_value}::")
            or not _SAFE_PYTEST_SELECTOR.fullmatch(selector)
        ):
            issues.append(
                f"[{eid}] test_selector must be a safe pytest node id "
                "beginning with test_path + '::'"
            )

    # Check 4: test path exists
    test_path = entry["test_path"]
    full_test_path = ROOT / test_path
    if not full_test_path.exists():
        issues.append(
            f"[{eid}] status: wired but test_path does not exist: {test_path}"
        )
        return issues

    # Check 5: test references the field (grep for the normalised name)
    try:
        test_content = full_test_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        issues.append(f"[{eid}] could not read test_path {test_path}: {exc}")
        return issues

    field_token = _normalise_field_name(entry["field"])
    if field_token and field_token not in test_content.lower():
        issues.append(
            f"[{eid}] test_path {test_path} does not reference field token "
            f"'{field_token}' — registry-test misalignment suspected."
        )

    if granularity == "partition":
        assertion_tokens = list(entry.get("test_assertion_tokens", []))
        assertion_tokens.extend(entry.get("equivalence_assertion_tokens", []))
        for token in assertion_tokens:
            if token.lower() not in test_content.lower():
                issues.append(
                    f"[{eid}] partition test {test_path} is missing required "
                    f"assertion token '{token}'"
                )

    return issues


def _field_token(field: str) -> str:
    """Last identifying token of a ``ClassName.field`` or ``module.field`` path.

    ``"GuidanceParams.k_gamma_accel"`` -> ``"k_gamma_accel"``
    ``"guidance_params.k_gamma_accel"`` -> ``"k_gamma_accel"``
    The two match, so a registry entry keyed by the snake module prefix
    covers the scope key keyed by the PascalCase class name.
    """
    return _normalise_field_name(field)


def _load_scope_operator_fields(
    scope: dict[str, Any],
) -> tuple[list[str], str | None]:
    """Best-effort: import the coverage_scope modules + return the operator
    field keys (``ClassName.field``) in the scope classes.

    Returns ``(fields, error)``. On any import / introspection failure the
    error is a human string and fields is ``[]`` — the caller skips the
    ratchet (the 13-entry validation still runs). This keeps the gate
    robust when ``py_glue`` is not importable (the pure-YAML checks never
    depended on it).
    """
    modules = tuple(scope.get("modules", []) or [])
    classes = set(scope.get("classes", []) or [])
    if not modules or not classes:
        return [], None

    # check_param_audience (Rule #47) already does the Pydantic introspection
    # and self-bootstraps py_glue onto sys.path — reuse it (Rule #23) instead
    # of re-implementing the model walk.
    tools_dir = str(Path(__file__).resolve().parent)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    try:
        import check_param_audience as cpa  # noqa: WPS433 (lazy by design)
    except Exception as exc:  # allow-silent-except: coverage is best-effort; the import-failure reason is surfaced as a soft note and the 13-entry validation still runs
        return [], f"cannot import check_param_audience: {type(exc).__name__}: {exc}"

    try:
        records = cpa.discover_fields(modules)
    except Exception as exc:  # allow-silent-except: discover_fields failure degrades coverage to a soft note (reported), never crashes the gate
        return [], f"discover_fields failed: {type(exc).__name__}: {exc}"

    out: list[str] = []
    for rec in records:
        if rec.class_name in classes and rec.audience == "operator":
            out.append(f"{rec.class_name}.{rec.field_name}")
    return out, None


def _compute_coverage_for_scope(
    scope: dict[str, Any],
    baseline: list[str],
    registry_entries: list[dict[str, Any]],
    allow_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run the ratchet for ONE scope (modules+classes) against its baseline."""
    baseline = sorted(set(baseline or []))
    result: dict[str, Any] = {
        "enabled": False,
        "skip_reason": None,
        "scope_field_count": 0,
        "covered_count": 0,
        "baseline_count": len(baseline),
        "new_uncovered": [],
        "stale_baseline": [],
    }

    if not scope:
        result["skip_reason"] = "no coverage_scope declared"
        return result

    scope_fields, scope_err = _load_scope_operator_fields(scope)
    if scope_err is not None:
        result["skip_reason"] = scope_err
        return result
    if not scope_fields:
        result["skip_reason"] = (
            "coverage_scope produced 0 operator fields "
            "(scope classes empty or all non-operator)"
        )
        return result

    covered_tokens: set[str] = set()
    for entry in registry_entries:
        f = entry.get("field")
        if isinstance(f, str) and f:
            covered_tokens.add(_field_token(f))
    for entry in allow_entries:
        f = entry.get("field")
        if isinstance(f, str) and f:
            covered_tokens.add(_field_token(f))

    baseline_set = set(baseline)
    uncovered = {
        key for key in scope_fields if _field_token(key) not in covered_tokens
    }

    result["enabled"] = True
    result["scope_field_count"] = len(scope_fields)
    result["covered_count"] = len(scope_fields) - len(uncovered)
    result["new_uncovered"] = sorted(uncovered - baseline_set)
    # In baseline but now covered (or removed from scope) -> shrink hint.
    result["stale_baseline"] = sorted(baseline_set - uncovered)
    return result


def _compute_coverage(
    registry: dict[str, Any],
    registry_entries: list[dict[str, Any]],
    allow_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run the ratchet for the singular ``coverage_scope`` (GNC run-wire).

    Backward-compatible wrapper over :func:`_compute_coverage_for_scope`.
    If ``coverage_scope`` is absent or the scope can't be introspected the
    ratchet is a no-op (``enabled: False`` + a ``skip_reason``).
    """
    scope = registry.get("coverage_scope") or {}
    baseline = sorted(set(registry.get("coverage_baseline") or []))
    result = _compute_coverage_for_scope(
        scope, baseline, registry_entries, allow_entries
    )
    if not scope:
        result["skip_reason"] = "no coverage_scope declared in registry"
    return result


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
            "behavioral influence verification is N/A)."
        )

    # If permanent=false, remove_by_session is required
    if entry.get("permanent") is False and not entry.get(
        "remove_by_session"
    ):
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
        "rule": "Rule #99/#111 — Input and Accepted-Domain Influence Verification",
        "registry_path": _rel(REGISTRY_PATH),
        "allow_list_path": _rel(ALLOW_LIST_PATH),
        "registry_entry_count": len(registry_entries),
        "allow_list_entry_count": len(allow_entries),
        "wired": 0,
        "verified": 0,
        "pending": 0,
        "exempt": 0,
        "issues": [],
        "soft_issues": [],
    }

    schema_version = registry.get("schema_version")
    if schema_version not in SUPPORTED_REGISTRY_SCHEMA_VERSIONS:
        summary["issues"].append(
            "[registry] unsupported or missing schema_version "
            f"{schema_version!r}; expected one of "
            f"{sorted(SUPPORTED_REGISTRY_SCHEMA_VERSIONS)}"
        )

    # Count by status
    for entry in registry_entries:
        status = entry.get("status", "pending")
        if status == "verified":
            summary["verified"] += 1
        elif status == "wired":
            summary["wired"] += 1
        elif status == "pending":
            summary["pending"] += 1
        elif status == "exempt":
            summary["exempt"] += 1

    # Validate registry entries
    for entry in registry_entries:
        entry_issues = _check_registry_entry(entry)
        status = entry.get("status", "pending")
        if entry_issues:
            if status in {"verified", "wired"}:
                summary["issues"].extend(entry_issues)
            else:
                # pending / exempt -> soft (report only)
                summary["soft_issues"].extend(entry_issues)

    # Validate allow-list entries (always strict)
    for entry in allow_entries:
        entry_issues = _check_allow_list_entry(entry)
        summary["issues"].extend(entry_issues)

    # ── Coverage ratchet (J-RULE99.GNC-KNOB-COVERAGE) ─────────────────────
    coverage = _compute_coverage(registry, registry_entries, allow_entries)
    summary["coverage"] = coverage

    if coverage.get("enabled"):
        for key in coverage["new_uncovered"]:
            summary["issues"].append(
                f"[coverage] {key} is an operator GNC run-wire knob with no "
                "differential test, no allow-list entry, and not in "
                "coverage_baseline. It claims to affect physics but nothing "
                "proves it does (silent-backdoor risk, Rule #99). Register it "
                "(status: pending + a differential test), add it to the "
                "allow-list with a rationale, OR — only if it is genuine "
                "pre-existing debt — add it to coverage_baseline."
            )
        for key in coverage["stale_baseline"]:
            summary["soft_issues"].append(
                f"[coverage] coverage_baseline entry {key} is now covered "
                "(registered/allow-listed) or out of scope — remove it from "
                "coverage_baseline to shrink the Rule #99 debt (Rule #11)."
            )
    elif coverage.get("skip_reason"):
        summary["soft_issues"].append(
            f"[coverage] ratchet skipped: {coverage['skip_reason']}"
        )

    return summary


def execute_verified_tests(summary: dict[str, Any]) -> None:
    """Execute every registry selector allowed to claim behavioral proof."""
    registry, _ = _load_registries()
    selectors = sorted({
        entry["test_selector"]
        for entry in (registry.get("entries", []) or [])
        if entry.get("status") == "verified"
        and entry.get("test_runner") == "pytest"
        and isinstance(entry.get("test_selector"), str)
    })
    summary["verified_test_selectors"] = selectors
    summary["verified_tests_executed"] = False
    if not selectors or summary["issues"]:
        if not selectors:
            summary["issues"].append(
                "[behavioral-execution] no verified differential test selector exists"
            )
        return

    env = os.environ.copy()
    py_glue = str(ROOT / "py_glue")
    current = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = py_glue if not current else f"{py_glue}{os.pathsep}{current}"
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *selectors],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        summary["issues"].append(
            "[behavioral-execution] verified tests exceeded 600 seconds: "
            f"{type(exc).__name__}"
        )
        return
    summary["verified_tests_executed"] = True
    summary["verified_test_returncode"] = completed.returncode
    summary["verified_test_output"] = (completed.stdout + completed.stderr)[-8000:]
    if completed.returncode != 0:
        summary["issues"].append(
            "[behavioral-execution] verified differential test suite failed "
            f"with exit code {completed.returncode}\n"
            f"{summary['verified_test_output']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #99 (Input Influence Verification) CI gate"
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
    mode.add_argument(
        "--coverage",
        action="store_true",
        help="focused coverage-ratchet report (GNC knob universe), exit 0",
    )
    args = parser.parse_args(argv)

    try:
        summary = run_checks()
    except SystemExit:
        raise

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.coverage:
        cov = summary.get("coverage", {})
        print("Rule #99 — Input Influence Coverage Ratchet")
        if not cov.get("enabled"):
            print(f"  ⚠️  ratchet skipped: {cov.get('skip_reason')}")
            return 0
        print(
            f"  scope knobs:   {cov['scope_field_count']} "
            f"(covered={cov['covered_count']}, "
            f"baseline={cov['baseline_count']})"
        )
        new_unc = cov["new_uncovered"]
        stale = cov["stale_baseline"]
        if new_unc:
            print(f"  ❌ {len(new_unc)} NEW uncovered knob(s) (would block --check):")
            for k in new_unc:
                print(f"     - {k}")
        if stale:
            print(f"  ⚠️  {len(stale)} stale baseline entry(s) (now covered — shrink):")
            for k in stale:
                print(f"     - {k}")
        if not new_unc and not stale:
            print(
                f"  ✅ ratchet clean: {cov['covered_count']} covered + "
                f"{cov['baseline_count']} frozen debt, 0 new uncovered, "
                "0 stale."
            )
        return 0

    if not args.report:
        execute_verified_tests(summary)

    # Human-readable report
    print("Rule #99/#111 — Input and Accepted-Domain Influence Verification")
    print(f"  registry:   {summary['registry_path']}")
    print(f"  allow-list: {summary['allow_list_path']}")
    print(
        f"  entries:    {summary['registry_entry_count']} "
        f"(wired={summary['wired']}, "
        f"verified={summary['verified']}, "
        f"pending={summary['pending']}, "
        f"exempt={summary['exempt']})"
    )
    print(f"  allow-list: {summary['allow_list_entry_count']} entries")
    if summary.get("verified_tests_executed"):
        print(
            f"  behavioral: {len(summary['verified_test_selectors'])} "
            "verified pytest selector(s) executed"
        )
    cov = summary.get("coverage", {})
    if cov.get("enabled"):
        print(
            f"  coverage:   {cov['scope_field_count']} GNC run-wire knobs "
            f"(covered={cov['covered_count']}, "
            f"frozen-debt={cov['baseline_count']}, "
            f"new-uncovered={len(cov['new_uncovered'])})"
        )
    print()

    if summary["issues"]:
        print(f"❌ {len(summary['issues'])} blocking issue(s):")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    if summary["soft_issues"]:
        print(f"⚠️  {len(summary['soft_issues'])} soft issue(s) (pending entries):")
        for issue in summary["soft_issues"]:
            print(f"   - {issue}")

    if not summary["issues"] and not summary["soft_issues"]:
        print("✅ All Rule #99 checks pass.")

    if args.report:
        # Advisory mode: always exit 0
        return 0

    # Default = --check = blocking
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
