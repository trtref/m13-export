#!/usr/bin/env python3
"""Rule #47 gate: new capabilities are either atomically public or guarded internal.

The gate validates ``docs/system/CAPABILITY_EXPOSURE_CONTRACTS.yaml``:

* every entry uses the closed kind/audience/status taxonomies;
* an operator-facing capability proves C++ → binding → server → schema →
  UI → E2E closure, plus dedicated UI and E2E tests;
* an internal-only capability gives a non-empty rationale and a fail-closed
  public leak guard (forbidden tokens scanned over explicit public roots);
* every evidence reference is a real ``path:fragment`` pair.

This complements the field-level ``check_param_audience.py`` gate.  It is
strict from day one because its registry has no inherited partial entries.

@req SR-RULE47-CAPABILITY-ATOMIC-001
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

import yaml


ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs" / "system" / "CAPABILITY_EXPOSURE_CONTRACTS.yaml"

VALID_KINDS = {"algorithm", "enum_value", "capability"}
VALID_AUDIENCES = {
    "operator",
    "expert",
    "design_time",
    "internal_only",
    "deprecated",
}
VALID_STATUSES = {"enforced", "deprecated"}
DEFAULT_OPERATOR_LAYERS = (
    "core_cpp",
    "binding",
    "server",
    "schema",
    "ui",
    "e2e",
)
PUBLIC_ROOT_FIELDS = ("binding", "server", "schema", "ui")


def _load_registry(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return {"_parse_error": f"{type(exc).__name__}: {exc}"}
    return payload if isinstance(payload, dict) else {}


def _validate_reference(entry_id: str, field: str, value: Any) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        return [f"[{entry_id}] {field} must be a non-empty path:fragment reference"]
    raw_path, separator, fragment = value.partition(":")
    if not separator or not fragment.strip():
        return [f"[{entry_id}] {field} must include a non-empty :fragment"]
    path = ROOT / raw_path
    if not path.is_file():
        return [f"[{entry_id}] {field} file does not exist: {raw_path!r}"]
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return [f"[{entry_id}] {field} is not a UTF-8 text file: {raw_path!r}"]
    if fragment.strip() not in content:
        return [
            f"[{entry_id}] {field} fragment {fragment.strip()!r} "
            f"is absent from {raw_path!r}"
        ]
    return []


def _validate_reference_list(
    entry_id: str,
    field: str,
    value: Any,
    *,
    require_non_empty: bool = True,
) -> list[str]:
    if not isinstance(value, list) or (require_non_empty and not value):
        return [f"[{entry_id}] {field} must be a non-empty reference list"]
    issues: list[str] = []
    for index, reference in enumerate(value):
        issues.extend(
            _validate_reference(entry_id, f"{field}[{index}]", reference)
        )
    return issues


def _validate_common(entry: dict[str, Any]) -> list[str]:
    entry_id = str(entry.get("id", "<unknown-id>"))
    issues: list[str] = []
    for field in ("id", "kind", "audience", "status", "owner", "rationale"):
        value = entry.get(field)
        if not isinstance(value, str) or not value.strip():
            issues.append(f"[{entry_id}] {field} must be a non-empty string")
    if entry.get("kind") not in VALID_KINDS:
        issues.append(
            f"[{entry_id}] invalid kind {entry.get('kind')!r}; "
            f"expected one of {sorted(VALID_KINDS)}"
        )
    if entry.get("audience") not in VALID_AUDIENCES:
        issues.append(
            f"[{entry_id}] invalid audience {entry.get('audience')!r}; "
            f"expected one of {sorted(VALID_AUDIENCES)}"
        )
    if entry.get("status") not in VALID_STATUSES:
        issues.append(
            f"[{entry_id}] invalid status {entry.get('status')!r}; "
            f"expected one of {sorted(VALID_STATUSES)}"
        )
    rationale = entry.get("rationale")
    if isinstance(rationale, str) and len(rationale.strip()) < 24:
        issues.append(f"[{entry_id}] rationale is too short to justify exposure")
    return issues


def _validate_operator(
    entry: dict[str, Any],
    required_layers: Sequence[str],
) -> list[str]:
    entry_id = str(entry.get("id", "<unknown-id>"))
    issues: list[str] = []
    layers = entry.get("layers")
    if not isinstance(layers, dict):
        return [f"[{entry_id}] operator capability requires a layers mapping"]
    for layer in required_layers:
        issues.extend(
            _validate_reference_list(
                entry_id,
                f"layers.{layer}",
                layers.get(layer),
            )
        )
    if entry.get("atomic_change") is not True:
        issues.append(
            f"[{entry_id}] operator capability must declare atomic_change: true"
        )
    tests = entry.get("tests")
    if not isinstance(tests, dict):
        issues.append(f"[{entry_id}] operator capability requires tests mapping")
    else:
        for kind in ("ui", "e2e"):
            issues.extend(
                _validate_reference_list(
                    entry_id,
                    f"tests.{kind}",
                    tests.get(kind),
                )
            )
    return issues


def _validate_internal(entry: dict[str, Any]) -> list[str]:
    entry_id = str(entry.get("id", "<unknown-id>"))
    issues: list[str] = []
    implementation = entry.get("implementation")
    issues.extend(
        _validate_reference_list(entry_id, "implementation", implementation)
    )
    guard = entry.get("public_leak_guard")
    if not isinstance(guard, dict):
        return issues + [
            f"[{entry_id}] internal_only capability requires public_leak_guard"
        ]
    forbidden_tokens = guard.get("forbidden_tokens")
    roots = guard.get("roots")
    if not isinstance(forbidden_tokens, list) or not forbidden_tokens or not all(
        isinstance(token, str) and token.strip() for token in forbidden_tokens
    ):
        issues.append(
            f"[{entry_id}] public_leak_guard.forbidden_tokens must be non-empty strings"
        )
        forbidden_tokens = []
    if not isinstance(roots, list) or not roots or not all(
        isinstance(root, str) and root.strip() for root in roots
    ):
        issues.append(
            f"[{entry_id}] public_leak_guard.roots must be non-empty repository paths"
        )
        roots = []

    for raw_root in roots:
        public_root = ROOT / raw_root
        if not public_root.exists():
            issues.append(
                f"[{entry_id}] public leak root does not exist: {raw_root!r}"
            )
            continue
        paths = [public_root] if public_root.is_file() else sorted(public_root.rglob("*"))
        for path in paths:
            if not path.is_file() or path.suffix not in {
                ".cpp", ".hpp", ".py", ".ts", ".vue", ".json", ".yaml", ".yml"
            }:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for token in forbidden_tokens:
                if token in content:
                    relative = path.relative_to(ROOT)
                    issues.append(
                        f"[{entry_id}] internal_only token {token!r} leaked into "
                        f"public surface {relative}"
                    )
    layers = entry.get("layers")
    if isinstance(layers, dict):
        leaked_layers = sorted(set(layers).intersection(PUBLIC_ROOT_FIELDS))
        if leaked_layers:
            issues.append(
                f"[{entry_id}] internal_only cannot declare public layers "
                f"{leaked_layers}"
            )
    return issues


def run_audit(registry_path: Path | None = None) -> dict[str, Any]:
    path = registry_path or REGISTRY_PATH
    payload = _load_registry(path)
    issues: list[str] = []
    if "_parse_error" in payload:
        issues.append(f"registry YAML parse failed: {payload['_parse_error']}")
    if payload.get("schema_version") != 1:
        issues.append("schema_version must equal 1")

    taxonomy = payload.get("taxonomy")
    if not isinstance(taxonomy, dict):
        issues.append("taxonomy mapping is required")
    else:
        expected = {
            "kind": VALID_KINDS,
            "audience": VALID_AUDIENCES,
            "status": VALID_STATUSES,
        }
        for field, valid in expected.items():
            values = taxonomy.get(field)
            if not isinstance(values, list) or set(values) != valid:
                issues.append(
                    f"taxonomy.{field} must equal {sorted(valid)}, got {values!r}"
                )

    required_layers = payload.get(
        "required_operator_layers", list(DEFAULT_OPERATOR_LAYERS)
    )
    if (
        not isinstance(required_layers, list)
        or set(required_layers) != set(DEFAULT_OPERATOR_LAYERS)
    ):
        issues.append(
            "required_operator_layers must contain exactly "
            f"{sorted(DEFAULT_OPERATOR_LAYERS)}"
        )
        required_layers = list(DEFAULT_OPERATOR_LAYERS)

    entries = payload.get("entries")
    if not isinstance(entries, list):
        issues.append("entries must be a list")
        entries = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            issues.append("[<unknown-id>] registry entry must be a mapping")
            continue
        entry_id = entry.get("id")
        if isinstance(entry_id, str):
            if entry_id in seen:
                issues.append(f"[{entry_id}] duplicate registry id")
            seen.add(entry_id)
        issues.extend(_validate_common(entry))
        if entry.get("audience") == "operator":
            issues.extend(_validate_operator(entry, required_layers))
        elif entry.get("audience") == "internal_only":
            issues.extend(_validate_internal(entry))

    return {
        "summary": {
            "entries": len(entries),
            "operator": sum(
                entry.get("audience") == "operator"
                for entry in entries
                if isinstance(entry, dict)
            ),
            "internal_only": sum(
                entry.get("audience") == "internal_only"
                for entry in entries
                if isinstance(entry, dict)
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
    mode.add_argument("--json", action="store_true", help="emit JSON and do not fail")
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    args = parser.parse_args(argv)

    result = run_audit(args.registry)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for issue in result["issues"]:
            print(f"F47-CAP: {issue}")
        summary = result["summary"]
        print(
            "Rule #47 atomic capability exposure: "
            f"{summary['entries']} entries, {summary['issues']} issue(s)"
        )
    if args.report or args.json:
        return 0
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
