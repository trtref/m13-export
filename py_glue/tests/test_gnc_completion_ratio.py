# SPDX-License-Identifier: Apache-2.0
"""J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency) for the
Stage-3 GNC wizard sign flow.

Mirrors ``test_vehicles_completion_ratio.py`` (Rule #23 — shared contract)
for the GNC surface. The Rule #82 contract pinned here:

  * ``GNC_AUTHORING_PAGES`` defines the canonical GNC-draft authoring set.
  * ``_enforce_rule82`` projects visited / total / skipped + a 0..1 ratio
    over ``GNC_AUTHORING_PAGES`` and refuses (422 + Rule #82 envelope) a
    partial sign unless the caller passes ``acknowledgePartial=true``.
  * Non-gnc stages are not affected by the Rule #82 gate.
  * A full visit set (ratio == 1.0) passes without acknowledgement.

@req SR-DSN-COMPLETION-RATIO-TRANSPARENCY-001 Rule #82 Rule #14 Rule #20
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from m13_py.server.approvals import (  # noqa: E402
    GNC_AUTHORING_PAGES,
    ApprovalRequest,
    _enforce_rule82,
)


# ── fixtures ─────────────────────────────────────────────────────────────────

def _valid_gnc_snapshot(visited: list[str] | None = None) -> Dict[str, Any]:
    """A GNC draft snapshot that passes the Rule #50 content gate."""
    snap: Dict[str, Any] = {
        "navigation": {"backend": "ekf15"},
        "guidance": {"program": {"segments": []}},
        "control": {"backend": "pid-cascade"},
        "allocation": {"backend": "fins"},
    }
    if visited is not None:
        snap["visitedPages"] = visited
    return snap


def _make_approval_request(
    stage_id: str = "gnc",
    visited: list[str] | None = None,
    acknowledge_partial: bool = False,
) -> ApprovalRequest:
    """Build a minimal ApprovalRequest for testing."""
    snap = _valid_gnc_snapshot(visited)
    return ApprovalRequest(
        stageId=stage_id,
        pageNumber="3.7",
        challenge="test-challenge",
        assertion="test-assertion",
        summary="test",
        verdictSnapshot=snap,
        acknowledgePartial=acknowledge_partial,
    )


# ── GNC_AUTHORING_PAGES constant ─────────────────────────────────────────────

def test_gnc_authoring_pages_has_seven_draft_slugs() -> None:
    assert len(GNC_AUTHORING_PAGES) == 7
    assert GNC_AUTHORING_PAGES == frozenset({
        "sensors",
        "navigation",
        "guidance",
        "seeker",
        "control",
        "allocation",
        "discrete-commands",
    })


def test_review_is_not_an_authoring_page() -> None:
    assert "review" not in GNC_AUTHORING_PAGES


def test_flight_params_slugs_are_not_gnc_draft_authoring_pages() -> None:
    assert "tuning" not in GNC_AUTHORING_PAGES
    assert "params" not in GNC_AUTHORING_PAGES


# ── _enforce_rule82: full completion passes ──────────────────────────────────

def test_full_visit_passes_without_acknowledgement() -> None:
    all_pages = sorted(GNC_AUTHORING_PAGES)
    body = _make_approval_request(visited=all_pages, acknowledge_partial=False)
    # Should NOT raise
    _enforce_rule82("alice", body)


def test_full_visit_passes_with_acknowledgement() -> None:
    all_pages = sorted(GNC_AUTHORING_PAGES)
    body = _make_approval_request(visited=all_pages, acknowledge_partial=True)
    _enforce_rule82("alice", body)


# ── _enforce_rule82: partial visit blocked without acknowledgement ───────────

def test_partial_visit_blocked_without_acknowledgement() -> None:
    body = _make_approval_request(
        visited=["sensors", "navigation"],
        acknowledge_partial=False,
    )
    with pytest.raises(HTTPException) as exc_info:
        _enforce_rule82("alice", body)
    assert exc_info.value.status_code == 422
    detail = exc_info.value.detail
    assert isinstance(detail, dict)
    assert detail["rule"] == "Rule #82 — Completion-Ratio Transparency"
    assert detail["total_pages"] == 6
    assert detail["visited_pages"] == ["navigation", "sensors"]
    assert "guidance" in detail["skipped_pages"]
    assert "control" in detail["skipped_pages"]
    assert "allocation" in detail["skipped_pages"]
    assert "seeker" in detail["skipped_pages"]
    assert "params" not in detail["skipped_pages"]
    assert "tuning" not in detail["skipped_pages"]
    assert detail["ratio"] == pytest.approx(2 / 6, rel=1e-6)


