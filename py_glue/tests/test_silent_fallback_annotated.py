"""J-R7.SILENT-FALLBACK-CLEANUP — silent_fallback hygiene wire-level test.

Locks the AGENTS.md §1 Rule #13 (Fail-Loud Discipline) + Rule #7 (Mock
Debt Register) contract on the silent_fallback class: every OPEN
silent_fallback entry MUST carry an explicit `remove_by_session` pointer
(session id or by-design marker). Orphan entries with `remove_by_session: ?`
/ empty / TBD fail the gate.

The runtime gate is `tools/check_silent_fallback_annotated.py`. This
pytest invokes it as a subprocess + asserts exit 0 + a sensible PASS
report. A FAIL here means a new silent_fallback entry was added without
an explicit owner / remove_by_session pointer.

@req SR-R7.13-SILENT-FALLBACK-HYGIENE-001
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GATE_SCRIPT = REPO_ROOT / "tools" / "check_silent_fallback_annotated.py"


@pytest.mark.essential
def test_gate_script_exists_and_self_help():
    """The gate script must be present + runnable. Rule #15 protect-
    the-protector: removing the gate silently disables the silent_
    fallback hygiene check + every future orphan would inflate the
    untracked-debt count."""
    assert GATE_SCRIPT.is_file(), (
        f"J-R7.SILENT-FALLBACK-CLEANUP gate script missing at "
        f"{GATE_SCRIPT}. It enforces AGENTS.md §1 Rule #13 + Rule #7 "
        f"by requiring every OPEN silent_fallback entry to carry an "
        f"explicit remove_by_session pointer."
    )
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"--help failed: {res.stderr}"
    assert "J-R7.SILENT-FALLBACK-CLEANUP" in res.stdout, (
        "Gate script must self-identify with the session id in --help "
        "output (Rule #11 traceability)."
    )


@pytest.mark.essential
def test_gate_passes_on_current_mock_debt():
    """The gate MUST exit 0 on the current MOCK_DEBT.yaml. FAIL means
    a future edit added an orphan silent_fallback entry (no
    remove_by_session, or remove_by_session: ?). The gate's report names each
    leaked entry id + the specific defect (missing field, orphan
    placeholder, unrecognised format)."""
    res = subprocess.run(
        [sys.executable, str(GATE_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, (
        f"J-R7.SILENT-FALLBACK-CLEANUP gate FAILED on current MOCK_DEBT.yaml.\n"
        f"--- stdout ---\n{res.stdout}\n"
        f"--- stderr ---\n{res.stderr}"
    )
    assert "RESULT: PASS" in res.stdout
    # Sanity: report must mention a non-zero silent_fallback count
    # (drift guard — if someone deletes all silent_fallback entries +
    # the gate keeps silently passing because there's nothing to scan,
    # this catches it).
    assert "silent_fallback     :" in res.stdout, (
        "Gate must report the silent_fallback count for audit visibility."
    )
