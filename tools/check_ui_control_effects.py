#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Audit every generated Vue control instance against an effect contract.

The authoritative discovery step is compiler-backed:
``tools/build_ui_control_inventory.mjs`` parses Vue SFCs with
``@vue/compiler-sfc``, expands reusable components from router-referenced view
roots, propagates ancestor/component ``v-for`` contexts, and emits stable
instance identities.  This checker owns the reviewed semantic layer:

* UI/display-only controls prove their visible transition, disclosure, and
  non-interference with run/flight paths.
* simulation controls cite structural reach plus an executable behavioral
  oracle (direction/relation, units, frame, regime, tolerance).
* flight controls additionally cite board-payload and pipeline equivalence;
  ``verified`` is reserved for durable HIL or measured-flight evidence bound
  to a board and firmware hash.
* external side effects cite the endpoint, durable consumer, success test, and
  failure-path test.  A click handler alone is never evidence.

Modes:

* ``--report`` prints coverage without gating.
* ``--ratchet`` permits only the exact, shrinking unclassified baseline.
* ``--check`` requires zero baseline debt and only verified contracts.
* ``--bootstrap-baseline`` creates the initial exact baseline once and refuses
  to overwrite it.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML is required (`pip install pyyaml`).", file=sys.stderr)
    raise SystemExit(2)


REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_SOURCE_ROOT = REPO_ROOT / "web" / "src"
INVENTORY_BUILDER = REPO_ROOT / "tools" / "build_ui_control_inventory.mjs"
INVENTORY_PATH = REPO_ROOT / "docs" / "system" / "UI_CONTROL_INVENTORY.generated.yaml"
CLASSIFICATION_PATH = REPO_ROOT / "docs" / "system" / "UI_CONTROL_CLASSIFICATION.generated.yaml"
CONTRACTS_PATH = REPO_ROOT / "docs" / "system" / "UI_CONTROL_EFFECTS.yaml"
BASELINE_PATH = REPO_ROOT / "docs" / "system" / "UI_CONTROL_UNCLASSIFIED_BASELINE.yaml"

REFERENCE_REGISTRIES = {
    "runtime_reach_ref": (
        REPO_ROOT / "docs" / "system" / "UI_RUNTIME_REACH.yaml",
        frozenset({"wired"}),
    ),
    "influence_ref": (
        REPO_ROOT / "docs" / "system" / "INPUT_INFLUENCE_REGISTRY.yaml",
        frozenset({"wired"}),
    ),
    "pipeline_equivalence_ref": (
        REPO_ROOT / "docs" / "system" / "PIPELINE_EQUIVALENCE_REGISTRY.yaml",
        frozenset({"wired"}),
    ),
    "board_payload_ref": (
        REPO_ROOT / "docs" / "system" / "BOARD_PAYLOAD_INVENTORY.yaml",
        frozenset({"wired"}),
    ),
}

EFFECT_SCOPES = frozenset(
    {
        "ui_only",
        "authoring_only",
        "simulation",
        "flight",
        "simulation_and_flight",
        "external_side_effect",
    }
)
CONTRACT_STATUSES = frozenset({"verified", "partial", "pending", "incorrect"})
ORACLE_KINDS = frozenset(
    {
        "analytic_formula",
        "industry_reference",
        "golden_baseline",
        "metamorphic_invariant",
        "monotonic_contract",
        "cross_implementation_parity",
        "state_transition_contract",
        "hil_measurement",
        "flight_measurement",
        "custom",
    }
)
EXPECTED_RELATIONS = frozenset(
    {
        "increases",
        "decreases",
        "bounded",
        "exact",
        "category_transition",
        "non_interference",
        "monotonic",
        "custom",
    }
)
VERIFICATION_LEVELS = frozenset(
    {"not_applicable", "static_reach", "host_replay", "hil", "flight"}
)
LOCAL_EVIDENCE_FIELDS = (
    "endpoint_ref",
    "consumer_ref",
    "durability_ref",
    "test_ref",
    "failure_test_ref",
)


@dataclasses.dataclass(frozen=True)
class Control:
    control_id: str
    source: str
    line: int
    tag: str
    kind: str
    selector: str
    dynamic_family: bool
    layer: str = "native_control"
    route_context: str = "unreachable"
    reachable: bool = False
    definition_id: str = ""


@dataclasses.dataclass(frozen=True)
class Issue:
    kind: str
    subject: str
    detail: str


def _load_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except yaml.YAMLError as exc:
        return {"__yaml_error__": str(exc)}


