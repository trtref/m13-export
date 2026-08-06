"""Unit tests for ``tools/check_rule_system_audit_freshness.py`` (Rule #59).

Five-case minimum (Rule #59 §Required test cases):

  1. **Positive** — a fresh audit registry passes both ``--check`` and
     ``--report`` and the pure ``compute_freshness`` function.
  2. **Negative** — a stale audit makes ``--check`` exit 1 while
     ``--report`` still exits 0 (the asymmetry that makes the cadence
     gate actually bite without nailing local developers).
  3. **Edge case — missing entries** — an empty registry surfaces as
     ``is_missing=True`` and blocks under ``--check``.
  4. **Edge case — malformed date** — entries with un-parseable
     ``audit_date`` are silently skipped (so a typo in one entry can't
     hide a fresh audit in another entry).
  5. **Live-repo smoke** — the real ``RULE_SYSTEM_AUDIT.yaml`` passes
     today (catches accidental regressions before they reach CI).

Plus more covering: JSON shape, ``--max-age-days`` override,
non-dict entries, the missing-file branch, native YAML ``date``
objects, and the report-never-blocks invariant.

Rule #58 founded the registry + the audit cadence. Rule #65 founded
the BLOCKING enforcement (this gate). The script previously had a
cosmetic ``--check`` mode that always exited 0; J-R7.RULE58.BLOCKING
made the script honour Rule #65.

@req SR-RULE58-001 Rule #58 — Rule-System Self-Audit (Meta)
@req SR-RULE65-001 Rule #65 — Proactive Audit Cadence Enforcement
@req SR-RULE59-001 Rule #59 — Test-the-Tester Discipline
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import check_rule_system_audit_freshness as gate  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_registry(tmp_path: Path, entries: list, name: str = "RULE_SYSTEM_AUDIT.yaml") -> Path:
    """Write a registry YAML to ``tmp_path`` and return the path."""
    path = tmp_path / name
    path.write_text(
        yaml.safe_dump(
            {"schema_version": 1, "entries": entries},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return path


def _make_entry(audit_date: str, **extra) -> dict:
    """Build an audit entry shaped like the real ones."""
    base = {
        "audit_date": audit_date,
        "trigger": "user_deep_inspection",
        "scope": "test scope",
        "sessions_analyzed": "test sessions",
        "findings_count": 7,
        "findings_by_bucket": {"structural": 3, "semantic": 2, "workflow": 2},
        "rules_proposed": [],
        "rules_implemented": 0,
        "completion_session": "J-TEST",
        "next_audit_due": "2026-12-31",
        "notes": "test entry",
    }
    base.update(extra)
    return base


# ---------------------------------------------------------------------------
# Pure-function tests (compute_freshness + parse_audit_date)
# ---------------------------------------------------------------------------


def test_positive_fresh_audit_is_neither_stale_nor_missing():
    """Audit 1 day old + 30-day window → neither stale nor missing."""
    today = date(2026, 6, 5)
    registry = {"entries": [_make_entry("2026-06-04")]}
    report = gate.compute_freshness(registry, today=today, max_age_days=30)
    assert report.is_stale is False
    assert report.is_missing is False
    assert report.age_days == 1
    assert report.total_entries == 1
    assert report.most_recent_audit == date(2026, 6, 4)
    assert report.most_recent_summary is not None
    assert report.most_recent_summary["trigger"] == "user_deep_inspection"


def test_negative_stale_audit_flagged():
    """Audit 35 days old + 30-day window → is_stale=True."""
    today = date(2026, 6, 5)
    registry = {"entries": [_make_entry("2026-05-01")]}
    report = gate.compute_freshness(registry, today=today, max_age_days=30)
    assert report.is_stale is True
    assert report.is_missing is False
    assert report.age_days == 35


def test_missing_entries_flagged_as_missing():
    """Empty entries list → is_missing=True (no audit ever recorded)."""
    today = date(2026, 6, 5)
    registry = {"entries": []}
    report = gate.compute_freshness(registry, today=today, max_age_days=30)
    assert report.is_missing is True
    assert report.is_stale is False  # can't be stale without a date
    assert report.age_days is None
    assert report.total_entries == 0


def test_malformed_audit_date_in_entry_is_skipped():
    """Entry with a typo in audit_date is ignored; the gate uses the
    next valid entry. This stops one bad entry from masking the fresh
    one beside it."""
    today = date(2026, 6, 5)
    registry = {
        "entries": [
            _make_entry("2026-06-04"),  # fresh
            {"audit_date": "not-a-date", "trigger": "broken"},  # garbage
            {"audit_date": None, "trigger": "broken2"},  # null
        ]
    }
    report = gate.compute_freshness(registry, today=today, max_age_days=30)
    assert report.is_missing is False
    assert report.is_stale is False
    assert report.most_recent_audit == date(2026, 6, 4)
    assert report.total_entries == 3  # we count every entry, just pick a valid one


def test_non_dict_entries_are_skipped():
    """A list entry that isn't a dict (e.g. accidental string) doesn't crash."""
    today = date(2026, 6, 5)
    registry = {"entries": ["accidental string", 42, _make_entry("2026-06-04")]}
    report = gate.compute_freshness(registry, today=today, max_age_days=30)
    assert report.is_missing is False
    assert report.most_recent_audit == date(2026, 6, 4)
    assert report.total_entries == 3


def test_max_age_override_loosens_window():
    """100-day-old audit + 365-day window → not stale."""
    today = date(2026, 6, 5)
    registry = {"entries": [_make_entry("2026-02-25")]}  # ~100 days ago
    report = gate.compute_freshness(registry, today=today, max_age_days=365)
    assert report.is_stale is False
    assert report.age_days >= 99


def test_native_yaml_date_object_parses():
    """When PyYAML emits a native date object (the most common case
    for ``YYYY-MM-DD`` literals), parse_audit_date handles it."""
    parsed = gate.parse_audit_date(date(2026, 6, 4))
    assert parsed == date(2026, 6, 4)


def test_iso_date_string_parses():
    """When the registry has ``audit_date: "2026-06-04"`` (quoted),
    parse_audit_date handles the string form too."""
    parsed = gate.parse_audit_date("2026-06-04")
    assert parsed == date(2026, 6, 4)


def test_invalid_string_returns_none():
    """Strings that aren't ISO dates return None (caller filters them)."""
    assert gate.parse_audit_date("not-a-date") is None
    assert gate.parse_audit_date("") is None


