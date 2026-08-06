#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate and ratchet the generated UI behavioral-correctness audit."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML is required (`pip install pyyaml`).", file=sys.stderr)
    raise SystemExit(2)

try:
    from tools import build_ui_control_behavioral_correctness as builder
except ModuleNotFoundError:
    import build_ui_control_behavioral_correctness as builder


REPO_ROOT = Path(__file__).resolve().parents[1]
GATE_PATH = Path(__file__).resolve()
CORRECTNESS_PATH = REPO_ROOT / "docs/system/UI_CONTROL_BEHAVIORAL_CORRECTNESS.generated.yaml"
BASELINE_PATH = REPO_ROOT / "docs/system/UI_CONTROL_BEHAVIORAL_CORRECTNESS_BASELINE.yaml"
INVENTORY_PATH = REPO_ROOT / "docs/system/UI_CONTROL_INVENTORY.generated.yaml"
CLASSIFICATION_PATH = REPO_ROOT / "docs/system/UI_CONTROL_CLASSIFICATION.generated.yaml"
STRUCTURAL_PATH = REPO_ROOT / "docs/system/UI_CONTROL_STRUCTURAL_REACH.generated.yaml"
INFLUENCE_PATH = REPO_ROOT / "docs/system/INPUT_INFLUENCE_REGISTRY.yaml"
CONTRACTS_PATH = REPO_ROOT / "docs/system/UI_CONTROL_BEHAVIOR_CONTRACTS.yaml"
EVIDENCE_PATH = REPO_ROOT / "docs/system/UI_CONTROL_BEHAVIOR_TEST_EVIDENCE.generated.yaml"

STATUS_RANK = {
    "verified_correct": 0,
    "influence_evidence_only": 1,
    "ambiguous_evidence": 2,
    "contract_incomplete": 2,
    "unverified": 2,
    "evidence_unavailable": 3,
    "evidence_failed": 4,
    "wrong_consumer": 4,
}


def _load_yaml(path: Path) -> Any:
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=loader)
    except FileNotFoundError:
        return None
    except yaml.YAMLError as exc:
        return {"__yaml_error__": str(exc)}


def _dump_yaml(document: Mapping[str, Any]) -> str:
    dumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)
    return yaml.dump(
        document,
        Dumper=dumper,
        sort_keys=False,
        allow_unicode=True,
        width=120,
    )


