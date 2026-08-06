#!/usr/bin/env python3
"""Rule #115 gate — discriminators and variant payloads transition atomically."""

from __future__ import annotations

import argparse
import ast
import json
import re
from pathlib import Path
from typing import Any, Sequence

import yaml

import generate_launcher_config_types


ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "docs/system/DISCRIMINATOR_TRANSITION_CONTRACTS.yaml"
CANONICAL_FRONTEND_SCAN_ROOT = "web/src"
REQUIRED_TEST_CASES = {
    "a_to_b",
    "b_to_a",
    "same_variant",
    "patch_transition",
    "stale_local_hydration",
    "stale_server_hydration",
    "boundary_rejection",
}
SESSION_RE = re.compile(r"^J-[A-Z0-9][A-Z0-9._-]*$")
DISC_FIELD_NAMES = {
    "type", "kind", "mode", "backend", "launcher_type", "target_type",
    "controller_kind", "mission_type", "unit_kind", "separation_mode",
    "source_type", "navigation_backend", "guidance_backend",
    "control_backend", "allocation_backend", "gnc_mode",
}
PAYLOAD_FIELD_NAMES = {
    "payload", "config", "params", "launcher_config", "target",
    "design_params", "sim_config", "fin_config", "navigation_params",
    "guidance_params", "control_params", "allocation_params", "frg_params",
}


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _validate_path_ref(entry_id: str, field: str, value: Any) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        return [f"[{entry_id}] {field} must be a non-empty path:fragment"]
    raw_path, separator, fragment = value.partition(":")
    path = ROOT / raw_path
    if not path.is_file():
        return [f"[{entry_id}] {field} file does not exist: {raw_path!r}"]
    if not separator or not fragment.strip():
        return [f"[{entry_id}] {field} must include a non-empty :fragment"]
    if fragment not in path.read_text(encoding="utf-8"):
        return [
            f"[{entry_id}] {field} fragment {fragment!r} is absent from {raw_path!r}"
        ]
    return []


def _validate_entrypoint(entry_id: str, field: str, item: Any) -> list[str]:
    if not isinstance(item, dict):
        return [f"[{entry_id}] {field} item must be a mapping"]
    path_value = item.get("path")
    token = item.get("helper_token")
    minimum = item.get("minimum_occurrences")
    if not isinstance(path_value, str) or not path_value:
        return [f"[{entry_id}] {field}.path must be non-empty"]
    path = ROOT / path_value
    if not path.is_file():
        return [f"[{entry_id}] {field} file does not exist: {path_value!r}"]
    if not isinstance(token, str) or not token:
        return [f"[{entry_id}] {field}.helper_token must be non-empty"]
    if not isinstance(minimum, int) or minimum < 1:
        return [f"[{entry_id}] {field}.minimum_occurrences must be >= 1"]
    count = path.read_text(encoding="utf-8").count(token)
    if count < minimum:
        return [
            f"[{entry_id}] {field} {path_value!r} contains {token!r} {count} "
            f"time(s), expected >= {minimum}"
        ]
    return []


def _spread_pattern(discriminator: str) -> re.Pattern[str]:
    # Founding anti-pattern: `{ ...launchMode.value, launcher_type: value }`.
    # The bounded object-body match avoids sweeping unrelated statements.
    return re.compile(
        r"\{(?P<body>[^{}]{0,600}?\.\.\.\s*"
        r"(?P<source>[A-Za-z_$][\w$]*(?:(?:\?|!)?\.[A-Za-z_$][\w$]*)*)"
        r"[^{}]{0,600}?\b"
        + re.escape(discriminator)
        + r"\s*:)",
        re.DOTALL,
    )


def _direct_assignment_pattern(discriminator: str) -> re.Pattern[str]:
    return re.compile(
        r"\b[A-Za-z_$][\w$]*(?:(?:\?|!)?\.[A-Za-z_$][\w$]*)*\."
        + re.escape(discriminator)
        + r"\s*=(?!=)",
    )