def _selector_text(value: Any) -> str:
    if isinstance(value, Mapping):
        return f"{value.get('name', 'selector')}={value.get('value', '')}"
    return str(value or "")


def _controls_from_inventory(document: Any) -> tuple[list[Control], list[Issue], str | None]:
    issues: list[Issue] = []
    if not isinstance(document, Mapping):
        return [], [Issue("inventory_invalid", "inventory", "expected a YAML/JSON mapping")], None
    if "__yaml_error__" in document:
        return [], [Issue("inventory_yaml_invalid", "inventory", str(document["__yaml_error__"]))], None
    if document.get("registry_type") != "generated_ui_control_inventory":
        issues.append(
            Issue(
                "inventory_type_invalid",
                "inventory",
                repr(document.get("registry_type")),
            )
        )
    raw_instances = document.get("instances")
    if not isinstance(raw_instances, list):
        return [], [*issues, Issue("inventory_instances_invalid", "inventory", "instances must be a list")], None

    controls: list[Control] = []
    for item in raw_instances:
        if not isinstance(item, Mapping):
            issues.append(Issue("inventory_instance_invalid", "<unknown>", "entry must be a mapping"))
            continue
        control_id = str(item.get("id", "")).strip()
        if not control_id:
            issues.append(Issue("inventory_instance_id_missing", "<unknown>", "id is required"))
            continue
        try:
            line = int(item.get("line", 0))
        except (TypeError, ValueError):
            line = 0
        if line < 1:
            issues.append(Issue("inventory_line_invalid", control_id, repr(item.get("line"))))
        reachable = item.get("reachable") is True
        if not reachable:
            issues.append(
                Issue(
                    "unreachable_control_instance",
                    control_id,
                    f"{item.get('source')} has no router-reachable component chain",
                )
            )
        controls.append(
            Control(
                control_id=control_id,
                source=str(item.get("source", "")),
                line=line,
                tag=str(item.get("tag", "")),
                kind=str(item.get("kind", "")),
                selector=_selector_text(item.get("selector")),
                dynamic_family=item.get("dynamic_family") is True,
                layer=str(item.get("layer", "")),
                route_context=str(item.get("route_context", "")),
                reachable=reachable,
                definition_id=str(item.get("definition_id", "")),
            )
        )

    counts = Counter(control.control_id for control in controls)
    for control_id, count in sorted(counts.items()):
        if count > 1:
            issues.append(Issue("duplicate_control_id", control_id, f"appears {count} times"))
    raw_issues = document.get("issues", [])
    if isinstance(raw_issues, list):
        for item in raw_issues:
            if isinstance(item, Mapping):
                issues.append(
                    Issue(
                        str(item.get("kind", "inventory_issue")),
                        str(item.get("subject", "inventory")),
                        str(item.get("detail", "")),
                    )
                )
    else:
        issues.append(Issue("inventory_issues_invalid", "inventory", "issues must be a list"))
    digest = document.get("inventory_sha256")
    return controls, issues, str(digest) if isinstance(digest, str) else None


def load_inventory(path: Path = INVENTORY_PATH) -> tuple[list[Control], list[Issue], str | None]:
    return _controls_from_inventory(_load_yaml(path))


def discover_controls(
    source_root: Path = WEB_SOURCE_ROOT,
    *,
    repo_root: Path = REPO_ROOT,
) -> tuple[list[Control], list[Issue]]:
    """Run the Vue compiler-backed builder and return expanded live instances."""

    command = [
        "node",
        str(repo_root / "tools" / "build_ui_control_inventory.mjs"),
        "--json",
        "--repo-root",
        str(repo_root),
        "--source-root",
        str(source_root),
    ]
    try:
        result = subprocess.run(
            command,
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], [Issue("inventory_builder_failed", str(source_root), str(exc))]
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return [], [Issue("inventory_builder_failed", str(source_root), detail)]
    try:
        document = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return [], [Issue("inventory_builder_json_invalid", str(source_root), str(exc))]
    controls, issues, _digest = _controls_from_inventory(document)
    return controls, issues


def _registry_entries(document: Any) -> dict[str, Mapping[str, Any]]:
    if not isinstance(document, Mapping):
        return {}
    for key in ("entries", "fields", "items", "contracts"):
        values = document.get(key)
        if isinstance(values, list):
            return {
                str(item.get("id")): item
                for item in values
                if isinstance(item, Mapping) and item.get("id")
            }
    return {}


