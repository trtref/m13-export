#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the conservative behavioral-correctness audit for UI controls.

Part 4 targets every control classified as ``simulation`` or
``simulation_and_flight``.  It deliberately separates four claims that are
often collapsed into one:

* a syntactic UI-to-field candidate exists;
* a Rule #99 differential evidence suite exists and executes;
* the field measurably influences an observable; and
* the influence is *correct* (A -> B -> A, direction, magnitude, units,
  frames, and envelope).

Only an exact reviewed contract may establish the last claim.  A passing
legacy Rule #99 file remains ``influence_evidence_only`` because filename or
field-token agreement does not prove the complete operator claim.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML is required (`pip install pyyaml`).", file=sys.stderr)
    raise SystemExit(2)


REPO_ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = REPO_ROOT / "docs/system/UI_CONTROL_INVENTORY.generated.yaml"
CLASSIFICATION_PATH = REPO_ROOT / "docs/system/UI_CONTROL_CLASSIFICATION.generated.yaml"
STRUCTURAL_PATH = REPO_ROOT / "docs/system/UI_CONTROL_STRUCTURAL_REACH.generated.yaml"
INFLUENCE_PATH = REPO_ROOT / "docs/system/INPUT_INFLUENCE_REGISTRY.yaml"
CONTRACTS_PATH = REPO_ROOT / "docs/system/UI_CONTROL_BEHAVIOR_CONTRACTS.yaml"
EVIDENCE_PATH = REPO_ROOT / "docs/system/UI_CONTROL_BEHAVIOR_TEST_EVIDENCE.generated.yaml"
OUTPUT_PATH = REPO_ROOT / "docs/system/UI_CONTROL_BEHAVIORAL_CORRECTNESS.generated.yaml"

TARGET_SCOPES = frozenset({"simulation", "simulation_and_flight"})
INFLUENCE_BINDING_STATUSES = frozenset({"wired", "verified"})
STATUS_VALUES = frozenset(
    {
        "verified_correct",
        "influence_evidence_only",
        "evidence_failed",
        "evidence_unavailable",
        "ambiguous_evidence",
        "contract_incomplete",
        "unverified",
        "wrong_consumer",
    }
)
COMPLETE_STATUSES = frozenset({"verified_correct"})
EXPECTED_DIRECTIONS = frozenset({"increase", "decrease", "changed", "toggled"})
REQUIRED_ASSERTION_TOKENS = frozenset(
    {"ui_to_runtime", "round_trip", "direction", "magnitude", "unit", "frame"}
)
CONTRACT_SUITE_ROLES = frozenset({"ui_wire", "runtime_behavior"})
CONTRACT_ROLE_ASSERTIONS = {
    "ui_wire": frozenset({"ui_to_runtime"}),
    "runtime_behavior": frozenset(
        {"round_trip", "direction", "magnitude", "unit", "frame"}
    ),
}
REQUIRED_BINDING_COMMON_FIELDS = frozenset(
    {"definition_id", "reviewed_in_session", "rationale"}
)


def _load_yaml(path: Path, *, required: bool = True) -> Any:
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=loader)
    except FileNotFoundError as exc:
        if required:
            raise ValueError(f"required registry missing: {path}") from exc
        return None
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML in {path}: {exc}") from exc


def _dump_yaml(document: Mapping[str, Any]) -> str:
    dumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)
    return yaml.dump(
        document,
        Dumper=dumper,
        sort_keys=False,
        allow_unicode=True,
        width=120,
    )


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _stable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _stable(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_stable(item) for item in value]
    return value


def _semantic_sha(document: Mapping[str, Any], omitted: Iterable[str] = ()) -> str:
    excluded = set(omitted)
    payload = {key: value for key, value in document.items() if key not in excluded}
    encoded = json.dumps(_stable(payload), ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return _sha256_bytes(encoded)


def _file_sha(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _normalise(value: Any) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value or "")).lower()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def _field_segments(field: str) -> list[str]:
    result: list[str] = []
    for part in re.split(r"::|\.|/", field):
        token = _normalise(re.sub(r"[\[(].*", "", part))
        if token:
            result.append(token)
    return result


def _trigger_text(definition: Mapping[str, Any]) -> str:
    expressions = [
        str(item.get("expression", ""))
        for item in [
            *definition.get("models", []),
            *definition.get("events", []),
        ]
        if isinstance(item, Mapping)
    ]
    return _normalise(" ".join(expressions))


def _entry_match_reasons(
    definition: Mapping[str, Any],
    classification: Mapping[str, Any],
    entry: Mapping[str, Any],
) -> list[str]:
    segments = _field_segments(str(entry.get("field", "")))
    if not segments:
        return []
    trigger = f"_{_trigger_text(definition)}_"
    semantic = _normalise(classification.get("semantic_key", ""))
    selector = _normalise(definition.get("selector", {}).get("value", ""))
    reasons: list[str] = []
    leaf = segments[-1]
    if len(leaf) >= 3 and f"_{leaf}_" in trigger:
        reasons.append("trigger_contains_exact_field_leaf")
    for count in range(min(4, len(segments)), 0, -1):
        suffix = "_".join(segments[-count:])
        if len(suffix) < 4:
            continue
        if semantic == suffix or semantic.endswith(f"_{suffix}"):
            reasons.append(f"semantic_key_matches_field_suffix_{count}")
            break
        if selector == suffix or selector.endswith(f"_{suffix}"):
            reasons.append(f"selector_matches_field_suffix_{count}")
            break
    return sorted(set(reasons))


