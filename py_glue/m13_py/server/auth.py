"""Fail-closed local identity and role enforcement.

The service deliberately has no production default secret, user, or password.
Production/development users and revocable sessions are stored in SQLite;
tests opt in to an isolated in-memory identity fixture via ``JIHAD_AUTH_MODE``.

Role policy:

* ``operator`` is the superuser and may perform every application action.
* ``approver`` may approve content and configuration changes.
* ``flight_director`` may grant burn/launch authority.

Separation-of-duty gates may still require two *different people*.  Superuser
authority never turns one human identity into two independent signatures.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator


VALID_ROLES = frozenset(
    {"viewer", "engineer", "approver", "flight_director", "operator"}
)
OPERATOR_ROLES = frozenset(VALID_ROLES)
DEFAULT_ROLES: dict[str, list[str]] = {
    "operator": sorted(OPERATOR_ROLES),
}

_ISSUER = "m13-local-identity"
_AUDIENCE = "m13-api"
_TOKEN_VERSION = 2
_MAX_TOKEN_TTL_SEC = 8 * 60 * 60
_MIN_SECRET_BYTES = 32
_PBKDF2_ITERATIONS = 600_000
_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$")
_DB_PATH = Path(os.environ.get("JIHAD_AUTH_DB_PATH", ".run/auth.sqlite3"))
_DB_INITIALIZED = False
_DB_LOCK = threading.RLock()

# Compatibility mirrors used by the existing test fixtures.  Runtime
# authorization does not trust token-carried roles and production lookups read
# the durable store on every request.
_USERS: dict[str, str]
_ROLES: dict[str, list[str]]
_TEST_SESSIONS: dict[str, tuple[str, int, bool]] = {}


class AuthConfigurationError(RuntimeError):
    """Raised when identity configuration is unsafe or incomplete."""


def _auth_mode() -> str:
    mode = os.environ.get("JIHAD_AUTH_MODE", "production").strip().lower()
    if mode not in {"production", "development", "test"}:
        raise AuthConfigurationError(
            "JIHAD_AUTH_MODE must be production, development, or test"
        )
    return mode


def _auth_secret() -> bytes:
    raw = os.environ.get("JIHAD_AUTH_SECRET", "").encode("utf-8")
    if len(raw) < _MIN_SECRET_BYTES or raw == b"dev-secret-change-me":
        raise AuthConfigurationError(
            "JIHAD_AUTH_SECRET must be an unpredictable value of at least 32 bytes"
        )
    return raw


def _token_ttl() -> int:
    raw = os.environ.get("JIHAD_AUTH_TTL", "3600")
    try:
        ttl = int(raw)
    except ValueError as exc:
        raise AuthConfigurationError("JIHAD_AUTH_TTL must be an integer") from exc
    if ttl < 60 or ttl > _MAX_TOKEN_TTL_SEC:
        raise AuthConfigurationError(
            f"JIHAD_AUTH_TTL must be between 60 and {_MAX_TOKEN_TTL_SEC} seconds"
        )
    return ttl


def _pbkdf2_iterations() -> int:
    raw = os.environ.get("JIHAD_AUTH_PBKDF2_ITERATIONS")
    if raw is None:
        return _PBKDF2_ITERATIONS
    try:
        iterations = int(raw)
    except ValueError as exc:
        raise AuthConfigurationError(
            "JIHAD_AUTH_PBKDF2_ITERATIONS must be an integer"
        ) from exc
    minimum = 1 if _auth_mode() == "test" else 310_000
    if iterations < minimum:
        raise AuthConfigurationError(
            f"PBKDF2 iterations must be at least {minimum} in {_auth_mode()} mode"
        )
    return iterations


def _validate_runtime_configuration() -> None:
    """Reject incomplete identity configuration before the API starts.

    Keeping these checks on the import/startup path prevents a server with an
    empty or unsafe identity boundary from appearing healthy and later
    misreporting the problem as ordinary invalid credentials.
    """
    _auth_secret()
    _token_ttl()
    _pbkdf2_iterations()


def _validate_runtime_users(users: dict[str, str]) -> None:
    """Require at least one enabled durable identity outside test fixtures."""
    if _auth_mode() != "test" and not users:
        raise AuthConfigurationError(
            "identity store has no enabled users; set "
            "JIHAD_BOOTSTRAP_OPERATOR_PASSWORD for first startup or use "
            "tools/app/jihad.sh"
        )


def _hash(password: str) -> str:
    """Return a salted, deliberately expensive PBKDF2 password hash."""
    salt = secrets.token_bytes(16)
    iterations = _pbkdf2_iterations()
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return f"pbkdf2_sha256${iterations}${_b64(salt)}${_b64(digest)}"


def _verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, raw_iterations, raw_salt, raw_digest = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(raw_iterations)
        if iterations < 1 or iterations > 10_000_000:
            return False
        salt = _b64d(raw_salt)
        expected = _b64d(raw_digest)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations
        )
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False


def _normalized_roles(roles: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    role_set = {str(role).strip() for role in roles if str(role).strip()}
    unknown = role_set - VALID_ROLES
    if unknown:
        raise ValueError(f"unknown roles: {', '.join(sorted(unknown))}")
    if "operator" in role_set:
        role_set = set(OPERATOR_ROLES)
    return sorted(role_set)


def _connect() -> sqlite3.Connection:
    global _DB_INITIALIZED
    path = Path(_DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    path.chmod(0o600)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    with _DB_LOCK:
        if not _DB_INITIALIZED:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS auth_users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    roles_json TEXT NOT NULL,
                    disabled INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    jti TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked_at INTEGER,
                    FOREIGN KEY(username) REFERENCES auth_users(username)
                );
                CREATE INDEX IF NOT EXISTS idx_auth_sessions_user
                    ON auth_sessions(username, expires_at);
                """
            )
            conn.commit()
            _DB_INITIALIZED = True
    return conn