def _load_reference_indexes() -> tuple[dict[str, dict[str, Mapping[str, Any]]], list[Issue]]:
    indexes: dict[str, dict[str, Mapping[str, Any]]] = {}
    issues: list[Issue] = []
    for field, (path, _terminal_statuses) in REFERENCE_REGISTRIES.items():
        document = _load_yaml(path)
        if document is None:
            issues.append(Issue("reference_registry_missing", field, str(path)))
            indexes[field] = {}
        elif isinstance(document, Mapping) and "__yaml_error__" in document:
            issues.append(
                Issue("reference_registry_invalid_yaml", field, str(document["__yaml_error__"]))
            )
            indexes[field] = {}
        else:
            indexes[field] = _registry_entries(document)
    return indexes, issues


def _resolve_file_ref(
    ref: Any,
    repo_root: Path,
    *,
    allow_external: bool = False,
) -> str | None:
    if not isinstance(ref, str) or not ref.strip():
        return "reference must be a non-empty string"
    ref = ref.strip()
    if ref.startswith(("external:", "doi:", "standard:")):
        return None if allow_external else "durable local evidence is required"
    file_part, separator, symbol = ref.partition("::")
    if not separator:
        line_match = re.fullmatch(r"(.+?):(\d+)(?:-(\d+))?", ref)
        if line_match:
            file_part = line_match.group(1)
            symbol = ""
        else:
            file_part = ref
    path = repo_root / file_part.strip()
    if not path.is_file():
        return f"file does not exist: {file_part.strip()}"
    if symbol and symbol.strip() not in path.read_text(encoding="utf-8", errors="replace"):
        return f"symbol/token not found in {file_part.strip()}: {symbol.strip()}"
    return None


def _required_text(block: Mapping[str, Any], field: str) -> bool:
    value = block.get(field)
    return isinstance(value, str) and bool(value.strip())


def _audit_local_ref(
    issues: list[Issue],
    contract_id: str,
    field: str,
    value: Any,
    repo_root: Path,
) -> None:
    error = _resolve_file_ref(value, repo_root)
    if error:
        issues.append(Issue(f"{field}_unresolved", contract_id, error))


def _audit_correctness(
    contract_id: str,
    phase: str,
    block: Any,
    repo_root: Path,
) -> list[Issue]:
    issues: list[Issue] = []
    if not isinstance(block, Mapping):
        return [Issue("correctness_missing", contract_id, f"{phase}.correctness must be a mapping")]

    for field in ("observable", "units", "frame", "regime", "tolerance", "oracle_ref", "test_ref"):
        if not _required_text(block, field):
            issues.append(Issue("correctness_field_missing", contract_id, f"{phase}.correctness.{field}"))

    oracle_kind = block.get("oracle_kind")
    if oracle_kind not in ORACLE_KINDS:
        issues.append(Issue("oracle_kind_invalid", contract_id, f"{phase}: {oracle_kind!r}"))
    relation = block.get("expected_relation")
    if relation not in EXPECTED_RELATIONS:
        issues.append(Issue("expected_relation_invalid", contract_id, f"{phase}: {relation!r}"))

    oracle_ref = block.get("oracle_ref")
    if isinstance(oracle_ref, str) and oracle_ref:
        error = _resolve_file_ref(oracle_ref, repo_root, allow_external=True)
        if error:
            issues.append(Issue("correctness_ref_unresolved", contract_id, f"{phase}.oracle_ref: {error}"))
    test_ref = block.get("test_ref")
    if isinstance(test_ref, str) and test_ref:
        error = _resolve_file_ref(test_ref, repo_root)
        if error:
            issues.append(Issue("correctness_ref_unresolved", contract_id, f"{phase}.test_ref: {error}"))
    return issues