def test_same_day_newer_answered_at_wins_independent_of_file_order():
    """The explicit review time, not YAML placement, orders same-day audits."""
    newer = _make_entry(
        "2026-07-31",
        trigger="newer",
        release_questions={"answered_at": "2026-07-31T13:00:00Z"},
    )
    older = _make_entry(
        "2026-07-31",
        trigger="older",
        release_questions={"answered_at": "2026-07-31T12:00:00Z"},
    )
    for entries in ([newer, older], [older, newer]):
        report = gate.compute_freshness(
            {"entries": entries},
            today=date(2026, 7, 31),
        )
        assert report.most_recent_summary["trigger"] == "newer"


def test_same_day_native_datetime_timestamp_is_normalized():
    """PyYAML datetime objects and ISO strings compare on one UTC timeline."""
    entries = [
        _make_entry(
            "2026-07-31",
            trigger="earlier",
            release_questions={"answered_at": "2026-07-31T12:30:00-04:00"},
        ),
        _make_entry(
            "2026-07-31",
            trigger="later",
            release_questions={
                "answered_at": gate.datetime.fromisoformat(
                    "2026-07-31T17:00:00+00:00"
                )
            },
        ),
    ]
    report = gate.compute_freshness(
        {"entries": entries},
        today=date(2026, 7, 31),
    )
    assert report.most_recent_summary["trigger"] == "later"