def test_empty_visit_blocked_without_acknowledgement() -> None:
    body = _make_approval_request(visited=[], acknowledge_partial=False)
    with pytest.raises(HTTPException) as exc_info:
        _enforce_rule82("alice", body)
    assert exc_info.value.status_code == 422
    detail = exc_info.value.detail
    assert detail["ratio"] == pytest.approx(0.0, abs=1e-6)
    assert len(detail["skipped_pages"]) == 6


# ── _enforce_rule82: partial visit passes WITH acknowledgement ───────────────

def test_partial_visit_passes_with_acknowledgement() -> None:
    body = _make_approval_request(
        visited=["sensors"],
        acknowledge_partial=True,
    )
    _enforce_rule82("alice", body)


# ── _enforce_rule82: non-gnc stages are not affected ─────────────────────────

def test_vehicle_stage_not_affected_by_rule82() -> None:
    body = _make_approval_request(
        stage_id="vehicle",
        visited=[],
        acknowledge_partial=False,
    )
    _enforce_rule82("alice", body)


def test_mission_stage_not_affected_by_rule82() -> None:
    body = _make_approval_request(
        stage_id="mission",
        visited=[],
        acknowledge_partial=False,
    )
    _enforce_rule82("alice", body)


def test_burn_stage_not_affected_by_rule82() -> None:
    body = _make_approval_request(
        stage_id="burn",
        visited=[],
        acknowledge_partial=False,
    )
    _enforce_rule82("alice", body)


# ── _enforce_rule82: None / non-dict snapshot is a no-op ─────────────────────

def test_none_snapshot_is_noop() -> None:
    body = ApprovalRequest(
        stageId="gnc",
        pageNumber="3.7",
        challenge="test",
        assertion="test",
        summary="test",
        verdictSnapshot=None,
        acknowledgePartial=False,
    )
    _enforce_rule82("alice", body)


def test_non_dict_snapshot_is_noop() -> None:
    # Pydantic rejects non-dict verdictSnapshot at the schema level,
    # so _enforce_rule82's isinstance check is defense-in-depth that
    # can't be reached through the model. We test the logic directly.
    body = ApprovalRequest(
        stageId="gnc",
        pageNumber="3.7",
        challenge="test",
        assertion="test",
        summary="test",
        verdictSnapshot=None,
        acknowledgePartial=False,
    )
    # Manually set verdictSnapshot to a non-dict after construction
    # to test the defense-in-depth isinstance check
    body = body.model_copy(update={"verdictSnapshot": "not-a-dict"})  # type: ignore[arg-type]
    _enforce_rule82("alice", body)


# ── _enforce_rule82: unknown slugs in visitedPages are ignored ───────────────

def test_unknown_slugs_ignored_in_ratio() -> None:
    body = _make_approval_request(
        visited=["sensors", "navigation", "bogus-slug"],
        acknowledge_partial=False,
    )
    with pytest.raises(HTTPException) as exc_info:
        _enforce_rule82("alice", body)
    detail = exc_info.value.detail
    assert detail["visited_pages"] == ["navigation", "sensors"]
    assert "bogus-slug" not in detail["visited_pages"]
    assert detail["ratio"] == pytest.approx(2 / 6, rel=1e-6)


# ── _enforce_rule82: Flight Params slugs are outside this draft gate ─────────

def test_flight_params_slugs_do_not_block_or_satisfy_gnc_draft_completion() -> None:
    visited = sorted(GNC_AUTHORING_PAGES) + ["params", "tuning"]
    body = _make_approval_request(visited=visited, acknowledge_partial=False)
    _enforce_rule82("alice", body)


def test_flight_params_slugs_are_ignored_in_partial_detail() -> None:
    body = _make_approval_request(visited=["params", "tuning"], acknowledge_partial=False)
    with pytest.raises(HTTPException) as exc_info:
        _enforce_rule82("alice", body)
    detail = exc_info.value.detail
    assert detail["visited_pages"] == []
    assert "params" not in detail["skipped_pages"]
    assert "tuning" not in detail["skipped_pages"]
    assert detail["ratio"] == pytest.approx(0.0, abs=1e-6)


# ── _enforce_rule82: missing visitedPages key is treated as empty ────────────

def test_missing_visited_pages_treated_as_empty() -> None:
    # _valid_gnc_snapshot(visited=None) omits the visitedPages key
    # entirely — the gate should treat it as empty (ratio=0).
    snap = _valid_gnc_snapshot(visited=None)
    assert "visitedPages" not in snap
    body = ApprovalRequest(
        stageId="gnc",
        pageNumber="3.7",
        challenge="test",
        assertion="test",
        summary="test",
        verdictSnapshot=snap,
        acknowledgePartial=False,
    )
    with pytest.raises(HTTPException) as exc_info:
        _enforce_rule82("alice", body)
    detail = exc_info.value.detail
    assert detail["ratio"] == pytest.approx(0.0, abs=1e-6)
