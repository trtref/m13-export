#!/usr/bin/env python3
"""J-PIPELINE.E2E.23.2 — binary-distribution decision gate.

Part 4 is a decision plan, not an unconditional implementation plan.
This gate protects that distinction by checking
`docs/system/BINARY_DISTRIBUTION_DECISIONS.yaml`:

* the three required decisions exist (`binary_scope`, `cert_scope`,
  `package_switch`);
* open decisions stay explicitly open (no half-filled chosen option);
* decided decisions carry rationale, inputs, decider, date, and triggered
  phases;
* implemented decisions list completed phases;
* package-switch policy remains coupled to the binary-scope decision.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - environment failure
    print("check_binary_distribution_decisions.py requires PyYAML", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs" / "system" / "BINARY_DISTRIBUTION_DECISIONS.yaml"
PENDING_PLAN = ROOT / "PENDING_PLAN.md"

REQUIRED_DECISIONS = {
    "binary_scope": "binary_scope",
    "cert_scope": "cert_scope",
    "package_switch": "package_switch",
}
VALID_STATUSES = {"open", "decided", "implemented", "abandoned"}
VALID_OPTIONS = {"A", "B", "C"}
REQUIRED_FIELDS = {
    "id",
    "kind",
    "status",
    "chosen_option",
    "decision_date",
    "decision_rationale",
    "inputs_evaluated",
    "decided_by",
    "phases_triggered",
    "implemented_phases",
    "default_if_undecided",
    "options",
}


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(path)
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _word_count(text: str | None) -> int:
    if not text:
        return 0
    return len(re.findall(r"\S+", text))


def _is_iso_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _phase_token(phase: Any) -> str:
    return str(phase).strip()


def _pending_mentions_phase(pending_text: str, phase: Any) -> bool:
    token = _phase_token(phase)
    if not token:
        return False
    return (
        f"J-PIPELINE.E2E.{token}" in pending_text
        or f"Phase {token}" in pending_text
        or f"Phase {token} " in pending_text
    )


def _validate_decision_shape(entry: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    did = entry.get("id", "<missing-id>")
    missing = REQUIRED_FIELDS - set(entry.keys())
    if missing:
        issues.append(f"[{did}] missing required fields: {sorted(missing)}")
        return issues

    if entry["status"] not in VALID_STATUSES:
        issues.append(f"[{did}] invalid status {entry['status']!r}")
    if entry["default_if_undecided"] not in VALID_OPTIONS:
        issues.append(f"[{did}] default_if_undecided must be A/B/C")
    if not isinstance(entry["options"], dict):
        issues.append(f"[{did}] options must be a mapping")
        return issues
    for opt in VALID_OPTIONS:
        if opt not in entry["options"]:
            issues.append(f"[{did}] missing option {opt}")
    return issues


def _validate_decision_state(
    entry: dict[str, Any], pending_text: str
) -> list[str]:
    issues: list[str] = []
    did = entry.get("id", "<missing-id>")
    status = entry.get("status")
    chosen = entry.get("chosen_option")

    if status == "open":
        if chosen is not None:
            issues.append(f"[{did}] open decision must have chosen_option: null")
        if entry.get("decision_date") is not None:
            issues.append(f"[{did}] open decision must not have decision_date")
        if entry.get("decision_rationale") is not None:
            issues.append(f"[{did}] open decision must not have decision_rationale")
        if entry.get("decided_by") is not None:
            issues.append(f"[{did}] open decision must not have decided_by")
        if entry.get("phases_triggered") not in ([], None):
            issues.append(f"[{did}] open decision must not trigger phases yet")
        return issues

    if status == "abandoned":
        if _word_count(entry.get("decision_rationale")) < 50:
            issues.append(f"[{did}] abandoned decision needs >= 50-word rationale")
        return issues

    if chosen not in VALID_OPTIONS:
        issues.append(f"[{did}] {status} decision must choose A/B/C")
        return issues

    if not _is_iso_date(entry.get("decision_date")):
        issues.append(f"[{did}] decision_date must be ISO YYYY-MM-DD")
    if _word_count(entry.get("decision_rationale")) < 200:
        issues.append(f"[{did}] decision_rationale must be >= 200 words")
    if not entry.get("decided_by"):
        issues.append(f"[{did}] decided_by is required")
    if not isinstance(entry.get("inputs_evaluated"), list) or not entry["inputs_evaluated"]:
        issues.append(f"[{did}] inputs_evaluated must be a non-empty list")

    option_phases = entry.get("options", {}).get(chosen, {}).get("phases", []) or []
    phases_triggered = entry.get("phases_triggered") or []
    if sorted(map(str, option_phases)) != sorted(map(str, phases_triggered)):
        issues.append(
            f"[{did}] phases_triggered {phases_triggered!r} must match "
            f"chosen option {chosen} phases {option_phases!r}"
        )
    for phase in phases_triggered:
        # Rule #11 keeps PENDING_PLAN active-only. Completed phases must be
        # removed from it, so only a not-yet-implemented decision may require
        # a live pending-plan row.
        if status == "decided" and not _pending_mentions_phase(pending_text, phase):
            issues.append(
                f"[{did}] triggered phase {phase!r} is not mentioned in PENDING_PLAN.md"
            )

    if status == "implemented":
        implemented = entry.get("implemented_phases") or []
        if sorted(map(str, implemented)) != sorted(map(str, phases_triggered)):
            issues.append(
                f"[{did}] implemented decision must list every triggered phase "
                "in implemented_phases"
            )

    return issues


def _validate_coupling(entries_by_id: dict[str, dict[str, Any]]) -> list[str]:
    issues: list[str] = []
    binary = entries_by_id.get("binary_scope")
    switch = entries_by_id.get("package_switch")
    if not binary or not switch:
        return issues
    if binary.get("status") not in {"decided", "implemented"}:
        return issues
    expected = (switch.get("coupling") or {}).get(binary.get("chosen_option"))
    if not expected:
        issues.append("[package_switch] missing coupling entry for binary_scope choice")
        return issues
    if switch.get("status") in {"decided", "implemented"}:
        if switch.get("chosen_option") != expected:
            issues.append(
                "[package_switch] chosen_option "
                f"{switch.get('chosen_option')!r} must follow binary_scope "
                f"{binary.get('chosen_option')!r} -> {expected!r}"
            )
    elif switch.get("default_if_undecided") != expected:
        issues.append(
            "[package_switch] default_if_undecided must follow decided "
            f"binary_scope coupling ({expected})"
        )
    return issues


def run_checks(
    registry_path: Path = REGISTRY,
    pending_plan_path: Path = PENDING_PLAN,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "registry": _rel(registry_path),
        "pending_plan": _rel(pending_plan_path),
        "decision_count": 0,
        "open": 0,
        "decided": 0,
        "implemented": 0,
        "abandoned": 0,
        "issues": [],
    }
    try:
        registry = _load_yaml(registry_path)
    except FileNotFoundError:
        summary["issues"].append(f"registry missing: {_rel(registry_path)}")
        return summary

    pending_text = ""
    if pending_plan_path.exists():
        pending_text = pending_plan_path.read_text(encoding="utf-8")
    else:
        summary["issues"].append(f"pending plan missing: {_rel(pending_plan_path)}")

    decisions = registry.get("decisions", []) or []
    if not isinstance(decisions, list):
        summary["issues"].append("decisions must be a list")
        return summary
    summary["decision_count"] = len(decisions)

    entries_by_id: dict[str, dict[str, Any]] = {}
    for entry in decisions:
        if not isinstance(entry, dict):
            summary["issues"].append("decision entry must be a mapping")
            continue
        did = entry.get("id")
        if did in entries_by_id:
            summary["issues"].append(f"[{did}] duplicate decision id")
            continue
        entries_by_id[str(did)] = entry
        status = entry.get("status")
        if status in {"open", "decided", "implemented", "abandoned"}:
            summary[status] += 1
        summary["issues"].extend(_validate_decision_shape(entry))
        if not (REQUIRED_FIELDS - set(entry.keys())):
            summary["issues"].extend(_validate_decision_state(entry, pending_text))

    for required_id, required_kind in REQUIRED_DECISIONS.items():
        entry = entries_by_id.get(required_id)
        if entry is None:
            summary["issues"].append(f"missing required decision: {required_id}")
            continue
        if entry.get("kind") != required_kind:
            summary["issues"].append(
                f"[{required_id}] kind {entry.get('kind')!r} != {required_kind!r}"
            )

    summary["issues"].extend(_validate_coupling(entries_by_id))
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check binary distribution decision registry integrity."
    )
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    parser.add_argument("--pending-plan", type=Path, default=PENDING_PLAN)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking mode (default)")
    mode.add_argument("--report", action="store_true", help="advisory mode")
    mode.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    summary = run_checks(args.registry, args.pending_plan)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    print("J-PIPELINE.E2E.23.2 — Binary Distribution Decisions")
    print(f"  registry:     {summary['registry']}")
    print(f"  pending plan: {summary['pending_plan']}")
    print(
        f"  decisions:    {summary['decision_count']} "
        f"(open={summary['open']}, decided={summary['decided']}, "
        f"implemented={summary['implemented']}, abandoned={summary['abandoned']})"
    )
    if summary["issues"]:
        print(f"  FAIL: {len(summary['issues'])} issue(s)")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    else:
        print("  OK: decision registry is internally consistent.")

    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
