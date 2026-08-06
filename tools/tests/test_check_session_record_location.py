"""Tests for Rule #11's session-record location gate."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_session_record_location as gate  # noqa: E402


def _write_contract_tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    rules = tmp_path / "docs" / "system" / "RULES"
    rules.mkdir(parents=True)
    archive = tmp_path / gate.ARCHIVE_DIR_REL
    archive.mkdir(parents=True)
    agents = tmp_path / "AGENTS.md"
    pending = tmp_path / "PENDING_PLAN.md"
    rule11 = rules / "rule_11_session_closure_discipline_plan_as_code.md"
    agents.write_text(
        f"# AGENTS\n\n{gate.TARGET_MARKER}\n\nPolicy only.\n",
        encoding="utf-8",
    )
    pending.write_text(
        f"# Plan\n\n{gate.AUTHORITY_MARKER}\n\n"
        f"{gate.CURRENT_RECORD_BEGIN}\n"
        f"{gate.CURRENT_RECORD_END}\n",
        encoding="utf-8",
    )
    rule11.write_text(
        f"# Rule 11\n\n{gate.TARGET_MARKER}\n\nClosure policy.\n",
        encoding="utf-8",
    )
    payload = b"# Archived session\n"
    archived = archive / "2026-07-30_example.md"
    archived.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    (tmp_path / gate.ARCHIVE_INDEX_REL).write_text(
        "# Archive\n\n"
        f"{gate.ARCHIVE_INDEX_MARKER}\n\n"
        "<!-- SESSION_ARCHIVE_FILE "
        f"path={archived.name} bytes={len(payload)} sha256={digest} -->\n",
        encoding="utf-8",
    )
    return agents, pending, rule11


def test_clean_contract_passes(tmp_path: Path) -> None:
    _write_contract_tree(tmp_path)
    assert gate.audit(tmp_path)["issues"] == []


def test_arabic_blockquote_closure_record_fails(tmp_path: Path) -> None:
    agents, _, _ = _write_contract_tree(tmp_path)
    agents.write_text(
        agents.read_text(encoding="utf-8")
        + "\n> **إغلاق جلسة**: J-EXAMPLE — done\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("AGENTS.md" in issue for issue in issues)


def test_arabic_heading_closure_record_fails(tmp_path: Path) -> None:
    _, _, rule11 = _write_contract_tree(tmp_path)
    rule11.write_text(
        rule11.read_text(encoding="utf-8")
        + "\n## جلسة إغلاق — J-EXAMPLE — CLOSED\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("rule_11_" in issue for issue in issues)


def test_execution_record_heading_fails_in_rules(tmp_path: Path) -> None:
    _write_contract_tree(tmp_path)
    other_rule = tmp_path / "docs" / "system" / "RULES" / "rule_99.md"
    other_rule.write_text(
        "# Rule 99\n\n## جلسة تنفيذ — J-EXAMPLE — COMPLETE\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("rule_99.md" in issue for issue in issues)


def test_policy_language_is_allowed_in_rule_file(tmp_path: Path) -> None:
    _, _, rule11 = _write_contract_tree(tmp_path)
    rule11.write_text(
        rule11.read_text(encoding="utf-8")
        + "\n## Session Closure Discipline\n\n"
        + "Every closure entry must update PENDING_PLAN.md.\n",
        encoding="utf-8",
    )
    assert gate.audit(tmp_path)["issues"] == []


def test_session_records_are_allowed_in_pending_plan(tmp_path: Path) -> None:
    _, pending, _ = _write_contract_tree(tmp_path)
    text = pending.read_text(encoding="utf-8")
    pending.write_text(
        text.replace(
            gate.CURRENT_RECORD_END,
            "### جلسة إغلاق — J-EXAMPLE — CLOSED\n"
            f"{gate.CURRENT_RECORD_END}",
        ),
        encoding="utf-8",
    )
    assert gate.audit(tmp_path)["issues"] == []


def test_session_record_outside_current_block_fails(tmp_path: Path) -> None:
    _, pending, _ = _write_contract_tree(tmp_path)
    pending.write_text(
        pending.read_text(encoding="utf-8")
        + "\n## جلسة إغلاق — J-OLD — CLOSED\n",
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("session history" in issue for issue in issues)


def test_pending_plan_over_10_kib_fails(tmp_path: Path) -> None:
    _, pending, _ = _write_contract_tree(tmp_path)
    pending.write_text(
        pending.read_text(encoding="utf-8")
        + ("x" * gate.MAX_PENDING_BYTES),
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("active-plan budget exceeded" in issue for issue in issues)


def test_multiple_session_headings_in_current_block_fail(tmp_path: Path) -> None:
    _, pending, _ = _write_contract_tree(tmp_path)
    text = pending.read_text(encoding="utf-8")
    pending.write_text(
        text.replace(
            gate.CURRENT_RECORD_END,
            "### Session Closure Record J-ONE\n"
            "### Session Closure Record J-TWO\n"
            f"{gate.CURRENT_RECORD_END}",
        ),
        encoding="utf-8",
    )
    issues = gate.audit(tmp_path)["issues"]
    assert any("2 session headings" in issue for issue in issues)


def test_archive_hash_mismatch_fails(tmp_path: Path) -> None:
    _write_contract_tree(tmp_path)
    archive = tmp_path / gate.ARCHIVE_DIR_REL / "2026-07-30_example.md"
    archive.write_text("tampered\n", encoding="utf-8")
    issues = gate.audit(tmp_path)["issues"]
    assert any("archive SHA-256 mismatch" in issue for issue in issues)


def test_missing_archive_index_fails(tmp_path: Path) -> None:
    _write_contract_tree(tmp_path)
    (tmp_path / gate.ARCHIVE_INDEX_REL).unlink()
    issues = gate.audit(tmp_path)["issues"]
    assert any("missing archive index" in issue for issue in issues)


def test_missing_authority_marker_fails(tmp_path: Path) -> None:
    _, pending, _ = _write_contract_tree(tmp_path)
    pending.write_text("# Plan without authority\n", encoding="utf-8")
    issues = gate.audit(tmp_path)["issues"]
    assert any("authority marker" in issue for issue in issues)


def test_missing_policy_target_marker_fails(tmp_path: Path) -> None:
    agents, _, _ = _write_contract_tree(tmp_path)
    agents.write_text("# AGENTS\n", encoding="utf-8")
    issues = gate.audit(tmp_path)["issues"]
    assert any("closure-target marker" in issue for issue in issues)


def test_live_repository_is_clean() -> None:
    result = gate.audit(ROOT)
    assert result["issues"] == [], result["issues"]