def _persist_user(username: str, password_hash: str, roles: list[str]) -> None:
    now = int(time.time())
    normalized = _normalized_roles(roles)
    if _auth_mode() == "test":
        _USERS[username] = password_hash
        _ROLES[username] = normalized
        return
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO auth_users(
                username, password_hash, roles_json, disabled, created_at, updated_at
            ) VALUES (?, ?, ?, 0, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                password_hash=excluded.password_hash,
                roles_json=excluded.roles_json,
                disabled=0,
                updated_at=excluded.updated_at
            """,
            (username, password_hash, json.dumps(normalized), now, now),
        )
        conn.commit()
    _USERS[username] = password_hash
    _ROLES[username] = normalized


def _lookup_user(username: str) -> Optional[tuple[str, list[str]]]:
    if _auth_mode() == "test":
        password_hash = _USERS.get(username)
        if password_hash is None:
            return None
        return password_hash, _normalized_roles(_ROLES.get(username, []))
    with _connect() as conn:
        row = conn.execute(
            """SELECT password_hash, roles_json
               FROM auth_users WHERE username=? AND disabled=0""",
            (username,),
        ).fetchone()
    if row is None:
        return None
    try:
        roles = _normalized_roles(json.loads(str(row["roles_json"])))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise AuthConfigurationError(
            f"invalid durable role data for {username!r}"
        ) from exc
    _USERS[username] = str(row["password_hash"])
    _ROLES[username] = roles
    return str(row["password_hash"]), roles


def _seed_users() -> tuple[dict[str, str], dict[str, list[str]]]:
    """Load the durable store, or an explicitly selected test fixture.

    Plaintext ``JIHAD_USERS`` is accepted only in test mode.  Production and
    development bootstrap exactly one operator from
    ``JIHAD_BOOTSTRAP_OPERATOR_PASSWORD`` when the durable store is empty.
    """
    mode = _auth_mode()
    raw = os.environ.get("JIHAD_USERS")
    if mode == "test":
        if not raw:
            return {"operator": _hash("operator")}, dict(DEFAULT_ROLES)
        passwords: dict[str, str] = {}
        roles: dict[str, list[str]] = {}
        for pair in raw.split(","):
            bits = pair.split(":", 2)
            if len(bits) < 2 or not bits[0].strip():
                continue
            username, password = bits[0].strip(), bits[1]
            passwords[username] = _hash(password)
            assigned = (
                bits[2].split("|")
                if len(bits) == 3
                else DEFAULT_ROLES.get(username, ["engineer"])
            )
            roles[username] = _normalized_roles(assigned)
        return passwords, roles
    if raw:
        raise AuthConfigurationError(
            "JIHAD_USERS contains plaintext credentials and is allowed only in test mode"
        )

    passwords = {}
    roles = {}
    with _connect() as conn:
        rows = conn.execute(
            """SELECT username, password_hash, roles_json
               FROM auth_users WHERE disabled=0"""
        ).fetchall()
    for row in rows:
        username = str(row["username"])
        passwords[username] = str(row["password_hash"])
        roles[username] = _normalized_roles(json.loads(str(row["roles_json"])))

    bootstrap = os.environ.get("JIHAD_BOOTSTRAP_OPERATOR_PASSWORD")
    if not passwords and bootstrap:
        if len(bootstrap) < 12:
            raise AuthConfigurationError(
                "bootstrap operator password must contain at least 12 characters"
            )
        # Populate the compatibility maps before calling the shared writer.
        passwords["operator"] = _hash(bootstrap)
        roles["operator"] = sorted(OPERATOR_ROLES)
        global _USERS, _ROLES
        _USERS, _ROLES = passwords, roles
        _persist_user("operator", passwords["operator"], roles["operator"])
    return passwords, roles


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(value: str) -> bytes:
    pad = "=" * (-len(value) % 4)
    return base64.b64decode(value + pad, altchars=b"-_", validate=True)


_validate_runtime_configuration()
_USERS, _ROLES = _seed_users()
_validate_runtime_users(_USERS)
# Used to equalize the expensive verification path for unknown users.
_DUMMY_PASSWORD_HASH = _hash(secrets.token_urlsafe(32))


def _identity_state(username: str, password_hash: str, roles: list[str]) -> str:
    material = json.dumps(
        {
            "passwordHash": password_hash,
            "roles": _normalized_roles(roles),
            "username": username,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return _b64(hmac.new(_auth_secret(), material, hashlib.sha256).digest())


def _record_session(jti: str, username: str, issued_at: int, expires_at: int) -> None:
    if _auth_mode() == "test":
        _TEST_SESSIONS[jti] = (username, expires_at, False)
        return
    with _connect() as conn:
        conn.execute(
            """INSERT INTO auth_sessions(jti, username, issued_at, expires_at)
               VALUES (?, ?, ?, ?)""",
            (jti, username, issued_at, expires_at),
        )
        conn.execute(
            "DELETE FROM auth_sessions WHERE expires_at < ?",
            (issued_at - _MAX_TOKEN_TTL_SEC,),
        )
        conn.commit()


def _session_is_active(jti: str, username: str, now: int) -> bool:
    if _auth_mode() == "test":
        row = _TEST_SESSIONS.get(jti)
        return bool(row and row[0] == username and row[1] >= now and not row[2])
    with _connect() as conn:
        row = conn.execute(
            """SELECT 1 FROM auth_sessions
               WHERE jti=? AND username=? AND revoked_at IS NULL AND expires_at>=?""",
            (jti, username, now),
        ).fetchone()
    return row is not None


def _revoke_session(jti: str) -> None:
    now = int(time.time())
    if _auth_mode() == "test":
        row = _TEST_SESSIONS.get(jti)
        if row:
            _TEST_SESSIONS[jti] = (row[0], row[1], True)
        return
    with _connect() as conn:
        conn.execute(
            "UPDATE auth_sessions SET revoked_at=? WHERE jti=? AND revoked_at IS NULL",
            (now, jti),
        )
        conn.commit()


def _revoke_user_sessions(username: str) -> None:
    now = int(time.time())
    if _auth_mode() == "test":
        for jti, row in list(_TEST_SESSIONS.items()):
            if row[0] == username:
                _TEST_SESSIONS[jti] = (row[0], row[1], True)
        return
    with _connect() as conn:
        conn.execute(
            """UPDATE auth_sessions SET revoked_at=?
               WHERE username=? AND revoked_at IS NULL""",
            (now, username),
        )
        conn.commit()


def issue_token(username: str) -> str:
    identity = _lookup_user(username)
    if identity is None:
        # Test fixtures historically add a role-only identity before issuing a
        # token. Keep that narrow compatibility path out of runtime modes.
        if _auth_mode() == "test" and username in _ROLES:
            _USERS[username] = _hash(secrets.token_urlsafe(32))
            identity = (_USERS[username], _normalized_roles(_ROLES[username]))
        else:
            raise HTTPException(status_code=401, detail="unknown or disabled user")
    password_hash, roles = identity
    now = int(time.time())
    expires_at = now + _token_ttl()
    jti = secrets.token_urlsafe(24)
    payload = {
        "aud": _AUDIENCE,
        "exp": expires_at,
        "iat": now,
        "iss": _ISSUER,
        "jti": jti,
        "nbf": now,
        "roles": roles,  # informational; authorization reloads live roles
        "state": _identity_state(username, password_hash, roles),
        "sub": username,
        "v": _TOKEN_VERSION,
    }
    body = _b64(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = hmac.new(_auth_secret(), body.encode("ascii"), hashlib.sha256).digest()
    _record_session(jti, username, now, expires_at)
    return f"{body}.{_b64(signature)}"


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _decode_token(token: str) -> dict[str, Any]:
    """Verify signature, claims, live identity state, and session revocation."""
    try:
        body, encoded_signature = token.split(".", 1)
        supplied = _b64d(encoded_signature)
        expected = hmac.new(
            _auth_secret(), body.encode("ascii"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(supplied, expected):
            raise _unauthorized("bad token signature")
        payload = json.loads(_b64d(body))
    except HTTPException:
        raise
    except AuthConfigurationError:
        raise
    except (UnicodeError, ValueError, TypeError, json.JSONDecodeError):
        raise _unauthorized("malformed token") from None

    now = int(time.time())
    required_types = {
        "sub": str,
        "jti": str,
        "state": str,
        "iat": int,
        "nbf": int,
        "exp": int,
    }
    if any(not isinstance(payload.get(key), kind) for key, kind in required_types.items()):
        raise _unauthorized("invalid token claims")
    if (
        payload.get("v") != _TOKEN_VERSION
        or payload.get("iss") != _ISSUER
        or payload.get("aud") != _AUDIENCE
    ):
        raise _unauthorized("invalid token context")
    if payload["iat"] > now + 30 or payload["nbf"] > now + 30:
        raise _unauthorized("token not yet valid")
    if payload["exp"] < now:
        raise _unauthorized("token expired")
    if payload["exp"] - payload["iat"] > _MAX_TOKEN_TTL_SEC:
        raise _unauthorized("token lifetime exceeds policy")

    username = payload["sub"]
    identity = _lookup_user(username)
    if identity is None:
        raise _unauthorized("unknown or disabled user")
    password_hash, roles = identity
    if not hmac.compare_digest(
        payload["state"], _identity_state(username, password_hash, roles)
    ):
        raise _unauthorized("identity changed; sign in again")
    if not _session_is_active(payload["jti"], username, now):
        raise _unauthorized("session revoked")

    # Never authorize from untrusted/stale token role claims.
    payload["roles"] = roles
    return payload


def verify_token(token: str) -> str:
    return str(_decode_token(token)["sub"])


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("missing bearer token")
    return token.strip()


def _bearer_payload(request: Request) -> dict[str, Any]:
    try:
        return _decode_token(_bearer_token(request))
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def current_user(request: Request) -> str:
    return str(_bearer_payload(request)["sub"])


def current_user_roles(request: Request) -> list[str]:
    return list(_bearer_payload(request)["roles"])


def roles_for_user(username: str) -> list[str]:
    """Return current authoritative roles, never token-carried claims."""
    identity = _lookup_user(username)
    return [] if identity is None else list(identity[1])


def require_role(*allowed: str):
    invalid = set(allowed) - VALID_ROLES
    if invalid:
        raise ValueError(f"unknown required roles: {', '.join(sorted(invalid))}")

    def _dep(request: Request) -> str:
        payload = _bearer_payload(request)
        roles = set(payload["roles"])
        if "operator" not in roles and not roles.intersection(allowed):
            raise HTTPException(
                status_code=403,
                detail=f"requires role: {' | '.join(allowed)}",
            )
        return str(payload["sub"])

    return _dep


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class LoginResponse(BaseModel):
    token: str
    username: str
    expiresAt: int


class MeResponse(BaseModel):
    username: str
    roles: list[str] = Field(default_factory=list)


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=12, max_length=256)
    roles: list[str] = Field(default_factory=lambda: ["viewer"])

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        if not _USERNAME_RE.fullmatch(value):
            raise ValueError("username contains unsupported characters")
        return value

    @field_validator("roles")
    @classmethod
    def validate_roles(cls, value: list[str]) -> list[str]:
        try:
            roles = _normalized_roles(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if not roles:
            raise ValueError("at least one role is required")
        return roles


class UserResponse(BaseModel):
    username: str
    roles: list[str]


class RolesRequest(BaseModel):
    roles: list[str]

    @field_validator("roles")
    @classmethod
    def validate_roles(cls, value: list[str]) -> list[str]:
        roles = _normalized_roles(value)
        if not roles:
            raise ValueError("at least one role is required")
        return roles


class PasswordRequest(BaseModel):
    password: str = Field(..., min_length=12, max_length=256)


router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(req: LoginRequest) -> LoginResponse:
    identity = _lookup_user(req.username)
    candidate = identity[0] if identity else _DUMMY_PASSWORD_HASH
    valid = _verify_password(req.password, candidate)
    if identity is None or not valid:
        raise HTTPException(status_code=401, detail="invalid credentials")
    try:
        token = issue_token(req.username)
        expires_at = int(time.time()) + _token_ttl()
    except AuthConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return LoginResponse(token=token, username=req.username, expiresAt=expires_at)


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    payload = _bearer_payload(request)
    _revoke_session(str(payload["jti"]))
    return Response(status_code=204)


@router.post("/logout-all", status_code=204)
def logout_all(request: Request) -> Response:
    username = current_user(request)
    _revoke_user_sessions(username)
    return Response(status_code=204)


@router.post("/register", response_model=UserResponse, status_code=201)
def register(
    req: RegisterRequest,
    _actor: str = Depends(require_role("operator")),
) -> UserResponse:
    if _lookup_user(req.username) is not None:
        raise HTTPException(status_code=409, detail="username taken")
    password_hash = _hash(req.password)
    _persist_user(req.username, password_hash, req.roles)
    return UserResponse(username=req.username, roles=_normalized_roles(req.roles))


def _operator_count() -> int:
    if _auth_mode() == "test":
        return sum("operator" in roles for roles in _ROLES.values())
    with _connect() as conn:
        rows = conn.execute(
            "SELECT roles_json FROM auth_users WHERE disabled=0"
        ).fetchall()
    return sum("operator" in json.loads(str(row["roles_json"])) for row in rows)


@router.put("/users/{username}/roles", response_model=UserResponse)
def replace_roles(
    username: str,
    req: RolesRequest,
    _actor: str = Depends(require_role("operator")),
) -> UserResponse:
    identity = _lookup_user(username)
    if identity is None:
        raise HTTPException(status_code=404, detail="user not found")
    password_hash, old_roles = identity
    if (
        "operator" in old_roles
        and "operator" not in req.roles
        and _operator_count() <= 1
    ):
        raise HTTPException(status_code=409, detail="cannot remove the last operator")
    _persist_user(username, password_hash, req.roles)
    _revoke_user_sessions(username)
    return UserResponse(username=username, roles=_normalized_roles(req.roles))


@router.put("/users/{username}/password", status_code=204)
def replace_password(
    username: str,
    req: PasswordRequest,
    _actor: str = Depends(require_role("operator")),
) -> Response:
    identity = _lookup_user(username)
    if identity is None:
        raise HTTPException(status_code=404, detail="user not found")
    _, roles = identity
    _persist_user(username, _hash(req.password), roles)
    _revoke_user_sessions(username)
    return Response(status_code=204)


@router.delete("/users/{username}/sessions", status_code=204)
def revoke_user_sessions(
    username: str,
    _actor: str = Depends(require_role("operator")),
) -> Response:
    if _lookup_user(username) is None:
        raise HTTPException(status_code=404, detail="user not found")
    _revoke_user_sessions(username)
    return Response(status_code=204)


@router.get("/me", response_model=MeResponse)
def me(request: Request) -> MeResponse:
    payload = _bearer_payload(request)
    return MeResponse(username=str(payload["sub"]), roles=list(payload["roles"]))


def _reset_for_tests() -> None:
    """Clear only the explicit in-memory test session registry."""
    if _auth_mode() != "test":
        raise RuntimeError("auth test reset is forbidden outside test mode")
    _TEST_SESSIONS.clear()