def _audit_reference_registry(
    issues: list[Issue],
    contract_id: str,
    field: str,
    ref_id: Any,
    reference_indexes: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> None:
    entry = reference_indexes.get(field, {}).get(str(ref_id))
    if entry is None:
        issues.append(Issue(f"{field}_missing", contract_id, repr(ref_id)))
    elif entry.get("status") not in REFERENCE_REGISTRIES[field][1]:
        issues.append(Issue(f"{field}_not_wired", contract_id, str(entry.get("status"))))


def _audit_measurement(
    issues: list[Issue],
    contract_id: str,
    flight: Mapping[str, Any],
    repo_root: Path,
) -> None:
    level = flight.get("verification_level")
    expected_oracle = "hil_measurement" if level == "hil" else "flight_measurement"
    correctness = flight.get("correctness")
    if not isinstance(correctness, Mapping) or correctness.get("oracle_kind") != expected_oracle:
        issues.append(
            Issue(
                "physical_oracle_mismatch",
                contract_id,
                f"verification_level={level!r} requires oracle_kind={expected_oracle!r}",
            )
        )
    for field in ("board_id", "board_serial", "firmware_sha256", "captured_at", "measurement_ref"):
        if not _required_text(flight, field):
            issues.append(Issue("physical_evidence_field_missing", contract_id, f"flight.{field}"))
    firmware_hash = flight.get("firmware_sha256")
    if isinstance(firmware_hash, str) and not re.fullmatch(r"[0-9a-fA-F]{64}", firmware_hash):
        issues.append(Issue("firmware_sha256_invalid", contract_id, firmware_hash))
    captured_at = flight.get("captured_at")
    if isinstance(captured_at, str):
        try:
            datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
        except ValueError:
            issues.append(Issue("captured_at_invalid", contract_id, captured_at))
    if flight.get("measurement_ref"):
        _audit_local_ref(issues, contract_id, "measurement_ref", flight.get("measurement_ref"), repo_root)


def _classification_map(
    document: Any,
    controls: Sequence[Control],
    inventory_sha256: str | None,
) -> tuple[dict[str, str], list[Issue], str | None]:
    """Resolve generated definition classifications onto exact instances."""

    if document is None:
        return {}, [], None
    issues: list[Issue] = []
    if not isinstance(document, Mapping):
        return {}, [Issue("classification_document_invalid", "classification", "expected mapping")], None
    if "__yaml_error__" in document:
        return (
            {},
            [Issue("classification_yaml_invalid", "classification", str(document["__yaml_error__"]))],
            None,
        )
    if document.get("schema_version") != 1:
        issues.append(
            Issue(
                "classification_schema_version_invalid",
                "classification",
                repr(document.get("schema_version")),
            )
        )
    if document.get("registry_type") != "generated_ui_control_classification":
        issues.append(
            Issue(
                "classification_registry_type_invalid",
                "classification",
                repr(document.get("registry_type")),
            )
        )
    if inventory_sha256 and document.get("inventory_sha256") != inventory_sha256:
        issues.append(
            Issue(
                "classification_inventory_digest_mismatch",
                "classification",
                f"declared {document.get('inventory_sha256')!r}, live {inventory_sha256!r}",
            )
        )

    core = {
        "inventory_sha256": document.get("inventory_sha256"),
        "source_policy_assignments": document.get("source_policy_assignments"),
        "definition_classifications": document.get("definition_classifications"),
        "instance_overrides": document.get("instance_overrides"),
    }
    digest = hashlib.sha256(
        json.dumps(
            core,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    declared_digest = document.get("classification_sha256")
    if declared_digest != digest:
        issues.append(
            Issue(
                "classification_digest_mismatch",
                "classification",
                f"declared {declared_digest!r}, computed {digest!r}",
            )
        )

    definitions = document.get("definition_classifications")
    if not isinstance(definitions, list):
        return {}, [*issues, Issue("classification_definitions_invalid", "classification", "expected list")], digest
    live_definition_ids = {control.definition_id for control in controls}
    by_definition: dict[str, str] = {}
    required_fields = (
        "intent",
        "consumer_domain",
        "expected_consumer",
        "evidence_required",
        "classification_rule",
        "source_policy",
    )
    for item in definitions:
        if not isinstance(item, Mapping):
            issues.append(Issue("classification_entry_invalid", "<unknown>", "expected mapping"))
            continue
        definition_id = str(item.get("definition_id", ""))
        if not definition_id:
            issues.append(Issue("classification_definition_id_missing", "<unknown>", "definition_id required"))
            continue
        if definition_id in by_definition:
            issues.append(Issue("classification_definition_duplicate", definition_id, "must be unique"))
        scope = item.get("effect_scope")
        if scope not in EFFECT_SCOPES:
            issues.append(Issue("classification_effect_scope_invalid", definition_id, repr(scope)))
            continue
        by_definition[definition_id] = str(scope)
        if definition_id not in live_definition_ids:
            issues.append(Issue("classification_definition_not_live", definition_id, "remove stale entry"))
        for field in required_fields:
            if not _required_text(item, field):
                issues.append(Issue("classification_field_missing", definition_id, field))
        if item.get("verification_status") != "not_started":
            issues.append(
                Issue(
                    "classification_verification_claim_invalid",
                    definition_id,
                    "classification cannot claim effect verification",
                )
            )

    overrides = document.get("instance_overrides", [])
    if not isinstance(overrides, list):
        issues.append(Issue("classification_overrides_invalid", "classification", "expected list"))
        overrides = []
    by_instance_override: dict[str, str] = {}
    live_ids = {control.control_id for control in controls}
    for item in overrides:
        if not isinstance(item, Mapping):
            issues.append(Issue("classification_override_invalid", "<unknown>", "expected mapping"))
            continue
        instance_id = str(item.get("instance_id", ""))
        scope = item.get("effect_scope")
        if not instance_id or instance_id in by_instance_override:
            issues.append(Issue("classification_override_id_invalid", instance_id or "<unknown>", "unique ID required"))
            continue
        if instance_id not in live_ids:
            issues.append(Issue("classification_override_not_live", instance_id, "remove stale override"))
        if scope not in EFFECT_SCOPES:
            issues.append(Issue("classification_override_scope_invalid", instance_id, repr(scope)))
            continue
        if not _required_text(item, "reason"):
            issues.append(Issue("classification_override_reason_missing", instance_id, "reason required"))
        by_instance_override[instance_id] = str(scope)

    instance_scopes: dict[str, str] = {}
    for control in controls:
        scope = by_instance_override.get(control.control_id, by_definition.get(control.definition_id))
        if scope is None:
            issues.append(
                Issue(
                    "unclassified_control",
                    control.control_id,
                    f"definition {control.definition_id!r} has no semantic classification",
                )
            )
        else:
            instance_scopes[control.control_id] = scope
    return instance_scopes, issues, str(declared_digest) if isinstance(declared_digest, str) else None


def audit_contracts(
    controls: Sequence[Control],
    contracts_document: Any,
    baseline_document: Any,
    *,
    repo_root: Path = REPO_ROOT,
    reference_indexes: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
    strict: bool = False,
    inventory_sha256: str | None = None,
    classification_document: Any = None,
) -> tuple[list[Issue], set[str], set[str], set[str]]:
    """Return ``(issues, contracted_ids, classified_ids, baseline_ids)``."""

    issues: list[Issue] = []
    live_ids = {control.control_id for control in controls}
    if len(live_ids) != len(controls):
        issues.append(Issue("live_identity_collision", "controls", "control IDs are not unique"))
    classification_scopes, classification_issues, classification_sha256 = _classification_map(
        classification_document,
        controls,
        inventory_sha256,
    )
    issues.extend(classification_issues)
    classified_ids = set(classification_scopes)

    if not isinstance(contracts_document, Mapping):
        contracts_document = {}
        issues.append(Issue("contracts_document_invalid", "contracts", "expected YAML mapping"))
    if "__yaml_error__" in contracts_document:
        issues.append(Issue("contracts_yaml_invalid", "contracts", str(contracts_document["__yaml_error__"])))
    if inventory_sha256:
        if contracts_document.get("schema_version") != 2:
            issues.append(
                Issue(
                    "contracts_schema_version_invalid",
                    "contracts",
                    repr(contracts_document.get("schema_version")),
                )
            )
        if contracts_document.get("registry_type") != "ui_control_effect_contracts":
            issues.append(
                Issue(
                    "contracts_registry_type_invalid",
                    "contracts",
                    repr(contracts_document.get("registry_type")),
                )
            )
        if contracts_document.get("inventory_sha256") != inventory_sha256:
            issues.append(
                Issue(
                    "contracts_inventory_digest_mismatch",
                    "contracts",
                    f"declared {contracts_document.get('inventory_sha256')!r}, live {inventory_sha256!r}",
                )
            )
        if classification_sha256 and contracts_document.get("classification_sha256") != classification_sha256:
            issues.append(
                Issue(
                    "contracts_classification_digest_mismatch",
                    "contracts",
                    f"declared {contracts_document.get('classification_sha256')!r}, live {classification_sha256!r}",
                )
            )
    contracts = contracts_document.get("contracts", [])
    if not isinstance(contracts, list):
        issues.append(Issue("contracts_list_invalid", "contracts", "contracts must be a list"))
        contracts = []

    if reference_indexes is None:
        reference_indexes, ref_issues = _load_reference_indexes()
        issues.extend(ref_issues)

    contracted_ids: set[str] = set()
    contract_ids: set[str] = set()
    for contract in contracts:
        if not isinstance(contract, Mapping):
            issues.append(Issue("contract_invalid", "<unknown>", "contract must be a mapping"))
            continue
        contract_id = str(contract.get("id", "")).strip()
        if not contract_id:
            issues.append(Issue("contract_id_missing", "<unknown>", "id is required"))
            contract_id = "<unknown>"
        elif contract_id in contract_ids:
            issues.append(Issue("contract_id_duplicate", contract_id, "id must be unique"))
        contract_ids.add(contract_id)

        raw_control_ids = contract.get("control_ids")
        if not isinstance(raw_control_ids, list) or not raw_control_ids:
            issues.append(Issue("contract_controls_missing", contract_id, "control_ids must be a non-empty list"))
            raw_control_ids = []
        for value in raw_control_ids:
            control_id = str(value)
            if control_id in contracted_ids:
                issues.append(Issue("control_multiply_contracted", control_id, contract_id))
            contracted_ids.add(control_id)
            if control_id not in live_ids:
                issues.append(Issue("contract_control_not_live", control_id, contract_id))

        scope = contract.get("effect_scope")
        status = contract.get("status")
        if scope not in EFFECT_SCOPES:
            issues.append(Issue("effect_scope_invalid", contract_id, repr(scope)))
        for value in raw_control_ids:
            control_id = str(value)
            classified_scope = classification_scopes.get(control_id)
            if classified_scope is not None and scope != classified_scope:
                issues.append(
                    Issue(
                        "contract_classification_scope_mismatch",
                        control_id,
                        f"contract {scope!r}, classification {classified_scope!r}",
                    )
                )
        if status not in CONTRACT_STATUSES:
            issues.append(Issue("contract_status_invalid", contract_id, repr(status)))
        if not _required_text(contract, "intent"):
            issues.append(Issue("intent_missing", contract_id, "operator intent is required"))

        ui_behavior = contract.get("ui_behavior")
        if status == "verified":
            if not isinstance(ui_behavior, Mapping):
                issues.append(Issue("ui_behavior_missing", contract_id, "verified contracts need UI behavior evidence"))
            else:
                if not _required_text(ui_behavior, "expected_effect"):
                    issues.append(Issue("ui_expected_effect_missing", contract_id, "ui_behavior.expected_effect"))
                _audit_local_ref(issues, contract_id, "ui_test_ref", ui_behavior.get("test_ref"), repo_root)

        needs_runtime = scope in {"simulation", "flight", "simulation_and_flight"}
        needs_simulation = scope in {"simulation", "simulation_and_flight"}
        needs_flight = scope in {"flight", "simulation_and_flight"}

        if status == "verified" and needs_runtime:
            _audit_reference_registry(
                issues,
                contract_id,
                "runtime_reach_ref",
                contract.get("runtime_reach_ref"),
                reference_indexes,
            )

        if status == "verified" and needs_simulation:
            simulation = contract.get("simulation")
            if not isinstance(simulation, Mapping):
                issues.append(Issue("simulation_evidence_missing", contract_id, "simulation mapping required"))
            else:
                _audit_reference_registry(
                    issues,
                    contract_id,
                    "influence_ref",
                    simulation.get("influence_ref"),
                    reference_indexes,
                )
                issues.extend(
                    _audit_correctness(contract_id, "simulation", simulation.get("correctness"), repo_root)
                )

        if needs_flight:
            flight = contract.get("flight")
            if status == "verified" and not isinstance(flight, Mapping):
                issues.append(Issue("flight_evidence_missing", contract_id, "flight mapping required"))
            elif isinstance(flight, Mapping):
                level = flight.get("verification_level")
                if level not in VERIFICATION_LEVELS:
                    issues.append(Issue("flight_verification_level_invalid", contract_id, repr(level)))
                if status == "verified" and level not in {"hil", "flight"}:
                    issues.append(
                        Issue(
                            "physical_claim_without_measurement",
                            contract_id,
                            "verified flight effect requires HIL or measured-flight evidence",
                        )
                    )
                if status == "verified":
                    for field in ("board_payload_ref", "pipeline_equivalence_ref"):
                        _audit_reference_registry(
                            issues,
                            contract_id,
                            field,
                            flight.get(field),
                            reference_indexes,
                        )
                    issues.extend(
                        _audit_correctness(contract_id, "flight", flight.get("correctness"), repo_root)
                    )
                    _audit_measurement(issues, contract_id, flight, repo_root)

        if scope == "ui_only" and status == "verified":
            for field in ("disclosure_ref", "non_interference_test_ref"):
                _audit_local_ref(issues, contract_id, field, contract.get(field), repo_root)

        if scope == "authoring_only" and status == "verified":
            for field in ("semantic_contract_ref", "disclosure_ref", "non_interference_test_ref"):
                _audit_local_ref(issues, contract_id, field, contract.get(field), repo_root)

        if scope == "external_side_effect" and status == "verified":
            external = contract.get("external")
            if not isinstance(external, Mapping):
                issues.append(
                    Issue(
                        "external_evidence_missing",
                        contract_id,
                        "verified external side effects require an external evidence mapping",
                    )
                )
            else:
                for field in LOCAL_EVIDENCE_FIELDS:
                    _audit_local_ref(issues, contract_id, f"external_{field}", external.get(field), repo_root)

        if status in {"partial", "pending", "incorrect"}:
            for field in ("tracker", "next_step"):
                if not _required_text(contract, field):
                    issues.append(Issue("incomplete_contract_metadata_missing", contract_id, field))
            _audit_local_ref(issues, contract_id, "disclosure_ref", contract.get("disclosure_ref"), repo_root)
        if strict and status != "verified":
            issues.append(Issue("contract_not_verified", contract_id, str(status)))

    baseline_ids: set[str] = set()
    if isinstance(baseline_document, Mapping):
        baseline = baseline_document.get("baseline", {})
        if isinstance(baseline, Mapping):
            identities = baseline.get("identities", [])
            if isinstance(identities, list):
                baseline_ids = {str(value) for value in identities}
                if len(baseline_ids) != len(identities):
                    issues.append(Issue("baseline_duplicate_identity", "baseline", "identities must be unique"))
                expected_count = baseline.get("count")
                if expected_count != len(baseline_ids):
                    issues.append(
                        Issue("baseline_count_mismatch", "baseline", f"declared {expected_count}, actual {len(baseline_ids)}")
                    )
                digest = hashlib.sha256("\n".join(sorted(baseline_ids)).encode("utf-8")).hexdigest()
                if baseline.get("sha256") != digest:
                    issues.append(Issue("baseline_digest_mismatch", "baseline", digest))
                recorded_inventory = baseline.get("inventory_sha256")
                if inventory_sha256 and recorded_inventory != inventory_sha256:
                    issues.append(
                        Issue(
                            "baseline_inventory_digest_mismatch",
                            "baseline",
                            f"declared {recorded_inventory!r}, live {inventory_sha256!r}",
                        )
                    )
            else:
                issues.append(Issue("baseline_identities_invalid", "baseline", "identities must be a list"))
        else:
            issues.append(Issue("baseline_mapping_invalid", "baseline", "baseline must be a mapping"))
    else:
        issues.append(Issue("baseline_document_missing", "baseline", "baseline YAML mapping is required"))

    overlap = (contracted_ids | classified_ids) & baseline_ids
    for control_id in sorted(overlap):
        issues.append(Issue("baseline_reviewed_overlap", control_id, "remove classified/contracted ID from baseline"))
    for control_id in sorted((contracted_ids | classified_ids | baseline_ids) - live_ids):
        issues.append(Issue("tracked_control_not_live", control_id, "remove stale identity"))
    for control_id in sorted(live_ids - contracted_ids - classified_ids - baseline_ids):
        issues.append(Issue("untracked_live_control", control_id, "new control needs classification or contract"))
    if strict:
        for control_id in sorted(baseline_ids):
            issues.append(Issue("unclassified_control", control_id, "closure requires a reviewed contract"))
        for control_id in sorted(classified_ids - contracted_ids):
            issues.append(
                Issue(
                    "classified_control_not_verified",
                    control_id,
                    "semantic classification is not behavioral evidence",
                )
            )
    return issues, contracted_ids, classified_ids, baseline_ids


def _baseline_document(control_ids: Iterable[str], inventory_sha256: str | None = None) -> dict[str, Any]:
    identities = sorted(set(control_ids))
    digest = hashlib.sha256("\n".join(identities).encode("utf-8")).hexdigest()
    return {
        "schema_version": 2,
        "registry_type": "ui_control_unclassified_baseline",
        "purpose": "Exact shrinking baseline of generated UI control instances awaiting reviewed effect contracts.",
        "source": "docs/system/UI_CONTROL_INVENTORY.generated.yaml::instances",
        "baseline": {
            "count": len(identities),
            "sha256": digest,
            "inventory_sha256": inventory_sha256,
            "identities": identities,
        },
    }


def _print_report(
    controls: Sequence[Control],
    issues: Sequence[Issue],
    contracted_ids: set[str],
    classified_ids: set[str],
    baseline_ids: set[str],
    *,
    json_output: bool,
) -> None:
    by_kind = Counter(control.kind for control in controls)
    by_layer = Counter(control.layer for control in controls)
    payload = {
        "controls": len(controls),
        "routes": len({control.route_context for control in controls}),
        "dynamic_families": sum(control.dynamic_family for control in controls),
        "reachable": sum(control.reachable for control in controls),
        "by_kind": dict(sorted(by_kind.items())),
        "by_layer": dict(sorted(by_layer.items())),
        "contracted": len(contracted_ids),
        "classified": len(classified_ids),
        "unclassified_baseline": len(baseline_ids),
        "issues": [dataclasses.asdict(issue) for issue in issues],
    }
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return
    print(
        "UI control effects: "
        f"{len(controls)} instances, {len(contracted_ids)} contracted, "
        f"{len(classified_ids)} classified, "
        f"{len(baseline_ids)} unclassified, {len(issues)} issue(s)."
    )
    print("Kinds: " + ", ".join(f"{key}={value}" for key, value in sorted(by_kind.items())))
    print("Layers: " + ", ".join(f"{key}={value}" for key, value in sorted(by_layer.items())))
    for issue in issues[:100]:
        print(f"ERROR [{issue.kind}] {issue.subject}: {issue.detail}")
    if len(issues) > 100:
        print(f"... {len(issues) - 100} additional issue(s) omitted")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true", help="print inventory coverage without gating")
    mode.add_argument("--ratchet", action="store_true", help="reject drift/new untracked controls")
    mode.add_argument("--check", action="store_true", help="require complete verified coverage")
    mode.add_argument("--bootstrap-baseline", action="store_true", help="create the initial exact baseline once")
    parser.add_argument("--json", action="store_true", help="emit JSON report")
    parser.add_argument("--source-root", type=Path, default=WEB_SOURCE_ROOT)
    parser.add_argument("--inventory", type=Path, default=None, help="consume a generated inventory instead of invoking Node")
    parser.add_argument("--classification", type=Path, default=CLASSIFICATION_PATH)
    parser.add_argument("--contracts", type=Path, default=CONTRACTS_PATH)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    args = parser.parse_args(argv)

    inventory_sha256: str | None = None
    if args.inventory is not None:
        controls, discovery_issues, inventory_sha256 = load_inventory(args.inventory)
    else:
        controls, discovery_issues = discover_controls(args.source_root)
        if args.source_root.resolve() == WEB_SOURCE_ROOT.resolve() and INVENTORY_PATH.is_file():
            _inventory_controls, _inventory_issues, inventory_sha256 = load_inventory(INVENTORY_PATH)

    contracts_document = _load_yaml(args.contracts)
    classification_document = _load_yaml(args.classification)
    if args.bootstrap_baseline:
        if args.baseline.exists():
            print(f"ERROR: baseline already exists: {args.baseline}", file=sys.stderr)
            return 2
        contract_ids: set[str] = set()
        if isinstance(contracts_document, Mapping):
            for item in contracts_document.get("contracts", []):
                if isinstance(item, Mapping) and isinstance(item.get("control_ids"), list):
                    contract_ids.update(str(value) for value in item["control_ids"])
        classification_scopes, classification_issues, _classification_sha256 = _classification_map(
            classification_document,
            controls,
            inventory_sha256,
        )
        if classification_issues:
            for issue in classification_issues:
                print(f"ERROR [{issue.kind}] {issue.subject}: {issue.detail}", file=sys.stderr)
            return 1
        reviewed_ids = contract_ids | set(classification_scopes)
        document = _baseline_document(
            (control.control_id for control in controls if control.control_id not in reviewed_ids),
            inventory_sha256,
        )
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(
            yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=120),
            encoding="utf-8",
        )
        print(f"Bootstrapped {document['baseline']['count']} exact control identities: {args.baseline}")
        return 0 if not discovery_issues else 1

    baseline_document = _load_yaml(args.baseline)
    issues, contracted_ids, classified_ids, baseline_ids = audit_contracts(
        controls,
        contracts_document,
        baseline_document,
        strict=args.check,
        inventory_sha256=inventory_sha256,
        classification_document=classification_document,
    )
    issues = [*discovery_issues, *issues]
    _print_report(
        controls,
        issues,
        contracted_ids,
        classified_ids,
        baseline_ids,
        json_output=args.json,
    )
    if args.report or (not args.ratchet and not args.check):
        return 0
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
