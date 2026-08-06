#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate and ratchet the generated UI-control structural-reach audit."""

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
    from tools import build_ui_control_structural_reach as builder
except ModuleNotFoundError:
    import build_ui_control_structural_reach as builder


REPO_ROOT = Path(__file__).resolve().parents[1]
GATE_PATH = Path(__file__).resolve()
REACH_PATH = REPO_ROOT / "docs/system/UI_CONTROL_STRUCTURAL_REACH.generated.yaml"
BASELINE_PATH = REPO_ROOT / "docs/system/UI_CONTROL_STRUCTURAL_REACH_BASELINE.yaml"
INVENTORY_PATH = REPO_ROOT / "docs/system/UI_CONTROL_INVENTORY.generated.yaml"
CLASSIFICATION_PATH = REPO_ROOT / "docs/system/UI_CONTROL_CLASSIFICATION.generated.yaml"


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
                str(item.get("instance_id", "")),
                str(item.get("status", "")),
                str(item.get("definition_id", "")),
                str(item.get("effect_scope", "")),
            )
            for item in findings
        ),
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def unresolved_findings(document: Mapping[str, Any]) -> list[dict[str, str]]:
    rows = document.get("instance_reach", [])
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
        key=lambda item: item["instance_id"],
    )


def build_baseline(document: Mapping[str, Any]) -> dict[str, Any]:
    findings = unresolved_findings(document)
    counts = Counter(item["status"] for item in findings)
    return {
        "schema_version": 1,
        "registry_type": "ui_control_structural_reach_exact_baseline",
        "source_reach_sha256": str(document.get("reach_sha256", "")),
        "policy": "Exact current incomplete identities. New identities or status regressions are blocked against the trusted Git base.",
        "count": len(findings),
        "counts_by_status": dict(sorted(counts.items())),
        "findings_sha256": _digest_findings(findings),
        "findings": findings,
    }


def validate_document(
    document: Any,
    inventory: Any,
    classification: Any,
) -> list[str]:
    issues: list[str] = []
    if not isinstance(document, Mapping):
        return ["structural reach must be a mapping"]
    if "__yaml_error__" in document:
        return [f"structural reach YAML invalid: {document['__yaml_error__']}"]
    if document.get("registry_type") != "generated_ui_control_structural_reach":
        issues.append("structural reach registry_type is invalid")
    if not isinstance(inventory, Mapping) or not isinstance(classification, Mapping):
        return [*issues, "inventory/classification registry missing or invalid"]

    definitions = document.get("definition_reach")
    instances = document.get("instance_reach")
    if not isinstance(definitions, list) or not isinstance(instances, list):
        return [*issues, "definition_reach and instance_reach must be lists"]
    definition_ids = [
        str(row.get("definition_id", "")) for row in definitions if isinstance(row, Mapping)
    ]
    expected_definition_ids = [
        str(row.get("id", ""))
        for row in inventory.get("definitions", [])
        if isinstance(row, Mapping)
    ]
    if sorted(definition_ids) != sorted(expected_definition_ids):
        issues.append("definition identities do not exactly match inventory")
    if len(definition_ids) != len(set(definition_ids)):
        issues.append("duplicate definition identity")

    instance_ids = [
        str(row.get("instance_id", "")) for row in instances if isinstance(row, Mapping)
    ]
    expected_instance_ids = [
        str(row.get("id", "")) for row in inventory.get("instances", []) if isinstance(row, Mapping)
    ]
    if sorted(instance_ids) != sorted(expected_instance_ids):
        issues.append("instance identities do not exactly match inventory")
    if len(instance_ids) != len(set(instance_ids)):
        issues.append("duplicate instance identity")

    definition_status = {
        str(row.get("definition_id", "")): str(row.get("status", ""))
        for row in definitions
        if isinstance(row, Mapping)
    }
    definition_scope = {
        str(row.get("definition_id", "")): str(row.get("effect_scope", ""))
        for row in definitions
        if isinstance(row, Mapping)
    }
    for row in definitions:
        if not isinstance(row, Mapping):
            issues.append("definition reach row is not a mapping")
            continue
        status = str(row.get("status", ""))
        if status not in builder.STATUS_VALUES:
            issues.append(f"invalid definition status: {status}")
        if row.get("verification_boundary") != "structural_only_not_behavioral_correctness":
            issues.append(f"definition {row.get('definition_id')} overstates verification boundary")
    for row in instances:
        if not isinstance(row, Mapping):
            issues.append("instance reach row is not a mapping")
            continue
        definition_id = str(row.get("definition_id", ""))
        if str(row.get("status", "")) != definition_status.get(definition_id):
            issues.append(f"instance {row.get('instance_id')} status differs from definition")
        if str(row.get("effect_scope", "")) != definition_scope.get(definition_id):
            issues.append(f"instance {row.get('instance_id')} scope differs from definition")

    expected_reach_hash = builder._semantic_sha(document, {"reach_sha256"})
    if document.get("reach_sha256") != expected_reach_hash:
        issues.append("reach_sha256 does not match document semantics")
    sources = document.get("source_registries")
    if not isinstance(sources, Mapping):
        issues.append("source_registries binding missing")
    else:
        if sources.get("inventory_sha256") != inventory.get("inventory_sha256"):
            issues.append("inventory SHA binding is stale")
        if sources.get("classification_sha256") != classification.get("classification_sha256"):
            issues.append("classification SHA binding is stale")
    if document.get("errors") not in ([], None):
        issues.append("generator recorded structural errors")
    return issues


