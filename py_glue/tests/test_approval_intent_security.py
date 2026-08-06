"""Production-path cryptographic binding for approval intents."""
from __future__ import annotations

import dataclasses
import time

import pytest
from fastapi.testclient import TestClient

from m13_py.server import approvals, audit, auth
from m13_py.server.app import create_app


@pytest.fixture(autouse=True)
def _strict_approval_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JIHAD_APPROVAL_ALLOW_LEGACY_ASSERTIONS", raising=False)
    monkeypatch.setenv(
        "JIHAD_USERS",
        "operator:operator:operator,approver1:pass1:approver,approver2:pass2:approver",
    )
    auth._USERS, auth._ROLES = auth._seed_users()  # noqa: SLF001
    auth._reset_for_tests()  # noqa: SLF001
    approvals._reset_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)  # noqa: SLF001


def _login(client: TestClient, username: str, password: str) -> str:
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return str(response.json()["token"])


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _context(**updates: object) -> dict[str, object]:
    value: dict[str, object] = {
        "stageId": "validate",
        "pageNumber": "7.5",
        "artifactHash": "a" * 64,
        "summary": "reviewed validation evidence",
        "verdictSnapshot": {},
    }
    value.update(updates)
    return value


def _challenge(
    client: TestClient,
    token: str,
    context: dict[str, object],
) -> dict[str, object]:
    response = client.post(
        "/api/approvals/challenge", json=context, headers=_headers(token)
    )
    assert response.status_code == 200, response.text
    return response.json()


def _submission(
    context: dict[str, object], challenge: dict[str, object]
) -> dict[str, object]:
    return {
        **context,
        "challenge": challenge["challenge"],
        "assertion": challenge["assertion"],
    }


def test_strict_challenge_requires_artifact_and_summary() -> None:
    client = TestClient(create_app())
    token = _login(client, "approver1", "pass1")
    response = client.post(
        "/api/approvals/challenge",
        json={"stageId": "validate", "pageNumber": "7.5"},
        headers=_headers(token),
    )
    assert response.status_code == 422
    assert "artifactHash and summary" in response.text


def test_fake_assertion_is_rejected_without_consuming_valid_intent() -> None:
    client = TestClient(create_app())
    token = _login(client, "approver1", "pass1")
    context = _context()
    challenge = _challenge(client, token, context)
    request = _submission(context, challenge)
    request["assertion"] = "fake-assertion-blob"

    rejected = client.post("/api/approvals", json=request, headers=_headers(token))
    assert rejected.status_code == 400
    assert "not issued for this challenge" in rejected.text

    # The attacker cannot burn the legitimate one-time intent by submitting a
    # fake assertion first. The valid proof reaches the later Rule #50 gate.
    valid = client.post(
        "/api/approvals",
        json=_submission(context, challenge),
        headers=_headers(token),
    )
    assert valid.status_code == 422
    assert "No validate run yet" in valid.text


@pytest.mark.parametrize(
    "changed",
    [
        {"summary": "different summary"},
        {"artifactHash": "b" * 64},
        {"pageNumber": "7.6"},
        {"verdictSnapshot": {"forged": True}},
    ],
)
def test_intent_rejects_any_reviewed_content_change(changed: dict[str, object]) -> None:
    client = TestClient(create_app())
    token = _login(client, "approver1", "pass1")
    context = _context()
    challenge = _challenge(client, token, context)
    changed_request = _submission({**context, **changed}, challenge)

    response = client.post(
        "/api/approvals", json=changed_request, headers=_headers(token)
    )
    assert response.status_code == 400
    assert (
        "content changed" in response.text
        or "page does not match" in response.text
    )


def test_intent_is_bound_to_authenticated_actor() -> None:
    client = TestClient(create_app())
    first = _login(client, "approver1", "pass1")
    second = _login(client, "approver2", "pass2")
    context = _context()
    challenge = _challenge(client, first, context)

    response = client.post(
        "/api/approvals",
        json=_submission(context, challenge),
        headers=_headers(second),
    )
    assert response.status_code == 400
    assert "unknown or expired challenge" in response.text


def test_intent_is_one_time_even_when_later_content_gate_rejects() -> None:
    client = TestClient(create_app())
    token = _login(client, "operator", "operator")
    context = _context()
    challenge = _challenge(client, token, context)
    request = _submission(context, challenge)

    assert client.post(
        "/api/approvals", json=request, headers=_headers(token)
    ).status_code == 422
    replay = client.post("/api/approvals", json=request, headers=_headers(token))
    assert replay.status_code == 400
    assert "unknown or expired challenge" in replay.text


def test_expired_intent_is_rejected() -> None:
    client = TestClient(create_app())
    token = _login(client, "approver1", "pass1")
    context = _context()
    challenge = _challenge(client, token, context)
    key = approvals._challenge_key(  # noqa: SLF001
        "approver1", "validate", str(challenge["challenge"])
    )
    record = approvals._CHALLENGES[key]  # noqa: SLF001
    approvals._CHALLENGES[key] = dataclasses.replace(  # noqa: SLF001
        record,
        expires_at=time.time() - 1,
    )

    response = client.post(
        "/api/approvals",
        json=_submission(context, challenge),
        headers=_headers(token),
    )
    assert response.status_code == 400
    assert "unknown or expired challenge" in response.text
