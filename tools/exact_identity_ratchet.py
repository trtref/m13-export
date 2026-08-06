#!/usr/bin/env python3
"""Shared append-only exact-identity baseline contract for CI ratchets."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

import yaml

SCHEMA_VERSION = 2
METRIC = "exact_identity_set_v1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def identity_signature(identities: Iterable[str]) -> tuple[int, str, list[str]]:
    normalized = sorted(set(identities))
    payload = "\n".join(normalized).encode("utf-8")
    return len(normalized), hashlib.sha256(payload).hexdigest(), normalized


def document_sha256(document: Any) -> str:
    payload = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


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


def build_v2_document(
    *,
    previous_v1: dict[str, Any],
    previous_ceiling: int,
    ratchet_id: str,
    source: str,
    identities: Iterable[str],
    recorded_at: str,
    recorded_in_session: str,
    rationale: str,
) -> dict[str, Any]:
    """Build a deterministic v2 exact baseline while preserving v1 evidence."""
    count, digest, normalized = identity_signature(identities)
    return {
        "schema_version": SCHEMA_VERSION,
        "taxonomy": {"metric": [METRIC]},
        "ratchet_id": ratchet_id,
        "source": source,
        "metric": METRIC,
        "baseline": {
            "count": count,
            "sha256": digest,
            "identities": normalized,
        },
        "history": [
            {
                "recorded_at": recorded_at,
                "recorded_in_session": recorded_in_session,
                "count": count,
                "sha256": digest,
                "rationale": rationale,
            }
        ],
        "legacy_v1": {
            "schema_version": 1,
            "ceiling": previous_ceiling,
            "document_sha256": document_sha256(previous_v1),
            "retired_reason": (
                "Count-only ceiling retired during exact-identity migration."
            ),
        },
    }


def _baseline_parts(document: dict[str, Any]) -> tuple[int, str, list[str]]:
    baseline = document.get("baseline")
    if not isinstance(baseline, dict):
        return -1, "", []
    count = baseline.get("count")
    digest = baseline.get("sha256")
    identities = baseline.get("identities")
    return (
        count if isinstance(count, int) and not isinstance(count, bool) else -1,
        digest if isinstance(digest, str) else "",
        identities if isinstance(identities, list) else [],
    )


def validate_document(
    document: Any,
    *,
    ratchet_id: str,
    source: str,
) -> list[str]:
    issues: list[str] = []
    if not isinstance(document, dict):
        return ["baseline document must be a mapping"]
    if document.get("schema_version") != SCHEMA_VERSION:
        issues.append(f"schema_version must be {SCHEMA_VERSION}")
    if document.get("taxonomy") != {"metric": [METRIC]}:
        issues.append("taxonomy.metric must preserve the exact closed enum")
    if document.get("ratchet_id") != ratchet_id:
        issues.append(f"ratchet_id must be {ratchet_id!r}")
    if document.get("source") != source:
        issues.append(f"source must be {source!r}")
    if document.get("metric") != METRIC:
        issues.append(f"metric must be {METRIC!r}")

    count, digest, identities = _baseline_parts(document)
    if count < 0:
        issues.append("baseline.count must be a non-negative integer")
    if _SHA256_RE.fullmatch(digest) is None:
        issues.append("baseline.sha256 must be a lowercase SHA-256")
    if not all(isinstance(item, str) and item.strip() for item in identities):
        issues.append("baseline.identities must contain non-empty strings")
    normalized_count, normalized_digest, normalized = identity_signature(
        item for item in identities if isinstance(item, str)
    )
    if identities != normalized:
        issues.append("baseline.identities must be sorted and unique")
    if count != normalized_count:
        issues.append("baseline.count must equal len(baseline.identities)")
    if digest != normalized_digest:
        issues.append("baseline.sha256 must cover baseline.identities")

    history = document.get("history")
    if not isinstance(history, list) or not history:
        issues.append("history must be a non-empty append-only list")
        history = []
    previous_count: int | None = None
    for index, event in enumerate(history, start=1):
        label = f"history[{index}]"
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
        session = event.get("recorded_in_session")
        if not isinstance(session, str) or not session.strip():
            issues.append(f"{label}.recorded_in_session is required")
        rationale = event.get("rationale")
        if not isinstance(rationale, str) or len(rationale.strip()) < 20:
            issues.append(f"{label}.rationale must be substantive")
        if isinstance(event_count, int) and not isinstance(event_count, bool):
            previous_count = event_count
    if history and isinstance(history[-1], dict):
        if history[-1].get("count") != count:
            issues.append("baseline.count must equal the latest history count")
        if history[-1].get("sha256") != digest:
            issues.append("baseline.sha256 must equal the latest history hash")

    legacy = document.get("legacy_v1")
    if not isinstance(legacy, dict):
        issues.append("legacy_v1 evidence mapping is required")
    else:
        if legacy.get("schema_version") != 1:
            issues.append("legacy_v1.schema_version must be 1")
        ceiling = legacy.get("ceiling")
        if (
            not isinstance(ceiling, int)
            or isinstance(ceiling, bool)
            or ceiling < 0
        ):
            issues.append("legacy_v1.ceiling must be a non-negative integer")
        legacy_digest = legacy.get("document_sha256")
        if (
            not isinstance(legacy_digest, str)
            or _SHA256_RE.fullmatch(legacy_digest) is None
        ):
            issues.append("legacy_v1.document_sha256 must be a lowercase SHA-256")
        retired_reason = legacy.get("retired_reason")
        if not isinstance(retired_reason, str) or len(retired_reason.strip()) < 20:
            issues.append("legacy_v1.retired_reason must be substantive")
    return issues


@dataclass(frozen=True)
class Verdict:
    state: str
    baseline_count: int
    current_count: int
    baseline_sha256: str
    current_sha256: str
    added: tuple[str, ...]
    removed: tuple[str, ...]
    issues: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.state == "ok"


def classify(
    current_identities: Iterable[str],
    document: dict[str, Any],
    *,
    ratchet_id: str,
    source: str,
) -> Verdict:
    schema_issues = validate_document(
        document,
        ratchet_id=ratchet_id,
        source=source,
    )
    baseline_count, baseline_digest, baseline_ids = _baseline_parts(document)
    current_count, current_digest, current_ids = identity_signature(
        current_identities
    )
    baseline_set = set(baseline_ids)
    current_set = set(current_ids)
    added = tuple(sorted(current_set - baseline_set))
    removed = tuple(sorted(baseline_set - current_set))
    if schema_issues:
        state = "invalid_baseline"
        issues = tuple(schema_issues)
    elif added:
        state = "regression"
        issues = ("new identities are forbidden",)
    elif removed:
        state = "tightening_required"
        issues = (
            "resolved identities require baseline tightening and one history event",
        )
    elif current_digest != baseline_digest:
        state = "identity_churn"
        issues = ("identity digest changed at the same count",)
    else:
        state = "ok"
        issues = ()
    return Verdict(
        state=state,
        baseline_count=baseline_count,
        current_count=current_count,
        baseline_sha256=baseline_digest,
        current_sha256=current_digest,
        added=added,
        removed=removed,
        issues=issues,
    )


def compare_history(
    previous: dict[str, Any],
    current: dict[str, Any],
    *,
    ratchet_id: str,
    source: str,
) -> list[str]:
    """Reject baseline additions, rewrites, truncation, or fake transitions."""
    issues = validate_document(
        current,
        ratchet_id=ratchet_id,
        source=source,
    )
    if previous.get("schema_version") != SCHEMA_VERSION:
        issues.append("previous baseline is not schema v2")
        return issues
    issues.extend(
        f"previous baseline: {issue}"
        for issue in validate_document(
            previous,
            ratchet_id=ratchet_id,
            source=source,
        )
    )
    for field in (
        "schema_version",
        "taxonomy",
        "ratchet_id",
        "source",
        "metric",
        "legacy_v1",
    ):
        if current.get(field) != previous.get(field):
            issues.append(f"immutable {field} changed")

    _, _, old_ids = _baseline_parts(previous)
    _, _, new_ids = _baseline_parts(current)
    old_set = set(old_ids)
    new_set = set(new_ids)
    added = sorted(new_set - old_set)
    removed = sorted(old_set - new_set)
    if added:
        issues.append(f"baseline identities may not increase: {added}")

    old_history = previous.get("history")
    new_history = current.get("history")
    if not isinstance(old_history, list) or not isinstance(new_history, list):
        issues.append("history must remain a list")
        return issues
    if new_history[: len(old_history)] != old_history:
        issues.append("history is not append-only")
    if removed:
        if len(new_history) != len(old_history) + 1:
            issues.append(
                "one exact history event is required for each reviewed tightening"
            )
    elif new_set == old_set:
        if current.get("baseline") != previous.get("baseline"):
            issues.append("baseline changed without an identity reduction")
        if new_history != old_history:
            issues.append("history changed without an identity reduction")
    return issues


def validate_v1_migration(
    previous_v1: dict[str, Any],
    current_v2: dict[str, Any],
    previous_live_identities: Iterable[str],
    *,
    previous_ceiling_key: str,
    ratchet_id: str,
    source: str,
) -> list[str]:
    """Validate the one-time v1 count-ceiling → v2 exact-set transition."""
    issues = validate_document(
        current_v2,
        ratchet_id=ratchet_id,
        source=source,
    )
    legacy = current_v2.get("legacy_v1")
    legacy = legacy if isinstance(legacy, dict) else {}
    if legacy.get("document_sha256") != document_sha256(previous_v1):
        issues.append("legacy_v1.document_sha256 does not cover the v1 baseline")
    if legacy.get("ceiling") != previous_v1.get(previous_ceiling_key):
        issues.append("legacy_v1.ceiling does not preserve the v1 ceiling")
    _, _, current_ids = _baseline_parts(current_v2)
    added = sorted(set(current_ids) - set(previous_live_identities))
    if added:
        issues.append(
            f"v1→v2 migration may not absorb new live identities: {added}"
        )
    if len(current_v2.get("history", [])) != 1:
        issues.append("v1→v2 migration must found exactly one v2 history event")
    return issues


def load_document(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: baseline must be a YAML mapping")
    return raw


def load_document_at_ref(root: Path, ref: str, relative_path: Path) -> dict[str, Any]:
    result = subprocess.run(
        ["git", "show", f"{ref}:{relative_path.as_posix()}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(
            f"cannot read {relative_path} at {ref}: {result.stderr.strip()}"
        )
    raw = yaml.safe_load(result.stdout)
    if not isinstance(raw, dict):
        raise ValueError(f"{relative_path} at {ref} is not a YAML mapping")
    return raw


def load_text_at_ref(root: Path, ref: str, relative_path: Path) -> str:
    result = subprocess.run(
        ["git", "show", f"{ref}:{relative_path.as_posix()}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(
            f"cannot read {relative_path} at {ref}: {result.stderr.strip()}"
        )
    return result.stdout
