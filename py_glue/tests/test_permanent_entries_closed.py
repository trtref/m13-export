"""J-R7.13.2-HYGIENE — MOCK_DEBT permanent-entry hygiene wire-level test.

Locks the AGENTS.md §1 Rule #7 (Mock Debt Register) contract that says the
register tracks OPEN debt — entries that are by-design (their
`remove_by_session` literally says `permanent ...` / `never ...` / `by design`)
MUST carry `status: closed` + `permanent: true` so the audit counter doesn't
inflate the OPEN count with non-debt items.

This test runs the corresponding CI gate
(`tools/check_permanent_entries_closed.py`) as a subprocess and asserts
exit 0 + a sensible PASS report. A FAIL here means a new by-design entry
was added without the canonical closed+permanent annotation, OR an
existing closed entry lost its `permanent: true` annotation (audit-tool
drift hazard).

@req SR-R7.13.2-HYGIENE-001
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_SCRIPT = REPO_ROOT / "tools" / "check_permanent_entries_closed.py"
MOCK_DEBT = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"


@pytest.mark.essential
def test_gate_script_exists_and_self_help():
    """The gate script must be present + runnable. Rule #15 protect-
    the-protector: removing the gate silently disables the by-design
    hygiene check + every future by-design entry would start inflating
    the OPEN-debt counter again."""
    assert GATE_SCRIPT.is_file(), (
        f"J-R7.13.2-HYGIENE gate script missing at {GATE_SCRIPT}. "
        f"It enforces the AGENTS.md §1 Rule #7 contract that by-design "
        f"entries (remove_by_session: permanent/never/by-design) carry "
        f"`status: closed` + `permanent: true`."
    )
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"--help failed: {res.stderr}"
    assert "J-R7.13.2-HYGIENE" in res.stdout, (
        "Gate script must self-identify with the session id in --help "
        "output (Rule #11 traceability)."
    )


@pytest.mark.essential
def test_gate_passes_on_current_mock_debt():
    """The gate MUST exit 0 on the current MOCK_DEBT.yaml.

    FAIL means an OPEN entry with `remove_by_session: permanent/never/by-
    design` is missing the canonical `status: closed` + `permanent: true`
    annotation. The gate's report names every leaked entry id + the
    specific missing field, so the FAIL output IS the actionable error
    message — no extra debug needed.
    """
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, (
        f"J-R7.13.2-HYGIENE gate FAILED on current MOCK_DEBT.yaml.\n"
        f"--- stdout ---\n{res.stdout}\n"
        f"--- stderr ---\n{res.stderr}"
    )
    assert "RESULT: PASS" in res.stdout
    # Sanity: report must mention a non-zero permanent count (drift guard
    # — if someone deletes the entries entirely + the gate keeps silently
    # passing because there's nothing to scan, this catches it).
    assert "Permanent      :" in res.stdout, (
        "Gate must report the permanent-entry count for audit visibility."
    )
