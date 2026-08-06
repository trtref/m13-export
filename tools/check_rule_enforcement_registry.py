#!/usr/bin/env python3
"""Validate enforcement truth, gate presence, and hard clocks for rule gaps."""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from rule_principles import (
    MANIFEST_REL,
    RulePrincipleConfigError,
    load_manifest,
)
from ci_history_baseline import (
    WORKFLOW_DISPATCH_BASE_INPUT as WORKFLOW_DISPATCH_BASE_INPUT,
    expected_ci_history_base as expected_ci_history_base,
    validate_ci_history_contract,
)


ROOT = Path(__file__).resolve().parent.parent
REGISTRY_REL = Path("docs/system/RULES/_ENFORCEMENT.yaml")
AGENTS_REL = Path("AGENTS.md")
LOADER_REL = Path("tools/rules_for_paths.py")
WORKFLOWS_REL = Path(".github/workflows")
SCHEMA_VERSION = 3
GAP_PRIORITIES = ["critical", "high", "medium"]
GAP_GATE_STATUSES = ["planned", "partial", "exists"]
GAP_GATE_STATUS_RANK = {status: index for index, status in enumerate(GAP_GATE_STATUSES)}
EXPECTED_GAP_GATE_STATUS_DEFINITIONS = {
    "planned": "The target gate file does not exist yet.",
    "partial": ("The target gate file exists, but its detector or intended scope is incomplete."),
    "exists": (
        "The target gate file implements the intended detector, but rollout, "
        "legacy debt, tests, or blocking CI wiring remains incomplete."
    ),
}
EXPECTED_GAP_CLOCK_POLICY = {
    "hard_deadline": True,
    "warning_window_days": 14,
    "max_extensions": 1,
    "max_extension_days": 30,
    "priority_sla_days": {
        "critical": 30,
        "high": 60,
        "medium": 90,
    },
}

EXPECTED_AUTHORITIES = {
    "classification_role": "enforcement_truth",
    "manifest_authority": str(MANIFEST_REL),
    "rule_authority": "docs/system/RULES/rule_NN_*.md",
    "loading_authority": "docs/system/RULES/_CONTEXT_MAP.yaml",
    "loading_impact": "none",
}
EXPECTED_STATUSES = ["enforced", "gap", "guidance"]
SECTION_NAMES = {
    "enforced": "enforced",
    "gap": "gaps",
    "guidance": "guidance",
}
EXPECTED_GUIDANCE_REASONS = ["human_judgment", "retired"]
EXPECTED_DEFINITIONS = {
    "enforced": ("At least one relevant gate is blocking in CI and has five or more tests."),
    "gap": (
        "The requirement is materially automatable, but its blocking coverage "
        "is absent, advisory, or incomplete; each gap truthfully declares "
        "whether its target gate is planned, partial, or exists and remains "
        "under an immutable hard closure deadline."
    ),
    "guidance": (
        "The requirement depends on engineering judgment that cannot be "
        "validated mechanically, or the rule is retired."
    ),
}
REQUIRED_INVARIANTS = (
    "every_manifest_rule_exactly_once",
    "enforced_requires_blocking_ci",
    "enforced_requires_tested_gate",
    "gap_must_name_closure",
    "guidance_is_not_mandatory_enforcement",
    "registry_does_not_change_loading",
    "every_gap_has_hard_deadline",
    "gap_deadline_history_is_append_only",
    "every_gap_declares_gate_status",
    "planned_gate_must_be_absent",
    "partial_or_exists_gate_must_exist",
    "gap_gate_status_cannot_regress",
    "enforced_status_cannot_regress",
)
MIN_GATE_TESTS = 5


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