def _is_exempt(path: str, match_text: str, exemptions: list[Any]) -> bool:
    for item in exemptions:
        if not isinstance(item, dict):
            continue
        if item.get("path") == path and item.get("fragment") in match_text:
            return True
    return False


def _scan_raw_spread_transitions(
    data: dict[str, Any], entries: list[dict[str, Any]]
) -> list[str]:
    issues: list[str] = []
    roots = data.get("scan_roots", [])
    exemptions = data.get("spread_exemptions", []) or []
    for entry in entries:
        entry_id = str(entry.get("id", "<unknown-id>"))
        discriminator = entry.get("discriminator_field")
        helper_ref = entry.get("transition_helper_ref", "")
        helper_path = helper_ref.partition(":")[0] if isinstance(helper_ref, str) else ""
        if not isinstance(discriminator, str) or not discriminator:
            continue
        pattern = _spread_pattern(discriminator)
        assignment_pattern = _direct_assignment_pattern(discriminator)
        for root_value in roots:
            root = ROOT / str(root_value)
            if not root.exists():
                issues.append(f"[{entry_id}] scan root does not exist: {root_value!r}")
                continue
            candidates = [root] if root.is_file() else root.rglob("*")
            for path in candidates:
                if not path.is_file() or path.suffix not in {".ts", ".vue"}:
                    continue
                relative = path.relative_to(ROOT).as_posix()
                if relative == helper_path or "__tests__" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8")
                for match in pattern.finditer(text):
                    snippet = match.group(0)
                    if _is_exempt(relative, snippet, exemptions):
                        continue
                    line = text.count("\n", 0, match.start()) + 1
                    issues.append(
                        f"[{entry_id}] raw discriminator spread transition at "
                        f"{relative}:{line}: spread source {match.group('source')!r} "
                        f"then writes {discriminator!r}; use the registered transition helper"
                    )
                for match in assignment_pattern.finditer(text):
                    snippet = match.group(0)
                    if _is_exempt(relative, snippet, exemptions):
                        continue
                    line = text.count("\n", 0, match.start()) + 1
                    issues.append(
                        f"[{entry_id}] direct discriminator assignment at "
                        f"{relative}:{line}: {snippet!r}; use the registered "
                        "transition helper"
                    )
    return issues


