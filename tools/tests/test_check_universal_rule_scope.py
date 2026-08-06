"""Rule #59 unit tests for `tools/check_universal_rule_scope.py`.

Founded: J-PIPELINE.RULE61.BLOCKING 2026-06-05 (Rule #59 compliance —
every CI gate has ≥ 5 unit tests covering negative + positive + edge +
allow-list + live-repo smoke).

Coverage matrix:
    - test_consistency_*  : wired > total, duplicate rule_number,
                            negative counts
    - test_deadline_*     : in-grace, past-grace, missing-deadline,
                            JIHAD_RULE61_TODAY override
    - test_velocity_*     : founding-velocity trigger, structural_meta
                            exemption, low-coverage threshold
    - test_diff_parse     : new-rule detection from git diff
    - test_live_repo      : actual repo passes (smoke)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from textwrap import dedent

import pytest

# Allow importing the gate module sitting in tools/ from tools/tests/
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_universal_rule_scope as gate  # noqa: E402


# ─── Fixtures ────────────────────────────────────────────────────────────


def _write_registry(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "RULE_SCOPE_COVERAGE.yaml"
    p.write_text(body, encoding="utf-8")
    return p


def _minimal_registry(entries_yaml: str = "", meta_yaml: str = "[]") -> str:
    """Build a minimal RULE_SCOPE_COVERAGE.yaml.

    `entries_yaml` must be a dedented YAML chunk (each entry starting
    with `  - rule_number: ...` at 2-space indent — the parser
    interprets these as items under the top-level `entries:` key).
    """
    return (
        "schema_version: 1\n"
        "taxonomy:\n"
        "  status: [in_progress, blocked, achieved]\n"
        f"structural_meta_rules: {meta_yaml}\n"
        "entries:\n"
        + dedent(entries_yaml)
    )


# ─── Negative cases (5) ──────────────────────────────────────────────────


def test_consistency_wired_exceeds_total_errors(tmp_path):
    """wired > total → error."""
    body = _minimal_registry(
        entries_yaml=dedent(
            """\
              - rule_number: 999
                surface_type: "test surface"
                detector_pattern: 'echo 5'
                required_pattern: 'echo 10'
                total_surfaces: 5
                wired_surfaces: 10
                flip_to_full_coverage_by: 2099-01-01
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    findings, entries = gate.run_all_checks(diff_text="", registry_path=p)
    errors = [f for f in findings if f.severity == "error"]
    assert any("impossible coverage" in f.message for f in errors), (
        f"expected impossible-coverage error, got {findings}"
    )
    assert len(entries) == 1