def _construct_unique_mapping(
    loader: yaml.SafeLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def _load_registry(root: Path, issues: list[str]) -> dict[str, Any]:
    path = root / REGISTRY_REL
    if not path.is_file():
        issues.append(f"{REGISTRY_REL}: missing enforcement registry")
        return {}
    try:
        data = yaml.load(
            path.read_text(encoding="utf-8"),
            Loader=_UniqueKeyLoader,
        )
    except yaml.YAMLError as exc:
        issues.append(f"{REGISTRY_REL}: malformed YAML: {exc}")
        return {}
    if not isinstance(data, dict):
        issues.append(f"{REGISTRY_REL}: root must be a mapping")
        return {}
    return data


def _parse_date(value: Any) -> date | None:
    """Accept PyYAML date objects or strict ISO calendar dates."""
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _count_test_functions(path: Path) -> int:
    if not path.is_file():
        return 0
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return 0
    return sum(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        for node in ast.walk(tree)
    )


def _workflow_steps(root: Path, issues: list[str]) -> list[dict[str, Any]]:
    workflows_dir = root / WORKFLOWS_REL
    if not workflows_dir.is_dir():
        issues.append(f"{WORKFLOWS_REL}: missing workflow directory")
        return []

    steps: list[dict[str, Any]] = []
    for path in sorted((*workflows_dir.glob("*.yml"), *workflows_dir.glob("*.yaml"))):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            issues.append(f"{path.relative_to(root)}: malformed YAML: {exc}")
            continue
        if not isinstance(data, dict):
            continue
        jobs = data.get("jobs")
        if not isinstance(jobs, dict):
            continue
        for job in jobs.values():
            if not isinstance(job, dict):
                continue
            job_steps = job.get("steps")
            if not isinstance(job_steps, list):
                continue
            for step in job_steps:
                if isinstance(step, dict):
                    steps.append(step)
    return steps


def _is_blocking_ci_invocation(tool: str, steps: list[dict[str, Any]]) -> bool:
    invocation = re.compile(
        rf"^\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*"
        rf"python3\s+{re.escape(tool)}(?:\s|$)"
    )
    for step in steps:
        if step.get("continue-on-error") not in (None, False):
            continue
        run = step.get("run")
        if not isinstance(run, str):
            continue
        if re.search(r"^\s*set\s+\+e(?:\s|$)", run, re.MULTILINE):
            continue
        for line in run.splitlines():
            neutralized = re.search(r"(?:\|\|\s*true|;\s*true)\s*$", line)
            if invocation.search(line) and "--report" not in line and neutralized is None:
                return True
    return False


def _validate_repo_path(
    root: Path,
    raw_path: Any,
    *,
    prefix: str,
    label: str,
    issues: list[str],
) -> Path | None:
    if not isinstance(raw_path, str) or not raw_path:
        issues.append(f"{label}: path is required")
        return None
    path = Path(raw_path)
    if path.is_absolute() or ".." in path.parts or not raw_path.startswith(prefix):
        issues.append(f"{label}: path must stay under {prefix!r}: {raw_path!r}")
        return None
    resolved = root / path
    if not resolved.is_file():
        issues.append(f"{label}: missing file {raw_path}")
    return resolved


def _validate_enforced(
    root: Path,
    rule_number: int,
    entry: Any,
    workflow_steps: list[dict[str, Any]],
    issues: list[str],
) -> None:
    label = f"{REGISTRY_REL}: enforced Rule #{rule_number}"
    if not isinstance(entry, dict):
        issues.append(f"{label}: entry must be a mapping")
        return
    scope = entry.get("scope_ar")
    if not isinstance(scope, str) or not scope.strip():
        issues.append(f"{label}: scope_ar is required")
    gates = entry.get("gates")
    if not isinstance(gates, list) or not gates:
        issues.append(f"{label}: at least one gate is required")
        return

    for index, gate in enumerate(gates, start=1):
        gate_label = f"{label}.gates[{index}]"
        if not isinstance(gate, dict):
            issues.append(f"{gate_label}: gate must be a mapping")
            continue
        tool = gate.get("tool")
        _validate_repo_path(
            root,
            tool,
            prefix="tools/",
            label=f"{gate_label}.tool",
            issues=issues,
        )
        tests = gate.get("tests")
        if not isinstance(tests, list) or not tests:
            issues.append(f"{gate_label}.tests: non-empty list is required")
            continue
        test_count = 0
        for test_index, test in enumerate(tests, start=1):
            test_path = _validate_repo_path(
                root,
                test,
                prefix="",
                label=f"{gate_label}.tests[{test_index}]",
                issues=issues,
            )
            if isinstance(test, str) and not test.startswith(("tools/tests/", "py_glue/tests/")):
                issues.append(
                    f"{gate_label}.tests[{test_index}]: test must be under "
                    "tools/tests/ or py_glue/tests/"
                )
            if test_path is not None:
                test_count += _count_test_functions(test_path)
        if test_count < MIN_GATE_TESTS:
            issues.append(
                f"{gate_label}: {test_count} test function(s); at least {MIN_GATE_TESTS} required"
            )
        if isinstance(tool, str) and not _is_blocking_ci_invocation(
            tool,
            workflow_steps,
        ):
            issues.append(f"{gate_label}: {tool} has no blocking CI invocation")


def _validate_gap(
    root: Path,
    rule_number: int,
    entry: Any,
    *,
    today: date,
    clock_policy: dict[str, Any],
    issues: list[str],
    warnings: list[str],
) -> None:
    label = f"{REGISTRY_REL}: gap Rule #{rule_number}"
    if not isinstance(entry, dict):
        issues.append(f"{label}: entry must be a mapping")
        return
    target = entry.get("target_gate")
    target_is_safe = not (
        not isinstance(target, str)
        or not target.startswith("tools/")
        or not target.endswith(".py")
        or Path(target).is_absolute()
        or ".." in Path(target).parts
    )
    if not target_is_safe:
        issues.append(f"{label}: target_gate must name a safe tools/*.py path")
    gate_status = entry.get("gate_status")
    if gate_status not in GAP_GATE_STATUSES:
        issues.append(f"{label}: gate_status must be one of {GAP_GATE_STATUSES}")
    elif target_is_safe:
        assert isinstance(target, str)
        target_path = root / target
        if gate_status == "planned":
            if target_path.is_file():
                issues.append(
                    f"{label}: gate_status=planned but target gate exists: "
                    f"{target}; promote gate_status to partial or exists"
                )
        else:
            _validate_repo_path(
                root,
                target,
                prefix="tools/",
                label=f"{label}.target_gate",
                issues=issues,
            )
    expected_tracking = f"J-RULES.ENFORCEMENT.GAP.{rule_number:03d}"
    if entry.get("tracking") != expected_tracking:
        issues.append(f"{label}: tracking must be {expected_tracking!r}")
    closure = entry.get("closure_condition_ar")
    if not isinstance(closure, str) or len(closure.strip()) < 20:
        issues.append(f"{label}: substantive closure_condition_ar is required")
    priority = entry.get("priority")
    if priority not in GAP_PRIORITIES:
        issues.append(f"{label}: priority must be one of {GAP_PRIORITIES}")
    priority_rationale = entry.get("priority_rationale_ar")
    if not isinstance(priority_rationale, str) or len(priority_rationale.strip()) < 20:
        issues.append(f"{label}: substantive priority_rationale_ar is required")

    clock_started = _parse_date(entry.get("clock_started_at"))
    original_deadline = _parse_date(entry.get("original_deadline"))
    current_deadline = _parse_date(entry.get("current_deadline"))
    if clock_started is None:
        issues.append(f"{label}: clock_started_at must be an ISO date")
    if original_deadline is None:
        issues.append(f"{label}: original_deadline must be an ISO date")
    if current_deadline is None:
        issues.append(f"{label}: current_deadline must be an ISO date")
    if clock_started is not None and clock_started > today:
        issues.append(f"{label}: clock_started_at cannot be in the future")

    sla_days = clock_policy.get("priority_sla_days", {})
    expected_sla = (
        sla_days.get(priority)
        if isinstance(sla_days, dict) and priority in GAP_PRIORITIES
        else None
    )
    if (
        clock_started is not None
        and original_deadline is not None
        and isinstance(expected_sla, int)
        and original_deadline != clock_started + timedelta(days=expected_sla)
    ):
        issues.append(
            f"{label}: original_deadline must equal clock_started_at + "
            f"{expected_sla} days for priority={priority}"
        )

    extension_count = entry.get("extension_count")
    max_extensions = clock_policy.get("max_extensions")
    if (
        not isinstance(extension_count, int)
        or isinstance(extension_count, bool)
        or extension_count < 0
    ):
        issues.append(f"{label}: extension_count must be a non-negative integer")
        extension_count = -1
    elif isinstance(max_extensions, int) and extension_count > max_extensions:
        issues.append(
            f"{label}: extension_count={extension_count} exceeds max_extensions={max_extensions}"
        )

    history = entry.get("extension_history")
    if not isinstance(history, list):
        issues.append(f"{label}: extension_history must be a list")
        history = []
    if extension_count != len(history):
        issues.append(
            f"{label}: extension_count={extension_count} must equal "
            f"len(extension_history)={len(history)}"
        )

    expected_from = original_deadline
    max_extension_days = clock_policy.get("max_extension_days")
    for index, event in enumerate(history, start=1):
        event_label = f"{label}.extension_history[{index}]"
        if not isinstance(event, dict):
            issues.append(f"{event_label}: event must be a mapping")
            continue
        from_deadline = _parse_date(event.get("from_deadline"))
        to_deadline = _parse_date(event.get("to_deadline"))
        recorded_at = _parse_date(event.get("recorded_at"))
        if from_deadline != expected_from:
            issues.append(f"{event_label}: from_deadline breaks the clock chain")
        if to_deadline is None or (from_deadline is not None and to_deadline <= from_deadline):
            issues.append(f"{event_label}: to_deadline must move forward")
        elif (
            from_deadline is not None
            and isinstance(max_extension_days, int)
            and (to_deadline - from_deadline).days > max_extension_days
        ):
            issues.append(f"{event_label}: extension exceeds {max_extension_days} days")
        if recorded_at is None:
            issues.append(f"{event_label}: recorded_at must be an ISO date")
        elif from_deadline is not None and recorded_at > from_deadline:
            issues.append(f"{event_label}: extension must be recorded on/before expiry")
        if recorded_at is not None and clock_started is not None and recorded_at < clock_started:
            issues.append(f"{event_label}: recorded_at predates the gap clock")
        session = event.get("recorded_in_session")
        if not isinstance(session, str) or not session.strip():
            issues.append(f"{event_label}: recorded_in_session is required")
        rationale = event.get("rationale")
        if not isinstance(rationale, str) or len(rationale.strip()) < 40:
            issues.append(f"{event_label}: substantive rationale is required")
        expected_from = to_deadline

    if (
        current_deadline is not None
        and expected_from is not None
        and current_deadline != expected_from
    ):
        issues.append(f"{label}: current_deadline must equal the terminal clock-history value")
    if (
        extension_count == 0
        and original_deadline is not None
        and current_deadline != original_deadline
    ):
        issues.append(f"{label}: current_deadline changed without a recorded extension")

    if current_deadline is not None:
        days_remaining = (current_deadline - today).days
        if days_remaining < 0:
            issues.append(
                f"{label}: hard deadline expired {-days_remaining} day(s) ago "
                f"on {current_deadline.isoformat()}; close the gap or use its "
                "single pre-expiry extension"
            )
        else:
            warning_window = clock_policy.get("warning_window_days")
            if isinstance(warning_window, int) and days_remaining <= warning_window:
                warnings.append(
                    f"Rule #{rule_number} enforcement gap is due in "
                    f"{days_remaining} day(s) on {current_deadline.isoformat()} "
                    f"(priority={priority}, tracking={entry.get('tracking')})"
                )
    forbidden = {"gates", "guidance_reason", "rationale_ar"} & set(entry)
    if forbidden:
        issues.append(f"{label}: forbidden fields for gap: {sorted(forbidden)}")


def compare_registry_history(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> list[str]:
    """Reject deadline resets, gap deletion/demotion, and enforcement regression."""
    issues: list[str] = []
    old_gaps = previous.get("gaps", {})
    new_gaps = current.get("gaps", {})
    old_enforced = previous.get("enforced", {})
    new_enforced = current.get("enforced", {})
    new_guidance = current.get("guidance", {})
    if not isinstance(old_gaps, dict):
        old_gaps = {}
    if not isinstance(new_gaps, dict):
        new_gaps = {}
    if not isinstance(old_enforced, dict):
        old_enforced = {}
    if not isinstance(new_enforced, dict):
        new_enforced = {}
    if not isinstance(new_guidance, dict):
        new_guidance = {}

    for rule_number, old in old_gaps.items():
        label = f"{REGISTRY_REL}: historical gap Rule #{rule_number}"
        new = new_gaps.get(rule_number)
        if new is None:
            if rule_number in new_enforced:
                continue
            if rule_number in new_guidance:
                issues.append(f"{label}: automatable gap cannot be downgraded to guidance")
            else:
                issues.append(f"{label}: gap cannot be deleted without moving to enforced")
            continue
        if not isinstance(old, dict) or not isinstance(new, dict):
            issues.append(f"{label}: gap entry must remain a mapping")
            continue
        for field in (
            "target_gate",
            "tracking",
            "priority",
            "clock_started_at",
            "original_deadline",
        ):
            if old.get(field) is not None and new.get(field) != old.get(field):
                issues.append(f"{label}: immutable {field} changed")
        old_gate_status = old.get("gate_status")
        new_gate_status = new.get("gate_status")
        if (
            old_gate_status in GAP_GATE_STATUS_RANK
            and new_gate_status in GAP_GATE_STATUS_RANK
            and GAP_GATE_STATUS_RANK[new_gate_status] < GAP_GATE_STATUS_RANK[old_gate_status]
        ):
            issues.append(
                f"{label}: gate_status cannot regress from {old_gate_status} to {new_gate_status}"
            )
        old_history = old.get("extension_history", []) or []
        new_history = new.get("extension_history", []) or []
        if (
            not isinstance(old_history, list)
            or not isinstance(new_history, list)
            or new_history[: len(old_history)] != old_history
        ):
            issues.append(f"{label}: extension_history is not append-only")
        if (
            old.get("current_deadline") is not None
            and new.get("current_deadline") != old.get("current_deadline")
            and len(new_history) == len(old_history)
        ):
            issues.append(f"{label}: current_deadline changed without appending history")

    for rule_number in old_enforced:
        if rule_number not in new_enforced:
            issues.append(
                f"{REGISTRY_REL}: enforced Rule #{rule_number} classification may not regress"
            )
    return issues


def _load_registry_at_ref(root: Path, ref: str) -> dict[str, Any]:
    result = subprocess.run(
        ["git", "show", f"{ref}:{REGISTRY_REL.as_posix()}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"cannot read {REGISTRY_REL} at {ref}: {result.stderr.strip()}")
    raw = yaml.load(result.stdout, Loader=_UniqueKeyLoader)
    if not isinstance(raw, dict):
        raise ValueError(f"{REGISTRY_REL} at {ref} is not a YAML mapping")
    return raw


def _validate_guidance(
    rule_number: int,
    entry: Any,
    issues: list[str],
) -> None:
    label = f"{REGISTRY_REL}: guidance Rule #{rule_number}"
    if not isinstance(entry, dict):
        issues.append(f"{label}: entry must be a mapping")
        return
    if entry.get("guidance_reason") not in EXPECTED_GUIDANCE_REASONS:
        issues.append(f"{label}: guidance_reason must be one of {EXPECTED_GUIDANCE_REASONS}")
    rationale = entry.get("rationale_ar")
    if not isinstance(rationale, str) or len(rationale.strip()) < 20:
        issues.append(f"{label}: substantive rationale_ar is required")
    forbidden = {"gates", "target_gate", "tracking", "closure_condition_ar"} & set(entry)
    if forbidden:
        issues.append(f"{label}: guidance cannot declare enforcement fields: {sorted(forbidden)}")


def audit(
    root: Path = ROOT,
    *,
    today: date | None = None,
    base_ref: str | None = None,
) -> dict[str, object]:
    """Return enforcement-registry findings without mutating the tree."""
    if today is None:
        today = date.today()
    issues: list[str] = []
    warnings: list[str] = []
    try:
        manifest = load_manifest(root)
    except RulePrincipleConfigError as exc:
        issues.append(str(exc))
        manifest = {}

    data = _load_registry(root, issues)
    if data.get("schema_version") != SCHEMA_VERSION:
        issues.append(f"{REGISTRY_REL}: schema_version must be {SCHEMA_VERSION}")
    for field, expected in EXPECTED_AUTHORITIES.items():
        if data.get(field) != expected:
            issues.append(f"{REGISTRY_REL}: {field} must be {expected!r}")

    taxonomy = data.get("taxonomy")
    if not isinstance(taxonomy, dict):
        issues.append(f"{REGISTRY_REL}: taxonomy must be a mapping")
        taxonomy = {}
    if taxonomy.get("status") != EXPECTED_STATUSES:
        issues.append(f"{REGISTRY_REL}: taxonomy.status must be {EXPECTED_STATUSES}")
    if taxonomy.get("guidance_reason") != EXPECTED_GUIDANCE_REASONS:
        issues.append(
            f"{REGISTRY_REL}: taxonomy.guidance_reason must be {EXPECTED_GUIDANCE_REASONS}"
        )
    if taxonomy.get("gap_priority") != GAP_PRIORITIES:
        issues.append(f"{REGISTRY_REL}: taxonomy.gap_priority must be {GAP_PRIORITIES}")
    if taxonomy.get("gap_gate_status") != GAP_GATE_STATUSES:
        issues.append(f"{REGISTRY_REL}: taxonomy.gap_gate_status must be {GAP_GATE_STATUSES}")
    if data.get("gap_gate_status_definitions") != EXPECTED_GAP_GATE_STATUS_DEFINITIONS:
        issues.append(
            f"{REGISTRY_REL}: gap_gate_status_definitions must preserve "
            "planned/partial/exists semantics"
        )

    clock_policy = data.get("gap_clock_policy")
    if clock_policy != EXPECTED_GAP_CLOCK_POLICY:
        issues.append(
            f"{REGISTRY_REL}: gap_clock_policy must preserve the canonical hard-deadline SLA"
        )
        clock_policy = EXPECTED_GAP_CLOCK_POLICY

    definitions = data.get("definitions")
    if definitions != EXPECTED_DEFINITIONS:
        issues.append(
            f"{REGISTRY_REL}: definitions must preserve the strict enforced/gap/guidance semantics"
        )

    invariants = data.get("invariants")
    if not isinstance(invariants, dict):
        issues.append(f"{REGISTRY_REL}: invariants must be a mapping")
        invariants = {}
    for invariant in REQUIRED_INVARIANTS:
        if invariants.get(invariant) is not True:
            issues.append(f"{REGISTRY_REL}: invariant {invariant} must be true")

    sections: dict[str, dict[int, Any]] = {}
    all_classified: list[int] = []
    for status in EXPECTED_STATUSES:
        section_name = SECTION_NAMES[status]
        section = data.get(section_name)
        if not isinstance(section, dict):
            issues.append(f"{REGISTRY_REL}: {section_name} must be a mapping")
            section = {}
        invalid_ids = sorted(repr(number) for number in section if not isinstance(number, int))
        if invalid_ids:
            issues.append(f"{REGISTRY_REL}: {status} rule IDs must be integers: {invalid_ids}")
        clean_section = {
            number: entry for number, entry in section.items() if isinstance(number, int)
        }
        sections[status] = clean_section
        all_classified.extend(clean_section)

    classified_counts = Counter(all_classified)
    duplicates = sorted(number for number, count in classified_counts.items() if count > 1)
    if duplicates:
        issues.append(f"{REGISTRY_REL}: rules classified more than once: {duplicates}")
    manifest_ids = set(manifest)
    classified_ids = set(all_classified)
    missing = sorted(manifest_ids - classified_ids)
    unknown = sorted(classified_ids - manifest_ids)
    if missing:
        issues.append(f"{REGISTRY_REL}: manifest rules missing: {missing}")
    if unknown:
        issues.append(f"{REGISTRY_REL}: unknown rules not in manifest: {unknown}")

    counts = data.get("counts")
    if not isinstance(counts, dict):
        issues.append(f"{REGISTRY_REL}: counts must be a mapping")
        counts = {}
    for status in EXPECTED_STATUSES:
        actual = len(sections[status])
        if counts.get(status) != actual:
            issues.append(f"{REGISTRY_REL}: counts.{status} must be {actual}")

    gap_gate_status_counts = {
        status: sum(
            isinstance(entry, dict) and entry.get("gate_status") == status
            for entry in sections["gap"].values()
        )
        for status in GAP_GATE_STATUSES
    }

    workflow_steps = _workflow_steps(root, issues)
    for rule_number, entry in sections["enforced"].items():
        _validate_enforced(
            root,
            rule_number,
            entry,
            workflow_steps,
            issues,
        )
    for rule_number, entry in sections["gap"].items():
        _validate_gap(
            root,
            rule_number,
            entry,
            today=today,
            clock_policy=clock_policy,
            issues=issues,
            warnings=warnings,
        )
    for rule_number, entry in sections["guidance"].items():
        _validate_guidance(rule_number, entry, issues)

    if base_ref:
        try:
            previous = _load_registry_at_ref(root, base_ref)
        except (ValueError, yaml.YAMLError) as exc:
            issues.append(f"{REGISTRY_REL}: history comparison failed: {exc}")
        else:
            issues.extend(compare_registry_history(previous, data))

    loader = root / LOADER_REL
    if not loader.is_file():
        issues.append(f"{LOADER_REL}: missing contextual loader")
    else:
        loader_text = loader.read_text(encoding="utf-8")
        if "_CONTEXT_MAP.yaml" not in loader_text:
            issues.append(f"{LOADER_REL}: no longer loads _CONTEXT_MAP.yaml")
        if "_ENFORCEMENT.yaml" in loader_text:
            issues.append(f"{LOADER_REL}: enforcement registry must not influence loading")

    agents = root / AGENTS_REL
    agents_text = agents.read_text(encoding="utf-8") if agents.is_file() else ""
    if not agents_text:
        issues.append(f"{AGENTS_REL}: missing")
    if f"`{REGISTRY_REL}`" not in agents_text:
        issues.append(f"{AGENTS_REL}: missing enforcement-registry pointer")
    for status in EXPECTED_STATUSES:
        if f"`{status}`" not in agents_text:
            issues.append(f"{AGENTS_REL}: missing {status!r} definition")

    return {
        "manifest_rules": len(manifest),
        "enforced": len(sections["enforced"]),
        "gap": len(sections["gap"]),
        "gap_gate_status_counts": gap_gate_status_counts,
        "guidance": len(sections["guidance"]),
        "today": today.isoformat(),
        "warnings": warnings,
        "issues": issues,
    }


def publish_ci_visibility(
    result: dict[str, object],
    *,
    environ: dict[str, str] | None = None,
) -> None:
    """Publish approaching hard deadlines outside otherwise-green log text."""
    env = os.environ if environ is None else environ
    if env.get("GITHUB_ACTIONS", "").lower() != "true":
        return
    warnings = result.get("warnings")
    if not isinstance(warnings, list):
        return
    for warning in warnings:
        escaped = str(warning).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::warning file={REGISTRY_REL.as_posix()}::{escaped}")
    summary_path = env.get("GITHUB_STEP_SUMMARY")
    if not summary_path or not warnings:
        return
    with Path(summary_path).open("a", encoding="utf-8") as stream:
        stream.write("### Enforcement-gap hard deadlines\n\n")
        for warning in warnings:
            stream.write(f"- ⚠️ {warning}\n")
        stream.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail on findings")
    mode.add_argument("--report", action="store_true", help="report only")
    parser.add_argument(
        "--today",
        help="YYYY-MM-DD override for deterministic clock evaluation",
    )
    parser.add_argument(
        "--base-ref",
        help="Git ref containing the previous immutable registry state",
    )
    args = parser.parse_args()

    today = _parse_date(args.today) if args.today else None
    if args.today and today is None:
        print(f"--today must be YYYY-MM-DD, got: {args.today}")
        return 2
    ci_history_issues = validate_ci_history_contract(ROOT, args.base_ref)
    result = audit(today=today, base_ref=args.base_ref)
    result_issues = result.get("issues")
    if isinstance(result_issues, list):
        result_issues.extend(ci_history_issues)
    publish_ci_visibility(result)
    issues = result["issues"]
    warnings = result["warnings"]
    assert isinstance(issues, list)
    assert isinstance(warnings, list)
    print(
        "Rule enforcement registry: "
        f"{result['manifest_rules']} manifest rules; "
        f"{result['enforced']} enforced, "
        f"{result['gap']} gap, "
        f"{result['guidance']} guidance; "
        f"{len(issues)} issue(s), {len(warnings)} deadline warning(s)"
    )
    gap_gate_status_counts = result.get("gap_gate_status_counts")
    if isinstance(gap_gate_status_counts, dict):
        print(
            "Gap target gates: "
            + ", ".join(
                f"{gap_gate_status_counts.get(status, 0)} {status}" for status in GAP_GATE_STATUSES
            )
        )
    for warning in warnings:
        print(f"WARNING: {warning}")
    for issue in issues:
        print(f"ERROR: {issue}")
    if args.check and issues:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