def _validate_exemptions(data: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    for index, item in enumerate(data.get("spread_exemptions", []) or []):
        prefix = f"[spread_exemptions[{index}]]"
        if not isinstance(item, dict):
            issues.append(f"{prefix} must be a mapping")
            continue
        for field in ("path", "fragment", "rationale", "remove_by_session"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                issues.append(f"{prefix} {field} must be non-empty")
        remove_by = item.get("remove_by_session")
        if isinstance(remove_by, str) and not SESSION_RE.match(remove_by):
            issues.append(f"{prefix} remove_by_session must match ^J-...")
    return issues


def _validate_codegen() -> list[str]:
    output = generate_launcher_config_types.OUTPUT_PATH
    actual = output.read_text(encoding="utf-8") if output.is_file() else ""
    expected = generate_launcher_config_types.render()
    if actual == expected:
        return []
    return [
        "generated launcher TypeScript union is stale; run "
        "`python3 tools/generate_launcher_config_types.py --write`"
    ]


def _validate_scan_scope(data: dict[str, Any]) -> list[str]:
    """Prevent the registry from narrowing away future frontend callers."""
    roots = data.get("scan_roots")
    if not isinstance(roots, list):
        return ["registry scan_roots must be a list"]
    if CANONICAL_FRONTEND_SCAN_ROOT not in roots:
        return [
            "registry scan_roots must include canonical production root "
            f"{CANONICAL_FRONTEND_SCAN_ROOT!r}; subdirectory-only scans are incomplete"
        ]
    canonical = ROOT / CANONICAL_FRONTEND_SCAN_ROOT
    if not canonical.is_dir():
        return [
            f"canonical frontend scan root does not exist: "
            f"{CANONICAL_FRONTEND_SCAN_ROOT!r}"
        ]
    return []


def _validate_hydration_guards(
    data: dict[str, Any], contract_ids: set[str]
) -> list[str]:
    """Validate + enforce frontend whole-state hydration ownership.

    Registry entrypoints alone are self-referential: an omitted caller is
    invisible. Hydration guards therefore describe only the owning store and
    its invariant seam; the gate discovers every actual store binding and raw
    write from source text.
    """
    issues: list[str] = []
    guards = data.get("hydration_guards")
    if not isinstance(guards, list) or not guards:
        return ["registry hydration_guards must be a non-empty list"]

    roots = data.get("scan_roots", [])
    if not isinstance(roots, list) or not roots:
        return ["registry scan_roots must be a non-empty list"]

    for index, guard in enumerate(guards):
        prefix = f"[hydration_guards[{index}]]"
        if not isinstance(guard, dict):
            issues.append(f"{prefix} must be a mapping")
            continue
        required = {
            "id",
            "contracts",
            "store_factory",
            "state_member",
            "owner_path",
            "owner_hydration_method_token",
            "owner_reconciler_token",
            "safe_hydration_call",
            "protected_state_fields",
        }
        missing = required - set(guard)
        if missing:
            issues.append(f"{prefix} missing required fields: {sorted(missing)}")
            continue
        contracts = guard.get("contracts")
        if not isinstance(contracts, list) or not contracts:
            issues.append(f"{prefix} contracts must be a non-empty list")
        else:
            unknown = sorted(set(contracts) - contract_ids)
            if unknown:
                issues.append(f"{prefix} references unknown contracts: {unknown}")
        for field in (
            "id",
            "store_factory",
            "state_member",
            "owner_path",
            "owner_hydration_method_token",
            "owner_reconciler_token",
            "safe_hydration_call",
        ):
            if not isinstance(guard.get(field), str) or not guard[field].strip():
                issues.append(f"{prefix} {field} must be non-empty")
        protected = guard.get("protected_state_fields")
        if (
            not isinstance(protected, list)
            or not protected
            or any(not isinstance(item, str) or not item for item in protected)
        ):
            issues.append(
                f"{prefix} protected_state_fields must be a non-empty string list"
            )

        owner_value = guard.get("owner_path")
        if not isinstance(owner_value, str):
            continue
        owner = ROOT / owner_value
        if not owner.is_file():
            issues.append(f"{prefix} owner_path does not exist: {owner_value!r}")
            continue
        owner_text = owner.read_text(encoding="utf-8")
        for field in ("owner_hydration_method_token", "owner_reconciler_token"):
            token = guard.get(field)
            if isinstance(token, str) and token not in owner_text:
                issues.append(
                    f"{prefix} {field} {token!r} is absent from {owner_value!r}"
                )

        issues.extend(_scan_raw_store_hydration(guard, roots))
    return issues


def _scan_raw_store_hydration(
    guard: dict[str, Any], roots: list[Any]
) -> list[str]:
    """Discover unsafe writes to a guarded Pinia store in production TS/Vue."""
    issues: list[str] = []
    guard_id = str(guard.get("id", "<unknown-hydration-guard>"))
    factory = str(guard.get("store_factory", ""))
    state_member = str(guard.get("state_member", ""))
    owner_path = str(guard.get("owner_path", ""))
    safe_call = str(guard.get("safe_hydration_call", ""))
    protected = [
        item
        for item in guard.get("protected_state_fields", [])
        if isinstance(item, str) and item
    ]
    if not factory or not state_member:
        return issues

    binding_pattern = re.compile(
        r"\b(?:const|let)\s+([A-Za-z_$][\w$]*)\s*=\s*"
        + re.escape(factory)
        + r"\s*\("
    )
    direct_factory_state = (
        re.escape(factory)
        + r"\s*\(\s*\)\s*\."
        + re.escape(state_member)
    )
    for root_value in roots:
        root = ROOT / str(root_value)
        if not root.exists():
            continue
        candidates = [root] if root.is_file() else root.rglob("*")
        for path in candidates:
            if (
                not path.is_file()
                or path.suffix not in {".ts", ".vue"}
                or "__tests__" in path.parts
            ):
                continue
            relative = path.relative_to(ROOT).as_posix()
            if relative == owner_path:
                continue
            text = path.read_text(encoding="utf-8")
            bindings = set(binding_pattern.findall(text))

            # Follow simple store aliases to closure. Without this, adding
            # ``const other = mission`` would make the same raw write invisible.
            changed = True
            while changed:
                changed = False
                for alias, source in re.findall(
                    r"\b(?:const|let)\s+([A-Za-z_$][\w$]*)\s*=\s*"
                    r"([A-Za-z_$][\w$]*)\s*(?:;|$)",
                    text,
                    flags=re.MULTILINE,
                ):
                    if source in bindings and alias not in bindings:
                        bindings.add(alias)
                        changed = True

            direct_patterns: list[tuple[str, re.Pattern[str]]] = [
                (
                    "whole-state direct-factory Object.assign",
                    re.compile(
                        r"\bObject\.assign\s*\(\s*"
                        + direct_factory_state
                        + r"\s*,"
                    ),
                ),
                (
                    "whole-state direct-factory assignment",
                    re.compile(r"\b" + direct_factory_state + r"\s*=(?!=)"),
                ),
            ]
            for field in protected:
                direct_patterns.append(
                    (
                        f"protected direct-factory field {field!r} assignment",
                        re.compile(
                            r"\b"
                            + direct_factory_state
                            + r"(?:\."
                            + re.escape(field)
                            + r"|\[['\"]"
                            + re.escape(field)
                            + r"['\"]\])\s*=(?!=)"
                        ),
                    )
                )
            for kind, pattern in direct_patterns:
                for match in pattern.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    issues.append(
                        f"[{guard_id}] {kind} at {relative}:{line}; "
                        f"route snapshot hydration through {factory}().{safe_call}"
                    )

            # Destructuring a setup-store state member returns the underlying
            # object. It is still a writable hydration route even without a
            # named store binding or storeToRefs().
            destructured_pattern = re.compile(
                r"\b(?:const|let)\s*\{\s*"
                + re.escape(state_member)
                + r"(?:\s*:\s*([A-Za-z_$][\w$]*))?[^}]*\}\s*=\s*"
                + re.escape(factory)
                + r"\s*\("
            )
            for alias in destructured_pattern.findall(text):
                member_name = alias or state_member
                member_state = re.escape(member_name)
                destructured_patterns: list[tuple[str, re.Pattern[str]]] = [
                    (
                        "whole-state destructured Object.assign",
                        re.compile(
                            r"\bObject\.assign\s*\(\s*" + member_state + r"\s*,"
                        ),
                    ),
                ]
                for field in protected:
                    destructured_patterns.append(
                        (
                            f"protected destructured field {field!r} assignment",
                            re.compile(
                                r"\b"
                                + member_state
                                + r"(?:\."
                                + re.escape(field)
                                + r"|\[['\"]"
                                + re.escape(field)
                                + r"['\"]\])\s*=(?!=)"
                            ),
                        )
                    )
                for kind, pattern in destructured_patterns:
                    for match in pattern.finditer(text):
                        line = text.count("\n", 0, match.start()) + 1
                        issues.append(
                            f"[{guard_id}] {kind} at {relative}:{line}; "
                            f"route snapshot hydration through {factory}().{safe_call}"
                        )

            for binding in sorted(bindings):
                escaped = re.escape(binding)
                state = escaped + r"\." + re.escape(state_member)
                patterns: list[tuple[str, re.Pattern[str]]] = [
                    (
                        "whole-state Object.assign",
                        re.compile(r"\bObject\.assign\s*\(\s*" + state + r"\s*,"),
                    ),
                    (
                        "whole-state direct assignment",
                        re.compile(r"\b" + state + r"\s*=(?!=)"),
                    ),
                ]
                for field in protected:
                    patterns.append(
                        (
                            f"protected field {field!r} direct assignment",
                            re.compile(
                                r"\b"
                                + state
                                + r"(?:\."
                                + re.escape(field)
                                + r"|\[['\"]"
                                + re.escape(field)
                                + r"['\"]\])\s*=(?!=)"
                            ),
                        )
                    )

                alias_pattern = re.compile(
                    r"\b(?:const|let)\s*\{\s*"
                    + re.escape(state_member)
                    + r"(?:\s*:\s*([A-Za-z_$][\w$]*))?[^}]*\}\s*="
                    r"\s*storeToRefs\s*\(\s*"
                    + escaped
                    + r"\s*\)"
                )
                for alias in alias_pattern.findall(text):
                    ref_name = alias or state_member
                    ref_state = re.escape(ref_name) + r"\.value"
                    patterns.extend(
                        [
                            (
                                "whole-state ref Object.assign",
                                re.compile(
                                    r"\bObject\.assign\s*\(\s*" + ref_state + r"\s*,"
                                ),
                            ),
                            (
                                "whole-state ref direct assignment",
                                re.compile(r"\b" + ref_state + r"\s*=(?!=)"),
                            ),
                        ]
                    )
                    for field in protected:
                        patterns.append(
                            (
                                f"protected ref field {field!r} direct assignment",
                                re.compile(
                                    r"\b"
                                    + ref_state
                                    + r"\."
                                    + re.escape(field)
                                    + r"\s*=(?!=)"
                                ),
                            )
                        )

                for kind, pattern in patterns:
                    for match in pattern.finditer(text):
                        line = text.count("\n", 0, match.start()) + 1
                        issues.append(
                            f"[{guard_id}] {kind} at {relative}:{line}; "
                            f"route snapshot hydration through {binding}.{safe_call}"
                        )
    return issues


def _contains_discriminator_field(node: ast.AST | None) -> bool:
    if node is None:
        return False
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func_name = child.func.id if isinstance(child.func, ast.Name) else None
        if func_name != "Field":
            continue
        if any(keyword.arg == "discriminator" for keyword in child.keywords):
            return True
    return False


def _discover_python_candidates() -> dict[str, str]:
    """Discover every backend shape that could hide a variant transition.

    The heuristic deliberately over-approximates: false positives are kept in
    the registry with a closed-taxonomy disposition. That makes a newly added
    pair impossible to overlook while avoiding policy guesses in the gate.
    """
    discovered: dict[str, str] = {}
    root = ROOT / "py_glue/m13_py/server"
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for statement in tree.body:
            alias: str | None = None
            annotation: ast.AST | None = None
            value: ast.AST | None = None
            if isinstance(statement, ast.AnnAssign) and isinstance(
                statement.target, ast.Name
            ):
                alias = statement.target.id
                annotation = statement.annotation
                value = statement.value
            elif (
                isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
            ):
                alias = statement.targets[0].id
                value = statement.value
            if alias is not None and (
                _contains_discriminator_field(annotation)
                or _contains_discriminator_field(value)
            ):
                key = f"{relative}::{alias}::embedded_union"
                discovered[key] = f"{relative}:{alias}"
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            fields: dict[str, ast.AnnAssign] = {}
            for statement in node.body:
                if isinstance(statement, ast.AnnAssign) and isinstance(
                    statement.target, ast.Name
                ):
                    fields[statement.target.id] = statement
            discriminators = sorted(set(fields) & DISC_FIELD_NAMES)
            payloads = sorted(set(fields) & PAYLOAD_FIELD_NAMES)
            if discriminators and payloads:
                key = f"{relative}::{node.name}::pair"
                discovered[key] = f"{relative}:class {node.name}"
            for field_name, statement in fields.items():
                if _contains_discriminator_field(statement.annotation) or _contains_discriminator_field(
                    statement.value
                ):
                    key = f"{relative}::{node.name}.{field_name}::embedded_union"
                    discovered[key] = f"{relative}:class {node.name}"
    return discovered


def _validate_audit_inventory(
    data: dict[str, Any], contract_ids: set[str]
) -> list[str]:
    issues: list[str] = []
    taxonomy = data.get("taxonomy", {})
    allowed = set(taxonomy.get("audit_disposition", []))
    raw = data.get("audit_inventory")
    if not isinstance(raw, list):
        return ["registry audit_inventory must be a list"]

    registered: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(raw):
        prefix = f"[audit_inventory[{index}]]"
        if not isinstance(item, dict):
            issues.append(f"{prefix} must be a mapping")
            continue
        key = item.get("candidate_key")
        if not isinstance(key, str) or not key:
            issues.append(f"{prefix} candidate_key must be non-empty")
            continue
        if key in registered:
            issues.append(f"{prefix} duplicate candidate_key {key!r}")
        registered[key] = item
        disposition = item.get("disposition")
        if disposition not in allowed:
            issues.append(f"{prefix} invalid disposition {disposition!r}")
        if not isinstance(item.get("rationale"), str) or not item["rationale"].strip():
            issues.append(f"{prefix} rationale must be non-empty")
        issues.extend(_validate_path_ref(key, "source_ref", item.get("source_ref")))
        contract_id = item.get("contract_id")
        if disposition == "mutable_pair_contract":
            if contract_id not in contract_ids:
                issues.append(
                    f"{prefix} mutable_pair_contract references unknown contract "
                    f"{contract_id!r}"
                )
        elif contract_id is not None:
            issues.append(f"{prefix} non-contract disposition must not set contract_id")
        if disposition == "audit_debt":
            for field in ("tracker", "remove_by_session"):
                if not isinstance(item.get(field), str) or not item[field].strip():
                    issues.append(f"{prefix} audit_debt requires {field}")
            remove_by = item.get("remove_by_session")
            if isinstance(remove_by, str) and not SESSION_RE.match(remove_by):
                issues.append(f"{prefix} remove_by_session must match ^J-...")

    discovered = _discover_python_candidates()
    missing = sorted(set(discovered) - set(registered))
    stale = sorted(set(registered) - set(discovered))
    for key in missing:
        issues.append(
            f"[audit_inventory] unclassified discovered candidate {key!r}; "
            f"source {discovered[key]!r}"
        )
    for key in stale:
        issues.append(f"[audit_inventory] stale candidate_key {key!r}")
    for key in sorted(set(registered) & set(discovered)):
        if registered[key].get("source_ref") != discovered[key]:
            issues.append(
                f"[audit_inventory] candidate {key!r} source_ref must equal "
                f"the AST-derived reference {discovered[key]!r}"
            )
    return issues


def run_audit(registry_path: Path | None = None) -> dict[str, Any]:
    data = _load(registry_path or REGISTRY_PATH)
    issues: list[str] = []
    if data.get("schema_version") != 4:
        issues.append("registry schema_version must equal 4")

    taxonomy = data.get("taxonomy")
    if not isinstance(taxonomy, dict):
        issues.append("registry must declare taxonomy")
        taxonomy = {}
    allowed_status = set(taxonomy.get("status", []))
    allowed_policy = set(taxonomy.get("payload_policy", []))

    entries_raw = data.get("entries", [])
    if not isinstance(entries_raw, list) or not entries_raw:
        issues.append("registry entries must be a non-empty list")
        entries: list[dict[str, Any]] = []
    else:
        entries = [item for item in entries_raw if isinstance(item, dict)]
        if len(entries) != len(entries_raw):
            issues.append("every registry entry must be a mapping")

    seen_ids: set[str] = set()
    for entry in entries:
        entry_id = str(entry.get("id", "<unknown-id>"))
        if entry_id in seen_ids:
            issues.append(f"[{entry_id}] duplicate contract id")
        seen_ids.add(entry_id)

        required = {
            "id",
            "state_type_ref",
            "discriminator_field",
            "payload_field",
            "payload_policy",
            "status",
            "canonical_variant_source_ref",
            "typed_variant_map_ref",
            "generated_by_ref",
            "transition_helper_ref",
            "hydration_reconciler_ref",
            "store_update_guard_ref",
            "backend_transition_guard_ref",
            "backend_validator_refs",
            "transition_entrypoints",
            "hydration_entrypoints",
            "tests",
        }
        missing = required - set(entry)
        if missing:
            issues.append(f"[{entry_id}] missing required fields: {sorted(missing)}")
            continue

        if entry.get("status") not in allowed_status:
            issues.append(f"[{entry_id}] invalid status {entry.get('status')!r}")
        if entry.get("payload_policy") not in allowed_policy:
            issues.append(
                f"[{entry_id}] invalid payload_policy {entry.get('payload_policy')!r}"
            )
        if entry.get("status") == "transition_debt":
            for field in ("tracker", "remove_by_session"):
                if not isinstance(entry.get(field), str) or not entry[field].strip():
                    issues.append(f"[{entry_id}] transition_debt requires {field}")

        for field in (
            "state_type_ref",
            "canonical_variant_source_ref",
            "typed_variant_map_ref",
            "generated_by_ref",
            "transition_helper_ref",
            "hydration_reconciler_ref",
            "store_update_guard_ref",
            "backend_transition_guard_ref",
        ):
            issues.extend(_validate_path_ref(entry_id, field, entry.get(field)))

        backend_refs = entry.get("backend_validator_refs")
        if not isinstance(backend_refs, list) or not backend_refs:
            issues.append(f"[{entry_id}] backend_validator_refs must be non-empty")
        else:
            for ref in backend_refs:
                issues.extend(_validate_path_ref(entry_id, "backend_validator_refs", ref))

        for field in ("transition_entrypoints", "hydration_entrypoints"):
            points = entry.get(field)
            if not isinstance(points, list) or not points:
                issues.append(f"[{entry_id}] {field} must be non-empty")
                continue
            for point in points:
                issues.extend(_validate_entrypoint(entry_id, field, point))

        tests = entry.get("tests")
        if not isinstance(tests, dict):
            issues.append(f"[{entry_id}] tests must be a mapping")
        else:
            missing_tests = REQUIRED_TEST_CASES - set(tests)
            if missing_tests:
                issues.append(
                    f"[{entry_id}] missing transition proof cases: {sorted(missing_tests)}"
                )
            for case, ref in tests.items():
                issues.extend(_validate_path_ref(entry_id, f"tests.{case}", ref))

    issues.extend(_validate_exemptions(data))
    issues.extend(_validate_scan_scope(data))
    issues.extend(_validate_audit_inventory(data, seen_ids))
    issues.extend(_validate_hydration_guards(data, seen_ids))
    issues.extend(_scan_raw_spread_transitions(data, entries))
    # The generated union is the founding contract's cross-language closure.
    # Keep this independent from registry refs so stale bytes cannot pass just
    # because the file and fragment still exist.
    issues.extend(_validate_codegen())

    return {
        "summary": {
            "contracts": len(entries),
            "enforced": sum(1 for item in entries if item.get("status") == "enforced"),
            "transition_debt": sum(
                1 for item in entries if item.get("status") == "transition_debt"
            ),
            "issues": len(issues),
            "audited_candidates": len(data.get("audit_inventory", []))
            if isinstance(data.get("audit_inventory"), list)
            else 0,
        },
        "issues": issues,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--json", action="store_true")
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    args = parser.parse_args(argv)

    result = run_audit(args.registry)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for issue in result["issues"]:
            print(f"F115: {issue}")
        summary = result["summary"]
        print(
            "Rule #115 discriminator-transition closure: "
            f"{summary['contracts']} contract(s), {summary['enforced']} enforced, "
            f"{summary['transition_debt']} debt, "
            f"{summary['audited_candidates']} audited candidate(s), "
            f"{summary['issues']} issue(s)"
        )
    if args.report or args.json:
        return 0
    return 1 if result["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