def _digest_findings(findings: Sequence[Mapping[str, Any]]) -> str:
    payload = json.dumps(
        sorted(
            (
                str(row.get("instance_id", "")),
                str(row.get("definition_id", "")),
                str(row.get("effect_scope", "")),
                str(row.get("status", "")),
            )
            for row in findings
        ),
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def unresolved_findings(document: Mapping[str, Any]) -> list[dict[str, str]]:
    rows = document.get("instance_correctness", [])
    if not isinstance(rows, list):
        return []
    return sorted(
        [
            {
                "instance_id": str(row.get("instance_id", "")),
                "definition_id": str(row.get("definition_id", "")),
                "effect_scope": str(row.get("effect_scope", "")),
                "status": str(row.get("status", "")),
            }
            for row in rows
            if isinstance(row, Mapping)
            and str(row.get("status", "")) not in builder.COMPLETE_STATUSES
        ],
        key=lambda row: row["instance_id"],
    )


def build_baseline(document: Mapping[str, Any]) -> dict[str, Any]:
    findings = unresolved_findings(document)
    counts = Counter(row["status"] for row in findings)
    return {
        "schema_version": 1,
        "registry_type": "ui_control_behavioral_correctness_exact_baseline",
        "source_correctness_sha256": str(document.get("correctness_sha256", "")),
        "policy": "Exact not-fully-verified identities. New identities and status regressions are blocked against the trusted Git base.",
        "count": len(findings),
        "counts_by_status": dict(sorted(counts.items())),
        "findings_sha256": _digest_findings(findings),
        "findings": findings,
    }


def _target_definition_ids(
    inventory: Mapping[str, Any], classification: Mapping[str, Any]
) -> set[str]:
    class_by_id = {
        str(row.get("definition_id", "")): str(row.get("effect_scope", ""))
        for row in classification.get("definition_classifications", [])
        if isinstance(row, Mapping)
    }
    return {
        str(row.get("id", ""))
        for row in inventory.get("definitions", [])
        if isinstance(row, Mapping)
        and class_by_id.get(str(row.get("id", ""))) in builder.TARGET_SCOPES
    }


def _target_instance_ids(inventory: Mapping[str, Any], target_definitions: set[str]) -> set[str]:
    return {
        str(row.get("id", ""))
        for row in inventory.get("instances", [])
        if isinstance(row, Mapping) and str(row.get("definition_id", "")) in target_definitions
    }


def validate_evidence(
    evidence: Any,
    inventory: Mapping[str, Any],
    classification: Mapping[str, Any],
    influence: Mapping[str, Any],
    contracts: Mapping[str, Any],
) -> list[str]:
    if not isinstance(evidence, Mapping):
        return ["behavior evidence missing or invalid"]
    if "__yaml_error__" in evidence:
        return [f"behavior evidence YAML invalid: {evidence['__yaml_error__']}"]
    issues: list[str] = []
    if evidence.get("registry_type") != "generated_ui_control_behavior_test_evidence":
        issues.append("behavior evidence registry_type is invalid")
    expected_hash = builder._semantic_sha(evidence, {"evidence_sha256"})
    if evidence.get("evidence_sha256") != expected_hash:
        issues.append("behavior evidence semantic hash mismatch")
    sources = evidence.get("source_registries")
    if not isinstance(sources, Mapping):
        issues.append("behavior evidence source bindings missing")
    else:
        if sources.get("inventory_sha256") != inventory.get("inventory_sha256"):
            issues.append("behavior evidence inventory binding stale")
        if sources.get("classification_sha256") != classification.get("classification_sha256"):
            issues.append("behavior evidence classification binding stale")
        if sources.get("input_influence_sha256") != builder._semantic_sha(influence):
            issues.append("behavior evidence influence binding stale")
        if sources.get("behavior_contracts_sha256") != builder._semantic_sha(contracts):
            issues.append("behavior evidence contracts binding stale")
    suites = evidence.get("suites")
    if not isinstance(suites, list) or any(not isinstance(row, Mapping) for row in suites):
        return [*issues, "behavior evidence suites must be mappings"]
    paths = [str(row.get("test_path", "")) for row in suites]
    if len(paths) != len(set(paths)):
        issues.append("duplicate behavior evidence suite path")
    expected_paths = builder.discover_evidence_suites(
        inventory, classification, influence, contracts
    )
    if sorted(paths) != expected_paths:
        issues.append("behavior evidence suite set is stale")
    for row in suites:
        path = REPO_ROOT / str(row.get("test_path", ""))
        if not path.is_file():
            issues.append(f"behavior evidence source missing: {row.get('test_path')}")
        elif row.get("source_sha256") != builder._file_sha(path):
            issues.append(f"behavior evidence source hash stale: {row.get('test_path')}")
        if row.get("status") not in {"passed", "failed", "unavailable"}:
            issues.append(f"invalid evidence suite status: {row.get('status')}")
    expected_summary = Counter(str(row.get("status", "")) for row in suites)
    if evidence.get("summary", {}).get("suites_by_status") != dict(
        sorted(expected_summary.items())
    ):
        issues.append("behavior evidence status summary mismatch")
    for key in ("tests", "passed", "failed", "errors", "skipped"):
        expected = sum(int(row.get(key, 0) or 0) for row in suites)
        if evidence.get("summary", {}).get(key) != expected:
            issues.append(f"behavior evidence {key} summary mismatch")
    return issues


def validate_document(
    document: Any,
    inventory: Any,
    classification: Any,
    structural: Any,
    influence: Any,
    contracts: Any,
    evidence: Any,
) -> list[str]:
    if not isinstance(document, Mapping):
        return ["behavioral correctness audit must be a mapping"]
    if "__yaml_error__" in document:
        return [f"behavioral correctness YAML invalid: {document['__yaml_error__']}"]
    required_inputs = (inventory, classification, structural, influence, contracts)
    if any(not isinstance(value, Mapping) for value in required_inputs):
        return ["one or more source registries are missing or invalid"]
    issues = validate_evidence(evidence, inventory, classification, influence, contracts)
    if document.get("registry_type") != "generated_ui_control_behavioral_correctness":
        issues.append("behavioral correctness registry_type is invalid")
    definitions = document.get("definition_correctness")
    instances = document.get("instance_correctness")
    if not isinstance(definitions, list) or not isinstance(instances, list):
        return [*issues, "definition_correctness and instance_correctness must be lists"]
    target_definitions = _target_definition_ids(inventory, classification)
    target_instances = _target_instance_ids(inventory, target_definitions)
    definition_ids = [
        str(row.get("definition_id", "")) for row in definitions if isinstance(row, Mapping)
    ]
    instance_ids = [
        str(row.get("instance_id", "")) for row in instances if isinstance(row, Mapping)
    ]
    if set(definition_ids) != target_definitions or len(definition_ids) != len(target_definitions):
        issues.append("definition coverage does not exactly match target scopes")
    if set(instance_ids) != target_instances or len(instance_ids) != len(target_instances):
        issues.append("instance coverage does not exactly match target scopes")
    if len(definition_ids) != len(set(definition_ids)):
        issues.append("duplicate behavioral definition identity")
    if len(instance_ids) != len(set(instance_ids)):
        issues.append("duplicate behavioral instance identity")

    definition_status: dict[str, str] = {}
    definition_scope: dict[str, str] = {}
    for row in definitions:
        if not isinstance(row, Mapping):
            issues.append("behavioral definition row is not a mapping")
            continue
        definition_id = str(row.get("definition_id", ""))
        status = str(row.get("status", ""))
        definition_status[definition_id] = status
        definition_scope[definition_id] = str(row.get("effect_scope", ""))
        if status not in builder.STATUS_VALUES:
            issues.append(f"invalid behavioral status: {status}")
        boundary = row.get("verification_boundary")
        if status == "verified_correct":
            if boundary != "full_behavioral_correctness":
                issues.append(f"verified definition boundary is weak: {definition_id}")
            dimensions = row.get("correctness_dimensions")
            if not isinstance(dimensions, Mapping) or not all(dimensions.values()):
                issues.append(f"verified definition has incomplete dimensions: {definition_id}")
            contract = row.get("contract")
            if not isinstance(contract, Mapping) or not contract.get("present"):
                issues.append(f"verified definition lacks reviewed contract: {definition_id}")
            elif contract.get("issues") not in ([], None):
                issues.append(f"verified definition contract has issues: {definition_id}")
        elif boundary != "not_full_behavioral_correctness":
            issues.append(f"unverified definition overstates boundary: {definition_id}")
    for row in instances:
        if not isinstance(row, Mapping):
            issues.append("behavioral instance row is not a mapping")
            continue
        definition_id = str(row.get("definition_id", ""))
        if row.get("status") != definition_status.get(definition_id):
            issues.append(f"instance status differs from definition: {row.get('instance_id')}")
        if row.get("effect_scope") != definition_scope.get(definition_id):
            issues.append(f"instance scope differs from definition: {row.get('instance_id')}")

    expected_hash = builder._semantic_sha(document, {"correctness_sha256"})
    if document.get("correctness_sha256") != expected_hash:
        issues.append("correctness_sha256 does not match document semantics")
    sources = document.get("source_registries")
    if not isinstance(sources, Mapping):
        issues.append("behavioral source registry bindings missing")
    else:
        expected_sources = builder._source_registries(
            inventory, classification, structural, influence, contracts, evidence
        )
        if dict(sources) != expected_sources:
            issues.append("behavioral source registry bindings are stale")
    if document.get("errors") not in ([], None):
        issues.append("behavioral generator recorded errors")
    semantics = document.get("semantics")
    if not isinstance(semantics, Mapping) or not semantics.get(
        "passing_influence_test_is_not_correctness"
    ):
        issues.append("behavioral audit boundary semantics missing")
    return issues


def validate_baseline(document: Mapping[str, Any], baseline: Any) -> list[str]:
    if not isinstance(baseline, Mapping):
        return ["behavioral correctness baseline missing or invalid"]
    if "__yaml_error__" in baseline:
        return [f"behavioral baseline YAML invalid: {baseline['__yaml_error__']}"]
    issues: list[str] = []
    if baseline.get("registry_type") != ("ui_control_behavioral_correctness_exact_baseline"):
        issues.append("behavioral baseline registry_type is invalid")
    findings = baseline.get("findings")
    if not isinstance(findings, list) or any(not isinstance(row, Mapping) for row in findings):
        return [*issues, "behavioral baseline findings must be mappings"]
    expected = build_baseline(document)
    for key in (
        "source_correctness_sha256",
        "count",
        "counts_by_status",
        "findings_sha256",
        "findings",
    ):
        if baseline.get(key) != expected.get(key):
            issues.append(f"behavioral baseline {key} is stale or tampered")
    return issues


def compare_with_base(current: Mapping[str, Any], previous: Any) -> list[str]:
    if not isinstance(previous, Mapping) or not isinstance(previous.get("findings"), list):
        return ["trusted-base behavioral baseline is invalid"]
    current_rows = {
        str(row.get("instance_id", "")): str(row.get("status", ""))
        for row in current.get("findings", [])
        if isinstance(row, Mapping)
    }
    previous_rows = {
        str(row.get("instance_id", "")): str(row.get("status", ""))
        for row in previous.get("findings", [])
        if isinstance(row, Mapping)
    }
    issues: list[str] = []
    for instance_id in sorted(set(current_rows) - set(previous_rows)):
        issues.append(f"new not-verified behavioral identity: {instance_id}")
    for instance_id in sorted(set(current_rows) & set(previous_rows)):
        current_status = current_rows[instance_id]
        previous_status = previous_rows[instance_id]
        if current_status == previous_status:
            continue
        current_rank = STATUS_RANK.get(current_status, 99)
        previous_rank = STATUS_RANK.get(previous_status, 99)
        if current_rank > previous_rank:
            issues.append(
                f"behavioral status regression: {instance_id} {previous_status}->{current_status}"
            )
        elif current_rank == previous_rank:
            issues.append(
                f"unreviewed same-rank behavioral status substitution: {instance_id} "
                f"{previous_status}->{current_status}"
            )
    return issues


def _baseline_from_git(base_ref: str) -> tuple[Any, str | None]:
    relative = BASELINE_PATH.relative_to(REPO_ROOT).as_posix()
    result = subprocess.run(
        ["git", "show", f"{base_ref}:{relative}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if result.returncode != 0:
        return None, (result.stderr or result.stdout).strip()
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        return yaml.load(result.stdout, Loader=loader), None
    except yaml.YAMLError as exc:
        return None, str(exc)


def _git_path_exists(base_ref: str, path: Path) -> bool:
    relative = path.relative_to(REPO_ROOT).as_posix()
    result = subprocess.run(
        ["git", "cat-file", "-e", f"{base_ref}:{relative}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return result.returncode == 0


def _load_all() -> tuple[Any, ...]:
    return tuple(
        _load_yaml(path)
        for path in (
            CORRECTNESS_PATH,
            BASELINE_PATH,
            INVENTORY_PATH,
            CLASSIFICATION_PATH,
            STRUCTURAL_PATH,
            INFLUENCE_PATH,
            CONTRACTS_PATH,
            EVIDENCE_PATH,
        )
    )


def _print_summary(document: Mapping[str, Any]) -> None:
    summary = document.get("summary", {})
    statuses = ", ".join(
        f"{key}={value}" for key, value in summary.get("instances_by_status", {}).items()
    )
    totals = summary.get("evidence_test_totals", {})
    print(
        "UI behavioral correctness: "
        f"{summary.get('target_instances', 0)} targets, "
        f"{summary.get('verified_correct_instances', 0)} verified correct, "
        f"{summary.get('not_verified_correct_instances', 0)} unresolved."
    )
    print(f"Statuses: {statuses}")
    print(
        "Evidence: "
        f"passed={totals.get('passed', 0)}, failed={totals.get('failed', 0)}, "
        f"errors={totals.get('errors', 0)}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--report", action="store_true")
    modes.add_argument("--ratchet", action="store_true")
    modes.add_argument("--check", action="store_true", help="require zero unresolved")
    modes.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--base-ref")
    args = parser.parse_args(argv)
    (
        document,
        baseline,
        inventory,
        classification,
        structural,
        influence,
        contracts,
        evidence,
    ) = _load_all()
    issues = validate_document(
        document,
        inventory,
        classification,
        structural,
        influence,
        contracts,
        evidence,
    )
    if issues:
        for issue in issues:
            print(f"ERROR: {issue}", file=sys.stderr)
        return 1
    assert isinstance(document, Mapping)
    if args.write_baseline:
        BASELINE_PATH.write_text(_dump_yaml(build_baseline(document)), encoding="utf-8")
        _print_summary(document)
        return 0
    issues = validate_baseline(document, baseline)
    if issues:
        for issue in issues:
            print(f"ERROR: {issue}", file=sys.stderr)
        return 1
    assert isinstance(baseline, Mapping)
    if args.ratchet and args.base_ref:
        previous, error = _baseline_from_git(args.base_ref)
        if previous is None:
            gate_exists = _git_path_exists(args.base_ref, GATE_PATH)
            baseline_exists = _git_path_exists(args.base_ref, BASELINE_PATH)
            if gate_exists or baseline_exists:
                print(
                    f"ERROR: trusted-base behavioral baseline unavailable: {error}",
                    file=sys.stderr,
                )
                return 1
        else:
            issues = compare_with_base(baseline, previous)
            if issues:
                for issue in issues:
                    print(f"ERROR: {issue}", file=sys.stderr)
                return 1
    unresolved = unresolved_findings(document)
    _print_summary(document)
    if args.check and unresolved:
        print(
            f"ERROR: {len(unresolved)} UI instances are not verified correct",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