def test_same_day_timestamped_entry_beats_legacy_entry():
    """A timestamped audit cannot be displaced by an undated legacy tie."""
    timestamped = _make_entry(
        "2026-07-31",
        trigger="timestamped",
        release_questions={"answered_at": "2026-07-31T13:00:00Z"},
    )
    legacy = _make_entry("2026-07-31", trigger="legacy")
    for entries in ([timestamped, legacy], [legacy, timestamped]):
        report = gate.compute_freshness(
            {"entries": entries},
            today=date(2026, 7, 31),
        )
        assert report.most_recent_summary["trigger"] == "timestamped"


def test_same_day_invalid_timestamp_cannot_override_valid_timestamp():
    """Malformed same-day chronology fails closed against a valid timestamp."""
    valid = _make_entry(
        "2026-07-31",
        trigger="valid",
        release_questions={"answered_at": "2026-07-31T13:00:00Z"},
    )
    invalid = _make_entry(
        "2026-07-31",
        trigger="invalid",
        release_questions={"answered_at": "not-a-timestamp"},
    )
    report = gate.compute_freshness(
        {"entries": [valid, invalid]},
        today=date(2026, 7, 31),
    )
    assert report.most_recent_summary["trigger"] == "valid"


def test_same_day_legacy_entries_preserve_last_entry_fallback():
    """Two legacy entries without timestamps retain deterministic old behavior."""
    first = _make_entry("2026-07-31", trigger="first")
    last = _make_entry("2026-07-31", trigger="last")
    report = gate.compute_freshness(
        {"entries": [first, last]},
        today=date(2026, 7, 31),
    )
    assert report.most_recent_summary["trigger"] == "last"


def test_load_registry_missing_file_returns_empty_dict(tmp_path):
    """Absent registry file → empty dict (surfaces as is_missing later)."""
    result = gate.load_registry(tmp_path / "does-not-exist.yaml")
    assert result == {}


def test_load_registry_real_file_round_trips(tmp_path):
    """A written registry round-trips through load_registry."""
    entries = [_make_entry("2026-06-04")]
    path = _write_registry(tmp_path, entries)
    loaded = gate.load_registry(path)
    assert "entries" in loaded
    assert len(loaded["entries"]) == 1


# ---------------------------------------------------------------------------
# CLI / subprocess tests (--check, --report, --json, exit codes)
# ---------------------------------------------------------------------------


def _run_cli(*args, cwd=None) -> subprocess.CompletedProcess:
    """Invoke the gate as a subprocess and capture stdout/exit."""
    gate_path = REPO_ROOT / "tools" / "check_rule_system_audit_freshness.py"
    return subprocess.run(
        [sys.executable, str(gate_path), *args],
        capture_output=True,
        text=True,
        cwd=cwd or REPO_ROOT,
    )


def test_check_mode_exits_zero_on_fresh_registry(tmp_path):
    """--check with a fresh registry → exit 0 + no stale warning."""
    today = date.today()
    fresh_date = today.isoformat()
    registry_path = _write_registry(tmp_path, [_make_entry(fresh_date)])
    proc = _run_cli("--check", "--registry", str(registry_path))
    assert proc.returncode == 0, f"Expected fresh registry to pass:\n{proc.stdout}\n{proc.stderr}"
    assert "✓ Audit fresh." in proc.stdout
    assert "BLOCKING" in proc.stdout  # mode banner


def test_check_mode_exits_one_on_stale_registry(tmp_path):
    """--check with a stale registry → exit 1 + FAIL message.

    This is the regression scenario the rule cares about. Before
    J-R7.RULE58.BLOCKING the script returned 0 here (the "flip" was
    cosmetic — CI called --check but the script ignored the flag).
    """
    registry_path = _write_registry(tmp_path, [_make_entry("2020-01-01")])
    proc = _run_cli("--check", "--registry", str(registry_path))
    assert proc.returncode == 1, (
        f"Stale registry must block under --check:\n{proc.stdout}\n{proc.stderr}"
    )
    assert "✗ FAIL" in proc.stdout
    assert "Audit stale" in proc.stdout


