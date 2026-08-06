#!/usr/bin/env python3
"""
tools/check_advisory_deadline.py — Rule #60 advisory-sunset enforcement gate

Rule #60 says every advisory CI rule must have an immutable original
deadline and must become blocking or consume its one recorded extension.
Schema v3 binds ``current_deadline`` to append-only ``extension_history``,
records strict-vs-ratchet blocking mode, and compares the registry with the
Git parent so original deadlines, histories, flipped states, and entries
cannot be silently rewritten or deleted.

Ladder (per entry, relative to its `current_deadline` / `flip_to_blocking_by`):

    today <= deadline              → ok        (deadline in the future)
    deadline + 1..30 days          → warning   (grace period, exit 0)
    deadline + 31..90 days         → extension (needs extension_count >= 1 +
                                                 extension_rationale; else block)
    deadline + > 90 days           → blocker   (release-gate blocker, exit 1)
    extension_count > 1 (overdue)  → blocker   (max one extension per Rule #60)

Flipped entries are validated too. Strict gates need no debt baseline;
ratchet gates carry an exact-finding SHA-256 baseline with append-only,
strictly decreasing history. Warning states become GitHub annotations and
job-summary rows, so green CI cannot hide temporal debt.

Modes:
  --check    Exit 1 on any blocking / unjustified-extension entry (CI default).
  --report   Emit findings, always exit 0 (advisory — local nudges).
  --json     Machine-readable manifest, exit 0 always.
  --today    YYYY-MM-DD override for deterministic tests (Rule #20).
  --base-ref Git revision used as the immutable history baseline.

@req SR-RULE60-001 Rule #60 — Advisory Sunset Discipline
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #60 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

from advisory_debt_ratchet import validate_ratchet_block

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "RULE_ADVISORY_DEADLINES.yaml"
REGISTRY_REL = "docs/system/RULE_ADVISORY_DEADLINES.yaml"
SCHEMA_VERSION = 3

GRACE_DAYS = 30      # 0..30 days overdue = warning
EXTENSION_DAYS = 90  # 31..90 days overdue = extension required; > 90 = blocker
MAX_EXTENSIONS = 1   # Rule #60: at most one extension


def _parse_date(value: Any) -> date | None:
    """Accept a date object or an ISO YYYY-MM-DD string."""
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.strptime(value.strip(), "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _entry_key(entry: dict[str, Any]) -> tuple[Any, Any]:
    return entry.get("rule_number"), entry.get("gate")


def validate_entry_provenance(entry: dict[str, Any]) -> list[str]:
    """Validate the self-contained v3 deadline and ratchet provenance."""
    rule_number, gate = _entry_key(entry)
    label = f"[Rule #{rule_number} :: {gate}]"
    issues: list[str] = []
    status = str(entry.get("status", "advisory")).lower()
    if status not in {"advisory", "flipped"}:
        issues.append(f"{label} status must be advisory or flipped")

    original = _parse_date(entry.get("flip_to_blocking_by"))
    current = _parse_date(entry.get("current_deadline"))
    if original is None:
        issues.append(f"{label} flip_to_blocking_by must be an ISO date")
    if current is None:
        issues.append(f"{label} current_deadline must be an ISO date")

    extension_count = entry.get("extension_count", 0)
    if (
        not isinstance(extension_count, int)
        or isinstance(extension_count, bool)
        or extension_count < 0
    ):
        issues.append(f"{label} extension_count must be a non-negative integer")
        extension_count = -1
    history = entry.get("extension_history", [])
    if history is None:
        history = []
    if not isinstance(history, list):
        issues.append(f"{label} extension_history must be a list")
        history = []
    if extension_count != len(history):
        issues.append(
            f"{label} extension_count={extension_count} must equal "
            f"len(extension_history)={len(history)}"
        )
    if extension_count > MAX_EXTENSIONS:
        issues.append(
            f"{label} extension_count={extension_count} exceeds {MAX_EXTENSIONS}"
        )

    expected_from = original
    for index, event in enumerate(history, start=1):
        event_label = f"{label} extension_history[{index}]"
        if not isinstance(event, dict):
            issues.append(f"{event_label} must be a mapping")
            continue
        from_deadline = _parse_date(event.get("from_deadline"))
        to_deadline = _parse_date(event.get("to_deadline"))
        if from_deadline != expected_from:
            issues.append(f"{event_label}.from_deadline breaks the deadline chain")
        if to_deadline is None or (
            from_deadline is not None and to_deadline <= from_deadline
        ):
            issues.append(f"{event_label}.to_deadline must move forward")
        if _parse_date(event.get("recorded_at")) is None:
            issues.append(f"{event_label}.recorded_at must be an ISO date")
        session = event.get("recorded_in_session")
        if not isinstance(session, str) or not session.strip():
            issues.append(f"{event_label}.recorded_in_session is required")
        expected_from = to_deadline

    if current is not None and expected_from is not None and current != expected_from:
        issues.append(
            f"{label} current_deadline must equal the terminal deadline-history value"
        )
    if extension_count == 0 and original is not None and current != original:
        issues.append(
            f"{label} current_deadline changed without a recorded extension"
        )
    if extension_count > 0:
        rationale = entry.get("extension_rationale")
        if not isinstance(rationale, str) or len(rationale.strip()) < 40:
            issues.append(
                f"{label} extension_rationale must contain at least 40 characters"
            )

    if status == "flipped":
        if _parse_date(entry.get("flipped_to_blocking_at")) is None:
            issues.append(f"{label} flipped_to_blocking_at is required")
        session = entry.get("flipped_in_session")
        if not isinstance(session, str) or not session.strip():
            issues.append(f"{label} flipped_in_session is required")
        blocking_mode = entry.get("blocking_mode")
        if blocking_mode not in {"strict", "ratchet"}:
            issues.append(f"{label} blocking_mode must be strict or ratchet")
        if blocking_mode == "ratchet":
            issues.extend(
                f"{label} {issue}"
                for issue in validate_ratchet_block(entry.get("ratchet"))
            )
        elif "ratchet" in entry:
            issues.append(f"{label} strict entries cannot carry a ratchet block")
    else:
        if entry.get("flipped_to_blocking_at") is not None:
            issues.append(f"{label} advisory entry cannot declare a flip date")
        if entry.get("blocking_mode") is not None:
            issues.append(f"{label} advisory entry cannot declare blocking_mode")
        if "ratchet" in entry:
            issues.append(f"{label} advisory entry cannot carry a ratchet block")
    return issues


def classify_entry(entry: dict[str, Any], today: date) -> dict[str, Any]:
    """Pure classification of one registry entry against `today`.

    Returns a dict with: rule_number, gate, state, overdue_days, deadline,
    and an optional `issue` string when the entry is blocking.
    """
    rule_number = entry.get("rule_number")
    gate = entry.get("gate", "<unknown-gate>")
    status = str(entry.get("status", "advisory")).lower()
    flipped_at = entry.get("flipped_to_blocking_at")

    out: dict[str, Any] = {
        "rule_number": rule_number,
        "gate": gate,
        "state": "ok",
        "overdue_days": 0,
        "deadline": None,
        "issue": None,
    }

    provenance_issues = validate_entry_provenance(entry)
    if provenance_issues:
        out["state"] = "blocker"
        out["issue"] = "; ".join(provenance_issues)
        return out

    # Historical (already blocking) entries are skipped.
    if status == "flipped" or flipped_at:
        out["state"] = "flipped"
        return out

    deadline = _parse_date(
        entry.get("current_deadline") or entry.get("flip_to_blocking_by")
    )
    if deadline is None:
        out["state"] = "blocker"
        out["issue"] = (
            f"[Rule #{rule_number} :: {gate}] advisory entry has no parseable "
            "flip_to_blocking_by / current_deadline (Rule #60 requires an "
            "explicit deadline on every advisory rule)."
        )
        return out
    out["deadline"] = deadline.isoformat()

    extension_count = int(entry.get("extension_count", 0) or 0)

    if today <= deadline:
        out["state"] = "ok"
        return out

    overdue = (today - deadline).days
    out["overdue_days"] = overdue

    # More than one extension is a release-gate blocker regardless of window.
    if extension_count > MAX_EXTENSIONS:
        out["state"] = "blocker"
        out["issue"] = (
            f"[Rule #{rule_number} :: {gate}] extension_count={extension_count} "
            f"exceeds the Rule #60 maximum of {MAX_EXTENSIONS}. Flip the gate "
            "to blocking or close the legacy debt."
        )
        return out

    if overdue <= GRACE_DAYS:
        out["state"] = "warning"
        return out

    if overdue <= EXTENSION_DAYS:
        # 31..90 days overdue: an extension is allowed but must be documented.
        rationale = str(entry.get("extension_rationale", "") or "").strip()
        if extension_count >= 1 and rationale:
            out["state"] = "extended"
            return out
        out["state"] = "extension_required"
        out["issue"] = (
            f"[Rule #{rule_number} :: {gate}] {overdue} days overdue "
            f"(deadline {deadline.isoformat()}) with no documented extension. "
            "Rule #60: set extension_count=1 + extension_rationale, OR flip the "
            "gate to blocking, OR close the legacy debt."
        )
        return out

    # > 90 days overdue: release-gate blocker.
    out["state"] = "blocker"
    out["issue"] = (
        f"[Rule #{rule_number} :: {gate}] {overdue} days overdue "
        f"(deadline {deadline.isoformat()}) — past the {EXTENSION_DAYS}-day "
        "limit. Rule #60 release-gate blocker: flip to blocking or close the "
        "legacy debt now."
    )
    return out


def compare_registry_history(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> list[str]:
    """Reject deletion, deadline reset, status regression, and history rewrite."""
    issues: list[str] = []
    old_entries = {
        _entry_key(entry): entry
        for entry in previous.get("entries", [])
        if isinstance(entry, dict)
    }
    new_entries = {
        _entry_key(entry): entry
        for entry in current.get("entries", [])
        if isinstance(entry, dict)
    }
    for key, old in old_entries.items():
        label = f"[Rule #{key[0]} :: {key[1]}]"
        new = new_entries.get(key)
        if new is None:
            issues.append(f"{label} historical deadline entry may not be deleted")
            continue
        for field in ("advisory_since", "flip_to_blocking_by"):
            if new.get(field) != old.get(field):
                issues.append(f"{label} immutable {field} changed")

        old_status = str(old.get("status", "advisory")).lower()
        new_status = str(new.get("status", "advisory")).lower()
        if old_status == "flipped" and new_status != "flipped":
            issues.append(f"{label} status regressed from flipped to advisory")
        if old_status == "flipped":
            for field in (
                "flipped_to_blocking_at",
                "flipped_in_session",
                "blocking_mode",
            ):
                if old.get(field) is not None and new.get(field) != old.get(field):
                    issues.append(f"{label} immutable {field} changed after flip")

        old_extensions = old.get("extension_history", []) or []
        new_extensions = new.get("extension_history", []) or []
        if (
            not isinstance(old_extensions, list)
            or not isinstance(new_extensions, list)
            or new_extensions[: len(old_extensions)] != old_extensions
        ):
            issues.append(f"{label} extension_history is not append-only")
        if len(new_extensions) < len(old_extensions):
            issues.append(f"{label} extension_history was truncated")
        if (
            new.get("current_deadline") != old.get("current_deadline")
            and len(new_extensions) == len(old_extensions)
        ):
            issues.append(
                f"{label} current_deadline changed without appending extension_history"
            )

        old_legacy = old.get("legacy_violation_count")
        new_legacy = new.get("legacy_violation_count")
        if (
            isinstance(old_legacy, int)
            and not isinstance(old_legacy, bool)
            and isinstance(new_legacy, int)
            and not isinstance(new_legacy, bool)
            and new_legacy > old_legacy
        ):
            issues.append(f"{label} legacy_violation_count may not increase")

        old_ratchet = old.get("ratchet")
        new_ratchet = new.get("ratchet")
        if isinstance(old_ratchet, dict):
            if not isinstance(new_ratchet, dict):
                issues.append(f"{label} ratchet block may not be removed")
            else:
                old_history = old_ratchet.get("history", []) or []
                new_history = new_ratchet.get("history", []) or []
                if (
                    not isinstance(old_history, list)
                    or not isinstance(new_history, list)
                    or new_history[: len(old_history)] != old_history
                ):
                    issues.append(f"{label} ratchet.history is not append-only")
                if len(new_history) < len(old_history):
                    issues.append(f"{label} ratchet.history was truncated")

    old_phases = previous.get("phase_history", []) or []
    new_phases = current.get("phase_history", []) or []
    if (
        not isinstance(old_phases, list)
        or not isinstance(new_phases, list)
        or new_phases[: len(old_phases)] != old_phases
    ):
        issues.append("phase_history must be append-only")
    return issues


def _load_registry_at_ref(ref: str) -> dict[str, Any]:
    result = subprocess.run(
        ["git", "show", f"{ref}:{REGISTRY_REL}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(
            f"cannot read {REGISTRY_REL} at {ref}: {result.stderr.strip()}"
        )
    raw = yaml.safe_load(result.stdout)
    if not isinstance(raw, dict):
        raise ValueError(f"{REGISTRY_REL} at {ref} is not a YAML mapping")
    return raw


def run_checks(
    today: date | None = None,
    *,
    base_ref: str | None = None,
) -> dict[str, Any]:
    if today is None:
        today = date.today()
    if not REGISTRY.exists():
        raise SystemExit(
            f"Rule #60 registry not found at {REGISTRY} — "
            "RULE_ADVISORY_DEADLINES.yaml is required."
        )
    with REGISTRY.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    registry_issues: list[str] = []
    if not isinstance(data, dict):
        data = {}
        registry_issues.append(f"{REGISTRY_REL}: registry must be a YAML mapping")
    if data.get("schema_version") != SCHEMA_VERSION:
        registry_issues.append(
            f"{REGISTRY_REL}: schema_version must be {SCHEMA_VERSION}"
        )
    entries = data.get("entries", []) or []
    if not isinstance(entries, list):
        entries = []
        registry_issues.append(f"{REGISTRY_REL}: entries must be a list")
    keys = [_entry_key(entry) for entry in entries if isinstance(entry, dict)]
    if len(keys) != len(set(keys)):
        registry_issues.append(f"{REGISTRY_REL}: duplicate rule/gate entry")
    results = [
        classify_entry(e, today)
        for e in entries
        if isinstance(e, dict)
    ]
    if base_ref:
        try:
            previous = _load_registry_at_ref(base_ref)
        except (ValueError, yaml.YAMLError) as exc:
            registry_issues.append(f"history comparison failed: {exc}")
        else:
            registry_issues.extend(compare_registry_history(previous, data))

    by_state: dict[str, int] = {}
    for r in results:
        by_state[r["state"]] = by_state.get(r["state"], 0) + 1

    issues = registry_issues + [r["issue"] for r in results if r["issue"]]
    warnings = [
        f"[Rule #{r['rule_number']} :: {r['gate']}] {r['overdue_days']} days "
        f"overdue (grace window, deadline {r['deadline']})"
        for r in results
        if r["state"] == "warning"
    ]

    return {
        "rule": "Rule #60 — Advisory Sunset Discipline",
        "today": today.isoformat(),
        "registry": str(REGISTRY.relative_to(REPO_ROOT)),
        "entry_count": len(entries),
        "by_state": by_state,
        "issues": issues,
        "warnings": warnings,
        "results": results,
    }


def publish_ci_visibility(
    summary: dict[str, Any],
    *,
    environ: dict[str, str] | None = None,
) -> None:
    """Promote green-job warnings into GitHub annotations and job summary."""
    env = os.environ if environ is None else environ
    if env.get("GITHUB_ACTIONS", "").lower() != "true":
        return
    for warning in summary["warnings"]:
        escaped = warning.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::warning file={REGISTRY_REL}::{escaped}")
    summary_path = env.get("GITHUB_STEP_SUMMARY")
    if not summary_path or not summary["warnings"]:
        return
    path = Path(summary_path)
    with path.open("a", encoding="utf-8") as stream:
        stream.write("### Rule #60 advisory deadlines\n\n")
        for warning in summary["warnings"]:
            stream.write(f"- ⚠️ {warning}\n")
        stream.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #60 (Advisory Sunset Discipline) enforcement gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="blocking: exit 1 on blocker/unjustified-extension (default)")
    mode.add_argument("--report", action="store_true",
                      help="advisory: report and always exit 0")
    mode.add_argument("--json", action="store_true",
                      help="machine-readable JSON manifest, exit 0")
    parser.add_argument("--today", default=None,
                        help="YYYY-MM-DD override for deterministic tests")
    parser.add_argument(
        "--base-ref",
        default=None,
        help=(
            "Git ref containing the previous registry state; rejects deadline "
            "rewrites and non-append-only history"
        ),
    )
    args = parser.parse_args(argv)

    today = _parse_date(args.today) if args.today else None
    if args.today and today is None:
        print(f"--today must be YYYY-MM-DD, got: {args.today}", file=sys.stderr)
        return 2

    summary = run_checks(today, base_ref=args.base_ref)

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    publish_ci_visibility(summary)

    print("Rule #60 — Advisory Sunset Discipline")
    print(f"  today:    {summary['today']}")
    print(f"  registry: {summary['registry']}")
    print(f"  entries:  {summary['entry_count']}  states={summary['by_state']}")
    print()

    if summary["warnings"]:
        print(f"⚠️  {len(summary['warnings'])} deadline(s) in grace window:")
        for w in summary["warnings"]:
            print(f"   - {w}")
    if summary["issues"]:
        print(f"❌ {len(summary['issues'])} blocking issue(s):")
        for i in summary["issues"]:
            print(f"   - {i}")
    if not summary["warnings"] and not summary["issues"]:
        print("✅ All advisory deadlines within bounds.")

    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
