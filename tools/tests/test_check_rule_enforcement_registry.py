"""Tests for the canonical rule-enforcement truth registry."""

from __future__ import annotations

import copy
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_rule_enforcement_registry as gate  # noqa: E402


def _registry_data() -> dict:
    clock_started = date.today()
    original_deadline = clock_started + timedelta(days=30)
    return {
        "schema_version": gate.SCHEMA_VERSION,
        **gate.EXPECTED_AUTHORITIES,
        "taxonomy": {
            "status": gate.EXPECTED_STATUSES,
            "guidance_reason": gate.EXPECTED_GUIDANCE_REASONS,
            "gap_priority": gate.GAP_PRIORITIES,
            "gap_gate_status": gate.GAP_GATE_STATUSES,
        },
        "gap_gate_status_definitions": copy.deepcopy(gate.EXPECTED_GAP_GATE_STATUS_DEFINITIONS),
        "gap_clock_policy": copy.deepcopy(gate.EXPECTED_GAP_CLOCK_POLICY),
        "definitions": gate.EXPECTED_DEFINITIONS,
        "invariants": {name: True for name in gate.REQUIRED_INVARIANTS},
        "counts": {"enforced": 1, "gap": 1, "guidance": 1},
        "enforced": {
            1: {
                "scope_ar": "نطاق آلي واضح.",
                "gates": [
                    {
                        "tool": "tools/check_dummy.py",
                        "tests": ["tools/tests/test_check_dummy.py"],
                    }
                ],
            }
        },
        "gaps": {
            2: {
                "target_gate": "tools/check_rule_two.py",
                "gate_status": "planned",
                "tracking": "J-RULES.ENFORCEMENT.GAP.002",
                "closure_condition_ar": "إنشاء بوابة حاجبة واختبارات كافية للنطاق الكامل.",
                "priority": "critical",
                "priority_rationale_ar": "قاعدة طيران حرجة تحتاج إغلاقاً مبكراً.",
                "clock_started_at": clock_started.isoformat(),
                "original_deadline": original_deadline.isoformat(),
                "current_deadline": original_deadline.isoformat(),
                "extension_count": 0,
                "extension_history": [],
            }
        },
        "guidance": {
            3: {
                "guidance_reason": "human_judgment",
                "rationale_ar": "هذا الحكم يحتاج مراجعة هندسية بشرية متعددة المجالات.",
            }
        },
    }