def test_check_mode_exits_one_on_missing_entries(tmp_path):
    """--check with empty entries list → exit 1 (no audit ever recorded)."""
    registry_path = _write_registry(tmp_path, [])
    proc = _run_cli("--check", "--registry", str(registry_path))
    assert proc.returncode == 1, (
        f"Missing-entries registry must block under --check:\n{proc.stdout}\n{proc.stderr}"
    )
    assert "✗ FAIL" in proc.stdout
    assert "No audit entries found" in proc.stdout


def test_report_mode_never_blocks_even_on_stale(tmp_path):
    """--report stays advisory: stale → warning + exit 0.

    Symmetry with --check: --report exists for local nudges so a
    developer can run the gate locally before committing without
    being blocked while drafting the audit entry.
    """
    registry_path = _write_registry(tmp_path, [_make_entry("2020-01-01")])
    proc = _run_cli("--report", "--registry", str(registry_path))
    assert proc.returncode == 0, (
        f"--report must never block:\n{proc.stdout}\n{proc.stderr}"
    )
    assert "⚠" in proc.stdout
    assert "Audit stale" in proc.stdout


def test_report_mode_never_blocks_on_missing_entries(tmp_path):
    """--report stays advisory: missing entries → warning + exit 0."""
    registry_path = _write_registry(tmp_path, [])
    proc = _run_cli("--report", "--registry", str(registry_path))
    assert proc.returncode == 0
    assert "⚠" in proc.stdout
    assert "No audit entries found" in proc.stdout


def test_json_mode_emits_valid_json_and_exits_zero(tmp_path):
    """--json always exits 0 (it's a probe, not a gate) and emits
    parseable JSON with the canonical shape."""
    today = date.today()
    fresh_date = today.isoformat()
    registry_path = _write_registry(tmp_path, [_make_entry(fresh_date)])
    proc = _run_cli("--json", "--registry", str(registry_path))
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    # schema_version bumped to 2 by J-R7.RULE58.RELEASE-QUESTIONS
    # (the JSON now carries a `release_questions` key — null when
    # the most-recent entry has no block, populated otherwise).
    assert data["schema_version"] == 2
    assert data["total_entries"] == 1
    assert data["age_days"] == 0
    assert data["max_age_days"] == 30
    assert data["is_stale"] is False
    assert data["is_missing"] is False
    assert data["most_recent_audit"] == fresh_date
    assert data["most_recent_summary"]["trigger"] == "user_deep_inspection"


def test_json_mode_reports_stale_without_blocking(tmp_path):
    """--json on stale registry: is_stale=True but exit 0 (probe mode)."""
    registry_path = _write_registry(tmp_path, [_make_entry("2020-01-01")])
    proc = _run_cli("--json", "--registry", str(registry_path))
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["is_stale"] is True
    assert data["age_days"] > 30


def test_max_age_override_can_force_stale(tmp_path):
    """--max-age-days 0 against a 1-day-old audit fails --check."""
    yesterday = (date.today().toordinal() - 1)
    yesterday_str = date.fromordinal(yesterday).isoformat()
    registry_path = _write_registry(tmp_path, [_make_entry(yesterday_str)])
    proc = _run_cli("--check", "--registry", str(registry_path), "--max-age-days", "0")
    assert proc.returncode == 1
    assert "✗ FAIL" in proc.stdout


def test_max_age_override_can_loosen_window(tmp_path):
    """--max-age-days 365 against a 100-day-old audit passes --check."""
    today_ord = date.today().toordinal()
    hundred_days_ago = date.fromordinal(today_ord - 100).isoformat()
    registry_path = _write_registry(tmp_path, [_make_entry(hundred_days_ago)])
    proc = _run_cli("--check", "--registry", str(registry_path), "--max-age-days", "365")
    assert proc.returncode == 0
    assert "✓ Audit fresh." in proc.stdout


def test_negative_max_age_rejected():
    """--max-age-days -1 is rejected with non-zero exit (argparse error)."""
    proc = _run_cli("--check", "--max-age-days", "-1")
    assert proc.returncode != 0
    assert "non-negative" in proc.stderr


