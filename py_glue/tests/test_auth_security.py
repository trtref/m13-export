"""Security regression tests for the local identity boundary."""
from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from m13_py.server import app, auth


def _login(client: TestClient, username: str, password: str) -> str:
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return str(response.json()["token"])


def test_password_hash_is_salted_and_uses_pbkdf2() -> None:
    first = auth._hash("correct horse battery staple")  # noqa: SLF001
    second = auth._hash("correct horse battery staple")  # noqa: SLF001

    assert first.startswith("pbkdf2_sha256$")
    assert first != second
    assert auth._verify_password("correct horse battery staple", first)  # noqa: SLF001
    assert not auth._verify_password("wrong password", first)  # noqa: SLF001


def test_production_has_no_default_secret_or_default_operator(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JIHAD_AUTH_MODE", "production")
    monkeypatch.delenv("JIHAD_AUTH_SECRET", raising=False)
    monkeypatch.delenv("JIHAD_USERS", raising=False)
    monkeypatch.delenv("JIHAD_BOOTSTRAP_OPERATOR_PASSWORD", raising=False)
    monkeypatch.delenv("JIHAD_AUTH_PBKDF2_ITERATIONS", raising=False)
    monkeypatch.setattr(auth, "_DB_PATH", tmp_path / "empty-auth.db")
    monkeypatch.setattr(auth, "_DB_INITIALIZED", False)

    users, roles = auth._seed_users()  # noqa: SLF001
    assert users == {}
    assert roles == {}
    with pytest.raises(auth.AuthConfigurationError, match="at least 32 bytes"):
        auth._auth_secret()  # noqa: SLF001


def test_startup_rejects_missing_auth_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIHAD_AUTH_MODE", "production")
    monkeypatch.delenv("JIHAD_AUTH_SECRET", raising=False)

    with pytest.raises(auth.AuthConfigurationError, match="at least 32 bytes"):
        auth._validate_runtime_configuration()  # noqa: SLF001


def test_startup_rejects_empty_production_identity_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIHAD_AUTH_MODE", "production")

    with pytest.raises(auth.AuthConfigurationError, match="no enabled users"):
        auth._validate_runtime_users({})  # noqa: SLF001


def test_startup_accepts_explicit_test_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIHAD_AUTH_MODE", "test")
    auth._validate_runtime_configuration()  # noqa: SLF001
    auth._validate_runtime_users({})  # noqa: SLF001


def test_operator_is_explicit_superuser_role() -> None:
    roles = set(auth.DEFAULT_ROLES["operator"])
    assert roles == set(auth.VALID_ROLES)
    assert {"operator", "approver", "flight_director"} <= roles


def test_token_ignores_forged_embedded_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(auth._USERS, "viewer-only", auth._hash("viewer-pass"))  # noqa: SLF001
    monkeypatch.setitem(auth._ROLES, "viewer-only", ["viewer"])  # noqa: SLF001
    token = auth.issue_token("viewer-only")
    body, _ = token.split(".", 1)
    payload = json.loads(auth._b64d(body))  # noqa: SLF001
    payload["roles"] = ["operator", "approver", "flight_director"]
    forged_body = auth._b64(  # noqa: SLF001
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    )
    forged_signature = hmac.new(
        auth._auth_secret(), forged_body.encode(), hashlib.sha256  # noqa: SLF001
    ).digest()
    forged = f"{forged_body}.{auth._b64(forged_signature)}"  # noqa: SLF001

    decoded = auth._decode_token(forged)  # noqa: SLF001
    assert decoded["roles"] == ["viewer"]


def test_role_change_invalidates_existing_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(auth._USERS, "role-change", auth._hash("old-password"))  # noqa: SLF001
    monkeypatch.setitem(auth._ROLES, "role-change", ["approver"])  # noqa: SLF001
    token = auth.issue_token("role-change")
    auth._ROLES["role-change"] = ["viewer"]  # noqa: SLF001

    with pytest.raises(HTTPException, match="identity changed") as exc:
        auth.verify_token(token)
    assert exc.value.status_code == 401


def test_logout_revokes_token_immediately() -> None:
    client = TestClient(app)
    token = _login(client, "operator", "operator")
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_registration_requires_operator_and_does_not_switch_identity() -> None:
    client = TestClient(app)
    request = {
        "username": "new-approver",
        "password": "long-unique-password",
        "roles": ["approver"],
    }
    assert client.post("/api/auth/register", json=request).status_code == 401

    operator_token = _login(client, "operator", "operator")
    response = client.post(
        "/api/auth/register",
        json=request,
        headers={"Authorization": f"Bearer {operator_token}"},
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"username": "new-approver", "roles": ["approver"]}
    assert "token" not in response.json()
    _login(client, "new-approver", "long-unique-password")


def test_operator_role_change_revokes_all_target_sessions() -> None:
    client = TestClient(app)
    operator_token = _login(client, "operator", "operator")
    headers = {"Authorization": f"Bearer {operator_token}"}
    create = client.post(
        "/api/auth/register",
        json={
            "username": "change-target",
            "password": "another-long-password",
            "roles": ["viewer"],
        },
        headers=headers,
    )
    assert create.status_code == 201, create.text
    target_token = _login(client, "change-target", "another-long-password")

    changed = client.put(
        "/api/auth/users/change-target/roles",
        json={"roles": ["approver"]},
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["roles"] == ["approver"]
    assert client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {target_token}"},
    ).status_code == 401
