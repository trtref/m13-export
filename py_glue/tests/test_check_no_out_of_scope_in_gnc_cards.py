"""Regression coverage for the J-OOSC deferral-honesty gate
(``tools/check_no_out_of_scope_in_gnc_cards.py``) — Rule #59 (a gate that
reads an SSOT carries its own tests).

Pins the tracked-or-bust contract: a deferral marker in GNC-card comment text
must cite a tracker (MOCK_DEBT / J-<plan> / Page N / Stage N / Rule #N) within
the proximity window, else it is an untracked vaporware claim (Rule #36).

@req Rule #36 Rule #59
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_no_out_of_scope_in_gnc_cards.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("gnc_oos_gate", GATE_PATH)
    assert spec and spec.loader, f"cannot load gate at {GATE_PATH}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_gate()


# ── find_untracked_deferrals — the core detector ────────────────────────────
def test_tracked_jsdoc_block_passes():
    src = (
        "/**\n"
        " * Out of scope (tracked):\n"
        " *   * Gain-schedule 2D editor (`MOCK_DEBT::gain-schedule-2d-editor-pending`).\n"
        " */\n"
    )
    assert gate.find_untracked_deferrals(src) == []


def test_untracked_jsdoc_block_flags():
    src = (
        "/**\n"
        " * Out of scope:\n"
        " *   * Some shiny editor that does not exist anywhere.\n"
        " */\n"
    )
    found = gate.find_untracked_deferrals(src)
    assert len(found) == 1
    assert "out of scope" in found[0][1].lower()


@pytest.mark.parametrize("tracker", [
    "MOCK_DEBT::foo-pending",
    "J-GNC-LIVE-LAB.2.B.7.LIB",
    "Page 3.1",
    "Stage 3.6",
    "Rule #86",
])
def test_each_tracker_kind_satisfies_the_gate(tracker):
    src = f"/**\n * the X editor is deferred ({tracker} owns it).\n */\n"
    assert gate.find_untracked_deferrals(src) == []


def test_tracker_must_be_within_window():
    # Tracker is 20 lines away from the marker → out of the +/-5 window → flagged.
    far = "\n".join(
        ["/**", " * Foo (MOCK_DEBT::far-away-tracker)."]
        + [f" * filler line {i}" for i in range(20)]
        + [" * this bit is deferred with no nearby tracker.", " */"]
    )
    assert len(gate.find_untracked_deferrals(far)) == 1


def test_code_and_template_text_are_not_matched():
    # 'deferred' in a code string / operator-visible template text is NOT a
    # comment, so it must never be flagged (no false positive on honest UI copy).
    src = (
        "const label = 'callsite wiring deferred'\n"
        "<span>This feature is deferred</span>\n"
    )
    assert gate.find_untracked_deferrals(src) == []


def test_follow_up_is_not_a_deferral_marker():
    # 'follow-up' is benign dev language, not a vaporware claim → never flagged.
    src = "/**\n * wire-through follow-ups land later.\n */\n"
    assert gate.find_untracked_deferrals(src) == []


def test_multiline_html_comment_content_line_is_inspected():
    # The 'deferred' sits on a bare content line of a multi-line HTML comment;
    # the tracker is on the opener line within the window → not flagged.
    tracked = (
        "<!-- J-FAULT-HONESTY — operator chip:\n"
        "     the HAL hook is deferred today.\n"
        "-->\n"
    )
    assert gate.find_untracked_deferrals(tracked) == []
    # Same shape, no tracker anywhere → flagged.
    untracked = (
        "<!-- operator chip:\n"
        "     the HAL hook is deferred today.\n"
        "-->\n"
    )
    assert len(gate.find_untracked_deferrals(untracked)) == 1


# ── End-to-end on the real repo ─────────────────────────────────────────────
def test_real_repo_gnc_cards_all_tracked():
    """The shipped GNC cards must all pass (this is the CI invariant)."""
    assert gate.main([]) == 0


def test_missing_dir_returns_2():
    assert gate.main([str(REPO_ROOT / "no" / "such" / "dir")]) == 2
