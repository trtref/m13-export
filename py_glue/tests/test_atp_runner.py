"""J-R2.8.8 — atp_runner CLI + parser + harness tests.

Locks the three invariants the runner relies on:

  * The ATP.md file is fully parseable AND the parser reports ≥ 60 steps
    (SR-MFG-003 floor).
  * Every step has a non-empty title + kind + severity + pass_if.
  * The harness drives the traveler chain via a TravelerSink, persists
    one `atp_step` per step + a terminal `atp_ship` or `quarantine`,
    and returns the right exit code per failure pattern.

@req SR-MFG-003
@req SR-MFG-004
@req SR-MAN-004
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                        # tools/atp_runner.py
sys.path.insert(0, str(ROOT / "py_glue"))            # m13_py.server.*

import tools.atp_runner as atp_runner               # noqa: E402  — sys.path mutation
from tools.atp_runner import (                       # noqa: E402
    AtpStep,
    NullTravelerSink,
    RunReport,
    StepResult,
    _summary_exit_code,
    parse_atp_file,
    run_atp,
)

ATP_PATH = ROOT / "docs" / "system" / "manufacturing" / "ATP.md"


# ───────────────────────────────────────────────────────────────────────────
# Parser
# ───────────────────────────────────────────────────────────────────────────


def test_parses_real_atp_file():
    """The shipped ATP.md must parse cleanly."""
    steps = parse_atp_file(ATP_PATH)
    assert len(steps) >= 60, f"SR-MFG-003 floor is 60; got {len(steps)}"
    assert all(isinstance(s, AtpStep) for s in steps)


def test_every_step_has_required_metadata():
    steps = parse_atp_file(ATP_PATH)
    for s in steps:
        assert s.id.startswith("ATP-")
        assert s.title, f"{s.id} has empty title"
        assert s.kind in ("automatic", "bench", "visual"), s
        assert s.severity in ("critical", "major", "minor"), s
        assert s.pass_if, f"{s.id} missing pass_if"


def test_atp_ids_are_unique_and_monotonic():
    steps = parse_atp_file(ATP_PATH)
    ids = [s.id for s in steps]
    # Unique.
    assert len(ids) == len(set(ids)), "duplicate ATP id detected"
    # Monotonic.
    numeric = [int(i.split("-")[1]) for i in ids]
    assert numeric == sorted(numeric), "ATP ids not in monotonic order"


def test_parser_rejects_missing_yaml_fence(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text(
        "## ATP-001 — Step without a code block\n"
        "Just prose, no ```atp fence.\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="no ```atp fenced code block"):
        parse_atp_file(bad)


def test_parser_rejects_bad_yaml(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text(
        "## ATP-001 — Bad YAML\n"
        "```atp\n"
        "kind: automatic\n"
        "severity: critical\n"
        "pass_if: [unterminated\n"
        "```\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        parse_atp_file(bad)


def test_parser_rejects_duplicate_ids(tmp_path):
    bad = tmp_path / "dup.md"
    bad.write_text(
        "## ATP-001 — first\n"
        "```atp\nkind: automatic\nseverity: critical\npass_if: x\n```\n"
        "## ATP-001 — second\n"
        "```atp\nkind: automatic\nseverity: critical\npass_if: x\n```\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate step id"):
        parse_atp_file(bad)


def test_parser_rejects_invalid_kind(tmp_path):
    bad = tmp_path / "bad_kind.md"
    bad.write_text(
        "## ATP-001 — Bad kind\n"
        "```atp\n"
        "kind: maybe\n"
        "severity: critical\n"
        "pass_if: x\n"
        "```\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="`kind` must be one of"):
        parse_atp_file(bad)


# ───────────────────────────────────────────────────────────────────────────
# Runner — CI mode
# ───────────────────────────────────────────────────────────────────────────


def test_run_atp_ci_mode_writes_one_event_per_step_plus_terminal(tmp_path):
    sink = NullTravelerSink()
    report = run_atp(
        procedure_path = ATP_PATH,
        unit_serial    = "JH-PX-2026-0001",
        operator       = "ci-bot",
        sink           = sink,
        mode           = "ci",
    )
    # atp_start + one event per step + atp_ship
    actions = [w["action"] for w in sink.writes]
    assert actions[0] == "atp_start"
    assert actions[-1] in ("atp_ship", "quarantine")
    step_events = [w for w in sink.writes if w["action"] == "atp_step"]
    assert len(step_events) == len(report.steps) >= 60


def test_run_atp_ci_mode_ships_when_all_pass(tmp_path):
    """In CI mode every bench/visual step auto-passes and the default
    automatic stub also passes, so the unit ships."""
    sink = NullTravelerSink()
    report = run_atp(
        procedure_path = ATP_PATH,
        unit_serial    = "JH-PX-2026-0002",
        operator       = "ci-bot",
        sink           = sink,
        mode           = "ci",
    )
    assert report.summary_action == "atp_ship"
    terminal = sink.writes[-1]
    assert terminal["action"] == "atp_ship"


def test_run_atp_quarantines_on_critical_failure(tmp_path, monkeypatch):
    """Inject a failure on the first critical step → quarantine."""
    steps = parse_atp_file(ATP_PATH)
    first_critical = next(s for s in steps if s.severity == "critical")

    # Patch the automatic handler registry so the chosen step fails.
    handlers = dict(atp_runner.AUTOMATIC_HANDLERS)
    handlers[first_critical.id] = lambda step, ctx: "fail"
    monkeypatch.setattr(atp_runner, "AUTOMATIC_HANDLERS", handlers)

    sink = NullTravelerSink()
    report = run_atp(
        procedure_path = ATP_PATH,
        unit_serial    = "JH-PX-2026-0003",
        operator       = "ci-bot",
        sink           = sink,
        mode           = "ci",
    )

    if first_critical.kind != "automatic":
        # If the first critical step isn't automatic, the handler patch
        # has no effect — the test would be vacuous.  Force a failure
        # path on the first automatic+critical step instead.
        first_automatic_critical = next(
            s for s in steps if s.kind == "automatic" and s.severity == "critical"
        )
        handlers[first_automatic_critical.id] = lambda step, ctx: "fail"
        monkeypatch.setattr(atp_runner, "AUTOMATIC_HANDLERS", handlers)
        sink = NullTravelerSink()
        report = run_atp(
            procedure_path = ATP_PATH,
            unit_serial    = "JH-PX-2026-0004",
            operator       = "ci-bot",
            sink           = sink,
            mode           = "ci",
        )

    assert report.summary_action == "quarantine"
    assert sink.writes[-1]["action"] == "quarantine"
    assert sink.writes[-1]["payload"]["reason"] == "atp_failure"


# ───────────────────────────────────────────────────────────────────────────
# Runner — dryrun + report
# ───────────────────────────────────────────────────────────────────────────


def test_run_atp_dryrun_writes_no_events(tmp_path):
    sink = NullTravelerSink()
    report = run_atp(
        procedure_path = ATP_PATH,
        unit_serial    = "JH-PX-2026-0099",
        operator       = "ci-bot",
        sink           = sink,
        mode           = "dryrun",
    )
    assert report.summary_action == ""
    assert sink.writes == []  # dryrun never appends
    assert report.parsed_step_count >= 60


def test_run_atp_jsonl_report(tmp_path):
    sink = NullTravelerSink()
    report_path = tmp_path / "atp_report.jsonl"
    report = run_atp(
        procedure_path  = ATP_PATH,
        unit_serial     = "JH-PX-2026-0011",
        operator        = "ci-bot",
        sink            = sink,
        mode            = "ci",
        write_report_to = report_path,
    )
    text = report_path.read_text(encoding="utf-8").splitlines()
    # one line per step + one summary line
    assert len(text) == len(report.steps) + 1
    last = text[-1]
    assert '"kind": "summary"' in last


# ───────────────────────────────────────────────────────────────────────────
# Exit-code helpers
# ───────────────────────────────────────────────────────────────────────────


def _result(step_id: str, kind: str, severity: str, result: str) -> StepResult:
    return StepResult(
        step=AtpStep(
            id=step_id, title="x", kind=kind, severity=severity, pass_if="y",
        ),
        result=result,
    )


def _report(steps: List[StepResult], summary: str) -> RunReport:
    return RunReport(
        procedure_path = Path("/dev/null"),
        unit_serial    = "JH-PX-2026-0050",
        operator       = "tech",
        mode           = "interactive",
        steps          = steps,
        summary_action = summary,
        parsed_step_count = len(steps),
    )


def test_exit_code_zero_on_ship():
    r = _report([_result("ATP-001", "automatic", "critical", "pass")], "atp_ship")
    assert _summary_exit_code(r) == 0


def test_exit_code_one_on_critical_failure():
    r = _report([_result("ATP-001", "automatic", "critical", "fail")], "quarantine")
    assert _summary_exit_code(r) == 1


def test_exit_code_three_on_major_only_failure():
    r = _report([_result("ATP-001", "bench", "major", "fail")], "quarantine")
    assert _summary_exit_code(r) == 3


# ───────────────────────────────────────────────────────────────────────────
# CLI smoke test
# ───────────────────────────────────────────────────────────────────────────


def test_cli_dryrun_returns_zero():
    rc = atp_runner.main([
        "--procedure", str(ATP_PATH),
        "--mode", "dryrun",
    ])
    assert rc == 0


def test_cli_requires_unit_when_not_dryrun(capsys):
    rc = atp_runner.main([
        "--procedure", str(ATP_PATH),
        "--mode", "ci",
        "--sink", "null",
    ])
    # Without --unit, the CLI exits 2 with a clear message.
    captured = capsys.readouterr()
    assert rc == 2
    assert "unit" in captured.err.lower()
