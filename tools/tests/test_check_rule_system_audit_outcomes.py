"""Substantive tests for the Rule #58 schema-v3 outcome gate."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_rule_system_audit_outcomes as gate  # noqa: E402
import migrate_rule_system_audit_v2_to_v3 as migration  # noqa: E402


def _prepare_repo(tmp_path: Path) -> Path:
    (tmp_path / "tools" / "tests").mkdir(parents=True)
    (tmp_path / "docs" / "system" / "SESSION_ARCHIVE").mkdir(parents=True)
    (tmp_path / "tools" / "example_gate.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "tools" / "tests" / "test_example_gate.py").write_text(
        "def test_value():\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "system" / "RULE_SYSTEM_AUDIT.yaml").write_text(
        "schema_version: 3\n",
        encoding="utf-8",
    )
    (tmp_path / "PENDING_PLAN.md").write_text(
        "# Current\n"
        "### J-RULE58-OUTCOMES-V3 — 2026-07-31 — COMPLETE\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "system" / "SESSION_ARCHIVE" / "INDEX.md").write_text(
        "# Archive\n",
        encoding="utf-8",
    )
    return tmp_path


def _resolved_finding(finding_id: str = "F58-TEST-001") -> dict:
    today = date.today().isoformat()
    return {
        "id": finding_id,
        "bucket": "workflow",
        "severity": "high",
        "summary": "A concrete audit workflow defect with enforceable evidence.",
        "status": "resolved",
        "owner": "governance",
        "tracking": "J-RULE58-OUTCOMES-V3",
        "due_date": today,
        "resolution": {
            "session": "J-RULE58-OUTCOMES-V3",
            "resolved_at": today,
            "evidence": [
                {"kind": "gate", "path": "tools/example_gate.py"},
                {"kind": "test", "path": "tools/tests/test_example_gate.py"},
            ],
        },
    }


def _entry(findings: list[dict] | None = None) -> dict:
    findings = findings if findings is not None else [_resolved_finding()]
    buckets = {bucket: 0 for bucket in gate.ALLOWED_BUCKETS}
    for finding in findings:
        buckets[finding["bucket"]] += 1
    return {
        "audit_schema_version": 3,
        "audit_id": "AUD-RULE58-TEST",
        "audit_date": date.today().isoformat(),
        "trigger": "user_deep_inspection",
        "scope": "Rule-system outcome enforcement test fixture.",
        "sessions_analyzed": 1,
        "scope_evidence": [
            "PENDING_PLAN.md",
            "tools/example_gate.py",
            "tools/tests/test_example_gate.py",
        ],
        "reviewer": {
            "attribution": "user_directive",
            "actor_id": "test_actor",
            "reviewed_at": f"{date.today().isoformat()}T12:00:00+00:00",
            "evidence_path": "PENDING_PLAN.md",
        },
        "findings_count": len(findings),
        "findings_by_bucket": buckets,
        "findings": findings,
        "clusters": [],
        "rules_proposed": [],
        "rules_implemented": 0,
        "completion_session": "J-RULE58-OUTCOMES-V3",
        "next_audit_due": (date.today() + timedelta(days=30)).isoformat(),
        "release_questions": {
            "answered_by": "test_actor",
            "answered_at": f"{date.today().isoformat()}T12:00:00Z",
            "q1_what_might_lie": "tools/example_gate.py::VALUE could report a result not justified by the actual audit findings and evidence.",
            "q2_what_adversary_exploits": "tools/example_gate.py::VALUE could be changed while a weak freshness-only gate continues to return green.",
            "q3_what_inspector_assumes": "DO-178C review assumes tools/tests/test_example_gate.py binds each closure claim to executable evidence.",
        },
    }


def _registry(legacy: list[dict] | None = None, findings: list[dict] | None = None) -> dict:
    legacy = legacy if legacy is not None else [{"audit_date": "2026-06-04", "notes": "legacy"}]
    return {
        "schema_version": 3,
        "taxonomy": {
            "trigger": sorted(gate.ALLOWED_TRIGGERS),
            "bucket": sorted(gate.ALLOWED_BUCKETS),
            "severity": ["critical", "high", "medium", "low"],
            "status": sorted(gate.ALLOWED_STATUSES),
            "evidence_kind": sorted(gate.ALLOWED_EVIDENCE_KINDS),
            "reviewer_attribution": sorted(gate.ALLOWED_REVIEWER_ATTRIBUTIONS),
            "cluster_disposition": sorted(gate.ALLOWED_CLUSTER_DISPOSITIONS),
        },
        "outcome_policy": {
            "strict_entry_schema_version": 3,
            "legacy_entry_count": len(legacy),
            "legacy_entries_sha256": gate.canonical_sha256(legacy),
            "max_open_days": gate.DEFAULT_MAX_OPEN_DAYS,
            "release_blocking_severities": sorted(
                gate.DEFAULT_RELEASE_BLOCKING_SEVERITIES
            ),
        },
        "entries": [_entry(findings), *legacy],
    }


def test_positive_resolved_finding_has_gate_and_test_evidence(tmp_path):
    repo = _prepare_repo(tmp_path)
    report = gate.audit_registry(_registry(), repo_root=repo)
    assert report.check_ok is True, report.to_dict()
    assert report.release_ok is True
    assert report.findings_total == 1


def test_negative_legacy_tamper_breaks_preserved_digest(tmp_path):
    repo = _prepare_repo(tmp_path)
    registry = _registry()
    registry["entries"][-1]["notes"] = "rewritten history"
    report = gate.audit_registry(registry, repo_root=repo)
    assert report.check_ok is False
    assert any(issue.code == "legacy_tamper" for issue in report.issues)


def test_negative_declared_finding_count_must_equal_list(tmp_path):
    repo = _prepare_repo(tmp_path)
    registry = _registry()
    registry["entries"][0]["findings_count"] = 99
    report = gate.audit_registry(registry, repo_root=repo)
    assert any(issue.code == "count_mismatch" for issue in report.issues)


def test_negative_resolved_finding_requires_independent_test_evidence(tmp_path):
    repo = _prepare_repo(tmp_path)
    finding = _resolved_finding()
    finding["resolution"]["evidence"][1]["kind"] = "documentation"
    report = gate.audit_registry(_registry(findings=[finding]), repo_root=repo)
    assert any(issue.code == "weak_resolution" for issue in report.issues)


def test_negative_unknown_completion_session_is_rejected(tmp_path):
    repo = _prepare_repo(tmp_path)
    registry = _registry()
    registry["entries"][0]["completion_session"] = "J-NOT-RECORDED"
    report = gate.audit_registry(registry, repo_root=repo)
    assert any(issue.code == "unknown_session" for issue in report.issues)


def test_negative_in_progress_session_cannot_prove_resolution(tmp_path):
    repo = _prepare_repo(tmp_path)
    (repo / "PENDING_PLAN.md").write_text(
        "# Current\n"
        "### J-RULE58-OUTCOMES-V3 — 2026-07-31 — IN PROGRESS\n",
        encoding="utf-8",
    )
    report = gate.audit_registry(_registry(), repo_root=repo)
    session_issues = [
        issue for issue in report.issues if issue.code == "unknown_session"
    ]
    assert len(session_issues) >= 2
    assert any("completion_session" in issue.location for issue in session_issues)


def test_edge_future_dated_audit_cannot_reset_freshness_clock(tmp_path):
    repo = _prepare_repo(tmp_path)
    registry = _registry()
    future = date.today() + timedelta(days=1)
    registry["entries"][0]["audit_date"] = future.isoformat()
    registry["entries"][0]["reviewer"]["reviewed_at"] = (
        f"{future.isoformat()}T12:00:00+00:00"
    )
    registry["entries"][0]["next_audit_due"] = (
        future + timedelta(days=30)
    ).isoformat()
    report = gate.audit_registry(registry, repo_root=repo)
    assert any(issue.code == "future_audit" for issue in report.issues)


def test_edge_open_high_finding_passes_check_but_blocks_release(tmp_path):
    repo = _prepare_repo(tmp_path)
    audit_day = date.today()
    finding = {
        "id": "F58-OPEN-HIGH",
        "bucket": "semantic",
        "severity": "high",
        "summary": "A high outcome remains open before its deterministic deadline.",
        "status": "open",
        "owner": "governance",
        "tracking": "J-RULE58-OUTCOMES-V3",
        "due_date": (audit_day + timedelta(days=30)).isoformat(),
    }
    report = gate.audit_registry(_registry(findings=[finding]), repo_root=repo)
    assert report.check_ok is True, report.to_dict()
    assert report.release_ok is False
    assert report.release_blockers == ["F58-OPEN-HIGH"]


def test_edge_overdue_low_finding_blocks_normal_check(tmp_path):
    repo = _prepare_repo(tmp_path)
    audit_day = date.today() - timedelta(days=91)
    finding = {
        "id": "F58-OVERDUE-LOW",
        "bucket": "other",
        "severity": "low",
        "summary": "A low finding has exceeded the fixed ninety-day SLA.",
        "status": "open",
        "owner": "governance",
        "tracking": "J-RULE58-OUTCOMES-V3",
        "due_date": (audit_day + timedelta(days=90)).isoformat(),
    }
    registry = _registry(findings=[finding])
    registry["entries"][0]["audit_date"] = audit_day.isoformat()
    report = gate.audit_registry(registry, repo_root=repo)
    assert report.check_ok is False
    assert "F58-OVERDUE-LOW" in report.overdue_findings


def test_negative_high_risk_cannot_be_accepted(tmp_path):
    repo = _prepare_repo(tmp_path)
    review_day = date.today() + timedelta(days=30)
    finding = {
        "id": "F58-ACCEPTED-HIGH",
        "bucket": "semantic",
        "severity": "high",
        "summary": "High risk is not eligible for an accepted-risk escape.",
        "status": "accepted_risk",
        "owner": "governance",
        "tracking": "J-RULE58-OUTCOMES-V3",
        "due_date": review_day.isoformat(),
        "acceptance": {
            "accepted_by": "test_actor",
            "review_after": review_day.isoformat(),
            "rationale": "This rationale is deliberately long enough to show that length cannot make a high-severity finding eligible for acceptance under the release contract.",
        },
    }
    report = gate.audit_registry(_registry(findings=[finding]), repo_root=repo)
    assert any(issue.code == "invalid_acceptance" for issue in report.issues)


def test_negative_duplicate_finding_identity_is_rejected(tmp_path):
    repo = _prepare_repo(tmp_path)
    first = _resolved_finding("F58-DUPLICATE")
    second = copy.deepcopy(first)
    second["bucket"] = "semantic"
    report = gate.audit_registry(_registry(findings=[first, second]), repo_root=repo)
    assert any(issue.code == "duplicate_finding" for issue in report.issues)


def test_edge_three_finding_bucket_requires_rule_disposition(tmp_path):
    repo = _prepare_repo(tmp_path)
    findings = [_resolved_finding(f"F58-CLUSTER-{index}") for index in range(3)]
    report = gate.audit_registry(_registry(findings=findings), repo_root=repo)
    assert any(issue.code == "unanswered_cluster" for issue in report.issues)


def test_negative_git_baseline_strict_audit_cannot_be_rewritten(tmp_path):
    repo = _prepare_repo(tmp_path)
    baseline = _registry()
    current = copy.deepcopy(baseline)
    current["entries"][0]["scope"] = "rewritten after publication"
    report = gate.audit_registry(current, repo_root=repo, baseline=baseline)
    assert any(issue.code == "history_rewrite" for issue in report.issues)


def test_positive_open_finding_resolves_in_new_append_only_audit(tmp_path):
    repo = _prepare_repo(tmp_path)
    due = date.today() + timedelta(days=30)
    opened = {
        "id": "F58-LIFECYCLE",
        "bucket": "workflow",
        "severity": "high",
        "summary": "Finding opens in one immutable audit and closes in another.",
        "status": "open",
        "owner": "governance",
        "tracking": "J-RULE58-OUTCOMES-V3",
        "due_date": due.isoformat(),
    }
    resolved = _resolved_finding("F58-LIFECYCLE")
    for key in ("bucket", "severity", "owner", "tracking"):
        resolved[key] = opened[key]
    resolved["summary"] = opened["summary"]
    resolved["due_date"] = due.isoformat()
    older = _entry([opened])
    older["audit_id"] = "AUD-RULE58-OPEN"
    older["reviewer"]["reviewed_at"] = f"{date.today().isoformat()}T10:00:00+00:00"
    newer = _entry([resolved])
    newer["audit_id"] = "AUD-RULE58-RESOLVE"
    newer["reviewer"]["reviewed_at"] = f"{date.today().isoformat()}T11:00:00+00:00"
    registry = _registry()
    registry["entries"] = [newer, older, registry["entries"][-1]]
    report = gate.audit_registry(registry, repo_root=repo)
    assert report.check_ok is True, report.to_dict()
    assert report.open_findings == []
    assert report.release_blockers == []


def test_negative_resolved_finding_cannot_reopen_in_later_audit(tmp_path):
    repo = _prepare_repo(tmp_path)
    resolved = _resolved_finding("F58-NO-REOPEN")
    reopened = {
        key: copy.deepcopy(value)
        for key, value in resolved.items()
        if key != "resolution"
    }
    reopened["status"] = "open"
    reopened["due_date"] = (date.today() + timedelta(days=30)).isoformat()
    older = _entry([resolved])
    older["audit_id"] = "AUD-RULE58-RESOLVED"
    newer = _entry([reopened])
    newer["audit_id"] = "AUD-RULE58-REOPEN"
    registry = _registry()
    registry["entries"] = [newer, older, registry["entries"][-1]]
    report = gate.audit_registry(registry, repo_root=repo)
    assert any(issue.code == "invalid_lifecycle" for issue in report.issues)


def test_positive_migration_is_deterministic_and_preserves_every_legacy_entry():
    source = {
        "schema_version": 2,
        "entries": [
            {"audit_date": "2026-06-04", "notes": "first"},
            {"audit_date": "2026-06-05", "notes": "second"},
        ],
    }
    first = migration.migrate(copy.deepcopy(source))
    second = migration.migrate(copy.deepcopy(source))
    assert first == second
    assert first["entries"] == source["entries"]
    assert first["outcome_policy"]["legacy_entry_count"] == 2
    assert first["outcome_policy"]["legacy_entries_sha256"] == gate.canonical_sha256(
        source["entries"]
    )


def test_negative_migration_refuses_to_invent_outcomes_for_v3():
    try:
        migration.migrate({"schema_version": 3, "entries": []})
    except ValueError as exc:
        assert "schema_version 2" in str(exc)
    else:
        raise AssertionError("migration must fail closed on non-v2 input")


def test_smoke_live_repo_outcome_gate_passes():
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "check_rule_system_audit_outcomes.py"),
            "--check",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"
    assert "PASS" in proc.stdout


def test_edge_json_report_is_machine_readable(tmp_path):
    repo = _prepare_repo(tmp_path)
    registry_path = repo / "docs" / "system" / "RULE_SYSTEM_AUDIT.yaml"
    registry_path.write_text(
        yaml.safe_dump(_registry(), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "check_rule_system_audit_outcomes.py"),
            "--json",
            "--registry",
            str(registry_path),
            "--repo-root",
            str(repo),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    data = json.loads(proc.stdout)
    assert proc.returncode == 0
    assert data["check_ok"] is True
    assert data["findings_total"] == 1
