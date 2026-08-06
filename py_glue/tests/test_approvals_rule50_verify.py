"""Authoritative Stage-5 approval tests (Rules #50/#66/#75/#87).

The browser snapshot is a locator, never evidence. These tests build and sign
the durable Verify report through the real two-phase signing path, then prove
that approval reloads and validates that report instead of trusting browser
status fields.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

os.environ["JIHAD_USERS"] = (
    "fd1:pass1:flight_director|approver|engineer|viewer,"
    "approver1:pass:approver|engineer|viewer"
)
_JIHAD_USERS_FOR_APPROVAL = os.environ["JIHAD_USERS"]
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from m13_py.server import approvals, audit, auth, verify  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from verify_authority_fixture import (  # noqa: E402
    complete_report_identity,
    prepare_and_sign_job,
)


@pytest.fixture()
def client_and_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Do not depend on test collection/import order: other authentication
    # suites intentionally install different principals in this same process.
    monkeypatch.setenv("JIHAD_USERS", _JIHAD_USERS_FOR_APPROVAL)
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit.db")
    monkeypatch.setattr(verify, "_DB_PATH", tmp_path / "verify.db")
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    verify._reset_for_tests()
    approvals._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    client = TestClient(create_app())

    def _login(user: str, password: str) -> str:
        response = client.post(
            "/api/auth/login",
            json={"username": user, "password": password},
        )
        assert response.status_code == 200, response.text
        return response.json()["token"]

    yield client, _login("fd1", "pass1"), _login("approver1", "pass")


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _signed_job(job_id: str, actor: str = "fd1") -> verify.VerifyJobReport:
    request = verify.VerifyRunRequest(suites=list(verify.SuiteId))
    record = verify._JobRecord(job_id, request, owner_actor=actor)
    record.status = "done"
    record.started_at = 1.0
    record.finished_at = 2.0
    record.suite_reports = [
        verify.SuiteReport(
            suite=suite,
            status=verify.SuiteStatus.PASS,
            duration_s=0.01,
        )
        for suite in verify.SuiteId
    ]
    record.report = verify.VerifyJobReport(
        job_id=job_id,
        overall_status=verify.SuiteStatus.PASS,
        started_at=1.0,
        finished_at=2.0,
        duration_s=1.0,
        suites=list(record.suite_reports),
    )
    complete_report_identity(record.report, request)
    verify._persist_snapshot(record.to_persisted())
    verify._registry._jobs[job_id] = record
    return asyncio.run(prepare_and_sign_job(job_id, actor=actor))


def _challenge(client: TestClient, token: str) -> str:
    response = client.post(
        "/api/approvals/challenge",
        json={"stageId": "verify", "pageNumber": "5.5"},
        headers=_headers(token),
    )
    assert response.status_code == 200, response.text
    return response.json()["challenge"]


def _submit(
    client: TestClient,
    token: str,
    *,
    snapshot: Any,
    artifact_hash: str | None,
):
    return client.post(
        "/api/approvals",
        headers=_headers(token),
        json={
            "stageId": "verify",
            "pageNumber": "5.5",
            "challenge": _challenge(client, token),
            "assertion": "softsign:test",
            "artifactHash": artifact_hash,
            "summary": "authoritative Verify approval",
            "verdictSnapshot": snapshot,
        },
    )


def test_missing_snapshot_fails_closed(client_and_tokens) -> None:
    client, fd_token, _ = client_and_tokens
    response = _submit(client, fd_token, snapshot=None, artifact_hash="a" * 64)
    assert response.status_code == 422
    assert "server job reference" in response.json()["detail"]


def test_browser_pass_claim_without_durable_job_is_rejected(client_and_tokens) -> None:
    client, fd_token, _ = client_and_tokens
    forged = {
        "lastAggregateJobId": "browser-only-job",
        "lastOverallStatus": "pass",
        "lastSignedHash": "a" * 64,
        "suites": {suite.value: {"status": "pass"} for suite in verify.SuiteId},
    }
    response = _submit(
        client, fd_token, snapshot=forged, artifact_hash="a" * 64
    )
    assert response.status_code == 422
    assert "missing or has no completed report" in response.json()["detail"]


def test_approval_uses_durable_report_not_browser_statuses(client_and_tokens) -> None:
    client, fd_token, _ = client_and_tokens
    signed = _signed_job("authoritative-job")
    cached = verify.get_job_for_authority(signed.job_id)
    assert cached is not None and cached.report is not None
    cached.report.overall_status = verify.SuiteStatus.FAIL
    deliberately_false_browser_state = {
        "lastAggregateJobId": signed.job_id,
        "lastOverallStatus": "fail",
        "lastSignedHash": None,
        "suites": {},
    }
    response = _submit(
        client,
        fd_token,
        snapshot=deliberately_false_browser_state,
        artifact_hash=signed.signed_hash,
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True


def test_artifact_hash_must_match_durable_signed_hash(client_and_tokens) -> None:
    client, fd_token, _ = client_and_tokens
    signed = _signed_job("hash-bound-job")
    response = _submit(
        client,
        fd_token,
        snapshot={"lastAggregateJobId": signed.job_id},
        artifact_hash="0" * 64,
    )
    assert response.status_code == 422
    assert "signed_hash" in response.json()["detail"]


def test_different_actor_cannot_approve_reviewed_bytes(client_and_tokens) -> None:
    client, _, other_token = client_and_tokens
    signed = _signed_job("actor-bound-job")
    response = _submit(
        client,
        other_token,
        snapshot={"lastAggregateJobId": signed.job_id},
        artifact_hash=signed.signed_hash,
    )
    assert response.status_code == 422
    assert "another authenticated actor" in response.json()["detail"]


def test_post_sign_tampering_breaks_approval(client_and_tokens) -> None:
    client, fd_token, _ = client_and_tokens
    signed = _signed_job("tampered-job")
    record = verify.get_job_for_authority(signed.job_id)
    assert record is not None and record.report is not None
    record.report.suites[0].summary = "tampered after signing"
    verify._persist_snapshot(record.to_persisted())
    response = _submit(
        client,
        fd_token,
        snapshot={"lastAggregateJobId": signed.job_id},
        artifact_hash=signed.signed_hash,
    )
    assert response.status_code == 422
    assert "corrupt" in response.json()["detail"]