def test_default_mode_is_report():
    """No --check / --report / --json → defaults to --report (advisory)."""
    proc = _run_cli()
    assert proc.returncode == 0
    assert "--report (advisory)" in proc.stdout


# ---------------------------------------------------------------------------
# Live-repo smoke (catches regressions before CI)
# ---------------------------------------------------------------------------


def test_live_repo_check_passes_today():
    """The real RULE_SYSTEM_AUDIT.yaml must pass --check today.

    If this fails locally, the audit registry is stale and a fresh
    entry needs to land before the next CI run."""
    proc = _run_cli("--check")
    assert proc.returncode == 0, (
        f"Live audit registry stale OR missing — Rule #58 + Rule #65\n"
        f"require a fresh entry in docs/system/RULE_SYSTEM_AUDIT.yaml.\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "✓ Audit fresh." in proc.stdout


def test_live_repo_json_mode_parseable():
    """The real registry produces valid JSON in --json mode."""
    proc = _run_cli("--json")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["total_entries"] >= 1
    assert data["is_missing"] is False
    # The founding audits are dated 2026-06-04 (J-RULE-AUDIT-2026-06-04 +
    # J-R7.RULE-SYSTEM-PHASE1); any future audit only increases this.
    assert data["most_recent_audit"] is not None


# ---------------------------------------------------------------------------
# Rule #58 release-mode tests (J-R7.RULE58.RELEASE-QUESTIONS, 2026-06-05)
# ---------------------------------------------------------------------------
#
# Five-case minimum (Rule #59 §Required test cases) for the new
# `--release-mode` flag:
#
#   1. Positive — entry with a complete release_questions block passes.
#   2. Negative (block absent) — release_questions missing entirely → exit 1.
#   3. Negative (answer too short) — Q1 < 100 chars → exit 1.
#   4. Negative (no surface citation) — Q2 is a generic paragraph → exit 1.
#   5. Negative (answered_by 'system') — automated/bot author → exit 1.
#   6. Edge — partial block (Q1 only) → exit 1 + per-question report.
#   7. Edge — Arabic "لا شَيء" answer rejected as blank token.
#   8. Edge — --release-mode on a stale entry → exit 1 even when
#             release_questions block is complete (freshness still first).
#   9. JSON — release_questions block surfaces in --json output.
#   10. Live-repo — the real registry's latest entry passes --release-mode.


# Helper: a release_questions block that meets every contract.
_COMPLETE_RELEASE_QUESTIONS = {
    "answered_by": "test_reviewer",
    "answered_at": "2026-06-05T12:00:00Z",
    "q1_what_might_lie": (
        "Page 5.5 Verify Review header claims 'must all pass' but "
        "`ApprovalGate.vue::canSign` does not check `verify.allPass`. "
        "Suite name `property-based` in "
        "`py_glue/m13_py/server/verify.py::_suite_property` runs ONE "
        "trajectory, not Hypothesis-style coverage. Rule #56 cross-ref."
    ),
    "q2_what_adversary_exploits": (
        "POST /api/approvals with stageId='verify' + any non-empty "
        "assertion string. `submit_approval` in `approvals.py:396` "
        "only branches on simulate; verify falls through to "
        "`append_internal(action=approve)` with zero verify_job "
        "validation. Audit row fabricated trivially via curl."
    ),
    "q3_what_inspector_assumes": (
        "DO-178C Level A §6.4.4.2 expects MC/DC coverage ≥ 90 percent. "
        "JIHAD measures 0 percent at sign time. Mutation testing per "
        "DO-178C §6.4.5 supplement is absent. Model checking is "
        "absent. Pipeline implements approximately 5-10 percent of "
        "Level A verification content."
    ),
}


def _entry_with_release_questions(audit_date: str, rq: dict | None = None) -> dict:
    """Audit entry with an attached release_questions block."""
    entry = _make_entry(audit_date)
    if rq is not None:
        entry["release_questions"] = rq
    return entry


# ---- Pure-function tests for compute_release_questions ----------------------


def test_release_questions_complete_block_passes():
    """The canonical complete block returns is_complete=True."""
    entry = _entry_with_release_questions("2026-06-05", _COMPLETE_RELEASE_QUESTIONS)
    rq = gate.compute_release_questions(entry)
    assert rq.has_block is True
    assert rq.all_present is True
    assert rq.all_long_enough is True
    assert rq.all_cite_surface is True
    assert rq.reviewer_attribution_valid is True
    assert rq.is_complete is True
    # Per-question lengths sanity-checked
    for key in gate.RELEASE_QUESTION_KEYS:
        assert rq.per_question[key]["present"] is True
        assert rq.per_question[key]["length"] >= gate.RELEASE_ANSWER_MIN_CHARS


def test_release_questions_missing_block_fails():
    """Entry without release_questions → has_block=False, is_complete=False."""
    entry = _make_entry("2026-06-05")
    assert "release_questions" not in entry
    rq = gate.compute_release_questions(entry)
    assert rq.has_block is False
    assert rq.is_complete is False
    # Every per-question status should report all-false (defensive default)
    for key in gate.RELEASE_QUESTION_KEYS:
        assert rq.per_question[key]["present"] is False


def test_release_questions_short_answer_fails():
    """Q1 < 100 chars → all_long_enough=False, is_complete=False."""
    rq_dict = dict(_COMPLETE_RELEASE_QUESTIONS)
    rq_dict["q1_what_might_lie"] = "Page 5.5 header lies. (file::symbol Rule #56)"  # < 100
    entry = _entry_with_release_questions("2026-06-05", rq_dict)
    rq = gate.compute_release_questions(entry)
    assert rq.all_present is True  # presence ≠ length
    assert rq.all_long_enough is False
    assert rq.per_question["q1_what_might_lie"]["long_enough"] is False
    assert rq.is_complete is False


def test_release_questions_no_surface_citation_fails():
    """An answer that's a generic paragraph (no surface marker) fails."""
    rq_dict = dict(_COMPLETE_RELEASE_QUESTIONS)
    # Long enough but NO file ext, no Page X.Y, no Rule #N, no standard,
    # no /api/..., no ::symbol, no backticked identifier.
    rq_dict["q2_what_adversary_exploits"] = (
        "An attacker with administrative access can do many things "
        "to the system if they choose to. They might modify some "
        "data or change configurations or send fake messages. The "
        "system would need to defend itself against such actions."
    )
    entry = _entry_with_release_questions("2026-06-05", rq_dict)
    rq = gate.compute_release_questions(entry)
    assert rq.all_present is True
    assert rq.all_long_enough is True
    assert rq.all_cite_surface is False
    assert rq.per_question["q2_what_adversary_exploits"]["cites_surface"] is False
    assert rq.is_complete is False


def test_release_questions_system_author_fails():
    """Known automation attribution is invalid; no identity proof is claimed."""
    for bot_actor in ("system", "auto", "bot", "ci", "SYSTEM", "  Auto  "):
        rq_dict = dict(_COMPLETE_RELEASE_QUESTIONS)
        rq_dict["answered_by"] = bot_actor
        entry = _entry_with_release_questions("2026-06-05", rq_dict)
        rq = gate.compute_release_questions(entry)
        assert rq.reviewer_attribution_valid is False, f"Should reject actor '{bot_actor}'"
        assert rq.is_complete is False


def test_release_questions_blank_token_rejected():
    """Arabic and English blank tokens fail the presence check."""
    for blank in ("", "n/a", "NA", "None", "Nothing", "TBD", "لا شيء", "لا شَيء", "بلا", "?"):
        rq_dict = dict(_COMPLETE_RELEASE_QUESTIONS)
        rq_dict["q3_what_inspector_assumes"] = blank
        entry = _entry_with_release_questions("2026-06-05", rq_dict)
        rq = gate.compute_release_questions(entry)
        assert rq.per_question["q3_what_inspector_assumes"]["present"] is False, (
            f"Blank token {blank!r} should not count as present"
        )
        assert rq.is_complete is False


def test_release_questions_partial_block_reports_per_question():
    """Q1 only (Q2 + Q3 missing) → only Q1 is present, is_complete=False."""
    rq_dict = {
        "answered_by": "test_reviewer",
        "answered_at": "2026-06-05T12:00:00Z",
        "q1_what_might_lie": _COMPLETE_RELEASE_QUESTIONS["q1_what_might_lie"],
    }
    entry = _entry_with_release_questions("2026-06-05", rq_dict)
    rq = gate.compute_release_questions(entry)
    assert rq.has_block is True
    assert rq.per_question["q1_what_might_lie"]["present"] is True
    assert rq.per_question["q2_what_adversary_exploits"]["present"] is False
    assert rq.per_question["q3_what_inspector_assumes"]["present"] is False
    assert rq.is_complete is False


def test_release_questions_none_entry_returns_defensive_default():
    """compute_release_questions(None) returns has_block=False, no crash."""
    rq = gate.compute_release_questions(None)
    assert rq.has_block is False
    assert rq.is_complete is False


# ---- Surface-citation pattern coverage --------------------------------------


def test_surface_citation_matches_file_extensions():
    """File path with .py / .vue / .ts / .yaml / etc. counts as citation."""
    for ans in [
        "x" * 50 + " see verify.py for details" + "y" * 50,
        "z" * 50 + " in ExamplePanel.vue line 42" + "y" * 50,
        "a" * 50 + " inside config.yaml the key drifted" + "y" * 50,
    ]:
        assert gate._answer_cites_surface(ans), ans[:80]


def test_surface_citation_matches_canonical_identifiers():
    """Page X.Y / Stage N / Rule #N / /api/... / ::symbol all count."""
    long_pad = "x" * 80
    for ans in [
        long_pad + " on Page 5.5 the gate is blind " + long_pad,
        long_pad + " in Stage 5 the verify gate fails " + long_pad,
        long_pad + " Rule #50 was bypassed " + long_pad,
        long_pad + " POST /api/approvals fabricates " + long_pad,
        long_pad + " call to ::submit_approval " + long_pad,
        long_pad + " backticked `verify_pin` lookup " + long_pad,
        long_pad + " DO-178C §6.4.4.2 expects MC/DC " + long_pad,
        long_pad + " MIL-STD-882E mandates hazard logs " + long_pad,
    ]:
        assert gate._answer_cites_surface(ans), ans[:80]


def test_surface_citation_misses_generic_text():
    """A long but generic prose answer has zero citations."""
    answer = (
        "The system has many surfaces and we should review them all "
        "carefully before any release because there are things that "
        "could go wrong if we are not paying attention to the work."
    )
    assert gate._answer_cites_surface(answer) is False


# ---- CLI / subprocess tests for --release-mode -----------------------------


def test_release_mode_passes_with_complete_block(tmp_path):
    """--release-mode + fresh entry + complete block → exit 0."""
    today = date.today().isoformat()
    entry = _entry_with_release_questions(today, _COMPLETE_RELEASE_QUESTIONS)
    registry_path = _write_registry(tmp_path, [entry])
    proc = _run_cli("--release-mode", "--registry", str(registry_path))
    assert proc.returncode == 0, (
        f"Complete block must pass --release-mode:\n{proc.stdout}\n{proc.stderr}"
    )
    assert "All 3 release questions" in proc.stdout
    assert "BLOCKING — Rule #58" in proc.stdout


def test_release_mode_fails_when_block_missing(tmp_path):
    """--release-mode + fresh entry WITHOUT release_questions → exit 1."""
    today = date.today().isoformat()
    entry = _make_entry(today)  # no release_questions
    registry_path = _write_registry(tmp_path, [entry])
    proc = _run_cli("--release-mode", "--registry", str(registry_path))
    assert proc.returncode == 1, (
        f"Missing block must block --release-mode:\n{proc.stdout}\n{proc.stderr}"
    )
    assert "No `release_questions:` block" in proc.stdout


def test_release_mode_fails_on_short_answer(tmp_path):
    """--release-mode + fresh entry + Q1 < 100 chars → exit 1."""
    today = date.today().isoformat()
    rq = dict(_COMPLETE_RELEASE_QUESTIONS)
    rq["q1_what_might_lie"] = "short"  # way below 100 chars
    entry = _entry_with_release_questions(today, rq)
    registry_path = _write_registry(tmp_path, [entry])
    proc = _run_cli("--release-mode", "--registry", str(registry_path))
    assert proc.returncode == 1
    assert "Release-mode incomplete" in proc.stdout


def test_release_mode_fails_on_stale_entry_even_with_block(tmp_path):
    """Freshness check still fires first in --release-mode."""
    # Stale date + perfect release_questions block.
    entry = _entry_with_release_questions("2020-01-01", _COMPLETE_RELEASE_QUESTIONS)
    registry_path = _write_registry(tmp_path, [entry])
    proc = _run_cli("--release-mode", "--registry", str(registry_path))
    assert proc.returncode == 1
    assert "Audit stale" in proc.stdout


def test_release_mode_fails_when_registry_empty(tmp_path):
    """No entries → exit 1 (the missing-entries branch dominates)."""
    registry_path = _write_registry(tmp_path, [])
    proc = _run_cli("--release-mode", "--registry", str(registry_path))
    assert proc.returncode == 1
    assert "No audit entries found" in proc.stdout


def test_release_mode_check_modes_are_mutually_exclusive():
    """--release-mode and --check cannot be combined (argparse rejects)."""
    proc = _run_cli("--release-mode", "--check")
    assert proc.returncode != 0
    assert "not allowed with argument" in proc.stderr or "mutually exclusive" in proc.stderr.lower()


def test_check_mode_still_passes_when_block_missing(tmp_path):
    """--check (legacy mode) does NOT require release_questions.

    Backward compat — pre-J-R7.RULE58.RELEASE-QUESTIONS entries had
    no block and the existing CI step uses --check, not --release-mode.
    Flipping --check to also require the block would break every
    existing entry overnight.
    """
    today = date.today().isoformat()
    entry = _make_entry(today)  # no release_questions, fresh date
    registry_path = _write_registry(tmp_path, [entry])
    proc = _run_cli("--check", "--registry", str(registry_path))
    assert proc.returncode == 0, (
        "--check must NOT enforce release_questions (only --release-mode does)"
    )


def test_json_mode_includes_release_questions_block(tmp_path):
    """--json output carries the release_questions report shape."""
    today = date.today().isoformat()
    entry = _entry_with_release_questions(today, _COMPLETE_RELEASE_QUESTIONS)
    registry_path = _write_registry(tmp_path, [entry])
    proc = _run_cli("--json", "--registry", str(registry_path))
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["schema_version"] == 2  # bumped by this rule
    rq = data["release_questions"]
    assert rq is not None
    assert rq["has_block"] is True
    assert rq["is_complete"] is True
    assert rq["answered_by"] == "test_reviewer"
    for key in gate.RELEASE_QUESTION_KEYS:
        assert key in rq["per_question"]
        assert rq["per_question"][key]["present"] is True


def test_json_mode_release_questions_null_when_entry_has_no_block(tmp_path):
    """When the most-recent entry has no block, JSON reports has_block=False."""
    today = date.today().isoformat()
    entry = _make_entry(today)
    registry_path = _write_registry(tmp_path, [entry])
    proc = _run_cli("--json", "--registry", str(registry_path))
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["release_questions"]["has_block"] is False
    assert data["release_questions"]["is_complete"] is False


def test_live_repo_release_mode_passes_today():
    """The real RULE_SYSTEM_AUDIT.yaml's latest entry passes --release-mode.

    Founding entry J-R7.RULE58.RELEASE-QUESTIONS (2026-06-05) is the
    canonical answered example. If this test fails, either the entry
    is missing release_questions, or its answers regressed below the
    structural contract (length / surface citation / human author).
    """
    proc = _run_cli("--release-mode")
    assert proc.returncode == 0, (
        f"Live registry's latest entry must pass --release-mode.\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "All 3 release questions" in proc.stdout