def validate_baseline(document: Mapping[str, Any], baseline: Any) -> list[str]:
    if not isinstance(baseline, Mapping):
        return ["structural reach baseline missing or invalid"]
    if "__yaml_error__" in baseline:
        return [f"baseline YAML invalid: {baseline['__yaml_error__']}"]
    issues: list[str] = []
    if baseline.get("registry_type") != "ui_control_structural_reach_exact_baseline":
        issues.append("baseline registry_type is invalid")
    findings = baseline.get("findings")
    if not isinstance(findings, list) or any(not isinstance(item, Mapping) for item in findings):
        return [*issues, "baseline findings must be a list of mappings"]
    expected = build_baseline(document)
    for key in ("source_reach_sha256", "count", "counts_by_status", "findings_sha256", "findings"):
        if baseline.get(key) != expected.get(key):
            issues.append(f"baseline {key} is stale or tampered")
    return issues


def _baseline_from_git(base_ref: str, path: Path = BASELINE_PATH) -> tuple[Any, str | None]:
    relative = path.relative_to(REPO_ROOT).as_posix()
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


def compare_with_base(current: Mapping[str, Any], previous: Any) -> list[str]:
    if not isinstance(previous, Mapping) or not isinstance(previous.get("findings"), list):
        return ["trusted-base structural reach baseline is invalid"]
    current_rows = {
        str(item.get("instance_id", "")): str(item.get("status", ""))
        for item in current.get("findings", [])
        if isinstance(item, Mapping)
    }
    previous_rows = {
        str(item.get("instance_id", "")): str(item.get("status", ""))
        for item in previous.get("findings", [])
        if isinstance(item, Mapping)
    }
    issues: list[str] = []
    for instance_id in sorted(set(current_rows) - set(previous_rows)):
        issues.append(
            f"new incomplete control instance: {instance_id} ({current_rows[instance_id]})"
        )
    allowed = {
        "partial": {"partial"},
        "orphan": {"orphan", "partial"},
        "wrong_consumer": {"wrong_consumer", "partial"},
    }
    for instance_id in sorted(set(current_rows) & set(previous_rows)):
        old = previous_rows[instance_id]
        new = current_rows[instance_id]
        if new not in allowed.get(old, {old}):
            issues.append(f"structural status regression for {instance_id}: {old} -> {new}")
    return issues


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--report", action="store_true")
    modes.add_argument("--ratchet", action="store_true")
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--bootstrap-baseline", action="store_true")
    modes.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--base-ref")
    parser.add_argument("--reach", type=Path, default=REACH_PATH)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    document = _load_yaml(args.reach)
    inventory = _load_yaml(INVENTORY_PATH)
    classification = _load_yaml(CLASSIFICATION_PATH)
    issues = validate_document(document, inventory, classification)
    if not isinstance(document, Mapping):
        for issue in issues:
            print(f"ERROR: {issue}", file=sys.stderr)
        return 1

    if args.bootstrap_baseline or args.write_baseline:
        if args.bootstrap_baseline and args.baseline.exists():
            print(
                f"ERROR: refusing to overwrite existing baseline: {args.baseline}", file=sys.stderr
            )
            return 1
        if issues:
            for issue in issues:
                print(f"ERROR: {issue}", file=sys.stderr)
            return 1
        args.baseline.write_text(_dump_yaml(build_baseline(document)), encoding="utf-8")
        print(f"wrote {args.baseline.relative_to(REPO_ROOT)}")
        return 0

    baseline = _load_yaml(args.baseline)
    issues.extend(validate_baseline(document, baseline))
    if args.base_ref and isinstance(baseline, Mapping):
        previous, error = _baseline_from_git(args.base_ref, args.baseline)
        if error:
            # The founding change is atomic: neither the gate nor its
            # baseline exists in the trusted base.  Once the gate exists in
            # the base, a missing/unreadable baseline is always fail-closed.
            if _git_path_exists(args.base_ref, GATE_PATH):
                issues.append(f"cannot load trusted-base baseline: {error}")
        else:
            issues.extend(compare_with_base(baseline, previous))

    findings = unresolved_findings(document)
    counts = Counter(item["status"] for item in findings)
    summary = (
        f"UI structural reach: {len(document.get('instance_reach', []))} instances, "
        f"{len(document.get('instance_reach', [])) - len(findings)} complete, "
        f"{len(findings)} incomplete ({', '.join(f'{key}={value}' for key, value in sorted(counts.items()))})."
    )
    if args.check and findings:
        issues.append(f"strict check requires zero incomplete instances; found {len(findings)}")
    if issues:
        for issue in issues:
            print(f"ERROR: {issue}", file=sys.stderr)
        print(summary)
        return 1 if args.ratchet or args.check or not args.report else 0
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