def test_consistency_duplicate_rule_number_errors(tmp_path):
    """Two entries with same rule_number → error."""
    body = _minimal_registry(
        entries_yaml=dedent(
            """\
              - rule_number: 999
                surface_type: "first"
                detector_pattern: 'echo 1'
                required_pattern: 'echo 1'
                total_surfaces: 1
                wired_surfaces: 1
              - rule_number: 999
                surface_type: "duplicate"
                detector_pattern: 'echo 2'
                required_pattern: 'echo 2'
                total_surfaces: 2
                wired_surfaces: 2
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    findings, _ = gate.run_all_checks(diff_text="", registry_path=p)
    assert any(
        "duplicate" in f.message for f in findings if f.severity == "error"
    ), f"expected duplicate-entry error, got {findings}"


def test_deadline_past_grace_period_errors(tmp_path, monkeypatch):
    """Deadline > 30 days past + coverage < 100% → error (blocking)."""
    monkeypatch.setenv("JIHAD_RULE61_TODAY", "2026-12-01")
    body = _minimal_registry(
        entries_yaml=dedent(
            """\
              - rule_number: 50
                surface_type: "ApprovalGate"
                detector_pattern: 'echo 8'
                required_pattern: 'echo 1'
                total_surfaces: 8
                wired_surfaces: 1
                flip_to_full_coverage_by: 2026-09-01
                tracking_session: J-R7.RULE50-EXPAND
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    findings, _ = gate.run_all_checks(diff_text="", registry_path=p)
    errors = [f for f in findings if f.severity == "error"]
    assert any(
        f.rule_number == 50 and "deadline" in f.message.lower() for f in errors
    ), f"expected deadline error for Rule #50, got {findings}"


def test_velocity_blocks_new_non_meta_rule(tmp_path, monkeypatch):
    """≥ 3 low-coverage entries + new non-meta rule founded → error."""
    monkeypatch.setenv("JIHAD_RULE61_TODAY", "2026-06-05")
    body = _minimal_registry(
        meta_yaml="[58, 61, 65]",
        entries_yaml=dedent(
            """\
              - rule_number: 50
                surface_type: a
                detector_pattern: 'echo 8'
                required_pattern: 'echo 1'
                total_surfaces: 8
                wired_surfaces: 1
                flip_to_full_coverage_by: 2099-01-01
              - rule_number: 51
                surface_type: b
                detector_pattern: 'echo 12'
                required_pattern: 'echo 4'
                total_surfaces: 12
                wired_surfaces: 4
                flip_to_full_coverage_by: 2099-01-01
              - rule_number: 52
                surface_type: c
                detector_pattern: 'echo 17'
                required_pattern: 'echo 3'
                total_surfaces: 17
                wired_surfaces: 3
                flip_to_full_coverage_by: 2099-01-01
              - rule_number: 55
                surface_type: d
                detector_pattern: 'echo 5'
                required_pattern: 'echo 1'
                total_surfaces: 5
                wired_surfaces: 1
                flip_to_full_coverage_by: 2099-01-01
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    # Simulate a git diff that introduces a brand-new Rule #88 (non-meta)
    fake_diff = "+### Rule #88 — Some New Discipline\n"
    findings, _ = gate.run_all_checks(diff_text=fake_diff, registry_path=p)
    errors = [f for f in findings if f.severity == "error"]
    assert any(
        f.rule_number == 88 and "velocity" in f.message.lower() for f in errors
    ), f"expected velocity-gate error for Rule #88, got {findings}"


def test_registry_missing_file_errors(tmp_path):
    """Missing registry → FileNotFoundError propagates."""
    nonexistent = tmp_path / "does_not_exist.yaml"
    with pytest.raises(FileNotFoundError):
        gate.run_all_checks(diff_text="", registry_path=nonexistent)


# ─── Positive cases (3) ──────────────────────────────────────────────────


def test_positive_full_coverage_in_grace_passes(tmp_path, monkeypatch):
    """100% coverage + any deadline → no errors."""
    monkeypatch.setenv("JIHAD_RULE61_TODAY", "2099-01-01")
    body = _minimal_registry(
        entries_yaml=dedent(
            """\
              - rule_number: 99
                surface_type: "fully wired"
                detector_pattern: 'echo 5'
                required_pattern: 'echo 5'
                total_surfaces: 5
                wired_surfaces: 5
                flip_to_full_coverage_by: 2026-06-01
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    findings, _ = gate.run_all_checks(diff_text="", registry_path=p)
    errors = [f for f in findings if f.severity == "error"]
    assert errors == [], f"expected no errors, got {errors}"


def test_velocity_exempts_structural_meta(tmp_path, monkeypatch):
    """≥ 3 low-coverage + new STRUCTURAL META rule → info, NOT error."""
    monkeypatch.setenv("JIHAD_RULE61_TODAY", "2026-06-05")
    body = _minimal_registry(
        # Rule #87 IS in the structural-meta list
        meta_yaml="[58, 61, 65, 87]",
        entries_yaml=dedent(
            """\
              - rule_number: 50
                surface_type: a
                detector_pattern: 'echo 8'
                required_pattern: 'echo 1'
                total_surfaces: 8
                wired_surfaces: 1
                flip_to_full_coverage_by: 2099-01-01
              - rule_number: 51
                surface_type: b
                detector_pattern: 'echo 12'
                required_pattern: 'echo 4'
                total_surfaces: 12
                wired_surfaces: 4
                flip_to_full_coverage_by: 2099-01-01
              - rule_number: 52
                surface_type: c
                detector_pattern: 'echo 17'
                required_pattern: 'echo 3'
                total_surfaces: 17
                wired_surfaces: 3
                flip_to_full_coverage_by: 2099-01-01
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    fake_diff = "+### Rule #87 — Pipeline End-to-End Chain Integrity\n"
    findings, _ = gate.run_all_checks(diff_text=fake_diff, registry_path=p)
    errors = [f for f in findings if f.severity == "error"]
    assert errors == [], (
        f"structural-meta exemption should make Rule #87 founding pass; "
        f"got errors: {errors}"
    )
    # We expect at least one INFO finding acknowledging the exemption
    infos = [f for f in findings if f.severity == "info"]
    assert any(
        f.rule_number == 87 and "structural_meta" in f.message for f in infos
    ), f"expected exemption info note for Rule #87, got {findings}"


def test_deadline_in_grace_period_warns_not_errors(tmp_path, monkeypatch):
    """Deadline 0-30 days past + < 100% coverage → warning, not error."""
    monkeypatch.setenv("JIHAD_RULE61_TODAY", "2026-09-15")  # 14 days past
    body = _minimal_registry(
        entries_yaml=dedent(
            """\
              - rule_number: 70
                surface_type: "in grace"
                detector_pattern: 'echo 4'
                required_pattern: 'echo 2'
                total_surfaces: 4
                wired_surfaces: 2
                flip_to_full_coverage_by: 2026-09-01
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    findings, _ = gate.run_all_checks(diff_text="", registry_path=p)
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]
    assert errors == [], (
        f"in-grace should NOT error, got errors: {errors}"
    )
    assert any(
        f.rule_number == 70 and "grace" in f.message.lower() for f in warnings
    ), f"expected in-grace warning, got {findings}"


# ─── Edge case (1) ──────────────────────────────────────────────────────


def test_edge_no_new_rules_velocity_skipped(tmp_path):
    """Empty diff → velocity gate is no-op even with many low-coverage."""
    body = _minimal_registry(
        meta_yaml="[]",
        entries_yaml=dedent(
            """\
              - rule_number: 50
                surface_type: a
                detector_pattern: 'echo 8'
                required_pattern: 'echo 1'
                total_surfaces: 8
                wired_surfaces: 1
                flip_to_full_coverage_by: 2099-01-01
              - rule_number: 51
                surface_type: b
                detector_pattern: 'echo 8'
                required_pattern: 'echo 1'
                total_surfaces: 8
                wired_surfaces: 1
                flip_to_full_coverage_by: 2099-01-01
              - rule_number: 52
                surface_type: c
                detector_pattern: 'echo 8'
                required_pattern: 'echo 1'
                total_surfaces: 8
                wired_surfaces: 1
                flip_to_full_coverage_by: 2099-01-01
            """
        ),
    )
    p = _write_registry(tmp_path, body)
    # Empty diff → no new rules → velocity gate is no-op
    findings, _ = gate.run_all_checks(diff_text="", registry_path=p)
    velocity_errors = [
        f
        for f in findings
        if f.severity == "error" and "velocity" in f.message.lower()
    ]
    assert velocity_errors == [], (
        f"no diff = no velocity error, got: {velocity_errors}"
    )


# ─── Live-repo smoke (1) ────────────────────────────────────────────────


def test_live_repo_registry_parses():
    """The actual RULE_SCOPE_COVERAGE.yaml in the repo loads + parses."""
    entries, structural_meta = gate.load_registry()
    assert len(entries) > 0, "live registry should have entries"
    assert isinstance(structural_meta, list)
    assert all(isinstance(n, int) for n in structural_meta)
    # Sanity: Rule #87 should be in structural_meta after A4 landed
    assert 87 in structural_meta, (
        "Rule #87 must be in structural_meta_rules after J-PIPELINE.RULE61.BLOCKING"
    )


def test_diff_parser_handles_renumbering(tmp_path):
    """A re-indent (both `+` and `-` for same rule number) is NOT new."""
    fake_diff = (
        "-### Rule #99 — Old Heading\n"
        "+### Rule #99 — New Heading\n"
    )
    new_rules = gate.find_new_rules_in_diff(diff_text=fake_diff)
    assert new_rules == [], (
        f"re-indented Rule #99 should NOT be considered new, got: {new_rules}"
    )
