#!/usr/bin/env python3
"""Shared exact-finding ratchet for legacy advisory-rule debt.

The ratchet freezes the complete identity set of existing error findings.
CI fails when findings are added, swapped at the same count, or removed
without tightening the baseline in the same change. Baseline transitions
are governed separately by Rule #60's append-only Git-history check.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "RULE_ADVISORY_DEADLINES.yaml"
METRIC = "error_finding_identity_v1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_iso_date(value: Any) -> bool:
    if isinstance(value, date):
        return True
    if not isinstance(value, str):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class RatchetVerdict:
    gate: str
    state: str
    baseline_count: int
    current_count: int
    baseline_sha256: str
    current_sha256: str
    issue: str | None


def finding_signature(finding_ids: Iterable[str]) -> tuple[int, str]:
    normalized = sorted(set(finding_ids))
    payload = "\n".join(normalized).encode("utf-8")
    return len(normalized), hashlib.sha256(payload).hexdigest()


def validate_ratchet_block(block: Any) -> list[str]:
    issues: list[str] = []
    if not isinstance(block, dict):
        return ["ratchet block must be a mapping"]
    if block.get("metric") != METRIC:
        issues.append(f"ratchet.metric must be {METRIC!r}")
    count = block.get("baseline_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        issues.append("ratchet.baseline_count must be a non-negative integer")
    digest = block.get("baseline_sha256")
    if not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
        issues.append("ratchet.baseline_sha256 must be a lowercase SHA-256")

    history = block.get("history")
    if not isinstance(history, list) or not history:
        issues.append("ratchet.history must be a non-empty append-only list")
        return issues

    previous_count: int | None = None
    for index, event in enumerate(history, start=1):
        label = f"ratchet.history[{index}]"
        if not isinstance(event, dict):
            issues.append(f"{label} must be a mapping")
            continue
        event_count = event.get("count")
        event_digest = event.get("sha256")
        if (
            not isinstance(event_count, int)
            or isinstance(event_count, bool)
            or event_count < 0
        ):
            issues.append(f"{label}.count must be a non-negative integer")
        elif previous_count is not None and event_count >= previous_count:
            issues.append(f"{label}.count must strictly decrease")
        if (
            not isinstance(event_digest, str)
            or _SHA256_RE.fullmatch(event_digest) is None
        ):
            issues.append(f"{label}.sha256 must be a lowercase SHA-256")
        if not _is_iso_date(event.get("recorded_at")):
            issues.append(f"{label}.recorded_at must be an ISO date")
        for field in ("recorded_in_session", "rationale"):
            value = event.get(field)
            if not isinstance(value, str) or not value.strip():
                issues.append(f"{label}.{field} is required")
        if isinstance(event_count, int) and not isinstance(event_count, bool):
            previous_count = event_count

    last = history[-1] if isinstance(history[-1], dict) else {}
    if isinstance(count, int) and last.get("count") != count:
        issues.append("ratchet.baseline_count must equal the latest history count")
    if isinstance(digest, str) and last.get("sha256") != digest:
        issues.append("ratchet.baseline_sha256 must equal the latest history hash")
    return issues


def classify(
    gate: str,
    finding_ids: Iterable[str],
    ratchet: dict[str, Any],
) -> RatchetVerdict:
    schema_issues = validate_ratchet_block(ratchet)
    current_count, current_sha256 = finding_signature(finding_ids)
    baseline_count = ratchet.get("baseline_count", -1)
    baseline_sha256 = str(ratchet.get("baseline_sha256", ""))
    if schema_issues:
        return RatchetVerdict(
            gate=gate,
            state="invalid_baseline",
            baseline_count=baseline_count if isinstance(baseline_count, int) else -1,
            current_count=current_count,
            baseline_sha256=baseline_sha256,
            current_sha256=current_sha256,
            issue="; ".join(schema_issues),
        )
    if current_count > baseline_count:
        issue = (
            f"{current_count - baseline_count} new error finding(s); "
            "legacy debt may not increase"
        )
        state = "regression"
    elif current_count < baseline_count:
        issue = (
            f"{baseline_count - current_count} finding(s) resolved; tighten the "
            "baseline and append a reviewed ratchet.history event in this change"
        )
        state = "tightening_required"
    elif current_sha256 != baseline_sha256:
        issue = (
            "finding identities changed at the same count; replacing old debt "
            "with new debt is forbidden"
        )
        state = "identity_churn"
    else:
        issue = None
        state = "ok"
    return RatchetVerdict(
        gate=gate,
        state=state,
        baseline_count=baseline_count,
        current_count=current_count,
        baseline_sha256=baseline_sha256,
        current_sha256=current_sha256,
        issue=issue,
    )


def load_ratchet(gate: str, registry: Path = REGISTRY) -> dict[str, Any]:
    raw = yaml.safe_load(registry.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{registry}: registry must be a YAML mapping")
    matches = [
        entry
        for entry in raw.get("entries", [])
        if isinstance(entry, dict) and entry.get("gate") == gate
    ]
    if len(matches) != 1:
        raise ValueError(
            f"{registry}: expected exactly one entry for {gate}, found {len(matches)}"
        )
    entry = matches[0]
    if entry.get("status") != "flipped" or entry.get("blocking_mode") != "ratchet":
        raise ValueError(f"{gate}: Rule #60 entry is not a flipped ratchet")
    ratchet = entry.get("ratchet")
    if not isinstance(ratchet, dict):
        raise ValueError(f"{gate}: missing ratchet mapping")
    return ratchet


def enforce(
    gate: str,
    finding_ids: Iterable[str],
    registry: Path = REGISTRY,
) -> int:
    try:
        ratchet = load_ratchet(gate, registry)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"Rule #60 debt ratchet FAIL — {type(exc).__name__}: {exc}")
        return 2
    verdict = classify(gate, finding_ids, ratchet)
    print(f"Rule #60 exact-debt ratchet — {gate}")
    print(
        f"  baseline/current: {verdict.baseline_count}/{verdict.current_count}"
    )
    print(f"  baseline sha256:  {verdict.baseline_sha256}")
    print(f"  current sha256:   {verdict.current_sha256}")
    if verdict.issue:
        print(f"  FAIL [{verdict.state}]: {verdict.issue}")
        return 1
    print("  OK: exact legacy finding set unchanged.")
    return 0