def _candidate_entries(
    definition: Mapping[str, Any],
    classification: Mapping[str, Any],
    influence_entries: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for entry in influence_entries:
        if entry.get("status") not in INFLUENCE_BINDING_STATUSES:
            continue
        reasons = _entry_match_reasons(definition, classification, entry)
        if not reasons:
            continue
        candidates.append(_candidate_payload(entry, reasons))
    return sorted(candidates, key=lambda item: item["id"])


def _candidate_payload(
    entry: Mapping[str, Any], match_reasons: Sequence[str]
) -> dict[str, Any]:
    return {
        "id": str(entry.get("id", "")),
        "field": str(entry.get("field", "")),
        "test_path": str(entry.get("test_path", "")),
        "baseline_value": entry.get("baseline_value"),
        "perturbed_value": entry.get("perturbed_value"),
        "observable_kpi": str(entry.get("observable_kpi", "")),
        "expected_delta_threshold": entry.get("expected_delta_threshold"),
        "match_reasons": sorted(set(match_reasons)),
    }


def _reviewed_rows_by_definition(
    registry: Mapping[str, Any], section: str
) -> tuple[dict[str, Mapping[str, Any]], list[str]]:
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    rows = registry.get(section, [])
    if not isinstance(rows, list):
        return {}, [f"{section}_must_be_a_list"]
    for row in rows:
        if not isinstance(row, Mapping):
            return {}, [f"{section}_row_must_be_a_mapping"]
        grouped[str(row.get("definition_id", ""))].append(row)
    duplicates = sorted(
        f"duplicate_{section}_definition:{definition_id}"
        for definition_id, values in grouped.items()
        if not definition_id or len(values) != 1
    )
    return (
        {
            definition_id: values[0]
            for definition_id, values in grouped.items()
            if definition_id and len(values) == 1
        },
        duplicates,
    )


def _reviewed_candidate_selection(
    candidates: Sequence[Mapping[str, Any]],
    binding: Mapping[str, Any] | None,
    contract: Mapping[str, Any] | None,
    influence_by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[list[Mapping[str, Any]], str | None, list[str]]:
    """Resolve an exact UI-to-influence binding without overstating correctness."""

    candidate_by_id = {str(row.get("id", "")): row for row in candidates}
    issues: list[str] = []
    binding_candidates: list[Mapping[str, Any]] = []
    if binding is not None:
        missing = sorted(REQUIRED_BINDING_COMMON_FIELDS - set(binding))
        if missing:
            issues.append(f"missing_binding_fields:{','.join(missing)}")
        for key in sorted(REQUIRED_BINDING_COMMON_FIELDS):
            if key in binding and (
                not isinstance(binding.get(key), str) or not str(binding.get(key, "")).strip()
            ):
                issues.append(f"empty_binding_field:{key}")
        has_single = "influence_entry_id" in binding or "field" in binding
        has_family = "influence_entry_ids" in binding or "fields" in binding
        pairs: list[tuple[str, str]] = []
        if has_single == has_family:
            issues.append("binding_requires_exactly_one_single_or_family_selector")
        elif has_single:
            influence_id = binding.get("influence_entry_id")
            field = binding.get("field")
            if not isinstance(influence_id, str) or not influence_id.strip():
                issues.append("empty_binding_field:influence_entry_id")
            if not isinstance(field, str) or not field.strip():
                issues.append("empty_binding_field:field")
            if isinstance(influence_id, str) and isinstance(field, str):
                pairs.append((influence_id, field))
        else:
            influence_ids = binding.get("influence_entry_ids")
            fields = binding.get("fields")
            if (
                not isinstance(influence_ids, list)
                or not influence_ids
                or any(not isinstance(value, str) or not value.strip() for value in influence_ids)
            ):
                issues.append("binding_influence_entry_ids_must_be_nonempty_strings")
            if (
                not isinstance(fields, list)
                or not fields
                or any(not isinstance(value, str) or not value.strip() for value in fields)
            ):
                issues.append("binding_fields_must_be_nonempty_strings")
            if isinstance(influence_ids, list) and isinstance(fields, list):
                if len(influence_ids) != len(fields):
                    issues.append("binding_family_id_field_count_mismatch")
                else:
                    pairs.extend(zip(influence_ids, fields))
            if len({influence_id for influence_id, _ in pairs}) != len(pairs):
                issues.append("binding_family_contains_duplicate_influence_entry")
        for influence_id, field in pairs:
            influence_entry = influence_by_id.get(influence_id)
            if (
                influence_entry is None
                or influence_entry.get("status") not in INFLUENCE_BINDING_STATUSES
            ):
                issues.append(f"binding_influence_entry_missing_or_not_wired:{influence_id}")
                continue
            if field != str(influence_entry.get("field", "")):
                issues.append(f"binding_field_differs_from_influence_entry:{influence_id}")
                continue
            binding_candidates.append(
                candidate_by_id.get(influence_id)
                or _candidate_payload(influence_entry, ["reviewed_binding_exact_entry"])
            )
        if issues:
            return [], None, sorted(set(issues))

    contract_candidate: Mapping[str, Any] | None = None
    if contract is not None and isinstance(contract.get("reviewed_in_session"), str):
        contract_id = str(contract.get("influence_entry_id", ""))
        contract_entry = influence_by_id.get(contract_id)
        contract_candidate = candidate_by_id.get(contract_id)
        if (
            contract_candidate is None
            and contract_entry is not None
            and contract_entry.get("status") in INFLUENCE_BINDING_STATUSES
        ):
            contract_candidate = _candidate_payload(
                contract_entry, ["reviewed_contract_exact_entry"]
            )
        if contract_candidate is not None and str(contract.get("field", "")) != str(
            contract_candidate.get("field", "")
        ):
            contract_candidate = None
    if binding_candidates:
        if contract_candidate is not None and contract_candidate.get("id") not in {
            candidate.get("id") for candidate in binding_candidates
        }:
            return [], None, ["binding_contract_influence_conflict"]
        return binding_candidates, "reviewed_binding", []
    if contract_candidate is not None:
        return [contract_candidate], "reviewed_contract", []
    if len(candidates) == 1:
        return [candidates[0]], "syntactic_unique", []
    return [], None, []


def _source_registries(
    inventory: Mapping[str, Any],
    classification: Mapping[str, Any],
    structural: Mapping[str, Any],
    influence: Mapping[str, Any],
    contracts: Mapping[str, Any],
    evidence: Mapping[str, Any] | None,
) -> dict[str, Any]:
    return {
        "inventory_sha256": inventory.get("inventory_sha256"),
        "classification_sha256": classification.get("classification_sha256"),
        "structural_reach_sha256": structural.get("reach_sha256"),
        "input_influence_sha256": _semantic_sha(influence),
        "behavior_contracts_sha256": _semantic_sha(contracts),
        "test_evidence_sha256": (
            evidence.get("evidence_sha256") if isinstance(evidence, Mapping) else None
        ),
    }


def _suite_kind(test_path: str) -> str:
    if test_path.endswith(".py"):
        return "pytest"
    if test_path.endswith(".cpp"):
        return "gtest"
    if test_path.startswith("web/") and re.search(r"\.(?:spec|test)\.[cm]?[jt]sx?$", test_path):
        return "vitest"
    return "unsupported"


def _suite_binary(test_path: str) -> Path:
    return REPO_ROOT / "core_cpp/build/tests" / Path(test_path).stem


def _suite_command(test_path: str) -> list[str] | None:
    kind = _suite_kind(test_path)
    if kind == "pytest":
        # Persist a host-independent command in the evidence document.  The
        # current interpreter is substituted only at execution time below.
        return ["python3", "-m", "pytest", test_path, "-q", "--tb=no"]
    if kind == "gtest":
        binary = _suite_binary(test_path).relative_to(REPO_ROOT).as_posix()
        return [binary, "--gtest_color=no"]
    if kind == "vitest":
        relative = Path(test_path).relative_to("web").as_posix()
        return ["npm", "run", "test", "--", relative]
    return None


def _contract_suite_specs(contract: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    suites = contract.get("test_suites")
    if isinstance(suites, list):
        return [suite for suite in suites if isinstance(suite, Mapping)]
    if any(key in contract for key in ("test_path", "test_selector", "assertion_tokens")):
        return [
            {
                "role": "combined",
                "test_path": contract.get("test_path"),
                "test_selector": contract.get("test_selector"),
                "assertion_tokens": contract.get("assertion_tokens"),
            }
        ]
    return []


def _contract_test_paths(contract: Mapping[str, Any] | None) -> set[str]:
    if not isinstance(contract, Mapping):
        return set()
    return {
        str(suite.get("test_path", ""))
        for suite in _contract_suite_specs(contract)
        if isinstance(suite.get("test_path"), str) and str(suite["test_path"]).strip()
    }


def discover_evidence_suites(
    inventory: Mapping[str, Any],
    classification: Mapping[str, Any],
    influence: Mapping[str, Any],
    contracts: Mapping[str, Any] | None = None,
) -> list[str]:
    class_by_id = {
        str(row.get("definition_id", "")): row
        for row in classification.get("definition_classifications", [])
        if isinstance(row, Mapping)
    }
    entries = [row for row in influence.get("entries", []) if isinstance(row, Mapping)]
    influence_by_id = {str(row.get("id", "")): row for row in entries}
    contract_registry = contracts or {}
    binding_by_id, _ = _reviewed_rows_by_definition(contract_registry, "bindings")
    contract_by_id, _ = _reviewed_rows_by_definition(contract_registry, "contracts")
    paths: set[str] = set()
    for definition in inventory.get("definitions", []):
        if not isinstance(definition, Mapping):
            continue
        classified = class_by_id.get(str(definition.get("id", "")), {})
        if classified.get("effect_scope") not in TARGET_SCOPES:
            continue
        candidates = _candidate_entries(definition, classified, entries)
        definition_id = str(definition.get("id", ""))
        selected, _, issues = _reviewed_candidate_selection(
            candidates,
            binding_by_id.get(definition_id),
            contract_by_id.get(definition_id),
            influence_by_id,
        )
        if not issues:
            paths.update(
                str(candidate["test_path"])
                for candidate in selected
                if candidate.get("test_path")
            )
            paths.update(_contract_test_paths(contract_by_id.get(definition_id)))
    return sorted(paths)


def _parse_count(pattern: str, output: str) -> int:
    matches = re.findall(pattern, output, re.IGNORECASE)
    return int(matches[-1]) if matches else 0


def _run_suite(test_path: str) -> dict[str, Any]:
    source = REPO_ROOT / test_path
    command = _suite_command(test_path)
    row: dict[str, Any] = {
        "test_path": test_path,
        "kind": _suite_kind(test_path),
        "source_sha256": _file_sha(source) if source.is_file() else None,
        "command": command or [],
    }
    if row["kind"] == "vitest":
        row["working_directory"] = "web"
    if not source.is_file():
        return {
            **row,
            "status": "unavailable",
            "exit_code": None,
            "tests": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "skipped": 0,
            "failure_ids": ["evidence_source_missing"],
        }
    if command is None or (row["kind"] == "gtest" and not (REPO_ROOT / command[0]).is_file()):
        return {
            **row,
            "status": "unavailable",
            "exit_code": None,
            "tests": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "skipped": 0,
            "failure_ids": ["evidence_runner_missing"],
        }
    env = os.environ.copy()
    env.setdefault("JIHAD_AUTH_SECRET", "ui-behavior-audit-local-secret-32-bytes-minimum")
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    try:
        execution_command = list(command)
        if row["kind"] == "pytest":
            execution_command[0] = sys.executable
        working_directory = REPO_ROOT / "web" if row["kind"] == "vitest" else REPO_ROOT
        result = subprocess.run(
            execution_command,
            cwd=working_directory,
            capture_output=True,
            text=True,
            timeout=900,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            **row,
            "status": "unavailable",
            "exit_code": None,
            "tests": 0,
            "passed": 0,
            "failed": 0,
            "errors": 1,
            "skipped": 0,
            "failure_ids": [type(exc).__name__],
        }
    output = f"{result.stdout}\n{result.stderr}"
    failure_ids = sorted(
        set(re.findall(r"^(?:FAILED|ERROR|FAIL)\s+([^\s]+)", output, re.MULTILINE))
    )
    if row["kind"] in {"pytest", "vitest"}:
        passed = _parse_count(r"(\d+)\s+passed", output)
        failed = _parse_count(r"(\d+)\s+failed", output)
        errors = _parse_count(r"(\d+)\s+errors?", output)
        skipped = _parse_count(r"(\d+)\s+skipped", output)
        tests = passed + failed + errors + skipped
    else:
        passed = _parse_count(r"\[\s*PASSED\s*\]\s+(\d+)\s+tests?", output)
        failed = _parse_count(r"\[\s*FAILED\s*\]\s+(\d+)\s+tests?", output)
        errors = 0
        skipped = _parse_count(r"\[\s*SKIPPED\s*\]\s+(\d+)\s+tests?", output)
        tests = passed + failed + skipped
    return {
        **row,
        "status": "passed" if result.returncode == 0 else "failed",
        "exit_code": result.returncode,
        "tests": tests,
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
        "failure_ids": failure_ids,
    }


def run_evidence(
    inventory: Mapping[str, Any],
    classification: Mapping[str, Any],
    influence: Mapping[str, Any],
    contracts: Mapping[str, Any],
    *,
    workers: int = 4,
    evidence_kind: str = "all",
) -> dict[str, Any]:
    paths = discover_evidence_suites(inventory, classification, influence, contracts)
    if evidence_kind != "all":
        paths = [path for path in paths if _suite_kind(path) == evidence_kind]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        suites = list(pool.map(_run_suite, paths))
    suites = sorted(suites, key=lambda row: row["test_path"])
    status_counts = Counter(row["status"] for row in suites)
    totals = {
        key: sum(int(row.get(key, 0) or 0) for row in suites)
        for key in ("tests", "passed", "failed", "errors", "skipped")
    }
    document: dict[str, Any] = {
        "schema_version": 1,
        "registry_type": "generated_ui_control_behavior_test_evidence",
        "generator": "tools/build_ui_control_behavioral_correctness.py --run-evidence",
        "semantics": {
            "suite_pass_is_not_full_correctness": True,
            "known_failures_are_preserved_not_hidden": True,
            "execution_is_source_hash_bound": True,
        },
        "source_registries": {
            "inventory_sha256": inventory.get("inventory_sha256"),
            "classification_sha256": classification.get("classification_sha256"),
            "input_influence_sha256": _semantic_sha(influence),
            "behavior_contracts_sha256": _semantic_sha(contracts),
        },
        "summary": {
            "suites": len(suites),
            "suites_by_status": dict(sorted(status_counts.items())),
            **totals,
        },
        "suites": suites,
    }
    document["evidence_sha256"] = _semantic_sha(document, {"evidence_sha256"})
    return document


def _contract_issues(
    contract: Mapping[str, Any],
    candidate: Mapping[str, Any] | None,
    influence_by_id: Mapping[str, Mapping[str, Any]],
    suite_by_path: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    issues: list[str] = []
    required = {
        "definition_id",
        "field",
        "influence_entry_id",
        "baseline_value",
        "perturbed_value",
        "reset_value",
        "observable",
        "expected_direction",
        "expected_min_delta",
        "expected_max_delta",
        "input_unit",
        "input_frame",
        "observable_unit",
        "observable_frame",
        "envelope",
        "reviewed_in_session",
    }
    missing = sorted(required - set(contract))
    if missing:
        issues.append(f"missing_contract_fields:{','.join(missing)}")
        return issues
    influence_entry = influence_by_id.get(str(contract.get("influence_entry_id", "")))
    if influence_entry is None or influence_entry.get("status") not in INFLUENCE_BINDING_STATUSES:
        issues.append("influence_entry_missing_or_not_wired")
    elif str(contract.get("field")) != str(influence_entry.get("field")):
        issues.append("contract_field_differs_from_influence_entry")
    if candidate is None or candidate.get("id") != contract.get("influence_entry_id"):
        issues.append("reviewed_contract_lacks_unique_ui_field_candidate")
    if contract.get("baseline_value") != contract.get("reset_value"):
        issues.append("reset_value_does_not_restore_baseline")
    if contract.get("baseline_value") == contract.get("perturbed_value"):
        issues.append("baseline_equals_perturbed")
    if contract.get("expected_direction") not in EXPECTED_DIRECTIONS:
        issues.append("invalid_expected_direction")
    minimum = contract.get("expected_min_delta")
    maximum = contract.get("expected_max_delta")
    if not isinstance(minimum, (int, float)) or isinstance(minimum, bool) or minimum <= 0:
        issues.append("expected_min_delta_not_positive")
    if maximum is not None and (
        not isinstance(maximum, (int, float))
        or isinstance(maximum, bool)
        or (isinstance(minimum, (int, float)) and maximum < minimum)
    ):
        issues.append("expected_max_delta_invalid")
    for key in (
        "observable",
        "input_unit",
        "input_frame",
        "observable_unit",
        "observable_frame",
        "envelope",
        "reviewed_in_session",
    ):
        if not isinstance(contract.get(key), str) or not contract[key].strip():
            issues.append(f"empty_contract_field:{key}")

    raw_suites = contract.get("test_suites")
    if raw_suites is not None and (
        not isinstance(raw_suites, list)
        or not raw_suites
        or any(not isinstance(suite, Mapping) for suite in raw_suites)
    ):
        issues.append("test_suites_must_be_nonempty_mappings")
        contract_suites: list[Mapping[str, Any]] = []
    else:
        contract_suites = _contract_suite_specs(contract)
    if not contract_suites:
        issues.append("contract_requires_evidence_suite")
        return sorted(set(issues))

    roles = [str(suite.get("role", "")) for suite in contract_suites]
    is_multi_suite = raw_suites is not None
    if is_multi_suite:
        if set(roles) != CONTRACT_SUITE_ROLES or len(roles) != len(CONTRACT_SUITE_ROLES):
            issues.append("test_suites_require_exact_ui_wire_and_runtime_behavior_roles")
    elif roles != ["combined"]:
        issues.append("legacy_contract_suite_role_invalid")

    selectors: set[tuple[str, str]] = set()
    aggregate_assertions: set[str] = set()
    for suite_spec in contract_suites:
        role = str(suite_spec.get("role", ""))
        test_path = suite_spec.get("test_path")
        selector = suite_spec.get("test_selector")
        assertions = suite_spec.get("assertion_tokens")
        if not isinstance(test_path, str) or not test_path.strip():
            issues.append(f"empty_contract_suite_test_path:{role or 'unknown'}")
            continue
        if not isinstance(selector, str) or not selector.strip():
            issues.append(f"empty_contract_suite_test_selector:{role or 'unknown'}")
        elif (test_path, selector) in selectors:
            issues.append("duplicate_contract_suite_selector")
        else:
            selectors.add((test_path, selector))
        if not isinstance(assertions, Mapping):
            issues.append(f"assertion_tokens_not_mapping:{role or 'unknown'}")
            assertions = {}
        assertion_keys = {str(key) for key in assertions}
        aggregate_assertions.update(assertion_keys)
        required_for_role = CONTRACT_ROLE_ASSERTIONS.get(role, frozenset())
        missing_for_role = sorted(required_for_role - assertion_keys)
        if missing_for_role:
            issues.append(
                f"missing_role_assertion_tokens:{role}:{','.join(missing_for_role)}"
            )

        test_source = REPO_ROOT / test_path
        source_text = test_source.read_text(encoding="utf-8") if test_source.is_file() else ""
        for raw_key, token in sorted(assertions.items(), key=lambda item: str(item[0])):
            key = str(raw_key)
            if key not in REQUIRED_ASSERTION_TOKENS:
                issues.append(f"unknown_assertion_token:{key}")
            if not isinstance(token, str) or not token.strip():
                issues.append(f"empty_assertion_token:{key}")
            elif token not in source_text:
                issues.append(f"assertion_token_not_in_test:{key}")
        if isinstance(selector, str) and selector.strip() and selector not in source_text:
            issues.append(f"test_selector_not_in_test_source:{role or 'unknown'}")
        evidence_suite = suite_by_path.get(test_path)
        if evidence_suite is None or evidence_suite.get("status") != "passed":
            issues.append(f"contract_evidence_suite_not_passed:{role or 'unknown'}")

    missing_assertions = sorted(REQUIRED_ASSERTION_TOKENS - aggregate_assertions)
    if missing_assertions:
        issues.append(f"missing_assertion_tokens:{','.join(missing_assertions)}")
    return sorted(set(issues))


def _compact_definition_evidence(
    suites: Sequence[Mapping[str, Any]], all_passed: bool
) -> Mapping[str, Any] | None:
    compact = [
        {
            "test_path": suite.get("test_path"),
            "kind": suite.get("kind"),
            "status": suite.get("status"),
            "tests": suite.get("tests"),
            "passed": suite.get("passed"),
            "failed": suite.get("failed"),
            "errors": suite.get("errors"),
            "failure_ids": suite.get("failure_ids", []),
        }
        for suite in sorted(suites, key=lambda row: str(row.get("test_path", "")))
    ]
    if not compact:
        return None
    if len(compact) == 1:
        return compact[0]
    return {"all_passed": all_passed, "suites": compact}


def build_document(
    inventory: Mapping[str, Any],
    classification: Mapping[str, Any],
    structural: Mapping[str, Any],
    influence: Mapping[str, Any],
    contracts: Mapping[str, Any],
    evidence: Mapping[str, Any] | None,
) -> dict[str, Any]:
    class_by_id = {
        str(row.get("definition_id", "")): row
        for row in classification.get("definition_classifications", [])
        if isinstance(row, Mapping)
    }
    structural_by_id = {
        str(row.get("definition_id", "")): row
        for row in structural.get("definition_reach", [])
        if isinstance(row, Mapping)
    }
    influence_entries = [row for row in influence.get("entries", []) if isinstance(row, Mapping)]
    influence_by_id = {str(row.get("id", "")): row for row in influence_entries}
    binding_by_id, binding_registry_errors = _reviewed_rows_by_definition(
        contracts, "bindings"
    )
    contract_by_id, contract_registry_errors = _reviewed_rows_by_definition(
        contracts, "contracts"
    )
    suite_by_path = {
        str(row.get("test_path", "")): row
        for row in (evidence or {}).get("suites", [])
        if isinstance(row, Mapping)
    }

    definition_rows: list[dict[str, Any]] = []
    definition_status: dict[str, str] = {}
    definition_scope: dict[str, str] = {}
    errors: list[str] = [*binding_registry_errors, *contract_registry_errors]
    target_definition_ids: set[str] = set()
    for definition in inventory.get("definitions", []):
        if not isinstance(definition, Mapping):
            continue
        definition_id = str(definition.get("id", ""))
        classified = class_by_id.get(definition_id)
        if not isinstance(classified, Mapping):
            errors.append(f"classification_missing:{definition_id}")
            continue
        scope = str(classified.get("effect_scope", ""))
        if scope not in TARGET_SCOPES:
            continue
        target_definition_ids.add(definition_id)
        structural_row = structural_by_id.get(definition_id, {})
        candidates = _candidate_entries(definition, classified, influence_entries)
        binding = binding_by_id.get(definition_id)
        contract = contract_by_id.get(definition_id)
        selected_candidates, selection_source, binding_issues = _reviewed_candidate_selection(
            candidates, binding, contract, influence_by_id
        )
        selected_candidate = (
            selected_candidates[0] if len(selected_candidates) == 1 else None
        )
        errors.extend(
            f"invalid_reviewed_binding:{definition_id}:{issue}" for issue in binding_issues
        )
        selected_test_paths = sorted(
            {
                str(candidate.get("test_path", ""))
                for candidate in selected_candidates
                if candidate.get("test_path")
            }
            | _contract_test_paths(contract)
        )
        suites = [suite_by_path.get(test_path) for test_path in selected_test_paths]
        available_suites = [suite for suite in suites if isinstance(suite, Mapping)]
        all_suites_present = len(available_suites) == len(selected_test_paths)
        suites_passed = bool(selected_test_paths) and all_suites_present and all(
            suite.get("status") == "passed" for suite in available_suites
        )
        suites_failed = any(
            suite.get("status") == "failed" for suite in available_suites
        )
        suites_unavailable = (
            bool(selected_test_paths)
            and (
                not all_suites_present
                or any(suite.get("status") == "unavailable" for suite in available_suites)
            )
        )
        reason_codes: list[str] = []
        contract_issues: list[str] = []
        if structural_row.get("status") == "wrong_consumer":
            status = "wrong_consumer"
            reason_codes.append("structural_audit_identified_wrong_consumer")
        elif contract is not None:
            contract_issues = _contract_issues(
                contract, selected_candidate, influence_by_id, suite_by_path
            )
            if structural_row.get("status") != "wired":
                contract_issues.append("structural_reach_not_complete")
                contract_issues = sorted(set(contract_issues))
            if suites_failed:
                status = "evidence_failed"
                reason_codes.append("reviewed_contract_evidence_suite_failed")
            elif contract_issues:
                status = "contract_incomplete"
                reason_codes.extend(contract_issues)
            else:
                status = "verified_correct"
                reason_codes.append("reviewed_full_correctness_contract_passed")
        elif binding_issues or (len(candidates) > 1 and not selected_candidates):
            status = "ambiguous_evidence"
            reason_codes.extend(binding_issues or ["multiple_syntactic_influence_candidates"])
        elif not selected_candidates:
            status = "unverified"
            reason_codes.append("no_exact_behavioral_contract_or_unique_candidate")
        elif suites_unavailable or not selected_test_paths:
            status = "evidence_unavailable"
            reason_codes.append("registered_evidence_not_executable")
        elif suites_failed:
            status = "evidence_failed"
            reason_codes.append("registered_evidence_suite_failed")
        else:
            status = "influence_evidence_only"
            reason_codes.extend(
                [
                    "registered_differential_suite_passed",
                    "missing_reviewed_a_b_a_direction_units_frames_contract",
                ]
            )
        if selection_source in {"reviewed_binding", "reviewed_contract"}:
            reason_codes.append("reviewed_ui_field_binding_selected")
        dimensions = {
            "unique_ui_field_candidate": bool(selected_candidates),
            "structural_reach_complete": structural_row.get("status") == "wired",
            "differential_test_registered": bool(selected_test_paths),
            "differential_suite_passed": suites_passed,
            "baseline_perturbed_distinct": bool(
                selected_candidates
                and all(
                    candidate.get("baseline_value") != candidate.get("perturbed_value")
                    for candidate in selected_candidates
                )
            ),
            "round_trip_a_b_a_proven": status == "verified_correct",
            "direction_proven": status == "verified_correct",
            "magnitude_and_tolerance_proven": status == "verified_correct",
            "units_proven": status == "verified_correct",
            "frames_proven_or_explicitly_not_applicable": status == "verified_correct",
            "envelope_regime_proven": status == "verified_correct",
        }
        binding_document: dict[str, Any] = {
            "candidate_count": len(candidates),
            "unique_candidate": selected_candidate,
            "candidates": candidates,
            "boundary": "syntactic_candidate_not_ui_runtime_proof",
        }
        if len(selected_candidates) > 1:
            binding_document["selected_candidates"] = selected_candidates
        if selection_source in {"reviewed_binding", "reviewed_contract"}:
            binding_document["selection_source"] = selection_source
        if binding is not None:
            binding_document["reviewed_binding"] = binding
        if binding_issues:
            binding_document["issues"] = binding_issues
        row = {
            "definition_id": definition_id,
            "source": str(definition.get("source", "")),
            "line": definition.get("line"),
            "kind": str(definition.get("kind", "")),
            "effect_scope": scope,
            "semantic_key": str(classified.get("semantic_key", "")),
            "structural_status": str(structural_row.get("status", "missing")),
            "binding": binding_document,
            "contract": {
                "present": contract is not None,
                "issues": contract_issues,
            },
            "evidence": _compact_definition_evidence(available_suites, suites_passed),
            "correctness_dimensions": dimensions,
            "status": status,
            "reason_codes": sorted(set(reason_codes)),
            "verification_boundary": (
                "full_behavioral_correctness"
                if status == "verified_correct"
                else "not_full_behavioral_correctness"
            ),
        }
        definition_rows.append(row)
        definition_status[definition_id] = status
        definition_scope[definition_id] = scope

    for definition_id in sorted(set(binding_by_id) - target_definition_ids):
        errors.append(f"binding_definition_is_not_in_target_scope:{definition_id}")
    for definition_id in sorted(set(contract_by_id) - target_definition_ids):
        errors.append(f"contract_definition_is_not_in_target_scope:{definition_id}")

    instance_rows: list[dict[str, Any]] = []
    for instance in inventory.get("instances", []):
        if not isinstance(instance, Mapping):
            continue
        definition_id = str(instance.get("definition_id", ""))
        if definition_id not in definition_status:
            continue
        instance_rows.append(
            {
                "instance_id": str(instance.get("id", "")),
                "definition_id": definition_id,
                "route_context": str(instance.get("route_context", "")),
                "dynamic_family": instance.get("dynamic_family"),
                "effect_scope": definition_scope[definition_id],
                "status": definition_status[definition_id],
            }
        )

    definition_rows.sort(key=lambda row: row["definition_id"])
    instance_rows.sort(key=lambda row: row["instance_id"])
    definition_counts = Counter(row["status"] for row in definition_rows)
    instance_counts = Counter(row["status"] for row in instance_rows)
    scope_status = Counter((row["effect_scope"], row["status"]) for row in instance_rows)
    scope_status_map: dict[str, dict[str, int]] = defaultdict(dict)
    for (scope, status), count in sorted(scope_status.items()):
        scope_status_map[scope][status] = count
    suite_counts = Counter(
        str(row.get("status", ""))
        for row in (evidence or {}).get("suites", [])
        if isinstance(row, Mapping)
    )
    document: dict[str, Any] = {
        "schema_version": 1,
        "registry_type": "generated_ui_control_behavioral_correctness",
        "generator": "tools/build_ui_control_behavioral_correctness.py",
        "source_registries": _source_registries(
            inventory, classification, structural, influence, contracts, evidence
        ),
        "taxonomy": {
            "status": sorted(STATUS_VALUES),
            "complete_status": sorted(COMPLETE_STATUSES),
            "target_scopes": sorted(TARGET_SCOPES),
        },
        "semantics": {
            "passing_influence_test_is_not_correctness": True,
            "full_correctness_requires_reviewed_contract": True,
            "required_claim": "exact UI binding + A->B->A + direction + magnitude/tolerance + units + frames + envelope",
            "simulation_result_is_not_board_or_hil_evidence": True,
            "known_test_failures_are_findings_not_suppressed": True,
        },
        "summary": {
            "target_definitions": len(definition_rows),
            "target_instances": len(instance_rows),
            "definitions_by_status": dict(sorted(definition_counts.items())),
            "instances_by_status": dict(sorted(instance_counts.items())),
            "instances_by_scope_and_status": dict(sorted(scope_status_map.items())),
            "verified_correct_instances": sum(
                count for status, count in instance_counts.items() if status in COMPLETE_STATUSES
            ),
            "not_verified_correct_instances": sum(
                count
                for status, count in instance_counts.items()
                if status not in COMPLETE_STATUSES
            ),
            "unique_candidate_definitions": sum(
                row["binding"]["unique_candidate"] is not None
                or bool(row["binding"].get("selected_candidates"))
                for row in definition_rows
            ),
            "ambiguous_candidate_definitions": sum(
                row["status"] == "ambiguous_evidence" for row in definition_rows
            ),
            "syntactically_ambiguous_candidate_definitions": sum(
                row["binding"]["candidate_count"] > 1 for row in definition_rows
            ),
            "evidence_suites_by_status": dict(sorted(suite_counts.items())),
            "evidence_test_totals": {
                key: int((evidence or {}).get("summary", {}).get(key, 0) or 0)
                for key in ("tests", "passed", "failed", "errors", "skipped")
            },
            "errors": len(errors),
        },
        "errors": sorted(errors),
        "definition_correctness": definition_rows,
        "instance_correctness": instance_rows,
    }
    document["correctness_sha256"] = _semantic_sha(document, {"correctness_sha256"})
    return document


def _load_inputs() -> tuple[
    Mapping[str, Any],
    Mapping[str, Any],
    Mapping[str, Any],
    Mapping[str, Any],
    Mapping[str, Any],
    Mapping[str, Any] | None,
]:
    inventory = _load_yaml(INVENTORY_PATH)
    classification = _load_yaml(CLASSIFICATION_PATH)
    structural = _load_yaml(STRUCTURAL_PATH)
    influence = _load_yaml(INFLUENCE_PATH)
    contracts = _load_yaml(CONTRACTS_PATH)
    evidence = _load_yaml(EVIDENCE_PATH, required=False)
    for name, value in (
        ("inventory", inventory),
        ("classification", classification),
        ("structural reach", structural),
        ("input influence", influence),
        ("behavior contracts", contracts),
    ):
        if not isinstance(value, Mapping):
            raise ValueError(f"{name} must be a YAML mapping")
    if evidence is not None and not isinstance(evidence, Mapping):
        raise ValueError("behavior evidence must be a YAML mapping")
    return inventory, classification, structural, influence, contracts, evidence


def _evidence_suites_for_kind(
    document: Mapping[str, Any], evidence_kind: str
) -> list[Mapping[str, Any]]:
    return [
        row
        for row in document.get("suites", [])
        if isinstance(row, Mapping) and (evidence_kind == "all" or row.get("kind") == evidence_kind)
    ]


def _print_report(document: Mapping[str, Any]) -> None:
    summary = document["summary"]
    statuses = ", ".join(f"{key}={value}" for key, value in summary["instances_by_status"].items())
    totals = summary["evidence_test_totals"]
    print(
        "UI behavioral correctness: "
        f"{summary['target_instances']} target instances; "
        f"{summary['verified_correct_instances']} verified correct, "
        f"{summary['not_verified_correct_instances']} not fully verified."
    )
    print(f"Statuses: {statuses}")
    print(
        "Evidence execution: "
        f"{totals['passed']} passed, {totals['failed']} failed, "
        f"{totals['errors']} errors, {totals['skipped']} skipped."
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--write", action="store_true", help="write generated audit")
    actions.add_argument("--check", action="store_true", help="check generated audit")
    actions.add_argument("--report", action="store_true", help="print summary")
    actions.add_argument("--json", action="store_true", help="print JSON audit")
    actions.add_argument(
        "--run-evidence",
        action="store_true",
        help="execute evidence suites, write evidence and audit",
    )
    actions.add_argument(
        "--verify-evidence",
        action="store_true",
        help="rerun evidence and compare with committed evidence",
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--evidence-kind",
        choices=("all", "pytest", "gtest", "vitest"),
        default="all",
        help="limit --verify-evidence to one runner kind",
    )
    args = parser.parse_args(argv)
    try:
        inventory, classification, structural, influence, contracts, evidence = _load_inputs()
        if args.run_evidence or args.verify_evidence:
            if args.run_evidence and args.evidence_kind != "all":
                print(
                    "ERROR: --run-evidence must record the complete evidence set",
                    file=sys.stderr,
                )
                return 2
            fresh_evidence = run_evidence(
                inventory,
                classification,
                influence,
                contracts,
                workers=args.workers,
                evidence_kind=args.evidence_kind,
            )
            if args.verify_evidence:
                if not isinstance(evidence, Mapping):
                    print("ERROR: committed behavior evidence is missing", file=sys.stderr)
                    return 1
                fresh_suites = _evidence_suites_for_kind(fresh_evidence, args.evidence_kind)
                expected_suites = _evidence_suites_for_kind(evidence, args.evidence_kind)
                if fresh_suites != expected_suites:
                    print(
                        "ERROR: behavioral evidence changed; rerun --run-evidence", file=sys.stderr
                    )
                    return 1
                print("UI behavioral evidence reproduces exactly.")
                return 0
            EVIDENCE_PATH.write_text(_dump_yaml(fresh_evidence), encoding="utf-8")
            evidence = fresh_evidence
        document = build_document(
            inventory, classification, structural, influence, contracts, evidence
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    rendered = _dump_yaml(document)
    if args.json:
        print(json.dumps(document, ensure_ascii=False, indent=2))
        return 0
    if args.check:
        try:
            current = OUTPUT_PATH.read_text(encoding="utf-8")
        except FileNotFoundError:
            print(f"ERROR: generated audit missing: {OUTPUT_PATH}", file=sys.stderr)
            return 1
        if current != rendered:
            print(
                "ERROR: UI behavioral correctness audit is stale; run "
                "python3 tools/build_ui_control_behavioral_correctness.py --write",
                file=sys.stderr,
            )
            return 1
        _print_report(document)
        return 0
    if args.write or args.run_evidence:
        OUTPUT_PATH.write_text(rendered, encoding="utf-8")
    _print_report(document)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
