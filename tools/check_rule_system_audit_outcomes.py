#!/usr/bin/env python3
"""Rule #58 outcome gate for ``RULE_SYSTEM_AUDIT.yaml`` schema v3.

Freshness proves only that somebody added a recent entry.  This gate proves
that every new audit has explicit, lifecycle-bound findings and that old
outcomes cannot be erased or silently rewritten.

``--check`` blocks malformed registries, overdue findings, broken evidence,
and history rewrites.  ``--release-mode`` additionally blocks every open
critical/high finding.  ``--base-ref`` compares the current registry with a
trusted Git ancestor; GitHub CI must provide it.

The reviewer block is *attribution*, not authentication.  A repository file
cannot cryptographically prove that a human performed a review, so this tool
does not make that claim.

@req SR-RULE58-003 Rule #58 — Outcome-Bound Self-Audit
@req SR-RULE59-001 Rule #59 — Test-the-Tester
@req SR-RULE65-002 Rule #65 — Audit Outcome Cadence
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "RULE_SYSTEM_AUDIT.yaml"
REGISTRY_REPO_PATH = "docs/system/RULE_SYSTEM_AUDIT.yaml"

SCHEMA_VERSION = 3
STRICT_ENTRY_VERSION = 3
ALLOWED_TRIGGERS = {"monthly", "user_deep_inspection", "release_gate"}
ALLOWED_BUCKETS = {"structural", "semantic", "workflow", "other"}
ALLOWED_SEVERITIES = {"critical", "high", "medium", "low"}
ALLOWED_STATUSES = {"open", "resolved", "accepted_risk"}
ALLOWED_EVIDENCE_KINDS = {
    "gate",
    "test",
    "ci",
    "release",
    "registry",
    "documentation",
}
ALLOWED_REVIEWER_ATTRIBUTIONS = {"user_directive", "named_reviewer"}
ALLOWED_CLUSTER_DISPOSITIONS = {
    "new_rule",
    "strengthen_existing_rule",
    "no_common_pattern",
}
DEFAULT_MAX_OPEN_DAYS = {
    "critical": 7,
    "high": 30,
    "medium": 60,
    "low": 90,
}
DEFAULT_RELEASE_BLOCKING_SEVERITIES = {"critical", "high"}


@dataclass(frozen=True)
class AuditIssue:
    code: str
    location: str
    message: str


@dataclass
class OutcomeReport:
    schema_version: Any = None
    strict_entries: int = 0
    legacy_entries: int = 0
    findings_total: int = 0
    open_findings: list[dict[str, str]] = field(default_factory=list)
    overdue_findings: list[str] = field(default_factory=list)
    release_blockers: list[str] = field(default_factory=list)
    issues: list[AuditIssue] = field(default_factory=list)

    @property
    def check_ok(self) -> bool:
        return not self.issues and not self.overdue_findings

    @property
    def release_ok(self) -> bool:
        return self.check_ok and not self.release_blockers

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["check_ok"] = self.check_ok
        payload["release_ok"] = self.release_ok
        return payload


def canonical_sha256(value: Any) -> str:
    """Return a deterministic digest independent of YAML presentation."""
    canonical = yaml.safe_dump(
        value,
        allow_unicode=True,
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def parse_iso_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _parse_iso_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    if candidate.endswith("Z"):
        candidate = f"{candidate[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _add_issue(
    report: OutcomeReport,
    code: str,
    location: str,
    message: str,
) -> None:
    report.issues.append(AuditIssue(code=code, location=location, message=message))


def _string(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _is_safe_repo_path(raw: Any) -> bool:
    path = _string(raw)
    if path is None:
        return False
    pure = PurePosixPath(path)
    return not pure.is_absolute() and ".." not in pure.parts


def _validate_existing_path(
    raw: Any,
    *,
    repo_root: Path,
    report: OutcomeReport,
    location: str,
) -> bool:
    if not _is_safe_repo_path(raw):
        _add_issue(report, "invalid_path", location, "expected a safe repository-relative path")
        return False
    path = repo_root / str(raw)
    if not path.exists():
        _add_issue(report, "missing_evidence", location, f"path does not exist: {raw}")
        return False
    return True


def _session_is_closed(session_id: str, repo_root: Path) -> bool:
    """Return true only for an explicitly CLOSED/COMPLETE indexed session."""
    escaped = re.escape(session_id)
    pending = repo_root / "PENDING_PLAN.md"
    if pending.exists():
        text = pending.read_text(encoding="utf-8")
        heading = re.compile(
            rf"^###\s+{escaped}\s+—[^\n]*—\s+(?:CLOSED|COMPLETE)\s*$",
            re.MULTILINE,
        )
        if heading.search(text):
            return True
    index = repo_root / "docs" / "system" / "SESSION_ARCHIVE" / "INDEX.md"
    if index.exists():
        text = index.read_text(encoding="utf-8")
        archived = re.compile(
            rf"^\-\s+\[{escaped}\s+—[^\n]*status:\s*`(?:CLOSED|COMPLETE)`\.\s*$",
            re.MULTILINE,
        )
        if archived.search(text):
            return True
    return False


def _validate_policy(
    registry: dict[str, Any],
    report: OutcomeReport,
) -> tuple[dict[str, int], set[str], int, str | None]:
    policy = registry.get("outcome_policy")
    if not isinstance(policy, dict):
        _add_issue(report, "missing_policy", "outcome_policy", "schema v3 requires outcome_policy")
        return DEFAULT_MAX_OPEN_DAYS, DEFAULT_RELEASE_BLOCKING_SEVERITIES, 0, None

    if policy.get("strict_entry_schema_version") != STRICT_ENTRY_VERSION:
        _add_issue(
            report,
            "invalid_policy",
            "outcome_policy.strict_entry_schema_version",
            f"expected {STRICT_ENTRY_VERSION}",
        )

    max_days = policy.get("max_open_days")
    if max_days != DEFAULT_MAX_OPEN_DAYS:
        _add_issue(
            report,
            "invalid_policy",
            "outcome_policy.max_open_days",
            f"must equal the fixed SLA {DEFAULT_MAX_OPEN_DAYS}",
        )
        max_days = DEFAULT_MAX_OPEN_DAYS

    blocking = policy.get("release_blocking_severities")
    if not isinstance(blocking, list) or set(blocking) != DEFAULT_RELEASE_BLOCKING_SEVERITIES:
        _add_issue(
            report,
            "invalid_policy",
            "outcome_policy.release_blocking_severities",
            "must contain exactly [critical, high]",
        )
        blocking_set = DEFAULT_RELEASE_BLOCKING_SEVERITIES
    else:
        blocking_set = set(blocking)

    legacy_count = policy.get("legacy_entry_count")
    if not isinstance(legacy_count, int) or legacy_count < 0:
        _add_issue(
            report,
            "invalid_policy",
            "outcome_policy.legacy_entry_count",
            "must be a non-negative integer",
        )
        legacy_count = 0

    legacy_digest = _string(policy.get("legacy_entries_sha256"))
    if legacy_digest is None or len(legacy_digest) != 64:
        _add_issue(
            report,
            "invalid_policy",
            "outcome_policy.legacy_entries_sha256",
            "must be a 64-character SHA-256 digest",
        )
        legacy_digest = None
    return max_days, blocking_set, legacy_count, legacy_digest


def _validate_reviewer(
    entry: dict[str, Any],
    *,
    repo_root: Path,
    report: OutcomeReport,
    location: str,
) -> None:
    reviewer = entry.get("reviewer")
    if not isinstance(reviewer, dict):
        _add_issue(report, "missing_reviewer", f"{location}.reviewer", "reviewer attribution is required")
        return
    if reviewer.get("attribution") not in ALLOWED_REVIEWER_ATTRIBUTIONS:
        _add_issue(
            report,
            "invalid_reviewer",
            f"{location}.reviewer.attribution",
            f"expected one of {sorted(ALLOWED_REVIEWER_ATTRIBUTIONS)}",
        )
    if _string(reviewer.get("actor_id")) is None:
        _add_issue(report, "invalid_reviewer", f"{location}.reviewer.actor_id", "actor_id is required")
    if _parse_iso_datetime(reviewer.get("reviewed_at")) is None:
        _add_issue(
            report,
            "invalid_reviewer",
            f"{location}.reviewer.reviewed_at",
            "timezone-aware ISO-8601 timestamp required",
        )
    _validate_existing_path(
        reviewer.get("evidence_path"),
        repo_root=repo_root,
        report=report,
        location=f"{location}.reviewer.evidence_path",
    )


def _validate_evidence(
    evidence: Any,
    *,
    repo_root: Path,
    report: OutcomeReport,
    location: str,
) -> set[str]:
    kinds: set[str] = set()
    if not isinstance(evidence, list) or len(evidence) < 2:
        _add_issue(report, "missing_evidence", location, "at least two evidence items are required")
        return kinds
    seen_paths: set[str] = set()
    for index, item in enumerate(evidence):
        item_loc = f"{location}[{index}]"
        if not isinstance(item, dict):
            _add_issue(report, "invalid_evidence", item_loc, "evidence item must be a mapping")
            continue
        kind = item.get("kind")
        if kind not in ALLOWED_EVIDENCE_KINDS:
            _add_issue(
                report,
                "invalid_evidence",
                f"{item_loc}.kind",
                f"expected one of {sorted(ALLOWED_EVIDENCE_KINDS)}",
            )
        else:
            kinds.add(kind)
        path = item.get("path")
        if _validate_existing_path(
            path,
            repo_root=repo_root,
            report=report,
            location=f"{item_loc}.path",
        ):
            path_text = str(path)
            if path_text in seen_paths:
                _add_issue(report, "duplicate_evidence", f"{item_loc}.path", path_text)
            seen_paths.add(path_text)
    return kinds


def _validate_finding(
    finding: Any,
    *,
    audit_date: date,
    max_open_days: dict[str, int],
    release_blocking: set[str],
    repo_root: Path,
    report: OutcomeReport,
    location: str,
    entry_finding_ids: set[str],
) -> tuple[str | None, str | None]:
    if not isinstance(finding, dict):
        _add_issue(report, "invalid_finding", location, "finding must be a mapping")
        return None, None

    finding_id = _string(finding.get("id"))
    if finding_id is None:
        _add_issue(report, "invalid_finding", f"{location}.id", "non-empty ID required")
    elif finding_id in entry_finding_ids:
        _add_issue(report, "duplicate_finding", f"{location}.id", finding_id)
    else:
        entry_finding_ids.add(finding_id)

    bucket = finding.get("bucket")
    if bucket not in ALLOWED_BUCKETS:
        _add_issue(
            report,
            "invalid_taxonomy",
            f"{location}.bucket",
            f"expected one of {sorted(ALLOWED_BUCKETS)}",
        )
        bucket = None
    severity = finding.get("severity")
    if severity not in ALLOWED_SEVERITIES:
        _add_issue(
            report,
            "invalid_taxonomy",
            f"{location}.severity",
            f"expected one of {sorted(ALLOWED_SEVERITIES)}",
        )
        severity = None
    status = finding.get("status")
    if status not in ALLOWED_STATUSES:
        _add_issue(
            report,
            "invalid_taxonomy",
            f"{location}.status",
            f"expected one of {sorted(ALLOWED_STATUSES)}",
        )
        status = None
    if _string(finding.get("summary")) is None:
        _add_issue(report, "invalid_finding", f"{location}.summary", "summary is required")
    if _string(finding.get("owner")) is None:
        _add_issue(report, "invalid_finding", f"{location}.owner", "owner is required")
    tracking = _string(finding.get("tracking"))
    if tracking is None:
        _add_issue(report, "invalid_finding", f"{location}.tracking", "tracking is required")

    due_date = parse_iso_date(finding.get("due_date"))
    if due_date is None:
        _add_issue(report, "invalid_finding", f"{location}.due_date", "ISO date required")

    if status == "open" and severity is not None:
        expected_due = audit_date + timedelta(days=max_open_days[severity])
        if due_date != expected_due:
            _add_issue(
                report,
                "invalid_deadline",
                f"{location}.due_date",
                f"open {severity} finding deadline must equal {expected_due}",
            )
        if "resolution" in finding:
            _add_issue(report, "invalid_lifecycle", f"{location}.resolution", "open finding cannot have resolution")

    if status == "resolved":
        resolution = finding.get("resolution")
        if not isinstance(resolution, dict):
            _add_issue(report, "missing_resolution", f"{location}.resolution", "resolved finding needs resolution")
        else:
            session = _string(resolution.get("session"))
            if session is None or not _session_is_closed(session, repo_root):
                _add_issue(
                    report,
                    "unknown_session",
                    f"{location}.resolution.session",
                    f"session is not active or archived: {session!r}",
                )
            resolved_at = parse_iso_date(resolution.get("resolved_at"))
            if resolved_at is None or resolved_at < audit_date:
                _add_issue(
                    report,
                    "invalid_resolution",
                    f"{location}.resolution.resolved_at",
                    "resolved_at must be an ISO date on/after audit_date",
                )
            kinds = _validate_evidence(
                resolution.get("evidence"),
                repo_root=repo_root,
                report=report,
                location=f"{location}.resolution.evidence",
            )
            if not {"gate", "test"}.issubset(kinds):
                _add_issue(
                    report,
                    "weak_resolution",
                    f"{location}.resolution.evidence",
                    "resolved finding requires independent gate and test evidence",
                )

    if status == "accepted_risk":
        if severity in release_blocking:
            _add_issue(
                report,
                "invalid_acceptance",
                location,
                "critical/high findings cannot be accepted risk",
            )
        acceptance = finding.get("acceptance")
        if not isinstance(acceptance, dict):
            _add_issue(report, "invalid_acceptance", f"{location}.acceptance", "acceptance block required")
        else:
            rationale = _string(acceptance.get("rationale"))
            if rationale is None or len(rationale) < 100:
                _add_issue(
                    report,
                    "invalid_acceptance",
                    f"{location}.acceptance.rationale",
                    "risk rationale must contain at least 100 characters",
                )
            if _string(acceptance.get("accepted_by")) is None:
                _add_issue(
                    report,
                    "invalid_acceptance",
                    f"{location}.acceptance.accepted_by",
                    "accepted_by is required",
                )
            review_after = parse_iso_date(acceptance.get("review_after"))
            if review_after is None or due_date != review_after:
                _add_issue(
                    report,
                    "invalid_acceptance",
                    f"{location}.acceptance.review_after",
                    "review_after must equal due_date",
                )
    return bucket, finding_id


def _validate_clusters(
    entry: dict[str, Any],
    *,
    bucket_ids: dict[str, list[str]],
    report: OutcomeReport,
    location: str,
) -> None:
    clusters = entry.get("clusters")
    if clusters is None:
        clusters = []
    if not isinstance(clusters, list):
        _add_issue(report, "invalid_clusters", f"{location}.clusters", "clusters must be a list")
        return

    covered: set[str] = set()
    for index, cluster in enumerate(clusters):
        cluster_loc = f"{location}.clusters[{index}]"
        if not isinstance(cluster, dict):
            _add_issue(report, "invalid_clusters", cluster_loc, "cluster must be a mapping")
            continue
        bucket = cluster.get("bucket")
        if bucket not in ALLOWED_BUCKETS:
            _add_issue(report, "invalid_clusters", f"{cluster_loc}.bucket", "invalid bucket")
        finding_ids = cluster.get("finding_ids")
        if not isinstance(finding_ids, list) or len(set(finding_ids)) < 3:
            _add_issue(
                report,
                "invalid_clusters",
                f"{cluster_loc}.finding_ids",
                "cluster must name at least three distinct findings",
            )
            finding_ids = []
        unknown = set(finding_ids) - set(bucket_ids.get(str(bucket), []))
        if unknown:
            _add_issue(
                report,
                "invalid_clusters",
                f"{cluster_loc}.finding_ids",
                f"IDs do not belong to bucket {bucket}: {sorted(unknown)}",
            )
        covered.update(str(item) for item in finding_ids)
        disposition = cluster.get("disposition")
        if disposition not in ALLOWED_CLUSTER_DISPOSITIONS:
            _add_issue(
                report,
                "invalid_clusters",
                f"{cluster_loc}.disposition",
                f"expected one of {sorted(ALLOWED_CLUSTER_DISPOSITIONS)}",
            )
        rule_numbers = cluster.get("rule_numbers")
        if disposition in {"new_rule", "strengthen_existing_rule"} and (
            not isinstance(rule_numbers, list)
            or not rule_numbers
            or not all(isinstance(number, int) and number > 0 for number in rule_numbers)
        ):
            _add_issue(
                report,
                "invalid_clusters",
                f"{cluster_loc}.rule_numbers",
                "rule response requires one or more positive rule numbers",
            )
        rationale = _string(cluster.get("rationale"))
        if rationale is None or len(rationale) < 80:
            _add_issue(
                report,
                "invalid_clusters",
                f"{cluster_loc}.rationale",
                "cluster disposition rationale must contain at least 80 characters",
            )

    for bucket, ids in bucket_ids.items():
        if len(ids) >= 3 and not set(ids).issubset(covered):
            missing = sorted(set(ids) - covered)
            _add_issue(
                report,
                "unanswered_cluster",
                f"{location}.clusters",
                f"bucket {bucket} has >=3 findings without disposition: {missing}",
            )


def _validate_strict_entry(
    entry: Any,
    *,
    index: int,
    repo_root: Path,
    max_open_days: dict[str, int],
    release_blocking: set[str],
    report: OutcomeReport,
    audit_ids: set[str],
) -> None:
    location = f"entries[{index}]"
    if not isinstance(entry, dict):
        _add_issue(report, "invalid_entry", location, "strict entry must be a mapping")
        return
    if entry.get("audit_schema_version") != STRICT_ENTRY_VERSION:
        _add_issue(
            report,
            "invalid_entry",
            f"{location}.audit_schema_version",
            f"expected {STRICT_ENTRY_VERSION}",
        )
    audit_id = _string(entry.get("audit_id"))
    if audit_id is None:
        _add_issue(report, "invalid_entry", f"{location}.audit_id", "audit_id required")
    elif audit_id in audit_ids:
        _add_issue(report, "duplicate_audit", f"{location}.audit_id", audit_id)
    else:
        audit_ids.add(audit_id)
    audit_date = parse_iso_date(entry.get("audit_date"))
    if audit_date is None:
        _add_issue(report, "invalid_entry", f"{location}.audit_date", "ISO date required")
        audit_date = date.today()
    elif audit_date > date.today():
        _add_issue(
            report,
            "future_audit",
            f"{location}.audit_date",
            "audit_date cannot be in the future",
        )
    if entry.get("trigger") not in ALLOWED_TRIGGERS:
        _add_issue(
            report,
            "invalid_taxonomy",
            f"{location}.trigger",
            f"expected one of {sorted(ALLOWED_TRIGGERS)}",
        )
    if _string(entry.get("scope")) is None:
        _add_issue(report, "invalid_entry", f"{location}.scope", "scope is required")
    if not isinstance(entry.get("sessions_analyzed"), int) or entry.get("sessions_analyzed") < 1:
        _add_issue(
            report,
            "invalid_entry",
            f"{location}.sessions_analyzed",
            "positive integer required",
        )
    scope_evidence = entry.get("scope_evidence")
    if not isinstance(scope_evidence, list) or len(scope_evidence) < 3:
        _add_issue(
            report,
            "weak_scope",
            f"{location}.scope_evidence",
            "at least three repository paths are required",
        )
    else:
        for path_index, path in enumerate(scope_evidence):
            _validate_existing_path(
                path,
                repo_root=repo_root,
                report=report,
                location=f"{location}.scope_evidence[{path_index}]",
            )
    _validate_reviewer(entry, repo_root=repo_root, report=report, location=location)
    reviewer = entry.get("reviewer")
    reviewed_at = (
        _parse_iso_datetime(reviewer.get("reviewed_at"))
        if isinstance(reviewer, dict)
        else None
    )
    if reviewed_at is not None and reviewed_at.date() != audit_date:
        _add_issue(
            report,
            "invalid_reviewer",
            f"{location}.reviewer.reviewed_at",
            "reviewed_at calendar date must equal audit_date",
        )
    next_audit_due = parse_iso_date(entry.get("next_audit_due"))
    expected_next_due = audit_date + timedelta(days=30)
    if next_audit_due != expected_next_due:
        _add_issue(
            report,
            "invalid_deadline",
            f"{location}.next_audit_due",
            f"must equal audit_date + 30 days ({expected_next_due})",
        )

    findings = entry.get("findings")
    if not isinstance(findings, list):
        _add_issue(report, "missing_findings", f"{location}.findings", "findings list required")
        findings = []
    declared_count = entry.get("findings_count")
    if declared_count != len(findings):
        _add_issue(
            report,
            "count_mismatch",
            f"{location}.findings_count",
            f"declared {declared_count!r}, actual {len(findings)}",
        )
    report.findings_total += len(findings)
    bucket_ids: dict[str, list[str]] = {bucket: [] for bucket in ALLOWED_BUCKETS}
    actual_buckets = {bucket: 0 for bucket in ALLOWED_BUCKETS}
    entry_finding_ids: set[str] = set()
    for finding_index, finding in enumerate(findings):
        bucket, finding_id = _validate_finding(
            finding,
            audit_date=audit_date,
            max_open_days=max_open_days,
            release_blocking=release_blocking,
            repo_root=repo_root,
            report=report,
            location=f"{location}.findings[{finding_index}]",
            entry_finding_ids=entry_finding_ids,
        )
        if bucket is not None:
            actual_buckets[bucket] += 1
            if finding_id is not None:
                bucket_ids[bucket].append(finding_id)
    declared_buckets = entry.get("findings_by_bucket")
    if declared_buckets != actual_buckets:
        _add_issue(
            report,
            "count_mismatch",
            f"{location}.findings_by_bucket",
            f"declared {declared_buckets!r}, actual {actual_buckets}",
        )
    _validate_clusters(entry, bucket_ids=bucket_ids, report=report, location=location)

    completion_session = _string(entry.get("completion_session"))
    if completion_session is None or not _session_is_closed(completion_session, repo_root):
        _add_issue(
            report,
            "unknown_session",
            f"{location}.completion_session",
            f"session is not active or archived: {completion_session!r}",
        )
    proposed = entry.get("rules_proposed")
    if not isinstance(proposed, list):
        _add_issue(report, "invalid_rules", f"{location}.rules_proposed", "list required")
        proposed = []
    implemented = entry.get("rules_implemented")
    implemented_actual = sum(
        1
        for item in proposed
        if isinstance(item, dict) and item.get("status") == "implemented"
    )
    if implemented != implemented_actual:
        _add_issue(
            report,
            "count_mismatch",
            f"{location}.rules_implemented",
            f"declared {implemented!r}, actual {implemented_actual}",
        )


def _validate_lifecycle_transitions(
    strict_entries: list[Any],
    *,
    release_blocking: set[str],
    report: OutcomeReport,
) -> None:
    """Derive current finding state from immutable chronological events.

    Entries are stored newest-first, so reverse iteration yields the event
    timeline. A stable finding ID may recur only to move ``open`` to
    ``resolved``/``accepted_risk`` or ``accepted_risk`` to ``resolved``.
    Identity fields and the original deadline cannot change.
    """
    state: dict[str, dict[str, Any]] = {}
    immutable_fields = ("bucket", "severity", "owner", "tracking", "due_date")
    allowed_transitions = {
        ("open", "resolved"),
        ("open", "accepted_risk"),
        ("accepted_risk", "resolved"),
    }
    for entry in reversed(strict_entries):
        if not isinstance(entry, dict):
            continue
        audit_id = entry.get("audit_id")
        findings = entry.get("findings")
        if not isinstance(findings, list):
            continue
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            finding_id = _string(finding.get("id"))
            status = finding.get("status")
            if finding_id is None or status not in ALLOWED_STATUSES:
                continue
            previous = state.get(finding_id)
            if previous is not None:
                changed = [
                    field_name
                    for field_name in immutable_fields
                    if previous.get(field_name) != finding.get(field_name)
                ]
                if changed:
                    _add_issue(
                        report,
                        "identity_rewrite",
                        f"{audit_id}:{finding_id}",
                        f"lifecycle event changed immutable fields: {changed}",
                    )
                transition = (previous.get("status"), status)
                if transition not in allowed_transitions:
                    _add_issue(
                        report,
                        "invalid_lifecycle",
                        f"{audit_id}:{finding_id}",
                        f"forbidden transition {transition[0]} → {transition[1]}",
                    )
            state[finding_id] = finding

    report.open_findings = []
    report.overdue_findings = []
    report.release_blockers = []
    today = date.today()
    for finding_id, finding in sorted(state.items()):
        status = finding.get("status")
        severity = finding.get("severity")
        due_date = parse_iso_date(finding.get("due_date"))
        if status == "open":
            report.open_findings.append(
                {
                    "id": finding_id,
                    "severity": str(severity),
                    "due_date": str(due_date) if due_date else "",
                }
            )
            if due_date is not None and today > due_date:
                report.overdue_findings.append(finding_id)
            if severity in release_blocking:
                report.release_blockers.append(finding_id)
        elif status == "accepted_risk":
            acceptance = finding.get("acceptance")
            review_after = (
                parse_iso_date(acceptance.get("review_after"))
                if isinstance(acceptance, dict)
                else None
            )
            if review_after is not None and today > review_after:
                report.overdue_findings.append(finding_id)


def _validate_newest_first_order(
    strict_entries: list[Any],
    *,
    report: OutcomeReport,
) -> None:
    previous: datetime | None = None
    for index, entry in enumerate(strict_entries):
        reviewer = entry.get("reviewer") if isinstance(entry, dict) else None
        reviewed_at = (
            _parse_iso_datetime(reviewer.get("reviewed_at"))
            if isinstance(reviewer, dict)
            else None
        )
        if reviewed_at is None:
            continue
        normalized = reviewed_at.astimezone(timezone.utc)
        if previous is not None and normalized > previous:
            _add_issue(
                report,
                "invalid_order",
                f"entries[{index}].reviewer.reviewed_at",
                "strict audits must be stored newest-first",
            )
        previous = normalized


def _strict_entries(registry: dict[str, Any], legacy_count: int) -> list[Any]:
    entries = registry.get("entries")
    if not isinstance(entries, list) or legacy_count > len(entries):
        return []
    return entries[: len(entries) - legacy_count]


def _validate_history(
    registry: dict[str, Any],
    baseline: dict[str, Any] | None,
    *,
    report: OutcomeReport,
) -> None:
    if baseline is None or baseline.get("schema_version") != SCHEMA_VERSION:
        return
    current_policy = registry.get("outcome_policy") or {}
    base_policy = baseline.get("outcome_policy") or {}
    for key in ("legacy_entry_count", "legacy_entries_sha256"):
        if current_policy.get(key) != base_policy.get(key):
            _add_issue(
                report,
                "history_rewrite",
                f"outcome_policy.{key}",
                "legacy boundary differs from trusted Git baseline",
            )
    base_count = base_policy.get("legacy_entry_count")
    current_count = current_policy.get("legacy_entry_count")
    if not isinstance(base_count, int) or not isinstance(current_count, int):
        return
    base_entries = _strict_entries(baseline, base_count)
    current_entries = _strict_entries(registry, current_count)
    current_by_id = {
        entry.get("audit_id"): entry
        for entry in current_entries
        if isinstance(entry, dict) and _string(entry.get("audit_id"))
    }
    for entry in base_entries:
        if not isinstance(entry, dict):
            continue
        audit_id = entry.get("audit_id")
        current = current_by_id.get(audit_id)
        if current is None:
            _add_issue(
                report,
                "history_rewrite",
                "entries",
                f"strict audit removed: {audit_id}",
            )
        elif canonical_sha256(current) != canonical_sha256(entry):
            _add_issue(
                report,
                "history_rewrite",
                "entries",
                f"strict audit changed after publication: {audit_id}",
            )


def audit_registry(
    registry: Any,
    *,
    repo_root: Path = REPO_ROOT,
    baseline: dict[str, Any] | None = None,
) -> OutcomeReport:
    """Validate one parsed registry and optional trusted Git baseline."""
    report = OutcomeReport()
    if not isinstance(registry, dict):
        _add_issue(report, "invalid_registry", "$", "root must be a mapping")
        return report
    report.schema_version = registry.get("schema_version")
    if report.schema_version != SCHEMA_VERSION:
        _add_issue(
            report,
            "invalid_schema",
            "schema_version",
            f"expected schema_version {SCHEMA_VERSION}",
        )
        return report

    taxonomy = registry.get("taxonomy")
    expected_taxonomy = {
        "trigger": sorted(ALLOWED_TRIGGERS),
        "bucket": sorted(ALLOWED_BUCKETS),
        "severity": ["critical", "high", "medium", "low"],
        "status": sorted(ALLOWED_STATUSES),
        "evidence_kind": sorted(ALLOWED_EVIDENCE_KINDS),
        "reviewer_attribution": sorted(ALLOWED_REVIEWER_ATTRIBUTIONS),
        "cluster_disposition": sorted(ALLOWED_CLUSTER_DISPOSITIONS),
    }
    if taxonomy != expected_taxonomy:
        _add_issue(
            report,
            "invalid_taxonomy",
            "taxonomy",
            "registry taxonomy must equal the schema v3 closed taxonomy",
        )

    max_days, release_blocking, legacy_count, legacy_digest = _validate_policy(
        registry,
        report,
    )
    entries = registry.get("entries")
    if not isinstance(entries, list):
        _add_issue(report, "invalid_registry", "entries", "entries must be a list")
        return report
    if legacy_count > len(entries):
        _add_issue(
            report,
            "legacy_boundary",
            "outcome_policy.legacy_entry_count",
            "legacy count exceeds total entries",
        )
        return report
    legacy_entries = entries[len(entries) - legacy_count :] if legacy_count else []
    report.legacy_entries = len(legacy_entries)
    if legacy_digest is not None and canonical_sha256(legacy_entries) != legacy_digest:
        _add_issue(
            report,
            "legacy_tamper",
            "outcome_policy.legacy_entries_sha256",
            "legacy suffix digest does not match",
        )

    strict_entries = entries[: len(entries) - legacy_count]
    report.strict_entries = len(strict_entries)
    if not strict_entries:
        _add_issue(report, "missing_strict_audit", "entries", "at least one schema v3 audit is required")
    audit_ids: set[str] = set()
    for index, entry in enumerate(strict_entries):
        _validate_strict_entry(
            entry,
            index=index,
            repo_root=repo_root,
            max_open_days=max_days,
            release_blocking=release_blocking,
            report=report,
            audit_ids=audit_ids,
        )
    _validate_newest_first_order(strict_entries, report=report)
    _validate_lifecycle_transitions(
        strict_entries,
        release_blocking=release_blocking,
        report=report,
    )
    _validate_history(registry, baseline, report=report)
    return report


def load_registry(path: Path = REGISTRY) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"{path}: root must be a mapping")
    return payload


def load_git_baseline(base_ref: str, *, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", base_ref, "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if ancestor.returncode != 0:
        raise ValueError(f"--base-ref is not an ancestor of HEAD: {base_ref}")
    proc = subprocess.run(
        ["git", "show", f"{base_ref}:{REGISTRY_REPO_PATH}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise ValueError(f"cannot read trusted baseline {base_ref}:{REGISTRY_REPO_PATH}")
    payload = yaml.safe_load(proc.stdout)
    if not isinstance(payload, dict):
        raise ValueError("trusted baseline registry root must be a mapping")
    return payload


def _format_report(report: OutcomeReport, *, release_mode: bool) -> str:
    mode = "release-mode" if release_mode else "check"
    lines = [
        f"Rule #58 audit outcomes ({mode})",
        f"  strict audits: {report.strict_entries}",
        f"  preserved legacy audits: {report.legacy_entries}",
        f"  explicit findings: {report.findings_total}",
        f"  open findings: {len(report.open_findings)}",
        f"  overdue findings: {len(report.overdue_findings)}",
        f"  release blockers: {len(report.release_blockers)}",
    ]
    for issue in report.issues:
        lines.append(f"  ERROR [{issue.code}] {issue.location}: {issue.message}")
    if report.overdue_findings:
        lines.append(f"  ERROR overdue: {', '.join(sorted(set(report.overdue_findings)))}")
    if release_mode and report.release_blockers:
        lines.append(f"  ERROR release blockers: {', '.join(sorted(set(report.release_blockers)))}")
    ok = report.release_ok if release_mode else report.check_ok
    lines.append("  PASS" if ok else "  FAIL")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--release-mode", action="store_true")
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--json", action="store_true")
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--base-ref")
    args = parser.parse_args(argv)

    try:
        registry = load_registry(args.registry)
        baseline = (
            load_git_baseline(args.base_ref, repo_root=args.repo_root)
            if args.base_ref
            else None
        )
        if os.environ.get("GITHUB_ACTIONS") == "true" and args.check and not args.base_ref:
            raise ValueError("GitHub --check requires trusted --base-ref")
        report = audit_registry(
            registry,
            repo_root=args.repo_root,
            baseline=baseline,
        )
    except (OSError, ValueError, yaml.YAMLError) as exc:
        if args.json:
            sys.stdout.write(json.dumps({"check_ok": False, "error": str(exc)}, indent=2) + "\n")
        else:
            sys.stderr.write(f"Rule #58 audit outcome gate failed loud: {exc}\n")
        return 1

    if args.json:
        sys.stdout.write(json.dumps(report.to_dict(), indent=2, default=str) + "\n")
        return 0
    release_mode = bool(args.release_mode)
    sys.stdout.write(_format_report(report, release_mode=release_mode))
    if args.report:
        return 0
    return 0 if (report.release_ok if release_mode else report.check_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