def _write_registry(root: Path, data: dict) -> None:
    path = root / gate.REGISTRY_REL
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _write_clean_tree(tmp_path: Path) -> dict:
    rules_dir = tmp_path / "docs" / "system" / "RULES"
    rules_dir.mkdir(parents=True)
    manifest = []
    for number in (1, 2, 3):
        stem = f"rule_{number:02d}_example"
        manifest.append(f"{number:03d}\t{stem}\tExample {number}")
        (rules_dir / f"{stem}.md").write_text(
            f"### Rule #{number} — Example\n",
            encoding="utf-8",
        )
    (tmp_path / gate.MANIFEST_REL).write_text(
        "\n".join(manifest) + "\n",
        encoding="utf-8",
    )

    data = _registry_data()
    _write_registry(tmp_path, data)

    tools_dir = tmp_path / "tools"
    tests_dir = tools_dir / "tests"
    tests_dir.mkdir(parents=True)
    (tools_dir / "check_dummy.py").write_text(
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    (tests_dir / "test_check_dummy.py").write_text(
        "\n".join(f"def test_case_{index}(): pass" for index in range(5)) + "\n",
        encoding="utf-8",
    )
    (tools_dir / "rules_for_paths.py").write_text(
        'CONTEXT_MAP = "_CONTEXT_MAP.yaml"\n',
        encoding="utf-8",
    )

    workflows = tmp_path / gate.WORKFLOWS_REL
    workflows.mkdir(parents=True)
    (workflows / "test.yml").write_text(
        "jobs:\n"
        "  verify:\n"
        "    steps:\n"
        "      - name: dummy gate\n"
        "        run: python3 tools/check_dummy.py --check\n",
        encoding="utf-8",
    )
    (tmp_path / gate.AGENTS_REL).write_text(
        f"`{gate.REGISTRY_REL}`\n"
        "`enforced`: blocking.\n"
        "`gap`: incomplete automation.\n"
        "`guidance`: human judgment.\n",
        encoding="utf-8",
    )
    return data


def test_clean_registry_passes(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    result = gate.audit(tmp_path)
    assert result["issues"] == []
    assert result["gap_gate_status_counts"] == {
        "planned": 1,
        "partial": 0,
        "exists": 0,
    }


def test_missing_manifest_rule_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    del changed["guidance"][3]
    changed["counts"]["guidance"] = 0
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("manifest rules missing: [3]" in issue for issue in issues)


def test_rule_classified_twice_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["gaps"][1] = copy.deepcopy(changed["gaps"][2])
    changed["gaps"][1]["tracking"] = "J-RULES.ENFORCEMENT.GAP.001"
    changed["counts"]["gap"] = 2
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("classified more than once: [1]" in issue for issue in issues)


def test_enforced_rule_missing_tool_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["enforced"][1]["gates"][0]["tool"] = "tools/check_missing.py"
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("missing file tools/check_missing.py" in issue for issue in issues)


def test_report_only_ci_invocation_is_not_enforcement(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    workflow = tmp_path / gate.WORKFLOWS_REL / "test.yml"
    workflow.write_text(
        "jobs:\n  verify:\n    steps:\n      - run: python3 tools/check_dummy.py --report\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("no blocking CI invocation" in issue for issue in issues)


def test_continue_on_error_is_not_enforcement(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    workflow = tmp_path / gate.WORKFLOWS_REL / "test.yml"
    workflow.write_text(
        "jobs:\n"
        "  verify:\n"
        "    steps:\n"
        "      - continue-on-error: true\n"
        "        run: python3 tools/check_dummy.py --check\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("no blocking CI invocation" in issue for issue in issues)


def test_shell_true_neutralizer_is_not_enforcement(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    workflow = tmp_path / gate.WORKFLOWS_REL / "test.yml"
    workflow.write_text(
        "jobs:\n  verify:\n    steps:\n      - run: python3 tools/check_dummy.py --check || true\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("no blocking CI invocation" in issue for issue in issues)


def test_enforced_gate_with_fewer_than_five_tests_fails(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    test_file = tmp_path / "tools" / "tests" / "test_check_dummy.py"
    test_file.write_text(
        "\n".join(f"def test_case_{index}(): pass" for index in range(4)) + "\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("4 test function(s); at least 5 required" in issue for issue in issues)


def test_gap_requires_deterministic_tracking_id(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["gaps"][2]["tracking"] = "J-SOMETHING-ELSE"
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("J-RULES.ENFORCEMENT.GAP.002" in issue for issue in issues)


def test_gap_rejects_unknown_gate_status(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["gaps"][2]["gate_status"] = "almost_done"
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("gate_status must be one of" in issue for issue in issues)


def test_gap_status_definitions_cannot_drift(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["gap_gate_status_definitions"]["exists"] = "A file is nearby."
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("gap_gate_status_definitions must preserve" in issue for issue in issues)


def test_planned_gap_rejects_existing_target_gate(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    (tmp_path / "tools" / "check_rule_two.py").write_text(
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("gate_status=planned but target gate exists" in issue for issue in issues)


def test_partial_gap_requires_existing_target_gate(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["gaps"][2]["gate_status"] = "partial"
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("missing file tools/check_rule_two.py" in issue for issue in issues)


def test_partial_gap_with_existing_target_gate_passes(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    data["gaps"][2]["gate_status"] = "partial"
    _write_registry(tmp_path, data)
    (tmp_path / "tools" / "check_rule_two.py").write_text(
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    assert gate.audit(tmp_path)["issues"] == []


def test_exists_gap_requires_existing_target_gate(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["gaps"][2]["gate_status"] = "exists"
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("missing file tools/check_rule_two.py" in issue for issue in issues)


def test_exists_gap_with_existing_target_gate_passes(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    data["gaps"][2]["gate_status"] = "exists"
    _write_registry(tmp_path, data)
    (tmp_path / "tools" / "check_rule_two.py").write_text(
        "raise SystemExit(0)\n",
        encoding="utf-8",
    )
    assert gate.audit(tmp_path)["issues"] == []


def test_gap_without_clock_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    del changed["gaps"][2]["original_deadline"]
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("original_deadline must be an ISO date" in issue for issue in issues)


def test_gap_deadline_must_match_priority_sla(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["gaps"][2]["original_deadline"] = "2099-12-31"
    changed["gaps"][2]["current_deadline"] = "2099-12-31"
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("clock_started_at + 30 days" in issue for issue in issues)


def test_expired_gap_is_blocking(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    result = gate.audit(
        tmp_path,
        today=date.today() + timedelta(days=31),
    )
    assert any("hard deadline expired" in issue for issue in result["issues"])


def test_upcoming_gap_deadline_is_visible_warning(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    deadline = gate._parse_date(data["gaps"][2]["current_deadline"])
    assert deadline is not None
    result = gate.audit(tmp_path, today=deadline - timedelta(days=7))
    assert result["issues"] == []
    assert any("due in 7 day(s)" in warning for warning in result["warnings"])


def test_current_deadline_cannot_move_without_history(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    deadline = gate._parse_date(changed["gaps"][2]["current_deadline"])
    assert deadline is not None
    changed["gaps"][2]["current_deadline"] = (deadline + timedelta(days=1)).isoformat()
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("current_deadline changed without a recorded extension" in issue for issue in issues)


def test_extension_is_single_bounded_and_pre_expiry(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    entry = changed["gaps"][2]
    original = gate._parse_date(entry["original_deadline"])
    assert original is not None
    extended = original + timedelta(days=30)
    entry["current_deadline"] = extended.isoformat()
    entry["extension_count"] = 1
    entry["extension_history"] = [
        {
            "recorded_at": original.isoformat(),
            "recorded_in_session": "J-EXTEND",
            "from_deadline": original.isoformat(),
            "to_deadline": extended.isoformat(),
            "rationale": ("Dependency evidence requires one bounded reviewed extension."),
        }
    ]
    _write_registry(tmp_path, changed)
    assert gate.audit(tmp_path)["issues"] == []


def test_history_rejects_gap_deadline_rewrite() -> None:
    old = _registry_data()
    new = copy.deepcopy(old)
    new["gaps"][2]["original_deadline"] = "2099-12-31"
    issues = gate.compare_registry_history(old, new)
    assert any("immutable original_deadline changed" in issue for issue in issues)


def test_history_rejects_gate_status_regression() -> None:
    old = _registry_data()
    old["gaps"][2]["gate_status"] = "exists"
    new = copy.deepcopy(old)
    new["gaps"][2]["gate_status"] = "partial"
    issues = gate.compare_registry_history(old, new)
    assert any("gate_status cannot regress from exists to partial" in issue for issue in issues)


def test_history_allows_gate_status_progression() -> None:
    old = _registry_data()
    new = copy.deepcopy(old)
    new["gaps"][2]["gate_status"] = "partial"
    assert gate.compare_registry_history(old, new) == []


def test_history_rejects_gap_deletion() -> None:
    old = _registry_data()
    new = copy.deepcopy(old)
    del new["gaps"][2]
    issues = gate.compare_registry_history(old, new)
    assert any("cannot be deleted without moving to enforced" in issue for issue in issues)


def test_history_rejects_extension_event_rewrite() -> None:
    old = _registry_data()
    original = gate._parse_date(old["gaps"][2]["original_deadline"])
    assert original is not None
    extended = original + timedelta(days=30)
    event = {
        "recorded_at": original.isoformat(),
        "recorded_in_session": "J-EXTEND",
        "from_deadline": original.isoformat(),
        "to_deadline": extended.isoformat(),
        "rationale": "A reviewed dependency requires one bounded extension.",
    }
    old["gaps"][2]["extension_count"] = 1
    old["gaps"][2]["extension_history"] = [event]
    old["gaps"][2]["current_deadline"] = extended.isoformat()
    new = copy.deepcopy(old)
    new["gaps"][2]["extension_history"][0]["rationale"] = (
        "Rewritten historical rationale must not be accepted."
    )
    issues = gate.compare_registry_history(old, new)
    assert any("extension_history is not append-only" in issue for issue in issues)


def test_extension_recorded_after_expiry_fails(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    entry = changed["gaps"][2]
    original = gate._parse_date(entry["original_deadline"])
    assert original is not None
    extended = original + timedelta(days=30)
    entry["current_deadline"] = extended.isoformat()
    entry["extension_count"] = 1
    entry["extension_history"] = [
        {
            "recorded_at": (original + timedelta(days=1)).isoformat(),
            "recorded_in_session": "J-LATE-EXTEND",
            "from_deadline": original.isoformat(),
            "to_deadline": extended.isoformat(),
            "rationale": "A retroactive extension must fail even with a long rationale.",
        }
    ]
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("recorded on/before expiry" in issue for issue in issues)


def test_history_allows_gap_to_close_only_as_enforced() -> None:
    old = _registry_data()
    closed = copy.deepcopy(old)
    del closed["gaps"][2]
    closed["enforced"][2] = {
        "scope_ar": "أصبح النطاق محروساً بالكامل.",
        "gates": [],
    }
    assert gate.compare_registry_history(old, closed) == []

    downgraded = copy.deepcopy(old)
    del downgraded["gaps"][2]
    downgraded["guidance"][2] = {
        "guidance_reason": "human_judgment",
        "rationale_ar": "محاولة هروب من gap قابلة للأتمتة.",
    }
    issues = gate.compare_registry_history(old, downgraded)
    assert any("cannot be downgraded to guidance" in issue for issue in issues)


def test_history_rejects_enforced_status_regression() -> None:
    old = _registry_data()
    new = copy.deepcopy(old)
    del new["enforced"][1]
    issues = gate.compare_registry_history(old, new)
    assert any("classification may not regress" in issue for issue in issues)


def test_multi_commit_regression_is_caught_against_branch_base() -> None:
    """A second commit cannot green-wash an enforced→gap regression."""
    branch_base = _registry_data()
    downgrade_commit = copy.deepcopy(branch_base)
    del downgrade_commit["enforced"][1]
    downgrade_commit["gaps"][1] = copy.deepcopy(downgrade_commit["gaps"][2])
    downgrade_commit["gaps"][1]["tracking"] = "J-RULES.ENFORCEMENT.GAP.001"
    latest_commit = copy.deepcopy(downgrade_commit)
    latest_commit["metadata_only_change"] = "second commit"

    assert gate.compare_registry_history(downgrade_commit, latest_commit) == []
    issues = gate.compare_registry_history(branch_base, latest_commit)
    assert any("classification may not regress" in issue for issue in issues)


def test_ci_pr_uses_pull_request_base_sha() -> None:
    sha = "1" * 40
    expected, event_name, issues = gate.expected_ci_history_base(
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "pull_request",
        },
        event_payload={"pull_request": {"base": {"sha": sha}}},
    )
    assert issues == []
    assert event_name == "pull_request"
    assert expected == sha


def test_ci_push_uses_before_sha() -> None:
    sha = "2" * 40
    expected, event_name, issues = gate.expected_ci_history_base(
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "push",
        },
        event_payload={"before": sha},
    )
    assert issues == []
    assert event_name == "push"
    assert expected == sha


def test_ci_workflow_dispatch_requires_explicit_sha() -> None:
    sha = "3" * 40
    expected, event_name, issues = gate.expected_ci_history_base(
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
        },
        event_payload={"inputs": {gate.WORKFLOW_DISPATCH_BASE_INPUT: sha}},
    )
    assert issues == []
    assert event_name == "workflow_dispatch"
    assert expected == sha


def test_ci_rejects_missing_or_zero_event_baseline() -> None:
    env = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "push",
    }
    for payload in ({}, {"before": "0" * 40}):
        expected, _, issues = gate.expected_ci_history_base(
            environ=env,
            event_payload=payload,
        )
        assert expected is None
        assert issues


def test_ci_rejects_base_ref_that_does_not_match_event() -> None:
    issues = gate.validate_ci_history_contract(
        ROOT,
        "2" * 40,
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "pull_request",
        },
        event_payload={"pull_request": {"base": {"sha": "1" * 40}}},
    )
    assert any("does not match" in issue for issue in issues)


def test_ci_rejects_current_head_as_history_baseline() -> None:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    issues = gate.validate_ci_history_contract(
        ROOT,
        head,
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "push",
        },
        event_payload={"before": head},
    )
    assert any("current-state-only" in issue for issue in issues)


def test_cli_check_fails_closed_in_ci_without_event_payload(
    monkeypatch,
    capsys,
) -> None:
    """The CLI cannot silently fall back to current-state-only inside CI."""
    monkeypatch.setattr(sys, "argv", ["check_rule_enforcement_registry.py", "--check"])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert gate.main() == 1
    assert "requires GITHUB_EVENT_PATH" in capsys.readouterr().out


def test_live_workflow_uses_event_baseline_not_head_parent() -> None:
    workflow = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    assert "github.event.pull_request.base.sha" in workflow
    assert "github.event.before" in workflow
    assert "github.event.inputs.rule_enforcement_base_sha" in workflow
    assert "fetch-depth: 0" in workflow
    assert "--base-ref HEAD^1" not in workflow
    assert '--base-ref "$RULE_ENFORCEMENT_BASE_REF"' in workflow


def test_ci_warning_annotation_and_summary(tmp_path: Path, capsys) -> None:
    summary = tmp_path / "summary.md"
    gate.publish_ci_visibility(
        {"warnings": ["Rule #2 enforcement gap is due in 7 day(s)"]},
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_STEP_SUMMARY": str(summary),
        },
    )
    assert "::warning" in capsys.readouterr().out
    assert "Rule #2" in summary.read_text(encoding="utf-8")


def test_guidance_cannot_hide_an_enforcement_gate(tmp_path: Path) -> None:
    data = _write_clean_tree(tmp_path)
    changed = copy.deepcopy(data)
    changed["guidance"][3]["target_gate"] = "tools/check_hidden.py"
    _write_registry(tmp_path, changed)
    issues = gate.audit(tmp_path)["issues"]
    assert any("guidance cannot declare enforcement fields" in issue for issue in issues)


def test_loader_dependency_on_registry_fails(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    (tmp_path / gate.LOADER_REL).write_text(
        'CONTEXT_MAP = "_CONTEXT_MAP.yaml"\nENFORCEMENT = "_ENFORCEMENT.yaml"\n',
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("must not influence loading" in issue for issue in issues)


def test_malformed_registry_yaml_fails_loud(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    (tmp_path / gate.REGISTRY_REL).write_text(
        "enforced: [\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("malformed YAML" in issue for issue in issues)


def test_duplicate_yaml_key_fails_loud(tmp_path: Path) -> None:
    _write_clean_tree(tmp_path)
    path = tmp_path / gate.REGISTRY_REL
    text = path.read_text(encoding="utf-8")
    path.write_text(text + "\ncounts: {}\n", encoding="utf-8")
    issues = gate.audit(tmp_path)["issues"]
    assert any("duplicate key 'counts'" in issue for issue in issues)


def test_live_repository_registry_is_clean() -> None:
    result = gate.audit(ROOT)
    assert result["issues"] == [], result["issues"]
