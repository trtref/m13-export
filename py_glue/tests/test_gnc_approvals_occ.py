# SPDX-License-Identifier: Apache-2.0
"""J-R7.RULE70.GNC — Rule #70 (Workflow Atomicity) OCC enforcement tests.

Tests the ``_enforce_gnc_occ`` defense-in-depth gate in ``approvals.py``.
This complements ``test_gnc_workflow_atomicity.py`` which tests the
dedicated ``POST /api/gnc-config/drafts/{id}/sign`` endpoint.

The ``_enforce_gnc_occ`` function is dispatched inside ``submit()`` when
``stageId == 'gnc'`` and both ``draftId`` + ``expectedVersion`` are
provided. It calls ``peek_draft_version`` to compare the client's
expected version against the live server version.

Tests:
  1. Non-gnc stage → no-op (skip).
  2. draftId/expectedVersion omitted → no-op (backward compat).
  3. Matching version → no-op (pass).
  4. Stale version → 409 with Rule #70 envelope.
  5. Non-existent draftId → 404.
  6. Ahead version → no-op (tolerant, same as sign endpoint).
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
    ApprovalRequest,
    _enforce_gnc_occ,
)
from m13_py.server import gnc  # noqa: E402


def _valid_gnc_snapshot() -> Dict[str, Any]:
    return {
        "navigation": {"backend": "ekf15"},
        "guidance": {"program": {"segments": []}},
        "control": {"backend": "pid-cascade"},
        "allocation": {"backend": "fins"},
    }


def _make_req(
    stage_id: str = "gnc",
    draft_id: str | None = None,
    expected_version: int | None = None,
) -> ApprovalRequest:
    return ApprovalRequest(
        stageId=stage_id,
        pageNumber="3.7",
        challenge="test",
        assertion="test",
        artifactHash="test-hash",
        summary="test",
        verdictSnapshot=_valid_gnc_snapshot(),
        draftId=draft_id,
        expectedVersion=expected_version,
    )


@pytest.fixture(autouse=True)
def _clean_store():
    gnc._reset_gnc_store_for_tests()
    yield
    gnc._reset_gnc_store_for_tests()


def _create_draft(actor: str = "operator") -> str:
    """Create a draft directly in the store and return its id."""
    import uuid

    draft_id = str(uuid.uuid4())
    with gnc._GNC_LOCK:
        gnc._GNC_STORE[draft_id] = gnc.GncRecord(
            id=draft_id,
            owner_actor=actor,
            draft=_valid_gnc_snapshot(),
            version=1,
        )
    return draft_id


# ---------------------------------------------------------------------------
# No-op cases
# ---------------------------------------------------------------------------
def test_non_gnc_stage_is_noop():
    """_enforce_gnc_occ only fires for stageId='gnc'."""
    req = _make_req(stage_id="vehicle", draft_id="x", expected_version=1)
    _enforce_gnc_occ("operator", req)  # should not raise


def test_missing_draft_id_is_noop():
    """Pre-OCC callers omitting draftId are skipped (backward compat)."""
    req = _make_req(draft_id=None, expected_version=1)
    _enforce_gnc_occ("operator", req)


def test_missing_expected_version_is_noop():
    req = _make_req(draft_id="x", expected_version=None)
    _enforce_gnc_occ("operator", req)


def test_matching_version_is_noop():
    draft_id = _create_draft()
    req = _make_req(draft_id=draft_id, expected_version=1)
    _enforce_gnc_occ("operator", req)


def test_ahead_version_is_noop():
    """expectedVersion > live is tolerated (same as sign endpoint)."""
    draft_id = _create_draft()
    req = _make_req(draft_id=draft_id, expected_version=100)
    _enforce_gnc_occ("operator", req)


# ---------------------------------------------------------------------------
# Rejection cases
# ---------------------------------------------------------------------------
def test_stale_version_raises_409():
    draft_id = _create_draft()
    # Bump the version by patching directly.
    with gnc._GNC_LOCK:
        gnc._GNC_STORE[draft_id].version = 5

    req = _make_req(draft_id=draft_id, expected_version=1)
    with pytest.raises(HTTPException) as exc_info:
        _enforce_gnc_occ("operator", req)

    assert exc_info.value.status_code == 409
    detail = exc_info.value.detail
    assert "Rule #70" in detail["rule"]
    assert detail["stored_version"] == 5
    assert detail["expected_version"] == 1
    assert detail["draft_id"] == draft_id


def test_nonexistent_draft_raises_404():
    req = _make_req(draft_id="nonexistent-id", expected_version=1)
    with pytest.raises(HTTPException) as exc_info:
        _enforce_gnc_occ("operator", req)

    assert exc_info.value.status_code == 404
    detail = exc_info.value.detail
    assert "Rule #70" in detail["rule"]
    assert detail["draft_id"] == "nonexistent-id"
