"""Active approval flow and retired Burn containment tests."""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from m13_py.server import approvals, audit  # noqa: E402


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch) -> None:
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    approvals._reset_for_tests()
    monkeypatch.setattr(
        approvals,
        "append_internal",
        lambda **_kwargs: SimpleNamespace(id="approval-audit"),
    )


def _challenge_request(**updates) -> approvals.ChallengeRequest:
    body = {
        "stageId": "mission",
        "pageNumber": "2.10",
        "artifactHash": "a" * 64,
        "summary": "reviewed simulation scenario",
    }
    body.update(updates)
    return approvals.ChallengeRequest.model_validate(body)


def _approval_request(issued: approvals.ChallengeResponse, **updates) -> approvals.ApprovalRequest:
    body = {
        "stageId": "mission",
        "pageNumber": "2.10",
        "challenge": issued.challenge,
        "assertion": issued.assertion,
        "artifactHash": "a" * 64,
        "summary": "reviewed simulation scenario",
    }
    body.update(updates)
    return approvals.ApprovalRequest.model_validate(body)


def _assert_contained(exc: HTTPException, operation: str) -> None:
    assert exc.status_code == 409
    assert exc.detail["reason"] == "flight_execution_v2_contained"
    assert exc.detail["operation"] == operation


def test_active_single_approver_challenge_round_trip() -> None:
    issued = approvals.challenge(_challenge_request(), actor="fd1")
    response = approvals.submit(_approval_request(issued), actor="fd1")
    assert response.ok is True
    assert response.auditId == "approval-audit"
    assert "commitGroup" not in response.model_dump(by_alias=True)


def test_active_challenge_is_one_time() -> None:
    issued = approvals.challenge(_challenge_request(), actor="fd1")
    body = _approval_request(issued)
    assert approvals.submit(body, actor="fd1").ok is True
    with pytest.raises(HTTPException) as replay:
        approvals.submit(body, actor="fd1")
    assert replay.value.status_code == 400


def test_burn_challenge_is_contained_before_state_mutation() -> None:
    with pytest.raises(HTTPException) as refusal:
        approvals.challenge(
            _challenge_request(stageId="burn", pageNumber="8.3"),
            actor="fd1",
        )
    _assert_contained(refusal.value, "burn_approve")
    assert approvals._CHALLENGES == {}


def test_generic_burn_submit_is_contained_without_challenge() -> None:
    body = approvals.ApprovalRequest.model_validate(
        {
            "stageId": "burn",
            "pageNumber": "8.3",
            "challenge": "not-issued",
            "assertion": "not-issued",
            "artifactHash": "d" * 64,
            "summary": "retired burn",
        }
    )
    with pytest.raises(HTTPException) as refusal:
        approvals.submit(body, actor="fd1")
    _assert_contained(refusal.value, "burn_approve")


@pytest.mark.parametrize(
    ("call", "operation"),
    [
        (lambda: approvals.submit_burn(_actor="fd1"), "burn_approve"),
        (lambda: approvals.issue_certificate(_actor="fd1"), "certificate_issue"),
        (lambda: approvals.burn_state(_actor="fd1"), "burn_state"),
    ],
)
def test_dedicated_burn_certificate_and_state_are_stable_tombstones(
    call, operation: str
) -> None:
    with pytest.raises(HTTPException) as refusal:
        call()
    _assert_contained(refusal.value, operation)
