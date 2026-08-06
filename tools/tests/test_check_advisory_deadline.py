"""Unit tests for `tools/check_advisory_deadline.py` (Rule #60).

Rule #59 case classes for the advisory-sunset gate:

  1. Future deadline        -> ok (no issue)
  2. Grace window (0..30d)   -> warning (soft, exit 0)
  3. Extension window (31..90d) without extension -> blocking issue
  4. Extension window with documented extension   -> extended (no issue)
  5. > 90 days overdue       -> release-gate blocker
  6. extension_count > 1     -> blocker
  7. flipped entry           -> skipped (historical)
  8. missing deadline        -> blocker
  9. CLI --report exits 0; --check exits 1 on a blocker; --today honoured
 10. Live-repo smoke         -> gate runs on the real registry without crash
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import check_advisory_deadline as gate  # type: ignore  # noqa: E402

GATE_PATH = ROOT / "tools" / "check_advisory_deadline.py"
TODAY = date(2026, 6, 29)


def _entry(**kw):
    base = {
        "rule_number": 22,
        "gate": "tools/check_function_length.py",
        "flip_to_blocking_by": "2026-06-21",
        "current_deadline": "2026-06-21",
        "extension_count": 0,
        "extension_history": [],
    }
    base.update(kw)
    if "flip_to_blocking_by" in kw and "current_deadline" not in kw:
        base["current_deadline"] = kw["flip_to_blocking_by"]
    return base


# 1. future deadline -> ok
def test_future_deadline_is_ok():
    r = gate.classify_entry(_entry(flip_to_blocking_by="2026-12-01"), TODAY)
    assert r["state"] == "ok"
    assert r["issue"] is None


# 2. grace window -> warning, no blocking issue
def test_grace_window_is_warning():
    # 2026-06-21 deadline, today 2026-06-29 => 8 days overdue (<=30)
    r = gate.classify_entry(_entry(flip_to_blocking_by="2026-06-21"), TODAY)
    assert r["state"] == "warning"
    assert r["overdue_days"] == 8
    assert r["issue"] is None


# 3. extension window without extension -> blocking
def test_extension_window_without_extension_blocks():
    r = gate.classify_entry(_entry(flip_to_blocking_by="2026-05-01"), TODAY)
    assert r["state"] == "extension_required"
    assert r["issue"] is not None


# 4. extension window WITH documented extension -> extended (no issue)
def test_extension_window_with_extension_ok():
    r = gate.classify_entry(
        _entry(
            flip_to_blocking_by="2026-03-01",
            current_deadline="2026-05-01",
            extension_count=1,
            extension_rationale=(
                "Refactor remains scheduled and is durably tracked in J-X."
            ),
            extension_history=[
                {
                    "recorded_at": "2026-05-20",
                    "recorded_in_session": "J-X",
                    "from_deadline": "2026-03-01",
                    "to_deadline": "2026-05-01",
                }
            ],
        ),
        TODAY,
    )
    assert r["state"] == "extended"
    assert r["issue"] is None


# 5. > 90 days overdue -> blocker
def test_over_ninety_days_is_blocker():
    r = gate.classify_entry(_entry(flip_to_blocking_by="2026-01-01"), TODAY)
    assert r["state"] == "blocker"
    assert "release-gate blocker" in r["issue"]


# 6. extension_count > 1 -> blocker
def test_second_extension_is_blocker():
    r = gate.classify_entry(
        _entry(
            flip_to_blocking_by="2026-05-01",
            extension_count=2,
            extension_rationale="x",
        ),
        TODAY,
    )
    assert r["state"] == "blocker"
    assert "exceeds" in r["issue"]


# 7. flipped entry -> skipped
def test_flipped_entry_is_skipped():
    r = gate.classify_entry(
        _entry(
            status="flipped",
            flipped_to_blocking_at="2026-06-05",
            flipped_in_session="J-X",
            blocking_mode="strict",
        ),
        TODAY,
    )
    assert r["state"] == "flipped"
    assert r["issue"] is None


# 8. missing deadline -> blocker
def test_missing_deadline_is_blocker():
    e = {"rule_number": 99, "gate": "x", "extension_count": 0}
    r = gate.classify_entry(e, TODAY)
    assert r["state"] == "blocker"
    assert "must be an ISO date" in r["issue"]


# 9a. CLI --report always exits 0
def test_cli_report_exits_zero():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--report", "--today", "2026-06-29"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr


# 9b. CLI --json emits valid JSON
def test_cli_json_valid():
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--json", "--today", "2026-06-29"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0
    parsed = json.loads(r.stdout)
    assert parsed["rule"].startswith("Rule #60")
    assert "by_state" in parsed


# 9c. CLI --check exits 1 in a far-future date where deadlines are >90d overdue
def test_cli_check_blocks_when_overdue_past_limit():
    # Past every live advisory deadline by >90 days => blocker.
    r = subprocess.run(
        [sys.executable, str(GATE_PATH), "--check", "--today", "2026-12-06"],
        capture_output=True, text=True,
    )
    assert r.returncode == 1, r.stdout


# 10. Live-repo smoke — gate runs on the real registry with no blocking issue.
def test_live_repo_smoke_today_passes():
    summary = gate.run_checks(TODAY)
    assert summary["rule"].startswith("Rule #60")
    # The durable invariant: the live registry must never carry a blocking
    # issue (every overdue deadline is either within grace, documented as an
    # extension, or already flipped). Warnings are allowed (grace window).
    assert summary["issues"] == [], summary["issues"]


def test_current_deadline_cannot_move_without_history():
    r = gate.classify_entry(
        _entry(current_deadline="2027-01-01"),
        TODAY,
    )
    assert r["state"] == "blocker"
    assert "without a recorded extension" in r["issue"]


def test_git_history_rejects_original_deadline_rewrite():
    old = {"entries": [_entry()]}
    new = {
        "entries": [
            _entry(
                flip_to_blocking_by="2026-07-21",
                current_deadline="2026-07-21",
            )
        ]
    }
    issues = gate.compare_registry_history(old, new)
    assert any("immutable flip_to_blocking_by changed" in issue for issue in issues)


def test_git_history_rejects_flipped_status_regression():
    old_entry = _entry(
        status="flipped",
        flipped_to_blocking_at="2026-06-05",
        flipped_in_session="J-X",
        blocking_mode="strict",
    )
    issues = gate.compare_registry_history(
        {"entries": [old_entry]},
        {"entries": [_entry()]},
    )
    assert any("status regressed" in issue for issue in issues)


def test_git_history_rejects_flipped_provenance_rewrite():
    old_entry = _entry(
        status="flipped",
        flipped_to_blocking_at="2026-07-01",
        flipped_in_session="J-ORIGINAL",
        blocking_mode="strict",
    )
    new_entry = dict(old_entry)
    new_entry["flipped_in_session"] = "J-REWRITTEN"
    issues = gate.compare_registry_history(
        {"entries": [old_entry]},
        {"entries": [new_entry]},
    )
    assert any(
        "immutable flipped_in_session changed after flip" in issue
        for issue in issues
    )


def test_ci_warning_is_written_to_annotation_and_summary(tmp_path, capsys):
    summary_path = tmp_path / "summary.md"
    summary = {"warnings": ["[Rule #47] 3 days overdue"]}
    gate.publish_ci_visibility(
        summary,
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_STEP_SUMMARY": str(summary_path),
        },
    )
    assert "::warning" in capsys.readouterr().out
    assert "Rule #47" in summary_path.read_text(encoding="utf-8")
