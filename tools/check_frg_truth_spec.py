#!/usr/bin/env python3
"""Fail-closed Phase-0A gate for the source-backed FRG legacy truth spec.

The gate deliberately does not execute the historical MEX.  It verifies that
every accepted claim is anchored to immutable legacy bytes, that recovered
BL5T1 bytes match their original source hashes while unresolved transcript and
toolchain provenance remain explicit, that reset-state hazards are inventoried,
that the fail-closed G0 recovery decision cannot be promoted into a parity
claim, and that G0-G10 have canonical debt rows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
from pathlib import Path
from typing import Any

import yaml

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from frg_runtime_io_closure import (  # noqa: E402
    RuntimeIoClosureError,
    capture_runtime_io_closure,
    runtime_io_summary,
)
from recover_frg_legacy_snapshot import verify_bundle  # noqa: E402
from mock_debt_registry import load_mock_debt  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = Path("docs/system/FRG_LEGACY_TRUTH_SPEC_R2.yaml")
DEFAULT_MANIFEST = Path("docs/system/FRG_LEGACY_SNAPSHOT_MANIFEST.yaml")
DEFAULT_DEPS = Path("docs/system/FRG_LEGACY_DEPENDENCY_INVENTORY.yaml")
DEFAULT_STATE = Path("docs/system/FRG_LEGACY_STATE_INVENTORY.yaml")
DEFAULT_DEBT = Path("docs/system/MOCK_DEBT.yaml")
DEFAULT_RAW_BUNDLE = Path("data/reference_oracles/raj_v4_bl5t1/RAW_BUNDLE_MANIFEST.yaml")
DEFAULT_G0_DECISION = Path("docs/system/FRG_G0_RECOVERY_DECISION.yaml")
DEFAULT_PORTABLE_DIAGNOSTIC = Path("docs/system/FRG_PORTABLE_DIAGNOSTIC_CONTRACT.yaml")
DEFAULT_PORTABLE_REPORT = Path("docs/system/FRG_PORTABLE_DIAGNOSTIC_REPORT.json")
DEFAULT_PORTABLE_SOURCE_CLOSURE = Path("docs/system/FRG_PORTABLE_DIAGNOSTIC_SOURCE_CLOSURE.yaml")
DEFAULT_PORTABLE_RUNTIME_IO_CLOSURE = Path(
    "docs/system/FRG_PORTABLE_DIAGNOSTIC_RUNTIME_IO_CLOSURE.yaml"
)
DEFAULT_PORTABLE_DYNAMIC_IO_PROVENANCE = Path(
    "docs/system/FRG_PORTABLE_DIAGNOSTIC_DYNAMIC_IO_PROVENANCE.yaml"
)

REQUIRED_FACTS = {
    "cadence.base_frequency",
    "cadence.integrator_step_coupled_to_freq",
    "cadence.output_callback_separate_from_rhs",
    "cadence.gill_four_substages",
    "cadence.gill_callback_order",
    "cadence.gill_duplicate_rhs_timestamps",
    "phase.priority_order",
    "q.law_piecewise_ground_speed",
    "q.plant_air_relative_pa",
    "actuator.fifo_selection",
    "actuator.second_order_servo",
    "actuator.second_order_rhs",
    "output.command_then_fifo",
    "output.priority_saturation_and_mixing",
    "terminal.dispatch_identity",
    "filter.phase_dependent_order",
    "config.declared_defaults",
    "config.guidance_declared_defaults",
    "config.initialized_overrides",
    "config.runtime_mex_overrides",
    "config.bl5t1_effective_unknown",
    "reset.mex_entry_makezero",
    "reset.makezero_incomplete",
}

REQUIRED_STATES = {
    "state.fifo.indices_3_11",
    "state.guidance.Npn",
    "state.guidance.tau_pn1",
    "state.guidance.impact_angle1",
    "state.guidance.start_flg",
    "state.guidance.flgs_5",
    "state.guidance.flgm_5",
}

REQUIRED_GAPS = {
    "G0", "G1", "G2", "G3", "G4", "G5", "G6",
    "G7a/G7b", "G8a/G8b/G8c",
    "G9a/G9b/G9c/G9d/G9e/G9f/G9g/G9h", "G10",
}


class GateInputError(ValueError):
    """A malformed gate input, reported as a normal fail-closed finding."""


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise GateInputError(f"cannot load {path}: {type(exc).__name__}: {exc}") from exc
    if not isinstance(value, dict):
        raise GateInputError(f"{path} must contain a YAML mapping")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def discover_legacy_root(root: Path, suffix: str) -> Path:
    matches = sorted(path for path in root.iterdir() if path.is_dir() and path.name.endswith(suffix))
    if len(matches) != 1:
        raise GateInputError(
            f"expected exactly one top-level legacy directory ending {suffix!r}; found {len(matches)}"
        )
    return matches[0]


def _resolve_location(root: Path, legacy_root: Path, location: str) -> Path:
    if location.startswith("legacy:"):
        relative = location.removeprefix("legacy:")
        if not relative or "/" in relative or "\\" in relative:
            raise GateInputError(f"legacy location must name one top-level file: {location}")
        return legacy_root / relative
    if location.startswith("repo:"):
        relative = location.removeprefix("repo:")
        candidate = (root / relative).resolve()
        if root.resolve() not in candidate.parents:
            raise GateInputError(f"repository location escapes root: {location}")
        return candidate
    raise GateInputError(f"unknown location prefix: {location!r}")


def _require_taxonomy(document: dict[str, Any], fields: tuple[str, ...], label: str) -> list[str]:
    findings: list[str] = []
    taxonomy = document.get("taxonomy")
    if not isinstance(taxonomy, dict):
        return [f"{label}: missing taxonomy mapping"]
    for field in fields:
        values = taxonomy.get(field)
        if not isinstance(values, list) or not values or len(values) != len(set(values)):
            findings.append(f"{label}: taxonomy.{field} must be a non-empty unique list")
    return findings


def check_manifest(root: Path, legacy_root: Path, manifest: dict[str, Any]) -> list[str]:
    findings = _require_taxonomy(manifest, ("kind", "verification"), "manifest")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return findings + ["manifest: artifacts must be a non-empty list"]
    seen: set[str] = set()
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            findings.append("manifest: artifact entry is not a mapping")
            continue
        artifact_id = artifact.get("id")
        if not isinstance(artifact_id, str) or not artifact_id or artifact_id in seen:
            findings.append(f"manifest: invalid or duplicate artifact id {artifact_id!r}")
            continue
        seen.add(artifact_id)
        try:
            path = _resolve_location(root, legacy_root, str(artifact.get("location", "")))
        except GateInputError as exc:
            findings.append(f"manifest:{artifact_id}: {exc}")
            continue
        if not path.is_file():
            findings.append(f"manifest:{artifact_id}: missing file {path}")
            continue
        verification = artifact.get("verification")
        if verification not in manifest.get("taxonomy", {}).get("verification", []):
            findings.append(f"manifest:{artifact_id}: unknown verification {verification!r}")
            continue
        if verification == "strict_current":
            actual_hash = _sha256(path)
            actual_size = path.stat().st_size
            actual_mode = f"{stat.S_IMODE(path.stat().st_mode):04o}"
            if artifact.get("sha256") != actual_hash:
                findings.append(f"manifest:{artifact_id}: SHA-256 drift")
            if artifact.get("size_bytes") != actual_size:
                findings.append(f"manifest:{artifact_id}: size drift")
            if artifact.get("mode") != actual_mode:
                findings.append(f"manifest:{artifact_id}: mode drift ({actual_mode})")
    isolation = manifest.get("isolation", {})
    if isolation.get("historical_binary_read_only") is not True:
        findings.append("manifest: historical binary isolation must be read-only")
    return findings


def _parse_line_range(value: Any) -> tuple[int, int]:
    if not isinstance(value, str) or re.fullmatch(r"[1-9]\d*-[1-9]\d*", value) is None:
        raise GateInputError(f"invalid source line range {value!r}")
    start_text, end_text = value.split("-", 1)
    start, end = int(start_text), int(end_text)
    if start > end:
        raise GateInputError(f"reversed source line range {value!r}")
    return start, end


def _check_anchor(
    root: Path,
    legacy_root: Path,
    entry: dict[str, Any],
    label: str,
) -> list[str]:
    findings: list[str] = []
    try:
        path = _resolve_location(root, legacy_root, str(entry.get("source", "")))
        start, end = _parse_line_range(entry.get("line"))
    except GateInputError as exc:
        return [f"{label}: {exc}"]
    if not path.is_file():
        return [f"{label}: source is missing: {path}"]
    actual_hash = _sha256(path)
    if entry.get("source_hash") != actual_hash:
        findings.append(f"{label}: source hash drift")
    lines = path.read_text(encoding="utf-8", errors="strict").splitlines()
    if end > len(lines):
        return findings + [f"{label}: source line range exceeds {len(lines)} lines"]
    excerpt = "\n".join(lines[start - 1:end])
    tokens = entry.get("proof_tokens")
    if not isinstance(tokens, list) or not tokens or not all(isinstance(token, str) and token for token in tokens):
        findings.append(f"{label}: proof_tokens must be a non-empty string list")
    else:
        for token in tokens:
            if token not in excerpt:
                findings.append(f"{label}: proof token absent from anchored lines: {token!r}")
    return findings


def check_forbidden_claims(spec: dict[str, Any]) -> list[str]:
    findings: list[str] = []
    rules = spec.get("forbidden_legacy_claims")
    facts = spec.get("facts")
    if not isinstance(rules, list) or not rules:
        return ["spec: forbidden_legacy_claims must be a non-empty list"]
    if not isinstance(facts, list):
        return ["spec: facts must be a list"]
    fact_ids = {fact.get("semantic_id") for fact in facts if isinstance(fact, dict)}
    for rule in rules:
        if not isinstance(rule, dict):
            findings.append("spec: forbidden claim rule is not a mapping")
            continue
        rule_id = rule.get("id", "<unknown>")
        replacement = rule.get("replacement_semantic_id")
        if replacement not in fact_ids:
            findings.append(f"spec:{rule_id}: replacement fact {replacement!r} is missing")
        try:
            pattern = re.compile(str(rule.get("pattern", "")), re.IGNORECASE)
        except re.error as exc:
            findings.append(f"spec:{rule_id}: malformed regex: {exc}")
            continue
        for fact in facts:
            if isinstance(fact, dict) and pattern.search(str(fact.get("claim", ""))):
                findings.append(f"spec:{fact.get('semantic_id')}: forbidden stale claim {rule_id}")
    return findings


def check_spec(root: Path, legacy_root: Path, spec: dict[str, Any]) -> list[str]:
    findings = _require_taxonomy(spec, ("fact_status",), "spec")
    facts = spec.get("facts")
    if not isinstance(facts, list):
        return findings + ["spec: facts must be a list"]
    fact_ids: list[str] = []
    allowed_status = spec.get("taxonomy", {}).get("fact_status", [])
    for fact in facts:
        if not isinstance(fact, dict):
            findings.append("spec: fact entry is not a mapping")
            continue
        semantic_id = fact.get("semantic_id")
        if not isinstance(semantic_id, str) or not semantic_id:
            findings.append("spec: fact has no semantic_id")
            continue
        fact_ids.append(semantic_id)
        if not isinstance(fact.get("claim"), str) or not fact["claim"].strip():
            findings.append(f"spec:{semantic_id}: empty claim")
        if fact.get("status") not in allowed_status:
            findings.append(f"spec:{semantic_id}: invalid fact status {fact.get('status')!r}")
        findings.extend(_check_anchor(root, legacy_root, fact, f"spec:{semantic_id}"))
    duplicates = sorted({item for item in fact_ids if fact_ids.count(item) > 1})
    if duplicates:
        findings.append(f"spec: duplicate semantic ids: {duplicates}")
    missing = sorted(REQUIRED_FACTS - set(fact_ids))
    if missing:
        findings.append(f"spec: missing required semantic ids: {missing}")
    findings.extend(check_forbidden_claims(spec))
    return findings


def check_dependencies(
    root: Path,
    legacy_root: Path,
    dependencies: dict[str, Any],
    spec: dict[str, Any],
) -> list[str]:
    findings = _require_taxonomy(dependencies, ("status", "origin", "required_by"), "dependencies")
    if dependencies.get("unlisted_input_policy") != "missing_and_blocks_0B_until_transcript_binds_exact_bytes":
        findings.append("dependencies: unlisted inputs must fail closed until the BL5T1 transcript binds exact bytes")
    entries = dependencies.get("entries")
    if not isinstance(entries, list) or not entries:
        return findings + ["dependencies: entries must be a non-empty list"]
    blockers: set[str] = set()
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            findings.append("dependencies: entry is not a mapping")
            continue
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id or entry_id in seen:
            findings.append(f"dependencies: invalid or duplicate id {entry_id!r}")
            continue
        seen.add(entry_id)
        status_value = entry.get("status")
        if status_value not in dependencies.get("taxonomy", {}).get("status", []):
            findings.append(f"dependencies:{entry_id}: invalid status {status_value!r}")
        if entry.get("blocks_0B") is True:
            blockers.add(entry_id)
        if entry.get("present") is True:
            try:
                path = _resolve_location(root, legacy_root, str(entry.get("path", "")))
            except GateInputError as exc:
                findings.append(f"dependencies:{entry_id}: {exc}")
                continue
            if not path.is_file():
                findings.append(f"dependencies:{entry_id}: declared-present file is missing")
                continue
            if entry.get("hash") != _sha256(path):
                findings.append(f"dependencies:{entry_id}: SHA-256 drift")
            if entry.get("size") != path.stat().st_size:
                findings.append(f"dependencies:{entry_id}: size drift")
        elif entry.get("present") is False:
            if status_value != "missing":
                findings.append(f"dependencies:{entry_id}: absent entry must have status=missing")
            if entry.get("path") is not None or entry.get("hash") is not None or entry.get("size") is not None:
                findings.append(f"dependencies:{entry_id}: missing bytes must not be guessed")
            if not isinstance(entry.get("missing_reason"), str) or not entry["missing_reason"].strip():
                findings.append(f"dependencies:{entry_id}: missing_reason is required")
        else:
            findings.append(f"dependencies:{entry_id}: present must be true or false")
    declared_blockers = set(spec.get("readiness_blockers", []))
    if blockers != declared_blockers:
        findings.append(
            f"readiness: blocker mismatch; inventory={sorted(blockers)} spec={sorted(declared_blockers)}"
        )
    expected_ready = not blockers
    if dependencies.get("ready_for_0B") is not expected_ready:
        findings.append("dependencies: ready_for_0B disagrees with blocking dependencies")
    if spec.get("ready_for_0B") is not expected_ready:
        findings.append("spec: ready_for_0B disagrees with blocking dependencies")
    return findings


def check_g0_recovery_decision(
    decision: dict[str, Any],
    dependencies: dict[str, Any],
    spec: dict[str, Any],
) -> list[str]:
    findings = _require_taxonomy(
        decision,
        ("g0_status", "evidence_class", "disposition", "secondary_evidence_role"),
        "g0 decision",
    )
    if decision.get("g0_status") != "BLOCKED_INDEFINITE":
        findings.append("g0 decision: exhaustive recovery must remain BLOCKED_INDEFINITE")
    if decision.get("ready_for_0B") is not False:
        findings.append("g0 decision: ready_for_0B must remain false")
    if spec.get("g0_decision") != decision.get("g0_status"):
        findings.append("g0 decision: truth spec status disagrees with decision record")
    if dependencies.get("g0_decision") != decision.get("g0_status"):
        findings.append("g0 decision: dependency inventory status disagrees with decision record")

    impact = decision.get("operational_impact")
    if not isinstance(impact, dict) or any(
        impact.get(field) is not True
        for field in ("prevents_phase_0B", "prevents_milestone_a", "prevents_parity_badge")
    ):
        findings.append("g0 decision: operational impact must block Phase 0B, Milestone A, and parity badges")

    secondary = decision.get("secondary_evidence")
    if not isinstance(secondary, dict):
        findings.append("g0 decision: secondary_evidence mapping is required")
    else:
        if secondary.get("role") != "diagnostic_only":
            findings.append("g0 decision: portable/secondary evidence must remain diagnostic_only")
        forbidden = secondary.get("forbidden_claims")
        required_forbidden = {"historical_oracle", "v4_parity", "milestone_a_acceptance", "parity_badge"}
        if not isinstance(forbidden, list) or not required_forbidden.issubset(forbidden):
            findings.append("g0 decision: secondary evidence must explicitly forbid oracle/parity promotion")

    entries = dependencies.get("entries")
    blockers = {
        entry.get("id")
        for entry in entries if isinstance(entry, dict) and entry.get("blocks_0B") is True
    } if isinstance(entries, list) else set()
    unresolved = decision.get("unresolved_dependencies")
    if not isinstance(unresolved, list) or set(unresolved) != blockers:
        findings.append("g0 decision: unresolved dependencies must equal the live Phase 0B blockers")

    evidence = decision.get("evidence")
    allowed_classes = decision.get("taxonomy", {}).get("evidence_class", [])
    allowed_dispositions = decision.get("taxonomy", {}).get("disposition", [])
    if not isinstance(evidence, list) or not evidence:
        findings.append("g0 decision: evidence must be a non-empty list")
    else:
        seen: set[str] = set()
        for entry in evidence:
            if not isinstance(entry, dict):
                findings.append("g0 decision: evidence entry is not a mapping")
                continue
            entry_id = entry.get("id")
            if not isinstance(entry_id, str) or not entry_id or entry_id in seen:
                findings.append(f"g0 decision: invalid or duplicate evidence id {entry_id!r}")
                continue
            seen.add(entry_id)
            if entry.get("evidence_class") not in allowed_classes:
                findings.append(f"g0 decision:{entry_id}: invalid evidence_class")
            if entry.get("disposition") not in allowed_dispositions:
                findings.append(f"g0 decision:{entry_id}: invalid disposition")
    return findings


def check_portable_diagnostic_contract(
    contract: dict[str, Any],
    decision: dict[str, Any],
) -> list[str]:
    findings = _require_taxonomy(contract, ("status", "blocker"), "portable diagnostic")
    if contract.get("contract_id") != "J-FRG-PORTABLE-DIAGNOSTIC-INSTRUMENTATION":
        findings.append("portable diagnostic: canonical contract_id is required")
    if contract.get("lane") != "portable_diagnostic":
        findings.append("portable diagnostic: lane must remain portable_diagnostic")
    if contract.get("claim_class") != "diagnostic_only":
        findings.append("portable diagnostic: claim_class must remain diagnostic_only")
    if contract.get("g0_required_status") != decision.get("g0_status"):
        findings.append("portable diagnostic: G0 status must match the recovery decision")
    eligibility = contract.get("eligibility")
    forbidden_promotions = ("historical_oracle", "v4_parity", "milestone_a", "parity_badge")
    if not isinstance(eligibility, dict) or any(eligibility.get(field) is not False for field in forbidden_promotions):
        findings.append("portable diagnostic: oracle/parity/Milestone-A eligibility must remain false")
    if contract.get("entrypoint") != "tools/run_frg_portable_diagnostic.py":
        findings.append("portable diagnostic: canonical entrypoint is required")
    if contract.get("harness") != "tools/legacy_trace_harness/legacy_trace_main.cpp":
        findings.append("portable diagnostic: canonical harness is required")
    isolation = contract.get("isolation")
    if not isinstance(isolation, dict) or (
        isolation.get("legacy_tree_mutated") is not False
        or isolation.get("build_location") != "temporary_copy"
        or isolation.get("aliases_location") != "temporary_copy"
        or isolation.get("historical_mex_executed") is not False
    ):
        findings.append("portable diagnostic: temporary-copy/read-only isolation is required")
    preflight = contract.get("runtime_preflight")
    if not isinstance(preflight, dict) or (
        preflight.get("required_exact_legacy_inputs") != ["target3.dat", "launchp.dat"]
        or preflight.get("missing_input_action") != "refuse_main1_and_emit_run_blocked"
        or preflight.get("substitution_forbidden") is not True
    ):
        findings.append("portable diagnostic: missing runtime inputs must fail closed without substitution")
    freshness = contract.get("freshness")
    expected_environment_paths = [
        "compiler.path", "compiler.version", "build.binary_sha256",
        "build.stdout_sha256", "build.stderr_sha256",
    ]
    expected_source_hashes = [
        "source.mex_sim_h_sha256", "source.harness_sha256", "source.tool_sha256",
        "source.runtime_io_scanner_sha256", "source.dynamic_io_provenance_sha256",
    ]
    if not isinstance(freshness, dict) or (
        freshness.get("gate") != "tools/check_frg_portable_diagnostic_freshness.py"
        or freshness.get("durable_report") != "docs/system/FRG_PORTABLE_DIAGNOSTIC_REPORT.json"
        or freshness.get("reproducibility_runs") != 2
        or freshness.get("same_environment_comparison") != "byte_exact_json"
        or freshness.get("cross_environment_comparison") != "semantic_canonical"
        or freshness.get("environment_sensitive_paths") != expected_environment_paths
        or freshness.get("semantic_source_hashes") != expected_source_hashes
    ):
        findings.append("portable diagnostic: freshness policy must require two exact same-environment builds")
    source_closure = contract.get("source_closure")
    if not isinstance(source_closure, dict) or (
        source_closure.get("manifest") != "docs/system/FRG_PORTABLE_DIAGNOSTIC_SOURCE_CLOSURE.yaml"
        or source_closure.get("discovery") != "compiler_depfile_mmd"
        or source_closure.get("aggregate_encoding") != "canonical_json_sorted_keys_compact"
        or source_closure.get("unlisted_dependency_action") != "fail"
        or source_closure.get("missing_dependency_action") != "fail"
        or source_closure.get("include_all_case_alias_targets") is not True
        or source_closure.get("required_roles") != ["compile_dependency", "case_alias_target"]
    ):
        findings.append("portable diagnostic: source closure must fail on missing or unlisted compiler inputs")
    runtime_io = contract.get("runtime_io_closure")
    if not isinstance(runtime_io, dict) or (
        runtime_io.get("manifest")
        != "docs/system/FRG_PORTABLE_DIAGNOSTIC_RUNTIME_IO_CLOSURE.yaml"
        or runtime_io.get("discovery") != "active_fopen_lexical_scan"
        or runtime_io.get("source_scope") != "legacy_compile_dependencies"
        or runtime_io.get("comment_policy") != "exclude"
        or runtime_io.get("dynamic_path_action") != "refuse_main1_and_emit_run_blocked"
        or runtime_io.get("missing_literal_input_action")
        != "refuse_main1_and_emit_run_blocked"
        or runtime_io.get("escaping_literal_path_action")
        != "refuse_main1_and_emit_run_blocked"
        or runtime_io.get("unlisted_callsite_action") != "fail"
    ):
        findings.append("portable diagnostic: runtime I/O closure must fail closed before main1")
    dynamic_io = contract.get("dynamic_io_provenance")
    if not isinstance(dynamic_io, dict) or dynamic_io != {
        "manifest": "docs/system/FRG_PORTABLE_DIAGNOSTIC_DYNAMIC_IO_PROVENANCE.yaml",
        "runtime_io_aggregate_binding": "required",
        "source_closure_aggregate_binding": "required",
        "unclassified_callsite_action": "fail",
        "unresolved_root_action": "retain_dynamic_runtime_blocker",
        "no_portable_caller_action": "classify_unreachable_not_safe",
    }:
        findings.append("portable diagnostic: dynamic I/O provenance must be complete and fail closed")
    required_fields = contract.get("required_report_fields")
    canonical_fields = {
        "schema_version", "diagnostic_id", "lane", "claim_class", "g0_status",
        "oracle_eligible", "parity_eligible", "milestone_a_eligible", "invocation",
        "source", "source_closure", "runtime_io_closure", "dynamic_io_provenance",
        "compiler", "case_aliases",
        "preflight", "build", "run", "status", "blockers",
    }
    if not isinstance(required_fields, list) or set(required_fields) != canonical_fields:
        findings.append("portable diagnostic: required report schema is incomplete")
    return findings


def _source_closure_aggregate(closure: dict[str, Any]) -> str:
    canonical = {"files": closure.get("files"), "aliases": closure.get("aliases")}
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def check_portable_source_closure(
    root: Path,
    legacy_root: Path,
    manifest: dict[str, Any],
    report: dict[str, Any],
    contract: dict[str, Any],
) -> list[str]:
    findings = _require_taxonomy(manifest, ("role", "alias_role"), "portable source closure")
    if manifest.get("manifest_id") != "J-FRG-PORTABLE-DIAGNOSTIC-SOURCE-CLOSURE":
        findings.append("portable source closure: canonical manifest_id is required")
    if manifest.get("claim_class") != "diagnostic_only":
        findings.append("portable source closure: claim_class must remain diagnostic_only")
    configured_path = contract.get("source_closure", {}).get("manifest")
    if configured_path != "docs/system/FRG_PORTABLE_DIAGNOSTIC_SOURCE_CLOSURE.yaml":
        findings.append("portable source closure: contract manifest path drift")
    closure = manifest.get("closure")
    if not isinstance(closure, dict):
        return findings + ["portable source closure: closure mapping is required"]
    report_summary = report.get("source_closure")
    manifest_summary = {
        field: closure.get(field)
        for field in ("captured", "aggregate_sha256", "file_count", "alias_count")
    }
    if report_summary != manifest_summary:
        findings.append("portable source closure: durable report summary does not mirror the manifest")
    if closure.get("captured") is not True:
        findings.append("portable source closure: compiler dependency capture must be true")

    allowed_roles = manifest.get("taxonomy", {}).get("role", [])
    allowed_alias_roles = manifest.get("taxonomy", {}).get("alias_role", [])
    files = closure.get("files")
    aliases = closure.get("aliases")
    if not isinstance(files, list) or not files:
        return findings + ["portable source closure: files must be a non-empty list"]
    if not isinstance(aliases, list) or not aliases:
        return findings + ["portable source closure: aliases must be a non-empty list"]
    if closure.get("file_count") != len(files) or closure.get("alias_count") != len(aliases):
        findings.append("portable source closure: file/alias counts drift")

    locations: set[str] = set()
    roles_by_location: dict[str, set[str]] = {}
    for entry in files:
        if not isinstance(entry, dict):
            findings.append("portable source closure: file entry is not a mapping")
            continue
        location = entry.get("location")
        if not isinstance(location, str) or not location or location in locations:
            findings.append(f"portable source closure: invalid or duplicate location {location!r}")
            continue
        locations.add(location)
        roles = entry.get("roles")
        if (
            not isinstance(roles, list)
            or not roles
            or len(roles) != len(set(roles))
            or any(role not in allowed_roles for role in roles)
        ):
            findings.append(f"portable source closure:{location}: invalid roles")
            continue
        roles_by_location[location] = set(roles)
        try:
            path = _resolve_location(root, legacy_root, location)
        except GateInputError as exc:
            findings.append(f"portable source closure:{location}: {exc}")
            continue
        if not path.is_file():
            findings.append(f"portable source closure:{location}: dependency is missing")
            continue
        if entry.get("sha256") != _sha256(path):
            findings.append(f"portable source closure:{location}: SHA-256 drift")
        if entry.get("size_bytes") != path.stat().st_size:
            findings.append(f"portable source closure:{location}: size drift")

    seen_aliases: set[str] = set()
    for alias in aliases:
        if not isinstance(alias, dict):
            findings.append("portable source closure: alias entry is not a mapping")
            continue
        alias_name = alias.get("alias")
        target = alias.get("target")
        if not isinstance(alias_name, str) or not alias_name or alias_name in seen_aliases:
            findings.append(f"portable source closure: invalid or duplicate alias {alias_name!r}")
            continue
        seen_aliases.add(alias_name)
        if alias.get("role") not in allowed_alias_roles:
            findings.append(f"portable source closure:{alias_name}: invalid alias role")
        if target not in locations or "case_alias_target" not in roles_by_location.get(str(target), set()):
            findings.append(f"portable source closure:{alias_name}: target lacks case_alias_target coverage")

    required_locations = {
        "legacy:mex_sim.h",
        "repo:tools/legacy_trace_harness/legacy_trace_main.cpp",
    }
    missing_required = sorted(required_locations - locations)
    if missing_required:
        findings.append(f"portable source closure: missing required compiler roots {missing_required}")
    if closure.get("aggregate_sha256") != _source_closure_aggregate(closure):
        findings.append("portable source closure: aggregate SHA-256 drift")
    return findings


def check_portable_runtime_io_closure(
    root: Path,
    legacy_root: Path,
    manifest: dict[str, Any],
    source_manifest: dict[str, Any],
    report: dict[str, Any],
    contract: dict[str, Any],
) -> list[str]:
    findings = _require_taxonomy(
        manifest, ("access", "blocker_reason"), "portable runtime I/O closure"
    )
    if manifest.get("manifest_id") != "J-FRG-PORTABLE-DIAGNOSTIC-RUNTIME-IO-CLOSURE":
        findings.append("portable runtime I/O closure: canonical manifest_id is required")
    if manifest.get("claim_class") != "diagnostic_only":
        findings.append("portable runtime I/O closure: claim_class must remain diagnostic_only")
    discovery = manifest.get("discovery")
    if not isinstance(discovery, dict) or discovery != {
        "source_set": "compiler_depfile_compile_dependencies",
        "location_scope": "legacy",
        "api": "fopen",
        "comments": "excluded",
        "aggregate_encoding": "canonical_json_sorted_keys_compact",
    }:
        findings.append("portable runtime I/O closure: discovery policy drift")
    closure = manifest.get("closure")
    source_closure = source_manifest.get("closure")
    if not isinstance(closure, dict) or not isinstance(source_closure, dict):
        return findings + ["portable runtime I/O closure: closure mappings are required"]
    source_aliases = source_closure.get("aliases")
    if not isinstance(source_aliases, list):
        return findings + ["portable runtime I/O closure: source alias inventory is required"]
    case_aliases = {
        str(entry.get("alias")): str(entry.get("target", "")).removeprefix("legacy:")
        for entry in source_aliases
        if isinstance(entry, dict)
    }
    try:
        live = capture_runtime_io_closure(
            root, legacy_root, source_closure, case_aliases
        )
    except RuntimeIoClosureError as exc:
        return findings + [f"portable runtime I/O closure: discovery failed: {exc}"]
    summary_fields = (
        "captured", "aggregate_sha256", "callsite_count", "literal_path_count",
        "dynamic_path_count", "missing_literal_inputs", "escaping_literal_paths",
        "execution_safe",
    )
    for field in summary_fields:
        if closure.get(field) != live.get(field):
            findings.append(f"portable runtime I/O closure: {field} drift")
    if closure.get("literal_inputs") != live.get("literal_inputs"):
        findings.append("portable runtime I/O closure: literal input inventory drift")
    live_dynamic = [
        {
            field: call[field]
            for field in ("source", "line", "path_expression", "access")
        }
        for call in live["calls"]
        if call["path_kind"] == "dynamic"
    ]
    unresolved = closure.get("unresolved_dynamic_calls")
    if unresolved != live_dynamic:
        findings.append("portable runtime I/O closure: unresolved dynamic call inventory drift")
    allowed_access = manifest.get("taxonomy", {}).get("access", [])
    if isinstance(unresolved, list) and any(
        not isinstance(entry, dict) or entry.get("access") not in allowed_access
        for entry in unresolved
    ):
        findings.append("portable runtime I/O closure: invalid access taxonomy")
    expected_reasons = []
    if live["dynamic_path_count"]:
        expected_reasons.append("dynamic_path_unresolved")
    if live["missing_literal_inputs"]:
        expected_reasons.append("literal_input_missing")
    if live["escaping_literal_paths"]:
        expected_reasons.append("literal_path_escape")
    if closure.get("blocker_reasons") != expected_reasons:
        findings.append("portable runtime I/O closure: blocker reason drift")
    if report.get("runtime_io_closure") != runtime_io_summary(live):
        findings.append("portable runtime I/O closure: durable report summary drift")
    blockers = report.get("blockers", [])
    if live["dynamic_path_count"] and "runtime_io_dynamic_path_unresolved" not in blockers:
        findings.append("portable runtime I/O closure: dynamic path blocker is missing")
    if live["missing_literal_inputs"] and "runtime_io_static_input_missing" not in blockers:
        findings.append("portable runtime I/O closure: missing literal input blocker is missing")
    if live["escaping_literal_paths"] and "runtime_io_literal_path_escape" not in blockers:
        findings.append("portable runtime I/O closure: literal path escape blocker is missing")
    if not live["execution_safe"]:
        run = report.get("run")
        if report.get("status") != "run_blocked" or not isinstance(run, dict) or run.get("attempted") is not False:
            findings.append("portable runtime I/O closure: unsafe inventory must refuse main1")
    return findings


def _dynamic_io_provenance_aggregate(manifest: dict[str, Any]) -> str:
    canonical = {
        "scope": manifest.get("scope"),
        "evidence": manifest.get("evidence"),
        "entries": manifest.get("closure", {}).get("entries"),
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _dynamic_io_provenance_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    closure = manifest.get("closure", {})
    scope = manifest.get("scope", {})
    summary = {
        field: closure.get(field)
        for field in (
            "captured",
            "aggregate_sha256",
            "dynamic_callsite_count",
            "classified_callsite_count",
            "provenance_status_counts",
            "reachability_counts",
            "execution_safe",
        )
    }
    summary["runtime_io_aggregate_sha256"] = scope.get("runtime_io_aggregate_sha256")
    summary["source_closure_aggregate_sha256"] = scope.get(
        "source_closure_aggregate_sha256"
    )
    return summary


def check_portable_dynamic_io_provenance(
    root: Path,
    legacy_root: Path,
    manifest: dict[str, Any],
    runtime_manifest: dict[str, Any],
    source_manifest: dict[str, Any],
    report: dict[str, Any],
    contract: dict[str, Any],
) -> list[str]:
    label = "portable dynamic I/O provenance"
    findings = _require_taxonomy(
        manifest, ("access", "resolution", "reachability", "provenance_status"), label
    )
    if manifest.get("manifest_id") != "J-FRG-PORTABLE-DIAGNOSTIC-DYNAMIC-IO-PROVENANCE":
        findings.append(f"{label}: canonical manifest_id is required")
    if manifest.get("claim_class") != "diagnostic_only":
        findings.append(f"{label}: claim_class must remain diagnostic_only")
    configured = contract.get("dynamic_io_provenance", {}).get("manifest")
    if configured != "docs/system/FRG_PORTABLE_DIAGNOSTIC_DYNAMIC_IO_PROVENANCE.yaml":
        findings.append(f"{label}: contract manifest path drift")

    scope = manifest.get("scope")
    closure = manifest.get("closure")
    runtime_closure = runtime_manifest.get("closure")
    source_closure = source_manifest.get("closure")
    if not all(isinstance(value, dict) for value in (scope, closure, runtime_closure, source_closure)):
        return findings + [f"{label}: scope and closure mappings are required"]
    if scope.get("runtime_io_aggregate_sha256") != runtime_closure.get("aggregate_sha256"):
        findings.append(f"{label}: runtime-I/O aggregate binding drift")
    if scope.get("source_closure_aggregate_sha256") != source_closure.get("aggregate_sha256"):
        findings.append(f"{label}: source-closure aggregate binding drift")
    if scope.get("portable_mode") != "nchoice_3" or scope.get("policy") != (
        "classify_every_dynamic_fopen_without_relaxing_runtime_blockers"
    ):
        findings.append(f"{label}: portable mode or fail-closed policy drift")

    evidence = manifest.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        return findings + [f"{label}: evidence mapping is required"]
    for evidence_id, anchor in evidence.items():
        if not isinstance(evidence_id, str) or not evidence_id or not isinstance(anchor, dict):
            findings.append(f"{label}: malformed evidence anchor {evidence_id!r}")
            continue
        findings.extend(_check_anchor(root, legacy_root, anchor, f"{label}:{evidence_id}"))

    entries = closure.get("entries")
    runtime_entries = runtime_closure.get("unresolved_dynamic_calls")
    if not isinstance(entries, list) or not isinstance(runtime_entries, list):
        return findings + [f"{label}: entry inventories are required"]
    live_keys = [
        (entry.get("source"), entry.get("line"), entry.get("path_expression"), entry.get("access"))
        for entry in runtime_entries if isinstance(entry, dict)
    ]
    classified_keys = [
        (entry.get("source"), entry.get("line"), entry.get("path_expression"), entry.get("access"))
        for entry in entries if isinstance(entry, dict)
    ]
    if classified_keys != live_keys:
        findings.append(f"{label}: classified callsites do not exactly match runtime-I/O discovery")
    if len(classified_keys) != len(set(classified_keys)):
        findings.append(f"{label}: duplicate classified callsite")
    if closure.get("captured") is not True or closure.get("dynamic_callsite_count") != len(live_keys):
        findings.append(f"{label}: dynamic callsite count drift")
    if closure.get("classified_callsite_count") != len(entries):
        findings.append(f"{label}: classified callsite count drift")

    taxonomy = manifest.get("taxonomy", {})
    allowed_access = taxonomy.get("access", [])
    allowed_resolution = taxonomy.get("resolution", [])
    allowed_reachability = taxonomy.get("reachability", [])
    allowed_status = taxonomy.get("provenance_status", [])
    status_counts = {value: 0 for value in allowed_status}
    reachability_counts = {value: 0 for value in allowed_reachability}
    safe_path = re.compile(r"[^/\\]+")
    for index, entry in enumerate(entries):
        entry_label = f"{label}:entry[{index}]"
        if not isinstance(entry, dict):
            findings.append(f"{entry_label}: entry is not a mapping")
            continue
        access = entry.get("access")
        resolution = entry.get("resolution")
        reachability = entry.get("reachability")
        status = entry.get("provenance_status")
        if access not in allowed_access or resolution not in allowed_resolution:
            findings.append(f"{entry_label}: access or resolution taxonomy drift")
        if reachability not in allowed_reachability or status not in allowed_status:
            findings.append(f"{entry_label}: reachability or status taxonomy drift")
        else:
            status_counts[status] += 1
            reachability_counts[reachability] += 1
        resolved_paths = entry.get("resolved_paths")
        unresolved_roots = entry.get("unresolved_roots")
        refs = entry.get("evidence_refs")
        if not isinstance(resolved_paths, list) or any(
            not isinstance(path, str) or not path or safe_path.fullmatch(path) is None
            for path in resolved_paths
        ):
            findings.append(f"{entry_label}: resolved paths must be safe relative basenames")
        if not isinstance(unresolved_roots, list) or any(
            not isinstance(root_name, str) or not root_name for root_name in unresolved_roots
        ):
            findings.append(f"{entry_label}: unresolved root inventory is malformed")
        if not isinstance(refs, list) or not refs or any(ref not in evidence for ref in refs):
            findings.append(f"{entry_label}: evidence reference is missing or unknown")
        if status == "resolved" and (not resolved_paths or unresolved_roots):
            findings.append(f"{entry_label}: resolved provenance is contradictory")
        if status == "partial":
            leaf_paths = entry.get("leaf_paths")
            if (
                resolution != "literal_leaf_unavailable_root"
                or resolved_paths
                or not unresolved_roots
                or not isinstance(leaf_paths, list)
                or not leaf_paths
                or any(not isinstance(path, str) or safe_path.fullmatch(path) is None for path in leaf_paths)
            ):
                findings.append(f"{entry_label}: partial provenance must retain its unavailable root")
        if status == "unreachable" and (
            reachability != "no_portable_caller"
            or resolution not in {"no_portable_caller", "excluded_only_callers"}
            or resolved_paths
            or not unresolved_roots
        ):
            findings.append(f"{entry_label}: unreachable provenance is contradictory")
        if reachability == "current_portable_path" and status != "resolved":
            findings.append(f"{entry_label}: current portable path is not fully resolved")

    if closure.get("provenance_status_counts") != status_counts:
        findings.append(f"{label}: provenance status counts drift")
    if closure.get("reachability_counts") != reachability_counts:
        findings.append(f"{label}: reachability counts drift")
    if closure.get("aggregate_sha256") != _dynamic_io_provenance_aggregate(manifest):
        findings.append(f"{label}: aggregate SHA-256 drift")
    if closure.get("execution_safe") is not False:
        findings.append(f"{label}: classification must not relax execution safety")
    if report.get("dynamic_io_provenance") != _dynamic_io_provenance_summary(manifest):
        findings.append(f"{label}: durable report summary drift")
    blockers = report.get("blockers", [])
    if "runtime_io_dynamic_path_unresolved" not in blockers:
        findings.append(f"{label}: dynamic runtime blocker is missing")
    source_locations = {
        entry.get("location") for entry in source_closure.get("files", []) if isinstance(entry, dict)
    }
    if "legacy:mex_sim.CPP" in source_locations:
        findings.append(f"{label}: excluded MEX caller unexpectedly entered portable source closure")
    return findings


def check_portable_diagnostic_report(
    root: Path,
    report: dict[str, Any],
    contract: dict[str, Any],
    decision: dict[str, Any],
) -> list[str]:
    findings: list[str] = []
    required = contract.get("required_report_fields", [])
    if not isinstance(required, list) or not set(required).issubset(report):
        findings.append("portable report: required fields are missing")
    if report.get("diagnostic_id") != contract.get("contract_id"):
        findings.append("portable report: diagnostic_id disagrees with the contract")
    if report.get("lane") != "portable_diagnostic" or report.get("claim_class") != "diagnostic_only":
        findings.append("portable report: evidence must remain portable diagnostic_only")
    if report.get("g0_status") != decision.get("g0_status"):
        findings.append("portable report: G0 status drift")
    if any(report.get(field) is not False for field in ("oracle_eligible", "parity_eligible", "milestone_a_eligible")):
        findings.append("portable report: oracle/parity/Milestone-A eligibility must remain false")
    status_value = report.get("status")
    if status_value not in contract.get("taxonomy", {}).get("status", []):
        findings.append("portable report: invalid status")
    blockers = report.get("blockers")
    allowed_blockers = contract.get("taxonomy", {}).get("blocker", [])
    if not isinstance(blockers, list) or any(blocker not in allowed_blockers for blocker in blockers):
        findings.append("portable report: invalid blocker")
    preflight = report.get("preflight")
    if not isinstance(preflight, dict) or preflight.get("missing_runtime_inputs") != ["target3.dat", "launchp.dat"]:
        findings.append("portable report: exact missing runtime inputs must remain explicit")
    run = report.get("run")
    if status_value == "run_blocked" and (not isinstance(run, dict) or run.get("attempted") is not False):
        findings.append("portable report: blocked preflight must not execute main1")
    compiler = report.get("compiler")
    if not isinstance(compiler, dict) or (
        not isinstance(compiler.get("path"), str)
        or not compiler.get("path")
        or not isinstance(compiler.get("version"), str)
        or not compiler.get("version")
        or not isinstance(compiler.get("flags"), list)
        or not compiler.get("flags")
    ):
        findings.append("portable report: compiler path, version, and flags are required")
    source = report.get("source")
    harness = root / str(contract.get("harness", ""))
    if not isinstance(source, dict) or not harness.is_file() or source.get("harness_sha256") != _sha256(harness):
        findings.append("portable report: harness hash drift")
    entrypoint = root / str(contract.get("entrypoint", ""))
    if not isinstance(source, dict) or not entrypoint.is_file() or source.get("tool_sha256") != _sha256(entrypoint):
        findings.append("portable report: diagnostic tool hash drift")
    scanner = root / "tools/frg_runtime_io_closure.py"
    if (
        not isinstance(source, dict)
        or not scanner.is_file()
        or source.get("runtime_io_scanner_sha256") != _sha256(scanner)
    ):
        findings.append("portable report: runtime I/O scanner hash drift")
    provenance = root / DEFAULT_PORTABLE_DYNAMIC_IO_PROVENANCE
    if (
        not provenance.is_file()
        or source.get("dynamic_io_provenance_sha256") != _sha256(provenance)
    ):
        findings.append("portable report: dynamic I/O provenance hash drift")
    return findings


def check_state_inventory(root: Path, legacy_root: Path, state: dict[str, Any]) -> list[str]:
    findings = _require_taxonomy(state, ("reset_class", "same_process_class"), "state")
    if state.get("execution_status") != "NOT_EVALUATED":
        findings.append("state: Phase 0A must not claim the historical MEX was executed")
    default_policy = state.get("unlisted_state_policy", {})
    if (
        state.get("coverage") != "universal_by_fail_closed_default"
        or default_policy.get("same_process") != "potential_state_leak"
        or default_policy.get("reset_class") != "not_reset"
    ):
        findings.append("state: unlisted mutable state must default to not-reset/potential-leak")
    entries = state.get("entries")
    if not isinstance(entries, list):
        return findings + ["state: entries must be a list"]
    ids: list[str] = []
    reset_classes = state.get("taxonomy", {}).get("reset_class", [])
    same_process_classes = state.get("taxonomy", {}).get("same_process_class", [])
    for entry in entries:
        if not isinstance(entry, dict):
            findings.append("state: entry is not a mapping")
            continue
        semantic_id = entry.get("semantic_id")
        if not isinstance(semantic_id, str) or not semantic_id:
            findings.append("state: entry has no semantic_id")
            continue
        ids.append(semantic_id)
        if entry.get("reset_class") not in reset_classes:
            findings.append(f"state:{semantic_id}: invalid reset_class")
        if entry.get("same_process") not in same_process_classes:
            findings.append(f"state:{semantic_id}: invalid same_process class")
        for required in ("state", "fresh_process", "reset_owner", "reset_event", "claim"):
            if required not in entry:
                findings.append(f"state:{semantic_id}: missing {required}")
        findings.extend(_check_anchor(root, legacy_root, entry, f"state:{semantic_id}"))
    missing = sorted(REQUIRED_STATES - set(ids))
    if missing:
        findings.append(f"state: missing required semantic ids: {missing}")
    if len(ids) != len(set(ids)):
        findings.append("state: duplicate semantic ids")
    return findings


def check_gap_debt(spec: dict[str, Any], debt: dict[str, Any]) -> list[str]:
    findings: list[str] = []
    mappings = spec.get("gap_debt_mapping")
    entries = debt.get("entries")
    if not isinstance(mappings, list):
        return ["debt reconciliation: gap_debt_mapping must be a list"]
    if not isinstance(entries, list):
        return ["debt reconciliation: MOCK_DEBT entries must be a list"]
    debt_by_id = {
        entry.get("id"): entry
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    }
    mapped_gaps: set[str] = set()
    for mapping in mappings:
        if not isinstance(mapping, dict):
            findings.append("debt reconciliation: mapping is not a dictionary")
            continue
        gap = mapping.get("gap")
        debt_ids = mapping.get("debt_ids")
        if not isinstance(gap, str) or not isinstance(debt_ids, list) or not debt_ids:
            findings.append(f"debt reconciliation: malformed mapping {mapping!r}")
            continue
        mapped_gaps.add(gap)
        accepted_gaps = set(gap.split("/")) | {gap}
        for debt_id in debt_ids:
            entry = debt_by_id.get(debt_id)
            if entry is None:
                findings.append(f"debt reconciliation:{gap}: missing MOCK_DEBT id {debt_id}")
                continue
            if entry.get("governing_gap") not in accepted_gaps:
                findings.append(
                    f"debt reconciliation:{debt_id}: governing_gap {entry.get('governing_gap')!r} does not match {gap}"
                )
            closing_gate = entry.get("closing_gate")
            if not isinstance(closing_gate, str) or not closing_gate.startswith("J-FRG-"):
                findings.append(f"debt reconciliation:{debt_id}: invalid closing_gate")
    missing_gaps = sorted(REQUIRED_GAPS - mapped_gaps)
    if missing_gaps:
        findings.append(f"debt reconciliation: missing gap mappings: {missing_gaps}")
    return findings


def run_checks(
    root: Path = ROOT,
    spec_path: Path = DEFAULT_SPEC,
    manifest_path: Path = DEFAULT_MANIFEST,
    dependency_path: Path = DEFAULT_DEPS,
    state_path: Path = DEFAULT_STATE,
    debt_path: Path = DEFAULT_DEBT,
    g0_decision_path: Path = DEFAULT_G0_DECISION,
    portable_diagnostic_path: Path = DEFAULT_PORTABLE_DIAGNOSTIC,
    portable_report_path: Path = DEFAULT_PORTABLE_REPORT,
    portable_source_closure_path: Path = DEFAULT_PORTABLE_SOURCE_CLOSURE,
    portable_runtime_io_closure_path: Path = DEFAULT_PORTABLE_RUNTIME_IO_CLOSURE,
    portable_dynamic_io_provenance_path: Path = DEFAULT_PORTABLE_DYNAMIC_IO_PROVENANCE,
) -> tuple[list[str], bool]:
    root = root.resolve()
    try:
        spec = _load_yaml(root / spec_path)
        manifest = _load_yaml(root / manifest_path)
        dependencies = _load_yaml(root / dependency_path)
        state = _load_yaml(root / state_path)
        debt = load_mock_debt(root / debt_path, include_archive=True)
        g0_decision = _load_yaml(root / g0_decision_path)
        portable_diagnostic = _load_yaml(root / portable_diagnostic_path)
        portable_report = _load_yaml(root / portable_report_path)
        portable_source_closure = _load_yaml(root / portable_source_closure_path)
        portable_runtime_io_closure = _load_yaml(root / portable_runtime_io_closure_path)
        portable_dynamic_io_provenance = _load_yaml(root / portable_dynamic_io_provenance_path)
        suffix = manifest.get("legacy_root", {}).get("suffix")
        if not isinstance(suffix, str) or not suffix:
            raise GateInputError("manifest legacy_root.suffix is required")
        legacy_root = discover_legacy_root(root, suffix)
    except GateInputError as exc:
        return [str(exc)], False

    findings: list[str] = []
    findings.extend(check_manifest(root, legacy_root, manifest))
    findings.extend(check_spec(root, legacy_root, spec))
    findings.extend(check_dependencies(root, legacy_root, dependencies, spec))
    findings.extend(check_g0_recovery_decision(g0_decision, dependencies, spec))
    findings.extend(check_portable_diagnostic_contract(portable_diagnostic, g0_decision))
    findings.extend(check_portable_diagnostic_report(root, portable_report, portable_diagnostic, g0_decision))
    findings.extend(
        check_portable_source_closure(
            root, legacy_root, portable_source_closure, portable_report, portable_diagnostic
        )
    )
    findings.extend(
        check_portable_runtime_io_closure(
            root,
            legacy_root,
            portable_runtime_io_closure,
            portable_source_closure,
            portable_report,
            portable_diagnostic,
        )
    )
    findings.extend(
        check_portable_dynamic_io_provenance(
            root,
            legacy_root,
            portable_dynamic_io_provenance,
            portable_runtime_io_closure,
            portable_source_closure,
            portable_report,
            portable_diagnostic,
        )
    )
    findings.extend(verify_bundle(root, root / DEFAULT_RAW_BUNDLE))
    findings.extend(check_state_inventory(root, legacy_root, state))
    findings.extend(check_gap_debt(spec, debt))
    return findings, bool(spec.get("ready_for_0B"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true", help="CI mode (default behavior)")
    args = parser.parse_args(argv)
    findings, ready_for_0B = run_checks(root=args.root)
    if findings:
        print(f"FRG truth-spec gate: FAIL ({len(findings)} issue(s))", file=sys.stderr)
        for finding in findings:
            print(f"- {finding}", file=sys.stderr)
        return 1
    print(f"FRG truth-spec gate: PASS (ready_for_0B={str(ready_for_0B).lower()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
